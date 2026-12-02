"""协议积木：dashscope_native 族的 TTS 引擎（#54 Phase 5，百炼接入）。

原生端点：POST {base_url}/services/aigc/multimodal-generation/generation
（input.text/input.voice + parameters.format=wav）→ 响应里嵌音频 URL →
GET 下载 WAV 字节。探针 1 实测定谳（qwen3-tts-flash 8/8 预置音色全通，
Cherry/Serena 两轮耳测通过＝#54 的唯一稳定日语音色解）；音频 URL 深嵌套
无稳定路径 → 递归取首个 http(s) 字符串（官方响应形状变更时抛人话错误，
不静默）。风格三档：qwen3-tts 无风格参数（探针未测出旋钮）→ 忽略——
LLM 半边的措辞塑形照常生效（文本语气与朗读语气的同步未单列验收）。

失败一律抛 TTSError（人话已按档案方言渲染）——2026-10-21 裁定：
TTS 故障直接报错，不降级为文字。
"""
import httpx

from ..logging_config import log as logger
from .contracts import TTSPort, TTSError
from .dialect import render_dialect

_TIMEOUT_S = 120.0


def find_audio_url(payload) -> str:
    """递归找响应里首个 http(s) 音频 URL（官方响应形状深嵌套且无稳定键）。"""
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                return value
            hit = find_audio_url(value)
            if hit:
                return hit
    if isinstance(payload, list):
        for value in payload:
            hit = find_audio_url(value)
            if hit:
                return hit
    return ""


def _wav_duration_seconds(wav_bytes: bytes) -> float:
    import struct
    try:
        if len(wav_bytes) >= 44 and wav_bytes[:4] == b"RIFF":
            byte_rate = struct.unpack("<I", wav_bytes[28:32])[0]
            if byte_rate > 0:
                return round((len(wav_bytes) - 44) / byte_rate, 1)
    except Exception:
        pass
    return round(len(wav_bytes) / (24000 * 2), 1)


class DashscopeNativeTTS(TTSPort):
    """dashscope_native 族引擎。一次调用 = 一份 selection。"""

    def __init__(self, selection: dict):
        self._sel = selection

    def synthesize(self, text: str, voice: str = None, style: str = None) -> bytes:
        sel = self._sel
        sec = sel["section"]
        if not sel["api_key"]:
            raise TTSError(sec["no_key_hint"])
        voice = voice or sec.get("default_voice") or ""
        # 风格参数：qwen3-tts 无旋钮（探针 1 未测出），style 有意忽略——
        # 不是遗漏，档案 style_render 未声明任何模式。
        try:
            response = httpx.post(
                sel["base_url"].rstrip("/")
                + "/services/aigc/multimodal-generation/generation",
                headers={"Authorization": f"Bearer {sel['api_key']}"},
                json={"model": sel["model"],
                      "input": {"text": text, "voice": voice},
                      "parameters": {"format": "wav"}},
                timeout=_TIMEOUT_S)
        except httpx.HTTPError as e:
            raise TTSError(render_dialect(sel, None, str(e))) from e
        if response.status_code >= 400:
            raise TTSError(render_dialect(sel, response.status_code,
                                          response.text))
        audio_url = find_audio_url(response.json() if response.content else {})
        if not audio_url:
            raise TTSError("⚠️ 语音合成返回里没有音频地址，请把这条信息"
                           "发给项目作者。")
        try:
            audio = httpx.get(audio_url, timeout=_TIMEOUT_S)
        except httpx.HTTPError as e:
            raise TTSError(render_dialect(sel, None, str(e))) from e
        if audio.status_code >= 400 or not audio.content:
            raise TTSError("⚠️ 语音合成的音频下载失败，本句没能读出来。"
                           "请稍后再试；若持续失败，请检查语音模型"
                           "（网页端在模型配置页，飞书端发「配置」）。")
        logger.info(f"[TTS] {len(text)} chars, voice={voice} → "
                    f"{len(audio.content)} bytes "
                    f"(~{_wav_duration_seconds(audio.content)}s audio)")
        return audio.content
