"""崩溃与运行日志：出问题时能拿到"什么环境、哪一步、什么堆栈"。

为什么需要
----------
打包版在用户机器上崩溃就是**闪退** —— 没有控制台、没有堆栈，用户只能说"它没了"。
之前整个工程一处 ``logging`` 都没有，这类问题只能靠猜。

这里做三件事：

* **日志落盘**：``seisview.log``（按大小轮转，最多几份，不会无限长）；
* **未捕获异常**：``sys.excepthook`` / ``threading.excepthook`` 把完整堆栈写进日志，
  弹一次带"打开日志"按钮的提示框（同一会话最多弹 3 次，避免错误风暴）；
* **进程级崩溃**：``faulthandler`` 把段错误 / 显卡驱动崩溃的现场写到 ``crash.log``，
  这种"进程直接没了"的情况只有它能留下线索。

日志目录：Windows 为 ``%LOCALAPPDATA%\\SeisView\\logs``，其它平台放
``~/.local/share/SeisView/logs``；都不可用时退回临时目录。
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import platform
import sys
import tempfile
import threading
import traceback
from pathlib import Path

APP_DIR_NAME = "SeisView"
LOGGER_NAME = "seisview"

_log_file: Path | None = None
_crash_file: Path | None = None
_crash_handle = None                      # faulthandler 要一直持有这个句柄
_configured = False
_reporting = False                        # 防止异常处理过程中再次抛异常造成递归
_dialog_count = 0
MAX_DIALOGS = 3


def log_dir() -> Path:
    """日志目录（尽量放在用户可写、且长期存在的位置）。

    可用环境变量 ``SEISVIEW_LOG_DIR`` 指定；测试与非标准安装（便携版）用它。
    """
    override = os.environ.get("SEISVIEW_LOG_DIR")
    if override:
        path = Path(override)
        try:
            path.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            pass
    candidates: list[Path] = []
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            candidates.append(Path(base) / APP_DIR_NAME / "logs")
    else:
        xdg = os.environ.get("XDG_STATE_HOME")
        candidates.append((Path(xdg) if xdg else Path.home() / ".local" / "state")
                          / APP_DIR_NAME / "logs")
    candidates.append(Path(tempfile.gettempdir()) / APP_DIR_NAME / "logs")
    for path in candidates:
        try:
            path.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            continue
    return Path(tempfile.gettempdir())


def current_log() -> Path | None:
    """本次运行的日志文件；还没 setup 时为 None。"""
    return _log_file


def current_crash_log() -> Path | None:
    return _crash_file


def setup(level: int = logging.INFO) -> Path | None:
    """初始化日志与崩溃钩子。可重复调用，第二次起直接返回。"""
    global _log_file, _crash_file, _crash_handle, _configured
    if _configured:
        return _log_file
    _configured = True

    folder = log_dir()
    _log_file = folder / "seisview.log"
    _crash_file = folder / "crash.log"

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
    try:
        file_handler = logging.handlers.RotatingFileHandler(
            _log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(
            "%(asctime)s  %(levelname)-7s  %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(file_handler)
    except OSError:
        _log_file = None

    # 段错误 / 显卡驱动崩溃：只有 faulthandler 能留下现场。句柄必须一直开着。
    try:
        _crash_handle = open(_crash_file, "a", encoding="utf-8")
        _crash_handle.write(
            f"\n===== {platform.node()}  {sys.version.split()[0]}  "
            f"pid={os.getpid()} =====\n")
        _crash_handle.flush()
        import faulthandler
        faulthandler.enable(file=_crash_handle, all_threads=True)
    except Exception:                       # pragma: no cover - 环境异常时降级
        _crash_handle = None

    sys.excepthook = _excepthook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_excepthook
    return _log_file


def shutdown() -> None:
    """关掉 faulthandler 与崩溃文件句柄。

    正常退出不强求调用（进程结束时系统会收），但**测试和"重启软件"需要它**：
    ``crash.log`` 的句柄是故意一直开着的，不关掉的话 Windows 上连删除日志目录
    都做不到（会报 WinError 32，文件被占用）。
    """
    global _crash_handle, _configured
    try:
        import faulthandler
        faulthandler.disable()
    except Exception:                       # pragma: no cover
        pass
    # 日志文件句柄也要关：否则 Windows 上删不掉日志目录（WinError 32）
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        try:
            handler.flush()
            handler.close()
        except Exception:                   # pragma: no cover
            pass
        logger.removeHandler(handler)
    if _crash_handle is not None:
        try:
            _crash_handle.flush()
            _crash_handle.close()
        except Exception:                   # pragma: no cover
            pass
        _crash_handle = None
    _configured = False


def log_banner(extra: dict | None = None) -> None:
    """把运行环境写进日志 —— 报障时第一眼要看的就是这些。"""
    logger = logging.getLogger(LOGGER_NAME)
    try:
        import PySide6
        qt = f"{PySide6.__version__}"
    except Exception:                       # pragma: no cover
        qt = "?"
    try:
        import numpy
        np_version = numpy.__version__
    except Exception:                       # pragma: no cover
        np_version = "?"
    logger.info("-" * 60)
    logger.info("启动 pid=%s  %s", os.getpid(), platform.platform())
    logger.info("Python %s | PySide6 %s | numpy %s | 执行方式 %s",
                sys.version.split()[0], qt, np_version,
                "打包版" if getattr(sys, "frozen", False) else "源码")
    for key, value in (extra or {}).items():
        logger.info("%s: %s", key, value)


def install_qt_handler() -> None:
    """Qt 自身的警告（样式表解析失败、GL 报错等）也收进日志。"""
    try:
        from PySide6 import QtCore
    except Exception:                       # pragma: no cover
        return
    logger = logging.getLogger(f"{LOGGER_NAME}.qt")
    levels = {
        QtCore.QtMsgType.QtDebugMsg: logging.DEBUG,
        QtCore.QtMsgType.QtInfoMsg: logging.INFO,
        QtCore.QtMsgType.QtWarningMsg: logging.WARNING,
        QtCore.QtMsgType.QtCriticalMsg: logging.ERROR,
        QtCore.QtMsgType.QtFatalMsg: logging.CRITICAL,
    }

    def handler(mode, context, message) -> None:
        logger.log(levels.get(mode, logging.INFO), "%s", message)
        if _crash_handle is not None and mode == QtCore.QtMsgType.QtFatalMsg:
            _crash_handle.write(f"Qt fatal: {message}\n")
            _crash_handle.flush()

    try:
        QtCore.qInstallMessageHandler(handler)
    except Exception:                       # pragma: no cover
        pass


def open_log_folder() -> None:
    """在文件管理器里打开日志目录（错误框上的"打开日志"）。"""
    folder = log_dir()
    try:
        from PySide6 import QtCore, QtGui
        QtGui.QDesktopServices.openUrl(
            QtCore.QUrl.fromLocalFile(str(folder)))
    except Exception:                       # pragma: no cover
        try:
            os.startfile(str(folder))       # noqa: S606 - Windows 兜底
        except Exception:
            pass


# ------------------------------------------------------------------ 异常处理
def _excepthook(exc_type, exc, tb) -> None:
    if issubclass(exc_type, KeyboardInterrupt):     # Ctrl+C 不当作崩溃
        sys.__excepthook__(exc_type, exc, tb)
        return
    _log_exception("未捕获异常", exc_type, exc, tb)
    _notify_user(exc_type, exc)


def _thread_excepthook(args) -> None:
    name = getattr(args.thread, "name", "?") if args.thread else "?"
    _log_exception(f"线程 {name} 未捕获异常", args.exc_type, args.exc_value,
                   args.exc_traceback)
    _notify_user(args.exc_type, args.exc_value)


def _log_exception(title: str, exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    logging.getLogger(LOGGER_NAME).error("%s\n%s", title, text)
    if _crash_handle is not None:                    # 崩溃文件里也留一份
        try:
            _crash_handle.write(f"\n[{title}]\n{text}\n")
            _crash_handle.flush()
        except Exception:                            # pragma: no cover
            pass


def _notify_user(exc_type, exc) -> None:
    """弹一次提示框。递归 / 连发 / 无 GUI 时只写日志。"""
    global _reporting, _dialog_count
    if _reporting or _dialog_count >= MAX_DIALOGS:
        return
    try:
        from PySide6 import QtWidgets
    except Exception:                                # pragma: no cover
        return
    if QtWidgets.QApplication.instance() is None:
        return
    _reporting = True
    _dialog_count += 1
    try:
        box = QtWidgets.QMessageBox()
        box.setIcon(QtWidgets.QMessageBox.Icon.Critical)
        box.setWindowTitle("出现未预期的错误")
        box.setText(f"{exc_type.__name__}: {exc}")
        log_path = _log_file
        box.setInformativeText(
            f"程序已把详细堆栈写入日志：\n{log_path}\n\n"
            "如果画面已经不正常，建议保存好数据后重启软件。" if log_path
            else "详细堆栈已写入日志。")
        box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Close)
        open_btn = box.addButton("打开日志", QtWidgets.QMessageBox.ButtonRole.ActionRole)
        box.exec()
        if box.clickedButton() is open_btn:
            open_log_folder()
    except Exception:                                # pragma: no cover
        pass
    finally:
        _reporting = False
