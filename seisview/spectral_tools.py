"""Linked spectrum cursors and reversible component previews."""
from __future__ import annotations

import math
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, frequency, render, style, tasks
from .widgets import AnalysisComboBox
from .trace_cursor import TraceCursor

Qt = QtCore.Qt


def _btn(label):
    b = QtWidgets.QPushButton(label)
    b.setObjectName("Ghost")
    b.setAutoDefault(False)
    return b


class SpectralTools(QtCore.QObject):
    """Masks never replace the raw section, its display cache or its spectrum."""
    def __init__(self, dialog, layout):
        super().__init__(dialog)
        self.d = d = dialog
        self.worker = tasks.LatestTask(self)
        self.cache = self.cache_key = self.component = self.request = None
        self.start = self.pinned = self.fan = None
        self.limits = None
        self.kind = None
        self._busy = self.holding = False
        self.row = QtWidgets.QWidget()
        bar = QtWidgets.QHBoxLayout(self.row)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(5)
        self.row.hide()
        layout.insertWidget(1, self.row)
        self.band = _btn("频带预览")
        self.band.setCheckable(True)
        self.band.setToolTip("在振幅谱内拖出频率范围，或移动、缩放高亮带。左侧预览整个剖面。")
        self.band.toggled.connect(self._toggle_band)
        self.direction = AnalysisComboBox()
        self.direction.setAccessibleName("f-k 反查与筛选")
        self.direction.addItems(["方向反查", "正向分量", "反向分量", "扇形选区"])
        self.direction.setToolTip("正 k 表示沿横轴正向传播。选择扇形后，在谱内拖出两条过原点的边界。")
        self.direction.currentIndexChanged.connect(self._mode)
        self.operation = AnalysisComboBox()
        self.operation.setAccessibleName("分量操作")
        self.operation.addItems(["保留", "排除"])
        d.memory.watch("signal/filter_operation", self.operation)
        self.operation.currentIndexChanged.connect(self.update)
        self.original = _btn("按住原图")
        self.original.pressed.connect(lambda: self._hold(True))
        self.original.released.connect(lambda: self._hold(False))
        self.clear = _btn("清除")
        self.clear.clicked.connect(self.reset)
        self.label = QtWidgets.QLabel()
        self.label.setObjectName("Hint")
        self.label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        for widget in (self.band, self.direction, self.operation, self.label, self.original, self.clear):
            bar.addWidget(widget, int(widget is self.label))
        self.region = pg.LinearRegionItem(values=(0., .1), brush=pg.mkBrush(61, 194, 214, 54),
                                           pen=pg.mkPen(style.ACCENT, width=1.6))
        self.region.setZValue(10)
        self.region.sigRegionChanged.connect(self._region_changed)
        self.region.sigRegionChangeFinished.connect(self._region_changed)
        self.fan_shape = QtWidgets.QGraphicsPathItem()
        self.fan_shape.setPen(pg.mkPen("#ffb446", width=1.6))
        self.fan_shape.setBrush(pg.mkBrush(255, 180, 70, 45))
        self.fan_shape.setAcceptedMouseButtons(Qt.NoButton)
        self.fan_shape.setZValue(4)
        self.guide = pg.PlotCurveItem(pen=pg.mkPen("#db8524", width=1.7), connect="finite")
        self.marker = pg.ScatterPlotItem(size=11, pen=pg.mkPen("#ffb446", width=2), brush=None)
        self.trace_cursor = TraceCursor(d.spectrum, lambda: d.labels[0], self.select_trace)
        self.link = self.trace_cursor.line
        self.preview = pg.ImageItem(axisOrder="row-major")
        self.preview.setZValue(-.5)
        self.guides = (self.region, self.fan_shape, self.guide, self.marker, self.link, self.preview)
        for item in self.guides:
            item.hide()
        d.spectrum.viewport().installEventFilter(self)
        d.spectrum.scene().sigMouseMoved.connect(self.hover)
        d.spectrum.scene().sigMouseClicked.connect(self.click)

    @staticmethod
    def _attach(plot, item):
        if item not in plot.getPlotItem().items:
            plot.addItem(item, ignoreBounds=True)
        item.show()

    def _note(self, text):
        self.label.setText(text)
        self.label.setToolTip(text)

    def bind(self, kind):
        from .analysis_dialog import AMPLITUDE, FK, FX
        if kind != self.kind:
            self.reset()
        self.kind = kind
        self.row.setVisible(kind in (AMPLITUDE, FK))
        self.band.setVisible(kind == AMPLITUDE)
        self.direction.setVisible(kind == FK)
        self._controls()
        if kind != FX:
            self.link.hide()
            self.d.spectrum.viewport().unsetCursor()

    def reset(self):
        if self.pinned is not None and hasattr(self, "base_summary"):
            self.d.summary.setText(self.base_summary)
        self.worker.cancel()
        self._busy = True
        self.direction.setCurrentIndex(0)
        self.band.setChecked(False)
        self._busy = False
        for item in self.guides:
            item.hide()
        self.preview.clear()
        self.start = self.fan = self.pinned = self.component = None
        self.cache_key = self.cache = self.request = None
        self.holding = False
        self._controls()

    def _controls(self):
        from .analysis_dialog import FK
        active = self.band.isChecked() or self.direction.currentIndex() != 0
        self.operation.setVisible(active)
        self.original.setVisible(active)
        self.original.setEnabled(self.component is not None)
        self.clear.setVisible(active or self.pinned is not None)
        if not active:
            self._note("点击谱点反查方向" if self.kind == FK else "拖选频率，预览分量")

    def _hold(self, value):
        self.holding = value
        self.preview.setVisible(not value and self.component is not None)

    def _toggle_band(self, enabled):
        if self._busy:
            return
        if not enabled:
            self.reset()
            return
        self._controls()
        self._set_region()
        self.update()

    def _set_region(self):
        ny = .5 / self.d.dt
        self._busy = True
        self.region.setBounds((0., ny))
        key = "signal/band_hz" if self.d._time_known() else "signal/band_index"
        values = self.d.memory.data.get(key)
        if not (isinstance(values, list) and len(values) == 2 and
                all(type(v) in (float, int) for v in values) and 0 <= values[0] < values[1] <= ny):
            values = (min(10., .08*ny), min(45., .4*ny)) if self.d._time_known() else (.04, .2)
        self.region.setRegion(values)
        self._attach(self.d.spectrum, self.region)
        self._busy = False

    def _region_changed(self):
        if not self._busy and self.band.isChecked():
            self.update()

    def _mode(self, mode):
        if self._busy:
            return
        if self.pinned is not None:
            self.d.summary.setText(self.base_summary)
        self.pinned = self.fan = self.start = None
        self.guide.hide()
        self.marker.hide()
        if not mode:
            self.reset()
            return
        self._controls()
        if mode == 1:
            self.fan = (0., math.inf)
        elif mode == 2:
            self.fan = (-math.inf, 0.)
        self.update()

    def invalidate(self):
        self.worker.cancel()
        self.component = self.request = None
        self.preview.hide()
        self.original.setEnabled(False)

    def rendered(self):
        from .analysis_dialog import FX, FK
        d = self.d
        units = d.mode, d.dt, calibration.axes(d.vol, d.mode)[0], d.unit
        if getattr(self, "units", units) != units:
            self.reset()
        self.units = units
        self.base_summary = d.summary.text()
        if self.kind == FX:
            self.select_trace(d.trace)
        elif self.kind == FK:
            if self.pinned is not None:
                self._pin(*self.pinned)
            self.update()
        elif self.band.isChecked():
            self._set_region()
            self.update()

    def select_trace(self, x):
        d = self.d
        a, b = d.selection[:2]
        d.trace = max(a, min(b, round(x)))
        d.section.mark(d.selection, d.trace, [])
        self._attach(d.spectrum, self.link)
        self.link.setPos(d.trace)

    def _point(self, pos):
        d = self.d
        plot = d.spectrum
        if (not self.row.isVisible() and not self.link.isVisible()) or not plot.isVisible():
            return None
        if not plot.vb.sceneBoundingRect().contains(pos):
            return None
        return plot.vb.mapSceneToView(pos)

    def _slope(self, point):
        d = self.d
        pitch = calibration.axes(d.vol, d.mode)[0]
        return frequency.slopes(point.y(), point.x(), d.dt if d._time_known() else None, pitch)

    def _nearest(self, point):
        spec = self.d.spectrum.sample_data[0]
        return QtCore.QPointF(spec.x[np.abs(spec.x-point.x()).argmin()],
                              spec.freq[np.abs(spec.freq-point.y()).argmin()])

    def hover(self, pos):
        from .analysis_dialog import FK
        if self.kind != FK or self.direction.currentIndex():
            return
        point = self._point(pos)
        if point is None or not self.d.spectrum.samples:
            return
        slope, speed = self._slope(self._nearest(point))
        if slope is None:
            self._note("零频不定义传播方向")
        else:
            where = "正向" if slope > 0 else "反向" if slope < 0 else "零波数"
            self._note(where + (f"  ·  {speed:.5g} m/s" if speed is not None else
                       f"  ·  {slope:.4g} 采样/道"))

    def click(self, ev):
        from .analysis_dialog import FK, FX
        if ev.button() != Qt.LeftButton or ev.double():
            return
        point = self._point(ev.scenePos())
        if point is None:
            return
        if self.kind == FX:
            self.select_trace(point.x())
        elif self.kind == FK and not self.direction.currentIndex() and self.d.spectrum.samples:
            point = self._nearest(point)
            self._pin(point.x(), point.y())

    def _pin(self, k, f):
        d = self.d
        slope, speed = self._slope(QtCore.QPointF(k, f))
        if slope is None:
            return
        self.pinned = (k, f)
        self._attach(d.spectrum, self.marker)
        self.marker.setData([k], [f])
        self._attach(d.section, self.guide)
        a, b, c, e = d.selection
        # The frequency bin determines a family of parallel lines, not an intercept.
        x, y = [], []
        for fraction in (.2, .5, .8):
            cx, cy = (a+b)/2, c + (e-c)*fraction
            left, right = a, b
            if slope:
                starts = [cx+(t-cy)/slope for t in (c, e)]
                left, right = max(a, min(starts)), min(b, max(starts))
            x.extend([left, right, np.nan])
            y.extend([cy+(left-cx)*slope, cy+(right-cx)*slope, np.nan])
        self.guide.setData(x, y, connect="finite")
        self.clear.show()
        self.d.summary.setText(f"f {f:.4g} {d.unit}    k {k:.4g}    " +
                    (f"视速度 {speed:.5g} m/s" if speed is not None else f"斜率 {slope:.5g} 采样/道"))

    def eventFilter(self, obj, ev):
        # Capture left-drag only when a tool explicitly owns it. Preserve plot zoom and pan.
        t = ev.type()
        if t not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease):
            return False
        if not self.row.isVisible():
            return False
        band = self.band.isChecked()
        fan = self.direction.currentIndex() == 3
        if not band and not fan:
            return False
        plot = self.d.spectrum
        pos = plot.mapToScene(ev.position().toPoint())
        point = plot.vb.mapSceneToView(pos)
        if t == QtCore.QEvent.MouseButtonPress:
            if ev.button() != Qt.LeftButton or not plot.vb.sceneBoundingRect().contains(pos):
                return False
            if band:
                low, high = self.region.getRegion()
                tol = abs(plot.vb.viewPixelSize()[0])*6
                if low-tol <= point.x() <= high+tol:
                    return False  # LinearRegionItem owns edge resize and translation.
            self.start = point
            return True
        if self.start is None:
            return False
        if band:
            lo, hi = sorted((self.start.x(), point.x()))
            if hi-lo > 1.e-9:
                self.region.setRegion((max(0., lo), min(.5/self.d.dt, hi)))
        else:
            lo, hi = self._slope(self.start)[0], self._slope(point)[0]
            if lo is not None and hi is not None and abs(lo-hi) > 1e-8:
                self.fan = tuple(sorted((lo, hi)))
                self.update()
        if t == QtCore.QEvent.MouseButtonRelease:
            self.start = None
            if band:
                self.update()
        return True

    def _fan_path(self):
        d = self.d
        spec = d.spectrum.sample_data[0]
        left, right = spec.x[0], spec.x[-1]
        top = spec.freq[-1]
        path = QtGui.QPainterPath()
        path.moveTo(0, 0)
        slopes = np.array(self.fan) * d.dt / (calibration.axes(d.vol, d.mode)[0] or 1.)
        def edge(p):
            if not np.isfinite(p):
                return (left if p < 0 else right), 0.
            if p*top < left:
                return left, left/p
            if p*top > right:
                return right, right/p
            return p*top, top
        path.lineTo(*edge(slopes[0]))
        for k in (left, right):
            if slopes[0]*top < k < slopes[1]*top:
                path.lineTo(k, top)
        path.lineTo(*edge(slopes[1]))
        path.closeSubpath()
        self.fan_shape.setPath(path)
        self._attach(d.spectrum, self.fan_shape)

    def update(self):
        if self._busy:
            return
        d = self.d
        band = self.band.isChecked()
        if not band and not self.direction.currentIndex():
            return
        if not band and self.fan is None:
            self.invalidate()
            self.fan_shape.hide()
            self._note("在谱内拖出扇区")
            return
        if not d.spectrum.isVisible() or not hasattr(d, "face") or d.section.wave:
            return
        data, dt = d.face, d.dt
        cut = self.operation.currentIndex() == 1
        if band:
            limits = tuple(map(float, self.region.getRegion()))
            if limits[0] >= limits[1]:
                self.invalidate()
                return
            label = f"{limits[0]:.4g}–{limits[1]:.4g} {d.unit}"
            key = "signal/band_hz" if d._time_known() else "signal/band_index"
            if self.region.moving or self.start is not None:
                self.d.memory.data[key] = list(limits)
            else:
                self.d.memory.save(key, list(limits))
            bounds = (0, data.shape[1]-1, 0, data.shape[0]-1)
        else:
            if not d.spectrum.samples:
                return
            self._fan_path()
            limits = self.fan
            label = ("正 k" if self.direction.currentIndex() == 1 else
                     "负 k" if self.direction.currentIndex() == 2 else
                     f"{limits[0]:.3g}–{limits[1]:.3g} 采样/道")
            bounds = d.selection
        self._note(label)
        a, b, c, e = bounds
        key = (id(d.vol), d.mode, d._drawn, bounds, band, dt)
        identity = key, limits, cut
        if identity == self.request:
            return
        self.request = identity
        self.component = None
        previous = self.cache if key == self.cache_key else None
        if previous is None:
            self.preview.hide()
        self.original.setEnabled(False)
        region = data[c:e+1, a:b+1]
        def work(check):
            tr = previous or frequency.transform(region, not band, check)
            values = tr.band(*limits, dt, check) if band else tr.fan(*limits, check)
            if cut:
                values = np.subtract(region, values, dtype=np.float32)
            check()
            return tr, values

        def publish(response):
            if identity != self.request:
                return
            if isinstance(response, Exception):
                self._note(str(response))
                self.invalidate()
                return
            self.cache, self.component = response
            self.cache_key, self.limits, self.bounds = key, limits, bounds
            self.description = ("排除 " if cut else "保留 ") + label
            self.original.setEnabled(True)
            self.recolor()
        self.worker.submit(work, publish)

    def recolor(self):
        if self.component is None:
            return
        d = self.d
        self._attach(d.section, self.preview)
        d.section.backdrop.setZValue(-1)
        a, b, c, e = self.bounds
        self.preview.setImage(render.to_rgba(self.component, d.host._display_settings().cmap, d.host._clim),
                              autoLevels=False)
        self.preview.setRect(QtCore.QRectF(a-.5, c-.5, b-a+1, e-c+1))
        self.preview.setVisible(not self.holding)
