"""Measure click latency and Qt paint intervals with four synthetic sections.

Run python tests/benchmark_motion.py --native on a Windows desktop to include
window resizing and first use of OpenGL. Use --repeat 4 to separate the
first switch from later round trips. Offscreen runs skip the GL check.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter

import numpy as np


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--repeat", type=int, default=1, metavar="N",
                        help="round trips per window sizing mode, including the first")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    if args.native and sys.platform != "win32":
        parser.error("--native needs the Windows desktop")
    os.environ.update(QT_QPA_PLATFORM="windows" if args.native else "offscreen",
                      SEISVIEW_NO_PERSIST="1", SEISVIEW_NO_SPLASH="1")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from golden_utils import (QtCore, QtWidgets, FakeScreen, ensure_app, mw,
                              synthetic_volume, wait_until)
    from seisview import __version__, style
    from seisview.workspace import GridPreview

    class Frames(QtCore.QObject):
        def __init__(self):
            super().__init__()
            self.times, self.moves = [], []
            self.progress = 0.

        def eventFilter(self, obj, event):
            if event.type() == QtCore.QEvent.Paint:
                now = perf_counter()
                self.times.append(now)
                # Controls can repaint before the grid has even started to
                # move. Count only distinct, positive animation positions.
                if obj.elapsed > self.progress:
                    self.moves.append(now)
                    self.progress = obj.elapsed
            return False

    def measure():
        start = perf_counter()
        w.capsule.grid_btn.click()
        ready = perf_counter()
        preview = next(p for p in w.work_host.findChildren(GridPreview) if p.isVisible())
        frames = Frames()
        preview.installEventFilter(frames)
        wait_until(lambda: not w._window_anim_running())
        assert w.work_host.layout().isEnabled()
        stamps = frames.times
        intervals = np.diff(stamps)*1000
        if not intervals.size:
            raise RuntimeError("Fewer than two paints during a grid transition")
        changed = np.diff(frames.moves)*1000
        return dict(mode=w.section_grid.mode, click_ms=round(1000*(ready-start), 1),
                    paints=len(stamps), first_paint_ms=round(1000*(stamps[0]-start), 1),
                    motion_frames=len(frames.moves),
                    first_motion_ms=round(1000*(frames.moves[0]-start), 1) if frames.moves else None,
                    motion_p95_ms=round(float(np.percentile(changed, 95)), 1) if changed.size else None,
                    median_ms=round(float(np.median(intervals)), 1),
                    p95_ms=round(float(np.percentile(intervals, 95)), 1),
                    max_ms=round(float(intervals.max()), 1))

    with tempfile.TemporaryDirectory() as directory:
        os.environ["SEISVIEW_SETTINGS"] = str(Path(directory)/"test.ini")
        if args.native:
            QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_ShareOpenGLContexts)
        app = ensure_app()
        style.apply_theme(app)
        w = mw.MainWindow()
        if not args.native:
            w.screen = lambda: FakeScreen()
            w._view3d_failed = True
        w.show()
        try:
            shape = (9, 601, 1024)
            sources = [synthetic_volume(shape, seed=k, with_bad=False) for k in range(4)]
            w.dataset_service.install_primary(sources[0], "", "A", show_3d=False)
            for i in range(1, 4):
                w._append_dataset(sources[i], "", str(i))
            wait_until(lambda: w._analysis is not None and not w._window_anim_running())
            if args.native:
                wait_until(lambda: w._primed_view is not None and not w._gl_warmup.isActive())
            report = dict(version=__version__, platform=app.platformName(), shape=shape,
                          scale=w.devicePixelRatioF(), auto=[measure() for _ in range(2*args.repeat)])
            w._size_mode = "fixed"
            report["fixed"] = [measure() for _ in range(2*args.repeat)]
            if args.native:
                start = perf_counter()
                w._toggle_content("right")
                report["open_3d_click_ms"] = round((perf_counter()-start)*1000, 1)
                wait_until(lambda: w.view3d is not None and w.view3d.isVisible()
                           and w.view3d.isValid() and len(w.view3d.face_keys) == 3)
                report["open_3d_ready_ms"] = round((perf_counter()-start)*1000, 1)
            print(json.dumps(report, indent=2))
        finally:
            w.close()
            w.deleteLater()
            app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)


if __name__ == "__main__":
    main()
