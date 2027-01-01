"""The linked cursor is read-only, screen-space and tied to the original grid."""
import math
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import style
from seisview.workspace_probe import amplitude

Qt = QtCore.Qt


class ProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = w = make_window()
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._view3d_failed = True
        motion = patch.object(style, "reduce_motion", True)
        motion.start()
        self.addCleanup(motion.stop)
        w._size_mode = "fixed"
        w.resize(1180, 820)

    def load(self, count=2):
        w = self.w
        for i in range(count):
            volume = synthetic_volume((6, 33, 703), scale=i+1, with_bad=False)
            w._append_dataset(volume, "", "ABCD"[i])
        w.chk_sync.setChecked(True)
        w._on_mode("shot")
        self.app.processEvents()
        w.probe.invalidate()
        w.status.set_context("工作区")

    @staticmethod
    def visible(panel):
        return hasattr(panel, "_probe_target") and panel._probe_target.isVisible()

    def test_markers_are_opt_in_without_changing_sync_readings_or_picks(self):
        self.load(4)
        w = self.w
        self.assertFalse(w.chk_probe.isChecked())
        self.assertFalse(w.chk_highlight.isChecked())
        w._on_hover(0, 5, 17)
        self.assertEqual(len(w.status.reading.values), 4)
        before = w.probe.copy_text()
        self.assertFalse(any(hasattr(p, "_probe_target") for p in w.panels))
        selection = w.active, [d.pos.copy() for d in w.datasets]
        w.chk_probe.click()
        w._on_hover(0, 5, 17)
        self.assertEqual(w.probe.copy_text(), before)
        self.assertEqual([self.visible(p) for p in w.panels], [False, True, True, True])
        w._on_hover(0, 6, 18)
        w.chk_probe.click()
        QtTest.QTest.qWait(35)
        self.assertFalse(any(self.visible(p) for p in w.panels))
        self.assertTrue(w.chk_sync.isChecked())
        self.assertEqual(selection, (w.active, [d.pos for d in w.datasets]))
        w.chk_sync.setChecked(False)
        w.chk_probe.setChecked(True)
        w.datasets[2].pos["shot"] += 1
        w._on_hover(0, 5, 17)
        self.assertEqual([self.visible(p) for p in w.panels], [False, True, False, True])
        self.assertFalse(w.chk_sync.isChecked())

    def test_display_restores_marker_and_frame_preferences_separately(self):
        from seisview.workbench import apply_display, display_state
        self.load(2)
        w = self.w
        w.chk_highlight.click()
        state = display_state(w)
        w.chk_highlight.click()
        w.chk_probe.click()
        w._on_hover(0, 5, 17)
        self.assertTrue(self.visible(w.panels[1]))
        apply_display(w, state, relayout=False)
        self.assertFalse(w.chk_probe.isChecked() or self.visible(w.panels[1]))
        self.assertTrue(w.chk_highlight.isChecked())
        self.assertTrue(w.panels[w.active]._selected)
        w.clear_data()
        self.assertFalse(w.chk_probe.isChecked() or w.chk_highlight.isChecked())

    def test_original_values_and_marker_follow_all_axes_even_when_decimated(self):
        self.load(4)
        w = self.w
        w.chk_probe.setChecked(True)
        w.combo_dec.setCurrentIndex(w.combo_dec.findData(512))
        w.chk_agc.setChecked(True)
        for mode, col, row in (("shot", 7, 217), ("recv", 2, 41), ("time", 3, 4)):
            w._on_mode(mode)
            self.app.processEvents()
            pos = w.datasets[1].pos
            indices = {"shot": (pos["shot"], col, row), "recv": (col, pos["recv"], row),
                       "time": (row, col, pos["time"])}[mode]
            if mode == "shot":
                self.assertLess(w.panels[0].view.slice_shape()[0], 703)
            before = w.active, [ds.pos.copy() for ds in w.datasets]
            w._on_hover(1, col, row)
            reading = w.status.reading
            self.assertEqual(reading.indices, indices)
            self.assertEqual(len(reading.values), 4)
            for i, value, ink in reading.values:
                self.assertEqual(value, w.datasets[i].vol.data[indices])
                panel = w.panels[i]
                self.assertEqual(self.visible(panel), i != 1)
                if i == 1:
                    continue
                target = panel._probe_target
                self.assertTrue(target.testAttribute(Qt.WA_TransparentForMouseEvents))
                point = panel.view.mapToView(QtCore.QPointF(target.geometry().center()))
                x, y = panel.view._to_cell(point)
                self.assertLessEqual(abs(x-col), 1)
                self.assertLessEqual(abs(y-row), 2)
            self.assertEqual(before, (w.active, [ds.pos for ds in w.datasets]))
            w.panels[1].view.hover_left.emit()
            self.assertIsNone(w.status.reading)
            self.assertFalse(any(self.visible(p) for p in w.panels))

    def test_incompatible_or_independent_slices_are_not_sampled(self):
        self.load(3)
        w = self.w
        w.datasets[2].vol.dt *= 2
        w._on_hover(1, 5, 50)
        self.assertEqual([k for k, _, _ in w.status.reading.values], [0, 1])
        self.assertFalse(self.visible(w.panels[2]))
        w.probe.clear()
        w.datasets[0].pos["shot"] += 1
        w._on_hover(1, 5, 50)
        self.assertIsNone(w.status.reading)
        self.assertTrue(w.panels[1].hover.isVisible())
        w.datasets[0].pos["shot"] -= 1
        w.chk_sync.setChecked(False)
        w._on_hover(1, 5, 50)
        self.assertIsNone(w.status.reading)
        self.assertFalse(any(self.visible(p) for p in w.panels))
        w.chk_sync.setChecked(True)
        w._on_hover(1, 5, 50)
        self.assertIsNotNone(w.status.reading)
        w._on_hover(1, -1, 1)
        wait_until(lambda: w.status.reading is None)
        self.assertFalse(any(self.visible(p) for p in w.panels))

    def test_pointer_burst_ends_at_last_sample_and_navigation_clears_stale_overlays(self):
        self.load()
        w = self.w
        panel = w.panels[0]
        view = panel.view
        # Reopening at the same screen position must not depend on where the
        # previous test left the global cursor. Qt suppresses zero-length moves.
        target = view.viewport()
        point = view.image_rect().center()
        event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(point),
                                  QtCore.QPointF(target.mapToGlobal(point)),
                                  Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        self.app.sendEvent(target, event)
        wait_until(lambda: w.status.reading is not None)
        for i in range(50):
            w._on_hover(0, 6, i)
        wait_until(lambda: w.status.reading.indices[2] == 49)
        view.getViewBox().setXRange(0, 10, padding=0)
        self.assertIsNone(w.status.reading)
        self.assertFalse(panel.hover.isVisible())
        w._on_hover(0, 0, 10)
        w._on_hover(0, 1, 11)
        self.assertTrue(w.probe.timer.isActive())
        w._on_mode("recv")
        QtTest.QTest.qWait(40)
        self.assertIsNone(w.status.reading)
        self.assertFalse(any(self.visible(p) for p in w.panels))
        w._on_hover(1, 2, 22)
        w.clear_data()
        self.app.processEvents()
        self.assertIsNone(w.status.reading)
        self.assertFalse(w.probe.timer.isActive())

    def test_compact_screen_keeps_coordinates_and_curves_readable(self):
        self.load(2)
        w = self.w
        w.resize(725, 490)
        self.app.processEvents()
        w.status.setText("工作区")
        panel = w.panels[0]
        w._on_hover(0, 4, 15)
        self.assertFalse(panel.hover.isVisible())
        self.assertIn("15", w.status.reading.coordinates)
        self.assertFalse(any(self.visible(p) for p in w.panels))
        w.chk_probe.setChecked(True)
        w._on_hover(0, 4, 15)
        size = w.size()
        self.assertFalse(w.grab().isNull())
        self.assertEqual(size, w.size())
        self.assertTrue(self.visible(panel))
        trace = w.trace_view
        self.assertTrue(trace.time_axis.compact)
        self.assertLessEqual(trace.plot.height(), trace.height())
        self.assertLessEqual(trace.time_axis.sceneBoundingRect().bottom(), trace.plot.height()+1)
        self.assertTrue(trace.time_axis.tickStrings([.5], 1., .1)[0].endswith("s"))
        trace.set_time_axis(False)
        self.assertTrue(trace.time_axis.tickStrings([15], 1., 5)[0].endswith("点"))
        self.assertFalse(trace.time_axis.label.isVisible())
        w.resize(1180, 820)
        self.app.processEvents()
        self.assertFalse(trace.time_axis.compact)
        self.assertTrue(trace.time_axis.label.isVisible())
        self.assertIsNone(w.status.reading)
        self.assertFalse(self.visible(panel))

    def test_copy_uses_final_pointer_and_full_precision_without_stealing_edit_shortcuts(self):
        self.load(2)
        w = self.w
        w.activateWindow()
        view = w.panels[0].view
        view.setFocus()
        wait_until(view.hasFocus)
        w._on_hover(0, 4, 10)
        w._on_hover(0, 4, 17)
        s = w.datasets[0].pos["shot"]
        with patch("PySide6.QtWidgets.QApplication.clipboard") as clipboard:
            QtTest.QTest.keyClick(view, Qt.Key_C, Qt.ControlModifier)
            written = clipboard.return_value.setText
            written.assert_called_once()
            labels, values = written.call_args.args[0].splitlines()
            self.assertEqual(labels.split("\t")[-1], "差值 2 − 1")
            x, y = (float(d.vol.data[s, 4, 17]) for d in w.datasets)
            self.assertEqual(list(map(float, values.split("\t"))), [s, 4, 17, x, y, y-x])
            w.target_index.setFocus()
            wait_until(w.target_index.hasFocus)
            QtTest.QTest.keyClick(w, Qt.Key_C, Qt.ControlModifier)
            written.assert_called_once()
            view.hover_left.emit()
            self.assertFalse(w.probe.copy_text())
        w.chk_sync.setChecked(False)
        w.datasets[1].vol.data[s, 4, 17] = np.nan
        w._on_hover(1, 4, 17)
        labels, values = w.probe.copy_text().splitlines()
        self.assertEqual(labels.split("\t")[-1], "数据 2")
        self.assertEqual(values.split("\t"), [str(s), "4", "17", ""])

    def test_invalid_samples_and_narrow_status_have_a_finite_layout(self):
        self.load(4)
        w = self.w
        s = w.datasets[0].pos["shot"]
        w.datasets[2].vol.data[s, 7, 22] = np.nan
        w._on_hover(1, 7, 22)
        reading = w.status.reading
        self.assertTrue(math.isnan(reading.values[2][1]))
        self.assertEqual(amplitude(float("inf")), "—")
        self.assertEqual(amplitude(float("nan")), "—")
        self.assertEqual(amplitude(-.0015), "-1.50000e-03")
        image = QtGui.QImage(530, 27, QtGui.QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        with QtGui.QPainter(image) as painter:
            painter.setFont(w.status.font())
            self.assertTrue(reading.draw(painter, image.rect()))
        self.assertTrue(any(image.pixelColor(x, y).alpha() for x in range(530) for y in range(27)))
