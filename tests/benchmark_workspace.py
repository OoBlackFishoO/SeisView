"""Opt-in four-section benchmark. Run with python tests/benchmark_workspace.py.

Timings are observations, not assertions. A skipped shot, stale release or
unbounded frame history is a correctness failure even on a slow machine.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from golden_utils import QtCore, ensure_app, make_window, synthetic_volume, wait_until
from seisview import __version__, render
from seisview.volume import display_face

SHAPE = (9, 601, 1024)


def timings(values):
    return dict(zip(("median", "p90", "max"),
                    np.round(np.percentile(values, [50, 90, 100]), 2).tolist()))


def measure(w, steps, agc):
    w.chk_agc.setChecked(agc)
    w._on_slice_index(0)
    w.chk_loop.setChecked(True)
    w.speed_combo.setCurrentIndex(w.speed_combo.count()-1)
    frames, durations, beats = [], [], []
    original = w._draw_sections

    def record(**kwargs):
        start = perf_counter()
        original(**kwargs)
        durations.append((perf_counter()-start)*1000)
        frames.append(w.pos["shot"])
        if len(frames) >= steps:
            w._stop()

    tick = QtCore.QTimer(interval=10)
    tick.timeout.connect(lambda: beats.append(perf_counter()))
    with patch.object(w, "_draw_sections", record):
        start = perf_counter()
        beats.append(start)
        try:
            tick.start()
            w._toggle_play()
            wait_until(lambda: len(frames) >= steps, timeout=steps*2000)
        finally:
            w._stop()
            tick.stop()
        beats.append(perf_counter())
    if frames != [i % SHAPE[0] for i in range(1, steps+1)]:
        raise AssertionError(f"Unexpected shot order: {frames}")
    if any(len(cache) > 4 for cache in (w.pipeline.samples, w.pipeline.raw_cache, w.pipeline.panel_cache)):
        raise AssertionError("Playback retained previous cuts")

    for pos in (2, 1, 8, 3, 6):
        w.tools.seek(pos)
        w.tools._preview_seek()
    w.tools.finish_seek(7)
    wait_until(lambda: w.playback.requested is None)
    settings = w._display_settings()
    for panel, source in zip(w.panels, w.datasets):
        if source.pos["shot"] != 7:
            raise AssertionError("The last release lost to an older frame")
        plane = display_face(source.vol, "shot", 7, max_side=settings.decimation,
                             agc_window=101 if agc else None)
        np.testing.assert_array_equal(panel.view._img.image,
                                      render.to_rgba(plane, settings.cmap, w._clim))
    return dict(agc_window=101 if agc else None, steps=steps,
                elapsed_s=round(beats[-1]-start, 3),
                draw_sections_ms=timings(durations),
                event_loop_interval_ms=timings(np.diff(beats)*1000))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=int, default=24)
    args = parser.parse_args()
    if args.steps < 1:
        parser.error("--steps must be positive")
    with tempfile.TemporaryDirectory() as folder:
        os.environ["SEISVIEW_SETTINGS"] = str(Path(folder)/"benchmark.ini")
        app = ensure_app()
        w = make_window()
        try:
            w._view3d_failed = True
            for i in range(4):
                w.dataset_service.append_dataset(synthetic_volume(SHAPE, seed=i, with_bad=False), "", str(i))
            w._on_mode("shot")
            w.chk_sync.setChecked(True)
            w.combo_agc.setCurrentIndex(w.combo_agc.findData(101))
            wait_until(lambda: not w._window_anim_running())
            report = dict(version=__version__, qt=app.platformName(), shape=SHAPE,
                          results=[measure(w, args.steps, agc) for agc in (False, True)])
            print(json.dumps(report, indent=2))
        finally:
            w.close()
            w.deleteLater()
            app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)


if __name__ == "__main__":
    main()
