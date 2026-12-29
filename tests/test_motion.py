"""Motion must never change data, delay a selection or trap subsequent input."""
import unittest
from unittest.mock import patch

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from PySide6 import QtCore
from seisview import style
from seisview.motion import Reveal
from seisview.workspace import GridPreview


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = w = make_window()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        motion = patch.object(style, "reduce_motion", False)
        motion.start()
        self.addCleanup(motion.stop)
        w._view3d_failed = True
        w._size_mode = "fixed"
        w.resize(1250, 780)

    def load(self, count=1):
        w = self.w
        w.dataset_service.install_primary(synthetic_volume(with_bad=False), "", "A", show_3d=False)
        for i in range(1, count):
            w._append_dataset(synthetic_volume(seed=i, with_bad=False), "", str(i))
        self.app.processEvents()

    def preview(self):
        return next(p for p in self.w.work_host.findChildren(GridPreview) if p.isVisible())

    def test_welcome_is_painted_and_released_on_clear(self):
        w = self.w
        self.load()
        layer = w.body_split._reveal
        self.assertTrue(layer.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))
        image = layer.frame.toImage()
        self.assertNotEqual(image.pixel(0, 0), 0)
        self.assertTrue(any(image.pixel(x, y) != image.pixel(0, 0)
                            for y in range(0, image.height(), 5) for x in range(0, image.width(), 5)))
        self.assertEqual(w.body_split.count(), 2)
        w.clear_data()
        self.assertIsNone(w.body_split._reveal)
        self.assertTrue(w.slice_empty.isVisible())

    def test_early_grid_reversal_does_not_idle_or_overlap(self):
        self.load(4)
        w = self.w
        for _ in range(2):
            btn = w.capsule.grid_btn
            btn.click()
            anim = w._layout_anim
            anim.setCurrentTime(anim.duration()//4)
            tiles, trace = self.preview().positions()
            btn.click()
            preview, back = self.preview(), w._layout_anim
            self.assertLess(back.duration(), style.MOTION["grid"])
            self.assertEqual(preview.origins, tiles)
            self.assertEqual(preview.old_trace, trace)
            for i in range(1, 10):
                back.setCurrentTime(back.duration()*i//10)
                moved, _ = preview.positions()
                self.assertNotEqual(moved, tiles)
                self.assertFalse(any(a.intersects(b) for j, a in enumerate(moved) for b in moved[j+1:]))
            back.setCurrentTime(back.duration())
            self.assertTrue(w.work_host.layout().isEnabled())
            btn.click()
            w._layout_anim.setCurrentTime(w._layout_anim.duration())

    def test_seek_and_play_immediately_release_the_frozen_frame(self):
        self.load(4)
        w = self.w
        for action in (lambda: w.tools.seek(1), w._toggle_play):
            w.capsule.grid_btn.click()
            self.assertTrue(self.preview().isVisible())
            action()
            self.assertTrue(w.work_host.layout().isEnabled())
            self.assertFalse(w._window_anim_running())
            self.assertIsNone(w.work_host._preview)
            w.tools.flush_seek()
        w._stop()

    def test_trace_reversal_and_reduced_motion(self):
        self.load(2)
        w = self.w
        w._toggle_content("trace")
        w._layout_anim.setCurrentTime(style.MOTION["slow"]//3)
        old = self.preview().positions()[1]
        w._toggle_content("trace")
        self.assertEqual(self.preview().old_trace, old)
        self.assertLess(w._layout_anim.duration(), style.MOTION["slow"])
        w._layout_anim.setCurrentTime(w._layout_anim.duration())
        self.assertTrue(w.trace_holder.isVisible())
        with patch.object(style, "reduce_motion", True):
            w._toggle_content("trace")
            self.assertFalse(w._window_anim_running())
            self.assertTrue(w.work_host.layout().isEnabled())
            w.open_analysis()
            d = w._analysis
            d.kinds.button(1).click()
            self.assertFalse(d.findChildren(Reveal))
            self.assertEqual(d.timer.remainingTime(), 0)

    def test_warm_tools_do_not_calculate_or_replace_the_active_section(self):
        self.load(2)
        w = self.w
        w.open_analysis()
        d = w._analysis
        d.refresh()
        data = d.face
        for _ in range(3):
            d._prepare_panel()
        self.assertIsNotNone(d.difference)
        self.assertIsNone(d.difference.delta)
        self.assertFalse(d.difference.controls.isVisible())
        self.assertIs(d.output.currentWidget(), d.spectrum)
        self.assertIsNone(d.wavefield.result)
        d.kinds.button(1).click()
        right = d.splitter.widget(1)
        self.assertIs(right._reveal.parentWidget(), right)
        self.assertIs(d.face, data)
        self.assertEqual(d.timer.remainingTime(), 0)
        d.kinds.button(0).click()
        self.assertEqual(sum(p.isVisible() for p in d.findChildren(Reveal)), 1)
        d.compare_tab.click()
        self.assertIsNotNone(d.difference.delta)
        self.assertIsNone(right._reveal)
        self.assertTrue(d.body._reveal.isVisible())
        d.close()
        self.assertIsNone(d.body._reveal)

    def test_cold_open_waits_for_numerics_without_blocking(self):
        self.load()
        w = self.w
        w.prepare_numerics()
        w.open_analysis()
        self.assertTrue(w._open_when_ready)
        wait_until(lambda: w._analysis is not None and w._analysis.isVisible())
        self.assertFalse(w._open_when_ready)

    def test_toolbar_hover_changes_direction_without_moving(self):
        w = self.w
        b = w.welcome_settings
        geo = b.geometry()
        b._roll(True)
        b._hover.setCurrentTime(style.MOTION["fast"]//2)
        value = b._hover.currentValue()
        b._roll(False)
        self.assertEqual(b._hover.currentValue(), value)
        self.assertFalse(b.grab().isNull())
        self.assertEqual(b.geometry(), geo)
        b.hide()
        self.assertEqual(b._hover.state(), QtCore.QAbstractAnimation.Stopped)
