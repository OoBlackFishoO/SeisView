"""Coincident raw traces and the integrated analysis page."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import calibration, export, loaders, style, zero_offset as zero
from seisview.analysis_export import matrix, suggested_name, write
from seisview.tool_catalog import TOOLS_BY_KEY, unavailable
from seisview.volume import SeisVolume


class Extraction(unittest.TestCase):
    def test_coordinates_account_for_trace_order_y_and_ambiguity(self):
        import segyio
        tf = segyio.TraceField
        v = synthetic_volume((5, 6, 36), with_bad=False)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"test.sgy"
            export.export(p, v.data, "sgy", dt_us=2000, dx=10., ds=10., with_coords=True)
            with segyio.open(p, "r+", ignore_geometry=True) as handle:
                for s in range(v.ns):
                    for r in range(v.nr):
                        # File order is reversed, only Y separates adjacent receivers.
                        y = s if s == 3 and r == 1 else r
                        handle.header[s*v.nr+r].update({
                            tf.TraceNumber: v.nr-r, tf.SourceX: 1, tf.GroupX: 1,
                            tf.SourceY: s, tf.GroupY: y, tf.offset: 0})
            version = loaders.source_version(p)
            path = zero.header_plan(p, version, v.shape)
            self.assertEqual(path.receivers.tolist(), [5, 4, 3, -1, 1])
            self.assertEqual(path.method, "coordinates")
            values, valid = zero.extract(loaders.load_array(p, ""), path)
            for s in np.flatnonzero(valid):
                np.testing.assert_array_equal(values[:, s], v.data[s, s])
            with self.assertRaises(ValueError):
                zero.header_plan(p, "old", v.shape)

    def test_header_absence_is_not_evidence_of_zero_offset(self):
        import segyio
        v = synthetic_volume((4, 6, 36))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"test.sgy"
            export.export(p, v.data, "sgy", dt_us=2000, dx=10., ds=10., with_coords=False)
            self.assertIsNone(zero.header_plan(p, loaders.source_version(p), v.shape))
            with segyio.open(p, "r+", ignore_geometry=True) as handle:
                for i in range(v.ns*v.nr):
                    handle.header[i].update({segyio.TraceField.offset: (i % v.nr-2)*10})
            path = zero.header_plan(p, loaders.source_version(p), v.shape)
            self.assertEqual(path.method, "offset")
            self.assertEqual(path.receivers.tolist(), [2]*v.ns)

    def test_sloping_slice_not_fixed_receiver(self):
        raw = np.arange(11 * 9 * 6).reshape(11, 9, 6).transpose(1, 2, 0)
        vol = SeisVolume("SRT", raw)
        result, valid = zero.extract(vol.data, zero.plan(vol))
        self.assertEqual(result.shape, (11, 9))
        for i in range(6):
            np.testing.assert_array_equal(result[:, i], raw[i, i, :])
        self.assertTrue(np.isnan(result[:, 6:]).all())
        self.assertEqual(valid.tolist(), [True]*6 + [False]*3)
        self.assertFalse(np.shares_memory(raw, result))

    def test_exact_only_gaps_bad_samples_and_zero_amplitude(self):
        vol = synthetic_volume((9, 10, 7), with_bad=False)
        vol.dx, vol.ds = 10., 15.
        vol.data[0, 0] = 0
        vol.data[2, 3, 1] = np.nan
        vol.data[4, 6] = np.nan
        path = zero.plan(vol, by_spacing=True)
        self.assertEqual(path.receivers.tolist(), [0, -1, 3, -1, 6, -1, 9, -1, -1])
        result, valid = zero.extract(vol.data, path)
        self.assertEqual(np.flatnonzero(valid).tolist(), [0, 2, 6])
        self.assertTrue(np.isnan(result[:, ~valid]).all())
        np.testing.assert_array_equal(result[:, 2], vol.data[2, 3])
        np.testing.assert_array_equal(result[:, 6], vol.data[6, 9])

    def test_no_unconfirmed_or_index_only_distances(self):
        v = synthetic_volume()
        calibration.apply(v, ("file", "file", "default"))
        with self.assertRaises(ValueError):
            zero.plan(v, by_spacing=True)
        calibration.apply(v, ("file", "file", "file"))
        v.meta["index_coordinates"] = True
        self.assertIsNone(zero.intervals(v))
        np.testing.assert_array_equal(zero.plan(v).receivers, np.arange(v.ns))

    def test_reject_single_gathers_and_cooperative_cancel(self):
        for shape in [(1, 8, 4), (2, 1, 4), (6, 8, 1)]:
            with self.assertRaises(ValueError):
                zero.plan(synthetic_volume(shape, with_bad=False))
        v = synthetic_volume()
        def cancel():
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            zero.extract(v.data, zero.plan(v), cancel)


class ProfilePage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        motion = patch.object(style, "reduce_motion", True)
        motion.start()
        self.addCleanup(motion.stop)
        self.w = w = make_window()
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._view3d_failed = True

    def open_profile(self):
        w = self.w
        w.btn_zero_offset.click()
        wait_until(lambda: w._analysis and w._analysis.isVisible() and w._analysis.result_current())
        self.assertEqual(w._analysis.current_tool_key(), "zero_offset")
        return w._analysis

    def test_from_time_slice_click_and_export(self):
        w = self.w
        v = synthetic_volume((8, 18, 150), with_bad=False)
        w._append_dataset(v, "", "A")
        w._on_mode("time")
        self.assertFalse(w.btn_zero_offset.isHidden())
        d = self.open_profile()
        p = d.zero_offset
        self.assertEqual((d.mode, w.mode), ("shot", "time"))
        shots = np.arange(v.ns)
        expected = v.data[shots, 2*shots].T
        np.testing.assert_array_equal(matrix(d)[0], expected)
        original = p.plot.face
        pos = p.plot.mapFromScene(p.plot.vb.mapViewToScene(QtCore.QPointF(2, 60)))
        QtTest.QTest.mouseClick(p.plot.viewport(), QtCore.Qt.LeftButton, pos=pos)
        wait_until(d.result_current)
        self.assertEqual(d.index.value(), 2)
        self.assertIs(p.plot.face, original)
        self.assertEqual(d.section.line.value(), 4)
        np.testing.assert_array_equal(d.face[:, 4], expected[:, 2])
        self.assertFalse(d.figure_button.isEnabled())
        self.assertTrue(suggested_name(d, "测试").endswith("全部炮"))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"profile.npy"
            write(d, path, "npy")
            write(d, path.with_suffix(".png"), "png")
            self.assertGreater(path.with_suffix(".png").stat().st_size, 1024)
            np.testing.assert_array_equal(np.load(path), expected)
            meta = json.loads(path.with_suffix(".json").read_text("utf8"))
            self.assertEqual(meta["receiver_by_shot"], (2*shots).tolist())
        p.rule.setCurrentIndex(0)
        self.assertFalse(d.result_current())
        wait_until(d.result_current)
        np.testing.assert_array_equal(matrix(d)[0], v.data[shots, shots].T)
        self.assertEqual(d.section.line.value(), 2)
        for height in (535, 690):
            d.resize(920, height)
            self.app.processEvents()
            self.assertEqual(p.plot.height(), d.section.height())
        d.navigate_to("region")
        wait_until(d.result_current)
        self.assertIsNone(p.plot.face)
        self.assertTrue(d.range_bar.isVisible())

    def test_su_moving_receivers_choose_header_then_manual_diagonal(self):
        v = synthetic_volume((4, 8, 40), with_bad=False)
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp)/"test.su"
            export.export(file, v.data, "su", dt_us=2000, dx=10., ds=10., with_coords=True)
            vol = SeisVolume("SU", loaders.load_array(file, "").copy(), **loaders.load_meta(file, ""))
            self.w._append_dataset(vol, str(file), "SU")
            d = self.open_profile()
            self.assertEqual(matrix(d)[1]["method"], "coordinates")
            np.testing.assert_array_equal(matrix(d)[0], v.data[:, 0].T)
            d.zero_offset.rule.setCurrentIndex(0)
            wait_until(d.result_current)
            s = np.arange(v.ns)
            np.testing.assert_array_equal(matrix(d)[0], v.data[s, s].T)

    def test_empty_workspace_example(self):
        w = self.w
        w.btn_find.click()
        finder = w.btn_find.popup
        finder.query.setText("零偏移距剖面")
        self.app.processEvents()
        self.assertEqual(finder.selected(), "zero_offset")
        finder.demo.click()
        wait_until(lambda: w._analysis and w._analysis.result_current())
        d = w._analysis
        self.assertEqual(d.current_tool_key(), "zero_offset")
        self.assertEqual(matrix(d)[1]["receiver_by_shot"][12], 24)
        d.navigate_to("measure")
        self.assertFalse(d.zero_offset.guide.isVisible())
        self.assertTrue(d.figure_button.isVisible())

    def test_index_only_then_switch_to_invalid_source(self):
        w = self.w
        v = synthetic_volume((7, 5, 80), with_bad=False)
        calibration.apply(v, ("default",)*3)
        w._append_dataset(v, "", "A")
        w._append_dataset(synthetic_volume((1, 5, 80), with_bad=False), "", "B")
        w._on_active_changed(0)
        d = self.open_profile()
        self.assertTrue(d.zero_offset.rule.isHidden())
        self.assertIsNone(matrix(d)[1]["dt_seconds"])
        self.assertTrue(np.isnan(matrix(d)[0][:, 5:]).all())
        d.index.setValue(6)
        wait_until(d.result_current)
        self.assertFalse(d.section.line.isVisible())
        d.source.setCurrentIndex(1)
        d.refresh()
        self.assertTrue(unavailable(TOOLS_BY_KEY["zero_offset"], w, inspector=d))
        self.assertFalse(d.result_current())
        self.assertIsNone(d.zero_offset.plot.face)
        self.assertTrue(d.zero_offset.message.isVisible())
        d.source.setCurrentIndex(0)
        wait_until(d.result_current)
        self.assertIs(d.vol, v)

    def test_no_stale_results_during_source_and_grid_changes(self):
        w = self.w
        for i in range(2):
            w._append_dataset(synthetic_volume((6, 16, 60), seed=i, with_bad=False), "", str(i))
        d = self.open_profile()
        idx = 1 - w.active
        d.source.setCurrentIndex(idx)
        with self.assertRaises(ValueError):
            matrix(d)
        d.refresh()
        d.navigate_to("measure")
        self.app.processEvents()
        self.assertIsNone(d.zero_offset.plot.face)
        d.navigate_to("zero_offset")
        wait_until(d.result_current)
        self.assertIs(d.vol, w.datasets[idx].vol)
        d.btn_find.click()
        finder = d.btn_find.popup
        finder.query.setText("零偏移距剖面")
        self.app.processEvents()
        finder.run()
        wait_until(d.result_current)
        self.assertIs(d.vol, w.datasets[idx].vol)
        shots = np.arange(d.vol.ns)
        np.testing.assert_array_equal(matrix(d)[0], d.vol.data[shots, shots*2].T)
        d.vol.ds = d.vol.dx
        self.assertFalse(d.result_current())
        d.sync_display()
        wait_until(d.result_current)
        np.testing.assert_array_equal(matrix(d)[0], d.vol.data[shots, shots].T)
