"""Physical, sampling and numerical checks for time migration."""
import unittest

import numpy as np
from scipy.signal import hilbert

from seisview import migration as m


def direct_image(data, sampling, velocity, padded_shape):
    """Independent small-grid oracle. Evaluate the temporal DTFT at every requested
    frequency directly, without phase centring or interpolation."""
    nt, nx = padded_shape
    x_spectra = np.fft.fft(data, n=nx, axis=1)
    mapped = np.zeros((nx, nt//2+1), complex)
    out_freq = np.fft.rfftfreq(nt, sampling.dt)
    time = np.arange(len(data))*sampling.dt
    for j, k in enumerate(np.fft.fftfreq(nx, sampling.dx)):
        for i, f in enumerate(out_freq):
            q = np.sqrt(f*f+(velocity*k/2)**2)
            if q <= out_freq[-1]:
                w = f/q if q else 1.
                mapped[j, i] = w*np.dot(np.exp(-2j*np.pi*q*time), x_spectra[:, j])
    return np.fft.irfft2(mapped, s=(nx, nt)).T[:len(data), :data.shape[1]]


class MigrationTests(unittest.TestCase):
    def test_subbin_interpolation_against_direct_fourier_sum(self):
        rng = np.random.default_rng(287)
        for shape in ((16, 9), (25, 14), (31, 13)):
            with self.subTest(shape=shape):
                data = rng.normal(size=shape)
                s = m.Sampling(.004, 6.25, 0)
                result = m.focus(m.prepare(data, s), 1875.)
                expected = direct_image(data, s, result.velocity, result.padded_shape)
                error = np.linalg.norm(result.values-expected)/np.linalg.norm(expected)
                self.assertLess(error, .015)

    def test_source_is_immutable_focuses_point_envelopes_and_preserves_flat_event(self):
        source, sampling = m.example()
        source.flags.writeable = False
        plan = m.prepare(source, sampling)
        before = plan.spectrum.copy()
        exact = m.focus(plan, 2000.)
        wrong = m.focus(plan, 1600.)
        np.testing.assert_array_equal(plan.spectrum, before)
        envelope = np.abs(hilbert(exact.values, axis=0))
        self.assertEqual(envelope.shape, (601, 201))
        for j, i in ((50, 160), (100, 340), (150, 230)):
            local = envelope[i-24:i+25, j-12:j+13]
            self.assertEqual(np.unravel_index(local.argmax(), local.shape), (24, 12))
            self.assertGreater(local.max(), 2.5*np.max(np.abs(wrong.values[i-24:i+25, j-12:j+13])))
        line = abs(exact.values[450:490, 30:171])
        # Nearby diffraction sidelobes can perturb the maximum of a weaker
        # reflector. Check the mixed events and the isolated arrival separately.
        self.assertLessEqual(np.max(abs(line.argmax(axis=0)-20)), 1)
        arg = (np.pi*24*(exact.time-.94))**2
        flat = (1-2*arg)*np.exp(-arg)
        alone = m.focus(m.prepare(np.broadcast_to(flat[:, None], source.shape), sampling), 2000.)
        np.testing.assert_array_equal(abs(alone.values[450:490, 30:171]).argmax(axis=0), 20)
        self.assertEqual(exact.depth[160], 320.)
        self.assertEqual(exact.distance[100], 800.)
        path = exact.diffraction(400., .32)
        self.assertAlmostEqual(path[20], .4)
        self.assertAlmostEqual(path[50], .32)

    def test_reversed_traces_linearity_and_zero_gradient_limit(self):
        data = np.random.default_rng(4).normal(size=(43, 33))
        s = m.Sampling(.002, 9., 10)
        a, b = m.prepare(data, s), m.prepare(-3*data[:, ::-1], s)
        self.assertEqual(a.edge, 3)
        target = m.focus(a, 1900.).values
        actual = m.focus(b, 1900.).values[:, ::-1]
        np.testing.assert_allclose(actual, -3*target, atol=2.e-12)
        # Suppress the lateral term by using a line with very wide spacing.
        # At zero vertical frequency the Jacobian is still zero for nonzero
        # spatial frequencies, so use a zero-mean input for this limit.
        data -= data.mean(axis=0)
        wide = m.prepare(data, m.Sampling(.002, 1000000., 0))
        np.testing.assert_allclose(m.focus(wide, 1.).values, data, atol=2.e-12)

    def test_invalid_sections_and_unconfirmed_spacing(self):
        x = np.ones((32, 15))
        valid = m.Sampling(.001, 10.)
        for sample in (m.Sampling(-1, 1), m.Sampling(.002, 0), m.Sampling(.001, np.inf),
                       m.Sampling(np.nan, 10), m.Sampling(.001, 10, 27)):
            with self.assertRaises(ValueError):
                m.prepare(x, sample)
        for bad in (x[:15], x[:, :7], x[None], x+1j, np.zeros_like(x), x*np.nan,
                    x*np.inf, np.broadcast_to(1., (1001, 1001))):
            with self.assertRaises(ValueError):
                m.prepare(bad, valid)
        plan = m.prepare(x, valid)
        for speed in (np.nan, -1, 0, np.inf, 100001):
            with self.assertRaises(ValueError):
                m.focus(plan, speed)

    def test_cancellation_in_the_mapping_loop_keeps_cached_input_reusable(self):
        data, s = m.example()
        plan = m.prepare(data, s)
        checks = []

        def check():
            checks.append(1)
            if len(checks) == 3:
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            m.focus(plan, 1875., check)
        self.assertEqual(len(checks), 3)
        self.assertTrue(np.isfinite(m.focus(plan, 2175.).values).all())
