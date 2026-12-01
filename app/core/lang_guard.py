"""
Language guard criteria — 中↔日同文字对判据（#54 Phase 3，D-B 2026-11-22
拍板：独立判据模块，kernel 骨架保持语言无关）。

#46 的骨架守卫（kernel._reply_off_target 的「主导文字集 ∉ 目标语言」）
对拉丁对够用，对中↔日失效：日语文体的汉字占比天然高（「東京タワーへ
行きました」的主导文字是汉字），按骨架判据会被整段误杀。本模块给日语
目标提供联合判据（宁漏勿炸——守卫只做一次重生成的触发器，永远不该把
课卡死）：

  1. 假名骨架率 ≥ 0.40 → 日语放行（中文微槽位=U4 语义不变，允许）；
  2. 简体专属字（config.SIMPLIFIED_ONLY_CHARS 哨兵，与建书安检同源）
     ≥ 2 且压过假名 → 中文主体拦截（日语文体永不出简体字形；1-2 个
     简体字＝允许的中文注词量级）；
  3. 与中日文字集零交集（如英文漂移）→ 退回通用骨架判据（主导文字
     ∉ 目标允许集）；
  4. 中间区/无假名区 → cjclassifier 兜底（zh 判中文；ja/unknown 一律
     放行）。cjclassifier 不可用时哨兵与假名率两信号仍独立成立，
     兜底区整体 fail-open。
"""
import re

from .. import config

_KANA_RE = re.compile(f"[{config.SCRIPT_RANGES['kana']}]")
_CJK_RE = re.compile(f"[{config.SCRIPT_RANGES['cjk']}]")
_SIMPLIFIED_RE = re.compile("[" + config.SIMPLIFIED_ONLY_CHARS + "]")

# 假名骨架率阈值：日语文体的语法骨架（助词/活用）必落在假名。低于它
# 的「汉字+零星假名」回复进 cjclassifier 兜底区，由分类器裁决。
KANA_BACKBONE_RATIO = 0.40

# cjclassifier 惰性单例（7MB 模型只加载一次；不可用=兜底区整体 fail-open）
_CLASSIFIER = None
_CLASSIFIER_TRIED = False

_LANG_JAPANESE = 2      # cjclassifier.CJLanguage.JAPANESE
_LANG_ZH = (0, 1)       # CHINESE_SIMPLIFIED / CHINESE_TRADITIONAL


def _classifier():
    global _CLASSIFIER, _CLASSIFIER_TRIED
    if not _CLASSIFIER_TRIED:
        _CLASSIFIER_TRIED = True
        try:
            from cjclassifier.classifier import CJClassifier
            _CLASSIFIER = CJClassifier.load()
        except Exception:
            _CLASSIFIER = None
    return _CLASSIFIER


def _classify(text: str) -> str:
    """cjclassifier 兜底：'zh' / 'ja' / 'unknown'（不可用或判不出）。"""
    c = _classifier()
    if c is None:
        return "unknown"
    try:
        lang = c.detect(text)
    except Exception:
        return "unknown"
    if lang in _LANG_ZH:
        return "zh"
    if lang == _LANG_JAPANESE:
        return "ja"
    return "unknown"


def _skeleton_off_target(text: str, allowed: tuple) -> bool:
    """通用骨架判据（与 kernel 的主导文字集规则同语义；此处复制以保持
    判据模块自足——kernel 依赖本模块，反向 import 会成环）。"""
    counts = {}
    for name in config.SCRIPT_RANGES:
        n = len(re.findall(f"[{config.SCRIPT_RANGES[name]}]", text or ""))
        if n:
            counts[name] = n
    if not counts:
        return False
    top = max(counts, key=counts.get)
    if top in allowed:
        return False
    total = sum(counts.values())
    return counts[top] >= 4 and counts[top] / total >= 0.6


def ja_reply_off_target(text: str, allowed_scripts: tuple = ("kana",)) -> bool:
    """日语目标的偏离判据。True = 中文/其他语言主体（kernel 触发一次
    重生成；二次采用不循环——#46 语义不变）。"""
    text = text or ""
    kana = len(_KANA_RE.findall(text))
    cjk = len(_CJK_RE.findall(text))
    simp = len(_SIMPLIFIED_RE.findall(text))

    if kana + cjk == 0:
        # 与中日文字集零交集（英文漂移等）：骨架判据接管
        return _skeleton_off_target(text, allowed_scripts)
    if kana + cjk < 4:
        return False                          # 太短不可判 → fail-open

    kana_ratio = kana / (kana + cjk)
    if kana_ratio >= KANA_BACKBONE_RATIO:
        return False                          # 日语骨架（中文微槽位允许）
    if simp >= 2 and simp > kana:
        return True                           # 简体字压假名 = 中文主体

    # 兜底区（假名骨架不足）：cjclassifier 裁决。已知坑＝假名结尾会把
    # 分类器带偏成 ja（「你是学生です」判 JAPANESE）——混合形补第三信号：
    # 汉字压过假名仍判中文主体。代价＝假名骨架不足的日语短语（如
    # 「日本の歴史」类名词片段）也会被拦——守卫只触发一次温和重生成，
    # 重生成会补全假名骨架，教学面无害（宁严勿漏的窄带，非主体路径）。
    cls = _classify(text)
    if cls == "zh":
        return True
    if cls == "ja" and cjk > kana >= 1:
        return True
    return False                              # 其余 fail-open 放行
