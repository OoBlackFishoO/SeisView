"""End-to-end frequency tools, selection coordinates and reversible masks."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from PySide6 import QtCore, QtTest, QtGui
from seisview import analysis, analysis_export, analysis_png, frequency
from seisview.analysis_dialog import AMPLITUDE, BANDS, FK, FX, TIME_FREQ
from seisview.trace_cursor import TraceCursor


class FrequencyTests(unittest.TestCase):
    def test_viewport_events_during_cursor_teardown(self):
        # PySide can re-wrap the QObject while its viewport is being destroyed,
        # with no instance attributes left on the Python event filter.
        cursor = TraceCursor.__new__(TraceCursor)
        QtCore.QObject.__init__(cursor)
        for kind in (QtCore.QEvent.ChildRemoved, QtCore.QEvent.Hide, QtCore.QEvent.Leave,
                     QtCore.QEvent.MouseMove, QtCore.QEvent.Destroy):
            self.assertFalse(cursor.eventFilter(None, QtCore.QEvent(kind)))

    def test_fx_against_single_trace_with_silent_channel(self):
        t = np.arange(256)
        q = np.cos(2*np.pi*t/16)
        data = np.column_stack([q, q*2, q*0])
        image = frequency.fx(data, .001, 13)
        np.testing.assert_array_equal(image.x, [13,14,15])
        self.assertAlmostEqual(image.freq[image.db[:, 0].argmax()], 62.5)
        self.assertAlmostEqual(image.peak, analysis.amplitude(data[:, 1:2], .001)[1].max())
        np.testing.assert_allclose(image.db.max(axis=0), [-6.0206, 0, -120], atol=.0001)
        norm = frequency.fx(data, .001, per_trace=True)
        np.testing.assert_allclose(norm.db.max(axis=0), [0,0,-120], atol=.0001)

    def test_frequency_bands_restore_original_and_separate_tones(self):
        t = np.arange(1025)[:, None]
        raw = np.cos(2*np.pi*t*np.array([8, 32, 96])/1024) + .125
        low, mid, high = frequency.split(raw, 1/1024, (16, 48))
        np.testing.assert_allclose(low+mid+high, raw, atol=1.e-6)
        for i, part in enumerate((low, mid, high)):
            self.assertEqual(i, part.std(axis=0).argmax())
            self.assertGreater(part.std(axis=0)[i], .65)
        tr = frequency.transform(raw)
        np.testing.assert_allclose(tr.band(0, 512, 1/1024), raw, atol=1.e-6)
        self.assertEqual(tr.band(16, 48, 1/1024).std(axis=0).argmax(), 1)
        for edges in [(30,30),(0,16),(-2,30),(25,550)]:
            with self.assertRaises(ValueError):
                frequency.split(raw, .001, edges)

    def test_signed_plane_waves_and_physical_units(self):
        t, x = np.ogrid[:512, :112]
        a = np.cos(2*np.pi*(t/16 - x/8))
        b = np.cos(2*np.pi*(t/8 + x/8))
        mixed = a + b
        tr = frequency.transform(mixed, True)
        core = np.s_[40:-40, 16:-16]
        for limits, target in (((0., np.inf), a), ((-np.inf, 0.), b), ((1.25, 3.), a)):
            values = tr.fan(*limits)
            self.assertLess(np.std((values-target)[core]), .04)
        self.assertEqual(frequency.slopes(50., .025, .002, 10.), (2.5, 2000.))
        self.assertEqual(frequency.slopes(.1, -.25, None, None), (-2.5, None))
        self.assertEqual(frequency.slopes(50., 0., .002, 10.), (0., None))
        self.assertEqual(frequency.slopes(0., 0., .002, 10.), (None, None))
        for bad in (mixed[:, :1], mixed[:3], np.full((32, 4), np.nan)):
            with self.assertRaises(ValueError):
                frequency.transform(bad)


def xy(plot, x, y):
    return plot.mapFromScene(plot.vb.mapViewToScene(QtCore.QPointF(x,y)))


def drag(plot, start, end):
    target = plot.viewport()
    QtTest.QTest.mousePress(target, QtCore.Qt.LeftButton, pos=xy(plot, *start))
    QtTest.QTest.mouseMove(target, xy(plot, *end), 12)
    QtTest.QTest.mouseRelease(target, QtCore.Qt.LeftButton, pos=xy(plot, *end))


class FrequencyDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        w = make_window()
        w._view3d_failed = True
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        self.v = synthetic_volume((9,24,160), seed=1, with_bad=False, name="input")
        w._install_primary(self.v, "", "input")
        w._on_mode("shot")
        w.open_analysis()
        self.d = w._analysis
        wait_until(self.d.result_current)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def mode(self, kind):
        d = self.d
        d.kinds.button(kind).click()
        wait_until(d.result_current, message=lambda: (d.feedback.text(), d.message.text()))
        self.assertEqual(d.kind, kind)
        return d

    def matrix(self, kind="npy"):
        path = self.folder / "a.npy"
        analysis_export.write(self.d, path, kind)
        return np.load(path), json.loads(path.with_suffix(".json").read_text("utf8"))

    def png(self, kind):
        path = self.folder / "test.png"
        analysis_export.write(self.d, path, kind)
        self.assertGreater(QtGui.QImageReader(str(path)).size().width(), 2000)

    def test_fx_bidirectional_crop_and_export(self):
        d = self.mode(FX)
        d.select_region((2, 18, 12, 136))
        wait_until(d.result_current)
        QtTest.QTest.mouseClick(d.section.viewport(), QtCore.Qt.LeftButton, pos=xy(d.section, 7, 40))
        wait_until(lambda: d.trace == 7)
        self.assertEqual(d.links.link.value(), 7)
        QtTest.QTest.mouseClick(d.spectrum.viewport(), QtCore.Qt.LeftButton, pos=xy(d.spectrum, 14, 100))
        wait_until(lambda: d.trace == 14)
        drag(d.spectrum, (14,100), (4, 110))
        self.assertEqual(d.trace, 4)
        d.per_trace.click()
        wait_until(d.result_current)
        values, meta = self.matrix()
        self.assertEqual(meta["kind"], "fx")
        self.assertEqual(meta["x"], list(range(2,19)))
        self.assertTrue(meta["per_trace"])
        self.assertNotIn("hop_samples", meta)
        self.assertEqual(values.shape, (63,17))
        np.testing.assert_allclose(values.max(axis=0), 0., atol=1e-4)
        sheet, _ = analysis_png.snapshot(d, "marked")
        self.assertEqual(len(sheet.panels), 2)
        self.assertTrue(all(p.strokes for p in sheet.panels))
        self.png("marked")

    def test_band_guides_stay_linked_when_dragged_in_any_zoomed_plot(self):
        d = self.mode(BANDS)
        grid = d.band_grid
        grid.plots[0].setRange(xRange=(3, 18), yRange=(40, 115), padding=0)
        grid._set_trace(8)
        for plot, dest in zip(grid.plots, (13, 6, 15, 9)):
            view = plot.viewport()
            pos = xy(plot, d.trace, 75)
            event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, QtCore.QPointF(pos),
                                      QtCore.QPointF(view.mapToGlobal(pos)), QtCore.Qt.NoButton,
                                      QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
            self.app.sendEvent(view, event)
            self.assertEqual(view.cursor().shape(), QtCore.Qt.SizeHorCursor)
            self.assertFalse(plot.trace_cursor.tag.isHidden())
            before = plot.viewRange()
            drag(plot, (d.trace, 75), (dest, 65))
            self.assertEqual(d.trace, dest)
            self.assertEqual([guide.value() for guide in grid.guides], [dest]*4)
            np.testing.assert_allclose(plot.viewRange(), before)
        d.select.click()
        self.assertTrue(all(p.trace_cursor.tag.isHidden() for p in grid.plots))

    def test_bands_drag_zoom_crop_playback_and_export(self):
        d = self.mode(BANDS)
        grid = d.band_grid
        plot = grid.plots[1]
        d.select.click()
        drag(plot, (4, 23), (18, 125))
        wait_until(lambda: not d.select.isChecked() and d.result_current())
        a,b,c,e = d.selection
        self.assertEqual((a,b), (4,18))
        self.assertGreater(c, 0)
        grid.low.setValue(18.)
        grid.high.setValue(54.)
        wait_until(d.result_current)
        self.assertEqual(d.memory.data["bands/hz"], [18.,54.])
        plot.setRange(xRange=(7,13), yRange=(50,90), padding=0)
        for other in grid.plots:
            np.testing.assert_allclose(other.viewRange(), plot.viewRange())
        d.index.setValue(2)
        wait_until(lambda: d.result_current() and d._drawn == 2)
        values, meta = self.matrix()
        self.assertEqual(meta["band_edges"], [18.,54.])
        self.assertEqual(meta["selection_xy_inclusive"], [a,b,c,e])
        self.assertEqual(values.shape, (3,e-c+1,15))
        np.testing.assert_allclose(values.sum(axis=0), d.face[c:e+1, a:b+1], atol=1e-6)
        self.png("png")
        d.reset.click()
        wait_until(d.result_current)
        self.assertEqual(d.selection, (0,23,0,159))

    def test_fk_pick_fan_complement_and_hold(self):
        d = self.mode(FK)
        link = d.links
        raw = d.face.copy()
        QtTest.QTest.mouseClick(d.spectrum.viewport(), QtCore.Qt.LeftButton,
                                pos=xy(d.spectrum, .02, 100.))
        wait_until(lambda: link.pinned is not None)
        self.assertTrue(link.guide.isVisible())
        sheet, _ = analysis_png.snapshot(d, "marked")
        self.assertTrue(all(p.strokes for p in sheet.panels))
        link.direction.setCurrentIndex(1)
        wait_until(lambda: link.component is not None)
        self.assertIsNone(link.pinned)
        self.assertTrue(link.preview.isVisible())
        QtTest.QTest.mousePress(link.original, QtCore.Qt.LeftButton)
        self.assertFalse(link.preview.isVisible())
        QtTest.QTest.mouseRelease(link.original, QtCore.Qt.LeftButton)
        self.assertTrue(link.preview.isVisible())
        kept, meta = self.matrix("component_npy")
        self.assertEqual(meta["slopes_samples_per_trace"], [0.,None])
        link.operation.setCurrentIndex(1)
        wait_until(lambda: link.component is not None)
        np.testing.assert_allclose(kept+link.component, raw, atol=1.e-6)
        link.direction.setCurrentIndex(3)
        drag(d.spectrum, (-.01, 120.), (.015, 200.))
        wait_until(lambda: link.component is not None)
        self.assertTrue(link.fan[0] < 0 < link.fan[1])
        self.png("component")
        link.clear.click()
        self.assertIsNone(link.component)
        self.assertFalse(link.preview.isVisible())
        np.testing.assert_array_equal(d.face, raw)

    def test_amplitude_preview_new_range_and_cleanup(self):
        d = self.mode(AMPLITUDE)
        link = d.links
        link.band.click()
        wait_until(lambda: link.component is not None)
        drag(d.spectrum, (85., .05), (156., .05))
        wait_until(lambda: link.component is not None)
        self.assertAlmostEqual(link.limits[0], 85., delta=2.)
        values, meta = self.matrix("component_npy")
        self.assertEqual(values.shape, (160,24))
        self.assertEqual(meta["kind"], "band_filter")
        self.assertEqual(d.memory.data["signal/band_hz"], list(link.limits))
        self.mode(TIME_FREQ)
        self.assertIsNone(link.component)
        self.assertFalse(link.preview.isVisible())
        self.mode(AMPLITUDE)
        link.band.click()
        wait_until(lambda: link.component is not None)
        self.assertAlmostEqual(link.limits[0], 85., delta=2.)
