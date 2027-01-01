"""Regression tests on physical values, independent of the viewer."""
from dataclasses import replace
import unittest

import numpy as np

from seisview.field_compare import compare_fields
from seisview.wavefield import (Attribute, Radon, linear_radon, parabolic_radon,
                                hyperbolic_radon, instantaneous)


class FieldComparisonTest(unittest.TestCase):
    def test_radon_sign_and_common_scale_and_refinement(self):
        x = np.random.default_rng(15).normal(size=(112, 10))
        for scan, args in ((linear_radon, (1.5,)), (parabolic_radon, (9, 5.5)),
                           (hyperbolic_radon, ((1500, 4200), 3, 23, (12.5, .002)))):
            with self.subTest(scan=scan.__name__):
                preview = compare_fields(scan(x, *args, preview=21), scan(-2*x, *args, preview=21))
                a = scan(x, *args, seed=preview.reference)
                b = scan(-2*x, *args, seed=preview.target)
                pair = compare_fields(a, b)
                np.testing.assert_allclose(pair.values(2), scan(-3*x, *args).stack, atol=1e-13)
                self.assertEqual(pair.common[1], np.abs(b.stack).max())
                self.assertEqual(pair.scale(0), pair.scale(1))
                self.assertEqual(pair.scale(2), ((-pair.limits[1], pair.limits[1]), "seismic"))
                np.testing.assert_array_equal(pair.values(2), -compare_fields(b, a).values(2))

    def test_phase_wrap_at_seam_and_half_turn(self):
        a = Attribute("phase", np.array([[179., -179., -90., 180., np.nan]]), 0, .01, (-180., 180.))
        b = replace(a, values=np.array([[-179., 179., 90., -180., 90.]]))
        pair = compare_fields(a, b)
        self.assertTrue(pair.phase)
        np.testing.assert_allclose(pair.delta.values, [[2., -2., 180., 0., np.nan]])
        np.testing.assert_allclose(pair.delta.values, -compare_fields(b, a).delta.values)
        self.assertEqual(pair.delta.missing_traces, 1)
        self.assertEqual(pair.scale(1), ((-180., 180.), "phase"))
        self.assertEqual(pair.scale(2), ((-180., 180.), "phase_delta"))

    def test_half_turn_colors_join_without_changing_the_sign_of_the_result(self):
        from seisview import render
        a = Attribute("phase", np.array([[120., -120., 0., 0., 0., 0., 0.]]), 0, .01, (-180., 180.))
        b = replace(a, values=np.array([[-60., 60., -179.99, 179.99, 0., -90., 90.]]))
        pair = compare_fields(a, b)
        limits, palette = pair.scale(2)
        colors = render.to_rgba(pair.values(2), palette, limits)[0, :, :3].astype(int)
        np.testing.assert_array_equal(colors[0], colors[1])
        np.testing.assert_allclose(colors[2], colors[3], atol=5)
        self.assertGreater(colors[4].min(), 245)
        self.assertGreater(colors[5, 2], colors[5, 0])
        self.assertGreater(colors[6, 0], colors[6, 2])
        np.testing.assert_array_equal(pair.values(2)[0, :2], [-180., 180.])

    def test_complete_analytic_traces_share_masks_and_units(self):
        t = np.arange(500)*.002
        a = np.column_stack([np.cos(2*np.pi*25*t)]*3)
        b = np.column_stack([2*np.cos(2*np.pi*35*t)]*3)
        a[0, 1], b[-1, 2] = np.nan, np.nan
        for kind, expected in (("frequency", 10.), ("envelope", 1.)):
            pair = compare_fields(*(instantaneous(x, (25, 450), kind, .002) for x in (a, b)))
            np.testing.assert_allclose(pair.delta.values[:, 0], expected, atol=1e-10)
            self.assertTrue(np.isnan(pair.delta.values[:, 1:]).all())
            self.assertEqual(pair.delta.missing_traces, 2)
            self.assertEqual(pair.common[1], pair.target.levels[1])
            self.assertTrue(np.isfinite(pair.target.values[:, 1]).all())

    def test_empty_intersection_mismatched_grid_and_invalid_values(self):
        a = Attribute("frequency", np.array([[1., np.nan]]), 0, .01, (-1., 1.))
        with self.assertRaisesRegex(ValueError, "共同有效"):
            compare_fields(a, replace(a, values=np.array([[np.nan, 2.]])))
        with self.assertRaisesRegex(ValueError, "网格"):
            compare_fields(a, replace(a, floor=.05))
        row = Radon(np.arange(2), np.ones((8, 2)))
        with self.assertRaisesRegex(ValueError, "网格"):
            compare_fields(row, replace(row, slopes=row.slopes*2))
        with self.assertRaisesRegex(ValueError, "无效"):
            compare_fields(row, replace(row, stack=row.stack*np.nan))
        with self.assertRaisesRegex(ValueError, "范围"):
            compare_fields(replace(row, stack=row.stack*1e308), replace(row, stack=row.stack*-1e308))

    def test_zero_and_cancel(self):
        field = linear_radon(np.zeros((8, 2)), 1)
        pair = compare_fields(field, field)
        np.testing.assert_array_equal(pair.values(2), 0.)
        self.assertGreater(pair.limits[1], 0.)

        def stop():
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            compare_fields(field, field, stop)
