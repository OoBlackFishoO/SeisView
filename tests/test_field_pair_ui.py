"""Linked raw sections, two wavefield maps and a signed difference."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import analysis_export, analysis_png, calibration, style, wavefield_panel


class FieldPairUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        w = self.w = make_window()
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._view3d_failed = True
        motion = patch.object(style, "reduce_motion", True)
        motion.start()
        self.addCleanup(motion.stop)
        for i, factor in enumerate((1., 2., -1.)):
            name = f"file-{i}"
            vol = synthetic_volume((9, 24, 192), seed=4, scale=factor, name=name, with_bad=False)
            w._append_dataset(vol, "", name)
        w._on_mode("shot")
        w.active = 0
        w.open_analysis(tool="radon_pair")
        self.d = w._analysis
        self.p = self.d.wavefield
        self.ready()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def ready(self):
        wait_until(self.d.result_current, message=lambda: (self.p.message.text(), self.d.message.text()))
        self.assertTrue(self.d.pair.field_active)
        self.assertFalse(self.d.pair.active)
        self.assertFalse(self.d.cycle.isVisible())
        self.assertTrue(self.d.pair.target.isVisible())
        self.assertIs(self.p.comparison.delta, self.p.result)

    def test_all_fields_export_signed_results_on_correct_axes_even_when_viewing_a(self):
        from seisview import render
        d, p = self.d, self.p
        d.resize(900, 615)
        self.app.processEvents()
        size = d.size()
        for name, axis in (("linear", "p"), ("parabolic", "edge_moveout"), ("hyperbolic", "velocity"),
                           ("envelope", "receiver"), ("phase", "receiver"), ("frequency", "receiver")):
            with self.subTest(tool=name):
                d.navigate_to(name)
                d.select_region((2, 19, 18, 144))
                self.ready()
                self.assertEqual(size, d.size())
                pair = p.comparison
                p.views.button(0).click()
                self.assertTrue(d.result_current())
                np.testing.assert_array_equal(p.image.image, pair.values(0))
                self.assertEqual(d.pair.indices, (0, 1))
                self.assertTrue(p.views.button(2).isVisible())
                expected = pair.values(0)
                if name in ("frequency", "phase"):
                    expected = np.where(np.isfinite(expected), 0., np.nan)
                np.testing.assert_allclose(pair.values(2), expected, atol=1e-11)
                path = self.folder / f"{name}.npy"
                analysis_export.write(d, path, "npy")
                meta = json.loads(path.with_suffix(".json").read_text(encoding="utf8"))
                self.assertEqual(meta["reference"], d.names[0])
                self.assertEqual(meta["target"], d.names[1])
                self.assertEqual(meta["axes"][1], axis)
                self.assertEqual(meta["selection_xy_inclusive"], [2, 19, 18, 144])
                self.assertEqual(meta["comparison"], "wrapped B - A" if name == "phase" else "B - A")
                np.testing.assert_array_equal(np.load(path), pair.values(2))
                np.testing.assert_allclose(meta["x"], p.x)
                np.testing.assert_allclose(meta["y"], p.y)
                triple, _ = analysis_png.snapshot(d, "png")
                self.assertEqual(triple.layout, "triple")
                self.assertEqual([f.title for f in triple.panels], ["A", "B", "B − A"])
                self.assertEqual(triple.panels[0].levels, triple.panels[1].levels)
                if p.attributes:
                    self.assertEqual(p.plot.vb.state["background"], render.GATED_COLOR)
                    self.assertTrue(all(f.missing_color == render.GATED_COLOR for f in triple.panels))
                else:
                    self.assertIsNone(p.plot.vb.state["background"])
                np.testing.assert_array_equal(triple.panels[2].values, pair.values(2))
                if name == "phase":
                    p.views.button(2).click()
                    self.assertEqual([f.palette for f in triple.panels], ["phase", "phase", "phase_delta"])
                    self.assertEqual(p._palette, triple.panels[2].palette)
                    np.testing.assert_array_equal(p.image.lut[0], p.image.lut[-1])
                    p.views.button(0).click()
                single, _ = analysis_png.snapshot(d, "result")
                self.assertEqual(len(single.panels), 1)
                np.testing.assert_array_equal(single.panels[0].values, pair.values(2))
        d._export_menu()
        self.assertIn("A、B 与差值", d.menu.actions()[0].text())
        image = self.folder/"field.png"
        analysis_export.write(d, image, "png")
        self.assertFalse(QtGui.QImage(str(image)).isNull())

    def test_recolor_and_switch_views_keep_manual_pick_zoom_and_cached_data(self):
        d, p = self.d, self.p
        p.plot.vb.setRange(xRange=(-85., 95.), yRange=(28., 87.), padding=0.)
        zoom = p.plot.vb.viewRange()
        p.select_slant(45, 82)
        pick = p.marker.getData()
        pair = p.comparison
        with patch.object(wavefield_panel, "linear_radon", side_effect=AssertionError("unnecessary scan")):
            for i in (0, 1, 2):
                p.views.button(i).click()
                p.clip.setCurrentIndex(i+1)
                self.app.processEvents()
                self.assertTrue(d.result_current())
                self.assertIs(p.comparison, pair)
                np.testing.assert_allclose(p.bar.levels(), p.comparison_scale(i)[0])
                np.testing.assert_array_equal(p.image.image, pair.values(i))
                np.testing.assert_allclose(p.marker.getData(), pick)
                np.testing.assert_allclose(p.plot.vb.viewRange(), zoom)
                self.assertIn("Δ ", p.reading.text())
        d.navigate_to("phase")
        self.ready()
        p.select_attribute(20, 4)
        self.assertIn("A ", p.reading.text())
        self.assertIn("Δ ", p.reading.text())
        self.assertIn("°", p.reading.text())

    def test_manual_pick_is_hollow_and_visible_on_white_and_purple_phase_maps(self):
        d, p = self.d, self.p
        d.resize(1100, 635)
        d.navigate_to("phase")
        self.ready()
        for target, direction in ((1, -1), (2, 1)):
            with self.subTest(target=target):
                d.pair.target.setCurrentIndex(d.pair.target.findData(target))
                self.ready()
                p.views.button(2).click()
                p.locate_peak()
                self.app.processEvents()
                row, col = len(p.y)//2, len(p.x)//2
                before = p.plot.grab().toImage()
                p.select_attribute(row, col)
                after = p.plot.grab().toImage()
                point = p.plot.vb.mapViewToScene(QtCore.QPointF(p.x[col], p.y[row]))
                scale = after.devicePixelRatio()
                center = p.plot.mapFromScene(point) * scale
                self.assertEqual(before.pixelColor(center), after.pixelColor(center))
                # The outline must darken the zero map and brighten a half-turn.
                span = range(-round(9*scale), round(9*scale)+1)
                pixels = (center + QtCore.QPoint(x, y) for x in span for y in span)
                change = (after.pixelColor(q).lightness() - before.pixelColor(q).lightness()
                          for q in pixels)
                self.assertGreater(sum(delta*direction > 90 for delta in change), 15)

    def test_swap_other_target_and_reorder_preserve_identity_and_selection(self):
        w, d, p = self.w, self.d, self.p
        d.select_region((2, 19, 18, 144))
        self.ready()
        values = p.result.stack
        d.pair.swap.click()
        self.ready()
        self.assertEqual(d.pair.indices, (1, 0))
        np.testing.assert_allclose(p.result.stack, -values)
        w._swap_panel_order(w.panels[0], w.panels[2])
        self.ready()
        self.assertEqual(d.pair.indices, (1, 2))
        np.testing.assert_allclose(p.result.stack, -values)
        self.assertEqual(d.selection, (2, 19, 18, 144))
        d.pair.target.setCurrentIndex(d.pair.target.findData(0))
        self.assertFalse(d.result_current())
        self.ready()
        np.testing.assert_allclose(p.result.stack, -3*values, atol=1.e-12)
        d.navigate_to("spectral")
        wait_until(d.result_current)
        self.assertEqual(d.pair.indices, (1, 0))
        d.navigate_to("attribute_pair")
        self.ready()
        self.assertEqual(d.pair.indices, (1, 0))
        d.pair.field_toggle.click()
        wait_until(d.result_current)
        self.assertIsNone(p.comparison)
        self.assertFalse(d.pair.swap.isVisible())
        self.assertTrue(d.cycle.isVisible())

    def test_preview_refines_both_sides_and_cannot_export(self):
        d, p = self.d, self.p
        for index in (6, 2, 4):
            d.navigation._seek(index)
            d._preview_slice()
        wait_until(lambda: d._drawn == 4 and p.previewing and p.comparison is not None)
        preview = p.comparison
        self.assertFalse(d.result_current())
        with self.assertRaises(ValueError):
            analysis_export.matrix(d)
        d.navigation._commit(4)
        self.ready()
        for index in range(3):
            stride = 160//(preview.values(index).shape[1]-1)
            np.testing.assert_array_equal(preview.values(index), p.comparison.values(index)[:, ::stride])
        self.assertEqual(p.result.stack.shape[1], 161)
        np.testing.assert_array_equal(d.face, d.vol.slice_view("shot", 4))

    def test_sampling_mismatch_disables_export_and_recovers_without_stale_results(self):
        d, p = self.d, self.p
        self.w.datasets[1].vol.dt *= 2
        d.sync_display()
        wait_until(lambda: p.message.isVisible() and "dt" in p.message.text())
        self.assertIsNone(p.comparison)
        self.assertFalse(d.result_current())
        with self.assertRaises(ValueError):
            analysis_export.write(d, self.folder / "bad.npy", "npy")
        with self.assertRaises(ValueError):
            analysis_png.snapshot(d, "png")
        d.pair.target.setCurrentIndex(d.pair.target.findData(2))
        self.ready()
        np.testing.assert_allclose(p.result.stack, -2*p.comparison.reference.stack)

    def test_pending_pitch_is_not_an_independent_measurement_of_the_same_size(self):
        d, p = self.d, self.p
        a, b = (self.w.datasets[i].vol for i in d.pair.indices)
        self.assertEqual(a.dx, b.dx)
        calibration.apply(b, ("file", "unknown", "file"))
        d.sync_display()
        wait_until(lambda: p.message.isVisible() and "dx" in p.message.text())
        self.assertFalse(d.result_current())
        self.assertIsNone(p.comparison)
        calibration.apply(a, ("file", "unknown", "file"))
        b.dx *= 2
        d.sync_display()
        self.ready()  # A common indexed slope in samples/trace needs no physical scale.
        self.assertFalse(p.pitch)
        d.navigate_to("hyperbolic")
        wait_until(lambda: p.message.isVisible() and "参考标尺不同" in p.message.text())
        self.assertFalse(d.result_current())
        b.dx = a.dx
        d.sync_display()
        self.ready()
        self.assertTrue(p.reference)
        b.meta.update(geometry_known=False, ordered_traces=True)
        d.sync_display()
        self.ready()
        b.meta["ordered_traces"] = False
        d.sync_display()
        wait_until(lambda: p.message.isVisible() and "道头" in p.message.text())
        self.assertFalse(d.result_current())

    def test_zero_radon_difference_has_no_spurious_peak(self):
        d, p = self.d, self.p
        self.w.datasets[2].vol.data[:] = self.w.datasets[0].vol.data
        d.pair.target.setCurrentIndex(d.pair.target.findData(2))
        self.ready()
        self.assertFalse(p.peak.isEnabled())
        self.assertIn("全为零", p.reading.text())
        self.assertIsNone(p._slant)
        p.views.button(0).click()
        self.assertTrue(p.peak.isEnabled())
        self.assertTrue(p._slant[2])
        p.views.button(2).click()
        self.assertFalse(p.peak.isEnabled())
        np.testing.assert_array_equal(analysis_export.matrix(d)[0], 0.)

    def test_phase_curves_stop_and_resume_at_the_seam_without_bridging_missing_samples(self):
        from seisview.analysis_canvas import _phase_points
        x = np.arange(8)
        y = np.array([179., -177., np.nan, 10., 180., -180., -179., 179.])
        times, values = _phase_points(x, y)
        np.testing.assert_allclose(times, [0, .25, .25, .25, 1, 2, 3, 4, 4.5, 4.5, 4.5, 5, 6, 6.5, 6.5, 6.5, 7])
        np.testing.assert_allclose(values, [179., 180., np.nan, -180., -177., np.nan, 10., 180., 180.,
                                            np.nan, -180., -180., -179., -180., np.nan, 180., 179.])
        d = self.d
        d.navigate_to("phase")
        self.ready()
        d.select_region((4, 4, 10, 120))
        self.ready()
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertTrue(all(s.strokes[0].phase and s.bounds[2:] == (190., -190.) for s in sheet.panels))
        np.testing.assert_array_equal(sheet.panels[2].strokes[0].y, self.p.result.values[:, 0])
        path = self.folder / "phase.png"
        analysis_export.write(d, path, "png")
        self.assertFalse(QtGui.QImage(str(path)).isNull())

    def test_single_trace_attribute_pair_exports_shared_ordinate_curves_and_reuses_gate_cache(self):
        d, p = self.d, self.p
        d.navigate_to("envelope")
        self.ready()
        cache = p._attribute_cache[1], p._target_cache[1]
        d.select_region((6, 6, 21, 119))
        self.ready()
        self.assertIs(cache[0], p._attribute_cache[1])
        self.assertIs(cache[1], p._target_cache[1])
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertEqual(sheet.panels[0].bounds, sheet.panels[1].bounds)
        self.assertTrue(all(panel.values is None for panel in sheet.panels))
        np.testing.assert_array_equal(sheet.panels[2].strokes[0].y, p.result.values[:, 0])
