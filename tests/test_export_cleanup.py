"""导出失败时必须"要么完整、要么没有"：半成品文件比没有更糟。

用户看一眼文件夹以为导出成功了，拿去插论文才发现图是坏的 —— 以前正是这个行为
（异常往上抛，写了一半的文件留在原地）。
"""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PySide6 import QtWidgets
from golden_utils import ensure_app, install, make_window, synthetic_volume

from seisview import export as exporter, matlab_export, view2d
from seisview.figure_options import ExportFigureOptions


class _Dlg:
    """够用的假对话框（导出服务只读这几个方法）。"""

    def __init__(self, path: str) -> None:
        self._p = path

    def content(self) -> str:
        return "slice_image"

    def fmt(self) -> str:
        return "png"

    def path(self) -> str:
        return self._p

    def dataset_scope(self) -> str:
        return "active"

    def figure_options(self) -> ExportFigureOptions:
        return ExportFigureOptions()

    def line_styles(self) -> list:
        return [("#111827", "solid")]

    def time_range(self):
        return None


class ExportCleanupTest(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ensure_app()
        # 失败会写 warning 日志（这是设计），测试里别刷到 stderr
        logging.getLogger("seisview.export").addHandler(logging.NullHandler())
        logging.getLogger("seisview.export").propagate = False
        self.win = make_window()
        install(self.win, synthetic_volume(shape=(4, 6, 32), name="v"), "v")

    def tearDown(self) -> None:
        self.win.close()
        self.win.deleteLater()
        QtWidgets.QApplication.processEvents()

    def test_partial_png_is_removed_and_errors_are_aggregated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "fig.png"
            original = view2d.export_figure

            def boom(plot, path, fmt, options=None):
                Path(path).write_bytes(b"half-written")   # 先制造半成品
                raise RuntimeError("渲染到一半失败")

            view2d.export_figure = boom
            try:
                with self.assertRaises(exporter.ExportError) as ctx:
                    self.win.export_service.export_slice_figures(
                        _Dlg(str(out)), lambda frac, text: None, None)
            finally:
                view2d.export_figure = original

            self.assertFalse(out.exists(), "半成品文件必须被删掉")
            self.assertIn("导出失败", str(ctx.exception))

    def test_successful_export_still_works(self) -> None:
        """别把正常路径也误伤了。"""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "fig.png"
            made = self.win.export_service.export_slice_figures(
                _Dlg(str(out)), lambda frac, text: None, None)
            self.assertEqual(len(made), 1)
            self.assertTrue(Path(made[0]).exists())
            self.assertGreater(Path(made[0]).stat().st_size, 0)

    def test_matlab_write_removes_half_written_pair(self) -> None:
        """只能写出 .m、写不出 .mat 时，这对文件要一起删掉。"""
        import scipy.io

        spec = matlab_export.MatlabSpec(
            kind="slice", x=np.arange(3.0), y=np.arange(2.0),
            data=np.zeros((2, 3), np.float32),
            cmap=np.zeros((4, 3), np.float64))
        with tempfile.TemporaryDirectory() as tmp:
            original = scipy.io.savemat

            def fail(*args, **kwargs):
                raise OSError("磁盘满了")

            scipy.io.savemat = fail
            try:
                with self.assertRaises(OSError):
                    matlab_export.write(spec, Path(tmp) / "fig.m")
            finally:
                scipy.io.savemat = original
            self.assertEqual(list(Path(tmp).iterdir()), [], "半成品应被清空")


if __name__ == "__main__":
    unittest.main()
