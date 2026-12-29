"""Synchronized original, low-, mid- and high-frequency sections."""
from __future__ import annotations

import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from . import render, style
from .analysis_plots import Plot
from .trace_cursor import TraceCursor
from .widgets import MarkedCheckBox, AnalysisComboBox

Qt = QtCore.Qt


class BandGrid(QtWidgets.QFrame):
    def __init__(self, dialog):
        super().__init__()
        self.d = dialog
        self.maps = None
        self._grid = self._units = None
        self._syncing = False
        self.setObjectName("Panel")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 6)
        layout.setSpacing(4)
        bar = QtWidgets.QHBoxLayout()
        layout.addLayout(bar)
        self.sources = AnalysisComboBox()
        self.sources.setAccessibleName("分频数据")
        self.sources.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.sources.setMinimumWidth(105)
        self.sources.currentIndexChanged.connect(self._choose)
        bar.addWidget(self.sources, 1)
        bar.addSpacing(6)
        bar.addWidget(QtWidgets.QLabel("分频点"))
        self.low, self.high = QtWidgets.QDoubleSpinBox(), QtWidgets.QDoubleSpinBox()
        for i, box in enumerate((self.low, self.high)):
            box.setKeyboardTracking(False)
            box.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
            box.setFixedWidth(80)
            box.setAlignment(Qt.AlignCenter)
            box.setAccessibleName(("低频与中频分界", "中频与高频分界")[i])
            box.valueChanged.connect(self._change)
            bar.addWidget(box)
        self.units = QtWidgets.QLabel()
        bar.addWidget(self.units)
        reset = QtWidgets.QPushButton("默认")
        reset.setObjectName("Ghost")
        reset.setToolTip("恢复分频点的建议值")
        reset.clicked.connect(self.defaults)
        bar.addWidget(reset)
        self.common = MarkedCheckBox("统一色标")
        self.common.setChecked(True)
        dialog.memory.watch("bands/common", self.common)
        self.common.toggled.connect(self.recolor)
        bar.addWidget(self.common)
        self.reference = QtWidgets.QLabel()
        self.reference.setMinimumWidth(85)
        bar.addWidget(self.reference)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(4)
        layout.addLayout(grid, 1)
        self.plots, self.images, self.guides = [], [], []
        self.boxes = []
        self._drag = None
        for i in range(4):
            plot = Plot()
            plot.setMinimumSize(180, 112)
            plot.vb.invertY(True)
            image = pg.ImageItem(axisOrder="row-major")
            plot.addItem(image)
            cursor = TraceCursor(plot, lambda: self.d.labels[0], self._set_trace,
                                 lambda: self.maps is not None and not self.d.select.isChecked())
            plot.trace_cursor = cursor
            guide = cursor.line
            guide.show()
            plot.addItem(guide, ignoreBounds=True)
            plot.vb.sigRangeChanged.connect(lambda *_args, view=plot: self._sync(view))
            plot.scene().sigMouseClicked.connect(lambda ev, view=plot: self._pick(view, ev))
            plot.scene().sigMouseMoved.connect(lambda pos, view=plot: self._hover(view, pos))
            box = QtWidgets.QGraphicsRectItem()
            box.setPen(pg.mkPen("#ffb446", width=1.5))
            box.setBrush(pg.mkBrush(255, 180, 70, 36))
            box.hide()
            plot.addItem(box, ignoreBounds=True)
            self.boxes.append(box)
            plot.viewport().installEventFilter(self)
            self.plots.append(plot)
            self.images.append(image)
            self.guides.append(guide)
            grid.addWidget(plot, i//2, i%2)
        self.message = QtWidgets.QLabel(self)
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setStyleSheet(f"background:{style.PANEL}; color:{style.TEXT_DIM};")
        self.message.hide()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.message.setGeometry(6, 45, self.width()-12, max(10, self.height()-52))

    def notice(self, message):
        self.message.setText(message)
        self.message.setVisible(bool(message))
        self.message.raise_()

    def _sync(self, source):
        if self._syncing:
            return
        self._syncing = True
        try:
            x, y = source.viewRange()
            for plot in self.plots:
                if plot is not source:
                    plot.setRange(xRange=x, yRange=y, padding=0)
        finally:
            self._syncing = False

    def selecting(self, active):
        self._drag = None
        for plot, box in zip(self.plots, self.boxes):
            plot.trace_cursor.cancel()
            plot.viewport().setCursor(Qt.CrossCursor if active else Qt.ArrowCursor)
            box.hide()

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonRelease):
            return False
        if self.maps is None or not self.d.select.isChecked():
            return False
        plot = next((p for p in self.plots if p.viewport() is obj), None)
        if plot is None:
            return False
        pos = plot.mapToScene(ev.position().toPoint())
        p = plot.vb.mapSceneToView(pos)
        a, b, c, e = self.bounds
        x, y = max(a, min(b, round(p.x()))), max(c, min(e, round(p.y())))
        if t == QtCore.QEvent.MouseButtonPress:
            if ev.button() != Qt.LeftButton or not plot.vb.sceneBoundingRect().contains(pos):
                return False
            self._drag = x, y
        if self._drag is None:
            return False
        x0, x1 = sorted((self._drag[0], x))
        y0, y1 = sorted((self._drag[1], y))
        for box in self.boxes:
            box.setRect(x0-.5, y0-.5, x1-x0+1, y1-y0+1)
            box.show()
        if t == QtCore.QEvent.MouseButtonRelease:
            self.selecting(True)
            if x0 != x1 and y1-y0 >= 3:
                self.d.select_region((x0, x1, y0, y1))
            else:
                self.d.feedback.setText("至少框选两道、四个采样点")
        return True

    def _pick(self, plot, ev):
        if ev.button() == Qt.LeftButton and plot.vb.sceneBoundingRect().contains(ev.scenePos()):
            x = round(plot.vb.mapSceneToView(ev.scenePos()).x())
            self._set_trace(x)

    def _set_trace(self, x):
        if self.maps is not None:
            self.d.trace = min(max(x, self.bounds[0]), self.bounds[1])
            self.show_trace()

    def _hover(self, plot, pos):
        if self.maps is None or not plot.vb.sceneBoundingRect().contains(pos):
            return
        p = plot.vb.mapSceneToView(pos)
        x, y = round(p.x()), round(p.y())
        a, b, c, e = self.bounds
        if a <= x <= b and c <= y <= e:
            self.d.info.setText(f"{self.d.labels[0]} {x}   采样 {y}     " +
                                "   ".join(f"{k} {v[y-c,x-a]:.4g}" for k, v in zip(("原", "低", "中", "高"), self.maps)))

    def show_trace(self):
        self.reference.setText(f"{self.d.labels[0]} {self.d.trace}")
        for marker in self.guides:
            marker.setValue(self.d.trace)

    def _choose(self, i):
        if i >= 0:
            self.d.source.setCurrentIndex(i)

    def bind(self):
        d = self.d
        with QtCore.QSignalBlocker(self.sources):
            self.sources.clear()
            for i, name in enumerate(d.names):
                self.sources.addItem(style.source_icon(i), name)
            self.sources.setCurrentIndex(d.source.currentIndex())
        self.show_trace()
        known = d._time_known()
        nyquist = .5/d.vol.dt if known else .5
        if self._units != (known, nyquist):
            self._units = known, nyquist
            self.units.setText("Hz" if known else "周/采样")
            self.pref = "bands/hz" if known else "bands/index"
            self.precision = 4 if nyquist < 10 else 2
            step = 10.**-self.precision
            for box in (self.low, self.high):
                with QtCore.QSignalBlocker(box):
                    box.setDecimals(self.precision)
                    box.setRange(step, nyquist-step)
                    box.setSingleStep(max(step, nyquist*.002))
            values = d.memory.data.get(self.pref, [])
            if (isinstance(values, list) and len(values) == 2 and
                    all(type(x) in (float, int) for x in values) and 0 < values[0] < values[1] < nyquist):
                self._set_edges(values)
            else:
                self._set_edges(self._defaults())
        if self.maps is None:
            self.notice("正在分解频带…")

    def _defaults(self):
        known, ny = self._units
        return (min(15., .20*ny), min(45., .55*ny)) if known else (.08, .22)

    def _set_edges(self, values):
        for box, v in zip((self.low, self.high), values):
            with QtCore.QSignalBlocker(box):
                box.setValue(v)

    def defaults(self):
        self._set_edges(self._defaults())
        self._change()

    @property
    def edges(self):
        return self.low.value(), self.high.value()

    def _change(self):
        if self.low.value() < self.high.value():
            self.d.memory.save(self.pref, list(self.edges))
        self.d.schedule()
        self.d._enable_outputs(False)

    def display(self, components):
        d = self.d
        self.bounds = left, right, top, bottom = d.selection
        self.maps = (d.face[top:bottom+1, left:right+1], *components)
        self.peaks = [(max(abs(float(v.min())), abs(float(v.max()))) or 1.) for v in self.maps]
        d.trace = max(left, min(right, d.trace))
        self.notice("")
        self.show_trace()
        a, b = self.edges
        unit = self.units.text()
        self.titles = ("原始剖面", f"低频   < {a:g} {unit}", f"中频   {a:g} – {b:g} {unit}",
                       f"高频   > {b:g} {unit}")
        grid = self.bounds, d.mode, self._units
        self._syncing = True
        try:
            for plot, title in zip(self.plots, self.titles):
                plot.setTitle(title.replace("<", "&lt;").replace(">", "&gt;"), color=style.TEXT, size="12px")
                if grid != self._grid:
                    plot.getAxis("left").setScale(d.dt*1000 if d._time_known() else 1.)
                    plot.axes(d.labels[0], "时间 (ms)" if d._time_known() else "采样点")
                    plot.fit_image(left-.5, right+.5, top-.5, bottom+.5, 1., 1.)
            self._grid = grid
        finally:
            self._syncing = False
        self.recolor()
        d.info.setText("原始采样   ·   平滑分频   ·   点击选道，四图同步缩放")
        d.info.setToolTip("分频点使用互补余弦过渡，低频、中频与高频之和恢复原始剖面。")

    def release_images(self):
        if self.maps is not None:
            self.maps = None
            for image in self.images:
                image.clear()

    def recolor(self):
        if self.maps is None:
            return
        self.cmap = self.d.host._display_settings().cmap
        peaks = self.peaks
        if self.common.isChecked():
            peaks = [max(peaks)]*4
        self.limits = [(-p, p) for p in peaks]
        for values, image, limits in zip(self.maps, self.images, self.limits):
            image.setImage(render.to_rgba(values, self.cmap, limits), autoLevels=False)
            h, w = values.shape
            image.setRect(QtCore.QRectF(self.bounds[0]-.5, self.bounds[2]-.5, w, h))
