"""
Session context — conversation state only, no curriculum mechanics, no
transport. Moved verbatim from app/websocket.py in the v4 kernel refactor
(the class was already transport-free; it now lives where it belongs).
"""
from datetime import datetime

from .. import config
from ..course_engine import course_engine
from ..matcher import SessionMatcher
from ..logging_config import log as logger


class SessionContext:
    """Per-connection state: mode, teacher, conversation history, vocab stats."""

    def __init__(self, student_profile_obj, teacher=None, style: str = None):
        self.student_profile = student_profile_obj
        self.conversation_history = []
        self.session_started_at = datetime.now()
        self.session_id = self.session_started_at.strftime("%Y%m%d_%H%M%S")

        # #48 effective-duration accounting: the session's duration is the sum
        # of gaps between student turns (each gap capped — see kernel's
        # _tick_interaction), NOT the start→end wall-clock span. Seeding
        # last_active_at with the start time lets the warm-up before the first
        # turn count too, within the cap.
        self.last_active_at = self.session_started_at
        self.effective_seconds = 0.0

        # Who teaches this session. The store holds every teacher; the session
        # binds one, exactly like the unit binding — never global state.
        self.teacher = teacher
        self.style = style or (teacher.style if teacher else config.DEFAULT_STYLE)

        # Session mode: "lesson" (unit-guided chat) or "free" (pure chat)
        self.mode = "lesson"
        self.session_ended = False

        # Target language this session teaches in. Default = the deployment
        # default (English); bind_unit() overwrites it from the bound unit's
        # `language` field (#54 A 期：单元字段驱动，单元缺字段=旧教材零感知)。
        # Free mode keeps the default — A 期自由对话固定英语，不挂语言闸。
        self.target_language = config.TARGET_LANGUAGE

        # Local vocabulary statistics (display/report only — drives nothing)
        self.session_matcher: SessionMatcher | None = None

        # The student's living material for the bound unit (the lesson
        # evaluator's last carry list). None = first session or stale
        # material: the full unit teaches.
        self.material: dict | None = None

        # Unit binding (lesson mode)
        self.textbook: str | None = None
        self.unit_id: str | None = None

    def bind_unit(self, textbook: str, unit_id: str):
        self.textbook = textbook
        self.unit_id = unit_id
        unit = course_engine.get_unit(textbook, unit_id)
        if unit:
            self.target_language = config.resolve_target_language(
                unit.get("language"))
        logger.info(f"[SESSION] Bound to: {textbook}/{unit_id} "
                    f"(target={self.target_language})")

    def set_free_language(self, code: str):
        """自由对话语言跟人走（#62 11.2）：begin 的 language 参数（两位码）
        决定本会话目标语言。会话级——**不回写档案**（陪聊选择防「上课切换↔
        陪聊切换」来回翻搅；档案写入口=建档/改档/开课自动登记三处）。"""
        self.target_language = config.resolve_target_language(code)
        logger.info(f"[SESSION] Free conversation target={self.target_language}")

    def bind_teacher(self, teacher, style: str = None):
        self.teacher = teacher
        self.style = style if style in config.STYLE_PRESETS else teacher.style
        logger.info(f"[SESSION] Teacher: {teacher.name} (voice={teacher.voice}, "
                    f"style={self.style})")

    def unit_vocabulary(self) -> list[str]:
        if self.material:
            return course_engine.material_vocabulary(
                self.textbook or "", self.unit_id or "", self.material)
        unit = course_engine.get_unit(self.textbook or "", self.unit_id or "")
        return list(unit.get("vocabulary", [])) if unit else []

    def init_matcher(self):
        """Initialize the vocabulary statistics tracker for this unit.

        #54 Phase 2：携带会话目标语言（日语分支走 (lemma,kana) 双端归一化）
        与单元的 vocab_meta 平行字段（reading/polite_form/accepted_forms
        作为词条附加匹配键；三键主数组不动）。"""
        vocab = self.unit_vocabulary()
        meta = None
        unit = course_engine.get_unit(self.textbook or "", self.unit_id or "")
        if unit and isinstance(unit.get("vocab_meta"), dict):
            meta = unit["vocab_meta"]
        self.session_matcher = SessionMatcher(required_vocab=vocab,
                                              language=self.target_language,
                                              vocab_meta=meta)
        logger.info(f"[MATCHER] Initialized: {len(vocab)} vocab "
                    f"(lang={self.target_language}"
                    f"{', meta' if meta else ''})")

    def unit_title(self) -> str:
        """Resolve this session's own unit binding — never global state."""
        if not self.textbook or not self.unit_id:
            return ""
        unit = course_engine.get_unit(self.textbook, self.unit_id)
        return (unit.get("title", "") or self.unit_id) if unit else ""
