"""Independent references for display-only sampling and packed color lookup."""
import unittest
from unittest.mock import patch

import numpy as np

from seisview import render
from seisview.display_pipeline import DisplayPipeline
from seisview.sampling import section_sample, volume_sample, VOLUME_BUDGET
from seisview.volume import SeisVolume, compute_clim, shared_clim


class SamplingTests(unittest.TestCase):
    def test_status_rms_does_not_miss_periodic_or_sparse_valid_samples(self):
        pipe = DisplayPipeline()
        field = np.zeros((1024, 601), dtype="f4")
        field[1::4] = 2.
        pipe.set_stats(field)
        self.assertAlmostEqual(pipe.stats["rms"], 1., delta=.02)
        field = np.full((32, 5), np.nan)
        field[1, 2] = -2.
        pipe.set_stats(field)
        self.assertTrue(pipe.has_valid_stats)
        self.assertEqual(pipe.stats["rms"], 2.)

    def test_periodic_rows_do_not_alias_the_percentile(self):
        field = np.random.default_rng(42).standard_normal((1024, 601)).astype("f4")
        field[1::3] *= 8
        target = np.percentile(np.abs(field), 98)
        for image in (field, field.T, np.ascontiguousarray(field.T), field[:, ::-1]):
            for lo, hi in (compute_clim(image, "p98"), shared_clim([image, image], "p98")):
                self.assertAlmostEqual((hi-lo)/2, target, delta=target*.02)
        np.testing.assert_array_equal(section_sample(field), section_sample(field.T))
        self.assertEqual(compute_clim(field, "p98"), shared_clim([field], "p98"))

    def test_small_arrays_use_all_samples_including_faint_events(self):
        data = np.zeros((5, 8, 32), dtype="f4")
        data[1, 3, 7] = -1.
        sample = volume_sample(data)
        np.testing.assert_array_equal(sample, data.ravel())
        self.assertFalse(np.shares_memory(data, sample))
        self.assertEqual(compute_clim(sample), (-1., 1.))

    def test_large_volume_is_sampled_in_storage_order_without_full_planes(self):
        data = np.arange(32*40*1024, dtype="f4").reshape(32, 40, 1024)
        vol = SeisVolume("cube", data.transpose(1, 2, 0))
        with patch.object(vol, "take_slice", side_effect=AssertionError("full plane")):
            first = DisplayPipeline.base_sample(vol)
            self.assertIs(first, DisplayPipeline.base_sample(vol))
            self.assertEqual(len(first), VOLUME_BUDGET)
            self.assertFalse(first.flags.writeable)
            np.testing.assert_array_equal(first, volume_sample(data))
            # Two adjacent pages per run (a wrapped run can touch four).
            self.assertLessEqual(len(np.unique(first.astype("i8") // 1024)), 1024)
            self.assertLess(first.min(), data.size//128)
            self.assertGreater(first.max(), data.size*127//128)
        # Non-contiguous storage, e.g. traces interleaved with headers.
        padded = np.pad(data, ((0, 0), (0, 0), (0, 60)))
        np.testing.assert_array_equal(volume_sample(padded[..., :1024]), first)

    def test_packed_lookup_is_byte_exact_on_strided_and_nonfinite_arrays(self):
        data = np.random.default_rng(21).normal(size=(83, 151))
        data[1, :3] = np.nan, -np.inf, np.inf
        for image in (data, data.T, data[::2, ::-2], data.astype(">f4")):
            for palette in ("gray", "seismic", "seismic_r"):
                for gamma in (1., .5, 2.):
                    a = np.asarray(image, dtype="f4")
                    x = (a + 1.5)/3.
                    if gamma != 1.:
                        x = np.power(np.clip(x, 0., 1.), gamma)
                    with np.errstate(invalid="ignore"):
                        idx = np.clip(x * 255., 0, 255).astype("u1")
                    expected = render.lut(palette)[idx]
                    expected[~np.isfinite(a)] = (7, 8, 9, 255)
                    result = render.to_rgba(image, palette, (-1.5, 1.5), gamma, (7, 8, 9, 255))
                    self.assertTrue(result.flags.c_contiguous)
                    np.testing.assert_array_equal(result, expected)
