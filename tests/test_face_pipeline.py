"""A2：二维剖面与三维贴图必须走同一条 AGC / 抽稀 / 上色链。"""

from __future__ import annotations

import unittest

import numpy as np

from seisview import render
from seisview.volume import (SeisVolume, agc, compute_clim, decimate,
                             display_face, shared_clim)


def _volume(ns=5, nr=9, nt=37, scale=1.0, seed=7) -> SeisVolume:
    rng = np.random.default_rng(seed)
    data = (rng.standard_normal((ns, nr, nt)) * scale).astype(np.float32)
    # 放几个坏点，确认坏点不会被 AGC 扩散
    data[0, 0, 0] = np.nan
    data[1, 2, 3] = np.inf
    return SeisVolume(name="t", data=data)


class FacePipelineTest(unittest.TestCase):
    def test_agc_preserves_faint_arrivals_and_excludes_missing_samples(self):
        traces = np.full((1024, 5), 1e-3, dtype=np.float32)
        traces[:100] = 1
        traces[502:512, 1] = np.nan
        traces[0, 2] = 1e30
        traces[101:, 2] = -1e-30
        traces[:, 3] = np.inf
        traces[:, 4] = 0
        for window in (11, 51, 101, 201):
            result = agc(traces, window)
            np.testing.assert_array_equal(result[512], [1, 1, -1, np.nan, 0])
            np.testing.assert_array_equal(np.isnan(result), ~np.isfinite(traces))
        traces[:100] = 1e-3
        self.assertEqual(agc(traces, 0)[512, 1], 1.)

    def test_agc_matches_independent_direct_rms_at_edges_and_between_blocks(self):
        data = np.random.default_rng(42).normal(size=(67, 5)).astype("f4")
        data[::7, 1] = np.nan
        data[-1, 0] = -np.inf
        cleaned = np.where(np.isfinite(data), data, np.nan).astype("f8")
        for width in (3, 11, 51, 101):
            pad = width // 2
            padded = np.pad(cleaned, ((pad, pad), (0, 0)), mode="edge")
            windows = np.lib.stride_tricks.sliding_window_view(padded, width, axis=0)
            expected = cleaned/np.sqrt(np.nanmean(windows**2, axis=-1))
            for result in (agc(data, width), agc(data.T, width, 1).T):
                np.testing.assert_allclose(result, expected, rtol=1e-6, equal_nan=True)

    def test_agc_uses_original_time_samples(self):
        vol = _volume()
        expected = decimate(agc(vol.take_slice("shot", 1), 7, axis=0),
                            max_cols=6, max_rows=6)
        got = display_face(vol, "shot", 1, max_side=6, agc_window=7)
        np.testing.assert_array_equal(got, expected)

    def test_time_slice_ignores_agc(self):
        vol = _volume()
        off = display_face(vol, "time", 3, max_side=6)
        on = display_face(vol, "time", 3, max_side=6, agc_window=101)
        np.testing.assert_array_equal(off, on)

    def test_even_window_is_rejected(self):
        vol = _volume()
        with self.assertRaises(AssertionError):
            display_face(vol, "shot", 0, agc_window=10)

    def test_direction_transform_is_lossless(self):
        vol = _volume()
        for mode, index in (("shot", 1), ("recv", 2), ("time", 3)):
            img = display_face(vol, mode, index, max_side=8, agc_window=5)
            clim = compute_clim(img, "p98")
            rgba = render.to_rgba(img, "seismic", clim)
            tex = render.face_texture(render.face_orientation(img, mode),
                                      "seismic", clim)
            # face_texture 返回 (x, y, 4)，像素轴必须显式换回来（不能用 .T 反转通道轴）
            oriented = tex if mode == "time" else tex[:, ::-1]
            back = oriented.transpose(1, 0, 2)
            self.assertEqual(back.shape, rgba.shape)
            np.testing.assert_array_equal(back, rgba)

    def test_shared_clim_uses_one_window(self):
        a = _volume(scale=1.0, seed=1)
        b = _volume(scale=20.0, seed=2)
        ia = display_face(a, "shot", 1)
        ib = display_face(b, "shot", 1)
        lo, hi = shared_clim([ia, ib], "auto")
        self.assertLess(lo, hi)
        # 两份数据必须落在同一个窗口里，否则对比时“哪份更强”没有意义
        self.assertGreater(hi, float(np.percentile(np.abs(ib), 50)))
        np.testing.assert_allclose(shared_clim([ia, ib], "auto"),
                                   shared_clim([ib, ia], "auto"))


class ClimModeTest(unittest.TestCase):
    """色标口径：自动 = max(8×MAD, P99)，分位 = Pq(|x|)，手动 = 0 中心 ± 半宽。"""

    def test_auto_is_eight_sigma_for_gaussian(self):
        rng = np.random.default_rng(0)
        arr = rng.standard_normal(200_000).astype(np.float32)
        med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - med)))
        lo, hi = compute_clim(arr, "auto")
        self.assertAlmostEqual(0.5 * (hi - lo), 1.4826 * mad * 8.0, places=4)
        self.assertAlmostEqual(0.5 * (hi + lo), med, places=5)

    def test_auto_falls_back_to_p99_on_heavy_tail(self):
        arr = np.zeros(10_000, np.float32)
        arr[::50] = 1000.0                 # 2% 强振幅，MAD 为零
        lo, hi = compute_clim(arr, "auto")
        self.assertAlmostEqual(0.5 * (hi - lo), 1000.0)
        self.assertAlmostEqual(0.5 * (hi + lo), 0.0)

    def test_percentile_modes_use_absolute_quantile(self):
        rng = np.random.default_rng(1)
        arr = rng.standard_normal(20_000).astype(np.float32)
        med = float(np.median(arr))
        for mode, q in (("p95", 95.0), ("p98", 98.0), ("p99", 99.0)):
            want = float(np.percentile(np.abs(arr), q))
            lo, hi = compute_clim(arr, mode)
            self.assertAlmostEqual(hi - med, want, places=4, msg=mode)
            self.assertAlmostEqual(lo, med - want, places=4, msg=mode)

    def test_manual_is_zero_centered_half_width(self):
        # 数据最大幅值是 100，手动值 2.5 只表示窗口 [-2.5, +2.5]
        arr = np.full(100, 100.0, np.float32)
        self.assertEqual(compute_clim(arr, "manual", 2.5), (-2.5, 2.5))


if __name__ == "__main__":
    unittest.main()
