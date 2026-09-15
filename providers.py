"""providers.py — 多廠家模型註冊表：要新增、刪除或改價，只改這個檔案。

兩層結構：

- `PROVIDERS`：廠家。決定用哪個 SDK（`kind`）、打哪個 endpoint、讀哪個金鑰
  環境變數、計價幣別，以及「這家需不需要翻牆」。
- `MODELS`：模型。掛在某個廠家底下，帶短別名與每百萬 token 定價。

`kind` 只有兩種：`anthropic` 走官方 anthropic SDK；`openai` 走 openai SDK 的
chat.completions —— 中國幾家（DeepSeek、通義千問、Kimi、智譜、豆包）都提供
OpenAI 相容端點，所以共用同一條程式路徑，換的只有 base_url 跟金鑰。

⚠️ 定價會變，這裡的數字是寫入當下的公告價，不保證跟你的帳單一致（企業折扣、
限時優惠、階梯計價都不會反映在這）。要修正就直接改 `prices`；把某個模型的
`prices` 設成 None，回覆就只顯示 usage 不顯示金額。
"""

import difflib
import os
from dataclasses import dataclass

from dotenv import load_dotenv

# 金鑰是在呼叫時才讀的，所以這裡也要載一次 .env：
# providers 可能在 config 之前被 import（例如單獨跑測試）。
load_dotenv()

# 廠家。base_url = None 表示用該 SDK 的預設端點。
PROVIDERS = {
    "anthropic": {
        "label": "Anthropic",
        "kind": "anthropic",
        "base_url": None,
        "base_url_env": "ANTHROPIC_BASE_URL",
        "api_key_env": "ANTHROPIC_API_KEY",
        "currency": "USD",
        "needs_vpn": True,
        "note": "美國，中國需翻牆",
    },
    "openai": {
        "label": "OpenAI",
        "kind": "openai",
        "base_url": None,
        "base_url_env": "OPENAI_BASE_URL",
        "api_key_env": "OPENAI_API_KEY",
        "currency": "USD",
        "needs_vpn": True,
        "note": "美國，中國需翻牆",
        # gpt-5 系列只吃 max_completion_tokens，舊的 max_tokens 會被 400 擋掉。
        "max_tokens_param": "max_completion_tokens",
    },
    "deepseek": {
        "label": "DeepSeek 深度求索",
        "kind": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "base_url_env": "DEEPSEEK_BASE_URL",
        "api_key_env": "DEEPSEEK_API_KEY",
        # 官方英文文件的定價表以美金計，不是人民幣。
        "currency": "USD",
        "needs_vpn": False,
        "note": "中國直連",
        # DeepSeek 的內建網頁搜尋只存在於 Anthropic 相容端點。OpenAI 端點送
        # web_search 會被擋下（400 unknown variant `web_search`, expected
        # `function`），Responses 端點收下但實際不搜（官方文件寫明 Ignored）。
        # 所以 web=true 時整個請求改走 Anthropic 協定，其餘情況維持原路。
        "web_endpoint": {
            "kind": "anthropic",
            "base_url": "https://api.deepseek.com/anthropic",
        },
    },
    "qwen": {
        "label": "阿里通義千問",
        "kind": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "base_url_env": "DASHSCOPE_BASE_URL",
        "api_key_env": "DASHSCOPE_API_KEY",
        "currency": "CNY",
        "needs_vpn": False,
        "note": "中國直連（百煉 DashScope）",
    },
    "kimi": {
        "label": "月之暗面 Kimi",
        "kind": "openai",
        "base_url": "https://api.moonshot.cn/v1",
        "base_url_env": "MOONSHOT_BASE_URL",
        "api_key_env": "MOONSHOT_API_KEY",
        "currency": "CNY",
        "needs_vpn": False,
        "note": "中國直連",
    },
    "zhipu": {
        "label": "智譜 GLM",
        "kind": "openai",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "base_url_env": "ZHIPU_BASE_URL",
        "api_key_env": "ZHIPU_API_KEY",
        "currency": "CNY",
        "needs_vpn": False,
        "note": "中國直連",
    },
    "doubao": {
        "label": "字節豆包（火山方舟）",
        "kind": "openai",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "base_url_env": "ARK_BASE_URL",
        "api_key_env": "ARK_API_KEY",
        "currency": "CNY",
        "needs_vpn": False,
        "note": "中國直連",
    },
}

# 模型。key 是這個 bot 內部的名字，`api_model` 才是送給 API 的字串（兩者
# 通常一樣，但廠家改版時可以只改 api_model 不動使用者習慣的名字）。
#
# aliases：打字用的短名，/bot model <別名> 跟 {"model":"<別名>"} 都吃。
# prices：每百萬 token，幣別看廠家的 currency。cache_write 沒有就填 0。
# web / effort：這個模型支不支援「內建網頁搜尋」與「思考強度」參數。
MODELS = {
    # ---- Anthropic ----
    "claude-opus-4-8": {
        "provider": "anthropic",
        "label": "Claude Opus 4.8",
        "aliases": ("opus",),
        "prices": {"input": 5.00, "cached": 0.50, "cache_write": 6.25, "output": 25.00},
        "web_tool_type": "web_search_20260209",
        "effort": True,
    },
    "claude-sonnet-5": {
        "provider": "anthropic",
        "label": "Claude Sonnet 5",
        "aliases": ("sonnet",),
        "prices": {"input": 3.00, "cached": 0.30, "cache_write": 3.75, "output": 15.00},
        "web_tool_type": "web_search_20260209",
        "effort": True,
    },
    "claude-haiku-4-5": {
        "provider": "anthropic",
        "label": "Claude Haiku 4.5",
        "aliases": ("haiku",),
        "prices": {"input": 1.00, "cached": 0.10, "cache_write": 1.25, "output": 5.00},
        "web_tool_type": "web_search_20250305",
        "effort": False,
    },

    # ---- OpenAI ----
    "gpt-5.1": {
        "provider": "openai",
        "label": "GPT-5.1",
        "aliases": ("gpt", "gpt5"),
        "prices": {"input": 1.25, "cached": 0.125, "cache_write": 0, "output": 10.00},
        "effort": True,
    },
    "gpt-5-mini": {
        "provider": "openai",
        "label": "GPT-5 mini",
        "aliases": ("mini", "gpt5mini"),
        "prices": {"input": 0.25, "cached": 0.025, "cache_write": 0, "output": 2.00},
        "effort": True,
    },

    # ---- DeepSeek ----
    # 舊的 deepseek-chat / deepseek-reasoner 已經退役，打過去會被靜默對應到
    # deepseek-flash（回應的 model 欄位會寫實際模型）。這裡直接掛現役名稱。
    # 定價是尖峰時段的公告價；離峰（UTC 16:30–00:30）約為半價，所以顯示的
    # 金額是上限而不是精確值。
    "deepseek-flash": {
        "provider": "deepseek",
        "label": "DeepSeek Flash",
        "aliases": ("ds", "deepseek", "flash"),
        "prices": {"input": 0.30, "cached": 0.006, "cache_write": 0, "output": 1.20},
        "web_tool_type": "web_search_20250305",
        "effort": False,
    },
    "deepseek-v4-pro": {
        "provider": "deepseek",
        "label": "DeepSeek V4 Pro",
        "aliases": ("dspro", "v4pro"),
        "prices": {"input": 1.32, "cached": 0.044, "cache_write": 0, "output": 3.96},
        "web_tool_type": "web_search_20250305",
        "effort": False,
    },

    # ---- 通義千問 ----
    "qwen-max": {
        "provider": "qwen",
        "label": "通義千問 Max",
        "aliases": ("qwen", "qmax"),
        "prices": {"input": 2.40, "cached": 0.48, "cache_write": 0, "output": 9.60},
        "effort": False,
    },
    "qwen-plus": {
        "provider": "qwen",
        "label": "通義千問 Plus",
        "aliases": ("qplus",),
        "prices": {"input": 0.80, "cached": 0.16, "cache_write": 0, "output": 2.00},
        "effort": False,
    },

    # ---- 月之暗面 Kimi ----
    "kimi-k2-turbo-preview": {
        "provider": "kimi",
        "label": "Kimi K2 Turbo",
        "aliases": ("kimi", "k2"),
        "prices": {"input": 4.00, "cached": 1.00, "cache_write": 0, "output": 16.00},
        "effort": False,
    },

    # ---- 智譜 GLM ----
    "glm-4.6": {
        "provider": "zhipu",
        "label": "智譜 GLM-4.6",
        "aliases": ("glm",),
        "prices": {"input": 2.00, "cached": 0.40, "cache_write": 0, "output": 8.00},
        "effort": False,
    },

    # ---- 豆包 ----
    "doubao-seed-1-6-250615": {
        "provider": "doubao",
        "label": "豆包 Seed 1.6",
        "aliases": ("doubao", "seed"),
        "prices": {"input": 0.80, "cached": 0.16, "cache_write": 0, "output": 8.00},
        "effort": False,
    },
}

CURRENCY_SYMBOL = {"USD": "$", "CNY": "¥"}

DEFAULT_MAX_TOKENS = 16000


class UnknownModel(Exception):
    """使用者指定了註冊表裡沒有的模型。"""


class MissingCredential(Exception):
    """該廠家的 API 金鑰沒設。"""


def _alias_index():
    """別名 → 正式 key。key 本身、api_model、aliases 全部收進來，一律小寫。"""
    index = {}
    for key, model in MODELS.items():
        index[key.lower()] = key
        index[model.get("api_model", key).lower()] = key
        for alias in model.get("aliases", ()):
            index[alias.lower()] = key
    return index


ALIASES = _alias_index()


def resolve_model_key(name):
    """把使用者輸入的名字（正式 key 或短別名）解析成正式 key；認不出來回 None。"""
    if not name:
        return None
    return ALIASES.get(str(name).strip().lower())


def suggest_model(name):
    """名字打錯時猜使用者想要哪個模型；猜不到回 None。

    用途是把「打錯的模型名」跟「以 model 開頭的問題」分開：前者跟某個已知名稱
    很像（deepseek-flsh → deepseek-flash），後者不像任何模型名。
    """
    if not name:
        return None
    matches = difflib.get_close_matches(
        str(name).strip().lower(), list(ALIASES), n=1, cutoff=0.6
    )
    return ALIASES[matches[0]] if matches else None


def get_model(name):
    """回傳模型設定（多帶 key / api_model / provider_config）；認不出來拋 UnknownModel。"""
    key = resolve_model_key(name)
    if key is None:
        raise UnknownModel(
            f"不認得模型「{name}」。用 /bot models 看可用清單。"
        )
    model = dict(MODELS[key])
    model["key"] = key
    model["api_model"] = model.get("api_model", key)
    model["provider_config"] = PROVIDERS[model["provider"]]
    return model


def get_prices(name):
    """該模型每百萬 token 的定價 dict；模型不存在或沒定價回 None。"""
    key = resolve_model_key(name)
    if key is None:
        return None
    return MODELS[key].get("prices")


def get_currency(name):
    """該模型的計價幣別（USD / CNY）；模型不存在回 None。"""
    key = resolve_model_key(name)
    if key is None:
        return None
    return PROVIDERS[MODELS[key]["provider"]].get("currency", "USD")


def currency_symbol(currency):
    return CURRENCY_SYMBOL.get(currency, "$")


def get_api_key(provider_key):
    """讀廠家的金鑰環境變數；沒設回 None。"""
    env = PROVIDERS[provider_key].get("api_key_env")
    if not env:
        return None
    value = os.getenv(env)
    return value.strip() if value else None


def get_base_url(provider_key):
    """base_url：環境變數優先（方便換代理端點），否則用註冊表裡的預設。"""
    provider = PROVIDERS[provider_key]
    env = provider.get("base_url_env")
    if env:
        override = os.getenv(env)
        if override:
            return override.strip()
    return provider.get("base_url")


@dataclass
class WebRoute:
    """web=true 時這個請求該怎麼送。

    kind / base_url 可能跟廠家平常用的不一樣 —— DeepSeek 的搜尋只在 Anthropic
    相容端點上，所以同一個模型會因為開不開搜尋而走到兩個不同的協定與網址。
    client_key 是 client 快取的鍵，兩條路由各自持有一個 client。
    """
    kind: str
    base_url: str | None
    tool_type: str
    client_key: str


def supports_web(model):
    """這個模型有沒有廠家提供的內建網頁搜尋。"""
    return bool(model.get("web_tool_type"))


def web_route(model):
    """開啟 web 時要走的路由；模型不支援內建搜尋時回 None。

    大多數廠家（Anthropic）就在原本那條路徑上加一個 server tool；DeepSeek 要
    換端點與協定，靠廠家設定裡的 web_endpoint 描述。
    """
    tool_type = model.get("web_tool_type")
    if not tool_type:
        return None
    provider_key = model["provider"]
    provider = model["provider_config"]
    endpoint = provider.get("web_endpoint")
    if endpoint:
        return WebRoute(
            kind=endpoint["kind"],
            base_url=endpoint["base_url"],
            tool_type=tool_type,
            client_key=f"{provider_key}@web",
        )
    return WebRoute(
        kind=provider["kind"],
        base_url=get_base_url(provider_key),
        tool_type=tool_type,
        client_key=provider_key,
    )


def has_credentials(provider_key):
    return get_api_key(provider_key) is not None


def require_credentials(provider_key):
    """金鑰沒設就拋 MissingCredential，訊息直接可以回給使用者。"""
    if has_credentials(provider_key):
        return get_api_key(provider_key)
    provider = PROVIDERS[provider_key]
    raise MissingCredential(
        f"{provider['label']} 的金鑰沒設定："
        f"請在 .env 填入 {provider['api_key_env']} 後重啟 bot。"
    )


def models_by_provider():
    """[(provider_key, provider_config, [(model_key, model), ...]), ...]，依註冊表順序。"""
    grouped = []
    for provider_key, provider in PROVIDERS.items():
        entries = [(k, v) for k, v in MODELS.items() if v["provider"] == provider_key]
        if entries:
            grouped.append((provider_key, provider, entries))
    return grouped


def format_price_summary(model_key):
    """一行價格摘要：「¥2 / ¥3」= 輸入 / 輸出，每百萬 token。沒定價回「未定價」。"""
    model = MODELS.get(model_key)
    if not model:
        return "未定價"
    prices = model.get("prices")
    if not prices:
        return "未定價"
    symbol = currency_symbol(PROVIDERS[model["provider"]].get("currency", "USD"))
    return f"{symbol}{prices['input']:g} / {symbol}{prices['output']:g}"


def format_model_list(current=None):
    """/bot models 的內容：依廠家分組，標出目前使用中與沒設金鑰的廠家。"""
    current_key = resolve_model_key(current)
    lines = ["可用模型（* = 本對話目前使用）：", ""]
    for provider_key, provider, entries in models_by_provider():
        heading = f"【{provider['label']}】{provider.get('note', '')}".rstrip()
        if not has_credentials(provider_key):
            heading += f" ⚠️ 未設 {provider['api_key_env']}"
        lines.append(heading)
        for model_key, model in entries:
            marker = "*" if model_key == current_key else " "
            aliases = "、".join(model.get("aliases", ())) or "—"
            search = " 🔎" if model.get("web_tool_type") else ""
            lines.append(
                f"{marker} {model_key}（{aliases}）"
                f" {format_price_summary(model_key)} /百萬{search}"
            )
        lines.append("")
    lines.append("🔎 = 支援 {\"web\":true} 內建網頁搜尋")
    lines.append("切換本對話：/bot model deepseek-flash（或短別名 /bot model ds）")
    lines.append('只換這一則：/bot {"model":"ds"} 你的問題')
    return "\n".join(lines).strip()
