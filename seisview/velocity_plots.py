"""Three time-linked views for CMP velocity analysis."""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from . import style
from .analysis_dialog import segments
from .analysis_plots import HeatmapPlot
from .motion import Reveal
from .velocity import travel_time, velocity_curve
from .section_tools import ImagePanel, label, overlay_curve
from .velocity_output import AMP, SCORE

Qt = QtCore.Qt


class SpectrumSlot(QtWidgets.QWidget):
    """Reveal a full-sized, centered spectrum, without squeezing its axes."""
    def __init__(self, card):
        super().__init__()
        self.card = card
        card.setParent(self)
        self.setFixedWidth(0)

    def place(self, width, height, progress):
        target = max(0, round((width - 16) * 11 / 31))
        extent = round((target + 8) * progress)
        state = extent, target, height, progress > 0, progress < 1
        if state == getattr(self, "_placement", None):
            return
        self._placement = state
        if self.minimumWidth() != extent:
            self.setFixedWidth(extent)
        self.card.setGeometry((extent-target)//2, 0, target, height)
        self.card.setVisible(progress > 0)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, progress < 1)


class VelocityPlots(QtWidgets.QWidget):
    picked = QtCore.Signal(float, float)
    removed = QtCore.Signal(int)
    reading = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.raw = ImagePanel("原始道集", "道号", "时间 (ms)", AMP)
        self.spectrum = ImagePanel("速度谱", "叠加速度 (m/s)", "零偏移时间 (ms)", SCORE, score=True)
        self.nmo = ImagePanel("NMO 校正", "道号", "零偏移时间 (ms)", AMP)
        self.nmo.title_label.setText("NMO")
        self.outputs = segments(self.nmo.head, ("道集", "叠加道"), role="AnalysisOption")
        self.stack_button = self.outputs.button(1)
        self.outputs.button(0).setToolTip("查看动校正后的各道，振幅范围与原始道集一致。")
        for option in self.outputs.buttons():
            option.setEnabled(False)
        self.stack_button.setToolTip("切换校正道集与按有效道数取平均的叠加道。")
        self.stack_button.toggled.connect(self._switch_view)
        self.stack_plot = HeatmapPlot()
        self.stack_plot.setMinimumSize(190, 118)
        self.stack_plot.axes("平均振幅", "零偏移时间 (ms)")
        self.stack_plot.setAccessibleName("NMO 平均叠加道")
        self.stack_plot.vb.invertY()
        self.stack_plot.getAxis("left").setWidth(66)
        self.stack_zero = pg.InfiniteLine(0., angle=90)
        self.stack_plot.addItem(self.stack_zero)
        self.stack_wave = pg.PlotCurveItem(antialias=True, connect="finite")
        self.restyle_stack()
        self.stack_plot.addItem(self.stack_wave)
        self.nmo.pages.addWidget(self.stack_plot)
        self.stack_plot.vb.sigYRangeChanged.connect(self._sync_time)
        self.stack_plot.hovered.connect(lambda p: self._hover(self.stack_plot, p))
        self.views = (self.raw, self.spectrum, self.nmo)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.split_progress = 0.
        self.slot = SpectrumSlot(self.spectrum.card)
        self._linking = False
        for view, share in zip(self.views, (10, 11, 10)):
            if view is self.spectrum:
                row.addWidget(self.slot)
            else:
                row.addWidget(view.card, share)
            view.vb.sigYRangeChanged.connect(self._sync_time)
            view.hovered.connect(lambda p, v=view: self._hover(v, p))
        self.raw.vb.sigXRangeChanged.connect(self._sync_traces)
        self.nmo.vb.sigXRangeChanged.connect(self._sync_traces)
        self.spectrum.scene().sigMouseClicked.connect(self._click)
        for line in self.spectrum.cursors:
            line.setPen(pg.mkPen("#e2f6ff", width=1, style=Qt.DashLine))
        self.curve = overlay_curve(self.spectrum, "#ffffff")
        self.trajectory = overlay_curve(self.raw, "#ffd44c", dashed=True)
        self.dots = pg.ScatterPlotItem(size=10, pen=pg.mkPen("#152b42", width=1.5),
                                       brush=pg.mkBrush("#ffa72a"))
        self.dots.setZValue(8)
        self.spectrum.addItem(self.dots, ignoreBounds=True)
        self.guide = label("在中间的速度谱上拾取一点\n即可查看动校正结果")
        self.guide.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.guide.setParent(self.nmo.viewport())
        self.guide.setAlignment(Qt.AlignCenter)
        self.guide.setWordWrap(True)
        self.nmo.viewport().installEventFilter(self)
        self.result = self.correction = None
        self.picks = ()
        self.current = -1

    def set_split(self, progress):
        self.split_progress = progress
        self.slot.place(self.width(), self.height(), progress)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_split(self.split_progress)

    def restyle_stack(self):
        self.stack_zero.setPen(pg.mkPen(style.LINE_HI))
        self.stack_wave.setPen(pg.mkPen(style.ACCENT, width=1.6))

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize:
            self.guide.setGeometry(66, 10, max(20, obj.width()-80), max(25, obj.height()-60))
        return False

    def _sync_time(self, box, values):
        if self._linking:
            return
        self._linking = True
        try:
            for view in (*self.views, self.stack_plot):
                if box is not view.vb and view._grid:
                    view.vb.setYRange(*values, padding=0)
        finally:
            self._linking = False

    def _sync_traces(self, box, values):
        if self._linking:
            return
        other = self.nmo if box is self.raw.vb else self.raw
        if not other._grid:
            return
        self._linking = True
        try:
            other.vb.setXRange(*values, padding=0)
        finally:
            self._linking = False

    def reset(self):
        for view in (*self.views, self.stack_plot):
            if view._grid:
                view.reset()

    def show_scan(self, data, geometry, first, result):
        self.result, self.geom, self.data = result, geometry, data
        self.velocity = result.velocity
        self.time_ms = result.time*1000.
        self.traces = first + np.arange(data.shape[1])
        self.levels = -result.amplitude_limit, result.amplitude_limit
        self._linking = True
        try:
            self.raw.grid(self.traces, self.time_ms)
            self.nmo.grid(self.traces, self.time_ms)
            self.spectrum.grid(result.velocity, self.time_ms)
            self.spectrum.vb.setYRange(*self.raw.vb.viewRange()[1], padding=0)
        finally:
            self._linking = False
        self.raw.display(data, self.levels)
        self.spectrum.display(result.semblance, (0., 1.))
        self.raw.note.setText(f"{len(self.traces)} 道    ·    共享色限 ±{result.amplitude_limit:.4g}")
        self.spectrum.note.setText(f"相似系数    ·    {len(result.velocity)} 列    ·    最少 {result.min_fold} 道")
        self._clear_cursors()

    def show_picks(self, picks, current):
        self.picks, self.current = picks, current
        if picks:
            self.curve.setData(velocity_curve(self.result.time, picks), self.time_ms)
            t, v = np.asarray(picks).T
            self.dots.setData(v, t*1000., size=[14 if i == current else 10 for i in range(len(picks))])
        else:
            self.curve.setData([], [])
            self.dots.clear()
        self._selected_trajectory()

    def pending_correction(self):
        if self.correction is None:
            self.show_correction(None)
            return
        # Hold the previous frame until replacement, but do not let the old
        # amplitudes or fold be probed under the new velocity curve.
        self._clear_cursors()
        for option in self.outputs.buttons():
            option.setEnabled(False)
        self.nmo.note.setText("正在更新动校正…")

    def show_correction(self, result, *, error=""):
        self.correction = result
        self.guide.setVisible(result is None)
        for option in self.outputs.buttons():
            option.setEnabled(result is not None)
        if result is None:
            self.outputs.button(0).setChecked(True)
            self.nmo.image.clear()
            self.nmo.missing.setRect(QtCore.QRectF())
            self.stack_wave.setData([], [])
            self.stack_plot._grid = None
            self.nmo.note.setText("校正失败" if error else "等待拾取" if not self.picks else "正在更新动校正…")
            self.guide.setText(error or ("在中间的速度谱上拾取一点\n即可查看动校正结果"
                                          if not self.picks else "正在更新动校正…"))
        else:
            self.nmo.display(result.gather, self.levels)
            if self.stack_button.isChecked():
                self._show_stack()
            else:
                self._correction_note()

    def _show_stack(self):
        self._linking = True
        try:
            stack = self.correction.stack
            amplitude = float(np.max(np.abs(stack), where=np.isfinite(stack), initial=0.)) or 1.
            step = amplitude/500
            extent = 1.06*amplitude-step/2
            self.stack_plot.bind_grid("stack", (-extent, extent), self.time_ms, step, 1000*self.geom.dt)
            self.stack_plot.vb.setYRange(*self.raw.vb.viewRange()[1], padding=0)
            self.stack_wave.setData(stack, self.time_ms, connect="finite")
            self.nmo.note.setText("校正后按各时刻的有效道数取平均")
        finally:
            self._linking = False

    def _correction_note(self):
        mode = "单点恒速" if len(self.picks) == 1 else "速度线性插值"
        self.nmo.note.setText(mode+"    ·    灰色为切除或缺失")

    def _switch_view(self, show):
        self._clear_cursors()
        self.nmo.strip.setVisible(not show)
        self.nmo.pages.setCurrentWidget(self.stack_plot if show else self.nmo)
        if self.correction is not None:
            if show:
                self._show_stack()
            else:
                self._correction_note()
            Reveal.tint(self.nmo.pages, style.PANEL, .25, style.MOTION["target"])

    def _path(self, time, speed):
        self.trajectory.setData(self.traces, 1000*travel_time(time, speed, self.geom.offsets))

    def _selected_trajectory(self):
        if 0 <= self.current < len(self.picks):
            self._path(*self.picks[self.current])
        else:
            self.trajectory.setData([], [])

    def _clear_cursors(self):
        for view in (*self.views, self.stack_plot):
            for cursor in view.cursors:
                cursor.hide()

    @staticmethod
    def _index(axis, at):
        return max(0, min(len(axis)-1, round((at-axis[0])/(axis[1]-axis[0]))))

    def _hover(self, view, p):
        if self.result is None or not self.isEnabled():
            return
        self._clear_cursors()
        if view in (self.stack_plot, self.nmo) and self.picks and not self.stack_button.isEnabled():
            return
        if p is None:
            self._selected_trajectory()
            self.reading.emit("")
            return
        i = self._index(self.time_ms, p.y())
        y = self.time_ms[i]
        if view is self.spectrum:
            j = self._index(self.velocity, p.x())
            speed = self.velocity[j]
            view.point(speed, y)
            self._path(self.result.time[i], speed)
            right = self.nmo.pages.currentWidget()
            right.cursors[1].setValue(y)
            right.cursors[1].show()
            score = self.result.semblance[i, j]
            value = f"{score:.4f}" if np.isfinite(score) else "无效"
            self.reading.emit(f"t₀ {y:g} ms    ·    {speed:g} m/s    ·    相似系数 {value}"
                              f"    ·    有效 {self.result.fold[i, j]} 道")
        elif view is self.stack_plot and self.correction is not None:
            speed = self.correction.velocity[i]
            self.spectrum.point(speed, y)
            self._path(self.result.time[i], speed)
            amp = self.correction.stack[i]
            value = f"{amp:.5g}" if np.isfinite(amp) else "无效"
            view.point(amp if np.isfinite(amp) else 0., y)
            self.reading.emit(f"t₀ {y:g} ms    ·    {speed:g} m/s    ·    叠加振幅 {value}"
                              f"    ·    有效 {self.correction.fold[i]} 道")
        else:
            j = self._index(self.traces, p.x())
            view.point(self.traces[j], y)
            at = self.geom.offsets[j]
            if view is self.raw:
                value = self.data[i, j]
            elif self.correction is not None:
                value = self.correction.gather[i, j]
            else:
                self.reading.emit("在速度谱上单击一个有效位置，开始拾取。")
                return
            amp = f"{value:.5g}" if np.isfinite(value) else "无效"
            self.reading.emit(f"道号 {self.traces[j]}    ·    全偏移距 {at:g} m    ·    {y:g} ms    ·    振幅 {amp}")

    def _click(self, event):
        box = self.spectrum.vb
        point = event.scenePos()
        if (self.result is None or not self.isEnabled() or event.double()
                or not box.sceneBoundingRect().contains(point)):
            return
        if event.button() == Qt.RightButton:
            if self.picks:
                distances = [(box.mapViewToScene(QtCore.QPointF(v, 1000*t))-point).manhattanLength()
                             for t, v in self.picks]
                if min(distances) <= 18:
                    self.removed.emit(int(np.argmin(distances)))
            return
        if event.button() != Qt.LeftButton:
            return
        p = box.mapSceneToView(point)
        i, j = self._index(self.time_ms, p.y()), self._index(self.velocity, p.x())
        row = self.result.semblance[i]
        if event.modifiers() & Qt.ShiftModifier:
            lo = max(0, j-3)
            nearby = row[lo:j+4]
            if np.isfinite(nearby).any():
                j = lo + np.nanargmax(nearby)
        if np.isfinite(row[j]):
            self.picked.emit(self.result.time[i], self.velocity[j])
        else:
            self.reading.emit("此处无有效相似系数，请在有信号的位置拾取。")
