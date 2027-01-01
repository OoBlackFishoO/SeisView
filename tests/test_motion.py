"""Motion must never change data, delay a selection or trap subsequent input."""
import unittest
from unittest.mock import patch

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from PySide6 import QtCore, QtTest, QtWidgets
from seisview import style
from seisview.analysis_navigation import SliceTrack
from seisview.motion import Reveal
from seisview.widgets import FoldCard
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

    def test_entry_reveals_live_data_without_superimposing_welcome_actions(self):
        w = self.w
        with patch.object(w.welcome_content, "grab", side_effect=AssertionError("stale welcome frame")):
            self.load()
        layer = w.body_split._reveal
        self.assertTrue(layer.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))
        self.assertTrue(w.panels[0].view.isVisible())
        self.assertFalse(w.welcome_content.isVisible())
        self.assertEqual(layer.geometry(), w.body_split.geometry())
        self.assertEqual(layer.color.name(), style.PANEL.lower())
        self.assertLess(layer.anim.startValue(), .65)
        layer.anim.setCurrentTime(layer.anim.duration()//2)
        self.assertTrue(0 < layer.anim.currentValue() < .2)
        self.assertEqual(w.body_split.count(), 2)
        w.clear_data()
        self.assertIsNone(w.body_split._reveal)
        self.assertTrue(w.slice_empty.isVisible())

    def test_example_pages_reverse_in_place_and_do_not_expose_background_actions(self):
        w = self.w
        deck = w.sample_pages
        motion = deck.motion
        w.sample_tabs.button(1).click()
        motion.setCurrentTime(motion.duration()//2)
        outgoing = deck.pages[0].geometry()
        self.assertGreater(outgoing.right(), 0)
        self.assertLess(outgoing.x(), 0)
        self.assertTrue(deck.pages[0].testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))
        self.assertEqual(w.btn_sample.focusPolicy(), QtCore.Qt.NoFocus)
        w.sample_tabs.button(0).click()
        self.assertEqual(deck.pages[0].geometry(), outgoing)
        self.assertEqual(motion.direction(), QtCore.QAbstractAnimation.Backward)
        wait_until(lambda: motion.state() == QtCore.QAbstractAnimation.Stopped)
        self.assertEqual(deck.pages[0].geometry(), deck.rect())
        self.assertTrue(w.btn_compare_sample.isVisible() and w.btn_delay_sample.isVisible())
        self.assertFalse(w.btn_migration_sample.isVisible())
        style.reduce_motion = True
        w.sample_tabs.button(1).click()
        self.assertEqual(motion.state(), QtCore.QAbstractAnimation.Stopped)
        self.assertEqual(deck.pages[1].geometry(), deck.rect())
        self.assertTrue(all(card.isVisible() for card in deck.groups[1]))
        self.assertFalse(any(card.isVisible() for card in deck.groups[0]))
        w.btn_migration_sample.click()
        d = w._migration_window
        self.addCleanup(d.close)
        wait_until(d.result_current)
        self.assertTrue(d.sample)
        self.assertFalse(w.datasets)

    def test_recent_shortcuts_only_show_whole_rows_when_vertical_space_is_limited(self):
        from seisview.session import Entry
        w = self.w
        w.resize(740, 480)
        shortcuts = w.recent_shortcuts
        shortcuts.refresh([Entry(f"D:/data/file{i}.npy", "array") for i in range(3)])
        self.app.processEvents()
        self.assertEqual(w.height(), 480)
        self.assertLess(sum(b.isVisible() for b in shortcuts.buttons), 3)
        self.assertTrue(w.btn_recent.isVisible())
        for b in shortcuts.buttons:
            if b.isVisible():
                self.assertTrue(shortcuts.rect().contains(b.geometry()))
        self.assertTrue(w.slice_empty.rect().contains(w.btn_sample.mapTo(w.slice_empty, w.btn_sample.rect().bottomLeft())))
        w.resize(1050, 730)
        self.app.processEvents()
        self.assertTrue(all(b.isVisible() for b in shortcuts.buttons))
        self.assertEqual(len(shortcuts.entries), 3)

    def test_welcome_centers_actions_and_resets_drop_feedback(self):
        w = self.w
        surface = w.slice_empty
        for width, height in ((1000, 720), (1081, 741), (732, 495)):
            w.resize(width, height)
            self.app.processEvents()
            tabs = w.sample_tabs.button(0).parentWidget()
            self.assertEqual(w.sample_tabs.button(0).width(), w.sample_tabs.button(1).width())
            for widget in (surface.heading, w.btn_start, tabs, w.sample_pages, w.btn_compare_sample):
                pos = widget.mapTo(surface, widget.rect().center())
                self.assertLessEqual(abs(pos.x()-surface.rect().center().x()), 1)
                self.assertTrue(surface.rect().contains(pos))
        surface.highlight_drop(False)
        self.assertEqual(surface._fade.state(), QtCore.QAbstractAnimation.Stopped)
        self.assertEqual(surface._drag, 0.)
        with patch.object(style, "reduce_motion", True):
            surface.highlight_drop(True)
            self.assertEqual(surface._drag, 1.)
            self.assertIn("松开", surface.heading.text())
            surface.highlight_drop(False)
            self.assertEqual(surface._drag, 0.)
            self.assertIn("拖入", surface.heading.text())
        self.load()
        self.assertFalse(surface.isVisible())

    def test_playhead_feedback_preserves_seek_target_and_reference(self):
        track = SliceTrack()
        self.addCleanup(track.deleteLater)
        self.addCleanup(track.close)
        track.resize(410, 26)
        track.set_range(2001, 200)
        track.set_reference(1000)
        track.show()
        seek, final, resume = [], [], []
        track.seek.connect(seek.append)
        track.seekFinished.connect(final.append)
        track.resumeRequested.connect(lambda: resume.append(True))
        move = QtTest.QTest.mouseMove
        at = lambda x: QtCore.QPoint(x, 13)
        with patch.object(style, "reduce_motion", True):
            move(track, at(208))
            self.assertEqual(track._hover, 1000)
            self.assertEqual(track._focus.state(), QtCore.QAbstractAnimation.Stopped)
            self.assertEqual(track._focus.currentValue(), 1.)
            self.assertEqual(track.position(), 200)
            self.assertFalse(seek)
            QtTest.QTest.mouseClick(track, QtCore.Qt.LeftButton, pos=at(208))
            self.assertEqual(resume, [True])
            move(track, at(404))
            self.assertEqual(track._hover, 1995)
            box = track._preview_box(45, 45, 205)
            self.assertLess(box.right(), 404)
            self.assertTrue(track.rect().contains(box))
            self.assertIsNone(track._preview_box(45, 370, 205))
            self.assertFalse(track.grab().isNull())
        QtTest.QTest.mousePress(track, QtCore.Qt.LeftButton, pos=at(85))
        track.leaveEvent(QtCore.QEvent(QtCore.QEvent.Leave))
        self.assertTrue(track._dragging)
        self.assertEqual(track._hover, 400)
        move(track, at(208))
        self.assertEqual(seek, [400, 1015])
        QtTest.QTest.mouseRelease(track, QtCore.Qt.LeftButton, pos=at(402))
        self.assertEqual(final, [1985])
        track.hide()
        self.assertEqual(track._hover, -1)
        self.assertFalse(track._dragging)
        self.assertEqual(track._focus.currentValue(), 0.)

    def test_indicator_on_late_attached_row_cannot_become_a_window(self):
        from seisview.analysis_dialog import segments
        container = QtWidgets.QWidget(self.w)
        row = QtWidgets.QHBoxLayout()
        group = segments(row, ("低通", "中尺度"))
        container.setLayout(row)
        container.show()
        self.app.processEvents()
        self.assertTrue(group.marker.isVisible())
        self.assertIs(group.marker.parentWidget(), container)
        self.assertIs(group.marker.window(), self.w)

    def test_analysis_indicator_can_reverse_and_respects_reduced_motion(self):
        self.load(2)
        w = self.w
        w.open_analysis()
        d = w._analysis
        self.app.processEvents()
        mark = d.kinds.marker
        original = mark.geometry()
        self.assertTrue(mark.isVisible())
        self.assertTrue(mark.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))
        d.kinds.button(1).click()
        self.assertEqual(mark.travel.state(), QtCore.QAbstractAnimation.Running)
        mark.travel.setCurrentTime(mark.travel.duration()//3)
        midway = mark.geometry()
        self.assertNotEqual(midway, original)
        d.kinds.button(0).click()
        self.assertEqual(mark.geometry(), midway)
        mark.travel.setCurrentTime(mark.travel.duration())
        self.assertEqual(mark.geometry(), original)
        with patch.object(style, "reduce_motion", True):
            d.kinds.button(1).click()
            self.assertEqual(mark.travel.state(), QtCore.QAbstractAnimation.Stopped)
            self.assertEqual(mark.geometry().center().x(), d.kinds.button(1).geometry().center().x())
        d.compare_tab.click()
        self.assertFalse(mark.isVisible())
        self.assertTrue(d.comparisons.marker.isVisible())

    def test_hidden_setup_yields_to_sidebar_transitions(self):
        w = self.w
        self.load(2)
        card = w.cards["data"]
        card.toggle()
        self.assertTrue(card.in_motion())
        self.assertTrue(w._workspace_busy())
        card._anim.setCurrentTime(card._anim.duration()//3)
        height = card.anim_height
        card.toggle()
        self.assertLessEqual(abs(card.anim_height-height), 1)
        card._anim.setCurrentTime(card._anim.duration())
        self.assertFalse(card.in_motion())

    def test_sidebar_reversal_recovers_the_last_pixel_at_minimum_width(self):
        self.load()
        w = self.w
        w._size_mode = "auto"
        width = w.MIN_SIZE[0] + 27
        w.resize(width, w.height())
        self.app.processEvents()
        original = w.geometry()
        left = w.left_wrap.width()
        for _ in range(3):
            w.btn_left_dock.click()
            fold = w.sidebar._left_anim
            self.assertIsNotNone(fold)
            fold.setCurrentTime(fold.duration() // 8)
            self.assertEqual(w.width(), width - 1)
            w.btn_left_dock.click()
            unfold = w.sidebar._left_anim or w._size_anims.get(id(w.body_split))
            if unfold is not None:
                unfold.setCurrentTime(unfold.duration())
            self.app.processEvents()
            self.assertEqual(w.geometry(), original)
            self.assertEqual(w.left_wrap.width(), left)
            self.assertFalse(w._left_animating)
            self.assertTrue(w._region_shown["left"])

    def test_sidebar_one_pixel_above_minimum_with_reduced_motion(self):
        self.load()
        w = self.w
        w._size_mode = "auto"
        w.resize(w.MIN_SIZE[0] + 1, w.height())
        self.app.processEvents()
        original = w.geometry()
        with patch.object(style, "reduce_motion", True):
            w.btn_left_dock.click()
            self.assertEqual(w.width(), w.MIN_SIZE[0])
            w.btn_left_dock.click()
            self.assertEqual(w.geometry(), original)

    def test_pending_sidebar_callbacks_die_with_the_window(self):
        closed = make_window()
        card = closed.cards["data"]
        card.toggle()
        # Enqueue both the animation anchor and the two-stage rail scroll.
        closed._schedule_scroll_to_card(card, 50)
        with patch("sys.excepthook") as unhandled, patch.object(closed, "_scroll_to_card") as scroll:
            closed.close()
            closed.deleteLater()
            self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            QtTest.QTest.qWait(FoldCard.ANIM_MS + 100)
        unhandled.assert_not_called()
        scroll.assert_not_called()

    def test_first_motion_uses_bounded_layout_time_before_expensive_captures(self):
        self.load(4)
        w = self.w
        w.capsule.grid_btn.click()
        initial = self.preview()
        QtCore.QThread.msleep(21)  # Busy UI with no intervening event delivery
        initial._begin_motion()
        self.assertGreater(initial.elapsed, 0.)
        self.assertLessEqual(w._layout_anim.currentTime(), 17)
        self.assertNotEqual(initial.origins, initial.positions()[0])
        self.assertIsNone(initial.trace_image)
        self.assertFalse(initial.destination)
        self.assertFalse(initial.grab().isNull())
        tiles, _ = initial.positions()
        w.capsule.grid_btn.click()
        reverse = self.preview()
        self.assertEqual(tiles, reverse.origins)
        initial._begin_motion()  # stale queued call
        self.assertIsNone(initial.trace_image)
        self.assertEqual(reverse.elapsed, 0.)
        reverse.finish()
        self.app.processEvents()
        self.assertIsNone(w.work_host._preview)
        self.assertTrue(w.work_host.layout().isEnabled())

    def test_fixed_preview_interpolates_only_until_the_first_real_tick(self):
        self.load(4)
        w = self.w
        w.capsule.grid_btn.click()
        preview = self.preview()
        preview._begin_motion()
        t = preview.elapsed
        self.assertFalse(preview.delta_width or preview.delta_height)
        preview._interpolate_start()
        between = preview.elapsed
        self.assertGreater(between, t)
        self.assertEqual(preview.animation.currentValue(), t)
        self.assertFalse(preview.destination)
        preview._advance((between + t) / 2)
        self.assertEqual(preview.elapsed, between)
        preview.animation.setCurrentTime(60)
        advanced = preview.elapsed
        self.assertGreater(advanced, between)
        preview._interpolate_start()
        self.assertEqual(preview.elapsed, advanced)
        preview.finish()

        w.capsule.grid_btn.click()
        preview = self.preview()
        preview._begin_motion()
        tiles, trace = preview.positions()
        w.capsule.grid_btn.click()
        preview._interpolate_start()
        self.assertEqual(preview.positions(), (tiles, trace))
        self.assertEqual(self.preview().origins, tiles)
        self.preview().finish()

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

    def test_mixed_rank_preview_reserves_no_tile_for_an_individual_trace(self):
        self.load(2)
        w = self.w
        w._append_dataset(synthetic_volume(shape=(1, 1, 32)), "", "trace")
        self.app.processEvents()
        self.assertTrue(w.panel_holders[2].isHidden())
        w._toggle_content("trace")
        animation = w._layout_anim
        for step in (1, 2, 3):
            animation.setCurrentTime(animation.duration()*step//4)
            preview = self.preview()
            tiles, _ = preview.positions()
            self.assertTrue(tiles[2].isEmpty())
            self.assertFalse(tiles[0].intersects(tiles[1]))
            preview.grab()
        animation.setCurrentTime(animation.duration())
        self.assertTrue(w.work_host.layout().isEnabled())
        self.assertTrue(w.panel_holders[2].isHidden())

    def test_splitter_grip_keeps_hit_area_and_respects_reduced_motion(self):
        self.load(2)
        splitter = self.w.section_grid.rows[0]
        handle = splitter.handle(1)
        # Native styles may extend the hit area over the panel edge.
        self.assertEqual(splitter.handleWidth(), 3)
        self.assertGreaterEqual(handle.width(), splitter.handleWidth())
        sizes = splitter.sizes()
        with patch.object(style, "reduce_motion", True):
            QtTest.QTest.mouseMove(handle, handle.rect().center())
            self.assertEqual(handle.tint.currentValue(), 1.)
            self.assertEqual(handle.tint.state(), QtCore.QAbstractAnimation.Stopped)
            QtTest.QTest.mouseMove(splitter.widget(0), QtCore.QPoint(20, 20))
            self.assertEqual(handle.tint.currentValue(), 0.)
            self.assertEqual(sizes, splitter.sizes())
        splitter.moveSplitter(sizes[0]-20, 1)
        self.assertEqual(splitter.sizes()[0], sizes[0]-20)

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
        self.assertEqual(right._reveal.color.name(), style.PANEL.lower())
        self.assertLess(right._reveal.anim.startValue(), .5)
        self.assertIs(d.face, data)
        self.assertEqual(d.timer.remainingTime(), 0)
        d.kinds.button(0).click()
        self.assertEqual(sum(p.isVisible() for p in d.findChildren(Reveal)), 1)
        d.compare_tab.click()
        self.assertIsNotNone(d.difference.delta)
        self.assertIsNone(right._reveal)
        self.assertTrue(d.body._reveal.isVisible())
        self.assertEqual(d.body._reveal.color.name(), style.PANEL.lower())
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
