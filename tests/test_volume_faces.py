"""Three-plane computation, publication and cancellation without a GPU."""
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import render, volume_faces
from seisview.display_pipeline import DisplayPipeline
from seisview.volume import display_face, shared_clim


class VolumeFacesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        w = self.w = make_window()
        w._view3d_failed = True
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        for i in range(4):
            w.dataset_service.append_dataset(synthetic_volume((9, 32, 231), seed=i), "", str(i))
        w._on_mode("shot")
        self.view = Mock(_vol=w.reference_vol, face_keys={})
        self.view.isHidden.return_value = False
        w.view3d = self.view
        w._gl_async = True

    def wait_for_textures(self):
        wait_until(lambda: not self.w._volume_faces.busy and len(self.view.face_keys) == 3)

    def test_slow_planes_never_overwrite_a_later_shot(self):
        w = self.w
        started, release = threading.Event(), threading.Event()
        jobs = []
        original = volume_faces._prepare

        def hold(*args):
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            jobs.append(args[4])
            started.set()
            release.wait(4)
            return original(*args)

        w.chk_agc.setChecked(True)
        size = w.size()
        with patch.object(volume_faces, "_prepare", side_effect=hold):
            try:
                w._toggle_content("right")
                wait_until(started.is_set)
                for pos in (2, 6, 3):
                    w._on_slice_index(pos)
                self.assertEqual(w.size(), size)
                self.view.update_faces.assert_not_called()
            finally:
                release.set()
            self.wait_for_textures()
        self.assertEqual(jobs, [["shot", "recv", "time"], ["shot"]])
        self.view.update_faces.assert_called_once()
        s, r, t, textures = self.view.update_faces.call_args.args
        self.assertEqual(s, 3)
        active = w.datasets[w.reference_index]
        settings = w._display_settings()
        for mode, index in zip(("shot", "recv", "time"), (s, r, t)):
            if mode == "shot":
                img, levels = w._panel_image(w.reference_index)
            else:
                window = settings.agc_window_for(mode)
                planes = [display_face(d.vol, mode, d.pos[mode], max_side=settings.decimation,
                                       agc_window=window) for d in w.datasets]
                img = planes[w.reference_index]
                levels = w.pipeline.scale_window(
                    shared_clim(planes, "p98" if window is not None else settings.clim_mode), settings)
            self.assertEqual(index, active.pos[mode])
            expected = render.face_texture(render.face_orientation(img, mode), settings.cmap, levels)
            np.testing.assert_array_equal(textures[mode], expected)

    def test_hiding_and_reopening_discards_pending_work(self):
        w = self.w
        started, release = threading.Event(), threading.Event()
        original = volume_faces._prepare

        def hold(*args):
            started.set()
            release.wait(4)
            return original(*args)

        with patch.object(volume_faces, "_prepare", side_effect=hold):
            try:
                w._toggle_content("right")
                wait_until(started.is_set)
                w._toggle_content("right")
                w._on_slice_index(1)
            finally:
                release.set()
            wait_until(lambda: w._volume_faces.worker._context is None)
        self.assertFalse(w._volume_faces.ready)
        self.view.update_faces.assert_not_called()
        w._toggle_content("right")
        self.wait_for_textures()
        self.assertEqual(self.view.update_faces.call_args.args[0], 1)

    def test_ready_before_driver_and_recolor(self):
        w = self.w
        w.view3d = None
        w._content_shown["right"] = True
        w._volume_faces.refresh(w._display_settings())
        wait_until(lambda: bool(w._volume_faces.ready))
        w.view3d = self.view
        with patch.object(w._volume_faces.worker, "submit") as submit:
            w._refresh_faces()
            submit.assert_not_called()
        self.view.update_faces.assert_called_once()
        self.assertFalse(w._volume_faces.ready)
        w.cmap_combo.set_cmap("gray")
        w._refresh_faces()
        self.wait_for_textures()
        self.assertEqual(self.view.update_faces.call_count, 2)

    def test_time_plane_shared_limits_sample_strided_views_before_copy(self):
        w = self.w
        settings = w._display_settings()
        sources = []
        for i in range(4):
            vol = synthetic_volume((262, 240, 9), seed=i)
            sources.append(Mock(vol=vol, pos={"time": 4}))
        planes = [display_face(d.vol, "time", 4) for d in sources]
        expected = DisplayPipeline.scale_window(shared_clim(planes, settings.clim_mode), settings)
        with patch("seisview.display_pipeline.display_face", side_effect=AssertionError):
            actual = DisplayPipeline().clim_for_face(sources, "time", settings, 2, "shot",
                                                     active_image=planes[2])
        self.assertEqual(actual, expected)
