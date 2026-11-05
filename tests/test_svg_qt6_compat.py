"""Qt 6.10+ 的 SVG 输出格式与 pyqtgraph 0.14 的兼容垫片。

CI 上（PySide6 6.12）首次暴露：QSvgGenerator 写出 ``M 10 20 L 30 40`` /
``matrix(1 0 0 1 0 0)``，pyqtgraph 的 correctCoordinates 按逗号解析直接抛
ValueError。这里模拟新版 DOM 验证垫片，同时保证旧版格式逐字节不变。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from xml.dom import minidom

import numpy as np

from golden_utils import ensure_app
from seisview import view2d
from seisview.figure_options import ExportFigureOptions


class SvgQt6CompatTest(unittest.TestCase):
    def test_space_separated_path_is_normalized(self) -> None:
        self.assertEqual(view2d._svg_pairs("M 10 20 L 30 40"),
                         "M10,20 L30,40")
        self.assertEqual(view2d._svg_pairs("10 20 30 40"), "10,20 30,40")
        self.assertEqual(view2d._svg_pairs("M10-20L30-40"),
                         "M10,-20 L30,-40")

    def test_old_comma_format_is_unchanged(self) -> None:
        self.assertEqual(view2d._svg_pairs("M10,20 L30,40"),
                         "M10,20 L30,40")
        self.assertEqual(view2d._svg_pairs("10,20 30,40"), "10,20 30,40")

    def test_close_path_becomes_explicit_line(self) -> None:
        self.assertEqual(view2d._svg_pairs("M 10 20 L 30 40 Z"),
                         "M10,20 L30,40 L10,20")

    def test_unsupported_syntax_is_left_alone(self) -> None:
        self.assertIsNone(view2d._svg_pairs(""))
        self.assertIsNone(view2d._svg_pairs("H 10"))   # 单参数指令
        self.assertIsNone(view2d._svg_pairs("M 10 20 A 1 2 3 4 5 6"))

    def test_matrix_with_spaces_is_normalized(self) -> None:
        self.assertEqual(view2d._svg_matrix("matrix(1 0 0 1 0 0)"),
                         "matrix(1,0,0,1,0,0)")
        self.assertIsNone(view2d._svg_matrix("matrix(1,0,0,1,0,0)"))
        self.assertIsNone(view2d._svg_matrix("translate(1 2)"))

    def test_patched_correct_coordinates_handles_qt6_dom(self) -> None:
        """把 Qt 6.12 风格的 DOM 直接喂给 pyqtgraph，不能再抛 ValueError。"""
        import importlib
        svgmod = importlib.import_module("pyqtgraph.exporters.SVGExporter")

        view2d._patch_svg_exporter_for_qt6()
        doc = minidom.parseString(
            '<svg><g transform="matrix(1 0 0 1 0 0)">'
            '<path d="M 10 20 L 30 40"/>'
            '<polyline points="10 20 30 40"/>'
            '</g></svg>')

        class _Item:
            def boundingRect(self):
                from PySide6 import QtCore
                return QtCore.QRectF(0, 0, 100, 100)

        # 不抛异常即为通过：旧版 pyqtgraph 会在 path 解析处 ValueError
        svgmod.correctCoordinates(doc.documentElement, [], _Item(), {})
        path = doc.getElementsByTagName("path")[0].getAttribute("d")
        self.assertTrue(path.startswith("M"))
        self.assertEqual(doc.getElementsByTagName("g")[0].getAttribute("transform"), "")
        # 重复装垫片不会套娃
        patched = svgmod.correctCoordinates
        view2d._patch_svg_exporter_for_qt6()
        self.assertIs(svgmod.correctCoordinates, patched)

    def test_real_svg_export_still_writes_physical_mm(self) -> None:
        """垫片装上后，本机 Qt 6.6 的真实导出仍然正常。"""
        ensure_app()
        img = np.zeros((8, 8), dtype="float32")
        opt = ExportFigureOptions(width_mm=90, height_mm=60, dpi=150)
        plot = view2d.build_slice_figure(
            img, (0.0, 8.0, 0.0, 8.0), "seismic", (-1.0, 1.0),
            "R (m)", "T (s)", options=opt, out_fmt="svg", title="demo")
        fd, path = tempfile.mkstemp(suffix=".svg")
        os.close(fd)
        try:
            view2d.export_figure(plot, path, "svg", opt)
            with open(path, encoding="utf-8") as fh:
                text = fh.read(600)
            self.assertIn('width="90mm"', text)
            self.assertIn('height="60mm"', text)
        finally:
            plot.close()
            try:
                os.remove(path)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
