"""Independent checks of geometry, hyperbolic semblance and velocity picking."""
import math
import unittest

import numpy as np

from seisview.velocity import (EXAMPLE_PICKS, Geometry, Scan, correct_gather,
                               example, scan_gather, travel_time, velocity_curve)


class VelocityTests(unittest.TestCase):
    def test_known_reflectors_focus_and_flatten_without_changing_the_input(self):
        data, geom = example()
        before = data.copy()
        spectrum = scan_gather(data, geom)
        result = correct_gather(data, geom, EXAMPLE_PICKS)
        np.testing.assert_array_equal(data, before)
        self.assertEqual(spectrum.window_samples, 13)
        self.assertEqual(spectrum.min_fold, 11)
        self.assertTrue(np.isnan(spectrum.semblance[:10]).all())
        self.assertTrue(np.isnan(result.stack[:10]).all())
        for (time, speed), expected in zip(EXAMPLE_PICKS, (1., -.8, .65)):
            row = round(time/geom.dt)
            peak = np.nanargmax(spectrum.semblance[row])
            self.assertEqual(spectrum.velocity[peak], speed)
            self.assertGreater(spectrum.semblance[row, peak], .95)
            self.assertEqual(result.fold[row], spectrum.fold[row, peak])
            self.assertAlmostEqual(result.stack[row], expected, delta=.05)
            self.assertLess(np.nanstd(result.gather[row]), .045)
        self.assertTrue(np.all(result.fold <= data.shape[1]))

    def test_exact_velocity_grid_full_offsets_and_signed_symmetry(self):
        np.testing.assert_array_equal(Scan(1350., 1420., 30.).velocities(), [1350., 1380., 1410.])
        np.testing.assert_allclose(travel_time(.3, 2000, [-800, 0, 800]), [.5, .3, .5])
        geom = Geometry(.01, .2, (-800, 0, 800))
        data = np.broadcast_to(np.arange(41.)[:, None], (41, 3))
        nmo = correct_gather(data, geom, [(.3, 2000)], stretch_pct=100.)
        np.testing.assert_allclose(nmo.gather[10], [30, 10, 30])
        np.testing.assert_array_equal(nmo.gather[:, 1], data[:, 1])
        self.assertTrue(np.isnan(nmo.gather[-1, 0]))
        tight = correct_gather(data, geom, [(.3, 2000)], stretch_pct=40.)
        self.assertTrue(np.isnan(tight.gather[10, 0]))
        self.assertEqual(tight.fold[10], 1)
        self.assertEqual(tight.stack[10], 10.)

    def test_windowed_semblance_matches_a_scalar_oracle_with_variable_fold(self):
        geom = Geometry(.004, .062, (-88., 25., 40., -49., 107.))
        data = np.random.default_rng(20).normal(size=(60, 5))
        data[25, 3] = np.nan
        data[43, 0] = np.inf
        scan = Scan(1200, 2000, 400, 16, 35)
        result = scan_gather(data, geom, scan)
        for k, v in enumerate(result.velocity):
            valid = []
            for i in range(len(data)):
                tau = geom.first_time + i*geom.dt
                values = []
                for j, x in enumerate(geom.offsets):
                    t = math.sqrt(tau**2+(x/v)**2)
                    q = (t-geom.first_time)/geom.dt
                    if t > 1.35*tau or q > len(data)-1:
                        continue
                    value = np.interp(q, np.arange(len(data)), data[:, j])
                    if math.isfinite(value):
                        values.append(value)
                self.assertEqual(result.fold[i, k], len(values))
                valid.append(values if len(values) >= 3 else [])
            for i, values in enumerate(valid):
                if not values:
                    self.assertTrue(np.isnan(result.semblance[i, k]))
                    continue
                local = valid[max(0, i-2):i+3]
                ratio = (sum(sum(row)**2 for row in local)
                         / sum(len(row)*sum(x*x for x in row) for row in local))
                self.assertAlmostEqual(result.semblance[i, k], ratio, places=10)

    def test_exact_samples_survive_gaps_and_time_inversion_does_not_repeat_events(self):
        geom = Geometry(.01, 0., (0., 240., 320.))
        data = np.broadcast_to(np.arange(100.)[:, None], (100, 3)).copy()
        data[20:22, 0] = [np.nan, np.inf]
        out = correct_gather(data, geom, [(.4, 1000.), (.41, 4000.)], 50.)
        self.assertEqual(out.gather[19, 0], 19.)
        self.assertTrue(np.isnan(out.gather[20:22, 0]).all())
        self.assertEqual(out.gather[22, 0], 22.)
        for j in (1, 2):
            values = out.gather[:, j]
            self.assertTrue(np.isnan(values[41]))
            self.assertTrue(np.all(np.diff(values[np.isfinite(values)]) > 0))

    def test_velocity_is_piecewise_linear_and_flat_outside_picks(self):
        time = np.arange(0., 1.1, .1)
        curve = velocity_curve(time, [(.8, 2500.), (.4, 1700.)])
        np.testing.assert_allclose(curve, [1700]*5+[1900, 2100, 2300]+[2500]*3)
        for bad in ([], [(.2, 0)], [(.5, 2000), (.5, 2050)], [(1.5, 1800)], [(0., np.nan)]):
            with self.assertRaises(ValueError):
                velocity_curve(time, bad)

    def test_read_only_integer_gather_preserves_monotonicity_across_blocks(self):
        # Each trace is a linear ramp. Interpolated amplitudes then expose
        # the fractional sample coordinates directly, including at block edges.
        data = np.tile(np.arange(1800, dtype=np.int16), (32, 1))[::-1].T
        data.flags.writeable = False
        geom = Geometry(.002, 0., tuple(20.*np.arange(32)))
        picks = [(1.022, 1100.), (1.024, 3800.)]
        out = correct_gather(data, geom, picks, stretch_pct=100.)
        time = np.arange(len(data)) * geom.dt
        for j, offset in enumerate(geom.offsets):
            q = np.hypot(time, offset/out.velocity) / geom.dt
            live = np.where((q <= len(data)-1) & (q <= 2.*time/geom.dt), q, -np.inf)
            keep = live > np.r_[-np.inf, np.maximum.accumulate(live[:-1])]
            np.testing.assert_allclose(out.gather[:, j], np.where(keep, q, np.nan),
                                       atol=1.e-8, rtol=1.e-12)
        self.assertTrue(np.isnan(out.gather[512, -1]))
        self.assertFalse(data.flags.writeable)
        np.testing.assert_array_equal(data[:, 0], np.arange(len(data)))

    def test_no_signal_invalid_geometry_and_memory_bounds(self):
        good = Geometry(.002, 0., (0, 20, 40))
        for geom in (Geometry(0., 0., good.offsets), Geometry(.002, -1, good.offsets),
                     Geometry(.002, 0., (0., 1., np.nan)), Geometry(.002, 0., (0., 1.)),
                     Geometry(.002, 0., (1., -1., 1.))):
            with self.assertRaises(ValueError):
                scan_gather(np.ones((80, 3)), geom)
        for bad in (Scan(2000, 2000), Scan(step=0), Scan(step=.1), Scan(stretch_pct=np.inf)):
            with self.assertRaises(ValueError):
                scan_gather(np.ones((80, 3)), good, bad)
        for array in (np.zeros((80, 3)), np.full((80, 3), np.nan), np.zeros((2, 2, 2)),
                      np.ones((80, 3), dtype=complex), np.broadcast_to(1., (1_000_000, 3))):
            with self.assertRaises(ValueError):
                scan_gather(array, good)

    def test_cancel_interrupts_a_scan_before_publication(self):
        checks = []
        def check():
            checks.append(1)
            if len(checks) == 4:
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            scan_gather(*example(), check=check)
        self.assertEqual(len(checks), 4)

    def test_progress_counts_completed_velocities_including_partial_last_interval(self):
        counts = []
        result = scan_gather(*example(), Scan(1450, 2851, 200), progress=counts.append)
        self.assertEqual(counts, list(range(1, 9)))
        self.assertEqual(result.velocity[-1], 2850.)
        self.assertEqual(counts[-1], len(result.velocity))
