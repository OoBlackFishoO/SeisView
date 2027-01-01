"""Exercise the very first FFT in an interpreter that has never imported SciPy."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ColdNumericsTests(unittest.TestCase):
    def test_first_section_request_before_preload_finishes_in_fresh_process(self):
        # Imports in the regular discovery process would mask an access
        # violation seen on Windows when Qt reused the importing thread.
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SEISVIEW_NO_PERSIST="1",
                       SEISVIEW_NO_SPLASH="1", SEISVIEW_SETTINGS=str(Path(folder)/"test.ini"))
            run = subprocess.run([sys.executable, "-X", "faulthandler", str(Path(__file__).resolve()), "--cold"],
                                 cwd=Path(__file__).resolve().parents[1], env=env, timeout=60,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(run.returncode, 0, run.stdout.decode("utf8", errors="replace"))
        self.assertIn(b"cold analysis ready", run.stdout)


def _cold():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from PySide6 import QtCore, QtWidgets
    from seisview import app, style

    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_ShareOpenGLContexts, True)
    instance = QtWidgets.QApplication([])
    style.apply_theme(instance)
    app._prepare(instance, None)
    from golden_utils import make_window, wait_until
    QtCore.QThreadPool.globalInstance().setMaxThreadCount(1)
    win = make_window()
    win._view3d_failed = True
    try:
        win.prepare_numerics()
        win.open_velocity(sample=True)
        win.open_section_tool("migration", sample=True)
        assert win._open_when_ready and win._requested_tool == "migration"
        wait_until(lambda: getattr(win, "_migration_window", None) is not None, timeout=25000)
        dialog = win._migration_window
        wait_until(dialog.result_current, timeout=10000)
        assert abs(dialog.focused.image.values[160, 50]-5.0696) < 1.e-4
        assert getattr(win, "_velocity_window", None) is None
        dialog.close()
        instance.processEvents()
        second = win.open_section_tool("shearlet", sample=True)
        wait_until(second.result_current, timeout=10000)
        assert second.component.band.slope == .5
        second.close()
        assert not win.datasets
        print("cold analysis ready", flush=True)
    finally:
        win.close()
        win.deleteLater()
        instance.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        QtCore.QThreadPool.globalInstance().waitForDone()


if __name__ == "__main__":
    if "--cold" in sys.argv:
        _cold()
    else:
        unittest.main()
