"""vpn_guard.py — 呼叫 Anthropic API 前檢查 api.anthropic.com 可達性。

使用者靠 VPN 連外、常斷線：probe 用 stdlib urllib 打
https://api.anthropic.com/v1/models（不帶 key），HTTP 200 或 401 都算可達。
"""

import os
import threading
import time
import urllib.error
import urllib.request


class AnthropicRouteUnavailable(Exception):
    """Anthropic API 路由不可達（VPN 可能斷線）。"""


_lock = threading.Lock()
_last_result = None
_last_checked = 0.0


def reset_cache():
    """清除快取（測試用）。"""
    global _last_result, _last_checked
    with _lock:
        _last_result = None
        _last_checked = 0.0


def probe(timeout=None):
    """實際探測一次。200 / 401 都算可達（401 = 沒帶 key 但網路通）。"""
    host = os.getenv("ANTHROPIC_ROUTE_CHECK_HOST", "api.anthropic.com")
    path = os.getenv("ANTHROPIC_ROUTE_CHECK_PATH", "/v1/models")
    if timeout is None:
        timeout = float(os.getenv("ANTHROPIC_ROUTE_CHECK_TIMEOUT", "8"))
    url = f"https://{host}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as res:
            return getattr(res, "status", None) == 200
    except urllib.error.HTTPError as e:
        return e.code in (200, 401)
    except Exception:
        return False


def check_route(max_age=None):
    """帶快取的可達性檢查；max_age 秒內直接回快取結果。"""
    global _last_result, _last_checked
    if max_age is None:
        max_age = float(os.getenv("ANTHROPIC_ROUTE_CHECK_CACHE_SECONDS", "30"))
    with _lock:
        if _last_result is not None and (time.monotonic() - _last_checked) < max_age:
            return _last_result
    result = probe()
    with _lock:
        _last_result = result
        _last_checked = time.monotonic()
    return result


def is_route_check_enabled():
    """VPN 檢查總開關：ANTHROPIC_ROUTE_CHECK=1 才啟用（預設關閉，避免拖慢回應）。"""
    return os.getenv("ANTHROPIC_ROUTE_CHECK", "0") == "1"


def ensure_anthropic_route():
    """每次 API 呼叫前執行（不吃快取）；不可達就拋 AnthropicRouteUnavailable。

    ANTHROPIC_ROUTE_CHECK 未設為 1 時直接跳過，不做任何網路探測。
    """
    if not is_route_check_enabled():
        return
    if not check_route(max_age=0):
        raise AnthropicRouteUnavailable(
            "無法連線到 api.anthropic.com，VPN 可能已斷線。請手動開啟 VPN 後再試。"
        )


def start_route_monitor(on_change):
    """可選背景監控 thread（daemon）。

    每 ANTHROPIC_ROUTE_MONITOR_INTERVAL 秒探測一次，連續失敗達
    ANTHROPIC_ROUTE_MONITOR_FAIL_THRESHOLD 次時呼叫 on_change(False)，
    恢復時呼叫 on_change(True)。ANTHROPIC_ROUTE_MONITOR=1 才啟用（預設停用）。
    """
    if os.getenv("ANTHROPIC_ROUTE_MONITOR", "0") != "1":
        return None
    interval = float(os.getenv("ANTHROPIC_ROUTE_MONITOR_INTERVAL", "60"))
    threshold = int(os.getenv("ANTHROPIC_ROUTE_MONITOR_FAIL_THRESHOLD", "2"))

    def _run():
        consecutive_failures = 0
        down = False
        while True:
            ok = probe()
            if ok:
                if down:
                    down = False
                    try:
                        on_change(True)
                    except Exception:
                        pass
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                if not down and consecutive_failures >= threshold:
                    down = True
                    try:
                        on_change(False)
                    except Exception:
                        pass
            time.sleep(interval)

    thread = threading.Thread(target=_run, name="vpn-guard-monitor", daemon=True)
    thread.start()
    return thread
