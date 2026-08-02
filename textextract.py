"""textextract.py — 從 text / attributedBody 精確取出訊息全文；/bot 前綴判斷。

attributedBody 是 NSAttributedString 的 typedstream blob，
一律用 typedstream 套件反序列化，不做 UTF-8 硬 decode。
"""

import typedstream


def decode_attributed_body(blob):
    """反序列化 attributedBody blob，取出第一個字串值（NSString / NSMutableString）。"""
    if not blob:
        return None
    try:
        ts = typedstream.unarchive_from_data(bytes(blob))
    except Exception:
        return None
    for obj in getattr(ts, "contents", []):
        value = getattr(obj, "value", None)
        if isinstance(value, str):
            return value
        inner = getattr(value, "string", None)
        if isinstance(inner, str):
            return inner
    # 套件回傳結構略有不同時，遞迴走訪找出第一個 str。
    return _find_first_string(ts)


def _find_first_string(obj, depth=0):
    if obj is None or depth > 10:
        return None
    if isinstance(obj, str):
        return obj
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return None
    if isinstance(obj, (list, tuple, set)):
        for item in obj:
            found = _find_first_string(item, depth + 1)
            if found is not None:
                return found
        return None
    for attr in ("string", "value", "values", "contents", "elements", "archived_object"):
        if hasattr(obj, attr):
            found = _find_first_string(getattr(obj, attr), depth + 1)
            if found is not None:
                return found
    return None


def extract_message_text(text, attributed_body):
    """text 欄位有值直接用；否則走 typedstream 解 attributedBody；都沒有回 None。"""
    if text:
        return text
    if attributed_body:
        return decode_attributed_body(attributed_body)
    return None


def extract_bot_prompt(msg):
    """判斷 /bot 觸發：回傳 prompt 字串；非 /bot 訊息回 None；單獨 /bot 回空字串（視為 help）。"""
    if not msg:
        return None
    stripped = msg.strip()
    if stripped == "/bot":
        return ""          # 視為 help
    if stripped.startswith("/bot "):
        return stripped[len("/bot "):].strip()
    return None
