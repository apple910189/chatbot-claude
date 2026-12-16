# 變更紀錄

版本號是 `pyproject.toml` 的 `[project] version`，`/bot --version` 與啟動 log
都從那裡讀。**每一次會改到行為的改動都要遞增版本並在這裡補一行** —— 版本號的
用途就是讓你重啟後能確認「我跑的是不是剛剛那一版」，沒遞增就等於沒有。

規則：使用者看得到的新功能 → 中位數 +1；只修 bug 或改文案 → 尾數 +1；
不相容的改動（例如指令改名、資料庫欄位語意變更）→ 首位 +1。

## 2.0.0

- **不相容：`BOT_ACCOUNT` 改成必填**。原本程式裡有預設帳號，現在拿掉了，
  `.env` 沒設定 `BOT_ACCOUNT` 時 bot 會印出原因後直接結束。升級前先在 `.env`
  補上這台 Mac 的 Messages 登入帳號。
- **註冊口令改從 `.env` 的 `SIGNUP_CODE` 讀取**，比對時不分大小寫。沒設定就
  關閉自助註冊，只有 `BOT_ACCOUNT` 能用。舊的固定口令已經失效。
- **聊天室代號改從 `.env` 的 `CHAT_ALIAS`（JSON）讀取**。沒設定時聊天室照原名
  處理。
- 原因：repo 準備公開，帳號、口令和群組名稱都不該留在程式碼裡。

## 1.3.1

- **LLM 呼叫失敗時，log 記下整條例外鏈**（例如 `APIConnectionError:
  Connection error. ← ConnectError: [Errno 61] Connection refused`）。原本只
  記翻譯後的中文，超時、連線被拒、DNS 失敗三種看起來一模一樣。iMessage 回覆
  的文字不變。

## 1.3.0

- **DeepSeek 支援 `{"web":true}` 內建網頁搜尋**。它的搜尋只存在於 Anthropic
  相容端點，所以開了搜尋會整個換協定與網址送出，關掉就回到原本的 OpenAI
  端點；這件事描述在廠家設定的 `web_endpoint` 裡，`llm.py` 依路由分派。
- 回覆標頭顯示實際搜尋次數（`🔎 搜尋 2 次`），`/bot models` 清單標出哪些模型
  支援搜尋，`requests` 表新增 `web_search_requests` 欄位。
- **修正 DeepSeek 的模型名稱與定價**。`deepseek-chat` / `deepseek-reasoner`
  已經退役（打過去會被靜默對應到 `deepseek-flash`），改掛現役的
  `deepseek-flash` 與 `deepseek-v4-pro`。定價原本寫成人民幣 ¥2/¥3，官方文件
  其實是美金 —— 改成 $0.3/$1.2 與 $1.32/$3.96（尖峰價，離峰約半價）。
- 搜尋用的 tool 版本改由模型設定明寫（`web_tool_type`），不再從 effort 旗標
  猜世代。
- 模型沒輸出正文時（`max_tokens` 被思考與搜尋用完）回一段說明而不是空白。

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
