"""Compose independent shot gathers without moving the main workspace."""
from __future__ import annotations

from dataclasses import replace
import re

from PySide6 import QtCore, QtGui, QtSvg
import numpy as np

from . import render, view2d
from .panel_links import extent_for, valid_window
from .display_pipeline import DisplayPipeline
from .export import ExportError
from .figure_options import FIGURE_TEXT, PANEL_GAP_EM, PANEL_LETTER_EM
from .figure_marks import Rect, draw_mark, plot_area, section_pixels
from .volume import face_shape, can_render_face, display_face, shared_clim, residual_limits

LAYOUTS = ((1, 1), (1, 2), (1, 3), (2, 2))


def selected(dlg):
    return getattr(dlg, "sheet", None) is not None and dlg.sheet.active()


def shared_axes(dlg, opt):
    """Share X down columns and Y across rows only on matching physical grids."""
    sheet = dlg.sheet
    if not sheet.active() or not sheet.share_axes.isChecked():
        return False, False
    rows, cols = sheet.shape()
    xs, ys = [], []
    for n, (index, shot) in enumerate(sheet.cells()):
        vol = dlg._entries[index]["vol"]
        extent, x, y, _ = extent_for(opt, vol, shot, sheet.links.windows[n], sheet.mode)
        # Unconfirmed header geometry cannot establish common receiver coordinates.
        source = index if vol.meta.get("geometry_known") is False else None
        height, width = face_shape(vol, sheet.mode)
        xs.append((x, extent[:2], width, vol.ds if sheet.mode == "recv" else vol.dx, source))
        ys.append((y, extent[2:], height, vol.ds if sheet.mode == "time" else vol.dt))
    # The residual inherits A's grid, subject to the stricter validation below.
    share_x = rows > 1 and xs[:cols] == xs[cols:]
    share_y = all(len(set(ys[i:i+cols])) == 1 for i in range(0, len(ys), cols))
    return share_x, share_y


def validate(host, dlg):
    rows, cols = dlg.sheet.shape()
    cells = dlg.sheet.cells()
    if (rows, cols) not in LAYOUTS or rows * cols != len(cells) + int(dlg.sheet.residual()):
        raise ExportError("请为每一格选择数据和炮索引。")
    for n, (index, shot) in enumerate(cells):
        if index is None or not 0 <= index < len(host.datasets):
            raise ExportError("请选择有效的剖面数据。")
        vol = host.datasets[index].vol
        mode = dlg.sheet.mode
        if not can_render_face(vol, mode) or not 0 <= shot < vol.slice_index_range(mode):
            raise ExportError("该方向无法形成剖面，或切片索引超出范围。")
        _, other = dlg.sheet.operands(n)
        if other is not None:
            from .quality import grid_mismatch
            if dlg.sheet.residual() or dlg.content() != "slice_image":
                raise ExportError("请切换到剖面图，并取消 C = B − A 后再选择差值。")
            reason = grid_mismatch(vol, host.datasets[other].vol)
            if reason:
                raise ExportError(reason)
            if np.prod(face_shape(vol, mode)) > 8_000_000:
                raise ExportError("残差分析每幅最多支持 800 万个采样点。")
        box = dlg.sheet.links.windows[n]
        if box is not None and not valid_window(box, vol, mode):
            raise ExportError("显示范围超出数据，请在「联动与范围」中重新设置。")
    if dlg.sheet.links.ranges and not dlg.sheet.links.aligned():
        raise ExportError("联动范围与数据网格不符，请重新确认「联动与范围」。")
    if dlg.sheet.residual():
        from .quality import grid_mismatch
        (i, sa), (j, sb) = cells
        a, b = host.datasets[i].vol, host.datasets[j].vol
        if sa != sb or i == j:
            raise ExportError("残差分析需要两份不同数据的同一炮。")
        reason = grid_mismatch(a, b)
        if reason:
            raise ExportError(reason)
        if np.prod(face_shape(a, mode)) > 8_000_000:
            raise ExportError("残差分析每幅最多支持 800 万个采样点。")
    return cells


def _bar(p, area, opt, cmap, limits, label):
    """One continuous color scale for all panels."""
    f = opt.font_px()
    bottom = opt.colorbar_pos == "bottom"
    label_space = 1.45*f if opt.colorbar_label else 0
    if bottom:
        bar = QtCore.QRectF(area.left()+area.width()*.15, area.bottom()-2.3*f-label_space,
                            area.width()*.7, .65*f)
    else:
        bar = QtCore.QRectF(area.left()+.45*f, area.top()+area.height()*.11,
                            .65*f, area.height()*.78)
    start = bar.bottomLeft()
    ramp = QtGui.QLinearGradient(start, bar.bottomRight() if bottom else bar.topLeft())
    for i, rgb in enumerate(render.lut(cmap, 128)):
        ramp.setColorAt(i/127, QtGui.QColor(*map(int, rgb[:3])))
    p.fillRect(bar, ramp)
    p.drawRect(bar)
    for i in range(3):
        value = limits[0] + (limits[1]-limits[0])*i/2
        text = f"{value:.3g}"
        if bottom:
            rect = QtCore.QRectF(bar.x()+bar.width()*i/2-4*f, bar.bottom()+.15*f, 8*f, 1.4*f)
            p.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, text)
        else:
            rect = QtCore.QRectF(bar.right()+.25*f, bar.bottom()-bar.height()*i/2-.7*f, 7*f, 1.4*f)
            p.drawText(rect, QtCore.Qt.AlignmentFlag.AlignVCenter, text)
    if opt.colorbar_label:
        if bottom:
            p.drawText(QtCore.QRectF(area.x(), area.bottom()-label_space, area.width(), label_space),
                       QtCore.Qt.AlignmentFlag.AlignCenter, label)
        else:
            p.save()
            p.translate(area.right()-.75*f, bar.center().y())
            p.rotate(-90)
            p.drawText(QtCore.QRectF(-bar.height()/2, -.7*f, bar.height(), 1.4*f),
                       QtCore.Qt.AlignmentFlag.AlignCenter, label)
            p.restore()


def _shared_tile(plot, dest, row, col, rows, cols, shared, opt):
    """Reallocate the space freed by inner labels equally among the data rectangles."""
    share_x, share_y = shared
    item = plot.getPlotItem()

    def span(i, count, size, before, after, horizontal):
        # Each outer edge keeps the user's choice of title and number side.
        # Only remove the text, not the axis line or its ticks.
        saved = []
        for side, outside in ((before, i == 0), (after, i == count - 1)):
            axis = item.getAxis(side)
            length = axis.width() if horizontal else axis.height()
            keep = max(0, axis.style["tickLength"])
            if horizontal and length:
                # Leave room for the first/last number on the perpendicular axis.
                keep = max(keep, 1.45 * opt.font_px() - view2d._figure_margin(opt))
            freed = max(0, length - keep)
            saved.append(freed)
            if not outside and length:
                axis.showLabel(False)
                axis.setStyle(showValues=False)
                (axis.setWidth if horizontal else axis.setHeight)(length - freed)
        inner = size - sum(saved) / count
        start = i * inner + (saved[0] if i else 0)
        end = (i+1) * inner + saved[0] + (saved[1] if i == count-1 else 0)
        return round(start) - i*size, round(end) - round(start)

    if share_y:
        dx, width = span(col, cols, dest.width(), "left", "right", True)
        dest.translate(dx, 0)
        dest.setWidth(width)
    if share_x:
        dy, height = span(row, rows, dest.height(), "top", "bottom", False)
        dest.translate(0, dy)
        dest.setHeight(height)
    plot.resize(dest.size().toSize())
    item.layout.activate()
    view2d._refresh_plot_matrices(plot)
    view2d._fit_tick_labels(plot, opt)


def _paint(painter, host, dlg, opt, cells, quick):
    w, h = opt.pixel_size()
    rows, cols = dlg.sheet.shape()
    settings = host._display_settings()
    cmap = opt.cmap or settings.cmap
    residual = dlg.sheet.residual()
    mode = dlg.sheet.mode
    computed = dlg.sheet.calculated()
    agc = None if residual or computed else settings.agc_window_for(mode)
    limit = min(settings.decimation or 1200, 1200)

    links = dlg.sheet.links

    def image(n, sampled):
        k, shot = cells[n]
        def face(index):
            return display_face(host.datasets[index].vol, mode, shot,
                                max_side=limit if sampled else None, agc_window=agc,
                                window=links.windows[n])
        if n in computed:
            from .quality import subtract
            return subtract(face(dlg.sheet.operands(n)[1]), face(k))
        return face(k)

    samples = [image(n, True) for n in range(len(cells))]

    def scale(items):
        base = shared_clim(items, "p98" if agc is not None else settings.clim_mode,
                           settings.manual_halfwidth)
        scaled = DisplayPipeline.scale_window(base, settings)
        if dlg.content() == "slice_image":
            return dlg.levels.resolve(dlg.sheet.screen_limits or scaled, lambda: items)
        return scaled

    grouped = computed if dlg.sheet.enhanced() else []
    independent = links.different_limits() or bool(grouped)
    if grouped and not links.different_limits():
        originals = [v for i, v in enumerate(samples) if i not in grouped]
        limits = scale(originals or samples)
        enhanced = residual_limits(np.concatenate([samples[i].ravel() for i in grouped]))
        panel_bounds = [enhanced if i in grouped else limits for i in range(len(samples))]
    elif independent:
        panel_bounds = [links.limits[n] or scale([item]) for n, item in enumerate(samples)]
        dlg.levels.result.setText("各图独立")
        dlg.levels.result.setToolTip("\n".join(f"{chr(65+n)}   {a:.4g} … {b:.4g}"
                                              for n, (a, b) in enumerate(panel_bounds)))
    else:
        limits = scale(samples)
        panel_bounds = [limits]*len(cells)
    if residual:
        from .quality import subtract
        delta = subtract(*samples)
        diff_limits = residual_limits(delta) if dlg.sheet.enhanced() else limits
    if not opt.transparent:
        painter.fillRect(0, 0, w, h, QtGui.QColor("white"))
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    font = QtGui.QFont(opt.font_family)
    f = opt.font_px()
    font.setPixelSize(f)
    painter.setFont(font)
    painter.setPen(QtGui.QPen(QtGui.QColor("#171717"), max(1., opt.line_width_px()*.65)))
    pad = max(3, round(PANEL_GAP_EM*f))
    page = QtCore.QRectF(pad, pad, w-2*pad, h-2*pad)
    if opt.title:
        header = QtCore.QRectF(page.x(), page.y(), page.width(), 1.8*f)
        painter.drawText(header, QtCore.Qt.AlignmentFlag.AlignCenter, opt.title)
        page.setTop(header.bottom())
    label = FIGURE_TEXT[opt.language][mode][2]
    if residual and dlg.sheet.enhanced() and opt.colorbar:
        # Two scales under their respective panels. Never use the input scale for C.
        bottom = replace(opt, colorbar_pos="bottom", colorbar_label=False)
        page.setBottom(page.bottom()-2.65*f)
        for start, span, palette, bounds in ((0, 2, cmap, limits), (2, 1, cmap, diff_limits)):
            area = QtCore.QRectF(page.x()+start*page.width()/3, page.bottom(),
                                 span*page.width()/3, 2.65*f)
            _bar(painter, area, bottom, palette, bounds, "")
    elif opt.colorbar and not independent:
        bar = QtCore.QRectF(page)
        if opt.colorbar_pos == "bottom":
            page.setBottom(page.bottom()-f*(4.1 if opt.colorbar_label else 2.65))
            bar.setTop(page.bottom())
        else:
            metrics = painter.fontMetrics()
            widest = max(metrics.horizontalAdvance(f"{v:.3g}") for v in (*limits, sum(limits)/2))
            page.setRight(page.right()-widest-f*(3.2 if opt.colorbar_label else 1.7))
            bar.setLeft(page.right())
        _bar(painter, bar, opt, cmap, limits, label)
    cw = int((page.width()-(cols-1)*pad)/cols)
    mark_height = round(PANEL_LETTER_EM*f)
    ch = int((page.height()-(rows-1)*pad)/rows) - mark_height
    if cw < f*8 or ch < f*7:
        raise ExportError("图幅太小，请增大宽高或减小字号。")
    tile = replace(opt, width_mm=cw*25.4/opt.dpi, height_mm=ch*25.4/opt.dpi,
                   colorbar=independent and opt.colorbar, title="")
    shared = shared_axes(dlg, opt)
    panels = [*cells, cells[0]] if residual else cells
    tick_width = None
    if shared[0]:
        ranges = {extent_for(opt, host.datasets[k].vol, shot, links.windows[n], mode)[0][2:]
                  for n, (k, shot) in enumerate(cells)}
        if len(ranges) > 1:
            tick_width = view2d.common_tick_width(tile, ranges, ch)
    for n, (k, shot) in enumerate(panels):
        ds = host.datasets[k]
        diff = residual and n == 2
        extent, xlabel, ylabel, _ = extent_for(opt, ds.vol, shot, links.windows[0 if diff else n], mode)
        if diff:
            data = delta if quick else subtract(image(0, False), image(1, False))
            bounds = diff_limits
        else:
            data = samples[n] if quick else image(n, False)
            bounds = panel_bounds[n]
        x = xlabel if opt.xlabel_override is None else opt.xlabel_override
        y = ylabel if opt.ylabel_override is None else opt.ylabel_override
        if dlg.content() == "wiggle_image":
            finite = np.abs(data[np.isfinite(data)])
            gain = float(np.percentile(finite, 99)) if finite.size else 1.
            styles = dlg.line_styles()
            plot = view2d.build_wiggle_figure(
                data, extent, x, y, [(data, limits, gain or 1., styles[k % len(styles)])],
                n_traces=settings.wiggle_traces, gain=settings.wiggle_gain, invert_y=True,
                options=tile, out_fmt=dlg.fmt(), title="")
        else:
            plot = view2d.build_slice_figure(data, extent, cmap, bounds, x, y,
                                             options=tile, out_fmt=dlg.fmt(), title="")
        try:
            row, col = divmod(n, cols)
            dest = QtCore.QRectF(page.x() + col*(cw+pad),
                                 page.y() + row*(ch+mark_height+pad) + mark_height, cw, ch)
            if tick_width is not None:
                plot.getAxis(opt.y_numbers_side).setStyle(autoExpandTextSpace=False, tickTextWidth=tick_width)
                plot.getPlotItem().layout.activate()
            if any(shared):
                _shared_tile(plot, dest, row, col, rows, cols, shared, tile)
            letter = QtCore.QRectF(dest.x()+f, dest.y()-mark_height, dest.width()-f, mark_height)
            painter.drawText(letter, QtCore.Qt.AlignmentFlag.AlignVCenter, f"({chr(97+n)})")
            painter.save()
            try:
                painter.setClipRect(dest)
                plot.scene().render(painter, dest, plot.getPlotItem().sceneBoundingRect(),
                                    QtCore.Qt.AspectRatioMode.IgnoreAspectRatio)
                if dlg.content() == "slice_image":
                    annotate(painter, plot, dest, dlg, opt, n, quick)
            finally:
                painter.restore()
        finally:
            plot.close()
            plot.deleteLater()


def annotate(painter, plot, dest, dlg, opt, n, quick, marks=None):
    canvas = dlg.studio.canvas
    area = plot_area(plot, dest)
    if quick:
        w, h = opt.pixel_size()
        canvas.panels[n] = (Rect(area.x()/w, area.y()/h, area.width()/w, area.height()/h),
                            section_pixels(plot).copy())
    else:
        marks = canvas.marks if marks is None else marks
        if not marks:
            return
        pixels = section_pixels(plot)
        for mark in marks:
            if mark.panel == n:
                draw_mark(painter, mark, area, pixels, opt.dpi/72)


def annotated_single(plot, dlg, options, path=None, *, marks=None):
    """Render the plot and marks into one paint device, preserving SVG vectors."""
    def paint(p):
        page = Rect(0, 0, *options.pixel_size())
        if not options.transparent:
            p.fillRect(page, QtGui.QColor("white"))
        plot.scene().render(p, page, plot.getPlotItem().sceneBoundingRect(),
                            QtCore.Qt.AspectRatioMode.IgnoreAspectRatio)
        annotate(p, plot, page, dlg, options, 0, False, marks)
    return _page(dlg, options, path, paint)


def compose(host, dlg, options, *, quick=False, path=None):
    """Use identical painter geometry for both previews, PNG and vector SVG."""
    cells = validate(host, dlg)
    if dlg.content() == "wiggle_image":
        options = replace(options, colorbar=False)
    return _page(dlg, options, path, lambda p: _paint(p, host, dlg, options, cells, quick))


def _page(dlg, options, path, paint):
    w, h = options.pixel_size()
    svg = path is not None and dlg.fmt() == "svg"
    if svg:
        buffer = QtCore.QBuffer()
        buffer.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
        device = QtSvg.QSvgGenerator()
        device.setOutputDevice(buffer)
        device.setResolution(options.dpi)
        device.setSize(QtCore.QSize(w, h))
        device.setViewBox(QtCore.QRect(0, 0, w, h))
    else:
        device = QtGui.QImage(w, h, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
        if device.isNull():
            raise ExportError("无法分配画布，请减小图幅或 DPI。")
        device.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(device)
    try:
        paint(painter)
    finally:
        painter.end()
    if path is None:
        return device
    if svg:
        xml = bytes(buffer.data()).decode("utf8")
        xml = re.sub(r'(<svg\b[^>]*?)width="[^"]*" height="[^"]*"',
                     rf'\1width="{options.width_mm:g}mm" height="{options.height_mm:g}mm"', xml, count=1)
        path.write_text(xml, encoding="utf8")
    else:
        device.setDotsPerMeterX(round(options.dpi/.0254))
        device.setDotsPerMeterY(round(options.dpi/.0254))
        if not device.save(str(path), "PNG"):
            raise ExportError("PNG 写入失败。")
