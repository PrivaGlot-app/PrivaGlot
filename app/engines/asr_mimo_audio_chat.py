"""协议积木：mimo_audio_chat 族的 ASR 引擎（自 app/asr.py 迁入，#15 Phase 3）。

audio-in-chat 协议：chat 形状 + input_audio 内容（data URL）+
asr_options.language。小米无热词参数（官方文档 asr_options 仅 language），
hotwords 入参被忽略——热词反哺只在声明了 hotwords 上限的厂商生效。
官方文档无单次时长上限（格式限 mp3/wav）；失败抛 ASRError（人话）。

#54 Phase 5（D-C 2026-11-22 拍板）：百炼 omni 同族接入——形状差异全部
走档案 quirks，默认空 quirks＝小米行为逐字节不变：
  - quirks.audio_prompt：转写指令文本（omni 无提示词会把音频当对话
    输入乱答——2026-11-22 实测，探活形状 A/B 双 200 但不转写）；
  - quirks.input_audio_format：input_audio 里补 format 字段；
  - quirks.asr_options=false：不发 asr_options（百炼静默忽略，不发更干净）。

#65 换枪（2026-11-28 用户采纳）：quirks 支持模型级覆盖——模型条目的
quirks 键值覆盖段级同名键（显式 None＝抑制继承），照 LLM 引擎
_model_entry 同款习语。#67（2026-11-30）omni 摘除后 dashscope 段级
quirks 已是 asr-flash 音频直传形状（无 audio_prompt 键＝不拼接提示
词），模型级覆盖机制保留为通用积木（多模型档案复用）。
响应若带 annotations（语言/情绪）则记入
LAST_ANNOTATIONS 并打 [ASR] 日志——内核守卫素材留位，本期不消费。
"""
from openai import OpenAI

from ..logging_config import log as logger
from .contracts import ASRError, ASRPort
from .dialect import render_dialect

# 最近一次转写的响应 annotations（守卫素材留位；内核本期不消费——
# Stage3 探针 det=ja 78/78 零失球，捕获复发时再议内核面）。
LAST_ANNOTATIONS: dict = {}


def _model_entry(sel: dict) -> dict:
    """sel["model"] 对应的档案条目；ASR_MODEL 逃生门指向表外模型时返回 {}。"""
    for entry in (sel.get("section") or {}).get("models", []):
        if entry.get("id") == sel.get("model"):
            return entry
    return {}


def resolve_quirks(sel: dict) -> dict:
    """段级 quirks 为基底，模型条目 quirks 键值覆盖（显式 None＝抑制继承）。"""
    quirks = dict((sel.get("section") or {}).get("quirks") or {})
    quirks.update(_model_entry(sel).get("quirks") or {})
    return quirks


def _annotations_of(message) -> dict:
    """响应 annotations 白名单提取（DashScope 扩展字段，SDK 形状容错）。"""
    anns = getattr(message, "annotations", None)
    if isinstance(anns, dict):
        anns = [anns]
    out: dict = {}
    for a in anns or []:
        for k in ("language", "emotion"):
            v = a.get(k) if isinstance(a, dict) else getattr(a, k, None)
            if v:
                out[k] = v
    return out


class MimoAudioChatASR(ASRPort):
    """mimo_audio_chat 族引擎。一次调用 = 一份 selection。"""

    def __init__(self, selection: dict):
        self._sel = selection
        self.client = None
        self._key_used = None
        self._base_used = None

    def _init_client(self):
        sel = self._sel
        if (self.client is not None
                and self._key_used == sel["api_key"]
                and self._base_used == sel["base_url"]):
            return
        if not sel["api_key"]:
            raise ASRError(sel["section"]["no_key_hint"])
        self.client = OpenAI(api_key=sel["api_key"], base_url=sel["base_url"])
        self._key_used = sel["api_key"]
        self._base_used = sel["base_url"]

    def transcribe(self, audio_base64: str, mime_type: str = "audio/wav",
                   language: str = "auto", hotwords=None) -> str:
        sel = self._sel
        self._init_client()
        quirks = resolve_quirks(sel)
        audio_part = {"type": "input_audio",
                      "input_audio": {"data": f"data:{mime_type};base64,{audio_base64}"}}
        fmt = quirks.get("input_audio_format")
        if fmt:
            audio_part["input_audio"]["format"] = fmt
        content = [audio_part]
        prompt = quirks.get("audio_prompt")
        if prompt:
            content.append({"type": "text", "text": prompt})
        extra_body = None
        if quirks.get("asr_options", True):
            extra_body = {"asr_options": {"language": language}}
        try:
            completion = self.client.chat.completions.create(
                model=sel["model"],
                messages=[{
                    "role": "user",
                    "content": content,
                }],
                extra_body=extra_body,
            )
        except Exception as e:
            status = getattr(e, "status_code", None)
            raise ASRError(render_dialect(sel, status, str(e))) from e
        message = completion.choices[0].message
        det = _annotations_of(message)
        if det:
            LAST_ANNOTATIONS.clear()
            LAST_ANNOTATIONS.update(det)
            logger.info(f"[ASR] det_lang={det.get('language')} "
                        f"emotion={det.get('emotion')}")
        return message.content or ""
