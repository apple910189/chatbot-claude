"""sender.py — AppleScript 送 iMessage。"""

import subprocess

from config import BOT_ACCOUNT


def _escape(text):
    """AppleScript 字串跳脫：\\ -> \\\\、\" -> \\\"、換行 -> \\n。"""
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
    )


def send(chat_name, text, recipient_id=None):
    """送出 iMessage。

    recipient_id 有值（1:1 對話）→ 以 service id "<BOT_ACCOUNT>" 選送信帳號
    （失敗 fallback 到 description "E:<BOT_ACCOUNT>"）再 send to buddy；
    否則（群組）→ send to chat "<chat_name>"。
    """
    escaped_text = _escape(text)
    account = _escape(BOT_ACCOUNT)
    if recipient_id:
        script = f'''
tell application "Messages"
    try
        set targetService to service id "{account}"
    on error
        set targetService to 1st service whose description is "E:{account}"
    end try
    send "{escaped_text}" to buddy "{_escape(recipient_id)}" of targetService
end tell
'''
    else:
        script = f'''
tell application "Messages"
    send "{escaped_text}" to chat "{_escape(chat_name)}"
end tell
'''
    subprocess.run(
        ["osascript", "-e", script],
        timeout=20,
        check=True,
        capture_output=True,
        text=True,
    )
