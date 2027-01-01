"""The finder routes to the real controls, without replacing data or stale exports."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
from golden_utils import ensure_app, make_window, synthetic_volume, wait_until
from seisview import style
from seisview.analysis_dialog import (SPECTRUM, WAVEFIELD, MEASURE, REGION, DIFFERENCE,
                                      DIAGNOSTIC, ZERO_OFFSET, AMPLITUDE, TIME_FREQ, FX, FK, BANDS,
                                      AUTO_CORR)
from seisview.tool_catalog import WORK, TOOLS_BY_KEY, matches
from seisview.tool_finder import STARRED

Qt = QtCore.Qt
key = QtTest.QTest.keyClick


class SearchTest(unittest.TestCase):
    def test_guide_available_for_every_entry_including_direct_routes(self):
        from seisview.guide_text import guide_for
        for name in TOOLS_BY_KEY:
            with self.subTest(name):
                lines = guide_for(name)
                self.assertEqual(len(lines), 3)
                self.assertTrue(all(text.strip() for text in lines))
        self.assertIn("+2°", guide_for("pair_phase")[2])
        self.assertIn("全偏移距", guide_for("velocity")[0])

    def test_chinese_shortcuts_and_punctuation(self):
        for term, expected in (("F–K", "fk"), ("Ｆ－Ｘ", "fx"), ("频率 波数", "fk"),
                               ("小波", "cwt"), ("morlet", "cwt"), ("短时傅里叶", "stft"),
                               ("Radon 抛物线", "parabolic"), ("相位", "phase"),
                               ("互相关", "correlation"), ("CTrl + e", "export"),
                               ("PSNR", "psnr"), ("SSIM", "ssim"), ("F6", "analysis"),
                               ("相位对比", "pair_phase"), ("f-k 对比", "pair_fk"),
                               ("包络对比", "pair_envelope"), ("短时傅里叶对比", "pair_stft"),
                               ("双曲线对比", "pair_hyperbolic"), ("Morlet 对比", "pair_cwt"),
                               ("动校正", "velocity"), ("nmo", "velocity"), ("速度谱", "velocity"),
                               ("Stolt", "migration"), ("叠后偏移", "migration"), ("零偏移距成像", "migration"),
                               ("零偏移", "zero_offset"), ("zero offset", "zero_offset"),
                               ("剪切波", "shearlet"), ("ffst", "shearlet"), ("shearlet", "shearlet")):
            with self.subTest(term):
                result = matches(term, TOOLS_BY_KEY.values())
                self.assertTrue(result)
                self.assertEqual(result[0].key, expected)
        self.assertEqual(matches("没有这个命令", TOOLS_BY_KEY.values()), [])


class ToolFinderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = w = make_window()
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w._view3d_failed = True
        motion = patch.object(style, "reduce_motion", True)
        motion.start()
        self.addCleanup(motion.stop)

    def data(self, count=2, *, shots=5):
        for i in range(count):
            self.w._append_dataset(synthetic_volume((shots, 24, 160), scale=i+1, with_bad=False),
                                   "", "ABCD"[i])
        self.app.processEvents()

    def finder(self, owner=None, query=""):
        owner = owner or self.w
        owner.btn_find.click()
        p = owner.btn_find.popup
        self.assertTrue(p.isVisible())
        p.query.setText(query)
        self.app.processEvents()
        return p

    def test_disabled_entries_never_load_or_replace_files(self):
        w = self.w
        p = self.finder(query="频谱对比")
        self.assertEqual(p.selected(), "spectral")
        self.assertTrue(p.demo.isVisible())
        key(p.query, Qt.Key_Return)
        self.assertTrue(p.isVisible())
        self.assertFalse(w.datasets)
        p.demo.click()
        self.assertFalse(p.isVisible())
        d = w._analysis
        wait_until(d.result_current)
        self.assertEqual(d.pair.indices, (0, 1))
        before = tuple(id(ds) for ds in w.datasets)
        d.close()
        p = self.finder(query="示例")
        self.assertFalse(p.demo.isVisible())
        self.assertFalse(p.selected())
        key(p.query, Qt.Key_Return)
        self.assertEqual(tuple(id(ds) for ds in w.datasets), before)
        key(p.query, Qt.Key_Escape)
        self.assertFalse(p.isVisible())

    def test_home_gain_example_preserves_a_b_order_in_analysis(self):
        w = self.w
        w.btn_compare_sample.click()
        self.assertEqual(w.active, 0)
        self.assertTrue(w.vol.name.startswith("A"))
        w.open_analysis(tool="pair_stft")
        d = w._analysis
        wait_until(d.result_current)
        self.assertEqual(d.pair.indices, (0, 1))
        d.navigate_to("pair_envelope")
        wait_until(d.result_current)
        self.assertEqual(d.pair.indices, (0, 1))
        d.navigate_to("region")
        d.select_region((10, 26, 20, 48))
        d.refresh()
        self.assertIn("基准 · 数据 1", d.clipboard_text)
        self.assertIn("100.000%", d.clipboard_text)

    def test_context_guide_shortcuts_and_bookmarks_leave_data_untouched(self):
        w = self.w
        w._size_mode = "fixed"
        w.resize(730, 455)
        w.activateWindow()
        wait_until(w.isActiveWindow)
        key(w, Qt.Key_F1)
        p = w.btn_find.popup
        self.assertTrue(p.notes.isVisible() and p.query.hasFocus())
        self.assertEqual(p.notes.key, "open")
        origin = p.pos()
        p.query.setText("Radon")
        self.assertTrue(p.demo.isVisible())
        key(p.query, Qt.Key_Down)
        self.assertEqual(p.selected(), p.notes.key)
        self.assertLessEqual(p.height(), w.height())
        selected = p.selected()
        key(p.query, Qt.Key_D, Qt.ControlModifier)
        self.assertEqual(selected, p.notes.key)
        self.assertEqual(p.library.pins, [selected])
        key(p.query, Qt.Key_F1)
        self.assertFalse(p.notes.isVisible())
        self.assertTrue(p.query.hasFocus())
        p.help_button.click()
        self.assertTrue(p.notes.isVisible())
        self.assertEqual(origin, p.pos())
        p.query.setText("找不到这个工具")
        self.assertFalse(p.notes.isVisible() or p.demo.isVisible())
        self.assertFalse(w.datasets or p.library.recent)
        key(p.query, Qt.Key_Escape)

    def test_f1_uses_current_method_even_when_not_recent_or_pinned(self):
        w = self.w
        self.data()
        w.open_analysis(tool="pair_phase")
        d = w._analysis
        wait_until(d.result_current)
        wait_until(d.isActiveWindow)
        before = d.selection, d.pair.indices, d.wavefield.result
        key(d, Qt.Key_F1)
        p = d.btn_find.popup
        self.assertTrue(p.isVisible() and p.notes.isVisible())
        self.assertEqual(p.selected(), "pair_phase")
        self.assertEqual(p.notes.key, "pair_phase")
        self.assertFalse(p.library.recent or p.library.pins)
        self.assertIn("179°", p.notes.lines[2].text())
        key(p.query, Qt.Key_Escape)
        self.assertEqual(before[:2], (d.selection, d.pair.indices))
        self.assertIs(before[2], d.wavefield.result)
        d.navigate_to("pair_fk")
        wait_until(d.result_current)
        d.btn_find.help()
        self.assertEqual(p.notes.key, "pair_fk")
        self.assertEqual(p.selected(), "pair_fk")
        p.close()

    def test_section_tools_guide_works_before_geometry_and_during_preview(self):
        self.data(1)
        w = self.w
        for name in ("velocity", "migration", "shearlet"):
            with self.subTest(name):
                d = w.open_section_tool(name)
                wait_until(d.isActiveWindow)
                if name == "shearlet":
                    wait_until(d.result_current)
                page = d.pages.currentWidget()
                key(d, Qt.Key_F1)
                b = d.help_button
                self.assertTrue(b.popup.isVisible())
                self.assertEqual(b.guide.key, name)
                self.assertLessEqual(b.popup.width(), d.width())
                key(b.popup, Qt.Key_F1)
                self.assertFalse(b.popup.isVisible())
                b.click()
                key(b.popup, Qt.Key_Escape)
                self.assertFalse(b.popup.isVisible())
                self.assertIs(d.pages.currentWidget(), page)
                self.assertTrue(d.isVisible())
                d.close()
                self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def test_explicit_comparison_shortcut_launches_demo_and_keeps_the_method_pinned(self):
        p = self.finder(query="相位对比")
        self.assertEqual(p.selected(), "pair_phase")
        self.assertTrue(p.demo.isVisible())
        key(p.query, Qt.Key_D, Qt.ControlModifier)
        key(p.query, Qt.Key_Return, Qt.ControlModifier)
        self.assertFalse(p.isVisible())
        d = self.w._analysis
        wait_until(d.result_current)
        self.assertEqual(d.wavefield.attribute_kind, "phase")
        self.assertTrue(d.pair.field_active)
        self.assertEqual(d.pair.indices, (0, 1))
        self.assertGreater(np.nanmax(np.abs(d.wavefield.result.values)), 20.)
        q = self.finder(d)
        self.assertEqual(q.selected(), "pair_phase")
        key(q.query, Qt.Key_Tab, Qt.ControlModifier)
        self.assertEqual(q.filters.checkedButton().text(), STARRED)
        self.assertEqual(q.results.count(), 1)
        self.assertEqual(d.pair.indices, (0, 1))
        key(q.query, Qt.Key_Escape)
        d.navigate_to("linear")
        q = self.finder(d, "相位对比")
        key(q.query, Qt.Key_Return)
        wait_until(d.result_current)
        self.assertEqual(d.wavefield.attribute_kind, "phase")
        self.assertTrue(d.pair.field_active)

    def test_delay_example_has_no_wraparound_and_reopens_with_the_same_values(self):
        from seisview import figure_project
        p = self.finder(query="时移示例")
        self.assertEqual(p.selected(), "demo_delay")
        key(p.query, Qt.Key_Return)
        a, b = self.w.datasets
        np.testing.assert_array_equal(b.vol.data[..., :3], 0)
        np.testing.assert_array_equal(b.vol.data[..., 3:], a.vol.data[..., :-3])
        for ds in (a, b):
            source = figure_project.reference(ds)
            reread, _ = figure_project._read_source(source, Mock(), None)
            np.testing.assert_array_equal(reread.data, ds.vol.data)
        self.w.open_analysis(tool="correlation")
        d = self.w._analysis
        wait_until(d.result_current)
        result = d.wavefield.result
        np.testing.assert_array_equal(result.lags[result.best], 3)
        d.wavefield.swap.click()
        wait_until(d.result_current)
        result = d.wavefield.result
        np.testing.assert_array_equal(result.lags[result.best], -3)

    def test_dragging_across_the_bookmark_neither_opens_nor_pins_a_tool(self):
        p = self.finder(query="Radon")
        view = p.results.viewport()
        center = p.results.visualItemRect(p.results.currentItem()).center()
        start = QtCore.QPoint(view.width()-20, center.y())
        other = start + QtCore.QPoint(0, 54)
        for a, b in ((start, other), (center, start), (start, center)):
            QtTest.QTest.mousePress(view, Qt.LeftButton, pos=a)
            QtTest.QTest.mouseRelease(view, Qt.LeftButton, pos=b)
            self.assertFalse(p.library.pins)
            self.assertTrue(p.isVisible())
        QtTest.QTest.mouseClick(view, Qt.LeftButton, pos=start)
        self.assertTrue(p.library.pins)
        self.assertTrue(p.isVisible())
        p.close()

    def test_shortcut_filter_keyboard_and_pin_across_both_windows(self):
        w = self.w
        self.data()
        w.activateWindow()
        wait_until(w.isActiveWindow)
        key(w, Qt.Key_K, Qt.ControlModifier)
        p = w.btn_find.popup
        self.assertTrue(p.query.hasFocus())
        height, origin = p.height(), p.pos()
        p.query.setText("Radon")
        self.assertEqual(p.results.count(), 4)
        self.assertLess(p.height(), height)
        self.assertEqual(p.pos(), origin)
        self.assertEqual(p.selected(), "radon_pair")
        key(p.query, Qt.Key_Down)
        self.assertEqual(p.selected(), "linear")
        key(p.query, Qt.Key_Down)
        self.assertEqual(p.selected(), "parabolic")
        key(p.query, Qt.Key_D, Qt.ControlModifier)
        self.assertEqual(p.library.pins, ["parabolic"])
        self.assertEqual(p.selected(), "parabolic")
        key(p.query, Qt.Key_Return)
        d = w._analysis
        wait_until(d.result_current)
        self.assertEqual(d.page, WAVEFIELD)
        self.assertEqual(d.wavefield.radon, 1)
        wait_until(d.isActiveWindow)
        key(d, Qt.Key_K, Qt.ControlModifier)
        q = d.btn_find.popup
        self.assertIs(q.library, p.library)
        self.assertEqual(q.selected(), "parabolic")
        next(b for b in q.filters.buttons() if b.text() == STARRED).click()
        self.assertEqual(q.results.count(), 1)
        point = q.results.visualItemRect(q.results.currentItem()).center()
        point.setX(q.results.viewport().width()-22)
        QtTest.QTest.mouseClick(q.results.viewport(), Qt.LeftButton, pos=point)
        self.assertTrue(q.isVisible() and q.empty.isVisible())
        self.assertFalse(q.library.pins or q.selected())
        key(q.query, Qt.Key_Escape)
        self.assertFalse(q.isVisible())
        self.assertTrue(d.isVisible())

    def test_small_profile_never_substitutes_a_shot_for_migration(self):
        self.data()
        self.w.open_analysis(tool="zero_offset")
        d = self.w._analysis
        wait_until(d.result_current)
        self.assertIsNone(d.navigate_to("migration"))
        self.assertIn("至少需要 8 炮", d.zero_offset.note.text())
        self.assertIsNone(getattr(self.w, "_migration_window", None))

    def test_full_catalogue_reaches_real_analysis_controls(self):
        # The migration tool follows the extracted section (one trace per shot).
        self.data(shots=10)
        w = self.w
        w.open_analysis()
        d = w._analysis
        d.resize(930, 612)
        self.app.processEvents()
        size = d.size()
        signal = dict(amplitude=AMPLITUDE, stft=TIME_FREQ, cwt=TIME_FREQ, fk=FK, fx=FX,
                      bands=BANDS, autocorr=AUTO_CORR)
        for tool in TOOLS_BY_KEY.values():
            if tool.group == WORK:
                continue
            with self.subTest(tool.key):
                if tool.key == "shearlet":
                    panel = d.navigate_to(tool.key)
                    wait_until(panel.result_current, message=lambda: panel.notice.text())
                    self.assertTrue(panel.work.isVisible())
                    panel.close()
                    continue
                if tool.key in ("velocity", "migration"):
                    panel = d.navigate_to(tool.key)
                    self.assertTrue(panel.form.isVisible())
                    panel.close()
                    continue
                d.navigate_to(tool.key)
                if tool.key != "measure":
                    wait_until(d.result_current, message=lambda: (tool.key, d.message.text()))
                active = d.current_tool_key()
                self.assertIn(active, TOOLS_BY_KEY)
                if tool.key not in ("spectral", "attribute_pair", "radon_pair"):
                    self.assertEqual(active, tool.key)
                if tool.pair_method:
                    if tool.pair_method in signal:
                        self.assertEqual((d.page, d.kind), (SPECTRUM, signal[tool.pair_method]))
                        self.assertTrue(d.pair.active)
                        if d.kind == TIME_FREQ:
                            self.assertEqual(d.tf_method.currentData(), tool.pair_method)
                    else:
                        self.assertTrue(d.pair.field_active)
                        method = (d.wavefield.attribute_kind if d.wavefield.attributes else
                                  ("linear", "parabolic", "hyperbolic")[d.wavefield.radon])
                        self.assertEqual(method, tool.pair_method)
                elif tool.key in signal:
                    self.assertEqual((d.page, d.kind), (SPECTRUM, signal[tool.key]))
                    if d.kind == TIME_FREQ:
                        self.assertEqual(d.tf_method.currentData(), tool.key)
                elif tool.key in ("linear", "parabolic", "hyperbolic"):
                    self.assertEqual(d.wavefield.radon, ("linear", "parabolic", "hyperbolic").index(tool.key))
                elif tool.key in ("phase", "frequency", "envelope"):
                    self.assertTrue(d.wavefield.attributes)
                    self.assertEqual(d.wavefield.attribute_kind, tool.key)
                elif tool.key == "zero_offset":
                    self.assertEqual(d.page, ZERO_OFFSET)
                elif tool.key in ("measure", "region", "difference"):
                    self.assertEqual(d.page, dict(measure=MEASURE, region=REGION,
                                                  difference=DIFFERENCE)[tool.key])
                elif tool.key == "correlation":
                    self.assertTrue(d.wavefield.paired)
                elif tool.key == "spectral":
                    self.assertTrue(d.pair.active)
                elif tool.key in ("radon_pair", "attribute_pair"):
                    self.assertTrue(d.pair.field_active)
                    self.assertEqual(d.wavefield.attributes, tool.key == "attribute_pair")
                else:
                    self.assertEqual(d.page, DIAGNOSTIC)
                    self.assertEqual(d.diagnostic.metric, tool.key)
                self.assertEqual(d.size(), size)

    def test_region_survives_park_search_and_return(self):
        self.data(3)
        w = self.w
        w.open_analysis(tool="region")
        d = w._analysis
        d.source.setCurrentIndex(1)
        d.select_region((3, 15, 7, 86))
        wait_until(d.result_current)
        before = d.selection, d.clipboard_text
        d.park()
        p = self.finder(query="小波")
        key(p.query, Qt.Key_Return)
        wait_until(d.result_current)
        self.assertIs(w._analysis, d)
        self.assertFalse(d.parked)
        self.assertIsNotNone(d.morlet_omega)
        q = self.finder(d, "区域统计")
        QtTest.QTest.mouseClick(q.results.viewport(), Qt.LeftButton,
                                pos=q.results.visualItemRect(q.results.currentItem()).center())
        wait_until(d.result_current)
        self.assertEqual(d.source.currentIndex(), 1)
        self.assertEqual(before, (d.selection, d.clipboard_text))

    def test_restrictions_follow_loaded_data_and_clear(self):
        w = self.w
        w._append_dataset(synthetic_volume((1, 1, 80)), "", "t")
        p = self.finder(query="fk")
        self.assertIn("fk", p.reasons)
        self.assertIn("volume", p.reasons)
        self.assertNotIn("stft", p.reasons)
        p.run()
        self.assertTrue(p.isVisible())
        p.close()
        w.clear_data()
        self.data(4)
        p = self.finder(query="四宫格")
        self.assertEqual(p.selected(), "grid")
        self.assertNotIn("grid", p.reasons)
        p.run()
        self.assertFalse(w.section_grid.two_rows)
        self.assertFalse(p.isVisible())

    def test_last_request_wins_during_cold_start(self):
        self.data()
        w = self.w
        w.prepare_numerics()
        w.open_analysis(tool="stft")
        w.open_analysis(tool="cwt")
        self.assertTrue(w._open_when_ready)
        wait_until(lambda: w._analysis is not None and w._analysis.isVisible() and
                   w._analysis.result_current())
        self.assertEqual(w._analysis.tf_method.currentData(), "cwt")
        self.assertIsNone(w._requested_tool)

    def test_catalogue_memory_only_contains_valid_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = self.w
            w._settings = QtCore.QSettings(str(Path(tmp)/"finder.ini"), QtCore.QSettings.IniFormat)
            with patch.object(w.tools, "persist", True):
                w._settings.setValue("finder/pinned", '["fk","fk",{},42,"old"]')
                w._settings.setValue("finder/recent", "bad json")
                p = self.finder(query="很长的私有路径")
                self.assertEqual(p.library.pins, ["fk"])
                self.assertFalse(p.library.recent)
                p.query.setText("小波")
                key(p.query, Qt.Key_D, Qt.ControlModifier)
                self.assertEqual(json.loads(w._settings.value("finder/pinned")), ["cwt", "fk"])
                self.assertEqual(w._settings.value("finder/recent"), "bad json")
                p.close()

    def test_narrow_header_keeps_title_and_action_targets(self):
        w = self.w
        self.data()
        w._size_mode = "fixed"
        w.resize(700, 550)
        self.app.processEvents()
        self.assertGreater(w.file_label.width(), 30)
        targets = (w.file_label, w.btn_find, w.btn_open, w.btn_recent, w.btn_clear,
                   w.btn_analysis, w.btn_export)
        for a, b in zip(targets, targets[1:]):
            self.assertLess(a.geometry().right(), b.x())
        w.resize(1180, 700)
        self.app.processEvents()
        self.assertTrue(w.version_label.isVisible())
        self.assertGreater(w.btn_find.width(), 130)
