"""Incremental rendering and asynchronous workspace interaction."""
import threading
import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import display_pipeline, playback, render
from seisview.volume import display_face, shared_clim


class PlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        w = self.w = make_window()
        w._view3d_failed = True
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        for k in range(4):
            vol = synthetic_volume((7, 251, 512), seed=k, with_bad=False)
            w.dataset_service.append_dataset(vol, "", str(k))
        w._on_mode("shot")
        w.combo_agc.setCurrentIndex(w.combo_agc.findData(101))
        w.chk_agc.setChecked(True)

    def assert_images(self):
        w = self.w
        arrays = [display_face(d.vol, d.mode, d.pos[d.mode], agc_window=101) for d in w.datasets]
        np.testing.assert_allclose(w._clim, shared_clim(arrays, "p98"))
        for k, image in enumerate(arrays):
            np.testing.assert_array_equal(w.panels[k].view._img.image,
                                          render.to_rgba(image, w.cmap_combo.cmap(), w._clim))

    def test_independent_step_reuses_three_planes_and_closed_waveform(self):
        w = self.w
        w.chk_sync.setChecked(False)
        old = [w._panel_image(i)[0] for i in range(4)]
        with patch.object(display_pipeline, "display_face", wraps=display_face) as read, \
                patch.object(w.trace_view, "set_traces", wraps=w.trace_view.set_traces) as draw:
            w._on_slice_index(1)
            read.assert_called_once()
            for k, arr in enumerate(old):
                self.assertEqual(w._panel_image(k)[0] is arr, k != w.active)
            self.assert_images()
            w.tools.set_alias(2, "new")
            read.assert_called_once()
            draw.assert_not_called()
            w._toggle_content("trace")
            draw.assert_called_once()
        for ds, curve in zip(w.datasets, w.trace_view._curves):
            np.testing.assert_array_equal(curve.getData()[1], ds.vol.take_trace(ds.pos["shot"], ds.pos["recv"]))

    def test_contrast_change_before_timer_reuses_plane_but_updates_levels(self):
        w = self.w
        settings = w._display_settings()
        image, limits = w.pipeline.panel_image(0, w.datasets, settings)
        changed = replace(settings, contrast=settings.contrast*2)
        w.pipeline.begin_frame(w.datasets, changed)
        updated, new_limits = w.pipeline.panel_image(0, w.datasets, changed)
        self.assertIs(updated, image)
        self.assertAlmostEqual(np.mean(new_limits), np.mean(limits))
        self.assertAlmostEqual(np.ptp(new_limits), 2*np.ptp(limits))

    def test_detail_and_grid_statistics_follow_the_active_source(self):
        w = self.w
        w.section_grid.toggle(0)
        original = w._stats.copy()
        w.section_grid.cycle()
        self.assertNotEqual(original, w._stats)
        w.section_grid.restore()
        w._on_active_changed(0)
        self.assertEqual(w._stats, original)

    def test_fast_step_burst_keeps_net_position_when_image_preparation_lags(self):
        w = self.w
        w._on_slice_index(5)
        w._toggle_play()
        for delta in (1, 1, 1, -1, 1):
            w._step(delta)
        self.assertFalse(w._timer.isActive())
        self.assertEqual(w.playback.requested, 6)
        self.assertEqual(w.playback.queued, 1)
        wait_until(lambda: w.playback.requested is None)
        self.assertEqual([d.pos["shot"] for d in w.datasets], [1]*4)
        self.assert_images()

    def test_zoomed_grid_restores_the_newest_hidden_planes(self):
        w = self.w
        w.section_grid.toggle(0)
        with patch.object(w.panels[1].view, "recolor", wraps=w.panels[1].view.recolor) as color:
            w._on_slice_index(0)
            w._on_slice_index(5)
            color.assert_not_called()
            w.section_grid.restore()
            color.assert_called_once()
        self.assert_images()

    def test_drag_release_discards_stale_frame_and_matches_direct_pixels(self):
        w = self.w
        started, finish = threading.Event(), threading.Event()
        original = playback._prepare

        def stall(*args):
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            started.set()
            finish.wait(3)
            return original(*args)

        with patch.object(playback, "_prepare", side_effect=stall):
            try:
                w.playback.request(2)
                wait_until(started.is_set)
                for pos in [4, 6, 1]:
                    w.playback.request(pos)
                w.tools.finish_seek(5)
                self.assertEqual(w.pos["shot"], 3)
            finally:
                finish.set()
            wait_until(lambda: w.playback.requested is None)
        self.assertEqual(w.playhead.position(), 5)
        self.assertEqual([ds.pos["shot"] for ds in w.datasets], [5]*4)
        self.assert_images()

    def test_pausing_or_editing_cancels_late_frame(self):
        w = self.w
        for action in (w._stop, lambda: w._on_slice_index(6)):
            w._tick()
            self.assertIsNotNone(w.playback.requested)
            action()
            position = w.pos["shot"]
            wait_until(lambda: w.playback.worker._context is None)
            self.assertEqual(w.pos["shot"], position)
            self.assert_images()

    def test_last_frame_survives_color_change_and_active_change(self):
        w = self.w
        w.playback.request(4)
        w.contrast.set_value(200)
        w._flush_contrast()
        wait_until(lambda: w.playback.requested is None)
        self.assertEqual(w.pos["shot"], 4)
        for k, panel in enumerate(w.panels):
            a, limits = w._panel_image(k)
            np.testing.assert_array_equal(panel.view._img.image, render.to_rgba(a, "seismic", limits))
        w.tools.finish_seek(2)
        w._on_active_changed(1)
        self.assertEqual(w.pos["shot"], 2)
        self.assertIsNone(w.playback.requested)
