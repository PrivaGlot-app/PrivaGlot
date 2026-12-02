"""阿里云百炼（DashScope）供应商档案 —— #54 Phase 5 接入（2026-11-22）。

第三家厂商，日语期的语音供应链正解（R5 拍板全栈百炼）：
  - TTS qwen3-tts-flash：唯一稳定日语音色解（预置音色 ID=厂商侧固定身份，
    Cherry/Serena 两轮耳测通过；mimo 三路径全漂的对照结论见探针 1b/1c/1d）；
  - ASR qwen3-asr-flash：专用 ASR 唯一在役（#65 换枪 2026-11-28 +
    #67 摘除 omni 2026-11-30），零跨语言捕获（日 wrongLang 0/78＋英 0/34）；
  - LLM qwen3.8-flash：混合语言教学矩阵全过（探针 3a 12/12）。

与小米/智谱的形态差异：
  - Key 无前缀语义（单通道标准域名直连，同智谱形态）；
  - TTS 走原生端点（/api/v1/services/aigc/...）非 OpenAI 兼容形状 →
    协议族 tts_dashscope_native，base_url 与兼容通道不同源；
  - ASR 音频直传（无提示词；qwen3-asr-flash 校验型连 asr_options 都拒——
    #66），形状固化在段级 quirks；
  - 合规：官方明文 API 数据不用于训练（三厂商唯一）；零训练≠零留存。

实测事实全部来自 C:\\tool\\probes\\2026-11-18-54-multilang-probe\\（探针
1/1b/1c/1d/1e、3a、3b），改本档案前先读 REPORT。
"""
PROFILE = {
    "id": "dashscope",
    "display_name": "阿里云百炼",
    "short_name": "百炼",

    # Key 无前缀语义：单通道标准域名直连（同智谱形态，prefix 空 = 匹配任意）。
    # 工作区专属域名与本标准域名双通（探针实测），部署者需要工作区地址时用
    # ASR_BASE_URL/LLM_BASE_URL 逃生门（env 只留 Key，地址进档案）。
    "channels": [
        {"prefix": "", "label": "标准接入",
         "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1"},
    ],

    "signup_url": "https://bailian.console.aliyun.com/",
    "platform_url": "https://bailian.console.aliyun.com/",

    # 旧消费方兼容键（现役只读默认厂商 mimo；此处齐备以过档案契约）。
    "models": {
        "llm": "qwen3.8-flash",
        "asr": "qwen3-asr-flash",
        "tts": "qwen3-tts-flash",
    },

    # ------------------------------------------------------------------
    # LLM 模态说明书（v2）。OpenAI 兼容通道直连；混合语言教学矩阵
    # 12/12 全过（探针 3a），qwen3.8-flash 无已知 quirks。
    # ------------------------------------------------------------------
    "llm": {
        "protocol": "openai_chat",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "key_env": "DASHSCOPE_API_KEY",
        "models": [
            {"id": "qwen3.8-flash",
             "label": "Qwen3.8-Flash",
             "note": "适合中英日混合教学场景",
             "quirks": {}},
        ],
        "transient_retry": {"codes": [], "max_attempts": 1, "backoff_s": 3},
        "errors": {
            "404": "model_missing",
        },
        "no_key_hint": "⚠️ 还没有配置阿里云百炼的 API Key。网页端在模型配置页"
                       "填写，飞书端发「配置」选厂商（对应环境变量"
                       " DASHSCOPE_API_KEY）。",
    },

    # ------------------------------------------------------------------
    # TTS 模态说明书（v2）。原生端点协议族 dashscope_native（base_url 与
    # 兼容通道不同源——这是 #54 的唯一稳定日语音色解，预置音色 ID=
    # 厂商侧固定身份）。languages 填实测：日语音色两轮耳测通过（探针
    # 1/1e），开课闸凭本字段放行日语教材。
    # ------------------------------------------------------------------
    "tts": {
        "protocol": "dashscope_native",
        "base_url": "https://dashscope.aliyuncs.com/api/v1",
        "key_env": "DASHSCOPE_API_KEY",
        "models": [
            {"id": "qwen3-tts-flash",
             "label": "Qwen3-TTS-Flash",
             "note": "8 种预置音色，支持中英日朗读",
             # #62 11.5 模型级语言标注（可选字段；未标的模型回落厂商级）
             "languages": ["zh", "en", "ja"],
             "quirks": {}},
        ],
        "languages": ["zh", "en", "ja"],
        "quirks": {"audio": "url_download"},
        "voices": ["Cherry", "Serena", "Ethan", "Chelsie",
                   "Dylan", "Jada", "Sunny", "Aiden"],
        "default_voice": "Cherry",
        "default_teacher": "cherry",
        # 风格：qwen3-tts 无风格参数（探针 1 未测出旋钮）→ 不声明
        # style_render（引擎不读=风格忽略）；LLM 半边的措辞塑形照常生效。
        "transient_retry": {"codes": [], "max_attempts": 1, "backoff_s": 3},
        "errors": {
            "404": "model_missing",
        },
        "no_key_hint": "⚠️ 还没有配置阿里云百炼的 API Key。网页端在模型配置页"
                       "填写，飞书端发「配置」选厂商（对应环境变量"
                       " DASHSCOPE_API_KEY）。",
    },

    # ------------------------------------------------------------------
    # ASR 模态说明书（v2）。mimo_audio_chat 同族（D-C 2026-11-22 拍板）。
    # 唯一在役模型 qwen3-asr-flash（专用 ASR）＝#65 换枪（2026-11-28，
    # Stage3 探针 wrongLang 0/78 零跨语言捕获＋召回 0.91＋det 语种回报
    # 78/78）+ #67 摘除 omni（2026-11-30，英语面探针 PASS：wrongLang
    # 0/34、对照 4/4、规整化 A2/10+B1/3＝zhipu 档〔mimo 0/10+0/3 仍为
    # 保真金标准〕、det=en 34/34、延迟 0.85s；探针存档
    # C:\tool\probes\2026-11-30-67-asr-flash-english）。段级 quirks
    # 即音频直传形状：无提示词（omni 时代的 audio_prompt 随其摘除退役；
    # omni 无提示词会把音频当对话乱答＝2026-11-22 探活实测，史存
    # 引擎 docstring）、format=wav、不发 asr_options（校验型拒绝，#66）；
    # compatible 通道热词 extra_body 被静默忽略（探针 1d）＝无热词；
    # system 消息通道不支持（Stage3 A2/A3 全 400）。哨兵句残余音段切
    # 分病（きょうは→QWエイ）落日文可教学，教师纪律层兜底。
    # 探针存档 C:\tool\probes\2026-11-26-65-asr-crosslang。
    # ------------------------------------------------------------------
    "asr": {
        "protocol": "mimo_audio_chat",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "key_env": "DASHSCOPE_API_KEY",
        "models": [
            {"id": "qwen3-asr-flash",
             "label": "Qwen3-ASR-Flash",
             "note": "中英日识别稳定，极少把一种语言听成另一种",
             # #62 11.5 模型级语言标注（ASR 同标；闸 v2 双判据留档不施工）
             "languages": ["auto", "zh", "en", "ja"],
             "quirks": {}},
        ],
        "languages": ["auto", "zh", "en", "ja"],
        "quirks": {
            "input_audio_format": "wav",
            "asr_options": False,
        },
        "transient_retry": {"codes": [], "max_attempts": 1, "backoff_s": 3},
        "errors": {
            "404": "model_missing",
        },
        "no_key_hint": "⚠️ 还没有配置阿里云百炼的 API Key。网页端在模型配置页"
                       "填写，飞书端发「配置」选厂商（对应环境变量"
                       " DASHSCOPE_API_KEY）。",
    },

    # ------------------------------------------------------------------
    # 获取 Key 的引导素材（网页引导层 / 飞书引导卡 / 文档同步脚本共同渲染）。
    # 百炼的入口/政策会变——变了只改这里，然后跑 python setup/sync_guidance.py。
    # ------------------------------------------------------------------
    "guide": {
        "title_first": "🔑 先配一把阿里云百炼 API Key",
        "title_replace": "🔑 换一把阿里云百炼 API Key",
        "intro": "语音识别、对话、语音合成由阿里云百炼云端完成，所以需要一把 Key。",
        "preamble": ("需要**阿里云账号**并实名认证；百炼控制台开通「模型服务」"
                     "后才能调用。"),
        "steps": [
            "**打开百炼控制台** —— 用阿里云账号登录（没有就注册并实名）",
            "在「**API-KEY 管理**」里**创建 API Key**，名称随便填（如 PrivaGlot）",
            "复制整串 Key（**只显示这一次**）",
        ],
        "signup_label": "打开注册页",
        "input_placeholder": "在这里按 Ctrl+V 粘贴百炼 API Key",
        "topup_note": "余额不足时到 阿里云费用中心 在线充值即可。",
        "verify_busy": "正在验证…（会真调一次百炼接口，通常几秒钟）",
    },

    # ------------------------------------------------------------------
    # Key 验证失败时给非技术用户的中文说明（verify_key.py 渲染）。
    # ------------------------------------------------------------------
    "verify": {
        "bad_key": "API Key 无效或已失效（401）。请回百炼控制台重新创建一个 Key 再填一次。",
        "no_quota": ("账户余额/免费额度不足（402 或欠费）。到 阿里云费用中心 "
                     "确认余额，或在百炼控制台确认模型服务已开通。"),
        "forbidden": "这把 Key 没有该模型的调用权限（403）。请确认已在百炼开通对应模型服务。",
        "server_error": "百炼服务端错误（{code}）。稍后重试即可。",
        "no_network": "连不上百炼接口（{err}）。请检查网络或代理设置。",
        "prefix_hint": "百炼 Key 无前缀特征，请整串复制粘贴。",
    },
}
