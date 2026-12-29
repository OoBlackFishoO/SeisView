"""Reference calculations, selection lifetimes and diagnostic exports."""
import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import analysis_export
from seisview.analysis_dialog import AnalysisDialog
from seisview.diagnostic_panel import NOISE, SIMILARITY, SHOTS, COHERENCE, DIP
from seisview.seismic_metrics import local_map, shot_curves
from seisview.tasks import Cancelled


class DiagnosticsTests(unittest.TestCase):
    def test_preview_uses_native_gradients_and_full_selection_peak(self):
        t, x = np.indices((512, 310))
        a = (t - 1.75*x).astype("f")
        preview, _ = local_map(a, None, "slope", (21, 5), preview=True)
        self.assertLess(preview.size, a.size)
        np.testing.assert_allclose(preview, 1.75, atol=1e-5)
        a[0, 0] = 2500
        b = a + 1.
        for metric in ("psnr", "ssim"):
            values, peak = local_map(a, b, metric, (21, 5), preview=True)
            self.assertEqual(peak, 2500.)
            self.assertTrue(np.isfinite(values).all())
        for metric in ("snr", "psnr", "ssim", "pearson", "coherence", "semblance", "angle", "slope"):
            args = (a[:120], b[:120], metric, (21, 5))
            np.testing.assert_array_equal(local_map(*args, preview=True)[0], local_map(*args)[0])

    def test_signal_and_peak_ratios(self):
        a = np.arange(1., 26.).reshape(5, 5)
        b = a*1.1
        snr, _ = local_map(a, b, "snr", (3, 3))
        np.testing.assert_allclose(snr, 20.)
        psnr, peak = local_map(a, b, "psnr", (3, 3))
        self.assertEqual(peak, 25.)
        self.assertAlmostEqual(psnr[0, 0], 10*np.log10(25**2/np.mean((.1*a[:2, :2])**2)), places=5)
        self.assertTrue(np.isposinf(local_map(a, a, "snr", (3, 3))[0]).all())
        self.assertTrue(np.isnan(local_map(a*0, a*0, "snr", (3, 3))[0]).all())

    def test_similarity_ssim_and_missing_points(self):
        x = np.arange(30.).reshape(6, 5)
        y = x[::-1].copy()
        y[3, 2] = np.nan
        r, _ = local_map(x, y, "pearson", (3, 3))
        self.assertTrue(np.isnan(r[3, 2]))
        # Missing sample is the middle of the last row.
        mask = np.isfinite(y[1:4, 1:4])
        a, b = x[1:4, 1:4][mask], y[1:4, 1:4][mask]
        self.assertAlmostEqual(r[2, 2], np.corrcoef(a, b)[0, 1], places=6)
        s, peak = local_map(x, y, "ssim", (3, 3))
        c1, c2 = (.02*peak)**2, (.06*peak)**2
        expected = ((2*a.mean()*b.mean()+c1)*(2*np.cov(a, b, ddof=0)[0, 1]+c2)
                    / ((a.mean()**2+b.mean()**2+c1)*(a.var()+b.var()+c2)))
        self.assertAlmostEqual(s[2, 2], expected, places=6)
        np.testing.assert_allclose(local_map(x, x, "ssim", (3, 3))[0], 1.)
        np.testing.assert_allclose(local_map(x, -x, "pearson", (3, 3))[0], -1.)
        self.assertTrue(np.isnan(local_map(x, x*0+2, "pearson", (3, 3))[0]).all())

    def test_structure_and_dip_sign_across_tile_boundaries(self):
        t, x = np.ogrid[:391, :1031]
        flat = np.broadcast_to(t, (391, 1031))
        np.testing.assert_allclose(local_map(flat, None, "semblance", (9, 5))[0], 1.)
        for slope in (-.5, .5, 2.):
            a = t-slope*x
            np.testing.assert_allclose(local_map(a, None, "slope", (9, 5))[0], slope)
            np.testing.assert_allclose(local_map(a, None, "angle", (9, 5))[0], np.degrees(np.arctan(slope)))
            np.testing.assert_allclose(local_map(a, None, "coherence", (9, 5))[0], 1.)
        self.assertTrue(np.isnan(local_map(flat*0, None, "angle", (9, 5))[0]).all())

    def test_shot_metrics_with_holes_and_cancellation(self):
        a, b = (synthetic_volume((4, 11, 32), with_bad=False) for _ in range(2))
        b.data[2] *= -1
        b.data[1] = np.nan
        out = shot_curves(a, b, (1, 4, 5, 24))
        np.testing.assert_allclose(out[[0, 2, 3], 0], [0., 200., 0.])
        np.testing.assert_allclose(out[[0, 2, 3], 2], [1., -1., 1.])
        self.assertTrue(np.isnan(out[1, :3]).all())
        np.testing.assert_array_equal(out[:, 3], [80, 0, 80, 80])
        def stop():
            raise Cancelled()
        with self.assertRaises(Cancelled):
            shot_curves(a, b, (0, 3, 0, 31), stop)

    def test_exact_silence_after_large_event_has_no_spurious_orientation(self):
        rng = np.random.default_rng(111)
        a, b = rng.normal(size=(2, 100, 31))
        a[40:] = b[40:] = 0
        for metric in ("snr", "coherence", "semblance", "pearson", "angle", "slope"):
            result, _ = local_map(a, b, metric, (21, 5))
            self.assertTrue(np.isnan(result[52:]).all(), metric)
        a[40:] = b[40:] = 1.
        result, _ = local_map(a, b, "snr", (21, 5))
        self.assertTrue(np.isposinf(result[52:]).all())

    def test_tiled_maps_match_at_seams(self):
        a, b = np.random.default_rng(9).normal(size=(2, 403, 1040))
        for metric in ("pearson", "angle", "coherence"):
            full, _ = local_map(a, b, metric, (15, 7))
            part, _ = local_map(a[370:, 1010:], b[370:, 1010:], metric, (15, 7))
            np.testing.assert_allclose(full[382:386, 1022:1026], part[12:16, 12:16], atol=1e-6)


class DiagnosticUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        w = self.w = make_window()
        w._view3d_failed = True
        w._settings = QtCore.QSettings(str(self.folder/"local.ini"), QtCore.QSettings.IniFormat)
        self.addCleanup(self.close)
        for i in range(2):
            v = synthetic_volume((7, 36, 128), with_bad=False)
            if i:
                v.data[4] *= -1
            w._append_dataset(v, "", str(i))
        w._on_active_changed(0)
        w._on_mode("shot")
        self.open()

    def close(self):
        self.d.close()
        self.w.close()
        self.w.deleteLater()
        QtTest.QTest.qWait(30)

    def open(self):
        self.d = d = AnalysisDialog(self.w)
        d.show()
        wait_until(d.result_current)
        d.quality_tab.click()
        self.p = d.diagnostic
        wait_until(d.result_current)

    def test_maps_export_follow_gate_and_slide(self):
        d, p = self.d, self.p
        d.select_region((3, 16, 10, 80))
        p.windows[NOISE][0].setValue(6)
        self.assertFalse(d.result_current())
        wait_until(d.result_current)
        self.assertEqual(p.window, (21, 7))
        self.assertEqual(p.values.shape, (71, 14))
        p.tools.button(SIMILARITY).click()
        p.choices[SIMILARITY].setCurrentIndex(1)
        d.navigation._seek(4)
        d.navigation._commit(4)
        wait_until(d.result_current)
        self.assertEqual(d.selection, (3, 16, 10, 80))
        a, b = (ds.vol.slice_view("shot", 4)[10:81, 3:17] for ds in self.w.datasets)
        np.testing.assert_allclose(p.values, local_map(a, b, "ssim", (21, 5))[0])
        self.assertLess(np.nanmedian(p.values), .9)
        for kind in ("png", "npy"):
            analysis_export.write(d, self.folder/("map."+kind), kind)
        np.testing.assert_array_equal(np.load(self.folder/"map.npy"), p.values)
        meta = json.loads((self.folder/"map.json").read_text(encoding="utf8"))
        self.assertEqual((meta["metric"], meta["position"]), ("ssim", 4))
        self.assertEqual(meta["x"][0], 3)
        p.swap.click()
        wait_until(d.result_current)
        self.assertEqual((d.source.currentIndex(), p.target.currentData()), (1, 0))
        p.tools.button(DIP).click()
        p.cut.setValue(0)
        wait_until(d.result_current)
        self.assertEqual(p.values.shape, (71, 14))
        d.correlation_tab.click()
        wait_until(d.result_current)
        self.assertTrue(p.strip.isHidden())

    def test_quality_motion_publishes_paired_frames_and_guards_export(self):
        d, p = self.d, self.p
        for tool in (NOISE, SIMILARITY, COHERENCE, DIP):
            p.tools.button(tool).click()
            wait_until(d.result_current)
            limits = p.levels
            for pos in (2, 4):
                d.navigation._seek(pos)
                wait_until(lambda: d._drawn == pos and p.previewing)
                self.assertFalse(d.result_current())
                self.assertEqual(limits, p.levels)
                with self.assertRaises(ValueError):
                    analysis_export.write(d, self.folder/"pending.npy", "npy")
            d.navigation._commit(3)
            wait_until(d.result_current)
            self.assertFalse(p.previewing)
            self.assertEqual(d._drawn, 3)
            a, b = (ds.vol.slice_view("shot", 3) for ds in self.w.datasets)
            np.testing.assert_allclose(p.values, local_map(a, b, p.metric, p.window, p.cutoff)[0])

    def test_quality_gate_preview_then_final_and_workspace_follow(self):
        d, p = self.d, self.p
        d.select.click()
        plot = d.section
        def at(x, y):
            return plot.mapFromScene(plot.vb.mapViewToScene(QtCore.QPointF(x, y)))
        v = plot.viewport()
        QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, pos=at(3, 12))
        QtTest.QTest.mouseMove(v, at(23, 91), 15)
        wait_until(lambda: p.previewing and p.x[-1] == 23)
        QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, pos=at(23, 91))
        wait_until(d.result_current)
        self.assertEqual(p.values.shape, (80, 21))
        QtTest.QTest.mousePress(v, QtCore.Qt.LeftButton, pos=at(13, 50))
        QtTest.QTest.mouseMove(v, at(18, 60), 15)
        wait_until(lambda: p.previewing and p.x[0] == 8)
        QtTest.QTest.mouseRelease(v, QtCore.Qt.LeftButton, pos=at(18, 60))
        wait_until(d.result_current)
        self.assertEqual(d.selection, (8, 28, 22, 101))
        ds = self.w.datasets[d.source.currentIndex()]
        ds.pos[d.mode] = 4
        d.sync_display()
        wait_until(lambda: d._drawn == 4 and d.result_current())
        self.assertFalse(p.previewing)
        self.assertEqual(p.values.shape, (80, 21))

    def test_shot_scrubbing_moves_markers_without_rebuilding_lines(self):
        d, p = self.d, self.p
        p.tools.button(SHOTS).click()
        wait_until(d.result_current)
        curves = p.curves
        updates = []
        for _, line, _ in p.graphs:
            line.sigPlotChanged.connect(lambda *_: updates.append(1))
        for pos in (2, 4):
            d.navigation._seek(pos)
            wait_until(lambda: all(g[2].value() == pos for g in p.graphs))
            self.assertIn(f"炮 {pos}", p.reading.text())
        d.navigation._commit(4)
        wait_until(d.result_current)
        self.assertIs(p.curves, curves)
        self.assertFalse(updates)

    def test_shot_jump_cache_and_csv(self):
        d, p = self.d, self.p
        p.tools.button(SHOTS).click()
        wait_until(d.result_current)
        data = p.curves
        p.jump.click()
        wait_until(d.result_current)
        self.assertIs(p.curves, data)
        self.assertEqual(d.index.value(), 4)
        self.assertEqual(p.curves[4, 2], -1.)
        p.choices[SHOTS].setCurrentIndex(1)
        wait_until(d.result_current)
        self.assertIs(p.curves, data)
        analysis_export.write(d, self.folder/"shots.csv", "csv")
        with (self.folder/"shots.csv").open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows), 8)
        self.assertEqual(float(rows[5][1]), 200.)
        self.assertEqual(rows[5][-1], str(36*128))

    def test_parameters_survive_recreation_without_source_or_pick(self):
        w, d, p = self.w, self.d, self.p
        w.tools.persist = True
        d.length.setCurrentIndex(3)
        d.db.setCurrentIndex(1)
        p.tools.button(DIP).click()
        p.windows[DIP][1].setValue(37)
        p.cut.setValue(25)
        p.choices[DIP].setCurrentIndex(1)
        d.correlation_tab.click()
        d.wavefield.lag.setValue(12)
        d.wavefield.pair_view.threshold.setValue(.72)
        d.wavefield.vmax.setValue(4200)
        d.close()
        w._settings.sync()
        del w._analysis_parameters
        self.open()
        p, d = self.p, self.d
        self.assertEqual((p.metric, p.cut.value(), p.window), ("slope", 25, (37, 5)))
        self.assertEqual((d.length.currentData(), d.db.currentData()), (32, 40))
        self.assertEqual(d.selection, (0, 35, 0, 127))
        d.correlation_tab.click()
        self.assertEqual(d.wavefield.lag.value(), 12)
        self.assertEqual(d.wavefield.vmax.value(), 4200)
        self.assertAlmostEqual(d.wavefield.pair_view.threshold.value(), .72)

    def test_mismatch_blocks_exports_and_repair_refreshes(self):
        d, p = self.d, self.p
        self.w.datasets[1].vol.dt *= 2
        d.sync_display()
        wait_until(lambda: p.stack.currentWidget() is p.notice and "dt" in p.notice.text())
        self.assertFalse(d.result_current())
        self.w.copy_scales(0, [1])
        d.sync_display()
        wait_until(d.result_current)
        p.tools.button(COHERENCE).click()
        wait_until(d.result_current)
        self.assertEqual(p.metric, "coherence")
