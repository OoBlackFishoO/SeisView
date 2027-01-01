"""Stolt imaging keeps the reference section, axes and export in sync."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import style, migration, section_output

Qt = QtCore.Qt


class MigrationUI(unittest.TestCase):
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
        dialog = getattr(self.w, "_migration_window", None)
        if dialog:
            dialog.close()

    def ready(self, dialog):
        wait_until(dialog.result_current, message=lambda: (dialog.notice.text(), dialog.status.full_text()))
        self.app.processEvents()
        self.assertTrue(dialog.export_button.isEnabled())

    def example(self):
        self.w.btn_find.click()
        finder = self.w.btn_find.popup
        finder.query.setText("Stolt")
        QtTest.QTest.keyClick(finder.query, Qt.Key_Return, Qt.ControlModifier)
        d = self.w._migration_window
        d.resize(875, 460)
        self.ready(d)
        return d

    def load(self):
        vol = synthetic_volume((4, 17, 400), with_bad=False)
        self.w.dataset_service.install_primary(vol, "", "A", show_3d=False)
        self.w._on_mode("shot")
        self.app.processEvents()
        return vol

    def test_example_and_clicks_preserve_the_focus_beneath_the_marker(self):
        d = self.example()
        self.assertFalse(self.w.datasets)
        self.assertTrue(d.edit.isHidden())
        self.assertEqual(d.size().toTuple(), (875, 460))
        p = d.plots
        self.assertEqual(p.pin, (160, 50))
        np.testing.assert_allclose(p.curve.getData()[1][[20, 50]], [400., 320.])
        d.example_point.click()
        self.assertEqual(p.pin, (340, 100))
        p._hover(p.output, QtCore.QPointF(1200, 460))
        self.assertIn("1200 m", d.status.full_text())
        self.assertEqual(d.snapshot().pin, (340, 100))
        p._hover(p.output, None)
        self.assertIn("680 ms", d.status.full_text())
        pt = p.output.mapFromScene(p.output.vb.mapViewToScene(QtCore.QPointF(400., 320.)))
        QtTest.QTest.mouseClick(p.output.viewport(), Qt.LeftButton, pos=pt)
        self.assertAlmostEqual(p.x[p.pin[1]], 400., delta=8.)
        self.assertAlmostEqual(p.milliseconds[p.pin[0]], 320., delta=5.)
        self.assertEqual(d.snapshot().sheet().panels[1].strokes[-1].symbol, "ring")
        QtTest.QTest.mouseClick(p.output.viewport(), Qt.RightButton, pos=pt)
        self.assertIsNone(p.pin)
        self.assertNotIn("pick_time_s", d.snapshot().arrays())
        d.close()
        self.assertIsNone(self.w._migration_window)
        self.assertTrue(self.w.slice_empty.isVisible())

    def test_two_way_time_depth_and_zoom_follow_velocity_and_preserve_the_plan(self):
        d = self.example()
        p, plan = d.plots, d.plan
        p.raw.vb.setRange(xRange=(200, 1200), yRange=(220, 720), padding=0)
        d.units.button(1).click()
        d.speed.setValue(1600)
        self.ready(d)
        self.assertIs(d.plan, plan)
        self.assertEqual(p.pin, (160, 50))
        np.testing.assert_allclose(p.output.vb.viewRange(), [[200., 1200.], [176., 576.]])
        p.output.vb.setYRange(256, 544, padding=0)
        np.testing.assert_allclose(p.raw.vb.viewRange()[1], [320., 680.])
        p.fields.button(1).click()
        np.testing.assert_array_equal(p.output.image.image, d.focused.envelope)
        self.assertAlmostEqual(d.snapshot().arrays()["pick_depth_m"], 256.)
        d.reference.click()
        self.ready(d)
        np.testing.assert_allclose(p.output.vb.viewRange()[1], [320., 680.])
        d.taper.setValue(0)
        self.ready(d)
        self.assertIsNot(d.plan, plan)
        self.assertEqual(d.plan.edge, 0)
        self.assertEqual(p.pin, (160, 50))
        d.reset.click()
        self.assertGreater(p.raw.vb.viewRange()[1][1], 1200.)

    def test_confirm_input_scales_report_invalid_fields_and_keep_inspector_local(self):
        vol = self.load()
        before = vol.data.copy()
        self.w.open_analysis(tool="linear")
        inspector = self.w._analysis
        inspector.navigation._commit(1)
        inspector.select_region((3, 12, 22, 311))
        wait_until(inspector.result_current)
        selection = inspector.selection
        action = inspector.wavefield.tools.items["migration"]
        self.assertTrue(action.isVisible() and action.isEnabled())
        self.assertIn("独立窗口", action.toolTip())
        action.click()
        d = self.w._migration_window
        f = d.form
        self.assertTrue(f.isVisible())
        self.assertIsNone(d.sampling)
        f.apply.click()
        self.assertIn("速度", f.message.text())
        f.speed.setText("2100")
        f.dt.setText("2")
        f.dx.setText("nan")
        f.apply.click()
        self.assertIn("间距", f.message.text())
        self.assertFalse(d.result_current())
        f.dx.setText("10")
        f.apply.click()
        self.ready(d)
        self.assertEqual(d.sampling, migration.Sampling(.002, 10.))
        self.assertTrue(d.example_point.isHidden())
        np.testing.assert_array_equal(d.data, before[1].T)
        d.plots.pick((120, 9))
        d.edit.click()
        self.assertFalse(d.result_current())
        f.cancel.click()
        self.assertTrue(d.result_current())
        self.assertEqual(d.plots.pin, (120, 9))
        d.edit.click()
        f.dx.setText("12.5")
        f.apply.click()
        self.ready(d)
        self.assertIsNone(d.plots.pin)
        self.assertEqual(d.plots.x[1], 12.5)
        d.close()
        self.assertEqual(inspector.selection, selection)
        self.assertEqual(inspector.index.value(), 1)
        np.testing.assert_array_equal(vol.data, before)
        inspector.close()

    def test_npz_and_png_match_current_snapshot_and_protect_existing_output(self):
        d = self.example()
        d.units.button(1).click()
        d.plots.fields.button(1).click()
        path = self.folder / "成像.npz"
        npz_action, png_action = d.export_button.menu().actions()
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            npz_action.trigger()
        with np.load(path, allow_pickle=False) as archive:
            fields = d.snapshot().arrays()
            self.assertEqual(set(archive.files), set(fields))
            for key, values in fields.items():
                np.testing.assert_array_equal(archive[key], values)
            self.assertEqual(float(archive["velocity_m_s"]), 2000.)
            self.assertEqual(archive["migrated"].shape, (601, 201))
        png = self.folder / "定位.png"
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(png), "")):
            png_action.trigger()
        self.assertEqual(QtGui.QImage(str(png)).size().toTuple(), (3600, 2100))
        before = path.read_bytes()
        original = section_output.tasks.run_offthread

        def changed(*args, **kwargs):
            original(*args, **kwargs)
            d.example_point.click()

        with patch.object(section_output.tasks, "run_offthread", changed):
            with self.assertRaisesRegex(ValueError, "条件已变化"):
                section_output.write(d, path)
        self.assertEqual(path.read_bytes(), before)

    def test_superseded_speed_cannot_publish_or_export(self):
        d = self.example()
        entered, resume = threading.Event(), threading.Event()
        original = migration.focus
        self.addCleanup(resume.set)

        def slow(*args):
            entered.set()
            resume.wait(4)
            return original(*args)

        with patch.object(migration, "focus", slow):
            d.speed.setValue(1600)
            wait_until(entered.is_set)
            d.speed.setValue(1800)
            self.assertFalse(d.result_current())
            self.assertFalse(d.export_button.isEnabled())
            with self.assertRaises(ValueError):
                section_output.write(d, self.folder / "stale.npz")
            self.assertFalse((self.folder / "stale.npz").exists())
            resume.set()
            self.ready(d)
        self.assertEqual(d.focused.image.velocity, 1800.)
        self.assertIs(d.plots.focused, d.focused)
