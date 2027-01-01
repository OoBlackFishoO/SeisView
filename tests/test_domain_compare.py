"""Cross-domain comparisons use a shared sampling grid and original amplitudes."""
import unittest

import numpy as np

from seisview import analysis
from seisview.domain_compare import paired_spectra


class DomainComparisonTests(unittest.TestCase):
    def setUp(self):
        t = np.arange(384)[:, None]
        self.a = np.cos(2*np.pi*(t/32-np.arange(20)/10)) * np.exp(-((t-152)/64)**2)
        self.cases = (dict(amplitude=True), dict(time_frequency=True, length=64, start=37),
                      dict(time_frequency=True, morlet_omega=6, start=37),
                      dict(fx_start=123), dict(spacing=12.5))

    def compare(self, b, mode, spec, **kwargs):
        return paired_spectra({3: self.a, 1: b}, .002, mode, **spec, **kwargs)

    def test_common_scale_and_sign_in_all_five_domains(self):
        for spec in self.cases:
            with self.subTest(spec=spec):
                gain = self.compare(2*self.a, "gain", spec)
                self.assertEqual(gain.indices, (3, 1))
                self.assertGreater(gain.valid, 0)
                self.assertEqual(gain.scale(0), gain.scale(1))
                np.testing.assert_allclose(gain.values[np.isfinite(gain.values)], 6.02059991, rtol=1e-6)
                self.assertEqual(gain.valid, np.isfinite(gain.values).sum())
                self.assertEqual(gain.scale(2)[0], (-12, 12))
                half = self.compare(.5*self.a, "gain", spec)
                np.testing.assert_allclose(half.values, -gain.values, rtol=1e-6, equal_nan=True)
                delta = self.compare(2*self.a, "delta", spec)
                np.testing.assert_allclose(delta.values, delta.a.values)
                self.assertEqual(delta.scale(2)[0], (-delta.limit, delta.limit))
                np.testing.assert_array_equal(delta.a.freq, delta.b.freq)
                if delta.a.x is not None:
                    np.testing.assert_array_equal(delta.a.x, delta.b.x)

    def test_polarity_reversal_is_visible_only_in_residual(self):
        before = self.a.copy()
        for spec in self.cases:
            with self.subTest(spec=spec):
                delta = self.compare(-self.a, "delta", spec)
                np.testing.assert_array_equal(delta.values, 0)
                residual = self.compare(-self.a, "residual", spec)
                np.testing.assert_allclose(residual.values, 2*delta.a.values)
                np.testing.assert_array_equal(self.a, before)
                self.assertEqual(residual.scale(2)[0][0], 0.)

    def test_silence_is_not_zero_db_gain(self):
        for spec in self.cases:
            with self.subTest(spec=spec):
                gain = self.compare(np.zeros_like(self.a), "gain", spec)
                self.assertEqual(gain.valid, 0)
                self.assertTrue(np.isnan(gain.values).all())
                delta = self.compare(np.zeros_like(self.a), "delta", spec)
                np.testing.assert_array_equal(delta.values, -delta.a.values)
        self.a.fill(0.)
        self.assertEqual(self.compare(self.a, "gain", dict(amplitude=True)).valid, 0)

    def test_gain_marks_isolated_bins_and_does_not_fill_gaps(self):
        self.a = np.cos(2*np.pi*np.arange(256)[:, None]/16)
        other = np.cos(2*np.pi*np.arange(256)[:, None]*18/256)
        r = self.compare(other, "gain", dict(amplitude=True), floor_db=30)
        np.testing.assert_array_equal(r.singletons(), [17])
        self.assertEqual(r.valid, 1)
        self.assertAlmostEqual(r.strongest, 0.)
        self.assertTrue(np.isnan(r.values[16]) and np.isnan(r.values[18]))

    def test_large_gain_uses_global_peak_across_blocks_and_cancels_midway(self):
        from seisview.domain_compare import _gain
        x = np.asfortranarray(np.ones((520, 1024)))
        y = x.copy()
        x[0, 1] = 0.
        x[33, 2] = 9.
        x[511, 1] = 10.
        y[511, 1] = 20.
        y[512, 1] = 100.
        a, valid, gain = _gain(x, y, .001, lambda: None)
        self.assertEqual(valid, x.size-1)
        self.assertTrue(np.isnan(a[0, 1]))
        self.assertAlmostEqual(gain, 20*np.log10(2))
        self.assertAlmostEqual(a[512, 1], 40.)
        calls = []

        def check():
            if calls:
                raise InterruptedError
            calls.append(True)

        with self.assertRaises(InterruptedError):
            _gain(x, y, .001, check)

    def test_difference_precedes_display_floor_and_residual_uses_float_subtraction(self):
        small = self.compare(self.a*1e-9, "delta", dict(amplitude=True))
        np.testing.assert_allclose(small.values, small.a.values*(-1+1.e-9), atol=1.e-16, rtol=1e-12)
        self.a = np.array([250, 1, 70, 255, 0, 12, 32, 50], dtype=np.uint8)[:, None]
        b = self.a[::-1]
        r = self.compare(b, "residual", dict(amplitude=True))
        np.testing.assert_allclose(r.values, analysis.amplitude(b.astype(float)-self.a, .002)[1])

    def test_gate_is_relative_to_both_sources_and_never_modifies_input(self):
        weak = self.a * .002
        self.assertEqual(self.compare(weak, "gain", dict(fx_start=0), floor_db=40).valid, 0)
        self.assertGreater(self.compare(weak, "gain", dict(fx_start=0), floor_db=60).valid, 0)
        with self.assertRaises(ValueError):
            self.compare(self.a[:-1], "delta", self.cases[0])
        with self.assertRaises(ValueError):
            self.compare(self.a, "gain", self.cases[0], floor_db=0)
        with self.assertRaises(ValueError):
            self.compare(self.a * np.nan, "residual", self.cases[2])
        with self.assertRaises(InterruptedError):
            self.compare(self.a, "gain", self.cases[3], check=lambda: (_ for _ in ()).throw(InterruptedError()))
