"""Native desktop smoke check for the frozen executable. Uses only synthetic data."""
from pathlib import Path
from time import perf_counter
import traceback
import sys

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets


def run(win, folder, splash=None):
    app = QtWidgets.QApplication.instance()
    folder = Path(folder)
    report = folder / "check.log"

    def log(*args):
        with report.open("a", encoding="utf8") as stream:
            print(*args, file=stream, flush=True)

    def settle(ms=320):
        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def capture(name):
        image = win.grab()
        if win.view3d is not None and win.view3d.isVisible():
            painter = QtGui.QPainter(image)
            try:
                origin = win.view3d.mapTo(win, QtCore.QPoint())
                painter.drawImage(QtCore.QRect(origin, win.view3d.size()), win.view3d.grabFramebuffer())
            finally:
                painter.end()
        image.save(str(folder / f"{name}.png"))

    def verify_gl(name):
        view = win.view3d
        assert view is not None and view.isValid() and view.isVisible(), win.status.text()
        assert len(view._faces) == 3
        img = view.grabFramebuffer()
        assert not img.isNull()
        pixels = np.frombuffer(img.constBits(), dtype=np.uint8).reshape(-1, 4)
        log(name, img.size(), "RGB spread", pixels[:, :3].std().round(2))
        assert pixels[:, :3].std() > 10
        img.save(str(folder / f"{name}-gl.png"))
        return img

    def exercise(three):
        header = win.slice_header
        pos = header.mapToGlobal(header.rect().center())
        area = win.workspace
        win._begin_drag(header, win.slice_wrap, pos)
        size = win.size()
        win._move_drag(area.mapToGlobal(area.rect().center()))
        settle(230)
        root = win.work_tree
        times = []
        for fraction in np.linspace(.08, .92, 55):
            x, y = (fraction, .15) if three else (.5, fraction)
            dest = area.mapToGlobal(QtCore.QPoint(int(x*area.width()), int(y*area.height())))
            start = perf_counter()
            win._move_drag(dest)
            app.processEvents()
            times.append((perf_counter()-start)*1000)
            assert root is win.work_tree
            settle(12)
        log("drag", len(win._layout_vis())+1, "ms p50/p95/max",
            np.percentile(times, [50, 95, 100]).round(2), "stable size", size == win.size(), win.left_body.viewport().width())
        assert win._drag.get("intent"), win._drag
        win._finish_drag(dest)
        settle(500)
        assert area._preview is None and len(win._layout_vis()) == 2+int(three)
        capture("docked3" if three else "docked2")

    try:
        log("frozen", getattr(sys, "frozen", False), app.platformName(), win.screen().size(), "DPR", win.devicePixelRatioF())
        assert app.platformName() == "windows" and win.windowHandle().isExposed()
        assert win.btn_sample.isVisible() and win.btn_compare_sample.isVisible()
        assert win.welcome_settings.isVisible() and not win.body_split.isVisible()
        capture("welcome")
        from .about import AboutDialog, ROOT
        from . import __version__
        about = AboutDialog(win)
        about.show()
        settle(120)
        assert about.versions.currentText() == "v" + __version__
        assert "v0.6.10" in about.previous.text() and "f-k" in about.details.toPlainText()
        assert about.manager is None and (ROOT / "LICENSE").read_text(encoding="utf8").startswith("MIT")
        about.grab().save(str(folder / "about.png"))
        about.versions.setCurrentIndex(1)
        assert "v0.5.0" in about.previous.text() and "Ctrl+N" in about.details.toPlainText()
        about.close()
        about.deleteLater()
        log("offline about, stable history and bundled license passed")
        win.btn_compare_sample.click()
        settle(650)
        assert len(win.datasets) == 2
        assert win.left_wrap.isVisible() and not win.slice_empty.isVisible()
        assert np.array_equal(win.datasets[0].vol.data * 2, win.datasets[1].vol.data)
        if win.tools.scale.isVisible():
            assert win.tools.scale.width() >= win.tools.scale.sizeHint().width()
            if win._clim[0] == -win._clim[1]:
                assert "±" in win.tools.scale.text()
        assert win.btn_open.popupMode() == QtWidgets.QToolButton.MenuButtonPopup
        button = win.tools.source_buttons[0]
        pos = button.rect().center()
        app.sendEvent(button, QtGui.QEnterEvent(pos, button.mapTo(win, pos), button.mapToGlobal(pos)))
        assert button.more.isVisible() and not button.toolTip()
        capture("comparison")
        app.sendEvent(button, QtCore.QEvent(QtCore.QEvent.Leave))

        def move_mouse(view, point):
            target = view.viewport()
            app.sendEvent(target, QtGui.QMouseEvent(
                QtCore.QEvent.MouseMove, point, target.mapToGlobal(point),
                QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))

        view = win.panels[0].view
        win._on_pick(0, win.vol.nr-1, 100)
        settle(160)
        point = QtCore.QPoint(round(view._line_pixel_x()), view.image_rect().center().y())
        move_mouse(view, point)
        assert view._tag.isVisible() and not win.panels[1].view._tag.isVisible()
        rect = view._tag.sceneBoundingRect()
        assert rect.right() < point.x() and view.getViewBox().sceneBoundingRect().contains(rect)
        capture("line-hover")
        move_mouse(view, view.image_rect().center())
        assert not view._tag.isVisible()
        win._on_pick(1, 36, 175)
        log("reference hover and edge alignment passed")
        from .analysis_dialog import TIME_FREQ, FK, REGION, MEASURE
        assert win.btn_analysis.isVisible()
        settle(550)
        assert win._analysis and not win._analysis.isVisible()
        start = perf_counter()
        win.btn_analysis.click()
        inspector = win._analysis
        app.processEvents()
        log("analysis first paint ms", round((perf_counter()-start)*1000))
        settle()
        assert len(inspector.spectrum.sample_data[0]) == 2
        inspector.showMinimized()
        settle()
        assert inspector.isMinimized() and win.isEnabled() and not inspector.isModal()
        win.btn_analysis.click()
        settle()
        assert win._analysis is inspector and not inspector.isMinimized()
        log("analysis minimize and restore passed")

        def drag_section(start, end):
            section = inspector.section
            target = section.viewport()
            for kind, xy in ((QtCore.QEvent.MouseButtonPress, start),
                             (QtCore.QEvent.MouseMove, end),
                             (QtCore.QEvent.MouseButtonRelease, end)):
                p = section.mapFromScene(section.vb.mapViewToScene(QtCore.QPointF(*xy)))
                left, none = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
                app.sendEvent(target, QtGui.QMouseEvent(
                    kind, QtCore.QPointF(p), QtCore.QPointF(target.mapToGlobal(p)),
                    none if kind == QtCore.QEvent.MouseMove else left,
                    none if kind == QtCore.QEvent.MouseButtonRelease else left, QtCore.Qt.NoModifier))
            settle(180)

        drag_section((30, 80), (53, 290))
        assert inspector.trace == 53
        np.testing.assert_allclose(inspector.section.viewRange(), inspector.section.full)
        move_mouse(inspector.spectrum, inspector.spectrum.mapFromScene(
            inspector.spectrum.vb.sceneBoundingRect().center()))
        assert inspector.readout.isVisible() and "Hz" in inspector.readout.frequency.text()
        inspector.grab().save(str(folder / "amplitude.png"))
        for kind, name in ((TIME_FREQ, "time-frequency"), (FK, "fk")):
            inspector.kinds.button(kind).click()
            settle()
            assert inspector.action.isEnabled() and inspector.spectrum.bar.isVisible()
            inspector.grab().save(str(folder / (name + ".png")))
            plot = inspector.spectrum
            assert len(plot.samples) == 2
            np.testing.assert_allclose([s.db.max() for s in plot.samples], [-6.0206, 0.], atol=.001)
            assert plot.vb.height() > .65*plot.viewport().height()
            plot.vb.scaleBy((.7, .7))
            zoom = plot.vb.viewRange()
            first = inspector.source.currentIndex()
            window = inspector.selection
            start = perf_counter()
            assert inspector.cycle.shortcut().toString() == "Ctrl+Tab"
            inspector.cycle.click()
            assert inspector.cycle.shortcut().toString() == "Ctrl+Tab"
            app.processEvents()
            log(name, "cycle ms", round((perf_counter()-start)*1000))
            assert inspector.source.currentIndex() == 1-first and inspector.selection == window
            np.testing.assert_array_equal(inspector.section.face,
                                          win.datasets[1-first].vol.slice_view(inspector.mode, inspector.index.value()))
            assert plot.sample_data[0] is plot.samples[1-first]
            np.testing.assert_allclose(plot.vb.viewRange(), zoom)
            inspector.grab().save(str(folder / (name + "-switched.png")))
            inspector.cycle.click()
            np.testing.assert_allclose(plot.vb.viewRange(), zoom)
            move_mouse(plot, plot.mapFromScene(plot.vb.sceneBoundingRect().center()))
            assert all(line.isVisible() for line in plot.cursors)
            values = [field.text() for _, field in inspector.readout.fields if field.isVisible()]
            assert len(values) == 2 and all("dB" in value for value in values)
            inspector.grab().save(str(folder / (name + "-cursor.png")))
            move_mouse(plot, QtCore.QPoint(1, 1))
            assert not any(line.isVisible() for line in plot.cursors)
            assert values == [field.text() for _, field in inspector.readout.fields if field.isVisible()]
            plot.reset()
            plot.save_png(folder / (name + "-plot.png"), inspector.caption)
            log(name, "single map, synchronized switch, shared dB, zoom, cursor and PNG passed")
        inspector.pages.button(1).click()
        inspector.methods.button(MEASURE).click()
        inspector.pick((1, 35))
        inspector.pick((31, 98))
        settle()
        assert "2976.19 m/s" in inspector.clipboard_text
        inspector.grab().save(str(folder / "measurement.png"))
        vb = inspector.section.vb
        vb.scaleBy((.45, .45))
        vb.translateBy(x=400, y=-1000)
        for (lo, hi), (a, b) in zip(vb.viewRange(), inspector.section.full):
            assert a <= lo < hi <= b
        vb.scaleBy((8, 8))
        np.testing.assert_allclose(vb.viewRange(), inspector.section.full)
        inspector.methods.button(REGION).click()
        settle()
        assert not inspector.readout.isVisible() and not inspector.select.isVisible()
        drag_section((8, 100), (55, 460))
        assert inspector.selection[:2] == (8, 55)
        drag_section((30, 300), (34, 333))
        assert inspector.selection[:2] == (12, 59)
        assert all(ds.vol.name in inspector.clipboard_text for ds in win.datasets)
        assert "50.000%" in inspector.clipboard_text
        inspector.grab().save(str(folder / "statistics.png"))
        saved = inspector.selection
        inspector.methods.button(MEASURE).click()
        assert inspector.points == [(1, 35), (31, 98)]
        inspector.methods.button(REGION).click()
        assert inspector.selection == saved
        inspector.close()
        log("analysis passed: FFT, STFT, f-k PNG, measurement and regional comparison")
        from .widgets import ExportDialog
        from .figure_marks import Mark
        pair = ExportDialog([dict(label=ds.key, vol=ds.vol, pos=ds.pos) for ds in win.datasets],
                            win.active, folder, "pair", line_styles=win.line_styles, parent=win)
        pair.studio.bind(win.export_service.preview_figure, win.render_slots())
        pair.content_ctl.set_value("slice_image")
        pair._on_content()
        pair.show()
        settle()
        assert pair.dataset_scope() == "all"
        pair.studio.source.setCurrentIndex(0)
        pair.studio.canvas.commit([Mark("arrow")])
        pair.studio.source.setCurrentIndex(1)
        assert not pair.studio.canvas.marks
        pair.studio.canvas.commit([Mark("zoom")])
        settle()
        pair.grab().save(str(folder / "batch.png"))
        assert len(win.export_service.export_figures(pair, lambda *_: None)) == 2
        pair.content_ctl.set_value("wiggle_image")
        pair._on_content()
        pair.btn_lines.click()
        pair.line_style_editor.names[0].setText("原始记录")
        pair.legend_pos.setCurrentIndex(pair.legend_pos.findData("bottom_left"))
        settle()
        assert not pair.studio.canvas.image.isNull()
        pair.grab().save(str(folder / "overlay.png"))
        pair.close()
        pair.deleteLater()
        log("batch marks, waveform overlay and custom legend passed")
        assert not win.panels[1].remove_source.toolTip()
        win.tools.set_alias(1, "双倍振幅")
        assert "双倍振幅" in win.tools.source_buttons[1].text()
        win.btn_clear.click()
        settle()
        assert win._cleared and "最近文件" in win.status.text()
        capture("undo-clear")
        win._fill_recent_menu()
        win.recent_menu.actions()[0].trigger()
        settle()
        assert win.datasets[1].alias == "双倍振幅"
        win.tools.set_alias(1, "")
        assert len(win.datasets) == 2 and np.array_equal(win.datasets[0].vol.data * 2, win.datasets[1].vol.data)
        log("restore both example datasets after clear passed")
        from .sample import build_sample_volume
        win._append_dataset(build_sample_volume(), "", "C")
        settle(500)
        win.btn_analysis.click()
        triple = win._analysis
        triple.kinds.button(FK).click()
        settle()
        assert len(triple.spectrum.samples) == 3
        start_index = triple.source.currentIndex()
        for step in (1, 2, 3):
            triple.cycle.click()
            i = (start_index + step) % 3
            assert triple.source.currentIndex() == i
            assert triple.spectrum.sample_data[0] is triple.spectrum.samples[i]
            app.processEvents()
        log("three-source cycle passed")
        move_mouse(triple.spectrum, triple.spectrum.mapFromScene(triple.spectrum.vb.sceneBoundingRect().center()))
        assert all("dB" in field.text() for _, field in triple.readout.fields)
        triple.grab().save(str(folder / "fk-three.png"))
        assert triple.diff_tab.isEnabled()
        triple.diff_tab.click()
        settle()
        diff = triple.difference
        assert diff.isVisible() and len(diff.pairs) == 3
        np.testing.assert_allclose(diff.delta, diff.arrays[0])
        assert diff.bar.levels == win._clim
        triple.grab().save(str(folder / "difference-shared.png"))
        original = win.cmap_combo.cmap()
        raw_delta = diff.delta.copy()
        stats = diff.summary.text()
        for cmap in ("gray", original):
            win.cmap_combo.set_cmap(cmap)
            settle(100)
            for slot, image in zip(diff.indices, diff.images[:2]):
                np.testing.assert_array_equal(image.image, win.panels[slot].view._img.image)
        win.chk_agc.click()
        settle(120)
        assert "未用 AGC" in diff.scale.text()
        np.testing.assert_array_equal(raw_delta, diff.delta)
        assert stats == diff.summary.text()
        win.chk_agc.click()
        settle(120)
        assert diff.bar.levels == win._clim
        log("split open, hover actions, matched section colors and raw difference under AGC passed")
        diff.pair.button(2).click()
        initial = diff.delta.copy()
        diff.swap.click()
        np.testing.assert_allclose(diff.delta, -initial)
        before = diff.images[1].image.copy()
        diff.preset.setCurrentIndex(2)
        assert np.isclose(diff.bar.value, np.nanpercentile(abs(diff.delta), 99))
        center = diff.bar.rect().center()
        previous = diff.bar.value
        app.sendEvent(diff.bar, QtGui.QWheelEvent(center, diff.bar.mapToGlobal(center),
                      QtCore.QPoint(), QtCore.QPoint(0, 120), QtCore.Qt.NoButton,
                      QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False))
        settle(80)
        assert diff.bar.value < previous and diff.preset.currentText() == "自定义"
        app.sendEvent(diff.bar, QtGui.QMouseEvent(QtCore.QEvent.MouseButtonDblClick,
                      center, diff.bar.mapToGlobal(center), QtCore.Qt.LeftButton,
                      QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
        assert diff.bar.value == diff.peak
        diff.limit.setText("0.32")
        diff.limit.editingFinished.emit()
        np.testing.assert_array_equal(before, diff.images[1].image)
        diff.views[0].scaleBy((.8, .8))
        settle()
        np.testing.assert_allclose(diff.views[2].viewRange(), diff.views[0].viewRange())
        move_mouse(diff.plots[2], diff.plots[2].viewport().rect().center())
        assert "差值 (" in diff.readout.text()
        assert diff.fit_button.isVisible()
        triple.grab().save(str(folder / "difference.png"))
        diff.fit_button.click()
        settle(80)
        assert not diff.fit_button.isVisible()
        for box in diff.views:
            np.testing.assert_allclose(box.viewRange(), [[0, diff.delta.shape[1]], [0, diff.delta.shape[0]]])
        triple.pages.button(0).click()
        assert triple.source.isVisible()
        log("embedded difference, pair, reverse, independent scale, linked readout passed")
        triple.close()
        views = [panel.view for panel in win.panels]
        x0, x1, y0, y1 = views[1]._extent
        views[1].setRange(xRange=(x0, x1*.6), yRange=(y0, y1*.8), padding=0)
        win._on_pick(2, 17, 80)
        settle()
        assert len({v._line.getXPos() for v in views}) == 1
        assert all(np.allclose(v.viewRange(), views[2].viewRange()) for v in views)
        capture("linked-views")
        win.panels[1].remove_source.click()
        settle()
        assert len(win.datasets) == 2 and win.datasets[win.active].key == "C"
        log("three synchronized views and removal passed")
        win.clear_data()
        settle()
        win.btn_sample.click()
        settle(650)
        assert len(win.datasets) == 1
        win.open_analysis()
        settle(180)
        assert win._analysis.diff_tab.isHidden()
        win._analysis.grab().save(str(folder / "single-analysis.png"))
        win._analysis.close()
        log("sample comparison and single volume passed")
        if "right" in win._layout_vis():
            win._toggle_content("right")
            settle()
        log("layout", win._layout_vis())
        for control in (win.speed_combo, win.slice_slider, win.btn_play, win.chk_loop):
            assert control.width() >= min(control.minimumSizeHint().width(), control.maximumWidth()), control
        assert win.slice_slider.rect().contains(win.slice_slider.editor.geometry())
        log("transport rows", 1 + int(win.tools.wrapped), "track", win.playhead.width())
        capture("initial")
        anchor = win.btn_left_dock.mapToGlobal(QtCore.QPoint())
        original_width = win.width()
        for _ in range(2):
            frames = []
            win.btn_left_dock.click()
            animation = win.sidebar._left_anim or win._size_anims.get(id(win.body_split))
            if animation:
                animation.valueChanged.connect(lambda _: frames.append(
                    (perf_counter(), win.left_wrap.width(), win.workspace.width())))
            settle(350)
            if len(frames) > 1:
                intervals = np.diff([t for t, _, _ in frames]) * 1000
                log("sidebar frames", len(frames), "ms median/max", np.round(
                    [np.median(intervals), max(intervals)], 2), "workspace width range",
                    np.ptp([w for _, _, w in frames]))
            assert win.btn_left_dock.mapToGlobal(QtCore.QPoint()) == anchor
        for delay in (40, 50, 50, 350):
            win.btn_left_dock.click()
            settle(delay)
        assert not win._left_animating and win.btn_left_dock.mapToGlobal(QtCore.QPoint()) == anchor
        assert win.work_host.layout().isEnabled()
        assert abs(win.width()-original_width) <= 1, (win.width(), original_width)
        log("sidebar button stayed at", anchor, "width restored", win.width())
        before = win.body_split.sizes()
        win.focus_action.trigger()
        settle()
        assert win.slice_holder.isVisible() and not win.left_wrap.isVisible()
        assert not win.trace_holder.isVisible() and win.btn_play.isVisible()
        capture("focus")
        win.focus_action.trigger()
        settle()
        assert win.trace_holder.isVisible() and win.body_split.sizes() == before
        win.target_index.setValue(7)
        win.slice_slider.editor.setValue(5)
        settle()
        assert win.pos["shot"] == 5 and win.pos["recv"] == 7
        log("focus restored", before, "S", win.pos["shot"], "R", win.pos["recv"])
        exercise(False)
        win._toggle_content("right")
        settle(750)
        capture("volume")
        initial = verify_gl("before")
        win.view3d.focus_face("time")
        settle(120)
        win.view3d.reset_view()
        settle(600)
        assert win.view3d.opts["elevation"] == 22.0, "Camera still animating after reset"
        win.view3d.orbit(35, -12)
        settle()
        rotated = verify_gl("orbit")
        assert initial != rotated
        watch = (win.left_body.viewport(), win.workspace, win.view3d, win.trace_view)
        interrupted = []
        widths = {watch[0].width()}

        class Monitor(QtCore.QObject):
            def eventFilter(self, obj, ev):
                if ev.type() in (QtCore.QEvent.Hide, QtCore.QEvent.PlatformSurface):
                    interrupted.append((type(obj).__name__, ev.type().name))
                if ev.type() == QtCore.QEvent.Resize and obj is watch[0]:
                    widths.add(obj.width())
                return False

        monitor = Monitor()
        for widget in watch:
            widget.installEventFilter(monitor)
        actions = (win.btn_scales.click, win.btn_render.click, win.chk_agc.click,
                       lambda: win.cmap_combo.set_cmap("gray"), win.chk_agc.click,
                       lambda: win.clim_combo.setCurrentIndex(win.clim_combo.findData("manual")),
                   lambda: win._set_all_groups(False), lambda: win._set_all_groups(True))
        names = ("scales", "render", "AGC on", "gray", "AGC off", "manual", "fold", "expand")
        for name, action in zip(names, actions):
            start = perf_counter()
            action()
            app.processEvents()
            log("setting", name, round((perf_counter()-start)*1000, 2), win.size())
            settle(300)
        for widget in watch:
            widget.removeEventFilter(monitor)
        log("viewport widths", sorted(widths), "surface interruptions", interrupted)
        assert len(widths) == 1 and not interrupted
        capture("settings")
        assert rotated != verify_gl("changed")
        exercise(True)
        verify_gl("docked")
        win._toggle_content("right")
        settle()
        win._toggle_content("right")
        settle(650)
        verify_gl("reopened")
        d = ExportDialog([dict(label=ds.key, vol=ds.vol, pos=ds.pos) for ds in win.datasets],
                         win.active, folder, "demo", line_styles=win.line_styles, parent=win)
        d.studio.bind(win.export_service.preview_figure, win.render_slots())
        d.content_ctl.set_value('slice_image')
        d._on_content()
        d.show()
        settle(500)
        assert not d.studio.ai.isVisible() and not d.tick_options.isVisible()
        assert not d.sheet.share_axes.isChecked()
        for i in (0, 3, 2, 1):
            d.sheet.shapes.button(i).click()
            if i == 3:
                d.sheet.share_axes.click()
            settle(400)
            opt = d.figure_options()
            d.studio.buttons["column"].click()
            d.studio.buttons["default"].click()
            assert d.figure_options() == opt and d.auto_frame.isChecked()
            name = "%dx%d" % d.sheet.shape()
            assert not d.studio.canvas.image.isNull() and d.auto_font.isChecked()
            log("layout", name, "size", opt.width_mm, opt.height_mm, "pt", opt.font_pt)
            if i:
                assert "共享" in d.studio.note.text()
                areas = [rect for rect, _ in d.studio.canvas.panels.values()]
                assert len(areas) == d.sheet.shape()[0]*d.sheet.shape()[1]
                log("shared", d.studio.note.text(), len(areas))
            if i in (2, 3):
                d.path_edit.setText(str(folder / (name + ".png")))
                output, = win.export_service.export_figures(d, lambda *_: None)
                assert Path(output).stat().st_size > 1000
        d.path_edit.setText(str(folder / "demo.png"))
        d.studio.refresh()
        log("pair colorbar", d.figure_options().colorbar, d.studio.canvas.message, d.studio.canvas.image.size())
        d.grab().save(str(folder / "figure.png"))
        assert not d.figure_options().colorbar and not d.studio.canvas.image.isNull()
        canvas = d.studio.canvas
        d.studio.expand.click()
        settle()
        assert d.isMaximized() and d.scroll.isHidden() and len(canvas.panels) == 2
        center = QtCore.QPointF(canvas.rect().center())
        app.sendEvent(canvas, QtGui.QWheelEvent(
            center, canvas.mapToGlobal(center), QtCore.QPoint(), QtCore.QPoint(0, 240),
            QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.ScrollUpdate, False))
        settle()
        assert canvas.factor > 1 and len(canvas.panels) == 2
        d.studio.fit.click()
        settle()
        assert canvas.factor == 1
        log("default sizing, maximized preview, zoom and fit passed")

        def draw_mark(mode, panel, start, end):
            canvas.modes.button(mode).click()
            settle(60)
            area = canvas.area(panel)
            for kind, (x, y) in ((QtCore.QEvent.MouseButtonPress, start),
                                 (QtCore.QEvent.MouseButtonRelease, end)):
                pos = area.topLeft() + QtCore.QPointF(x*area.width(), y*area.height())
                left = QtCore.Qt.LeftButton
                event = QtGui.QMouseEvent(kind, pos, canvas.mapToGlobal(pos), left,
                                          left if kind == QtCore.QEvent.MouseButtonPress else QtCore.Qt.NoButton,
                                          QtCore.Qt.NoModifier)
                app.sendEvent(canvas, event)

        draw_mark(1, 0, (.25, .24), (.41, .42))
        canvas.head.setValue(12)
        draw_mark(2, 1, (.3, .33), (.5, .47))
        canvas.shape.setCurrentIndex(1)
        canvas.zoom.setValue(2.4)
        settle()
        assert len(canvas.marks) == 2 and canvas.marks[1].zoom == 2.4
        canvas.link.click()
        canvas.zoom.setValue(2.6)
        assert len(canvas.marks) == 3 and canvas.marks[2].zoom == 2.6
        from . import figure_project
        figure_project.save(d, folder / "demo.svfig")
        proof = figure_project.parse(folder / "demo.svfig")
        assert len(proof["marks"]) == 3 and proof["layout"] == 1
        log("linked magnifiers and project passed")
        d.grab().save(str(folder / "annotations.png"))
        for fmt in ("png", "svg"):
            d.combo_fmt.setCurrentIndex(d.combo_fmt.findData(fmt))
            d.path_edit.setText(str(folder / ("marked." + fmt)))
            output, = win.export_service.export_figures(d, lambda *_: None)
            assert Path(output).stat().st_size > 1000
            log("annotated", fmt, Path(output).stat().st_size)
        d.studio.expand.click()
        d.chk_colorbar.click()
        assert d.figure_options().colorbar
        d.close()
        win.clear_data()
        path = folder / "reload.npz"
        data = np.arange(6 * 16 * 80, dtype="f4").reshape(6, 16, 80)
        np.savez(path, values=data)
        spec = dict(key="values", shape=list(data.shape), roles=["shot", "recv", "time"],
                    scales=[.002, 10., 15.], remember=False)
        win.open_selections([str(path)], [spec])
        settle()
        win._on_pick(0, 5, 12)
        np.savez(path, values=data*2)
        settle(1400)
        assert win.file_refresh.pending
        capture("reload")
        win.file_refresh.reload_button.click()
        assert np.array_equal(win.vol.data, data*2) and win.pos["recv"] == 5
        log("file change notification and reload passed")
        from .session import Entry
        entries = [Entry(str(path), "values")]
        for name in ("原始记录", "处理结果", "对比试验", "迭代 01", "迭代 02", "迭代 03", "迭代 04"):
            other = folder / name / path.name
            if name != "对比试验":
                other.parent.mkdir(exist_ok=True)
                np.savez(other, values=data)
            entries.append(Entry(str(other), "values"))
        win._save_recent(entries)
        menu = win.recent_menu
        menu.popup(win.btn_recent.mapToGlobal(win.btn_recent.rect().bottomLeft()))
        settle()
        assert len(menu.rows) == len(entries) and menu.rows[3].missing
        assert not menu.rows[0].badge.pixmap().isNull()
        assert menu.rows[1].directory.text() != menu.rows[2].directory.text()
        assert not any("清除" in a.text() for a in menu.actions())
        # Route mouse events through the actual popup window so Qt handles child
        # hit testing, enter, leave and painting. Leave the desktop pointer alone.
        viewport = menu.scroll.viewport()
        count = viewport.height() // menu.rows[0].height()
        for down in (True, False):
            times = []
            for x in (65, viewport.width()-24):
                for i in (range(count) if down else reversed(range(count))):
                    row = menu.rows[i]
                    g = row.mapToGlobal(QtCore.QPoint(x, row.height()//2))
                    t = perf_counter()
                    app.sendEvent(menu.windowHandle(), QtGui.QMouseEvent(
                        QtCore.QEvent.MouseMove, menu.mapFromGlobal(g), g, QtCore.Qt.NoButton,
                        QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
                    app.processEvents()
                    times.append((perf_counter()-t)*1000)
                    assert menu.current is row and row.more.isVisible(), (i, x, down)
                    assert sum(bool(r.property("pointed")) for r in menu.rows) == 1
            log("recent hover", "down" if down else "up", len(times), "ms median/max",
                np.round([np.median(times), max(times)], 2))
        one, two = menu.rows[1:3]
        one.setFocus(QtCore.Qt.OtherFocusReason)
        for row in (one, two):
            pos = row.rect().center()
            app.sendEvent(row, QtGui.QEnterEvent(pos, row.mapTo(menu, pos), row.mapToGlobal(pos)))
        assert not one.property("pointed") and two.property("pointed") and two.more.isVisible()
        menu.grab().save(str(folder / "recent.png"))
        app.sendEvent(two, QtCore.QEvent(QtCore.QEvent.Leave))
        assert not two.property("pointed") and not two.more.isVisible()
        assert not any(a.text().startswith(("打开绘图工程", "新建窗口", "重新载入")) for a in menu.actions())
        log("recent menu hover, focus and exit passed")
        scroll = menu.scroll.verticalScrollBar()
        assert scroll.maximum() > 0
        scroll.setValue(scroll.maximum())
        assert menu.scroll.viewport().rect().contains(menu.rows[-1].mapTo(menu.scroll.viewport(), QtCore.QPoint(10,10)))
        menu.close()
        win._save_recent([])
        log("same-name recent files, active/missing states and scrolling passed")
        win.clear_data()
        app.sendEvent(win, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier))
        assert np.array_equal(win.vol.data, data*2) and win.pos["recv"] == 5
        log("restore with unsaved axis order passed")
        win.clear_data()
        win.open_selections([entries[i].path for i in (0, 1, 2)], [dict(spec) for _ in range(3)])
        settle()
        assert len(win.datasets) == 3 and not win.btn_values.isVisible()
        win.open_analysis()
        analysis = win._analysis
        analysis.diff_tab.click()
        settle()
        diff = analysis.difference
        assert diff.delta is not None and diff.alignment_note.isVisible()
        # Input order is shot, receiver, time. The displayed section is time by receiver.
        expected = -data[win.datasets[0].pos["shot"]].T
        np.testing.assert_array_equal(diff.delta, expected)
        win.chk_sync.setChecked(False)
        other = dict(win.datasets[2].pos)
        win.datasets[1].pos["shot"] = (win.datasets[0].pos["shot"] + 1) % 6
        win._refresh_all()
        assert diff.align.isVisible() and diff.delta is None
        diff.align.click()
        settle(120)
        assert diff.delta is not None and win.datasets[2].pos == other and not win.chk_sync.isChecked()
        np.testing.assert_array_equal(diff.delta, expected)
        log("file difference auto-compute and one-time alignment of selected pair passed")
        analysis.close()
        if hasattr(splash, "process"):
            log("startup surface connected", splash.socket is not None,
                "renderer", splash.process.state(), "exit", splash.process.exitCode())
            assert splash.process.state() == QtCore.QProcess.NotRunning
        log("PASS")
        app.exit(0)
    except BaseException:
        log(traceback.format_exc())
        app.exit(1)
