"""崩溃日志：日志落盘、未捕获异常写堆栈、日志目录可指定。

不依赖真实用户目录 —— 用 ``SEISVIEW_LOG_DIR`` 指到临时目录，免得测试往
``%LOCALAPPDATA%`` 里塞文件。
"""

from __future__ import annotations

import logging
import threading
import os
import sys
import tempfile
import unittest
from pathlib import Path

from seisview import diagnostics


class DiagnosticsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["SEISVIEW_LOG_DIR"] = cls._tmp.name
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.path = diagnostics.setup()

    @classmethod
    def tearDownClass(cls) -> None:
        # setup() 改过全局钩子，测完还原，别影响别的用例
        sys.excepthook = sys.__excepthook__
        if hasattr(threading, "excepthook"):
            threading.excepthook = threading.__excepthook__
        # crash.log 的句柄是故意开着的（faulthandler 要写），必须先关才删得掉目录
        diagnostics.shutdown()
        os.environ.pop("SEISVIEW_LOG_DIR", None)
        cls._tmp.cleanup()

    def _flush(self) -> str:
        logger = logging.getLogger(diagnostics.LOGGER_NAME)
        for handler in logger.handlers:
            handler.flush()
        return self.path.read_text("utf-8") if self.path else ""

    def test_log_file_lands_in_requested_dir(self) -> None:
        self.assertIsNotNone(self.path)
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.parent, Path(self._tmp.name))
        self.assertEqual(self.path.name, "seisview.log")

    def test_crash_file_is_created(self) -> None:
        """faulthandler 的现场文件必须提前建好，否则进程崩了就没得写。"""
        crash = diagnostics.current_crash_log()
        self.assertIsNotNone(crash)
        self.assertTrue(crash.exists())

    def test_exception_traceback_is_written(self) -> None:
        try:
            raise ValueError("演练用的异常")
        except ValueError:
            diagnostics._log_exception("演练", *sys.exc_info())
        text = self._flush()
        self.assertIn("演练用的异常", text)
        self.assertIn("ValueError", text)
        self.assertIn("Traceback", text)

    def test_thread_exception_is_written(self) -> None:
        try:
            raise RuntimeError("线程里的异常")
        except RuntimeError:
            diagnostics._log_exception("线程 x 未捕获异常", *sys.exc_info())
        self.assertIn("线程里的异常", self._flush())

    def test_setup_is_idempotent(self) -> None:
        """重复调用不能再挂一个 handler（否则日志每行写两遍）。"""
        before = len(logging.getLogger(diagnostics.LOGGER_NAME).handlers)
        self.assertEqual(diagnostics.setup(), self.path)
        self.assertEqual(len(logging.getLogger(diagnostics.LOGGER_NAME).handlers),
                         before)


if __name__ == "__main__":
    unittest.main()
