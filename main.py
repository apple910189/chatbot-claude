"""main.py — 進入點：初始化、啟動 watcher、主處理迴圈、指令分派、回覆格式化。"""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime

import sender
import watcher
from config import (
    DEFAULT_CONFIG,
    SIGNUP_CODE,
    SIGNUP_REQUIRED_MESSAGE,
    SIGNUP_SUCCESS_MESSAGE,
    BOT_ACCOUNT,
)
from imessage_db import MessagesDatabaseAccessError, MessagesDB
from llm import BotAnswer, ask_claude
from store import Store
from textextract import extract_bot_prompt, extract_message_text
from utils import log, normalize_identity, resolve_chat_alias

# fallback 是防漏事件的保險網；閒置時每次醒來只做一次 ROWID 索引查詢，成本極低。
FALLBACK_TIMEOUT_SECONDS = float(os.getenv("WATCHER_FALLBACK_SECONDS", "10"))
MAX_REPLY_LENGTH = 15000

CONVERSATION_COMMANDS = {
    "new":     {"new", "新增"},
    "list":    {"list", "ls", "列表", "清單"},
    "use":     {"use", "select", "switch", "選擇", "切換"},
    "delete":  {"delete", "del", "rm", "刪除"},
    "rename":  {"rename", "改名"},
    "current": {"current", "目前", "當前"},
    "help":    {"help", "commands", "指令"},
}

_ALIAS_TO_COMMAND = {
    alias: name
    for name, aliases in CONVERSATION_COMMANDS.items()
    for alias in aliases
}

HELP_TEXT = """指令說明：
/bot new [名稱] — 新增並切換對話
/bot list — 列出對話清單
/bot use <id> — 切換對話
/bot delete <id> — 刪除對話
/bot rename <id> <新名稱> — 對話改名（/bot 改名 <新名稱> 改當前對話）
/bot current — 顯示目前對話
/bot help — 顯示本說明
/bot <問題> — 向 Claude 提問
行內設定：/bot {"model":"claude-sonnet-5","web":true,"history":0} <問題>
可用設定鍵：model、web、effort、show_usage、show_cost、max_tokens、history"""


# ---------------------------------------------------------------------------
# prompt 解析
# ---------------------------------------------------------------------------

def parse_prompt_v2(prompt):
    """解析行內語法，回傳 (乾淨 prompt, 合併後 config)。

    1. 第一個 {...} 若是合法 JSON dict，與 DEFAULT_CONFIG 合併（user 優先）並移除；
       解析失敗就原樣保留當普通文字。
    2. 含 --- 時，只保留第一個 --- 之後的文字。
    """
    config = dict(DEFAULT_CONFIG)
    text = prompt or ""
    idx = text.find("{")
    if idx != -1:
        try:
            obj, end = json.JSONDecoder().raw_decode(text[idx:])
        except json.JSONDecodeError:
            obj = None
            end = 0
        if isinstance(obj, dict):
            config.update(obj)
            text = (text[:idx] + text[idx + end:]).strip()
    if "---" in text:
        text = text.split("---", 1)[1].strip()
    return text, config


def _is_int(token):
    try:
        int(token)
        return True
    except (TypeError, ValueError):
        return False


def parse_command(prompt):
    """判斷是否為對話管理指令。回傳 (指令名, 參數 dict)；不是指令回 None。

    歧義保護：
    - 帶 / 前綴（如 /bot /use 3）無條件視為指令。
    - list / current / help 後面不能再有其他文字。
    - use / delete 第一個參數必須是整數 id。
    - rename 格式須為 <id> <新名稱>；中文別名「改名」後面有文字即可（改當前對話）。
    """
    stripped = (prompt or "").strip()
    if stripped == "":
        return ("help", {})   # 單獨 /bot 視為 help
    parts = stripped.split(None, 1)
    raw_token = parts[0]
    rest = parts[1].strip() if len(parts) > 1 else ""
    forced = raw_token.startswith("/")
    token = raw_token.lstrip("/")
    command = _ALIAS_TO_COMMAND.get(token.lower())
    if command is None:
        return None

    if command in ("list", "current", "help"):
        if rest and not forced:
            return None
        return (command, {})

    if command in ("use", "delete"):
        first = rest.split(None, 1)[0] if rest else None
        if first is not None and _is_int(first):
            return (command, {"id": int(first)})
        if forced:
            return (command, {"id": None})
        return None

    if command == "rename":
        rename_id = None
        name = None
        rest_parts = rest.split(None, 1)
        if rest_parts and _is_int(rest_parts[0]):
            rename_id = int(rest_parts[0])
            if len(rest_parts) == 2 and rest_parts[1].strip():
                name = rest_parts[1].strip()
        elif token.lower() == "改名" and rest:
            name = rest   # 改當前對話
        if name and (rename_id is not None or token.lower() == "改名"):
            return ("rename", {"id": rename_id, "name": name})
        if forced:
            return ("rename", {"id": rename_id, "name": name})
        return None

    if command == "new":
        return ("new", {"name": rest})

    return None


# ---------------------------------------------------------------------------
# 指令執行
# ---------------------------------------------------------------------------

def _describe(conv, count):
    return f"#{conv['id']} {conv['name']} ({count} 則)"


def execute_command(store, user, chat, command, args):
    user_id, chat_id = user["id"], chat["id"]

    if command == "help":
        return HELP_TEXT

    if command == "new":
        name = (args.get("name") or "").strip()
        if not name:
            name = f"新對話 {datetime.now():%m/%d %H:%M}"
        conv = store.create_conversation(user_id, chat_id, name)
        store.set_active_conversation(user_id, chat_id, conv["id"])
        return f"已新增並切換到對話 #{conv['id']}：{conv['name']}"

    if command == "list":
        rows = store.list_conversations(user_id, chat_id, limit=20)
        if not rows:
            return "目前沒有對話。"
        active = store.get_active_conversation(user_id, chat_id)
        lines = ["對話清單："]
        for row in rows:
            marker = "*" if row["id"] == active["id"] else " "
            lines.append(f"{marker} #{row['id']} {row['name']} ({row['message_count']} 則)")
        lines.append("使用 /bot use <id> 切換對話。")
        return "\n".join(lines)

    if command == "use":
        conv_id = args.get("id")
        if conv_id is None:
            return "請提供要切換的對話 id，例如：/bot use 3"
        conv = store.get_conversation(conv_id, user_id=user_id, chat_id=chat_id)
        if conv is None:
            return f"找不到可切換的對話 #{conv_id}。"
        store.set_active_conversation(user_id, chat_id, conv["id"])
        return f"已切換到對話 {_describe(conv, store.count_messages(conv['id']))}"

    if command == "delete":
        conv_id = args.get("id")
        if conv_id is None:
            return "請提供要刪除的對話 id，例如：/bot delete 3"
        conv = store.get_conversation(conv_id, user_id=user_id, chat_id=chat_id)
        if conv is None:
            return f"找不到可刪除的對話 #{conv_id}。"
        store.soft_delete_conversation(conv["id"])
        active = store.get_active_conversation(user_id, chat_id)
        return (
            f"已刪除對話 #{conv['id']}：{conv['name']}\n"
            f"目前對話：{_describe(active, store.count_messages(active['id']))}"
        )

    if command == "rename":
        name = (args.get("name") or "").strip()
        if not name:
            return "請提供新名稱，例如：/bot rename 3 專案討論"
        conv_id = args.get("id")
        if conv_id is None:
            conv = store.get_active_conversation(user_id, chat_id)
        else:
            conv = store.get_conversation(conv_id, user_id=user_id, chat_id=chat_id)
            if conv is None:
                return f"找不到可改名的對話 #{conv_id}。"
        store.rename_conversation(conv["id"], name)
        return f"已將對話 #{conv['id']} 改名為：{name}"

    if command == "current":
        conv = store.get_active_conversation(user_id, chat_id)
        return f"目前對話：{_describe(conv, store.count_messages(conv['id']))}"

    return HELP_TEXT


# ---------------------------------------------------------------------------
# 歷史注入
# ---------------------------------------------------------------------------

_DECORATION_PREFIXES = ("To: ", "Chat Info:", "⏱", "Input ", "Output ", "Total:", "💰 Cost", "= (")


def strip_reply_decorations(text):
    """剝掉 assistant 回覆開頭的裝飾標頭（To: / Chat Info: / usage / cost），只留正文。"""
    lines = (text or "").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip() == "" or line.startswith(_DECORATION_PREFIXES):
            i += 1
            continue
        break
    return "\n".join(lines[i:]).strip()


def build_input(history, prompt):
    """組 Claude messages：清洗歷史 + append 本次 user prompt。"""
    messages = []

    def append(role, content):
        if not content:
            return
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})

    for row in history:
        if row["role"] == "assistant":
            append("assistant", strip_reply_decorations(row["content"]))
        else:
            clean, _ = parse_prompt_v2(row["content"])
            append("user", clean)

    # Anthropic 要求 messages 以 user 開頭：丟掉開頭多餘的 assistant 訊息。
    while messages and messages[0]["role"] == "assistant":
        messages.pop(0)

    append("user", prompt)
    return messages


# ---------------------------------------------------------------------------
# 回覆格式化與傳送
# ---------------------------------------------------------------------------

def format_bot_reply(reply_to, conv, message_count, history_count, answer_text,
                     elapsed_seconds=None):
    header = (
        f"To: {reply_to}\n"
        f"Chat Info: #{conv['id']} {conv['name']} ({message_count} 則) "
        f"(累計：{history_count})\n"
    )
    if elapsed_seconds is not None:
        header += f"⏱ 回應時間 {elapsed_seconds:.2f}s\n"
    return (header + answer_text)[:MAX_REPLY_LENGTH]


def safe_send(chat_name, text, recipient_id=None):
    """任何送信例外只印 log，不中斷主迴圈。"""
    try:
        sender.send(chat_name, text, recipient_id=recipient_id)
    except Exception as e:
        log(f"送信失敗（chat={chat_name!r}）：{e}")


# ---------------------------------------------------------------------------
# 主處理流程
# ---------------------------------------------------------------------------

def handle_message(store, row):
    # 計時起點：chat.db 記錄的收訊時間（含偵測/喚醒延遲）；沒有就用開始處理的時間。
    received_at = row.get("received_at_unix") or time.time()
    body = extract_message_text(row["text"], row["attributed_body"])
    prompt = extract_bot_prompt(body)
    if prompt is None:
        return   # 非 /bot 開頭：靜默忽略，不寫 DB（回音防護第 2 層）

    raw_handle = row["handle_id"]
    if row["is_from_me"]:
        # is_from_me=1 一律視為 BOT_ACCOUNT 本人發的（自問自答）。
        # 注意：此時 handle.id 是「對方」而非發問者，不能拿來當 To:。
        identity_source = BOT_ACCOUNT
        asker_handle = None
    else:
        identity_source = raw_handle or row["chat_identifier"] or row["chat_display_name"]
        asker_handle = raw_handle
    if not identity_source:
        return
    identity = normalize_identity(identity_source)

    user = store.get_or_create_user(identity)
    reply_to = asker_handle or user["display_name"] or identity

    alias = resolve_chat_alias(row["chat_display_name"], row["chat_identifier"])
    chat = store.get_or_create_chat(
        row["chat_rowid"], row["chat_identifier"], row["chat_display_name"], alias
    )
    chat_name = row["chat_display_name"] or row["chat_identifier"]

    # 判斷 1:1：handle.id 正規化後等於 chat_identifier 或 chat 目標名。
    recipient_id = None
    if raw_handle:
        normalized_handle = normalize_identity(raw_handle)
        targets = {
            normalize_identity(t)
            for t in (row["chat_identifier"], row["chat_display_name"])
            if t
        }
        if normalized_handle in targets:
            recipient_id = raw_handle

    # ---- 註冊流程（非 allowed 用戶不呼叫 LLM）----
    if not user["is_allowed"]:
        conv = store.get_active_conversation(user["id"], chat["id"])
        user_msg_id = store.create_message(
            conv["id"], user["id"], chat["id"], "user", prompt,
            raw_content=body, imessage_rowid=row["rowid"],
            source="imessage", direction="incoming",
        )
        if user_msg_id is None:
            return   # imessage_rowid 撞 unique index：重複訊息
        if SIGNUP_CODE in prompt.lower():
            store.allow_user(user["id"])
            reply_body = SIGNUP_SUCCESS_MESSAGE
        else:
            reply_body = SIGNUP_REQUIRED_MESSAGE
        reply = f"To: {reply_to}\n{reply_body}"
        safe_send(chat_name, reply, recipient_id)
        store.create_message(
            conv["id"], user["id"], chat["id"], "assistant", reply,
            source="bot", direction="outgoing",
        )
        log(f"註冊流程：{identity} → {reply_body}")
        return

    # ---- 對話管理指令（不呼叫 LLM，不寫訊息）----
    parsed = parse_command(prompt)
    if parsed is not None:
        command, args = parsed
        result = execute_command(store, user, chat, command, args)
        safe_send(chat_name, f"To: {reply_to}\n{result}", recipient_id)
        log(f"指令 {command}：{identity}")
        return

    # ---- 一般問答 ----
    clean_prompt, config = parse_prompt_v2(prompt)
    if not clean_prompt:
        safe_send(chat_name, f"To: {reply_to}\n{HELP_TEXT}", recipient_id)
        return

    conv = store.get_active_conversation(user["id"], chat["id"])
    try:
        history_limit = int(config.get("history", DEFAULT_CONFIG["history"]))
    except (TypeError, ValueError):
        history_limit = DEFAULT_CONFIG["history"]
    history = store.get_recent_messages(conv["id"], history_limit)

    user_msg_id = store.create_message(
        conv["id"], user["id"], chat["id"], "user", prompt,
        raw_content=body, imessage_rowid=row["rowid"],
        source="imessage", direction="incoming",
    )
    if user_msg_id is None:
        return   # 重複訊息（事件 + fallback 重疊時的最後保險）

    messages = build_input(history, clean_prompt)
    try:
        answer = ask_claude(messages, config)
    except Exception as e:
        log(f"LLM 呼叫失敗：{e}")
        answer = BotAnswer(text=f"⚠️ 發生錯誤：{e}", metadata=None)

    message_count = store.count_messages(conv["id"])
    # 計時終點：送出前一刻（送信本身的耗時不計入）。
    elapsed_seconds = max(0.0, time.time() - received_at)
    reply = format_bot_reply(
        reply_to, conv, message_count, len(history), answer.text,
        elapsed_seconds=elapsed_seconds,
    )
    safe_send(chat_name, reply, recipient_id)
    assistant_msg_id = store.create_message(
        conv["id"], user["id"], chat["id"], "assistant", reply,
        source="bot", direction="outgoing",
    )
    if answer.metadata:
        store.create_request(
            conversation_id=conv["id"],
            user_message_id=user_msg_id,
            assistant_message_id=assistant_msg_id,
            history_message_count=len(history),
            **answer.metadata,
        )
    log(f"回覆 {identity}（conversation #{conv['id']}）")


def start_keep_awake():
    """防止系統閒置休眠：caffeinate 掛電源斷言，bot 結束（-w pid）自動解除。

    -i 防閒置休眠、-s 插電時防系統休眠。KEEP_AWAKE=0 可停用。
    注意：合上筆電上蓋仍會強制休眠（除非接外接螢幕+電源的 clamshell 模式）。
    """
    if os.getenv("KEEP_AWAKE", "1") != "1":
        return None
    try:
        proc = subprocess.Popen(
            ["caffeinate", "-i", "-s", "-w", str(os.getpid())],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        log("已啟用防休眠（caffeinate -i -s），KEEP_AWAKE=0 可停用。")
        return proc
    except Exception as e:
        log(f"caffeinate 啟動失敗（不影響其他功能）：{e}")
        return None


def run():
    log("啟動 iMessage × Claude bot…")
    keep_awake = start_keep_awake()
    store = Store()
    db = MessagesDB()
    cursor = db.get_max_rowid()

    wake_event = threading.Event()
    observers = watcher.start_watcher(wake_event)

    from vpn_guard import start_route_monitor
    start_route_monitor(
        lambda ok: log("Anthropic 路由已恢復。" if ok else "Anthropic 路由不可達（VPN 可能斷線）。")
    )

    log(f"Ready：監聽 chat.db（游標 ROWID={cursor}），事件驅動 + {FALLBACK_TIMEOUT_SECONDS}s fallback。")
    safe_send("iPhone", "/bot Good day!")   # 啟動自我測試：驗證整條鏈路

    try:
        while True:
            wake_event.wait(timeout=FALLBACK_TIMEOUT_SECONDS)
            wake_event.clear()
            for row in db.fetch_new_messages(cursor):
                cursor = max(cursor, row["rowid"])
                try:
                    handle_message(store, row)
                except Exception as e:
                    log(f"處理訊息 ROWID={row['rowid']} 失敗：{e}")
    except KeyboardInterrupt:
        log("收到 Ctrl-C，正在關閉…")
    finally:
        watcher.stop_watcher(observers)
        db.close()
        store.close()
        if keep_awake is not None:
            keep_awake.terminate()
        log("已關閉資料庫連線，bye。")


def main():
    try:
        run()
    except MessagesDatabaseAccessError as e:
        print(f"無法讀取 ~/Library/Messages/chat.db：{e}")
        print(
            "請到「系統設定 > 隱私權與安全性 > 完全磁碟取用權」"
            "把執行本程式的終端 App 加入並啟用，然後重新執行。"
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
