import os
from dotenv import load_dotenv

load_dotenv()

CHAT_ALIAS = {
    "群組A": "qt1",
    "群組B": "sw",
    "iPhone": "phone",
    "群組C": "little"
}

SIGNUP_CODE = "signup 888"

SIGNUP_REQUIRED_MESSAGE = "你目前不是註冊用戶，請輸入註冊口令後再使用。"

SIGNUP_SUCCESS_MESSAGE = "註冊成功，現在可以使用 chatbot。"

# bot 專用帳號:收訊主體、AppleScript 送信服務、唯一免註冊的帳號。
BOT_ACCOUNT = os.getenv(
    "BOT_ACCOUNT",
    "you@example.com"
)

# 全域預設。單一對話可用 /bot model 覆蓋，單一訊息可用行內 {...} 覆蓋。
# 預設模型放 .env 的 DEFAULT_MODEL，人在牆內時不必改程式碼就能換成中國廠家。
DEFAULT_CONFIG = {
    "v": 4,
    "effort": "low",
    "web": False,
    "show_usage": True,
    "show_cost": True,
    "show_model": True,
    "model": os.getenv("DEFAULT_MODEL", "claude-haiku-4-5"),
    "max_tokens": 16000,
    "history": 10
}

# 模型與定價不在這裡：多廠家註冊表在 providers.py（PROVIDERS + MODELS）。
