"""MATLAB 脚本导出：生成的 .m 文本与 .mat 变量。

纯函数测试，不需要 Qt —— 只检查"交给 MATLAB 的东西对不对"：
脚本能对着 .mat 里的变量画图、中文字体会切换、图例句柄不串、坐标方向正确。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from seisview import matlab_export as me
from seisview.figure_options import ExportFigureOptions


def _slice_spec(language="zh") -> me.MatlabSpec:
    img = np.linspace(-1, 1, 12 * 4, dtype=np.float32).reshape(12, 4)
    zh = language == "zh"
    return me.MatlabSpec(
        kind="slice",
        options=ExportFigureOptions(language=language, title="共炮点 12"),
        xlabel="检波器 R (m)" if zh else "Receiver R (m)",
        ylabel="时间 T (s)" if zh else "Time T (s)",
        title="共炮点 12" if zh else "Shot 12",
        x=np.linspace(0, 90, 4), y=np.linspace(0, 0.6, 12),
        data=img, clim=(-1.0, 1.0),
        colorbar_label=("振幅" if zh else "Amplitude"),
        cmap=np.linspace(0, 1, 256 * 3).reshape(256, 3))


class MatlabScriptTest(unittest.TestCase):
    def test_slice_script_drives_the_mat_variables(self):
        text = me.script_text(_slice_spec(), "shot.mat")
        for piece in ("S = load('shot.mat');", "imagesc(ax, S.x, S.y, S.data)",
                      "colormap(ax, S.cmap)", "caxis(ax,", "colorbar(ax",
                      "set(ax, 'YDir','reverse')",      # 时间向下
                      "xlabel(ax, '检波器 R (m)'", "ylabel(ax, '时间 T (s)'",
                      "title(ax, '共炮点 12'",
                      "% savefig(fig, 'shot.fig');"):
            self.assertIn(piece, text, piece)

    def test_mat_payload_matches_script_names(self):
        spec = _slice_spec()
        data = me.mat_payload(spec)
        self.assertEqual(set(data), {"x", "y", "data", "cmap"})
        self.assertEqual(data["data"].shape, (12, 4))     # 行=纵轴
        self.assertEqual(data["cmap"].shape, (256, 3))
        self.assertEqual(data["x"].size, 4)
        self.assertEqual(data["y"].size, 12)

    def test_cjk_labels_switch_font(self):
        """中文图注必须换中文字体，否则 MATLAB 会画成一排方块。"""
        self.assertIn("FONT = 'Microsoft YaHei';",
                      me.script_text(_slice_spec("zh"), "a.mat"))
        self.assertIn("FONT = 'Arial';",
                      me.script_text(_slice_spec("en"), "a.mat"))

    def test_quote_escaping(self):
        spec = _slice_spec()
        spec.title = "it's a shot"
        self.assertIn("'it''s a shot'", me.script_text(spec, "a.mat"))

    def test_wiggle_legend_uses_explicit_handles(self):
        """图例必须给句柄：按创建顺序取会抓错对象（前几道波形）。"""
        spec = me.MatlabSpec(
            kind="wiggle", options=ExportFigureOptions(title=""),
            xlabel="R", ylabel="T",
            x=np.array([0.0, 90.0]), y=np.linspace(0, 0.6, 12),
            curves=[(np.linspace(0, 90, 12), np.linspace(0, .6, 12), "#111827", "solid"),
                    (np.linspace(0, 90, 12), np.linspace(0, .6, 12), "#D62828", "dash")],
            legend_items=[("#111827", "solid", "数据 1"),
                          ("#D62828", "dash", "数据 2")])
        text = me.script_text(spec, "w.mat")
        self.assertIn("legend(ax, [h1 h2], {'数据 1', '数据 2'}", text)
        # 代表线要在 hold on 期间、且在波形之前创建
        self.assertLess(text.index("h1 = plot"), text.index("hold(ax, 'off')"))
        self.assertLess(text.index("h1 = plot"), text.index("S.X(:,1)"))
        # 代表线带上线型，图例里的红线才是虚线
        self.assertIn("'LineStyle','--'", text)
        self.assertIn("S.X(:,2)", text)

    def test_trace_script_plots_each_column(self):
        spec = me.MatlabSpec(
            kind="trace", options=ExportFigureOptions(),
            xlabel="时间 T (s)", ylabel="振幅",
            t=np.linspace(0, 0.6, 50),
            amps=np.zeros((50, 2), np.float32),
            trace_styles=[("#111827", "solid", "数据 1"),
                          ("#D62828", "dash", "数据 2")],
            t_range=(0.1, 0.5))
        text = me.script_text(spec, "t.mat")
        self.assertIn("S.amps(:,1)", text)
        self.assertIn("S.amps(:,2)", text)
        self.assertIn("xlim(ax, [0.1 0.5]);", text)

    def test_write_creates_m_and_mat(self):
        spec = _slice_spec()
        with tempfile.TemporaryDirectory() as tmp:
            made = me.write(spec, Path(tmp) / "fig.m")
            self.assertEqual([Path(p).name for p in made],
                             ["fig.m", "fig_data.mat"])
            for p in made:
                self.assertTrue(Path(p).exists())
            from scipy.io import loadmat
            loaded = loadmat(made[1])
            for key in ("x", "y", "data", "cmap"):
                self.assertIn(key, loaded)

    def test_extension_is_forced_to_m(self):
        spec = _slice_spec()
        with tempfile.TemporaryDirectory() as tmp:
            made = me.write(spec, Path(tmp) / "fig.txt")
            self.assertTrue(made[0].endswith(".m"))
            self.assertTrue(made[1].endswith("_data.mat"))


if __name__ == "__main__":
    unittest.main()
