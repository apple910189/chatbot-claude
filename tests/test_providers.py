"""模型註冊表：別名解析、定價幣別、清單輸出。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import providers
from utils import calculate_cost


class ResolveModelKeyTest(unittest.TestCase):
    def test_正式名稱直接命中(self):
        self.assertEqual(providers.resolve_model_key("deepseek-flash"), "deepseek-flash")

    def test_短別名(self):
        self.assertEqual(providers.resolve_model_key("ds"), "deepseek-flash")
        self.assertEqual(providers.resolve_model_key("sonnet"), "claude-sonnet-5")

    def test_大小寫與前後空白都容忍(self):
        self.assertEqual(providers.resolve_model_key("  SONNET "), "claude-sonnet-5")

    def test_不認得的名字回_None(self):
        self.assertIsNone(providers.resolve_model_key("gpt-9000"))
        self.assertIsNone(providers.resolve_model_key(""))
        self.assertIsNone(providers.resolve_model_key(None))

    def test_每個別名都唯一(self):
        """別名撞名會讓 /bot model 指到錯的模型，這裡當防呆。"""
        seen = {}
        for key, model in providers.MODELS.items():
            for alias in model.get("aliases", ()):
                self.assertNotIn(alias, seen, f"別名 {alias} 同時屬於 {seen.get(alias)} 與 {key}")
                seen[alias] = key

    def test_每個模型的廠家都存在(self):
        for key, model in providers.MODELS.items():
            self.assertIn(model["provider"], providers.PROVIDERS, key)


class GetModelTest(unittest.TestCase):
    def test_回傳廠家設定與正式_key(self):
        model = providers.get_model("ds")
        self.assertEqual(model["key"], "deepseek-flash")
        self.assertEqual(model["api_model"], "deepseek-flash")
        self.assertEqual(model["provider_config"]["kind"], "openai")

    def test_不認得就拋_UnknownModel(self):
        with self.assertRaises(providers.UnknownModel):
            providers.get_model("不存在的模型")


class CurrencyTest(unittest.TestCase):
    def test_幣別跟著廠家設定走(self):
        """DeepSeek 官方定價表是美金，不要因為它是中國廠家就想當然爾用人民幣。"""
        self.assertEqual(providers.get_currency("deepseek-flash"), "USD")
        self.assertEqual(providers.get_currency("qwen-max"), "CNY")
        self.assertEqual(providers.get_currency("claude-sonnet-5"), "USD")
        self.assertEqual(providers.get_currency("gpt-5.1"), "USD")

    def test_計價帶出幣別(self):
        cost = calculate_cost("qwen-max", 1_000_000, 0, 0, 0)
        self.assertEqual(cost["currency"], "CNY")
        self.assertAlmostEqual(cost["cost"], 2.4)

    def test_deepseek_以美金計價(self):
        cost = calculate_cost("deepseek-flash", 1_000_000, 0, 0, 0)
        self.assertEqual(cost["currency"], "USD")
        self.assertAlmostEqual(cost["cost"], 0.30)

    def test_沒定價的模型回_None(self):
        self.assertIsNone(calculate_cost("查無此模型", 1, 1, 1, 1))

    def test_價格摘要用對貨幣符號(self):
        self.assertTrue(providers.format_price_summary("qwen-max").startswith("¥"))
        self.assertTrue(providers.format_price_summary("claude-sonnet-5").startswith("$"))


class FormatModelListTest(unittest.TestCase):
    def test_目前使用的模型被標星號(self):
        text = providers.format_model_list(current="ds")
        starred = [line for line in text.split("\n") if line.startswith("* ")]
        self.assertEqual(len(starred), 1)
        self.assertIn("deepseek-flash", starred[0])

    def test_沒設金鑰的廠家會被標出來(self):
        old = os.environ.pop("DEEPSEEK_API_KEY", None)
        try:
            text = providers.format_model_list()
            self.assertIn("未設 DEEPSEEK_API_KEY", text)
        finally:
            if old is not None:
                os.environ["DEEPSEEK_API_KEY"] = old

    def test_有設金鑰就不標(self):
        os.environ["DEEPSEEK_API_KEY"] = "sk-test"
        try:
            self.assertNotIn("未設 DEEPSEEK_API_KEY", providers.format_model_list())
        finally:
            os.environ.pop("DEEPSEEK_API_KEY", None)


if __name__ == "__main__":
    unittest.main()
