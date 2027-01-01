"""Regression fixtures for the second 0.9.17 review. No external data required."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import segyio
from PySide6 import QtCore, QtTest, QtWidgets

from golden_utils import ensure_app, make_window, wait_until
from seisview import export, loaders, zero_offset, calibration, style, velocity, wavefield
from seisview.quality import grid_mismatch, window_stats
from seisview.velocity_source import gather_headers
from seisview.volume import SeisVolume


class HeaderCases(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.a = np.arange(1, 10*24*64+1, dtype="f4").reshape(10, 24, 64)

    def write(self, name, a=None):
        p = self.dir / (name+".sgy")
        export.export(p, self.a if a is None else a, "sgy", dt_us=2000,
                      dx=10, ds=10, geometry="fixed")
        return p

    def read(self, p):
        v = SeisVolume(p.name, loaders.load_array(p, "seismic").copy(), **loaders.load_meta(p, "seismic"))
        calibration.describe(v)
        return v

    def test_su_equal_sample_count_bytes(self):
        for n in (256, 257, 514, 1001):
            a = self.a.ravel()[:n*8].reshape(2, 4, n)
            p = self.write(str(n), a)
            for mode in ("original", "fixed"):
                su = self.dir / f"{mode}{n}.su"
                export.export(su, a, "su", dt_us=2000, dx=10, ds=10,
                              geometry=mode, source=p, version=loaders.source_version(p))
                v = self.read(su)
                np.testing.assert_equal(v.data, a)
                self.assertEqual(v.dt, .002)

    def test_integer_and_double_reordering(self):
        raw = self.write("headers", self.a[:1, :4]).read_bytes()
        for fmt, dtype in [(2, ">i4"), (6, ">f8")]:
            start = bytearray(raw[:3600])
            start[3224:3226] = fmt.to_bytes(2, "big")
            values = np.arange(256).reshape(4,64)
            values = (2**24+values if fmt==2 else 1+values*1.e-9).astype(dtype)
            for idx in (range(4), (3, 0, 1, 2)):
                p = self.dir/f"{fmt}-{idx[0]}.sgy"
                with p.open("wb") as handle:
                    handle.write(start)
                    for j in idx:
                        offset = 3600+j*(240+64*4)
                        handle.write(raw[offset:offset+240])
                        handle.write(values[j].tobytes())
                np.testing.assert_array_equal(self.read(p).data[0], values)

    def test_complex_matrices(self):
        z = self.a.astype("complex64") + 3j
        for fmt in ("npy", "mat", "npz"):
            dest = self.dir/("copy."+fmt)
            export.export(dest, z, fmt)
            read = loaders.load_array(dest, loaders.list_variables(dest)[0].key).copy()
            np.testing.assert_array_equal(read, z)
        with self.assertRaisesRegex(export.ExportError, "复数"):
            export.export(self.dir/"unsafe.su", z, "su")

    def test_partial_zero_headers_do_not_forge_a_live_trace(self):
        raw = self.write("base", self.a[:3,:8]).read_bytes()
        step = 240 + 4*64
        missing = 3600 + 9*step
        p = self.dir/"missing.sgy"
        p.write_bytes(raw[:missing]+raw[missing+step:])
        tf = segyio.TraceField
        with segyio.open(p, "r+", ignore_geometry=True) as f:
            f.header[8].update({tf.SourceX:0, tf.GroupX:0, tf.offset:0})
        path = zero_offset.header_plan(p, loaders.source_version(p), (3,8,64))
        self.assertEqual(path.receivers.tolist(), [0,-1,2])

    def test_interval_conflicts_and_unsampled_gather(self):
        tf = segyio.TraceField
        ref = self.read(self.write("constant"))
        for key, value, msg in ((tf.DelayRecordingTime,100,"时间"),(tf.GroupX,200,"坐标"),
                                (tf.TRACE_SAMPLE_INTERVAL,4000,"采样间隔")):
            p = self.write(str(key))
            with segyio.open(p, "r+", ignore_geometry=True) as f:
                f.header[8*24+3][key] = value
            v = self.read(p)
            self.assertIn(msg, grid_mismatch(ref,v))
            if key == tf.TRACE_SAMPLE_INTERVAL:
                self.assertIsNone(calibration.step(v,"time"))

    def test_interval_only_in_binary(self):
        p = self.write("binary")
        with segyio.open(p,"r+",ignore_geometry=True) as f:
            for j in range(f.tracecount):
                f.header[j][segyio.TraceField.TRACE_SAMPLE_INTERVAL] = 0
        su = self.dir/"again.su"
        export.export(su,self.a,"su",geometry="original",source=p,version=loaders.source_version(p))
        self.assertEqual(self.read(su).meta["header_scales"][0], .002)

    def test_confirm_grid_without_a_complete_shot(self):
        raw = self.write("grid", self.a[:3, :8]).read_bytes()
        stride = 240+4*64
        p = self.dir/"missing.sgy"
        skip = (0, 14, 23)
        p.write_bytes(raw[:3600] + b"".join(raw[3600+i*stride:3600+(i+1)*stride]
                                             for i in range(24) if i not in skip))
        initial = loaders.list_variables(p)[0]
        self.assertIn("3 个空位", initial.grid_preview)
        self.assertEqual(initial.shape, (3, 7, 64))
        with patch.dict("os.environ", SEISVIEW_NO_PERSIST="1"):
            loaders.choose_headers(loaders.source_version(p), "grid", True)
        v = self.read(p)
        expected = self.a[:3, :8].copy()
        expected[[0, 1, 2], [0, 6, 7]] = np.nan
        np.testing.assert_equal(v.data, expected)
        self.assertEqual(v.meta["missing"], 3)
        self.assertFalse(loaders.list_variables(p)[0].grid_preview)

    def test_one_cmp_spread_across_field_records_needs_midpoint_and_cdp(self):
        p = self.write("cmp", self.a[:, :1])
        tf = segyio.TraceField
        with segyio.open(p, "r+", ignore_geometry=True) as f:
            for i in range(f.tracecount):
                half = (i+1)*20
                f.header[i].update({tf.CDP: 75, tf.SourceX: 800-half, tf.GroupX: 800+half,
                                    tf.SourceGroupScalar: 1, tf.offset: half*2, tf.DelayRecordingTime: 100})
        def gather():
            return gather_headers(p, loaders.source_version(p), 0, (64,10), lambda: None, across=True)
        start, offsets, _ = gather()
        self.assertEqual(start, 100)
        np.testing.assert_allclose(offsets, np.arange(1,11)*40)
        with segyio.open(p, "r+", ignore_geometry=True) as f:
            f.header[5][tf.GroupX] = 0
        with self.assertRaisesRegex(ValueError, "中点"):
            gather()

    def test_fractional_offsets_from_metric_coordinates_are_optional(self):
        p = self.dir/"half.sgy"
        export.export(p, self.a[:1], "sgy", dt_us=2000, dx=12.5, ds=12.5, geometry="fixed")
        _, recorded, _, coordinates, _, _ = gather_headers(
            p, loaders.source_version(p), 0, (64,24), lambda: None, details=True)
        self.assertNotEqual(recorded[1], 12.5)
        np.testing.assert_allclose(coordinates, np.arange(24)*12.5)

    def test_hyperbola_absolute_time_and_gate(self):
        offset = (np.arange(41)-20)*20.
        event = np.hypot(.5, offset/2000)
        data = np.exp(-((np.arange(440)[:,None]*.002-event)/.006)**2)
        args = (1000, 5000), 20, 0, (20., .002)
        full = wavefield.hyperbolic_radon(data, *args)
        late = wavefield.hyperbolic_radon(data[100:], *args, origin_samples=100)
        np.testing.assert_allclose(late.stack, full.stack[100:], atol=1e-12)
        j = int(late.stack[150].argmax())
        self.assertEqual(late.parameters[j], 2000)
        with self.assertRaisesRegex(ValueError, "负走时"):
            wavefield.hyperbolic_radon(data, *args, origin_samples=-50)

    def test_zero_and_missing_are_distinct(self):
        bounds = ((0, 2), (0, 2))
        self.assertIn("全为 0", window_stats(np.zeros((2, 2)), bounds))
        self.assertIn("无有效", window_stats(np.full((2, 2), np.nan), bounds))


class WorkflowCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.w = make_window()
        self.w._view3d_failed = True
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)
        motion = patch.object(style, "reduce_motion", True)
        motion.start()
        self.addCleanup(motion.stop)

    def test_import_component_retains_canonical_complex_matrix(self):
        p = self.dir/"complex.npz"
        z = np.arange(240).reshape(20, 3, 4) + 3j
        np.savez(p, quadrature=z)
        roles = ["time", "shot", "recv"]
        with patch.object(QtWidgets.QInputDialog, "getItem", return_value=("幅值", True)) as choose:
            v = self.w.dataset_service.read_volume(str(p), "quadrature", roles, .002, 5., 10., {})
        choose.assert_called_once()
        np.testing.assert_equal(v.matrix, z.transpose(1, 2, 0))
        np.testing.assert_equal(v.data, abs(v.matrix))
        self.assertEqual(v.meta["source_roles"], roles)

    def test_migration_uses_right_profile_and_shot_spacing(self):
        a = np.arange(10*22*100, dtype=float).reshape(10, 22, 100)
        v = SeisVolume("section", a, dt=.002, dx=5, ds=10)
        self.w._append_dataset(v, "", "A")
        self.w.open_analysis(tool="zero_offset")
        d = self.w._analysis
        wait_until(d.result_current)
        z = d.zero_offset
        z.migrate.click()
        dialog = self.w._migration_window
        self.addCleanup(dialog.close)
        np.testing.assert_array_equal(dialog.data, a[np.arange(10), 2*np.arange(10)].T)
        self.assertEqual(float(dialog.form.dx.text()), 10.)
        self.assertFalse(dialog.form.preview.pixmap().isNull())
        dialog.form.speed.setText("2000")
        dialog.form.apply.click()
        wait_until(dialog.result_current)

    def test_typing_changes_the_only_trial_and_saved_pick(self):
        data, _ = velocity.example()
        self.w._append_dataset(SeisVolume("CMP", data.T[None], dt=.002), "", "cmp")
        x = self.w.open_velocity()
        self.w._analysis.resize(900, 540)
        x.form.zero.setText("40")
        x.form.step.setText("40")
        x.form.apply.click()
        wait_until(lambda: x.trial_result is not None)
        x.adjust.click()
        x.advanced.click()
        self.app.processEvents()
        self.assertFalse(x.commit.isVisible())
        for box, text in ((x.time, "840"), (x.speed, "2200")):
            box.setFocus()
            box.selectAll()
            QtTest.QTest.keyClicks(box, text)
            if box is x.time:
                QtTest.QTest.keyClick(box, QtCore.Qt.Key_Tab)
        wait_until(lambda: x.trial == (.84, 2200) and x.accept_trial.isEnabled(), timeout=9000)
        self.assertGreater(x.plots.raw.vb.height(), 130)
        x.accept_trial.click()
        wait_until(x.result_current)
        self.assertEqual(x.picks, ((.84, 2200),))
        p = self.dir/"picks.csv"
        x.snapshot().write_picks(p)
        self.assertEqual(p.read_text(encoding="utf-8-sig").splitlines()[1], "840,2200")
