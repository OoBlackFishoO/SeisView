"""The simplified pages preserve full-precision results and leave the source alone."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from golden_utils import ensure_app, make_window, wait_until
from seisview import export, loaders, shearlet, style, velocity
from seisview.velocity_source import gather_headers
from seisview.volume import SeisVolume


class HeaderSuggestions(unittest.TestCase):
    def test_trace_order_delay_and_units(self):
        import segyio
        tf = segyio.TraceField
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"cmp.sgy"
            data = np.ones((2, 5, 60), np.float32)
            export.export(path, data, "sgy", dt_us=2000, dx=10., ds=20., with_coords=False)
            with segyio.open(path, "r+", ignore_geometry=True) as handle:
                handle.bin[segyio.BinField.MeasurementSystem] = 2
                for i in range(10):
                    handle.header[i].update({tf.TraceNumber: 5-i%5, tf.offset: (i-7)*100,
                                             tf.DelayRecordingTime: 10 if i >= 5 else i})
            key = loaders.source_version(path)
            delay, offsets, feet = gather_headers(path, key, 1, (60, 5), lambda: None)
            self.assertEqual(delay, 10)
            self.assertTrue(feet)
            np.testing.assert_allclose(offsets, np.arange(2, -3, -1)*30.48)
            self.assertIsNone(gather_headers(path, key, 0, (60, 5), lambda: None)[0])
            with self.assertRaises(ValueError):
                gather_headers(path, "stale", 0, (60, 5), lambda: None)

    def test_zero_headers_do_not_create_a_geometry(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"cmp.su"
            data = np.ones((1, 7, 80), np.float32)
            export.export(path, data, "su", dt_us=2000, dx=10., ds=10., with_coords=False)
            key = loaders.source_version(path)
            self.assertIsNone(gather_headers(path, key, 0, (80, 7), lambda: None)[1])


class ProcessingPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.w = w = make_window()
        motion = patch.object(style, "reduce_motion", True)
        motion.start()
        self.addCleanup(motion.stop)
        w._view3d_failed = True
        self.addCleanup(self.app.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        self.a, self.geom = velocity.example()

    def load_cmp(self):
        v = SeisVolume("CMP", np.stack([self.a.T, self.a.T*.7]), dt=.002)
        self.w._append_dataset(v, "", "cmp")
        self.w._on_mode("shot")
        return self.w.open_velocity()

    def start_trial(self, dialog):
        f = dialog.form
        f.zero.setText("40")
        f.step.setText("40")
        f.apply.click()
        wait_until(lambda: dialog.trial_result is not None)

    def test_trial_is_explicit_and_omitted_from_export_until_accepted(self):
        d = self.load_cmp()
        self.assertIs(d.window(), self.w._analysis)
        self.assertTrue(d.preview.isVisible())
        self.assertFalse(d.form.more.isVisible())
        self.assertFalse(d.form.step.text())
        self.start_trial(d)
        self.assertTrue(d.trial_bar.isVisible())
        self.assertFalse(d.plots.spectrum.card.isVisible())
        self.assertFalse(d.pick_card.isVisible() or d.controls.isVisible())
        self.assertEqual(d.picks, ())
        self.assertIsNone(d.corrected)
        self.assertNotIn("nmo", d.snapshot().arrays())
        self.assertFalse(d.actions["csv"].isEnabled() or d.actions["png"].isEnabled())
        self.assertTrue(d.actions["npz"].isEnabled())
        i, j = np.unravel_index(np.nanargmax(d.spectrum.semblance), d.spectrum.semblance.shape)
        self.assertEqual(d.trial, (d.spectrum.time[i], d.spectrum.velocity[j]))
        scan = d.spectrum
        d.adjust.click()
        d.plots.picked.emit(.4, 1600)
        d.plots.picked.emit(.84, 2200)
        wait_until(lambda: d.trial_result is not None)
        self.assertEqual(d.trial, (.84, 2200))
        np.testing.assert_array_equal(d.trial_result.velocity, 2200.)
        preview = d.trial_result.gather
        d.accept_trial.click()
        wait_until(d.result_current)
        self.assertIsNone(d.trial)
        self.assertEqual(d.picks, ((.84, 2200.),))
        self.assertIs(d.spectrum, scan)
        np.testing.assert_array_equal(preview, d.snapshot().arrays()["nmo"])
        self.assertTrue(d.actions["csv"].isEnabled())
        d.undo.click()
        self.assertFalse(d.picks or d.trial)
        self.assertIsNone(d.corrected)
        d.redo.click()
        wait_until(d.result_current)
        self.assertEqual(d.picks, ((.84, 2200.),))

    def test_discard_without_creating_history_and_keep_own_draft_per_slice(self):
        d = self.load_cmp()
        self.start_trial(d)
        d.discard.click()
        self.assertTrue(d.adjust.isChecked())
        self.assertFalse(d.picks or d.trial or d.history)
        self.assertIsNone(d.plots.correction)
        d.add_pick(.84, 2200)
        wait_until(d.result_current)
        page = self.w._analysis.processing
        pos = page.navigation.index.value()
        page.navigation.index.setValue(1-pos)
        other = page.panel
        self.assertIsNot(d, other)
        self.assertTrue(other.form.isVisible())
        self.start_trial(other)
        other.add_pick(.4, 1600)
        wait_until(other.result_current)
        page.navigation.index.setValue(pos)
        wait_until(page.panel.result_current)
        self.assertEqual(page.panel.picks, ((.84, 2200.),))
        self.assertEqual(self.w.pos["shot"], pos)

    def test_example_works_without_replacing_the_input(self):
        d = self.load_cmp()
        d.form.step.setText("50")
        d.form.demo.click()
        wait_until(lambda: QtWidgets.QApplication.activeModalWidget() is not None)
        demo = QtWidgets.QApplication.activeModalWidget()
        wait_until(demo.result_current)
        self.assertEqual(demo.picks, velocity.EXAMPLE_PICKS)
        self.assertTrue(demo.isWindow())
        demo.close()
        self.assertTrue(d.form.isVisible())
        self.assertEqual(d.form.step.text(), "50")
        self.assertIsNone(d.geometry_spec)
        self.assertEqual(len(self.w.datasets), 1)

    def test_shearlet_full_route_and_preservation_of_roi(self):
        a = shearlet.example()
        vol = SeisVolume("directions", np.stack([a.T, a.T*.8]))
        self.w._append_dataset(vol, "", "directions")
        self.w.open_analysis(tool="linear")
        inspector = self.w._analysis
        inspector.select_region((2, 60, 70, 275))
        wait_until(inspector.result_current, message=lambda: inspector.message.text())
        original = inspector.selection, inspector.index.value()
        inspector.wavefield.tools.items["shearlet"].click()
        page = inspector.processing
        d = page.panel
        wait_until(d.result_current)
        self.assertIs(d.window(), inspector)
        self.assertEqual(inspector.current_tool_key(), "shearlet")
        self.assertFalse(d.controls.isVisible() or d.views.button(0).isVisible())
        d.raw.draw.click()
        self.assertTrue(d.raw.draw.isChecked())
        d.raw.cancel()
        d.raw.drawn.emit(20, -10)
        wait_until(d.result_current)
        self.assertEqual(d.component.band.slope, -.5)
        d.views.button(2).click()
        np.testing.assert_allclose(d.output.image.image+d.component.reconstructed,
                                   d.frame.data, atol=1.e-13)
        d.advanced.click()
        d.views.button(0).click()
        d.advanced.click()
        self.assertEqual(d.views.checkedId(), 1)
        page.navigation.index.setValue(1-original[1])
        wait_until(page.panel.result_current)
        page.panel.close()
        self.assertIsNone(inspector.processing)
        self.assertTrue(inspector.regular.isVisible())
        self.assertEqual((inspector.selection, inspector.index.value()), original)
        self.assertIsNone(self.w._shearlet_window)

    def test_peer_transform_keeps_processing_volume_and_local_slice(self):
        for name in ("A", "B"):
            v = SeisVolume(name, np.stack([self.a.T, self.a.T*.7]), dt=.002)
            self.w._append_dataset(v, "", name)
        self.w._on_mode("shot")
        self.w.open_analysis(tool="linear")
        d = self.w._analysis
        d.source.setCurrentIndex(0)
        d.index.setValue(0)
        before = [dict(ds.pos) for ds in self.w.datasets]
        d.wavefield.tools.items["shearlet"].click()
        page = d.processing
        page.picker.setCurrentIndex(1)
        page.navigation.index.setValue(1)
        page.tabs.items["velocity"].click()
        page.tabs.items["hyperbolic"].click()
        self.app.processEvents()
        self.assertEqual((d.source.currentIndex(), d.index.value()), (1, 1))
        self.assertIs(d.vol, self.w.datasets[1].vol)
        self.assertEqual([dict(ds.pos) for ds in self.w.datasets], before)

    def test_methods_search_and_switching_back_to_regular_tabs(self):
        d = self.load_cmp()
        inspector = self.w._analysis
        page = inspector.processing
        for _ in range(2):
            page.methods.button(1).click()
            wait_until(page.panel.result_current)
            self.assertEqual(inspector.current_tool_key(), "shearlet")
            page.methods.button(2).click()
            self.assertTrue(page.panel.form.isVisible())
        inspector.btn_find.click()
        popup = inspector.btn_find.popup
        popup.query.setText("剪切波")
        self.app.processEvents()
        popup.run()
        wait_until(page.panel.result_current)
        page.categories.button(0).click()
        wait_until(inspector.result_current)
        self.assertTrue(inspector.btn_find.isVisible())
        self.assertIsNone(inspector.processing)
        self.assertIsNone(self.w._velocity_window)
        self.assertIsNone(self.w._shearlet_window)

    def test_transform_actions_stay_in_order_and_wrap_parameters_on_a_small_screen(self):
        self.load_cmp()
        d = self.w._analysis
        d.resize(1140, 700)
        self.app.processEvents()

        def positions(tabs):
            self.assertEqual(tuple(tabs.items), ("linear", "parabolic", "hyperbolic",
                                                 "shearlet", "velocity", "migration"))
            self.assertFalse(any(b.text() == "剖面工具" for b in d.findChildren(QtWidgets.QPushButton)))
            return [item.mapTo(d, QtCore.QPoint()).x() for item in tabs.items.values()]

        tabs = d.processing.tabs
        original = positions(tabs)
        tabs.items["migration"].click()
        self.assertTrue(self.w._migration_window.isVisible())
        self.w._migration_window.close()
        self.assertEqual(d.current_tool_key(), "velocity")
        tabs.items["hyperbolic"].click()
        self.app.processEvents()
        panel = d.wavefield
        self.assertEqual(d.current_tool_key(), "hyperbolic")
        self.assertEqual(positions(panel.tools), original)
        d.resize(900, 540)
        self.app.processEvents()
        self.assertTrue(panel.parameter_line.count())
        self.assertGreater(panel.parameters.y(), panel.tools.geometry().bottom())
        for item in panel.tools.items.values():
            self.assertGreaterEqual(item.width(), item.minimumSizeHint().width())
        d.resize(1440, 720)
        self.app.processEvents()
        self.assertFalse(panel.parameter_line.count())
        self.assertGreater(panel.parameters.x(), panel.tools.geometry().right())

    def test_interrupted_options_preserve_plot_and_sync_the_coefficient_button(self):
        d = self.load_cmp()
        inspector = self.w._analysis
        inspector.processing.tabs.items["shearlet"].click()
        p = inspector.processing.panel
        wait_until(p.result_current)
        self.app.processEvents()
        p.raw.vb.setRange(xRange=(6., 25.), yRange=(210., 410.), padding=0)
        previous = p.raw.vb.viewRange()
        result = p.component
        anchor = p.advanced.geometry()
        size = inspector.size()
        anim = p.drawer.animation
        with patch.object(style, "reduce_motion", False):
            p.advanced.click()
            anim.setCurrentTime(anim.duration()//2)
            half = p.drawer.height()
            self.assertGreater(half, 0)
            self.assertLess(half, p.controls.sizeHint().height())
            self.assertGreater(p.coefficients.width(), 0)
            self.assertLess(p.coefficients.width(), p.views.button(0).sizeHint().width())
            p.advanced.click()
            self.assertEqual(anim.direction(), QtCore.QAbstractAnimation.Backward)
            self.assertEqual(half, p.drawer.height())
            anim.setCurrentTime(anim.duration()//4)
            self.assertLess(p.drawer.height(), half)
            p.advanced.click()
            anim.setCurrentTime(anim.duration())
            self.app.processEvents()
            self.assertEqual(p.controls.y(), 0)
            self.assertTrue(p.views.button(0).isVisible())
            self.assertEqual(anchor, p.advanced.geometry())
        p.advanced.click()
        self.app.processEvents()
        self.assertEqual(p.drawer.height(), 0)
        self.assertFalse(p.controls.isVisible() or p.views.button(0).isVisible())
        self.assertEqual(inspector.size(), size)
        self.assertIs(result, p.component)
        np.testing.assert_allclose(p.raw.vb.viewRange(), previous)
        np.testing.assert_allclose(p.output.vb.viewRange(), previous)

    def test_split_motion_reverses_without_recomputing_or_moving_window(self):
        d = self.load_cmp()
        self.start_trial(d)
        w = self.w._analysis
        w.resize(1140, 700)
        self.app.processEvents()
        geom = w.geometry()
        width = d.plots.raw.width()
        d.plots.raw.vb.setRange(xRange=(5, 25), yRange=(210, 740), padding=0)
        span = d.plots.raw.vb.viewRange()
        scan, trial, generation = d.spectrum, d.trial_result, d.generation
        with patch.object(style, "reduce_motion", False):
            d.adjust.click()
            anim = d.split_motion
            anim.setCurrentTime(anim.duration()//2)
            self.app.processEvents()
            midway = d.plots.raw.width()
            self.assertLess(midway, width)
            progress = d.plots.split_progress
            d.adjust.click()
            self.assertAlmostEqual(progress, d.plots.split_progress)
            wait_until(lambda: not d.plots.spectrum.card.isVisible())
            self.app.processEvents()
            self.assertEqual(d.plots.raw.width(), width)
            d.adjust.click()
            wait_until(lambda: d.plots.split_progress == 1)
            self.app.processEvents()
            self.assertLess(d.plots.raw.width(), midway)
            self.assertEqual(d.generation, generation)
            self.assertIs(scan, d.spectrum)
            self.assertIs(trial, d.trial_result)
            self.assertEqual(w.geometry(), geom)
            np.testing.assert_allclose(d.plots.raw.vb.viewRange(), span)
        d.adjust.click()
        self.assertEqual(d.plots.split_progress, 0)

    def test_scan_settings_expand_without_replacing_the_current_trial(self):
        d = self.load_cmp()
        self.start_trial(d)
        trial, spectrum = d.trial_result, d.spectrum
        d.advanced.click()
        self.app.processEvents()
        self.assertTrue(d.controls.isVisible())
        self.assertEqual(d.controls.y(), 0)
        self.assertGreater(d.drawer.height(), d.controls.height())
        d.advanced.click()
        self.assertEqual(d.drawer.height(), 0)
        self.assertIs(d.trial_result, trial)
        self.assertIs(d.spectrum, spectrum)

    def test_drawers_keep_axes_and_trial_actions_inside_a_short_window(self):
        d = self.load_cmp()
        window = self.w._analysis
        window.setMinimumSize(872, 429)
        window.resize(872, 429)
        d.form.details.setChecked(True)
        self.app.processEvents()
        scroll = d.form.findChild(QtWidgets.QScrollArea, "GatherFields")
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        self.assertTrue(d.form.rect().contains(d.form.apply.geometry()))
        self.start_trial(d)
        d.advanced.click()
        d.adjust.click()
        self.app.processEvents()

        def check_axes(panel):
            self.assertTrue(panel.isVisible())
            self.assertGreaterEqual(panel.height(), 92)
            self.assertTrue(panel.pages.rect().contains(panel.geometry()),
                            (panel.pages.rect(), panel.geometry(), panel.card.size(), window.minimumSizeHint()))
            self.assertTrue(panel.card.rect().contains(panel.pages.geometry()))

        for plot in d.plots.views:
            check_axes(plot)
        self.assertTrue(d.trial_bar.isVisible() and d.accept_trial.isEnabled())
        self.assertGreater(d.export_button.x(), d.trial_bar.geometry().right())
        window.resize(1140, 700)
        self.app.processEvents()
        self.assertTrue(d.plots.spectrum.note.isVisible())
        self.assertGreater(d.export_button.y(), d.trial_bar.geometry().bottom())
        window.resize(872, 429)
        window.processing.tabs.items["shearlet"].click()
        p = window.processing.panel
        wait_until(p.result_current)
        p.advanced.click()
        p.levels.button(3).click()
        wait_until(p.result_current)
        self.app.processEvents()
        check_axes(p.raw)
        check_axes(p.output)
        self.assertEqual(window.size(), QtCore.QSize(872, 429))

    def test_header_offsets_require_confirmation_before_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"gather.sgy"
            export.export(p, self.a.T[None], "sgy", dt_us=2000, dx=40., ds=40., with_coords=True)
            vol = SeisVolume("CMP", self.a.T[None].copy(), **loaders.load_meta(p, ""))
            self.w._append_dataset(vol, str(p), "A")
            d = self.w.open_velocity()
            wait_until(lambda: d.header_worker is None)
            self.assertIsNone(d.geometry_spec)
            self.assertTrue(d.form.isVisible())
            self.assertEqual(float(d.form.step.text()), 40.)
            self.assertFalse(d.result_current())
            d.form.apply.click()
            wait_until(lambda: d.trial_result is not None)
            self.assertEqual(d.geometry_spec.offsets, tuple(np.arange(41)*40))
