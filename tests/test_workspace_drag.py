"""Exercise live splitters, cancellation, and datasets with independent viewports."""
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import style


class WorkspaceDrag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = w = make_window()
        w._view3d_failed = True
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)

    def load(self, count, trace=-1):
        for i in range(count):
            shape = (1, 1, 128) if i == trace else (7, 34, 128)
            self.w._append_dataset(synthetic_volume(shape, seed=i+2, with_bad=False), "", str(i))
        QTest.qWait(350)

    def begin(self, src, pos):
        w = self.w
        if isinstance(src, int):
            widget = w.panels[src]
            header = widget.header
        else:
            header = getattr(w, src+"_header")
            widget = w.slice_wrap if src == "slice" else getattr(w, src+"_frame")
        w._begin_drag(header, widget, header.mapToGlobal(header.rect().center()))
        w._move_drag(pos)
        return w._drag["intent"]

    def test_layout_predictions_match_actual_and_keep_splitters(self):
        self.load(1)
        w = self.w
        w._apply_layout("B")
        QTest.qWait(350)
        w._size_mode = "auto"
        tree, size = w.work_tree, w.size()
        with patch.object(style, "reduce_motion", True):
            for src, first, expected in (("right", True, "AL"), ("trace", True, "BT"),
                                         ("slice", False, "B"), ("right", False, "A"),
                                         ("trace", False, "B"), ("slice", True, "B")):
                area = w.work_host
                pos = area.mapToGlobal(QPoint(36, 80) if first else area.rect().bottomRight()-QPoint(35, 50))
                before = w.docking._rects(False)
                plan = self.begin(src, pos)
                self.assertIs(tree, w.work_tree)
                self.assertEqual(before, w.docking._rects(False))
                if plan is None:
                    self.assertEqual(w._layout_key(), expected)
                    w.docking.cancel()
                    continue
                self.assertEqual(plan.preset, expected)
                w._finish_drag(pos)
                QTest.qWait(55)
                self.assertIsNone(w.docking.overlay)
                self.assertEqual(w._layout_key(), expected)
                self.assertIs(tree, w.work_tree)
                self.assertEqual(w.size(), size)
                actual = w.docking._rects(False)
                self.assertEqual(set(actual), set(plan.rects))
                for k, rect in plan.rects.items():
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(rect.getRect(), actual[k].getRect())),
                                         7, (src, expected, k, plan.rects, actual))

    def test_animated_axis_change_does_not_resize_views_through_intermediate_slots(self):
        self.load(1)
        w = self.w
        w._apply_layout("B")
        wait_until(lambda: not w._window_anim_running())
        QTest.qWait(60)
        root, geometry = w.work_tree, w.geometry()
        seen = {w: [] for w in (w.right_frame, w.slice_wrap, w.trace_frame)}

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Resize:
                    seen[obj].append(event.size())
                return False

        monitor = Watch()
        for widget in seen:
            widget.installEventFilter(monitor)
        for src, expected in (("right", "AL"), ("trace", "BT")):
            end = w.work_host.mapToGlobal(QPoint(25, 46))
            plan = self.begin(src, end)
            self.assertEqual(plan.preset, expected)
            for resizes in seen.values():
                resizes.clear()
            w._finish_drag(end)
            wait_until(lambda: w.docking.overlay is None, timeout=1500)
            self.assertIsNone(w._drag)
            self.assertEqual(w.geometry(), geometry)
            self.assertIs(w.work_tree, root)
            self.assertEqual(w._layout_key(), expected)
            for widget, resizes in seen.items():
                self.assertTrue(widget.isVisible())
                self.assertTrue(widget.parentWidget().layout().isEnabled())
                self.assertLessEqual(len(resizes), 1, (src, widget, resizes))

    def test_return_hint_is_visual_only_for_each_workspace_panel(self):
        self.load(1)
        w = self.w
        before = w.docking._rects(False)
        with patch.object(w.layout_engine, "apply_drop") as apply:
            for src in ("slice", "trace", "right"):
                header = getattr(w, src+"_header")
                origin = header.mapToGlobal(header.rect().center())
                self.begin(src, w.work_host.mapToGlobal(w.work_host.rect().center()))
                w._move_drag(origin)
                overlay = w.docking.overlay
                self.assertIsNone(w._drag["intent"])
                self.assertEqual(overlay.plan.action, "放回原位")
                self.assertEqual(overlay.goal, overlay.origin)
                w._move_drag(w.work_host.mapToGlobal(QPoint(-20, -20)))
                self.assertIsNone(overlay.plan)
                w._finish_drag(origin)
                w.docking.cancel(immediate=True)
            apply.assert_not_called()
        self.assertEqual(before, w.docking._rects(False))

    def test_insert_moves_cached_images_ranges_and_source_together(self):
        self.load(3)
        w = self.w
        w.chk_sync.setChecked(False)
        w._on_active_changed(0)
        w.panels[0].view.getViewBox().scaleBy((.45, .7))
        before = w.panels[0].view.viewRange()
        cached = w.pipeline.raw_cache[(0, False)][0]
        sizes = w.slice_split.sizes()
        target = w.panels[2]
        pos = target.mapToGlobal(QPoint(target.width()-3, 75))
        plan = self.begin(0, pos)
        self.assertEqual(plan.order, (1, 2, 0))
        self.assertIsNotNone(plan.line)
        w._finish_drag(pos)
        self.assertEqual(w.active, 2)
        self.assertEqual([ds.key for ds in w.datasets], ["1", "2", "0"])
        np.testing.assert_allclose(w.panels[2].view.viewRange(), before)
        self.assertIs(w.pipeline.raw_cache[(2, False)][0], cached)
        self.assertEqual(w.slice_split.sizes(), sizes)

    def test_four_panel_edge_inserts_only_in_a_single_row(self):
        with patch.object(style, "reduce_motion", True):
            self.load(4)
            w = self.w
            for grid in (True, False):
                self.assertEqual(w.section_grid.two_rows, grid)
                target = w.panels[2]
                pos = target.mapToGlobal(QPoint(target.width()-2, 64))
                plan = self.begin(0, pos)
                if grid:
                    self.assertIsNone(plan.line)
                    self.assertEqual(plan.order, (2, 1, 0, 3))
                    w.docking.cancel()
                    w.capsule.grid_btn.click()
                    QTest.qWait(60)
                else:
                    self.assertIsNotNone(plan.line)
                    self.assertEqual(plan.order, (1, 2, 0, 3))
                    w._finish_drag(pos)
                    self.assertEqual([ds.key for ds in w.datasets], list("1203"))
                    self.assertIsNone(w.docking.overlay)

    def test_sidebar_row_drag_and_escape_with_trace(self):
        self.load(4, trace=1)
        w = self.w
        w.resize(1460, 940)
        QTest.qWait(150)
        buttons = w.tools.source_buttons

        def drag(i, j, cancel=False):
            a, b = buttons[i], buttons[j]
            end = a.mapFromGlobal(b.mapToGlobal(b.rect().center()))
            QTest.mousePress(a, Qt.LeftButton, pos=a.rect().center())
            QTest.mouseMove(a, end)
            self.assertTrue(w._drag["active"])
            if cancel:
                QTest.keyClick(a, Qt.Key_Escape)
            QTest.mouseRelease(a, Qt.LeftButton, pos=end)
            wait_until(lambda: w.docking.overlay is None)

        drag(1, 3)
        self.assertEqual([ds.key for ds in w.datasets], list("0231"))
        self.assertEqual(w.active, 2)
        self.assertEqual(tuple(w.render_slots()), (0, 1, 2))
        drag(3, 0, cancel=True)
        self.assertEqual([ds.key for ds in w.datasets], list("0231"))
        drag(3, 0)
        self.assertEqual([ds.key for ds in w.datasets], list("1023"))
        QTest.mouseClick(buttons[1], Qt.LeftButton)
        self.assertEqual(w.active, 1)

    def test_freeze_for_drag_resume_on_landing_respect_explicit_stop(self):
        self.load(3)
        w = self.w
        target = w.panels[2]
        pos = target.mapToGlobal(target.rect().center())
        w._toggle_play()
        for outcome in ("cancel", "commit", "stop"):
            self.assertTrue(w._timer.isActive())
            self.begin(0, pos)
            self.assertFalse(w._timer.isActive())
            shot = w.pos["shot"]
            QTest.qWait(130)
            self.assertEqual(w.pos["shot"], shot)
            if outcome == "cancel":
                w.docking.cancel()
            else:
                w._finish_drag(pos)
                if outcome == "stop":
                    w._stop()
            wait_until(lambda: w.docking.overlay is None)
            self.assertEqual(w._timer.isActive(), outcome != "stop")

    def test_mixed_trace_keeps_index_and_outer_edges_swap(self):
        self.load(3, trace=1)
        w = self.w
        dst = w.panels[2]
        pos = dst.mapToGlobal(QPoint(dst.width()-1, 64))
        self.assertEqual(self.begin(0, pos).order, (2, 0))
        w._finish_drag(pos)
        self.assertEqual([ds.key for ds in w.datasets], ["2", "1", "0"])

    def test_cancel_escape_focus_and_interrupted_landing(self):
        self.load(4)
        w = self.w
        old = [id(ds) for ds in w.datasets]
        dst = w.panels[3]
        pos = dst.mapToGlobal(QPoint(3, 64))
        self.assertEqual(self.begin(0, pos).order, (3, 1, 2, 0))
        QTest.keyClick(w, Qt.Key_Escape)
        self.assertIsNone(w._drag)
        self.begin(2, pos)
        self.app.sendEvent(w, QEvent(QEvent.WindowDeactivate))
        self.assertIsNone(w._drag)
        wait_until(lambda: w.docking.overlay is None, timeout=1000)
        self.assertIsNone(w.docking.overlay)
        self.assertEqual([id(ds) for ds in w.datasets], old)
        self.begin(0, pos)
        w.clear_data()
        self.assertIsNone(w.docking.overlay)
        self.assertIsNone(w._drag)

    def test_real_header_events_and_no_drop_into_original_slot(self):
        self.load(2)
        w = self.w
        src, dst = w.panels
        header = src.header
        start = header.rect().center()
        end = header.mapFromGlobal(dst.mapToGlobal(dst.rect().center()))
        for release, expected in ((start, ["0", "1"]), (end, ["1", "0"])):
            QTest.mousePress(header, Qt.LeftButton, pos=start)
            QTest.mouseMove(header, end)
            self.assertTrue(w._drag["active"])
            QTest.mouseRelease(header, Qt.LeftButton, pos=release)
            self.assertEqual([ds.key for ds in w.datasets], expected)
