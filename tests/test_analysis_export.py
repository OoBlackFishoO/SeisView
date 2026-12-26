"""End-to-end checks for exports and four-cell figure composition."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest, QtGui, QtSvg, QtWidgets

from golden_utils import ensure_app, make_window, synthetic_volume
from seisview import analysis_export, view2d, montage, figure_project
from seisview.analysis_dialog import FK, REGION, TIME_FREQ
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
        QtTest.QTest.qWait(180)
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
        self.assertEqual(table[0][1], d.names[1])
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
