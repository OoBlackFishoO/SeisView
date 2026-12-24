"""Startup preferences, data handoff, and independent window persistence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
from golden_utils import ensure_app, make_window

from seisview import instances, session, tasks
from seisview.preferences import PreferencesDialog


class StartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.files = []
        for name in ("先打开 A.npz", "独立 B.npz"):
            path = self.folder / name
            np.savez(path, trace=np.arange(90, dtype="f4"))
            self.files.append(str(path))
        self.w = self.window()

    def window(self, secondary=False):
        w = make_window()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._settings = QtCore.QSettings(str(self.folder / "prefs.ini"), QtCore.QSettings.IniFormat)
        w.router = SimpleNamespace(secondary=secondary, publish=lambda paths: None, folder=self.folder)
        return w

    def test_splash_keeps_moving_during_restore_without_progress(self):
        from seisview.startup import Startup
        splash = Startup()
        self.addCleanup(splash.close)
        splash.show()
        splash.restoring()
        splash.timer.stop()
        splash.setValue(20)
        frames = []
        for t in (2.8, 3.45, 2.8+2.45):
            splash.elapsed = t
            frames.append(splash.grab().toImage())
        self.assertNotEqual(frames[0], frames[1])
        self.assertEqual(frames[0], frames[2])
        self.assertEqual(splash.percent, 20)

    def test_splash_restores_before_workspace_and_can_skip(self):
        from seisview.startup import Startup
        w = self.w
        with patch("seisview.main_window._PERSIST_UI", True):
            w.open_path(self.files[0])
            w._remember_session()
            for cancel in (True, False):
                child = self.window()
                child.hide()
                splash = Startup()
                self.addCleanup(splash.close)
                splash.show()
                splash.restoring()
                if cancel:
                    splash.skip.click()
                with patch.object(QtWidgets, "QProgressDialog", side_effect=AssertionError):
                    self.assertEqual(child.restore_last_session(child.startup_session(), progress=splash),
                                     not cancel)
                self.assertTrue(splash.isVisible())
                self.assertFalse(child.isVisible())
                self.assertEqual(len(child.datasets), int(not cancel))
                child.show()
                splash.finish()
                self.assertLessEqual(splash.fade.duration(), 125)
                # First layout may occupy an entire event-loop turn on a busy host.
                for _ in range(50):
                    if not splash.isVisible():
                        break
                    QtTest.QTest.qWait(10)
                self.assertFalse(splash.isVisible())

    def test_alias_session_recent_and_clear_keep_source(self):
        w = self.w
        with patch("seisview.main_window._PERSIST_UI", True):
            w.open_path(self.files[0])
            physical = w.vol.name
            w.tools.set_alias(0, "自定义名称")
            self.assertEqual(w.vol.name, physical)
            recent = w._recent_entries()[0]
            self.assertEqual(recent.alias, "自定义名称")
            saved = session.parse(w._settings.value("session/last"))
            other = self.window()
            self.assertTrue(other.restore_last_session(saved))
            self.assertEqual(other.datasets[0].display_name, recent.alias)
            w.clear_data()
            self.assertIn("最近文件", w.status.text())
            QtTest.QTest.keyClick(w, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
            self.assertEqual(w.datasets[0].alias, recent.alias)
            w.clear_data()
            w._open_recent(recent)
            self.assertEqual(w.datasets[0].alias, recent.alias)
            w.tools.set_alias(0, "")
            self.assertIn("先打开 A.npz", w.file_label.text())
            self.assertEqual(w.datasets[0].path, self.files[0])

    def test_restore_cleared_changed_file_and_retry(self):
        w = self.w
        w.open_path(self.files[0])
        w.clear_data()
        self.assertFalse(hasattr(w, "btn_restore_clear"))
        self.assertTrue(w._cleared)
        with patch.object(tasks, "run_offthread", side_effect=tasks.Cancelled):
            QtTest.QTest.keyClick(w, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        self.assertFalse(w.datasets)
        self.assertTrue(w._cleared)
        w._fill_recent_menu()
        w.recent_menu.actions()[0].trigger()
        self.assertEqual(w.datasets[0].path, self.files[0])
        w.btn_clear.click()
        np.savez(self.files[0], trace=np.zeros(91))
        with patch.object(w, "_error") as error:
            QtTest.QTest.keyClick(w, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        error.assert_called_once()
        self.assertFalse(w.datasets)
        self.assertFalse(hasattr(w, "btn_restore_clear"))
        self.assertTrue(w._cleared)

    def test_repeat_mode_and_animation_are_saved_only_on_accept(self):
        w = self.w

        def edit(d):
            d.animate.setChecked(False)
            d.restore.setChecked(False)
            d.repeat.setCurrentIndex(1)
            return response

        with patch("seisview.sidebar._PERSIST_UI", True), patch.object(PreferencesDialog, "exec", edit):
            response = QtWidgets.QDialog.Rejected
            w.open_preferences()
            self.assertFalse(w._settings.contains("startup/always_new"))
            response = QtWidgets.QDialog.Accepted
            w.open_preferences()
        self.assertTrue(w._settings.value("startup/always_new", type=bool))
        self.assertFalse(w._settings.value("startup/animate", type=bool))
        self.assertFalse(w._restore_enabled())

    def test_new_window_accepts_both_qprocess_return_types(self):
        with patch.object(instances.QtCore, "QProcess") as process:
            child = process.return_value
            for result in (True, False, (True, 45), (False, 0)):
                with self.subTest(result=result):
                    child.startDetached.return_value = result
                    self.assertIs(instances.new_window(), bool(result[0] if isinstance(result, tuple) else result))
                    self.assertIn("--new-window", child.setArguments.call_args.args[0])

    def test_shortcut_and_repeat_file(self):
        w = self.w
        with patch.object(instances, "new_window", return_value=True) as spawn:
            QtTest.QTest.keyClick(w, QtCore.Qt.Key_N, QtCore.Qt.ControlModifier)
            spawn.assert_called_once()
            w.btn_open.menu().actions()[-1].trigger()
            self.assertEqual(spawn.call_count, 2)
        w.open_external(self.files[:1])
        self.assertIn("先打开 A.npz", w.windowTitle())
        with patch.object(w, "_import_paths") as load:
            w.open_external(self.files[:1])
            load.assert_not_called()
        w.clear_data()
        self.assertIn("新工作区", w.windowTitle())

    def test_new_process_gets_selected_variable_before_bulk_read(self):
        w = self.w
        w.open_path(self.files[0])
        other = self.folder / "选择.npz"
        np.savez(other, x=np.zeros((3, 4, 90)), y=np.ones((3, 4, 90)))
        w._pending_var_key = "y"
        with patch("seisview.dataset_service.ask_axis_order", return_value=(["recv", "shot", "time"], False)), \
                patch.object(w, "_ask_import_intent", return_value="new"), \
                patch.object(instances, "new_window", return_value=True) as new, \
                patch("seisview.loaders.load_array") as read:
            w._import_paths([str(other)])
            read.assert_not_called()
            paths, packets = new.call_args.args
        self.assertEqual(w.src_path, self.files[0])
        self.assertEqual(len(w.datasets), 1)
        other_window = self.window(True)
        with patch("seisview.dataset_service.ask_axis_order", side_effect=AssertionError):
            other_window.open_selections(paths, packets)
        self.assertEqual(other_window.vol.shape, (4, 3, 90))
        self.assertEqual(other_window.datasets[0].key, "y")

    def test_primary_is_not_overwritten_by_secondary_and_cancel_is_atomic(self):
        w = self.w
        child = self.window(True)
        with patch("seisview.main_window._PERSIST_UI", True):
            w.open_path(self.files[0])
            self.assertFalse(child.restore_last_session())
            child.open_path(self.files[1])
            w.close()
            child.close()
            fresh = self.window()
            snapshot = fresh._settings.value("session/last")
            self.assertEqual(session.parse(snapshot).entries[0].path, self.files[0])
            self.assertEqual(fresh._other_sessions()[0].entries[0].path, self.files[1])
            self.assertEqual({e.path for e in fresh._recent_entries()}, set(self.files))
            with patch.object(tasks, "run_offthread", side_effect=tasks.Cancelled):
                self.assertFalse(fresh.restore_last_session())
            self.assertTrue(fresh.centralWidget().isEnabled())
            self.assertFalse(fresh.datasets)
            fresh._remember_session(closing=True)
            self.assertEqual(fresh._settings.value("session/last"), snapshot)
            self.assertTrue(fresh.restore_last_session(fresh._other_sessions()[0]))
            self.assertEqual(fresh.src_path, self.files[1])

    def test_routing_prefers_owner_and_explicit_launch_bypasses_reuse(self):
        target = instances.WindowRouter(self.folder)
        records = [(2, "other", dict(files=[])), (1, "owner", dict(files=[instances.file_id(self.files[0])]))]
        with patch.object(target, "_live", return_value=records), \
                patch.object(target, "_send", return_value=True) as send, \
                patch.object(target.server, "listen", return_value=True):
            try:
                self.assertFalse(target.start(self.files[:1]))
                self.assertEqual(send.call_args.args[0][1], "owner")
                self.assertFalse(target.start([]))
                self.assertEqual(send.call_args.args[0][1], "other")
                self.assertTrue(target.start([], always_new=True))
                self.assertTrue(target.secondary)
                self.assertEqual(send.call_count, 2)
            finally:
                target.close()

    def test_always_new_still_finds_open_files(self):
        route = instances.WindowRouter(self.folder)
        records = [(1, "owner", dict(files=[instances.file_id(self.files[0])]))]
        with patch.object(route, "_live", return_value=records), \
                patch.object(route, "_send", return_value=True) as send, \
                patch.object(route.server, "listen", return_value=True):
            try:
                self.assertFalse(route.start(self.files[:1], always_new=True))
                self.assertTrue(route.start(self.files[1:], always_new=True))
                send.assert_called_once()
                self.assertTrue(route.secondary)
            finally:
                route.close()

    def test_busy_window_defers_delivery(self):
        w = self.w
        route = instances.WindowRouter(self.folder)
        route.window = w
        w._import_busy = True
        route.pending.append(self.files[:1])
        route.resume()
        route._dispatch()
        self.assertFalse(w.datasets)
        w._import_busy = False
        route._dispatch()
        self.assertEqual(w.src_path, self.files[0])
        self.assertFalse(route.pending)
        route.close()
