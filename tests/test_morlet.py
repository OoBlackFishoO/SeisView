"""Morlet CWT numerical checks and time-frequency workflow integration."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import analysis, analysis_export, analysis_png, tasks
from seisview.analysis_dialog import AnalysisDialog, TIME_FREQ, FK


class MorletTests(unittest.TestCase):
    def test_unit_gain_and_grid(self):
        n, dt = 1024, .001
        for w in (4, 6, 10):
            freq, scales = analysis.morlet_grid(n, w)
            f = freq[28]
            s = analysis.morlet(np.cos(2*np.pi*f*np.arange(n)), dt, 91, w)
            self.assertEqual(s.db.shape, (128, n))
            self.assertEqual(s.db.dtype, np.float32)
            self.assertGreater(s.freq[0], 0.)
            self.assertLess(s.freq[-1], .5/dt)
            self.assertAlmostEqual(s.peak, 1., delta=.004)
            self.assertEqual(np.argmax(s.db[:, 500]), 28)
            np.testing.assert_allclose(s.freq, w/(2*np.pi*scales*dt))
            np.testing.assert_allclose(s.x, (91+np.arange(n))*dt)
            np.testing.assert_allclose(s.edge, np.sqrt(2)*scales*dt)
            np.testing.assert_allclose(np.diff(s.freq), s.freq[1]-s.freq[0])

    def test_matrix_matches_direct_time_convolution(self):
        # Closed form for the L1, zero-mean complex Morlet, away from
        # Nyquist and the padded boundaries.
        t = np.arange(1024)
        v = np.cos(t*.31)*np.exp(-((t-505.)/64)**2)
        result = analysis.morlet(v, 1.)
        for i in (12, 21, 32):
            scale = 6/(2*np.pi*result.freq[i])
            for pos in (489, 520):
                z = (pos-t)/scale
                psi = np.exp(-z*z/2)*(np.exp(6j*z)-np.exp(-18))
                ref = 2*abs(np.sum((v-v.mean())*psi))/(scale*np.sqrt(2*np.pi))
                actual = result.peak*10**(float(result.db[i, pos])/20)
                self.assertAlmostEqual(actual, ref, delta=2e-6)

    def test_separate_pulses_and_shared_reference(self):
        x = np.arange(1024)*.001
        def pulse(t):
            q = (70*np.pi*(x-t))**2
            return (1-2*q)*np.exp(-q)
        wave = pulse(.472)+pulse(.528)
        a = analysis.morlet(wave, .001)
        b = analysis.morlet(2*wave, .001)
        c = analysis.morlet(0*wave, .001, allow_silent=True)
        levels = a.db[np.argmin(abs(a.freq-70))]
        self.assertLessEqual(abs(450+np.argmax(levels[450:500])-472), 1)
        self.assertLessEqual(abs(500+np.argmax(levels[500:550])-528), 1)
        self.assertGreater(levels[472]-levels[500], 6)
        out = analysis.common_reference([a, b, c])
        np.testing.assert_allclose([s.db.max() for s in out], [-6.0206, 0., -120.], atol=.0002)
        np.testing.assert_array_equal(out[0].edge, a.edge)
        self.assertEqual(a.db.max(), 0.)

    def test_reject_invalid_and_cancel_long_input(self):
        for x in (np.arange(15), np.ones(100), np.arange(65537), np.r_[np.nan, np.arange(99)]):
            with self.assertRaises(ValueError):
                analysis.morlet(x, 1.)
        def cancel():
            raise tasks.Cancelled()
        with self.assertRaises(tasks.Cancelled):
            analysis.morlet(np.arange(8192), .001, check=cancel)
        y = analysis.morlet(np.arange(4097), 1.)
        self.assertEqual(y.db.shape, (128, 4097))
        self.assertTrue(np.isfinite(y.db).all())


class TimeFrequencyUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.w = w = make_window()
        w._view3d_failed = True
        w._settings = QtCore.QSettings(str(self.root/"prefs.ini"), QtCore.QSettings.IniFormat)
        self.addCleanup(self.close)
        for i in range(2):
            v = synthetic_volume((5, 39, 512), scale=i+1, with_bad=False)
            v.dt = .001
            w._append_dataset(v, "", str(i))
        w._on_active_changed(0)
        w._on_mode("shot")
        self.open()

    def open(self):
        d = self.d = AnalysisDialog(self.w)
        d.show()
        d.kinds.button(TIME_FREQ).click()
        wait_until(d.result_current)

    def close(self):
        self.d.close()
        self.w.close()
        self.w.deleteLater()
        QtTest.QTest.qWait(30)

    def cwt(self):
        self.d.tf_method.setCurrentIndex(1)
        wait_until(self.d.result_current)

    def test_switch_controls_cache_and_zoom(self):
        d = self.d
        self.assertEqual(d.tf_method.currentData(), "stft")
        self.assertEqual(d.tf_method.count(), 2)
        d.length.setCurrentIndex(4)
        d.select_region((9, 9, 16, 485))
        wait_until(d.result_current)
        old, gate, size = d.spectrum.sample_data[0], d.selection, d.size()
        d.spectrum.vb.setRange(xRange=(.15, .28), yRange=(35, 145), padding=0)
        QtTest.QTest.qWait(60)
        self.cwt()
        self.assertEqual(d.selection, gate)
        self.assertEqual(d.size(), size)
        self.assertEqual(d.morlet_omega, 6)
        self.assertTrue(d.length.isHidden() and d.resolution.isVisible())
        plot = d.spectrum
        np.testing.assert_allclose(plot.vb.viewRange(), ((.15, .28), (35, 145)), atol=.001)
        self.assertEqual(plot.samples[0].db.shape, (128, 470))
        self.assertEqual(plot.samples[0].db.shape, plot.samples[1].db.shape)
        samples = plot.samples
        d.cycle.click()
        self.assertIs(plot.samples, samples)
        self.assertIs(plot.sample_data[0], samples[1])
        d.cycle.click()
        d.tf_method.setCurrentIndex(0)
        wait_until(d.result_current)
        self.assertEqual(d.selection, gate)
        self.assertTrue(d.length.isVisible() and d.resolution.isHidden())
        np.testing.assert_array_equal(d.spectrum.sample_data[0].db, old.db)
        d.kinds.button(FK).click()
        self.assertTrue(d.tf_method.isHidden() and d.resolution.isHidden())

    def test_coordinates_live_and_exports(self):
        d = self.d
        self.cwt()
        d.navigation._seek(0)
        wait_until(lambda: d._drawn == 0 and d._spectra[0][2] == 0)
        d.navigation._commit(0)
        d.pick((14, 77))
        d.select_region((14, 14, 60, 420))
        wait_until(d.result_current)
        s = d.spectrum.sample_data[0]
        self.assertEqual(len(d.spectrum.samples), 2)
        source = self.w.datasets[0].vol.data[0, 14, 60:421]
        expected = analysis.morlet(source, .001, 60)
        np.testing.assert_allclose(s.db, expected.db-20*np.log10(2), atol=.0001)
        plot = d.spectrum
        ((x0, x1), (y0, y1)) = plot.full
        df = s.freq[1]-s.freq[0]
        self.assertAlmostEqual(y0, s.freq[0]-df/2)
        self.assertAlmostEqual(y1, s.freq[-1]+df/2)
        QtTest.QTest.qWait(60)
        pt = plot.mapFromScene(plot.vb.mapViewToScene(QtCore.QPointF(s.x[176], s.freq[60])))
        self.app.sendEvent(plot.viewport(), QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove, pt, plot.viewport().mapToGlobal(pt),
            QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
        self.assertAlmostEqual(plot.cursors[1].value(), s.freq[60])
        for kind in ("png", "npy", "svg"):
            analysis_export.write(d, self.root/("tf."+kind), kind)
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertEqual(sheet.title, "Morlet CWT")
        self.assertEqual(sheet.panels[0].bounds[:2], sheet.panels[1].bounds[:2])
        np.testing.assert_array_equal(np.load(self.root/"tf.npy"), s.db)
        meta = json.loads((self.root/"tf.json").read_text(encoding="utf8"))
        self.assertEqual((meta["kind"], meta["omega0"]), ("cwt", 6))
        self.assertNotIn("window_samples", meta)
        np.testing.assert_allclose(meta["x"], s.x)
        np.testing.assert_allclose(meta["frequency"], s.freq)
        np.testing.assert_allclose(meta["edge_margin_samples"], s.edge/.001)
        d.tf_method.setCurrentIndex(0)
        wait_until(d.result_current)
        _, meta = analysis_export.matrix(d)
        self.assertEqual(meta["kind"], "stft")
        self.assertEqual(meta["window"], ["periodic Hann"])

    def test_memory_and_index_units(self):
        d = self.d
        self.w.tools.persist = True
        d.length.setCurrentIndex(3)
        self.cwt()
        d.resolution.setCurrentIndex(2)
        d.db.setCurrentIndex(1)
        d.close()
        self.w._settings.sync()
        del self.w._analysis_parameters
        for ds in self.w.datasets:
            ds.vol.meta["time_known"] = False
        self.open()
        d = self.d
        self.assertEqual(d.morlet_omega, 10)
        self.assertEqual(d.db.currentData(), 40)
        self.assertEqual(d.length.currentData(), 32)
        _, meta = analysis_export.matrix(d)
        self.assertEqual(meta["frequency_unit"], "周/采样")
        self.assertEqual(meta["x_unit"], "sample")
        self.assertLess(max(meta["frequency"]), .5)

    def test_late_worker_cannot_replace_stft(self):
        d = self.d
        calculate = analysis.morlet
        started, release, completed = (threading.Event() for _ in range(3))
        def slow(*args, **kw):
            started.set()
            release.wait(4)
            try:
                return calculate(*args, **kw)
            finally:
                completed.set()
        with patch.object(analysis, "morlet", slow):
            d.tf_method.setCurrentIndex(1)
            try:
                wait_until(started.is_set)
                self.assertFalse(d.result_current())
                d.tf_method.setCurrentIndex(0)
                wait_until(d.result_current)
            finally:
                release.set()
            wait_until(completed.is_set)
        QtTest.QTest.qWait(80)
        self.assertIsNone(d.spectrum.sample_data[0].edge)
        self.assertEqual(analysis_export.matrix(d)[1]["kind"], "stft")
