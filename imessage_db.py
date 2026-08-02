"""imessage_db.py — 唯讀開啟 ~/Library/Messages/chat.db，ROWID 游標查新訊息。"""

import os
import sqlite3


class MessagesDatabaseAccessError(Exception):
    """無法讀取 Messages 資料庫（通常是缺少完全磁碟取用權）。"""


APPLE_EPOCH_OFFSET = 978307200   # 2001-01-01 UTC 相對 Unix epoch 的秒差


def apple_date_to_unix(value):
    """把 message.date（Apple epoch，新版 macOS 為奈秒）轉成 Unix 秒。"""
    if not value:
        return None
    if value > 1e12:   # 奈秒
        value = value / 1_000_000_000
    return value + APPLE_EPOCH_OFFSET


NEW_MESSAGES_SQL = """
SELECT
    message.ROWID,
    message.text,
    message.attributedBody,
    message.is_from_me,
    handle.id,
    chat.ROWID,
    chat.chat_identifier,
    chat.display_name,
    message.date
FROM message
JOIN chat_message_join
    ON message.ROWID = chat_message_join.message_id
JOIN chat
    ON chat.ROWID = chat_message_join.chat_id
LEFT JOIN handle
    ON handle.ROWID = message.handle_id
WHERE message.ROWID > ?
ORDER BY message.ROWID ASC
"""


class MessagesDB:
    def __init__(self, path=None):
        self.path = path or os.path.expanduser("~/Library/Messages/chat.db")
        try:
            self.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        except sqlite3.OperationalError as e:
            self._raise_if_access_denied(e)
            raise

    @staticmethod
    def _raise_if_access_denied(err):
        if "authorization denied" in str(err).lower():
            raise MessagesDatabaseAccessError(str(err)) from err

    def get_max_rowid(self):
        """啟動時取游標初值（空值當 0）。"""
        try:
            row = self.conn.execute("SELECT MAX(ROWID) FROM message").fetchone()
        except sqlite3.OperationalError as e:
            self._raise_if_access_denied(e)
            raise
        return row[0] or 0

    def fetch_new_messages(self, since_rowid):
        """查 ROWID 大於游標的新訊息，依 ROWID 遞增排序。"""
        try:
            rows = self.conn.execute(NEW_MESSAGES_SQL, (since_rowid,)).fetchall()
        except sqlite3.OperationalError as e:
            self._raise_if_access_denied(e)
            raise
        return [
            {
                "rowid": r[0],
                "text": r[1],
                "attributed_body": r[2],
                "is_from_me": bool(r[3]),
                "handle_id": r[4],
                "chat_rowid": r[5],
                "chat_identifier": r[6],
                "chat_display_name": r[7],
                "received_at_unix": apple_date_to_unix(r[8]),
            }
            for r in rows
        ]

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass
