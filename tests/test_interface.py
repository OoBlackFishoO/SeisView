"""Interaction tests for the default workspace, appearance and plot controls."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from golden_utils import ensure_app, make_window, synthetic_volume
from PySide6 import QtCore, QtTest, QtWidgets

from seisview import loaders, style
from seisview.batch_import import BatchImport
from seisview.figure_assistant import AssistantDialog
from seisview.preferences import PreferencesDialog
from seisview.quality import DifferencePanel
from seisview.widgets import ArrayViewDialog, ExportDialog


class InterfaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.w = w = make_window()
        w._settings = QtCore.QSettings(str(self.folder / "prefs.ini"), QtCore.QSettings.IniFormat)
        w.dataset_service.install_primary(synthetic_volume(), "", "demo", show_3d=False)
        QtTest.QTest.qWait(80)

    def tearDown(self):
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()

    def test_preview_cancel_and_save(self):
        w = self.w
        self.assertEqual(style.current_theme(), "graphite")
        self.assertFalse(w._compact)
        original = w.cmap_combo.cmap()

        def preview(d):
            self.assertEqual(d.tabs.tabText(d.tabs.indexOf(d.ai)), "实验性功能")
            self.assertFalse(d.enable_ai.isChecked())
            self.assertTrue(d.api_fields.isHidden())
            d.theme_buttons["paper"].click()
            d.density.setCurrentIndex(1)
            self.assertEqual(style.current_theme(), "paper")
            self.assertTrue(w._compact)
            self.assertEqual(original, w.cmap_combo.cmap())
            return QtWidgets.QDialog.Rejected

        with patch.object(PreferencesDialog, "exec", preview):
            w.open_preferences()
        self.assertEqual(style.current_theme(), "graphite")
        self.assertFalse(w._compact)

        def save(d):
            d.enable_ai.click()
            self.assertFalse(d.api_fields.isHidden())
            d.url.setText("https://example.test/v1/chat/completions")
            d.model.setText("example-model")
            d.density.setCurrentIndex(1)
            d.accept()
            return d.result()

        with patch.object(PreferencesDialog, "exec", save), patch("seisview.sidebar._PERSIST_UI", True):
            w.open_preferences()
        self.assertTrue(w._settings.value("ui/compact_controls", type=bool))
        self.assertEqual(w._settings.value("figure/model"), "example-model")
        self.assertTrue(w._settings.value("figure/enable_ai", type=bool))
        dialog = ExportDialog([dict(label="A", vol=w.vol, pos=w.pos)], 0, self.folder,
                              "plot", line_styles=w.line_styles, parent=w)
        self.assertFalse(dialog.studio.ai.isHidden())
        dialog.close()
        w.sidebar.set_appearance("graphite", False)

    def test_reduced_motion_persists_and_skips_animations(self):
        w = self.w
        def accept(d):
            d.reduce_motion.setChecked(True)
            return QtWidgets.QDialog.Accepted
        with patch.object(PreferencesDialog, "exec", accept), patch("seisview.sidebar._PERSIST_UI", True):
            w.open_preferences()
        self.addCleanup(setattr, style, "reduce_motion", False)
        self.assertTrue(w._settings.value("ui/reduce_motion", type=bool))
        w.btn_left_dock.click()
        self.assertFalse(w._left_animating)
        self.assertTrue(w.left_content.isHidden())
        w.btn_left_dock.click()
        self.assertFalse(w.left_content.isHidden())
        w._set_all_groups(False)
        self.assertIsNone(w._group_anim)
        card = next(iter(w.cards.values()))
        card.set_expanded(True)
        self.assertEqual(card._anim.state(), QtCore.QAbstractAnimation.Stopped)
        self.assertGreater(card.anim_height, 100000)

    def test_disabled_named_buttons_are_distinct(self):
        for role in ("Toggle", "Ghost", "Primary"):
            button = QtWidgets.QPushButton("复制结果")
            button.setObjectName(role)
            button.resize(120, 34)
            enabled = button.grab().toImage()
            button.setDisabled(True)
            self.assertNotEqual(button.grab().toImage(), enabled, role)

    def test_unavailable_workspace_controls_are_hidden(self):
        w = self.w
        w.dataset_service.install_primary(synthetic_volume((1, 40, 120)), "", "A", show_3d=False)
        self.assertTrue(w.capsule.buttons["side3d"].isHidden())
        self.assertTrue(all(b.isHidden() for b in w.tools.transport))
        w.dataset_service.install_primary(synthetic_volume(), "", "B", show_3d=False)
        self.assertFalse(w.capsule.buttons["side3d"].isHidden())
        self.assertTrue(all(not b.isHidden() for b in w.tools.transport))

    def test_empty_page_preserves_sidebar_and_recent_variable(self):
        from seisview.session import Entry
        w = self.w
        w._set_all_groups(False, animate=False)
        w._set_region_visible("left", False, animate=False)
        w.clear_data()
        self.assertTrue(w.slice_empty.isVisible() and w.welcome_settings.isVisible())
        self.assertFalse(w.body_split.isVisible() or w.btn_open.isVisible())
        self.assertTrue(w.btn_recent.isVisible())
        w.recent_shortcuts.refresh([Entry("D:/data/mme_output.npy", "mme_output")])
        row = w.recent_shortcuts.buttons[0]
        self.assertEqual(row.title.text(), "mme_output.npy")
        for label in (row.title, row.directory):
            self.assertTrue(label.alignment() & QtCore.Qt.AlignHCenter)
        entries = [Entry(f"D:/data/file&{n}.mat", f"shot_{n}") for n in range(5)]
        w._save_recent(entries)
        self.assertTrue(w.recent_shortcuts.isVisible())
        self.assertEqual(len(w.recent_shortcuts.entries), 3)
        with patch.object(w, "_import_paths") as load, patch.object(Entry, "exists", return_value=True):
            load.side_effect = lambda paths: self.assertEqual(w._pending_var_key, "shot_1")
            w.recent_shortcuts.buttons[1].click()
            load.assert_called_once_with([entries[1].path])
        w._save_recent([])
        self.assertFalse(w.recent_shortcuts.isVisible())
        w.btn_sample.click()
        self.assertTrue(w.rail.isVisible() and w.btn_open.isVisible())
        self.assertFalse(w.slice_empty.isVisible() or w.welcome_settings.isVisible())
        self.assertFalse(any(card.is_expanded() for card in w.cards.values()))

    def test_open_split_button_and_hover_menu(self):
        w = self.w
        w.clear_data()

        def check_open(button):
            menu = button.menu()
            visible = []

            def dismiss():
                visible.append(menu.isVisible())
                menu.hide()

            with patch.object(QtWidgets.QFileDialog, "getOpenFileNames", return_value=([], "")) as get:
                QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, pos=QtCore.QPoint(20, 15))
                # The popup can use a nested event loop. Inspect it on the next
                # turn after aboutToShow, regardless of the runner's timer resolution.
                def shown():
                    QtCore.QTimer.singleShot(0, dismiss)

                menu.aboutToShow.connect(shown)
                try:
                    QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton, pos=QtCore.QPoint(button.width()-12, 15))
                    for _ in range(100):
                        if visible:
                            break
                        QtTest.QTest.qWait(10)
                finally:
                    menu.aboutToShow.disconnect(shown)
                    menu.hide()
                self.assertEqual(visible, [True])
                get.assert_called_once()

        check_open(w.findChild(QtWidgets.QToolButton, "OpenStart"))
        w.btn_compare_sample.click()
        QtTest.QTest.qWait(160)
        check_open(w.btn_open)
        active = w.active
        other = 1 - active
        button = w.tools.source_buttons[other]
        self.assertFalse(button.toolTip())
        QtTest.QTest.mouseMove(button, button.rect().center())
        QtTest.QTest.qWait(60)
        self.assertTrue(button.more.isVisible())
        with patch.object(w.tools, "source_menu") as menu:
            QtTest.QTest.mouseClick(button.more, QtCore.Qt.LeftButton)
            self.assertEqual(menu.call_args.args[:2], (other, button))
        self.assertEqual(w.active, active)

    def test_axis_order_in_source_menu_preserves_variable_picker(self):
        w = self.w
        path = self.folder / "example.npz"
        data = np.zeros((4, 16, 80), dtype="f4")
        np.savez(path, example=data)
        spec = dict(key="example", shape=list(data.shape), roles=["shot", "recv", "time"],
                    scales=[.002, 10., 15.], remember=False)
        w.clear_data()
        w.open_selections([str(path)], [spec])
        self.assertTrue(w.btn_load.isHidden())
        class Menu(QtWidgets.QMenu):
            def exec(self, *_):
                return next(a for a in self.actions() if a.text().startswith("重新确认") and a.isVisible())

        with patch.object(QtWidgets, "QMenu", Menu), patch.object(w, "load_variable") as load:
            w.tools.source_menu(0, w.file_label, QtCore.QPoint())
            load.assert_called_once_with("example")
        items = [loaders.VariableInfo(k, data.shape, "float32", data.nbytes) for k in ("example", "other")]
        w.table.fill(items)
        w.tools.source_visibility()
        self.assertFalse(w.btn_load.isHidden())
        self.assertEqual(w.btn_load.text(), "载入所选变量")

    def test_source_hover_only_identifies_file_and_container_variable(self):
        from seisview.models import Dataset
        d = Dataset(self.w.datasets[0].vol, key="A")
        self.assertEqual(d.hint, "")
        d.path = "folder/data.npy"
        self.assertEqual(d.hint, d.path)
        for d.path in ("folder/data.MAT", "folder/data.npz"):
            self.assertEqual(d.hint.splitlines(), [d.path, "变量  A"])

    def test_recent_highlight_follows_mouse_not_focus(self):
        from seisview.session import Entry
        w = self.w
        w._save_recent([Entry(str(self.folder/f"{i}.npy")) for i in range(8)])
        menu = w.recent_menu
        menu.popup(QtCore.QPoint(10, 10))
        self.addCleanup(menu.close)
        QtTest.QTest.qWait(60)
        for rows in (menu.rows[:5], reversed(menu.rows[:5])):
            for row in rows:
                QtTest.QTest.mouseMove(row, row.rect().center())
                self.app.processEvents()
                self.assertIs(menu.current, row)
                self.assertEqual([r for r in menu.rows if r.more.isVisible()], [row])
        one, two = menu.rows[1:3]
        QtTest.QTest.mouseMove(one, one.rect().center())
        one.setFocus()
        QtTest.QTest.mouseMove(two, two.rect().center())
        QtTest.QTest.qWait(30)
        self.assertFalse(one.property("pointed"))
        self.assertTrue(two.property("pointed") and two.more.isVisible())
        QtTest.QTest.mouseMove(two.more, two.more.rect().center())
        self.assertTrue(two.more.isVisible())
        scroll = menu.scroll.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        QtTest.QTest.qWait(30)
        self.assertFalse(two.property("pointed"))
        self.assertEqual(sum(bool(r.property("pointed")) for r in menu.rows), 1)
        QtTest.QTest.mouseMove(w.btn_recent, w.btn_recent.rect().center())
        QtTest.QTest.qWait(30)
        self.assertFalse(any(r.more.isVisible() or r.property("pointed") for r in menu.rows))

    def test_menu_commands_and_independent_histories(self):
        from seisview.session import Entry, Session, dump
        w = self.w
        path = self.folder/"samples.npz"
        np.savez(path, volume=np.ones((3, 4, 16)), reference=np.ones(16))
        w.clear_data()
        w.open_selections([str(path)], [dict(key="volume", roles=["shot", "recv", "time"],
                          shape=[3, 4, 16], scales=[.002, 5., 10.], remember=False)])
        self.assertFalse(w.btn_values.isVisible())
        w.table.select_key("reference")
        self.assertTrue(w.btn_values.isVisible())
        w.table.select_key("volume")
        self.assertFalse(w.btn_values.isVisible())
        self.assertFalse(hasattr(w, "btn_remove"))
        entry = Entry(str(path), "volume")
        w._save_recent([entry])
        w._settings.setValue("session/extra/test", dump(Session([entry])))
        w._settings.setValue("projects/recent", [str(self.folder/"demo.svfig")])
        w._fill_recent_menu()
        self.assertFalse(any(a.text().startswith(("打开绘图工程", "新建窗口", "重新载入"))
                             for a in w.recent_menu.actions()))
        w.btn_open.menu().aboutToShow.emit()
        reload = next(a for a in w.btn_open.menu().actions() if a.text().startswith("重新载入"))
        self.assertTrue(reload.isVisible())
        with patch.object(w.file_refresh, "reload") as refresh:
            reload.trigger()
            refresh.assert_called_once()
        self.assertFalse(any("清除" in a.text() for a in w.recent_menu.actions()))
        self.assertTrue(w._other_sessions())
        self.assertTrue(w._settings.contains("projects/recent"))
        self.assertEqual(w._recent_entries(), [entry])

    def test_demo_buttons_load_exact_gain_or_one_volume(self):
        w = self.w
        w.clear_data()
        self.assertTrue(w.btn_sample.isVisible())
        self.assertTrue(w.btn_compare_sample.isVisible())
        w.btn_compare_sample.click()
        self.assertEqual(len(w.datasets), 2)
        a, b = (ds.vol for ds in w.datasets)
        np.testing.assert_array_equal(a.data*2, b.data)
        self.assertEqual((a.dt, a.dx, a.ds), (b.dt, b.dx, b.ds))
        self.assertIn("差值", w.status.text())
        w.clear_data()
        w.btn_sample.click()
        self.assertEqual(len(w.datasets), 1)
        self.assertIn("播放", w.status.text())

    def test_focus_and_navigation(self):
        w = self.w
        self.assertTrue(w.trace_holder.isVisible())
        before = w.body_split.sizes()
        w.target_index.setValue(1)
        self.assertEqual(w.pos["recv"], 1)
        QtTest.QTest.keyClick(w, QtCore.Qt.Key_F8)
        QtTest.QTest.qWait(170)
        self.assertTrue(w.focus_action.isChecked())
        self.assertTrue(w.slice_holder.isVisible())
        self.assertFalse(w.trace_holder.isVisible())
        self.assertFalse(w.left_wrap.isVisible())
        self.assertTrue(w.btn_play.isVisible())
        w.slice_slider.editor.setValue(2)
        self.assertEqual(w.pos["shot"], 2)
        QtTest.QTest.keyClick(w, QtCore.Qt.Key_Escape)
        self.app.processEvents()
        self.assertEqual(w.body_split.sizes(), before)
        for on in (True, False):
            QtTest.QTest.keyClick(w, QtCore.Qt.Key_F8)
            self.app.processEvents()
            self.assertEqual(w.focus_action.isChecked(), on)
        self.assertTrue(w.trace_holder.isVisible())
        w._on_mode("recv")
        w.target_index.setValue(4)
        self.assertEqual(w.pos["shot"], 4)
        w._on_mode("time")
        self.assertTrue(w.target_index.isHidden())
        self.assertTrue(w.slice_info.isVisible())
        w.focus_action.trigger()
        w.clear_data()
        self.assertFalse(w.focus_action.isChecked())
        self.assertFalse(w.left_wrap.isVisible())
        self.assertTrue(w.slice_empty.isVisible())
        w.btn_sample.click()
        self.assertTrue(w.left_wrap.isVisible())

    def test_narrow_transport_wraps_and_recovers(self):
        w = self.w
        # Exercise both directions even on platforms with very wide fallback fonts.
        w.tools.setFixedWidth(404)
        QtTest.QTest.qWait(60)
        self.assertTrue(w.tools.wrapped)
        self.assertGreater(w.slice_slider.mapTo(w.tools, QtCore.QPoint()).y(), w.btn_play.y())
        self.assertLess(w.speed_combo.geometry().right(), w.chk_loop.x())
        self.assertTrue(w.slice_slider.rect().contains(w.slice_slider.editor.geometry()))
        self.assertGreater(w.playhead.width(), 80)
        w.tools.setFixedWidth(1010)
        QtTest.QTest.qWait(60)
        self.assertFalse(w.tools.wrapped)
        self.assertTrue(w.slice_slider.isVisible())

    def test_symmetric_and_asymmetric_scale_labels(self):
        from unittest.mock import PropertyMock
        w = self.w
        w.tools.setFixedWidth(1010)
        widths = []
        for limits, label in [((-1234, 4500), "-1.23e+03 … 4.5e+03"), ((-.913, .913), "±0.913"), ((-2, 7), "-2 … 7")]:
            with patch.object(type(w), "_clim", new_callable=PropertyMock, return_value=limits):
                w.tools.sync()
                self.app.processEvents()
                self.assertEqual(w.tools.scale.text(), label)
                self.assertTrue(w.tools.scale.isVisible())
                self.assertGreaterEqual(w.tools.scale.width(), w.tools.scale.sizeHint().width())
                widths.append(w.tools.scale.minimumWidth())
        self.assertLess(widths[1], widths[0])

    def test_raw_values_in_both_directions(self):
        d = ArrayViewDialog("wave", np.arange(120, dtype=float), self.w)
        d.show()
        QtTest.QTest.qWait(50)
        view = d.plot.getViewBox()
        point = view.mapViewToScene(QtCore.QPointF(45, 45))
        QtTest.QTest.mouseClick(d.plot.viewport(), QtCore.Qt.LeftButton,
                                pos=d.plot.mapFromScene(point))
        self.assertEqual(d.table.currentIndex().row(), 45)
        self.assertEqual(d.jump.value(), 45)
        d.table.selectRow(91)
        self.assertEqual(d.marker.value(), 91)
        d.jump.setValue(5)
        self.assertEqual(d.table.currentIndex().row(), 5)
        self.assertEqual(d.marker.value(), 5)
        d.close()

    def test_copy_scales_on_request(self):
        inputs = []
        for name in ["before.npy", "after.npy"]:
            path = self.folder / name
            np.save(path, np.ones((4, 6, 20), dtype="f4"))
            inputs.append((str(path), loaders.list_variables(path)))
        d = BatchImport(self.w, inputs)
        a, b = d.rows
        axes = b.axes.currentData()
        a.dt.setValue(3.25)
        a.dx.setValue(8.)
        a.ds.setValue(10.)
        self.assertNotEqual(a.dt.value(), b.dt.value())
        self.assertIn("标尺不同", d.note.text())
        d.share.click()
        self.assertEqual(d.selections()[1].scales, (.00325, 8., 10.))
        self.assertEqual(b.axes.currentData(), axes)
        self.assertFalse(d.note.text())

    def test_compact_export_and_connection(self):
        w = self.w
        w._settings.setValue("figure/endpoint", "https://example.test/v1/chat/completions")
        w._settings.setValue("figure/model", "test")
        d = ExportDialog([dict(label="A", vol=w.vol, pos=w.pos)], 0, self.folder,
                         "plot", line_styles=w.line_styles, parent=w)
        d.screen = w.screen  # exercise the side-by-side layout on the desktop fixture
        d.content_ctl.set_value("slice_image")
        d._on_content()
        d.show()
        self.assertFalse(d.figure_options().colorbar)
        self.assertLess(d.scroll.width(), 400)
        self.assertTrue(d.advanced.isHidden())
        d.btn_advanced.click()
        self.assertTrue(d.advanced.isVisible())
        self.assertTrue(d.studio.ai.isHidden())
        self.assertTrue(d.tick_options.isHidden())
        d.btn_ticks.click()
        self.assertTrue(d.tick_options.isVisible())
        d.spin_xtick.setValue(123.)
        d.chk_xedge.click()
        d.restore_ticks.click()
        self.assertNotEqual(d.spin_xtick.value(), 123.)
        self.assertFalse(d.chk_xedge.isChecked())
        ai = AssistantDialog(d)
        self.assertIn("测试版", d.studio.ai.text())
        self.assertEqual(ai.windowTitle(), d.studio.ai.text())
        ai.show()
        self.assertTrue(ai.key.isVisible())
        self.assertTrue(ai.config.isHidden())
        self.assertIn("example.test", ai.edit_server.text())
        ai.key.setText("dummy")
        ai.edit_server.click()
        self.assertTrue(ai.config.isVisible())
        ai.url.clear()
        self.assertFalse(ai.key.text())
        ai.close()
        d.close()

    def test_quality_summary_and_details(self):
        self.w._append_dataset(synthetic_volume(seed=2), "", "second")
        d = DifferencePanel(self.w, [0, 1])
        self.assertIn("RMS", d.summary.text())
        self.assertTrue(d.stats.isHidden())
        d.detail.click()
        self.assertFalse(d.stats.isHidden())
        self.assertTrue(d.summary.isHidden())
        self.assertIn("有效点", d.stats.text())
        self.assertIn(d.summary.text(), d.stats.text())
