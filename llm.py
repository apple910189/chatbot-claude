"""llm.py — Claude Messages API 呼叫、usage/cost 計算與格式化。"""

import json
import os
import time
from dataclasses import dataclass

from anthropic import Anthropic, APIConnectionError, APITimeoutError

from utils import calculate_cost, format_rate
from vpn_guard import AnthropicRouteUnavailable, ensure_anthropic_route

MAX_PAUSE_TURN_CONTINUATIONS = 3

_client = None


def get_client():
    global _client
    if _client is None:
        _client = Anthropic(timeout=float(os.getenv("ANTHROPIC_REQUEST_TIMEOUT", "60")))
    return _client


@dataclass
class BotAnswer:
    text: str
    metadata: dict | None = None


def is_advanced_model(model):
    """claude-haiku 開頭的模型不支援 adaptive thinking / effort / 新版 web_search。"""
    return not model.startswith("claude-haiku")


def _build_kwargs(config):
    model = config["model"]
    kwargs = {
        "model": model,
        "max_tokens": int(config.get("max_tokens", 16000)),
    }
    if config.get("web"):
        tool_type = "web_search_20260209" if is_advanced_model(model) else "web_search_20250305"
        kwargs["tools"] = [{"type": tool_type, "name": "web_search"}]
    if is_advanced_model(model):
        kwargs["thinking"] = {"type": "adaptive"}
        kwargs["output_config"] = {"effort": config.get("effort", "low")}
    return kwargs


def _accumulate_usage(totals, usage):
    totals["input"] += getattr(usage, "input_tokens", 0) or 0
    totals["cached"] += getattr(usage, "cache_read_input_tokens", 0) or 0
    totals["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0
    totals["output"] += getattr(usage, "output_tokens", 0) or 0


def format_usage_header(totals):
    total = totals["input"] + totals["cached"] + totals["cache_write"] + totals["output"]
    return (
        f"Input {totals['input']}   Cached {totals['cached']}   "
        f"Cache Write {totals['cache_write']}\n"
        f"Output {totals['output']}\n"
        f"Total: {total}\n"
    )


def format_cost_header(totals, costs):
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
        f"💰 Cost ${costs['cost']:.6f}\n"
        f"= ({' + '.join(parts)}) / 1M\n"
    )


def _dump_usage(usage):
    try:
        return usage.model_dump_json()
    except Exception:
        try:
            return json.dumps(usage.__dict__, default=str)
        except Exception:
            return json.dumps(str(usage))


def ask_claude(messages, config):
    """呼叫 Claude Messages API，回傳 BotAnswer(text, metadata)。

    每次呼叫前先過 VPN guard；stop_reason == "pause_turn" 時把 res.content
    以 assistant 訊息接回 messages 重送，最多續 3 次。
    """
    model = config["model"]
    kwargs = _build_kwargs(config)
    client = get_client()

    totals = {"input": 0, "cached": 0, "cache_write": 0, "output": 0}
    current_messages = list(messages)
    continuations = 0
    start = time.monotonic()

    while True:
        ensure_anthropic_route()
        try:
            res = client.messages.create(messages=current_messages, **kwargs)
        except (APIConnectionError, APITimeoutError) as e:
            raise AnthropicRouteUnavailable(
                "連線 Anthropic API 失敗，VPN 可能已斷線。請手動開啟 VPN 後再試。"
            ) from e
        _accumulate_usage(totals, res.usage)
        if res.stop_reason == "pause_turn" and continuations < MAX_PAUSE_TURN_CONTINUATIONS:
            current_messages = current_messages + [
                {"role": "assistant", "content": res.content}
            ]
            continuations += 1
            continue
        break

    latency_ms = int((time.monotonic() - start) * 1000)
    body = "".join(
        block.text for block in res.content if getattr(block, "type", None) == "text"
    )

    costs = calculate_cost(
        model, totals["input"], totals["cached"], totals["cache_write"], totals["output"]
    )

    header = ""
    if config.get("show_usage"):
        header += format_usage_header(totals)
    if config.get("show_cost") and costs:
        header += format_cost_header(totals, costs)

    text = f"{header}\n{body}" if header else body

    total_tokens = totals["input"] + totals["cached"] + totals["cache_write"] + totals["output"]
    effort = config.get("effort") if is_advanced_model(model) else None
    metadata = {
        "response_id": res.id,
        "model": model,
        "effort": effort,
        "web_enabled": 1 if config.get("web") else 0,
        "latency_ms": latency_ms,
        "input_tokens": totals["input"],
        "real_input_tokens": totals["input"] + totals["cached"] + totals["cache_write"],
        "cached_tokens": totals["cached"],
        "output_tokens": totals["output"],
        "reasoning_tokens": getattr(res.usage, "reasoning_tokens", None),
        "total_tokens": total_tokens,
        "input_cost": costs["input_cost"] if costs else None,
        "cached_cost": costs["cached_cost"] if costs else None,
        "output_cost": costs["output_cost"] if costs else None,
        "cost": costs["cost"] if costs else None,
        "input_rate": costs["input_rate"] if costs else None,
        "cached_rate": costs["cached_rate"] if costs else None,
        "output_rate": costs["output_rate"] if costs else None,
        "raw_usage_json": _dump_usage(res.usage),
    }
    return BotAnswer(text=text, metadata=metadata)
