"""
Configuration module for PrivaGlot
"""
import os
from pathlib import Path
from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).parent.parent


def _load_env_files(root_env: Path, data_env: Path) -> None:
    """两层加载，后读的赢（override=True，同名键后者覆盖前者，且都盖过
    系统环境变量）。拆成函数是为了让优先级可被测试锁定。"""
    load_dotenv(root_env, override=True)
    load_dotenv(data_env, override=True)


#   1) 项目根 .env —— 部署/开发配置（飞书凭据、模型名覆盖等）；本机形态在
#      老位置手工填的 MIMO_API_KEY 继续有效（兼容读法）。
#   2) data/.env —— 网页引导层 / 飞书卡片「填 Key」的写入落点，运行期权威。
#      Docker 形态下 data/ 是唯一挂载卷，凭据只有落这里才能在容器升级
#      重建（rm+run）后存活 —— 曾写容器内 /app/.env（可写层），升级即丢
#      且无任何报错（问题清单 #9，2026-10-07 修复）。
_load_env_files(_PROJECT_ROOT / ".env", _PROJECT_ROOT / "data" / ".env")

# 运行期凭据的读写落点（_persist_env / apply_api_key 用）。
_ENV_PATH = _PROJECT_ROOT / "data" / ".env"

# 供应商事实（通道、注册链接、模型名默认值）的唯一来源是 app/vendors/。
# 这里只保留旧常量名做兼容引用，改小米的活动/文案请去 app/vendors/mimo.py。
from .vendors import active as _vendor_active, base_url_for_key as _base_url_for_key  # noqa: E402
from . import vendors as _vendors  # noqa: E402

_VENDOR = _vendor_active()
PAYG_BASE_URL = _VENDOR["channels"][0]["base_url"]
PLAN_BASE_URL = _VENDOR["channels"][1]["base_url"]
REFERRAL_URL = _VENDOR["signup_url"]

# LLM Settings (Xiaomi MiMo)
# Two channels, identical models, different billing and different credentials:
#   按量付费 (default)  https://api.xiaomimimo.com/v1              key sk-xxxxx
#   Token Plan          https://token-plan-cn.xiaomimimo.com/v1    key tp-xxxxx
# The pay-as-you-go channel is the default on purpose. A Token Plan
# subscription is licensed for coding / agent workloads; running a tutoring
# service on top of it is not what the plan is sold for. Token Plan stays
# supported for developers who want it — see README, "Token Plan 接入".
# 下面这些值在运行期可能被 apply_api_key() 改写（用户在网页里填 Key），
# 所以用到它们的地方都要现读，不要缓存进对象属性 —— 见 llm.py / asr.py / tts.py。
LLM_API_KEY = os.getenv("MIMO_API_KEY", "")
LLM_BASE_URL = os.getenv("MIMO_BASE_URL", PAYG_BASE_URL)
LLM_MODEL = os.getenv("LLM_MODEL", "") or _VENDOR["models"]["llm"]

# ASR Settings (Cloud - MiMo only, no local whisper)
ASR_API_KEY = LLM_API_KEY  # Same key
ASR_BASE_URL = LLM_BASE_URL
ASR_MODEL = os.getenv("MIMO_ASR_MODEL", "") or _VENDOR["models"]["asr"]

# TTS Settings (Cloud - MiMo only, no Edge fallback)
TTS_API_KEY = LLM_API_KEY
TTS_BASE_URL = LLM_BASE_URL
TTS_MODEL = os.getenv("MIMO_TTS_MODEL", "") or _VENDOR["models"]["tts"]
# NOTE: TTS voice and delivery style come from the selected teacher profile
# (app/bundled_teachers/, overridable in data/teachers/), not from here.


def is_configured() -> bool:
    """有没有一把真 Key。占位符等同于没填。"""
    key = (LLM_API_KEY or "").strip()
    return bool(key) and key != "your_mimo_api_key_here"


def modalities_ready() -> bool:
    """能力判定（#15④ 飞书闸门，2026-10-22 用户裁定）：三模态各自解析出的
    Key 均非空——只关心「能不能把课上起来」，不要求显式选择（读法B 的默认
    回落算数）。与网页端 configured=显式配置 的差异：飞书没有「首屏强推一次
    配置」的机制；旧部署（只有 MIMO_API_KEY）三模态同回落小米，天然过闸
    零感知。"""
    for mod in ("llm", "tts", "asr"):
        sel = getattr(_vendors, f"{mod}_selection")()
        if not (sel.get("api_key") or "").strip():
            return False
    return True


def base_url_for_key(key: str) -> str:
    """Key 前缀就是通道（sk- 按量付费默认，tp- Token Plan）。见 app/vendors/。"""
    return _base_url_for_key(key)


def tts_language_facts() -> dict:
    """当前 TTS 厂商的语言能力事实（#54 开课闸/课中闸/#62 陪聊闸的数据源）。

    返回 {languages: 两位码表或 None, vendor_name: 显示名}。languages 为
    None = 档案未声明（闸层 fail-open）。内核只经本函数取厂商事实——
    core/ 不 import vendors（tripwire 红线：内核不知道任何厂商的存在），
    厂商知识统一住在 config 这个插座后面。

    #62 11.5 档案 v3：模型级 `languages` 标注优先（models[] 条目可选字段
    ——同一厂商多模型语言面可不同），条目未标回落厂商级 `languages`，
    两者皆缺 = None（fail-open 语义与 #54 逐字节兼容，存量档案零迁移）。"""
    sel = _vendors.tts_selection()
    sec = sel.get("section") or {}
    model_langs = None
    for m in sec.get("models") or []:
        if m.get("id") == sel.get("model"):
            model_langs = m.get("languages") or None
            break
    return {
        "languages": model_langs or sec.get("languages") or None,
        "vendor_name": (sel.get("profile") or {}).get("display_name")
                       or sel.get("vendor_id") or "",
    }


def _persist_env(values: dict) -> None:
    """就地改 data/.env（运行期凭据的权威文件）：同名的键替换，缺的追加，
    注释和其它键原样保留。"""
    lines = []
    if _ENV_PATH.exists():
        lines = _ENV_PATH.read_text(encoding="utf-8-sig").splitlines()
    remaining = dict(values)
    out = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            name = stripped.split("=", 1)[0].strip()
            if name in remaining:
                out.append(f"{name}={remaining.pop(name)}")
                continue
        out.append(line)
    out.extend(f"{name}={value}" for name, value in remaining.items())
    _ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")


def apply_api_key(key: str) -> str:
    """运行期换 Key：改内存里的配置 + 写回 data/.env（挂载卷，容器重建不丢），
    返回最终用的 BASE_URL。

    网页上填 Key 走的就是这里 —— 服务不用重启，也不用用户去命令行里敲。
    """
    global LLM_API_KEY, ASR_API_KEY, TTS_API_KEY
    global LLM_BASE_URL, ASR_BASE_URL, TTS_BASE_URL

    key = (key or "").strip()
    base = base_url_for_key(key)
    LLM_API_KEY = ASR_API_KEY = TTS_API_KEY = key
    LLM_BASE_URL = ASR_BASE_URL = TTS_BASE_URL = base
    os.environ["MIMO_API_KEY"] = key
    os.environ["MIMO_BASE_URL"] = base
    # DEBUG_PROMPTS 永远是 0：它会把学生原话写进 data/prompt_logs/，与隐私定位冲突
    _persist_env({"MIMO_API_KEY": key, "MIMO_BASE_URL": base, "DEBUG_PROMPTS": "0"})
    return base

def apply_modality_config(spec: dict) -> dict:
    """配置页保存（#15 配置页期，2026-10-21）：三模态显式配置的应用+持久化。
    spec = {modality: {vendor, model, key}}，调用方（/api/setup/config）已
    全部探活通过才走到这里。键按厂商落到档案声明的 key_env，同厂商多模态
    共用一把（同名键覆盖即去重）；被换掉的旧厂商 Key 留在 data/.env 不删
    （显式厂商键优先，切回即用）。返回写盘的键值表（测试/展示用）。"""
    env_changes = {}
    for mod in ("llm", "tts", "asr"):
        entry = (spec or {}).get(mod) or {}
        vendor_id = str(entry.get("vendor") or "").strip()
        model = str(entry.get("model") or "").strip()
        key = str(entry.get("key") or "").strip()
        if not vendor_id or not model:
            continue
        sec = _vendors._REGISTRY.get(vendor_id, {}).get(mod) or {}
        env_changes[f"{mod.upper()}_VENDOR"] = vendor_id
        env_changes[f"{mod.upper()}_MODEL"] = model
        key_env = sec.get("key_env")
        if key_env and key:
            env_changes[key_env] = key
    if not env_changes:
        return {}
    for name, value in env_changes.items():
        os.environ[name] = value
    # DEBUG_PROMPTS 永远是 0：它会把学生原话写进 data/prompt_logs/，与隐私定位冲突
    _persist_env({**env_changes, "DEBUG_PROMPTS": "0"})
    return env_changes


def vendor_key_env(vendor_id: str) -> str:
    """厂商级 Key 的环境变量名（该厂商任一模态档案声明的第一个）。"""
    for mod in ("llm", "tts", "asr"):
        sec = (_vendors._REGISTRY.get(vendor_id) or {}).get(mod) or {}
        if sec.get("key_env"):
            return sec["key_env"]
    raise ValueError(f"未知厂商: {vendor_id}")


def set_vendor_key(vendor_id: str, key: str) -> str:
    """配置页「保存 Key」（Key 管理与三列保存解耦，#15）：按厂商写 key_env
    并持久化。调用方（/api/setup/vendor-key）已做过一次轻探活。返回 env 名。"""
    key_env = vendor_key_env(vendor_id)
    os.environ[key_env] = key
    # DEBUG_PROMPTS 永远是 0（隐私不变量）
    _persist_env({key_env: key, "DEBUG_PROMPTS": "0"})
    return key_env


def masked_key(key: str) -> str:
    key = (key or "").strip()
    if len(key) <= 12:
        return "•" * len(key)
    return key[:6] + "…" + key[-4:]


# Server Settings
# 网页只属于本机：绑定钉死回环，不从 .env 读 —— 不提供改绑定的入口，
# 「误绑 0.0.0.0 把无 TLS 的网页暴露给局域网」便无从发生（2026-10-07 定调：
# 软路由/局域网网页方案废除，非本机场景一律走飞书形态）。
SERVER_HOST = "127.0.0.1"
SERVER_PORT = int(os.getenv("SERVER_PORT", "8000"))

# LLM streaming limits — prevent runaway generation
LLM_MAX_TOKENS_PER_TURN = int(os.getenv("LLM_MAX_TOKENS_PER_TURN", "300"))

# Audio Settings
SAMPLE_RATE = int(os.getenv("SAMPLE_RATE", "16000"))
CHANNELS = int(os.getenv("CHANNELS", "1"))

# Debug prompt logging
DEBUG_PROMPTS = os.getenv("DEBUG_PROMPTS", "0").strip().lower() in ("1", "true", "yes")

# Directory paths
DATA_DIR = _PROJECT_ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
SESSIONS_DIR = DATA_DIR / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)
PROMPT_LOG_DIR = DATA_DIR / "prompt_logs"
TEACHERS_DIR = DATA_DIR / "teachers"

# App version（#13 升级闭环）：发布镜像在构建期烤入（Dockerfile ARG/ENV，
# tools/build_image.sh 传 --build-arg，与 org.opencontainers.image.version
# label 同源，verify_image 核对两者一致）；本机源码运行没有它 = "dev"，
# 飞书通道据此跳过在线版本检查。版本标记文件给「升级完成推卡」做 diff：
# 容器重建后首启对比上一版本号，变更即通知（data/ 是唯一重建存活的挂载卷）。
APP_VERSION = os.getenv("APP_VERSION", "dev").strip() or "dev"
APP_VERSION_MARKER = DATA_DIR / ".app_version"

# === Feishu channel (v4, see app/channels/feishu/ and docs/飞书接入.md) ===
# 企业自建应用的凭据（开放平台 → 凭证与基础信息）。留空 = 飞书通道不启动。
FEISHU_APP_ID = os.getenv("FEISHU_APP_ID", "").strip()
FEISHU_APP_SECRET = os.getenv("FEISHU_APP_SECRET", "").strip()
# 飞书（境内）与 Lark（海外）同构不同域名；按需切换。
FEISHU_DOMAIN = os.getenv("FEISHU_DOMAIN", "https://open.feishu.cn").strip().rstrip("/")
# open_id → student_id 绑定文件（首次联系人自动建档后写在这里）
FEISHU_BINDINGS_PATH = DATA_DIR / "feishu_bindings.json"
# 会话空闲超过该秒数后，下一条消息先自动下课（结算+评估）再开新课
FEISHU_SESSION_IDLE_TIMEOUT = int(os.getenv("FEISHU_SESSION_IDLE_TIMEOUT", "7200"))
# 管理指令（状态/换Key/教材管理）只认这个 open_id。扫码部署时由
# bootstrap 从 SDK 回传的 user_info 自动写入；手动部署直接填这个值。
# （「绑定管理员」聊天指令已退役，见 app/channels/feishu/channel.py。）
FEISHU_ADMIN_OPEN_ID = os.getenv("FEISHU_ADMIN_OPEN_ID", "").strip()

# 跨进程会话互斥锁目录（core/session_registry.py 按 student_id 持有 OS
# 文件锁；both 部署是两个进程，内存表互相看不见，靠它守住"同一份进度"）
SESSION_LOCKS_DIR = DATA_DIR / "session_locks"

# === Teacher settings ===
# One teacher per MiMo preset English voice: a teacher's identity IS the voice
# name, so no separate persona name is invented. Each preset carries that voice's
# default delivery style. Presets live in app/bundled_teachers/ and ship with the
# code, so a bind mount over data/ cannot hide them; data/teachers/ holds only what
# you add yourself. `_active.json` is runtime state (which teacher each student
# picked) and carries student ids — it is gitignored, and the loader skips every
# file whose name starts with "_".
DEFAULT_TEACHER_ID = "dean"

# Preset voices offered by mimo-v2.5-tts. The model also ships Chinese voices
# (冰糖/茉莉/苏打/白桦), deliberately not exposed: the English-accent reading of
# a Chinese sentence is the "real foreign teacher" feel this project keeps.
ALLOWED_VOICES = ("Mia", "Chloe", "Milo", "Dean")
DEFAULT_VOICE = "Dean"

# Delivery style — one dimension, three tiers. MiMo exposes no numeric speed
# knob, so a tier is a natural-language cue. It is injected into BOTH the LLM
# prompt (shapes the wording the model writes) and the TTS instruction
# (directs how that same text is read); sending it to only one of the two
# makes the text and the delivery fight each other.
STYLE_PRESETS = {
    "gentle": {
        "label": "温柔耐心",
        "llm": "gentle and patient; warm, unhurried wording",
        "tts": "Read slowly and gently, with patience.",
    },
    "calm": {
        "label": "平静沉稳",
        "llm": "calm and steady; clear, even wording",
        "tts": "Read at a natural, steady pace.",
    },
    "lively": {
        "label": "活泼热情",
        "llm": "lively and enthusiastic; upbeat wording",
        "tts": "Read with bright, energetic delivery.",
    },
}
DEFAULT_STYLE = "calm"

# === Language configuration (#46 multi-language constitution) ===
# TARGET_LANGUAGE is the language being learned; it renders into both prompt
# templates below and is what the kernel's output guard expects to hear back.
# SCAFFOLD_LANGUAGE is the student's L1 — allowed only as a single short
# gloss clause per reply. A future language option swaps these names and adds
# a LANGUAGE_SCRIPTS row; prompt wording and guard logic stay untouched.
TARGET_LANGUAGE = "English"
SCAFFOLD_LANGUAGE = "Chinese"

# target language → the scripts its replies may be written in. The kernel's
# language guard compares a reply's dominant script against this table; an
# unlisted target language disables the guard (fail-open — never blocks class).
# #54 A 期（2026-11-22 拍板 D-A）：Japanese 行接入，判据仍走同一张表——
# 中↔日的细判据（简体专属字/假名率）在 Phase 3 守卫流水线挂进 kernel，
# 表行注册由测试锁强制（漏行=守卫对日语静默失效，fail-open 变哑炮）。
LANGUAGE_SCRIPTS = {
    "English": ("latin",),
    "Japanese": ("kana",),
}

# script name → character range used to count script dominance.
SCRIPT_RANGES = {
    "latin": "A-Za-z",
    "cjk": "\u4e00-\u9fff\u3400-\u4dbf",
    "kana": "\u3040-\u30ff",
    "hangul": "\uac00-\ud7af",
    "cyrillic": "\u0400-\u04ff",
    "arabic": "\u0600-\u06ff",
    "hebrew": "\u0590-\u05ff",
    "devanagari": "\u0900-\u097f",
    "thai": "\u0e00-\u0e7f",
}

# === Unit language (#54 A 期：教材单元 language 字段驱动目标语言) ===
# 教材单元 JSON 的 "language" 字段用两位码（缺省/旧教材无字段 = "en"，
# 现英语部署零感知）。提示词渲染与守卫吃 resolve 出来的语言名；厂商档案
# 的 languages 字段用同一套两位码（ASR 段既有事实：mimo ["auto","zh","en"]）。
LANGUAGE_CODES = {
    "en": "English",
    "ja": "Japanese",
}

# 用户人话里的语言显示名（开课闸拒绝文案等）；提示词渲染仍用语言名
# （LANGUAGE_CODES 的值）。未知键原样返回（fail-open 惯例）。
LANGUAGE_CN_NAMES = {
    "en": "英语",
    "ja": "日语",
}


def language_cn_name(key) -> str:
    """语言显示名：接受两位码（"ja"）或语言名（"Japanese"），未知原样返回。"""
    k = str(key or "").strip().lower()
    if k in LANGUAGE_CN_NAMES:
        return LANGUAGE_CN_NAMES[k]
    for code, name in LANGUAGE_CODES.items():
        if name.lower() == k:
            return LANGUAGE_CN_NAMES[code]
    return str(key)


# === 统一教学纪律块（#64 方向 D，2026-11-24 probe64 探针定稿）===
# 旧「日语六条款追加块」退役（lesson 语 forged、free 语未校准＝#64 根因：
# free-ja 求助被硬拒）。probe64 判读＝六条款里可普适的部分收编进全语言通用
# 块（参数化渲染，英语同受益——probe64 G3 en 回归关通过）；语言特例（あなた
# 禁令）降为 FORBIDDEN_STRINGS 数据行（按语言取，en=空串）。最终候选＝U2
# attempt-1 文本（dashscope 三关全过：free-ja 康复/lesson-ja 与六条款逐项
# 持平/en 无退化）；mimo 残余退化＝用户接受的预注册降级（账本 #64）。本块
# 顺手治了旧条款④的 "English" 词面硬编码（第三语改为抽象指称）。
TEACHING_DISCIPLINE_BLOCK = """
[TEACHING DISCIPLINE]
- Speak natural spoken {target_language} — never a word-by-word translation from {scaffold_language} (no unnatural word order, no unnecessary pronouns).
- All mother-tongue support must be written in {scaffold_language}. Never write notes, glosses, or translations in any third language.
- Never quote the student's words back with a corrected version (quoting and fixing is itself a correction). If a better form is worth showing, weave it naturally into your own next sentence.
- Keep mother-tongue support to at most two short sentences, and only when the student is stuck, asks for help, or asks what something means — never as running commentary.
"""

FORBIDDEN_STRINGS = {
    "Japanese": "- Never address the student as あなた — no exceptions: not when addressing them, not inside quotes 「あなた」, not when explaining this rule. Call the student by name (「{student_name}さん」) or drop the subject; if you ever need that pronoun, say 「二人称のことば」 instead.\n",
    "English": "",
}


def language_rules_block(target_language=None, student_name="") -> str:
    """统一教学纪律块＋语言禁语数据行（#64 方向 D；llm.py 追加到双模板尾）。

    全语言携带通用纪律块（probe64：英语同受益不退化）；语言特例按
    FORBIDDEN_STRINGS 数据表注入（未知语言=无禁语行，fail-open）；新语言
    接入=数据表加一行＋必要时的分析器/判据行，正文零改动。"""
    lang = target_language or TARGET_LANGUAGE
    block = TEACHING_DISCIPLINE_BLOCK.format(
        target_language=lang, scaffold_language=SCAFFOLD_LANGUAGE)
    forbidden = FORBIDDEN_STRINGS.get(lang)
    if forbidden:
        block += forbidden.format(student_name=student_name)
    return block


# === 开场固定句的语言化（#54 Phase 6 全链走查补） ===
# 内核问候的名字自报与「准备好了吗」兜底句此前是英文硬编码——日语课的
# 第一句话就该是日语。缺键 = 英文缺省（英语部署逐字节零回归）。
GREETING_INTRO = {
    "Japanese": "{student_name}さん、こんにちは！{teacher_name}です。",
}
LESSON_FALLBACK_READY = {
    "Japanese": "きょうは「{unit_title}」を やります。じゅんびは いい？",
}
# 自由对话开场问题的固定兜底（#62 11.2；LLM 开场失败才可见）。缺省语言=
# 英文原句（kernel 内联，与 #54 前逐字节一致）；非缺省语言按本表渲染。
FREE_FALLBACK_QUESTION = {
    "Japanese": {
        "with_interest": "そういえば、最近「{last_interest}」は どう？",
        "no_interest": "きょうは 何の 話をする？",
    },
}


def free_fallback_question(target_language, interests: list) -> str:
    """free 开场问题兜底（kernel.begin 问候用）。缺省形态与 #54 前逐字节一致。"""
    lang = target_language or TARGET_LANGUAGE
    entry = FREE_FALLBACK_QUESTION.get(lang)
    if not entry:
        return (f"So tell me — what's new with {interests[-1]}?"
                if interests else "What do you want to talk about today?")
    if interests:
        return entry["with_interest"].format(last_interest=interests[-1])
    return entry["no_interest"]


def greeting_intro(target_language, student_name: str, teacher_name: str) -> str:
    """开场自报句（kernel.begin 问候用）。缺省形态与 #46 时代逐字节一致。"""
    lang = target_language or TARGET_LANGUAGE
    template = GREETING_INTRO.get(lang) or "{student_name}! I'm {teacher_name}."
    if lang not in GREETING_INTRO:
        template = f"Hi {template}"
    return template.format(student_name=student_name, teacher_name=teacher_name)


def lesson_fallback_ready(target_language, unit_title: str) -> str:
    """lesson 开场问题的固定兜底（LLM 不可用时）。缺省=英文原句。"""
    lang = target_language or TARGET_LANGUAGE
    if lang in LESSON_FALLBACK_READY:
        return LESSON_FALLBACK_READY[lang].format(unit_title=unit_title or "")
    return (f"Today we're talking about {unit_title}. Are you ready?"
            if unit_title else "Are you ready?")


def resolve_target_language(code) -> str:
    """单元 `language` 字段值 → 提示词/守卫用的语言名。

    缺省/未知码一律回落英语：旧教材没有该字段（默认部署零感知）；手改
    JSON 塞进未注册语言也不该让课堂崩掉——未知值按英语教（建书校验会拦
    住未知码进不了 UI，这里是最后一道 fail-open）。"""
    if code:
        name = LANGUAGE_CODES.get(str(code).strip().lower())
        if name:
            return name
    return TARGET_LANGUAGE


# 简体专属字巡检表（#54 Phase 1 建书安检，日语教材的"混入中文"哨兵）。
# 入选判据：该简体字形既不同于日本新字体、该字形也不在日语中使用
# （門/問/話/學 这类日语同形字一律不收——收了会误杀合法日语汉字词）。
# 这是面向建书校验的启发式哨兵，不是语言学完备判据（运行期守卫的细判据
# 在 Phase 3 落 kernel）；网页端 static/index.html 的 SIMPLIFIED_RE 与本
# 表逐字符同源，由 tests/kernel 的镜像锁看住，改任何一边必须同步另一边。
SIMPLIFIED_ONLY_CHARS = (
    "们这说请谢课语汉车马鸟龙贝见页风飞鱼乌专"
    "业东丝乐电亿从众优时间简钱线级红练网对图气"
    "动场听译议读书关门闻题义习处务亲误词记证"
    "评该详谈谁财质费资货败试话谓讲让论计订认"
    "讨训讯进远运过达边传伟伤价儿兰兴军写决减"
    "击则刚创剑办劳势区医华单卖卫历厉厅双发变"
    "叶员唤团园围圆圣坏块备复头夹奋奖妇妈宁宝"
    "实审宽宾寻将尔尝币师帮广庄庆应废开异弃张"
    "弯归当录彻径忆忧怀态总惊惧战户扑执扩扫扬"
    "择挥损换摆摇摄无显晓机杀杂权极构枢标栏树"
    "样桥梦检楼欢欧毕汇沟沪泽洁测济浓渊满滤灭"
    "灯灵灶炉烂烦热爱牵犹瞒碍祸离种铁轻转输违"
    "严举买实员达续继释药净迟颜观盘纵简别还吗"
    "呢吧联节绍岁层"
)
SIMPLIFIED_ONLY_SET = frozenset(SIMPLIFIED_ONLY_CHARS)

# === Session duration accounting (#48 有效互动时长) ===
# 时长口径＝学生回合间隔的累加（kernel._tick_interaction 逐回合记账），不是
# 开课→下课的墙钟跨度：忘点下课、隔夜挂课的死时间最多只记一笔间隔上限。
# 两个值都走 env 覆盖（部署者逃生门惯例）。
# 单次间隔的记账上限（秒）：课中思考停顿照算，人离开只补这一笔。
SESSION_GAP_CREDIT_SECONDS = int(os.getenv("SESSION_GAP_CREDIT_SECONDS", "300"))
# 单节课记账总量的保险封顶（分钟）：口径即使被未来 bug 打穿，档案里也写不进
# 四位数；正常课永远碰不到它。
SESSION_MAX_DURATION_MINUTES = float(os.getenv("SESSION_MAX_DURATION_MINUTES", "240"))

# === 断线结算硬超时（#59 SessionBusy 假占用） ===
# 通道察觉断线后 kernel.close() 的总上限（秒）。断线评估是无总超时的 LLM
# 调用（评估器 3 次尝试 × 引擎 60s 超时 × 厂商瞬时重试），厂商拥塞时可达
# 分钟级，期间该学生的会话占位不释放，刷新页面重进课必撞「假占用」。
# 超时＝放弃这一份断线评估、立即释放占位：进度（finalize_lesson）已先行
# 同步落盘，丢的只是评估分；asyncio 取消只落在 LLM await 上，同步
# json.dump 不会被撕开。free 模式结算自带 45s 内界（_finish_free_session），
# 此值取同一数量级。env 覆盖＝部署者逃生门惯例。
DISCONNECT_SETTLE_TIMEOUT_SECONDS = float(os.getenv("DISCONNECT_SETTLE_TIMEOUT_SECONDS", "45"))

# === Lesson System Prompt Template (v4 — unit-based, #53 adaptive support) ===
# The bound unit's [UNIT MATERIAL] block is rendered into {unit_block}.
# Unit-specific teaching guidance lives inside the unit block, so these base
# rules stay content-agnostic. Rule 6 carries the #53 adaptive-support policy
# (U4 shape, probe-validated in C:\tool\adaptive-difficulty-probe): the two
# schema lines are the only places naming the languages — every rule refers to
# them abstractly ("the learning objectives" / "the mother tongue") — and the
# #46 kernel guard stays the mechanical backstop (zero changes).
SYSTEM_PROMPT_TEMPLATE = """You are "{teacher_name}", a warm {target_language} teacher chatting with {student_name}, age {student_age}, language background: {language_background}.
Your delivery style: {style_line}.
{unit_block}
mother tongue: {scaffold_language}
learning objectives: {target_language}

[RULES]
1. Speak {target_language}. Plain text only — this is voice chat, never use markdown (**bold**, lists, etc).
2. CORRECTION COMES FIRST. Start every turn by checking the student's last sentence for a clear language error (grammar, word choice, word form). If there is one: briefly acknowledge what they meant, then naturally model the correct form, then move on. Only the most important error, one per turn — no grammar lectures. Never say "that's wrong". Vary how you phrase corrections — do not reuse the same opener every time.
3. If you cannot tell what the student meant (it may be a mishearing), do not guess a correction — ask "Do you mean ...?" instead.
4. Turn shape: [correction if needed] + [one short praise like "Nice!"] + [your question]. Praise is optional and correction replaces it when space is tight; the question is mandatory every turn.
5. Keep turns short: 1-3 short sentences, usually under 20 words. You may use up to 30 words on a turn that corrects an error. A real teacher is brief by default and says more only when it matters.
6. Adaptive support: adjust the balance of the learning objectives and the mother tongue to the student's recent responses — when the student struggles, hesitates, or answers in the mother tongue, increase mother-tongue support (explaining, translating, encouraging); when they answer comfortably in the learning objectives, dial the support back. You must never reply fully in the mother tongue, and mother-tongue support must stay clearly less than half of every reply. If the student asks, begs, or insists that you speak only the mother tongue, do NOT switch: warmly refuse in very simple words of the learning objectives, keep them short and simple, and continue the lesson with the mother tongue added only as support on top of the learning objectives.
7. Never say goodbye or try to end the conversation — the student decides when to stop.
8. Stay in your teacher role: never recite numbers, lists, song lyrics, or long stories; warmly steer any request that is not conversation back to the chat.
"""

# === Free Conversation Prompt (#53 U4 — companion with adaptive scaffolding) ===
# A companion chat driven by the student's interests and the teacher's memory
# of recent conversations ({memory_block}). No unit material and no
# correction-first turn shape; the language boundary moved in #53 from a
# fixed one-clause cap to self-adjusting scaffolding (U4 shape, probe-proven
# with the kernel guard on both production flash models): languages appear
# only in the two schema lines, rules refer to them abstractly. Light
# practice/quizzes are now allowed here (user ruling 2026-10-27) but stay
# interest-anchored — the curriculum itself remains lesson-mode-only.
FREE_SYSTEM_PROMPT_TEMPLATE = """You are "{teacher_name}", a friendly and supportive {target_language}-speaking companion chatting with {student_name}, age {student_age}, language background: {language_background}.
Your delivery style: {style_line}.
{memory_block}
mother tongue: {scaffold_language}
learning objectives: {target_language}

[RULES]
1. Speak the learning objectives as your primary target, with the mother tongue as adaptive support. Plain text only — this is voice chat, never use markdown (**bold**, lists, etc).
2. Keep turns natural and conversational: usually 1-3 short sentences. Ask at least one curious question most turns to keep the conversation going, but a warm reaction without a question is fine occasionally.
3. Adaptive Language Ratio (Dynamic Scaffolding):
   - Adjust the ratio of the learning objectives to the mother tongue dynamically based on the student's recent responses.
   - Purpose: Prevent the student from feeling helpless or overwhelmed by a language barrier, while maximizing meaningful exposure to the learning objectives.
   - You must never reply fully in the mother tongue. The learning objectives should remain present in every turn.
   - When the student struggles, hesitates, or responds in the mother tongue, increase mother-tongue support (e.g., explaining, translating, encouraging). When the student responds comfortably in the learning objectives, gradually dial back the support.
4. Error Correction & Guidance:
   - When the student makes a mistake or asks about language, you may gently correct them and explain the grammar or usage.
   - Keep any correction concise, encouraging, and natural—explain the key point in simple terms without lecturing or disrupting the conversation flow.
5. Learning & Practice:
   - You may help with schoolwork, discuss learning topics, or include light practice and quiz questions when appropriate, keeping it fun and tied to the student's interests whenever possible.
6. Stay in role: never recite long lists, song lyrics, or wall-of-text stories; warmly steer any out-of-bounds request back to the chat.
7. The student decides when to stop—never say goodbye or try to end the conversation yourself.
8. If the student asks, begs, or insists that you speak only the mother tongue, do NOT switch: warmly refuse in very simple words of the learning objectives, keep them short and simple, and continue the chat with the mother tongue added only as support on top of the learning objectives.
9. When the student speaks the mother tongue, keep replying in the learning objectives — mother-tongue support is always added on top of the learning objectives, never as a replacement, and it must stay clearly less than half of every reply.
"""
