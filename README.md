# macOS iMessage × Claude 聊天機器人

跑在 macOS 本機的 iMessage bot：事件驅動監聽 `~/Library/Messages/chat.db` 的新訊息，凡是以 `/bot ` 開頭的訊息就交給大型語言模型回答，再透過 AppleScript 從 Messages App 回覆。

支援多家廠商的模型 —— Anthropic、OpenAI，以及 DeepSeek、通義千問、Kimi、智譜、豆包這幾家中國直連（不需 VPN）的廠家 —— 可以在訊息裡直接切換。

## 架構

| 檔案 | 職責 |
|---|---|
| `main.py` | 進入點：初始化、啟動 watcher、主處理迴圈、指令分派、回覆格式化 |
| `watcher.py` | FSEvents 事件驅動：watchdog 監看 Messages DB 變動，喚醒主迴圈 |
| `imessage_db.py` | 唯讀開啟 `~/Library/Messages/chat.db`，ROWID 游標查新訊息 |
| `textextract.py` | 從 `text` / `attributedBody`（typedstream）精確取出訊息全文；`/bot` 前綴判斷 |
| `store.py` | 應用自己的 SQLite（`chatbot.db`） |
| `llm.py` | LLM 呼叫（依廠家分派 anthropic / openai 兩條路徑）、usage/cost 計算與格式化 |
| `providers.py` | **多廠家模型註冊表**：廠家 endpoint、金鑰環境變數、模型清單、別名與定價 |
| `sender.py` | AppleScript 送 iMessage |
| `vpn_guard.py` | 呼叫 Anthropic 前檢查 api.anthropic.com 可達性（中國直連的廠家不受影響） |
| `config.py` | 所有常數 |
| `utils.py` | log、chat alias、成本計算 |

收訊不用固定輪詢：watchdog 監看 `chat.db-wal` / `chat.db` 的變動事件喚醒主迴圈（另有 45 秒 fallback 超時防漏事件），偵測延遲 < 1 秒，閒置時不做任何 SQL 查詢。去重靠 ROWID 游標單調遞增 + `chatbot.db` 的 `imessage_rowid` unique index 雙保險。

## 安裝與設定

### 1. 準備環境

- macOS（必須登入 iMessage 的那台機器，登入帳號要填進 `.env` 的 `BOT_ACCOUNT`）
- 安裝 [uv](https://docs.astral.sh/uv/)

### 2. 設定金鑰

```bash
cp .env.example .env
# 編輯 .env：填 BOT_ACCOUNT（必填），以及你要用的廠家金鑰（至少一家）
```

`BOT_ACCOUNT` 是這台 Mac 的 Messages 登入帳號，沒填的話 bot 不會啟動。註冊口令 `SIGNUP_CODE` 和聊天室代號 `CHAT_ALIAS` 是選填，說明見 `.env.example`。

**模型清單本身在 `providers.py`**，`.env` 只放金鑰與帳號設定。只填你要用的那幾家就好，沒填金鑰的廠家會在 `/bot models` 標成「未設」，切過去時也會提醒。想改全域預設模型就設 `DEFAULT_MODEL`（可填短別名，例如 `DEFAULT_MODEL=ds`）。

| 廠家 | 金鑰環境變數 | 中國直連 |
|---|---|---|
| Anthropic | `ANTHROPIC_API_KEY` | ✗ 需 VPN |
| OpenAI | `OPENAI_API_KEY` | ✗ 需 VPN |
| DeepSeek 深度求索 | `DEEPSEEK_API_KEY` | ✓ |
| 阿里通義千問（百煉） | `DASHSCOPE_API_KEY` | ✓ |
| 月之暗面 Kimi | `MOONSHOT_API_KEY` | ✓ |
| 智譜 GLM | `ZHIPU_API_KEY` | ✓ |
| 字節豆包（火山方舟） | `ARK_API_KEY` | ✓ |

### 3. macOS 權限（必要）

1. **完全磁碟取用權（Full Disk Access）**：到「系統設定 > 隱私權與安全性 > 完全磁碟取用權」，把執行 bot 的終端 App（Terminal / iTerm / VS Code…）加入並啟用。沒有這個權限就無法讀 `~/Library/Messages/chat.db`，啟動時會印出中文指引並以 exit code 1 退出。
2. **Messages 自動化權限**：第一次跑 osascript 送訊息時 macOS 會跳出授權對話框，請允許終端 App 控制「訊息」。

### 4. 執行

```bash
uv run main.py
```

長駐前景程序；`Ctrl-C` 乾淨退出（關閉 DB 連線並印出訊息）。啟動時第一行會印出版本號：

```
[2026-09-07 20:10:00] 啟動 chatbot-claude v1.2.0…
```

版本號的唯一來源是 `pyproject.toml` 的 `[project] version`，訊息端用 `/bot --version` 查詢。每一次改動都會遞增，變更內容記在 [CHANGELOG.md](CHANGELOG.md)。

### 5. 跑測試

```bash
uv run python -m unittest discover -v
```

## 使用方式

訊息以 `/bot ` 開頭才會觸發；其他訊息 bot 完全不反應。

### 問答

```
/bot 你好
/bot {"model":"ds"} 用 DeepSeek 回答這題
/bot {"model":"claude-sonnet-5","web":true} 今天台北天氣
/bot {"history":0} 這題不要帶歷史
```

行內設定鍵：`model`、`web`、`effort`、`show_usage`、`show_cost`、`show_model`、`max_tokens`、`history`（整數，覆蓋本次歷史注入則數；`0` 表示這一則不帶歷史，預設 10）。prompt 含 `---` 時只保留第一個 `---` 之後的文字。

### 對話管理指令

```
/bot new [名稱]        新增並切換對話
/bot list              列出對話清單（active 標 *）
/bot use <id>          切換對話
/bot delete <id>       刪除對話（軟刪除）
/bot rename <id> <名>  對話改名（/bot 改名 <名> 改當前對話）
/bot current           顯示目前對話（含使用中的模型）
/bot models            列出所有廠家與模型
/bot model ds          本對話改用該模型（名稱直接打，不要加角括號）
/bot model 預設        改回全域預設模型
/bot --version         顯示版本號（別名 -v、version、版本）
/bot help              指令說明
```

## 選擇模型

三個層級，由窄到寬覆蓋：

| 層級 | 怎麼設 | 生效範圍 |
|---|---|---|
| 單一訊息 | `/bot {"model":"ds"} <問題>` | 只有這一則 |
| 單一對話 | `/bot model ds` | 這個對話往後都用，切走再切回來還在 |
| 全域預設 | `.env` 的 `DEFAULT_MODEL` | 所有沒特別指定的對話 |

模型名稱可以用正式名稱或短別名（`ds`＝`deepseek-flash`、`sonnet`＝`claude-sonnet-5`、`qwen`＝`qwen-max`…），`/bot models` 會把每個模型的別名跟價格一起列出來：

```
【DeepSeek 深度求索】中國直連
* deepseek-flash（ds、deepseek、flash） $0.3 / $1.2 /百萬 🔎
  deepseek-v4-pro（dspro、v4pro） $1.32 / $3.96 /百萬 🔎
```

`🔎` 表示這個模型支援 `{"web":true}` 內建網頁搜尋。

回覆的第一行會寫清楚這則是誰答的（`show_model:false` 可關掉）：

```
🤖 DeepSeek Flash（deepseek-flash · DeepSeek 深度求索） · 🔎 搜尋 2 次
```

成本標頭跟著廠家的幣別走 —— 美國廠家印 `$`，中國廠家印 `¥`。

模型名稱**直接打，不要加角括號**。文件裡的 `<名稱>` 是佔位符；不過就算你連角括號一起複製了（`/bot model <deepseek-flash>`），或用引號框起來，bot 也會把裝飾字元剝掉。名字打錯時會回「你是不是要打 deepseek-flash？」，退役的舊名稱也會被指向現役模型。

**切換模型不需要連網**。就算目前用的是 Anthropic 而你沒開 VPN，`/bot model ds` 一樣切得動 —— 這條路徑只查資料庫與註冊表，不呼叫任何 API。

**歧義保護**：`/bot model` 後面接的字要看得出是在講某個模型（正好是已知名稱、重設關鍵字，或跟某個名稱很像）才當成指令，所以 `/bot model 是什麼意思` 會照常送給模型回答。真的想強制當指令就加斜線：`/bot /model xxx`。

### 網頁搜尋

`/bot {"web":true} <問題>` 讓模型自己上網查。目前支援的是 Claude 全系列與
DeepSeek 兩個模型（`/bot models` 清單上標 `🔎` 的）。不支援的模型不會報錯，
只會在模型那行註記「已忽略 web」。

```
/bot {"web":true} 今天有什麼重大科技新聞？
```

回覆標頭會寫出實際搜了幾次：

```
🤖 DeepSeek Flash（deepseek-flash · DeepSeek 深度求索） · 🔎 搜尋 2 次
```

**DeepSeek 的搜尋是走另一個端點的。** 它的內建搜尋只存在於 Anthropic 相容端點
（`https://api.deepseek.com/anthropic`）—— OpenAI 相容端點送 `web_search` 會被
擋下（`400 unknown variant web_search, expected function`），Responses 端點收下
但實際不搜（官方文件寫明 Ignored）。所以 `web:true` 時整個請求會改用 Anthropic
協定送，關掉搜尋就回到原本的 OpenAI 端點。這件事包在 `providers.py` 的
`web_endpoint` 設定裡，用起來沒有差別。

**搜尋很吃 token。** 搜尋結果會整段進到輸入裡 —— 實測同一個問題，關搜尋是 49
個輸入 token，開搜尋變成 18,802 個，延遲從 2.5 秒變 7.1 秒。`max_tokens` 太小時
模型可能把額度花在思考與搜尋上、還沒寫到正文就被截斷，這時會回一段說明而不是
空白。預設的 16000 夠用。

### 要加、刪或改模型？

全部在 [`providers.py`](providers.py) 一個檔案裡：

- `PROVIDERS`：廠家。`kind` 決定走哪條路徑（`anthropic` 用官方 SDK；`openai` 用 OpenAI 相容的 chat.completions，中國幾家都是這種），另外有 base_url、金鑰環境變數、幣別。
- `MODELS`：模型。掛在某個廠家底下，帶 `aliases`（短別名）與 `prices`（每百萬 token）。

新增一家 OpenAI 相容的廠家只要在 `PROVIDERS` 加一筆 base_url + 金鑰變數，`MODELS` 再加幾筆模型即可，不用動 `llm.py`。

⚠️ **定價是寫入當下的公告價**，廠家調價、你有企業折扣或階梯計價時都不會自動更新 —— 直接改 `MODELS` 裡的 `prices` 即可；設成 `None` 則只顯示 token 數不顯示金額。

### 註冊（access control）

沒有預設白名單；除了 `BOT_ACCOUNT` 本人，所有用戶第一次使用都必須註冊。註冊口令設在 `.env` 的 `SIGNUP_CODE`（不分大小寫）；沒設定就關閉自助註冊，只有 `BOT_ACCOUNT` 能用。

- 第一次傳 `/bot hi` → 收到「你目前不是註冊用戶，請輸入註冊口令後再使用。」
- 傳 `/bot <SIGNUP_CODE>` → 「註冊成功，現在可以使用 chatbot。」之後即可正常使用。

## 手動驗收手冊（需在有權限的 macOS 上執行）

1. **啟動自測**：`uv run main.py` → 印 ready 訊息 → 自動送出 `/bot Good day!` → 數秒內收到帶 `To:` / `Chat Info:` / usage / cost 標頭的回覆。
2. **靜默忽略**：傳一般訊息（無 `/bot` 前綴）→ bot 完全不反應。
3. **秒級偵測**：`/bot 你好` → 秒級收到回覆（非固定輪詢延遲），回覆內容前有 usage/cost 標頭。
4. **對話指令**：`/bot new 測試` → `/bot list`（看到 `*` 標記）→ `/bot use <id>` → `/bot current` → `/bot rename <id> 新名` → `/bot delete <id>` 全部按文案回覆。
5. **歷史注入**：連續兩次 `/bot` 問答，第二次回答能接住第一次的上下文；`/bot {"history":0} ...` 則不帶。
6. **註冊牆**：任何非 `BOT_ACCOUNT` 的帳號第一次傳 `/bot hi` → 收到註冊提示；傳 `/bot <SIGNUP_CODE>` → 註冊成功，之後可正常使用。
7. **自問自答**：從 `BOT_ACCOUNT` 自己傳 `/bot 測試` → 免註冊直接得到回答；檢查 `chatbot.db` 的 `messages` 表，該次來回恰好兩筆（1 筆 user + 1 筆 assistant），且 bot 的回覆不會再觸發新一輪問答（無自我迴圈）。
8. **VPN 斷線**：關閉 VPN（或斷網）→ `/bot hi` → 收到含「請手動開啟 VPN 後再試」的錯誤回覆，程式不崩潰。
9. **紀錄一致**：`chatbot.db` 中 `messages` / `requests` 有對應紀錄，`requests.cost` 與回覆中的 `💰 Cost` 一致。
10. **模型清單**：`/bot models` → 看到分廠家的清單，沒填金鑰的廠家標「⚠️ 未設 XXX_API_KEY」，本對話使用中的模型標 `*`。
11. **切換模型**：`/bot model ds` → 回「已改用 DeepSeek Chat」→ `/bot 你好` → 回覆第一行是 `🤖 DeepSeek Chat`、成本以 `¥` 計 → `/bot current` 顯示同一個模型 → `/bot model 預設` 改回全域預設。
12. **模型記在對話上**：`/bot model ds` → `/bot new 另一個` → 這個新對話回到全域預設 → `/bot use <舊 id>` → `/bot current` 仍是 DeepSeek。
13. **歧義保護**：`/bot model 是什麼意思` → 得到模型的回答（不是指令回應）。
14. **單則覆蓋**：對話設在 DeepSeek 時傳 `/bot {"model":"haiku"} 你好` → 這則由 Haiku 回答，下一則自動回到 DeepSeek。
15. **DeepSeek 搜尋**：`/bot model ds` → `/bot {"web":true} 今天有什麼重大科技新聞？` → 回覆標頭出現 `🔎 搜尋 N 次`，內容是今天的事，輸入 token 明顯變大（上萬）。
16. **搜尋關閉的對照**：同一個問題不帶 `web` → 沒有 `🔎`，模型答不出今天的事。
17. **不支援的模型**：`/bot {"model":"qwen","web":true} 你好` → 模型那行出現「已忽略 web」，不報錯。
18. **版本**：`/bot --version` → `chatbot-claude v1.3.0`。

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
- **收到「Anthropic 回 403」** → 沒開 VPN、所在地區被擋，或金鑰無效。開 VPN，或直接 `/bot model ds` 換成中國直連的模型（切換不需要連網）。
- **`/bot model xxx` 被當成問題拿去問模型** → 名字要看得出是模型（打錯字沒關係，會給建議）。強制當指令：`/bot /model xxx`。
- **VPN 檢查只針對 Anthropic**：用 DeepSeek、通義千問等中國直連廠家時，這個檢查不會執行，連線失敗的錯誤訊息也不會叫你去開 VPN。
- **VPN 檢查開關**：VPN guard 預設**關閉**（每次呼叫前的探測會拖慢回應）。VPN 常斷線時可在 `.env` 設 `ANTHROPIC_ROUTE_CHECK=1` 重新啟用；背景監控 thread 另用 `ANTHROPIC_ROUTE_MONITOR=1` 啟用。關閉時斷線錯誤仍會被攔下並回覆用戶，只是少了事前的路由探測。
