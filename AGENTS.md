Ignore this md file until this line removed!

# chatbot-claude

macOS iMessage × Claude 聊天機器人。

`README.md` 寫得完整（架構表、安裝、權限、指令、行內設定鍵），是這個專案的主要
文件。這份檔案只補 README 沒說、但會影響你怎麼動手的事。

## 這不是 WAT 專案

上層規範描述的是 `workflows/` + `tools/` 那套三層架構。**這個專案不是那樣。**
它是一般的扁平 Python 模組（`main.py`、`watcher.py`、`llm.py`…），沒有 `tools/`
也沒有 `workflows/`。不要去找那兩個目錄，也不要為了符合 WAT 而把它重構成那樣。

## 要加模型或廠家，只改 providers.py

`PROVIDERS`（廠家 endpoint / 金鑰變數 / 幣別）+ `MODELS`（模型、別名、定價）都在那裡，
`llm.py` 只依 `kind` 分派到 anthropic 或 openai 兩條路徑，不該為了新增模型而改動。

## 每一次改動都要遞增版本

版本號在 `pyproject.toml` 的 `[project] version`，`version.py` 從那裡讀，啟動 log
與 `/bot --version` 共用。改完程式碼就順手把版本加上去，並在 `CHANGELOG.md` 補一行。

功能 → 中位數 +1；修 bug 或改文案 → 尾數 +1；不相容的改動 → 首位 +1。

不要在程式碼裡再放一份版本字串 —— 單一來源就是 `pyproject.toml`。

## 環境是 uv

`pyproject.toml` + `uv.lock`，跟全域偏好一致。

```sh
uv run main.py                                  # 長駐前景，Ctrl-C 乾淨退出
uv run python -m unittest discover -v           # 101 個測試
```

## 你沒辦法端對端測這個專案

要真的跑起來需要三個 agent 給不了的東西：一台登入了 iMessage 的 macOS、終端 App
的「完全磁碟取用權」、以及 Messages 的自動化授權。少任何一個，`main.py` 會印中文
指引然後 exit 1。

所以驗證方式是跑 unittest + 讀程式碼，實際收發訊息的驗證要請使用者做。不要因為
跑不起來就假設環境壞了。

## chatbot.db 是應用自己的資料庫

不要跟 `~/Library/Messages/chat.db` 搞混 —— 後者是 macOS 的，**唯讀開啟**，絕對
不要寫入。`chatbot.db` 才是這個應用自己的，gitignore（`*.db*` 連 wal/journal 一起
擋掉了）。
