"""llm.py — 多廠家 LLM 呼叫、usage/cost 計算與格式化。

分派規則看 `providers.py` 的 `kind`：

- `anthropic`：官方 anthropic SDK 的 Messages API。支援 adaptive thinking、
  effort、內建 web_search，以及 stop_reason == "pause_turn" 的續跑。
- `openai`：openai SDK 的 chat.completions。OpenAI 本家與中國幾家（DeepSeek、
  通義千問、Kimi、智譜、豆包）共用這條路徑，差別只在 base_url 與金鑰。

兩條路徑各自把 usage 正規化成同一份 totals（input 一律指「未命中快取的輸入」），
之後的計價、標頭、metadata 就完全共用。
"""

import json
import os
import time
from dataclasses import dataclass, field

import providers
from utils import calculate_cost, format_rate
from vpn_guard import AnthropicRouteUnavailable, ensure_anthropic_route

MAX_PAUSE_TURN_CONTINUATIONS = 3

_clients = {}


def _timeout():
    return float(os.getenv("ANTHROPIC_REQUEST_TIMEOUT", "60"))


def get_client(provider_key, route=None):
    """取得 client；有 route 時用 route 的協定與網址，並分開快取。

    同一個廠家可能同時存在兩條路由 —— DeepSeek 平常走 OpenAI 相容端點，開了
    搜尋就走 Anthropic 相容端點 —— 所以快取鍵是路由而不只是廠家。
    """
    cache_key = route.client_key if route else provider_key
    if cache_key not in _clients:
        provider = providers.PROVIDERS[provider_key]
        api_key = providers.require_credentials(provider_key)
        base_url = route.base_url if route else providers.get_base_url(provider_key)
        kind = route.kind if route else provider["kind"]
        if kind == "anthropic":
            from anthropic import Anthropic
            _clients[cache_key] = Anthropic(
                api_key=api_key, base_url=base_url, timeout=_timeout()
            )
        else:
            from openai import OpenAI
            _clients[cache_key] = OpenAI(
                api_key=api_key, base_url=base_url, timeout=_timeout()
            )
    return _clients[cache_key]


def reset_clients():
    """清掉 client 快取（測試用，或 .env 改了金鑰之後）。"""
    _clients.clear()


@dataclass
class BotAnswer:
    text: str
    metadata: dict | None = None


@dataclass
class RawResult:
    """兩條 provider 路徑正規化後的共同結果。"""
    response_id: str | None
    body: str
    totals: dict
    reasoning_tokens: int | None
    raw_usage: str
    notes: list = field(default_factory=list)
    web_search_requests: int = 0


def _empty_totals():
    return {"input": 0, "cached": 0, "cache_write": 0, "output": 0}


def _dump_usage(usage):
    for attempt in (
        lambda: usage.model_dump_json(),
        lambda: json.dumps(usage.__dict__, default=str),
    ):
        try:
            return attempt()
        except Exception:
            continue
    return json.dumps(str(usage))


def _status_error(model, exc):
    """把 401 / 403 翻成看得懂的中文；不需要特別處理就回 None（原樣往上拋）。

    Anthropic 在被封鎖的地區會回 403 "Request not allowed"，原始訊息完全看不出
    要做什麼，所以這裡直接把兩條出路寫出來：開 VPN，或換成中國直連的模型。
    """
    status = getattr(exc, "status_code", None)
    if status not in (401, 403):
        return None
    provider = model["provider_config"]
    if provider.get("needs_vpn"):
        return AnthropicRouteUnavailable(
            f"{provider['label']} 回 {status}：可能是沒開 VPN、所在地區被擋，"
            f"或 {provider['api_key_env']} 無效。\n"
            "開 VPN 後重試，或用「/bot model ds」換成中國直連的模型"
            "（/bot models 看清單，切換模型本身不需要連網）。"
        )
    return AnthropicRouteUnavailable(
        f"{provider['label']} 回 {status}：請檢查 {provider['api_key_env']} 是否正確、"
        "帳號是否有餘額或已開通該模型。"
    )


def _connection_error(model, exc):
    """把連線錯誤翻成使用者看得懂的中文；牆外廠家才提 VPN。"""
    provider = model["provider_config"]
    if provider.get("needs_vpn"):
        hint = "VPN 可能已斷線，請手動開啟 VPN 後再試。"
    else:
        hint = "請檢查網路或該廠家的服務狀態後再試。"
    return AnthropicRouteUnavailable(f"連線 {provider['label']} 失敗：{hint}")


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------

def _call_anthropic(model, messages, config, notes, route=None):
    kwargs = {
        "model": model["api_model"],
        "max_tokens": int(config.get("max_tokens", providers.DEFAULT_MAX_TOKENS)),
    }
    if route is not None:
        # tool 版本寫在模型設定裡，不再從 effort 旗標猜新舊世代。
        kwargs["tools"] = [{"type": route.tool_type, "name": "web_search"}]
    # thinking / output_config 是 Anthropic 專屬的。DeepSeek 的相容端點會收下
    # 並忽略，但沒必要送 —— 只有原生就是 Anthropic 的廠家才加。
    if model.get("effort") and model["provider_config"]["kind"] == "anthropic":
        kwargs["thinking"] = {"type": "adaptive"}
        kwargs["output_config"] = {"effort": config.get("effort", "low")}

    client = get_client(model["provider"], route)
    from anthropic import APIConnectionError, APIStatusError, APITimeoutError

    totals = _empty_totals()
    searches = 0
    current_messages = list(messages)
    continuations = 0
    while True:
        ensure_anthropic_route()
        try:
            res = client.messages.create(messages=current_messages, **kwargs)
        except (APIConnectionError, APITimeoutError) as e:
            raise _connection_error(model, e) from e
        except APIStatusError as e:
            friendly = _status_error(model, e)
            if friendly is not None:
                raise friendly from e
            raise
        usage = res.usage
        totals["input"] += getattr(usage, "input_tokens", 0) or 0
        totals["cached"] += getattr(usage, "cache_read_input_tokens", 0) or 0
        totals["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0
        totals["output"] += getattr(usage, "output_tokens", 0) or 0
        server_tool_use = getattr(usage, "server_tool_use", None)
        if server_tool_use is not None:
            searches += getattr(server_tool_use, "web_search_requests", 0) or 0
        if res.stop_reason == "pause_turn" and continuations < MAX_PAUSE_TURN_CONTINUATIONS:
            current_messages = current_messages + [
                {"role": "assistant", "content": res.content}
            ]
            continuations += 1
            continue
        break

    if res.stop_reason == "max_tokens":
        notes.append(f"max_tokens={kwargs['max_tokens']} 用完，回覆被截斷")

    body = "".join(
        block.text for block in res.content if getattr(block, "type", None) == "text"
    )
    return RawResult(
        response_id=res.id,
        body=body,
        totals=totals,
        reasoning_tokens=getattr(res.usage, "reasoning_tokens", None),
        raw_usage=_dump_usage(res.usage),
        notes=notes,
        web_search_requests=searches,
    )


# ---------------------------------------------------------------------------
# OpenAI 相容（OpenAI 本家 + DeepSeek / 通義千問 / Kimi / 智譜 / 豆包）
# ---------------------------------------------------------------------------

def _call_openai_compatible(model, messages, config, notes, route=None):
    provider = model["provider_config"]
    kwargs = {
        "model": model["api_model"],
        "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
    }
    # gpt-5 系列已經不收 max_tokens，只收 max_completion_tokens；其餘廠家相反。
    token_param = provider.get("max_tokens_param", "max_tokens")
    kwargs[token_param] = int(config.get("max_tokens", providers.DEFAULT_MAX_TOKENS))
    if model.get("effort"):
        kwargs["reasoning_effort"] = config.get("effort", "low")

    client = get_client(model["provider"], route)
    from openai import APIConnectionError, APIStatusError, APITimeoutError

    try:
        res = client.chat.completions.create(**kwargs)
    except (APIConnectionError, APITimeoutError) as e:
        raise _connection_error(model, e) from e
    except APIStatusError as e:
        friendly = _status_error(model, e)
        if friendly is not None:
            raise friendly from e
        raise

    usage = res.usage
    prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
    cached = 0
    details = getattr(usage, "prompt_tokens_details", None)
    if details is not None:
        cached = getattr(details, "cached_tokens", 0) or 0
    reasoning = None
    out_details = getattr(usage, "completion_tokens_details", None)
    if out_details is not None:
        reasoning = getattr(out_details, "reasoning_tokens", None)

    # OpenAI 的 prompt_tokens 含快取命中，Anthropic 的 input_tokens 不含。
    # 這裡一律扣掉，讓 totals["input"] 在兩條路徑意義一致（= 未命中的輸入）。
    totals = {
        "input": max(0, prompt_tokens - cached),
        "cached": cached,
        "cache_write": 0,
        "output": getattr(usage, "completion_tokens", 0) or 0,
    }

    choice = res.choices[0] if res.choices else None
    body = ""
    if choice is not None:
        body = getattr(choice.message, "content", None) or ""
        if getattr(choice, "finish_reason", None) == "length":
            notes.append(f"max_tokens={kwargs[token_param]} 用完，回覆被截斷")

    return RawResult(
        response_id=getattr(res, "id", None),
        body=body,
        totals=totals,
        reasoning_tokens=reasoning,
        raw_usage=_dump_usage(usage),
        notes=notes,
    )


# ---------------------------------------------------------------------------
# 標頭格式化
# ---------------------------------------------------------------------------

def format_model_header(model, notes, searches=0):
    line = f"🤖 {model['label']}（{model['key']} · {model['provider_config']['label']}）"
    if searches:
        line += f" · 🔎 搜尋 {searches} 次"
    if notes:
        line += " · " + "；".join(notes)
    return line + "\n"


def format_usage_header(totals):
    total = totals["input"] + totals["cached"] + totals["cache_write"] + totals["output"]
    return (
        f"Input {totals['input']}   Cached {totals['cached']}   "
        f"Cache Write {totals['cache_write']}\n"
        f"Output {totals['output']}\n"
        f"Total: {total}\n"
    )


def format_cost_header(totals, costs):
    symbol = providers.currency_symbol(costs.get("currency", "USD"))
    parts = [
        f"Input {totals['input']} * {format_rate(costs['input_rate'])}",
        f"Cached {totals['cached']} * {format_rate(costs['cached_rate'])}",
    ]
    if totals["cache_write"]:
        parts.append(
            f"Cache Write {totals['cache_write']} * {format_rate(costs['cache_write_rate'])}"
        )
    parts.append(f"Output {totals['output']} * {format_rate(costs['output_rate'])}")
    return (
        f"💰 Cost {symbol}{costs['cost']:.6f}\n"
        f"= ({' + '.join(parts)}) / 1M\n"
    )


# ---------------------------------------------------------------------------
# 對外入口
# ---------------------------------------------------------------------------

def ask_llm(messages, config):
    """依 config["model"] 決定廠家並呼叫，回傳 BotAnswer(text, metadata)。

    模型不在註冊表、或該廠家金鑰沒設，都會拋例外（訊息本身可直接回給使用者）。
    """
    model = providers.get_model(config.get("model"))

    notes = []
    route = None
    if config.get("web"):
        route = providers.web_route(model)
        if route is None:
            notes.append("此模型不支援內建網頁搜尋，已忽略 web")

    # 路由可能把協定整個換掉：DeepSeek 開了搜尋就從 OpenAI 相容端點改走
    # Anthropic 相容端點，所以這裡要看 route 而不是廠家平常的 kind。
    kind = route.kind if route is not None else model["provider_config"]["kind"]
    start = time.monotonic()
    if kind == "anthropic":
        result = _call_anthropic(model, messages, config, notes, route)
    else:
        result = _call_openai_compatible(model, messages, config, notes, route)
    latency_ms = int((time.monotonic() - start) * 1000)

    totals = result.totals
    costs = calculate_cost(
        model["key"], totals["input"], totals["cached"],
        totals["cache_write"], totals["output"],
    )

    header = ""
    if config.get("show_model", True):
        header += format_model_header(model, result.notes, result.web_search_requests)
    if config.get("show_usage"):
        header += format_usage_header(totals)
    if config.get("show_cost") and costs:
        header += format_cost_header(totals, costs)

    # 開了搜尋之後，思考與搜尋結果都吃 max_tokens，額度不夠時模型可能還沒寫到
    # 正文就被截斷 —— 這時回一片空白等於什麼都沒說，要講清楚發生什麼事。
    body = result.body
    if not body.strip():
        body = (
            "⚠️ 模型這次沒有輸出正文。"
            f"目前 max_tokens={config.get('max_tokens', providers.DEFAULT_MAX_TOKENS)}，"
            "開啟搜尋時思考與搜尋結果也會佔用這個額度。\n"
            '請加大後重試，例如：/bot {"web":true,"max_tokens":16000} 你的問題'
        )

    text = f"{header}\n{body}" if header else body

    total_tokens = totals["input"] + totals["cached"] + totals["cache_write"] + totals["output"]
    metadata = {
        "response_id": result.response_id,
        "provider": model["provider"],
        "model": model["key"],
        "effort": config.get("effort") if model.get("effort") else None,
        "web_enabled": 1 if route is not None else 0,
        "web_search_requests": result.web_search_requests,
        "latency_ms": latency_ms,
        "input_tokens": totals["input"],
        "real_input_tokens": totals["input"] + totals["cached"] + totals["cache_write"],
        "cached_tokens": totals["cached"],
        "output_tokens": totals["output"],
        "reasoning_tokens": result.reasoning_tokens,
        "total_tokens": total_tokens,
        "input_cost": costs["input_cost"] if costs else None,
        "cached_cost": costs["cached_cost"] if costs else None,
        "output_cost": costs["output_cost"] if costs else None,
        "cost": costs["cost"] if costs else None,
        "currency": costs["currency"] if costs else None,
        "input_rate": costs["input_rate"] if costs else None,
        "cached_rate": costs["cached_rate"] if costs else None,
        "output_rate": costs["output_rate"] if costs else None,
        "raw_usage_json": result.raw_usage,
    }
    return BotAnswer(text=text, metadata=metadata)


# 舊名字，保留給既有呼叫端。
ask_claude = ask_llm
