# 任務:從零建立「macOS iMessage × Claude」聊天機器人

請在目前(空的)專案目錄中,一次性生成一個完整可運行的 Python 專案。這是一個跑在 macOS 本機的 iMessage bot:監聽本機 Messages 資料庫的新訊息,凡是以 `/bot ` 開頭的訊息就交給 Claude Messages API 回答,再透過 AppleScript 從 Messages App 回覆。以下規格是完整的,請不要自行增減功能;規格未提及的實作細節你可以自行決定,但行為必須符合驗收清單。

---

## 0. 執行環境與限制

- 平台:**macOS**(必須登入 iMessage 的那台機器)。
- 執行方式:`uv run main.py`,長駐前景程序,Ctrl-C 乾淨退出(關閉 DB 連線並印出訊息)。
- 專案用 **uv** 管理:`pyproject.toml`,`requires-python = ">=3.11"`,依賴:
  - `anthropic>=0.69.0`
  - `python-dotenv>=1.2.2`
  - `watchdog>=4.0`
  - `pytypedstream`(import 名稱是 `typedstream`)
- 金鑰放 `.env`:`ANTHROPIC_API_KEY=...`(用 python-dotenv 載入)。請同時生成 `.env.example` 與 `.gitignore`(忽略 `.env`、`*.db*`、`__pycache__/`)。
- macOS 權限需求(寫進 README):
  1. **完全磁碟取用權(Full Disk Access)** 給執行 bot 的終端 App —— 否則無法讀 `~/Library/Messages/chat.db`。開檔失敗且錯誤訊息含 "authorization denied" 時,要拋自訂例外 `MessagesDatabaseAccessError`,主程式攔截後印出中文指引(到「系統設定 > 隱私權與安全性 > 完全磁碟取用權」加入終端 App)再以 exit code 1 退出。
  2. **Messages 自動化權限**(第一次跑 osascript 時 macOS 會跳授權)。

## 1. 專案結構(模組職責)

| 檔案 | 職責 |
|---|---|
| `main.py` | 進入點:初始化、啟動 watcher、主處理迴圈、指令分派、回覆格式化 |
| `watcher.py` | FSEvents 事件驅動:watchdog 監看 Messages DB 變動,喚醒主迴圈 |
| `imessage_db.py` | 唯讀開啟 `~/Library/Messages/chat.db`,ROWID 游標查新訊息 |
| `textextract.py` | 從 `text` / `attributedBody` 精確取出訊息全文;`/bot` 前綴判斷 |
| `store.py` | 應用自己的 SQLite(`chatbot.db`):users / chats / conversations / messages / requests / conversation_states |
| `llm.py` | Claude Messages API 呼叫、usage/cost 計算與格式化 |
| `sender.py` | AppleScript 送 iMessage |
| `vpn_guard.py` | 呼叫 API 前檢查 api.anthropic.com 可達性 |
| `config.py` | 所有常數(見附錄,**原樣照抄**) |
| `utils.py` | log、chat alias、成本計算 |

## 2. 事件驅動收訊(核心改進之一:不用固定輪詢)

**禁止**用 `while True: ...; time.sleep(2)` 的固定間隔輪詢。改成:

1. `watcher.py` 用 watchdog 的 `Observer` 監看目錄 `~/Library/Messages/`(非遞迴即可)。Messages 開 WAL 模式,新訊息先寫進 `chat.db-wal`,所以事件過濾條件:檔名為 `chat.db-wal` 或 `chat.db` 的 modified/created 事件。
2. 事件 handler 只做一件事:`threading.Event.set()` 喚醒主迴圈(天然 debounce:多個連續事件只會喚醒一次)。
3. 主迴圈:`event.wait(timeout=45)` —— 被事件喚醒**或** 45 秒 fallback 超時,都走同一條路徑:`event.clear()` 後用 ROWID 游標查一次新訊息。fallback 是保險,防 FSEvents 漏事件。
4. 去重不依賴喚醒來源:靠 ROWID 游標單調遞增 + `chatbot.db` 的 `imessage_rowid` unique index 雙保險。
5. 效果:新訊息到回覆的偵測延遲 < 1 秒;閒置時不做任何 SQL 查詢。

## 3. iMessage 資料庫讀取

- 路徑 `~/Library/Messages/chat.db`,以 `sqlite3.connect(f"file:{path}?mode=ro", uri=True)` 唯讀開啟。
- 啟動時取游標初值:`SELECT MAX(ROWID) FROM message`(空值當 0)。
- 查新訊息 SQL(照抄):

```sql
SELECT
    message.ROWID,
    message.text,
    message.attributedBody,
    message.is_from_me,
    handle.id,
    chat.ROWID,
    chat.chat_identifier,
    chat.display_name
FROM message
JOIN chat_message_join
    ON message.ROWID = chat_message_join.message_id
JOIN chat
    ON chat.ROWID = chat_message_join.chat_id
LEFT JOIN handle
    ON handle.ROWID = message.handle_id
WHERE message.ROWID > ?
ORDER BY message.ROWID ASC
```

- 每處理一列就把游標更新成 `max(游標, rowid)`。

## 4. 精確文字擷取(核心改進之二:捨棄 `<end>` 分隔符)

**禁止**把 `attributedBody` 整個 blob 硬做 UTF-8 decode 再用 regex 框字 —— 那是舊版的錯誤做法。正確做法:

1. `text` 欄位有值 → 直接用,它就是乾淨全文。
2. `text` 為 NULL 且 `attributedBody` 有值 → 用 `typedstream` 套件反序列化這個 NSAttributedString 的 typedstream blob:

```python
import typedstream

def decode_attributed_body(blob):
    if not blob:
        return None
    try:
        ts = typedstream.unarchive_from_data(bytes(blob))
    except Exception:
        return None
    # 走訪 unarchive 結果,取出第一個字串值(NSString / NSMutableString)
    for obj in getattr(ts, "contents", []):
        value = getattr(obj, "value", None)
        if isinstance(value, str):
            return value
        inner = getattr(value, "string", None)
        if isinstance(inner, str):
            return inner
    return None
```

(以上是骨架;若套件回傳結構略有不同,請自行遞迴走訪找出第一個 `str`,但**不得**退回「UTF-8 硬 decode + regex」。)

3. 兩者都拿不到 → 略過該訊息。

### 觸發判斷(取代 `<end>` regex)

拿到精確全文後:

```python
def extract_bot_prompt(msg):
    if not msg:
        return None
    stripped = msg.strip()
    if stripped == "/bot":
        return ""          # 視為 help
    if stripped.startswith("/bot "):
        return stripped[len("/bot "):].strip()
    return None
```

不以 `/bot ` 開頭的訊息一律靜默忽略。**任何地方都不得出現 `<end>`。**

## 5. 指令協定

訊息格式:`/bot <內容>`。`<內容>` 依序判斷:

1. **對話管理指令**(見第 7 節)→ 執行指令並回覆,不呼叫 LLM。
2. 其他 → 當作 prompt 丟給 Claude。

prompt 支援兩種行內語法(在丟給 LLM 前解析,函式名 `parse_prompt_v2`):

- **行內設定**:prompt 中第一個 `{...}` 若是合法 JSON,取出後與 `DEFAULT_CONFIG` 合併(user 設定優先),並從 prompt 移除該段。例:`/bot {"model":"claude-sonnet-5","web":true} 今天台北天氣`。JSON 解析失敗就原樣保留當普通文字。
- **`---` 分隔**:prompt 含 `---` 時,只保留第一個 `---` 之後的文字。

可用設定鍵:`model`、`web`、`effort`、`show_usage`、`show_cost`、`max_tokens`、`history`(新增:整數,覆蓋本次歷史注入則數;`0` 表示這一則不帶歷史)。

## 6. bot 專用帳號、註冊流程(access control)

### bot 專用帳號

`BOT_ACCOUNT`(從環境變數 `BOT_ACCOUNT` 讀取,必填、沒有預設值;沒設定時 `main()` 印出原因後結束)身兼三個角色:

1. **收訊主體**:這台 Mac 的 Messages 登入帳號,chat.db 裡的訊息都是它收到/送出的。
2. **送信服務**:AppleScript 用 `service id "<BOT_ACCOUNT>"` 選擇送信帳號(見第 10 節)。
3. **也可以是 user(自問自答)**:`is_from_me=1` 的訊息一律視為 BOT_ACCOUNT 本人發的,若是 valid prompt 就走完全相同的問答流程,bot 回答自己。

### 自問自答的回音防護(重要)

bot 送出的回覆本身也會以 `is_from_me=1` 的新 row 出現在 chat.db,被 watcher 再次撿到。必須靠以下三層防護避免自我迴圈與重複紀錄,缺一不可:

1. **回覆永遠以 `To: ` 標頭開頭**(第 10 節格式),不可能以 `/bot ` 開頭 → 回音不會再觸發 bot。這是硬性不變量:所有回覆路徑(含錯誤訊息、註冊提示、指令回覆)都必須先加標頭或至少保證不以 `/bot ` 開頭。
2. **非 `/bot` 開頭的訊息完全不寫入 `chatbot.db`** → 回音 row 不會被當成新訊息再記一次;assistant 回覆在送出當下已用 `create_message(role="assistant")` 記錄過一次,僅此一次。
3. **`imessage_rowid` unique index**:同一則 iMessage row 絕不會寫成兩筆 user 訊息(事件 + fallback 重疊時的最後保險)。

### 註冊流程

- **沒有預設白名單**(不存在 `DEFAULT_ALLOWED_USERS` 這種東西):所有用戶第一次使用都必須註冊。唯一例外是 `BOT_ACCOUNT` 自己 —— `store.py` 啟動時把它 seed 成 `is_allowed=1`,否則啟動自測 `/bot Good day!` 會被註冊牆擋下。
- 用戶身分:自己發的訊息(`is_from_me=1`)用 `BOT_ACCOUNT`;別人發的用 `handle.id`(fallback:chat_identifier、chat display_name)。ID 一律先正規化:小寫、去空白;含 `@` 視為 email 原樣保留,否則去掉空白、`-`、`()`(電話號碼)。
- 非 allowed 用戶送 `/bot ...`:
  - 內容含註冊口令 `SIGNUP_CODE`(環境變數,讀入時去空白轉小寫,與小寫後的訊息比對;未設定則一律視為不含) → 設 `is_allowed=1`,回覆 `註冊成功，現在可以使用 chatbot。`
  - 否則回覆 `你目前不是註冊用戶，請輸入註冊口令後再使用。`
  - 兩種情況都要把來回訊息寫進 `chatbot.db`,且不呼叫 LLM。

## 7. 對話管理指令

`/bot` 後的第一個 token 若命中下列別名(不分大小寫,允許再帶一個 `/` 前綴如 `/bot /new`),即為指令:

```python
CONVERSATION_COMMANDS = {
    "new":     {"new", "新增"},
    "list":    {"list", "ls", "列表", "清單"},
    "use":     {"use", "select", "switch", "選擇", "切換"},
    "delete":  {"delete", "del", "rm", "刪除"},
    "rename":  {"rename", "改名"},
    "current": {"current", "目前", "當前"},
    "help":    {"help", "commands", "指令"},
}
```

歧義保護(避免把普通句子誤判成指令),沿用這套規則:

- 帶 `/` 前綴(如 `/bot /use 3`)→ 無條件視為指令。
- `list` / `current` / `help`:後面**不能**再有其他文字,否則當 prompt。
- `use` / `delete`:第一個參數必須是整數 id,否則當 prompt。
- `rename`:格式須為 `<id> <新名稱>`;例外:中文別名 `改名` 後面只要有文字即可(此時改當前對話)。
- `new`:後面文字(可空)當新對話名稱;空的話用 `新對話 MM/DD HH:MM`(當下時間)。

行為(每個 (user, chat) 組合有一個 active conversation,存在 `conversation_states`):

- `new [名稱]`:建立並切換,回 `已新增並切換到對話 #<id>：<名稱>`
- `list`:最多列 20 筆(未刪除、該 user+chat 的),active 那筆行首標 `*`,格式 `* #<id> <名稱> (<訊息數> 則)`,首行 `對話清單：`,末行 `使用 /bot use <id> 切換對話。`;沒有對話時回 `目前沒有對話。`
- `use <id>`:切換;找不到回 `找不到可切換的對話 #<id>。`;id 缺失回 `請提供要切換的對話 id，例如：/bot use 3`
- `delete <id>`:軟刪除(設 `deleted_at`),回刪除結果 + 目前 active 對話;找不到回 `找不到可刪除的對話 #<id>。`
- `rename <id> <名稱>` 或 `改名 <名稱>`:改名;缺名稱回 `請提供新名稱，例如：/bot rename 3 專案討論`
- `current`:回 `目前對話：#<id> <名稱> (<訊息數> 則)`
- `help`:列出全部指令用法(用 `/bot` 前綴)。
- 沒有 active conversation 時自動建立一個,預設名稱 `未命名聊天`。

## 8. 歷史注入(新設計:預設帶歷史,狀態全部持久化)

- `DEFAULT_CONFIG["history"] = 10`:每次問答**預設**自動帶入 active conversation 最近 10 則訊息(user+assistant,依時間序)。
- 行內設定 `{"history": N}` 可逐次覆蓋(`0` = 本次不帶)。
- **不得**有任何 in-memory 的計數器或 session 狀態 —— 程式重啟後行為必須完全一致,一切狀態只存在 `chatbot.db`。
- 組 messages 時(函式 `build_input`):
  - 歷史中 assistant 訊息要先剝掉回覆時加的裝飾標頭(`To: `、`Chat Info:`、`Input `、`💰 Cost` 開頭的行/段),只留正文。
  - 歷史中 user 訊息要先過 `parse_prompt_v2` 拿乾淨 prompt。
  - Anthropic 要求 messages 以 user 開頭:丟掉開頭多餘的 assistant 訊息。
  - 最後 append 本次的 user prompt。

## 9. LLM 呼叫(`llm.py`)

- `Anthropic(timeout=float(os.getenv("ANTHROPIC_REQUEST_TIMEOUT", "60")))`,金鑰從環境變數取。
- 每次呼叫前先過 VPN guard(第 12 節);`APIConnectionError` / `APITimeoutError` 要包成 `AnthropicRouteUnavailable`,訊息提示 VPN 可能斷線。
- 模型能力判斷:`claude-haiku` 開頭的模型**不支援** adaptive thinking / effort / 新版 web_search;其餘(Opus / Sonnet / Fable)支援。
- kwargs 組裝:
  - `config["web"]` 為真 → 加 server tool `{"type": <t>, "name": "web_search"}`,`<t>` 進階模型用 `web_search_20260209`,Haiku 用 `web_search_20250305`。
  - 進階模型 → `thinking={"type": "adaptive"}`、`output_config={"effort": config["effort"]}`。
- `max_tokens` 取 config(預設 16000)。
- **pause_turn 續跑**:`stop_reason == "pause_turn"` 時把 `res.content` 以 assistant 訊息接回 messages 重送,最多續 3 次。
- 回傳 dataclass `BotAnswer(text, metadata)`:
  - `text` = usage/cost 標頭(依 `show_usage` / `show_cost`)+ 回答正文(串接所有 `type=="text"` 的 content block)。
  - usage 標頭格式:`Input {n}   Cached {n}   Cache Write {n}\nOutput {n}\nTotal: {n}\n`(注意 Anthropic 的 `input_tokens` 已排除快取;cached = `cache_read_input_tokens`,cache_write = `cache_creation_input_tokens`,total = 四者相加)。
  - cost 標頭:`💰 Cost $X.XXXXXX\n= (Input n * rate + Cached n * rate [+ Cache Write n * rate ] + Output n * rate) / 1M\n`,費率查 `MODEL_PRICES`(單位:每百萬 tokens 美金),rate 顯示時去掉尾端多餘的 0。
  - `metadata` 記錄:response_id、model、effort、web_enabled、latency_ms、各類 token 數、各項成本與費率、`raw_usage_json`(usage 的 JSON dump)—— 對應 `requests` 表欄位。

## 10. 回覆格式與傳送

- 回覆本文組裝(`format_bot_reply`):

```
To: <發問者身分>
Chat Info: #<conversation_id> <對話名稱> (<訊息數> 則) (累計：<本次注入歷史則數>)
<BotAnswer.text>
```

  - `To:` 後面是**發問者的 iMessage ID**(優先 `handle.id`;fallback 依序:user 的 display_name、user_identity),不是訊息內容。
  - `BotAnswer.text` 開頭是第 9 節的 usage / cost 區塊(依 `show_usage` / `show_cost` 開關),空一行後才是回答正文。
  - 完整範例(實際送出的訊息長這樣):

```
To: work-account@example.com
Chat Info: #13 0616 (233 則) (累計：10)
Input 10   Cached 0   Cache Write 0
Output 20
Total: 30
💰 Cost $0.000110
= (Input 10 * 1 + Cached 0 * 0.1 + Output 20 * 5) / 1M

<回答正文>
```

  總長截斷到 15000 字(header 優先保留)。
- `sender.py`:`send(chat_name, text, recipient_id=None)` 用 `subprocess.run(["osascript", "-e", script], timeout=20)`:
  - 文字先做 AppleScript 跳脫(`\` → `\\`、`"` → `\"`、換行 → `\n`)。
  - `recipient_id` 有值(1:1 對話)→ 先以 `service id "<BOT_ACCOUNT>"` 找服務,失敗 fallback 到 `1st service whose description is "E:<BOT_ACCOUNT>"`,再 `send ... to buddy`。
  - 否則(群組)→ `send "<text>" to chat "<chat_name>"`。
  - 判斷 1:1:`handle.id` 存在且正規化後等於 chat_identifier 或 chat 目標名 → `recipient_id = handle.id`。
  - 主程式包 `safe_send`:任何送信例外只印 log 不中斷主迴圈。
- 主迴圈對每則有效訊息的完整流程:取/建 user → 非 allowed 走註冊流程 → 取/建 chat(套 `CHAT_ALIAS`)→ 指令?→ 執行指令回覆;否則:取 active conversation → 依 config 取歷史 → 寫入 user 訊息(含 `imessage_rowid`、direction、raw_content=原始全文)→ 呼叫 LLM → 送回覆 → 寫入 assistant 訊息 → 寫入 `requests` log。LLM/送信階段的例外要 catch 住:把錯誤訊息存 DB 並回傳給用戶,主迴圈繼續。
- 啟動時 bot 自我測試:`safe_send('iPhone', '/bot Good day!')`(bot 會收到自己這則訊息並回答,驗證整條鏈路)。

## 11. 應用資料庫(`chatbot.db`,與程式同目錄)

`sqlite3`,`row_factory = sqlite3.Row`,`PRAGMA foreign_keys = ON`。啟動時 `CREATE TABLE IF NOT EXISTS` 建表(直接用以下**最終** schema,不需要遷移邏輯):

```sql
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
    model TEXT,
    effort TEXT,
    web_enabled INTEGER,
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
```

- `get_or_create_user` 用 `INSERT ... ON CONFLICT(imessage_id) DO UPDATE`(is_allowed 只升不降;首次變 allowed 時填 `allowed_at`)。
- 寫入含 `imessage_rowid` 的訊息撞 unique index 時視為重複、靜默略過(這是事件驅動 + fallback 的去重保險)。

## 12. VPN guard(`vpn_guard.py`)

呼叫 Anthropic API 前確認網路路由可達(使用者靠 VPN 連外,常斷線):

- `probe`:GET `https://api.anthropic.com/v1/models`(不帶 key),HTTP **200 或 401 都算可達**(401 = 沒帶 key 但網路通)。用 stdlib `urllib`,timeout 8 秒。
- 結果快取(thread-safe),預設 30 秒內不重測;`ensure_anthropic_route()` 在每次 API 呼叫前執行(不吃快取,即 max_age=0),不可達就拋 `AnthropicRouteUnavailable`,錯誤訊息含 `請手動開啟 VPN 後再試。`
- 全部參數可用環境變數覆蓋:`ANTHROPIC_ROUTE_CHECK_HOST` / `ANTHROPIC_ROUTE_CHECK_PATH` / `ANTHROPIC_ROUTE_CHECK_TIMEOUT` / `ANTHROPIC_ROUTE_CHECK_CACHE_SECONDS`。
- 附一個可選的背景監控 thread(daemon):每 60 秒測一次,連續失敗 2 次觸發 on_change callback,恢復時再觸發一次;`ANTHROPIC_ROUTE_MONITOR=0` 可停用。間隔與門檻用 `ANTHROPIC_ROUTE_MONITOR_INTERVAL` / `ANTHROPIC_ROUTE_MONITOR_FAIL_THRESHOLD` 覆蓋。
- 為 vpn_guard 寫 unittest(mock urlopen,涵蓋 200/401/403/timeout/快取行為)。

## 13. 常數附錄(`config.py`,原樣照抄)

```python
import json
import os
from dotenv import load_dotenv

load_dotenv()

# 聊天室名稱 → 代號(JSON),例如 CHAT_ALIAS='{"家人群組": "family"}'
CHAT_ALIAS = json.loads(os.getenv("CHAT_ALIAS") or "{}")

# 註冊口令;留空代表關閉自助註冊
SIGNUP_CODE = os.getenv("SIGNUP_CODE", "").strip().lower() or None

SIGNUP_REQUIRED_MESSAGE = "你目前不是註冊用戶，請輸入註冊口令後再使用。"

SIGNUP_SUCCESS_MESSAGE = "註冊成功，現在可以使用 chatbot。"

# bot 專用帳號:收訊主體、AppleScript 送信服務、唯一免註冊的帳號。必填。
BOT_ACCOUNT = os.getenv("BOT_ACCOUNT", "").strip() or None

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
```

## 14. 驗收清單(生成後請逐項自我檢查)

程式碼層面:

1. 全專案 `grep "<end>"` 零命中;`grep "time.sleep"` 不出現在主收訊路徑(只允許在 vpn_guard 監控 thread)。
2. 觸發判斷是 `startswith("/bot ")`,無 regex 抓取 prompt。
3. `attributedBody` 走 typedstream 解析,無 `decode("utf-8", errors="ignore")`。
4. 無任何 in-memory 對話狀態(重啟後 active conversation 與歷史行為不變)。
5. `uv run python -c "import main"` 不觸發副作用錯誤(或以 `if __name__ == "__main__"` 保護進入點)。
6. vpn_guard 的 unittest 全綠。

行為層面(需在有權限的 macOS 上手動驗證,README 要寫這份手冊):

7. 啟動 → 印 ready 訊息 → 自動送出 `/bot Good day!` → 數秒內收到帶 `To:` / `Chat Info:` / usage / cost 標頭的回覆。
8. 傳一般訊息(無 `/bot` 前綴)→ bot 完全不反應。
9. `/bot 你好` → 秒級偵測(非固定輪詢延遲),回覆內容前有 usage/cost 標頭。
10. `/bot new 測試` → `/bot list`(看到 `*` 標記)→ `/bot use <id>` → `/bot current` → `/bot rename <id> 新名` → `/bot delete <id>` 全部按第 7 節文案回覆。
11. 連續兩次 `/bot` 問答後,第二次回答能接住第一次的上下文(預設歷史注入);`/bot {"history":0} ...` 則不帶。
12. 任何非 `BOT_ACCOUNT` 的帳號第一次傳 `/bot hi` → 收到註冊提示;傳 `/bot <SIGNUP_CODE>` → 註冊成功,之後可正常使用(全專案不存在預設白名單)。
13. **自問自答**:從 `BOT_ACCOUNT` 自己傳 `/bot 測試` → 免註冊直接得到回答;檢查 `chatbot.db` 的 `messages` 表,該次來回**恰好兩筆**(1 筆 user + 1 筆 assistant),且 bot 的回覆不會再觸發新一輪問答(無自我迴圈)。
14. 關閉 VPN(或斷網)→ `/bot hi` → 收到含「請手動開啟 VPN 後再試」的錯誤回覆,程式不崩潰。
15. `chatbot.db` 中 `messages` / `requests` 有對應紀錄,`requests.cost` 與回覆中的 `💰 Cost` 一致。
