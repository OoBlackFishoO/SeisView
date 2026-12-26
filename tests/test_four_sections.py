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
        self.assertTrue(w._content_shown["trace"])
        self.assertEqual(len(w._traces()[0]), 4)
        self.assertEqual(len(set(w.pipeline.clims)), 1)
        self.assertTrue(w.tools.source_buttons[3].isVisible())
        self.assertFalse(w.btn_add.isVisible())
        for split in [grid, *grid.rows]:
            a, b = split.sizes()
            self.assertLessEqual(abs(a-b), 2)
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

    def test_mixed_trace_and_compact_screen(self):
        w = self.w
        self.load(3)
        w._append_dataset(synthetic_volume(shape=(1, 1, 32)), "", "trace")
        self.assertFalse(w.section_grid.quad)
        self.assertFalse(w._content_shown["right"])
        self.assertEqual(sum(p.isVisible() for p in w.panels), 3)
        self.assertEqual(len(w._traces()[0]), 4)
        w.remove_dataset()
        with patch.object(w.section_grid, "compact", return_value=True):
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
        w.clear_data()
        w.restore_cleared()
        self.assertTrue(w.section_grid.quad)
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
