# macOS iMessage × Claude 聊天機器人

跑在 macOS 本機的 iMessage bot：事件驅動監聽 `~/Library/Messages/chat.db` 的新訊息，凡是以 `/bot ` 開頭的訊息就交給 Claude Messages API 回答，再透過 AppleScript 從 Messages App 回覆。

## 架構

| 檔案 | 職責 |
|---|---|
| `main.py` | 進入點：初始化、啟動 watcher、主處理迴圈、指令分派、回覆格式化 |
| `watcher.py` | FSEvents 事件驅動：watchdog 監看 Messages DB 變動，喚醒主迴圈 |
| `imessage_db.py` | 唯讀開啟 `~/Library/Messages/chat.db`，ROWID 游標查新訊息 |
| `textextract.py` | 從 `text` / `attributedBody`（typedstream）精確取出訊息全文；`/bot` 前綴判斷 |
| `store.py` | 應用自己的 SQLite（`chatbot.db`） |
| `llm.py` | Claude Messages API 呼叫、usage/cost 計算與格式化 |
| `sender.py` | AppleScript 送 iMessage |
| `vpn_guard.py` | 呼叫 API 前檢查 api.anthropic.com 可達性 |
| `config.py` | 所有常數 |
| `utils.py` | log、chat alias、成本計算 |

收訊不用固定輪詢：watchdog 監看 `chat.db-wal` / `chat.db` 的變動事件喚醒主迴圈（另有 45 秒 fallback 超時防漏事件），偵測延遲 < 1 秒，閒置時不做任何 SQL 查詢。去重靠 ROWID 游標單調遞增 + `chatbot.db` 的 `imessage_rowid` unique index 雙保險。

## 安裝與設定

### 1. 準備環境

- macOS（必須登入 iMessage 的那台機器，登入帳號 = `BOT_ACCOUNT`，預設 `you@example.com`）
- 安裝 [uv](https://docs.astral.sh/uv/)

### 2. 設定金鑰

```bash
cp .env.example .env
# 編輯 .env，填入 ANTHROPIC_API_KEY
```

### 3. macOS 權限（必要）

1. **完全磁碟取用權（Full Disk Access）**：到「系統設定 > 隱私權與安全性 > 完全磁碟取用權」，把執行 bot 的終端 App（Terminal / iTerm / VS Code…）加入並啟用。沒有這個權限就無法讀 `~/Library/Messages/chat.db`，啟動時會印出中文指引並以 exit code 1 退出。
2. **Messages 自動化權限**：第一次跑 osascript 送訊息時 macOS 會跳出授權對話框，請允許終端 App 控制「訊息」。

### 4. 執行

```bash
uv run main.py
```

長駐前景程序；`Ctrl-C` 乾淨退出（關閉 DB 連線並印出訊息）。

### 5. 跑測試

```bash
uv run python -m unittest discover -v
```

## 使用方式

訊息以 `/bot ` 開頭才會觸發；其他訊息 bot 完全不反應。

### 問答

```
/bot 你好
/bot {"model":"claude-sonnet-5","web":true} 今天台北天氣
/bot {"history":0} 這題不要帶歷史
```

行內設定鍵：`model`、`web`、`effort`、`show_usage`、`show_cost`、`max_tokens`、`history`（整數，覆蓋本次歷史注入則數；`0` 表示這一則不帶歷史，預設 10）。prompt 含 `---` 時只保留第一個 `---` 之後的文字。

### 對話管理指令

```
/bot new [名稱]        新增並切換對話
/bot list              列出對話清單（active 標 *）
/bot use <id>          切換對話
/bot delete <id>       刪除對話（軟刪除）
/bot rename <id> <名>  對話改名（/bot 改名 <名> 改當前對話）
/bot current           顯示目前對話
/bot help              指令說明
```

### 註冊（access control）

沒有預設白名單；除了 `BOT_ACCOUNT` 本人，所有用戶第一次使用都必須註冊：

- 第一次傳 `/bot hi` → 收到「你目前不是註冊用戶，請輸入註冊口令後再使用。」
- 傳 `/bot signup 888` → 「註冊成功，現在可以使用 chatbot。」之後即可正常使用。

## 手動驗收手冊（需在有權限的 macOS 上執行）

1. **啟動自測**：`uv run main.py` → 印 ready 訊息 → 自動送出 `/bot Good day!` → 數秒內收到帶 `To:` / `Chat Info:` / usage / cost 標頭的回覆。
2. **靜默忽略**：傳一般訊息（無 `/bot` 前綴）→ bot 完全不反應。
3. **秒級偵測**：`/bot 你好` → 秒級收到回覆（非固定輪詢延遲），回覆內容前有 usage/cost 標頭。
4. **對話指令**：`/bot new 測試` → `/bot list`（看到 `*` 標記）→ `/bot use <id>` → `/bot current` → `/bot rename <id> 新名` → `/bot delete <id>` 全部按文案回覆。
5. **歷史注入**：連續兩次 `/bot` 問答，第二次回答能接住第一次的上下文；`/bot {"history":0} ...` 則不帶。
6. **註冊牆**：任何非 `BOT_ACCOUNT` 的帳號第一次傳 `/bot hi` → 收到註冊提示；傳 `/bot signup 888` → 註冊成功，之後可正常使用。
7. **自問自答**：從 `BOT_ACCOUNT` 自己傳 `/bot 測試` → 免註冊直接得到回答；檢查 `chatbot.db` 的 `messages` 表，該次來回恰好兩筆（1 筆 user + 1 筆 assistant），且 bot 的回覆不會再觸發新一輪問答（無自我迴圈）。
8. **VPN 斷線**：關閉 VPN（或斷網）→ `/bot hi` → 收到含「請手動開啟 VPN 後再試」的錯誤回覆，程式不崩潰。
9. **紀錄一致**：`chatbot.db` 中 `messages` / `requests` 有對應紀錄，`requests.cost` 與回覆中的 `💰 Cost` 一致。

## 回音防護（自問自答不迴圈）

bot 送出的回覆本身也會以 `is_from_me=1` 的新 row 出現在 chat.db，靠三層防護避免自我迴圈：

1. 回覆永遠以 `To: ` 標頭開頭，不可能以 `/bot ` 開頭 → 回音不會再觸發 bot。
2. 非 `/bot` 開頭的訊息完全不寫入 `chatbot.db` → 回音 row 不會被重複記錄。
3. `imessage_rowid` unique index → 同一則 iMessage row 絕不會寫成兩筆 user 訊息。

## 防休眠與出門使用

Mac 睡眠時系統凍結，bot 無法即時回覆。bot 啟動時會自動用 `caffeinate -i -s` 掛電源斷言防止閒置休眠，退出時自動解除（`.env` 設 `KEEP_AWAKE=0` 可停用）。

**出門前請按「鎖定」（Ctrl+Cmd+Q），不要點「睡眠」**：鎖定後螢幕自動關閉、系統保持清醒，bot 維持秒級回覆。點「睡眠」是強制睡眠，caffeinate 擋不住。

如果點了「睡眠」：只要插著電且 `pmset` 的 `powernap` / `tcpkeepalive` 開啟（預設多半已開啟，`pmset -g custom` 可查），iMessage 推播會讓 Mac 短暫暗醒（dark wake），此時 caffeinate 的 `-s` 斷言會讓系統醒來後不再睡回去，bot 隨後恢復正常 — 但第一則訊息可能延遲數分鐘，且進入深度待機（standby）後連推播都無法喚醒，不建議依賴。

其他注意事項：

- **合上筆電上蓋仍會強制休眠**。要蓋著用需接電源 + 外接螢幕（clamshell 模式）。
- 螢幕仍會正常關閉（省電），只有系統本身保持清醒。
- 用電池跑會加速耗電，建議插電。
- 睡眠期間的訊息不會丟失：喚醒後 Messages 補收，bot 會在數秒內自動補回覆。

## 疑難排解

- **啟動即退出並印完全磁碟取用權指引** → 依第 3 節第 1 點設定權限。
- **回覆送不出去（log 顯示送信失敗）** → 檢查 Messages App 已登入 `BOT_ACCOUNT`、且終端 App 有「訊息」自動化權限。
- **收到「請手動開啟 VPN 後再試」** → 本機到 api.anthropic.com 的路由不通，開啟 VPN 後重試即可，程式不需重啟。
- **VPN 檢查開關**：VPN guard 預設**關閉**（每次呼叫前的探測會拖慢回應）。VPN 常斷線時可在 `.env` 設 `ANTHROPIC_ROUTE_CHECK=1` 重新啟用；背景監控 thread 另用 `ANTHROPIC_ROUTE_MONITOR=1` 啟用。關閉時斷線錯誤仍會被攔下並回覆用戶，只是少了事前的路由探測。
