"""导入时"先选变量、再选轴序"。

两条硬要求：
* 多个变量 → 先问载入哪一个，**问在载入之前**（一次读盘、一次轴序）；
* 只有一个变量 → **不弹框**，直接用它。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PySide6 import QtWidgets
from golden_utils import ensure_app, install, make_window, synthetic_volume

import seisview.main_window as mw
from seisview import dataset_service

ROLES = ["shot", "recv", "time"]


class _FakeChoice:
    """替身：记录被问了几次，并直接给出要选的变量。"""

    constructed = 0
    picks: str | None = None
    accept = True

    def __init__(self, file_name, infos, parent=None) -> None:
        type(self).constructed += 1
        self._infos = list(infos)

    def exec(self) -> int:
        return (QtWidgets.QDialog.DialogCode.Accepted if type(self).accept
                else QtWidgets.QDialog.DialogCode.Rejected)

    def selected(self):
        return next((i for i in self._infos if i.key == type(self).picks), None)


class _FakeIntent:
    choice = "replace"

    def __init__(self, *args, **kwargs) -> None:
        pass

    def exec(self) -> int:
        return 0


class VariableChoiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_app()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_choice = dataset_service.VariableChoiceDialog
        self._old_intent = mw.ImportIntentDialog
        self._old_ask = dataset_service.ask_axis_order
        dataset_service.VariableChoiceDialog = _FakeChoice
        mw.ImportIntentDialog = _FakeIntent
        dataset_service.ask_axis_order = lambda *a, **k: (list(ROLES), False)
        _FakeChoice.constructed = 0
        _FakeChoice.accept = True
        self.win = make_window()
        self.win._error = lambda title, message: None

    def tearDown(self) -> None:
        dataset_service.VariableChoiceDialog = self._old_choice
        mw.ImportIntentDialog = self._old_intent
        dataset_service.ask_axis_order = self._old_ask
        self.win.close()
        self.win.deleteLater()
        QtWidgets.QApplication.processEvents()
        self._tmp.cleanup()

    def _npz(self, name: str, **arrays) -> Path:
        path = Path(self._tmp.name) / name
        np.savez(path, **arrays)
        return path

    # ------------------------------------------------------------ 多变量
    def test_multi_variable_asks_before_loading(self) -> None:
        path = self._npz("multi.npz",
                         first=np.zeros((3, 4, 8), np.float32),
                         second=np.ones((3, 4, 8), np.float32))
        _FakeChoice.picks = "second"

        self.win._import_paths([str(path)])

        self.assertEqual(_FakeChoice.constructed, 1, "多变量文件应该问一次")
        self.assertEqual(len(self.win.datasets), 1)
        self.assertEqual(self.win.datasets[0].key, "second",
                         "载入的应该是选中的那个变量，不是第一个")
        # 左栏高亮要跟实际载入的对上
        self.assertEqual(self.win.table.current_info().key, "second")

    def test_cancel_loads_nothing(self) -> None:
        path = self._npz("multi.npz",
                         first=np.zeros((3, 4, 8), np.float32),
                         second=np.ones((3, 4, 8), np.float32))
        _FakeChoice.accept = False

        self.win._import_paths([str(path)])

        self.assertEqual(_FakeChoice.constructed, 1)
        self.assertEqual(len(self.win.datasets), 0, "取消后不该载入任何数据")

    def test_compare_file_entry_also_asks(self) -> None:
        """"+ 对比"走的 open_source 也要先选变量。"""
        install(self.win, synthetic_volume(shape=(4, 6, 32), name="base"), "base")
        path = self._npz("cmp.npz",
                         first=np.zeros((4, 6, 32), np.float32),
                         second=np.ones((4, 6, 32), np.float32))
        _FakeChoice.picks = "second"

        self.assertTrue(self.win.dataset_service.open_source(str(path), reset=False))
        self.assertEqual(_FakeChoice.constructed, 1)
        self.assertEqual(len(self.win.datasets), 2)
        self.assertEqual(self.win.datasets[1].key, "second")

    def test_batch_import_reviews_all_variables_once(self) -> None:
        """一次审阅多个文件，跳过标量，允许各文件独立选择。"""
        a = self._npz("a.npz", x=np.zeros((4, 6, 32), np.float32),
                      y=np.ones((4, 6, 32), np.float32))
        b = self._npz("b.npz", x=np.zeros((4, 6, 32), np.float32),
                      y=np.ones((4, 6, 32), np.float32))
        from unittest.mock import patch
        from seisview.batch_import import BatchImport

        def review(dialog):
            self.assertEqual(len(dialog.rows), 2)
            dialog.remember.setChecked(False)
            dialog.rows[1].variable.setCurrentIndex(1)
            return 1

        import threading
        from seisview.display_pipeline import DisplayPipeline
        calls = []
        sample = DisplayPipeline.base_sample

        def record(volume):
            calls.append(threading.get_ident())
            return sample(volume)

        with (patch.object(BatchImport, "exec", review),
              patch.object(DisplayPipeline, "base_sample", side_effect=record),
              patch.object(self.win, "_rebuild_slice_panels", wraps=self.win._rebuild_slice_panels) as rebuild):
            self.assertTrue(self.win._import_paths([str(a), str(b)]))
        self.assertEqual(rebuild.call_count, 1)
        self.assertEqual(len(calls), 2)
        self.assertNotIn(threading.get_ident(), calls)

        self.assertEqual(_FakeChoice.constructed, 0)
        self.assertEqual([d.key for d in self.win.datasets], ["x", "y"])
        self.assertEqual(len(self.win.datasets), 2)

    # ------------------------------------------------------------ 单变量
    def test_cancelling_second_read_keeps_workspace(self):
        from unittest.mock import patch
        from seisview.batch_import import BatchImport
        from seisview import tasks
        files = [str(self._npz(f"{i}.npz", x=np.ones((4, 6, 32), np.float32))) for i in range(2)]
        service = self.win.dataset_service
        before = service._source_snapshot()
        read = service.read_volume

        def load(path, *args):
            if path == files[1]:
                raise tasks.Cancelled()
            return read(path, *args)

        with (patch.object(BatchImport, "exec", return_value=1),
              patch.object(service, "read_volume", side_effect=load)):
            self.assertFalse(self.win._import_paths(files))
        self.assertEqual(service._source_snapshot(), before)
        self.assertFalse(self.win.datasets)
        self.assertFalse(self.win._import_busy)
        self.assertIsNone(service.card)

    def test_single_variable_skips_the_dialog(self) -> None:
        path = self._npz("single.npz", only=np.zeros((3, 4, 8), np.float32))

        self.win._import_paths([str(path)])

        self.assertEqual(_FakeChoice.constructed, 0, "只有一个变量时不该弹框")
        self.assertEqual(len(self.win.datasets), 1)
        self.assertEqual(self.win.datasets[0].key, "only")

    def test_command_line_never_asks(self) -> None:
        """命令行启动不弹选变量框（脚本化调用会被卡住）。"""
        path = self._npz("cli.npz", first=np.zeros((3, 4, 8), np.float32),
                         second=np.ones((3, 4, 8), np.float32))

        self.win.open_path(str(path))

        self.assertEqual(_FakeChoice.constructed, 0)
        self.assertEqual(len(self.win.datasets), 1)
        self.assertEqual(self.win.datasets[0].key, "first")


if __name__ == "__main__":
    unittest.main()
