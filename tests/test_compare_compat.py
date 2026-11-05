"""对比相容性判定：三维 + 二维剖面、二维 + 单道这类**不同维度**的对比。

纯函数测试，不需要 QApplication —— 判定只算形状，不读数据。
"""

from __future__ import annotations

import unittest

import numpy as np

from seisview.volume import (SeisVolume, can_render_face, compare_plan,
                             compare_refusal, compare_summary, face_shape,
                             volume_rank)


def _vol(shape, name="v", **kw) -> SeisVolume:
    return SeisVolume(name=name, data=np.zeros(shape, np.float32), **kw)


class CompareCompatTest(unittest.TestCase):
    # ------------------------------------------------------------ 维度
    def test_rank(self) -> None:
        self.assertEqual(volume_rank(_vol((1, 1, 32))), 0)      # 单道
        self.assertEqual(volume_rank(_vol((1, 8, 32))), 1)      # 二维剖面
        self.assertEqual(volume_rank(_vol((6, 8, 32))), 2)      # 三维

    def test_face_shape_matches_take_slice(self) -> None:
        """面形状必须与实际切出来的数组一致，否则"能不能并排"就判错了。"""
        vol = _vol((6, 8, 32))
        for mode in ("shot", "recv", "time"):
            self.assertEqual(face_shape(vol, mode),
                             vol.take_slice(mode, 0).shape, mode)

    def test_only_real_faces_count(self) -> None:
        """二维数据切得出 (T,1)／(1,R)，但那只是一列/一行，不是能并排的剖面。"""
        two_d = _vol((1, 8, 32))
        self.assertTrue(can_render_face(two_d, "shot"))
        self.assertFalse(can_render_face(two_d, "recv"))
        self.assertFalse(can_render_face(two_d, "time"))
        one_d = _vol((1, 1, 32))
        for mode in ("shot", "recv", "time"):
            self.assertFalse(can_render_face(one_d, mode), mode)

    # ------------------------------------------------------------ 组合
    def test_3d_with_2d_section(self) -> None:
        """三维 + 二维剖面：只剩共炮点可并排。"""
        plan = compare_plan([_vol((6, 8, 32)), _vol((1, 8, 32))])
        self.assertEqual(plan.modes, ("shot",))
        self.assertEqual(plan.render["shot"], (0, 1))
        self.assertEqual(plan.comparable_modes, ("shot",))
        self.assertTrue(plan.ok)
        self.assertTrue(plan.trace_ok)

    def test_2d_with_trace(self) -> None:
        """二维 + 单道：二维那块仍然出剖面，对比只发生在波形上。"""
        plan = compare_plan([_vol((1, 8, 32)), _vol((1, 1, 32))])
        self.assertEqual(plan.modes, ("shot",))
        self.assertEqual(plan.render["shot"], (0,))       # 只有二维那份出剖面
        self.assertEqual(plan.comparable_modes, ())
        self.assertTrue(plan.ok)                          # 但能叠波形

    def test_same_shape_keeps_all_faces(self) -> None:
        plan = compare_plan([_vol((6, 8, 32)), _vol((6, 8, 32))])
        self.assertEqual(plan.modes, ("shot", "recv", "time"))
        self.assertEqual(plan.comparable_modes, ("shot", "recv", "time"))

    def test_different_3d_shapes_degrade_to_trace(self) -> None:
        """两份三维但各轴长度都不同：并排不了，只剩波形对比。"""
        plan = compare_plan([_vol((6, 8, 32)), _vol((4, 5, 32))])
        self.assertEqual(plan.comparable_modes, ())
        self.assertTrue(plan.trace_ok)
        self.assertTrue(plan.ok)

    def test_face_count_mismatch_is_not_comparable(self) -> None:
        """道数不同（72 vs 60）时不能并排，但同采样点数还能叠波形。"""
        plan = compare_plan([_vol((6, 8, 32)), _vol((1, 5, 32))])
        self.assertEqual(plan.comparable_modes, ())
        self.assertTrue(plan.trace_ok)

    def test_trace_length_mismatch_refuses_compare(self) -> None:
        """连时间轴都不一样长 —— 波形叠不了、剖面也并排不了，只能替换。"""
        plan = compare_plan([_vol((6, 8, 32)), _vol((1, 1, 16))])
        self.assertFalse(plan.ok)
        self.assertFalse(plan.trace_ok)

    # ------------------------------------------------------------ 三份混合
    def test_three_way_3d_2d_trace(self) -> None:
        """3D + 2D + 1D：两块剖面并排、三条波形，模式只剩共炮点。

        这是最容易出问题的一组：一维道出不了任何面，若把"能不能并排"写成
        "**所有**数据都能出这个面"，三个模式会一起落空，退化成三面全开 ——
        切到共检波点时二维那块就凭空消失了。
        """
        plan = compare_plan([_vol((6, 8, 32)), _vol((1, 8, 32)), _vol((1, 1, 32))])
        self.assertEqual(plan.modes, ("shot",))
        self.assertEqual(plan.render["shot"], (0, 1))
        self.assertEqual(plan.comparable_modes, ("shot",))
        self.assertTrue(plan.trace_ok)
        self.assertTrue(plan.ok)

    def test_three_sections_side_by_side(self) -> None:
        """三维 + 两张二维剖面：三块并排。"""
        plan = compare_plan([_vol((6, 8, 32)), _vol((1, 8, 32)), _vol((1, 8, 32))])
        self.assertEqual(plan.modes, ("shot",))
        self.assertEqual(plan.render["shot"], (0, 1, 2))

    def test_odd_section_drops_out_of_slices_but_keeps_trace(self) -> None:
        """三份里夹一份道数不同的：它不进剖面区（形状对不上），但仍叠波形。"""
        plan = compare_plan([_vol((6, 8, 32)), _vol((1, 8, 32)), _vol((1, 5, 32))])
        self.assertEqual(plan.modes, ("shot",))          # 前两份照样能并排
        self.assertEqual(plan.render["shot"], (0, 1))
        self.assertTrue(plan.trace_ok)
        self.assertTrue(plan.ok)

    def test_third_trace_with_different_length_refused(self) -> None:
        """第三份既出不了面、时间轴又不同长 → 它无处可去，整套拒绝。"""
        vols = [_vol((6, 8, 32)), _vol((1, 8, 32)), _vol((1, 1, 16))]
        plan = compare_plan(vols)
        self.assertFalse(plan.usable)
        self.assertFalse(plan.ok)
        self.assertIn("采样点数", compare_refusal(vols))

    def test_traces_only_group(self) -> None:
        """三条一维道：没有剖面，但能叠三条波形。"""
        plan = compare_plan([_vol((1, 1, 32)), _vol((1, 1, 32)), _vol((1, 1, 32))])
        self.assertEqual(plan.modes, ())
        self.assertTrue(plan.trace_ok)
        self.assertTrue(plan.ok)

    # ------------------------------------------------------------ 物理标尺
    def test_dt_and_dx_differences_do_not_block(self) -> None:
        """采样间隔 / 道间距不同不影响判定：点数一致即可并排（坐标轴按基准标注）。"""
        a = SeisVolume("a", np.zeros((6, 8, 32), np.float32), dt=0.001, dx=12.5)
        b = SeisVolume("b", np.zeros((1, 8, 32), np.float32), dt=0.002, dx=25.0)
        plan = compare_plan([a, b])
        self.assertTrue(plan.ok)
        self.assertEqual(plan.comparable_modes, ("shot",))

    # ------------------------------------------------------------ 文案
    def test_summary_text(self) -> None:
        self.assertIn("共炮点", compare_summary(
            compare_plan([_vol((6, 8, 32)), _vol((1, 8, 32))]), 2))
        self.assertIn("波形", compare_summary(
            compare_plan([_vol((1, 8, 32)), _vol((1, 1, 32))]), 2))


if __name__ == "__main__":
    unittest.main()
