"""Four-source workspace, per-pane interactions and reference round trips."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest

from golden_utils import ensure_app, make_window, synthetic_volume
from seisview import figure_project, session
from seisview.widgets import ExportDialog

wait = QtTest.QTest.qWait


class FourSections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = make_window()
        self.w._view3d_failed = True
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)

    def load(self, count=4):
        for k in range(count):
            self.assertTrue(self.w._append_dataset(
                synthetic_volume(seed=k, scale=k+1, with_bad=False), "", str(k)))
        wait(300)

    def test_grid_detail_and_restore(self):
        w = self.w
        self.load()
        grid = w.section_grid
        self.assertTrue(grid.quad)
        self.assertFalse(w._content_shown["right"])
        self.assertFalse(w._content_shown["trace"])
        self.assertEqual(len(w._traces()[0]), 4)
        self.assertEqual(len(set(w.pipeline.clims)), 1)
        self.assertTrue(w.tools.source_buttons[3].isVisible())
        self.assertFalse(w.btn_add.isVisible())
        for split in grid.rows:
            a, b = split.sizes()
            self.assertLessEqual(abs(a-b), 2)
        # The top row shares the lower row's X axes. Compare the actual plots.
        plots = [p.view.getViewBox() for p in w.panels]
        self.assertLessEqual(np.ptp([p.height() for p in plots]), 2)
        grid.rows[1].moveSplitter(grid.width()//3, 1)
        grid.moveSplitter(grid.height()//3, 1)
        wait(50)
        widths = grid.rows[0].sizes()
        self.assertEqual(widths, grid.rows[1].sizes())
        heights = grid.sizes()
        vs = [p.view for p in w.panels]
        x0, x1, y0, y1 = vs[3]._extent
        vs[3].setRange(xRange=(x0, x1*.6), yRange=(y0, y1*.8), padding=0)
        vs[3].rangeEdited.emit()
        zoom = vs[3].viewRange()
        w._on_reference_drag(3, 2)
        w._on_slice_index(1)
        wait(100)
        self.assertEqual({ds.pos["shot"] for ds in w.datasets}, {1})
        self.assertEqual({ds.pos["recv"] for ds in w.datasets}, {2})
        self.assertEqual(len({v._line.getXPos() for v in vs}), 1)
        w.activateWindow()
        wait(40)
        QtTest.QTest.mouseDClick(w.panels[3].title, QtCore.Qt.LeftButton)
        wait(60)
        self.assertEqual(grid.detail, 3)
        with patch.object(w.pipeline, "invalidate_slices", wraps=w.pipeline.invalidate_slices) as invalidate:
            QtTest.QTest.keyClick(w, QtCore.Qt.Key_Tab, QtCore.Qt.ControlModifier)
            invalidate.assert_not_called()
        self.assertEqual((grid.detail, w.active), (0, 0))
        self.assertEqual([p.isVisible() for p in w.panels], [True, False, False, False])
        w.tools.source_buttons[2].click()
        self.assertEqual((grid.detail, w.active), (2, 2))
        QtTest.QTest.keyClick(w, QtCore.Qt.Key_Escape)
        wait(100)
        self.assertIsNone(grid.detail)
        self.assertFalse(w.back_to_grid.isVisible())
        grid.toggle(0)
        self.assertTrue(w.back_to_grid.isVisible())
        w.back_to_grid.click()
        wait(80)
        self.assertIsNone(grid.detail)
        for v in vs:
            np.testing.assert_allclose(v.viewRange(), zoom)
        np.testing.assert_allclose(widths, grid.rows[0].sizes(), atol=1)
        np.testing.assert_allclose(heights, grid.sizes(), atol=1)
        vs[1]._reset_view()
        self.assertNotEqual(vs[1].viewRange(), zoom)
        for v in vs:
            np.testing.assert_allclose(v.viewRange(), vs[1].viewRange())

    def test_four_layout_button_and_row_detail_preserve_views(self):
        w = self.w
        self.load()
        grid, cap = w.section_grid, w.capsule
        btn = cap.grid_btn
        self.assertTrue(btn.isVisible())
        self.assertIn("1 × 4", btn.toolTip())
        self.assertTrue(cap.swap_btn.isVisible())
        self.assertFalse(cap.swap_btn.isEnabled())
        self.assertLess(btn.x(), cap.swap_btn.x())
        old_x = btn.x()
        views = [p.view for p in w.panels]
        self.assertEqual([v._shared_axis for v in views], ["bottom", "bottom", None, None])
        w._on_pick(1, 3, 7)
        w._on_slice_index(1)
        x, y = views[0].viewRange()
        views[0].setRange(xRange=(x[0], x[1]*.8), yRange=(y[0], y[1]*.6), padding=0)
        views[0].rangeEdited.emit()
        zoom = views[0].viewRange()
        before = [(d.key, dict(d.pos)) for d in w.datasets]
        with patch.object(w.pipeline, "invalidate_slices", wraps=w.pipeline.invalidate_slices) as inv:
            btn.click()
            wait(310)
            inv.assert_not_called()
        self.assertEqual(grid.mode, "1x4")
        self.assertEqual([r.count() for r in grid.rows], [4, 0])
        self.assertEqual([p.view for p in w.panels], views)
        self.assertEqual(w._content_shown, dict(slice=True, trace=True, right=False))
        self.assertTrue(cap.swap_btn.isEnabled())
        self.assertEqual(btn.x(), old_x)
        self.assertEqual([v._shared_axis for v in views], [None, "left", "left", "left"])
        self.assertLessEqual(np.ptp([p.getViewBox().width() for p in views]), 3)
        self.assertEqual(len({v._line.getXPos() for v in views}), 1)
        grid.rows[0].moveSplitter(grid.width()//3, 1)
        widths = grid.rows[0].sizes()
        grid.toggle(3)
        self.assertTrue(w.panels[3].isVisible())
        self.assertIsNone(views[3]._shared_axis)
        grid.cycle()
        self.assertEqual(grid.detail, 0)
        grid.restore()
        wait(75)
        np.testing.assert_allclose(grid.rows[0].sizes(), widths, atol=1)
        self.assertTrue(grid.rows[1].isHidden())
        for v in views:
            np.testing.assert_allclose(v.viewRange(), zoom)
        self.assertEqual(before, [(d.key, dict(d.pos)) for d in w.datasets])
        w._swap_panel_order(w.panels[0], w.panels[3])
        self.assertEqual([d.key for d in w.datasets], ["3", "1", "2", "0"])
        grid.toggle(2)
        btn.click()
        wait(310)
        self.assertTrue(grid.two_rows)
        self.assertIsNone(grid.detail)
        self.assertTrue(all(p.isVisible() for p in w.panels))
        self.assertFalse(w._content_shown["trace"])
        self.assertEqual([d.key for d in w.datasets], ["3", "1", "2", "0"])
        btn.click()
        wait(310)
        np.testing.assert_allclose(grid.rows[0].sizes(), widths, atol=2)

    def test_four_independent_preferences_and_compatible_axes(self):
        w = self.w
        self.load()
        grid = w.section_grid
        w._toggle_content("trace")
        grid.switch_layout()
        w._toggle_content("trace")
        w._toggle_content("right")
        grid.switch_layout()
        self.assertEqual(w._content_shown, dict(slice=True, trace=True, right=False))
        grid.switch_layout()
        self.assertEqual(w._content_shown, dict(slice=True, trace=False, right=True))
        w.reset_panel_layout()
        self.assertEqual(w._content_shown, dict(slice=True, trace=True, right=False))
        w.chk_sync.setChecked(False)
        self.assertTrue(all(p.view._shared_axis is None for p in w.panels))
        w.chk_sync.setChecked(True)
        self.assertEqual(grid._shared_axis, "left")
        w.datasets[2].vol.dt *= 2
        w._refresh_all()
        self.assertTrue(all(p.view._shared_axis is None for p in w.panels))
        w.remove_dataset()
        wait(300)
        self.assertFalse(w.capsule.grid_btn.isVisible())
        self.assertEqual(w._content_shown, dict(slice=True, trace=True, right=False))
        w._append_dataset(synthetic_volume(), "", "again")
        self.assertEqual(grid.mode, "1x4")
        self.assertEqual(grid.rows[0].count(), 4)

    def test_four_sizing_and_repeated_switches_with_fixed_window(self):
        w = self.w
        self.load()
        self.assertEqual(w.left_wrap.width(), 256)
        w._size_mode = "fixed"
        w.resize(1470, 805)
        wait(100)
        size = w.size()
        for _ in range(4):
            w.capsule.grid_btn.click()
            wait(60)
            self.assertEqual(w.size(), size)
            self.assertEqual(w.tools.width(), w.workspace.width())
            self.assertTrue(all(p.isVisible() for p in w.panels))
            for panel in w.panels:
                box = panel.view.getViewBox()
                self.assertGreater(box.width(), 80)
                if not w.section_grid.two_rows:
                    self.assertLess(box.width()/box.height(), 1.20)
            if w.section_grid.two_rows:
                grid = w.section_grid
                self.assertEqual(grid.contentsRect(), grid.rect())
                for row in grid.rows:
                    self.assertEqual(row.width(), grid.width())
                    self.assertEqual(row.widget(0).x(), 0)
                    self.assertEqual(row.widget(1).geometry().right(), grid.width()-1)
                self.assertEqual(grid.rows[1].geometry().bottom(), grid.height()-1)
        w.remove_dataset()
        self.assertEqual(w.section_grid.contentsMargins().left(), 0)
        self.assertTrue(all(p.view._shared_axis is None for p in w.panels))

    def test_reuse_splitter_during_transition_and_cancel_cleanly(self):
        from seisview import style
        from seisview.workspace import GridPreview
        w = self.w
        self.load()
        root = w.work_tree
        with patch.object(style, "reduce_motion", False):
            w.capsule.grid_btn.click()
            self.assertIs(root, w.work_tree)
            overlay = w.work_host.findChild(GridPreview)
            self.assertTrue(overlay.isVisible())
            self.assertEqual(len(overlay.targets), 4)
            self.assertTrue(all(r.width() > 0 and r.height() > 0 for r in overlay.targets))
            w._stop_layout_anim()
            self.assertFalse(overlay.isVisible())
            self.assertTrue(w.work_host.layout().isEnabled())
            self.assertTrue(all(h.layout().isEnabled() for h in w.panel_holders))
        with patch.object(style, "reduce_motion", True):
            w.capsule.grid_btn.click()
            self.assertFalse(w._window_anim_running())
            self.assertIs(root, w.work_tree)

    def test_resize_caches_leave_the_filename_and_playhead_live_and_release_on_interruption(self):
        from seisview import style
        from seisview.workspace import _FixedControls
        w = self.w
        self.load()
        with patch.object(style, "reduce_motion", False):
            w.capsule.grid_btn.click()
            anim = w._layout_anim
            anim.setCurrentTime(anim.duration()//3)
            caches = [v for v in w.findChildren(_FixedControls) if v.isVisible()]
            self.assertIn(w.file_label, [v.stretch for v in caches])
            self.assertIn(w.playhead, [v.stretch for v in caches])
            for layer in caches:
                self.assertTrue(layer.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))
                if layer.stretch is not None:
                    center = layer.stretch.mapTo(layer.parentWidget(), layer.stretch.rect().center())
                    self.assertFalse(layer.mask().contains(center))
            w.capsule.grid_btn.click()
            self.assertTrue(all(v.isHidden() for v in caches))
            w.tools.seek(1)
            self.assertFalse(any(v.isVisible() for v in w.findChildren(_FixedControls)))
            self.assertTrue(w.work_host.layout().isEnabled())

    def test_auto_width_tracks_grid_motion_without_moving_the_left_edge(self):
        from seisview import style
        w = self.w
        self.load()
        original = w.geometry()
        right = w.width() - w.btn_export.mapTo(w, QtCore.QPoint()).x()
        with patch.object(style, "reduce_motion", False):
            for direction in (1, -1):
                start = prev = w.width()
                w.capsule.grid_btn.click()
                anim = w._layout_anim
                preview = w.work_host._preview
                preview._begin_motion()
                first = preview.elapsed
                preview._interpolate_start()
                self.assertEqual(preview.elapsed > first, direction < 0)
                self.assertEqual(w.width(), start)
                for step in range(1, 11):
                    anim.setCurrentTime(anim.duration()*step//10)
                    self.assertGreaterEqual(direction*(w.width()-prev), 0)
                    self.assertEqual(w.geometry().topLeft(), original.topLeft())
                    self.assertEqual(w.height(), original.height())
                    self.assertEqual(w.width()-w.btn_export.mapTo(w, QtCore.QPoint()).x(), right)
                    if (direction > 0 and step > 5) or (direction < 0 and step <= 5):
                        self.assertEqual(w.width(), prev, "vertical reflow must leave the native width alone")
                    prev = w.width()
                self.assertGreater(abs(w.width()-start), 100)
                self.assertIsNone(w._user_size)
            self.assertAlmostEqual(w.width(), original.width(), delta=5)
            for p in w.panels:
                view = p.view.getViewBox()
                self.assertLess(view.width()/view.height(), 1.2)
            self.assertTrue(all(row.width() == w.section_grid.width() for row in w.section_grid.rows))
        with patch.object(style, "reduce_motion", True):
            w._user_size = w.size().toTuple()
            w.capsule.grid_btn.click()
            self.assertEqual(w.size().toTuple(), w._user_size)
            w._size_mode = "auto"
            w.capsule.grid_btn.click()
            w.capsule.grid_btn.click()
            self.assertGreater(w.width(), original.width()+100)

    def test_four_layout_animation_keeps_chrome_stationary_and_panels_separate(self):
        from seisview import style
        from seisview.workspace import GridPreview
        w = self.w
        self.load()
        w._size_mode = "fixed"
        buttons = (w.btn_open, w.btn_recent, w.btn_clear, w.btn_analysis, w.btn_export,
                   w.capsule.grid_btn, w.tools)

        def geometry():
            return w.geometry(), [(b.mapToGlobal(QtCore.QPoint()), b.size()) for b in buttons]

        initial = geometry()
        with patch.object(style, "reduce_motion", False):
            for button in (w.capsule.grid_btn, w.capsule.grid_btn, w.capsule.buttons["trace"]):
                button.click()
                overlay = next(p for p in w.work_host.findChildren(GridPreview) if p.isVisible())
                anim = w._layout_anim
                for step in range(1, 10):
                    anim.setCurrentTime(anim.duration()*step//10)
                    self.assertEqual(geometry(), initial)
                    tiles, _ = overlay.positions()
                    self.assertFalse(any(a.intersects(b) for j, a in enumerate(tiles)
                                         for b in tiles[j+1:]))
                anim.setCurrentTime(anim.duration())
                self.app.processEvents()
                self.assertEqual(geometry(), initial)

    def test_first_grid_frame_defers_the_new_waveform_and_can_reverse_immediately(self):
        from seisview import style
        w = self.w
        self.load()
        with patch.object(style, "reduce_motion", False):
            w.capsule.grid_btn.click()
            opening = w.work_host._preview
            self.assertIsNone(opening.trace_image)
            self.assertFalse(opening.grab().isNull())
            w.capsule.grid_btn.click()
            backward = w.work_host._preview
            self.assertIsNone(backward.trace_image)
            self.assertFalse(backward.grab().isNull())
            backward.finish()
            self.assertTrue(w.work_host.layout().isEnabled())
            self.assertTrue(w.section_grid.two_rows)
            w.capsule.grid_btn.click()
            opening = w.work_host._preview
            w._layout_anim.setCurrentTime(16)
            self.assertFalse(opening.trace_image.isNull())
            self.assertEqual(len(opening.destination), 0)
            w._layout_anim.setCurrentTime(32)
            self.assertEqual(len(opening.destination), 1)
            opening.finish()

    def test_waveform_moves_with_grid_and_reverses_from_the_visible_frame(self):
        from seisview import style
        from seisview.workspace import GridPreview
        w = self.w
        self.load()

        def motion(button):
            button.click()
            preview = next(p for p in w.work_host.findChildren(GridPreview) if p.isVisible())
            anim = w._layout_anim
            anim.setCurrentTime(anim.duration()//2)
            return preview

        with patch.object(style, "reduce_motion", False):
            first = motion(w.capsule.grid_btn)
            tiles, trace = first.positions()
            self.assertAlmostEqual(trace.height(), first.trace.height()/2, delta=2)
            self.assertTrue(first.trace_image and not first.trace_image.isNull())
            second = motion(w.capsule.grid_btn)
            self.assertEqual(second.origins, tiles)
            self.assertEqual(second.old_trace, trace)
            self.assertLess(second.positions()[1].height(), trace.height())
            wait(300)
            self.assertFalse(w._content_shown["trace"])
            self.assertTrue(w.work_host.layout().isEnabled())

            # Only the vertical space should change when toggling the waveform.
            trace_btn = w.capsule.buttons["trace"]
            opening = motion(trace_btn)
            self.assertTrue(w.section_grid.two_rows)
            self.assertGreater(opening.positions()[1].height(), 0)
            self.assertLess(opening.positions()[1].height(), opening.trace.height())
            wait(300)
            self.assertTrue(w.trace_holder.height() > 0)
            self.assertEqual(len([c for c in w.trace_view._curves if c.getData()[0] is not None]), 4)
            closing = motion(trace_btn)
            self.assertIsNone(closing.trace)
            self.assertGreater(closing.positions()[1].height(), 0)
            wait(300)
            self.assertFalse(w.work_host.findChildren(GridPreview))

    def test_gl_load_finishes_after_user_hides_pane(self):
        w = self.w
        self.load()
        w._view3d_failed = w._gl_ready = False
        with patch.object(w._gl_loader, "submit") as submit:
            w._toggle_content("right")
            self.assertTrue(w._gl_loading)
            submit.assert_called_once()
            w._toggle_content("right")
            submit.call_args.args[1](True)
            self.assertFalse(w._gl_loading)
            self.assertIsNone(w.view3d)
            self.assertFalse(w._gl_attach.isActive())
            self.assertTrue(w._gl_ready)
        w._view3d_failed = True

    def test_rapid_layout_changes_during_auto_size_and_sidebar_fold(self):
        from seisview import style
        w = self.w
        self.load()
        grid = w.section_grid
        original = w.size()
        for _ in range(6):
            w.capsule.grid_btn.click()
            wait(30)
        wait(style.MOTION["grid"] + 90)
        self.assertFalse(w._window_anim_running())
        self.assertTrue(grid.two_rows)
        self.assertEqual([row.count() for row in grid.rows], [2, 2])
        self.assertAlmostEqual(w.width(), original.width(), delta=2)
        self.assertTrue(w.updatesEnabled())
        self.assertTrue(all(p.isVisible() for p in w.panels))
        w.capsule.grid_btn.click()
        wait(style.MOTION["grid"] + 90)
        width = w.tools.width()
        for _ in range(2):
            w.btn_left_dock.click()
            wait(350)
            self.assertAlmostEqual(w.tools.width(), width, delta=2)
            self.assertEqual(w.tools.width(), w.workspace.width())
            self.assertTrue(all(p.isVisible() for p in w.panels))

    def test_stored_arrangement_is_available_on_a_fresh_window(self):
        w = self.w
        self.load()
        with tempfile.TemporaryDirectory() as folder, patch("seisview.sidebar._PERSIST_UI", True):
            path = str(Path(folder)/"four-layout.ini")
            w._settings = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
            w._toggle_content("trace")
            w.capsule.grid_btn.click()
            w._toggle_content("trace")
            w._settings.sync()
            self.assertEqual(w._settings.value("ui/four_layout"), {"mode": "1x4"})
            # Older profiles stored temporary settings in this global key.
            w._settings.setValue("ui/four_layout", {"mode": "1x4",
                                 "1x4": dict(trace=False, right=True),
                                 "2x2": dict(trace=True, right=True)})
            w._settings.sync()
            with patch("seisview.main_window.instances.settings",
                       return_value=QtCore.QSettings(path, QtCore.QSettings.IniFormat)):
                other = make_window()
                other._view3d_failed = True
                try:
                    for k in range(4):
                        other._append_dataset(synthetic_volume(seed=k), "", str(k))
                    self.assertEqual(other.section_grid.mode, "1x4")
                    self.assertEqual(other.section_grid.rows[0].count(), 4)
                    self.assertEqual(other._content_shown, dict(slice=True, trace=True, right=False))
                    other.capsule.grid_btn.click()
                    self.assertEqual(other._content_shown, dict(slice=True, trace=False, right=False))
                finally:
                    other.close()
                    other.deleteLater()

    def test_explicit_four_default_survives_temporary_switch_and_reset(self):
        from seisview.preferences import PreferencesDialog
        w = self.w
        self.load()

        def choose(dialog):
            combo = dialog.defaults.four_layout
            self.assertEqual(combo.currentData(), "last")
            combo.setCurrentIndex(combo.findData("1x4"))
            return dialog.DialogCode.Accepted

        with tempfile.TemporaryDirectory() as folder, patch("seisview.sidebar._PERSIST_UI", True):
            path = str(Path(folder)/"default.ini")
            w._settings = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
            with patch.object(PreferencesDialog, "exec", choose):
                w.open_preferences()
            self.assertTrue(w.section_grid.two_rows)
            w.reset_panel_layout()
            self.assertEqual(w.section_grid.mode, "1x4")
            self.assertEqual(w._content_shown, dict(slice=True, trace=True, right=False))
            w.capsule.grid_btn.click()
            self.assertTrue(w.section_grid.two_rows)
            w._settings.sync()
            self.assertEqual(w._settings.value("ui/four_layout_default"), "1x4")
            self.assertEqual(w._settings.value("ui/four_layout"), {"mode": "2x2"})
            w.remove_dataset()
            w._append_dataset(synthetic_volume(), "", "new")
            self.assertEqual(w.section_grid.mode, "1x4")
            self.assertEqual(w._content_shown, dict(slice=True, trace=True, right=False))
            w.section_grid.apply_saved_layout({"mode": "2x2"})
            self.assertTrue(w.section_grid.two_rows)
            w._on_restore_builtin_defaults()
            self.assertEqual(w._four_layout_default, "last")

    def test_manual_four_panes_expire_on_new_fourth_or_fresh_load(self):
        w = self.w
        self.load()
        for mode in ("2x2", "1x4"):
            if w.section_grid.mode != mode:
                w.section_grid.switch_layout()
            defaults = dict(slice=True, trace=mode == "1x4", right=False)
            self.assertEqual(w._content_shown, defaults)
            w._toggle_content("trace")
            w._toggle_content("right")
            w._refresh_all()
            self.assertTrue(w._content_shown["right"])
            w.remove_dataset()
            w._append_dataset(synthetic_volume(), "", "new")
            self.assertEqual(w._content_shown, defaults)
            w._toggle_content("right")
            w._toggle_content("trace")
            w.clear_data()
            self.load()
            self.assertEqual(w.section_grid.mode, mode)
            self.assertEqual(w._content_shown, defaults)

    def test_switch_modes_reorder_remove_and_clear(self):
        w = self.w
        self.load()
        grid = w.section_grid
        w._toggle_content("right")
        w._refresh_all()
        self.assertTrue(w._content_shown["right"])
        w._toggle_content("right")
        limits = w.pipeline.base_clims.copy()
        w._swap_panel_order(w.panels[0], w.panels[3])
        self.assertEqual(w.active, 0)
        self.assertEqual(w.pipeline.base_clims[0], limits[3])
        self.assertEqual([d.key for d in w.datasets], ["3", "1", "2", "0"])
        grid.toggle(1)
        w.panels[1].remove_source.click()
        wait(250)
        self.assertIsNone(grid.detail)
        self.assertFalse(grid.quad)
        self.assertEqual(w.slice_split.count(), 3)
        self.assertFalse(w._content_shown["right"])
        w._append_dataset(synthetic_volume(), "", "4")
        grid.toggle(2)
        w.clear_data()
        self.assertFalse(grid.quad)
        self.assertEqual(grid.rows[1].count(), 0)
        self.assertIsNone(grid.detail)
        w.dataset_service.install_primary(synthetic_volume(), "", "A", show_3d=False)
        self.assertFalse(w._content_shown["right"])

    def test_cross_row_drag_restores_custom_layout(self):
        w = self.w
        self.load(3)
        w._apply_layout("AL")
        before = (w._layout_preset, list(w._pair_order))
        w._append_dataset(synthetic_volume(), "", "3")
        wait(260)
        src, dst = w.panels[3], w.panels[0]
        start = src.header.mapToGlobal(src.header.rect().center())
        end = dst.mapToGlobal(dst.rect().center())
        w._begin_drag(src.header, src, start)
        w._move_drag(end)
        w._finish_drag(end)
        wait(100)
        self.assertEqual([d.key for d in w.datasets], ["3", "1", "2", "0"])
        self.assertEqual(w.section_grid.rows[0].sizes(), w.section_grid.rows[1].sizes())
        w.remove_dataset()
        self.assertEqual((w._layout_preset, w._pair_order), before)

    def test_mixed_trace_and_four_section_defaults(self):
        w = self.w
        self.load(3)
        w._append_dataset(synthetic_volume(shape=(1, 1, 32)), "", "trace")
        self.assertFalse(w.section_grid.quad)
        self.assertFalse(w._content_shown["right"])
        self.assertEqual(sum(p.isVisible() for p in w.panels), 3)
        self.assertEqual(len(w._traces()[0]), 4)
        w.remove_dataset()
        self.assertTrue(w._content_shown["trace"])
        self.assertFalse(w.capsule.grid_btn.isVisible())
        w._append_dataset(synthetic_volume(), "", "4")
        self.assertFalse(w._content_shown["trace"])
        self.assertTrue(all(p.view._line.isVisible() for p in w.panels))
        w._toggle_content("trace")
        self.assertTrue(w._content_shown["trace"])
        w.reset_panel_layout()
        self.assertFalse(w._content_shown["trace"])
        w.remove_dataset()
        self.assertTrue(w._content_shown["trace"])

    def test_four_sources_in_spectrum_and_six_pairs(self):
        w = self.w
        self.load()
        w.open_analysis()
        d = w._analysis
        self.addCleanup(d.close)
        wait(330)
        self.assertEqual(d.source.count(), 4)
        self.assertTrue(d.readout.fields[3][1].isVisible())
        self.assertEqual(len(d.spectrum.listDataItems()), 4)
        d.diff_tab.click()
        panel = d.difference
        self.assertEqual(panel.reference.count(), 4)
        panel.minuend.setCurrentIndex(3)
        panel.reference.setCurrentIndex(2)
        self.assertEqual(panel.indices, (2, 3))
        panel.swap.click()
        self.assertEqual(panel.indices, (3, 2))

    def test_three_faces_default_to_sections_and_restore_two_pane_preference(self):
        w = self.w
        self.load(2)
        self.assertTrue(w._content_shown["right"])
        w._append_dataset(synthetic_volume(), "", "third")
        self.assertFalse(w._content_shown["right"])
        w._toggle_content("right")
        w._refresh_all()
        self.assertTrue(w._content_shown["right"])
        w.reset_panel_layout()
        self.assertFalse(w._content_shown["right"])
        w.remove_dataset()
        self.assertTrue(w._content_shown["right"])
        w._toggle_content("right")
        w._append_dataset(synthetic_volume(), "", "third")
        w.remove_dataset()
        self.assertFalse(w._content_shown["right"])

    def test_first_load_and_restore_commit_only_final_layout(self):
        w = self.w
        with tempfile.TemporaryDirectory() as folder:
            files = [str(Path(folder)/f"gather{i}.npz") for i in range(3)]
            data = np.arange(10*12*64, dtype="f4").reshape(10, 12, 64)
            for i, path in enumerate(files):
                np.savez(path, x=data+i)
            spec = dict(key="x", shape=list(data.shape), roles=["shot", "recv", "time"],
                        scales=[.002, 12., 30.], remember=False)
            with patch.object(w, "_animate_layout_change", wraps=w._animate_layout_change) as animated:
                w.open_selections(files, [spec]*3)
                animated.assert_not_called()
                self.assertFalse(w._window_anim_running())
            w._on_active_changed(0)
            w._on_slice_index(2)
            wait(110)
            before = [dict(ds.pos) for ds in w.datasets]
            with patch.object(w, "_build_work_tree", wraps=w._build_work_tree) as rebuild:
                w.clear_data()
                wait(40)
                rebuild.assert_not_called()
            self.assertTrue(w.slice_empty.isVisible())
            frames = []
            draw = w._draw_sections

            def observe(*args, **kwargs):
                frames.append((w.active, [dict(ds.pos) for ds in w.datasets]))
                draw(*args, **kwargs)

            with patch.object(w, "_draw_sections", side_effect=observe):
                w.restore_cleared()
            self.assertEqual(frames, [(0, before)])
            self.assertEqual(w.pos["shot"], 2)
            self.assertFalse(w._window_anim_running())

    def test_restore_three_files_reports_each_source_and_can_retry(self):
        import time
        from seisview.display_pipeline import DisplayPipeline
        from seisview.loading import LoadCard
        w = self.w
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths = [str(Path(folder.name) / f"{k}.npz") for k in range(3)]
        data = np.ones((6, 8, 32), dtype="f4")
        for i, path in enumerate(paths):
            np.savez(path, x=data+i)
        spec = dict(key="x", shape=list(data.shape), roles=["shot", "recv", "time"],
                    scales=[.002, 12., 30.], remember=False)
        w._show_3d_on_open = True
        with patch.object(w, "_ensure_view3d") as init:
            w.open_selections(paths, [spec]*3)
            init.assert_not_called()
        self.assertFalse(w._content_shown["right"])
        w.clim_combo.setCurrentIndex(w.clim_combo.findData("p99"))
        w.clear_data()
        frames = []
        timer = QtCore.QTimer(w)

        def inspect():
            for card in w.findChildren(LoadCard):
                if (card.running and card.isVisible() and card.index == 1 and
                        "计算显示色限" in card.status.text()):
                    frames.append((card.title.text(), card.file.text(), card.signal.progress,
                                   card.signal.grab().toImage()))
                    if len(frames) == 2:
                        card.stop.click()

        def delayed(vol, mode, half, check):
            if vol.name.startswith("1"):
                for _ in range(100):
                    time.sleep(.01)
                    check()

        timer.timeout.connect(inspect)
        timer.start(85)
        with patch.object(DisplayPipeline, "prepare_clim", side_effect=delayed):
            w.restore_cleared()
        timer.stop()
        self.assertEqual(len(frames), 2)
        self.assertIn("2 / 3", frames[0][0])
        self.assertEqual(frames[0][1:3], ("1.npz", None))
        self.assertNotEqual(frames[0][-1], frames[1][-1])
        self.assertFalse(w.datasets)
        self.assertTrue(w._cleared)
        import threading
        sample = DisplayPipeline.base_sample
        def checked_sample(vol):
            self.assertNotEqual(threading.current_thread(), threading.main_thread())
            return sample(vol)
        with patch.object(DisplayPipeline, "base_sample", side_effect=checked_sample):
            w.restore_cleared()
        self.assertEqual(w.clim_combo.currentData(), "p99")
        self.assertEqual(len(w.datasets), 3)
        self.assertFalse(w._content_shown["right"])
        w.remove_dataset()
        self.assertTrue(w._content_shown["right"])

    def test_four_files_project_clear_and_session(self):
        w = self.w
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        data = np.arange(6*8*32, dtype="f4").reshape(6, 8, 32)
        paths = [str(root / f"{i}.npz") for i in range(4)]
        for i, path in enumerate(paths):
            np.savez(path, x=data+i)
        roles = ["shot", "recv", "time"]
        spec = dict(key="x", shape=list(data.shape), roles=roles,
                    scales=[.002, 12., 30.], remember=False)
        w._show_3d_on_open = True
        with patch.object(w, "_ensure_view3d") as init:
            w.open_selections(paths, [spec]*4)
            init.assert_not_called()
        self.assertTrue(w.section_grid.quad)
        w._on_active_changed(3)
        w._on_slice_index(2)
        wait(80)
        project = root / "四图.svfig"

        def check(d):
            d.sheet.shapes.button(3).click()
            self.assertEqual([i for i, _ in d.sheet.cells()], list(range(4)))
            self.assertEqual(len(d.line_style_editor.names), 4)
            figure_project.save(d, project)
            return 0

        with patch.object(ExportDialog, "exec", check):
            w.export_service.open_dialog()
        self.assertEqual(len(figure_project.parse(project)["sources"]), 4)
        w.capsule.grid_btn.click()
        w._toggle_content("trace")
        w._toggle_content("right")
        w.clear_data()
        w.section_grid.load_preferences({"mode": "2x2", "1x4": {"trace": True}})
        w.restore_cleared()
        self.assertTrue(w.section_grid.quad)
        self.assertEqual(w.section_grid.mode, "1x4")
        self.assertEqual(w.section_grid.rows[0].count(), 4)
        self.assertFalse(w._content_shown["trace"])
        self.assertTrue(w._content_shown["right"])
        self.assertEqual(w.active, 3)
        w.clear_data()
        with patch.object(w.export_service, "open_dialog"):
            w.open_path(str(project))
        self.assertTrue(w.section_grid.quad)
        self.assertEqual(w.datasets[3].pos["shot"], 2)
        w.clear_data()
        saved = session.Session([session.Entry(p, "x") for p in paths], 3,
                                {"shown": ["slice", "trace", "right"]})
        with patch("seisview.main_window._PERSIST_UI", True), \
                patch("seisview.loaders.get_axis_memory", return_value=roles):
            self.assertTrue(w.restore_last_session(saved))
        self.assertTrue(w.section_grid.quad)
        self.assertFalse(w._content_shown["right"])
        self.assertEqual(w.active, 3)
        with patch.object(w, "_error") as error:
            self.assertFalse(w._append_dataset(synthetic_volume(), "", "5"))
            error.assert_called_once()
        self.assertEqual(len(w.datasets), 4)
