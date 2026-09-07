"""version.py — 版本號的單一來源。

版本寫在 `pyproject.toml` 的 `[project] version`，這裡只負責讀出來。刻意不
在程式碼裡再放一份字串常數：兩個地方各寫一次，遲早會有一邊忘了改，而版本號
的用途正是「確認我跑的是不是剛剛那版」，不同步就等於沒有。

讀取順序：
1. 專案根目錄的 pyproject.toml（本專案一律用 `uv run main.py` 從原始碼跑，
   檔案就在旁邊）。
2. 已安裝成套件時的 importlib.metadata。
3. 都失敗才回 unknown —— 顯示版本不該讓 bot 起不來。
"""

import os
import tomllib

APP_NAME = "chatbot-claude"

_PYPROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pyproject.toml")


def _read_version():
    try:
        with open(_PYPROJECT, "rb") as f:
            return tomllib.load(f)["project"]["version"]
    except Exception:
        pass
    try:
        from importlib.metadata import version as _pkg_version
        return _pkg_version(APP_NAME)
    except Exception:
        return "unknown"


__version__ = _read_version()


def version_line():
    """一行版本字串，啟動 log 與 /bot --version 共用。"""
    return f"{APP_NAME} v{__version__}"
