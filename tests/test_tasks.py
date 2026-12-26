"""后台任务：真的在别的线程跑、异常原样回传、取消是协作式的。"""

from __future__ import annotations

import logging
import threading
import time
import unittest

from PySide6 import QtCore, QtWidgets

from seisview import tasks


class TasksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        # 任务失败会写一条 error 日志（这是设计），测试里别让它刷到 stderr
        logging.getLogger("seisview.task").addHandler(logging.NullHandler())
        logging.getLogger("seisview.task").propagate = False

    def test_load_card_delay_animation_and_cancel(self):
        from seisview.loading import LoadCard
        host = QtWidgets.QWidget()
        self.addCleanup(host.close)
        host.show()
        card = LoadCard(host, ["one.npy", "two.npy"])
        self.addCleanup(card.finish)
        card.index = 1
        self.assertEqual(card.run(lambda ctx: 9, "正在读取数据…"), 9)
        self.assertFalse(card.isVisible())
        snapshots = []

        def slow(ctx):
            ctx.report(0., "正在读取…")
            for _ in range(200):
                time.sleep(.01)
                ctx.check()

        def grab():
            snapshots.append((card.isVisible(), card.signal.grab().toImage(),
                              card.title.text(), card.signal.progress))

        QtCore.QTimer.singleShot(330, card, grab)
        QtCore.QTimer.singleShot(470, card, grab)
        QtCore.QTimer.singleShot(540, card, card.stop.click)
        with self.assertRaises(tasks.Cancelled):
            card.run(slow, "正在读取数据…")
        self.assertEqual(len(snapshots), 2)
        for visible, _, title, progress in snapshots:
            self.assertTrue(visible)
            self.assertIn("2 / 2", title)
            self.assertIsNone(progress)
        self.assertNotEqual(snapshots[0][1], snapshots[1][1])
        self.assertFalse(card.running)

    def test_work_runs_off_the_calling_thread(self) -> None:
        seen: dict = {}

        def work(ctx):
            seen["thread"] = threading.current_thread().name
            seen["main"] = threading.current_thread() is threading.main_thread()
            return 42

        self.assertEqual(tasks.run_offthread(work, minimum_ms=0), 42)
        self.assertFalse(seen["main"], "任务应该跑在工作线程上")
        self.assertEqual(seen["thread"], "seisview-task")

    def test_exception_propagates_to_caller(self) -> None:
        def work(ctx):
            raise ValueError("算到一半炸了")

        with self.assertRaises(ValueError):
            tasks.run_offthread(work, minimum_ms=0)

    def test_context_cancel_raises_at_checkpoint(self) -> None:
        ctx = tasks.Context()
        ctx.check()                       # 还没取消：不抛
        self.assertFalse(ctx.cancelled())
        ctx.request_cancel()
        self.assertTrue(ctx.cancelled())
        with self.assertRaises(tasks.Cancelled):
            ctx.check()

    def test_cancel_requested_midway_stops_the_task(self) -> None:
        """主线程按了取消，工作函数在下一个检查点停下 —— 并抛 Cancelled。"""
        def work(ctx):
            for _ in range(400):          # 最多 4 秒
                ctx.check()
                time.sleep(0.01)
            return "跑完了"

        def arm(ctx):
            QtCore.QTimer.singleShot(60, ctx.request_cancel)

        started = time.monotonic()
        with self.assertRaises(tasks.Cancelled):
            tasks.run_offthread(work, minimum_ms=0, on_ready=arm)
        self.assertLess(time.monotonic() - started, 2.0, "取消后应该很快退出")

    def test_progress_reports_reach_the_dialog(self) -> None:
        """report() 不会阻塞工作线程（只是往队列里丢一条）。"""
        seen: list = []

        def work(ctx):
            for i in range(1, 4):
                ctx.report(i / 3, f"第 {i} 步")
                seen.append(i)
            return "ok"

        self.assertEqual(tasks.run_offthread(work, minimum_ms=0), "ok")
        self.assertEqual(seen, [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
