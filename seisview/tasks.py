"""把一次**阻塞计算**放到工作线程，主线程继续泵事件，界面不假死。

为什么不用 QThread / 信号槽：这里要的只是"等它算完，同时让界面还能重绘"。
一个 ``Event`` + 手动泵事件循环就够，也不会引入跨线程信号时序问题
（同一套写法在 ``export._blocking_with_progress`` 里已经用了很久）。

**取消是协作式的**：调用方在检查点调 ``ctx.check()``。像 ``np.load`` 这种一次到底
的调用没法真正中断，所以取消只能等它返回后把结果丢掉 —— 界面会先显示"正在取消…"。
这一点是刻意的：给用户一个"能反悔"的入口，但不假装能杀死正在读盘的线程。
"""

from __future__ import annotations

import logging
import queue
import threading
import traceback
from typing import Any, Callable

from PySide6 import QtCore, QtWidgets

from . import diagnostics


class Cancelled(Exception):
    """用户要求取消（不是错误，调用方应静默处理）。"""


class Context:
    """交给工作函数的控制句柄：查取消、报进度。"""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._report: Callable[[float, str], None] = lambda frac, text: None

    # ---- 工作线程侧 ----
    def cancelled(self) -> bool:
        return self._stop.is_set()

    def check(self) -> None:
        """检查点：已被取消就抛 :class:`Cancelled`。"""
        if self._stop.is_set():
            raise Cancelled()

    def report(self, frac: float, text: str = "") -> None:
        self._report(frac, text)

    # ---- 主线程侧 ----
    def request_cancel(self) -> None:
        self._stop.set()


class LatestTask(QtCore.QObject):
    """Run one frame at a time, replacing any waiting frame with the newest."""

    finished = QtCore.Signal(object)

    def __init__(self, parent, *, thread_name=None):
        super().__init__(parent)
        self._thread_name = thread_name
        self.finished.connect(self._finish, QtCore.Qt.QueuedConnection)
        self._context = self._publish = self._waiting = None

    def cancel(self):
        self._waiting = self._publish = None
        if self._context is not None:
            self._context.request_cancel()

    def submit(self, work, publish):
        if self._context is not None:
            self._waiting = work, publish
            return
        self._context = context = Context()
        self._publish = publish
        finished = self.finished

        def run():
            try:
                result = work(context.check)
            except Exception as exc:
                result = exc
            try:
                finished.emit(result)
            except RuntimeError:
                pass  # The window has been destroyed.

        if self._thread_name:
            # First-time native module imports can require one continuous
            # Python thread state, distinct from Qt's recycled callbacks.
            threading.Thread(target=run, name=self._thread_name, daemon=False).start()
        else:
            QtCore.QThreadPool.globalInstance().start(run)

    @QtCore.Slot(object)
    def _finish(self, result):
        publish, waiting = self._publish, self._waiting
        self._context = self._publish = self._waiting = None
        if waiting:
            self.submit(*waiting)
        if publish is not None:
            publish(result)


def run_offthread(work: Callable[[Context], Any], *, parent=None,
                  label: str = "正在处理…", minimum_ms: int = 300,
                  on_ready: Callable[[Context], None] | None = None, progress=None) -> Any:
    """在后台线程跑 ``work(ctx)``，主线程显示进度并保持响应。

    ``minimum_ms``：小于这个耗时的任务不弹进度框（Qt 的 minimumDuration 语义），
    所以小文件不会有"闪一下进度条"的干扰。
    ``on_ready``：线程启动后回调一次（拿到 ``ctx``）。调用方可以借此禁用手上的按钮，
    测试里也用它安排"中途取消"。

    ``work`` 的返回值原样返回；它抛的异常会在主线程重新抛出（保留原始堆栈）。
    """
    app = QtWidgets.QApplication.instance()
    if app is None:                          # 无 GUI（测试 / 脚本）：直接同步跑
        ctx = Context()
        return work(ctx)

    ctx = Context()
    box: dict[str, Any] = {}
    done = threading.Event()
    events: queue.Queue = queue.Queue()

    def report(frac: float, text: str) -> None:
        events.put((float(frac), str(text)))

    ctx._report = report

    def runner() -> None:
        try:
            box["value"] = work(ctx)
        except BaseException as exc:         # noqa: BLE001 - 原样回传给主线程
            box["exc"] = exc
            box["tb"] = traceback.format_exc()
        finally:
            done.set()

    # An existing startup surface can own progress and cancellation.
    prog = progress
    if prog is None:
        prog = QtWidgets.QProgressDialog(label, "取消", 0, 100, parent)
        prog.setWindowTitle(label.rstrip("…。").removeprefix("正在") or "SeisView")
        prog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(minimum_ms)
        prog.setAutoClose(False)
        prog.setAutoReset(False)
        prog.setValue(0)

    if on_ready is not None:
        on_ready(ctx)
    thread = threading.Thread(target=runner, name="seisview-task", daemon=True)
    thread.start()
    cancelling = False
    try:
        while not done.is_set():
            done.wait(0.016)
            _drain(events, prog)
            if not cancelling and prog.wasCanceled():
                cancelling = True
                ctx.request_cancel()
                prog.setLabelText("正在取消…（正在读盘的调用要等它返回）")
            # 进度框是 WindowModal：主窗口收不到输入，这里泵事件是安全的
            app.processEvents()
    finally:
        _drain(events, prog)
        if progress is None:
            prog.close()
        thread.join()

    exc = box.get("exc")
    if isinstance(exc, Cancelled):
        raise Cancelled()
    if exc is not None:
        logging.getLogger(f"{diagnostics.LOGGER_NAME}.task").error(
            "后台任务失败：%s", box.get("tb", exc))
        raise exc
    if cancelling:
        # 工作函数没走到检查点就结束了：结果依然有效，但用户按过取消，按取消处理
        raise Cancelled()
    return box.get("value")


def _drain(events: queue.Queue, prog) -> None:
    """把工作线程攒下的进度取出来刷到对话框（只保留最后一条，避免堆积）。"""
    last = None
    while True:
        try:
            last = events.get_nowait()
        except queue.Empty:
            break
    if last is None:
        return
    frac, text = last
    prog.setValue(int(max(0.0, min(1.0, frac)) * 100))
    if text:
        prog.setLabelText(text)

