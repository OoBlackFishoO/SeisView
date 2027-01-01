"""Linked reference, target, lag map and optional single-trace overlay."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from . import calibration, style
from .analysis_controls import Inspector, ROW_HEIGHT
from .trace_cursor import GREEN, TraceCursor, trace_pen
from .analysis_plots import Plot, PlotKey, Section
from .wavefield import Correlation
from .quality import grid_mismatch
from .widgets import (ElidedLabel, MarkedCheckBox, AnalysisComboBox,
                      WheelSafeDoubleSpinBox, analysis_input)

Qt = QtCore.Qt


def ridge_data(r, x, y, step, threshold, line, dots):
    """Use identical confidence and discontinuity rules on screen and in PNGs."""
    cols = np.flatnonzero(r.best >= 0)
    delays = np.where(np.isfinite(r.refined[cols]), r.refined[cols]*step, y[r.best[cols]])
    strong = np.abs(r.coefficient[r.best[cols], cols]) >= threshold
    join = np.zeros(len(cols), dtype=bool)
    if line:
        # Don't link across missing traces or jumps exceeding a quarter of the span.
        join[:-1] = ((np.diff(cols) == 1) & strong[:-1] & strong[1:]
                     & (np.abs(np.diff(delays)) <= max(2*step, np.ptp(y)/4)))
    isolated = ~(join | np.roll(join, 1))
    return x[cols], delays, join, strong & (isolated | dots), ~strong


class TraceDrawer(QtWidgets.QWidget):
    """Clip the waveform during a fold, keeping its ticks and controls intact."""

    minimum = 104

    def __init__(self):
        super().__init__()
        self.pane = QtWidgets.QFrame(self)
        self.pane.setObjectName("Panel")
        self.setMinimumHeight(self.minimum)
        self.clip_height = 0

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.pane.resize(self.width(), max(self.height(), self.clip_height))


class CorrelationView(QtWidgets.QWidget):
    def __init__(self, panel):
        from .analysis_dialog import button
        d = panel.d
        super().__init__(d.body)
        self.d = d
        self.panel = panel
        self.attached = self.syncing = False
        self.target_key = self.pick = self._identity = None
        self.selected_channel = None
        self.trace_pen = trace_pen()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.split = QtWidgets.QSplitter(Qt.Vertical)
        self.split.setHandleWidth(0)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split)
        self.maps = QtWidgets.QWidget()
        self.split.addWidget(self.maps)
        row = QtWidgets.QHBoxLayout(self.maps)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.columns, self.titles, self.headers = [], [], []
        for title in ("A 基准", "B 对比", "互相关 r"):
            card = QtWidgets.QFrame()
            card.setObjectName("Panel")
            col = QtWidgets.QVBoxLayout(card)
            col.setContentsMargins(8, 6, 8, 6)
            col.setSpacing(6)
            header = QtWidgets.QHBoxLayout()
            header.setSpacing(6)
            header.addStrut(ROW_HEIGHT)
            col.addLayout(header)
            if len(self.columns) == 2:
                label = ElidedLabel(title, tip_if_elided=True)
                label.setObjectName("SourceName")
                header.addWidget(label, 1)
            else:
                label = QtWidgets.QLabel(title)
                header.addWidget(label)
            row.addWidget(card, 1)
            self.columns.append(col)
            self.titles.append(label)
            self.headers.append(header)
        self.headers[0].addWidget(panel.swap)
        self.headers[1].addWidget(panel.target, 1)
        panel.swap.show()
        panel.target.show()
        self.strongest = button("最强相关")
        self.strongest.setToolTip("定位整个选区内绝对相关系数最高的道")
        self.strongest.clicked.connect(panel.locate_peak)
        self.headers[2].addWidget(self.strongest)
        self.display_button = button("图例与显示")
        self.display_button.setAccessibleName("互相关图例与显示设置")
        self.headers[2].addWidget(self.display_button)
        self._build_settings()
        self.other = Section()
        self.other.setMinimumHeight(100)
        self.other.navigation(False, False, False, trace_pick=True)
        self.columns[1].addWidget(self.other, 1)
        self.use_reference = button("将 A 标尺应用到 B")
        self.use_reference.setToolTip("按相同采样位置对比，只修改 B 的工作区标尺，不重采样。可在主界面「物理标尺」中撤销。")
        self.use_reference.clicked.connect(self._match_reference)
        self.use_reference.hide()
        panel.notice.layout().insertWidget(2, self.use_reference, 0, Qt.AlignHCenter)
        self.other.selected.connect(d.select_region)
        self.other.drafting.connect(d._draft_region)
        self.other.adjusted.connect(d.adjust_region)
        self.other.dragFinished.connect(d._finish_adjustment)
        for section in (d.section, self.other):
            section.picked.connect(self._select)
            section.vb.sigRangeChanged.connect(self._link)
        self.expand = button("单道波形", "Toggle")
        self.expand.setCheckable(True)
        panel.pair_controls.layout().addSpacing(8)
        panel.pair_controls.layout().addWidget(self.expand)
        self.more = button("详情")
        self.more.setAccessibleName("当前道时移详情")
        d.bottom.insertWidget(d.bottom.indexOf(panel.readout)+1, self.more)
        self._build_details()
        self.more.hide()
        self.detail = TraceDrawer()
        detail = QtWidgets.QHBoxLayout(self.detail.pane)
        detail.setContentsMargins(8, 4, 8, 4)
        key = QtWidgets.QVBoxLayout()
        detail.addLayout(key)
        self.keys = [QtWidgets.QLabel(), QtWidgets.QLabel()]
        for label in self.keys:
            key.addWidget(label)
        self.align = MarkedCheckBox("对齐 B")
        self.align.setToolTip("按估计时移平移 B，仅显示重叠部分，保留原始增益和极性。")
        self.align.toggled.connect(self.draw_trace)
        key.addWidget(self.align)
        self.wave = Plot()
        self.wave.setMinimumHeight(96)
        self.traces = [self.wave.plot(autoDownsample=True) for _ in range(2)]
        detail.addWidget(self.wave, 1)
        self.split.addWidget(self.detail)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.wave_height = None
        self.fold = QtCore.QVariantAnimation(self)
        self.fold.setDuration(style.MOTION["reveal"])
        self.fold.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        self.fold.valueChanged.connect(self._resize_traces)
        self.fold.finished.connect(self._finish_fold)
        self.split.splitterMoved.connect(self._remember_height)
        self.detail.hide()
        self.expand.toggled.connect(self._toggle_traces)
        self.faint = panel.plot.plot(pen=None, symbol="o", symbolSize=4,
                                     symbolPen=None, symbolBrush=(255, 255, 255, 85))
        self.path = panel.plot.plot(pen=pg.mkPen("w", width=1.4),
                                    shadowPen=pg.mkPen("#15283f", width=3))
        self.path.setZValue(1)
        self.trace_cursor = TraceCursor(panel.plot, lambda: d.labels[0], lambda x: self._select((x, 0)))
        self.guide = self.trace_cursor.line
        self.guide.setZValue(2)
        self.guide.hide()
        panel.plot.addItem(self.guide, ignoreBounds=True)
        panel.marker.setZValue(3)
        panel.ridge.setZValue(2)
        panel.plot.vb.sigXRangeChanged.connect(self.ridge)
        panel.plot.vb.sigResized.connect(self.ridge)
        d.body.addWidget(self)

    def _build_settings(self):
        self.settings = Inspector(self.display_button, "最佳时移与图例")
        form = self.settings.form
        self.mode = AnalysisComboBox()
        self.mode.setAccessibleName("最佳时移显示方式")
        self.mode.addItems(["自动", "散点", "折线", "隐藏"])
        self.mode.setToolTip("自动模式按可见道间距调整，折线遇到缺失道、低相关或大跳变时断开。")
        self.mode.currentIndexChanged.connect(self.ridge)
        form.addWidget(QtWidgets.QLabel("最佳时移"), 1, 0)
        form.addWidget(self.mode, 1, 1)
        form.addWidget(QtWidgets.QLabel("显示门限  |r| ≥"), 1, 2)
        self.threshold = analysis_input(WheelSafeDoubleSpinBox())
        self.threshold.setMinimumWidth(58)
        self.threshold.setRange(0, 1)
        self.threshold.setValue(.5)
        self.threshold.setSingleStep(.05)
        self.threshold.setAccessibleName("相关系数绝对值显示门限")
        self.threshold.setToolTip("低于门限的点淡化并断开折线。原始相关系数、时移和导出数据不变。")
        self.threshold.valueChanged.connect(self.ridge)
        form.addWidget(self.threshold, 1, 3)
        self.legend = PlotKey()
        self.legend.setMinimumWidth(400)
        form.addWidget(self.legend, 2, 0, 1, 4)
        for n, text in enumerate(("正时移表示 B 较晚。三图均可点击或拖动绿线选道。",
                                  "低于门限的点淡化并断开连线，不影响计算或数据导出。"), 3):
            note = QtWidgets.QLabel(text)
            note.setObjectName("Hint")
            form.addWidget(note, n, 0, 1, 4)
        self.display_button.setToolTip("查看图例、调整最佳时移曲线与显示门限。正时移表示 B 较晚。")

    def _build_details(self):
        self.details = Inspector(self.more, "当前道时移详情")
        self.values = []
        for n, name in enumerate(("当前道", "时移", "采样点偏移", "整数峰", "相关系数 r", "振幅增益"), 1):
            label = QtWidgets.QLabel(name)
            value = QtWidgets.QLabel()
            value.setObjectName("ResultValue")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.details.form.addWidget(label, n, 0)
            self.details.form.addWidget(value, n, 1, Qt.AlignRight)
            self.values.append(value)
        self.notice = QtWidgets.QLabel()
        self.notice.setObjectName("Hint")
        self.details.form.addWidget(self.notice, 7, 0, 1, 2)

    def _remember_height(self, *_):
        self.wave_height = self.detail.height()

    def _preferred_height(self):
        # Reserve enough height for the three maps even on a small laptop.
        limit = max(108, round(self.height()*.43))
        self.detail.setMaximumHeight(limit)
        return min(limit, self.wave_height or min(132, max(108, round(.26*self.split.height()))))

    def _resize_traces(self, height):
        # Taper the handle too, otherwise hiding the last 1 px of the drawer
        # releases another 7 px in one frame on the following layout pass.
        handle = min(7, height//3)
        if self.split.handleWidth() != handle:
            self.split.setHandleWidth(handle)
        total = self.split.height()-handle
        self.split.setSizes([max(1, total-height), max(1, height)])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.detail.isHidden():
            self._finish_fold()

    def _finish_fold(self):
        self.fold.stop()
        self.detail.clip_height = 0
        self.split.handle(1).setEnabled(True)
        visible = self.attached and self.expand.isChecked() and self.expand.isEnabled()
        self.detail.setVisible(visible)
        if not visible:
            self.split.setHandleWidth(0)
        self.detail.setMinimumHeight(self.detail.minimum)
        if visible:
            self._resize_traces(self._preferred_height())
            self.detail.pane.resize(self.detail.size())

    def _toggle_traces(self, checked):
        if not self.attached:
            return
        if checked:
            self.draw_trace()
        if style.reduce_motion or not self.isVisible():
            self._finish_fold()
            return
        # Resize the live maps together. Crossfading a bitmap here doubles all
        # three axes and obscures the selected trace during the transition.
        self.fold.stop()
        start = 1 if self.detail.isHidden() else self.detail.height()
        end = self._preferred_height() if checked else 1
        self.detail.clip_height = max(start, end)
        self.detail.setMinimumHeight(0)
        self.detail.show()
        self.split.handle(1).setEnabled(False)
        # Setting endpoints can emit the old animation's last value.
        with QtCore.QSignalBlocker(self.fold):
            self.fold.setStartValue(start)
            self.fold.setEndValue(end)
        self._resize_traces(start)
        self.fold.start()

    def enter(self):
        d, p = self.d, self.panel
        if not self.attached:
            self.attached = True
            d.section.setMinimumHeight(100)
            p.plot.setMinimumHeight(100)
            self.columns[0].addWidget(d.section, 1)
            self.columns[2].addWidget(p.stack, 1)
            self.headers[0].insertWidget(self.headers[0].indexOf(p.swap), d.source, 1)
            for w in (d.source, d.section, p.stack, self.more):
                w.show()

    def leave(self):
        if not self.attached:
            return
        self.attached = False
        self.more.hide()
        self.settings.close()
        self.clear_details()
        self.use_reference.hide()
        self.guide.hide()
        d, p = self.d, self.panel
        self.other.hide()
        self.target_key = None
        self._finish_fold()
        self.clear_ridge()
        d.section.line.setPen(trace_pen())
        d.section.trace_gate.hide()
        d.section.setMinimumHeight(112 if d.readout.compact else 170)
        p.plot.setMinimumHeight(135)
        d.section_head.insertWidget(d.section_head.indexOf(d.single_name), d.source, 1)
        d.column.insertWidget(1, d.section, 1)
        layout = p.layout()
        layout.insertWidget(layout.indexOf(p.help), p.stack, 1)
        for w in (d.section, p.stack):
            w.show()

    def invalidate(self, *, moving=False):
        d = self.d
        self.clear_details()
        self.strongest.setEnabled(False)
        self.pick = None
        if moving:
            # Only the overlays change during a drag. Keep the plotted curves
            # and ridge in place until the next complete map replaces them.
            self.mark_selection()
            return
        self._legend()
        self._sync_identity()
        self.titles[2].setText("互相关 r")
        self.titles[2].setToolTip("正时移表示 B 较晚。")
        self.show_target()
        d.body.setCurrentWidget(self)
        self.clear_ridge()
        for curve in self.traces:
            curve.setData([], [])

    def restyle(self):
        if self._identity is not None:
            self._identity = None
            self._sync_identity()
        self._legend(getattr(self, "_ridge_symbol", None))

    def _sync_identity(self):
        pair = self.d.source.currentIndex(), self.panel.target.currentData()
        if self._identity == pair:
            return
        self._identity = pair
        for k, index in enumerate(pair):
            color = style.SCREEN_LINES[index] if index is not None else style.TEXT_DIM
            self.titles[k].setStyleSheet(f"color:{color};font-weight:600")
            self.keys[k].setStyleSheet(f"color:{color}")
            self.keys[k].setText(("A  ━  " if k == 0 else "B  ┄  ")+
                                 (str(index+1) if index is not None else "—"))
            self.traces[k].setPen(pg.mkPen(color, width=1.8, style=Qt.SolidLine if not k else Qt.DashLine))

    def set_summary(self, summary, valid, edge):
        issues = []
        if valid != len(self.panel.x):
            issues.append(f"有效 {valid}/{len(self.panel.x)}")
        if edge:
            issues.append(f"{edge} {self.panel.axis}达上限")
        self.titles[2].setText("互相关 r" + ("   ·   " + "，".join(issues) if issues else ""))
        self.titles[2].setToolTip(summary + "。正时移表示 B 较晚。")

    def clear_details(self):
        self.details.close()
        self.more.setEnabled(False)
        self.panel.reading.setToolTip("")

    def set_details(self, x, delay, lag, r, gain, available, flags):
        p = self.panel
        self.more.setEnabled(not p.previewing and not self.d._scrubbing)
        values = (f"{p.axis}号 {x}", f"{delay*p.dt_ms:+.9g} ms" if p.dt_ms else "按采样点",
                  f"{delay:+.9g} 点", f"{lag:+d} 点", f"{r:+.8g}", f"{gain:+.8g}")
        for label, text in zip(self.values, values):
            label.setText(text)
        self.notice.setText(("亚采样插值。 " if available else "")+"r 和增益取整数峰。"+
                            ("  " + " · ".join(flags) if flags else ""))
        p.reading.setToolTip(f"时移 {values[1]}    ·    偏移 {values[2]}    ·    增益 {values[-1]}")

    def _match_reference(self):
        d = self.d
        a, b = d.source.currentIndex(), self.panel.target.currentData()
        if self.attached and b is not None and d.vol.shape == d.host.datasets[b].vol.shape:
            d.host.copy_scales(a, [b])

    def show_target(self):
        """A matching shape suffices to display B. Calculation checks the full grid."""
        d, p = self.d, self.panel
        index = p.target.currentData()
        volume = d.host.datasets[index].vol if index is not None else None
        same_shape = volume is not None and volume.shape == d.vol.shape
        compatible = same_shape and not grid_mismatch(d.vol, volume)
        self.display_button.setEnabled(compatible)
        self.expand.setEnabled(compatible)
        if self.detail.isVisibleTo(self) != (compatible and self.expand.isChecked()):
            self._finish_fold()
        self.use_reference.setVisible(same_shape and not compatible and
                                      (calibration.values(d.vol) != calibration.values(volume)
                                       or d.vol.meta.get("time_known", True) != volume.meta.get("time_known", True)))
        if not same_shape:
            self.target_key = None
            self.other.hide()
            return
        if self.target_key != self.key():
            face = volume.slice_view(d.mode, d._drawn)
            image = None if face.shape[1] == 1 else d._section_image(index, d.host._display_settings())
            self.display(face, image)
        self.mark_selection()

    def key(self):
        d, i = self.d, self.panel.target.currentData()
        return (d._sampling[d.source.currentIndex()], d._sampling[i] if i is not None else None,
                d.mode, d._drawn)

    def recolor(self):
        if self.other.isHidden() or self.other.wave or self.target_key != self.key():
            return
        settings = self.d.host._display_settings()
        image = self.d._section_image(self.panel.target.currentData(), settings)
        self.other.color_section(image, settings.cmap, self.d.host._clim)

    def display(self, face, image):
        d = self.d
        self.target_key = self.key()
        self.syncing = True
        try:
            self.other.load(face, d.labels)
            other = d.host.datasets[self.panel.target.currentData()].vol
            self.other.time_axis(d.labels, calibration.step(other, "time"))
            if not self.other.wave:
                self.other.color_section(image, d.host._display_settings().cmap, d.host._clim)
            self.other.show()
        finally:
            self.syncing = False
        self._link(d.section.vb, d.section.viewRange())

    def mark_selection(self):
        self.other.mark(self.d.selection, None, [])
        self.guide.setBounds(self.d.selection[:2])
        if self.selected_channel is not None:
            self._show_channel(self._bounded_channel(self.selected_channel))

    def _bounded_channel(self, x):
        a, b = self.d.selection[:2]
        return max(a, min(x, b))

    def _link(self, source, bounds, *_):
        if not self.attached or self.syncing or self.other.isHidden() or self.target_key is None:
            return
        target = self.other if source is self.d.section.vb else self.d.section
        self.syncing = True
        try:
            target.vb.setRange(xRange=bounds[0], yRange=None if target.wave else bounds[1], padding=0)
        finally:
            self.syncing = False

    def _select(self, cell):
        p = self.panel
        if not self.attached or self.target_key is None or p.previewing:
            return
        x = self._bounded_channel(cell[0])
        if x == self.selected_channel:
            return
        if p.result is None:
            self._show_channel(x)
        else:
            p.plot.clear_cursor()
            p.select_trace(int(x-p.x[0]))
            # Keep a picked trace visible without resetting a zoomed lag map.
            left, right = p.plot.vb.viewRange()[0]
            if x < left or x > right:
                span = right-left
                p.plot.vb.setXRange(x-span/2, x+span/2, padding=0)

    def clear_ridge(self):
        for item in (self.panel.ridge, self.faint, self.path):
            item.setData([], [])

    def _legend(self, ridge=None):
        self._ridge_symbol = ridge
        items = [("box", "#ffb34c", "共同选区")]
        if not self.d.section.wave:
            items.append(("trace", GREEN, "当前道"))
        if ridge:
            items.append((ridge, style.TEXT, "各道最佳时移"))
        items.append(("ring", style.TEXT, "当前道最佳时移"))
        self.legend.set_items(*items)

    def ridge(self, *_):
        p = self.panel
        # A resize can precede invalidation of the previous page's result.
        if not self.attached or not p.paired or not isinstance(p.result, Correlation):
            return
        mode = self.mode.currentIndex()
        self.display_button.setToolTip(f"最佳时移 · {self.mode.currentText()}    |r| ≥ {self.threshold.value():.2f}\n"
                                       "查看图例与显示设置。正时移表示 B 较晚。")
        if mode == 3:
            self.clear_ridge()
            self._legend()
            return
        left, right = p.plot.vb.viewRange()[0]
        spacing = p.plot.vb.width() / max(1, right-left)
        line = mode == 2 or (mode == 0 and spacing < 9)
        dots = mode == 1 or (mode == 0 and spacing >= 4)
        self._legend("line" if line else "point")
        x, delays, join, visible, faint = ridge_data(
            p.result, p.x, p.y, p.dt_ms or 1., self.threshold.value(), line, dots)
        if line:
            self.path.setData(x, delays, connect=join)
        else:
            self.path.setData([], [])
        p.ridge.setSymbolSize(3 if line else 5)
        for points, mask in ((p.ridge, visible), (self.faint, faint)):
            points.setData(x[mask], delays[mask])

    def _show_channel(self, x):
        self.selected_channel = x
        self.guide.setValue(x)
        self.guide.setVisible(not self.d.section.wave)
        c, e = self.d.selection[2:]
        for section in (self.d.section, self.other):
            if not section.wave:
                if not section.line.isVisible():
                    section.line.setPen(self.trace_pen)
                    section.line.show()
                section.line.setPos(x)
                section.trace_gate.setData([x, x], [c-.5, e+.5])
                section.trace_gate.show()

    def select(self, x, delay):
        x = int(x)
        self._show_channel(x)
        self.pick = x, delay
        self.draw_trace()

    def draw_trace(self, *_):
        if not self.expand.isChecked() or not self.attached or self.pick is None:
            return
        x, delay = self.pick
        c, e = self.d.selection[2:]
        a, b = (s.face[c:e+1, x] for s in (self.d.section, self.other))
        t = np.arange(len(a))
        if self.align.isChecked() and delay is not None:
            b = np.interp(t+delay, t, b, left=np.nan, right=np.nan)
        self.align.setEnabled(delay is not None)
        t = (t+c)*(self.panel.dt_ms or 1.)
        peak = 0
        for curve, y in zip(self.traces, (a, b)):
            curve.setData(t, y, connect="finite")
            peak = max(peak, np.max(np.abs(y[np.isfinite(y)]), initial=0.))
        limit = float(peak or 1.)*1.07
        self.wave.axes("时间 (ms)" if self.panel.dt_ms else "采样点", "振幅")
        self.wave.fit_image(t[0], t[-1], -limit, limit, t[1]-t[0], limit*.01)
