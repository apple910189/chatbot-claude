"""describe_exception_chain：log 要看得到被翻譯掉的底層原因。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils import describe_exception_chain


def _chain(*excs):
    """由外到內串起 raise ... from ...，回傳最外層。"""
    for outer, inner in zip(excs, excs[1:]):
        outer.__cause__ = inner
    return excs[0]


class DescribeExceptionChainTest(unittest.TestCase):
    def test_single_exception(self):
        self.assertEqual(describe_exception_chain(ValueError("壞了")), "ValueError: 壞了")

    def test_cause_chain_keeps_underlying_errno(self):
        exc = _chain(
            RuntimeError("連線 DeepSeek 深度求索 失敗"),
            ConnectionError("Connection error."),
            OSError("[Errno 54] Connection reset by peer"),
        )
        self.assertEqual(
            describe_exception_chain(exc),
            "RuntimeError: 連線 DeepSeek 深度求索 失敗"
            " ← ConnectionError: Connection error."
            " ← OSError: [Errno 54] Connection reset by peer",
        )

    def test_consecutive_duplicates_collapsed(self):
        exc = _chain(
            ConnectionError("Connection error."),
            OSError("[Errno 61] Connection refused"),
            OSError("[Errno 61] Connection refused"),
        )
        self.assertEqual(
            describe_exception_chain(exc),
            "ConnectionError: Connection error. ← OSError: [Errno 61] Connection refused",
        )

    def test_implicit_context_followed(self):
        try:
            try:
                raise KeyError("k")
            except KeyError:
                raise ValueError("處理時又出錯")
        except ValueError as e:
            self.assertEqual(
                describe_exception_chain(e), "ValueError: 處理時又出錯 ← KeyError: 'k'"
            )

    def test_suppressed_context_not_followed(self):
        try:
            try:
                raise KeyError("k")
            except KeyError:
                raise ValueError("乾淨") from None
        except ValueError as e:
            self.assertEqual(describe_exception_chain(e), "ValueError: 乾淨")

    def test_empty_message_shows_class_only(self):
        self.assertEqual(describe_exception_chain(TimeoutError()), "TimeoutError")

    def test_cycle_and_limit_do_not_hang(self):
        a, b = ValueError("a"), ValueError("b")
        a.__cause__, b.__cause__ = b, a
        self.assertEqual(describe_exception_chain(a), "ValueError: a ← ValueError: b")
        excs = [ValueError(str(i)) for i in range(10)]
        self.assertEqual(describe_exception_chain(_chain(*excs), limit=3).count("←"), 2)


if __name__ == "__main__":
    unittest.main()
