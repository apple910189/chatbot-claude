"""utils.py — log、chat alias、成本計算。"""

from datetime import datetime

from config import CHAT_ALIAS
from providers import get_currency, get_prices


def log(msg):
    """帶時間戳的 stdout log。"""
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def describe_exception_chain(exc, limit=5):
    """把例外連同 __cause__ / __context__ 鏈攤成一行，給 log 用。

    llm.py 會把 SDK 的連線錯誤翻成中文再 `raise ... from e`，翻譯後的訊息
    分不出超時、連線被拒還是 DNS 失敗；真正的原因在鏈的下游（SDK 例外，再
    往下是 httpx / socket 的 errno）。這裡把每一層的類別名與訊息都列出來。
    """
    parts = []
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen and len(parts) < limit:
        seen.add(id(cur))
        text = str(cur).strip()
        name = type(cur).__name__
        part = f"{name}: {text}" if text else name
        # httpx 的例外會再包一層同名同訊息的 httpcore 例外，連續重複就只留一個。
        if not parts or parts[-1] != part:
            parts.append(part)
        cur = cur.__cause__ or (None if cur.__suppress_context__ else cur.__context__)
    return " ← ".join(parts)


def normalize_identity(raw):
    """正規化用戶 ID：小寫、去空白；email 原樣保留，電話去掉空白/-/()。"""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if "@" in s:
        return s
    return s.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")


def resolve_chat_alias(display_name, chat_identifier=None):
    """依 CHAT_ALIAS 取得 chat 別名（沒有就回 None）。"""
    if display_name and display_name in CHAT_ALIAS:
        return CHAT_ALIAS[display_name]
    if chat_identifier and chat_identifier in CHAT_ALIAS:
        return CHAT_ALIAS[chat_identifier]
    return None


def format_rate(rate):
    """費率顯示時去掉尾端多餘的 0：1.00 -> 1、0.10 -> 0.1、6.25 -> 6.25。"""
    return f"{rate:g}"


def calculate_cost(model, input_tokens, cached_tokens, cache_write_tokens, output_tokens):
    """依 providers.MODELS 的定價計算各項成本。模型沒有定價時回 None。

    幣別跟著廠家走（Anthropic / OpenAI 是美金，中國幾家是人民幣），所以回傳值
    多帶一個 currency，讓上層知道該印 $ 還是 ¥。
    """
    prices = get_prices(model)
    if not prices:
        return None
    input_cost = input_tokens * prices["input"] / 1_000_000
    cached_cost = cached_tokens * prices["cached"] / 1_000_000
    cache_write_cost = cache_write_tokens * prices["cache_write"] / 1_000_000
    output_cost = output_tokens * prices["output"] / 1_000_000
    return {
        "input_cost": input_cost,
        "cached_cost": cached_cost,
        "cache_write_cost": cache_write_cost,
        "output_cost": output_cost,
        "cost": input_cost + cached_cost + cache_write_cost + output_cost,
        "currency": get_currency(model) or "USD",
        "input_rate": prices["input"],
        "cached_rate": prices["cached"],
        "cache_write_rate": prices["cache_write"],
        "output_rate": prices["output"],
    }
