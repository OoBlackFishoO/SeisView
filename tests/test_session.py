"""最近文件与会话恢复。

两部分：
1. **纯数据层**（`seisview.session`）：坏配置不能把软件搞崩，各种畸形 JSON 都喂一遍；
2. **落盘往返**：真的存进 QSettings，再开一个窗口把它还原出来。

第 2 部分会把 QSettings 指到临时目录（INI 格式），不动用户的注册表。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets
from golden_utils import ensure_app, make_window

from seisview import dataset_service, loaders, session

ROLES = ["shot", "recv", "time"]


class SessionDataTest(unittest.TestCase):
    """纯数据层：不碰 Qt。"""

    def test_roundtrip(self) -> None:
        entries = [session.Entry(path="D:/a.npz", key="seismic", name="A",
                                 mode="recv", pos={"shot": 3, "recv": 5, "time": 7}),
                   session.Entry(path="D:/b.npy", key="", name="B")]
        text = session.dump(session.session_of(entries, 1))
        back = session.parse(text)
        self.assertIsNotNone(back)
        self.assertEqual(len(back.entries), 2)
        self.assertEqual(back.active, 1)
        self.assertEqual(back.entries[0].mode, "recv")
        self.assertEqual(back.entries[0].pos, {"shot": 3, "recv": 5, "time": 7})
        self.assertEqual(back.entries[1].mode, "shot")

    def test_corrupt_input_returns_none_instead_of_raising(self) -> None:
        for bad in ("", None, "{", "[]", '{"entries": 3}', json.dumps({"entries": []})):
            self.assertIsNone(session.parse(bad), repr(bad))

    def test_bad_entries_are_dropped_or_sanitised(self) -> None:
        raw = json.dumps({"active": 9, "entries": [
            {"path": "D:/ok.npz", "mode": "banana", "pos": {"shot": -5, "recv": "x"}},
            {"key": "没有路径"},
            "不是字典",
        ]})
        parsed = session.parse(raw)
        self.assertIsNotNone(parsed)
        self.assertEqual(len(parsed.entries), 1)          # 只留下合法的那条
        self.assertEqual(parsed.active, 0)                # 越界的激活项被夹回来
        entry = parsed.entries[0]
        self.assertEqual(entry.mode, "shot")              # 未知方向退回默认
        self.assertEqual(entry.pos["shot"], 0)            # 负数被夹到 0
        self.assertEqual(entry.pos["recv"], 0)            # 非数字按 0

    def test_active_is_clamped(self) -> None:
        text = json.dumps({"active": -3, "entries": [{"path": "a"}, {"path": "b"}]})
        self.assertEqual(session.parse(text).active, 0)

    def test_push_recent_dedupes_and_orders(self) -> None:
        a = session.Entry(path="a.npz", key="k1")
        b = session.Entry(path="b.npz", key="k2")
        items = session.push_recent([], a)
        items = session.push_recent(items, b)
        self.assertEqual([e.path for e in items], ["b.npz", "a.npz"])
        # 同一个文件同一个变量再来一次：置顶且不重复
        items = session.push_recent(items, a)
        self.assertEqual([e.path for e in items], ["a.npz", "b.npz"])
        # 同文件不同变量算两条
        items = session.push_recent(items, session.Entry(path="a.npz", key="k9"))
        self.assertEqual(len(items), 3)

    def test_legacy_recent_merges_windows_paths_before_limit(self):
        import ntpath
        newer = r"E:\Data\output\mme.npy"
        older = "e:/data/output/mme.npy"
        raw = [{"path": newer, "key": "A", "pos": {"shot": 0}},
               {"path": older, "key": "A", "pos": {"shot": 300}},
               {"path": older, "key": "a"}]
        raw.extend({"path": f"{i}.npy"} for i in range(session.MAX_RECENT))
        with patch.object(session.os, "path", ntpath):
            items = session.parse_recent(json.dumps(raw))
            self.assertEqual(items[0].path, newer)
            self.assertEqual(items[0].pos["shot"], 0)
            self.assertEqual(items[1].key, "a")
            self.assertEqual(items[-1].path, f"{session.MAX_RECENT-2}.npy")
            pushed = session.push_recent(items, session.Entry(older, key="A"))
            self.assertEqual([e.key for e in pushed[:3]], ["A", "a", ""])
            self.assertEqual(len(json.loads(session.dump_recent([items[0], *pushed]))), len(items))

    def test_push_recent_truncates(self) -> None:
        items = []
        for i in range(session.MAX_RECENT + 5):
            items = session.push_recent(items, session.Entry(path=f"{i}.npz"))
        self.assertEqual(len(items), session.MAX_RECENT)
        self.assertEqual(items[0].path, f"{session.MAX_RECENT + 4}.npz")

    def test_recent_list_tolerates_garbage(self) -> None:
        self.assertEqual(session.parse_recent("{oops"), [])
        self.assertEqual(session.parse_recent('{"a": 1}'), [])
        self.assertEqual(len(session.parse_recent('[{"path": "x"}, 3]')), 1)


class SessionRoundtripTest(unittest.TestCase):
    """存进去、开新窗口、还原出来。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_app()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # 把窗口的 _settings 换成临时 INI，而不是去改 QSettings 的全局路径：
        # 全局改动会串到同一进程里的其它用例，而这里的隔离是逐窗口的。
        self._ini = os.path.join(self._tmp.name, "test.ini")
        # 轴序记忆落在 %APPDATA%/SeisView/config.json —— 也指到临时目录，
        # 否则每跑一次测试都往用户真实配置里塞一条临时路径
        self._old_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self._tmp.name
        import seisview.main_window as mw
        import seisview.sidebar as sb
        self._old_flags = (mw._PERSIST_UI, sb._PERSIST_UI)
        # 这个用例要验证的就是"能持久化"，所以把全局开关打开
        mw._PERSIST_UI = sb._PERSIST_UI = True
        self._old_ask = dataset_service.ask_axis_order
        dataset_service.ask_axis_order = lambda *a, **k: (list(ROLES), True)

    def tearDown(self) -> None:
        import seisview.main_window as mw
        import seisview.sidebar as sb
        mw._PERSIST_UI, sb._PERSIST_UI = self._old_flags
        dataset_service.ask_axis_order = self._old_ask
        if self._old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._old_appdata
        self._tmp.cleanup()

    def _window(self):
        win = make_window()
        win._settings = QtCore.QSettings(self._ini,
                                         QtCore.QSettings.Format.IniFormat)
        return win

    def _make_file(self, name: str = "vol.npz", shape=(3, 4, 8)) -> Path:
        path = Path(self._tmp.name) / name
        np.savez(path, seismic=np.arange(np.prod(shape), dtype=np.float32
                                         ).reshape(shape))
        return path

    def _load_into(self, win, path: Path) -> None:
        win._import_paths([str(path)])
        QtWidgets.QApplication.processEvents()

    def test_layout_import_preference_migrates_independently(self) -> None:
        win = self._window()
        try:
            win._settings.setValue("ui/default3", "A")
            win._load_ui_state()
            self.assertTrue(win._show_3d_on_open)
            win._show_3d_on_open = False
            win._save_ui_state()
            win._load_ui_state()
            self.assertEqual(win._default3_key, "A")
            self.assertFalse(win._show_3d_on_open)
            self._load_into(win, self._make_file())
            self.assertFalse(win._content_shown["right"])
        finally:
            win.close()
            win.deleteLater()

    def test_session_survives_a_restart(self) -> None:
        path = self._make_file()
        win = self._window()
        try:
            self._load_into(win, path)
            self.assertEqual(len(win.datasets), 1)
            win.datasets[0].mode = "recv"
            win.datasets[0].pos["recv"] = 2
            win._remember_session()
            win._settings.sync()
        finally:
            win.close()
            win.deleteLater()
            QtWidgets.QApplication.processEvents()

        win2 = self._window()
        try:
            self.assertTrue(win2.restore_last_session(), "应该把上次那组数据摆回来")
            self.assertEqual(len(win2.datasets), 1)
            self.assertEqual(win2.datasets[0].mode, "recv")
            self.assertEqual(win2.datasets[0].pos["recv"], 2)
            self.assertEqual(Path(win2.datasets[0].path), path)
            self.assertIn("恢复", win2.status.text())
        finally:
            win2.close()
            win2.deleteLater()
            QtWidgets.QApplication.processEvents()

    def test_restore_is_silent_when_axis_order_not_remembered(self) -> None:
        """轴序没记过就静默跳过 —— 绝不能在启动时弹出确认框。"""
        path = self._make_file("no_memory.npz")
        win = self._window()
        try:
            self._load_into(win, path)
            win._remember_session()
            win._settings.sync()
        finally:
            win.close()
            win.deleteLater()
            QtWidgets.QApplication.processEvents()
        # 把轴序记忆抹掉，模拟"换了台机器 / 文件被改过"
        loaders.set_axis_memory(
            f"{loaders.file_fingerprint(path)}:seismic", [])

        win2 = self._window()
        try:
            self.assertFalse(win2.restore_last_session())
            self.assertEqual(len(win2.datasets), 0)
        finally:
            win2.close()
            win2.deleteLater()
            QtWidgets.QApplication.processEvents()

    def test_recent_menu_elides_filename_but_keeps_variable(self) -> None:
        """长文件名要在菜单里省略，但**变量名要留住** —— 同一目录下靠它区分。"""
        from PySide6 import QtGui

        win = self._window()
        try:
            fm = QtGui.QFontMetrics(win.recent_menu.fontMetrics())
            long_name = "marchenko_2022_snm_wd1e-4_field_final_v3_iter1200.npz"
            text = win._recent_text(
                session.Entry(path="D:/data/" + long_name, key="seismic_result"),
                "", fm)
            self.assertIn("…", text, "长文件名应该被省略")
            self.assertIn("seismic_result", text, "变量名不该被省略掉")
            self.assertLess(fm.horizontalAdvance(text), 420, "不能把菜单撑太宽")
            # 文件缺失的标记要完整出现在末尾
            marked = win._recent_text(session.Entry(path="D:/a.npz"), "（缺失）", fm)
            self.assertTrue(marked.endswith("（缺失）"))
        finally:
            win.close()
            win.deleteLater()
            QtWidgets.QApplication.processEvents()

    def test_recent_popup_resizes_and_reveals_last_variable_action(self):
        win = self._window()
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        path = str(self._make_file())
        items = [session.Entry(path, key) for key in ("a", "b", "c")]
        menu = win.recent_menu
        self.addCleanup(menu.close)
        with patch.object(win, "_recent_entries", return_value=items):
            menu.popup(QtCore.QPoint(5, 5))
            QtWidgets.QApplication.processEvents()
            collapsed = menu.height()
            menu.groups[0].click()
            QtWidgets.QApplication.processEvents()
            self.assertGreater(menu.height(), collapsed)
            self.assertGreaterEqual(menu.actionGeometry(menu.block).height(), menu.scroll.height())
            self.assertEqual(len(menu.rows), 5)
            browse = menu.rows[-1]
            self.assertTrue(browse.browse)
            self.assertFalse(browse.visibleRegion().isEmpty())
            with patch.object(win, "_import_paths") as choose:
                browse.click()
                choose.assert_called_once_with([path])

    def test_recent_menu_shows_directory_and_missing_action(self) -> None:
        win = self._window()
        try:
            win._save_recent([session.Entry(path="D:/x.npz", key="seismic")])
            win._fill_recent_menu()
            self.assertTrue(win.recent_menu.toolTipsVisible())
            row = win.recent_menu.rows[0]
            self.assertIn("seismic", row.title.text())
            self.assertIn("D:", row.directory.text())
            self.assertEqual(row.badge.text(), "重新定位")
        finally:
            win.close()
            win.deleteLater()
            QtWidgets.QApplication.processEvents()

    def test_recent_menu_collapses_old_alias_paths_and_forgets_by_identity(self):
        win = self._window()
        self.addCleanup(win.close)
        file = self._make_file()
        self._load_into(win, file)
        old = file.parent.as_posix() + "/./" + file.name
        raw = [dict(path=str(file), key="seismic"), dict(path=old, key="seismic"),
               dict(path=old, key="other")]
        win._settings.setValue("session/recent", json.dumps(raw))
        win._fill_recent_menu()
        self.assertEqual(len(win.recent_menu.rows), 1)
        win.recent_menu.rows[0].click()
        self.assertEqual([row.number for row in win.recent_menu.rows[1:-1]], ["1 · ", ""])
        self.assertTrue(win.recent_menu.rows[-1].browse)
        win._forget_recent(session.Entry(old, "seismic"))
        self.assertEqual([e.key for e in win._recent_entries()], ["other"])

    def test_recent_relocate_preserves_other_rows_and_variable(self):
        win = self._window()
        self.addCleanup(win.close)
        old = session.Entry("Z:/missing/source.npz", "seismic")
        items = [old] + [session.Entry(f"Z:/missing/{i}.npz") for i in range(session.MAX_RECENT-1)]
        win._save_recent(items)
        moved = self._make_file("moved.npz")
        wrong = moved.with_name("wrong.npz")
        np.savez(wrong, another=np.ones((4, 32)))
        with patch.object(QtWidgets.QFileDialog, "getOpenFileName",
                          side_effect=[("", ""), (str(wrong), ""), (str(moved), "")]):
            win._open_recent(old)
            self.assertEqual(win._recent_entries(), items)
            with patch.object(win, "_error") as error:
                win._open_recent(old)
                error.assert_called_once()
            self.assertEqual(win._recent_entries(), items)
            win._open_recent(old)
        self.assertEqual(win._recent_entries()[1:], items[1:])
        self.assertEqual(win._recent_entries()[0].key, "seismic")
        self.assertEqual(Path(win._recent_entries()[0].path), moved)
        self.assertIsNone(win._relocating)

    def test_recent_duplicate_middle_folders_and_actions(self):
        win = self._window()
        self.addCleanup(win.close)
        prefix = "D:/" + "shared/" * 20
        suffix = "folder/" * 14 + "result.npz"
        entries = [session.Entry(prefix+str(i)+"/"+suffix, "output") for i in range(8)]
        win._save_recent(entries)
        menu = win.recent_menu
        menu.popup(QtCore.QPoint(5, 5))
        QtWidgets.QApplication.processEvents()
        self.addCleanup(menu.close)
        self.assertEqual(len(set(r.directory.text() for r in menu.rows)), 8)
        self.assertGreater(menu.scroll.verticalScrollBar().maximum(), 0)
        with patch.object(win, "_open_recent") as select:
            menu.rows[2].click()
            select.assert_called_once_with(entries[2])
        self.assertFalse(menu.isVisible())
        win._forget_recent(entries[1])
        self.assertEqual(win._recent_entries(), entries[:1]+entries[2:])

    def test_restore_can_be_switched_off(self) -> None:
        path = self._make_file("v2.npz")
        win = self._window()
        try:
            self._load_into(win, path)
            win._remember_session()
            win._settings.sync()
            win._set_restore_enabled(False)
        finally:
            win.close()
            win.deleteLater()
            QtWidgets.QApplication.processEvents()

        win2 = self._window()
        try:
            self.assertFalse(win2.restore_last_session())
            self.assertEqual(len(win2.datasets), 0)
        finally:
            win2.close()
            win2.deleteLater()
            QtWidgets.QApplication.processEvents()

    def test_missing_file_is_skipped_not_fatal(self) -> None:
        path = self._make_file("gone.npz")
        win = self._window()
        try:
            self._load_into(win, path)
            win._remember_session()
            win._settings.sync()
        finally:
            win.close()
            win.deleteLater()
            QtWidgets.QApplication.processEvents()
        os.unlink(path)                       # 文件被挪走 / 移动盘拔了

        win2 = self._window()
        try:
            self.assertFalse(win2.restore_last_session())
            self.assertEqual(len(win2.datasets), 0)
        finally:
            win2.close()
            win2.deleteLater()
            QtWidgets.QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
