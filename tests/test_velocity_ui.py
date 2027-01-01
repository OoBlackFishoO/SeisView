"""Velocity picking must stay local, quantitative and safe while requests overlap."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import style, velocity, velocity_output
from seisview.velocity_form import offsets_from_text

Qt = QtCore.Qt


class VelocityUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = make_window()
        self.w._view3d_failed = True
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)
        self.addCleanup(self.close_preview)
        motion = patch.object(style, "reduce_motion", True)
        motion.start()
        self.addCleanup(motion.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def close_preview(self):
        dialog = getattr(self.w, "_velocity_window", None)
        if dialog:
            dialog.close()

    def ready(self, dialog):
        wait_until(dialog.result_current, message=lambda: (dialog.notice.text(), dialog.status.full_text()))
        self.app.processEvents()
        self.assertTrue(dialog.export_button.isEnabled())

    def example(self):
        self.w.btn_velocity_sample.click()
        d = self.w._velocity_window
        d.resize(900, 625)
        self.ready(d)
        return d

    def load(self):
        vol = synthetic_volume((4, 17, 400), with_bad=False)
        self.w.dataset_service.install_primary(vol, "", "A", show_3d=False)
        self.w._on_mode("shot")
        self.app.processEvents()
        return vol

    def test_section_tools_restyle_preserves_picks_results_and_zoom(self):
        from seisview.analysis_plots import Plot
        from seisview.section_tools import ImagePanel
        change = self.w.sidebar.set_appearance
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.addCleanup(change, self.w._theme_key, self.w._compact)
        for key in ("velocity", "migration", "shearlet"):
            with self.subTest(tool=key):
                change("graphite", False)
                d = self.w.open_section_tool(key, sample=True)
                try:
                    wait_until(d.result_current)
                    if key == "velocity":
                        d.plots.stack_button.click()
                    plots = d.findChildren(Plot)
                    self.assertGreaterEqual(len(plots), 2)
                    plots[0].vb.scaleBy((.75, .75))
                    self.app.processEvents()
                    ranges = [p.viewRange() for p in plots]
                    before = d.snapshot().arrays()
                    change("paper", False)
                    self.app.processEvents()
                    self.assertTrue(d.result_current())
                    after = d.snapshot().arrays()
                    self.assertEqual(before.keys(), after.keys())
                    for name in before:
                        np.testing.assert_array_equal(after[name], before[name], err_msg=name)
                    for plot, original in zip(plots, ranges):
                        np.testing.assert_allclose(plot.viewRange(), original, atol=1e-8)
                        self.assertEqual(plot.backgroundBrush().color(), QtGui.QColor(style.GL_BG))
                        self.assertEqual(plot.getAxis("left").textPen().color(), QtGui.QColor(style.TEXT_DIM))
                        if isinstance(plot, ImagePanel):
                            self.assertEqual(plot.missing.brush().color(), QtGui.QColor(style.CARD))
                    if key == "velocity":
                        self.assertEqual(d.plots.stack_wave.opts["pen"].color(), QtGui.QColor(style.ACCENT))
                finally:
                    d.close()
                    self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def test_home_example_without_workspace_side_effects_or_geometry_inference(self):
        d = self.example()
        self.assertTrue(d.sample)
        self.assertTrue(d.edit.isHidden())
        self.assertEqual(d.picks, velocity.EXAMPLE_PICKS)
        self.assertLessEqual(d.width(), 900)
        self.assertTrue(d.plots.curve.isVisible())
        d.clear.click()
        self.assertFalse(d.actions["csv"].isEnabled())
        self.assertTrue(d.actions["npz"].isEnabled())
        d.close()
        self.assertIsNone(self.w._velocity_window)
        self.assertTrue(self.w.slice_empty.isVisible())
        self.assertFalse(self.w.datasets)
        self.w.btn_find.click()
        finder = self.w.btn_find.popup
        finder.query.setText("NMO")
        QtTest.QTest.keyClick(finder.query, Qt.Key_Return, Qt.ControlModifier)
        self.ready(self.w._velocity_window)
        self.assertFalse(self.w.datasets)

    def test_mouse_picks_snap_remove_and_link_axes_without_recomputing_the_scan(self):
        d = self.example()
        plots, scan = d.plots, d.spectrum
        self.assertFalse(plots.spectrum.card.isVisible())
        d.adjust.click()
        self.app.processEvents()
        self.assertTrue(plots.spectrum.card.isVisible())
        d.clear.click()
        view = plots.spectrum

        def click(x, y, button=Qt.LeftButton, modifiers=Qt.NoModifier):
            pt = view.mapFromScene(view.vb.mapViewToScene(QtCore.QPointF(x, y)))
            QtTest.QTest.mouseMove(view.viewport(), pt)
            QtTest.QTest.mouseClick(view.viewport(), button, modifiers, pt)
            self.app.processEvents()

        click(1700, 10)   # muted near the surface
        self.assertFalse(d.picks)
        click(1625, 400, modifiers=Qt.ShiftModifier)
        self.assertEqual(len(d.picks), 1)
        self.assertAlmostEqual(d.picks[0][0], .4, delta=.004)
        self.assertEqual(d.picks[0][1], 1600.)
        self.ready(d)
        np.testing.assert_array_equal(d.corrected.velocity, 1600.)
        click(2200, 840)
        self.assertEqual(len(d.picks), 2)
        self.ready(d)
        click(2200, 840, Qt.RightButton)
        self.assertEqual(len(d.picks), 1)
        d.undo.click()
        self.assertEqual(len(d.picks), 2)
        d.redo.click()
        self.assertEqual(len(d.picks), 1)
        d.restore.click()
        self.ready(d)
        self.assertIs(d.spectrum, scan)
        self.assertEqual(d.picks, velocity.EXAMPLE_PICKS)
        view.vb.setYRange(400, 1090, padding=0)
        plots.raw.vb.setXRange(8, 24, padding=0)
        for panel in plots.views:
            np.testing.assert_allclose(panel.vb.viewRange()[1], [400, 1090])
        np.testing.assert_allclose(plots.nmo.vb.viewRange()[0], [8, 24])
        d.reset.click()
        self.assertGreater(view.vb.viewRange()[1][1], 1600)

    def test_numerical_pick_update_clearing_and_range_recovery(self):
        d = self.example()
        d.choose.setCurrentIndex(1)
        d.speed.setValue(2150)
        d.commit.click()
        self.ready(d)
        self.assertEqual(len(d.picks), 3)
        self.assertEqual(d.picks[1], (.84, 2150.))
        self.assertEqual(d.corrected.velocity[420], 2150)
        d.time.setValue(1060.)
        d.speed.setValue(2350)
        d.commit.click()
        self.assertEqual(len(d.picks), 4)
        d.fields[1].setValue(2000)
        self.assertFalse(d.result_current())
        self.assertFalse(d.export_button.isEnabled())
        wait_until(lambda: d.notice.isVisible() and "未覆盖" in d.notice.text())
        with self.assertRaises(ValueError):
            d.snapshot()
        d.fields[1].setValue(3500)
        self.ready(d)
        self.assertEqual(len(d.picks), 4)
        self.assertEqual(d.spectrum.velocity[-1], 3500.)

    def test_undo_cannot_publish_old_picks_outside_narrower_scan(self):
        d = self.example()
        d.clear.click()
        self.assertNotIn("校正", d.actions["npz"].text())
        self.assertNotIn("nmo", d.snapshot().arrays())
        d.fields[1].setValue(2000)
        self.ready(d)
        d.undo.click()
        wait_until(lambda: d.notice.isVisible() and "未覆盖" in d.notice.text())
        self.assertFalse(d.export_button.isEnabled())
        self.assertIsNone(d.corrected)
        d.redo.click()
        self.ready(d)
        self.assertEqual(d.picks, ())
        self.assertFalse(d.restore.isEnabled())

    def test_stack_probe_time_link_export_and_stale_readout(self):
        d = self.example()
        plots = d.plots
        scan, result = d.spectrum, d.corrected
        plots.raw.vb.setYRange(400, 920, padding=0)
        plots.stack_button.click()
        self.assertIs(plots.nmo.pages.currentWidget(), plots.stack_plot)
        self.assertIn("叠加道", d.actions["png"].text())
        self.assertIs(d.corrected, result)
        self.assertIs(d.spectrum, scan)
        np.testing.assert_allclose(plots.stack_plot.vb.viewRange()[1], [400, 920])
        plots.stack_plot.vb.setYRange(220, 1010, padding=0)
        for view in plots.views:
            np.testing.assert_allclose(view.vb.viewRange()[1], [220, 1010])
        plots.stack_plot.hovered.emit(QtCore.QPointF(.8, 840.))
        self.assertIn("叠加振幅", d.status.full_text())
        self.assertIn("2200", d.status.full_text())
        right = d.snapshot().sheet().panels[2]
        self.assertIn("叠加道", right.title)
        np.testing.assert_array_equal(right.strokes[0].x, result.stack)
        np.testing.assert_allclose(right.strokes[0].y, 1000*scan.time)
        velocity_output.write(d, self.folder / "stack.png")
        self.assertFalse(QtGui.QImage(str(self.folder / "stack.png")).isNull())
        d.add_pick(.84, 2400.)
        plots.stack_plot.hovered.emit(QtCore.QPointF(.8, 840.))
        self.assertNotIn("叠加振幅", d.status.full_text())
        self.assertFalse(d.export_button.isEnabled())
        self.ready(d)
        self.assertTrue(plots.stack_button.isChecked())
        self.assertEqual(d.corrected.velocity[420], 2400.)
        plots.outputs.button(0).click()
        self.assertIs(plots.nmo.pages.currentWidget(), plots.nmo)
        self.assertNotIn("叠加道", d.actions["png"].text())
        np.testing.assert_array_equal(d.snapshot().sheet().panels[2].values, d.corrected.gather)
        plots.stack_button.click()
        d.clear.click()
        self.assertFalse(plots.stack_button.isEnabled())
        self.assertTrue(plots.outputs.button(0).isChecked())
        self.assertIs(plots.nmo.pages.currentWidget(), plots.nmo)

    def test_real_section_requires_geometry_and_preserves_local_position_and_region(self):
        vol = self.load()
        before = vol.data.copy()
        self.w.open_analysis(tool="linear")
        d = self.w._analysis
        d.navigation._commit(1)
        d.select_region((3, 12, 22, 311))
        wait_until(d.result_current)
        selection = d.selection
        d.wavefield.tools.items["velocity"].click()
        panel = self.w._velocity_window
        form = panel.form
        self.assertTrue(form.isVisible())
        self.assertIsNone(panel.geometry_spec)
        form.apply.click()
        self.assertIn("偏移距", form.message.text())
        self.assertFalse(panel.result_current())
        form.first.setValue(2)
        form.last.setValue(14)
        form.zero.setText("200")
        form.step.setText("-25")
        form.start.setText("150")
        form.apply.click()
        self.ready(panel)
        self.assertEqual(panel.geometry_spec.offsets, tuple(range(150, -151, -25)))
        self.assertEqual(panel.spectrum.time[0], .15)
        np.testing.assert_array_equal(panel.data, vol.data[1, 2:15].T)
        panel.add_pick(.36, 1800)
        self.ready(panel)
        panel.close()
        self.assertEqual(d.index.value(), 1)
        self.assertEqual(d.selection, selection)
        np.testing.assert_array_equal(vol.data, before)
        panel = d.navigate_to("velocity")
        self.ready(panel)
        self.assertEqual(panel.picks, ((.36, 1800),))
        panel.close()
        d.navigation._commit(2)
        wait_until(d.result_current)
        self.assertTrue(d.navigate_to("velocity").form.isVisible())

    def test_pasted_irregular_offsets_and_source_protection(self):
        self.load()
        d = self.w.open_velocity()
        d.form.mode.button(1).click()
        d.form.custom.setPlainText("0,100")
        d.form.apply.click()
        self.assertIn("17", d.form.message.text())
        values = [0, -100, 50, 250, 100, 20, 75, 160, 80, 120, 55, 7, 43, 90, 170, 50, 10]
        d.form.custom.setPlainText("，".join(map(str, values)))
        d.form.apply.click()
        self.ready(d)
        self.assertEqual(d.geometry_spec.offsets, tuple(values))
        d.add_pick(.25, 2250)
        self.ready(d)
        d.edit.click()
        self.assertFalse(d.result_current())
        d.form.cancel.click()
        self.assertTrue(d.result_current())
        path = self.folder / "source.npz"
        path.write_bytes(b"source")
        self.w.datasets[0].path = str(path)
        with self.assertRaisesRegex(ValueError, "覆盖"):
            velocity_output.write(d, path)
        self.assertEqual(path.read_bytes(), b"source")
        np.testing.assert_array_equal(offsets_from_text("1\t-2\n3", 3), [1, -2, 3])

    def test_irregular_subset_survives_edit_and_reopen(self):
        vol = self.load()
        d = self.w.open_velocity()
        f = d.form
        f.first.setValue(4)
        f.last.setValue(10)
        f.mode.button(1).click()
        values = np.arange(vol.nr)**2
        f.custom.setPlainText(" ".join(map(str, values)))
        f.apply.click()
        self.ready(d)
        d.add_pick(.15, 2050.)
        self.ready(d)
        d.edit.click()
        self.assertEqual(len(f.custom.toPlainText().split()), vol.nr)
        f.cancel.click()
        d.close()
        d = self.w.open_velocity()
        self.ready(d)
        d.edit.click()
        self.assertEqual(d.form.mode.checkedId(), 1)
        self.assertEqual(d.form.values()[0].offsets, tuple(values[4:11]))
        d.form.apply.click()
        self.ready(d)
        self.assertEqual(d.picks, ((.15, 2050.),))
        self.assertEqual(d.data.shape, (400, 7))

    def test_comparison_uses_visible_reference_and_local_position(self):
        self.load()
        self.w._append_dataset(synthetic_volume((4, 17, 400), seed=2, with_bad=False), "", "B")
        self.w._on_mode("shot")
        self.w.open_analysis(tool="difference")
        d = self.w._analysis
        wait_until(d.result_current)
        reference = 1-d.source.currentIndex()
        d.difference.reference.setCurrentIndex(reference)
        d.navigation._commit(1)
        wait_until(d.result_current)
        self.assertEqual(d.difference.indices[0], reference)
        view = d.navigate_to("velocity")
        self.assertTrue(view.form.isVisible())
        np.testing.assert_array_equal(view.original, self.w.datasets[reference].vol.data[1].T)
        view.close()
        self.assertEqual(d.index.value(), 1)

    def test_exports_retain_full_precision_and_import_validates_before_replacing(self):
        d = self.example()
        for ext in ("npz", "csv", "png"):
            path = self.folder / ("结果."+ext)
            with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                d.actions[ext].trigger()
            self.assertTrue(path.is_file())
        with np.load(self.folder / "结果.npz", allow_pickle=False) as archive:
            arrays = d.snapshot().arrays()
            self.assertEqual(set(archive.files), set(arrays))
            for name, data in arrays.items():
                np.testing.assert_array_equal(archive[name], data)
        png = QtGui.QImage(str(self.folder / "结果.png"))
        self.assertEqual(png.size().toTuple(), (4560, 1990))
        self.assertEqual(png.pixelColor(0, 0), QtGui.QColor("white"))
        np.testing.assert_allclose(velocity_output.read_picks(self.folder / "结果.csv", d.spectrum), d.picks)
        csv = self.folder / "picks.csv"
        for bad in ("time,velocity\n.4,2000", "time_ms,velocity_m_s\n400,0",
                    "time_ms,velocity_m_s\n400,2000\n400,1000", "time_ms,velocity_m_s\n400,nan"):
            csv.write_text(bad, encoding="utf8")
            with self.assertRaises(ValueError):
                velocity_output.read_picks(csv, d.spectrum)
        csv.write_text("time_ms,velocity_m_s\n700,2050\n400,1600", encoding="utf8")
        with patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(csv), "")):
            d.load.click()
        self.ready(d)
        np.testing.assert_allclose(d.picks, ((.4, 1600.), (.7, 2050.)))
        d.undo.click()
        self.ready(d)
        self.assertEqual(d.picks, velocity.EXAMPLE_PICKS)

    def test_slow_scan_can_stop_and_retry_with_geometry_and_picks_intact(self):
        d = self.example()
        before = d.geometry_spec, d.picks, d.size()
        original = velocity.scan_gather
        resume = threading.Event()
        self.addCleanup(resume.set)

        def slow(data, geom, spec, check, progress):
            progress(9)
            resume.wait(5)
            progress(30)
            check()
            return original(data, geom, spec, check, progress)

        with patch.object(velocity, "scan_gather", slow):
            d.fields[2].setValue(50)
            wait_until(lambda: d.progress.isVisible() and d.progress.value() == 9)
            self.assertEqual(d.progress.maximum(), 61)
            self.assertIn("9 / 61", d.status.full_text())
            self.assertTrue(d.scan_action.isVisible())
            self.assertFalse(d.export_button.isEnabled())
            d.scan_action.click()
            self.assertIs(d.body.currentWidget(), d.notice)
            self.assertFalse(d.progress.isVisible() or d._progress_tick.isActive())
            self.assertFalse(d.result_current())
            self.assertIn("重新扫描", d.scan_action.text())
            self.assertEqual(before, (d.geometry_spec, d.picks, d.size()))
        d.scan_action.click()
        self.app.processEvents()
        resume.set()
        self.ready(d)
        self.assertEqual(before, (d.geometry_spec, d.picks, d.size()))
        self.assertFalse(d.progress.isVisible() or d.scan_action.isVisible())
        self.assertEqual(len(d.spectrum.velocity), 61)

    def test_old_scan_and_correction_cannot_publish_after_newer_requests(self):
        d = self.example()
        original = velocity.scan_gather
        entered, resume = threading.Event(), threading.Event()
        self.addCleanup(resume.set)

        def slow(*args):
            entered.set()
            resume.wait(4)
            return original(*args)

        with patch.object(velocity, "scan_gather", slow):
            d.fields[2].setValue(30)
            wait_until(entered.is_set)
            d.fields[2].setValue(35)
            d.fields[2].setValue(50)
            self.assertFalse(d.result_current())
            with self.assertRaises(ValueError):
                velocity_output.write(d, self.folder / "stale.csv")
            self.assertFalse((self.folder / "stale.csv").exists())
            resume.set()
            self.ready(d)
        np.testing.assert_array_equal(d.spectrum.velocity, np.arange(1000, 4001, 50))
        for speed in (1500, 1775, 2025, 1650):
            d.add_pick(.40, speed)
            self.assertFalse(d.result_current())
        self.ready(d)
        self.assertEqual(d.corrected.velocity[200], 1650)
        self.assertEqual(d.plots.correction, d.corrected)
