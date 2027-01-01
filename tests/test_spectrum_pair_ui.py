"""End-to-end A/B navigation, stale-result barriers and quantitative exports."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import analysis_export, analysis_png, render, style
from seisview.analysis_dialog import AMPLITUDE, TIME_FREQ, FX, FK, BANDS, SPECTRA_TAB, AUTO_CORR, REGION


class SpectralComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        w = self.w = make_window()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._view3d_failed = True
        self.no_motion = patch.object(style, "reduce_motion", True)
        self.no_motion.start()
        self.addCleanup(self.no_motion.stop)
        for i, factor in enumerate((1., 2., -1.)):
            name = f"source-{i}"
            vol = synthetic_volume((9, 24, 192), seed=4, scale=factor, name=name, with_bad=False)
            if i:
                w._append_dataset(vol, "", name)
            else:
                w._install_primary(vol, "", name)
        w._on_mode("shot")
        w.open_analysis()
        d = self.d = w._analysis
        self.ready()
        d.source.setCurrentIndex(0)
        self.p = d.pair
        self.p.toggle.click()
        self.ready()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def ready(self):
        d = self.d
        wait_until(d.result_current, message=lambda: (d.feedback.text(), d.message.text(), d.kind))

    def operation(self, key):
        p = self.p
        p.operation.setCurrentIndex(p.operation.findData(key))
        self.ready()

    def test_all_domains_export_with_oriented_axes_and_sensible_units(self):
        d, p = self.d, self.p
        self.operation("gain")
        for tool, expected in [(AMPLITUDE, "amplitude"), (TIME_FREQ, "stft"),
                               (TIME_FREQ, "cwt"), (FX, "fx"), (FK, "fk")]:
            with self.subTest(kind=expected):
                d.kinds.button(tool).click()
                if tool == TIME_FREQ:
                    d.tf_method.setCurrentIndex(int(expected == "cwt"))
                self.ready()
                self.assertTrue(p.active)
                self.assertEqual(p.result.indices, (0, 1))
                r = p.result
                np.testing.assert_allclose(r.values[np.isfinite(r.values)], 6.0206, atol=2e-5)
                self.assertFalse(d.shared.isVisible())
                self.assertFalse(d.per_trace.isVisible())
                sheet, _ = analysis_png.snapshot(d, "png")
                self.assertEqual([panel.title for panel in sheet.panels], ["A", "B", "增益"])
                self.assertEqual(sheet.layout, "triple")
                single, _ = analysis_png.snapshot(d, "result")
                self.assertEqual(len(single.panels), 1)
                if tool == AMPLITUDE:
                    path = self.folder / "pair.csv"
                    analysis_export.write(d, path, "csv")
                    with path.open(encoding="utf-8-sig", newline="") as fd:
                        rows = list(csv.reader(fd))
                    self.assertIn("gain_B_over_A", rows[0][3])
                    self.assertEqual(len(rows), len(r.values)+1)
                    self.assertAlmostEqual(float(rows[1][2]), float(rows[1][1])*2)
                    continue
                self.assertEqual(sheet.panels[0].levels, sheet.panels[1].levels)
                np.testing.assert_array_equal(sheet.panels[2].values, r.values[::-1])
                self.assertEqual(sheet.panels[2].levels, (-12, 12))
                path = self.folder / f"{expected}.npy"
                analysis_export.write(d, path, "npy")
                meta = json.loads(path.with_suffix(".json").read_text(encoding="utf8"))
                self.assertEqual(meta["kind"], expected)
                self.assertEqual(meta["comparison"], "gain")
                self.assertEqual(meta["value_unit"], "dB")
                self.assertEqual(meta["minimum_db_relative_to_common_peak"], -60)
                self.assertEqual(meta["reference"], d.names[0])
                self.assertEqual(meta["target"], d.names[1])
                np.testing.assert_array_equal(meta["frequency"], r.a.freq)
                np.testing.assert_array_equal(meta["x"], r.a.x)
                np.testing.assert_array_equal(np.load(path), r.values)
        path = self.folder / "pair.png"
        analysis_export.write(d, path, "png")
        self.assertEqual(QtGui.QImage(str(path)).width(), 4560)

    def test_changing_gate_operation_or_order_reuses_linear_amplitudes_only_for_same_samples(self):
        d, p = self.d, self.p
        d.kinds.button(FX).click()
        self.ready()
        left, right = p.result.a, p.result.b
        self.operation("gain")
        self.assertIs(p.result.a, left)
        self.assertIs(p.result.b, right)
        p.floor.setCurrentIndex(1)
        self.ready()
        self.assertIs(p.result.a, left)
        self.assertEqual(p.result.floor_db, 40)
        p.swap.click()
        self.ready()
        self.assertIs(p.result.b, left)
        self.assertIs(p.result.a, right)
        self.assertIn("-6.02", d.summary.text())
        d.index.setValue(1)
        self.ready()
        self.assertIsNot(p.result.a, right)
        d.select_region((2, 14, 5, 123))
        self.ready()
        self.assertEqual(p.result.a.values.shape, (60, 13))

    def test_settings_restore_without_selecting_previous_files_or_gate(self):
        w, d, p = self.w, self.d, self.p
        prefs = QtCore.QSettings(str(self.folder/"spectra.ini"), QtCore.QSettings.IniFormat)
        with patch.object(w, "_settings", prefs), patch.object(w.tools, "persist", True):
            d.kinds.button(FX).click()
            p.target.setCurrentIndex(p.target.findData(2))
            p.operation.setCurrentIndex(p.operation.findData("gain"))
            p.gain_range.setCurrentIndex(p.gain_range.findData(24))
            p.floor.setCurrentIndex(p.floor.findData(80))
            d.select_region((3, 14, 21, 124))
            self.ready()
            self.assertEqual(p.indices, (0, 2))
            w._drop_analysis()
            prefs.sync()
            del w._analysis_parameters
            w.open_analysis()
            fresh = w._analysis
            wait_until(fresh.result_current)
            self.assertFalse(fresh.pair.active)
            self.assertIsNone(fresh.pair.indices)
            fresh.kinds.button(FX).click()
            fresh.source.setCurrentIndex(0)
            fresh.pair.toggle.click()
            wait_until(fresh.result_current)
            self.assertEqual(fresh.pair.indices, (0, 1))
            self.assertEqual(fresh.selection, fresh._full_box)
            self.assertEqual(fresh.pair.result.operation, "gain")
            self.assertEqual(fresh.pair.result.floor_db, 80)
            self.assertEqual(fresh.pair.gain_range.currentData(), 24)

    def test_amplitude_gain_retains_frequency_zoom_but_refits_different_ordinate(self):
        d, p = self.d, self.p
        self.operation("gain")
        plot = d.spectrum
        plot.setRange(xRange=(18, 78), yRange=(5.9, 6.2), padding=0)
        for view in (0, 1, 2):
            p.views.button(view).click()
            self.ready()
            x, y = plot.vb.viewRange()
            np.testing.assert_allclose(x, (18, 78))
            np.testing.assert_allclose(y, plot.full[1])
            self.assertEqual(y[0] < 0, view == 2)
        plot.vb.scaleBy((100., 1.))
        np.testing.assert_allclose(plot.vb.viewRange()[0], plot.full[0])
        p.views.button(0).click()
        self.ready()
        plot.vb.scaleBy((.5, .5))
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertEqual(sheet.panels[0].bounds, sheet.panels[1].bounds)
        self.assertNotEqual(sheet.panels[0].bounds[2:], sheet.panels[2].bounds[2:])

    def test_map_color_limit_is_visual_and_invalid_gain_has_a_distinct_fill(self):
        d, p = self.d, self.p
        d.kinds.button(FK).click()
        self.ready()
        original = p.result
        self.assertTrue(p.linear_range.isVisible())
        p.linear_range.setCurrentIndex(p.linear_range.findData(25))
        self.ready()
        self.assertIs(original, p.result)
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertEqual(sheet.panels[0].levels, (0., original.peak*.25))
        self.assertEqual(sheet.panels[0].levels, sheet.panels[1].levels)
        values, meta = analysis_export.matrix(d)
        self.assertIs(values, original.values)
        self.assertEqual(meta["display_limits"]["result"], (-original.limit*.25, original.limit*.25))
        self.operation("gain")
        p.floor.setCurrentIndex(p.floor.findData(30))
        self.ready()
        self.assertLess(p.result.valid, p.result.values.size)
        self.assertTrue(p.gain_range.isVisible())
        self.assertFalse(p.linear_range.isVisible())
        self.assertEqual(d.spectrum.vb.state["background"], render.GAIN_GAP)
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertEqual(sheet.panels[2].missing_color, render.GAIN_GAP)
        self.assertEqual(sheet.panels[2].levels, (-12, 12))
        p.views.button(1).click()
        self.ready()
        self.assertIsNone(d.spectrum.vb.state["background"])
        self.assertTrue(p.linear_range.isVisible())
        np.testing.assert_allclose(d.spectrum.bar.levels(), (0., original.peak*.25))

    def test_switch_views_reuses_arrays_and_holds_viewport(self):
        d, p = self.d, self.p
        d.kinds.button(FX).click()
        self.ready()
        d.spectrum.setRange(xRange=(3, 18), yRange=(20, 280), padding=0)
        region = d.spectrum.vb.viewRange()
        result = p.result
        for i in (0, 1, 2):
            p.views.button(i).click()
            self.ready()
            self.assertIs(result, p.result)
            np.testing.assert_array_equal(d.spectrum.image.image, result.array(i))
            np.testing.assert_allclose(d.spectrum.vb.viewRange(), region)
            self.assertEqual(len(d.spectrum._pair_reading((2, 9))), 3)
        p.toggle.click()
        self.ready()
        self.assertIsNone(d.spectrum.comparison)
        self.assertTrue(d.shared.isVisible())
        self.assertEqual(d.spectrum._bar_style, ("viridis", "dB"))
        self.assertEqual(len(d.spectrum.samples), 3)

    def test_parked_theme_change_preserves_zoom_gate_result_and_source_order(self):
        w, d, p = self.w, self.d, self.p
        self.addCleanup(w.sidebar.set_appearance, w._theme_key, w._compact)
        for button in (d.kinds.button(AUTO_CORR), d.quality_tab, d.compare_tab, d.correlation_tab,
                       d.methods.button(REGION), d.pages.button(SPECTRA_TAB)):
            button.click()
            self.ready()
        d.kinds.button(FX).click()
        d.select_region((2, 21, 7, 180))
        self.operation("gain")
        d.spectrum.setRange(xRange=(5, 16), yRange=(20, 190), padding=0)
        zoom = d.spectrum.vb.viewRange()
        result, selected = p.result, d.selection
        for theme in ("paper", "graphite"):
            d.park()
            self.assertTrue(d.parked)
            w.sidebar.set_appearance(theme, w._compact)
            w.open_analysis()
            self.ready()
            self.assertIs(w._analysis, d)
            self.assertIs(p.result, result)
            self.assertEqual(p.indices, result.indices)
            self.assertEqual(d.selection, selected)
            np.testing.assert_allclose(d.spectrum.vb.viewRange(), zoom)
            for view in (d.spectrum, d.section, d.autocorr.plot, d.diagnostic.plot,
                         d.wavefield.plot, d.wavefield.pair_view.wave, *d.difference.plots):
                self.assertEqual(view.backgroundBrush().color().name(), style.GL_BG.lower())
                self.assertEqual(view.getAxis("left").textPen().color().name(), style.TEXT_DIM.lower())
            self.assertIn(style.SCREEN_LINES[result.indices[0]], d.readout.fields[0][0].styleSheet())
            self.assertEqual(d.autocorr.raw_line.opts["pen"].color().name(), style.ACCENT.lower())

    def test_unpaired_spectrum_keeps_its_source_across_difference_panel(self):
        d, p = self.d, self.p
        p.toggle.click()
        d.source.setCurrentIndex(1)
        self.ready()
        d.compare_tab.click()
        self.ready()
        self.assertEqual(d.difference.indices[0], 0)
        d.pages.button(SPECTRA_TAB).click()
        self.ready()
        self.assertFalse(p.active)
        self.assertEqual(d.source.currentIndex(), 1)
        d.methods.button(REGION).click()
        self.ready()
        self.assertIn("50.000%", d.clipboard_text)

    def test_swap_and_reorder_keep_identity_gate_and_export_sign(self):
        w, d, p = self.w, self.d, self.p
        d.kinds.button(FK).click()
        d.select_region((3, 19, 9, 169))
        self.operation("gain")
        p.swap.click()
        self.ready()
        self.assertEqual(p.indices, (1, 0))
        first = p.result
        self.assertLess(np.nanmax(first.values), 0.)
        w._swap_panel_order(w.panels[0], w.panels[2])
        self.ready()
        self.assertEqual((1, 2), p.indices)
        self.assertEqual(p.indices, p.result.indices)
        self.assertIs(first.values, p.result.values)
        self.assertEqual(d.selection, (3, 19, 9, 169))
        p.target.setCurrentIndex(p.target.findData(0))
        self.ready()
        self.assertEqual(p.result.indices, (1, 0))
        d.compare_tab.click()
        self.ready()
        self.assertEqual(d.difference.indices, (1, 0))
        d.pages.button(SPECTRA_TAB).click()
        self.ready()
        self.assertEqual(p.result.indices, (1, 0))

    def test_polarity_gate_live_scrub_and_invalid_pair(self):
        d, p = self.d, self.p
        d.kinds.button(FX).click()
        p.target.setCurrentIndex(p.target.findData(2))
        self.operation("residual")
        before = p.result
        self.assertEqual(before.indices, (0, 2))
        np.testing.assert_allclose(before.values, 2*before.a.values)
        for pos in (2, 7, 3):
            d.navigation._seek(pos)
            d._preview_slice()
        wait_until(lambda: d._drawn == 3 and d._spectra[0][2] == 3)
        self.assertFalse(d.result_current())
        d.navigation._commit(3)
        self.ready()
        self.assertIsNot(before, p.result)
        self.assertEqual(p.result.indices, (0, 2))
        d.select_region((1, 15, 21, 120))
        self.ready()
        self.assertEqual(p.result.values.shape, (51, 15))
        d.kinds.button(BANDS).click()
        self.ready()
        self.assertFalse(p.toggle.isVisible())
        d.kinds.button(FX).click()
        self.ready()
        self.assertTrue(p.active)
        self.w.datasets[2].vol.dt *= 2
        d.sync_display()
        wait_until(lambda: d.message.isVisible() and "dt" in d.message.text())
        self.assertFalse(d.action.isEnabled())
        d.navigation._seek(5)
        d._preview_slice()
        wait_until(lambda: d._drawn == 5)
        self.assertEqual(d._drawn, 5)
        np.testing.assert_array_equal(d.face, d.vol.slice_view("shot", 5))
        self.assertIn("dt", d.message.text())
        self.assertFalse(d.result_current())
        d.navigation._commit(5)
        wait_until(lambda: not d.timer.isActive())
        with self.assertRaises(ValueError):
            analysis_export.write(d, self.folder / "stale.npy", "npy")
        with self.assertRaises(ValueError):
            analysis_export.matrix(d)
        with self.assertRaises(ValueError):
            analysis_png.snapshot(d, "png")
        p.target.setCurrentIndex(p.target.findData(1))
        self.ready()
        self.assertEqual(p.result.indices, (0, 1))
        self.assertTrue(d.action.isEnabled())

    def test_amplitude_and_fk_keep_plot_bounds_when_comparing(self):
        d = self.d
        d.resize(1140, 700)
        for tool in (AMPLITUDE, FK):
            d.kinds.button(tool).click()
            self.ready()
            self.app.processEvents()
            before = d.output.geometry()
            self.p.toggle.click()
            self.ready()
            self.app.processEvents()
            self.assertEqual(d.output.geometry(), before, tool)
            self.p.toggle.click()
            self.ready()

    def test_comparison_does_not_resize_window_or_override_per_trace(self):
        d, p = self.d, self.p
        original = d.size()
        d.per_trace.setChecked(True)
        for tool in (FX, TIME_FREQ, FK, AMPLITUDE):
            d.kinds.button(tool).click()
            self.operation("gain")
            self.assertEqual(d.size(), original)
            self.assertEqual(p.views.checkedId(), 2)
            self.assertGreater(p.target.width(), 90)
            self.assertTrue(d.per_trace.isChecked())
            self.assertFalse(d.per_trace.isVisible())
            self.assertFalse(d.links.row.isVisible())
            self.assertGreater(d.spectrum.width(), 200)
        d.kinds.button(FX).click()
        p.toggle.click()
        self.ready()
        self.assertTrue(d.per_trace.isChecked())
        self.assertTrue(d.per_trace.isVisible())
