"""SeisView 启动入口。"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path

_START = time.perf_counter()

from PySide6 import QtCore, QtGui, QtWidgets

from . import APP_NAME, __version__

_LOG = logging.getLogger("seisview.start")


def asset_path(name: str) -> Path | None:
    """找资源文件。

    源码运行时资源在项目根的 assets/ 下；用 PyInstaller 打包后会被解到
    ``sys._MEIPASS`` 指向的临时目录，所以两种位置都要找。
    """
    roots = [Path(getattr(sys, "_MEIPASS", "")) if hasattr(sys, "_MEIPASS") else None,
             Path(__file__).resolve().parent.parent]
    for root in roots:
        if root is None:
            continue
        p = root / "assets" / name
        if p.exists():
            return p
    return None


def _prepare(app, splash):
    """Load numerical modules once. Only the main thread creates GUI objects."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    loaded = Event()

    def warmup():
        import numpy
        loaded.set()
        import pyqtgraph

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="startup") as pool:
        future = pool.submit(warmup)
        while not future.done():
            if splash and loaded.is_set():
                splash.phase = "正在加载绘图模块"
            app.processEvents()
            time.sleep(.005)
        future.result()
    if splash:
        splash.phase = "正在准备工作区"
    app.processEvents()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    check = argv[1:] == ["--desktop-check"]
    if check:
        # Run in an isolated profile so the check cannot restore or alter a user's session.
        import tempfile
        folder = Path(tempfile.mkdtemp(prefix="SeisView-check-", dir=os.getenv("SEISVIEW_LOG_DIR")))
        os.environ.update(SEISVIEW_NO_PERSIST="1", SEISVIEW_SETTINGS=str(folder/"settings.ini"),
                          SEISVIEW_LOG_DIR=str(folder))
    # 让所有 OpenGL 上下文共享资源（必须在 QApplication 之前设）。
    # 重建工作区的分屏布局时控件可能被 reparent，GL 上下文随之重建。
    # 不共享的话，pyqtgraph 缓存在类上的着色器程序在新上下文里全部失效，三维面板
    # 会变成一片空白并刷一屏 GLError。共享之后程序与顶点缓冲跨上下文仍有效。
    surface = len(argv) == 4 and argv[1] == "--startup-surface"
    if not surface:
        QtWidgets.QApplication.setAttribute(
            QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QtWidgets.QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)

    if surface:
        from .startup import run_surface
        icon = asset_path("seisview.ico") or asset_path("seisview.png")
        if icon:
            app.setWindowIcon(QtGui.QIcon(str(icon)))
        return run_surface(app, argv[2], argv[3])

    from .instances import WindowRouter, settings
    prefs = settings()
    explicit = argv[1:2] == ["--new-window"]
    paths = [] if check else [os.path.abspath(p) for p in argv[2 if explicit else 1:]]
    router = None
    if not check:
        router = WindowRouter()
        try:
            if not router.start(paths, explicit=explicit,
                                always_new=prefs.value("startup/always_new", False, type=bool)):
                return 0
        except OSError as exc:
            router.close()
            QtWidgets.QMessageBox.warning(None, APP_NAME, f"无法连接本地窗口。\\n{exc}")
            return 1
        app.aboutToQuit.connect(router.close)
    from . import diagnostics, style
    diagnostics.setup()
    diagnostics.install_qt_handler()
    key = prefs.value("ui/theme", style.DEFAULT_THEME, type=str)
    if key == "deepblue" and not prefs.contains("ui/compact_controls"):
        key = style.DEFAULT_THEME
    theme_key = style.apply_theme(app, key)
    icon = asset_path("seisview.ico") or asset_path("seisview.png")
    if icon:
        app.setWindowIcon(QtGui.QIcon(str(icon)))

    splash = None
    if not os.getenv("SEISVIEW_NO_SPLASH") and prefs.value("startup/animate", True, type=bool):
        from .startup import SplashProcess, Startup
        try:
            splash = SplashProcess(app, theme_key)
        except OSError:
            _LOG.warning("独立启动画面不可用，改用窗口内动画", exc_info=True)
            splash = Startup()
            splash.show()
            app.processEvents()
    _prepare(app, splash)
    from .main_window import MainWindow
    diagnostics.log_banner({"版本": __version__, "主题": theme_key})
    win = MainWindow()
    if router:
        router.attach(win)
    saved = None
    if router and not paths and not router.secondary and not any(router.pending):
        saved = win.startup_session()
    restoring = bool(saved and splash)
    if restoring:
        splash.restoring()
    else:
        win.show()

    def begin():
        win.prepare_numerics()
        _LOG.info("工作区就绪 %.0f ms，独立窗口 %s", (time.perf_counter()-_START)*1000,
                  bool(router and router.secondary))
        if splash and not restoring:
            splash.finish()
        if check:
            from .desktop_check import run
            QtCore.QTimer.singleShot(650, lambda: run(win, folder, splash))
            return
        try:
            selected = os.environ.pop("SEISVIEW_SELECTIONS", "") if explicit else ""
            if paths:
                if selected:
                    win.open_selections(paths, json.loads(selected))
                elif len(paths) == 1:
                    win.open_path(paths[0])
                else:
                    win._import_paths(paths)
            elif saved and not any(router.pending):
                win.restore_last_session(saved, progress=splash)
        except Exception as exc:
            _LOG.exception("启动载入失败")
            win.status.setText(f"载入失败，可重新打开文件。{exc}")
        finally:
            if restoring:
                splash.setLabelText("正在显示工作区…")
                splash.setValue(100)
                win.show()
                # Flush the first layout and paint before fading the startup surface.
                def reveal():
                    win.repaint()
                    splash.finish()
                QtCore.QTimer.singleShot(0, reveal)
            router.publish([ds.path for ds in win.datasets])
            router.resume()

    # Keep the startup surface responsive during automatic restore.
    QtCore.QTimer.singleShot(0, begin)
    return app.exec()


if __name__ == "__main__":                       # pragma: no cover
    raise SystemExit(main())
