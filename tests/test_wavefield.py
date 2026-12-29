"""Compare the two wavefield transforms to direct, independent calculations."""
import unittest

import numpy as np

from seisview.wavefield import correlate_traces, linear_radon


class WavefieldTests(unittest.TestCase):
    def test_signed_slant_and_center_intercept(self):
        for slope in (-2, 0, 1):
            arr = np.zeros((56, 17))
            arr[27 + slope*(np.arange(17)-8), np.arange(17)] = -3
            r = linear_radon(arr, 4)
            row, col = np.unravel_index(np.abs(r.stack).argmax(), r.stack.shape)
            self.assertEqual((row, r.slopes[col], r.stack[row, col]), (27, slope, -3))

    def test_fractional_edges_even_width_and_large_slopes(self):
        data = np.random.default_rng(41).normal(size=(11, 8)).astype("f4")
        arr = data[:, ::-1]
        r = linear_radon(arr, 16)
        rows = np.arange(len(arr))
        for k, slope in enumerate(r.slopes):
            expected = np.mean([
                np.interp(rows + slope*(j-3.5), np.arange(-1, 12), np.r_[0, col, 0])
                for j, col in enumerate(arr.T)], axis=0)
            np.testing.assert_allclose(r.stack[:, k], expected, atol=1e-12)

    def test_delays_gains_polarity_and_invalid_traces(self):
        a = np.random.default_rng(5).normal(size=(97, 4))
        b = np.column_stack((np.roll(a[:, 0], 5)*2+12, np.roll(a[:, 1], -3)*-4,
                             a[:, 2], np.zeros(97)))
        b[:7, 0] = np.nan
        a[26:33, 1] = np.inf
        r = correlate_traces(a, b, 10)
        self.assertEqual(r.best[3], -1)
        self.assertTrue(np.isnan(r.coefficient[:, 3]).all() and np.isnan(r.gain[3]))
        np.testing.assert_array_equal(r.lags[r.best[:3]], [5, -3, 0])
        np.testing.assert_allclose(r.gain[:3], [2, -4, 1])
        np.testing.assert_allclose(r.coefficient[r.best[:3], np.arange(3)], [1, -1, 1])

    def test_finite_overlap_matches_direct_pearson_at_both_lag_edges(self):
        rng = np.random.default_rng(24)
        for nt, limit in ((8, 2), (63, 21), (128, 17), (1024, 20)):
            a, b = rng.normal(size=(2, nt, 5))
            a += 500.
            b[:, 0] = -1.3*np.roll(a[:, 0], limit)
            b[:, 1] = 2*np.roll(a[:, 1], -limit)
            originals = a.copy(), b.copy()
            r = correlate_traces(a, b, limit)
            np.testing.assert_array_equal(r.lags[r.best[:2]], [limit, -limit])
            np.testing.assert_allclose(r.gain[:2], [-1.3, 2.])
            for i, lag in enumerate(r.lags):
                t = np.arange(max(0, -lag), min(nt, nt-lag))
                expected = [np.corrcoef(a[t, j], b[t+lag, j])[0, 1] for j in range(a.shape[1])]
                np.testing.assert_allclose(r.coefficient[i], expected, atol=1e-11)
            np.testing.assert_array_equal(a, originals[0])
            np.testing.assert_array_equal(b, originals[1])

    def test_overlap_pearson_with_missing_values(self):
        rng = np.random.default_rng(195)
        x, y = rng.normal(size=(2, 39, 4))
        x[:3, 1] = y[30:33, 2] = np.nan
        r = correlate_traces(x, y, 30)
        self.assertEqual(len(r.lags), 27)
        for k, lag in enumerate(r.lags):
            t = np.arange(max(0, -lag), min(len(x), len(x)-lag))
            for j in range(4):
                a, b = x[t, j], y[t+lag, j]
                use = np.isfinite(a+b)
                self.assertAlmostEqual(r.coefficient[k, j], np.corrcoef(a[use], b[use])[0, 1])

    def test_ties_limits_and_cancellation(self):
        a = np.arange(80).reshape(20, 4)
        r = correlate_traces(a, a, 6)
        np.testing.assert_array_equal(r.lags[r.best], 0)
        for data in (a[:, :1], a[:2], np.full(a.shape, np.nan), np.empty((20001, 2))):
            with self.assertRaises(ValueError):
                linear_radon(data, 4)
        for data in (a[:7], np.zeros_like(a), a[:, :2]):
            with self.assertRaises(ValueError):
                correlate_traces(a if data.shape[0] == 20 and data.shape[1] == 2 else data, data, 6)

        def stop():
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            linear_radon(a, 4, stop)
        with self.assertRaises(InterruptedError):
            correlate_traces(a, a, 3, stop)
