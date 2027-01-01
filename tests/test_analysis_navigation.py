"""Navigation on spectra, measurement, statistics and pairwise differences."""
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview.analysis_dialog import FK, MEASURE, REGION, TIME_FREQ

wait = QtTest.QTest.qWait


class AnalysisNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = make_window()
        self.w._view3d_failed = True
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)

    def open(self, count=2, shape=(9, 24, 160), mode="shot"):
        w = self.w
        for k in range(count):
            vol = synthetic_volume(shape, seed=k+1, with_bad=False)
            w.dataset_service.append_dataset(vol, "", str(k))
        w._on_mode(mode)
        w.open_analysis()
        self.d = w._analysis
        self.nav = self.d.navigation
        self.d.activateWindow()
        self.wait_for_frame(self.d.result_current)

    def wait_for_frame(self, ready):
        wait_until(ready, message=self.d.feedback.text)

    def test_track_keyboard_seeks_stay_local(self):
        self.open()
        track = self.nav.track
        previous = [ds.pos.copy() for ds in self.w.datasets]
        for key, index in ((QtCore.Qt.Key_Home, 0), (QtCore.Qt.Key_Right, 1),
                           (QtCore.Qt.Key_End, 8), (QtCore.Qt.Key_Left, 7)):
            QtTest.QTest.keyClick(track, key)
            self.wait_for_frame(self.d.result_current)
            self.assertEqual(self.d._drawn, index)
            self.assertEqual(track.position(), index)
        self.assertEqual([ds.pos for ds in self.w.datasets], previous)

    def test_calibration_updates_local_spectrum_and_export_without_moving_roi(self):
        from seisview import analysis_export
        self.open(1, shape=(9, 32, 200))
        w, d = self.w, self.d
        d.kinds.button(FK).click()
        d.select_region((2, 29, 10, 169))
        d.index.setValue(6)
        d.refresh()
        self.assertTrue(d.result_current())
        spec = d.spectrum.sample_data[0]
        w.spin_dt.setValue(w.vol.dt * 2)
        w.spin_dx.setValue(w.vol.dx * 2)
        w.spin_dt.editingFinished.emit()
        self.assertFalse(d.action.isEnabled() or d.figure_button.isEnabled())
        with self.assertRaises(ValueError):
            analysis_export.matrix(d)
        self.wait_for_frame(d.result_current)
        self.assertEqual((d._drawn, d.index.value()), (6, 6))
        self.assertEqual(d.selection, (2, 29, 10, 169))
        self.assertFalse(d.navigation.following)
        _, meta = analysis_export.matrix(d)
        self.assertEqual((meta["dt"], meta["dx"]), (w.vol.dt, w.vol.dx))
        np.testing.assert_allclose(meta["frequency"], spec.freq/2)
        np.testing.assert_allclose(meta["x"], spec.x/2)
        self.assertEqual(w.pos["shot"], 4)

    def test_nonreference_calibration_rechecks_all_shared_spectra(self):
        from seisview import analysis_export
        self.open()
        w, d = self.w, self.d
        w._on_active_changed(1)
        d.source.setCurrentIndex(0)
        d.kinds.button(FK).click()
        d.shared.setChecked(True)
        d.refresh()
        self.assertEqual(len(d.spectrum.samples), 2)
        w.spin_dt.setValue(w.vol.dt * 2)
        w.spin_dt.editingFinished.emit()
        self.wait_for_frame(d.result_current)
        self.assertEqual(len(d.spectrum.samples), 1)
        self.assertEqual(analysis_export.matrix(d)[1]["sources"], [d.names[0]])
        self.assertIn("跳过数据 2", d.info.text())
        self.assertIn("dt 不同", d.info.toolTip())
        self.assertIn(w.datasets[1].display_name, d.info.toolTip())
        w.datasets[1].vol.dt = w.datasets[0].vol.dt
        # Even without a UI notification the old matrix is no longer valid.
        with self.assertRaises(ValueError):
            analysis_export.matrix(d)
        self.assertFalse(d.ensure_result())
        self.wait_for_frame(d.result_current)
        self.assertEqual(len(d.spectrum.samples), 2)
        self.assertNotIn("dt 不同", d.info.toolTip())

    def test_live_difference_retains_limits_zoom_and_matching_arrays(self):
        self.open()
        d, n = self.d, self.nav
        d.diff_tab.click()
        panel = d.difference
        panel.views[0].scaleBy((.65, .65))
        zoom = panel.views[0].viewRange()
        for preset, pos in [(2, 2), (4, 6)]:
            if preset == 4:
                panel._adjust(.75)
            else:
                panel.preset.setCurrentIndex(preset)
            n._seek(pos)
            self.wait_for_frame(lambda: panel.position == pos)
            x, y = [ds.vol.data[pos].T for ds in self.w.datasets]
            delta = y.astype(float) - x
            for got, expected in zip(panel.arrays, (x, y, delta)):
                np.testing.assert_array_equal(got, expected)
            np.testing.assert_allclose(panel.views[0].viewRange(), zoom)
            limit = .75 if preset == 4 else np.percentile(np.abs(delta), 99)
            np.testing.assert_allclose(panel.bar.levels, [-limit, limit])
            self.assertTrue(d.action.isEnabled())
        n._commit(6)
        self.assertEqual(panel.position, 6)
        self.assertEqual(self.w.datasets[0].pos["shot"], 4)

    def test_live_spectra_and_statistics_follow_newest_request(self):
        self.open()
        d, n = self.d, self.nav
        d.scope.setCurrentIndex(1)
        for pos in [1, 7]:
            if pos == 7:
                d.kinds.button(TIME_FREQ).click()
            n._seek(pos)
            self.wait_for_frame(lambda: d._drawn == pos)
            self.assertEqual(d._spectra[0][2], pos)
            self.assertTrue(d.action.isEnabled())
            n._commit(pos)
        d.pages.button(1).click()
        d.methods.button(REGION).click()
        for pos in (0, 5, 2, 8):
            n._seek(pos)
            d._preview_slice()
        self.wait_for_frame(lambda: d._drawn == 8)
        for k, region in d.regions.items():
            np.testing.assert_array_equal(region, self.w.datasets[k].vol.data[8].T)
        n._commit(5)
        self.assertTrue(d.ensure_result())
        self.assertEqual(d._drawn, 5)

    def test_late_worker_cannot_overwrite_released_frame(self):
        import threading
        from seisview import analysis as calc

        self.open()
        d, n = self.d, self.nav
        started, release = threading.Event(), threading.Event()
        original = calc.amplitude

        def delayed(*args, **kwargs):
            if threading.current_thread() is not threading.main_thread():
                started.set()
                release.wait(3)
            return original(*args, **kwargs)

        with patch.object(calc, "amplitude", side_effect=delayed):
            try:
                n._seek(1)
                self.wait_for_frame(started.is_set)
                n._seek(2)
                n._commit(8)
                self.assertTrue(d.ensure_result())
                self.assertEqual(d._spectra[0][2], 8)
            finally:
                release.set()
            self.wait_for_frame(lambda: d.live._context is None)
        self.assertEqual(d._drawn, 8)
        self.assertEqual(d._spectra[0][2], 8)

    def test_local_navigation_preserves_window_and_commits_exact_release(self):
        self.open()
        d, w, n = self.d, self.w, self.nav
        d.kinds.button(FK).click()
        d.select_region((3, 18, 20, 110))
        d.refresh()
        before = [dict(ds.pos) for ds in w.datasets]
        d.spectrum.vb.scaleBy((.6, .6))
        zoom = d.spectrum.vb.viewRange()
        track = d.playhead
        point = lambda val: QtCore.QPoint(round(track._x_of(val, track.width())), 12)
        with patch.object(d, "compute_spectrum", wraps=d.compute_spectrum) as run:
            QtTest.QTest.mousePress(track, QtCore.Qt.LeftButton, pos=point(1))
            QtTest.QTest.mouseMove(track, point(3))
            self.wait_for_frame(lambda: d._drawn == 3)
            self.assertEqual(d.index.value(), 3)
            self.assertEqual(d._drawn, 3)
            self.assertTrue(d.action.isEnabled())
            self.assertEqual(d._spectra[0][2], 3)
            self.assertGreaterEqual(run.call_count, 1)
            run.reset_mock()
            QtTest.QTest.mouseRelease(track, QtCore.Qt.LeftButton, pos=point(8))
            wait(160)
            run.assert_called_once()
        self.assertEqual((track.position(), d.index.value()), (8, 8))
        self.assertFalse(n.next.isEnabled())
        self.assertFalse(n.following)
        self.assertTrue(d.action.isEnabled())
        self.assertEqual(d.selection, (3, 18, 20, 110))
        np.testing.assert_allclose(d.spectrum.vb.viewRange(), zoom)
        self.assertEqual(before, [ds.pos for ds in w.datasets])
        for k, data in d.regions.items():
            np.testing.assert_array_equal(data, w.datasets[k].vol.data[8, 3:19, 20:111].T)
        d.cycle.click()
        d.kinds.button(TIME_FREQ).click()
        self.assertEqual(d._drawn, 8)
        self.assertEqual(d.trace, 10)
        np.testing.assert_array_equal(d.section.face, w.datasets[0].vol.data[8].T)
        n.prev.click()
        self.assertEqual(d._drawn, 7)
        d.index.setValue(0)
        self.assertFalse(n.prev.isEnabled())
        QtTest.QTest.keyClick(d, QtCore.Qt.Key_PageDown)
        self.assertEqual(d._drawn, 1)

    def test_amplitude_zoom_survives_new_peak_and_reset_uses_new_limits(self):
        self.open()
        d = self.d
        plot = d.spectrum
        initial = plot.full
        curves = plot.listDataItems()
        plot.vb.scaleBy((.5, .5))
        zoom = plot.vb.viewRange()
        self.nav.next.click()
        d.refresh()
        self.assertNotEqual(plot.full, initial)
        self.assertEqual(curves, plot.listDataItems())
        for curve, (_, _, amp) in zip(curves, d._spectra[1]):
            np.testing.assert_array_equal(curve.yData, amp)
        np.testing.assert_allclose(plot.vb.viewRange(), zoom)
        plot.reset()
        np.testing.assert_allclose(plot.vb.viewRange(), plot.full)
        self.nav.prev.click()
        d.refresh()
        np.testing.assert_allclose(plot.vb.viewRange(), initial)

    def test_follow_pause_apply_and_resume(self):
        self.open()
        w, d, n = self.w, self.d, self.nav
        self.assertTrue(n.following)
        track_width = n.track.width()
        w._on_slice_index(2)
        self.assertEqual(d._drawn, 2)
        d.index.setValue(7)
        w._on_slice_index(5)
        self.assertEqual(d._drawn, 7)
        self.assertFalse(n.following)
        self.assertEqual(n.track.width(), track_width)
        self.assertEqual(n.track._reference, 5)
        self.assertIn("5", n.return_action.text())
        self.assertIn("7", n.send_action.text())
        marker = QtCore.QPoint(round(n.track._x_of(5, n.track.width())), n.track.height()//2)
        QtTest.QTest.mouseClick(n.track, QtCore.Qt.LeftButton, pos=marker)
        self.assertEqual(d._drawn, 5)
        self.assertEqual(n.track.width(), track_width)
        d.index.setValue(3)
        d.index.setValue(5)
        self.assertTrue(n.following)
        self.assertEqual(n.track.width(), track_width)
        d.index.setValue(6)
        n.send_action.trigger()
        self.assertEqual([ds.pos["shot"] for ds in w.datasets], [6, 6])
        self.assertTrue(n.following)
        self.assertEqual(w.playhead.position(), 6)
        d.index.setValue(7)
        w._on_slice_index(7)
        self.assertTrue(n.following)
        w._on_slice_index(6)
        self.assertEqual(d._drawn, 6)
        d.showMinimized()
        wait(40)
        w._on_slice_index(1)
        self.assertEqual(d._drawn, 6)
        d.showNormal()
        wait(160)
        self.assertEqual(d._drawn, 1)
        w.chk_sync.setChecked(False)
        d.cycle.click()
        d.index.setValue(4)
        n.send_action.trigger()
        self.assertEqual(w.active, 0)
        self.assertEqual([ds.pos["shot"] for ds in w.datasets], [4, 1])

    def test_points_are_local_regions_reuse_zoom_and_recompute(self):
        self.open()
        w, d = self.w, self.d
        d.pages.button(1).click()
        d.methods.button(MEASURE).click()
        d.index.setValue(2)
        d.pick((3, 10))
        d.pick((11, 28))
        d.section.vb.scaleBy((.6, .6))
        zoom = d.section.vb.viewRange()
        d.index.setValue(3)
        self.assertFalse(d.points)
        d.pick((4, 25))
        d.index.setValue(2)
        self.assertEqual(d.points, [(3, 10), (11, 28)])
        d.methods.button(REGION).click()
        d.select_region((2, 10, 5, 51))
        d.refresh()
        original = d.clipboard_text
        d.index.setValue(3)
        d.refresh()
        self.assertNotEqual(d.clipboard_text, original)
        self.assertEqual(d.selection, (2, 10, 5, 51))
        np.testing.assert_allclose(d.section.vb.viewRange(), zoom)
        for k, values in d.regions.items():
            np.testing.assert_array_equal(values, w.datasets[k].vol.data[3, 2:11, 5:52].T)
        d.methods.button(MEASURE).click()
        self.assertEqual(d.points, [(4, 25)])

    def test_compact_difference_probe_and_toolbar(self):
        self.open(count=3)
        d = self.d
        d.diff_tab.click()
        panel = d.difference
        wait(90)
        self.assertTrue(panel.controls.isVisible() and panel.footer.isVisible())
        self.assertFalse(panel.details.isVisible() or d.info.isVisible())
        height = panel.plots[0].height()
        vb = panel.views[0]
        panel._read(vb, vb.mapViewToScene(QtCore.QPointF(7.25, 45.25)))
        wait(40)
        self.assertEqual(panel.plots[0].height(), height)
        self.assertIn("45", panel.readout.full_text())
        for label, array in zip(panel.amplitudes, panel.arrays):
            self.assertEqual(label.text(), f"{array[45,7]:.6g}")
        panel.swap.click()
        self.assertTrue(all(not label.text() for label in panel.amplitudes))
        self.assertFalse(panel.readout.full_text())
        panel.detail.click()
        wait(50)
        self.assertTrue(panel.details.isVisible())
        panel.detail.click()
        d.resize(840, 590)
        wait(60)
        self.assertGreater(panel.controls.y(), d.tabs.y())
        d.pages.button(0).click()
        self.assertFalse(panel.controls.isVisible() or panel.footer.isVisible())
        self.assertTrue(d.info.isVisible())

    def test_difference_across_four_sources_and_explicit_pair_apply(self):
        self.open(count=4)
        w, d, n = self.w, self.d, self.nav
        w.chk_sync.setChecked(False)
        d.index.setValue(2)
        d.diff_tab.click()
        panel = d.difference
        self.assertEqual(panel.position, 2)
        panel.views[0].scaleBy((.5, .5))
        zoom = panel.views[0].viewRange()
        panel.limit.setText("0.8")
        panel.limit.editingFinished.emit()
        panel.minuend.setCurrentIndex(3)
        panel.reference.setCurrentIndex(2)
        d.index.setValue(8)
        expected = w.datasets[3].vol.data[8].T.astype(float) - w.datasets[2].vol.data[8].T
        np.testing.assert_array_equal(panel.delta, expected)
        panel.swap.click()
        np.testing.assert_array_equal(panel.delta, -expected)
        for view in panel.views:
            np.testing.assert_allclose(view.viewRange(), zoom)
        self.assertEqual(panel.bar.value, .8)
        self.assertEqual([ds.pos["shot"] for ds in w.datasets], [4]*4)
        n.send_action.trigger()
        self.assertEqual([ds.pos["shot"] for ds in w.datasets], [4, 4, 8, 8])
        self.assertTrue(n.following)
        panel.minuend.setCurrentIndex(0)
        self.assertTrue(panel.align.isVisible())
        self.assertFalse(n.isVisible())
        panel.align.click()
        self.assertTrue(n.isVisible())
        self.assertEqual(n.track.position(), panel.position)

    def test_automatic_axis_and_fixed_slices(self):
        self.open(mode="recv")
        d, w = self.d, self.w
        self.assertEqual(d.index.maximum(), 23)
        d.index.setValue(22)
        np.testing.assert_array_equal(d.face, w.datasets[1].vol.data[:, 22, :].T)
        self.nav.return_action.trigger()
        d.pages.button(1).click()
        w._on_mode("time")
        self.assertEqual(d.index.maximum(), 159)
        self.assertEqual(d.mode, "time")
        d.index.setValue(37)
        np.testing.assert_array_equal(d.face, w.datasets[1].vol.data[:, :, 37])
        d.pages.button(0).click()
        self.assertEqual(d.mode, "shot")
        self.assertEqual(d.index.maximum(), 8)
        w.clear_data()
        self.open(shape=(1, 24, 160))
        self.assertFalse(self.nav.isVisible())
        self.d.diff_tab.click()
        self.assertFalse(self.nav.isVisible())
