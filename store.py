"""store.py — 應用自己的 SQLite（chatbot.db）。

users / chats / conversations / messages / requests / conversation_states，
一切對話狀態都持久化在這裡，程式重啟後行為完全一致。
"""

import os
import sqlite3

from config import BOT_ACCOUNT

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chatbot.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    imessage_id TEXT UNIQUE NOT NULL,
    display_name TEXT,
    is_allowed INTEGER NOT NULL DEFAULT 0,
    allowed_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME
);

CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    imessage_chat_id TEXT UNIQUE NOT NULL,   -- iMessage chat.ROWID
    chat_identifier TEXT,
    display_name TEXT,
    alias TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    chat_id INTEGER,
    name TEXT NOT NULL,
    model TEXT,                       -- 本對話指定的模型；NULL = 用全域預設
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME,
    deleted_at DATETIME
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    user_id INTEGER,
    chat_id INTEGER,
    role TEXT NOT NULL,               -- 'user' | 'assistant'
    content TEXT NOT NULL,
    raw_content TEXT,
    imessage_rowid INTEGER,
    source TEXT,
    direction TEXT,                   -- 'incoming' | 'outgoing'
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER,
    user_message_id INTEGER,
    assistant_message_id INTEGER,
    provider TEXT,
    model TEXT,
    currency TEXT,
    effort TEXT,
    web_enabled INTEGER,
    web_search_requests INTEGER,
    latency_ms INTEGER,
    input_tokens INTEGER,
    real_input_tokens INTEGER,
    cached_tokens INTEGER,
    output_tokens INTEGER,
    reasoning_tokens INTEGER,
    total_tokens INTEGER,
    input_cost REAL,
    cached_cost REAL,
    output_cost REAL,
    cost REAL,
    input_rate REAL,
    cached_rate REAL,
    output_rate REAL,
    response_id TEXT,
    raw_usage_json TEXT,
    history_message_count INTEGER,
    history_token_count INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS conversation_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    chat_id INTEGER NOT NULL REFERENCES chats(id),
    active_conversation_id INTEGER REFERENCES conversations(id),
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, chat_id)
);

CREATE INDEX IF NOT EXISTS idx_users_allowed ON users(is_allowed);
CREATE INDEX IF NOT EXISTS idx_chats_identifier ON chats(chat_identifier);
CREATE INDEX IF NOT EXISTS idx_conversations_user_chat ON conversations(user_id, chat_id);
CREATE INDEX IF NOT EXISTS idx_conversations_deleted ON conversations(deleted_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_imessage_rowid
    ON messages(imessage_rowid) WHERE imessage_rowid IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_messages_conversation_created
    ON messages(conversation_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_requests_conversation_created
    ON requests(conversation_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_requests_user_message ON requests(user_message_id);
"""

DEFAULT_CONVERSATION_NAME = "未命名聊天"

# 加到既有資料庫的欄位。CREATE TABLE IF NOT EXISTS 對已存在的表是 no-op，
# 所以舊的 chatbot.db 只能靠 ALTER 補；(表, 欄位, 型別) 三元組，重跑無害。
MIGRATIONS = [
    ("conversations", "model", "TEXT"),
    ("requests", "provider", "TEXT"),
    ("requests", "currency", "TEXT"),
    ("requests", "web_search_requests", "INTEGER"),
]


class Store:
    def __init__(self, path=None):
        self.path = path or DB_PATH
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()
        # BOT_ACCOUNT 是唯一免註冊的帳號（啟動自測 /bot Good day! 需要它）。
        self.seed_bot_account()

    def _migrate(self):
        """補上舊資料庫缺的欄位（欄位已存在就跳過）。"""
        for table, column, coltype in MIGRATIONS:
            existing = {
                row["name"]
                for row in self.conn.execute(f"PRAGMA table_info({table})")
            }
            if column not in existing:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coltype}")

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    # ---- users ----

    def seed_bot_account(self):
        # 沒設定 BOT_ACCOUNT 時 main.py 不會啟動；這裡只是讓單獨建 Store 的
        # 測試或工具不會因為 None.strip() 而炸掉。
        if BOT_ACCOUNT:
            self.get_or_create_user(BOT_ACCOUNT.strip().lower(), is_allowed=1)

    def get_or_create_user(self, imessage_id, display_name=None, is_allowed=0):
        """INSERT ... ON CONFLICT DO UPDATE；is_allowed 只升不降。"""
        self.conn.execute(
            """
            INSERT INTO users (imessage_id, display_name, is_allowed, allowed_at)
            VALUES (?, ?, ?, CASE WHEN ? = 1 THEN CURRENT_TIMESTAMP END)
            ON CONFLICT(imessage_id) DO UPDATE SET
                display_name = COALESCE(excluded.display_name, users.display_name),
                is_allowed = MAX(users.is_allowed, excluded.is_allowed),
                allowed_at = COALESCE(users.allowed_at,
                    CASE WHEN excluded.is_allowed = 1 THEN CURRENT_TIMESTAMP END),
                updated_at = CURRENT_TIMESTAMP
            """,
            (imessage_id, display_name, is_allowed, is_allowed),
        )
        self.conn.commit()
        return self.conn.execute(
            "SELECT * FROM users WHERE imessage_id = ?", (imessage_id,)
        ).fetchone()

    def allow_user(self, user_id):
        self.conn.execute(
            """
            UPDATE users
            SET is_allowed = 1,
                allowed_at = COALESCE(allowed_at, CURRENT_TIMESTAMP),
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (user_id,),
        )
        self.conn.commit()

    # ---- chats ----

    def get_or_create_chat(self, imessage_chat_id, chat_identifier=None,
                           display_name=None, alias=None):
        self.conn.execute(
            """
            INSERT INTO chats (imessage_chat_id, chat_identifier, display_name, alias)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(imessage_chat_id) DO UPDATE SET
                chat_identifier = COALESCE(excluded.chat_identifier, chats.chat_identifier),
                display_name = COALESCE(excluded.display_name, chats.display_name),
                alias = COALESCE(excluded.alias, chats.alias),
                updated_at = CURRENT_TIMESTAMP
            """,
            (str(imessage_chat_id), chat_identifier, display_name, alias),
        )
        self.conn.commit()
        return self.conn.execute(
            "SELECT * FROM chats WHERE imessage_chat_id = ?", (str(imessage_chat_id),)
        ).fetchone()

    # ---- conversations ----

    def create_conversation(self, user_id, chat_id, name):
        cur = self.conn.execute(
            "INSERT INTO conversations (user_id, chat_id, name) VALUES (?, ?, ?)",
            (user_id, chat_id, name),
        )
        self.conn.commit()
        return self.get_conversation(cur.lastrowid)

    def get_conversation(self, conversation_id, user_id=None, chat_id=None):
        sql = "SELECT * FROM conversations WHERE id = ? AND deleted_at IS NULL"
        params = [conversation_id]
        if user_id is not None:
            sql += " AND user_id = ?"
            params.append(user_id)
        if chat_id is not None:
            sql += " AND chat_id = ?"
            params.append(chat_id)
        return self.conn.execute(sql, params).fetchone()

    def list_conversations(self, user_id, chat_id, limit=20):
        """未刪除、該 user+chat 的對話（含訊息數），最多 limit 筆。"""
        rows = self.conn.execute(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id)
                       AS message_count
            FROM conversations c
            WHERE c.user_id = ? AND c.chat_id = ? AND c.deleted_at IS NULL
            ORDER BY c.id DESC
            LIMIT ?
            """,
            (user_id, chat_id, limit),
        ).fetchall()
        return list(reversed(rows))

    def rename_conversation(self, conversation_id, name):
        self.conn.execute(
            "UPDATE conversations SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (name, conversation_id),
        )
        self.conn.commit()

    def set_conversation_model(self, conversation_id, model):
        """設定本對話使用的模型；傳 None 表示改回用全域預設。"""
        self.conn.execute(
            "UPDATE conversations SET model = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (model, conversation_id),
        )
        self.conn.commit()

    def soft_delete_conversation(self, conversation_id):
        self.conn.execute(
            """
            UPDATE conversations
            SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND deleted_at IS NULL
            """,
            (conversation_id,),
        )
        self.conn.commit()

    # ---- conversation_states ----

    def set_active_conversation(self, user_id, chat_id, conversation_id):
        self.conn.execute(
            """
            INSERT INTO conversation_states (user_id, chat_id, active_conversation_id)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, chat_id) DO UPDATE SET
                active_conversation_id = excluded.active_conversation_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (user_id, chat_id, conversation_id),
        )
        self.conn.commit()

    def get_active_conversation(self, user_id, chat_id):
        """取 active conversation；沒有（或已刪除）時自動建立「未命名聊天」。"""
        state = self.conn.execute(
            "SELECT active_conversation_id FROM conversation_states WHERE user_id = ? AND chat_id = ?",
            (user_id, chat_id),
        ).fetchone()
        if state and state["active_conversation_id"]:
            conv = self.get_conversation(state["active_conversation_id"])
            if conv:
                return conv
        conv = self.create_conversation(user_id, chat_id, DEFAULT_CONVERSATION_NAME)
        self.set_active_conversation(user_id, chat_id, conv["id"])
        return conv

    # ---- messages ----

    def create_message(self, conversation_id, user_id, chat_id, role, content,
                       raw_content=None, imessage_rowid=None, source=None, direction=None):
        """寫入訊息；撞 imessage_rowid unique index 視為重複、靜默略過（回 None）。"""
        try:
            cur = self.conn.execute(
                """
                INSERT INTO messages
                    (conversation_id, user_id, chat_id, role, content,
                     raw_content, imessage_rowid, source, direction)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (conversation_id, user_id, chat_id, role, content,
                 raw_content, imessage_rowid, source, direction),
            )
            self.conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            self.conn.rollback()
            return None

    def count_messages(self, conversation_id):
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        return row["n"]

    def get_recent_messages(self, conversation_id, limit):
        """最近 limit 則訊息（user+assistant），依時間序回傳。"""
        if limit <= 0:
            return []
        rows = self.conn.execute(
            """
            SELECT * FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (conversation_id, limit),
        ).fetchall()
        return list(reversed(rows))

    # ---- requests ----

    def create_request(self, **fields):
        columns = [
            "conversation_id", "user_message_id", "assistant_message_id",
            "provider", "model", "currency", "effort", "web_enabled",
            "web_search_requests", "latency_ms",
            "input_tokens", "real_input_tokens", "cached_tokens", "output_tokens",
            "reasoning_tokens", "total_tokens",
            "input_cost", "cached_cost", "output_cost", "cost",
            "input_rate", "cached_rate", "output_rate",
            "response_id", "raw_usage_json",
            "history_message_count", "history_token_count",
        ]
        values = [fields.get(c) for c in columns]
        cur = self.conn.execute(
            f"INSERT INTO requests ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' * len(columns))})",
            values,
        )
        self.conn.commit()
        return cur.lastrowid
