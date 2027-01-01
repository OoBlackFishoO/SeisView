"""Single-trace inspection on the current time gate."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from . import style
from .analysis_plots import Plot, PlotKey
from .widgets import MarkedCheckBox


class AutoCorrelationPanel(QtWidgets.QWidget):
    def __init__(self, dialog):
        from .analysis_dialog import spin
        super().__init__(dialog.output)
        self.requested_limit = 100
        self.data = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        row = QtWidgets.QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(QtWidgets.QLabel("最大延迟"))
        self.limit = spin("自相关最大延迟（采样点）")
        self.limit.setRange(1, 1_999_999)
        self.limit.setValue(self.requested_limit)
        row.addWidget(self.limit)
        row.addWidget(QtWidgets.QLabel("点"))
        self.key = PlotKey(right=True)
        self.key.set_items(("point", "#ffb34c", "最强非零正峰"), ("ring", style.TEXT, "拾取"))
        row.addWidget(self.key, 1)
        row.addSpacing(8)
        self.positive = MarkedCheckBox("仅正延迟")
        row.addWidget(self.positive)
        self.raw, self.plot = Plot(), Plot()
        for view in (self.raw, self.plot):
            view.setMinimumSize(175, 95)
            layout.addWidget(view, 1)
        self.raw_line = self.raw.plot(pen=pg.mkPen(style.ACCENT, width=1.5), autoDownsample=True)
        self.curve = self.plot.plot(pen=pg.mkPen(style.ACCENT, width=1.7), autoDownsample=True)
        self.zero = pg.InfiniteLine(angle=0, pen=pg.mkPen(style.LINE_HI))
        self.origin = pg.InfiniteLine(angle=90, pen=pg.mkPen(style.TEXT_DIM, style=QtCore.Qt.DashLine))
        self.plot.addItem(self.zero, ignoreBounds=True)
        self.plot.addItem(self.origin, ignoreBounds=True)
        self.mirror = self.plot.plot(pen=None, symbol="o", symbolSize=6,
                                     symbolBrush="#ffb34c80", symbolPen=None)
        self.peaks = self.plot.plot(pen=None, symbol="o", symbolSize=8,
                                    symbolBrush="#ffb34c", symbolPen=style.GL_BG)
        self.peak_label = pg.TextItem(color="#ffb34c", anchor=(.5, 1.15),
                                      fill=pg.mkBrush(style.PANEL))
        self.plot.addItem(self.peak_label, ignoreBounds=True)
        self.marker = self.plot.plot(pen=None, symbol="o", symbolSize=13,
                                     symbolPen=pg.mkPen(style.TEXT, width=2), symbolBrush=None)
        self.reading = QtWidgets.QLabel()
        self.reading.setObjectName("TraceReading")
        self.reading.setWordWrap(True)
        self.reading.setFixedHeight(32)
        self.reading.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.reading.setToolTip("灰虚线为零延迟，黄点为最强非零正峰，淡点为负延迟镜像。点击曲线用空心圈拾取。")
        self.key.setToolTip(self.reading.toolTip())
        dialog.bottom.insertWidget(1, self.reading, 1)
        self.reading.hide()
        self.plot.scene().sigMouseClicked.connect(self._pick)
        self.limit.valueChanged.connect(self._limit)
        self.positive.toggled.connect(self.redraw)

    def restyle(self):
        self.key.set_items(("point", "#ffb34c", "最强非零正峰"), ("ring", style.TEXT, "拾取"))
        self.raw_line.setPen(pg.mkPen(style.ACCENT, width=1.5))
        self.curve.setPen(pg.mkPen(style.ACCENT, width=1.7))
        self.zero.setPen(pg.mkPen(style.LINE_HI))
        self.origin.setPen(pg.mkPen(style.TEXT_DIM, style=QtCore.Qt.DashLine))
        self.peaks.setSymbolPen(style.GL_BG)
        self.peak_label.fill = pg.mkBrush(style.PANEL)
        self.peak_label.update()
        self.marker.setSymbolPen(pg.mkPen(style.TEXT, width=2))

    def _limit(self, value):
        self.requested_limit = value
        self.redraw()

    def display(self, data, samples, start, dt_ms, *, moving=False):
        self.data = data
        self.step = dt_ms or 1.
        self.unit = "ms" if dt_ms else "点"
        if getattr(self, "_unit", None) != self.unit:
            self._unit = self.unit
            self.raw.axes("时间 (ms)" if dt_ms else "采样点", "原始振幅")
            self.plot.axes(f"延迟 ({self.unit})", "自相关")
        with QtCore.QSignalBlocker(self.limit):
            self.limit.setMaximum(len(data)-1)
            self.limit.setValue(self.requested_limit)
        t = (np.arange(len(samples))+start)*self.step
        self.raw_line.setData(t, samples)
        low, high = float(np.min(samples)), float(np.max(samples))
        margin = (high-low)*.08
        grid = t[0], t[-1], self.step
        same_grid = grid == getattr(self, "_raw_grid", None)
        if not (moving and same_grid and self.raw.full[1][0] <= low and high <= self.raw.full[1][1]):
            zoom = self.raw.viewRange()[0] if same_grid else None
            lo, hi = low-margin, high+margin
            if moving and same_grid:
                lo, hi = min(lo, self.raw.full[1][0]), max(hi, self.raw.full[1][1])
            self.raw.fit_image(t[0], t[-1], lo, hi, self.step, margin*.1)
            if zoom is not None:
                self.raw.setRange(xRange=zoom, padding=0)
            self._raw_grid = grid
        self.redraw()

    def redraw(self):
        if self.data is None:
            return
        limit = self.limit.value()
        positive = self.positive.isChecked()
        self.lags = np.arange(0 if positive else -limit, limit+1)
        x = self.lags*self.step
        self.curve.setData(x, self.data[np.abs(self.lags)])
        grid = (x[0], x[-1], self.step)
        if grid != getattr(self, "_grid", None):
            self._grid = grid
            self.plot.fit_image(x[0], x[-1], -1.09, 1.09, self.step, .02)
        z = self.data[:limit+1]
        candidates = np.flatnonzero((z[1:-1] > 0) & (z[1:-1] > z[:-2]) &
                                    (z[1:-1] >= z[2:])) + 1
        lag = 0
        self.peak_label.setVisible(bool(len(candidates)))
        if len(candidates):
            lag = int(candidates[np.argmax(z[candidates])])
            self.peak_label.setText(f"+{lag*self.step:g} {self.unit}")
            self.peak_label.setAnchor((1 if lag > limit*.75 else .5, -.15 if z[lag] > .7 else 1.15))
            self.peak_label.setPos(lag*self.step, z[lag])
        self.peaks.setData([lag*self.step] if lag else [], [z[lag]] if lag else [])
        mirror = lag and not positive
        self.mirror.setData([-lag*self.step] if mirror else [], [z[lag]] if mirror else [])
        self.select(lag, automatic=True)

    def _pick(self, event):
        if event.button() == QtCore.Qt.LeftButton and self.plot.vb.sceneBoundingRect().contains(event.scenePos()):
            x = self.plot.vb.mapSceneToView(event.scenePos()).x()
            self.select(int(np.clip(round(x/self.step), self.lags[0], self.lags[-1])))

    def select(self, lag, automatic=False):
        value = self.data[abs(lag)]
        self.marker.setData([] if automatic else [lag*self.step], [] if automatic else [value])
        label = "黄点 · 最强非零正峰" if automatic and lag else ("延迟" if automatic else "拾取 · 延迟")
        text = f"{label} {lag*self.step:+g} {self.unit}    ·    自相关 {value:+.4f}"
        if automatic and not lag:
            text += "    ·    范围内无非零正峰"
        self.reading.setText(text)
