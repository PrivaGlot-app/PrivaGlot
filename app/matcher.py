"""
Matcher Module - Local vocabulary hit detection.

Detects which unit vocabulary the student used in their speech. Pure code
logic, no LLM calls. The results are display/report statistics only — they
drive nothing in the session loop.

Design:
  - Phrases: substring match; single words: word-boundary match with
    tolerant suffixes
  - Cumulative tracking: SessionMatcher keeps unique hits across turns
  - Japanese branch (#54 Phase 2, R7 拍板 2026-11-22): fugashi+UniDic 双端
    (lemma,kana) 归一化——词条与转写各自出键后求交，免疫 UniDic 强制
    汉字化陷阱（する 的 lemma 是「為る」，靠 surface/kana 键补回）；另留
    整串原样键＋原文子串兜底（专名/长词/分词失灵时仍命中）。缺装
    fugashi = fail-open 退回整串匹配，绝不因依赖问题打断课堂（统计只
    展示、驱动不了会话循环，宁漏勿炸）。
"""
import re

# --- Japanese (lemma,kana) normalization (#54 Phase 2) ----------------------

_JA_TAGGER = None
_JA_TAGGER_TRIED = False


def _to_hiragana(text: str) -> str:
    """片假名→平假名（kana 键归一：タベる 与 たべる 必须同键）。

    码点算术：片假名 U+30A1–U+30F6 与平假名 U+3041–U+3096 一一对应
    （固定差 0x60），ヴ→ゔ 同式覆盖——手写映射表长度对不齐的教训。"""
    return "".join(
        chr(ord(ch) - 0x60) if 0x30A1 <= ord(ch) <= 0x30F6 else ch
        for ch in (text or ""))


def _ja_tagger():
    """fugashi+UniDic 惰性单例；不可用返回 None（fail-open）。只试一次——
    依赖缺失是部署形态事实，不值得每回合重试。"""
    global _JA_TAGGER, _JA_TAGGER_TRIED
    if not _JA_TAGGER_TRIED:
        _JA_TAGGER_TRIED = True
        try:
            import fugashi
            _JA_TAGGER = fugashi.Tagger()
        except Exception:
            _JA_TAGGER = None
    return _JA_TAGGER


def _ja_keys(text: str) -> set[str]:
    """文本 → 归一键集：{整串原样, ∪每词素(surface, lemma, kana) 的平假名形}。

    双端归一的要害：转写侧与词条侧都过同一函数，lemma 键把活用形收拢到
    词典形（たべました/食べました → 食べる），kana/surface 键兜住 UniDic
    强制汉字化（ lemma=為る 时 する/します 仍有假名键）。"""
    keys: set[str] = set()
    compact = re.sub(r"\s+", "", text or "")
    if not compact:
        return keys
    keys.add(compact)
    tagger = _ja_tagger()
    if tagger is None:
        return keys
    for word in tagger(text):
        feat = getattr(word, "feature", None)
        keys.add(_to_hiragana(word.surface))
        for attr in ("lemma", "lemma_"):
            val = getattr(feat, attr, None) if feat is not None else None
            if val:
                keys.add(_to_hiragana(str(val)))
                break
        for attr in ("kana", "kana_", "reading", "reading_"):
            val = getattr(feat, attr, None) if feat is not None else None
            if val:
                keys.add(_to_hiragana(str(val)))
                break
    return {k for k in keys if k}


def _ja_item_match_spec(item: str, meta: dict | None):
    """词条侧匹配规格（#54 Phase 2，Phase 6 全链走查修正）：

    返回 (token_keys, phrase_keys)——
      token_keys：词条自身的 (lemma,kana) 键集（双端归一，进交集判定）；
      phrase_keys：vocab_meta 平行字段的**短语级**键（整串+平假名，走子串
        判定）。meta 值绝不做词素展开——polite_form 的助词尾（ます）若进
        token 键集，任何敬体回合都会假命中（走查实锤：のむ 经 のみます
        的 ます 键误命中「たべました」回合）。
    """
    token_keys = _ja_keys(item)
    phrases: set[str] = set()
    if isinstance(meta, dict):
        values = [meta.get(a) for a in ("reading", "polite_form")]
        values.extend(meta.get("accepted_forms") or [])
        for val in values:
            if val:
                v = re.sub(r"\s+", "", str(val))
                if v:
                    phrases.add(v)
                    phrases.add(_to_hiragana(v))
    return token_keys, phrases


# 兼容别名（既有测试/调用方语义：键集=token 键）
def _ja_item_keys(item: str, meta: dict | None) -> set[str]:
    return _ja_item_match_spec(item, meta)[0]


def normalize_spoken_text(text: str) -> str:
    """Normalize spoken text for vocabulary matching.

    Keeps matching tolerant to common ASR/spelling variants such as
    "P.E. teacher", "P. E. teacher" or "p. e. teacher" -> "pe teacher"
    while staying fully content-agnostic.
    """
    # Merge spaced dotted initials first ("P. E." -> "P.E."), otherwise the
    # later punctuation removal leaves "p e" behind and breaks matching.
    t = _collapse_dotted_initials(text).lower()
    # Remove punctuation characters that can split or decorate words.
    t = re.sub(r"[.,;:!?\"'’]", "", t)
    # Collapse whitespace.
    return re.sub(r"\s+", " ", t).strip()


def _collapse_dotted_initials(text: str) -> str:
    """Merge abbreviations whose initials are separated by dots and spaces.

    "P. E." / "P.E." / "p. e." all become "P.E."-style runs. Only letters
    directly attached to a dot are merged, so ordinary words and articles
    ("a", "I") are never affected.
    """
    prev = None
    while prev != text:
        prev = text
        text = re.sub(
            r"\b([A-Za-z])\.\s+([A-Za-z])(?=\.|\s|$)",
            r"\1.\2",
            text,
        )
    return text


def match_vocabulary(text: str, required_vocab: list[str]) -> list[str]:
    """
    Check which required vocabulary items appear in the student's text.

    - Multi-word phrases: substring match
    - Single words: word-boundary match (with common suffix tolerance)
    - Compound items ("option a/option b"): split by "/" and match alternatives

    Returns: list of matched vocabulary items (preserving order from required).
    """
    if not text or not required_vocab:
        return []

    text_lower = normalize_spoken_text(text)
    matched = []

    for word in required_vocab:
        word_lower = normalize_spoken_text(word)
        if not word_lower:
            continue

        # Handle compound items like "his/her" → match "his" OR "her"
        if "/" in word_lower:
            alternatives = [a.strip() for a in word_lower.split("/") if a.strip()]
            for alt in alternatives:
                if " " in alt:
                    if alt in text_lower:
                        matched.append(word)
                        break
                else:
                    pattern = r"\b" + re.escape(alt) + r"(?:s|es|ed|ing|ly)?\b"
                    if re.search(pattern, text_lower):
                        matched.append(word)
                        break
        elif " " in word_lower:
            # Multi-word phrase → substring match
            if word_lower in text_lower:
                matched.append(word)
        else:
            # Single word → word-boundary match
            pattern = r"\b" + re.escape(word_lower) + r"(?:s|es|ed|ing|ly)?\b"
            if re.search(pattern, text_lower):
                matched.append(word)

    return matched


class SessionMatcher:
    """
    Tracks cumulative vocabulary hits across all turns in a session.

    Usage:
        matcher = SessionMatcher(required_vocab)
        for each student turn:
            result = matcher.check_turn(text)
        # matcher.cumulative_vocab_hits has all unique hits so far

    #54 Phase 2: language="Japanese" switches to the (lemma,kana) 双端归一化
    branch（fugashi 缺装时 fail-open 退回整串匹配）；vocab_meta（单元平行
    字段）为词条提供 reading/polite_form/accepted_forms 附加键。英语路径
    与 #48/#46 时代逐字节一致（language 缺省 "English"）。
    """

    def __init__(self, required_vocab: list[str], language: str = "English",
                 vocab_meta: dict | None = None):
        self.required_vocab = required_vocab
        self.language = language
        self.vocab_meta = vocab_meta if isinstance(vocab_meta, dict) else {}
        self.cumulative_vocab_hits: set[str] = set()
        self.total_turns = 0
        self._is_ja = language in ("Japanese", "ja")
        # 日语词条匹配规格预计算一次（每回合只算转写侧，便宜得多）
        if self._is_ja:
            self._item_keys = {}
            self._item_phrases = {}
            for w in required_vocab:
                keys, phrases = _ja_item_match_spec(w, self.vocab_meta.get(w))
                self._item_keys[w] = keys
                self._item_phrases[w] = phrases

    def _match(self, text: str) -> list[str]:
        if self._is_ja:
            return self._match_ja(text)
        return match_vocabulary(text, self.required_vocab)

    def _match_ja(self, text: str) -> list[str]:
        """日语匹配，两档（#54 Phase 2，Phase 6 走查补短语级 meta 键）：

        - 分词可用（常态）：①词条 token 键集 ∩ 转写键集（无部分字误配）
          ②meta 短语键对原文子串判定（polite_form/accepted_forms 的
          活用形整串）③词条整串原文子串兜底（专名/长词）；
        - 分词不可用（fail-open）：token 键与短语键全部退化为子串判定
          ——粒度粗但活用形仍可命中，绝不因依赖问题打断课堂。"""
        tagger_on = _ja_tagger() is not None
        compact = re.sub(r"\s+", "", text or "")
        turn_keys = _ja_keys(text) if tagger_on else set()
        matched = []
        for word in self.required_vocab:
            keys = self._item_keys.get(word, set())
            phrases = self._item_phrases.get(word) or ()
            if tagger_on:
                if keys & turn_keys:
                    matched.append(word)
                    continue
                if compact and any(p and p in compact for p in phrases):
                    matched.append(word)
                    continue
                if word and word in (text or ""):
                    matched.append(word)
            else:
                if (any(k and k in compact for k in keys)
                        or any(p and p in compact for p in phrases)):
                    matched.append(word)
                elif word and word in (text or ""):
                    matched.append(word)
        return matched

    def check_turn(self, text: str) -> dict:
        """Check a single turn and update cumulative state."""
        self.total_turns += 1
        hits = self._match(text)
        self.cumulative_vocab_hits.update(hits)

        vocab_missed = sorted(
            set(self.required_vocab) - self.cumulative_vocab_hits,
            key=lambda w: self.required_vocab.index(w) if w in self.required_vocab else 999
        )

        return {
            "turn_vocab_hits": hits,
            "cumulative_vocab_hits": sorted(
                self.cumulative_vocab_hits,
                key=lambda w: self.required_vocab.index(w) if w in self.required_vocab else 999
            ),
            "cumulative_vocab_missed": vocab_missed,
            "accuracy": round(len(self.cumulative_vocab_hits) / len(self.required_vocab), 4)
                        if self.required_vocab else 0.0,
        }

    def get_final_report(self) -> dict:
        """Generate the end-of-session report. Pure computation, no LLM."""
        return {
            "accuracy": round(len(self.cumulative_vocab_hits) / len(self.required_vocab), 4)
                        if self.required_vocab else 0.0,
            "vocabulary_used": sorted(
                self.cumulative_vocab_hits,
                key=lambda w: self.required_vocab.index(w) if w in self.required_vocab else 999
            ),
            "vocabulary_missed": sorted(
                set(self.required_vocab) - self.cumulative_vocab_hits,
                key=lambda w: self.required_vocab.index(w) if w in self.required_vocab else 999
            ),
            "vocab_detail": [
                {"word": w, "hit": w in self.cumulative_vocab_hits}
                for w in self.required_vocab
            ],
            "total_turns": self.total_turns,
        }
