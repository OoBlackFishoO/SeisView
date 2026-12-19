"""Compose independent shot gathers without moving the main workspace."""
from __future__ import annotations

from dataclasses import replace
import re

from PySide6 import QtCore, QtGui, QtSvg
import numpy as np

from . import render, view2d
from .display_pipeline import DisplayPipeline
from .export import ExportError
from .figure_options import FIGURE_TEXT
from .figure_marks import Rect, draw_mark, plot_area, section_pixels
from .volume import display_face, shared_clim, residual_limits

LAYOUTS = ((1, 1), (1, 2), (1, 3), (2, 2))


def selected(dlg):
    return getattr(dlg, "sheet", None) is not None and dlg.sheet.active()


def validate(host, dlg):
    rows, cols = dlg.sheet.shape()
    cells = dlg.sheet.cells()
    if (rows, cols) not in LAYOUTS or rows * cols != len(cells) + int(dlg.sheet.residual()):
        raise ExportError("请为每一格选择数据和炮索引。")
    for index, shot in cells:
        if index is None or not 0 <= index < len(host.datasets):
            raise ExportError("请选择有效的剖面数据。")
        vol = host.datasets[index].vol
        if vol.nr < 2 or not 0 <= shot < vol.ns:
            raise ExportError("炮索引超出当前数据范围，或数据仅有单道。")
    if dlg.sheet.residual():
        from .quality import grid_mismatch
        (i, sa), (j, sb) = cells
        a, b = host.datasets[i].vol, host.datasets[j].vol
        if sa != sb or i == j:
            raise ExportError("残差分析需要两份不同数据的同一炮。")
        reason = grid_mismatch(a, b)
        if reason:
            raise ExportError(reason)
        if a.nr * a.nt > 8_000_000:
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


def _paint(painter, host, dlg, opt, cells, quick):
    w, h = opt.pixel_size()
    rows, cols = dlg.sheet.shape()
    settings = host._display_settings()
    cmap = opt.cmap or settings.cmap
    residual = dlg.sheet.residual()
    agc = None if residual else settings.agc_window_for("shot")
    limit = min(settings.decimation or 1200, 1200)

    def image(k, shot, sampled):
        return display_face(host.datasets[k].vol, "shot", shot,
                            max_side=limit if sampled else None, agc_window=agc)

    # The same sample population fixes the amplitude range for proof and print.
    samples = {cell: image(*cell, True) for cell in dict.fromkeys(cells)}
    base = shared_clim([samples[cell] for cell in cells],
                       "p98" if agc is not None else settings.clim_mode, settings.manual_halfwidth)
    limits = DisplayPipeline.scale_window(base, settings)
    if dlg.content() == "slice_image":
        limits = dlg.levels.resolve(limits, lambda: (samples[cell] for cell in cells))
    if residual:
        from .quality import subtract
        delta = subtract(*(samples[c] for c in cells))
        diff_limits = residual_limits(delta) if dlg.sheet.enhanced() else limits
    if not opt.transparent:
        painter.fillRect(0, 0, w, h, QtGui.QColor("white"))
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    font = QtGui.QFont(opt.font_family)
    f = opt.font_px()
    font.setPixelSize(f)
    painter.setFont(font)
    painter.setPen(QtGui.QPen(QtGui.QColor("#171717"), max(1., opt.line_width_px()*.65)))
    pad = max(3, round(.65*f))
    page = QtCore.QRectF(pad, pad, w-2*pad, h-2*pad)
    if opt.title:
        header = QtCore.QRectF(page.x(), page.y(), page.width(), 1.8*f)
        painter.drawText(header, QtCore.Qt.AlignmentFlag.AlignCenter, opt.title)
        page.setTop(header.bottom())
    label = FIGURE_TEXT[opt.language]["shot"][2]
    if dlg.sheet.enhanced() and opt.colorbar:
        # Two scales under their respective panels. Never use the input scale for C.
        bottom = replace(opt, colorbar_pos="bottom", colorbar_label=False)
        page.setBottom(page.bottom()-2.65*f)
        for start, span, palette, bounds in ((0, 2, cmap, limits), (2, 1, cmap, diff_limits)):
            area = QtCore.QRectF(page.x()+start*page.width()/3, page.bottom(),
                                 span*page.width()/3, 2.65*f)
            _bar(painter, area, bottom, palette, bounds, "")
    elif opt.colorbar:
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
    mark_height = round(1.4*f)
    ch = int((page.height()-(rows-1)*pad)/rows) - mark_height
    if cw < f*8 or ch < f*7:
        raise ExportError("图幅太小，请增大宽高或减小字号。")
    tile = replace(opt, width_mm=cw*25.4/opt.dpi, height_mm=ch*25.4/opt.dpi,
                   colorbar=False, title="")
    panels = [*cells, cells[0]] if residual else cells
    for n, (k, shot) in enumerate(panels):
        ds = host.datasets[k]
        extent, xlabel, ylabel, _ = opt.section_axes(ds.vol, "shot", shot)
        if residual and n == 2:
            data = delta if quick else subtract(*(image(*c, False) for c in cells))
            bounds = diff_limits
        else:
            data = samples[k, shot] if quick else image(k, shot, False)
            bounds = limits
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
            left = page.x() + (n % cols)*(cw+pad)
            top = page.y() + (n // cols)*(ch+mark_height+pad)
            painter.drawText(QtCore.QRectF(left+f, top, cw-f, mark_height),
                             QtCore.Qt.AlignmentFlag.AlignVCenter, f"({chr(97+n)})")
            dest = QtCore.QRectF(left, top+mark_height, cw, ch)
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


def annotate(painter, plot, dest, dlg, opt, n, quick):
    canvas = dlg.studio.canvas
    area = plot_area(plot, dest)
    if quick:
        w, h = opt.pixel_size()
        canvas.panels[n] = (Rect(area.x()/w, area.y()/h, area.width()/w, area.height()/h),
                            section_pixels(plot).copy())
    elif canvas.marks:
        pixels = section_pixels(plot)
        for mark in canvas.marks:
            if mark.panel == n:
                draw_mark(painter, mark, area, pixels, opt.dpi/72)


def annotated_single(plot, dlg, options, path=None):
    """Render the plot and marks into one paint device, preserving SVG vectors."""
    def paint(p):
        page = Rect(0, 0, *options.pixel_size())
        if not options.transparent:
            p.fillRect(page, QtGui.QColor("white"))
        plot.scene().render(p, page, plot.getPlotItem().sceneBoundingRect(),
                            QtCore.Qt.AspectRatioMode.IgnoreAspectRatio)
        annotate(p, plot, page, dlg, options, 0, False)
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
