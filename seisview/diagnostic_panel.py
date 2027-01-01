"""Local diagnostics and a linked shot overview for the Analysis window."""
from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from . import render, style
from .analysis_plots import HeatmapPlot, restyle_colorbar
from .quality import grid_mismatch
from .seismic_metrics import local_map, shot_curves
from .tasks import LatestTask
from .widgets import AnalysisComboBox, ElidedLabel, MarkedCheckBox

Qt = QtCore.Qt
NOISE, SIMILARITY, SHOTS, COHERENCE, DIP = range(5)
TOOLS = ("局部信噪比", "局部相关性", "逐炮曲线", "相干性", "倾角")
OPTIONS = (
    (("snr", "信噪比 SNR"), ("psnr", "峰值信噪比 PSNR")),
    (("pearson", "相关系数 r"), ("ssim", "结构相似性 SSIM")),
    (("relative", "相对误差 L2"), ("rmse", "均方根误差")),
    (("coherence", "结构相干"), ("semblance", "多道相似系数")),
    (("angle", "视倾角"), ("slope", "同相轴斜率")),
)
HELP = {
    "snr": "局部 SNR = 10 log₁₀[ΣA² / Σ(B−A)²]，单位 dB。以 A 为参考信号。",
    "psnr": "局部 PSNR = 10 log₁₀[峰值² / 局部均方误差]，峰值取整个共同选区 A 的最大绝对振幅。",
    "pearson": "在同一位置的滑动窗内，对 A 和 B 去均值后计算 Pearson r，不搜索时移。常量窗留空。",
    "ssim": "等权矩形窗 SSIM，使用总体方差。动态范围 L 为选区 A 绝对峰值的两倍，K₁ = 0.01，K₂ = 0.03。",
    "coherence": "结构张量两个特征值之差与和的比值。越接近 1，同相轴方向越一致。无梯度处留空。",
    "semblance": "同一时刻各道叠加后的能量与按有效道数加权的总能量之比。未校正倾角，倾斜事件也可能偏低。",
    "angle": "结构张量主方向的法线给出同相轴方向。按等距索引计算 atan(采样点差 / 道号差)，向右下为正。不能直接当作地层真倾角。",
    "slope": "根据结构张量估算同相轴的采样点差与横向索引差之比，向右下为正。低相干和垂直方向留空。",
    "relative": "误差 = 100 × ‖B−A‖₂ / ‖A‖₂。同一选区遍历所有炮，相关系数为去均值 Pearson r。",
    "rmse": "误差 = √mean((B−A)²)。同一选区遍历所有炮，相关系数为去均值 Pearson r。",
}


@dataclass(frozen=True)
class _MapRequest:
    """Only raw volumes and immutable GUI settings cross the worker boundary."""
    a: object
    b: object
    mode: str
    position: int
    bounds: tuple
    metric: str
    window: tuple
    cutoff: float

    @property
    def signature(self):
        return (id(self.a), id(self.b), self.mode, self.metric, self.window, self.cutoff)

    def run(self, check, *, preview=False):
        x0, x1, t0, t1 = self.bounds
        def part(v):
            return v.slice_view(self.mode, self.position)[t0:t1+1, x0:x1+1]
        return local_map(part(self.a), part(self.b) if self.b is not None else None,
                         self.metric, self.window, self.cutoff, check, preview=preview)


class DiagnosticPanel(QtWidgets.QWidget):
    progress = QtCore.Signal(int, int, int)

    def __init__(self, d):
        super().__init__()
        from .analysis_dialog import button, segments, spin, hint
        self.d = d
        self.worker = LatestTask(self)
        self.running = self.cache = self.curves = self.values = self.display_values = None
        self.token = 0
        self.progress.connect(self._progress)
        self.strip = QtWidgets.QFrame()
        d.method_tabs.addWidget(self.strip)
        row = QtWidgets.QHBoxLayout(self.strip)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.tools = segments(row, TOOLS)
        d.memory.watch("diagnostic/tool", self.tools)
        self.tools.idClicked.connect(d.change_tool)
        from .analysis_controls import ROW_HEIGHT, SourcePicker, swap_button
        self.sources = QtWidgets.QFrame()
        d.section_head.addWidget(self.sources, 1)
        row = QtWidgets.QHBoxLayout(self.sources)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.b_label = QtWidgets.QLabel("B 对比")
        self.target = SourcePicker()
        self.target.setAccessibleName("质量分析 B 对比")
        self.target.currentIndexChanged.connect(d.configure)
        self.swap = swap_button("交换质量分析的基准与对比数据",
                                lambda: d.source.setCurrentIndex(self.target.currentData()))
        row.addWidget(self.swap)
        row.addWidget(self.b_label)
        row.addWidget(self.target, 1)
        self.previous = None

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        controls = QtWidgets.QFrame()
        controls.setFixedHeight(ROW_HEIGHT)
        row = QtWidgets.QHBoxLayout(controls)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        layout.addWidget(controls)
        self.choices = []
        self.windows = []
        for k, options in enumerate(OPTIONS):
            box = AnalysisComboBox()
            box.setAccessibleName(TOOLS[k]+"指标")
            for metric, name in options:
                box.addItem(name, metric)
            d.memory.watch(f"diagnostic/{k}/metric", box)
            box.currentIndexChanged.connect(self._changed)
            row.addWidget(box)
            self.choices.append(box)
            pair = []
            if k != SHOTS:
                for axis, label, default, cap in (("x", "空间窗", 5, 101), ("t", "时间窗", 21, 501)):
                    field = spin(label)
                    field.setRange(1 if axis == "x" and k < SHOTS else 3, cap)
                    field.setSingleStep(2)
                    field.setValue(default)
                    field.setToolTip(label + "长度，偶数自动上调到下一个奇数。边缘按实际覆盖范围计算。")
                    d.memory.watch(f"diagnostic/{k}/"+axis, field)
                    field.valueChanged.connect(lambda _, f=field: self._window_edit(f))
                    pair.append(field)
            self.windows.append(pair)
        row.addStretch()
        self.x_label = QtWidgets.QLabel("道窗")
        self.t_label = QtWidgets.QLabel("点窗")
        for i, label in enumerate((self.x_label, self.t_label)):
            row.addWidget(label)
            for pair in self.windows:
                if pair:
                    row.addWidget(pair[i])
        self.cut_label = QtWidgets.QLabel("相干≥")
        self.cut = spin("最低结构相干性（百分比）")
        self.cut.setRange(0, 100)
        self.cut.setValue(30)
        self.cut.setSuffix("%")
        self.cut.setToolTip("低于此结构相干性的倾角留空，避免把杂乱区域误读为连续同相轴。")
        d.memory.watch("diagnostic/dip/cut", self.cut)
        self.cut.valueChanged.connect(self._changed)
        row.addWidget(self.cut_label)
        row.addWidget(self.cut)
        self.contrast = MarkedCheckBox("自动色限")
        self.contrast.setChecked(True)
        self.contrast.setToolTip("按当前选区相关性分布调整色限，便于区分接近 1 的数值。关闭后固定为 −1 至 1。")
        d.memory.watch("diagnostic/auto_contrast", self.contrast)
        self.contrast.toggled.connect(self._changed)
        row.addWidget(self.contrast)
        self.jump = button("最大误差")
        self.jump.clicked.connect(self._worst)
        row.addWidget(self.jump)
        self.note = ElidedLabel(tip_if_elided=True)
        self.note.setObjectName("Hint")
        self.stack = QtWidgets.QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.notice = hint()
        self.notice.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.notice)
        self.plot = HeatmapPlot()
        self.plot.vb.invertY(True)
        self.plot.hovered.connect(self._hover)
        self.image = pg.ImageItem(axisOrder="row-major")
        self.plot.addItem(self.image)
        self.bar = pg.ColorBarItem(values=(0, 1), width=11, interactive=False)
        self.bar.axis.setTextPen(style.TEXT_DIM)
        self.bar.axis.setPen(style.LINE_HI)
        self.bar.setImageItem(self.image, insert_in=self.plot.getPlotItem())
        self.stack.addWidget(self.plot)
        self.lines = QtWidgets.QWidget()
        line_box = QtWidgets.QVBoxLayout(self.lines)
        line_box.setContentsMargins(0, 0, 0, 0)
        self.graphs = []
        for color in (style.ACCENT, "#f7ae58"):
            plot = HeatmapPlot()
            plot.setMinimumHeight(86)
            plot.getAxis("left").setWidth(57)
            stroke = plot.plot(pen=pg.mkPen(color, width=1.7), connect="finite")
            marker = pg.InfiniteLine(angle=90, pen=pg.mkPen(style.TEXT_DIM, width=1, style=Qt.DashLine))
            marker.setAcceptedMouseButtons(Qt.NoButton)
            plot.addItem(marker, ignoreBounds=True)
            plot.scene().sigMouseClicked.connect(lambda ev, p=plot: self._seek(p, ev))
            plot.hovered.connect(self._read_shot)
            line_box.addWidget(plot)
            self.graphs.append((plot, stroke, marker))
        self.graphs[1][0].setXLink(self.graphs[0][0])
        self.stack.addWidget(self.lines)
        self.reading = ElidedLabel(tip_if_elided=True)
        self.reading.setObjectName("ResultValue")
        self.note.setFixedHeight(20)
        layout.addWidget(self.note)
        self.reading.setFixedHeight(ROW_HEIGHT)
        d.bottom.insertWidget(1, self.reading, 1)
        self.reading.hide()
        self._display_key = None
        self._preview_key = self._scale_key = self._curve_key = None
        self.previewing = False

    def restyle(self):
        restyle_colorbar(self.bar)
        self.graphs[0][1].setPen(pg.mkPen(style.ACCENT, width=1.7))
        for _, _, marker in self.graphs:
            marker.setPen(pg.mkPen(style.TEXT_DIM, width=1, style=Qt.DashLine))

    @property
    def kind(self):
        return self.tools.checkedId()

    @property
    def paired(self):
        return self.kind <= SHOTS

    @property
    def metric(self):
        return self.choices[self.kind].currentData()

    @property
    def name(self):
        return "逐炮误差与相关性" if self.kind == SHOTS else self.choices[self.kind].currentText()

    def _window_edit(self, field):
        if field.value() % 2 == 0:
            field.setValue(field.value()+1)
        else:
            self._changed()

    def _changed(self, *_):
        if self._preview_key is not None:
            self.cancel()
        self._labels()
        self.d.schedule()

    def bind(self):
        d, k = self.d, self.kind
        source, target = d.source.currentIndex(), self.target.currentData()
        if target == source:
            target = self.previous
        self.previous = source
        with QtCore.QSignalBlocker(self.target):
            self.target.clear()
            for i, name in enumerate(d.names):
                if i != source:
                    self.target.addItem(style.source_icon(i), name, i)
            self.target.setCurrentIndex(max(0, self.target.findData(target)))
        self.target.setToolTip(self.target.currentText())
        self.sources.setVisible(self.paired)
        self.swap.setEnabled(bool(self.target.count()))
        self.target.setEnabled(bool(self.target.count()))
        for i, box in enumerate(self.choices):
            box.setVisible(i == k)
            for j, field in enumerate(self.windows[i]):
                field.setVisible(i == k and (j == 1 or not d.section.wave))
        self.x_label.setText("炮窗" if d.mode == "recv" else "道窗")
        self.x_label.setVisible(k != SHOTS and not d.section.wave)
        self.t_label.setVisible(k != SHOTS)
        self.cut_label.setVisible(k == DIP)
        self.cut.setVisible(k == DIP)
        self.contrast.setVisible(k == SIMILARITY)
        self.jump.setVisible(k == SHOTS)
        self._labels()

    def _labels(self):
        m, d = self.metric, self.d
        self.choices[self.kind].setToolTip(HELP[m])
        self.note.setText({
            NOISE: "A 为参考信号    ·    噪声 = B − A    ·    单位 dB" if m == "snr" else "参考峰值取 A 选区最大绝对振幅    ·    单位 dB",
            SIMILARITY: "同位置去均值相关    ·    不搜索时移" if m == "pearson" else "结构相似性    ·    动态范围为 A 选区绝对峰值的两倍",
            SHOTS: "各炮使用同一道窗和时间窗    ·    点击曲线定位到该炮",
            COHERENCE: "0 方向杂乱    ·    1 方向一致" if m == "coherence" else "零时差多道叠加    ·    未校正倾角",
            DIP: "向右下为正    ·    索引视倾角，非地层真倾角" if m == "angle" else "向右下为正    ·    每" + ("炮" if d.mode == "recv" else "道") + "的采样点变化量"
        }[self.kind])
        d.info.setText("原始采样    ·    仅共同有效点" if self.paired else "原始采样    ·    空白处无可靠估计")
        d.info.setToolTip(HELP[m])

    def cancel(self):
        self.worker.cancel()
        self.running = None
        self._preview_key = None
        self.token += 1

    def fail(self, text):
        self.cancel()
        self.stack.setCurrentWidget(self.notice)
        self.notice.setText(text)
        self.reading.clear()
        self.jump.setEnabled(False)
        self.d._enable_outputs(False)

    def _progress(self, token, n, total):
        if token == self.token and self.running:
            self.reading.setText(f"正在逐炮计算    {n} / {total}")

    def _inputs(self):
        a, b = self.d.vol, None
        if self.paired:
            target = self.target.currentData()
            if target is None:
                raise ValueError("请在主工作区添加 B 对比数据。\n单份剖面可直接分析相干性与倾角。")
            b = self.d.host.datasets[target].vol
            reason = grid_mismatch(a, b, operation="对比")
            if reason:
                raise ValueError(reason)
        return a, b

    def request(self, position):
        if self.kind == SHOTS:
            return None
        a, b = self._inputs()
        width, length = self.windows[self.kind]
        window = length.value(), (1 if self.d.section.wave else width.value())
        return _MapRequest(a, b, self.d.mode, position, self.d.selection,
                           self.metric, window, self.cut.value()/100.)

    def preview_current(self):
        """ROI and workspace motion share one running and one replaceable frame."""
        if self.kind == SHOTS:
            self.compute()
            return
        try:
            request = self.request(self.d._drawn)
        except ValueError as exc:
            self.fail(str(exc))
            return
        if request.signature != self._preview_key:
            self.cancel()
            self._preview_key = request.signature
        self.running = self._preview_key

        def publish(result):
            if self._preview_key != request.signature:
                return
            # Motion may supersede a position or gate. Never show a frame for
            # another source pair, axis or metric while the new page settles.
            try:
                current = self.request(self.d._drawn)
            except ValueError:
                return
            if current is None or current.signature != request.signature:
                return
            self.publish_preview(request, result)

        self.worker.submit(lambda check: request.run(check, preview=True), publish)

    def publish_preview(self, request, result):
        if isinstance(result, Exception):
            self.fail(str(result))
            return
        if request is None:
            self.compute()
            return
        self._accept_map(request, result, preview=True)

    def _accept_map(self, request, result, *, preview):
        self.values, self.peak = result
        self.window, self.cutoff = request.window, request.cutoff
        self.previewing = preview
        self._show_map(request)

    def compute(self):
        d, k, m = self.d, self.kind, self.metric
        try:
            request = self.request(d._drawn)
            a, b = self._inputs() if request is None else (request.a, request.b)
        except ValueError as exc:
            self.fail(str(exc))
            return
        identity = id(a), id(b), d.mode, m
        if self._display_key != identity:
            self.stack.setCurrentWidget(self.notice)
            self._display_key = identity
        bounds, mode, pos = d.selection, d.mode, d._drawn
        base = self._pair_key(a, b, mode, bounds)
        if k == SHOTS:
            key = base
            if self.cache == key and self.curves is not None:
                self.cancel()
                self._show_curves()
                return
            if self.running == key:
                return
        else:
            key = base, m, pos, request.window, request.cutoff
        self.cancel()
        self.running = key
        token = self.token
        signal = self.progress
        self.jump.setEnabled(False)
        if k == SHOTS or self.stack.currentWidget() is not self.plot:
            self.stack.setCurrentWidget(self.notice)
            self.notice.setText("正在遍历所有炮…" if k == SHOTS else "正在计算…")
        self.reading.setText("正在更新…")
        generation = d.generation

        def work(check):
            if k == SHOTS:
                return shot_curves(a, b, bounds, check, lambda n, total: signal.emit(token, n, total))
            return request.run(check)

        def publish(result):
            self.running = None
            if k == SHOTS:
                idx = self.target.currentData()
                other = d.host.datasets[idx].vol if idx is not None else None
                if self.kind != SHOTS or self._pair_key(d.vol, other, d.mode, d.selection) != key:
                    return
            elif generation != d.generation:
                return
            if isinstance(result, Exception):
                self.fail(str(result) or "计算失败，请缩小选区。")
            elif k == SHOTS:
                self.cache, self.curves = key, result
                self._show_curves()
            else:
                self._accept_map(request, result, preview=False)

        self.worker.submit(work, publish)

    @staticmethod
    def _pair_key(a, b, mode, bounds):
        return (tuple((id(v), v.sampling_key()) for v in (a, b) if v is not None),
                mode, bounds)

    def _map_scale(self, request):
        m, a = request.metric, self.values
        signed = self.kind in (DIP, SIMILARITY)
        scale_key = request.signature, self.contrast.isChecked()
        if self.previewing and self._scale_key == scale_key:
            return  # Do not re-normalize the colors at every preview position.
        self.palette = "bwr" if signed else "viridis"
        if self.kind == NOISE:
            self.levels = (-20., 60.)
        elif self.kind == DIP:
            cap = 90. if m == "angle" else max(.1, float(np.nanpercentile(np.abs(a), 98)))
            self.levels = (-cap, cap)
        elif self.kind == SIMILARITY and self.contrast.isChecked():
            lo, hi = map(float, np.nanpercentile(a, (1., 99.)))
            if lo >= 0:
                self.palette = "viridis"
                self.levels = max(0., min(lo, hi-.001)), max(.001, hi)
            elif hi <= 0:
                self.palette = "viridis"
                self.levels = min(-.001, lo), min(0., max(hi, lo+.001))
            else:
                peak = max(abs(lo), abs(hi), .001)
                self.levels = -peak, peak
        else:
            self.levels = (-1., 1.) if signed else (0., 1.)
        self._scale_key = scale_key
        self.bar.setColorMap(pg.ColorMap(np.linspace(0, 1, 256), render.lut(self.palette)))
        self.bar.setLevels(self.levels)

    def _show_map(self, request):
        d, m, a = self.d, request.metric, self.values
        valid = ~np.isnan(a)
        if not valid.any():
            self.fail("选区内没有可计算的窗口。请检查有效振幅、窗长或相干门限。")
            return
        self.unit = {"snr": "dB", "psnr": "dB", "angle": "°",
                     "slope": "点/炮" if d.mode == "recv" else "点/道"}.get(m, "")
        self._map_scale(request)
        self.display_values = np.clip(a, *self.levels) if self.kind == NOISE else a
        self.image.setImage(self.display_values, autoLevels=False, levels=self.levels)
        x0, x1, t0, t1 = request.bounds
        self.x = np.arange(x0, x1+1)
        self.dt = d.vol.dt*1000 if d._time_known() else 1.
        self.y = np.arange(t0, t1+1)*self.dt
        self.ylabel = "时间 (ms)" if d._time_known() else "采样点"
        self.image.setRect(QtCore.QRectF(x0-.5, self.y[0]-self.dt/2, len(self.x), len(self.y)*self.dt))
        self.plot.axes(d.labels[0], self.ylabel)
        self.plot.bind_grid((d.mode, self.ylabel), self.x, self.y, 1, self.dt)
        self.stack.setCurrentWidget(self.plot)
        if self.previewing:
            d._ready_generation = -1
            d._enable_outputs(False)
            self.plot.clear_cursor()
            axis = "炮" if request.mode == "shot" else "道"
            self.reading.setText(f"预览    ·    {axis} {request.position}")
            return
        mid = float(np.nanpercentile(a, 50, method="nearest"))
        self.summary = f"中位数 {mid:.4g} {self.unit}    ·    有效 {valid.mean():.1%}"
        if self.kind == NOISE:
            self.summary += "    ·    色限 −20 至 60 dB"
        self.plot.clear_cursor()
        self.reading.setText(self.summary)
        d._mark_ready()

    def _hover(self, point):
        if self.values is None or self.running is not None or not self.d.result_current():
            return
        if point is None:
            self.reading.setText(self.summary)
            return
        i = int(np.clip(round((point.y()-self.y[0])/self.dt), 0, len(self.y)-1))
        j = int(np.clip(round(point.x()-self.x[0]), 0, len(self.x)-1))
        self.plot.point(self.x[j], self.y[i])
        value = self.values[i, j]
        text = "—" if np.isnan(value) else f"{value:.5g} {self.unit}"
        self.reading.setText(f"{self.d.labels[0]} {self.x[j]}    ·    采样点 {self.d.selection[2]+i}    ·    {text}")

    @property
    def error_index(self):
        return int(self.metric == "rmse")

    def _show_curves(self):
        self.stack.setCurrentWidget(self.lines)
        self.previewing = False
        key = self.cache, self.error_index
        if self._curve_key == key:
            for _, _, marker in self.graphs:
                marker.setValue(self.d._drawn)
            self._read_shot(None)
            self.d._mark_ready()
            return
        self._curve_key = key
        self.x = np.arange(len(self.curves))
        self.jump.setEnabled(bool(np.isfinite(self.curves[:, self.error_index]).any()))
        for (plot, line, marker), j in zip(self.graphs, (self.error_index, 2)):
            y = self.curves[:, j]
            line.setData(self.x, y, connect="finite", symbol="o" if len(y) <= 60 else None,
                         symbolSize=4, symbolBrush=line.opts["pen"].color(), symbolPen=None)
            marker.setValue(self.d._drawn)
            plot.axes("炮号" if j == 2 else "", ("相对 L2 (%)", "RMSE", "相关系数 r")[j])
            if j == 2:
                valid = y[np.isfinite(y)]
                lo, hi = (float(valid.min()), float(valid.max())) if len(valid) else (-1., 1.)
                pad = max((hi-lo)*.1, .002)
                bottom, top = lo-pad, hi+pad
                self.r_limits = top, bottom
            else:
                bottom, top = 0., float(np.max(y, where=np.isfinite(y), initial=0.)*1.08 or 1.)
            plot.bind_grid((self.cache, j), self.x, [bottom, top], 1., (top-bottom)/100)
        self._read_shot(None)
        self.d._mark_ready()

    def _seek(self, plot, event):
        if (event.button() == Qt.LeftButton and not event.double() and self.d.result_current()
                and plot.vb.sceneBoundingRect().contains(event.scenePos())):
            x = plot.vb.mapSceneToView(event.scenePos()).x()
            self.d.navigation._commit(int(np.clip(round(x), 0, len(self.x)-1)))

    def _worst(self):
        if self.d.result_current():
            self.d.navigation._commit(int(np.nanargmax(self.curves[:, self.error_index])))

    def _read_shot(self, point):
        if self.curves is None or self.kind != SHOTS or self.running is not None:
            return
        i = self.d._drawn if point is None else int(np.clip(round(point.x()), 0, len(self.curves)-1))
        if i is None or not 0 <= i < len(self.curves):
            return
        for plot, _, _ in self.graphs:
            plot.cursors[0].setVisible(point is not None)
            plot.cursors[0].setValue(i)
        rel, rmse, r, n = self.curves[i]
        text = f"炮 {i}    ·    L2 {rel:.4g}%    ·    RMSE {rmse:.4g}    ·    r {r:.5g}    ·    {int(n)} 点"
        self.reading.setText(text.replace("nan%", "—").replace("nan", "—"))
