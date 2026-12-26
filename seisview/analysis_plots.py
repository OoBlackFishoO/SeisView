"""Index-accurate picking and plots shared by the inspection tools."""
from html import escape

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import render, style, view2d

Qt = QtCore.Qt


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
            axis.setTextPen(style.TEXT_DIM)
            axis.setPen(style.LINE_HI)
            axis.enableAutoSIPrefix(False)

    def axes(self, x, y):
        self.setLabel("bottom", x, color=style.TEXT_DIM)
        self.setLabel("left", y, color=style.TEXT_DIM)

    def fit(self, x0, x1, y0, y1):
        self.full = ((x0, x1), (y0, y1))
        self.reset()
        self.fit_button.set_home(self.full)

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


class Section(Plot):
    picked = QtCore.Signal(tuple)
    selected = QtCore.Signal(tuple)
    adjusted = QtCore.Signal(tuple)
    dragFinished = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.drag = None
        self.selecting = False
        self.region = False
        self.locked = False
        self.default_cursor = Qt.ArrowCursor
        self.bounds = None
        self.scrub = False
        self.press = None

    def fit(self, x0, x1, y0, y1):
        self.vb.setLimits(xMin=x0, xMax=x1, yMin=y0, yMax=y1,
                          minXRange=1, minYRange=None if self.wave else 1)
        super().fit(x0, x1, y0, y1)

    def navigation(self, locked, scrub, region):
        self.region = region
        if self.locked != locked:
            self.reset()
        self.locked, self.scrub = locked, scrub
        self.vb.setMouseEnabled(x=not locked, y=not locked)

    def load(self, face, labels):
        # Keep zoom, selection handles and image items across matching slices.
        if (face.shape[1] > 1 and getattr(self, "_section_grid", None) == (face.shape, labels)):
            self.face = face
            return
        self._section_grid = (face.shape, labels)
        self.clear()
        self.rows, self.cols = face.shape
        self.wave = self.cols == 1
        self.vb.invertY(not self.wave)
        if self.wave:
            self.axes(labels[1], "振幅")
            samples = face[:, 0]
            self.plot(samples, pen=style.ACCENT, autoDownsample=True)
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
        self.line = pg.InfiniteLine(pen=pg.mkPen("#04A485", width=2))
        self.addItem(self.line, ignoreBounds=True)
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

    def update_drag(self, pos, final=False):
        action, (x, y), original = self.drag
        u, v = self.cell(pos, True)
        if action == "new":
            bounds = (min(x, u), max(x, u), min(y, v), max(y, v))
            if final:
                self.selected.emit(bounds)
            else:
                self.highlight(bounds)
        elif action == "trace":
            self.picked.emit((u, v))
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
            action = "new" if self.selecting else self.handle(pos)
            cell = self.cell(pos, clamp=isinstance(action, tuple))
            if cell is not None:
                if action is None and self.region:
                    action = "new"
                if action is None and self.locked:
                    action = "trace"
                if action is not None:
                    self.drag = action, cell, self.bounds
                    if action == "trace":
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
        if not ev.buttons():
            h = self.handle(pos)
            if h is not None:
                ex, ey = h
                cursor = (Qt.SizeFDiagCursor if ex == ey else Qt.SizeBDiagCursor) if ex and ey else (
                    Qt.SizeHorCursor if ex else Qt.SizeVerCursor if ey else Qt.SizeAllCursor)
            else:
                cursor = self.default_cursor
            self.viewport().setCursor(cursor)
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        pos = ev.position().toPoint()
        if self.drag is not None and ev.button() == Qt.LeftButton:
            if (self.region and self.drag[0] == "new"
                    and (pos-self.press).manhattanLength() < QtWidgets.QApplication.startDragDistance()):
                if self.bounds:
                    self.highlight(self.bounds)
                else:
                    self.box.hide()
                    self.grips.setData([], [])
            else:
                self.update_drag(pos, True)
            self.drag = self.press = None
            self.dragFinished.emit()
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
        self.samples = []
        self.legend = self.addLegend(offset=(-10, 10), labelTextColor=style.TEXT)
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

    def curves(self, lines, unit, names, active):
        self._hide_cursor()
        self.sample_data = (lines, unit)
        pens = view2d.screen_line_styles(len(names))
        style_key = unit, active, tuple((i, names[i], pens[i]) for i, _, _ in lines)
        if self._curve_style == style_key:
            # Scrubbing changes the samples, not the axes, pens or legend.
            for curve, (_, freq, amp) in zip(self._curves, lines):
                curve.setData(freq, amp)
        else:
            self.clear()
            self.samples = []
            self.image.clear()
            if self._bar is not None:
                self._bar.hide()
            self.legend.show()
            self.setTitle(None)
            self.showGrid(x=True, y=True, alpha=.16)
            self.axes(f"频率 ({unit})", "振幅")
            self.addItem(self.cursors[0], ignoreBounds=True)
            self._curves = []
            for i, freq, amp in lines:
                width = (2.5 if i == active else 1.4) if len(lines) > 1 else 1.8
                curve = self.plot(freq, amp, pen=view2d.line_pen(pens[i], width),
                                  name=escape(names[i]), autoDownsample=True)
                curve.setZValue(int(i == active))
                self._curves.append(curve)
            self._curve_style = style_key
        high = max(float(amp.max()) for _, _, amp in lines)
        grid = (0., float(lines[0][1][-1]), 0., high*1.1 or 1., unit)
        if grid != self._grid:
            # A new peak changes the fit target, not an explicitly zoomed band.
            same_band = self._grid and self._grid[:2] == grid[:2] and self._grid[-1] == unit
            self._grid = grid
            if same_band and not self.fit_button.isHidden():
                self.full = grid[:2], grid[2:4]
                self.fit_button.set_home(self.full)
            else:
                self.vb.setLimits(xMin=None, xMax=None, yMin=None, yMax=None,
                                  minXRange=None, minYRange=None)
                self.fit(*grid[:4])

    def heat(self, samples, names, current, axis, unit, depth):
        self._hide_cursor()
        if not self.samples:
            self._curve_style = None
            self._curves.clear()
            self.clear()
            self.legend.hide()
            self.showGrid(x=False, y=False)
            self.addItem(self.image)
            for line in self.cursors:
                self.addItem(line, ignoreBounds=True)
            self.bar.show()
        self.samples = samples
        spec = samples[current]
        self.sample_data = (spec, unit, axis)
        xname = f"{axis[0]} ({axis[1]})" if axis[1] else axis[0]
        self.axes(xname, f"频率 ({unit})")
        title = escape(names[current])
        if len(samples) > 1:
            value = f"峰值 {spec.db.max():.2f} dB" if spec.peak else "去均值后无能量"
            title += f"　 ·　{value}"
        self.setTitle(title, color=style.TEXT, size="12px")
        self.image.setImage(spec.db, levels=(-depth, 0), autoLevels=False)
        self.bar.setLevels((-depth, 0))
        x, y = spec.x, spec.freq
        dx, dy = (x[1]-x[0])/2, (y[1]-y[0])/2
        x0, x1, y0, y1 = x[0]-dx, x[-1]+dx, -dy, y[-1]+dy
        grid = (x0, x1, y0, y1, xname, unit, spec.db.shape)
        if self._grid != grid:
            self._grid = grid
            self.image.setRect(QtCore.QRectF(x0, y0, x1-x0, y1-y0))
            self.vb.setLimits(xMin=x0, xMax=x1, yMin=y0, yMax=y1, minXRange=2*dx, minYRange=2*dy)
            self.fit(x0, x1, y0, y1)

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
            iy = round(p.y()/data.freq[1])
            if not (0 <= ix < len(data.x) and 0 <= iy < len(data.freq)):
                self._hide_cursor()
                return
            for line, value in zip(self.cursors, (data.x[ix], data.freq[iy])):
                line.setValue(value)
                line.show()
            name, suffix = label[0]
            x = f"{name}  {data.x[ix]:.5g} {suffix}".rstrip()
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
            self.reading.emit(f"频率  {freq[i]:.5g} {unit}", "振幅",
                              tuple(f"{a[i]:.5g}" for _, _, a in data))

    def save_png(self, path, caption):
        self._hide_cursor()
        from .analysis_export import plot_file
        plot_file(path, [self], [caption])
