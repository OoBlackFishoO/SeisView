"""Exercise the figure editor through real Qt controls and the export writers."""
from pathlib import Path
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from xml.etree import ElementTree
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest
from seisview.figure_assistant import AssistantDialog, controls, endpoint, parse_response

from golden_utils import ensure_app, make_window
from seisview import __version__, view2d
from seisview.volume import SeisVolume
from seisview.export import ExportError
from seisview.widgets import ExportDialog


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.win = w = make_window()
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.Type.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._view3d_failed = True
        data = np.linspace(-1, 1, 48*128, dtype="f4").reshape(1, 48, 128)
        w._install_primary(SeisVolume("first", data), "", "A")
        w._append_dataset(SeisVolume("second", -data), "", "B")
        self.service = w.export_service
        self.dlg = d = ExportDialog(
            [dict(label=ds.key, vol=ds.vol, pos=ds.pos) for ds in w.datasets],
            w.active, self.path, "out", line_styles=w.line_styles, parent=w)
        self.addCleanup(d.close)
        d.studio.bind(self.service.preview_figure, w.render_slots())
        self.select("slice_image")

    def select(self, mode):
        self.dlg.content_ctl.set_value(mode)
        self.dlg._on_content()

    def test_proof_distinguishes_batch_from_composition(self):
        d = self.dlg
        d.show()
        d.combo_scope.setCurrentIndex(d.combo_scope.findData("all"))
        d.studio.refresh()
        self.assertIn("2 张", d._ok.text())
        self.assertIn("/2", d.studio.preview_title.text())
        d.studio.source.setCurrentIndex(1 - d.studio.source.currentIndex())
        self.assertTrue(d.studio.canvas.pending)
        d.studio.refresh()
        self.assertFalse(d.studio.canvas.pending)
        d.sheet.shapes.button(1).click()
        d.studio.refresh()
        self.assertIn("拼图", d.studio.preview_title.text())
        self.assertIn("1 个 PNG", d.scale_label.text())
        self.assertNotIn("2 张", d._ok.text())

    def test_invalid_levels_keep_last_valid_proof_and_focus_input(self):
        d = self.dlg
        d.show()
        d.levels.mode.setCurrentIndex(d.levels.mode.findData("manual"))
        d.levels.low.setText("-2")
        d.levels.high.setText("2")
        d.studio.refresh()
        image = d.studio.canvas.image
        self.assertFalse(image.isNull())
        d.levels.low.setText("3")
        d.studio.refresh()
        self.assertEqual(d.studio.canvas.image, image)
        self.assertIn("预览暂停", d.studio.note.text())
        d._validate()
        self.assertIs(d._failed_field, d.levels.low)
        d.levels.low.setText("-1")
        self.assertFalse(d.error.text())
        d.studio.refresh()
        self.assertNotIn("预览暂停", d.studio.note.text())

    def test_conversion_receipt_reuses_first_slice(self):
        d = self.dlg
        self.select("slices")
        d.combo_scope.setCurrentIndex(d.combo_scope.findData("all"))
        d.show()
        self.assertEqual(sum(not name.isHidden() for name, _ in d.receipt.rows), 2)
        item = d.receipt.samples.item(0, 0)
        self.assertIsNotNone(item)
        d.edit_name.setText("shot")
        self.assertIs(item, d.receipt.samples.item(0, 0))
        self.assertTrue(d.studio.save_project.isHidden())

    def test_return_to_default_resizes_each_layout(self):
        d = self.dlg
        for layout in range(4):
            d.sheet.shapes.button(layout).click()
            initial = d.figure_options()
            for key in ("column", "paper"):
                d.studio.buttons[key].click()
                self.assertFalse(d.auto_frame.isChecked())
                d.spin_font_pt.setValue(8)
                d.spin_line_pt.setValue(2)
                d.spin_dpi.setValue(450)
                d.studio.buttons["default"].click()
                self.assertTrue(d.auto_frame.isChecked() and d.auto_font.isChecked())
                self.assertEqual(initial, d.figure_options())

    def test_preview_coalesces_styles_and_waits_for_drag(self):
        d = self.dlg
        d.show()
        self.app.processEvents()
        studio = d.studio
        studio.refresh()
        studio.schedule()
        short = studio.timer.interval()
        d.sheet.shapes.button(2).click()
        self.assertGreater(studio.timer.interval(), short)
        studio.canvas.panning = (None, None)
        studio.refresh()
        self.assertTrue(studio.timer.isActive())
        studio.canvas.panning = None
        studio.refresh()
        self.assertFalse(studio.timer.isActive())
        self.assertFalse(studio.canvas.image.isNull())

    def test_inline_zoom_pan_and_per_source_export(self):
        from seisview.figure_marks import Mark
        d = self.dlg
        self.assertEqual(d.dataset_scope(), "all")
        d.show()
        self.app.processEvents()
        d.studio.refresh()
        canvas = d.studio.canvas
        original = d.figure_options()
        canvas.commit([Mark("arrow")])
        p = QtCore.QPointF(canvas.rect().center())
        qt = QtCore.Qt
        self.app.sendEvent(canvas, QtGui.QWheelEvent(
            p, canvas.mapToGlobal(p), QtCore.QPoint(), QtCore.QPoint(0, 720),
            qt.NoButton, qt.NoModifier, qt.ScrollUpdate, False))
        self.assertGreater(canvas.factor, 1.)
        before = canvas.image_rect()
        a = p.toPoint() + QtCore.QPoint(64, 23)
        b = a + QtCore.QPoint(33, -45)
        QtTest.QTest.mousePress(canvas, qt.LeftButton, pos=a)
        QtTest.QTest.mouseMove(canvas, b)
        QtTest.QTest.mouseRelease(canvas, qt.LeftButton, pos=b)
        self.assertNotEqual(before, canvas.image_rect())
        self.assertEqual(d.figure_options(), original)
        d.studio.fit.click()
        self.assertEqual(canvas.factor, 1.)
        d.studio.source.setCurrentIndex(0)
        self.assertFalse(canvas.marks)
        canvas.commit([Mark("zoom")])
        d.combo_fmt.setCurrentIndex(d.combo_fmt.findData("svg"))
        paths = self.service.export_figures(d, lambda *_: None)
        # One extra inset only on the first dataset.
        self.assertEqual([Path(f).read_text(encoding="utf8").count("<image") for f in paths], [2, 1])

    def test_line_scope_and_custom_legend(self):
        d = self.dlg
        for kind, build in (("wiggle_image", self.service.build_wiggle_plot),
                            ("wave_image", self.service.build_wave_plot)):
            self.select(kind)
            d.combo_overlay.setCurrentIndex(0)
            d.chk_legend.setChecked(True)
            d.line_style_editor.names[0].setText("原始记录")
            d.legend_pos.setCurrentIndex(d.legend_pos.findData("custom"))
            d.legend_x.setValue(60)
            d.legend_y.setValue(15)
            self.assertEqual(d.figure_options().legend_anchor, (.6, .15))
            plot = build(d)
            self.assertEqual([label.text for _, label in plot.getPlotItem().legend.items],
                             ["原始记录", "second"])
            plot.deleteLater()
            for enabled in (False, True):
                d.chk_legend.setChecked(enabled)
                if enabled:
                    d.combo_overlay.setCurrentIndex(1)
                plot = build(d)
                self.assertIsNone(plot.getPlotItem().legend)
                plot.deleteLater()

    def test_all_styles_leave_colorbar_opt_in(self):
        from seisview.figure_options import ExportFigureOptions
        d = self.dlg
        self.assertFalse(ExportFigureOptions().colorbar)
        for checked in (False, True, False):
            d.chk_colorbar.setChecked(checked)
            for key, button in d.studio.styles.buttons.items():
                button.click()
                self.assertEqual(d.figure_options().colorbar, checked, key)
                self.assertEqual(d.combo_cbar_pos.isHidden(), not checked or d.sheet.enhanced())
            for button in d.studio.buttons.values():
                button.click()
                self.assertEqual(d.figure_options().colorbar, checked)

    def test_display_controls_keep_unrelated_views_and_sidebar_stable(self):
        w = self.win
        viewport = w.left_body.viewport()
        width = viewport.width()
        with patch.object(w, "_refresh_trace") as trace, patch.object(w, "_refresh_faces") as faces:
            w.wave_mode.set_value("overlay")
            w.gain.set_value(145)
            w._refresh_wiggles()
            faces.assert_not_called()
            w.chk_agc.click()
            w.chk_agc.click()
            w.clim_combo.setCurrentIndex(w.clim_combo.findData("manual"))
            trace.assert_not_called()
        for on in (False, True, False):
            w._set_all_groups(on, animate=False)
            self.app.processEvents()
            self.assertEqual(viewport.width(), width)

    def test_recipes_and_residual_scales(self):
        d = self.dlg
        before = self.win._display_settings()
        d.studio.styles.buttons["difference"].click()
        self.assertTrue(d.sheet.residual())
        self.assertEqual(d.sheet.cells(), [(0, 0), (1, 0)])
        self.assertTrue(d.sheet.fields[2][0].isHidden())
        calls = []
        build = view2d.build_slice_figure

        def capture(data, extent, cmap, limits, *args, **kwargs):
            calls.append((data, cmap, limits))
            return build(data, extent, cmap, limits, *args, **kwargs)

        with patch.object(view2d, "build_slice_figure", capture):
            for quick in (True, False):
                self.service.preview_figure(d, quick=quick)
        for a, b, c in (calls[:3], calls[3:]):
            self.assertEqual(a[1:], b[1:])
            self.assertEqual(c[1:], a[1:])
            np.testing.assert_allclose(c[0], b[0]-a[0])
        self.assertEqual(calls[2][2], calls[5][2])
        d.combo_cmap.set_cmap("seismic")
        d.sheet.enhance.click()
        with patch.object(view2d, "build_slice_figure", capture):
            self.service.preview_figure(d, quick=True)
        self.assertEqual({c[1] for c in calls[-3:]}, {"seismic"})
        self.assertNotEqual(calls[-1][2], calls[-2][2])
        d.sheet.enhance.click()
        self.assertEqual(before, self.win._display_settings())
        self.win.datasets[1].vol.dx *= 2
        with self.assertRaisesRegex(ExportError, "dx"):
            self.service.preview_figure(d, quick=True)
        d.sheet.delta.click()
        self.assertEqual(len(d.sheet.cells()), 3)
        self.assertFalse(d.sheet.fields[2][0].isHidden())
        d.sheet.shapes.button(1).click()
        self.assertEqual(d.sheet.shape(), (1, 2))
        d.studio.styles.buttons["paper"].click()
        self.assertEqual(d.combo_cmap.cmap(), "gray")
        self.assertEqual(d.sheet.shape(), (1, 2))
        self.assertFalse(d.chk_colorbar.isChecked())

    def test_markers_and_template_scope(self):
        d = self.dlg
        s = d.studio
        s.styles.store = QtCore.QSettings(str(self.path/"styles.ini"), QtCore.QSettings.IniFormat)
        styles = s.styles
        self.assertEqual(set(styles.buttons), {"paper", "difference"})
        styles.buttons["paper"].click()
        styles.save("论文")
        d.title_edit.setText("private")
        d.spin_w_mm.setValue(142)
        d.combo_cmap.set_cmap("seismic")
        styles.save("红蓝")
        styles.reload()
        self.assertEqual(list(styles.templates), ["红蓝", "论文"])
        self.assertNotIn("private", styles.store.value("figure/templates"))
        styles.tiles[1].click()
        self.assertEqual(d.spin_w_mm.value(), 180)
        self.assertEqual(d.title_edit.text(), "private")
        self.assertEqual(d.combo_cmap.cmap(), "gray")
        styles.restore("红蓝")
        self.assertEqual(d.spin_w_mm.value(), 142)
        self.assertEqual(d.combo_cmap.cmap(), "seismic")

    def test_saving_from_a_stale_dialog_keeps_other_window_edits(self):
        styles = self.dlg.studio.styles
        path = str(self.path / "shared-templates.ini")
        styles.store = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
        styles.save("A")
        other = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
        other.setValue("figure/templates", json.dumps({"B": styles.templates["A"]}))
        other.sync()
        styles.save("C")
        self.assertEqual(list(styles.templates), ["C", "B"])

    def test_named_template_migration_and_management(self):
        d = self.dlg
        styles = d.studio.styles
        store = QtCore.QSettings(str(self.path/"templates.ini"), QtCore.QSettings.IniFormat)
        styles.store = store
        styles.save("old")
        store.setValue("figure/style", json.dumps(styles.templates["old"]))
        store.remove("figure/templates")
        styles.reload()
        self.assertEqual(list(styles.templates), ["我的样式"])
        from PySide6 import QtWidgets
        with patch.object(QtWidgets.QInputDialog, "getText", return_value=("常用", True)):
            styles.prompt("我的样式")
        self.assertEqual(list(styles.templates), ["常用"])
        d.spin_w_mm.setValue(123)
        styles.save("常用")
        styles.save("second")
        styles.save("third")
        styles._menu()
        # Keep the QAction wrapper alive while accessing its submenu in PySide6.
        actions = styles.menu.actions()
        submenu = actions[-1].menu()
        submenu.actions()[0].trigger()
        self.assertEqual(styles.tiles[0].text(), "常用")
        for _ in range(3):
            styles._menu()
            self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            self.assertEqual(len(styles.menu.findChildren(QtWidgets.QMenu)), len(styles.templates))
        with patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes):
            for name in list(styles.templates):
                styles.remove(name)
        styles.reload()
        self.assertFalse(styles.templates)
        self.assertIn("保存", styles.tiles[0].text())

    def test_expand_and_switch_tasks(self):
        d = self.dlg
        d.show()
        d.studio.expand.click()
        self.assertTrue(d.scroll.isHidden())
        self.select("volume")
        self.assertFalse(d.scroll.isHidden())
        self.assertFalse(d.studio.expand.isChecked())
        d.formats.buttons["mat"].click()
        self.assertEqual(d.fmt(), "mat")
        self.assertIn("MAT", d._ok.text())

    def test_edit_annotations_and_export(self):
        d = self.dlg
        d.combo_scope.setCurrentIndex(0)
        c = d.studio.canvas
        d.show()
        self.app.processEvents()
        d.studio.refresh()
        self.assertFalse(c.image.isNull(), c.message)

        def drag(panel, start, end):
            rect = c.area(panel)
            def at(x, y):
                return (rect.topLeft()+QtCore.QPointF(x*rect.width(), y*rect.height())).toPoint()
            QtTest.QTest.mousePress(c, QtCore.Qt.LeftButton, pos=at(*start))
            QtTest.QTest.mouseMove(c, at(*end))
            QtTest.QTest.mouseRelease(c, QtCore.Qt.LeftButton, pos=at(*end))

        c.modes.button(1).click()
        drag(0, (.1,.2), (.4,.3))
        c.modify(color="#cb4022")
        c.head.setValue(15)
        c.width_box.setValue(2)
        drag(0, (.4,.3), (.55,.45))
        self.assertEqual(c.marks[0].head, 15)
        self.assertEqual(c.marks[0].width, 2)
        self.assertAlmostEqual(c.marks[0].b[0], .55, delta=.02)
        c.modes.button(2).click()
        drag(0, (.1,.35), (.24,.48))
        c.shape.setCurrentIndex(2)
        c.zoom.setValue(3)
        self.assertEqual(c.marks[1].shape, "circle")
        self.assertEqual(c.marks[1].zoom, 3)
        c.undo.click()
        self.assertEqual(c.marks[1].zoom, 2)
        c.redo.click()
        self.assertEqual(c.marks[1].zoom, 3)
        m = c.marks[1]
        drag(0, m.center, (.71,.72))
        self.assertAlmostEqual(c.marks[1].center[0], .71, delta=.02)
        self.assertEqual(c.marks[1].a, m.a)
        c.delete.click()
        self.assertEqual(len(c.marks), 1)
        c.undo.click()
        self.assertEqual(len(c.marks), 2)
        for layout in (0, 1):
            if layout:
                d.sheet.shapes.button(1).click()
                d.studio.refresh()
                self.assertFalse(c.marks)
                c.modes.button(2).click()
                drag(1, (.2,.2), (.35,.4))
                self.assertEqual(c.marks[0].panel, 1)
            for fmt in ("png", "svg"):
                d.combo_fmt.setCurrentIndex(d.combo_fmt.findData(fmt))
                path, = self.service.export_figures(d, lambda *_: None)
                if fmt == "svg":
                    self.assertEqual(len(ElementTree.parse(path).findall(".//{*}image")), 2+layout)
                    if not layout:
                        self.assertIn("#cb4022", Path(path).read_text("utf8"))
                else:
                    img = QtGui.QImage(path)
                    self.assertEqual((img.width(), img.height()), d.figure_options().pixel_size())
        d.sheet.shapes.button(0).click()
        self.assertEqual(len(c.marks), 2)

    def test_drag_hints_and_render_settings_do_not_rebuild_ui(self):
        w = self.win
        tree = w.work_tree
        src, dst = w.panels
        w._begin_drag(src.header, src, src.header.mapToGlobal(src.header.rect().center()))
        for panel in (dst, src, dst):
            w._move_drag(panel.mapToGlobal(panel.rect().center()))
            self.assertEqual(w._drag["intent"] is not None, panel is dst)
            self.assertIs(w.work_tree, tree)
        w.docking.cancel(immediate=True)
        self.assertIsNone(w.docking.overlay)
        with patch.object(w, "_sync_controls") as sync:
            w.chk_agc.click()
            w.chk_agc.click()
            sync.assert_not_called()

    def test_presets_keep_user_text_destination_and_screen_style(self):
        d = self.dlg
        before = self.win._display_settings()
        lines = d.line_styles()
        d.title_edit.setText("同相轴")
        d.edit_xlabel.setText("Distance")
        d.combo_fmt.setCurrentIndex(d.combo_fmt.findData("svg"))
        path = str(self.path / "my.svg")
        d.path_edit.setText(path)
        d.combo_cmap.set_cmap("gray")
        self.assertEqual(d.figure_options().cmap, "gray")
        self.assertEqual(d.line_styles(), lines)
        self.select("wave_image")
        self.assertEqual(d.fmt(), "svg")
        d.studio.buttons["column"].click()
        d.studio.buttons["default"].click()
        self.assertEqual(d.line_styles(), lines)
        self.assertEqual(d.figure_options().cmap, "gray")
        self.assertEqual(d.figure_options().pixel_size(), (2126, 1535))
        self.assertEqual(self.win._display_settings(), before)
        self.assertEqual(d.path(), path)
        self.assertEqual(d.title_edit.text(), "同相轴")
        self.assertEqual(d.edit_xlabel.text(), "Distance")
        d.spin_w_mm.setValue(110)
        self.assertFalse(any(b.isChecked() for b in d.studio.buttons.values()))
        d.studio.buttons["column"].click()
        opt = d.figure_options()
        self.assertEqual((opt.width_mm, opt.dpi, opt.font_pt), (90, 600, 8))

    def test_proof_is_debounced_bounded_and_does_not_write(self):
        d = self.dlg
        calls = []

        def proof(dialog, quick):
            calls.append((dialog.title_edit.text(), quick))
            return QtGui.QImage(24, 16, QtGui.QImage.Format.Format_RGB32)

        d.studio.render = proof
        d.show()
        self.assertTrue(d.advanced.isHidden())
        for text in ("a", "ab", "abc"):
            d.title_edit.setText(text)
        QtTest.QTest.qWait(380)
        self.assertEqual(calls, [("abc", True)])
        d.btn_advanced.click()
        self.assertTrue(d.advanced.isVisible())
        d.spin_dpi.setValue(600)
        d.spin_w_mm.setValue(500)
        self.assertLessEqual(max(self.service._render_options(d, True).pixel_size()), 1200)
        self.assertEqual(d.figure_options().pixel_size()[0], 11811)
        self.select("volume")
        self.assertFalse(d.studio.timer.isActive())
        self.assertTrue(d.studio.panel.isHidden())
        self.assertEqual(list(self.path.iterdir()), [])

    def test_preview_source_does_not_change_batch_or_active_source(self):
        w, d = self.win, self.dlg
        d.combo_scope.setCurrentIndex(1)
        active = w.active
        targets = list(self.service.output_paths(d))
        self.assertEqual(len(targets), 2)
        with patch.object(w, "_panel_image", wraps=w._panel_image) as get_image:
            for k in (0, 1):
                d.studio.source.setCurrentIndex(k)
                proof = self.service.preview_figure(d, quick=True)
                self.assertLessEqual(proof.width(), 1200)
                get_image.assert_called_with(k, full=False)
            d.combo_scope.setCurrentIndex(0)
            full = self.service.preview_figure(d)
            get_image.assert_called_with(active, full=True)
            self.assertEqual((full.width(), full.height()), d.figure_options().pixel_size())
        self.assertEqual(w.active, active)
        self.assertFalse(list(self.path.iterdir()))

    def test_default_section_geometry_and_explicit_units(self):
        d = self.dlg
        opt = d.figure_options()
        self.assertEqual((opt.language, opt.x_numbers_side, opt.xlabel_side), ("zh", "top", "top"))
        self.assertTrue(opt.ticks_inside and opt.centered_axis and opt.sample_axis)
        self.assertFalse(opt.colorbar or d.sheet.active())
        self.assertEqual(opt.width_mm, opt.height_mm)
        vol = self.win.vol
        extent, x, y, _ = opt.section_axes(vol, "shot", 0)
        self.assertEqual((x, y), ("横向距离 (m)", "时间采样点序号"))
        self.assertEqual(extent, (-vol.nr*vol.dx/2, vol.nr*vol.dx/2, -.5, vol.nt-.5))
        self.select("wave_image")
        self.assertEqual(d.figure_options().xlabel_side, "bottom")
        self.select("slice_image")
        d.combo_xaxis.setCurrentIndex(0)
        d.combo_yaxis.setCurrentIndex(1)
        self.assertEqual(d.figure_options().section_axes(vol, "shot", 0)[0], vol.extent_of("shot"))
        self.assertEqual(d.unit_ytick.text(), "s")
        d.spin_h_mm.setValue(110)
        d.sheet.shapes.button(2).click()
        self.assertEqual(d.spin_h_mm.value(), 110)
        self.assertFalse(d.auto_frame.isChecked())
        d.auto_frame.click()
        self.assertTrue(d.auto_frame.isChecked())
        self.assertAlmostEqual(d.spin_h_mm.value(), .37 * d.spin_w_mm.value())

    def test_type_follows_cell_size_not_dpi(self):
        d = self.dlg
        fonts = []
        for index in (0, 1, 2, 3, 0):
            d.sheet.shapes.button(index).click()
            font = d.figure_options().font_pt
            fonts.append(font)
            self.assertEqual(self.service._render_options(d, True).font_pt, font)
            self.assertIn(f"{font:g} pt", d.studio.size.text())
        self.assertEqual(fonts, [14, 7.8, 5.9, 7.8, 14])
        d.spin_dpi.setValue(600)
        self.assertEqual(d.figure_options().font_pt, 14)
        d.spin_w_mm.setValue(145)
        self.assertLess(d.figure_options().font_pt, 14)
        d.sheet.shapes.button(3).click()
        square = d.figure_options().font_pt
        d.spin_h_mm.setValue(60)
        self.assertLess(d.figure_options().font_pt, square)
        d.auto_frame.click()
        self.assertEqual(d.figure_options().font_pt, square)
        self.select("wiggle_image")
        self.assertAlmostEqual(d.figure_options().font_pt, square, delta=.3)
        self.select("wave_image")
        self.assertGreater(d.figure_options().font_pt, square)

    def test_font_override_presets_and_ai_undo(self):
        d = self.dlg
        d.spin_font_pt.setValue(9.5)
        self.assertFalse(d.auto_font.isChecked())
        d.studio.styles.buttons["difference"].click()
        self.assertEqual(d.figure_options().font_pt, 9.5)
        d.studio.apply("paper")
        self.assertEqual(d.figure_options().font_pt, 9.5)
        d.auto_font.click()
        auto = d.figure_options()
        self.assertLess(auto.font_pt, 9.5)
        d.studio.commit_suggestion(controls(d), {"font_pt": 7., "width_mm": 157.})
        self.assertFalse(d.auto_font.isChecked())
        self.assertEqual(d.figure_options().font_pt, 7.)
        d.studio.undo.click()
        self.assertTrue(d.auto_font.isChecked())
        self.assertEqual(d.figure_options(), auto)
        d.studio.apply("column")
        self.assertEqual(d.figure_options().font_pt, 5)
        self.assertIn("最小字号", d.studio.note.text())
        d.studio.apply("paper")
        self.assertEqual(d.figure_options().font_pt, 5.9)

    def test_templates_keep_font_mode_and_legacy_sizes(self):
        d = self.dlg
        styles = d.studio.styles
        styles.store = QtCore.QSettings(str(self.path/"font.ini"), QtCore.QSettings.IniFormat)
        styles.save("auto")
        d.spin_font_pt.setValue(9)
        d.spin_line_pt.setValue(.8)
        styles.save("fixed")
        d.sheet.shapes.button(2).click()
        styles.restore("auto")
        self.assertTrue(d.auto_font.isChecked())
        self.assertEqual(d.figure_options().font_pt, 5.9)
        styles.restore("fixed")
        self.assertFalse(d.auto_font.isChecked())
        self.assertEqual(d.figure_options().font_pt, 9)
        d.sheet.shapes.button(3).click()
        self.assertEqual(d.figure_options().line_width_pt, .8)
        for k in ("auto_font", "auto_line"):
            styles.templates["auto"].pop(k)
        styles.restore("auto")
        self.assertEqual(d.figure_options().font_pt, 14)
        self.assertFalse(d.auto_font.isChecked())

    def test_narrow_panel_auto_ticks_leave_space_for_negative_numbers(self):
        axis = view2d._PaperAxis("top")
        self.addCleanup(axis.deleteLater)
        font = QtGui.QFont("Arial")
        font.setPixelSize(42)
        axis.setStyle(tickFont=font)
        _, ticks = axis.tickValues(-450., 450., 395)[0]
        self.assertIn(0., ticks)
        self.assertGreaterEqual(len(ticks), 2)
        metrics = QtGui.QFontMetricsF(font)
        for a, b in zip(ticks, ticks[1:]):
            space = 395 * (b - a) / 900
            self.assertGreater(space, metrics.horizontalAdvance(f"{a:g}"))
        axis.setTickSpacing(levels=[(200., 0.)])
        self.assertEqual(list(axis.tickValues(-450., 450., 395)[0][1]),
                         [-400., -200., 0., 200., 400.])

    def test_levels_match_preview_export_and_leave_workspace_alone(self):
        d, w = self.dlg, self.win
        w.clim_combo.setCurrentIndex(w.clim_combo.findData("manual"))
        w.spin_manual.setValue(2)
        w.contrast.set_value(200)
        w._flush_contrast()
        before = self.service._snapshot()
        with patch("seisview.view2d.build_slice_figure", wraps=view2d.build_slice_figure) as draw:
            self.service.preview_figure(d, quick=True)
            np.testing.assert_allclose(draw.call_args.args[3], (-1, 1))
            d.levels.adjust.setValue(10)
            self.service.preview_figure(d, quick=True)
            np.testing.assert_allclose(draw.call_args.args[3], (-.5, .5))
            d.combo_cmap.set_cmap("gray")
            d.levels.mode.setCurrentIndex(d.levels.mode.findData("manual"))
            d.levels.low.setText("-1.4e-3")
            d.levels.high.setText("0.7")
            for layout in (0, 3):
                d.sheet.shapes.button(layout).click()
                for fmt in ("png", "svg"):
                    d.combo_fmt.setCurrentIndex(d.combo_fmt.findData(fmt))
                    draw.reset_mock()
                    self.service.preview_figure(d, quick=True)
                    self.service.export_figures(d, lambda *_: None)
                    self.assertEqual(len(draw.call_args_list), 8 if layout else 3)
                    for call in draw.call_args_list:
                        self.assertEqual(call.args[2:4], ("gray", (-.0014, .7)))
            d.levels.reset.click()
            self.assertEqual(d.levels.mode.currentData(), "screen")
            self.assertEqual(d.levels.adjust.value(), 0)
            self.assertIsNone(d.figure_options().cmap)
            self.assertEqual(before, self.service._snapshot())

    def test_levels_percentile_and_validation(self):
        d = self.dlg
        d.levels.mode.setCurrentIndex(d.levels.mode.findData("p98"))
        self.service.preview_figure(d, quick=True)
        np.testing.assert_allclose(d.levels.last, (-.98, .98), atol=.001)
        d.levels.mode.setCurrentIndex(d.levels.mode.findData("symmetric"))
        d.levels.high.setText("3e-8")
        self.assertEqual(d.levels.manual_limits(), (-3e-8, 3e-8))
        for invalid in ("NaN", "Inf", "0", "-1", "foo"):
            d.levels.high.setText(invalid)
            with self.assertRaises(ValueError):
                d.levels.manual_limits()
        d.levels.mode.setCurrentIndex(d.levels.mode.findData("manual"))
        d.levels.low.setText("5")
        d.levels.high.setText("4")
        with patch.object(d, "_confirm") as confirm:
            d._validate()
            confirm.assert_not_called()
            self.assertIn("下限", d.error.text())

    def test_grayscale_reaches_png_and_svg(self):
        d = self.dlg
        d.combo_cmap.set_cmap("gray")
        self.assertEqual(set(d.SUFFIX), {"png","svg","npy","npz","mat","sgy","su"})
        for fmt in ("png", "svg"):
            d.combo_fmt.setCurrentIndex(d.combo_fmt.findData(fmt))
            files = self.service.export_figures(d, lambda *_: None)
            self.assertTrue(all(Path(f).stat().st_size > 0 for f in files))
            if fmt == "png":
                image = QtGui.QImage(files[0])
                self.assertEqual((image.width(), image.height()), d.figure_options().pixel_size())
                pixel = image.pixelColor(image.width()//3, image.height()//3)
                self.assertEqual(pixel.red(), pixel.green())
                self.assertEqual(pixel.green(), pixel.blue())
                self.assertTrue(0 < pixel.red() < 255)
            elif fmt == "svg":
                self.assertIn('width="180mm"', Path(files[0]).read_text("utf8"))

    def test_slice_folder_round_trip_preserves_custom_filename(self):
        d = self.dlg
        d.path_edit.setText(str(self.path / "comparison.png"))
        d.output_paths = lambda: self.service.output_paths(d)
        self.select("slices")
        d.combo_scope.setCurrentIndex(1)
        self.assertEqual(Path(d.path()), self.path)
        self.assertIn("2 个 NPY 文件", d.scale_label.text())
        self.assertIn("_d1", d.slice_preview.text())
        self.select("slice_image")
        self.assertEqual(Path(d.path()), self.path / "comparison.png")

    def test_sample_and_version_label(self):
        w = self.win
        w.clear_data()
        w._show_3d_on_open = False
        w.btn_sample.click()
        self.assertFalse(w._content_shown["right"])
        self.assertEqual(w.version_label.text(), "v"+__version__)
        strip = w.tools.gradient.pixmap().toImage()
        self.assertGreater(len({strip.pixel(x, 4) for x in range(strip.width())}), 32)

    def test_shared_axes_keep_alignment_and_vector_labels(self):
        d = self.dlg
        sheet = d.sheet
        self.assertTrue(sheet.controls.isHidden())
        self.assertFalse(sheet.share_axes.isChecked())
        d.edit_xlabel.setText("X_LABEL")
        d.edit_ylabel.setText("Y_LABEL")
        d.combo_fmt.setCurrentIndex(d.combo_fmt.findData("svg"))

        def titles():
            outfile, = self.service.export_figures(d, lambda *_: None)
            root = ElementTree.parse(outfile).getroot()
            texts = ["".join(node.itertext()).strip() for node in root.findall(".//{*}text")]
            return texts.count("X_LABEL"), texts.count("Y_LABEL")

        sheet.shapes.button(3).click()
        self.assertEqual(titles(), (4, 4))
        sheet.share_axes.click()
        self.assertEqual(titles(), (2, 2))
        for box, side in ((d.combo_xnums, "bottom"), (d.combo_ynums, "right")):
            box.setCurrentIndex(box.findData(side))
        # Numbers and titles may be on opposite sides of the page.
        self.assertEqual(titles(), (2, 2))
        image = self.service.preview_figure(d, quick=True)
        rects = [d.studio.canvas.panels[i][0] for i in range(4)]
        for i, a in enumerate(rects):
            self.assertAlmostEqual(a.x(), rects[i % 2].x(), delta=2/image.width())
            self.assertAlmostEqual(a.y(), rects[i - i % 2].y(), delta=2/image.height())
            self.assertAlmostEqual(a.width(), rects[0].width(), delta=2/image.width())
            self.assertAlmostEqual(a.height(), rects[0].height(), delta=2/image.height())
        sheet.shapes.button(2).click()
        self.assertEqual(titles(), (3, 1))
        sheet.delta.click()
        self.assertEqual(titles(), (3, 1))
        self.assertIn("B − A", d.studio.note.text())
        self.select("wiggle_image")
        d.edit_xlabel.setText("X_LABEL")
        d.edit_ylabel.setText("Y_LABEL")
        sheet.shapes.button(1).click()
        self.assertEqual(titles(), (2, 1))

    def test_sharing_checks_grids_and_offsets_per_direction(self):
        from seisview.montage import shared_axes
        d = self.dlg
        a, b = (ds.vol for ds in self.win.datasets)
        a.data = np.repeat(a.data, 3, axis=0)
        sheet = d.sheet
        sheet.fields[2][1].setCurrentIndex(1)
        sheet.fields[2][1].setCurrentIndex(0)
        sheet.fields[2][2].setValue(1)
        sheet.shapes.button(3).click()
        sheet.share_axes.click()
        self.assertEqual(shared_axes(d, d.figure_options()), (True, True))
        d.combo_xaxis.setCurrentIndex(d.combo_xaxis.findData("offset"))
        self.assertEqual(shared_axes(d, d.figure_options()), (False, True))
        self.assertIn("仅共享纵轴", d.studio.note.text())
        b.dt = a.dt*2
        d.studio.schedule()
        self.assertEqual(shared_axes(d, d.figure_options()), (False, False))
        self.assertIn("已保留", d.studio.note.text())
        d.combo_xaxis.setCurrentIndex(d.combo_xaxis.findData("receiver"))
        self.assertEqual(shared_axes(d, d.figure_options()), (True, False))
        sheet.shapes.button(0).click()
        self.assertEqual(shared_axes(d, d.figure_options()), (False, False))

    def test_shared_columns_align_with_different_sample_counts(self):
        d = self.dlg
        b = self.win.datasets[1].vol
        b.data = np.tile(b.data, (1, 1, 100))
        d.sheet.shapes.button(3).click()
        d.sheet.share_axes.click()
        d.combo_ynums.setCurrentIndex(d.combo_ynums.findData("right"))
        for index in (1, 2):
            d.sheet.fields[index][1].setCurrentIndex(0 if index == 1 else 1)
        img = self.service.preview_figure(d, quick=True)
        areas = d.studio.canvas.panels
        for col in (0, 1):
            top, bottom = areas[col][0], areas[col + 2][0]
            self.assertAlmostEqual(top.left(), bottom.left(), delta=2/img.width())
            self.assertAlmostEqual(top.right(), bottom.right(), delta=2/img.width())

    def test_shared_axes_template_is_optional_for_old_styles(self):
        d = self.dlg
        styles = d.studio.styles
        styles.store = QtCore.QSettings(str(self.path/"shared.ini"), QtCore.QSettings.IniFormat)
        d.sheet.share_axes.click()
        styles.save("共轴")
        d.sheet.share_axes.click()
        styles.restore("共轴")
        self.assertTrue(d.sheet.share_axes.isChecked())
        styles.templates["共轴"].pop("share_axes")
        styles.restore("共轴")
        self.assertFalse(d.sheet.share_axes.isChecked())
        self.assertEqual(d.error.text(), "")

    def test_multi_shot_composition_one_file_and_stable_navigation(self):
        d, w = self.dlg, self.win
        data = np.arange(4*48*128, dtype="f4").reshape(4, 48, 128)
        w.datasets[0].vol.data = data
        before = self.service._snapshot()
        d.combo_scope.setCurrentIndex(1)
        for layout, count in ((1, 2), (2, 3), (3, 4)):
            d.sheet.shapes.button(layout).click()
            self.assertEqual(len(d.sheet.cells()), count)
            self.assertEqual(len(list(self.service.output_paths(d))), 1)
            self.assertFalse(self.service.preview_figure(d, quick=True).isNull())
        _, src, shot = d.sheet.fields[3]
        src.setCurrentIndex(src.findData(0))
        shot.setValue(3)
        self.assertEqual(d.sheet.cells()[-1], (0, 3))
        d.combo_xaxis.setCurrentIndex(1)
        d.chk_transparent.setChecked(True)
        d.combo_cbar_pos.setCurrentIndex(1)
        with patch("seisview.montage.view2d.build_slice_figure",
                   wraps=view2d.build_slice_figure) as draw:
            result = self.service.export_figures(d, lambda *_: None)
            self.assertEqual(len(result), 1)
            self.assertEqual(len(draw.call_args_list), 4)
            np.testing.assert_equal(draw.call_args.args[0], data[3].T)
            self.assertAlmostEqual(draw.call_args.args[1][0], -.5*12.5-3*25)
            self.assertEqual(len({call.args[3] for call in draw.call_args_list}), 1)
        img = QtGui.QImage(result[0])
        self.assertEqual((img.width(), img.height()), d.figure_options().pixel_size())
        self.assertEqual(img.pixelColor(0, 0).alpha(), 0)
        d.combo_fmt.setCurrentIndex(1)
        svg, = self.service.export_figures(d, lambda *_: None)
        root = ElementTree.parse(svg).getroot()
        self.assertEqual(root.attrib["width"], "180mm")
        self.assertEqual(len(root.findall(".//{*}image")), 4)
        texts = ["".join(node.itertext()).strip() for node in root.findall(".//{*}text")]
        for letter in "abcd":
            self.assertIn(f"({letter})", texts)
        self.assertFalse(any("S =" in t or "数据 " in t for t in texts))
        self.select("wiggle_image")
        self.assertFalse(self.service.preview_figure(d, quick=True).isNull())
        self.assertEqual(self.service._snapshot(), before)
        src.setCurrentIndex(src.findData(1))
        self.assertEqual(shot.maximum(), 0)
        self.assertEqual(shot.value(), 0)
        self.select("volume")
        self.assertEqual(d.combo_fmt.findData("m"), -1)
        d.formats.buttons["mat"].click()
        self.assertEqual(d.fmt(), "mat")

    def test_ai_cannot_set_paths_invalid_options_or_unbounded_parameters(self):
        for addr in ("http://example.org/v1", "file:///tmp/config", "https://a:b@host/",
                     "https://example.org/?secret=123"):
            with self.assertRaises(ValueError):
                endpoint(addr)
        for suggestion in ({"path":"out"}, {"dpi":10000}, {"dpi":True}, {"colorbar":1},
                           {"font_pt":9,"cmap":"none"}, {"title":"<img src=x>"}):
            response = json.dumps({"choices":[{"message":{"content":json.dumps(suggestion)}}]})
            with self.assertRaises(ValueError):
                parse_response(response, controls(self.dlg))

    def test_local_assistant_reviews_then_applies_and_undoes(self):
        d = self.dlg
        d.title_edit.setText("private-title")
        d._vol.name = "private-name"
        captured = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                captured.append(self.rfile.read(int(self.headers["Content-Length"])))
                content = json.dumps({"font_pt":11, "colorbar_pos":"bottom", "language":"en"})
                response = json.dumps({"choices":[{"message":{"content":content}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        server = HTTPServer(("127.0.0.1",0), Handler)
        self.addCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.shutdown)
        ai = AssistantDialog(d)
        self.addCleanup(ai.close)
        ai.fields = controls(d)
        ai.url.setText(f"http://127.0.0.1:{server.server_port}/v1/chat/completions")
        ai.model.setText("mock")
        ai.key.setText("private-token")
        ai.request.setPlainText("字体改为 11 pt，色标放下方，英文")
        before = d.figure_options()
        ai.show()
        ai.send.click()
        for _ in range(100):
            QtTest.QTest.qWait(40)
            if ai.reply is None:
                break
        self.assertTrue(ai.apply.isEnabled(), ai.status.text())
        self.assertEqual(d.figure_options(), before)
        self.assertEqual(len(captured), 1)
        for secret in (b"private-title", b"private-name", b"private-token", b"out_export.png"):
            self.assertNotIn(secret, captured[0])
        ai.apply.click()
        self.assertEqual(d.figure_options().font_pt, 11)
        self.assertEqual(d.figure_options().colorbar_pos, "bottom")
        self.assertEqual(d.figure_options().language, "en")
        self.assertFalse(d.studio.undo.isHidden())
        d.studio.undo.click()
        self.assertEqual(d.figure_options(), before)
