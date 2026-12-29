"""File identity, member controls and atomic multi-variable import."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import savemat

from golden_utils import ensure_app, make_window
from PySide6 import QtCore, QtTest
from seisview import loaders, session
from seisview.batch_import import BatchImport
from seisview.widgets import VariableChoiceDialog


class VariableGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        w = self.w = make_window()
        w._view3d_failed = True
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        self.arrays = {key: np.full((4, 6, 32), index+1, np.float32)
                       for index, key in enumerate("xyzpq")}
        for name, func in (("a.npz", lambda p, a: np.savez(p, **a)), ("b.mat", savemat)):
            func(str(self.folder / name), self.arrays)
        for name, value in (("seisview.dataset_service.ask_axis_order", (["shot", "recv", "time"], False)),
                            ("seisview.loaders.get_axis_memory", None)):
            p = patch(name, return_value=value)
            self.addCleanup(p.stop)
            mock = p.start()
            if name.endswith("ask_axis_order"):
                self.ask = mock
        p = patch.object(w, "_error", side_effect=lambda *args: self.fail(str(args)))
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def select(dialog, rows, share=True):
        dialog.table.clearSelection()
        for r in rows:
            cell = dialog.table.visualItemRect(dialog.table.item(r, 0))
            QtTest.QTest.mouseClick(dialog.table.viewport(), QtCore.Qt.LeftButton,
                                    pos=QtCore.QPoint(cell.left()+10, cell.center().y()))
        dialog.same_axes.setChecked(share)
        return dialog.DialogCode.Accepted

    def test_mat_same_shape_and_sidebar(self):
        path = str(self.folder / "b.mat")
        w = self.w
        with patch.object(VariableChoiceDialog, "exec", lambda d: self.select(d, [0, 2])):
            self.assertTrue(w._import_paths([path]))
        self.assertEqual(self.ask.call_count, 1)
        self.assertEqual([d.display_name for d in w.datasets], ["x", "z"])
        QtTest.QTest.qWait(160)
        self.assertTrue(w.table.isColumnHidden(2))
        self.assertFalse(w.table.isColumnHidden(1))
        self.assertEqual(w.table.horizontalScrollBar().maximum(), 0)
        self.assertGreaterEqual(w.table.columnWidth(0), w.table.viewport().width()//2-1)
        for d in w.datasets:
            np.testing.assert_array_equal(d.vol.slice_view("shot", 0), self.arrays[d.key][0].T)
        w.table.select_key("y")
        self.assertTrue(w.btn_variable_compare.isEnabled())
        w.btn_variable_compare.click()
        self.assertEqual([d.key for d in w.datasets], ["x", "z", "y"])
        w.table.select_key("x")
        self.assertEqual(w.btn_variable_compare.text(), "＋ 对比")
        self.assertFalse(w.btn_variable_compare.isEnabled())
        w.table.itemDoubleClicked.emit(w.table.item(w.table.currentRow(), 0))
        self.assertEqual(w.active, 0)
        w.table.select_key("p")
        w.btn_load.click()
        self.assertEqual([d.key for d in w.datasets], ["p", "z", "y"])
        with patch.object(VariableChoiceDialog, "exec", lambda d: self.select(d, [0, 1, 2])):
            self.assertTrue(w._import_paths([path]))
        self.assertEqual([d.key for d in w.datasets], ["p", "z", "y", "x"])
        w.table.select_key("q")
        self.assertFalse(w.btn_variable_compare.isEnabled())
        self.assertTrue(w.btn_load.isEnabled())

    def test_npz_unshared_cancel_or_fail_rolls_back(self):
        path = str(self.folder / "a.npz")
        w = self.w
        self.ask.side_effect = [(["shot", "recv", "time"], False), None]
        with patch.object(VariableChoiceDialog, "exec", lambda d: self.select(d, [0, 1], False)):
            self.assertFalse(w._import_paths([path]))
        self.assertEqual(self.ask.call_count, 2)
        self.assertFalse(w.datasets)
        self.ask.side_effect = None
        with patch.object(VariableChoiceDialog, "exec", lambda d: self.select(d, [0, 1])):
            build = w._build_variable_vol
            with patch.object(w, "_build_variable_vol", side_effect=lambda p, k, i: None if k == "y" else build(p,k,i)):
                self.assertFalse(w._import_paths([path]))
            self.assertFalse(w.datasets)
            self.assertFalse(w.src_path)
            self.assertTrue(w._import_paths([path]))
            self.assertTrue(w._import_paths([path]))
        self.assertEqual([d.key for d in w.datasets], ["x", "y"])
        self.assertEqual(w.active, 0)

    def test_capacity_and_keyboard_range(self):
        path = str(self.folder / "a.npz")
        dlg = VariableChoiceDialog("a.npz", loaders.list_variables(path), self.w)
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        dlg.show()
        self.assertFalse(dlg.table.isColumnHidden(2))
        dlg.table.selectAll()
        self.assertFalse(dlg.go.isEnabled())
        dlg.table.selectRow(0)
        QtTest.QTest.keyClick(dlg.table, QtCore.Qt.Key_Down, QtCore.Qt.ShiftModifier)
        self.assertEqual([i.key for i in dlg.selected()], ["x", "y"])
        self.assertTrue(dlg.go.isEnabled())

    def test_combined_mat_npz_batch(self):
        paths = [str(self.folder / name) for name in ("b.mat", "a.npz")]
        def review(d):
            d.remember.setChecked(False)
            d.rows[0].change.click()
            d.rows[1].change.click()
            self.assertEqual(len(d.rows), 4)
            self.assertFalse(d.rows[0].change.isEnabled())
            d.rows[2].variable.setCurrentIndex(0)
            self.assertFalse(d.submit.isEnabled())
            d.rows[2].change.click()
            self.assertTrue(d.submit.isEnabled())
            d.rows[0].change.click()
            self.assertTrue(d.submit.isEnabled())
            return 1

        with patch.object(BatchImport, "exec", review):
            self.assertTrue(self.w._import_paths(paths))
        self.assertEqual([(Path(ds.path).suffix, ds.key) for ds in self.w.datasets],
                         [(".mat", "x"), (".npz", "x"), (".mat", "y"), (".npz", "y")])
        self.assertEqual(len(set(ds.display_name for ds in self.w.datasets)), 4)

    def test_recent_history_by_file_and_real_open_order(self):
        w = self.w
        w._settings = QtCore.QSettings(str(self.folder/"test.ini"), QtCore.QSettings.IniFormat)
        for p in ("a.npz", "b.mat"):
            with patch.object(VariableChoiceDialog, "exec", lambda d: self.select(d, [0, 1])):
                self.assertTrue(w._import_paths([str(self.folder/p)]))
            w._merge_recent([session.Entry(path=ds.path, key=ds.key) for ds in w.datasets])
        items = w._recent_entries()
        self.assertEqual([len(g) for g in session.recent_groups(items)], [2, 2])
        self.assertEqual(Path(items[0].path).name, "b.mat")
        w.datasets.reverse()
        w._merge_recent([session.Entry(path=ds.path, key=ds.key) for ds in w.datasets])
        self.assertEqual(items, w._recent_entries())
        w._save_recent([])
        w._merge_recent([session.Entry(path=ds.path, key=ds.key) for ds in w.datasets])
        self.assertEqual([], w._recent_entries())
