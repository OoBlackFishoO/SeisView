"""Regression coverage for data fidelity and the inspection workspace."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from scipy.io import savemat
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from golden_utils import ensure_app, make_window
from seisview import export, loaders
from seisview.models import Dataset, refresh_names
from seisview.quality import DifferencePanel, difference, mismatch, window_stats
from seisview.safe_write import staged
from seisview.volume import SeisVolume


class FileSafety(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.cube = np.arange(3 * 4 * 32, dtype="f4").reshape(3, 4, 32)

    def test_failed_or_cancelled_export_keeps_existing_file(self):
        for fmt, kw in [("sgy", dict(dt_us=66000)), ("npy", dict(cancel=lambda: True))]:
            path = self.folder / f"old.{fmt}"
            path.write_bytes(b"previous result")
            with self.assertRaises(export.ExportError):
                export.export(path, self.cube, fmt, **kw)
            self.assertEqual(path.read_bytes(), b"previous result")

    def test_staged_pair_rollback_on_second_replace(self):
        script = self.folder / "plot.png"
        mat = self.folder / "plot.svg"
        for p in (script, mat):
            p.write_text("old")
        real = os.replace

        def fail(src, dst):
            if dst == mat:
                raise OSError("disk full")
            real(src, dst)

        with patch("seisview.safe_write.os.replace", fail), self.assertRaises(OSError):
            with staged(script, mat) as paths:
                for p in paths:
                    p.write_text("new")
        self.assertEqual([p.read_text() for p in (script, mat)], ["old", "old"])
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_missing_first_or_middle_trace_preserves_grid(self):
        for i in (0, 1):
            path = self.folder / f"missing{i}.su"
            export.export(path, self.cube, "su")
            data = path.read_bytes()
            size = 240 + 4 * 32
            path.write_bytes(data[:size*i] + data[size*(i+1):])
            cube = loaders.load_array(path, "seismic")
            expected = self.cube.copy()
            expected[0, i, :] = np.nan
            np.testing.assert_equal(cube, expected)
            self.assertIn("缺道", loaders.load_meta(path, "seismic")["meta"]["summary"])

    def test_mat_directory_and_replaced_file(self):
        path = self.folder / "a.mat"
        savemat(path, {"v": np.ones((3, 4))}, format="4")
        with patch("scipy.io.loadmat", side_effect=AssertionError):
            self.assertEqual(loaders.list_variables(path)[0].shape, (3, 4))
        self.assertEqual(loaders.load_array(path, "v")[0, 0], 1)
        savemat(path, {"v": np.full((3, 4), 9.)}, format="4")
        os.utime(path, (1234567890, 1234567890))
        self.assertEqual(loaders.load_array(path, "v")[0, 0], 9)

    def test_shot_interval_beyond_probe(self):
        path = self.folder / "many.sgy"
        export.export(path, np.ones((3, 160, 32), "f4"), "sgy", ds=25)
        self.assertEqual(loaders.load_meta(path, "seismic")["ds"], 25)

    def test_display_names_skip_identical_parent_directories(self):
        vol = SeisVolume("original", np.zeros((1, 3, 6)))
        a = Dataset(vol, "D:/CPU/output/result.mat", "shot")
        b = Dataset(vol, "D:/GPU/output/result.mat", "shot")
        c = Dataset(vol, b.path, "denoised")
        refresh_names([a, b])
        self.assertEqual([a.display_name, b.display_name], ["CPU / result.mat", "GPU / result.mat"])
        refresh_names([a, b, c])
        self.assertEqual(b.display_name, "GPU / result.mat · shot")
        self.assertEqual(c.display_name, "GPU / result.mat · denoised")
        refresh_names([b, c])
        self.assertEqual(c.display_name, "denoised")
        self.assertEqual(b.display_name, "shot")
        b.alias = "原始"
        self.assertEqual(b.display_name, "原始")
        self.assertIn("D:/GPU/output/result.mat", b.hint)
        self.assertEqual(vol.name, "original")

    def test_difference_skips_missing_and_checks_scales(self):
        a = Dataset(SeisVolume("A", self.cube))
        b = Dataset(SeisVolume("B", self.cube + 2))
        b.vol.data[1, 0, 0] = np.nan
        x, y, d = difference(a, b)
        self.assertTrue(np.isnan(d[0, 0]))
        self.assertIn("127 / 128", window_stats(d, ((0, 4), (0, 32))))
        self.assertIn("RMS 2", window_stats(d, ((0, 4), (0, 32))))
        np.testing.assert_equal(-d, difference(b, a)[2])
        b.vol.dt *= 2
        self.assertIn("dt", mismatch(a, b))
        with self.assertRaises(ValueError):
            difference(a, b)


class WorkspaceChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.win = make_window()
        self.win._view3d_failed = True
        self.addCleanup(self.win.close)

    def _compare_three(self):
        w = self.win
        for i, value in enumerate((1, 3, 8)):
            key = chr(65+i)
            vol = SeisVolume(key, np.full((1, 64, 128), value, dtype="f4"))
            (w._append_dataset if i else w._install_primary)(vol, "", key)
        self.assertEqual(w.render_slots(), (0, 1, 2))
        dlg = DifferencePanel(w, w.render_slots())
        self.addCleanup(dlg.close)
        dlg.show()
        QtTest.QTest.qWait(100)
        return dlg

    def test_pair_switch_preserves_window_and_excludes_invalid_pairs(self):
        dlg = self._compare_three()
        np.testing.assert_equal(dlg.delta, 2)
        dlg.views[2].setRange(xRange=(5, 21), yRange=(20, 80), padding=0)
        for index, expected in ((1, 7), (2, 5)):
            dlg.minuend.setCurrentIndex(2)
            dlg.reference.setCurrentIndex(index-1)
            np.testing.assert_equal(dlg.delta, expected)
            self.assertIn(f"RMS {expected}", dlg.stats.text())
            self.assertIn("960 / 960", dlg.stats.text())
            for view in dlg.views:
                np.testing.assert_allclose(view.viewRange(), [[5, 21], [20, 80]])
        self.win.datasets[1].vol.dt *= 2
        dlg.reference.setCurrentIndex(0)
        dlg.minuend.setCurrentIndex(1)
        self.assertIsNone(dlg.delta)
        self.assertFalse(dlg.stats.text())
        self.assertIn("dt", dlg.reason.text())
        self.assertTrue(dlg.align.isHidden())
        self.win.datasets[0].path = "test.npy"
        dlg.minuend.setCurrentIndex(2)
        self.assertTrue(dlg.align.isHidden())
        self.assertTrue(dlg.alignment_note.isVisible())
        np.testing.assert_equal(dlg.delta, 7)
        dlg.reset()
        for view in dlg.views:
            np.testing.assert_allclose(view.viewRange(), [[0, 64], [0, 128]])

    def test_difference_requires_explicit_index_comparison_for_shifted_origins(self):
        dlg = self._compare_three()
        a, b, c = self.win.datasets
        a.vol.meta["delay_ms"], b.vol.meta["delay_ms"], c.vol.meta["delay_ms"] = 100, 0, 20
        dlg._select()
        self.assertIsNone(dlg.delta)
        self.assertIn("起始时间", dlg.reason.text())
        dlg.index_button.click()
        np.testing.assert_equal(dlg.delta, 2)
        dlg.minuend.setCurrentIndex(2)
        self.assertIsNone(dlg.delta)
        c.vol.dt *= 2
        dlg._select()
        self.assertTrue(dlg.index_button.isHidden())
        self.assertIsNone(dlg.delta)

    def test_slice_alignment_changes_only_selected_pair(self):
        w = self.win
        dlg = self._compare_three()
        w.chk_sync.setChecked(False)
        a, b, c = w.datasets
        a.mode = b.mode = "recv"
        a.pos["recv"] = 4
        b.pos["recv"] = 10
        before = c.mode, dict(c.pos)
        dlg.sync()
        self.assertTrue(dlg.align.isVisible())
        self.assertIsNone(dlg.delta)
        dlg.align.click()
        self.assertEqual(b.pos["recv"], 4)
        self.assertEqual((c.mode, c.pos), before)
        self.assertFalse(w.chk_sync.isChecked())
        np.testing.assert_equal(dlg.delta, 2)
        b.vol.meta["geometry_known"] = False
        dlg.sync()
        self.assertTrue(dlg.align.isHidden())
        self.assertIsNone(dlg.delta)

    def test_wheel_then_left_drag_links_all_three_plots(self):
        dlg = self._compare_three()
        viewport = dlg.plots[1].viewport()
        pos = viewport.rect().center()
        event = QtGui.QWheelEvent(
            QtCore.QPointF(pos), QtCore.QPointF(viewport.mapToGlobal(pos)),
            QtCore.QPoint(), QtCore.QPoint(0, 360), QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.KeyboardModifier.NoModifier, QtCore.Qt.ScrollPhase.ScrollUpdate, False)
        self.app.sendEvent(viewport, event)
        before = np.array(dlg.views[0].viewRange())
        self.assertLess(np.diff(before[0]).item(), 64)
        viewport = dlg.plots[2].viewport()
        pos = viewport.rect().center()
        left = QtCore.Qt.MouseButton.LeftButton
        QtTest.QTest.mousePress(viewport, left, pos=pos)
        for distance in (12, 25, 40):
            QtTest.QTest.mouseMove(viewport, pos+QtCore.QPoint(distance, 10), 15)
        QtTest.QTest.mouseRelease(viewport, left, pos=pos+QtCore.QPoint(40, 10))
        QtTest.QTest.qWait(140)
        after = np.array(dlg.views[0].viewRange())
        self.assertLess(after[0, 0], before[0, 0])
        np.testing.assert_allclose(np.diff(after), np.diff(before))
        for view in dlg.views[1:]:
            np.testing.assert_allclose(view.viewRange(), after)
        self.assertEqual(dlg.stats.text(), window_stats(dlg.delta, after))
        QtTest.QTest.mouseClick(viewport, left, pos=pos)
        QtTest.QTest.mouseDClick(viewport, left, pos=pos)
        QtTest.QTest.mouseRelease(viewport, left, pos=pos)
        QtTest.QTest.qWait(120)
        for view in dlg.views:
            np.testing.assert_allclose(view.viewRange(), [[0, 64], [0, 128]])

    def test_difference_uses_source_numbers_when_trace_is_in_the_middle(self):
        w = self.win
        for i, count in enumerate((4, 1, 4)):
            key = str(i+1)
            vol = SeisVolume(key, np.full((1, count, 32), i, dtype="f4"))
            (w._append_dataset if i else w._install_primary)(vol, "", key)
        self.assertEqual(w.render_slots(), (0, 2))
        dlg = DifferencePanel(w, w.render_slots())
        self.addCleanup(dlg.close)
        self.assertTrue(dlg.reference.isHidden())
        self.assertIn("数据 3 − 数据 1", dlg.labels[2].full_text())
        np.testing.assert_equal(dlg.delta, 2)

    def test_layout_settings_leave_current_panels_alone(self):
        from seisview.widgets import SplitDefaultsDialog
        w = self.win
        self.assertFalse(hasattr(w, "btn_layout"))
        self.assertTrue(w.slice_empty.isAncestorOf(w.btn_sample))
        self.assertTrue(w.btn_clear.isHidden())
        w._install_primary(SeisVolume("v", np.zeros((1, 8, 32))), "", "v")
        self.assertFalse(w.btn_export.isHidden())
        current = tuple(w._pair_order)
        dlg = SplitDefaultsDialog(w.layout_default_groups(), parent=w)
        self.addCleanup(dlg.close)
        target = next(t for _, key, order, t in dlg._thumbs if key == "ST" and order[0] == "trace")
        target.click()
        w.apply_layout_defaults(dlg.choices())
        self.assertEqual(tuple(w._pair_order), current)
        self.assertFalse(w._show_3d_on_open)
        w.reset_panel_layout()
        self.assertEqual(tuple(w._pair_order), ("trace", "slice"))
        w.clear_data()
        self.assertTrue(w.btn_export.isHidden())

    def test_decimation_mapping_and_active_scale(self):
        w = self.win
        a = SeisVolume("A", np.zeros((1, 4097, 32), "f4"), dt=.002)
        b = SeisVolume("B", np.ones_like(a.data), dt=.004)
        w._install_primary(a, "", "A")
        w._append_dataset(b, "", "B")
        v = w.panels[0].view
        self.assertLess(v.slice_shape()[1], a.nr)
        for i in (0, 1, 3072, 4096):
            self.assertEqual(v._to_cell(QtCore.QPointF(i*a.dx, 31*a.dt)), (i, 31))
        w.chk_sync.setChecked(False)
        w.spin_dx.setValue(7)
        w._apply_scales()
        self.assertEqual((a.dt, b.dt, a.dx, b.dx), (.002, .004, 12.5, 7))
        w._on_pick(0, 3072, 2)
        self.assertEqual(w._stats["max"], 0)
        self.assertEqual(w._traces()[1][0], 0)
        self.assertEqual(w._traces()[2][1], 3072)
        times = [t[-1] for t, *_ in w._traces()[0]]
        np.testing.assert_allclose(times, [.062, .124])

    def test_trace_then_section_and_curve_reuse(self):
        w = self.win
        w._install_primary(SeisVolume("t", np.ones((1, 1, 32))), "", "t")
        w._append_dataset(SeisVolume("a", np.ones((1, 4, 32))), "", "a")
        self.assertTrue(w._content_shown["slice"])
        self.assertEqual(w.render_slots(), (1,))
        w.wave_mode._group.button(1).click()
        v = w.panels[1].view
        first = v._wiggles[0]
        w._refresh_all()
        self.assertIs(v._wiggles[0], first)
        self.assertEqual(len(v._wiggles), 1)
        self.assertTrue(np.isnan(first.xData[32]))

    def test_session_roundtrip_of_trace_and_settings(self):
        w = self.win
        with tempfile.TemporaryDirectory() as folder, patch("seisview.main_window._PERSIST_UI", True):
            w._settings = QtCore.QSettings(str(Path(folder) / "settings.ini"), QtCore.QSettings.Format.IniFormat)
            path = Path(folder) / "t.npz"
            np.savez(path, t=np.arange(32))
            w._import_paths([str(path)])
            w.spin_dt.setValue(.003)
            w._apply_scales()
            w.chk_sync.setChecked(False)
            w.chk_norm.setChecked(True)
            w._remember_session()
            saved = w._settings.value("session/last")
            w.clear_data()
            w._settings.setValue("session/last", saved)
            self.assertTrue(w.restore_last_session())
            self.assertEqual(w.vol.dt, .003)
            self.assertFalse(w.chk_sync.isChecked())
            self.assertTrue(w.chk_norm.isChecked())
            self.assertIn("t.npz", w.file_label.text())
            self.assertEqual(w.table.current_info().key, "t")
        w._settings = QtCore.QSettings()

    def test_export_stops_timer_before_open_and_cancel_restores(self):
        w = self.win
        w._install_primary(SeisVolume("a", np.ones((8, 4, 32))), "", "a")
        captured = []

        def cancel(dialog):
            captured.append((w._timer.isActive(), dialog._entries[0]["pos"] is w.pos))
            return QtWidgets.QDialog.DialogCode.Rejected

        w._toggle_play()
        with patch("seisview.export_service.ExportDialog.exec", cancel):
            w.export_volume()
        self.assertEqual(captured, [(False, False)])
        self.assertTrue(w._timer.isActive())

    def test_batch_targets_exclude_trace_and_protect_inputs(self):
        from seisview.widgets import ExportDialog
        w = self.win
        w._install_primary(SeisVolume("A", np.ones((1, 4, 32))), "", "a")
        w._append_dataset(SeisVolume("B", np.ones((1, 4, 32))), "", "b")
        w._append_dataset(SeisVolume("T", np.ones((1, 1, 32))), "", "t")
        with tempfile.TemporaryDirectory() as folder:
            dlg = ExportDialog([dict(label=d.key, vol=d.vol, pos=d.pos) for d in w.datasets],
                               2, folder, "abc", line_styles=w.line_styles, parent=w)
            dlg.content_ctl.set_value("slice_image")
            dlg._on_content()
            dlg.combo_scope.setCurrentIndex(1)
            dlg.combo_fmt.setCurrentIndex(dlg.combo_fmt.findData("svg"))
            dlg.path_edit.setText(str(Path(folder) / "check.svg"))
            dlg.output_paths = lambda: w.export_service.output_paths(dlg)
            paths = list(dlg.output_paths())
            self.assertEqual([p.name for p in paths],
                             ["check_d1.svg", "check_d2.svg"])
            dlg.source_paths = [str(paths[-1])]
            self.assertFalse(dlg._confirm())
            dlg.close()

    def test_follow_system_owns_one_connection_and_releases_it_once(self):
        from seisview import style
        w = self.win
        original = w._theme_key
        try:
            w._theme_key = style.SYSTEM_KEY
            w._sync_color_scheme_hook()
            connection = w._scheme_hook
            self.assertTrue(connection)
            w._sync_color_scheme_hook()
            self.assertIs(w._scheme_hook, connection)
            w._theme_key = "paper"
            w._sync_color_scheme_hook()
            self.assertIsNone(w._scheme_hook)
            self.assertFalse(connection)
            w._sync_color_scheme_hook()
        finally:
            w._theme_key = original
            w._sync_color_scheme_hook()

    def test_sample_table_uses_theme_for_both_rows_and_selection(self):
        from seisview import style
        from seisview.widgets import ArrayViewDialog

        self.addCleanup(self.win.apply_theme_key, style.current_theme())
        for theme in ("deepblue", "paper"):
            self.win.apply_theme_key(theme)
            dialog = ArrayViewDialog("test", np.arange(50), self.win)
            try:
                dialog.show()
                table = dialog.table
                table.selectRow(2)
                QtTest.QTest.qWait(50)
                image = table.viewport().grab().toImage()
                for row, expected in enumerate((style.PANEL, style.TABLE_ALT, style.ACCENT_DIM)):
                    y = table.rowViewportPosition(row) + table.rowHeight(row)//2
                    scale = image.devicePixelRatio()
                    actual = image.pixelColor(round((table.viewport().width()-15)*scale), round(y*scale))
                    self.assertEqual(actual.name(), expected.lower(), (theme, row))
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_virtual_values_and_selection(self):
        from seisview.widgets import ArrayViewDialog
        dialog = ArrayViewDialog("t", np.arange(50010), self.win)
        table = dialog.table
        self.assertEqual(table.model().rowCount(), 50010)
        table.selectRow(50008)
        with patch.object(QtWidgets.QApplication, "clipboard") as cb:
            dialog._copy_selection()
            cb.return_value.setText.assert_called_once_with("50008")
        dialog.close()

    def test_sidebar_progressive_controls_and_display_flags(self):
        from seisview.workbench import apply_display, display_state

        w = self.win
        w._install_primary(SeisVolume("a", np.ones((4, 8, 32))), "", "a")
        self.assertTrue(w.cmap_combo.isVisible() and w.slice_slider.editor.isVisible())
        self.assertFalse(w.spin_dt.isVisible() or w.clim_combo.isVisible())
        w.btn_scales.click()
        w.btn_render.click()
        self.assertTrue(w.spin_dt.isVisible() and w.clim_combo.isVisible())
        self.assertFalse(w.spin_manual.isVisible() or w.combo_agc.isVisible())
        w.clim_combo.setCurrentIndex(w.clim_combo.findData("manual"))
        self.assertTrue(w.spin_manual.isVisible())
        w.chk_agc.click()
        self.assertFalse(w.spin_manual.isVisible() or w.clim_combo.isVisible())
        self.assertTrue(w.combo_agc.isVisible())
        w._on_mode("time")
        self.assertTrue(w.spin_manual.isVisible())
        self.assertFalse(w.combo_agc.isVisible())
        w._on_mode("shot")
        self.assertTrue(w.combo_agc.isVisible())
        w.cards["wave"].set_expanded(True, animate=False)
        self.assertFalse(w.gain.isVisible())
        w.wave_mode._group.button(2).click()
        self.assertTrue(w.gain.isVisible())
        state = display_state(w)
        self.assertTrue(state["chk_wiggle"] and state["chk_pure"])
        w.wave_mode._group.button(0).click()
        self.assertFalse(w.gain.isVisible())
        apply_display(w, state)
        self.assertEqual(w.wave_mode.value(), "pure")
        self.assertTrue(w.gain.isVisible())

    def test_transport_speed_and_loop_follow_play_without_sidebar(self):
        w = self.win
        w._install_primary(SeisVolume("a", np.ones((7, 8, 32))), "", "a")
        w._set_region_visible("left", False, animate=False)
        w.resize(860, 630)
        QtTest.QTest.qWait(60)
        row = w.tools.layout()
        self.assertEqual(row.indexOf(w.speed_combo), row.indexOf(w.btn_play) + 1)
        self.assertTrue(w.speed_combo.isVisible() and w.chk_loop.isVisible())
        self.assertGreaterEqual(w.playhead.width(), 84)
        w.btn_play.click()
        for i, ms in enumerate((150, 70, 35, 16)):
            w.speed_combo.setCurrentIndex(i)
            self.assertTrue(w._timer.isActive())
            self.assertEqual(w._timer.interval(), ms)
        w._on_slice_index(6)
        w._tick()
        self.assertEqual(w.pos["shot"], 0)
        w.chk_loop.click()
        w._on_slice_index(6)
        w._tick()
        self.assertFalse(w._timer.isActive())
        self.assertEqual(w.pos["shot"], 6)

    def test_sync_playback_advances_past_shorter_active_source(self):
        w = self.win
        w._install_primary(SeisVolume("a", np.ones((7, 8, 32))), "", "a")
        w._append_dataset(SeisVolume("b", np.ones((3, 8, 32))), "", "b")
        w._on_active_changed(1)
        w._on_slice_index(2)
        w._tick()
        w._tick()
        self.assertEqual([d.pos["shot"] for d in w.datasets], [4, 2])
        self.assertEqual(w.playhead.position(), 4)
        self.assertEqual(w.slice_slider.editor.value(), 4)
        w.cards["compare"].set_expanded(True, animate=False)
        self.assertFalse(w.dataset_combo.isVisible())
        w.cards["data"].set_expanded(False, animate=False)
        self.assertTrue(w.dataset_combo.isVisible())
        w.chk_sync.click()
        self.assertEqual(w.playhead.position(), 2)

    def test_trace_only_hides_section_tools_until_section_added(self):
        w = self.win
        w._install_primary(SeisVolume("t", np.ones((1, 1, 32))), "", "t")
        self.assertFalse(w.cards["cut"].isVisible() or w.rail_btns["density"].isVisible())
        self.assertFalse(w.speed_combo.isVisible())
        w._append_dataset(SeisVolume("a", np.ones((3, 8, 32))), "", "a")
        self.assertTrue(w.cards["cut"].isVisible() and w.cards["density"].isVisible())
        self.assertTrue(w.speed_combo.isVisible() and w.btn_play.isEnabled())
        self.assertTrue(w.sidebar_settings.isVisible())
        self.assertFalse(w.rail.isVisible())
        w._set_region_visible("left", False, animate=False)
        self.assertTrue(w.rail_btns["density"].isVisible())
        w.rail_btns["density"].click()
        QtTest.QTest.qWait(500)
        self.assertTrue(w.cards["density"].isVisible())
        self.assertFalse(w.rail.isVisible())

    def test_difference_limits_full_section_drag_and_reset(self):
        w = self.win
        data = np.linspace(-2., 1., 2048, dtype="f4").reshape(1, 32, 64)
        data[0, 0, 0] = np.nan
        w._install_primary(SeisVolume("a", np.full_like(data, 5)), "", "a")
        w._append_dataset(SeisVolume("b", 5 + data), "", "b")
        w.open_analysis()
        d = w._analysis
        d.diff_tab.click()
        p = d.difference
        self.app.processEvents()
        originals = [im.image.copy() for im in p.images[:2]]
        for index, q in ((1, 100), (2, 99), (3, 95)):
            p.preset.setCurrentIndex(index)
            self.assertAlmostEqual(p.bar.value, np.nanpercentile(abs(p.delta), q), places=6)
        value = p.bar.value
        p.views[0].scaleBy((.5, .5))
        p._update_stats()
        self.assertEqual(p.bar.value, value)
        center = p.bar.rect().center()
        QtTest.QTest.mousePress(p.bar, QtCore.Qt.LeftButton, pos=center)
        target = center - QtCore.QPoint(0, 90)
        QtTest.QTest.mouseMove(p.bar, target)
        QtTest.QTest.mouseRelease(p.bar, QtCore.Qt.LeftButton, pos=target)
        QtTest.QTest.qWait(60)
        self.assertAlmostEqual(p.bar.value, value/2)
        self.assertEqual(p.preset.currentText(), "自定义")
        for im, original in zip(p.images, originals):
            np.testing.assert_array_equal(im.image, original)
        QtTest.QTest.mouseDClick(p.bar, QtCore.Qt.LeftButton, pos=center)
        self.assertEqual(p.bar.value, p.peak)
        self.assertEqual(p.preset.currentIndex(), 0)
        p.limit.setText("1.5e-3")
        p.limit.editingFinished.emit()
        self.assertEqual(p.bar.value, .0015)
        w.tools.set_alias(1, "处理后")
        self.assertIn("处理后", p.heading.full_text())
        self.assertEqual(p.bar.value, .0015)
        self.assertIn("处理后", d.source.itemText(1))
        p.limit.setText("nan")
        p.limit.editingFinished.emit()
        self.assertEqual(p.bar.value, p.peak)

    def test_difference_in_analysis_and_retired_bookmarks(self):
        w = self.win
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        w._settings = QtCore.QSettings(str(Path(tmp.name)/"check.ini"), QtCore.QSettings.IniFormat)
        w._settings.setValue("inspection/bookmarks", "legacy")
        w._install_primary(SeisVolume("a", np.ones((7, 8, 32))), "", "a")
        w.open_analysis()
        d = w._analysis
        self.assertFalse(d.diff_tab.isEnabled())
        self.assertFalse(hasattr(w.tools, "bookmarks") or hasattr(w.tools, "diff"))
        w._append_dataset(SeisVolume("b", 3*np.ones((7, 8, 32))), "", "b")
        self.assertTrue(d.diff_tab.isEnabled())
        d.diff_tab.click()
        panel = d.difference
        self.assertTrue(panel.isVisible() and not d.source.isVisible())
        np.testing.assert_equal(panel.delta, 2)
        panel.swap.click()
        np.testing.assert_equal(panel.delta, -2)
        self.assertIn("数据 1 − 数据 2", panel.labels[2].full_text())
        orig = panel.images[0].image.copy()
        before = panel.images[2].image.copy()
        panel.limit.setText("1")
        panel.limit.editingFinished.emit()
        np.testing.assert_array_equal(orig, panel.images[0].image)
        self.assertFalse(np.array_equal(before, panel.images[2].image))
        panel.limit.clear()
        np.testing.assert_array_equal(before, panel.images[2].image)
        w._on_slice_index(5)
        self.assertIn("5", panel.scale.text())
        d.pages.button(0).click()
        self.assertTrue(d.source.isVisible() and d.index.isVisible())
        d.diff_tab.click()
        w.dataset_service.remove_dataset(1)
        self.assertTrue(d.diff_tab.isHidden())
        self.assertTrue(d.source.isHidden())
        self.assertTrue(d.single_name.isVisible())
        self.assertEqual(d.single_name.full_text(), w.datasets[0].display_name)
        self.assertEqual(w._settings.value("inspection/bookmarks"), "legacy")
