"""Validate the shearlet controls against the same slice and coefficient grid."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import style, shearlet, section_output

Qt = QtCore.Qt


class ShearletUI(unittest.TestCase):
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
        dialog = getattr(self.w, "_shearlet_window", None)
        if dialog:
            dialog.close()

    def ready(self, dialog):
        wait_until(dialog.result_current, message=lambda: (dialog.notice.text(), dialog.status.full_text()))
        self.app.processEvents()
        self.assertTrue(dialog.export_button.isEnabled())

    def example(self):
        self.w.btn_find.click()
        finder = self.w.btn_find.popup
        finder.query.setText("FFST")
        QtTest.QTest.keyClick(finder.query, Qt.Key_Return, Qt.ControlModifier)
        d = self.w._shearlet_window
        d.resize(875, 460)
        self.ready(d)
        return d

    def load(self):
        vol = synthetic_volume((4, 17, 400), with_bad=False)
        self.w.dataset_service.install_primary(vol, "", "A", show_3d=False)
        self.w._on_mode("shot")
        self.app.processEvents()
        return vol

    def test_direction_strip_scale_memory_keyboard_and_common_levels(self):
        d = self.example()
        self.assertTrue(d.sample)
        self.assertFalse(d.controls.isVisible())
        d.advanced.click()
        self.assertTrue(d.controls.isVisible())
        self.assertFalse(self.w.datasets)
        self.assertEqual((d.index, d.levels.checkedId(), d.directions.checkedId()), (10, 2, 5))
        self.assertIn("+0.5 点/道", d.summary.text())
        self.assertEqual(d.views.checkedId(), 1)
        np.testing.assert_array_equal(d.output.image.image, d.component.reconstructed)
        d.common.click()
        np.testing.assert_array_equal(d.output.image.levels, d.raw.image.levels)
        d.views.button(2).click()
        original = d.frame.data
        np.testing.assert_allclose(d.output.image.image + d.component.reconstructed, original, atol=1.e-14)
        d.views.button(0).click()
        np.testing.assert_array_equal(d.output.image.image, d.component.coefficient)
        QtTest.QTest.keyClick(d, Qt.Key_Left)
        self.ready(d)
        self.assertEqual(d.component.band.slope, 0.)
        d.resize(690, 430)
        self.app.processEvents()
        size = d.size()
        d.levels.button(3).click()
        self.ready(d)
        self.assertEqual(d.size(), size)
        self.assertEqual(sum(b.isVisible() for b in d.directions.buttons()), 16)
        d.directions.button(0).click()
        self.ready(d)
        QtTest.QTest.keyClick(d, Qt.Key_Left)
        self.ready(d)
        self.assertEqual(d.directions.checkedId(), 15)
        d.levels.button(0).click()
        self.ready(d)
        self.assertFalse(d.raw.draw.isEnabled())
        self.assertEqual(d.index, 0)
        d.levels.button(2).click()
        self.ready(d)
        self.assertEqual(d.index, 9)
        d.strongest.click()
        self.ready(d)
        self.assertEqual(d.index, 10)
        d.close()
        self.assertTrue(self.w.slice_empty.isVisible())
        self.assertIsNone(self.w._shearlet_window)

    def test_line_follows_data_coordinates_in_either_direction_and_survives_zoom(self):
        d = self.example()
        view = d.raw
        view.vb.setRange(xRange=(40, 220), yRange=(140, 240), padding=0)
        self.app.processEvents()
        np.testing.assert_allclose(d.output.vb.viewRange(), [[40, 220], [140, 240]])

        def drag(start, end, shift=True):
            a, b = [view.mapFromScene(view.vb.mapViewToScene(QtCore.QPointF(*pt))) for pt in (start, end)]
            mods = Qt.ShiftModifier if shift else Qt.NoModifier
            QtTest.QTest.mousePress(view.viewport(), Qt.LeftButton, mods, a)
            QtTest.QTest.mouseMove(view.viewport(), b)
            self.assertIsNotNone(view.start)
            QtTest.QTest.mouseRelease(view.viewport(), Qt.LeftButton, mods, b)
            self.assertIsNone(view.start)
            self.ready(d)
            self.assertFalse(view.draw.isChecked())

        drag((68, 215), (186, 156))
        self.assertEqual(d.index, 8)
        view.draw.click()
        drag((175, 205), (80, 205), shift=False)
        self.assertEqual(d.index, 9)
        view.draw.click()
        drag((186, 156), (68, 215), shift=False)
        self.assertEqual(d.index, 8)
        drag((84, 149), (84, 228))
        self.assertEqual(d.index, 5)
        np.testing.assert_allclose(d.output.vb.viewRange(), [[40, 220], [140, 240]])
        view.draw.click()
        QtTest.QTest.keyClick(d, Qt.Key_Escape)
        self.assertTrue(d.isVisible())
        self.assertFalse(view.draw.isChecked())
        d._hover(QtCore.QPointF(80., 195.))
        self.assertIn("道 80", d.status.full_text())
        self.assertTrue(all(c.isVisible() for c in d.output.cursors))
        d._hover(None)
        self.assertFalse(any(c.isVisible() for c in d.output.cursors))
        d.reset.click()
        self.assertGreater(view.vb.viewRange()[1][1], 380.)

    def test_exported_window_reproduces_coefficients_and_synthesis_from_input(self):
        d = self.example()
        d.directions.button(3).click()
        self.ready(d)
        path = self.folder / "分解.npz"
        npz, png = d.export_button.menu().actions()
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            npz.trigger()
        with np.load(path, allow_pickle=False) as archive:
            index = int(archive["band_index"])
            self.assertEqual(index, 8)
            self.assertEqual(archive["slope_samples_per_trace"][index], -.5)
            self.assertTrue(np.isnan(archive["angle_deg"][0]))
            self.assertAlmostEqual(np.sum(archive["energy_fraction"]), 1.)
            window = archive["analysis_window_rfft"]
            # Use the same input precision as prepare(), even when NumPy preserves float32.
            section = np.asarray(d.frame.data, dtype=np.float64)
            spec = np.fft.rfft2(section)
            np.testing.assert_allclose(np.fft.irfft2(spec*window, s=section.shape),
                                       archive["coefficient"], atol=1.e-14)
            np.testing.assert_allclose(np.fft.irfft2(spec*window**2, s=section.shape),
                                       archive["reconstructed"], atol=1.e-14)
            np.testing.assert_allclose(archive["reconstructed"]+archive["remainder"], d.frame.data, atol=1.e-14)
        path = self.folder / "成分.png"
        d.views.button(2).click()
        with patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            png.trigger()
        self.assertEqual(QtGui.QImage(str(path)).size().toTuple(), (3600, 2100))
        np.testing.assert_array_equal(d.snapshot().sheet().panels[1].values, d.component.remainder)

    def test_new_direction_and_cache_win_over_obsolete_work(self):
        d = self.example()
        entered, resume = threading.Event(), threading.Event()
        self.addCleanup(resume.set)
        original = shearlet.Frame.extract

        def slow(*args):
            entered.set()
            resume.wait(4)
            return original(*args)

        with patch.object(shearlet.Frame, "extract", slow):
            d.directions.button(3).click()
            wait_until(entered.is_set)
            self.assertFalse(d.result_current())
            self.assertFalse(d.export_button.isEnabled())
            with self.assertRaises(ValueError):
                d.snapshot()
            d.select(12)
            d.select(9)
            d.select(10)
            self.assertTrue(d.result_current())
            self.assertEqual(d.component.band.slope, .5)
            resume.set()
            d.select(8)
            self.ready(d)
        self.assertEqual(d.component.band.slope, -.5)
        self.assertEqual(d.directions.checkedId(), 3)

    def test_tab_uses_current_slice_with_original_selection_and_rejects_tiny_inputs(self):
        vol = self.load()
        before = vol.data.copy()
        self.w.open_analysis(tool="linear")
        inspector = self.w._analysis
        inspector.navigation._commit(1)
        inspector.select_region((3, 12, 22, 311))
        wait_until(inspector.result_current)
        selection = inspector.selection
        wf = inspector.wavefield
        wf.tools.items["shearlet"].click()
        d = self.w._shearlet_window
        self.ready(d)
        self.assertFalse(d.sample)
        np.testing.assert_array_equal(d.frame.data, before[1].T)
        d.close()
        self.assertEqual(inspector.selection, selection)
        self.assertEqual(inspector.index.value(), 1)
        np.testing.assert_array_equal(vol.data, before)
        inspector.close()
        small = synthetic_volume((3, 12, 80), with_bad=False)
        self.w.dataset_service.install_primary(small, "", "B", show_3d=False)
        self.w.open_analysis(tool="linear")
        wf = self.w._analysis.wavefield
        self.assertFalse(wf.tools.items["shearlet"].isEnabled())
        self.assertIn("16", wf.tools.items["shearlet"].toolTip())
        self.assertTrue(wf.tools.items["migration"].isEnabled())
        self.assertIsNone(self.w.open_section_tool("shearlet"))
