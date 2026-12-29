"""Known trajectories, analytic tones and fractional arrivals."""
import unittest
from unittest.mock import patch

import numpy as np

from seisview.wavefield import (attribute_region, correlate_traces, hyperbolic_radon, instantaneous,
                                linear_radon, parabolic_radon)


class CurvedStackTests(unittest.TestCase):
    def test_reduced_preview_preserves_original_positions_and_full_aperture(self):
        data = np.random.default_rng(9).normal(size=(47, 307))
        cols = np.arange(data.shape[1])
        times = np.arange(47)
        row_times = np.arange(-1, 48)
        for r, trajectory in (
                (linear_radon(data, .2, preview=True),
                 lambda p, x: times+p*(x-153)),
                (parabolic_radon(data, 27, 74.5, preview=True),
                 lambda p, x: times+p*((x-74.5)/231.5)**2),
                (hyperbolic_radon(data, (800, 4000), 74.5, 40, (1, .002), preview=True),
                 lambda v, x: np.hypot(times+40, (x-74.5)*500/v)-40)):
            self.assertEqual(r.stack.shape, (47, 41))
            for k in (0, 9, 40):
                p = r.slopes[k] if hasattr(r, "slopes") else r.parameters[k]
                want = np.mean([np.interp(trajectory(p, x), row_times, np.r_[0, data[:, x], 0])
                                for x in cols], axis=0)
                np.testing.assert_allclose(r.stack[:, k], want, atol=1e-12)

    def test_full_aperture_preview_and_reused_columns_match_direct_scan(self):
        data = np.random.default_rng(24).normal(size=(101, 317))
        data[:, 1] *= 200  # this trace used to be discarded by the preview
        for fn, args, step in ((linear_radon, (.83,), 4),
                               (parabolic_radon, (57., 92.5), 4),
                               (hyperbolic_radon, ((600, 3200), 98, 10, (7.5, .001)), 2)):
            first = fn(data, *args, preview=True)
            direct = fn(data, *args)
            calls = []
            continued = fn(data, *args, check=lambda: calls.append(1), seed=first)
            np.testing.assert_array_equal(first.stack, direct.stack[:, ::step])
            np.testing.assert_array_equal(continued.stack, direct.stack)
            for bins in (5, 9, 21):
                coarse = fn(data, *args, preview=bins)
                np.testing.assert_array_equal(coarse.stack, direct.stack[:, ::(direct.stack.shape[1]-1)//(bins-1)])
                np.testing.assert_array_equal(fn(data, *args, seed=coarse).stack, direct.stack)
            if step == 4:
                self.assertEqual(len(calls), 121)

    def test_parabolas_with_both_signs_and_asymmetric_aperture(self):
        x = np.arange(13)
        for shift in (-16, 16):
            t = 32 + shift*((x-4)/8)**2
            data = np.exp(-((np.arange(65)[:, None]-t)/1.8)**2)
            r = parabolic_radon(data, 32., 4.)
            row, col = np.unravel_index(r.stack.argmax(), r.stack.shape)
            self.assertEqual((row, r.parameters[col]), (32, shift))
            np.testing.assert_allclose(r.trajectory(row, x, col), t)

    def test_hyperbola_uses_absolute_time_and_fractional_apex(self):
        first, tau = 32, 70
        x = np.arange(32)
        t = np.hypot(tau, (x-10.5)*10/(2000*.001))
        data = -np.exp(-((np.arange(first, 142)[:, None]-t)/1.4)**2)
        r = hyperbolic_radon(data, (1000, 3000), 10.5, first, (10, .001))
        row, col = np.unravel_index(r.stack.argmin(), r.stack.shape)
        self.assertEqual((first+row, r.parameters[col]), (tau, 2000))
        np.testing.assert_allclose(r.trajectory(first+row, x, col), t)
        self.assertLess(r.stack[row, col], -.85)

    def test_hyperbola_zero_padding_and_linear_interpolation(self):
        data = np.random.default_rng(12).normal(size=(18, 9))
        for first in (0, 80):
            r = hyperbolic_radon(data, (100, 4200), 2.5, first, (12.5, .002))
            for k in (0, 12, 57, 80):
                samples = np.arange(first, first+18)
                want = np.mean([
                    np.interp(np.hypot(samples, (j-2.5)*6250/r.parameters[k]),
                              np.arange(first, first+19), np.r_[values, 0])
                    for j, values in enumerate(data.T)], axis=0)
                np.testing.assert_allclose(r.stack[:, k], want, atol=1e-12)

    def test_invalid_aperture_and_sampling(self):
        a = np.ones((24, 5))
        for params in [((100, 100), 2, 0, (10, .01)), ((100, 200), 5, 0, (10, .01)),
                       ((100, 200), 2, 0, None)]:
            with self.assertRaises(ValueError):
                hyperbolic_radon(a, *params)
        with self.assertRaises(ValueError):
            parabolic_radon(a[:, :2], 10, 1)


class AnalyticTraceTests(unittest.TestCase):
    def test_cached_selection_matches_complete_traces_and_bounds_memory(self):
        data = np.random.default_rng(12).normal(size=(123, 307))
        data[0, 5] = np.nan
        for kind in ("envelope", "phase", "frequency"):
            with self.subTest(kind=kind), patch("seisview.wavefield.ATTRIBUTE_CACHE_POINTS", 123*140):
                block = None
                for a, b in ((3, 8), (6, 50), (280, 306), (140, 300)):
                    r, block = attribute_region(data, (a,b,10,110), kind, .002, .05, lambda: None, block=block)
                    direct = instantaneous(data[:, a:b+1], (10, 111), kind, .002, .05)
                    np.testing.assert_allclose(r.values, direct.values, equal_nan=True)
                    self.assertEqual(r.missing_traces, int(a <= 5 <= b))
                    np.testing.assert_allclose(r.levels, direct.levels)
                    if b-a >= 140:
                        self.assertIsNone(block)
                    else:
                        self.assertLessEqual(block.values.size, 123*140)

    def test_even_odd_complete_trace_then_crop(self):
        for n in (128, 151):
            phase = np.arange(n)*2*np.pi*14/n + .41
            data = (2*np.cos(phase))[:, None]
            gate = (8, 60)
            for kind, want in (("envelope", 2.), ("phase", np.angle(np.exp(1j*phase[8:60]), deg=True)),
                               ("frequency", 14000/n)):
                r = instantaneous(data, gate, kind, dt=.001)
                np.testing.assert_allclose(r.values[:, 0], want, atol=1e-9)
            r = instantaneous(data, (0, n), "frequency")
            np.testing.assert_allclose(r.values, 14/n, atol=1e-10)

    def test_zero_traces_missing_values_and_mask(self):
        t = np.arange(128)*2*np.pi/128
        a = (1+np.cos(t))*np.cos(15*t)
        arr = np.column_stack([a, np.zeros(128), a])
        arr[8, 2] = np.inf
        r = instantaneous(arr, (32, 96), "frequency", floor=.05)
        self.assertTrue(np.isnan(r.values[32, :]).all())
        self.assertAlmostEqual(r.values[0, 0], 15/128)
        self.assertTrue(np.isnan(r.values[:, 1:]).all())
        self.assertEqual(r.missing_traces, 1)
        env = instantaneous(arr, (0, 128), "envelope")
        np.testing.assert_allclose(env.values[:, 0], 1+np.cos(t), atol=1e-12)
        np.testing.assert_array_equal(env.values[:, 1], 0)
        with self.assertRaises(ValueError):
            instantaneous(arr[:, 1:2], (20, 50), "phase")

    def test_dc_and_nyquist_are_not_doubled(self):
        traces = np.column_stack([np.ones(64), (-1.)**np.arange(64)])
        np.testing.assert_allclose(instantaneous(traces, (0, 64), "envelope").values, 1.)


class FractionalDelayTests(unittest.TestCase):
    def test_signed_pulses_and_boundaries(self):
        t = np.arange(160)-80
        pulse = lambda x: (1-2*(x/6)**2)*np.exp(-(x/6)**2)
        a = np.tile(pulse(t)[:, None], (1, 5))
        b = np.column_stack([pulse(t-3.35), -2*pulse(t+1.7), pulse(t-8), pulse(t-5), t*0])
        r = correlate_traces(a, b, 8)
        np.testing.assert_allclose(r.refined[:2], [3.35, -1.7], atol=.012)
        self.assertTrue(np.isnan(r.refined[[2, 4]]).all())
        self.assertEqual(r.refined[3], 5.)
        np.testing.assert_array_equal(r.lags[r.best[:4]], [3, -2, 8, 5])

    def test_flat_peak_has_no_subsample_estimate(self):
        a = np.arange(64)[:, None]
        r = correlate_traces(a, a, 10)
        self.assertTrue(np.isnan(r.refined[0]))
