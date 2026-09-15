"""模型選擇：指令解析、對話層記憶、優先序，以及 OpenAI 相容路徑的 usage 正規化。"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm
import main
import providers
from config import DEFAULT_CONFIG
from store import Store


class ParseModelCommandTest(unittest.TestCase):
    def test_models_是指令(self):
        self.assertEqual(main.parse_command("models"), ("models", {}))
        self.assertEqual(main.parse_command("模型清單"), ("models", {}))

    def test_models_後面有字就不是指令(self):
        """「models 有哪些便宜的」是問題，不是指令。"""
        self.assertIsNone(main.parse_command("models 有哪些便宜的"))

    def test_model_單獨出現是查詢(self):
        self.assertEqual(main.parse_command("model"), ("model", {"name": None}))

    def test_model_加認得的名字是切換(self):
        self.assertEqual(main.parse_command("model ds"), ("model", {"name": "ds"}))
        self.assertEqual(
            main.parse_command("模型 claude-sonnet-5"), ("model", {"name": "claude-sonnet-5"})
        )

    def test_model_加重設關鍵字(self):
        self.assertEqual(main.parse_command("model 預設"), ("model", {"name": "預設"}))

    def test_model_加不認得的字是問題不是指令(self):
        """歧義保護：/bot model 是什麼 應該送去給模型回答。"""
        self.assertIsNone(main.parse_command("model 是什麼意思"))
        self.assertIsNone(main.parse_command("model 幫我解釋"))

    def test_斜線前綴強制當指令(self):
        """帶 / 就算名字打錯也當指令，好回覆明確的錯誤訊息。"""
        self.assertEqual(main.parse_command("/model 亂打的名字"), ("model", {"name": "亂打的名字"}))

    def test_佔位符的角括號會被剝掉(self):
        """實際踩到的坑：使用者把說明裡的 <名稱> 連角括號一起複製，
        整句於是被當成問題送給模型回答。"""
        self.assertEqual(
            main.parse_command("model <deepseek-flash>"),
            ("model", {"name": "deepseek-flash"}),
        )

    def test_各種引號括號都剝掉(self):
        for raw, expected in [
            ("model 「ds」", "ds"),
            ('model "sonnet"', "sonnet"),
            ("model `haiku`", "haiku"),
            ("model （ds）", "ds"),
            ("model [ds]", "ds"),
            ("model ds。", "ds"),
        ]:
            self.assertEqual(main.parse_command(raw), ("model", {"name": expected}), raw)

    def test_打錯字會被當成指令而不是問題(self):
        """打錯的模型名跟已知名稱很像，應該回「你是不是要…」而不是丟給模型。"""
        parsed = main.parse_command("model deepseek-flsh")
        self.assertEqual(parsed, ("model", {"name": "deepseek-flsh"}))

    def test_剝掉裝飾後仍不像模型名的還是問題(self):
        self.assertIsNone(main.parse_command("model 你好"))
        self.assertIsNone(main.parse_command("model 是什麼意思"))

    def test_原本的指令沒被影響(self):
        self.assertEqual(main.parse_command("list"), ("list", {}))
        self.assertEqual(main.parse_command("use 3"), ("use", {"id": 3}))
        self.assertEqual(main.parse_command(""), ("help", {}))


class ConversationModelTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "t.db"))
        self.user = self.store.get_or_create_user("tester@example.com", is_allowed=1)
        self.chat = self.store.get_or_create_chat("42")

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def _conv(self):
        return self.store.get_active_conversation(self.user["id"], self.chat["id"])

    def _run(self, command, args):
        return main.execute_command(self.store, self.user, self.chat, command, args)

    def test_沒設定時用全域預設(self):
        self.assertEqual(main.conversation_model(self._conv()), DEFAULT_CONFIG["model"])

    def test_切換後持久化(self):
        self._run("model", {"name": "ds"})
        self.assertEqual(self._conv()["model"], "deepseek-flash")
        self.assertEqual(main.conversation_model(self._conv()), "deepseek-flash")

    def test_用別名切換會存成正式_key(self):
        self._run("model", {"name": "SONNET"})
        self.assertEqual(self._conv()["model"], "claude-sonnet-5")

    def test_重設回全域預設(self):
        self._run("model", {"name": "ds"})
        self._run("model", {"name": "預設"})
        self.assertIsNone(self._conv()["model"])
        self.assertEqual(main.conversation_model(self._conv()), DEFAULT_CONFIG["model"])

    def test_切換到不存在的模型不會寫進去(self):
        reply = self._run("model", {"name": "gpt-9000"})
        self.assertIn("找不到模型", reply)
        self.assertIsNone(self._conv()["model"])

    def test_帶角括號也能切換(self):
        self._run("model", {"name": "<deepseek-v4-pro>"})
        self.assertEqual(self._conv()["model"], "deepseek-v4-pro")

    def test_打錯字會給建議(self):
        reply = self._run("model", {"name": "deepseek-flsh"})
        self.assertIn("你是不是要打 deepseek-flash", reply)
        self.assertIsNone(self._conv()["model"])

    def test_切換模型完全不碰網路(self):
        """沒 VPN 時也必須切得動：這條路徑只有 DB 與註冊表查詢。"""
        llm.reset_clients()
        self._run("model", {"name": "ds"})
        self.assertEqual(self._conv()["model"], "deepseek-flash")
        self.assertEqual(llm._clients, {})

    def test_沒金鑰會附警告(self):
        os.environ.pop("DEEPSEEK_API_KEY", None)
        reply = self._run("model", {"name": "ds"})
        self.assertIn("DEEPSEEK_API_KEY", reply)

    def test_每個對話各自記(self):
        first = self._conv()
        self._run("model", {"name": "ds"})
        second = self.store.create_conversation(self.user["id"], self.chat["id"], "另一個")
        self.store.set_active_conversation(self.user["id"], self.chat["id"], second["id"])
        self._run("model", {"name": "haiku"})
        self.assertEqual(self.store.get_conversation(first["id"])["model"], "deepseek-flash")
        self.assertEqual(self.store.get_conversation(second["id"])["model"], "claude-haiku-4-5")

    def test_models_清單標出本對話模型(self):
        self._run("model", {"name": "ds"})
        self.assertIn("* deepseek-flash", self._run("models", {}))

    def test_行內設定贏過對話設定(self):
        conv = self._conv()
        self.store.set_conversation_model(conv["id"], "deepseek-flash")
        defaults = dict(DEFAULT_CONFIG)
        defaults["model"] = main.conversation_model(self._conv())
        _, config = main.parse_prompt_v2('{"model":"sonnet"} 你好', defaults)
        self.assertEqual(config["model"], "sonnet")

    def test_沒行內設定就用對話設定(self):
        conv = self._conv()
        self.store.set_conversation_model(conv["id"], "deepseek-flash")
        defaults = dict(DEFAULT_CONFIG)
        defaults["model"] = main.conversation_model(self._conv())
        _, config = main.parse_prompt_v2("你好", defaults)
        self.assertEqual(config["model"], "deepseek-flash")


class MigrationTest(unittest.TestCase):
    def test_舊資料庫會自動補欄位(self):
        """v1 的 chatbot.db 沒有 conversations.model，開啟時要 ALTER 補上。"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            conn = sqlite3.connect(path)
            conn.executescript(
                """
                CREATE TABLE conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER,
                    name TEXT NOT NULL,
                    created_at DATETIME,
                    updated_at DATETIME,
                    deleted_at DATETIME
                );
                CREATE TABLE requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER,
                    user_message_id INTEGER,
                    model TEXT,
                    created_at DATETIME
                );
                INSERT INTO conversations (user_id, name) VALUES (1, '舊對話');
                """
            )
            conn.commit()
            conn.close()

            store = Store(path)
            try:
                cols = {r["name"] for r in store.conn.execute("PRAGMA table_info(conversations)")}
                self.assertIn("model", cols)
                req_cols = {r["name"] for r in store.conn.execute("PRAGMA table_info(requests)")}
                self.assertIn("provider", req_cols)
                self.assertIn("currency", req_cols)
                row = store.conn.execute(
                    "SELECT name, model FROM conversations WHERE id = 1"
                ).fetchone()
                self.assertEqual(row["name"], "舊對話")   # 舊資料沒被動到
                self.assertIsNone(row["model"])
            finally:
                store.close()


# --- OpenAI 相容路徑：用假 client 驗 usage 正規化，不打真的 API ---

class _FakeUsage:
    def __init__(self, prompt, cached, completion, reasoning=None):
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.prompt_tokens_details = type("D", (), {"cached_tokens": cached})()
        self.completion_tokens_details = type("D", (), {"reasoning_tokens": reasoning})()

    def model_dump_json(self):
        return json.dumps({
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
        })


class _FakeClient:
    def __init__(self, usage, content="你好"):
        self.captured = {}
        message = type("M", (), {"content": content})()
        choice = type("C", (), {"message": message})()
        response = type("R", (), {"id": "resp_1", "usage": usage, "choices": [choice]})()
        outer = self

        class _Completions:
            def create(self, **kwargs):
                outer.captured = kwargs
                return response

        self.chat = type("Chat", (), {"completions": _Completions()})()


class OpenAICompatibleTest(unittest.TestCase):
    def setUp(self):
        llm.reset_clients()

    def tearDown(self):
        llm.reset_clients()

    def _ask(self, client, config_overrides=None):
        llm._clients["deepseek"] = client
        config = dict(DEFAULT_CONFIG)
        config["model"] = "ds"
        config.update(config_overrides or {})
        return llm.ask_llm([{"role": "user", "content": "hi"}], config)

    def test_prompt_tokens_扣掉快取才是_input(self):
        """OpenAI 的 prompt_tokens 含快取命中，Anthropic 的 input_tokens 不含，
        兩邊要統一成「未命中的輸入」才不會重複計費。"""
        client = _FakeClient(_FakeUsage(prompt=1000, cached=400, completion=200))
        answer = self._ask(client)
        self.assertEqual(answer.metadata["input_tokens"], 600)
        self.assertEqual(answer.metadata["cached_tokens"], 400)
        self.assertEqual(answer.metadata["real_input_tokens"], 1000)
        self.assertEqual(answer.metadata["total_tokens"], 1200)

    def test_deepseek_成本用美金(self):
        client = _FakeClient(_FakeUsage(prompt=1_000_000, cached=0, completion=0))
        answer = self._ask(client)
        self.assertEqual(answer.metadata["currency"], "USD")
        self.assertAlmostEqual(answer.metadata["cost"], 0.30)
        self.assertIn("💰 Cost $", answer.text)

    def test_中國廠家用人民幣(self):
        client = _FakeClient(_FakeUsage(prompt=1_000_000, cached=0, completion=0))
        llm._clients["qwen"] = client
        config = dict(DEFAULT_CONFIG)
        config["model"] = "qwen"
        answer = llm.ask_llm([{"role": "user", "content": "hi"}], config)
        self.assertEqual(answer.metadata["currency"], "CNY")
        self.assertIn("💰 Cost ¥", answer.text)

    def test_標頭寫出用了哪個模型(self):
        client = _FakeClient(_FakeUsage(prompt=10, cached=0, completion=5))
        answer = self._ask(client)
        self.assertIn("🤖 DeepSeek Flash", answer.text)
        self.assertEqual(answer.metadata["provider"], "deepseek")
        self.assertEqual(answer.metadata["model"], "deepseek-flash")

    def test_不支援_web_會註記而不是報錯(self):
        client = _FakeClient(_FakeUsage(prompt=10, cached=0, completion=5))
        llm._clients["qwen"] = client
        config = dict(DEFAULT_CONFIG)
        config.update({"model": "qwen", "web": True})
        answer = llm.ask_llm([{"role": "user", "content": "hi"}], config)
        self.assertIn("不支援內建網頁搜尋", answer.text)
        self.assertEqual(answer.metadata["web_enabled"], 0)
        self.assertNotIn("tools", client.captured)

    def test_中國廠家用_max_tokens_參數(self):
        client = _FakeClient(_FakeUsage(prompt=10, cached=0, completion=5))
        self._ask(client, {"max_tokens": 1234})
        self.assertEqual(client.captured["max_tokens"], 1234)
        self.assertNotIn("max_completion_tokens", client.captured)

    def test_openai_本家用_max_completion_tokens(self):
        client = _FakeClient(_FakeUsage(prompt=10, cached=0, completion=5))
        llm._clients["openai"] = client
        config = dict(DEFAULT_CONFIG)
        config.update({"model": "gpt-5-mini", "max_tokens": 999})
        llm.ask_llm([{"role": "user", "content": "hi"}], config)
        self.assertEqual(client.captured["max_completion_tokens"], 999)
        self.assertNotIn("max_tokens", client.captured)
        self.assertEqual(client.captured["reasoning_effort"], DEFAULT_CONFIG["effort"])

    def test_模型不在註冊表就拋錯(self):
        config = dict(DEFAULT_CONFIG)
        config["model"] = "gpt-9000"
        with self.assertRaises(providers.UnknownModel):
            llm.ask_llm([{"role": "user", "content": "hi"}], config)

    def test_金鑰沒設就拋出可回覆的中文訊息(self):
        os.environ.pop("DEEPSEEK_API_KEY", None)
        llm.reset_clients()
        config = dict(DEFAULT_CONFIG)
        config["model"] = "ds"
        with self.assertRaises(providers.MissingCredential) as ctx:
            llm.ask_llm([{"role": "user", "content": "hi"}], config)
        self.assertIn("DEEPSEEK_API_KEY", str(ctx.exception))


class HistoryStrippingTest(unittest.TestCase):
    def test_模型標頭不會混進歷史(self):
        reply = (
            "To: someone\n"
            "Chat Info: #1 x (2 則) (累計：0)\n"
            "⏱ 回應時間 1.20s\n"
            "🤖 DeepSeek Chat（deepseek-chat · DeepSeek 深度求索）\n"
            "Input 10   Cached 0   Cache Write 0\n"
            "Output 5\n"
            "Total: 15\n"
            "💰 Cost ¥0.000030\n"
            "= (Input 10 * 2 + Cached 0 * 0.2 + Output 5 * 3) / 1M\n"
            "\n"
            "真正的回答內容"
        )
        self.assertEqual(main.strip_reply_decorations(reply), "真正的回答內容")


if __name__ == "__main__":
    unittest.main()


class StatusErrorTest(unittest.TestCase):
    """403 / 401 要翻成看得懂、講得出下一步的中文。"""

    def _err(self, status):
        return type("E", (), {"status_code": status})()

    def test_牆外廠家的_403_會指出兩條出路(self):
        msg = str(llm._status_error(providers.get_model("haiku"), self._err(403)))
        self.assertIn("VPN", msg)
        self.assertIn("/bot model ds", msg)
        self.assertIn("切換模型本身不需要連網", msg)

    def test_中國廠家的_403_不提_VPN(self):
        msg = str(llm._status_error(providers.get_model("ds"), self._err(403)))
        self.assertNotIn("VPN", msg)
        self.assertIn("DEEPSEEK_API_KEY", msg)

    def test_其他狀態碼不攔截(self):
        self.assertIsNone(llm._status_error(providers.get_model("haiku"), self._err(500)))


# --- 網頁搜尋路由：DeepSeek 開了 web 會整個換到 Anthropic 協定 ---

class _FakeAnthropicUsage:
    def __init__(self, searches=0, input_tokens=100, output_tokens=50):
        self.input_tokens = input_tokens
        self.cache_read_input_tokens = 0
        self.cache_creation_input_tokens = 0
        self.output_tokens = output_tokens
        self.server_tool_use = type("S", (), {"web_search_requests": searches})()

    def model_dump_json(self):
        return json.dumps({"input_tokens": self.input_tokens})


class _FakeAnthropicClient:
    """anthropic SDK 形狀：client.messages.create → .content / .usage / .stop_reason"""

    def __init__(self, text="（搜尋後的回答）", searches=2, stop_reason="end_turn"):
        self.captured = {}
        blocks = []
        if searches:
            blocks.append(type("B", (), {"type": "server_tool_use"})())
            blocks.append(type("B", (), {"type": "web_search_tool_result"})())
        if text:
            blocks.append(type("B", (), {"type": "text", "text": text})())
        res = type("R", (), {
            "id": "msg_x", "content": blocks, "stop_reason": stop_reason,
            "usage": _FakeAnthropicUsage(searches=searches),
        })()
        outer = self

        class M:
            def create(self, **kw):
                outer.captured = kw
                return res

        self.messages = M()


class DeepSeekWebSearchTest(unittest.TestCase):
    """DeepSeek 的內建搜尋只在 Anthropic 相容端點上，實測過：
    OpenAI 端點送 web_search 會 400，Responses 端點收下但不搜。"""

    def setUp(self):
        llm.reset_clients()
        os.environ["DEEPSEEK_API_KEY"] = "sk-test"

    def tearDown(self):
        llm.reset_clients()

    def _ask(self, client, overrides):
        llm._clients["deepseek@web"] = client
        config = dict(DEFAULT_CONFIG)
        config.update({"model": "ds", "web": True})
        config.update(overrides)
        return llm.ask_llm([{"role": "user", "content": "今天的新聞"}], config)

    def test_開了_web_就走_anthropic_路徑並帶上_tool(self):
        client = _FakeAnthropicClient()
        answer = self._ask(client, {})
        self.assertEqual(
            client.captured["tools"],
            [{"type": "web_search_20250305", "name": "web_search"}],
        )
        self.assertEqual(answer.metadata["web_enabled"], 1)

    def test_搜尋次數會記錄也會顯示(self):
        answer = self._ask(_FakeAnthropicClient(searches=2), {})
        self.assertEqual(answer.metadata["web_search_requests"], 2)
        self.assertIn("🔎 搜尋 2 次", answer.text)

    def test_不送_anthropic_專屬的思考參數給_deepseek(self):
        """thinking / output_config 是 Anthropic 自己的，DeepSeek 會收下並忽略，
        但沒必要送 —— 送了等於在相容層上賭對方永遠容忍。"""
        client = _FakeAnthropicClient()
        self._ask(client, {"effort": "high"})
        self.assertNotIn("thinking", client.captured)
        self.assertNotIn("output_config", client.captured)

    def test_關掉_web_就回到_openai_端點(self):
        openai_client = _FakeClient(_FakeUsage(prompt=10, cached=0, completion=5))
        llm._clients["deepseek"] = openai_client
        config = dict(DEFAULT_CONFIG)
        config.update({"model": "ds", "web": False})
        answer = llm.ask_llm([{"role": "user", "content": "hi"}], config)
        self.assertEqual(answer.metadata["web_enabled"], 0)
        self.assertEqual(answer.metadata["web_search_requests"], 0)
        self.assertIn("max_tokens", openai_client.captured)

    def test_兩條路由各自持有_client(self):
        """共用 client 會把 base_url 弄錯：一邊是 /v1，一邊是 /anthropic。"""
        llm._clients["deepseek"] = _FakeClient(_FakeUsage(prompt=1, cached=0, completion=1))
        llm._clients["deepseek@web"] = _FakeAnthropicClient()
        base = dict(DEFAULT_CONFIG)
        base["model"] = "ds"
        llm.ask_llm([{"role": "user", "content": "hi"}], {**base, "web": False})
        llm.ask_llm([{"role": "user", "content": "hi"}], {**base, "web": True})
        self.assertIsNot(llm._clients["deepseek"], llm._clients["deepseek@web"])

    def test_額度用完導致空正文時要解釋原因(self):
        """搜尋結果與思考都吃 max_tokens，額度不夠時模型可能還沒寫正文就被截斷。
        實測 max_tokens=400 開搜尋就會這樣，回一片空白等於什麼都沒說。"""
        client = _FakeAnthropicClient(text="", stop_reason="max_tokens")
        answer = self._ask(client, {"max_tokens": 400})
        self.assertIn("沒有輸出正文", answer.text)
        self.assertIn("max_tokens=400", answer.text)
        self.assertIn("回覆被截斷", answer.text)
