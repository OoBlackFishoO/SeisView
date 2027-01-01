"""Physical plane waves are an independent check of the angular convention."""
import unittest

import numpy as np

from seisview import shearlet as sh


class ShearletTests(unittest.TestCase):
    def test_power_partition_parseval_and_reconstruction_on_rectangular_grids(self):
        rng = np.random.default_rng(287)
        for shape in ((16, 16), (53, 64), (96, 45), (43, 71), (84, 120)):
            with self.subTest(shape):
                data = rng.normal(size=shape)
                before = data.copy()
                frame = sh.prepare(data)
                self.assertEqual(len(frame.bands), 29)
                total = np.zeros_like(data)
                power = np.zeros(frame.spectrum.size)
                energy = np.sum(data**2)
                for i, b in enumerate(frame.bands):
                    component = frame.extract(i)
                    self.assertTrue(np.isrealobj(component.coefficient))
                    self.assertEqual(len(np.unique(b.bins)), len(b.bins))
                    power[b.bins] += b.power
                    total += component.reconstructed
                    np.testing.assert_allclose(component.reconstructed+component.remainder, data, atol=1.e-14)
                    self.assertAlmostEqual(np.sum(component.coefficient**2)/energy, b.fraction, places=14)
                self.assertAlmostEqual(sum(b.fraction for b in frame.bands), 1., places=14)
                np.testing.assert_allclose(power, 1., atol=5.e-16, rtol=0.)
                np.testing.assert_allclose(total, data, atol=5.e-15, rtol=0.)
                np.testing.assert_array_equal(data, before)

    def test_frequency_cones_and_seam_directions_in_sample_index_coordinates(self):
        t, x = np.indices((128, 128))
        for ft, fx, level, slope in (
                (0, 0, 0, None), (3, 3, 1, -1.), (12, -6, 2, .5), (12, 0, 2, 0.),
                (12, 6, 2, -.5), (12, -12, 2, 1.), (6, -12, 2, 2.), (6, 12, 2, -2.),
                (0, 12, 2, -np.inf), (48, -12, 3, .25), (48, 36, 3, -.75),
                (12, -48, 3, 4.), (48, -48, 3, 1.), (0, 64, 3, -np.inf)):
            with self.subTest(ft=ft, fx=fx):
                data = np.cos((2*np.pi/128)*(ft*t+fx*x)+.37)
                frame = sh.prepare(data)
                result = frame.extract(frame.dominant())
                self.assertEqual(result.band.level, level)
                self.assertEqual(result.band.slope, slope)
                self.assertAlmostEqual(result.band.fraction, 1., places=13)
                np.testing.assert_allclose(result.coefficient, data, atol=2.e-13)
                np.testing.assert_allclose(result.reconstructed, data, atol=2.e-13)

    def test_even_nyquist_lines_split_between_mirrored_shears(self):
        t, x = np.indices((128, 128))
        for ft, fx, slope in ((64, 16, .25), (16, 64, 4.), (64, 64, 1.)):
            with self.subTest(ft=ft, fx=fx):
                data = np.cos((2*np.pi/128)*(ft*t+fx*x))
                f = sh.prepare(data)
                picks = [i for i, band in enumerate(f.bands) if band.fraction > 1.e-8]
                self.assertEqual({f.bands[i].slope for i in picks}, {-slope, slope})
                for i in picks:
                    r = f.extract(i)
                    self.assertAlmostEqual(r.band.fraction, .5)
                    np.testing.assert_allclose(r.coefficient, data/np.sqrt(2), atol=1.e-13)
                    np.testing.assert_allclose(r.reconstructed, .5*data, atol=1.e-13)

    def test_example_crossing_and_translation_invariance_of_full_resolution_coefficients(self):
        data = sh.example()
        frame = sh.prepare(data)
        dominant = sorted(frame.bands, key=lambda b: -b.fraction)[:3]
        self.assertEqual([b.slope for b in dominant], [.5, -.5, 0.])
        self.assertTrue(all(b.level == 2 for b in dominant))
        self.assertGreater(sum(b.fraction for b in dominant), .9)
        x = np.arange(24, 240, 2)
        for k, center, slope, polarity in ((10, 158, .5, 1), (8, 185, -.5, -1), (9, 202, 0., 1)):
            r = frame.extract(k)
            i = (center+slope*(x-128)).astype(int)
            self.assertGreater(np.mean(r.reconstructed[i, x])*polarity, .52)
        shifted = sh.prepare(-np.roll(data, (11, -8), axis=(0, 1)))
        for index in (0, 9, 10, 17):
            original = frame.extract(index)
            actual = shifted.extract(index)
            np.testing.assert_allclose(actual.coefficient, -np.roll(original.coefficient, (11, -8), axis=(0, 1)),
                                       atol=1.e-14)
            self.assertAlmostEqual(actual.band.fraction, original.band.fraction)

    def test_validation_and_obsolete_requests(self):
        for invalid in (np.ones((16, 15)), np.ones(16), np.ones((1001, 1001)), np.zeros((16, 16)),
                        np.full((25, 32), np.nan), np.ones((24, 24), complex)):
            with self.assertRaises(ValueError):
                sh.prepare(invalid)
        data = np.ones((33, 20))
        f = sh.prepare(data)
        for k in (-1, 29):
            with self.assertRaises(ValueError):
                f.extract(k)
        checks = []

        def stop():
            checks.append(True)
            if len(checks) == 6:
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            sh.prepare(data, stop)
        checks.clear()
        with self.assertRaises(InterruptedError):
            f.extract(2, stop)
            f.extract(3, stop)
        np.testing.assert_allclose(f.extract(0).reconstructed, data)
