"""Analysis navigation, popup editors and correlation identity at desktop sizes."""
import unittest

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import style
from seisview.analysis_dialog import AnalysisDialog, AUTO_CORR, MEASURE, REGION, TIME_FREQ

Qt = QtCore.Qt


class AnalysisLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        w = make_window()
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._view3d_failed = True
        for i in range(4):
            name = "recovered_" + "long_"*20 + str(i)+".npy"
            v = synthetic_volume((4, 48, 144), name=name, with_bad=False)
            v.data[:] = np.roll(v.data, 2*i, axis=-1)
            w.dataset_service.append_dataset(v, "", str(i))
        self.d = d = AnalysisDialog(w)
        self.addCleanup(d.close)
        d.show()
        d.source.setCurrentIndex(0)
        wait_until(d.result_current)

    def test_analysis_combos_fit_all_short_lists_after_switching(self):
        d = self.d
        d.quality_tab.click()
        p = d.diagnostic
        def check(combo):
            combo.setCurrentIndex(combo.count()-1)
            QtTest.QTest.qWait(80)
            combo.showPopup()
            try:
                QtTest.QTest.qWait(50)
                view = combo.view()
                self.assertEqual(view.verticalScrollBar().maximum(), 0)
                for n in range(combo.count()):
                    rect = view.visualRect(view.model().index(n, 0))
                    self.assertGreaterEqual(rect.top(), 0)
                    self.assertLess(rect.bottom(), view.viewport().height())
                self.assertLessEqual(view.window().width(), 640)
            finally:
                combo.hidePopup()
        for box in (d.source, p.target, p.choices[0]):
            check(box)
        d.correlation_tab.click()
        check(d.wavefield.target)
        d.comparisons.buttons()[0].click()
        check(d.difference.reference)
        check(d.difference.minuend)

    def test_short_display_keeps_axes_and_readings_inside_their_cards(self):
        d = self.d

        class Laptop:
            def availableGeometry(self):
                return QtCore.QRect(0, 0, 912, 494)

        screen = d.host.screen
        d.host.screen = lambda: Laptop()
        d._fit_window()
        self.app.processEvents()
        self.assertTrue(d.readout.compact)
        self.assertLessEqual(d.height(), 429)
        self.assertIs(d.readout.parentWidget(), d.regular)
        self.assertIs(d.body.parentWidget(), d.regular)
        self.assertFalse(d.spectrum.legend.isVisible())
        self.assertTrue(d.readout.metrics[3][1].isVisible())
        self.assertLess(d.readout.fields[3][1].geometry().right(), d.readout.width())
        self.assertGreaterEqual(d.readout.geometry().top(), d.body.geometry().bottom())
        before = d.selection
        for key in ("pair_stft", "pair_cwt", "pair_fk", "difference", "bands", "rmse", "amplitude"):
            with self.subTest(tool=key):
                if key == "difference":
                    d.pair.toggle.click()
                d.navigate_to(key)
                wait_until(d.result_current)
                self.app.processEvents()
                self.assertEqual(d.readout.isVisible(), key.startswith("pair_") or key == "amplitude")
                for chart in (d.section, d.spectrum):
                    if chart.isVisible():
                        self.assertTrue(chart.parentWidget().rect().contains(chart.geometry()),
                                        (key, chart.geometry(), chart.parentWidget().rect()))
        self.assertEqual(d.selection, before)
        d.host.screen = screen
        d._fit_window()
        d.resize(1140, 700)
        self.app.processEvents()
        self.assertFalse(d.readout.compact)
        self.assertIs(d.readout.parentWidget(), d.splitter.widget(1))
        self.assertTrue(d.spectrum.legend.isVisible())
        self.assertTrue(d.readout.metric_labels[1].isVisible())

    def test_reset_sweeps_without_overriding_selection_or_measurement(self):
        from unittest.mock import patch
        d = self.d
        d.tools_tab.click()
        d.methods.button(REGION).click()
        wait_until(d.result_current)
        anim = d.reset_sweep
        with patch.object(style, "reduce_motion", False):
            d.select_region((3, 20, 10, 72))
            d.reset.click()
            self.assertEqual(d.selection, d._full_box)
            self.assertFalse(d.reset.isEnabled())
            self.assertEqual(anim.state(), QtCore.QAbstractAnimation.Running)
            self.assertEqual(anim.duration(), style.MOTION["sweep"])
            first = d.reset.icon().pixmap(17, 17, QtGui.QIcon.Disabled).toImage()
            anim.setCurrentTime(anim.duration()//3)
            self.assertNotEqual(first, d.reset.icon().pixmap(17, 17, QtGui.QIcon.Disabled).toImage())
            d.restyle()
            d.select_region((4, 21, 11, 74))
            anim.setCurrentTime(anim.duration())
            self.assertTrue(d.reset.isEnabled())
            d.reset.click()
            wait_until(lambda: anim.state() == QtCore.QAbstractAnimation.Stopped)
            self.assertFalse(d.reset.isEnabled())
            d.select_region((3, 20, 10, 72))
            d.reset.click()
            d.methods.button(MEASURE).click()
            self.assertEqual(anim.state(), QtCore.QAbstractAnimation.Stopped)
            self.assertTrue(d.reset.icon().isNull())
            d.pick((2, 25))
            d.reset.click()
            self.assertFalse(d.points)
            self.assertEqual(d.reset.text(), "清除测点")
            self.assertTrue(d.reset.icon().isNull())
        with patch.object(style, "reduce_motion", True):
            d.methods.button(REGION).click()
            d.select_region((1, 14, 2, 43))
            d.reset.click()
            self.assertEqual(d.selection, d._full_box)
            self.assertEqual(anim.state(), QtCore.QAbstractAnimation.Stopped)
            self.assertFalse(d.reset.icon().isNull())

    def test_exact_gate_editor_and_single_trace(self):
        d = self.d
        d.correlation_tab.click()
        wait_until(d.result_current)
        outer = d.body.geometry()
        d.range_bar.click()
        editor = d.range_bar.editor
        self.addCleanup(editor.close)
        self.assertTrue(all(w.isVisible() for w in d.bounds))
        for field, value in zip(d.bounds, (4, 32, 10, 108)):
            field.setFocus()
            field.selectAll()
            QtTest.QTest.keyClicks(field, str(value))
            QtTest.QTest.keyClick(field, Qt.Key_Tab)
        QtTest.QTest.keyClick(d.bounds[3], Qt.Key_Up)
        QtTest.QTest.keyClick(editor, Qt.Key_Escape)
        self.assertFalse(editor.isVisible())
        wait_until(d.result_current)
        self.assertEqual(d.selection, (4, 32, 10, 109))
        self.assertIn("10–109", d.range_bar.toolTip())
        self.assertEqual(d.body.geometry(), outer)
        d.reset.click()
        self.assertEqual(d.selection, d._full_box)
        d.pages.button(0).click()
        d.kinds.button(TIME_FREQ).click()
        d.range_bar.click()
        self.assertFalse(d.bounds[1].isVisible())
        self.assertTrue(d.bounds[0].isVisible())
        d.bounds[0].selectAll()
        QtTest.QTest.keyClicks(d.bounds[0], "15")
        QtTest.QTest.keyClick(d.bounds[0], Qt.Key_Return)
        editor.close()
        self.assertEqual(d.selection[:2], (15, 15))

    def test_trace_colors_details_and_draggable_split(self):
        d = self.d
        d.correlation_tab.click()
        p = d.wavefield
        c = p.pair_view
        p.target.setCurrentIndex(p.target.findData(3))
        wait_until(d.result_current)
        self.app.processEvents()
        height = d.section.vb.height()
        self.assertGreater(height, 360)
        c.expand.click()
        wait_until(lambda: c.fold.state() == QtCore.QAbstractAnimation.Stopped)
        self.app.processEvents()
        self.assertGreater(d.section.vb.height(), 230)
        self.assertLess(d.section.vb.height(), height)
        c.split.moveSplitter(c.split.sizes()[0]-25, 1)
        self.app.processEvents()
        expanded = c.detail.height()
        c.expand.click()
        QtTest.QTest.qWait(60)
        c.expand.click()
        wait_until(lambda: c.fold.state() == QtCore.QAbstractAnimation.Stopped)
        self.app.processEvents()
        self.assertAlmostEqual(c.detail.height(), expanded, delta=2)
        for ids in ((0, 3), (3, 0)):
            if ids[0] == 3:
                p.swap.click()
                wait_until(d.result_current)
            self.assertEqual((d.source.currentIndex(), p.target.currentData()), ids)
            for k, slot in enumerate(ids):
                pen = c.traces[k].opts["pen"]
                self.assertEqual(pen.color(), QtGui.QColor(style.SCREEN_LINES[slot]))
                self.assertEqual(pen.style(), Qt.SolidLine if k == 0 else Qt.DashLine)
                self.assertIn(str(slot+1), c.keys[k].text())
            self.assertNotIn("增益", p.reading.text())
            c.more.click()
            self.assertTrue(c.details.isVisible())
            self.assertIn("点", c.values[3].text())
            self.assertEqual(float(c.values[-1].text()), 1.)
            c.details.close()
        c.expand.click()
        wait_until(lambda: c.fold.state() == QtCore.QAbstractAnimation.Stopped)
        self.assertLessEqual(abs(d.section.vb.height()-height), 1)
        self.assertEqual(c.split.handleWidth(), 0)
        old = p.result
        c.display_button.click()
        self.assertTrue(c.legend.isVisible())
        c.threshold.setValue(.7)
        c.mode.setCurrentIndex(3)
        c.settings.close()
        self.assertIs(old, p.result)
        self.assertFalse(any("各道最佳" in item[-1] for item in c.legend.items))
        d.transform_tab.click()
        self.assertIs(p.stack.currentWidget(), p.notice)
        self.assertFalse(c.more.isVisible())

    def test_toolbar_and_transport_stay_put_and_sources_do_not_overlap(self):
        d = self.d
        def geometry():
            return d.size(), d.body.geometry(), d.navigation.geometry(), d.action.geometry()
        stable = geometry()
        for tab in (d.transform_tab, d.attributes_tab, d.quality_tab, d.diff_tab, d.correlation_tab,
                    d.pages.button(0), d.kinds.button(AUTO_CORR), d.methods.button(REGION),
                    d.methods.button(MEASURE)):
            tab.click()
            QtTest.QTest.qWait(40)
            self.assertEqual(geometry(), stable, tab.text())
            self.assertLess(tab.mapTo(d, QtCore.QPoint()).y(), d.body.y())
            if tab is d.diff_tab:
                panel = d.difference
                for label, box in zip(panel.labels, (panel.reference, panel.minuend)):
                    self.assertLess(label.geometry().right(), box.x())
                    self.assertTrue(box.isVisible())
                    option = QtWidgets.QStyleOptionComboBox()
                    box.initStyleOption(option)
                    self.assertLess(len(option.currentText), len(box.currentText()))
            if tab is d.correlation_tab:
                self.assertLess(d.wavefield.pair_view.titles[0].geometry().right(), d.source.x())
        self.assertFalse(d.range_bar.isVisible())
        self.assertTrue(d.instructions.isVisible())
