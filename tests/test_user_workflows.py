"""User workflows involving calibration, incomplete workspaces and exports."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import analysis, analysis_export, calibration, export, loaders, session
from seisview.analysis_dialog import FK, MEASURE, TIME_FREQ
from seisview.analysis_preview import PngPreview


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        w = self.w = make_window()
        w._settings = QtCore.QSettings(str(self.folder / "isolated.ini"), QtCore.QSettings.IniFormat)
        w._view3d_failed = True
        self.addCleanup(self.finish)

    def finish(self):
        w = self.w
        if w.datasets:
            w.clear_data()
        w.close()
        w.deleteLater()
        QtTest.QTest.qWait(35)

    def inspector(self):
        self.w.open_analysis()
        d = self.w._analysis
        wait_until(d.result_current)
        return d

    def load_sections(self, times=(None,)*4):
        w = self.w
        for i, dt in enumerate(times):
            v = synthetic_volume((9, 24, 160), seed=i+1, name=chr(65+i), with_bad=False)
            if dt:
                v.dt = dt
                v.meta.update(header_scales=(dt, None, None), ordered_traces=True)
            calibration.describe(v)
            w.dataset_service.append_dataset(v, "", v.name)
        w._on_mode("shot")
        QtTest.QTest.qWait(440)

    def test_reorder_respects_local_spectrum_measurements_and_difference(self):
        self.load_sections()
        w, d = self.w, self.inspector()
        d.kinds.button(FK).click()
        d.source.setCurrentIndex(0)
        d.select_region((2, 19, 12, 104))
        d.index.setValue(6)
        wait_until(d.result_current)
        first = d._spectra[1][0]
        w._swap_panel_order(w.panels[0], w.panels[3])
        wait_until(d.result_current)
        self.assertEqual((d.source.currentIndex(), d.index.value()), (3, 6))
        self.assertEqual(d.selection, (2, 19, 12, 104))
        self.assertIs(d._spectra[1][d._spectra[0][4].index(3)], first)
        d.pages.button(1).click()
        d.methods.button(MEASURE).click()
        d.index.setValue(2)
        QtTest.QTest.qWait(130)
        d.pick((3, 10))
        d.pick((11, 28))
        points = list(d.points)
        self.assertEqual(len(points), 2)
        w._swap_panel_order(w.panels[1], w.panels[2])
        QtTest.QTest.qWait(120)
        self.assertEqual(d.index.value(), 2)
        self.assertEqual(list(d.points), points)
        d.diff_tab.click()
        d.difference.minuend.setCurrentIndex(3)
        d.difference.reference.setCurrentIndex(2)
        d.index.setValue(1)
        wait_until(d.result_current)
        delta = d.difference.delta
        before = [w.datasets[i].key for i in d.difference.indices]
        w._swap_panel_order(w.panels[0], w.panels[2])
        wait_until(d.result_current)
        self.assertEqual(before, [w.datasets[i].key for i in d.difference.indices])
        self.assertIs(d.difference.delta, delta)
        self.assertEqual(d.index.value(), 1)

    def test_parked_correlation_keeps_target_and_trace(self):
        self.load_sections()
        w, d = self.w, self.inspector()
        d.correlation_tab.click()
        wait_until(d.result_current)
        p = d.wavefield
        a, b = d.source.currentIndex(), p.target.currentData()
        trace, result = p.pair_view.selected_channel, p.result
        d.park()
        QtTest.QTest.qWait(250)
        w._swap_panel_order(w.panels[a], w.panels[b])
        w.open_analysis()
        wait_until(d.result_current)
        self.assertEqual((d.source.currentIndex(), p.target.currentData()), (b, a))
        self.assertIn(f"数据 {b+1} → {a+1}", p.last_frame)
        self.assertEqual(p.pair_view.selected_channel, trace)
        self.assertIs(p.result, result)

    def test_conflicting_headers_and_undo_are_independent_of_order(self):
        self.load_sections((.002, .004, None))
        w = self.w
        self.assertIsNone(calibration.step(w.vol, "time"))
        w._swap_panel_order(w.panels[0], w.panels[1])
        self.assertIsNone(calibration.step(w.vol, "time"))
        w.spin_ds.stepUp()
        before = sorted(calibration.snapshot(d.vol for d in w.datasets))
        self.assertIsNone(calibration.step(w.vol, "time"))
        w._on_active_changed(0)
        with patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes):
            w.apply_all_scales.click()
        self.assertTrue(all(ds.vol.dt == .004 for ds in w.datasets))
        w._swap_panel_order(w.panels[0], w.panels[2])
        w.undo_scales.click()
        self.assertEqual(before, sorted(calibration.snapshot(d.vol for d in w.datasets)))

    def test_per_axis_settings_index_and_presets(self):
        from seisview.preferences import PreferencesDialog
        self.load_sections((.004, None))
        w = self.w
        self.assertEqual(calibration.axes(w.vol, "shot"), (None, .004))

        def change(mode, save=True):
            def edit(dialog):
                box = dialog.coordinate_mode
                box.setCurrentIndex(box.findData(mode))
                for spin, x in zip(dialog.presets, (2., 15., 30.)):
                    spin.setValue(x)
                return dialog.DialogCode.Accepted if save else dialog.DialogCode.Rejected
            with patch("seisview.sidebar._PERSIST_UI", True), patch.object(PreferencesDialog, "exec", edit):
                w.open_preferences()

        change("physical", False)
        self.assertEqual(w.coordinates.mode, "auto")
        change("physical")
        self.assertEqual(calibration.Coordinates.read(w._settings),
                         calibration.Coordinates("physical", (.002, 15., 30.)))
        self.assertEqual(calibration.origins(w.vol), ("shared", "preset", "preset"))
        self.assertEqual(calibration.axes(w.vol, "shot"), (15., .004))
        self.assertEqual(calibration.axes(w.vol, "time"), (15., 30.))
        from seisview import analysis_png
        d = self.inspector()
        d.kinds.button(FK).click()
        wait_until(d.result_current)
        self.assertEqual(analysis_export.matrix(d)[1]["scale_sources"]["dx"], "preset")
        self.assertIn("道距 15 m（预设）", analysis_png._metadata(d.vol, d.mode, 0)[0])
        change("index")
        self.assertEqual(calibration.axes(w.vol, "shot"), (None, None))
        wait_until(d.result_current)
        self.assertEqual(analysis_export.matrix(d)[1]["frequency_unit"], "周/采样")
        change("auto")
        self.assertEqual(calibration.axes(w.vol, "shot"), (None, .004))
        self.assertEqual(calibration.origins(w.datasets[0].vol)[0], "file")

    def test_partial_spacing_in_measurement_and_fk_export(self):
        self.load_sections((None,))
        w, d = self.w, self.inspector()
        d.kinds.button(FK).click()

        def units():
            wait_until(d.result_current)
            _, info = analysis_export.matrix(d)
            return info["frequency_unit"], info["x_unit"]

        self.assertEqual(units(), ("周/采样", "周/道"))
        w.spin_dx.setValue(10.)
        w.spin_dx.editingFinished.emit()
        self.assertEqual(units(), ("周/采样", "1/m"))
        values = analysis.measure(w.vol, "shot", (1, 1), (10, 51))
        self.assertEqual(values["水平距离"], "90 m")
        self.assertNotIn("时间差", values)
        self.assertNotIn("视速度", values)
        w.spin_dt.setValue(.002)
        w.spin_dt.editingFinished.emit()
        self.assertEqual(units(), ("Hz", "1/m"))
        self.assertEqual(analysis.measure(w.vol, "shot", (1, 1), (10, 51))["视速度"], "900 m/s")

    def test_manual_override_reverts_to_live_preset_for_same_shape_peers(self):
        w = self.w
        w.coordinates = calibration.Coordinates("physical", (.004, 10., 10.))
        self.load_sections((None, None))
        volumes = [ds.vol for ds in w.datasets]
        self.assertTrue(all(calibration.origins(v) == ("preset",)*3 for v in volumes))
        w.spin_dt.setValue(.003)
        w._apply_scales()
        self.assertEqual(calibration.origins(w.vol)[0], "manual")
        self.assertEqual(w.scale_actions[0].text(), "手动")
        self.assertFalse(w.scale_actions[0].icon().isNull())
        self.assertNotIn("混合", w.btn_scales.text())
        self.assertEqual(calibration.origins(volumes[1-w.active])[0], "shared")
        w.scale_actions[0].click()
        self.assertTrue(w.scale_actions[0].icon().isNull())
        for v in volumes:
            self.assertEqual(calibration.origins(v), ("preset",)*3)
            self.assertEqual(v.dt, .004)
        w.apply_all_scales.click()
        calibration.share_missing(volumes, calibration.Coordinates("physical", (.002, 20., 30.)))
        for v in volumes:
            self.assertEqual(calibration.values(v), (.002, 20., 30.))

    def test_pending_scale_never_overrides_a_file_and_manual_reset_is_per_axis(self):
        w = self.w
        a = synthetic_volume((3, 16, 128))
        b = synthetic_volume((5, 16, 128))
        a.dt = .004
        a.meta.update(header_scales=(.004, None, None), ordered_traces=True)
        for v in (a, b):
            calibration.describe(v)
            w._append_dataset(v, "", v.name)
        w._on_active_changed(1)
        self.assertFalse(w.apply_all_scales.isEnabled())
        w.copy_scales(1, [0])
        self.assertEqual(a.dt, .004)
        w.spin_dx.setValue(16.)
        w._apply_scales()
        self.assertTrue(w.apply_all_scales.isEnabled())
        w.apply_all_scales.click()
        self.assertEqual((a.dt, a.dx), (.004, 16.))
        self.assertEqual(calibration.origins(a)[0], "file")
        w.scale_actions[1].click()
        self.assertIsNone(calibration.step(b, "recv"))
        self.assertEqual(a.dx, 16.)

    def test_auto_reset_unlinks_only_the_matching_axis(self):
        w = self.w
        self.load_sections((None, None))
        w.spin_dt.setValue(.004)
        w.spin_dx.setValue(13.)
        w._apply_scales()
        self.assertTrue(w.scale_actions[0].isEnabled())
        w.scale_actions[0].click()
        for ds in w.datasets:
            self.assertIsNone(calibration.step(ds.vol, "time"))
            self.assertEqual(ds.vol.dx, 13.)

    def test_batch_sharing_preserves_preset_origin(self):
        from seisview.batch_import import BatchImport
        self.w.coordinates = calibration.Coordinates("physical", (.004, 10., 10.))
        paths = [str(self.folder / name) for name in ("a.npz", "b.npz")]
        for path in paths:
            np.savez(path, data=np.zeros((3, 16, 128), dtype="f"))
        batch = BatchImport(self.w, [(p, loaders.list_variables(p)) for p in paths])
        self.addCleanup(batch.close)
        batch.share.click()
        self.assertEqual([s.scale_sources for s in batch.selections()], [("preset",)*3]*2)

    def test_shared_import_without_confirming_reference_scales(self):
        from seisview.batch_import import BatchImport, Selection
        w = self.w
        paths = [str(self.folder / name) for name in ("a.npz", "b.npz")]
        for i, path in enumerate(paths):
            np.savez(path, data=synthetic_volume((3, 16, 128), seed=i, with_bad=False).data)
        batch = BatchImport(w, [(path, loaders.list_variables(path)) for path in paths])
        choices = [Selection.unpack(c.infos, c.packet()) for c in batch.selections()]
        self.assertTrue(w._import_paths(paths, choices=choices))
        self.assertTrue(all(not ds.vol.meta["time_known"] for ds in w.datasets))
        d = self.inspector()
        d.correlation_tab.click()
        wait_until(d.result_current)
        p = d.wavefield
        self.assertIsNone(p.dt_ms)
        self.assertTrue(p.pair_view.other.isVisible())
        for box in (*d.bounds, d.index, p.lag, p.pair_view.threshold, p.apex):
            self.assertEqual(box.buttonSymbols(), QtWidgets.QAbstractSpinBox.NoButtons)
        old = d.index.value()
        d.index.setFocus()
        QtTest.QTest.keyClick(d.index, QtCore.Qt.Key_Up)
        self.assertEqual(d.index.value(), old + 1)
        w.confirm_scales.click()
        wait_until(d.result_current)
        self.assertEqual(p.dt_ms, 1.)
        self.assertTrue(all(ds.vol.meta["time_known"] for ds in w.datasets))
        self.assertEqual(calibration.origins(w.datasets[1-w.active].vol), ("shared",)*3)
        batch.close()

    def test_batch_share_preserves_header_precision(self):
        from seisview.batch_import import BatchImport
        paths = [str(self.folder / name) for name in ("a.npz", "b.npz")]
        for path in paths:
            np.savez(path, data=np.zeros((3, 16, 128), dtype="f"))
        dx = 12.54321
        header = {"dx": dx, "meta": {"header_scales": (None, dx, None)}}
        with patch.object(loaders, "load_meta", side_effect=[header, {}]):
            batch = BatchImport(self.w, [(p, loaders.list_variables(p)) for p in paths])
        self.assertEqual([s.scales[1] for s in batch.selections()], [dx, dx])
        batch.rows[1].dx.setValue(9.)
        batch.share.click()
        self.assertEqual([s.scales[1] for s in batch.selections()], [dx, dx])
        batch.close()

    def test_apply_all_preserves_file_metadata_and_can_be_undone(self):
        w = self.w
        for i in range(4):
            v = synthetic_volume((3 if i < 3 else 5, 16, 128), seed=i)
            v.dt, v.dx, v.ds = (.002, 8., 10.) if i == 1 else (.001, 12.5, 25.)
            if i in (0, 1):
                v.meta.update(header_scales=calibration.values(v), ordered_traces=True)
            calibration.describe(v)
            self.assertTrue(w._append_dataset(v, "", str(i)))
        w._on_active_changed(1)
        before = calibration.snapshot(ds.vol for ds in w.datasets)
        self.assertNotEqual(before[0][1], before[1][1])
        self.assertEqual(before[3][2], ("default",)*3)
        with patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Cancel) as ask:
            w.apply_all_scales.click()
            ask.assert_called_once()
            self.assertEqual(calibration.snapshot(ds.vol for ds in w.datasets), before)
        with patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes):
            w.apply_all_scales.click()
        self.assertTrue(all(calibration.values(ds.vol) == (.002, 8., 10.) for ds in w.datasets))
        self.assertEqual(calibration.conflicts(w.datasets[0].vol), (0, 1, 2))
        self.assertEqual(w.datasets[0].vol.meta["header_scales"], (.001, 12.5, 25.))
        w.undo_scales.click()
        self.assertEqual(calibration.snapshot(ds.vol for ds in w.datasets), before)

    def test_shape_matching_uses_only_missing_axes_independent_of_import_order(self):
        a, b = synthetic_volume(), synthetic_volume()
        calibration.describe(a)
        b.dt, b.dx, b.ds = .004, 7.5, 50.
        b.meta.update(header_scales=calibration.values(b), ordered_traces=True)
        calibration.describe(b)
        a.dx = 18.
        calibration.apply(a, ("default", "manual", "default"))
        calibration.share_missing([a, b])
        self.assertEqual(calibration.values(a), (.004, 18., 50.))
        self.assertEqual(calibration.origins(a), ("shared", "manual", "shared"))
        self.assertEqual(calibration.values(b), (.004, 7.5, 50.))

    def test_demo_cannot_confirm_a_matching_user_file(self):
        demo, user = synthetic_volume(), synthetic_volume()
        user.dt, user.dx, user.ds = .002, 12., 30.
        calibration.describe(user)
        for group in ((demo, user), (user, demo)):
            before = calibration.snapshot(group)
            calibration.share_missing(group)
            self.assertEqual(calibration.snapshot(group), before)
            self.assertFalse(user.meta["time_known"])

    def test_scale_buttons_step_on_last_significant_digit(self):
        w = self.w
        w._install_primary(synthetic_volume(), "", "A")
        w.spin_dt.stepUp()
        self.assertEqual(w.vol.dt, .002)
        w.spin_dt.stepDown()
        w.spin_dt.stepDown()
        self.assertEqual(w.vol.dt, .0009)
        w.spin_dx.stepUp()
        self.assertEqual(w.vol.dx, 12.6)
        w.spin_ds.stepDown()
        self.assertEqual(w.vol.ds, 24.)
        self.assertEqual(w.spin_dt.minimum(), .000001)

    def test_header_update_preserves_only_manual_pitch(self):
        import segyio
        w = self.w
        path = self.folder / "test.sgy"
        other = self.folder / "next.sgy"
        sine = np.sin(np.arange(1024) * (2*np.pi/32))
        data = np.broadcast_to(sine, (4, 16, 1024)).astype("f")
        for dest, multiplier in ((path, 1), (other, 2)):
            export.export(dest, data*multiplier, "sgy", dt_us=1000*multiplier,
                          dx=10*multiplier, ds=20*multiplier, with_coords=True)
            # Force the materialized reader so Windows permits replacement of this file.
            with segyio.open(str(dest), "r+", ignore_geometry=True) as stream:
                # Change physical record order, keeping coordinates with their
                # trace numbers. Swapping labels alone creates a nonuniform grid.
                first, second = dict(stream.header[0]), dict(stream.header[1])
                stream.header[0], stream.header[1] = second, first
        self.assertTrue(w._import_paths([str(path)]))
        d = self.inspector()
        w.spin_dx.setValue(15)
        w._apply_scales()
        os.replace(other, path)
        self.assertTrue(w.file_refresh.refresh(0))
        wait_until(d.result_current)
        self.assertEqual(calibration.values(w.vol), (.002, 15, 40))
        self.assertEqual(calibration.conflicts(w.vol), (1,))
        self.assertEqual(d.vol, w.vol)
        _, f, amplitude = d.spectrum.sample_data[0][0]
        self.assertAlmostEqual(f[amplitude.argmax()], 15.625)
        self.assertIn("dt 2 ms", w.src_info.text())
        w.scale_actions[1].click()
        self.assertEqual(w.vol.dx, 20)
        self.assertFalse(calibration.conflicts(w.vol))

    def test_confirm_unchanged_default_and_restore(self):
        w = self.w
        path = self.folder / "raw.npz"
        np.savez(path, trace=np.arange(256, dtype="f"))
        self.assertTrue(w._import_paths([str(path)]))
        d = self.inspector()
        self.assertEqual(d.unit, "周/采样")
        self.assertEqual(w.scale_actions[0].text(), "参考")
        self.assertFalse(w.scale_actions[0].isEnabled())
        w.confirm_scales.click()
        wait_until(d.result_current)
        self.assertEqual(d.unit, "Hz")
        self.assertEqual(calibration.origins(w.vol), ("manual", "default", "default"))
        with patch("seisview.main_window._PERSIST_UI", True):
            w._remember_session()
            saved = w.startup_session()
            w.clear_data()
            self.assertTrue(w.restore_last_session(saved))
        self.assertTrue(w.vol.meta["time_known"])
        self.assertEqual(self.inspector().unit, "Hz")

    def test_reopen_calibration_checks_file_version(self):
        w = self.w
        path = self.folder / "manual.npz"
        np.savez(path, trace=np.arange(128, dtype="f"))
        with patch("seisview.main_window._PERSIST_UI", True):
            self.assertTrue(w._import_paths([str(path)]))
            w.spin_dt.setValue(.002)
            w._apply_scales()
            w.clear_data()
            self.assertTrue(w._import_paths([str(path)]))
            self.assertEqual(w.vol.dt, .002)
            self.assertTrue(w.vol.meta["time_known"])
            w.clear_data()
            np.savez(path, trace=np.arange(256, dtype="f"))
            self.assertTrue(w._import_paths([str(path)]))
            self.assertFalse(w.vol.meta["time_known"])

    def test_batch_shows_saved_interval_and_respects_edits(self):
        from seisview.batch_import import BatchImport
        w = self.w
        paths = [str(self.folder / name) for name in ("before.npz", "after.npz")]
        for path in paths:
            np.savez(path, trace=np.arange(128, dtype="f"))
        with patch("seisview.main_window._PERSIST_UI", True):
            self.assertTrue(w._import_paths(paths[:1]))
            w.spin_dt.setValue(.002)
            w._apply_scales()
            w.clear_data()
            batch = BatchImport(w, [(p, loaders.list_variables(p)) for p in paths])
            a, b = batch.rows
            self.assertEqual((a.dt.value(), b.dt.value()), (2., 2.))
            self.assertEqual([s.scale_sources[0] for s in batch.selections()], ["manual", "shared"])
            a.dt.selectAll()
            QtTest.QTest.keyClicks(a.dt, "1.25")
            self.assertEqual(b.dt.value(), 2.)
            QtTest.QTest.keyClick(a.dt, QtCore.Qt.Key_Return)
            self.assertEqual([s.scales[0] for s in batch.selections()], [.00125, .00125])
            batch.close()

    def test_pending_order_active_and_discard(self):
        w = self.w
        paths = [self.folder / f"source{i}.npz" for i in range(4)]
        for i in (1, 3):
            np.savez(paths[i], wave=np.ones(128)*i)
        entries = [session.Entry(str(p), "wave", alias=f"数据{i}") for i, p in enumerate(paths)]
        with patch("seisview.main_window._PERSIST_UI", True):
            self.assertTrue(w.restore_last_session(session.Session(entries, 2)))
            w._remember_session(closing=True)
            original = w.startup_session()
            self.assertEqual([e.alias for e in original.entries], [e.alias for e in entries])
            self.assertEqual(original.active, 2)
            first, second = w.recovery.items
            self.assertEqual(first.reason, "未找到")
            w._fill_recent_menu()
            self.assertFalse(w.recovery.retry(second))
            np.savez(paths[2], wave=np.ones(128)*2)
            self.assertTrue(w.recovery.retry(second))
            self.assertEqual(w.active, 1)
            w.recovery.discard(first)
            self.assertEqual([d.alias for d in w.datasets], ["数据1", "数据2", "数据3"])
            self.assertEqual(w.startup_session().active, 1)
            self.assertEqual(len(w.startup_session().entries), 3)

    def test_fully_offline_group_does_not_displace_new_data(self):
        w = self.w
        missing = [session.Entry(str(self.folder / f"old{k}.npz"), "wave") for k in range(4)]
        original = session.Session(missing, 2, {"chk_sync": False})
        path = self.folder / "new.npz"
        np.savez(path, wave=np.arange(256, dtype="f"))
        with patch("seisview.main_window._PERSIST_UI", True):
            self.assertFalse(w.restore_last_session(original))
            self.assertTrue(w._import_paths([str(path)]))
            self.assertEqual([e.path for e in w.startup_session().entries], [str(path)])
            self.assertEqual(w._other_sessions(), [original])
            self.assertFalse(w.recovery.items)

    def test_relocate_missing_trace_and_reopen(self):
        w = self.w
        src, new = self.folder / "old.npz", self.folder / "new.npz"
        np.savez(new, wave=np.arange(256, dtype="f"))
        ss = session.Session([session.Entry(str(src), "wave", alias="原始")])
        with patch("seisview.main_window._PERSIST_UI", True):
            self.assertFalse(w.restore_last_session(ss))
            with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(new), "")):
                self.assertTrue(w.recovery.retry(w.recovery.items[0], locate=True))
            self.assertEqual(w.startup_session().entries[0].path, str(new))
        self.assertEqual(w.datasets[0].alias, "原始")
        self.assertFalse(w.recovery.items)

    def test_common_range_and_last_frame(self):
        w = self.w
        for n in (3, 9):
            w._append_dataset(synthetic_volume((n, 12, 80)), "", str(n))
        w._on_mode("shot")
        w._on_slice_index(8)
        self.assertEqual(w._navigation_count(), 9)
        self.assertEqual(w.panels[0].limit_note.text(), "末炮 S=2")
        self.assertFalse(w.panels[0].limit_note.isHidden())
        self.assertTrue(any("末炮" in label.text()
                            for label in w.trace_legend.findChildren(QtWidgets.QLabel)))
        w.chk_common.setChecked(True)
        self.assertEqual(w._navigation_count(), 3)
        self.assertEqual([ds.pos["shot"] for ds in w.datasets], [2, 2])
        self.assertTrue(w.panels[0].limit_note.isHidden())
        w._step(1)
        self.assertEqual(w._shown_pos("shot"), 0)
        w.chk_common.setChecked(False)
        self.assertEqual(w._navigation_count(), 9)

    def test_gate_names_copy_pixels_and_save_location(self):
        w = self.w
        w._append_dataset(synthetic_volume((3, 16, 512), with_bad=False), "", "trace")
        w._on_mode("shot")
        d = self.inspector()
        d.kinds.button(TIME_FREQ).click()
        wait_until(d.result_current)
        d.pick((3, 100))
        wait_until(d.result_current)
        self.assertIn("R0003", analysis_export.suggested_name(d, "时频图"))
        d.pick((13, 100))
        d.select_region((13, 13, 20, 400))
        wait_until(d.result_current)
        stamp = analysis_export.suggested_name(d, "时频图")
        self.assertIn("R0013_20-400ms", stamp)
        (self.folder / (stamp+".png")).touch()
        dest = analysis_export.free_name(self.folder, stamp, "png")
        self.assertTrue(dest.name.endswith("_2.png"))
        self.assertEqual(analysis_export.free_name(self.folder, stamp, "csv").stem, stamp)
        pv = PngPreview(d, "result", lambda *_: False)
        self.addCleanup(pv.close)
        pv.show()
        wait_until(pv.save.isEnabled)
        pv.bare.click()
        self.assertFalse(pv.copy.isEnabled())
        wait_until(pv.copy.isEnabled)
        pv.zoom.click()
        with patch.object(QtWidgets.QApplication, "clipboard") as clipboard:
            pv.copy.click()
            copied = clipboard.return_value.setImage.call_args.args[0]
            self.assertEqual(copied, pv.view.image)
            with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=(str(dest), "")):
                self.assertTrue(analysis_export._save_as(d, "result", d.generation, pv, copied))
        self.assertTrue(dest.is_file())
        self.assertEqual(d._export_folder, dest.parent)
        self.assertFalse(d.open_folder.isHidden())
