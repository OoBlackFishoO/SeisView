"""Workspace sizing, in-place aliases and selection-to-export continuity."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from golden_utils import ensure_app, make_window, synthetic_volume, install
from seisview import analysis_export
from seisview.workbench import NameEditor
from seisview.analysis_dialog import FK
from seisview.layout_engine import recommended_section_size


class EnabledChanges(QtCore.QObject):
    def __init__(self, obj):
        super().__init__(obj)
        self.states = []
        obj.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.EnabledChange:
            self.states.append(obj.isEnabled())
        return False


class WorkspaceInteraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        w = self.win = make_window()
        w._view3d_failed = True
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        install(w, synthetic_volume((5, 36, 160), with_bad=False))
        w.activateWindow()
        QtTest.QTest.qWait(65)

    def test_single_compare_entry_moves_back_with_second_dataset(self):
        w = self.win
        add = w.btn_add
        self.assertTrue(add.isVisible())
        self.assertFalse(w.cards["compare"].isVisible())
        self.assertEqual(w.cards["data"].body.indexOf(add), 1)
        self.assertIn("对比", add.text())
        w._append_dataset(synthetic_volume((5, 36, 160), seed=2, with_bad=False), "", "B")
        self.assertTrue(w.cards["compare"].isVisible())
        self.assertEqual(w.cards["compare"].body.indexOf(add), 2)
        self.assertNotIn("对比", add.text())
        w.dataset_service.remove_dataset(1)
        self.assertTrue(add.isVisible())
        self.assertEqual(w.cards["data"].body.indexOf(add), 1)
        self.assertFalse(w.cards["compare"].isVisible())

    def test_in_place_single_name_and_cancel_restore(self):
        w = self.win
        source = w.tools.source_buttons[0]
        ds = w.datasets[0]
        original = ds.display_name
        self.assertTrue(source.more.isVisible())
        self.assertEqual(source.full_name, original)
        QtTest.QTest.mouseDClick(source, QtCore.Qt.LeftButton)
        editor = self.app.focusWidget()
        self.assertIsInstance(editor, NameEditor)
        editor.setText("处理后")
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Return)
        self.assertEqual(ds.display_name, "处理后")
        self.assertEqual(source.full_name, "处理后")
        for key, expected in ((QtCore.Qt.Key_Escape, "处理后"), (QtCore.Qt.Key_Return, original)):
            QtTest.QTest.keyClick(w, QtCore.Qt.Key_F2)
            editor = self.app.focusWidget()
            self.assertIsInstance(editor, NameEditor)
            editor.clear()
            QtTest.QTest.keyClick(editor, key)
            self.assertEqual(ds.display_name, expected)
        QtTest.QTest.mouseDClick(w.file_label, QtCore.Qt.LeftButton)
        editor = self.app.focusWidget()
        self.assertIsInstance(editor, NameEditor)
        editor.setText("从顶部编辑")
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Return)
        self.assertEqual(w.file_label.text(), "从顶部编辑")

    def test_replace_only_target_and_preserve_other_source(self):
        w = self.win
        first = w.datasets[0]
        w._append_dataset(synthetic_volume((5, 36, 160)), "", "other")
        w._on_active_changed(1)
        old = w.datasets[1]
        with TemporaryDirectory() as folder, patch.object(w, "_ask_import_intent") as ask:
            path = str(Path(folder)/"replace.npy")
            np.save(path, first.vol.data)
            with patch.object(w.dataset_service, "resolve_roles", return_value=None):
                self.assertFalse(w._import_paths([path], replace_current=True))
                self.assertIs(w.datasets[1], old)
            with patch.object(w.dataset_service, "resolve_roles",
                              return_value=(["shot", "recv", "time"], False)):
                self.assertTrue(w._import_paths([path], replace_current=True))
            ask.assert_not_called()
            self.assertEqual(len(w.datasets), 2)
            self.assertIs(w.datasets[0], first)
            self.assertEqual(w.datasets[1].path, path)
            w.clear_data()

    def test_restore_legacy_mode_and_save_only_on_accept(self):
        from seisview.preferences import PreferencesDialog
        w = self.win
        def edit(dialog):
            dialog.window_mode.setCurrentIndex(dialog.window_mode.findData("auto"))
            return result

        with TemporaryDirectory() as folder, patch("seisview.sidebar._PERSIST_UI", True):
            w._settings = QtCore.QSettings(str(Path(folder)/"prefs.ini"), QtCore.QSettings.IniFormat)
            w._settings.setValue("ui/follow_layout", False)
            w._load_ui_state()
            self.assertEqual(w._size_mode, "fixed")
            with patch.object(PreferencesDialog, "exec", edit):
                result = QtWidgets.QDialog.Rejected
                w.open_preferences()
                self.assertEqual(w._size_mode, "fixed")
                result = QtWidgets.QDialog.Accepted
                w.open_preferences()
            self.assertEqual(w._settings.value("ui/window_mode"), "auto")
            w._settings.sync()

    def test_smart_anchor_fixed_size_and_reset(self):
        w = self.win
        w.resize(1310, 855)
        install(w, synthetic_volume((1, 72, 700)), wait=350)
        self.assertEqual((w.width(), w.height()), (1310, 855))
        w._size_mode = "fixed"
        w._toggle_content("trace")
        QtTest.QTest.qWait(340)
        self.assertEqual((w.width(), w.height()), (1310, 855))
        w._restore_recommended_size()
        self.assertLess(w.width(), 1200)
        self.assertEqual(w._size_mode, "fixed")
        self.assertIsNone(w._user_size)
        before = w.size()
        w.clear_data()
        QtTest.QTest.qWait(320)
        self.assertEqual(w.size(), before)

    def test_section_size_is_bounded_and_responds_to_shape(self):
        width, height = recommended_section_size(1024, 601, 1)
        self.assertTrue(0.98 < (width-76)/(height-110) < 1.06)
        for count in range(1, 5):
            narrow = recommended_section_size(10000, 2, count)
            wide = recommended_section_size(2, 10000, count)
            self.assertGreater(wide[0], narrow[0])
            self.assertLess(wide[1], narrow[1])
            self.assertGreater(narrow[0], 340)
            self.assertLess(narrow[1], 660)

    def test_three_panels_fit_a_dense_section_on_a_short_screen(self):
        from seisview import style
        from seisview.volume import SeisVolume

        class ShortScreen:
            def availableGeometry(self):
                return QtCore.QRect(0, 0, 1280, 688)

        w = self.win
        w.screen = lambda: ShortScreen()
        w._size_mode, w._user_size = "smart", None
        face = np.linspace(-1, 1, 1024, dtype="f4")[None, :]
        with patch.object(style, "reduce_motion", True):
            install(w, SeisVolume("dense", np.broadcast_to(face, (9, 601, 1024))))
            if "right" not in w._layout_vis():
                w._toggle_content("right")
            self.app.processEvents()
            self.assertEqual(set(w._layout_vis()), {"slice", "right", "trace"})
            plot = w.panels[0].view.image_rect()
            self.assertLessEqual(w.height(), 688)
            self.assertGreaterEqual(plot.height(), 200)
            self.assertTrue(.93 <= plot.width()/plot.height() <= 1.10, plot.size())
            self.assertGreaterEqual(w.playhead.width(), 120)
            w._toggle_content("right")
            self.app.processEvents()
            self.assertGreater(w._head_pads["slice"].geometry().width(), 0)
            w._toggle_content("right")
            self.app.processEvents()
            self.assertEqual(w._head_pads["slice"].geometry().width(), 0)
            self.assertGreaterEqual(w.slice_title.width(), w.slice_title.sizeHint().width())

    def test_analysis_manual_size_and_split_survive_recreate(self):
        w = self.win
        w.open_analysis()
        d = w._analysis
        QtTest.QTest.qWait(120)
        d.resize(1050, 640)
        d.splitter.moveSplitter(370, 1)
        share = d._left_percent
        size = d.size()
        w._drop_analysis()
        w.open_analysis()
        QtTest.QTest.qWait(120)
        d = w._analysis
        self.assertEqual(d.size(), size)
        self.assertNotEqual(share, 45)
        self.assertAlmostEqual(100*d.splitter.sizes()[0]/sum(d.splitter.sizes()), share, delta=1)

    def test_drag_does_not_toggle_action_and_export_flushes_latest_selection(self):
        w = self.win
        w.open_analysis()
        d = w._analysis
        d.select_region((3, 18, 20, 110))
        d.refresh()
        QtTest.QTest.qWait(120)
        button = d.action
        changes = EnabledChanges(button)
        sec = d.section
        def pt(x):
            return sec.mapFromScene(sec.vb.mapViewToScene(QtCore.QPointF(x, 60)))
        QtTest.QTest.mousePress(sec.viewport(), QtCore.Qt.LeftButton, pos=pt(10))
        for x in range(11, 16):
            QtTest.QTest.mouseMove(sec.viewport(), pt(x))
            QtTest.QTest.qWait(34)
        QtTest.QTest.mouseRelease(sec.viewport(), QtCore.Qt.LeftButton, pos=pt(15))
        self.assertEqual(d.selection, (8, 23, 20, 110))
        self.assertFalse(d.timer.isActive())
        self.assertTrue(d.ensure_result())
        self.assertEqual(changes.states, [])
        d.adjust_region((1, 13, 3, 80))
        self.assertTrue(d.timer.isActive())
        with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=("test.csv", "")), \
                patch.object(analysis_export, "write") as write:
            analysis_export.save(d, "csv")
            write.assert_called_once()
        self.assertEqual(d.regions[0].shape, (78, 13))
        self.assertEqual(button.text(), "导出频谱")
        self.assertEqual(changes.states, [])
        d.kinds.button(FK).click()
        d.adjust_region((4, 4, 3, 80))
        self.assertFalse(d.ensure_result())
        self.assertFalse(button.isEnabled())
