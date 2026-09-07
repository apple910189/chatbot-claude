# 變更紀錄

版本號是 `pyproject.toml` 的 `[project] version`，`/bot --version` 與啟動 log
都從那裡讀。**每一次會改到行為的改動都要遞增版本並在這裡補一行** —— 版本號的
用途就是讓你重啟後能確認「我跑的是不是剛剛那一版」，沒遞增就等於沒有。

規則：使用者看得到的新功能 → 中位數 +1；只修 bug 或改文案 → 尾數 +1；
不相容的改動（例如指令改名、資料庫欄位語意變更）→ 首位 +1。

## 1.2.0

- 新增版本號：啟動 log 印出 `chatbot-claude vX.Y.Z`，訊息端可用
  `/bot --version`（別名 `-v`、`version`、`版本`）查詢。
- 版本改由 `version.py` 從 `pyproject.toml` 讀出，程式碼裡不再有第二份字串。

## 1.1.0

- **多廠家模型選擇**。新增 `providers.py` 模型註冊表：Anthropic、OpenAI，
  以及 DeepSeek、通義千問、Kimi、智譜、豆包等中國直連（不需 VPN）的廠家。
- `llm.py` 依廠家分派 `anthropic` / `openai` 兩條路徑，OpenAI 相容的廠家共用
  同一條，新增廠家不必改 `llm.py`。
- 新指令 `/bot models`（列出廠家與模型）、`/bot model <名稱>`（本對話切換，
  持久化在 `conversations.model`）、`/bot model 預設`（改回全域預設）。
- 模型優先序：行內 `{"model":...}` > 本對話設定 > `.env` 的 `DEFAULT_MODEL`。
- 成本計算跟著廠家幣別走（美國廠家 `$`、中國廠家 `¥`），回覆標頭加上
  `🤖 <模型>` 一行標示是誰回答的。
- `chatbot.db` 自動遷移：`conversations.model`、`requests.provider`、
  `requests.currency` 三個欄位，既有資料不動。
- VPN guard 只對 Anthropic 生效，中國直連的廠家不再被連網探測擋住。
- 模型名稱容錯：`<deepseek-reasoner>`、`「ds」`、`"sonnet"` 這類連裝飾字元一起
  複製的輸入都認得；打錯字會回「你是不是要打 …？」而不是把整句丟給模型。
- Anthropic 回 401/403 時翻成中文並給出路（開 VPN，或換成中國直連的模型）。

## 1.0.0

- 初版：macOS iMessage × Claude 聊天機器人。事件驅動監聽 `chat.db`、
  `/bot` 前綴觸發、對話管理指令、註冊牆、回音防護、防休眠。
