"""End-to-end checks for exports and four-cell figure composition."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest, QtGui, QtSvg, QtWidgets

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import analysis_export, analysis_png, view2d, montage, figure_project, style, tasks
from seisview.analysis_dialog import AUTO_CORR, FK, REGION, TIME_FREQ
from seisview.analysis_preview import PngPreview
from seisview.figure_marks import Mark
from seisview.widgets import ExportDialog


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        w = self.w = make_window()
        w._view3d_failed = True
        w._settings = QtCore.QSettings(str(self.folder/"test.ini"), QtCore.QSettings.IniFormat)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        for k in range(4):
            v = synthetic_volume((9, 24, 160), seed=k+1, with_bad=False)
            path = self.folder / f"data{k}.npy"
            np.save(path, v.data)
            v.meta["source_roles"] = ["shot", "recv", "time"]
            w.dataset_service.append_dataset(v, str(path), path.stem)
        w._on_mode("shot")

    def inspector(self):
        self.w.open_analysis()
        d = self.w._analysis
        wait_until(d.result_current)
        self.addCleanup(d.close)
        return d

    def figure(self):
        w = self.w
        d = ExportDialog([dict(label=ds.key, vol=ds.vol, pos=ds.pos) for ds in w.datasets],
                         w.active, self.folder, "out", line_styles=w.line_styles, mode=w.mode, parent=w)
        self.addCleanup(d.close)
        d.studio.bind(w.export_service.preview_figure, w.render_slots())
        d.content_ctl.set_value("slice_image")
        d._on_content()
        d.spin_dpi.setValue(90)
        return d

    def test_figure_button_uses_visible_result_and_analysis_coordinates(self):
        w = self.w
        d = self.inspector()
        saved = w.active, [dict(ds.pos) for ds in w.datasets]
        d.source.setCurrentIndex(2)
        d.index.setValue(4)
        gate = (3, 17, 23, 126)
        paper = self.figure()

        def send(indices, window):
            for _ in range(140):
                if d.figure_button.isEnabled() and not d.timer.isActive():
                    break
                QtTest.QTest.qWait(20)
            self.assertTrue(d.figure_button.isVisible() and d.figure_button.isEnabled())
            with patch.object(w.export_service, "open_dialog") as call:
                d.figure_button.click()
                call.assert_called_once()
            settings = call.call_args.kwargs["analysis"]
            self.assertEqual(settings["slots"], indices)
            self.assertEqual(settings["position"], 4)
            paper.sheet.inherit(**settings)
            if len(indices) > 1:
                self.assertEqual(paper.sheet.cells(), [(k, 4) for k in indices])
            else:
                self.assertEqual(paper.sheet.single, (indices[0], "shot", 4, window))
            self.assertEqual(paper.sheet.links.windows[:len(indices)], [window]*len(indices))
            self.assertEqual(paper.sheet.screen_limits, w._clim)
            self.assertFalse(w.export_service.preview_figure(paper, quick=True).isNull())

        d.kinds.button(TIME_FREQ).click()
        d.select_region((5, 5, 23, 126))
        send((2,), (0, 23, 23, 126))
        d.methods.button(REGION).click()
        d.select_region(gate)
        send((0, 1, 2, 3), gate)
        d.transform_tab.click()
        d.select_region(gate)
        self.assertFalse(d.figure_button.isEnabled())
        send((2,), gate)
        d.attributes_tab.click()
        d.select_region(gate)
        send((2,), gate)
        d.correlation_tab.click()
        d.wavefield.target.setCurrentIndex(d.wavefield.target.findData(1))
        d.select_region(gate)
        send((2, 1), gate)
        self.assertEqual(saved, (w.active, [ds.pos for ds in w.datasets]))

    def test_spectrum_files(self):
        d = self.inspector()
        d._export_menu()
        self.assertIn("CSV", d.menu.actions()[2].text())
        d.index.setValue(3)
        d.refresh()
        with patch.object(self.w.export_service, "open_dialog") as call:
            d._figure()
            self.assertEqual(call.call_args.kwargs["analysis"]["position"], 3)
        path = self.folder/"振幅.csv"
        analysis_export.write(d, path, "csv")
        with path.open(encoding="utf-8-sig") as f:
            table = list(csv.reader(f))
        self.assertEqual(table[0], ["Frequency_Hz", *d.names])
        cols = np.array(table[1:], dtype=float).T
        for i, freq, amp in d.spectrum.sample_data[0]:
            np.testing.assert_allclose(cols[0], freq)
            np.testing.assert_allclose(cols[i+1], amp)
        for kind in (None, TIME_FREQ, FK):
            if kind is not None:
                d.kinds.button(kind).click()
                d.refresh()
                path = self.folder/"结果.npy"
                analysis_export.write(d, path, "npy")
                data = np.load(path)
                meta = json.loads(path.with_suffix(".json").read_text("utf8"))
                spec = d.spectrum.sample_data[0]
                np.testing.assert_equal(data, spec.db)
                np.testing.assert_equal(meta["x"], spec.x)
                np.testing.assert_equal(meta["frequency"], spec.freq)
                self.assertEqual(meta["position"], 3)
                self.assertAlmostEqual(meta["dt"], d.dt)
                self.assertEqual(meta["reference_peak"], max(v.peak for v in d.spectrum.samples))
            dest = self.folder/"频谱.svg"
            analysis_export.write(d, dest, "svg")
            self.assertTrue(QtSvg.QSvgRenderer(str(dest)).isValid())

    def test_hd_png_defaults_theme_and_cancelled_overwrite(self):
        d = self.inspector()
        dest = self.folder/"曲线.png"
        before = d.spectrum.viewRange()
        analysis_export.write(d, dest, "png")
        image = QtGui.QImage(str(dest))
        self.assertEqual(image.width(), 2400)
        self.assertEqual(image.pixelColor(0, 0), QtGui.QColor("white"))
        self.assertEqual(before, d.spectrum.viewRange())
        d._export_menu()
        theme = d.menu.actions()[-1]
        self.assertTrue(theme.isCheckable())
        theme.trigger()
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertEqual(sheet.paper, style.GL_BG)
        self.assertEqual([s.label for s in sheet.panels[0].strokes], d.names)
        original = dest.read_bytes()
        with patch.object(analysis_png, "draw_labels", side_effect=tasks.Cancelled):
            with self.assertRaises(tasks.Cancelled):
                analysis_export.write(d, dest, "png")
        self.assertEqual(dest.read_bytes(), original)
        self.assertFalse(list(self.folder.glob(".seisview-*")))

    def test_png_preview_zoom_pan_cancel_path_and_save_exact_pixels(self):
        d = self.inspector()
        path = self.folder / "预览.png"
        before = d.spectrum.viewRange()
        received = []

        def confirm(preview):
            preview.show()
            wait_until(preview.save.isEnabled)
            self.assertFalse(dialog.called)
            self.assertFalse(path.exists())
            preview.bare.click()
            preview.theme.click()
            preview.theme.click()
            self.assertFalse(preview.save.isEnabled())
            wait_until(preview.save.isEnabled)
            view = preview.view
            center = view.rect().center()
            QtTest.QTest.mouseClick(view, QtCore.Qt.LeftButton, pos=center)
            self.assertTrue(view.zoomed)
            start = QtCore.QPointF(view.offset)
            stop = center+QtCore.QPoint(60, 40)
            QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=center)
            QtTest.QTest.mouseMove(view, stop)
            QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=stop)
            self.assertNotEqual(start, view.offset)
            self.assertTrue(view.zoomed)
            preview.save.click()  # Cancel the system file chooser only.
            self.assertTrue(preview.isVisible() and preview.save.isEnabled())
            self.assertFalse(analysis_png.png_option(d, "bare"))
            self.assertFalse(path.exists())
            received.append(view.image.copy())
            preview.save.click()
            self.assertEqual(preview.result(), QtWidgets.QDialog.Accepted)

        with patch.object(PngPreview, "exec", confirm), patch.object(
                QtWidgets.QFileDialog, "getSaveFileName", side_effect=[("", ""), (str(path), "")]) as dialog:
            analysis_export.save(d, "png")
        self.assertEqual(dialog.call_count, 2)
        self.assertEqual(len(received), 1)
        self.assertEqual(QtGui.QImage(str(path)), received[0])
        self.assertTrue(analysis_png.png_option(d, "bare"))
        self.assertFalse(analysis_png.png_option(d, "theme"))
        self.assertEqual(before, d.spectrum.viewRange())

    def test_png_preview_escape_ignores_options_and_skips_non_png(self):
        d = self.inspector()

        def dismiss(preview):
            preview.show()
            wait_until(preview.save.isEnabled)
            preview.theme.click()
            QtTest.QTest.keyClick(preview, QtCore.Qt.Key_Escape)
            self.assertFalse(preview.isVisible())

        with patch.object(PngPreview, "exec", dismiss), patch.object(
                QtWidgets.QFileDialog, "getSaveFileName") as picker:
            d.export()
            picker.assert_not_called()
        self.assertFalse(analysis_png.png_option(d, "theme"))
        dest = self.folder / "曲线.csv"
        with patch.object(PngPreview, "exec") as show, patch.object(
                QtWidgets.QFileDialog, "getSaveFileName", return_value=(str(dest), "")):
            analysis_export.save(d, "csv")
            show.assert_not_called()
        self.assertTrue(dest.is_file())

    def test_png_preview_rejects_stale_result(self):
        d = self.inspector()
        path = self.folder / "stale.png"
        path.write_bytes(b"original")

        def choose(*args):
            d.index.setValue((d.index.value()+1) % 9)
            d.refresh()
            return str(path), ""

        def confirm(preview):
            preview.show()
            wait_until(preview.save.isEnabled)
            preview.save.click()
            self.assertTrue(preview.isVisible())
            preview.reject()

        with patch.object(PngPreview, "exec", confirm), patch.object(
                QtWidgets.QFileDialog, "getSaveFileName", side_effect=choose), patch.object(
                QtWidgets.QMessageBox, "warning") as warning:
            analysis_export.save(d, "png")
        warning.assert_called_once()
        self.assertEqual(path.read_bytes(), b"original")

    def test_png_chart_only_omits_file_names_and_keeps_curve_keys(self):
        d = self.inspector()
        d._export_menu()
        option = next(a for a in d.menu.actions() if "仅保留图表" in a.text())
        self.assertFalse(option.isChecked())
        option.trigger()
        d._export_menu()
        self.assertTrue(next(a for a in d.menu.actions() if "仅保留图表" in a.text()).isChecked())
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertTrue(sheet.bare)
        _, labels = analysis_png.paint_layers(sheet)
        texts = {entry[2] for entry in labels}
        self.assertFalse(texts.intersection([sheet.title, sheet.footer, *d.names]))
        self.assertTrue({"数据 1", "数据 2", "数据 3", "数据 4"} <= texts)
        self.assertIn("振幅", texts)

    def test_three_rule_png_tables_and_detachable_metadata(self):
        d = self.inspector()
        d.pages.button(1).click()
        d.pick((1, 2))
        d.pick((9, 24))
        d.refresh()
        for mode in ("measure", "statistics"):
            if mode == "statistics":
                d.methods.button(REGION).click()
                d.source.setCurrentIndex(2)
                d.refresh()
            sheet, _ = analysis_png.snapshot(d, "png")
            image, labels = analysis_png.paint_layers(sheet)
            w, h = image.width(), image.height()
            # Before glyphs are drawn, only the three rules intersect this column.
            pixels = np.frombuffer(image.constBits(), dtype=np.uint32).reshape(h, w)
            ink = pixels[:, 3*w//4] != pixels[0, 0]
            edges = np.flatnonzero(np.diff(np.r_[False, ink, False]))
            self.assertEqual(len(edges), 6)
            widths = edges[1::2]-edges[::2]
            self.assertGreater(widths[0], widths[1])
            self.assertEqual(widths[0], widths[2])
            texts = {entry[2]: entry[1] for entry in labels}
            self.assertGreater(texts[sheet.footer].top(), edges[-1])
            if mode == "statistics":
                self.assertIn("数据 3（基准）", texts)
                for name in d.names:
                    self.assertLess(texts[name].bottom(), edges[0])
                self.assertEqual(list(sheet.panels[0].headers), d.table_headers)
                sheet.bare = True
                _, labels = analysis_png.paint_layers(sheet)
                names = {entry[2] for entry in labels}
                self.assertIn("数据 3（基准）", names)
                self.assertFalse(names.intersection([sheet.title, sheet.footer, *d.names]))

    def test_png_spectrum_axes_zoom_and_autocorrelation(self):
        d = self.inspector()
        d.kinds.button(TIME_FREQ).click()
        d.refresh()
        sheet, _ = analysis_png.snapshot(d, "png")
        wave, heat = sheet.panels
        self.assertFalse(wave.title or heat.title)
        self.assertNotIn("Hann", sheet.note)
        self.assertEqual(wave.bounds[:2], heat.bounds[:2])
        self.assertGreater(heat.image_x[0], wave.bounds[0])
        self.assertEqual(heat.values[0, 0], d.spectrum.sample_data[0].db[-1, 0])
        d.kinds.button(FK).click()
        d.refresh()
        d.spectrum.vb.scaleBy((.5, .5))
        before = d.spectrum.viewRange()
        sheet, _ = analysis_png.snapshot(d, "result")
        self.assertEqual(len(sheet.panels), 1)
        panel = sheet.panels[0]
        self.assertLess(panel.values.size, d.spectrum.sample_data[0].db.size)
        self.assertGreater(panel.bounds[2], panel.bounds[3])
        self.assertEqual(before, d.spectrum.viewRange())
        d.kinds.button(AUTO_CORR).click()
        d.refresh()
        sheet, _ = analysis_png.snapshot(d, "marked")
        self.assertEqual(sheet.layout, "stack")
        line = sheet.panels[1].strokes[0]
        np.testing.assert_array_equal(line.y, d.autocorr.data[np.abs(d.autocorr.lags)])

    def test_png_statistics_copy_and_default_difference(self):
        d = self.inspector()
        d.pages.button(1).click()
        d.methods.button(REGION).click()
        d.source.setCurrentIndex(2)
        d.refresh()
        sheet, _ = analysis_png.snapshot(d, "png")
        self.assertEqual(sheet.panels[0].reference, 3)
        self.assertEqual(sheet.panels[0].headers, d.table_headers)
        d._export_menu()
        with patch.object(QtWidgets.QApplication, "clipboard") as clipboard:
            d.menu.actions()[1].trigger()
            clipboard.return_value.setText.assert_called_once_with(d.clipboard_text)
        d.diff_tab.click()
        self.app.processEvents()
        with patch.object(analysis_export, "save") as save:
            d.export()
            save.assert_called_once_with(d, "triple")
        sheet, _ = analysis_png.snapshot(d, "triple")
        self.assertEqual(len(sheet.panels), 3)
        a, b, delta = sheet.panels
        np.testing.assert_allclose(delta.values, b.values-a.values)
        self.assertEqual(delta.levels, d.difference.bar.levels)

    def test_tiny_differences_survive_csv_and_clipboard(self):
        a, b = [ds.vol.data for ds in self.w.datasets[:2]]
        b[:] = a + np.float32(2e-6)*b
        d = self.inspector()
        d.pages.button(1).click()
        d.methods.button(REGION).click()
        d.source.setCurrentIndex(0)
        d.refresh()
        ref, other = (d.regions[i].astype(float) for i in (0, 1))
        expected = np.linalg.norm(ref-other)/np.linalg.norm(ref)
        self.assertLess(expected, .000005)
        row = d.table.rowCount()-1
        self.assertNotEqual(d.table.item(row, 2).text(), "0.000%")
        self.assertNotEqual(d.table.item(row-1, 2).text(), "1")
        path = self.folder/"precision.csv"
        analysis_export.write(d, path, "csv")
        with path.open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        self.assertAlmostEqual(float(rows[-1][2].strip("%"))/100, expected, places=17)
        self.assertAlmostEqual(float(rows[-2][2]), np.corrcoef(ref.ravel(), other.ravel())[0, 1],
                               places=13)
        self.assertEqual(float(dict((r[0], r[1]) for r in rows)["RMS"]),
                         np.sqrt(np.mean(ref**2)))
        self.assertIn(rows[-1][2], d.clipboard_text)

    def test_measure_statistics_and_difference(self):
        d = self.inspector()
        d.pages.button(1).click()
        d.pick((1, 2))
        d.pick((9, 24))
        d.refresh()
        dest = self.folder/"result.png"
        self.assertTrue(d.action.isEnabled())
        analysis_export.write(d, dest, "png")
        self.assertFalse(QtGui.QImage(str(dest)).isNull())
        d.methods.button(REGION).click()
        d.source.setCurrentIndex(1)
        d.refresh()
        path = self.folder/"统计.csv"
        analysis_export.write(d, path, "csv")
        with path.open(encoding="utf-8-sig") as f:
            table = list(csv.reader(f))
        self.assertEqual(table[0], ["统计项", d.names[0], "基准 · "+d.names[1], *d.names[2:]])
        self.assertIn("与基准的相关系数", [r[0] for r in table])
        self.assertEqual(len(table), d.table.rowCount()+1)
        d.diff_tab.click()
        p = d.difference
        p.minuend.setCurrentIndex(3)
        p.reference.setCurrentIndex(2)
        p.swap.click()
        self.app.processEvents()
        analysis_export.write(d, dest, "png")
        width = QtGui.QImage(str(dest)).width()
        analysis_export.write(d, dest, "triple")
        self.assertGreater(QtGui.QImage(str(dest)).width(), width*2)
        path = self.folder/"差值.npy"
        analysis_export.write(d, path, "npy")
        np.testing.assert_equal(np.load(path), p.delta)
        meta = json.loads(path.with_suffix(".json").read_text("utf8"))
        self.assertEqual(meta["minuend"], d.names[2])
        self.w.datasets[3].vol.dt *= 2
        p.sync()
        self.assertFalse(d.action.isEnabled())

    def test_difference_handoff_matches_analysis_not_workspace(self):
        d = self.inspector()
        d.diff_tab.click()
        p = d.difference
        p.minuend.setCurrentIndex(3)
        p.reference.setCurrentIndex(2)
        d.index.setValue(6)
        d.refresh()
        self.app.processEvents()
        p._adjust(.0125)
        p.views[0].setRange(xRange=(5, 18), yRange=(30, 126), padding=0)
        original = [dict(ds.pos) for ds in self.w.datasets]
        with patch.object(self.w.export_service, "open_dialog") as call:
            d._figure()
        settings = call.call_args.kwargs["analysis"]
        self.assertEqual(analysis_export.suggested_name(d, "差值"), "data3_差值_4减3_S0006")
        dlg = self.figure()
        sheet = dlg.sheet
        sheet.inherit(**settings)
        self.assertEqual(sheet.cells(), [(2, 6), (3, 6), (3, 6)])
        self.assertEqual(sheet.operands(2), (3, 2))
        self.assertEqual(sheet.links.windows[:3], [(5, 17, 30, 125)]*3)
        self.assertEqual(dlg.combo_cmap.cmap(), p.cmap)
        with patch.object(view2d, "build_slice_figure", wraps=view2d.build_slice_figure) as build:
            self.w.export_service.preview_figure(dlg)
            self.assertEqual(build.call_args.args[3], (-.0125, .0125))
            np.testing.assert_allclose(build.call_args.args[0], p.delta[30:126, 5:18])
        self.assertEqual(original, [dict(ds.pos) for ds in self.w.datasets])
        sheet.match.click()
        self.assertFalse(sheet.calculated())

    def test_workspace_crop_shared_seek_and_axes(self):
        w = self.w
        for axis in ("shot", "recv", "time"):
            w._on_mode(axis)
            d = self.figure()
            sheet = d.sheet
            self.assertFalse(sheet.active())
            view = w.panels[0].view
            view.getViewBox().scaleBy((.5, .5))
            sheet.match.click()
            self.assertEqual(sheet.mode, axis)
            self.assertEqual(sheet.shape(), (2, 2))
            self.assertIsNotNone(sheet.links.windows[0])
            self.assertTrue(sheet.linked.isChecked())
            sheet.track.seekFinished.emit(2)
            self.assertEqual(sheet.cells(), [(i, 2) for i in range(4)])
            with patch.object(view2d, "build_slice_figure", wraps=view2d.build_slice_figure) as build:
                w.export_service.preview_figure(d, quick=True)
            for i, call in enumerate(build.call_args_list):
                target = w.datasets[i].vol.slice_view(axis, 2)
                if sheet.links.windows[i]:
                    a, b, c, e = sheet.links.windows[i]
                    target = target[c:e+1, a:b+1]
                np.testing.assert_equal(call.args[0], target)
                np.testing.assert_allclose(call.args[3], w._panel_image(i)[1])
            d.close()

    def test_small_preview_keeps_arrow_handles_and_panel_swap_distinct(self):
        canvas = self.figure().studio.canvas
        arrow = Mark("arrow")
        for width in (20, 26, 90, 300):
            area = QtCore.QRectF(0, 0, width, width)
            with patch.object(canvas, "area", return_value=area), \
                    patch.object(canvas, "panels", {0: (area, None)}), \
                    patch.object(canvas, "_marks_for", return_value=(arrow,)):
                start, end = arrow.geometry(area)
                self.assertEqual(canvas.hit(start), (0, 0))
                self.assertEqual(canvas.hit(end), (0, 1))
                self.assertEqual(canvas.hit(area.center()), (None, None))

    def test_two_differences_and_drag_swap_roundtrip(self):
        w = self.w
        d = self.figure()
        sheet = d.sheet
        sheet.inherit(mode="recv", position=3)
        sheet.set_operands(2, 1, 0)
        sheet.set_operands(3, 2, 0)
        sheet.enhance.setChecked(True)
        d.show()
        QtTest.QTest.qWait(260)
        canvas = d.studio.canvas
        with patch.object(view2d, "build_slice_figure", wraps=view2d.build_slice_figure) as build:
            canvas.display(w.export_service.preview_figure(d, quick=True))
        for k in (1, 2):
            arr = w.datasets[k].vol.slice_view("recv", 3).astype(float)
            np.testing.assert_equal(build.call_args_list[k+1].args[0], arr-w.datasets[0].vol.slice_view("recv", 3))
        self.assertEqual(build.call_args_list[2].args[3], build.call_args_list[3].args[3])
        canvas.commit([Mark("arrow", panel=2), Mark("zoom", panel=0)])
        p, q = (canvas.area(n).center().toPoint() for n in (2, 0))
        QtTest.QTest.mousePress(canvas, QtCore.Qt.LeftButton, pos=p)
        QtTest.QTest.mouseMove(canvas, q)
        QtTest.QTest.mouseRelease(canvas, QtCore.Qt.LeftButton, pos=q)
        self.assertEqual(sheet.operands(0), (1, 0))
        self.assertEqual([m.panel for m in canvas.marks], [0, 2])
        path = self.folder/"data.svfig"
        figure_project.save(d, path)
        data = figure_project.parse(path)
        other = self.figure()
        figure_project.apply(other, path, data)
        self.assertEqual(other.sheet.mode, "recv")
        self.assertEqual(other.sheet.operands(0), (1, 0))
        self.assertEqual(other.sheet.cells(), sheet.cells())
        self.assertEqual(other.studio.canvas.marks, canvas.marks)
        w.datasets[0].vol.dt *= 2
        with self.assertRaises(montage.ExportError):
            montage.validate(w, other)

    def test_difference_picker_cancel_replace_and_restore(self):
        d = self.figure()
        sheet = d.sheet
        sheet.match.click()
        combo = sheet.fields[2][1]
        def select(dlg):
            left, right = dlg.findChildren(QtWidgets.QComboBox)
            left.setCurrentIndex(3)
            right.setCurrentIndex(1)
            return QtWidgets.QDialog.Accepted
        with patch.object(QtWidgets.QDialog, "exec", select):
            combo.setCurrentIndex(combo.findData("choose"))
        self.assertEqual(sheet.operands(2), (3, 1))
        with patch.object(QtWidgets.QDialog, "exec", return_value=QtWidgets.QDialog.Rejected):
            combo.setCurrentIndex(combo.findData("choose"))
        self.assertEqual(sheet.operands(2), (3, 1))
        sheet.set_operands(2, 0, 3)
        self.assertEqual(sheet.operands(2), (0, 3))
        self.assertEqual(combo.findData("3-1"), -1)
        sheet.match.click()
        self.assertEqual(sheet.calculated(), [])
        sheet.linked.click()
        for layout in (1, 3, 2):
            sheet.shapes.button(layout).click()
            self.assertTrue(all(not spin.isHidden() for _, _, spin in sheet.fields[:layout+1]))

    def test_one_slice_and_analysis_pair_leave_workspace_unchanged(self):
        w = self.w
        d = self.figure()
        before = [dict(ds.pos) for ds in w.datasets]
        d.sheet.inherit(slots=(2,), position=6, mode="shot")
        self.assertEqual(w.export_service._slice_slots(d), (2,))
        with patch.object(view2d, "build_slice_figure", wraps=view2d.build_slice_figure) as build:
            w.export_service.preview_figure(d, quick=True)
        np.testing.assert_equal(build.call_args.args[0], w.datasets[2].vol.slice_view("shot", 6))
        d.sheet.inherit(slots=(3, 1), position=7, mode="shot", difference=True)
        self.assertTrue(d.sheet.residual())
        self.assertEqual(montage.validate(w, d), [(3, 7), (1, 7)])
        self.assertEqual(before, [ds.pos for ds in w.datasets])
