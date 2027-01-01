"""Regression tests for reference projects, linked sections and in-place reload."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume
from seisview import figure_project, montage, view2d
from seisview.figure_marks import Mark
from seisview.panel_links import RangeDialog
from seisview.volume import display_face
from seisview.widgets import ExportDialog


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.w = self.window()
        self.path = self.root / "实验.npz"
        self.project = self.root / "对比.svfig"
        self.data = np.arange(8*6*32, dtype="f4").reshape(8, 6, 32)

    def window(self):
        w = make_window()
        w._view3d_failed = True
        w._settings = QtCore.QSettings(str(self.root / "test.ini"), QtCore.QSettings.IniFormat)
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.Type.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        return w

    def load(self):
        np.savez(self.path, x=self.data, y=2*self.data)
        spec = dict(key="y", shape=list(self.data.shape), roles=["recv", "shot", "time"],
                    scales=[.002, 12., 30.], remember=False)
        self.w.open_selections([str(self.path)], [spec])
        self.assertEqual(self.w.vol.shape, (6, 8, 32))

    def form(self, layout=0):
        w = self.w
        d = ExportDialog([dict(label=ds.key, vol=ds.vol, pos=ds.pos) for ds in w.datasets],
                         w.active, self.root, "out", line_styles=w.line_styles, mode=w.mode, parent=w)
        self.addCleanup(d.close)
        d.studio.bind(w.export_service.preview_figure, w.render_slots())
        d.content_ctl.set_value("slice_image")
        d._on_content()
        d.sheet.shapes.button(layout).click()
        return d

    def test_reference_tag_hover_and_edges_after_zoom(self):
        w = self.w
        w.btn_compare_sample.click()
        QtTest.QTest.qWait(320)
        view = w.panels[0].view
        vb = view.getViewBox()
        for column in (0, 71):
            w._on_pick(0, column, 45)
            if column:
                vb.scaleBy((.5, .5))
                vb.translateBy(x=1e6)
            QtTest.QTest.qWait(40)
            pt = QtCore.QPoint(round(view._line_pixel_x()), view.image_rect().center().y())
            QtTest.QTest.mouseMove(view.viewport(), pt)
            QtTest.QTest.qWait(35)
            self.assertTrue(view._tag.isVisible())
            self.assertFalse(w.panels[1].view._tag.isVisible())
            self.assertIn(f"R={column}", view._tag.toPlainText())
            tag = view._tag.sceneBoundingRect()
            self.assertTrue(vb.sceneBoundingRect().contains(tag))
            if column:
                self.assertLess(tag.right(), pt.x())
            else:
                self.assertGreater(tag.left(), pt.x())
            QtTest.QTest.mouseMove(view.viewport(), view.image_rect().center())
            self.assertFalse(view._tag.isVisible())
            self.assertTrue(view._line.isVisible())

    def test_fixed_sidebar_toggle_and_quick_reversal(self):
        w = self.w
        w.dataset_service.install_primary(synthetic_volume(), "", "A", show_3d=False)
        QtTest.QTest.qWait(330)
        toggle = w.btn_left_dock
        start = toggle.mapToGlobal(QtCore.QPoint())
        width = w.left_wrap.width()
        window_width = w.width()
        toggle.click()
        QtTest.QTest.qWait(350)
        self.assertEqual(start, toggle.mapToGlobal(QtCore.QPoint()))
        self.assertLess(w.left_wrap.width(), width)
        toggle.click()
        QtTest.QTest.qWait(60)
        toggle.click()
        QtTest.QTest.qWait(45)
        toggle.click()
        QtTest.QTest.qWait(400)
        self.assertEqual(start, toggle.mapToGlobal(QtCore.QPoint()))
        self.assertFalse(w._left_animating)
        self.assertAlmostEqual(w.left_wrap.width(), width, delta=2)
        self.assertAlmostEqual(w.width(), window_width, delta=1)
        self.assertTrue(w.work_host.layout().isEnabled())

    def test_three_panes_select_zoom_and_remove_by_slot(self):
        w = self.w
        w.dataset_service.install_primary(synthetic_volume(), "", "A", show_3d=False)
        for i in (1, 2):
            w._append_dataset(synthetic_volume(seed=i), "", str(i))
        QtTest.QTest.qWait(360)
        vs = [p.view for p in w.panels]
        x0, x1, y0, y1 = vs[0]._extent
        vs[1].setRange(xRange=(x0, x1*.6), yRange=(y0, y1*.8), padding=0)
        pt = vs[2].image_rect().center() + QtCore.QPoint(22, 12)
        QtTest.QTest.mouseClick(vs[2].viewport(), QtCore.Qt.LeftButton, pos=pt)
        QtTest.QTest.qWait(50)
        self.assertEqual(len({ds.pos["recv"] for ds in w.datasets}), 1)
        self.assertEqual(len({v._line.getXPos() for v in vs}), 1)
        for v in vs:
            np.testing.assert_allclose(v.viewRange(), vs[2].viewRange())
        w.chk_sync.setChecked(False)
        vs[0].setRange(xRange=(x0, x1*.6), padding=0)
        vs[0].rangeEdited.emit()
        self.assertNotEqual(vs[0].viewRange(), vs[1].viewRange())
        w.chk_sync.setChecked(True)
        self.assertEqual(vs[0].viewRange(), vs[1].viewRange())
        current = w.datasets[w.active]
        w.panels[1].remove_source.click()
        self.assertEqual([d.key for d in w.datasets], ["A", "2"])
        self.assertIs(current, w.datasets[w.active])
        w.panels[0].remove_source.click()
        self.assertEqual(len(w.datasets), 1)
        self.assertFalse(w.panels[0].remove_source.isVisible())

    def test_f5_retains_comparison_and_rejects_incompatible_data(self):
        self.load()
        w = self.w
        w._append_dataset(synthetic_volume(), "", "B")
        w._on_pick(0, 2, 10)
        QtTest.QTest.qWait(400)
        view = w.panels[0].view
        view.setRange(xRange=(12, 54), yRange=(.01, .05), padding=0)
        zoom, pos, other = view.viewRange(), dict(w.pos), w.datasets[1].vol
        refresh = w.file_refresh
        np.savez(self.path, x=self.data, y=self.data*3)
        refresh.check()
        self.assertTrue(refresh.reload_button.isVisible())
        refresh.dismiss()
        self.assertIsNone(refresh.pending)
        w.activateWindow()
        QtTest.QTest.qWait(50)
        QtTest.QTest.keyClick(w, QtCore.Qt.Key_F5)
        np.testing.assert_array_equal(w.vol.data, self.data.transpose(1, 0, 2)*3)
        self.assertEqual(pos, w.pos)
        self.assertEqual(view.viewRange(), zoom)
        self.assertIs(other, w.datasets[1].vol)
        self.assertEqual(w.table.current_info().key, "y")
        before = w.vol
        np.savez(self.path, y=self.data[0])
        self.assertFalse(refresh.refresh(0))
        self.assertIs(w.vol, before)
        self.assertTrue(refresh.reload_button.isVisible() or "刷新失败" in w.status.text())

    def test_link_editor_and_exported_windows(self):
        self.load()
        self.w._append_dataset(synthetic_volume(), "", "B")
        d = self.form(1)
        sheet = d.sheet
        sheet.fields[1][1].setCurrentIndex(0)
        dlg = RangeDialog(sheet.links)
        dlg.shots.setChecked(True)
        dlg.ranges.setChecked(True)
        dlg.clim.setChecked(False)
        for w, v in zip(dlg.rows[0], (2, 5, 3, 17)):
            w.setValue(v)
        dlg.rows[1][4].setText("-3")
        dlg.rows[1][5].setText("3")
        dlg.accept()
        self.assertTrue(dlg.result())
        sheet.fields[1][2].setValue(1)
        self.assertEqual(sheet.cells(), [(0, 1), (0, 1)])
        with patch.object(view2d, "build_slice_figure", wraps=view2d.build_slice_figure) as build:
            self.w.export_service.preview_figure(d)
        self.assertEqual(build.call_count, 2)
        a, b = build.call_args_list
        np.testing.assert_array_equal(a.args[0], self.data[2:6, 1, 3:18].T*2)
        self.assertEqual(a.args[1], b.args[1])
        self.assertEqual(b.args[3], (-3, 3))
        self.assertNotEqual(a.args[3], b.args[3])
        sheet.fields[1][1].setCurrentIndex(1)
        with self.assertRaises(montage.ExportError):
            montage.validate(self.w, d)

    def test_agc_window_keeps_full_trace_context(self):
        v = synthetic_volume()
        all_data = display_face(v, "shot", 1, agc_window=0)
        part = display_face(v, "shot", 1, window=(1, 6, 4, 18), agc_window=0)
        np.testing.assert_array_equal(part, all_data[4:19, 1:7])

    def test_round_trip_linked_demo_and_marks(self):
        w = self.w
        w.btn_compare_sample.click()
        d = self.form(3)
        d.sheet.links.shots = True
        d.sheet.links.ranges = True
        d.sheet.links.windows[0] = (1, 38, 40, 350)
        d.sheet.fields[1][2].setValue(5)
        d.sheet.share_axes.setChecked(True)
        d.spin_dpi.setValue(100)
        d.studio.sync()
        c = d.studio.canvas
        c.display(w.export_service.preview_figure(d, quick=True))
        c.commit([Mark("zoom", panel=2), Mark("arrow", panel=1)])
        c.selected = 0
        c.toggle_link()
        self.assertEqual(len(c.marks), 5)
        c.modify(zoom=3.5)
        self.assertEqual({m.zoom for m in c.marks if m.group}, {3.5})
        figure_project.save(d, self.project)
        before = w.export_service.preview_figure(d)
        with patch.object(w, "new_window") as launch:
            w.open_path(str(self.project))
            launch.assert_called_once_with([str(self.project)])
        self.reopen(before)

    def reopen(self, before):
        child = self.window()
        def check(dlg):
            figure_project.save(dlg, self.root/"second.svfig")
            self.assertEqual(json.loads(self.project.read_bytes()),
                             json.loads((self.root/"second.svfig").read_bytes()))
            self.assertEqual(before, child.export_service.preview_figure(dlg))
            return 0
        with patch.object(ExportDialog, "exec", check), patch.object(child, "_error") as errors:
            child.open_path(str(self.project))
        errors.assert_not_called()
        self.assertTrue((self.root/"second.svfig").is_file())

    def test_batch_annotations_and_wave_legend_roundtrip(self):
        self.w.btn_compare_sample.click()
        d = self.form()
        d.studio.canvas.commit([Mark("arrow")])
        d.studio.source.setCurrentIndex(0)
        d.studio.canvas.commit([Mark("zoom")])
        d.line_style_editor.names[0].setText("反射波")
        d.legend_pos.setCurrentIndex(d.legend_pos.findData("custom"))
        d.legend_x.setValue(22)
        for kind in ("slice_image", "wiggle_image"):
            d.content_ctl.set_value(kind)
            d._on_content()
            figure_project.save(d, self.project)
            self.reopen(self.w.export_service.preview_figure(d))

    def test_project_folder_save_and_recent(self):
        from PySide6.QtWidgets import QFileDialog
        self.load()
        d = self.form()
        self.w._settings.setValue("projects/directory", str(self.root))
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(self.project), "")) as choose:
            figure_project.save_dialog(d)
            self.assertEqual(Path(choose.call_args.args[2]), self.root / "out.svfig")
            figure_project.save_dialog(d)
            choose.assert_called_once()
        self.assertEqual(figure_project.recent(self.w), [str(self.project)])
        self.w._fill_recent_menu()
        projects = next(a.menu() for a in self.w.recent_menu.actions() if a.text() == "最近绘图工程")
        with patch.object(self.w, "new_window") as spawn:
            projects.actions()[0].trigger()
            spawn.assert_called_once_with([str(self.project)])
        self.w._settings.setValue("session/extra/other", "keep")
        self.w._fill_recent_menu()
        self.assertFalse(any("清除" in a.text() for a in self.w.recent_menu.actions()))
        for entry in self.w._recent_entries():
            self.w._forget_recent(entry)
        self.assertFalse(self.w._recent_entries())
        self.assertEqual(figure_project.recent(self.w), [str(self.project)])
        self.assertEqual(self.w._settings.value("session/extra/other"), "keep")
        self.assertTrue(self.project.is_file())

    def test_alias_survives_figure_project_and_export_picker(self):
        self.load()
        w = self.w
        w.tools.set_alias(0, "输入记录")
        def check(dialog):
            self.assertIn("输入记录", dialog.studio.source.itemText(0))
            self.assertIn("输入记录", dialog.sheet.fields[0][1].itemText(0))
            figure_project.save(dialog, self.project)
            return 0
        with patch.object(ExportDialog, "exec", check):
            w.export_service.open_dialog()
        saved = figure_project.parse(self.project)
        self.assertEqual(saved["sources"][0]["alias"], "输入记录")
        self.assertEqual(saved["sources"][0]["name"], w.vol.name)
        child = self.window()
        with patch.object(child.export_service, "open_dialog"):
            child.open_path(str(self.project))
        self.assertEqual(child.datasets[0].alias, "输入记录")
        self.assertEqual(child.datasets[0].key, "y")

    def test_geometry_choice_defaults_to_the_original_for_seismic_sources(self):
        from seisview import export, loaders
        from seisview.volume import SeisVolume
        path = self.root / "固定排列.sgy"
        export.export(path, self.data, "sgy", geometry="fixed", dx=10, ds=20)
        v = SeisVolume("固定排列", self.data, **loaders.load_meta(path, "seismic"))
        w = self.w
        w._install_primary(v, str(path), "seismic")
        d = ExportDialog([dict(label=v.name, vol=v, pos=w.datasets[0].pos)], 0,
                         self.root, "output", source_path=str(path), parent=w)
        self.addCleanup(d.close)
        d.studio.bind(w.export_service.preview_figure, w.render_slots())
        d.content_ctl.set_value("volume")
        d._on_content()
        d.combo_fmt.setCurrentIndex(d.combo_fmt.findData("sgy"))
        self.assertEqual(d.geometry_mode(), "original")
        self.assertTrue(d.spin_dt_us.isHidden())
        self.assertIn("原始道头", d.receipt.note.text())
        d.geometry_choice.setCurrentIndex(d.geometry_choice.findData("fixed"))
        self.assertIn("S1 → R2", d.geometry_hint.text())
        self.assertFalse(d.spin_dt_us.isHidden())
        d.geometry_choice.setCurrentIndex(d.geometry_choice.findData("rolling"))
        self.assertIn("每炮取 R0", d.summary())
        self.assertIn("随炮移动", d.receipt.note.text())

    def test_replaced_source_requires_a_decision_even_with_matching_size_and_time(self):
        import os
        from unittest.mock import Mock
        self.load()
        figure_project.save(self.form(), self.project)
        old = self.path.stat()
        source = figure_project.reference(self.w.datasets[0])
        np.savez(self.path, x=self.data, y=7*self.data)
        os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.assertEqual(self.path.stat().st_size, old.st_size)
        with self.assertRaisesRegex(ValueError, "变化"):
            figure_project.parse(self.project)
        with self.assertRaisesRegex(ValueError, "变化"):
            figure_project._read_source(source, Mock(), None)
        with self.assertRaises(figure_project.tasks.Cancelled):
            figure_project.parse(self.project, changed=lambda _: None)
        data = figure_project.parse(self.project, changed=lambda p: p)
        ctx = Mock()
        ctx.cancelled.return_value = False
        vol, _ = figure_project._read_source(data["sources"][0], ctx, ("auto", 1.))
        np.testing.assert_equal(vol.data, (7*self.data).transpose(1, 0, 2))

    def test_relative_paths_and_custom_axes(self):
        self.load()
        d = self.form()
        d.combo_lang.setCurrentIndex(1)
        d.edit_xlabel.setText("Custom X")
        d.title_edit.setText("Shot 3")
        d.spin_font_pt.setValue(8.4)
        d.levels.mode.setCurrentIndex(d.levels.mode.findData("manual"))
        d.levels.low.setText("-2.1")
        d.levels.high.setText("3e2")
        figure_project.save(d, self.project)
        saved = json.loads(self.project.read_bytes())
        self.assertEqual(saved["sources"][0]["path"], self.path.name)
        self.reopen(self.w.export_service.preview_figure(d))
        self.path.rename(self.root/"moved.npz")
        with self.assertRaises(FileNotFoundError):
            figure_project.parse(self.project)
        moved = figure_project.parse(self.project, lambda _: self.root/"moved.npz")
        self.assertEqual(Path(moved["sources"][0]["path"]).name, "moved.npz")
