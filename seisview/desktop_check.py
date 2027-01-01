"""Native desktop smoke check for the frozen executable. Uses only synthetic data."""
from pathlib import Path
from time import perf_counter
import traceback
import sys

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets


def run(win, folder, splash=None):
    from .analysis_export import matrix, write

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

    def await_result():
        deadline = perf_counter() + 6
        while not inspector.result_current() and perf_counter() < deadline:
            settle(20)
        assert inspector.result_current(), inspector.message.text()

    def await_tool(key):
        # The first click can precede the cold asynchronous SciPy import.
        deadline = perf_counter() + 15
        while perf_counter() < deadline:
            panel = getattr(win, f"_{key}_window", None)
            if panel is not None:
                return panel
            settle(20)
        raise AssertionError((key, win.status.text()))

    def check_trace_headers():
        from . import export, loaders, zero_offset
        from .quality import grid_mismatch
        from .volume import SeisVolume

        cube = np.arange(1, 1537, dtype="f4").reshape(3, 8, 64)
        base = folder / "原始固定接收.sgy"
        export.export(base, cube, "sgy", dt_us=2000, dx=5, ds=10, geometry="fixed")
        raw = bytearray(base.read_bytes())
        raw[3504:3506] = (1).to_bytes(2, "big")
        raw[3600:3600] = b"C 1 EXTENDED".ljust(3200)
        extended = folder / "扩展文本头.sgy"
        extended.write_bytes(raw)
        v = SeisVolume("extended", loaders.load_array(extended, "seismic"),
                       **loaders.load_meta(extended, "seismic"))
        np.testing.assert_array_equal(v.data, cube)
        assert (v.dx, v.ds) == (5, 10)
        kept = folder / "保留道头.sgy"
        export.export(kept, v.data, "sgy", geometry="original", source=extended,
                      version=v.meta["header_version"])
        assert kept.read_bytes() == raw
        plan = zero_offset.header_plan(kept, loaders.source_version(kept), cube.shape)
        np.testing.assert_array_equal(plan.receivers, [0, 2, 4])
        for i in range(24):
            off = 6800+i*(240+64*4)+108
            raw[off:off+2] = (100).to_bytes(2, "big")
        shifted = folder / "延时.sgy"
        shifted.write_bytes(raw)
        other = SeisVolume("shifted", cube, **loaders.load_meta(shifted, "seismic"))
        assert "时间" in grid_mismatch(v, other)
        log("SEG-Y extended header, original geometry, delay and zero-offset path passed")
        # 0x0101 samples makes the trace length ambiguous in both byte orders.
        long = np.arange(3*8*257, dtype="f4").reshape(3, 8, 257)
        big = folder / "双字节同值.sgy"
        su = folder / "双字节同值.su"
        export.export(big, long, "sgy", dt_us=2000, dx=5, ds=10, geometry="fixed")
        export.export(su, long, "su", geometry="original", source=big,
                      version=loaders.source_version(big))
        np.testing.assert_array_equal(loaders.load_array(su, "seismic"), long)
        assert loaders.load_meta(su, "seismic")["dt"] == .002
        z = long.astype("complex64") + 2j
        copy = folder / "复数往返.npz"
        export.export(copy, z, "npz")
        np.testing.assert_array_equal(loaders.load_array(copy, loaders.list_variables(copy)[0].key), z)
        from .wavefield import hyperbolic_radon
        t = np.arange(440)*.002
        tau = np.hypot(.5, (np.arange(41)-20)*.01)
        data = np.exp(-((t[:, None]-tau)/.006)**2)
        result = hyperbolic_radon(data[100:], (1000,5000), 20, 0, (20., .002), origin_samples=100)
        i, j = np.unravel_index(result.stack.argmax(), result.stack.shape)
        assert ((i+result.origin_samples)*2, result.parameters[j]) == (500, 2000)
        log("SU 257 samples, complex NPZ and delayed Radon 2000 m/s at 500 ms passed")

    def check_velocity():
        from . import velocity, velocity_output
        win.btn_velocity_sample.click()
        panel = await_tool("velocity")

        def ready():
            deadline = perf_counter() + 8
            while not panel.result_current() and perf_counter() < deadline:
                settle(20)
            assert panel.result_current(), panel.status.full_text()

        ready()
        settle(260)
        assert panel.isVisible() and panel.picks == velocity.EXAMPLE_PICKS
        assert not win.datasets
        panel.grab().save(str(folder / "velocity.png"))
        assert not panel.plots.spectrum.card.isVisible()
        outer, scan = panel.geometry(), panel.spectrum
        panel.adjust.click()
        settle(70)
        panel.adjust.click()
        settle(50)
        panel.adjust.click()
        settle(320)
        assert panel.plots.spectrum.card.isVisible()
        assert panel.geometry() == outer and panel.spectrum is scan
        assert panel.plots.split_progress == 1.0
        panel.grab().save(str(folder / "velocity-picks.png"))
        panel.help_button.click()
        settle(160)
        assert panel.help_button.popup.isVisible() and panel.help_button.guide.key == "velocity"
        panel.help_button.popup.grab().save(str(folder / "velocity-guide.png"))
        panel.help_button.popup.close()
        assert panel.picks == velocity.EXAMPLE_PICKS and panel.result_current()
        for t, speed in velocity.EXAMPLE_PICKS:
            i = round(t/panel.geometry_spec.dt)
            row = panel.spectrum.semblance[i]
            assert panel.spectrum.velocity[np.nanargmax(row)] == speed
            assert np.nanstd(panel.corrected.gather[i]) < .05
        for ext in ("npz", "csv", "png"):
            velocity_output.write(panel, folder / f"velocity-result.{ext}")
        assert QtGui.QImage(str(folder / "velocity-result.png")).width() >= 3600
        with np.load(folder / "velocity-result.npz", allow_pickle=False) as result:
            np.testing.assert_array_equal(result["nmo"], panel.corrected.gather)
        np.testing.assert_allclose(velocity_output.read_picks(folder / "velocity-result.csv", panel.spectrum),
                                   panel.picks)
        panel.plots.stack_button.click()
        settle(200)
        assert panel.plots.stack_button.isChecked()
        panel.grab().save(str(folder / "velocity-stack.png"))
        panel.plots.outputs.button(0).click()
        panel.clear.click()
        assert not panel.picks and not panel.actions["csv"].isEnabled()
        panel.undo.click()
        ready()
        panel.close()
        settle(100)
        assert win._velocity_window is None and not win.datasets
        log("CMP velocity 1600/2200/2800 m/s, NMO, undo, CSV, NPZ and HD PNG passed")

    def check_migration():
        from . import migration, section_output
        win.btn_find.click()
        popup = win.btn_find.popup
        popup.query.setText("Stolt")
        popup.run(example=True)
        panel = await_tool("migration")

        def ready():
            deadline = perf_counter() + 8
            while not panel.result_current() and perf_counter() < deadline:
                settle(20)
            assert panel.result_current(), panel.status.full_text()

        ready()
        settle(260)
        assert panel.isVisible() and not win.datasets
        panel.grab().save(str(folder / "migration.png"))
        panel.plots.fields.button(1).click()
        panel.units.button(1).click()
        panel.example_point.click()
        settle(180)
        panel.grab().save(str(folder / "migration-envelope.png"))
        for ext in ("png", "npz"):
            section_output.write(panel, folder / f"migration-result.{ext}")
        assert QtGui.QImage(str(folder / "migration-result.png")).width() >= 3600
        with np.load(folder / "migration-result.npz", allow_pickle=False) as result:
            assert result["pick_depth_m"] == 680.
            for x, time in migration.EXAMPLE_POINTS:
                i, j = round(time/panel.sampling.dt), round(x/panel.sampling.dx)
                local = result["envelope"][i-24:i+25, j-12:j+13]
                assert np.unravel_index(local.argmax(), local.shape) == (24, 12)
        panel.speed.setValue(1600)
        ready()
        assert panel.plots.y[340] == 544.
        panel.reference.click()
        ready()
        assert panel.plots.y[340] == 680.
        panel.close()
        settle(100)
        assert win._migration_window is None and not win.datasets
        log("Stolt migration, three point responses, depth, NPZ and HD PNG passed")

    def check_shearlet():
        from . import section_output
        win.btn_shearlet_sample.click()
        panel = await_tool("shearlet")

        def ready():
            deadline = perf_counter() + 8
            while not panel.result_current() and perf_counter() < deadline:
                settle(20)
            assert panel.result_current(), panel.status.full_text()

        ready()
        settle(250)
        assert panel.isVisible() and panel.component.band.slope == .5
        assert panel.levels.marker.window() is panel
        panel.grab().save(str(folder / "shearlet.png"))
        assert not panel.controls.isVisible()
        heights = []
        anchor = panel.advanced.geometry()
        panel.drawer.progress.connect(lambda t: heights.append(panel.drawer.height()))
        panel.advanced.click()
        settle(300)
        assert panel.controls.isVisible() and panel.controls.y() == 0
        assert panel.views.button(0).isVisible()
        assert heights == sorted(heights) and heights[-1] == panel.drawer.height()
        log("Shearlet opening heights", heights)
        panel.advanced.click()
        settle(85)
        panel.advanced.click()
        settle(300)
        assert panel.advanced.geometry() == anchor and panel.controls.y() == 0
        assert panel.views.button(0).isVisible() and panel.controls.isVisible()
        panel.directions.button(3).click()
        ready()
        assert panel.component.band.slope == -.5
        for ext in ("png", "npz"):
            section_output.write(panel, folder / f"shearlet-result.{ext}")
        assert QtGui.QImage(str(folder / "shearlet-result.png")).width() >= 3600
        with np.load(folder / "shearlet-result.npz", allow_pickle=False) as result:
            assert abs(result["energy_fraction"].sum()-1.) < 1.e-12
            np.testing.assert_allclose(result["reconstructed"]+result["remainder"],
                                       panel.frame.data, atol=1.e-13)
        panel.views.button(2).click()
        panel.common.click()
        settle(150)
        panel.grab().save(str(folder / "shearlet-remainder.png"))
        panel.close()
        settle(100)
        assert win._shearlet_window is None and not win.datasets
        log("Shearlet direction, residual, energy, NPZ and HD PNG passed")

    def await_landing(size):
        # QAbstractAnimation starts on the next Qt tick. Resizing the GL
        # framebuffer can delay that tick even when the final geometry is right.
        start = perf_counter()
        while win.docking.overlay is not None and perf_counter()-start < 1.5:
            settle(16)
        overlay = win.docking.overlay
        log("landing", win._layout_key(), "ms", round((perf_counter()-start)*1000, 1),
            "window", size, "->", win.size(), "overlay", overlay is not None)
        assert win.size() == size, (size, win.size(), win._layout_key())
        assert overlay is None, (overlay.finish.state(), overlay.finish.currentTime(),
                                 overlay.finish.duration())
        assert win._drag is None

    def check_spectral_pair():
        p = inspector.pair
        previous = inspector.source.currentIndex()
        operation = p.operation.currentIndex()
        inspector.source.setCurrentIndex(0)
        p.toggle.click()
        p.operation.setCurrentIndex(p.operation.findData("gain"))
        await_result()
        assert p.result.indices == (0, 1)
        values, meta = matrix(inspector)
        assert meta["comparison"] == "gain" and meta["value_unit"] == "dB"
        assert np.isfinite(values).any()
        np.testing.assert_allclose(values[np.isfinite(values)], 6.0206, atol=.001)
        assert inspector.geometry() == analysis_geometry
        settle(240)
        inspector.grab().save(str(folder / "spectral-pair.png"))
        check_png("spectral-pair")
        p.swap.click()
        await_result()
        assert p.result.indices == (1, 0)
        np.testing.assert_allclose(p.result.strongest, -6.0206, atol=.001)
        p.toggle.click()
        p.operation.setCurrentIndex(operation)
        inspector.source.setCurrentIndex(previous)
        await_result()
        assert inspector.spectrum.comparison is None
        log("A/B common gate, +6.02 dB, swapped -6.02 dB and PNG passed")

    def check_field_pair():
        d = inspector
        p = d.wavefield
        previous = d.source.currentIndex()
        d.source.setCurrentIndex(0)
        d.btn_find.click()
        finder = d.btn_find.popup
        finder.query.setText("Radon")
        settle(160)
        assert finder.isVisible() and finder.selected() == "radon_pair"
        finder.grab().save(str(folder / "tool-finder.png"))
        finder.run()
        await_result()
        assert not finder.isVisible() and d.pair.indices == (0, 1)
        for tool in ("linear", "parabolic", "hyperbolic", "envelope", "phase", "frequency"):
            d.navigate_to(tool)
            await_result()
            assert d.pair.field_active and d.geometry() == analysis_geometry
            assert d.selection == saved and not p.previewing
            if tool == "phase":
                d.btn_find.help()
                settle(160)
                assert finder.notes.isVisible() and finder.selected() == finder.notes.key == "pair_phase"
                finder.grab().save(str(folder / "tool-guide-phase.png"))
                finder.close()
                assert d.selection == saved and d.result_current()
            pair = p.comparison
            assert pair is not None and pair.scale(0) == pair.scale(1)
            values, meta = matrix(d)
            assert meta["target"] == d.names[1] and "B - A" in meta["comparison"]
            assert np.isfinite(values).any()
            if tool in ("phase", "frequency"):
                np.testing.assert_allclose(values[np.isfinite(values)], 0., atol=1.e-9)
            else:
                np.testing.assert_allclose(values, pair.values(0), atol=1.e-9)
            for i in (0, 1, 2):
                p.views.button(i).click()
                assert d.result_current() and p.comparison is pair
                np.testing.assert_array_equal(p.image.image, pair.values(i))
            settle(250)
            d.grab().save(str(folder / f"field-pair-{tool}.png"))
            if tool in ("parabolic", "envelope"):
                check_png("field-pair-"+tool)
        d.pair.field_toggle.click()
        d.source.setCurrentIndex(previous)
        await_result()
        assert not d.pair.selecting and p.comparison is None
        log("finder, three signed Radon pairs, three analytic attribute pairs and HD PNG passed")

    def check_png(name, kind="png"):
        target = folder / f"export-{name}.png"
        write(inspector, target, kind)
        exported = QtGui.QImage(str(target))
        assert not exported.isNull() and max(exported.width(), exported.height()) >= 2400
        assert exported.pixelColor(0, 0) == QtGui.QColor("#ffffff")
        log("HD PNG", name, exported.size())

    def check_preview():
        from .analysis_png import save_image
        from .analysis_preview import PngPreview
        path = folder / "preview-output.png"
        generation = inspector.generation

        def save(parent, image):
            save_image(inspector, path, image, generation, parent=parent)
            return True

        def wait_ready():
            deadline = perf_counter()+8
            while not preview.save.isEnabled() and perf_counter() < deadline:
                settle(40)
            assert preview.isVisible() and preview.save.isEnabled(), preview.view.message

        preview = PngPreview(inspector, "marked", save)
        try:
            preview.open()
            wait_ready()
            preview.grab().save(str(folder / "analysis-png-preview.png"))
            preview.bare.click()
            preview.theme.click()
            wait_ready()
            assert not path.exists()
            preview.zoom.click()
            assert preview.view.zoomed
            preview.grab().save(str(folder / "analysis-png-zoom.png"))
            preview.bare.click()
            preview.theme.click()
            wait_ready()
            preview.save.click()
            assert preview.result() == QtWidgets.QDialog.Accepted
            assert QtGui.QImage(str(path)) == preview.view.image
            log("PNG preview, theme, chart-only, 1:1 and exact full-size save passed")
        finally:
            preview.close()
            preview.deleteLater()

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
        deadline = perf_counter() + 5
        while (not win._view3d_failed and perf_counter() < deadline
               and (win.view3d is None or not win.view3d.isVisible() or not win.view3d.isValid()
                    or len(win.view3d.face_keys) < 3 or win._volume_faces.busy)):
            settle(25)
        view = win.view3d
        assert view is not None and view.isValid() and view.isVisible(), (
            win.status.text(), win._content_shown, win.work_tree.sizes(), win._gl_loading,
            view and (view.isVisible(), view.isValid(), view.size()))
        assert len(view._faces) == len(view.face_keys) == 3 and not win._volume_faces.busy
        img = view.grabFramebuffer()
        assert not img.isNull()
        pixels = np.frombuffer(img.constBits(), dtype=np.uint8).reshape(-1, 4)
        log(name, img.size(), "RGB spread", pixels[:, :3].std().round(2))
        assert pixels[:, :3].std() > 10
        img.save(str(folder / f"{name}-gl.png"))
        return img

    def exercise_returns():
        before = win.docking._rects(False)
        header, area = win.trace_header, win.work_host
        start = header.mapToGlobal(header.rect().center())
        win._begin_drag(header, win.trace_frame, start)
        win._move_drag(area.mapToGlobal(area.rect().center()))
        win._move_drag(start)
        settle(190)
        overlay = win.docking.overlay
        assert win._drag["intent"] is None and overlay.plan.action == "放回原位"
        assert overlay.aim == overlay.origin
        win.grab().save(str(folder / f"trace-return-{len(before)}.png"))
        size = win.size()
        win._finish_drag(start)
        await_landing(size)
        assert before == win.docking._rects(False)
        log("waveform return preview, panels", len(before))

    def exercise(three):
        header = win.slice_header
        pos = header.mapToGlobal(header.rect().center())
        area = win.work_host
        win._begin_drag(header, win.slice_wrap, pos)
        size = win.size()
        before = win.docking._rects(False)
        start = perf_counter()
        win._move_drag(area.mapToGlobal(area.rect().center()))
        app.processEvents()
        log("pickup", len(before), "ms", round((perf_counter()-start)*1000, 2))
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
        log("drag", len(win._layout_vis()), "ms p50/p95/max",
            np.percentile(times, [50, 95, 100]).round(2), "stable size", size == win.size(), win.left_body.viewport().width())
        assert win.docking._rects(False) == before
        if not win._drag["intent"]:
            dest = area.mapToGlobal(QtCore.QPoint(32, 36))
            win._move_drag(dest)
        assert win._drag["intent"], win._drag
        settle(140)
        win.grab().save(str(folder / f"drag{len(before)}.png"))
        start = perf_counter()
        win._finish_drag(dest)
        app.processEvents()
        log("commit", len(before), "ms", round((perf_counter()-start)*1000, 2))
        await_landing(size)
        assert len(win._layout_vis()) == 2+int(three)
        assert win.docking._rects(False) != before
        capture("docked3" if three else "docked2")

    try:
        log("frozen", getattr(sys, "frozen", False), app.platformName(), win.screen().size(), "DPR", win.devicePixelRatioF())
        assert app.platformName() == "windows" and win.windowHandle().isExposed()
        assert win.btn_sample.isVisible() and win.btn_compare_sample.isVisible()
        assert win.welcome_settings.isVisible() and not win.body_split.isVisible()
        capture("welcome")
        win.sample_tabs.button(1).click()
        settle(300)
        assert win.btn_velocity_sample.isVisible() and not win.btn_sample.isVisible()
        capture("welcome-processing")
        check_trace_headers()
        check_velocity()
        check_migration()
        check_shearlet()
        win.sample_tabs.button(0).click()
        settle(300)
        assert win.btn_compare_sample.isVisible() and not win.btn_migration_sample.isVisible()
        # Keep one read pending long enough to inspect the real native compositor.
        from .loading import LoadCard
        from .tasks import Cancelled
        import time
        card = LoadCard(win, ["original.npy", "mme_output.npy", "reference.npy"])
        card.index = 1
        frames = []

        def snapshot_read():
            frames.append(card.signal.grab().toImage())
            if len(frames) == 1:
                capture("loading")
                card.grab().save(str(folder / "load-card.png"))

        QtCore.QTimer.singleShot(370, card, snapshot_read)
        QtCore.QTimer.singleShot(540, card, snapshot_read)
        QtCore.QTimer.singleShot(650, card, card.stop.click)
        try:
            card.run(lambda ctx: time.sleep(.95), "正在读取数据…")
            raise AssertionError("cancel was ignored")
        except Cancelled:
            assert card.cancelled and len(frames) == 2 and frames[0] != frames[1]
            log("animated batch load and cancellation passed")
        finally:
            card.finish()
        settle(200)
        from .session import Entry
        win.recent_shortcuts.refresh([Entry(f"D:/SeisView/{case}/mme_output.npy", "mme_output")
                                      for case in ("模型 A/原始记录", "模型 B/处理结果")])
        settle(180)
        capture("welcome-recent")
        win.recent_shortcuts.refresh([])
        from .about import AboutDialog, ROOT
        about = AboutDialog(win)
        about.show()
        settle(120)
        from . import __version__, style
        from .about import history
        assert any(label.text() == "v" + __version__ for label in about.findChildren(QtWidgets.QLabel))
        versions = list(history())
        assert about.versions.currentText() == versions[0]
        assert versions[:2] == ["v0.10.0", "v0.9.13"]
        for feature in ("共用道号", "扩展文本头", "单速度试算", "鼠标位置联动"):
            assert feature in about.details.toPlainText()
        for version, feature in (("v0.10.0", "频谱对比"),
                                 ("v0.9.13", "质量分析"), ("v0.8.11", "四图对比"),
                                 ("v0.7.8", "f-k"), ("v0.6.10", "Ctrl+N")):
            index = versions.index(version)
            about.versions.setCurrentIndex(index)
            assert versions[index+1] in about.previous.text() and feature in about.details.toPlainText()
        assert about.manager is None and (ROOT / "LICENSE").read_text(encoding="utf8").startswith("MIT")
        about.versions.setCurrentIndex(0)
        about.grab().save(str(folder / "about.png"))
        about.close()
        about.deleteLater()
        log("offline about, stable history and bundled license passed")
        win.btn_compare_sample.click()
        settle(650)
        assert len(win.datasets) == 2 and win.active == 0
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
        chosen = [dict(ds.pos) for ds in win.datasets]
        target = view.viewport()
        for kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                     QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.MouseButtonRelease):
            left = QtCore.Qt.LeftButton
            app.sendEvent(target, QtGui.QMouseEvent(
                kind, QtCore.QPointF(point), QtCore.QPointF(target.mapToGlobal(point)), left,
                QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseButtonRelease else left, QtCore.Qt.NoModifier))
        settle(60)
        assert [dict(ds.pos) for ds in win.datasets] == chosen
        assert all(sum(isinstance(item, type(p.view._line)) and item.isVisible()
                       for item in p.view.scene().items()) == 1 for p in win.panels)
        log("reference double-click kept the picked trace and one visible marker per section")
        move_mouse(view, view.image_rect().center())
        assert not view._tag.isVisible()
        win._on_pick(1, 36, 175)
        log("reference hover and edge alignment passed")
        from .analysis_dialog import AMPLITUDE, TIME_FREQ, FK, AUTO_CORR, REGION, MEASURE, FX, BANDS
        assert win.btn_analysis.isVisible()
        # Idle preparation yields between groups and can pause during interaction.
        deadline = perf_counter() + 4
        while win._analysis is None and perf_counter() < deadline:
            settle(35)
        assert win._analysis and not win._analysis.isVisible()
        start = perf_counter()
        win.btn_analysis.click()
        inspector = win._analysis
        app.processEvents()
        log("analysis first paint ms", round((perf_counter()-start)*1000))
        settle()
        assert len(inspector.spectrum.sample_data[0]) == 2
        if sys.platform == "win32":
            # Send the actual title-bar minimize command to this test window.
            import ctypes
            ctypes.windll.user32.SendMessageW(ctypes.c_void_p(int(inspector.winId())), 0x0112, 0xf020, 0)
        else:
            inspector.showMinimized()
        settle()
        assert inspector.parked and inspector.isHidden() and win.isEnabled() and not inspector.isModal()
        assert win.btn_analysis.property("parked")
        capture("analysis-parked")
        win.btn_analysis.click()
        settle()
        assert win._analysis is inspector and inspector.isVisible() and not inspector.isMinimized()
        assert not inspector.parked and not win.btn_analysis.property("parked")
        log("analysis minimize and restore passed")
        nav = inspector.navigation
        original = inspector.index.value()
        track = inspector.playhead
        assert nav.isVisible() and track.width() > 120 and nav.following
        track_width = track.width()
        for event, pos in ((QtCore.QEvent.MouseButtonPress, 1), (QtCore.QEvent.MouseMove, 6),
                           (QtCore.QEvent.MouseButtonRelease, 7)):
            p = QtCore.QPoint(round(track._x_of(pos, track.width())), track.height()//2)
            left, none = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
            app.sendEvent(track, QtGui.QMouseEvent(
                event, QtCore.QPointF(p), QtCore.QPointF(track.mapToGlobal(p)),
                none if event == QtCore.QEvent.MouseMove else left,
                none if event == QtCore.QEvent.MouseButtonRelease else left, QtCore.Qt.NoModifier))
            settle(160 if event == QtCore.QEvent.MouseMove else 60)
            if event == QtCore.QEvent.MouseMove:
                assert inspector._drawn == inspector._spectra[0][2] == 6
                assert track.width() == track_width
                assert inspector.action.isEnabled() and win.pos["shot"] == original
        settle(200)
        assert track.position() == inspector._drawn == 7 and win.pos["shot"] == original
        assert inspector.action.isEnabled() and not nav.following and track.width() == track_width
        inspector.grab().save(str(folder / "analysis-navigation.png"))
        analysis_geometry = inspector.geometry()
        inspector.diff_tab.click()
        settle(240)
        assert inspector.geometry() == analysis_geometry
        assert inspector.difference.position == 7 and nav.isVisible()
        nav._seek(4)
        settle(200)
        panel = inspector.difference
        assert panel.position == 4 and win.pos["shot"] == original
        np.testing.assert_array_equal(panel.delta, win.datasets[0].vol.data[4].T)
        nav._commit(7)
        log("live spectrum and difference before release passed")
        nav.next.click()
        assert inspector.difference.position == 8
        settle(100)
        assert inspector.difference.footer.isVisible() and not inspector.info.isVisible()
        assert not inspector.difference.details.isVisible()
        inspector.grab().save(str(folder / "difference-navigation.png"))
        nav.return_action.trigger()
        assert nav.following and inspector.difference.position == original
        inspector.pages.button(0).click()
        settle(200)
        assert inspector.geometry() == analysis_geometry
        assert inspector.index.value() == original
        log("analysis local seek, shared difference position and follow passed")

        def drag_section(start, end, verify_live=False):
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
                if verify_live and kind == QtCore.QEvent.MouseMove:
                    def current():
                        if inspector.live_field_region:
                            field = inspector.wavefield
                            return (field.previewing and field.result is not None
                                    and tuple(field.x[[0, -1]]) == inspector.selection[:2])
                        return inspector._spectra[0][3] == inspector.selection

                    deadline = perf_counter()+4
                    while not current() and perf_counter() < deadline:
                        settle(25)
                    assert section.drag is not None and current()
                    assert not inspector.ensure_result()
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
            check_png(name)
            log(name, "single map, synchronized switch, shared dB, zoom, cursor and PNG passed")
            if kind == TIME_FREQ:
                assert inspector.tf_method.currentData() == "stft"
                inspector.tf_method.setCurrentIndex(inspector.tf_method.findData("cwt"))
                deadline = perf_counter()+8
                while not inspector.result_current() and perf_counter() < deadline:
                    settle(30)
                assert inspector.result_current(), inspector.message.text()
                values, meta = matrix(inspector)
                assert meta["kind"] == "cwt" and meta["omega0"] == 6
                assert values.shape[1] == window[3]-window[2]+1
                assert inspector.selection == window and inspector.geometry() == analysis_geometry
                np.testing.assert_allclose([s.db.max() for s in plot.samples], [-6.0206, 0.], atol=.001)
                inspector.grab().save(str(folder / "morlet-cwt.png"))
                check_png("morlet-cwt")
                inspector.tf_method.setCurrentIndex(0)
                settle(160)
                assert matrix(inspector)[1]["kind"] == "stft"
                log("STFT and Morlet CWT switching, shared scale, gate and export passed")
        for kind in (AMPLITUDE, FK):
            inspector.kinds.button(kind).click()
            settle(180)
            inspector.select.click()
            drag_section((4, 22), (48, 445), verify_live=True)
            drag_section((24, 194), (30, 237), verify_live=True)
            assert inspector.action.isEnabled()
        inspector.links.direction.setCurrentIndex(1)
        deadline = perf_counter()+6
        while inspector.links.component is None and perf_counter() < deadline:
            settle(20)
        assert inspector.links.component is not None, inspector.links.label.text()
        check_png("direction", "component")
        inspector.links.clear.click()
        for kind, name in ((FX, "fx"), (BANDS, "frequency_bands")):
            inspector.kinds.button(kind).click()
            await_result()
            values, meta = matrix(inspector)
            assert meta["kind"] == name and inspector.geometry() == analysis_geometry
            if kind == FX:
                np.testing.assert_allclose([s.db.max() for s in inspector.spectrum.samples], [-6.0206, 0.], atol=.001)
            else:
                grid = inspector.band_grid
                assert len(grid.maps) == 4 and grid.isVisible()
                np.testing.assert_allclose(values.sum(axis=0), grid.maps[0], atol=2.e-6)
                settle(90)
                for plot in grid.plots:
                    x = plot.trace_cursor.line.value()
                    y = sum(plot.viewRange()[1]) / 2
                    point = plot.mapFromScene(plot.vb.mapViewToScene(QtCore.QPointF(x, y)))
                    move_mouse(plot, point)
                    assert plot.trace_cursor.tag.isVisible()
                    assert plot.viewport().cursor().shape() == QtCore.Qt.SizeHorCursor
                    app.sendEvent(plot.viewport(), QtCore.QEvent(QtCore.QEvent.Leave))
                    assert not plot.trace_cursor.tag.isVisible()
            settle(260)
            inspector.grab().save(str(folder / (name + ".png")))
            check_png(name)
            if kind == FX:
                check_spectral_pair()
        log("f-x spectrum, directional filtering, linked band views and export passed")
        inspector.kinds.button(AUTO_CORR).click()
        settle()
        auto = inspector.autocorr
        assert auto.isVisible() and np.isclose(auto.data[0], 1.) and inspector.geometry() == analysis_geometry
        auto.limit.setValue(140)
        inspector.grab().save(str(folder / "analysis-autocorrelation.png"))
        check_png("autocorrelation")
        auto.positive.click()
        assert auto.lags[0] == 0 and auto.lags[-1] == 140
        inspector.clear_selection()
        log("live spectrum selections, f-k and single-trace autocorrelation passed")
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
        assert not inspector.readout.isVisible() and inspector.select.isVisible()
        inspector.select.click()
        drag_section((8, 100), (55, 460))
        assert inspector.selection[:2] == (8, 55)
        drag_section((30, 300), (34, 333))
        assert inspector.selection[:2] == (12, 59)
        assert all(ds.vol.name in inspector.clipboard_text for ds in win.datasets)
        assert "50.000%" in inspector.clipboard_text
        inspector.grab().save(str(folder / "statistics.png"))
        check_png("statistics")
        inspector._export_menu()
        bare_png = next(a for a in inspector.menu.actions() if "仅保留图表" in a.text())
        bare_png.trigger()
        assert bare_png.isChecked()
        check_png("statistics-bare")
        bare_png.trigger()
        saved = inspector.selection
        inspector.methods.button(MEASURE).click()
        assert inspector.points == [(1, 35), (31, 98)]
        inspector.methods.button(REGION).click()
        assert inspector.selection == saved
        inspector.transform_tab.click()
        field = inspector.wavefield
        await_result()
        settle(180)
        assert all(b.isVisible() and b.menu() is None for b in field.tools.items.values())
        field.tools.items["shearlet"].click()
        section = await_tool("shearlet")
        assert section.window() is inspector
        deadline = perf_counter()+8
        while not section.result_current() and perf_counter() < deadline:
            settle(25)
        assert section.result_current()
        section.advanced.click()
        settle(350)
        assert section.controls.isVisible() and section.controls.y() == 0
        inspector.grab().save(str(folder / "transform-tools.png"))
        inspector.processing.tabs.items["migration"].click()
        migration = await_tool("migration")
        assert migration.isVisible()
        migration.close()
        inspector.leave_processing()
        settle(180)
        assert field.isVisible() and inspector.processing is None
        log("Direct transform tabs, embedded shearlet options and migration passed")
        for method, option, name in ((0, 0, "radon"), (0, 1, "parabolic"), (0, 2, "hyperbolic"),
                                     (1, 0, "lag"), (2, 0, "envelope"), (2, 1, "phase"),
                                     (2, 2, "frequency")):
            if method == 0:
                field.curve.button(option).click()
            elif method == 2:
                if not field.attributes:
                    inspector.attributes_tab.click()
                field.attribute.button(option).click()
            else:
                inspector.compare_tab.click()
                inspector.correlation_tab.click()
                other = field.pair_view.other
                assert other.isVisible() and other.backdrop.image is not None
                target_image = other.backdrop.image
            if option == 0:
                assert inspector.selection == (0, inspector.section.cols-1, 0, inspector.section.rows-1)
                inspector.select_region(saved)
            deadline = perf_counter() + 8
            while not inspector.action.isEnabled() and perf_counter() < deadline:
                settle(40)
            assert field.result is not None, field.message.text()
            assert inspector.geometry() == analysis_geometry
            assert inspector.selection == saved and field.plot.isVisible()
            if field.paired:
                valid = field.result.best >= 0
                assert valid.any() and np.all(field.result.lags[field.result.best[valid]] == 0)
                assert np.nanmax(np.abs(field.result.refined)) == 0
                pair_view = field.pair_view
                assert pair_view.other.isVisible() and pair_view.other.bounds == saved
                assert pair_view.other.backdrop.image is target_image
                assert inspector.select.isVisible() and not inspector.select.isChecked()
                field.select_trace(18)
                geometry = inspector.body.geometry()
                for trigger, popup, key in ((inspector.range_bar, inspector.range_bar.editor, "range"),
                                            (pair_view.display_button, pair_view.settings, "legend"),
                                            (pair_view.more, pair_view.details, "lag-details")):
                    trigger.click()
                    settle(75)
                    assert popup.isVisible() and inspector.body.geometry() == geometry
                    popup.grab().save(str(folder / f"analysis-{key}.png"))
                    popup.close()
                log("analysis editors and lag details preserved plot geometry")
                x = saved[0] + 18
                start = (x, 40)
                section = inspector.section
                move_mouse(section, section.mapFromScene(section.vb.mapViewToScene(QtCore.QPointF(*start))))
                assert section.viewport().cursor().shape() == QtCore.Qt.SizeHorCursor
                drag_section(start, (x+6, 40))
                assert section.line.value() == pair_view.other.line.value() == x+6
                assert pair_view.guide.value() == x+6
                drag_section((x+6, 40), (saved[1]+4, 40))
                assert section.line.value() == pair_view.other.line.value() == saved[1]
                assert pair_view.pick[0] == saved[1]
                drag_section((saved[1], 40), (x+6, 40))
                assert inspector.selection == saved
                log("correlation target on entry, linked trace and gate limits passed")
                pair_view.expand.click()
                pair_view.align.click()
                settle(250)
                assert inspector.geometry() == analysis_geometry
                assert len(pair_view.traces[1].getData()[1]) == saved[3]-saved[2]+1
                inspector.grab().save(str(folder / "analysis-aligned.png"))
                check_png("aligned", "marked")
                check_preview()
                drag_section((20, 230), (24, 261), verify_live=True)
                assert inspector.selection != saved and inspector.result_current()
                assert pair_view.more.isEnabled()
                assert pair_view.other.backdrop.image is target_image
                assert pair_view.guide.value() == section.line.value() == pair_view.other.line.value()
                log("live correlation gate, synchronized guide and completed result passed")
                pair_view.expand.click()
                settle(240)
                assert pair_view.detail.isHidden()
            else:
                assert field.overlay.isVisible()
                if field.attributes:
                    assert field.result.kind == name and np.isfinite(field.result.values).any()
                    if option == 0:
                        assert field.attribute_pick is None
                        check_png("attributes", "attributes")
                        drag_section((24, 200), (22, 190), verify_live=True)
                        assert inspector.selection != saved and not field.previewing
                        inspector.select_region(saved)
                        settle(250)
                        assert field.result is not None and inspector.action.isEnabled()
                        log("instantaneous attribute gate preview and release passed")
                        field.select_attribute(36, 12)
                else:
                    assert field.radon == option and np.isfinite(field.result.stack).all()
            settle(100)
            inspector.grab().save(str(folder / f"analysis-{name}.png"))
            vb = field.plot.vb
            vb.scaleBy((.55, .55))
            zoom = vb.viewRange()
            pos = inspector.index.value()
            nav._seek(pos+1)
            deadline = perf_counter() + 5
            while not field.previewing and perf_counter() < deadline:
                settle(25)
            assert field.previewing and inspector._drawn == pos+1
            assert not inspector.action.isEnabled() and inspector.geometry() == analysis_geometry
            np.testing.assert_allclose(vb.viewRange(), zoom)
            if field.radon is not None:
                assert field.result.stack.shape[1] == 41
            nav._commit(pos)
            deadline = perf_counter() + 8
            while not inspector.action.isEnabled() and perf_counter() < deadline:
                settle(30)
            assert inspector.action.isEnabled() and not field.previewing and inspector._drawn == pos
            np.testing.assert_allclose(vb.viewRange(), zoom)
            vb.scaleBy((8, 8))
            np.testing.assert_allclose(vb.viewRange(), field.plot.full)
        log("all seven heatmaps passed zoom bounds, live preview and full-resolution release")
        check_field_pair()
        inspector.pages.button(1).click()
        assert field.overlay is None and not inspector.section.line.isVisible()
        log("linear, parabolic and hyperbolic Radon, fractional delay and instant attributes passed")
        from .diagnostic_panel import NOISE, SIMILARITY, SHOTS, COHERENCE, DIP
        inspector.quality_tab.click()
        diagnostic = inspector.diagnostic
        def check_analysis_list(combo, label):
            combo.showPopup()
            settle(90)
            try:
                view = combo.view()
                assert view.verticalScrollBar().maximum() == 0, label
                for i in range(combo.count()):
                    rect = view.visualRect(view.model().index(i, 0))
                    assert 0 <= rect.top() and rect.bottom() < view.viewport().height(), (label, rect)
                view.window().grab().save(str(folder / (label + ".png")))
            finally:
                combo.hidePopup()

        for tool in (NOISE, SIMILARITY, SHOTS, COHERENCE, DIP):
            diagnostic.tools.button(tool).click()
            if tool == SIMILARITY:
                diagnostic.choices[tool].setCurrentIndex(1)
            deadline = perf_counter()+8
            while not inspector.result_current() and perf_counter() < deadline:
                settle(40)
            assert inspector.result_current(), (tool, diagnostic.notice.text())
            assert inspector.geometry() == analysis_geometry
            if tool == SHOTS:
                assert len(diagnostic.curves) == inspector.vol.ns
            else:
                assert diagnostic.values.shape == inspector.face.shape
            if tool == SIMILARITY:
                check_analysis_list(diagnostic.choices[tool], "quality-metrics")
                check_analysis_list(diagnostic.target, "quality-source")
            pos = (inspector.index.value()+1) % inspector.vol.ns
            nav._seek(pos)
            deadline = perf_counter()+5
            while inspector._drawn != pos and perf_counter() < deadline:
                settle(20)
            assert inspector._drawn == pos and not inspector.result_current()
            if tool == SHOTS:
                assert all(marker.value() == pos for _, _, marker in diagnostic.graphs)
            else:
                assert diagnostic.previewing
            nav._commit(pos)
            deadline = perf_counter()+6
            while not inspector.result_current() and perf_counter() < deadline:
                settle(30)
            assert inspector.result_current() and not diagnostic.previewing
            inspector.grab().save(str(folder / f"quality-{diagnostic.metric}.png"))
        log("quality motion, full-resolution release, shot markers and popup rows passed")
        inspector.close()
        log("analysis passed: FFT, STFT, f-k PNG, measurement and regional comparison")
        from .export_dialog import ExportDialog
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
        if win._window_anim_running():
            assert win.slice_empty.isVisible() and win.body_split.isHidden()
            assert win.welcome_content.graphicsEffect().opacity() < 1.
            settle(65)
            capture("home-transition")
        settle(style.MOTION["home"] + 40)
        assert win.welcome_content.graphicsEffect() is None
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
        assert win.section_grid.many and not win._content_shown["right"]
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
        assert all("dB" in field.text() for _, field in triple.readout.fields if field.isVisible())
        triple.grab().save(str(folder / "fk-three.png"))
        assert triple.diff_tab.isEnabled()
        class FloatingControls(QtCore.QObject):
            def eventFilter(self, obj, event):
                if (event.type() == QtCore.QEvent.Show
                        and isinstance(obj, (QtWidgets.QComboBox, QtWidgets.QLabel)) and obj.isWindow()):
                    floating.append(type(obj).__name__)
                return False

        floating = []
        watcher = FloatingControls()
        geometry = triple.geometry()
        app.installEventFilter(watcher)
        try:
            triple.diff_tab.click()
            settle(150)
            assert triple.geometry() == geometry
            triple.close()
            win.open_analysis()
        finally:
            app.removeEventFilter(watcher)
        settle()
        assert not floating and triple.size() == geometry.size(), (floating, geometry, triple.geometry())
        log("analysis page size and reopen without floating controls passed", triple.size())
        diff = triple.difference
        assert diff.isVisible() and diff.reference.count() == 3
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
        diff.minuend.setCurrentIndex(2)
        diff.reference.setCurrentIndex(1)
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
        height = diff.plots[0].height()
        move_mouse(diff.plots[2], diff.plots[2].viewport().rect().center())
        assert diff.plots[0].height() == height
        assert "采样点" in diff.readout.full_text()
        assert all(item.text() for item in diff.amplitudes)
        assert diff.fit_button.isVisible()
        triple.grab().save(str(folder / "difference.png"))
        height = diff.plots[0].height()
        diff.detail.click()
        settle(120)
        assert diff.details.isVisible() and diff.scale.width() >= diff.scale.sizeHint().width()
        triple.grab().save(str(folder / "difference-details.png"))
        diff.detail.click()
        settle(120)
        assert diff.plots[0].height() == height
        original_size = triple.size()
        triple.resize(850, 575)
        settle(180)
        assert diff.controls.geometry().top() > triple.tabs.geometry().bottom() or (
            diff.controls.geometry().left() > triple.tabs.geometry().right())
        triple.grab().save(str(folder / "difference-narrow.png"))
        triple.resize(original_size)
        settle(180)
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
        win._append_dataset(build_sample_volume(), "", "D")
        settle(450)
        grid = win.section_grid
        assert grid.two_rows and win._content_shown == dict(slice=True, trace=False, right=False)
        assert win.capsule.grid_btn.isVisible() and not win.capsule.swap_btn.isEnabled()
        plots = [p.view.getViewBox() for p in win.panels]
        assert np.ptp([p.height() for p in plots]) <= 3
        assert grid.rows[0].sizes() == grid.rows[1].sizes()
        win._on_pick(3, 21, 92)
        assert len({p.view._line.getXPos() for p in win.panels}) == 1
        assert all(np.allclose(p.view.viewRange(), views[0].viewRange()) for p in win.panels)
        capture("quad")
        assert not win.chk_probe.isChecked() and not win.chk_highlight.isChecked()
        assert not any(panel._selected for panel in win.panels)
        before = win.active, [dict(ds.pos) for ds in win.datasets]
        probe_view = win.panels[0].view
        win._on_hover(0, 12, 94)
        settle(65)
        assert win.status.reading and len(win.status.reading.values) == 4
        assert not any(hasattr(p, "_probe_target") for p in win.panels)
        capture("quad-readings")
        win.chk_highlight.click()
        assert [i for i, p in enumerate(win.panels) if p._selected] == [win.active]
        win.chk_probe.click()
        move_mouse(probe_view, probe_view.image_rect().center())
        settle(65)
        reading = win.status.reading
        assert reading and len(reading.values) == 4
        for i, value, _ in reading.values:
            assert value == win.datasets[i].vol.data[reading.indices]
            if i != reading.source:
                assert win.panels[i]._probe_target.isVisible()
        assert before == (win.active, [ds.pos for ds in win.datasets])
        capture("quad-probe")
        win.chk_probe.click()
        win.chk_highlight.click()
        assert not any(p._selected or (hasattr(p, "_probe_target") and p._probe_target.isVisible())
                       for p in win.panels)
        probe_view.hover_left.emit()
        assert win.status.reading is None
        log("four raw amplitudes, linked marker positions and unchanged picks passed")
        log("four grid plot sizes", [(round(p.width()), round(p.height())) for p in plots])
        quad_geometry = win.geometry()
        assert grid.contentsRect() == grid.rect()
        assert all(row.width() == grid.width() for row in grid.rows)
        zoom = views[0].viewRange()
        btn = win.capsule.grid_btn

        def switch_grid():
            start = perf_counter()
            btn.click()
            prepared = perf_counter()
            frames = []
            if win._window_anim_running():
                win._layout_anim.valueChanged.connect(lambda _: frames.append(perf_counter()))
            deadline = perf_counter() + 3
            while win._window_anim_running() and perf_counter() < deadline:
                settle(16)
            assert not win._window_anim_running() and win.work_host.layout().isEnabled()
            settle(40)
            if len(frames) > 1:
                intervals = np.diff(frames) * 1000
                log("grid", grid.mode, "prepare ms", round((prepared-start)*1000, 1),
                    "ticks", len(frames), "ms median/max",
                    np.round([np.median(intervals), intervals.max()], 1))

        switch_grid()
        assert grid.mode == "1x4" and grid.rows[0].count() == 4 and grid.rows[1].isHidden()
        assert win._content_shown == dict(slice=True, trace=True, right=False)
        assert all(np.allclose(p.viewRange(), zoom) for p in plots)
        assert np.ptp([p.width() for p in plots]) <= 4
        assert all(p.view._line.isVisible() for p in win.panels)
        log("four in a row plot sizes", [(round(p.width()), round(p.height())) for p in plots])
        row_geometry = win.geometry()
        capture("four-row")
        grid.toggle(3)
        settle(100)
        assert win.panels[3].isVisible() and grid.detail == 3
        grid.restore()
        switch_grid()
        assert grid.two_rows and not win._content_shown["trace"]
        log("quad / row / quad window geometry", quad_geometry, row_geometry, win.geometry())
        assert win.geometry().topLeft() == row_geometry.topLeft() == quad_geometry.topLeft()
        assert win.height() == row_geometry.height() == quad_geometry.height()
        assert win.width() <= row_geometry.width()
        assert all(row.widget(0).x() == 0 and row.widget(1).geometry().right() == grid.width()-1
                   for row in grid.rows)
        capture("quad-return")
        assert all(np.allclose(p.viewRange(), zoom) for p in plots)
        log("four layouts, shared axes and switching from row detail passed")
        src, dst = win.panels[0], win.panels[3]
        win._begin_drag(src.header, src, src.header.mapToGlobal(src.header.rect().center()))
        win._move_drag(dst.mapToGlobal(dst.rect().center()))
        settle(180)
        assert win._drag["intent"].order == (3, 1, 2, 0)
        win.grab().save(str(folder / "swap-quad.png"))
        win.docking.cancel()
        await_landing(win.size())
        win.open_analysis()
        four = win._analysis
        settle(300)
        assert len(four.spectrum.sample_data[0]) == 4
        four.grab().save(str(folder / "four-spectra.png"))
        from . import analysis_export
        analysis_export.write(four, folder/"four.csv", "csv")
        analysis_export.write(four, folder/"four.svg", "svg")
        four.methods.button(REGION).click()
        four.source.setCurrentIndex(2)
        settle(300)
        assert four.table.columnCount() == 5
        for i in range(4):
            header = four.table.horizontalHeaderItem(i+1)
            assert header.text().startswith(str(i+1)) and not header.icon().isNull()
            assert ("基准" in header.text()) == (i == 2)
            assert four.names[i] in header.toolTip()
        four.grab().save(str(folder / "four-statistics.png"))
        analysis_export.write(four, folder/"four-statistics.csv", "csv")
        log("four statistics columns remained in source order with reference 3")
        original_positions = [dict(ds.pos) for ds in win.datasets]
        four.attributes_tab.click()
        four.index.setValue(6)
        crop = (8, 48, 45, 310)
        four.select_region(crop)
        deadline = perf_counter()+6
        while not four.figure_button.isEnabled() and perf_counter() < deadline:
            settle(40)
        assert four.figure_button.isEnabled() and four.figure_button.isVisible()
        inherited = []
        deadline = perf_counter()+8

        def inspect_figure():
            dialog = app.activeModalWidget()
            if isinstance(dialog, ExportDialog):
                if dialog.studio.canvas.image.isNull() and perf_counter() < deadline:
                    QtCore.QTimer.singleShot(100, four, inspect_figure)
                    return
                try:
                    inherited.append((dialog.content(), dialog.sheet.single,
                                      not dialog.studio.canvas.image.isNull()))
                    dialog.grab().save(str(folder/"analysis-figure.png"))
                finally:
                    dialog.reject()
            elif perf_counter() < deadline:
                QtCore.QTimer.singleShot(100, four, inspect_figure)

        QtCore.QTimer.singleShot(300, four, inspect_figure)
        four.figure_button.click()
        assert inherited == [("slice_image", (2, four.mode, 6, crop), True)], inherited
        assert [ds.pos for ds in win.datasets] == original_positions
        log("analysis figure inherited source 3, local slice and selection", inherited)
        four.close()
        paper = ExportDialog([dict(label=ds.key, vol=ds.vol, pos=ds.pos, display_name=ds.display_name)
                              for ds in win.datasets], win.active, folder, "sheet",
                             line_styles=win.line_styles, mode=win.mode, parent=win)
        paper.output_paths = lambda: win.export_service.output_paths(paper)
        paper.studio.bind(win.export_service.preview_figure, win.render_slots())
        paper.content_ctl.set_value("slice_image")
        paper._on_content()
        paper.show()
        paper.sheet.match.click()
        settle(400)
        assert len(paper.studio.canvas.panels) == 4 and paper.sheet.linked.isChecked()
        paper.sheet.set_operands(2, 1, 0)
        paper.sheet.set_operands(3, 2, 0)
        paper.sheet.enhance.click()
        settle(400)
        assert not paper.studio.canvas.image.isNull() and paper.sheet.enhanced()
        paper.grab().save(str(folder / "four-residuals.png"))
        assert "拼图" in paper.studio.preview_title.text()
        paper.content_ctl.set_value("slices")
        paper._on_content()
        paper.combo_scope.setCurrentIndex(paper.combo_scope.findData("all"))
        settle(250)
        assert paper.receipt.isVisible() and not paper.studio.save_project.isVisible()
        assert len([row for row, _ in paper.receipt.rows if row.isVisible()]) == 4
        assert "_d1" in paper.slice_preview.text()
        paper.grab().save(str(folder / "conversion.png"))
        confirmations = []

        def inspect_confirmation():
            for box in paper.findChildren(QtWidgets.QMessageBox):
                if box.isVisible():
                    confirmations.append(box.text())
                    box.grab().save(str(folder / "conversion-confirm.png"))
                    box.reject()

        QtCore.QTimer.singleShot(150, paper, inspect_confirmation)
        assert not paper._confirm() and confirmations, confirmations
        log("four-source conversion review passed")
        paper.close()
        paper.deleteLater()
        log("four spectra, SVG, CSV, workspace composition and grouped residuals passed")
        grid.toggle(2)
        settle()
        assert [p.isVisible() for p in win.panels] == [False, False, True, False]
        capture("quad-detail")
        grid.cycle()
        assert win.active == 3 and grid.detail == 3
        grid.restore()
        original = win.geometry()
        start = perf_counter()
        win.capsule.buttons["side3d"].click()
        click_ms = (perf_counter()-start)*1000
        verify_gl("quad-reopened")
        assert win.geometry() == original
        log("four 3D click / ready ms", round(click_ms, 1), round((perf_counter()-start)*1000, 1))
        win._toggle_content("right")
        settle()
        win.panels[3].remove_source.click()
        settle()
        assert not grid.quad and grid.rows[0].count() == 3
        assert not win._content_shown["right"]
        log("four synchronized sections, detail, 3D override and return passed")
        win.panels[1].remove_source.click()
        settle()
        assert len(win.datasets) == 2 and win.datasets[win.active].key == "C"
        log("three synchronized views and removal passed")
        win.clear_data()
        settle()
        win.btn_sample.click()
        settle(650)
        assert len(win.datasets) == 1
        assert win.btn_add.isVisible() and not win.cards["compare"].isVisible()
        source = win.tools.source_buttons[0]
        assert source.isVisible() and source.more.isVisible()
        from .workbench import NameEditor
        win.tools.rename(0)
        editor = source.findChild(NameEditor)
        assert editor and editor.isVisible()
        editor.setText("单份数据测试")
        editor.returnPressed.emit()
        settle(80)
        assert win.datasets[0].display_name == "单份数据测试"
        win.tools.set_alias(0, "")
        win.open_analysis()
        settle(180)
        assert win._analysis.diff_tab.isHidden()
        win._analysis.grab().save(str(folder / "single-analysis.png"))
        single = win._analysis
        single.select_region((6, 28, 120, 310))
        single.refresh()
        for x in range(7, 15):
            single.adjust_region((x, x+22, 120, 310))
            assert single.action.isEnabled() and single.action.text() == "导出频谱"
            settle(24)
        assert single.ensure_result() and single.selection == (14, 36, 120, 310)
        log("single source rename and selection export readiness passed")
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
        win.cards["cut"].set_expanded(True, animate=False)
        settle(150)
        row = win.mode_ctl
        clip = win.cards["cut"]._body
        full = QtCore.QRect(row.mapTo(clip, QtCore.QPoint()), row.size())
        assert clip.rect().contains(full), (full, clip.rect())
        log("slice buttons and container heights", row.height(), clip.height())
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
        exercise_returns()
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
        anchored = set()

        class ScaleMonitor(QtCore.QObject):
            def eventFilter(self, obj, ev):
                if ev.type() == QtCore.QEvent.Paint:
                    anchored.add((obj.mapTo(win.cards["data"], QtCore.QPoint()).y(), obj.height()))
                return False

        monitor = ScaleMonitor()
        win.btn_scales.installEventFilter(monitor)
        for delay in (240, 35, 30, 240):
            win.btn_scales.click()
            settle(delay)
        win.btn_scales.removeEventFilter(monitor)
        assert len(anchored) == 1 and win.spin_dt.isVisible(), anchored
        log("scale button y/height during rapid toggles", anchored)
        exercise_returns()
        exercise(True)
        verify_gl("docked")
        # Switch the pinned axis too. This moves the GL pane between splitters.
        area = win.work_host
        root, size = win.work_tree, win.size()
        for name, expected in (("right", "AL"), ("trace", "BT")):
            head = getattr(win, name+"_header")
            panel = getattr(win, name+"_frame")
            end = area.mapToGlobal(QtCore.QPoint(25, 46))
            win._begin_drag(head, panel, head.mapToGlobal(head.rect().center()))
            win._move_drag(end)
            settle(165)
            assert win._drag["intent"].preset == expected
            win._finish_drag(end)
            await_landing(size)
            assert win._layout_key() == expected and root is win.work_tree
            verify_gl("move-"+name)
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
            if i == 3:
                d.grab().save(str(folder / "figure-four.png"))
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
        # Match a dense single-file workspace without allocating a 1.4 GiB volume.
        from .volume import SeisVolume
        win.clear_data()
        win._size_mode, win._user_size = "smart", None
        r = np.linspace(-1, 1, 601)[:, None]
        t = np.arange(1024) - 46 - 300*r**2
        face = (np.cos(t*.43)*np.exp(-(t/23)**2) - .0011777).astype("f4")
        volume = SeisVolume("mme_output", np.broadcast_to(face, (601, 601, 1024)))
        win._install_primary(volume, "", "mme_output")
        settle(600)
        if "right" not in win._layout_vis():
            win._toggle_content("right")
            settle(600)
        rect = win.panels[0].view.image_rect()
        log("single 601 x 1024 window", win.size(), "plot", rect.size(), "aspect", rect.width()/rect.height())
        editor = win.slice_slider.editor.lineEdit()
        assert editor.width() >= editor.fontMetrics().horizontalAdvance(editor.text()) + 4
        assert .93 <= rect.width()/rect.height() <= 1.10
        panel = win.panels[0]
        move_mouse(panel.view, rect.bottomRight() - QtCore.QPoint(25, 28))
        settle(100)
        assert panel.hover.isVisible() and panel.hover.geometry().left() < rect.center().x()
        assert panel.hover.text() == panel.hover._full
        assert "-1.17770e-03" in panel.hover.text()
        log("single scale", win.tools.scale.isVisible(), win.tools.scale.width(), "track", win.playhead.width())
        capture("single-dense")
        win._toggle_content("right")
        settle(500)
        rect = panel.view.image_rect()
        log("single without volume", win.size(), "plot", rect.size(), "aspect", rect.width()/rect.height())
        assert not panel.hover.isVisible() or rect.contains(panel.hover.geometry())
        move_mouse(panel.view, rect.center() + QtCore.QPoint(42, 24))
        settle(80)
        assert panel.hover.isVisible() and rect.contains(panel.hover.geometry())
        capture("single-dense-2d")
        win.clear_data()
        from . import loaders
        from .widgets import VariableChoiceDialog
        from dataclasses import replace
        from scipy.io import savemat
        members = folder / "components.mat"
        savemat(str(members), {"east": data, "north": data*2})
        infos = [replace(i, roles=("shot", "recv", "time")) for i in loaders.list_variables(members)]
        picker = VariableChoiceDialog(members.name, infos, win)
        picker.show()
        picker.table.selectAll()
        settle(120)
        assert picker.go.isEnabled() and len(picker.selected()) == 2
        picker.grab().save(str(folder / "member-picker.png"))
        picker.close()
        assert win._import_paths([str(members)], variables=(infos, picker.selected()))
        settle(420)
        assert [ds.key for ds in win.datasets] == ["east", "north"]
        win.table.select_key("east")
        assert not win.btn_variable_compare.isEnabled() and win.btn_variable_compare.text() == "＋ 对比"
        win.table.itemDoubleClicked.emit(win.table.item(win.table.currentRow(), 0))
        assert win.active == 0 and len(win.datasets) == 2
        assert win.table.horizontalScrollBar().maximum() == 0
        assert win.table.columnWidth(0) >= win.table.fontMetrics().horizontalAdvance("2 · north") + 10
        capture("mat-compare")
        log("multi-variable MAT import and sidebar member location passed")
        win.clear_data()
        sections = folder / "sections.npz"
        np.savez(sections, **{key: data[i] for i, key in enumerate("abcd")}, volume=data)
        infos = [replace(info, roles=("shot", "recv", "time")[-info.ndim:])
                 for info in loaders.list_variables(sections)]
        first = next(i for i in infos if i.key == "a")
        assert win._import_paths([str(sections)], variables=(infos, [first]))
        settle(320)
        chip = win.capsule.buttons["side3d"]
        for key in "bcd":
            win.table.select_key(key)
            assert win.btn_variable_compare.isEnabled()
            win.btn_variable_compare.click()
            settle(350)
            assert chip.isVisible() and not chip.isEnabled() and not chip.toolTip()
        assert [ds.key for ds in win.datasets] == list("abcd")
        assert win.capsule.grid_btn.isVisible()
        win.capsule.grid_btn.click()
        settle(700)
        assert chip.isVisible() and not chip.isEnabled() and not chip.toolTip()
        capture("npz-four-sections")
        win._save_recent([Entry(str(sections), key) for key in "abcd"])
        menu.popup(win.btn_recent.mapToGlobal(win.btn_recent.rect().bottomLeft()))
        settle(120)
        menu.groups[0].click()
        settle(150)
        assert len(menu.rows) == 6 and menu.rows[-1].browse
        assert not menu.rows[-1].visibleRegion().isEmpty()
        assert menu.actionGeometry(menu.block).height() >= menu.scroll.height()
        menu.grab().save(str(folder / "recent-variables.png"))
        menu.close()
        win.table.select_key("volume")
        win.btn_load.click()
        settle(400)
        assert chip.isVisible() and chip.isEnabled()
        log("four NPZ sections, disabled volume control, recent tree and mixed ranks passed")
        win.clear_data()
        settle(650)
        win.btn_find.click()
        finder = win.btn_find.popup
        finder.query.setText("互相关时移")
        settle(160)
        assert finder.demo.isVisible()
        finder.grab().save(str(folder / "try-delay.png"))
        finder.help_button.click()
        settle(160)
        assert finder.notes.isVisible() and finder.notes.key == "correlation"
        finder.grab().save(str(folder / "try-delay-guide.png"))
        finder.demo.click()
        settle(420)
        inspector = win._analysis
        await_result()
        result = inspector.wavefield.result
        np.testing.assert_array_equal(result.lags[result.best], 3)
        inspector.grab().save(str(folder / "delay.png"))
        inspector.wavefield.swap.click()
        await_result()
        result = inspector.wavefield.result
        np.testing.assert_array_equal(result.lags[result.best], -3)
        log("finder delayed example, +3 samples and swapped -3 samples passed")
        win.btn_zero_offset.click()
        await_result()
        profile, meta = matrix(inspector)
        shots = np.arange(win.vol.ns)
        np.testing.assert_array_equal(profile, win.vol.data[shots, 2*shots, :].T)
        assert meta["method"] == "spacing"
        inspector.grab().save(str(folder / "zero-offset.png"))
        write(inspector, folder / "zero-offset-section.png", "png")
        inspector.zero_offset.rule.setCurrentIndex(0)
        await_result()
        np.testing.assert_array_equal(matrix(inspector)[0], win.vol.data[shots, shots, :].T)
        inspector.close()
        log("zero-offset extraction, spacing and same-index traces passed")
        log("PASS")
        app.exit(0)
    except BaseException:
        log(traceback.format_exc())
        app.exit(1)
