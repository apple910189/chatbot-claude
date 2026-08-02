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

DEFAULT_CONFIG = {
    "v": 3,
    "effort": "low",
    "web": False,
    "show_usage": True,
    "show_cost": True,
    "model": "claude-haiku-4-5",
    "max_tokens": 16000,
    "history": 10
}

# 每百萬 tokens 的美金定價。
MODEL_PRICES = {
    "claude-opus-4-8": {
        "input": 5.00,
        "cached": 0.50,
        "cache_write": 6.25,
        "output": 25.00,
    },
    "claude-sonnet-5": {
        "input": 3.00,
        "cached": 0.30,
        "cache_write": 3.75,
        "output": 15.00,
    },
    "claude-haiku-4-5": {
        "input": 1.00,
        "cached": 0.10,
        "cache_write": 1.25,
        "output": 5.00,
    }
}
