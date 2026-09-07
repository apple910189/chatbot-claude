"""版本號：單一來源、啟動可讀、/bot --version 指令。"""

import os
import sys
import tomllib
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main
import version

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class VersionSourceTest(unittest.TestCase):
    def test_版本來自_pyproject(self):
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            declared = tomllib.load(f)["project"]["version"]
        self.assertEqual(version.__version__, declared)

    def test_是合法的語意化版本(self):
        self.assertRegex(version.__version__, r"^\d+\.\d+\.\d+$")

    def test_版本行格式(self):
        self.assertEqual(version.version_line(), f"chatbot-claude v{version.__version__}")

    def test_程式碼裡沒有第二份版本字串(self):
        """單一來源：除了 pyproject 與 CHANGELOG，別的檔案不該寫死版本號。"""
        for name in os.listdir(ROOT):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn(
                f'"{version.__version__}"', text, f"{name} 裡寫死了版本號"
            )


class VersionCommandTest(unittest.TestCase):
    def test_各種寫法都認得(self):
        for raw in ("--version", "-v", "version", "版本", "/--version"):
            self.assertEqual(main.parse_command(raw), ("version", {}), raw)

    def test_後面有字就不是指令(self):
        """「version 是什麼意思」是問題，不是指令。"""
        self.assertIsNone(main.parse_command("version 是什麼意思"))

    def test_指令回傳版本行(self):
        self.assertEqual(
            main.execute_command(None, None, None, "version", {}), version.version_line()
        )

    def test_說明文字有列出來(self):
        self.assertIn("/bot --version", main.HELP_TEXT)


class ChangelogTest(unittest.TestCase):
    def test_目前版本在_CHANGELOG_有紀錄(self):
        with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn(f"## {version.__version__}", text)


if __name__ == "__main__":
    unittest.main()
