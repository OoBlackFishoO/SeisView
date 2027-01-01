"""Index-accurate picking and plots shared by the inspection tools."""
from html import escape

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import render, style, view2d
from .trace_cursor import TraceCursor, trace_pen

Qt = QtCore.Qt


class PlotKey(QtWidgets.QWidget):
    """Small vector keys for the annotations visible in an analysis plot."""

    def __init__(self, *, right=False):
        super().__init__()
        self.right = right
        self.items = ()
        font = self.font()
        font.setPixelSize(12)
        self.setFont(font)
        self.setFixedHeight(max(20, self.fontMetrics().height()+2))
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)

    def set_items(self, *items):
        if items == self.items:
            return
        self.items = items
        self.setAccessibleName("，".join(text for _, _, text in items))
        self.update()

    def paintEvent(self, event):
        widths = [self.fontMetrics().horizontalAdvance(text)+21 for _, _, text in self.items]
        gap = min(18, max(5, (self.width()-sum(widths))//max(1, len(widths)-1)))
        x = max(0, self.width()-sum(widths)-gap*(len(widths)-1)) if self.right else 0
        y = self.height()//2
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            for (symbol, color, text), width in zip(self.items, widths):
                if x + width > self.width():
                    break
                pen = QtGui.QPen(QtGui.QColor(color), 1.6)
                if symbol == "dash":
                    pen.setStyle(Qt.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                if symbol == "box":
                    p.drawRect(x+2, y-4, 11, 8)
                elif symbol in ("point", "ring"):
                    if symbol == "point":
                        p.setBrush(pen.color())
                    p.drawEllipse(QtCore.QPointF(x+7, y), 3.5, 3.5)
                elif symbol == "trace":
                    p.drawLine(x+7, y-6, x+7, y+6)
                else:
                    p.drawLine(x, y, x+15, y)
                p.setPen(QtGui.QColor(style.TEXT_DIM))
                p.drawText(QtCore.QRect(x+20, 0, width-19, self.height()), Qt.AlignVCenter, text)
                x += width+gap


def _axis_ink(axis):
    axis.setTextPen(style.TEXT_DIM)
    axis.setPen(style.LINE_HI)
    if axis.labelText or axis.labelUnits:
        axis.setLabel(axis.labelText, units=axis.labelUnits, color=style.TEXT_DIM)


def restyle_colorbar(bar):
    _axis_ink(bar.axis)
    if bar.axis is not bar.getAxis("left"):
        _axis_ink(bar.getAxis("left"))


def restyle_plots(root):
    """Recolor cached and parked canvases in place, preserving linked ranges."""
    for widget in root.findChildren(pg.PlotWidget):
        widget.setBackground(style.GL_BG)
        for side in ("left", "bottom"):
            _axis_ink(widget.getAxis(side))
        title = widget.getPlotItem().titleLabel
        if title.text:
            title.setText(title.text, color=style.TEXT)
        if isinstance(widget, Plot):
            widget.fit_button.restyle()
        if isinstance(widget, Section) and widget.wave_line is not None:
            widget.wave_line.setPen(style.ACCENT)


class Plot(pg.PlotWidget):
    def __init__(self):
        super().__init__(background=style.GL_BG, enableMenu=False)
        self.hideButtons()
        self.fit_button = view2d.FitButton(self, self.reset)
        self.getPlotItem().layout.setContentsMargins(4, 11, 9, 5)
        self.vb = self.getViewBox()
        self.vb.setMouseMode(pg.ViewBox.PanMode)
        self.vb.disableAutoRange()
        self.setMinimumSize(230, 170)
        for side in ("left", "bottom"):
            axis = self.getAxis(side)
            _axis_ink(axis)
            axis.enableAutoSIPrefix(False)

    def axes(self, x, y):
        self.setLabel("bottom", x, color=style.TEXT_DIM)
        self.setLabel("left", y, color=style.TEXT_DIM)

    def fit(self, x0, x1, y0, y1):
        self.full = ((x0, x1), (y0, y1))
        self.reset()
        self.fit_button.set_home(self.full)

    def fit_image(self, x0, x1, y0, y1, dx, dy):
        """Limit panning to the cell edges and zooming to a single cell."""
        self.vb.setLimits(xMin=x0, xMax=x1, yMin=y0, yMax=y1,
                          minXRange=min(dx, x1-x0), minYRange=min(dy, y1-y0))
        self.fit(x0, x1, y0, y1)

    def reset(self):
        if hasattr(self, "full"):
            x, y = self.full
            self.setRange(xRange=x, yRange=y, padding=0)

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.reset()
            ev.accept()
        else:
            super().mouseDoubleClickEvent(ev)


class HeatmapPlot(Plot):
    """Keep the view across frames on the same physical axes."""
    hovered = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self._grid = None
        self.cursors = []
        for angle in (90, 0):
            line = pg.InfiniteLine(angle=angle, pen=pg.mkPen((255, 255, 255, 210), width=1))
            line.setAcceptedMouseButtons(Qt.NoButton)
            line.setZValue(10)
            line.hide()
            self.cursors.append(line)
            self.addItem(line, ignoreBounds=True)

    def bind_grid(self, key, x, y, dx, dy):
        # Preview columns may be coarser than the final image. The navigation
        # bounds always use the full-resolution bin edges.
        bounds = x[0]-dx/2, x[-1]+dx/2, y[0]-dy/2, y[-1]+dy/2
        grid = key, bounds, dx, dy
        if grid != self._grid:
            self.fit_image(*bounds, dx, dy)
            self._grid = grid

    def point(self, x, y):
        for line, value in zip(self.cursors, (x, y)):
            line.setValue(value)
            line.show()

    def clear_cursor(self):
        for line in self.cursors:
            line.hide()
        self.hovered.emit(None)

    def leaveEvent(self, ev):
        self.clear_cursor()
        super().leaveEvent(ev)

    def mouseMoveEvent(self, ev):
        super().mouseMoveEvent(ev)
        pos = self.mapToScene(ev.position().toPoint())
        if ev.buttons() or not self.vb.sceneBoundingRect().contains(pos):
            self.clear_cursor()
        else:
            self.hovered.emit(self.vb.mapSceneToView(pos))


class Section(Plot):
    picked = QtCore.Signal(tuple)
    selected = QtCore.Signal(tuple)
    drafting = QtCore.Signal(tuple)
    adjusted = QtCore.Signal(tuple)
    dragFinished = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.wave_line = None
        self.drag = None
        self._last_drag = None
        self.selecting = False
        self.region = False
        self.trace_pick = False
        self.locked = False
        self.default_cursor = Qt.ArrowCursor
        self.bounds = None
        self.scrub = False
        self.trace_cursor = TraceCursor(self, lambda: self._section_grid[1][0])
        self.press = None

    def fit(self, x0, x1, y0, y1):
        self.vb.setLimits(xMin=x0, xMax=x1, yMin=y0, yMax=y1,
                          minXRange=1, minYRange=None if self.wave else 1)
        super().fit(x0, x1, y0, y1)

    def navigation(self, locked, scrub, region, *, trace_pick=False):
        self.region = region
        self.trace_pick = trace_pick
        if self.locked != locked:
            self.reset()
        self.locked, self.scrub = locked, scrub
        self.vb.setMouseEnabled(x=not locked, y=not locked)

    def time_axis(self, labels, seconds, *, in_seconds=False):
        """Scale ticks only. Picks, linked ranges and extraction stay in sample indices."""
        timing = seconds is not None and labels[1] == "采样点"
        factor = seconds * (1 if in_seconds else 1000) if timing else 1.
        unit = "时间 (s)" if in_seconds else "时间 (ms)"
        side = "bottom" if self.wave else "left"
        self.getAxis("bottom").setScale(factor if self.wave else 1.)
        self.getAxis("left").setScale(1. if self.wave else factor)
        self.setLabel(side, unit if timing else labels[1], color=style.TEXT_DIM)

    def load(self, face, labels):
        # Keep zoom, selection handles and image items across matching slices.
        if (face.shape[1] > 1 and getattr(self, "_section_grid", None) == (face.shape, labels)):
            self.face = face
            return
        self._section_grid = (face.shape, labels)
        self.clear()
        self.rows, self.cols = face.shape
        self.wave = self.cols == 1
        self.wave_line = None
        self.vb.invertY(not self.wave)
        if self.wave:
            self.axes(labels[1], "振幅")
            samples = face[:, 0]
            self.wave_line = self.plot(samples, pen=style.ACCENT, autoDownsample=True)
            finite = samples[np.isfinite(samples)]
            limit = float(np.max(np.abs(finite))) if finite.size else 1.
            limit = limit*1.08 or 1.
            self.fit(-.5, self.rows-.5, -limit, limit)
        else:
            self.axes(*labels)
            self.backdrop = pg.ImageItem(axisOrder="row-major")
            self.addItem(self.backdrop)
            self.fit(-.5, self.cols-.5, -.5, self.rows-.5)
        self.box = QtWidgets.QGraphicsRectItem()
        self.box.setPen(pg.mkPen("#FFB34C", width=2))
        self.box.setBrush(pg.mkBrush(255, 175, 65, 37))
        self.box.setAcceptedMouseButtons(Qt.NoButton)
        self.addItem(self.box, ignoreBounds=True)
        self.line = self.trace_cursor.line
        self.addItem(self.line, ignoreBounds=True)
        self.trace_gate = pg.PlotCurveItem(pen=trace_pen())
        self.addItem(self.trace_gate, ignoreBounds=True)
        self.points = self.plot(pen=pg.mkPen("#FFAB38", width=2), symbol="o",
                                symbolBrush="#FFAB38", symbolPen="#352311", symbolSize=10)
        self.grips = self.plot(pen=None, symbol="s", symbolSize=7,
                               symbolBrush="#fff1cc", symbolPen="#87520b")
        self.face = face

    def color_section(self, image, cmap, levels, rgba=None):
        if rgba is None:
            rgba = render.to_rgba(image, cmap, levels)
        self.backdrop.setImage(rgba, autoLevels=False)
        self.backdrop.setRect(QtCore.QRectF(-.5, -.5, self.cols, self.rows))

    def mark(self, bounds, trace, points):
        self.bounds = None
        self.box.hide()
        self.grips.setData([], [])
        self.line.hide()
        self.trace_gate.hide()
        if trace is not None and not self.wave:
            self.line.setPos(trace)
            self.line.show()
        if bounds and bounds != (0, self.cols-1, 0, self.rows-1):
            self.bounds = bounds
            self.highlight(bounds)
        xs, ys = [], []
        for x, y in points:
            xs.append(y if self.wave else x)
            ys.append(self.face[y, x] if self.wave else y)
        self.points.setData(xs, ys)

    def highlight(self, bounds):
        a, b, c, d = bounds
        if self.wave:
            lo, hi = self.full[1]
            self.box.setRect(c-.5, lo, d-c+1, hi-lo)
        else:
            self.box.setRect(a-.5, c-.5, b-a+1, d-c+1)
        r = self.box.rect()
        self.grips.setData([r.left(), r.right()]*2, [r.top()]*2+[r.bottom()]*2)
        self.box.show()

    def cell(self, pos, clamp=False):
        p = self.mapToScene(pos)
        if not clamp and not self.vb.sceneBoundingRect().contains(p):
            return None
        loc = self.vb.mapSceneToView(p)
        x, y = (0, loc.x()) if self.wave else (loc.x(), loc.y())
        if not clamp and not (-.5 <= x < self.cols-.5 and -.5 <= y < self.rows-.5):
            return None
        return max(0, min(self.cols-1, round(x))), max(0, min(self.rows-1, round(y)))

    def handle(self, pos):
        if not self.bounds or self.selecting:
            return None
        r = self.box.rect()
        p, q = [self.vb.mapViewToScene(v) for v in (r.topLeft(), r.bottomRight())]
        rect = QtCore.QRectF(p, q).normalized()
        where = self.mapToScene(pos)
        if not rect.adjusted(-6, -6, 6, 6).contains(where):
            return None

        def edge(x, lo, hi):
            if min(abs(x-lo), abs(x-hi)) > 6:
                return 0
            return -1 if x < (lo+hi)/2 else 1

        ex = edge(where.x(), rect.left(), rect.right())
        ey = 0 if self.wave else edge(where.y(), rect.top(), rect.bottom())
        if self.scrub and not self.wave:
            ex = 0
        return ex, ey

    def pointer_action(self, pos):
        if self.selecting:
            return "new"
        handle = self.handle(pos)
        # A trace clamped to the first/last column can overlap the corner grips.
        if handle and handle[1] and (self.scrub or (self.trace_pick and handle[0])):
            return handle
        if not self.wave and self.trace_cursor.hit(pos):
            return "trace"
        return handle

    def update_drag(self, pos, final=False):
        action, (x, y), original = self.drag
        # Axis tick labels can resize the plot between a preview and release.
        # Commit the previewed cell if the pointer hasn't actually moved.
        if self._last_drag is None or self._last_drag[0] != pos:
            self._last_drag = pos, self.cell(pos, True)
        elif not final:
            return
        u, v = self._last_drag[1]
        if ((action == "new" or self.trace_pick) and action != "trace" and not final
                and (pos-self.press).manhattanLength() < QtWidgets.QApplication.startDragDistance()):
            return
        if action == "new":
            bounds = (min(x, u), max(x, u), min(y, v), max(y, v))
            if final:
                self.selected.emit(bounds)
            else:
                self.highlight(bounds)
                self.drafting.emit(bounds)
        elif action == "trace":
            self.picked.emit((u, v))
            self.trace_cursor.indicate(True)
        else:
            ex, ey = action
            if self.wave:
                ex, ey = 0, ex
            a, b, c, d = original
            if not ex and not ey:
                dx = max(-a, min(u-x, self.cols-1-b))
                dy = max(-c, min(v-y, self.rows-1-d))
                bounds = a+dx, b+dx, c+dy, d+dy
            else:
                if ex:
                    a, b = (min(u, b), b) if ex < 0 else (a, max(u, a))
                if ey:
                    c, d = (min(v, d), d) if ey < 0 else (c, max(v, c))
                bounds = a, b, c, d
            if bounds != self.bounds:
                self.adjusted.emit(bounds)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            pos = ev.position().toPoint()
            self.press = pos
            action = self.pointer_action(pos)
            cell = self.cell(pos, clamp=isinstance(action, tuple))
            if cell is not None:
                if action is None and self.locked:
                    action = "trace"
                if action is not None:
                    self.drag = action, cell, self.bounds
                    self._last_drag = pos, cell
                    if action == "trace":
                        if self.scrub or self.trace_pick:
                            self.viewport().setCursor(Qt.SizeHorCursor)
                        self.picked.emit(cell)
                    ev.accept()
                    return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        pos = ev.position().toPoint()
        if self.drag is not None:
            self.update_drag(pos)
            ev.accept()
            return
        super().mouseMoveEvent(ev)
        if not ev.buttons():
            h = self.pointer_action(pos)
            self.trace_cursor.indicate(h == "trace")
            if h == "trace":
                cursor = Qt.SizeHorCursor
            elif isinstance(h, tuple):
                ex, ey = h
                cursor = (Qt.SizeFDiagCursor if ex == ey else Qt.SizeBDiagCursor) if ex and ey else (
                    Qt.SizeHorCursor if ex else Qt.SizeVerCursor if ey else Qt.SizeAllCursor)
            else:
                cursor = self.default_cursor
            self.viewport().setCursor(cursor)

    def mouseReleaseEvent(self, ev):
        pos = ev.position().toPoint()
        if self.drag is not None and ev.button() == Qt.LeftButton:
            short_click = (pos-self.press).manhattanLength() < QtWidgets.QApplication.startDragDistance()
            action = self.drag[0]
            if short_click and action == "new":
                if self.bounds:
                    self.highlight(self.bounds)
                else:
                    self.box.hide()
                    self.grips.setData([], [])
            elif self.trace_pick and short_click and isinstance(action, tuple):
                cell = self.cell(pos)
                if cell is not None:
                    self.picked.emit(cell)
            else:
                self.update_drag(pos, True)
            self.drag = self.press = self._last_drag = None
            self.dragFinished.emit()
            self.trace_cursor.indicate(self.pointer_action(pos) == "trace")
            ev.accept()
            return
        super().mouseReleaseEvent(ev)
        if self.press is not None and ev.button() == Qt.LeftButton:
            cell = self.cell(pos)
            if cell is not None and (self.press-pos).manhattanLength() < 4:
                self.picked.emit(cell)
            self.press = None


class SpectrumPlot(Plot):
    """One fixed viewport for the active spectrum and same-bin comparisons."""
    reading = QtCore.Signal(str, str, tuple)

    def __init__(self):
        super().__init__()
        for side in ("left", "bottom"):
            self.getAxis(side).setStyle(maxTickLevel=1)
        self.samples = []
        self.comparison = None
        self._bar_style = ("viridis", "dB")
        self.legend = self.addLegend(offset=(-10, 10), labelTextColor=style.TEXT)
        self._compact_key = self._show_key = False
        self.image = pg.ImageItem(axisOrder="row-major")
        self._bar = None
        self.cursors = []
        for angle in (90, 0):
            line = pg.InfiniteLine(angle=angle, pen=pg.mkPen((255, 255, 255, 190), width=1))
            line.setAcceptedMouseButtons(Qt.NoButton)
            line.hide()
            self.cursors.append(line)
        self._grid = self._curve_style = None
        self._curves = []
        self._isolated = None

    def restyle(self):
        if self._bar is not None:
            restyle_colorbar(self._bar)
        self.legend.setLabelTextColor(style.TEXT)
        for _, label in self.legend.items:
            label.setText(label.text, color=style.TEXT)
        if self._curve_style:
            for curve, (index, _, _) in zip(self._curves, self._curve_style[-1]):
                pen = QtGui.QPen(curve.opts["pen"])
                pen.setColor(QtGui.QColor(style.SCREEN_LINES[index] if index >= 0 else style.ACCENT))
                curve.setPen(pen)
        if self._isolated is not None:
            self._isolated.setBrush(style.ACCENT)

    @property
    def bar(self):
        # An amplitude plot never needs a second PlotItem for a dB scale.
        if self._bar is None:
            self._bar = pg.ColorBarItem(
                values=(-60, 0), width=12, label="dB", interactive=False,
                colorMap=pg.ColorMap(np.linspace(0, 1, 256), render.lut("viridis")))
            self._bar.axis.setTextPen(style.TEXT_DIM)
            self._bar.axis.setPen(style.LINE_HI)
            self._bar.setImageItem(self.image, insert_in=self.getPlotItem())
            self._bar.hide()
        return self._bar

    def compact_legend(self, compact):
        """The compact strip already labels each curve in its own source colour."""
        self._compact_key = compact
        self.legend.setVisible(self._show_key and not compact)

    def curves(self, lines, unit, names, active, *, ylabel="振幅", limits=None, points=None,
               quantity="magnitude"):
        self._hide_cursor()
        self.comparison = None
        self.sample_data = (lines, unit)
        pens = view2d.screen_line_styles(len(names))
        if limits is not None:
            pens = [(color, "solid") for color, _ in pens]
            pens[-1] = (style.ACCENT, "solid")
        style_key = unit, ylabel, active, limits is None, tuple((i, names[i], pens[i]) for i, _, _ in lines)
        if self._curve_style == style_key:
            # Scrubbing changes the samples, not the axes, pens or legend.
            for curve, (_, freq, amp) in zip(self._curves, lines):
                curve.setData(freq, amp)
        else:
            self.clear()
            self.samples = []
            self.image.clear()
            self.vb.setBackgroundColor(None)
            if self._bar is not None:
                self._bar.hide()
            self._show_key = limits is None
            self.legend.setVisible(self._show_key and not self._compact_key)
            self.setTitle(None)
            self.showGrid(x=True, y=True, alpha=.16)
            self.axes(f"频率 ({unit})", ylabel)
            self.addItem(self.cursors[0], ignoreBounds=True)
            self._curves = []
            self._isolated = None
            for i, freq, amp in lines:
                width = (2.5 if i == active else 1.4) if len(lines) > 1 else 1.8
                curve = self.plot(freq, amp, pen=view2d.line_pen(pens[i], width),
                                  name=escape(names[i]), autoDownsample=True)
                curve.setZValue(int(i == active))
                self._curves.append(curve)
            self._curve_style = style_key
        if points is not None and len(points):
            if self._isolated is None:
                self._isolated = pg.ScatterPlotItem(size=5, pen=None, brush=style.ACCENT)
                self.addItem(self._isolated, ignoreBounds=True)
            _, x, y = lines[0]
            visible = points[::max(1, (len(points)+4095)//4096)]
            self._isolated.setData(x[visible], y[visible])
        elif self._isolated is not None:
            self._isolated.clear()
        low, high = limits if limits is not None else (0., max(float(amp.max()) for _, _, amp in lines))
        grid = (0., float(lines[0][1][-1]), low*1.1, high*1.1 or 1., unit, ylabel, quantity)
        if grid != self._grid:
            # Hold the selected frequency interval, including when switching
            # between magnitude and gain. Their vertical ranges are unrelated.
            same_band = (self._grid and self._grid[:2] == grid[:2] and self._grid[4] == unit
                         and not self.fit_button.isHidden())
            same_units = self._grid and self._grid[5:] == grid[5:]
            self._grid = grid
            if same_band:
                self.full = grid[:2], grid[2:4]
                self.fit_button.set_home(self.full)
                if not same_units:
                    self.setYRange(*grid[2:4], padding=0)
            else:
                self.vb.setLimits(xMin=grid[0], xMax=grid[1], yMin=None, yMax=None,
                                  minXRange=None, minYRange=None)
                self.fit(*grid[:4])

    def heat(self, samples, names, current, axis, unit, depth):
        self.comparison = None
        spec = samples[current]
        title = escape(names[current])
        if len(samples) > 1:
            value = f"峰值 {spec.db.max():.2f} dB" if spec.peak else "去均值后无能量"
            title += f"　 ·　{value}"
        self._show_heat(samples, spec, axis, unit, spec.db, (-depth, 0), "viridis", "dB", title)

    def pair_heat(self, pair, values, axis, unit, levels, palette, ylabel):
        self.comparison = pair
        self._show_heat((pair.a, pair.b), pair.a, axis, unit, values, levels, palette, ylabel, None)

    def _show_heat(self, samples, spec, axis, unit, values, levels, palette, ylabel, title):
        self._hide_cursor()
        gap = render.GAIN_GAP if palette == "balance" and ylabel == "dB" else None
        if self.vb.state["background"] != gap:
            self.vb.setBackgroundColor(gap)
        if not self.samples:
            self._curve_style = None
            self._curves.clear()
            self._isolated = None
            self.clear()
            self._show_key = False
            self.legend.hide()
            self.showGrid(x=False, y=False)
            self.addItem(self.image)
            for line in self.cursors:
                self.addItem(line, ignoreBounds=True)
            self.bar.show()
        self.samples = samples
        self.sample_data = (spec, unit, axis)
        xname = f"{axis[0]} ({axis[1]})" if axis[1] else axis[0]
        self.axes(xname, f"频率 ({unit})")
        self.setTitle(title, color=style.TEXT, size="12px")
        if self._bar_style != (palette, ylabel):
            self._bar_style = palette, ylabel
            self.bar.setColorMap(pg.ColorMap(np.linspace(0, 1, 256), render.lut(palette)))
            self.bar.getAxis("left").setLabel(ylabel)
            self.bar.axis.setWidth(60 if ylabel != "dB" else 45)
            for line in self.cursors:
                line.setPen(pg.mkPen((32, 77, 92, 220) if palette == "balance" else (255, 255, 255, 190)))
        self.image.setImage(values, levels=levels, autoLevels=False)
        self.bar.setLevels(levels)
        x, y = spec.x, spec.freq
        dx, dy = (x[1]-x[0])/2, (y[1]-y[0])/2
        x0, x1, y0, y1 = x[0]-dx, x[-1]+dx, y[0]-dy, y[-1]+dy
        grid = (x0, x1, y0, y1, xname, unit, values.shape)
        if self._grid != grid:
            keep = (self._grid and self._grid[4:6] == grid[4:6] and not self.fit_button.isHidden())
            previous = self.vb.viewRange() if keep else None
            self._grid = grid
            self.image.setRect(QtCore.QRectF(x0, y0, x1-x0, y1-y0))
            self.fit_image(x0, x1, y0, y1, 2*dx, 2*dy)
            if previous is not None:
                span = [(max(lo, a), min(hi, b)) for (lo, hi), (a, b) in zip(previous, self.full)]
                if all(b-a >= cell for (a, b), cell in zip(span, (2*dx, 2*dy))):
                    self.setRange(xRange=span[0], yRange=span[1], padding=0)

    def _pair_reading(self, key):
        pair = self.comparison
        value = pair.values[key]
        display = ("—" if not np.isfinite(value) else
                   f"{value:+.2f} dB" if pair.operation == "gain" else f"{value:.5g}")
        return f"{pair.a.values[key]:.5g}", f"{pair.b.values[key]:.5g}", display

    def _hide_cursor(self):
        for line in self.cursors:
            line.hide()

    def leaveEvent(self, ev):
        self._hide_cursor()
        super().leaveEvent(ev)

    def mouseMoveEvent(self, ev):
        super().mouseMoveEvent(ev)
        pos = self.mapToScene(ev.position().toPoint())
        if ev.buttons() or not self.vb.sceneBoundingRect().contains(pos) or not hasattr(self, "sample_data"):
            self._hide_cursor()
            return
        p = self.vb.mapSceneToView(pos)
        data, unit, *label = self.sample_data
        if label:
            ix = round((p.x()-data.x[0])/(data.x[1]-data.x[0]))
            iy = round((p.y()-data.freq[0])/(data.freq[1]-data.freq[0]))
            if not (0 <= ix < len(data.x) and 0 <= iy < len(data.freq)):
                self._hide_cursor()
                return
            for line, value in zip(self.cursors, (data.x[ix], data.freq[iy])):
                line.setValue(value)
                line.show()
            name, suffix = label[0]
            x = f"{name}  {data.x[ix]:.5g} {suffix}".rstrip()
            if data.edge is not None and min(data.x[ix]-data.x[0], data.x[-1]-data.x[ix]) < data.edge[iy]:
                x += " · 边缘"
            if self.comparison is not None:
                values = self._pair_reading((iy, ix))
            else:
                levels = (spec.db[iy, ix] for spec in self.samples)
                values = tuple(f"{db:.2f} dB" if db > -120 else "≤ −120 dB" for db in levels)
            self.reading.emit(f"频率  {data.freq[iy]:.5g} {unit}", x, values)
        else:
            freq = data[0][1]
            i = round(p.x()/freq[1])
            if not 0 <= i < len(freq):
                self._hide_cursor()
                return
            self.cursors[0].setValue(freq[i])
            self.cursors[0].show()
            values = (self._pair_reading(i) if self.comparison is not None else
                      tuple(f"{a[i]:.5g}" for _, _, a in data))
            self.reading.emit(f"频率  {freq[i]:.5g} {unit}", "振幅", values)

    def save_png(self, path, caption):
        self._hide_cursor()
        from .analysis_export import plot_file
        plot_file(path, [self], [caption])
