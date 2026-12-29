"""Analysis dialog integration, export and worker lifetime for wavefield views."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview.analysis_dialog import WAVEFIELD
from seisview.analysis_export import write
from seisview import wavefield_panel


class WavefieldPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = make_window()
        self.w._view3d_failed = True
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def open(self, count=2, mode="shot", known=True, width=33):
        vol = synthetic_volume((5, width, 112), with_bad=False)
        values = np.zeros_like(vol.data)
        for j in range(vol.nr):
            values[:, j, 52+j-16] = -5
        values += .01*vol.data
        for i in range(count):
            v = synthetic_volume(vol.shape, name=f"data{i}", with_bad=False)
            v.data[:] = (1-3*i)*np.roll(values, 4*i, axis=-1)
            v.dx = 10
            v.meta["time_known"] = known
            self.w.dataset_service.append_dataset(v, "", str(i))
        self.w._on_mode(mode)
        self.w.open_analysis()
        d = self.d = self.w._analysis
        d.source.setCurrentIndex(0)
        self.initial_size = d.size()
        self.assertIsNone(d.wavefield)
        d.transform_tab.click()
        self.assertEqual(d.page, WAVEFIELD)
        p = self.p = d.wavefield
        p.slow.setValue(400)
        return d, p

    def wait(self, ready=None):
        if ready is None:
            ready = lambda: self.d.action.isEnabled() and self.p.result is not None
        wait_until(ready, message=self.p.message.text)

    def test_radon_roi_trajectory_coordinates_and_export(self):
        d, p = self.open()
        d.select_region((4, 28, 18, 97))
        self.wait()
        self.assertEqual(d.size(), self.initial_size)
        self.assertIn("+100 ms/km", p.reading.text())
        self.assertIn("52 ms", p.reading.text())
        np.testing.assert_allclose(p.overlay.getData(), [[4, 28], [40, 64]])
        position = p.plot.vb.mapViewToScene(QtCore.QPointF(0, 30))
        QtTest.QTest.mouseClick(p.plot.viewport(), QtCore.Qt.LeftButton,
                                pos=p.plot.mapFromScene(position))
        self.assertTrue(abs(p.overlay.getData()[1].mean()-30) < 1)
        p.peak.click()
        np.testing.assert_allclose(p.overlay.getData()[1], [40, 64])
        out = self.folder / "test.npy"
        write(d, out, "npy")
        meta = json.loads(out.with_suffix(".json").read_text(encoding="utf8"))
        self.assertEqual((meta["y"][0], meta["center_index"]), (18, 16))
        self.assertEqual(meta["x_unit"], "ms/km")
        data = np.load(out)
        self.assertEqual(data.shape, (80, 161))
        self.assertLess(data[34, 100], -4.9)
        write(d, out.with_suffix(".png"), "png")
        self.assertFalse(QtGui.QImage(str(out.with_suffix(".png"))).isNull())
        overlay = p.overlay
        d.diff_tab.click()
        self.assertIsNone(overlay.scene())
        d.pages.button(0).click()
        self.wait(lambda: d.spectrum.isVisible() and d.action.isEnabled())
        self.assertEqual(d.size(), self.initial_size)

    def test_delayed_target_at_local_slice_and_exports(self):
        d, p = self.open(3)
        base = self.w.datasets[0].pos["shot"]
        pos = (base+1)%5
        d.navigation._seek(pos)
        d.navigation._commit(pos)
        d.correlation_tab.click()
        p.target.setCurrentIndex(1)
        self.wait()
        self.assertEqual((d._drawn, self.w.datasets[0].pos["shot"]), (pos, base))
        np.testing.assert_array_equal(p.result.lags[p.result.best], 8)
        np.testing.assert_allclose(p.result.gain, -5, rtol=1e-6)
        p.select_trace(6)
        self.assertEqual(d.section.line.value(), 6)
        self.assertIn("+8 ms", p.reading.text())
        d.park()
        self.w.open_analysis()
        self.assertEqual(d.section.line.value(), 6)
        write(d, self.folder/"pair.csv", "csv")
        with (self.folder/"pair.csv").open(encoding="utf-8-sig") as csvfile:
            rows = list(csv.reader(csvfile))
        self.assertEqual(len(rows), 34)
        self.assertEqual(rows[7][:2], ["6", "8"])
        self.assertEqual(list(map(float, rows[7][-2:])), [8., 8.])
        write(d, self.folder/"pair.npy", "npy")
        meta = json.loads((self.folder/"pair.json").read_text(encoding="utf8"))
        self.assertEqual(meta["target"], d.names[2])
        self.assertEqual(meta["subsample_lag_samples"][6], 8.)
        self.assertEqual(meta["position"], pos)
        np.testing.assert_allclose(np.load(self.folder/"pair.npy")[28], -1, atol=1e-6)
        p.target.setCurrentIndex(0)
        self.assertFalse(d.action.isEnabled())
        self.wait()
        np.testing.assert_array_equal(p.result.lags[p.result.best], 4)
        d.pages.button(1).click()
        self.assertFalse(d.section.line.isVisible())

    def test_unknown_time_single_source_and_time_slice_fallback(self):
        d, p = self.open(1, "time", False)
        self.wait()
        self.assertEqual(d.mode, "shot")
        self.assertEqual(p.t_unit, "采样点")
        self.assertEqual(p.p_unit, "点/道")
        d.correlation_tab.click()
        self.wait(lambda: not d.timer.isActive())
        self.assertFalse(d.action.isEnabled())
        self.assertIn("再加载", p.message.text())
        self.assertEqual(d.size(), self.initial_size)

    def test_receiver_grid_and_incompatible_sampling(self):
        d, p = self.open(mode="recv")
        self.wait()
        self.assertEqual(p.axis, "炮")
        self.assertEqual(p.factor, 40)
        self.w.datasets[1].vol.dt *= 2
        d.correlation_tab.click()
        self.wait(lambda: not d.timer.isActive())
        self.assertIn("dt", p.message.text())
        self.assertFalse(d.ensure_result())
        self.assertTrue(p.pair_view.other.isVisible())
        self.assertTrue(p.pair_view.use_reference.isVisible())
        p.pair_view.use_reference.click()
        self.wait()
        self.assertFalse(p.pair_view.use_reference.isVisible())
        self.assertTrue(d.result_current())
        self.w.undo_scales.click()
        self.wait(lambda: not d.timer.isActive())
        self.assertTrue(p.pair_view.use_reference.isVisible())
        self.assertFalse(d.result_current())

    def test_temporary_short_window_preserves_requested_lag(self):
        d, p = self.open()
        d.correlation_tab.click()
        p.lag.setValue(26)
        d.select_region((1, 14, 26, 70))
        self.wait()
        self.assertEqual(p.lag.value(), 15)
        d.clear_selection()
        self.wait()
        self.assertEqual(p.lag.value(), 26)
        p.lag.setValue(4)
        self.wait()
        self.assertIn("达到时移上限", p.reading.text())

    def test_single_trace_only_requires_a_pair_for_delays(self):
        d, p = self.open(width=1)
        self.wait(lambda: not d.timer.isActive() and not p.pending)
        self.assertFalse(d.ensure_result())
        self.assertIn("两道", p.message.text())
        d.correlation_tab.click()
        self.wait()
        self.assertEqual(p.result.lags[p.result.best[0]], 4)
        self.assertFalse(d.section.line.isVisible())

    def test_superseded_work_park_and_reopen(self):
        d, p = self.open()
        d.refresh()
        self.assertTrue(p.pending)
        d.park()
        self.assertFalse(p.pending)
        self.w.open_analysis()
        self.wait()
        d.refresh()
        d.correlation_tab.click()
        d.refresh()
        d.pages.button(0).click()
        self.wait(lambda: not d.timer.isActive() and d.spectrum.isVisible() and d.action.isEnabled())
        self.assertIsNone(p.result)
        self.assertIsNone(p.overlay)
        self.assertEqual(d.size(), self.initial_size)

    def export_matrix(self, name="field"):
        out = self.folder / (name+".npy")
        write(self.d, out, "npy")
        return np.load(out), json.loads(out.with_suffix(".json").read_text(encoding="utf8"))

    def test_curves_gate_apex_export_and_invalid_speed(self):
        d, p = self.open()
        d.select_region((2, 28, 15, 90))
        p.curve.button(1).click()
        self.wait()
        self.assertEqual(p.apex.value(), 15)
        p.apex.setValue(10.5)
        p.moveout.setValue(40)
        self.wait()
        self.assertTrue(p.center.isEnabled())
        p.select_slant(12, 120)
        xs, ys = p.overlay.getData()
        np.testing.assert_allclose(ys, 27+20*((xs-10.5)/17.5)**2)
        arr, meta = self.export_matrix()
        self.assertEqual(meta["kind"], "parabolic_radon")
        self.assertEqual((meta["x"][120], meta["y"][12], meta["apex_index"]), (20, 27, 10.5))
        self.assertEqual(arr.shape, (76, 161))
        p.curve.button(2).click()
        p.vmax.setValue(3000)
        self.wait()
        self.assertEqual(d.size(), self.initial_size)
        self.assertEqual(p.apex.value(), 10.5)
        p.select_slant(24, 40)
        xs, ys = p.overlay.getData()
        np.testing.assert_allclose(ys, np.hypot(39, 5*(xs-10.5)))
        arr, meta = self.export_matrix()
        self.assertEqual(meta["kind"], "hyperbolic_radon")
        self.assertEqual(meta["x"][40], 2000.)
        self.assertEqual(arr.shape, (76, 81))
        p.center.click()
        d.select_region((3, 28, 0, 110))
        self.wait()
        self.assertEqual(p.apex.value(), 15.5)
        p.vmin.setValue(4000)
        self.assertFalse(d.ensure_result())
        self.wait(lambda: not p.pending)
        self.assertIn("速度上限", p.message.text())

    def test_radon_live_window_draft_move_and_resize(self):
        d, p = self.open()
        self.wait()
        self.assertIn("主峰", p.reading.text())
        p.trajectory.click()
        self.assertFalse(p.overlay.isVisible())
        p.select_slant(24, 19)
        self.assertIn("手动拾取", p.reading.text())
        p.trajectory.click()
        self.assertTrue(p.overlay.isVisible())
        for i, action in enumerate(("new", (0, 0), (1, 1))):
            p.curve.button(i).click()
            self.wait()
            d.section.drag = action, (2, 6), d.selection
            gate = (2+i, 25+i, 6+i, 86+i)
            (d.section.drafting if i == 0 else d.section.adjusted).emit(gate)
            self.wait(lambda: p.previewing and p.result is not None)
            self.assertFalse(d.ensure_result())
            self.assertFalse(p.refinement.isActive())
            self.assertEqual(p.result.stack.shape, (81, 41))
            self.assertIn("全道预览", p.reading.text())
            preview = p.result.stack.copy()
            if i == 0:
                d.section.selected.emit(gate)
            d.section.drag = None
            d.section.dragFinished.emit()
            self.wait()
            self.assertFalse(p.previewing)
            self.assertEqual(d.selection, gate)
            np.testing.assert_array_equal(preview, p.result.stack[:, ::2 if i == 2 else 4])

    def test_correlation_ridge_auto_zoom_and_manual_modes(self):
        d, p = self.open(width=70)
        d.correlation_tab.click()
        self.wait()
        v = p.pair_view
        original = p.result
        v.mode.setCurrentIndex(2)
        self.assertEqual(len(v.path.getData()[0]), 70)
        v.mode.setCurrentIndex(3)
        self.assertIsNone(v.path.getData()[0])
        self.assertIsNone(p.ridge.getData()[0])
        self.assertTrue(d.section.trace_gate.isVisible())
        self.assertIsNotNone(p.marker.getData()[0])
        v.mode.setCurrentIndex(1)
        self.assertEqual(len(p.ridge.getData()[0]), 70)
        v.mode.setCurrentIndex(0)
        p.plot.setRange(xRange=(5, 9), padding=0)
        self.assertIsNone(v.path.getData()[0])
        p.plot.reset()
        self.assertIsNotNone(v.path.getData()[0])
        self.assertIs(p.result, original)
        d.transform_tab.click()
        self.assertIsNone(v.path.getData()[0])
        self.assertFalse(d.section.trace_gate.isVisible())

    def test_attribute_draft_move_and_resize_use_cached_full_traces(self):
        from seisview.wavefield import instantaneous
        d, p = self.open()
        d.attributes_tab.click()
        for index, action in enumerate(("new", (0, 0), (1, 1))):
            p.attribute.button(index).click()
            self.wait()
            levels = p.result.levels
            block = p._attribute_cache[1]
            d.section.drag = action, (3, 9), d.selection
            gate = (3+index, 21+index, 9+index, 80+index*3)
            (d.section.drafting if index == 0 else d.section.adjusted).emit(gate)
            self.wait(lambda: p.previewing and p.result is not None)
            self.assertFalse(d.ensure_result() or d.action.isEnabled() or p.peak.isEnabled())
            self.assertEqual(d.selection, gate)
            self.assertEqual(p.result.levels, levels)
            self.assertIs(p._attribute_cache[1], block)
            a, b, c, e = gate
            exact = instantaneous(d.face[:, a:b+1], (c, e+1), p.attribute_kind,
                                  d.vol.dt, p.floor.value()/100)
            np.testing.assert_allclose(p.image.image, exact.values, equal_nan=True)
            if index == 0:
                d.section.selected.emit(gate)
            d.section.drag = None
            d.section.dragFinished.emit()
            self.wait()
            self.assertFalse(p.previewing)
            self.assertIs(p._attribute_cache[1], block)
            np.testing.assert_allclose(p.result.levels, exact.levels)
            np.testing.assert_allclose(p.result.values, exact.values, equal_nan=True)
        d.source.setCurrentIndex(1)
        self.wait()
        self.assertIsNot(p._attribute_cache[1], block)
        block = p._attribute_cache[1]
        p.floor.setValue(3)
        self.wait()
        self.assertIsNot(p._attribute_cache[1], block)

    def test_attribute_delayed_preview_cannot_replace_release(self):
        d, p = self.open()
        d.attributes_tab.click()
        self.wait()
        original = wavefield_panel.attribute_region
        started, resume = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            if kwargs.get("levels") is not None:
                started.set()
                resume.wait(4)
            return original(*args, **kwargs)

        with patch.object(wavefield_panel, "attribute_region", side_effect=slow):
            try:
                d.section.drag = (0, 0), (5, 30), d.selection
                d.adjust_region((1, 17, 6, 93))
                self.wait(started.is_set)
                d.adjust_region((3, 26, 12, 100))
                d.section.drag = None
                d.section.dragFinished.emit()
                self.wait()
            finally:
                resume.set()
            self.wait(lambda: d.roi_worker._context is None)
        self.assertFalse(p.previewing)
        self.assertEqual(p.result.values.shape, (89, 24))
        self.assertTrue(d.ensure_result())

    def test_attributes_pick_and_exports(self):
        d, p = self.open()
        d.select_region((4, 28, 16, 81))
        d.attributes_tab.click()
        self.assertEqual(d.selection, (0, 32, 0, 111))
        d.select_region((4, 28, 16, 81))
        self.wait()
        self.assertIsNone(p.attribute_pick)
        self.assertIsNone(p.marker.getData()[0])
        self.assertFalse(p.peak.isEnabled())
        p.select_attribute(36, 12)
        np.testing.assert_array_equal(p.overlay.getData(), [[16], [52]])
        for i, kind in enumerate(("envelope", "phase", "frequency")):
            p.attribute.button(i).click()
            self.wait()
            np.testing.assert_array_equal(p.overlay.getData(), [[16], [52]])
            self.assertIn("52 ms", p.reading.text())
            arr, meta = self.export_matrix()
            self.assertEqual(meta["kind"], "instantaneous_"+kind)
            self.assertEqual(meta["axes"], ["time", "receiver"])
            self.assertEqual((meta["x"][0], meta["y"][-1]), (4, 81))
            self.assertEqual(arr.shape, (66, 25))
            np.testing.assert_allclose(arr, p.result.values, equal_nan=True)
            self.assertEqual(d.size(), self.initial_size)
        self.assertEqual(meta["value_unit"], "Hz")
        write(d, self.folder/"freq.png", "png")
        self.assertTrue((self.folder/"freq.png").stat().st_size > 1000)
        p.peak.click()
        self.assertIsNone(p.attribute_pick)
        self.assertIsNone(p.overlay.getData()[0])
        d.transform_tab.click()
        self.wait()
        self.assertTrue(p.overlay.isVisible())

    def test_hd_png_markers_and_full_attribute_gate(self):
        from seisview.analysis_png import snapshot
        d, p = self.open()
        d.select_region((4, 28, 18, 97))
        self.wait()
        sheet, _ = snapshot(d, "marked")
        section, radon = sheet.panels
        self.assertTrue(any(s.symbol == "ring" for s in radon.strokes))
        self.assertGreaterEqual(len(section.strokes), 2)
        sheet, _ = snapshot(d, "png")
        self.assertFalse(any(item.strokes for item in sheet.panels))
        d.attributes_tab.click()
        d.select_region((4, 28, 18, 97))
        self.wait()
        current = p.result
        sheet, complete = snapshot(d, "attributes")
        complete(lambda: None)
        self.assertIs(p.result, current)
        self.assertEqual(sheet.layout, "grid")
        raw, envelope, phase, frequency = sheet.panels
        np.testing.assert_array_equal(raw.values(), d.face[18:98, 4:29])
        self.assertIs(envelope.values, current.values)
        self.assertEqual(phase.levels, (-180., 180.))
        self.assertEqual(frequency.unit, "频率 (Hz)")
        for other in sheet.panels[1:]:
            self.assertEqual(other.bounds, raw.bounds)
            self.assertEqual(other.values.shape, (80, 25))

    def test_marked_attribute_png_uses_numeric_pick_without_ui_hints(self):
        from seisview.analysis_png import snapshot
        d, p = self.open()
        d.attributes_tab.click()
        self.wait()
        p.locate_peak()
        sheet, _ = snapshot(d, "marked")
        self.assertFalse(sheet.note)
        p.select_attribute(36, 12)
        p.reading.setText("悬停查看属性值，点击右图固定拾取点。")
        sheet, _ = snapshot(d, "marked")
        self.assertIn("道号 12", sheet.note)
        self.assertNotIn("点击", sheet.note)

    def test_hd_png_correlation_waveform_and_concealed_ridge(self):
        from seisview.analysis_png import snapshot
        d, p = self.open()
        d.correlation_tab.click()
        self.wait()
        pair = p.pair_view
        pair.expand.setChecked(True)
        pair.align.setChecked(True)
        pair.mode.setCurrentIndex(3)
        sheet, _ = snapshot(d, "png")
        self.assertEqual(sheet.layout, "pair_trace")
        self.assertIn("已对齐", sheet.note)
        self.assertFalse(sheet.panels[-1].title)
        from seisview.analysis_canvas import paint_layers
        image, labels = paint_layers(sheet)
        text = {entry[2]: entry[1] for entry in labels}
        self.assertFalse(any("单道波形" in label for label in text))
        for line in sheet.panels[-1].strokes:
            self.assertLess(text[line.label].bottom(), 126)
        self.assertGreater(text[sheet.note].top(), image.height()-150)
        np.testing.assert_equal(sheet.panels[-1].strokes[1].y, pair.traces[1].getData()[1])
        sheet, _ = snapshot(d, "result")
        self.assertEqual(len(sheet.panels), 1)
        self.assertFalse(sheet.panels[0].strokes)

    def test_unknown_scale_and_single_trace_attribute(self):
        d, p = self.open(count=1, known=False, width=1)
        d.attributes_tab.click()
        p.attribute.button(2).click()
        self.wait()
        p.select_attribute(52, 0)
        self.assertEqual(p.overlay.getData()[0][0], 52)
        from seisview.analysis_png import snapshot
        sheet, _ = snapshot(d, "marked")
        self.assertEqual(sheet.panels[1].ylabel, "频率 (周/点)")
        self.assertEqual(sheet.panels[1].xlabel, "采样点")
        self.assertNotIn("ms", sheet.footer)
        write(d, self.folder / "单道属性.png", "attributes")
        _, meta = self.export_matrix()
        self.assertEqual(meta["value_unit"], "cycles/sample")
        self.assertEqual(meta["y_unit"], "sample")

    def test_curved_radon_without_physical_scale(self):
        d, p = self.open(count=1, known=False)
        p.curve.button(2).click()
        self.wait()
        self.assertIn("仅看形态", d.info.text())
        self.assertIsNone(p.pitch)
        self.assertIsNone(p.dt_ms)
        _, meta = self.export_matrix()
        self.assertTrue(meta["reference_only"])
        self.assertEqual(meta["assumed_spacing_m"], 10)
        self.assertEqual(meta["y_unit"], "sample")
        from seisview.analysis_png import snapshot
        sheet, _ = snapshot(d, "result")
        self.assertIn("参考速度", sheet.panels[-1].xlabel)
        p.curve.button(1).click()
        self.wait()
        _, meta = self.export_matrix()
        self.assertEqual(meta["x_unit"], "sample")

    def test_five_categories_and_selected_pair_across_comparisons(self):
        d, p = self.open(3)
        self.assertEqual([b.text() for b in d.pages.buttons()],
                         ["信号分析", "变换域分析", "属性与测量", "对比分析", "质量分析"])
        self.assertTrue(all(btn.isVisible() for btn in p.curve.buttons()))
        d.attributes_tab.click()
        self.assertEqual([b.text() for b in p.attribute.buttons() if b.isVisible()],
                         ["瞬时振幅", "瞬时相位", "瞬时频率"])
        d.compare_tab.click()
        panel = d.difference
        self.assertTrue(panel.isVisible() and d.correlation_tab.isVisible())
        panel.minuend.setCurrentIndex(2)
        panel.reference.setCurrentIndex(1)
        self.assertEqual(panel.indices, (1, 2))
        d.correlation_tab.click()
        self.wait()
        self.assertEqual((d.source.currentIndex(), p.target.currentData()), (1, 2))
        self.assertTrue(p.pair_controls.isVisible() and not panel.controls.isVisible())
        np.testing.assert_array_equal(p.result.lags[p.result.best], 4)
        p.swap.click()
        self.wait()
        np.testing.assert_array_equal(p.result.lags[p.result.best], -4)
        d.diff_tab.click()
        self.assertEqual(panel.indices, (2, 1))
        np.testing.assert_allclose(panel.delta, panel.arrays[1]-panel.arrays[0])
        self.assertFalse(p.pair_controls.isVisible())
        self.assertEqual(d.size(), self.initial_size)

    def _all_maps(self):
        d, p = self.d, self.p
        for button in p.curve.buttons():
            button.click()
            self.wait()
            yield p.name
        d.attributes_tab.click()
        for button in p.attribute.buttons():
            button.click()
            self.wait()
            yield p.name
        d.compare_tab.click()
        d.correlation_tab.click()
        self.wait()
        yield p.name

    def test_bounded_pan_zoom_and_reset_on_all_maps(self):
        d, p = self.open()
        for name in self._all_maps():
            with self.subTest(view=name):
                vb = p.plot.vb
                full = p.plot.full
                vb.scaleBy((.35, .45))
                vb.translateBy(x=100000, y=-200000)
                for (lo, hi), (a, b) in zip(vb.viewRange(), full):
                    self.assertTrue(a-1e-8 <= lo < hi <= b+1e-8)
                vb.scaleBy((200, 200))
                np.testing.assert_allclose(vb.viewRange(), full)
                vb.scaleBy((1e-6, 1e-6))
                for bounds, axis in zip(vb.viewRange(), (p.x, p.y)):
                    self.assertGreaterEqual(bounds[1]-bounds[0]+1e-8, axis[1]-axis[0])
                p.plot.reset()
                np.testing.assert_allclose(vb.viewRange(), full)
                self.assertEqual(d.size(), self.initial_size)

    def test_seven_live_maps_keep_zoom_until_full_release(self):
        d, p = self.open()
        original = self.w.datasets[0].pos["shot"]
        for name in self._all_maps():
            with self.subTest(view=name):
                p.plot.reset()
                p.plot.vb.scaleBy((.6, .6))
                zoom = p.plot.viewRange()
                full = p.plot.full
                pos = (d._drawn+1)%5
                d.navigation._seek(pos)
                self.assertFalse(d.action.isEnabled())
                self.assertTrue(p.plot.isVisible() and p.image.image is not None)
                self.wait(lambda: p.previewing and d._drawn == pos and p.result is not None)
                self.assertIn("预览", p.reading.text())
                np.testing.assert_array_equal(d.face, self.w.datasets[0].vol.data[pos].T)
                if p.radon is not None:
                    self.assertEqual(p.result.stack.shape[1], 41)
                self.assertFalse(d.action.isEnabled() or p.peak.isEnabled())
                for extension in ("npy", "png"):
                    dest = self.folder / ("uncommitted."+extension)
                    with self.assertRaises(ValueError):
                        write(d, dest, extension)
                    self.assertFalse(dest.exists())
                np.testing.assert_allclose(p.plot.viewRange(), zoom)
                d.navigation._commit(pos)
                self.assertIsNotNone(p.image.image)
                self.wait()
                self.assertFalse(p.previewing)
                if p.radon is not None:
                    self.assertEqual(p.result.stack.shape[1], 81 if p.radon == 2 else 161)
                self.assertEqual(p.plot.full, full)
                np.testing.assert_allclose(p.plot.viewRange(), zoom)
                _, meta = self.export_matrix()
                self.assertEqual(meta["position"], pos)
                self.assertEqual(self.w.datasets[0].pos["shot"], original)

    def test_hover_changes_readout_but_not_pinned_values_or_export(self):
        d, p = self.open()
        for name in self._all_maps():
            with self.subTest(view=name):
                text = p.reading.text()
                height = p.plot.height()
                p._hover(QtCore.QPointF(float(p.x[3]), float(p.y[6])))
                self.assertTrue(p.hover.isVisible() and p.hover.text())
                self.assertTrue(all(line.isVisible() for line in p.plot.cursors))
                self.assertEqual([line.value() for line in p.plot.cursors], [p.x[3], p.y[6]])
                self.assertEqual(p.plot.height(), height)
                self.assertEqual(p.reading.text(), text)
                p.plot.clear_cursor()
                self.assertTrue(p.reading.isVisible())
                self.assertFalse(any(line.isVisible() for line in p.plot.cursors))

    def test_pause_refines_without_restarting_on_release(self):
        d, p = self.open()
        self.wait()
        pos = (d.index.value()+1) % 5
        with patch.object(wavefield_panel, "linear_radon", wraps=wavefield_panel.linear_radon) as fn:
            d.navigation._seek(pos)
            self.wait(lambda: p.previewing and p.result.stack.shape[1] == 41)
            first = p.result
            self.wait(lambda: p.previewing and p.result.stack.shape[1] == 161)
            self.assertIs(fn.call_args.kwargs["seed"], first)
            self.assertFalse(d.action.isEnabled())
            full = p.result
            d.navigation._commit(pos)
            self.wait()
            self.assertIs(p.result, full)
            self.assertEqual(fn.call_count, 2)
            np.testing.assert_array_equal(first.stack, full.stack[:, ::4])

    def test_target_is_ready_on_entry_and_not_repainted_by_lag_worker(self):
        d, p = self.open(3)
        d.correlation_tab.click()
        view = p.pair_view
        other = view.other
        self.assertTrue(other.isVisible() and d.section.isVisible())
        self.assertFalse(d.action.isEnabled())
        first = other.backdrop.image
        self.assertIsNotNone(first)
        np.testing.assert_array_equal(other.face, self.w.datasets[1].vol.slice_view(d.mode, d._drawn))
        with patch.object(other, "color_section", wraps=other.color_section) as color:
            self.wait()
            self.assertIs(first, other.backdrop.image)
            p.lag.setValue(12)
            d.select_region((6, 20, 11, 98))
            self.wait()
            color.assert_not_called()
            p.target.setCurrentIndex(1)
            self.assertTrue(other.isVisible())
            np.testing.assert_array_equal(other.face, self.w.datasets[2].vol.slice_view(d.mode, d._drawn))
            self.wait()
            self.assertEqual(color.call_count, 1)
        d.transform_tab.click()
        d.correlation_tab.click()
        self.assertTrue(other.isVisible())
        self.assertEqual(view.target_key, view.key())
        self.wait()

    def test_live_correlation_gates_from_either_section_and_release_reuses_result(self):
        d, p = self.open()
        d.correlation_tab.click()
        self.wait()
        v = p.pair_view
        v.expand.click()
        target = v.other.backdrop.image
        left = QtCore.Qt.LeftButton
        mouse = QtTest.QTest

        def point(s, xy):
            return s.mapFromScene(s.vb.mapViewToScene(QtCore.QPointF(*xy)))

        for s, start, end, gate in (
                (v.other, (4, 12), (24, 90), (4, 24, 12, 90)),
                (d.section, (10, 41), (14, 50), (8, 28, 21, 99)),
                (v.other, (28.5, 99.5), (22, 79), (8, 22, 21, 79))):
            if d.selection == d._full_box:
                d.select.click()
            else:
                p.select_trace(14-d.selection[0])
            with patch.object(wavefield_panel, "correlate_traces", wraps=wavefield_panel.correlate_traces) as fn:
                mouse.mousePress(s.viewport(), left, pos=point(s, start))
                pos = point(s, end)
                mouse.mouseMove(s.viewport(), pos)
                self.wait(lambda: p.previewing and p.result is not None)
                self.assertEqual(d.selection, gate)
                self.assertEqual(d.section.bounds, v.other.bounds)
                self.assertFalse(d.action.isEnabled() or d.ensure_result() or v.strongest.isEnabled())
                self.assertIs(v.other.backdrop.image, target)
                a, b, c, e = gate
                self.assertEqual((p.x[0], p.x[-1]), (a, b))
                self.assertEqual(v.guide.value(), v.pick[0])
                self.assertEqual(v.pick[0], p.marker.getData()[0][0])
                self.assertEqual(len(v.traces[1].getData()[0]), e-c+1)
                self.assertIn("B 比 A 晚", p.reading.text())
                result = p.result
                mouse.mouseRelease(s.viewport(), left, pos=pos)
                self.wait()
                self.assertIs(result, p.result)
                self.assertEqual(fn.call_count, 1)
                self.assertTrue(d.result_current() and v.strongest.isEnabled())
                self.assertTrue(v.more.isEnabled())
            exact = wavefield_panel.correlate_traces(
                d.face[c:e+1, a:b+1], v.other.face[c:e+1, a:b+1], p.lag.value())
            np.testing.assert_allclose(p.image.image, exact.coefficient, equal_nan=True)

    def test_late_correlation_gate_cannot_replace_release_or_recolor_target(self):
        d, p = self.open()
        d.correlation_tab.click()
        self.wait()
        v = p.pair_view
        image = v.other.backdrop.image
        original = wavefield_panel.correlate_traces
        started, release = threading.Event(), threading.Event()

        def slow(a, b, *args):
            if a.shape[1] == 17:
                started.set()
                release.wait(4)
            return original(a, b, *args)

        with patch.object(wavefield_panel, "correlate_traces", side_effect=slow):
            try:
                v.other.drag = (0, 0), (5, 20), d.selection
                d.adjust_region((2, 18, 11, 95))
                self.wait(started.is_set)
                d.adjust_region((6, 28, 8, 102))
                v.other.drag = None
                v.other.dragFinished.emit()
                self.wait()
                final = p.result
            finally:
                release.set()
            self.wait(lambda: d.roi_worker._context is None)
        self.assertIs(p.result, final)
        self.assertIs(v.other.backdrop.image, image)
        self.assertEqual((p.x[0], p.x[-1]), (6, 28))
        self.assertTrue(d.result_current())

    def test_correlation_selection_clamps_immediately_and_after_recalculation(self):
        d, p = self.open()
        d.correlation_tab.click()
        self.wait()
        p.select_trace(27)
        view = p.pair_view
        for change, bounds, expected in ((d.select_region, (6, 20, 10, 98), 20),
                                         (d.adjust_region, (22, 29, 10, 98), 22),
                                         (d.adjust_region, (11, 11, 10, 98), 11)):
            change(bounds)
            self.assertIsNone(view.pick)
            for s in (d.section, view.other):
                self.assertEqual(s.line.value(), expected)
                self.assertTrue(s.line.isVisible() and s.trace_gate.isVisible())
            self.wait()
            self.assertEqual(view.pick[0], expected)
            self.assertEqual(p.marker.getData()[0][0], expected)
            self.assertEqual(d.selection, bounds)
        d.clear_selection()
        self.wait()
        self.assertEqual(view.pick[0], 11)

    def test_pick_and_drag_on_both_sections_without_changing_correlation_window(self):
        d, p = self.open()
        d.correlation_tab.click()
        self.wait()
        other = p.pair_view.other
        qt, mouse = QtCore.Qt, QtTest.QTest

        def point(s, x, y):
            return s.mapFromScene(s.vb.mapViewToScene(QtCore.QPointF(x, y)))

        self.assertTrue(d.select.isVisible())
        self.assertFalse(d.select.isChecked())
        mouse.mouseClick(other.viewport(), qt.LeftButton, pos=point(other, 13, 37))
        self.assertEqual(d.section.line.value(), 13)
        self.assertEqual(d.selection, d._full_box)
        mouse.mousePress(other.viewport(), qt.LeftButton, pos=point(other, 7, 10))
        mouse.mouseMove(other.viewport(), point(other, 19, 65))
        mouse.mouseRelease(other.viewport(), qt.LeftButton, pos=point(other, 19, 65))
        self.assertEqual(d.selection, d._full_box)
        self.assertEqual(d.section.line.value(), 13)
        d.select.click()
        self.assertTrue(other.selecting and d.section.selecting)
        mouse.mousePress(other.viewport(), qt.LeftButton, pos=point(other, 5, 21))
        mouse.mouseMove(other.viewport(), point(other, 25, 90))
        mouse.mouseRelease(other.viewport(), qt.LeftButton, pos=point(other, 25, 90))
        self.wait()
        self.assertFalse(d.select.isChecked() or d.section.selecting or other.selecting)
        bounds = (5, 25, 21, 90)
        self.assertEqual(d.selection, bounds)
        result = p.result
        for s, y, target in ((other, 9, 20), (d.section, 102, 10), (other, 47, 16)):
            start = point(s, int(s.line.value()), y)
            end = point(s, target, y)
            # Offscreen Qt can route global hover to the main window behind the dialog.
            self.app.sendEvent(s.viewport(), QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove, start, s.viewport().mapToGlobal(start),
                qt.NoButton, qt.NoButton, qt.NoModifier))
            self.assertEqual(s.viewport().cursor().shape(), qt.SizeHorCursor)
            mouse.mousePress(s.viewport(), qt.LeftButton, pos=start)
            mouse.mouseMove(s.viewport(), end)
            self.assertEqual(other.line.value(), target)
            self.assertEqual(d.section.line.value(), target)
            self.assertEqual(p.pair_view.guide.value(), target)
            self.assertEqual(p.marker.getData()[0][0], target)
            mouse.mouseRelease(s.viewport(), qt.LeftButton, pos=end)
            self.assertEqual(d.selection, bounds)
            self.assertIs(p.result, result)
        mouse.mouseClick(d.section.viewport(), qt.LeftButton, pos=point(d.section, 2, 42))
        self.assertEqual(p.pair_view.pick[0], 5)
        self.assertEqual(other.line.value(), 5)
        self.assertTrue(other.trace_gate.isVisible())
        self.assertEqual(other.pointer_action(point(other, 4.5, 20.5)), (-1, -1))
        self.assertIn("B 比 A 晚", p.reading.text())
        mouse.mousePress(other.viewport(), qt.LeftButton, pos=point(other, 5, 9))
        mouse.mouseMove(other.viewport(), point(other, 31, 9))
        self.assertEqual(d.section.line.value(), 25)
        mouse.mouseRelease(other.viewport(), qt.LeftButton, pos=point(other, 31, 9))
        self.assertEqual(p.pair_view.pick[0], 25)
        self.assertEqual(p.marker.getData()[0][0], 25)
        self.assertIs(p.result, result)
        mouse.mouseClick(other.viewport(), qt.LeftButton, pos=point(other, 8, 42))
        guide = p.pair_view.guide
        self.assertTrue(guide.isVisible())
        mouse.mousePress(p.plot.viewport(), qt.LeftButton, pos=point(p.plot, 8, -10))
        mouse.mouseMove(p.plot.viewport(), point(p.plot, 15, -10))
        mouse.mouseRelease(p.plot.viewport(), qt.LeftButton, pos=point(p.plot, 15, -10))
        self.assertEqual(d.section.line.value(), 15)
        self.assertEqual(other.line.value(), 15)
        self.assertIs(p.result, result)
        self.assertTrue(d.section.trace_gate.isVisible())
        self.assertEqual(d.selection, bounds)
        self.assertIn("B 比 A 晚", p.reading.text())
        d.transform_tab.click()
        self.assertFalse(guide.isVisible())

    def test_linked_comparison_click_zoom_alignment_threshold_and_detach(self):
        d, p = self.open()
        d.correlation_tab.click()
        self.wait()
        view = p.pair_view
        self.assertTrue(view.other.isVisible() and d.section.isVisible())
        d.select_region((3, 25, 7, 96))
        self.wait()
        self.assertEqual(d.section.bounds, view.other.bounds)
        view.other.vb.scaleBy((.8, .8))
        np.testing.assert_allclose(d.section.viewRange(), view.other.viewRange())
        for section, x in ((d.section, 9), (view.other, 13)):
            pos = section.mapFromScene(section.vb.mapViewToScene(QtCore.QPointF(x, 51)))
            QtTest.QTest.mouseClick(section.viewport(), QtCore.Qt.LeftButton, pos=pos)
            self.assertEqual(section.line.value(), x)
            self.assertEqual(d.section.line.value(), view.other.line.value())
        self.assertIn("B 比 A 晚", p.reading.text())
        view.expand.click()
        view.align.click()
        actual = [c.getData()[1] for c in view.traces]
        np.testing.assert_allclose(actual[1][:-4], -2*actual[0][:-4], atol=1.e-6)
        result = p.result
        view.threshold.setValue(.95)
        self.assertIs(p.result, result)
        self.assertEqual(d.size(), self.initial_size)
        write(d, self.folder/"three.png", "png")
        self.assertFalse(QtGui.QImage(str(self.folder/"three.png")).isNull())
        d.transform_tab.click()
        self.wait()
        self.assertFalse(view.attached)
        self.assertTrue(d.section.isVisible() and p.plot.isVisible() and d.range_bar.isVisible())
        self.assertFalse(d.section.line.isVisible())

    def test_late_radon_preview_cannot_overwrite_final_slice(self):
        d, p = self.open()
        self.wait()
        start, resume = threading.Event(), threading.Event()
        original = wavefield_panel.linear_radon

        def delayed(*args, **kwargs):
            if kwargs.get("preview"):
                start.set()
                resume.wait(4)
            return original(*args, **kwargs)

        with patch.object(wavefield_panel, "linear_radon", side_effect=delayed):
            try:
                d.navigation._seek(0)
                self.wait(start.is_set)
                d.navigation._seek(1)
                d.navigation._commit(4)
            finally:
                resume.set()
            self.wait()
            self.wait(lambda: d.live._context is None)
        self.assertEqual(d._drawn, 4)
        self.assertFalse(p.previewing)
        expected = original(self.w.datasets[0].vol.data[4].T, 4.)
        np.testing.assert_allclose(p.result.stack, expected.stack)

    def test_dynamic_range_is_display_only_and_resets_for_other_maps(self):
        d, p = self.open()
        self.wait()
        p.plot.vb.scaleBy((.7, .7))
        zoom = p.plot.viewRange()
        result = p.result
        p.depth.setCurrentIndex(p.depth.findData(80))
        self.assertIs(result, p.result)
        self.assertEqual(tuple(p.bar.levels()), (-80, 0))
        np.testing.assert_allclose(p.plot.viewRange(), zoom)
        saved, _ = self.export_matrix()
        np.testing.assert_array_equal(saved, result.stack)
        d.correlation_tab.click()
        self.wait()
        self.assertFalse(p.depth.isVisible())
        self.assertEqual(tuple(p.bar.levels()), (-1, 1))
        self.assertGreater(len(p.ridge.getData()[0]), 0)
        d.attributes_tab.click()
        self.wait()
        self.assertIsNone(p.ridge.getData()[0])

    def test_send_pair_moves_only_the_two_selected_sources(self):
        d, p = self.open(3)
        self.w.chk_sync.setChecked(False)
        d.compare_tab.click()
        d.correlation_tab.click()
        p.target.setCurrentIndex(1)
        d.navigation._commit(4)
        self.wait()
        d.navigation.send_action.trigger()
        self.assertEqual([ds.pos["shot"] for ds in self.w.datasets], [4, 2, 4])
