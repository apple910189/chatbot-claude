"""帳號、註冊口令、聊天室代號從 .env 讀取，程式碼裡不放任何真實資料。"""

import importlib
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import main
import store


def load_config(env):
    """用指定的環境變數重新載入 config，並擋掉 load_dotenv，免得讀到本機的 .env。"""
    with mock.patch.dict(os.environ, env, clear=True), mock.patch("dotenv.load_dotenv"):
        return importlib.reload(config)


class ConfigFromEnvTest(unittest.TestCase):
    def tearDown(self):
        importlib.reload(config)   # 還原成真實環境，免得影響其他測試

    def test_沒設定時全部是空的(self):
        c = load_config({})
        self.assertEqual(c.CHAT_ALIAS, {})
        self.assertIsNone(c.SIGNUP_CODE)
        self.assertIsNone(c.BOT_ACCOUNT)

    def test_聊天室代號讀_JSON(self):
        c = load_config({"CHAT_ALIAS": '{"家人群組": "family", "iPhone": "phone"}'})
        self.assertEqual(c.CHAT_ALIAS, {"家人群組": "family", "iPhone": "phone"})

    def test_註冊口令去空白並轉小寫(self):
        """main.py 拿小寫後的訊息比對，口令本身不轉小寫的話永遠比不到。"""
        c = load_config({"SIGNUP_CODE": "  Hello 123 "})
        self.assertEqual(c.SIGNUP_CODE, "hello 123")

    def test_註冊口令只有空白視為未設定(self):
        c = load_config({"SIGNUP_CODE": "   "})
        self.assertIsNone(c.SIGNUP_CODE)

    def test_bot_帳號去空白(self):
        c = load_config({"BOT_ACCOUNT": " bot@example.com "})
        self.assertEqual(c.BOT_ACCOUNT, "bot@example.com")


class MissingBotAccountTest(unittest.TestCase):
    def test_沒設定_bot_帳號時拒絕啟動(self):
        with mock.patch.object(main, "BOT_ACCOUNT", None), \
                mock.patch.object(main, "run") as run, \
                mock.patch("builtins.print"):
            with self.assertRaises(SystemExit):
                main.main()
        run.assert_not_called()

    def test_沒設定_bot_帳號時_store_照樣能建立(self):
        with mock.patch.object(store, "BOT_ACCOUNT", None):
            s = store.Store(":memory:")
        try:
            count = s.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            self.assertEqual(count, 0)
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
