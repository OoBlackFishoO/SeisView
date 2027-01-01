"""Known signals, alignment guards and real Qt interactions in the analysis tools."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from seisview import analysis as calc
from seisview.analysis_dialog import AnalysisDialog, AMPLITUDE, MEASURE, REGION, TIME_FREQ, FK, AUTO_CORR


class AnalysisTests(unittest.TestCase):
    def test_linear_autocorrelation_without_wraparound(self):
        for n in (31, 128):
            a = np.random.default_rng(4).normal(size=n)+40.
            a[0] += 6.
            y = a-a.mean()
            expected = np.correlate(y, y, mode="full")[n-1:]
            np.testing.assert_allclose(calc.autocorrelation(a), expected/expected[0], atol=1e-13)
        for values in (np.zeros(16), np.full(16, np.nan), np.ones(2)):
            with self.assertRaises(ValueError):
                calc.autocorrelation(values)

    def test_one_sided_scaling_and_inverted_traces(self):
        for n in (125, 128):
            wave = 2*np.cos(2*np.pi*12*np.arange(n)/n)
            freq, amp = calc.amplitude(np.column_stack([wave, -wave])+80, 1/n)
            self.assertAlmostEqual(amp.max(), 2.)
            self.assertEqual(calc.band(freq, amp), (12., 12., 12.))
        _, amp = calc.amplitude(((-1.)**np.arange(128))[:, None], 1/128)
        self.assertAlmostEqual(amp[-1], 1.)
        self.assertIsNone(calc.band(*calc.amplitude(np.zeros((32, 1)), .002)))

    def test_fk_frequency_sign_nyquist_and_immutability(self):
        for k in (-.012, .012):
            t = np.arange(500)[:, None]*.002
            x = np.arange(40)*12.5
            plane = 2*np.cos(2*np.pi*(30*t-k*x))
            original = plane.copy()
            image = calc.fk(plane, .002, 12.5)
            i, j = np.unravel_index(image.db.argmax(), image.db.shape)
            self.assertEqual(image.freq[i], 30)
            self.assertAlmostEqual(image.x[j], k)
            self.assertEqual(image.freq[-1], 250)
            self.assertAlmostEqual(image.x[0], -.04)
            self.assertEqual(image.db[i, j], 0.)
            np.testing.assert_array_equal(plane, original)

    def test_stft_time_origin_and_frequency(self):
        t = np.arange(500)*.002
        s = calc.spectrogram(np.cos(2*np.pi*30*t), .002, start=200, length=100)
        self.assertAlmostEqual(s.x[0], (200+49.5)*.002)
        self.assertTrue(np.all(s.freq[s.db.argmax(axis=0)] == 30))
        self.assertTrue(np.all(np.isfinite(s.db)))

    def test_common_peak_retains_gain_and_handles_silent_data(self):
        signal = np.arange(100, dtype=float)
        a = calc.spectrogram(signal, .01)
        b = calc.spectrogram(signal*2, .01)
        silent = calc.spectrogram(signal*0, .01, allow_silent=True)
        scaled = calc.common_reference([a, b, silent])
        self.assertAlmostEqual(scaled[0].db.max(), -20*np.log10(2), places=4)
        self.assertEqual(scaled[1].db.max(), 0.)
        self.assertEqual(scaled[2].db.max(), -120.)
        self.assertEqual(a.db.max(), 0.)
        with self.assertRaises(ValueError):
            calc.common_reference([silent])

    def test_invalid_spectral_windows(self):
        for x in (np.zeros((100, 1)), np.zeros((3, 10)), np.full((10, 10), np.nan)):
            with self.assertRaises(ValueError):
                calc.fk(x, .001, 10)
        with self.assertRaises(ValueError):
            calc.spectrogram(np.ones(32), .001, length=64)
        with self.assertRaises(ValueError):
            calc.fk(np.broadcast_to(1, (10000, 900)), .001, 10)

    def test_statistics_common_finite_and_undefined(self):
        x = np.array([[1, -2, np.inf, 4, np.nan]])
        stats = calc.statistics(x)
        self.assertEqual(stats["有效率"], .6)
        self.assertEqual(stats["能量"], 21)
        self.assertAlmostEqual(stats["RMS"], np.sqrt(7))
        self.assertEqual(stats["均值"], 1.)
        comp = calc.compare(x, np.array([[-2, 4, 5, np.nan, 0]]))
        self.assertEqual(comp["共同有效点"], 2)
        self.assertAlmostEqual(comp["相关系数"], -1)
        self.assertEqual(comp["相对误差"], 3.)
        blank = np.zeros((5, 2))
        self.assertIsNone(calc.compare(blank, blank)["相对误差"])
        self.assertIsNone(calc.compare(blank, blank)["相关系数"])
        self.assertIsNone(calc.statistics(np.full_like(blank, np.nan))["RMS"])

    def test_measures_on_all_axes(self):
        v = synthetic_volume((40, 40, 100))
        v.dt, v.dx, v.ds = .002, 12.5, 25.
        a, b = (0, 0), (30, 63)
        m = calc.measure(v, "shot", a, b)
        self.assertEqual(m["水平距离"], "375 m")
        self.assertEqual(m["时间差"], "126 ms")
        self.assertEqual(m["视速度"], "2976.19 m/s")
        self.assertEqual(calc.measure(v, "recv", b, a)["水平距离"], "750 m")
        self.assertIsNone(calc.measure(v, "recv", a, (2, 0))["视速度"])
        self.assertNotIn("视速度", calc.measure(v, "time", a, (3, 9)))
        v.meta["geometry_known"] = False
        self.assertEqual(calc.measure(v, "shot", a, b), {"道号差": "30", "采样点差": "63"})


class InspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = make_window()
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.Type.DeferredDelete)
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)
        self.w._view3d_failed = True

    def dialog(self, shape=(3, 30, 200), second=False):
        w = self.w
        w.dataset_service.install_primary(synthetic_volume(shape, with_bad=False), "", "A", show_3d=False)
        if second:
            w._append_dataset(synthetic_volume(shape, scale=2., name="两倍增益", with_bad=False), "", "B")
        d = AnalysisDialog(w)
        self.addCleanup(d.close)
        d.show()
        wait_until(d.result_current, message=d.feedback.text)
        return d

    def test_selection_feedback_tracks_inclusive_bounds_and_points(self):
        d = self.dialog(second=True)
        d.select_region((3, 21, 20, 150))
        self.assertIn("19 道 × 131", d.instructions.full_text())
        self.assertTrue(d.reset.isEnabled())
        d.pages.button(1).click()
        d.methods.button(REGION).click()
        d.refresh()
        first = d.table.item(0, 1)
        d.adjust_region((3, 20, 20, 150))
        d.refresh()
        self.assertIs(first, d.table.item(0, 1))
        self.assertIn("18 道", d.instructions.full_text())
        d.reset.click()
        self.assertFalse(d.reset.isEnabled())
        d.methods.button(MEASURE).click()
        self.assertFalse(d.reset.isEnabled())
        d.pick((2, 7))
        self.assertIn("终点", d.instructions.full_text())
        d.reset.click()
        self.assertIn("起点", d.instructions.full_text())

    def test_live_section_colors_keep_region_zoom_and_raw_statistics(self):
        w = self.w
        w.btn_compare_sample.click()
        w.open_analysis()
        d = w._analysis
        QtTest.QTest.qWait(160)

        def check_section():
            panel = w.panels[d.source.currentIndex()]
            np.testing.assert_array_equal(d.section.backdrop.image, panel.view._img.image)

        check_section()
        w.chk_agc.click()
        check_section()
        d.pages.button(1).click()
        d.methods.button(REGION).click()
        d.select_region((10, 26, 20, 48))
        d.refresh()
        d.section.vb.scaleBy((.6, .6))
        zoom = d.section.vb.viewRange()
        stats, raw = d.clipboard_text, d.face.copy()
        w.cmap_combo.set_cmap("gray")
        check_section()
        w.chk_agc.click()
        check_section()
        np.testing.assert_allclose(zoom, d.section.vb.viewRange())
        self.assertEqual(d.selection, (10, 26, 20, 48))
        np.testing.assert_array_equal(raw, d.face)
        d.refresh()
        self.assertEqual(stats, d.clipboard_text)

    def test_analysis_pages_keep_one_window_without_floating_controls(self):
        class WindowEvents(QtCore.QObject):
            def __init__(self):
                super().__init__()
                self.extra = []
                self.resizes = []

            def eventFilter(self, obj, event):
                if event.type() == QtCore.QEvent.Show and isinstance(obj, QtWidgets.QWidget):
                    if obj.isWindow() and obj is not d and obj.windowType() != QtCore.Qt.ToolTip:
                        self.extra.append((type(obj).__name__, obj.objectName()))
                if obj is d and event.type() == QtCore.QEvent.Resize and d.isVisible():
                    self.resizes.append(event.size())
                return False

        w = self.w
        for i in range(4):
            v = synthetic_volume((3, 30, 200), name=f"v{i}", with_bad=False)
            if i == 0:
                w.dataset_service.install_primary(v, "", "A", show_3d=False)
                continue
            w._append_dataset(v, "", str(i))
            w._warm_analysis()
            d = w._analysis
            events = WindowEvents()
            self.app.installEventFilter(events)
            try:
                w.open_analysis()
                QtTest.QTest.qWait(100)
                for manual in (False, True):
                    if manual:
                        d.resize(1000, 610)
                    before = d.geometry()
                    events.resizes.clear()
                    for page in (2, 1, 0, 2):
                        d.pages.button(page).click()
                        if page == 0:
                            for kind in (TIME_FREQ, FK, 0):
                                d.kinds.button(kind).click()
                                d.refresh()
                                self.app.processEvents()
                        self.app.processEvents()
                        self.assertEqual(d.geometry(), before)
                    self.assertEqual(events.resizes, [])
                    d.close()
                    w.open_analysis()
                    self.app.processEvents()
                    self.assertEqual(d.size(), before.size())
                self.assertEqual(events.extra, [])
            finally:
                self.app.removeEventFilter(events)
                w._drop_analysis()
                w._analysis_preferences = QtCore.QSize(), 45

    def test_minimized_analysis_defers_display_and_resumes_once(self):
        from unittest.mock import patch
        w = self.w
        w.btn_compare_sample.click()
        w.open_analysis()
        d = w._analysis
        d.diff_tab.click()
        QtTest.QTest.qWait(150)
        diff = d.difference
        diff.views[0].scaleBy((.7, .7))
        zoom = diff.views[0].viewRange()
        d.showMinimized()
        QtTest.QTest.qWait(40)
        self.assertTrue(d.parked and d.isHidden())
        self.assertTrue(w.btn_analysis.property("parked"))
        with patch.object(diff, "_sync_colors", wraps=diff._sync_colors) as colors:
            w.cmap_combo.set_cmap("gray")
            w._on_contrast(150)
            w._flush_contrast()
            colors.assert_not_called()
            d.showNormal()
            QtTest.QTest.qWait(120)
            colors.assert_called_once()
        self.assertEqual(diff.cmap, "gray")
        self.assertEqual(diff.bar.levels, w._clim)
        np.testing.assert_allclose(zoom, diff.views[0].viewRange())
        np.testing.assert_array_equal(diff.images[0].image, w.panels[diff.indices[0]].view._img.image)

    def test_park_keeps_measurements_and_local_slice_until_close(self):
        w = self.w
        w.btn_compare_sample.click()
        w.open_analysis()
        d = w._analysis
        d.pages.button(1).click()
        d.index.stepBy(1)
        d.pick((30, 57))
        d.pick((3, 15))
        d.section.vb.scaleBy((.5, .5))
        QtTest.QTest.qWait(150)
        zoom, pos = d.section.vb.viewRange(), d.index.value()
        d.park()
        self.assertTrue(d.isHidden() and not d.timer.isActive())
        self.assertIn("两点测量", w.btn_analysis.toolTip())
        w.btn_analysis.click()
        self.assertFalse(d.parked or w.btn_analysis.property("parked"))
        self.assertTrue(d.isVisible())
        self.assertEqual(d.index.value(), pos)
        self.assertEqual(d.points, [(30, 57), (3, 15)])
        np.testing.assert_allclose(zoom, d.section.vb.viewRange())
        d.close()
        w.open_analysis()
        self.assertEqual(d.points, [])
        d.park()
        w.clear_data()
        self.assertIsNone(w._analysis)
        self.assertFalse(w.btn_analysis.property("parked"))

    def test_live_difference_limits_preserve_raw_delta(self):
        w = self.w
        w.btn_compare_sample.click()
        w.open_analysis()
        d = w._analysis
        d.diff_tab.click()
        QtTest.QTest.qWait(160)
        p = d.difference
        raw, stats = p.delta.copy(), p.summary.text()
        self.assertEqual(p.bar.levels, w._clim)
        for slot, image in zip(p.indices, p.images[:2]):
            np.testing.assert_array_equal(image.image, w.panels[slot].view._img.image)
        w.chk_agc.click()
        self.assertIn("未用 AGC", p.scale.text())
        self.assertNotEqual(p.bar.levels, w._clim)
        w.chk_agc.click()
        w.clim_combo.setCurrentIndex(w.clim_combo.findData("manual"))
        w.spin_manual.setValue(.4)
        self.assertEqual(p.bar.levels, (-.4, .4))
        w._on_contrast(200)
        w._flush_contrast()
        self.assertEqual(p.bar.levels, (-.2, .2))
        p.limit.setText("0.15")
        p.limit.editingFinished.emit()
        w.cmap_combo.set_cmap("gray")
        self.assertEqual(p.bar.levels, (-.15, .15))
        self.assertEqual(p.original_levels, w._clim)
        np.testing.assert_array_equal(raw, p.delta)
        self.assertEqual(stats, p.summary.text())

    def test_f6_opens_and_f8_still_restores(self):
        w = self.w
        w.dataset_service.install_primary(synthetic_volume(), "", "A", show_3d=False)
        self.assertTrue(w.btn_analysis.isVisible())
        self.assertFalse(any("专注" in b.text() for b in w.findChildren(QtWidgets.QPushButton)))
        w.activateWindow()
        QtTest.QTest.qWait(100)
        QtTest.QTest.keyClick(w, QtCore.Qt.Key_F6)
        d = w._analysis
        self.assertTrue(d.isVisible() and not d.isModal())
        self.assertTrue(d.windowFlags() & QtCore.Qt.WindowMinimizeButtonHint)
        d.showMinimized()
        w.open_analysis()
        self.assertIs(w._analysis, d)
        self.assertFalse(d.isMinimized())
        d.close()
        w.activateWindow()
        QtTest.QTest.qWait(60)
        QtTest.QTest.keyClick(w, QtCore.Qt.Key_F8)
        self.assertTrue(w.focus_action.isChecked())
        QtTest.QTest.keyClick(w, QtCore.Qt.Key_Escape)
        self.assertFalse(w.focus_action.isChecked())

    def test_drag_selection_and_synchronized_statistics(self):
        d = self.dialog(second=True)
        initial = dict(self.w.pos)
        self.assertEqual(len(d.spectrum.sample_data[0]), 2)
        sec = d.section
        def pt(x, y):
            return sec.mapFromScene(sec.vb.mapViewToScene(QtCore.QPointF(x, y)))
        d.select.click()
        QtTest.QTest.mousePress(sec.viewport(), QtCore.Qt.LeftButton, pos=pt(3, 20))
        QtTest.QTest.mouseMove(sec.viewport(), pt(21, 150))
        QtTest.QTest.mouseRelease(sec.viewport(), QtCore.Qt.LeftButton, pos=pt(21, 150))
        d.refresh()
        self.assertFalse(d.select.isChecked())
        self.assertEqual(d.scope.currentIndex(), 1)
        self.assertEqual(d.selection, (3, 21, 20, 150))
        d.pages.button(1).click()
        d.methods.button(REGION).click()
        self.assertEqual(d.selection, (0, 29, 0, 199))
        d.select_region((3, 21, 20, 150))
        d.refresh()
        self.assertIn("基准 · 数据 2", d.clipboard_text)
        self.assertIn("50.000%", d.clipboard_text)
        self.assertEqual(d.regions[0].shape, (131, 19))
        self.w.datasets[0].vol.dx = 6
        d.refresh()
        self.assertNotIn("相关系数", d.clipboard_text)
        self.assertIn("跳过", d.info.text())
        d.pages.button(1).click()
        d.methods.button(MEASURE).click()
        QtTest.QTest.qWait(60)
        for point in (pt(4, 45), pt(15, 125)):
            QtTest.QTest.mouseClick(sec.viewport(), QtCore.Qt.LeftButton, pos=point)
        d.refresh()
        self.assertIn("视速度", d.clipboard_text)
        self.assertEqual(initial, self.w.pos)

    def test_full_resolution_spectra_while_drawing_moving_and_resizing(self):
        d = self.dialog((2, 680, 760))
        sec = d.section

        def pt(x, y):
            return sec.mapFromScene(sec.vb.mapViewToScene(QtCore.QPointF(x, y)))

        def drag(start, end):
            old = d._spectra
            QtTest.QTest.mousePress(sec.viewport(), QtCore.Qt.LeftButton, pos=start)
            QtTest.QTest.mouseMove(sec.viewport(), end)
            wait_until(lambda: d._spectra is not old and d._spectra[0][3] == d.selection,
                       message="Preview did not reach the current gate")
            self.assertIsNot(d._spectra, old)
            self.assertIsNotNone(sec.drag)
            self.assertFalse(d.ensure_result())
            a, b, c, e = d.selection
            raw = d.face[c:e+1, a:b+1]
            self.assertGreater(raw.size, 300000)
            if d.kind == FK:
                pitch = calc.spacing(d.vol, d.mode)
                expected = calc.fk(raw, d.dt, pitch[0] if pitch else 1.)
                np.testing.assert_allclose(d.spectrum.samples[0].db, expected.db)
            else:
                np.testing.assert_allclose(d.spectrum.sample_data[0][0][2], calc.amplitude(raw, d.dt)[1])
            # A tick-label width change during the drag must not shift the
            # selection by one trace when releasing over the same pixel.
            with patch.object(sec, "cell", return_value=(a, c)):
                QtTest.QTest.mouseRelease(sec.viewport(), QtCore.Qt.LeftButton, pos=end)
            self.assertEqual(d.selection, (a, b, c, e))
            self.assertTrue(d.action.isEnabled())

        for kind in (0, FK):
            d.kinds.button(kind).click()
            d.refresh()
            d.select.click()
            drag(pt(8, 12), pt(595, 630))
            drag(pt(200, 220), pt(235, 260))
            a, b, c, e = d.selection
            drag(pt(b+.5, e+.5), pt(645, 695))

    def test_auto_correlation_trace_window_lags_and_exports(self):
        from seisview.analysis_export import write
        import csv
        d = self.dialog(second=True)
        d.kinds.button(AUTO_CORR).click()
        d.select_region((4, 12, 10, 150))
        d.refresh()
        p = d.autocorr
        self.assertTrue(p.isVisible() and d.single)
        self.assertEqual(len(d.regions), 1)
        self.assertEqual(d.trace, 8)
        sec = d.section
        pos = sec.mapFromScene(sec.vb.mapViewToScene(QtCore.QPointF(8, 51)))
        self.app.sendEvent(sec.viewport(), QtGui.QMouseEvent(
            QtCore.QEvent.MouseMove, pos, sec.viewport().mapToGlobal(pos),
            QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
        self.assertEqual(sec.viewport().cursor().shape(), QtCore.Qt.SizeHorCursor)
        p.limit.setValue(19)
        np.testing.assert_array_equal(p.lags, np.arange(-19, 20))
        np.testing.assert_allclose(p.data, calc.autocorrelation(d.face[10:151, 8]))
        p.positive.click()
        d.pick((12, 50))
        d.refresh()
        p.select(3)
        self.assertIn("ms", p.reading.text())
        np.testing.assert_allclose(p.data, calc.autocorrelation(d.face[10:151, 12]))
        with tempfile.TemporaryDirectory() as dest:
            file = Path(dest)/"single.csv"
            write(d, file, "csv")
            with file.open(encoding="utf-8-sig") as stream:
                rows = list(csv.reader(stream))
            self.assertEqual(len(rows), 21)
            self.assertEqual(float(rows[1][2]), 1.)
            write(d, file.with_suffix(".png"), "png")
            self.assertFalse(QtGui.QImage(str(file.with_suffix(".png"))).isNull())

    def test_action_rings_follow_keyboard_not_mouse_or_parked_state(self):
        w = self.w
        self.dialog(second=True).close()
        w.activateWindow()
        QtTest.QTest.qWait(60)

        def ring(button):
            opt = QtWidgets.QStyleOptionButton()
            button.initStyleOption(opt)
            return bool(opt.state & QtWidgets.QStyle.State_HasFocus)

        QtTest.QTest.mouseClick(w.btn_analysis, QtCore.Qt.LeftButton)
        d = w._analysis
        self.addCleanup(d.close)
        d.compare_tab.click()
        d.diff_tab.click()
        d.activateWindow()
        QtTest.QTest.qWait(150)
        b = d.difference.swap
        order = d.difference.indices
        QtTest.QTest.mouseClick(b, QtCore.Qt.LeftButton)
        self.assertEqual(d.difference.indices, order[::-1])
        self.assertFalse(ring(b))
        d.diff_tab.setFocus()
        b.setFocus(QtCore.Qt.TabFocusReason)
        self.assertTrue(ring(b))
        QtTest.QTest.mouseClick(b, QtCore.Qt.LeftButton)
        self.assertFalse(ring(b))
        d.park()
        QtTest.QTest.qWait(50)
        self.assertTrue(w.btn_analysis.property("parked"))
        self.assertFalse(ring(w.btn_analysis))
        QtTest.QTest.mouseClick(w.btn_analysis, QtCore.Qt.LeftButton)
        d.close()
        QtTest.QTest.qWait(50)
        self.assertFalse(w.btn_analysis.property("parked") or ring(w.btn_analysis))

    def test_statistics_columns_stay_in_source_order_when_reference_moves(self):
        d = self.dialog(second=True)
        d.methods.button(REGION).click()
        for ref in (0, 1, 0):
            d.source.setCurrentIndex(ref)
            d.refresh()
            table = d.table
            for k in range(2):
                item = table.horizontalHeaderItem(k+1)
                self.assertEqual(item.text(), str(k+1) + ("  基准" if k == ref else ""))
                self.assertFalse(item.icon().isNull())
                self.assertIn(d.names[k], item.toolTip())
                self.assertEqual("基准" in item.data(QtCore.Qt.AccessibleTextRole), k == ref)
                self.assertEqual(table.item(0, k+1).background().style() != QtCore.Qt.NoBrush, k == ref)
            self.assertEqual(table.item(table.rowCount()-1, ref+1).text(), "—")
            self.assertEqual(table.item(table.rowCount()-1, 2-ref).text(), ("100.000%", "50.000%")[ref])
            self.assertIn(d.names[ref], table.item(table.rowCount()-1, 0).toolTip())
            self.assertEqual(d.clipboard_text.splitlines()[1].split("\t"), d.table_headers)
        d.methods.button(MEASURE).click()
        d.pick((1, 2))
        d.pick((9, 24))
        d.refresh()
        self.assertTrue(table.horizontalHeaderItem(1).icon().isNull())
        self.assertEqual(table.item(0, 1).background().style(), QtCore.Qt.NoBrush)

    def test_signal_gates_are_independent_and_trace_is_shared(self):
        d = self.dialog()
        d.kinds.button(TIME_FREQ).click()
        d.select_region((5, 15, 30, 125))
        d.kinds.button(AMPLITUDE).click()
        d.refresh()
        self.assertEqual(d.selection, (10, 10, 0, 199))
        self.assertFalse(d.section.box.isVisible())
        self.assertEqual(d.regions[0].shape, (200, 1))
        d.select_region((1, 15, 20, 120))
        d.scope.setCurrentIndex(0)
        self.assertEqual(d.selection, (8, 8, 0, 199))
        d.kinds.button(FK).click()
        self.assertEqual(d.selection, (0, 29, 0, 199))
        d.kinds.button(TIME_FREQ).click()
        self.assertEqual(d.selection, (8, 8, 30, 125))
        d.kinds.button(AMPLITUDE).click()
        d.scope.setCurrentIndex(1)
        self.assertEqual(d.selection, (1, 15, 20, 120))

    def test_autocorrelation_keeps_plot_geometry_and_manual_marker_separate(self):
        d = self.dialog()
        d.kinds.button(AUTO_CORR).click()
        d.refresh()
        QtTest.QTest.qWait(100)
        p = d.autocorr
        sizes = p.raw.size(), p.plot.size()
        self.assertIsNone(p.marker.getData()[0])
        p.select(1)
        self.assertEqual(len(p.marker.getData()[0]), 1)
        with patch.object(d.readout, "setVisible", wraps=d.readout.setVisible) as toggle:
            for k in range(4, 9):
                d.pick((k, 20))
                d.refresh()
                self.app.processEvents()
                self.assertEqual(sizes, (p.raw.size(), p.plot.size()))
                self.assertIsNone(p.marker.getData()[0])
            self.assertFalse(any(c.args[0] for c in toggle.call_args_list))

    def test_scrub_move_resize_and_measure_limits(self):
        d = self.dialog(second=True)
        sec = d.section

        def drag(x, y, u, v):
            def pt(a, b):
                return sec.mapFromScene(sec.vb.mapViewToScene(QtCore.QPointF(a, b)))
            QtTest.QTest.mousePress(sec.viewport(), QtCore.Qt.LeftButton, pos=pt(x, y))
            QtTest.QTest.mouseMove(sec.viewport(), pt(u, v))
            QtTest.QTest.mouseRelease(sec.viewport(), QtCore.Qt.LeftButton, pos=pt(u, v))
            d.refresh()

        drag(3, 24, 22, 105)
        self.assertEqual(d.trace, 22)
        np.testing.assert_allclose(sec.viewRange(), sec.full)
        d.select_region((4, 19, 20, 89))
        d.refresh()
        drag(10, 44, 14, 69)
        self.assertEqual(d.selection, (8, 23, 45, 114))
        d.pages.button(1).click()
        d.methods.button(REGION).click()
        d.select_region((8, 23, 45, 114))
        QtTest.QTest.qWait(150)
        drag(23.5, 114.5, 27, 139)
        self.assertEqual(d.selection, (8, 27, 45, 139))
        self.assertEqual(d.regions[0].shape, (95, 20))
        self.assertIn("两倍增益", d.clipboard_text)
        self.assertTrue(d.select.isVisible())
        d.select.click()
        drag(1, 15, 15, 120)
        self.assertEqual(d.selection, (1, 15, 15, 120))
        drag(9, 80, 11, 85)
        self.assertEqual(d.selection, (3, 17, 20, 125))
        d.pages.button(1).click()
        d.methods.button(MEASURE).click()
        sec.vb.scaleBy((.4, .4))
        sec.vb.translateBy(x=200, y=-500)
        for (lo, hi), (a, b) in zip(sec.viewRange(), sec.full):
            self.assertGreaterEqual(lo, a)
            self.assertLessEqual(hi, b)
            self.assertLess(hi-lo, b-a)
        sec.vb.scaleBy((8, 8))
        np.testing.assert_allclose(sec.viewRange(), sec.full)

    def test_partial_preparation_can_be_interrupted_by_open_or_clear(self):
        w = self.w
        w.btn_compare_sample.click()
        w._prepare_analysis_step()
        pending = w._pending_analysis
        self.assertIsNotNone(pending)
        self.assertIsNone(w._analysis)
        w.open_analysis()
        self.assertIs(w._analysis, pending)
        self.assertIsNone(w._pending_analysis)
        self.assertFalse(w._prepare_analysis.isActive())
        w.clear_data()
        w.btn_compare_sample.click()
        w._prepare_analysis_step()
        w.clear_data()
        self.assertIsNone(w._pending_analysis)
        self.assertIsNone(w._analysis)
        self.assertFalse(w._prepare_analysis.isActive())

    def test_measurement_region_round_trip_and_clear(self):
        w = self.w
        w.btn_compare_sample.click()
        # Deliberately use the amplified dataset as reference. The normalized
        # error must stay at 50% even after measuring and changing pages.
        w._on_active_changed(1)
        w._warm_analysis()
        d = w._analysis
        self.assertFalse(d.isVisible())
        w.open_analysis()
        self.assertIs(w._analysis, d)
        d.pages.button(1).click()
        d.pick((30, 57))
        d.pick((3, 15))
        d.section.vb.scaleBy((.5, .5))
        self.assertTrue(d.section.fit_button.isVisible())
        d.section.fit_button.click()
        self.assertEqual(d.points, [(30, 57), (3, 15)])
        self.assertTrue(d.section.fit_button.isHidden())
        self.assertEqual([b.text() for b in d.methods.buttons()],
                         ["瞬时属性", "两点测量", "区域统计", "零偏移距剖面"])
        self.assertFalse(any(b.text() in ("测量对角线", "用两点框选")
                             for b in d.findChildren(QtWidgets.QPushButton)))
        d.methods.button(REGION).click()
        d.select_region((10, 26, 20, 48))
        d.refresh()
        self.assertEqual(d.page, REGION)
        self.assertIn("基准 · 数据 2", d.clipboard_text)
        self.assertIn("50.000%", d.clipboard_text)
        self.assertFalse(d.readout.isVisible())
        d.methods.button(MEASURE).click()
        self.assertEqual(d.points, [(30, 57), (3, 15)])
        d.reset.click()
        self.assertEqual(d.points, [])
        d.pick((12, 75))
        d.methods.button(REGION).click()
        self.assertEqual(d.selection, (10, 26, 20, 48))
        d.reset.click()
        d.methods.button(MEASURE).click()
        self.assertEqual(d.points, [(12, 75)])
        w.clear_data()
        self.assertIsNone(w._analysis)
        w._fill_recent_menu()
        w.recent_menu.actions()[0].trigger()
        self.assertEqual(len(w.datasets), 2)
        np.testing.assert_array_equal(w.datasets[1].vol.data, 2*w.datasets[0].vol.data)

    def test_cycle_full_size_map_keeps_scale_selection_zoom_and_cursor(self):
        d = self.dialog(second=True)
        self.assertTrue(d.cycle.isVisible())
        d.index.setValue(2)
        d.select_region((4, 19, 10, 89))
        d.trace = 8
        for kind in (TIME_FREQ, FK):
            d.kinds.button(kind).click()
            d.refresh()
            QtTest.QTest.qWait(70)
            plot = d.spectrum
            self.assertEqual(len(plot.samples), 2)
            self.assertAlmostEqual(plot.samples[0].db.max(), -6.0206, places=4)
            self.assertEqual(plot.samples[1].db.max(), 0.)
            self.assertGreater(plot.vb.height(), plot.viewport().height() * .65)
            plot.vb.scaleBy((.5, .4))
            plot.vb.translateBy(x=.001)
            view = plot.vb.viewRange()
            selection = d.selection
            active = d.source.currentIndex()
            d.db.setCurrentIndex(1)
            with patch.object(calc, "common_reference", side_effect=AssertionError("unexpected FFT")):
                for i in (1-active, active):
                    d.cycle.click()
                    self.assertEqual(d.source.currentIndex(), i)
                    self.assertEqual(d.index.value(), 2)
                    self.assertEqual(d.trace, 8)
                    self.assertEqual(d.selection, selection)
                    np.testing.assert_array_equal(d.section.face, self.w.datasets[i].vol.slice_view("shot", 2))
                    self.assertIs(plot.sample_data[0], plot.samples[i])
                    np.testing.assert_array_equal(plot.image.image, plot.samples[i].db)
                    np.testing.assert_allclose(plot.vb.viewRange(), view)
                    np.testing.assert_allclose(plot.image.getLevels(), (-40, 0))
                    self.assertIn(f"数据 {i+1}", d.caption)
                    self.assertTrue(d.action.isEnabled())
            pt = plot.mapFromScene(plot.vb.sceneBoundingRect().center())
            self.app.sendEvent(plot.viewport(), QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove, pt, plot.viewport().mapToGlobal(pt),
                QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
            self.assertTrue(all(line.isVisible() for line in plot.cursors))
            self.assertEqual(len(plot.cursors), 2)
            self.assertTrue(d.readout.isVisible())
            self.assertIn("两倍增益", d.readout.fields[1][0].full_text())
            self.assertIn("Hz", d.readout.frequency.text())
            self.assertIn("时间" if kind == TIME_FREQ else "波数", d.readout.position.text())
            values = [field.text() for _, field in d.readout.fields[:2]]
            self.assertTrue(all("dB" in x for x in values))
            self.assertNotIn("两倍增益", QtWidgets.QToolTip.text())
            self.app.sendEvent(plot, QtCore.QEvent(QtCore.QEvent.Leave))
            self.assertFalse(any(line.isVisible() for line in plot.cursors))
            d.cycle.click()
            self.assertEqual(values, [field.text() for _, field in d.readout.fields[:2]])
            d.cycle.click()
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "comparison.png"
                plot.save_png(dest, d.caption)
                self.assertFalse(QtGui.QImage(str(dest)).isNull())
                self.assertFalse(any(line.isVisible() for line in plot.cursors))
            d.shared.click()
            d.refresh()
            self.assertEqual(len(plot.samples), 1)
            self.assertEqual(d.readout.fields[0][1].text(), "—")
            self.assertFalse(d.readout.fields[1][1].isVisible())
            self.assertEqual(plot.samples[0].db.max(), 0.)
            d.shared.click()
            d.refresh()

    def test_amplitude_readout_below_plot_is_stable_and_resets_for_new_trace(self):
        d = self.dialog(second=True)
        plot = d.spectrum
        before = plot.geometry()
        pt = plot.mapFromScene(plot.vb.sceneBoundingRect().center())
        with patch.object(QtWidgets.QToolTip, "showText") as popup:
            self.app.sendEvent(plot.viewport(), QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove, pt, plot.viewport().mapToGlobal(pt),
                QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
            popup.assert_not_called()
        self.app.processEvents()
        self.assertEqual(plot.geometry(), before)
        self.assertGreaterEqual(d.readout.y(), plot.height())
        self.assertEqual(d.readout.position.text(), "振幅")
        a, b = [float(v.text()) for _, v in d.readout.fields[:2]]
        self.assertAlmostEqual(b, 2*a, delta=abs(a)*.001)
        self.assertTrue(plot.cursors[0].isVisible())
        self.assertIn("2/2", d.cycle.text())
        d.cycle.click()
        self.assertIn("1/2", d.cycle.text())
        d.pick(((d.trace+1) % 30, 80))
        d.refresh()
        self.assertEqual(d.readout.fields[0][1].text(), "—")

    def test_spectrum_cycle_shortcut_and_independent_amplitude(self):
        d = self.dialog(second=True)
        d.activateWindow()
        QtTest.QTest.qWait(50)
        original = self.w.active
        d.pick((11, 80))
        d.refresh()
        QtTest.QTest.keyClick(d, QtCore.Qt.Key_Tab, QtCore.Qt.ControlModifier)
        QtTest.QTest.qWait(150)
        self.assertEqual(d.source.currentIndex(), 1-original)
        self.assertEqual(d.cycle.shortcut().toString(), "Ctrl+Tab")
        self.assertEqual(d.trace, 11)
        self.assertEqual(len(d.spectrum.sample_data[0]), 2)
        self.assertEqual(self.w.active, original)
        d.overlay.click()
        d.cycle.click()
        self.assertEqual([i for i, _, _ in d.spectrum.sample_data[0]], [original])
        d.kinds.button(FK).click()
        d.refresh()
        self.assertEqual(len(d.spectrum.samples), 2)
        d.pages.button(1).click()
        self.assertFalse(d.cycle.isVisible())

    def test_switch_keeps_analysis_mode_and_invalidates_on_new_window(self):
        d = self.dialog(second=True)
        self.w.datasets[0].mode = "recv"
        d.kinds.button(TIME_FREQ).click()
        d.select_region((7, 17, 30, 160))
        d.refresh()
        d.source.setCurrentIndex(0)
        self.assertEqual(d.mode, "shot")
        self.assertEqual(d.selection, (12, 12, 30, 160))
        before = d.spectrum.samples
        d.length.setCurrentIndex(1)
        d.cycle.click()
        self.assertIsNot(before, d.spectrum.samples)
        self.assertEqual(d.spectrum.samples[0].db.shape[0], 5)
        self.w.datasets[0].vol.dx *= 2
        d.cycle.click()
        self.assertEqual(d.mode, "recv")
        self.assertEqual(d.box, (0, 2, 0, 199))
        self.assertEqual(len(d.spectrum.samples), 1)
        self.assertIn("跳过", d.info.text())

    def test_three_heatmaps_skip_mismatched_grid(self):
        w = self.w
        for i in range(3):
            v = synthetic_volume((3, 30, 200), scale=i+1, with_bad=False)
            if not i:
                w.dataset_service.install_primary(v, "", "A", show_3d=False)
            else:
                w._append_dataset(v, "", str(i))
        d = AnalysisDialog(w)
        self.addCleanup(d.close)
        d.show()
        d.kinds.button(FK).click()
        d.refresh()
        self.assertEqual(len(d.spectrum.samples), 3)
        for i in (0, 1, 2):
            d.cycle.click()
            self.assertEqual(d.source.currentIndex(), i)
            self.assertIs(d.spectrum.sample_data[0], d.spectrum.samples[i])
        w.datasets[0].vol.dx *= 2
        d.refresh()
        self.assertEqual(len(d.spectrum.samples), 2)
        self.assertIs(d.spectrum.sample_data[0], d.spectrum.samples[1])
        self.assertIn("跳过数据 1", d.info.text())
        w.datasets[1].vol.meta["time_known"] = False
        d.refresh()
        self.assertEqual(len(d.spectrum.samples), 1)

    def test_export_tracks_active_map_after_switch(self):
        from seisview.analysis_preview import PngPreview

        def confirm(preview):
            preview.show()
            wait_until(preview.save.isEnabled)
            preview.save.click()
            self.assertEqual(preview.result(), QtWidgets.QDialog.Accepted)

        d = self.dialog(second=True)
        d.kinds.button(FK).click()
        d.refresh()
        d.spectrum.vb.scaleBy((.8, .7))
        with tempfile.TemporaryDirectory() as tmp:
            images = []
            for n in (1, 2):
                d.cycle.click()
                self.app.processEvents()
                dest = Path(tmp)/f"fk-{n}.png"
                with patch.object(PngPreview, "exec", confirm), patch.object(
                        QtWidgets.QFileDialog, "getSaveFileName", return_value=(str(dest), "")) as dialog:
                    d.export()
                self.assertIn(f"数据{n}.png", dialog.call_args.args[2])
                image = QtGui.QImage(str(dest))
                self.assertFalse(image.isNull())
                images.append(image.copy(image.width()//4, image.height()//4, image.width()//2, image.height()//2))
            self.assertNotEqual(images[0], images[1])

    def test_range_and_png(self):
        d = self.dialog()
        self.assertFalse(d.cycle.isVisible())
        d.kinds.button(FK).click()
        d.select_region((4, 19, 10, 89))
        d.refresh()
        QtTest.QTest.qWait(30)
        self.assertEqual(d.spectrum.sample_data[0].db.shape, (41, 16))
        d.db.setCurrentIndex(1)
        self.assertEqual(tuple(d.spectrum.bar.levels()), (-40, 0))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"频谱.png"
            d.spectrum.save_png(p, "f-k")
            self.assertFalse(QtGui.QImage(str(p)).isNull())
        d.select_region((4, 4, 10, 89))
        d.refresh()
        self.assertFalse(d.action.isEnabled())
        self.assertIn("至少两道", d.message.text())

    def test_trace_only(self):
        d = self.dialog((1, 1, 300))
        self.assertFalse(d.kinds.button(FK).isEnabled())
        self.assertTrue(d.kinds.button(FK).isHidden())
        self.assertTrue(d.diff_tab.isHidden())
        d.kinds.button(TIME_FREQ).click()
        d.refresh()
        self.assertIs(d.output.currentWidget(), d.spectrum)
        d.pages.button(1).click()
        d.methods.button(MEASURE).click()
        d.pick((0, 22))
        d.pick((0, 50))
        d.refresh()
        self.assertIn("28 ms", d.clipboard_text)
        self.assertNotIn("视速度", d.clipboard_text)
