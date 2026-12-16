import json
import os
from dotenv import load_dotenv

load_dotenv()

# 聊天室名稱 → 代號。聊天室名稱是真實群組的名字，所以放在 .env，不進版控。
# 格式是 JSON，例如 CHAT_ALIAS='{"家人群組": "family", "iPhone": "phone"}'
CHAT_ALIAS = json.loads(os.getenv("CHAT_ALIAS") or "{}")

# 註冊口令：別人在 /bot 訊息裡帶上這串就能註冊。main.py 拿小寫後的訊息比對，
# 所以這裡也先轉小寫。留空代表關閉自助註冊，只有 BOT_ACCOUNT 能用。
SIGNUP_CODE = os.getenv("SIGNUP_CODE", "").strip().lower() or None

SIGNUP_REQUIRED_MESSAGE = "你目前不是註冊用戶，請輸入註冊口令後再使用。"

SIGNUP_SUCCESS_MESSAGE = "註冊成功，現在可以使用 chatbot。"

# bot 專用帳號:收訊主體、AppleScript 送信服務、唯一免註冊的帳號。
# 必填，沒有預設值：沒設定時 main.py 拒絕啟動。
BOT_ACCOUNT = os.getenv("BOT_ACCOUNT", "").strip() or None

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
