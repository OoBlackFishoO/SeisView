"""Native desktop smoke check for the frozen executable. Uses only synthetic data."""
from pathlib import Path
from time import perf_counter
import traceback
import sys

import numpy as np
from PySide6 import QtCore, QtWidgets


def run(win, folder):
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
            from PySide6 import QtGui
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
        win.btn_compare_sample.click()
        settle(650)
        assert len(win.datasets) == 2
        assert win.left_wrap.isVisible() and not win.slice_empty.isVisible()
        assert np.array_equal(win.datasets[0].vol.data * 2, win.datasets[1].vol.data)
        capture("comparison")
        win.clear_data()
        settle()
        win.btn_sample.click()
        settle(650)
        assert len(win.datasets) == 1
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
        before = win.body_split.sizes()
        win.btn_focus.click()
        settle()
        assert win.slice_holder.isVisible() and not win.left_wrap.isVisible()
        assert not win.trace_holder.isVisible() and win.btn_play.isVisible()
        capture("focus")
        win.btn_focus.click()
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
        from .widgets import ExportDialog
        d = ExportDialog([dict(label=ds.key, vol=ds.vol, pos=ds.pos) for ds in win.datasets],
                         win.active, folder, "demo", line_styles=win.line_styles, parent=win)
        d.studio.bind(win.export_service.preview_figure, win.render_slots())
        d.content_ctl.set_value('slice_image')
        d._on_content()
        d.show()
        settle(500)
        assert not d.sheet.share_axes.isChecked()
        for i in (0, 3, 2, 1):
            d.sheet.shapes.button(i).click()
            if i == 3:
                d.sheet.share_axes.click()
            settle(400)
            opt = d.figure_options()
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
        assert d.scroll.isHidden() and len(canvas.panels) == 2
        from PySide6 import QtGui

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
        log("PASS")
        app.exit(0)
    except BaseException:
        log(traceback.format_exc())
        app.exit(1)
