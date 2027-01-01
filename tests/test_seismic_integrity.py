"""Known amplitudes and acquisition geometries from the v0.9.16 release audit."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import segyio

from seisview import calibration, export, loaders, zero_offset
from seisview.volume import SeisVolume
from seisview.quality import grid_mismatch


class SeismicIntegrity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = np.arange(1, 1537, dtype="f4").reshape(3, 8, 64)

    def fixture(self, name="base", *, ext=0, endian="big", feet=False, delay=100,
                shift=0, oblique=False, shuffled=False, angular=False, gap=False, uneven=False):
        p = self.root / (name + ".sgy")
        spec = segyio.spec()
        spec.samples = np.arange(64) * 2
        spec.format = 5
        spec.ext_headers = ext
        spec.endian = endian
        spec.tracecount = 24 - int(gap)
        tf, bf = segyio.TraceField, segyio.BinField
        with segyio.create(str(p), spec) as f:
            f.bin[bf.Interval] = 2000
            f.bin[bf.MeasurementSystem] = 2 if feet else 1
            for i in range(ext):
                f.text[i+1] = "C 1 EXTENDED HEADER " + str(i)
            k = 0
            for s in range(3):
                for r in ([0, 4, 1, 5, 2, 6, 3, 7] if shuffled else range(8)):
                    if gap and (s, r) == (1, 3):
                        continue
                    x, y = (3, 4) if oblique else (5, 0)
                    f.header[k] = {
                        tf.FieldRecord: s + 11, tf.TraceNumber: r + 1,
                        tf.SourceX: 1000 + shift + 2*s*x, tf.SourceY: 2000 + 2*s*y,
                        tf.GroupX: 1000 + shift + r*x + int(uneven and r == 4),
                        tf.GroupY: 2000 + r*y, tf.CoordinateUnits: 2 if angular else 1,
                        tf.offset: (r - 2*s)*5, tf.DelayRecordingTime: delay,
                        tf.TRACE_SAMPLE_INTERVAL: 2000, tf.TRACE_SAMPLE_COUNT: 64}
                    f.trace[k] = self.data[s, r]
                    k += 1
        return p

    def volume(self, p):
        v = SeisVolume(p.name, loaders.load_array(p, "seismic").copy(),
                       **loaders.load_meta(p, "seismic"))
        calibration.describe(v)
        return v

    def test_extensions_and_byte_order(self):
        for n, endian in ((0, "big"), (1, "big"), (2, "big"), (1, "little")):
            with self.subTest(n=n, endian=endian):
                p = self.fixture(str(n)+endian, ext=n, endian=endian)
                np.testing.assert_array_equal(self.volume(p).data, self.data)
                self.assertEqual(loaders._scan_seismic(p)["first_sample"], 3840+3200*n)
                loaders.clear_caches()
                with patch.object(loaders, "_fast_seismic_headers", side_effect=ValueError):
                    np.testing.assert_array_equal(self.volume(p).data, self.data)

    def test_ordered_metric_geometry(self):
        for key, pitches in (("feet", (1.524, 3.048)), ("shuffled", (5, 10)),
                             ("oblique", (5, 10)), ("gap", (5, 10))):
            with self.subTest(key=key):
                v = self.volume(self.fixture(key, **{key: True}))
                np.testing.assert_allclose(v.meta["header_scales"][1:], pitches)
                if key != "gap":
                    np.testing.assert_array_equal(v.data, self.data)
        for key in ("angular", "uneven"):
            v = self.volume(self.fixture(key, **{key: True}))
            calibration.share_missing([v, self.volume(self.fixture("regular"))])
            self.assertIsNone(calibration.step(v, "recv"))

    def test_origin_and_delay(self):
        v = self.volume(self.fixture())
        self.assertIn("时间", grid_mismatch(v, self.volume(self.fixture("delay", delay=0))))
        self.assertIn("坐标", grid_mismatch(v, self.volume(self.fixture("shift", shift=1000))))
        self.assertFalse(grid_mismatch(v, self.volume(self.fixture("reordered", shuffled=True))))

    def test_keep_headers_and_missing_trace(self):
        p = self.fixture(shuffled=True, gap=True, ext=1, oblique=True)
        v = self.volume(p)
        out = self.root / "kept.sgy"
        export.export(out, v.data, "sgy", geometry="original", source=p,
                      version=loaders.source_version(p))
        read = self.volume(out)
        np.testing.assert_equal(v.data, read.data)
        self.assertFalse(grid_mismatch(v, read))
        self.assertEqual(read.meta["missing"], 1)
        with segyio.open(str(p), ignore_geometry=True) as a, segyio.open(str(out), ignore_geometry=True) as b:
            self.assertEqual(a.ext_headers, b.ext_headers)
            for i in range(a.tracecount):
                self.assertEqual(dict(a.header[i]), dict(b.header[i]))
        plan = zero_offset.header_plan(out, loaders.source_version(out), v.shape)
        np.testing.assert_equal(plan.receivers, [0, 2, 4])
        with self.assertRaises(export.ExportError):
            export.export(out, v.data, "sgy", geometry="original", source=p, version="stale")

    def test_irregular_record_length_rejected_before_mapping(self):
        p = self.fixture(ext=1)
        with p.open("r+b") as f:
            f.seek(6800 + 5*(240+64*4) + 114)
            f.write((32).to_bytes(2, "big"))
        with self.assertRaisesRegex(loaders.LoadError, "变长"):
            self.volume(p)

    def test_original_conversion_to_su_keeps_coordinates_and_delay(self):
        p = self.fixture(shuffled=True, oblique=True)
        v = self.volume(p)
        su = self.root / "copy.su"
        export.export(su, v.data, "su", geometry="original", source=p, version=loaders.source_version(p))
        other = self.volume(su)
        self.assertFalse(grid_mismatch(v, other))
        np.testing.assert_equal(other.data, self.data)
        p = self.fixture("feet", feet=True)
        with self.assertRaisesRegex(export.ExportError, "英尺"):
            export.export(su, self.data, "su", geometry="original", source=p, version=loaders.source_version(p))
        self.assertEqual(self.volume(su).meta["delay_ms"], 100)

    def test_common_first_trace_does_not_prove_receiver_alignment(self):
        a, b = self.root/"a.sgy", self.root/"b.sgy"
        for p, mode in ((a, "fixed"), (b, "rolling")):
            export.export(p, self.data, "sgy", dx=5, ds=10, geometry=mode)
        self.assertIn("坐标", grid_mismatch(self.volume(a), self.volume(b)))

    def test_fixed_and_rolling(self):
        for fmt in ("sgy", "su"):
            for mode, expected in (("fixed", [0, 2, 4]), ("rolling", [0, 0, 0])):
                out = self.root / (mode+"."+fmt)
                export.export(out, self.data, fmt, dx=5, ds=10, dt_us=2000, geometry=mode)
                plan = zero_offset.header_plan(out, loaders.source_version(out), self.data.shape)
                np.testing.assert_equal(plan.receivers, expected)
                np.testing.assert_equal(self.volume(out).data, self.data)
