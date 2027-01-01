"""Read-only comparison of aligned sections in the analysis workspace."""
from __future__ import annotations

import math
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, render, style
from .analysis_controls import ROW_HEIGHT, SourcePicker, swap_button
from .widgets import ActionButton, ElidedLabel, AnalysisComboBox
from .display_pipeline import DisplayPipeline
from .view2d import FitButton
from .volume import SLICE_LABELS, face_shape, shared_clim


def origin_warning(a, b):
    am, bm = a.meta, b.meta
    notes = []
    if am.get("varying_delay") or bm.get("varying_delay"):
        notes.append("道间记录起始时间不统一")
    elif am.get("delay_ms") is not None and bm.get("delay_ms") is not None:
        x, y = am["delay_ms"], bm["delay_ms"]
        if not math.isclose(x, y, abs_tol=1e-6):
            notes.append(f"起始时间不同（A {x:g} ms，B {y:g} ms）")
    x, y = am.get("grid_origin"), bm.get("grid_origin")
    if x is not None and y is not None and not np.allclose(x, y, rtol=0, atol=1e-5):
        notes.append("首道炮点或检波点坐标不同")
    elif am.get("grid_anchors") and bm.get("grid_anchors"):
        anchors = {row[:2]: row[2:] for row in am["grid_anchors"]}
        for row in bm["grid_anchors"]:
            key, coords = row[:2], row[2:]
            if key in anchors and coords != anchors[key]:
                notes.append(f"抽查坐标不同（炮 {key[0]}，道 {key[1]}）")
                break
    x, y = am.get("coordinate_digest"), bm.get("coordinate_digest")
    if x and y and not any("坐标" in s for s in notes):
        if am.get("trace_grid") != bm.get("trace_grid"):
            notes.append("完整道号或缺道分布不同")
        elif x != y:
            notes.append("逐道炮检坐标不同")
    return "，".join(notes)


def mismatch(a, b, *, index_only=False):
    if a.mode != b.mode or a.pos[a.mode] != b.pos[b.mode]:
        return "切面或位置不同，请先同步切片。"
    return grid_mismatch(a.vol, b.vol, index_only=index_only)


def grid_mismatch(a, b, *, operation="相减", index_only=False):
    if a.shape != b.shape:
        return f"网格形状不同。可按索引并排查看，暂不能{operation}。"
    if any(v.meta.get("dt_conflict") and calibration.origins(v)[0] != "manual" for v in (a,b)):
        return "卷头或各道采样间隔有冲突，请核实文件并统一时间采样。"
    for attr, needed, sa, sb in zip(calibration.FIELDS, calibration.relevant(a),
                                    calibration.origins(a), calibration.origins(b)):
        if not needed or (sa in calibration.PENDING and sb in calibration.PENDING):
            continue  # Both axes are indexed. Placeholder values are not grid metadata.
        if sa in calibration.PENDING or sb in calibration.PENDING:
            missing = "A" if sa in calibration.PENDING else "B"
            return (f"{missing} 的 {attr} 仅为参考值，另一个标尺已确认。\n"
                    f"请先核对并统一标尺，再{operation}。")
        left, right = getattr(a, attr), getattr(b, attr)
        if not math.isclose(left, right, rel_tol=1e-9):
            factor, unit = (1000, "ms") if attr == "dt" else (1, "m")
            return (f"{attr} 不同　A {left*factor:g} {unit}　B {right*factor:g} {unit}\n"
                    "若仅标尺填写有误，可统一标尺。\n实际采样不同请先重采样。")
    if any(d.meta.get("geometry_known") is False and not d.meta.get("ordered_traces")
           for d in (a, b)):
        return f"道头不足以确认网格，暂不能{operation}。"
    if a.meta.get("time_known", True) != b.meta.get("time_known", True):
        return f"时间标尺不一致，暂不能{operation}。"
    if a.meta.get("index_coordinates", False) != b.meta.get("index_coordinates", False):
        return f"坐标模式不一致，暂不能{operation}。"
    if not index_only and (warning := origin_warning(a, b)):
        return f"{warning}。请先核对物理位置，暂不能{operation}。"
    return ""


def difference(a, b, *, position=None, index_only=False):
    reason = mismatch(a, b, index_only=index_only)
    if reason:
        raise ValueError(reason)
    if position is None:
        position = a.pos[a.mode]
    x, y = (d.vol.slice_view(d.mode, position) for d in (a, b))
    return x, y, subtract(x, y)


def subtract(x, y):
    with np.errstate(invalid="ignore", over="ignore"):
        delta = np.subtract(y, x, dtype=np.float64)
    delta[~np.isfinite(delta)] = np.nan
    return delta


def _delta_limits(delta, index):
    valid = np.abs(delta[np.isfinite(delta)])
    peak = float(valid.max(initial=0))
    limits = {1: peak}
    if index in (2, 3):
        p99, p95 = np.percentile(valid, (99, 95), overwrite_input=True) if valid.size else (0, 0)
        limits.update({2: float(p99) or peak, 3: float(p95) or peak})
    return limits


def window_stats(delta, bounds):
    return _stats_labels(delta, bounds)[1]


def _stats_labels(delta, bounds):
    (x0, x1), (y0, y1) = bounds
    rows, cols = delta.shape
    x0, y0 = max(0, int(np.floor(x0))), max(0, int(np.floor(y0)))
    x1, y1 = min(cols, int(np.ceil(x1))), min(rows, int(np.ceil(y1)))
    region = delta[y0:y1, x0:x1]
    valid = region[np.isfinite(region)]
    if not valid.size:
        return ("视窗内无有效样本",) * 2
    summary = f"差值 RMS {np.sqrt(np.mean(valid**2)):.6g}    最大绝对差 {np.max(np.abs(valid)):.6g}"
    if not np.any(valid):
        summary += "    ·    有效样点差值全为 0"
    details = f"横轴 {x0}–{x1-1}    纵轴 {y0}–{y1-1}    有效点 {valid.size} / {region.size}    {summary}"
    return summary, details


class DifferenceScale(QtWidgets.QWidget):
    """差值专用色标。拖动和滚轮都按比例改变正负界限。"""

    adjusted = QtCore.Signal(float)
    reset = QtCore.Signal()

    def __init__(self, plot):
        super().__init__()
        self.plot = plot
        self.value = 1.
        self._drag = None
        self.levels = (-1., 1.)
        self.cmap = None
        self.setCursor(QtCore.Qt.SizeVerCursor)
        self.setAccessibleName("差值色标")
        self.setToolTip("拖动或滚动调节对比度，双击复位")
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("−9.99e−108") + 26)
        plot.getViewBox().sigResized.connect(self.update)

    def set_scale(self, cmap, levels):
        if self.cmap != cmap:
            pixels = render.lut(cmap)[::-1].copy()
            self.gradient = QtGui.QImage(pixels.data, 1, len(pixels), 4, QtGui.QImage.Format_RGBA8888).copy()
            self.cmap = cmap
        self.levels = levels
        self.value = (levels[1] - levels[0]) / 2
        self.update()

    def paintEvent(self, event):
        rect = self.plot.getViewBox().sceneBoundingRect()
        top = self.mapFromGlobal(self.plot.viewport().mapToGlobal(rect.topLeft().toPoint())).y()
        height = round(rect.height())
        if height <= 0 or self.cmap is None:
            return
        with QtGui.QPainter(self) as p:
            p.drawImage(QtCore.QRect(1, top, 13, height), self.gradient)
            p.setPen(QtGui.QColor(style.TEXT))
            fm = p.fontMetrics()
            lo, hi = self.levels
            # 接近对称时标出真实零位，偏移较大时保持等距刻度。
            mid = 0. if abs(hi + lo) <= (hi - lo) / 3 else (hi + lo) / 2
            ticks = (hi, (hi+mid)/2, mid, (lo+mid)/2, lo) if height >= 7 * fm.height() else (hi, mid, lo)
            for tick in ticks:
                y = top + round((hi-tick) * (height-1) / (hi-lo))
                p.drawLine(14, y, 18, y)
                p.drawText(22, y + (fm.ascent()-fm.descent())//2, f"{tick:.3g}")

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 40
        if steps:
            self.adjusted.emit(self.value * 2 ** (-max(-20., min(20., steps)) / 6))
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self._drag = (event.position().y(), self.value)

    def mouseMoveEvent(self, event):
        if self._drag and event.buttons() & QtCore.Qt.LeftButton:
            y, value = self._drag
            self.adjusted.emit(value * 2 ** ((event.position().y() - y) / 90))

    def mouseReleaseEvent(self, event):
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        self._drag = None
        if event.button() == QtCore.Qt.LeftButton:
            self.reset.emit()


class DifferencePanel(QtWidgets.QFrame):
    """Compare one pair at a time, with one shared sample window."""

    ready = QtCore.Signal(bool)

    def __init__(self, host, slots, navigation=None, *, indices=None, prepare=False):
        super().__init__()
        self.setObjectName("Panel")
        self.resize(1080, 550)
        self.slots = tuple(slots)
        self.navigation = navigation
        self._state = None
        self.arrays = None
        self.indices = indices or self.slots[:2]
        self.sources = {i: host.datasets[i] for i in slots}
        self.delta = None
        self._grid = None
        self._syncing = False
        self.host = host
        self.timer = QtCore.QTimer(self, singleShot=True, interval=80)
        self.timer.timeout.connect(self._update_stats)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)
        self.controls = QtWidgets.QFrame()
        top = QtWidgets.QHBoxLayout(self.controls)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        top.addStretch()
        layout.addWidget(self.controls)
        self.minuend, self.reference = SourcePicker(), SourcePicker()
        self.selectable = navigation is not None or len(self.slots) > 2
        for box, label in ((self.reference, "A 基准"), (self.minuend, "B 对比")):
            box.setAccessibleName(label)
            for i in self.slots:
                box.addItem(style.source_icon(i), "", i)
        self.minuend.currentIndexChanged.connect(self._choose)
        self.reference.currentIndexChanged.connect(self._choose)
        self.swap = swap_button("交换相减顺序", self._swap)
        self.heading = ElidedLabel(parent=self)
        self.heading.hide()
        field_name = QtWidgets.QLabel("差值色限")
        field_name.setObjectName("Hint")
        top.addWidget(field_name)
        self.preset = AnalysisComboBox()
        self.preset.setAccessibleName("差值色限模式")
        self.preset.addItems(["跟随主视图", "差值自适应", "P99", "P95", "自定义"])
        self.preset.setToolTip("按整幅差值的绝对振幅计算")
        self.preset.currentIndexChanged.connect(self._choose_limit)
        self._manual = None
        self._shown = ""
        top.addWidget(self.preset)
        self.sign = QtWidgets.QLabel("±")
        self.sign.setFixedWidth(self.sign.sizeHint().width())
        top.addWidget(self.sign)
        self.limit = QtWidgets.QLineEdit()
        self.limit.setAccessibleName("差值色限")
        self.limit.setToolTip("输入正数设置对称色限，清空复位")
        self.limit.setClearButtonEnabled(True)
        self.limit.setFixedWidth(max(128, self.limit.fontMetrics().horizontalAdvance("−8.888888e−08")+36))
        self.limit.editingFinished.connect(self._apply_limit)
        self.limit.textChanged.connect(self._limit_changed)
        top.addWidget(self.limit)
        self.preset.activated.connect(self._focus_custom)

        # Keep selectors reachable even if a mismatched grid replaces the plots.
        headers = QtWidgets.QHBoxLayout()
        headers.setSpacing(12)
        headers.addStrut(ROW_HEIGHT)
        layout.addLayout(headers)
        self.pages = QtWidgets.QStackedWidget()
        self.pages.setObjectName("Comparison")
        layout.addWidget(self.pages, 1)
        plots = QtWidgets.QWidget()
        self.pages.addWidget(plots)
        row = QtWidgets.QHBoxLayout(plots)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.views, self.images, self.labels = [], [], []
        self.plots, self.amplitudes = [], []
        for index in range(3):
            col = QtWidgets.QVBoxLayout()
            col.setSpacing(3)
            row.addLayout(col, 1)
            header = QtWidgets.QHBoxLayout()
            header.setSpacing(6)
            headers.addLayout(header, 1)
            label = QtWidgets.QLabel() if index < 2 and self.selectable else ElidedLabel()
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setObjectName("SourceName")
            header.addWidget(label, 1)
            if index < 2:
                box = (self.reference, self.minuend)[index]
                header.addWidget(box, 1)
                box.setVisible(self.selectable)
                if self.selectable:
                    header.setStretch(0, 0)
                if index == 0:
                    header.addWidget(self.swap)
            value = QtWidgets.QLabel()
            value.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            # Empty labels and numbers have different Qt size hints. Reserve
            # the same row on all plots, including the first hover after a seek.
            value.setFixedSize(value.fontMetrics().horizontalAdvance("-8.88888e-108")+6,
                               value.fontMetrics().height()+3)
            value.setAccessibleName("光标位置的振幅")
            header.addWidget(value)
            self.amplitudes.append(value)
            self.labels.append(label)
            plot = pg.PlotWidget(background=style.GL_BG, enableMenu=False)
            col.addWidget(plot, 1)
            self.plots.append(plot)
            plot.hideButtons()
            plot.getPlotItem().layout.setContentsMargins(2, 8, 4, 2)
            plot.scene().sigMouseClicked.connect(self._click)
            plot.scene().sigMouseMoved.connect(lambda p, v=plot.getViewBox(): self._read(v, p))
            for axis in ("left", "bottom"):
                plot.getAxis(axis).setTextPen(style.TEXT_DIM)
                plot.getAxis(axis).setPen(style.LINE_HI)
            vb = plot.getViewBox()
            vb.setMouseMode(pg.ViewBox.PanMode)
            vb.invertY(True)
            vb.disableAutoRange()
            img = pg.ImageItem(axisOrder="row-major")
            plot.addItem(img)
            self.images.append(img)
            self.views.append(vb)
            vb.sigRangeChanged.connect(self._sync_range)

        self.fit_button = FitButton(self.plots[-1], self.reset)
        self.bar = DifferenceScale(self.plots[-1])
        row.addWidget(self.bar)
        headers.addSpacing(self.bar.width()+row.spacing())
        self.bar.adjusted.connect(self._adjust)
        self.bar.reset.connect(lambda: self._choose_limit(0))
        self.repaint_timer = QtCore.QTimer(self, singleShot=True, interval=25)
        self.repaint_timer.timeout.connect(self._paint_delta)

        notice = QtWidgets.QWidget()
        self.pages.addWidget(notice)
        center = QtWidgets.QVBoxLayout(notice)
        center.addStretch()
        self.reason = QtWidgets.QLabel()
        self.reason.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.reason.setWordWrap(True)
        self.reason.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        center.addWidget(self.reason)
        self.align = ActionButton("同步并计算")
        self.align.setObjectName("Primary")
        self.align.setAutoDefault(False)
        self.align.clicked.connect(self._align_pair)
        center.addWidget(self.align, 0, QtCore.Qt.AlignHCenter)
        self.index_button = ActionButton("仍按索引比较")
        self.index_button.setAutoDefault(False)
        self.index_button.setObjectName("Ghost")
        self.index_button.clicked.connect(self._allow_index)
        self.index_button.hide()
        self._accepted_pair = None
        self.origin_note = ""
        center.addWidget(self.index_button, 0, QtCore.Qt.AlignHCenter)
        center.addStretch()

        # The analysis dialog places this row beside Export. Standalone panels
        # retain it below the plots. Only an explicit expansion takes plot space.
        self.footer = QtWidgets.QFrame()
        self.footer.setObjectName("DifferenceFooter")
        self.footer.setStyleSheet("QFrame#DifferenceFooter {background:transparent; border:0;}")
        bottom = QtWidgets.QHBoxLayout(self.footer)
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(12)
        self.summary = QtWidgets.QLabel()
        self.summary.setObjectName("ResultValue")
        self.summary.setToolTip("按当前视窗统计原始差值，忽略非有限值")
        self.detail = ActionButton("统计详情")
        self.detail.setObjectName("Toggle")
        self.detail.setCheckable(True)
        self.detail.setAutoDefault(False)
        bottom.addWidget(self.detail)
        bottom.addWidget(self.summary)
        self.readout = ElidedLabel()
        self.readout.setObjectName("Hint")
        bottom.addWidget(self.readout, 1)
        self.alignment_note = QtWidgets.QLabel("按索引对齐")
        self.alignment_note.setObjectName("Hint")
        self.alignment_note.setToolTip("未核验物理原点、道序和振幅单位")
        bottom.addWidget(self.alignment_note)
        self.details = QtWidgets.QFrame()
        self.details.setObjectName("DifferenceDetails")
        details = QtWidgets.QHBoxLayout(self.details)
        details.setContentsMargins(10, 6, 10, 6)
        self.stats = QtWidgets.QLabel()
        self.stats.setWordWrap(True)
        self.scale = QtWidgets.QLabel()
        self.scale.setObjectName("Hint")
        details.addWidget(self.stats, 1)
        details.addWidget(self.scale)
        layout.addWidget(self.details)
        layout.addWidget(self.footer)
        self.detail.toggled.connect(self._show_stats)
        self._show_stats(False)
        if not prepare:
            self._select()

    def restyle(self):
        for label, value, slot in zip(self.labels, self.amplitudes, self.indices):
            label.setStyleSheet(f"color:{style.SCREEN_LINES[slot]};")
            value.setStyleSheet(f"color:{style.SCREEN_LINES[slot]};")

    def _show_stats(self, expanded):
        self.details.setVisible(expanded)
        self.stats.setVisible(expanded)
        self.summary.setHidden(expanded)
        self.detail.setText("收起详情" if expanded else "统计详情")

    def clear_probe(self):
        self.readout.setText("")
        for value in self.amplitudes:
            value.clear()

    def sync(self, *, entering=False, indices=None):
        if indices and indices != self.indices:
            self.indices = indices
            self._select()
            return
        if self._state != self._signature():
            self._select()
            return
        if self.arrays is None:
            if entering and self.navigation:
                self.navigation.suspend()
            return
        if self.navigation:
            ds = self.sources[self.indices[0]]
            if self.navigation.position(ds, ds.mode) != self.position:
                self._select()
                return
            if entering:
                self.navigation.bind(ds, ds.mode)
        self._sync_colors()

    def _signature(self):
        return tuple((id(d.vol), d.mode, d.pos[d.mode], d.vol.sampling_key(),
                      d.display_name) for d in self.sources.values())

    def _swap(self):
        self.indices = self.indices[::-1]
        self._select()

    def _choose(self):
        i, j = self.reference.currentData(), self.minuend.currentData()
        if i == j:
            self._swap()
            return
        self.indices = i, j
        self._select()

    def _pair_labels(self):
        for box, current in zip((self.reference, self.minuend), self.indices):
            with QtCore.QSignalBlocker(box):
                for row, slot in enumerate(self.slots):
                    ds = self.sources[slot]
                    box.setItemText(row, f"{slot+1} · {ds.display_name}")
                    box.setItemData(row, ds.hint, QtCore.Qt.ToolTipRole)
                box.setCurrentIndex(box.findData(current))
                box.setToolTip(self.sources[current].hint)

    def reorder(self, destination):
        """Relabel the same pair without resetting its view or recalculating B − A."""
        valid = self._state == self._signature() and self.delta is not None
        self.indices = tuple(destination[i] for i in self.indices)
        self.slots = tuple(sorted(destination[i] for i in self.slots))
        self.sources = {i: self.host.datasets[i] for i in self.slots}
        for box in (self.reference, self.minuend):
            with QtCore.QSignalBlocker(box):
                for row, i in enumerate(self.slots):
                    box.setItemData(row, i)
                    box.setItemIcon(row, style.source_icon(i))
        self._state = self._signature() if valid else None
        self._describe_pair()

    def _focus_custom(self, index):
        if index == 4:
            self.limit.setFocus()
            self.limit.selectAll()

    def _limit_changed(self, text):
        if text:
            self.sign.setText("±")
        else:
            # An empty field while typing is not a request to repaint the plot.
            # editingFinished commits a reset if it is still empty on exit.
            if not self.limit.hasFocus():
                self._choose_limit(0)

    def _apply_limit(self):
        text = self.limit.text().strip()
        if self.delta is None or (text == self._shown and not self.limit.isModified()):
            return
        if not text:
            self._choose_limit(0)
            return
        try:
            value = float(text)
            if not self._valid_limit(value):
                raise ValueError
        except ValueError:
            self._choose_limit(0)
            self.readout.setText("色限需要有效正数，已恢复共享色限。")
            return
        self._manual = value
        self._choose_limit(4)

    @staticmethod
    def _valid_limit(value):
        return np.finfo(np.float32).tiny <= value <= float(np.finfo(np.float32).max) / 2

    def _adjust(self, value):
        if self._valid_limit(value):
            self._manual = value
            self._choose_limit(4, dragging=True)

    def _choose_limit(self, index, dragging=False, rgba=None):
        if self.delta is None:
            return
        if index in (2, 3) and index not in self._limits:
            self._limits.update(_delta_limits(self.delta, index))
        if index == 4:
            self._manual = self._manual or self.bar.value
            value = self._manual
        else:
            value = self._limits[index]
        with QtCore.QSignalBlocker(self.preset), QtCore.QSignalBlocker(self.limit):
            self.preset.setCurrentIndex(index)
            levels = self.original_levels if index == 0 or not value else (-value, value)
            if not self._limits[1] and index != 4:
                value = max(map(abs, self.original_levels)) or 1.
                levels = -value, value
            value = value or self.peak
            lo, hi = levels
            symmetric = lo == -hi
            self.sign.setText("±" if symmetric else "")
            self._shown = f"{value:.8g}" if symmetric else ""
            self.limit.setPlaceholderText(f"{lo:.4g} … {hi:.4g}" if not symmetric else "色限半宽")
            self.limit.setText(self._shown)
        self.bar.set_scale(self.cmap, levels)
        if dragging:
            if not self.repaint_timer.isActive():
                self.repaint_timer.start()
        else:
            self.repaint_timer.stop()
            if rgba is None:
                self._paint_delta()
            else:
                self.images[2].setImage(rgba, autoLevels=False)

    def _paint_delta(self):
        self.images[2].setImage(render.to_rgba(self.delta, self.cmap, self.bar.levels), autoLevels=False)

    def preview(self, position, live):
        """Prepare one aligned frame including its actual color limits and ROI statistics."""
        if self.arrays is None:
            return
        a, b = (self.sources[i] for i in self.indices)
        x, y = (ds.vol.slice_view(ds.mode, position) for ds in (a, b))
        settings = self.host._display_settings()
        shared = self.host._clim
        raw = any(settings.agc_window_for(ds.mode) is not None for ds in self.sources.values())
        index, manual = self.preset.currentIndex(), self._manual
        bounds = self.views[0].viewRange()

        def work(check):
            delta = subtract(x, y)
            check()
            limits = _delta_limits(delta, index)
            base = shared_clim((x, y), "auto") if raw else None
            levels = DisplayPipeline.scale_window(base, settings) if raw else shared
            half = manual if index == 4 else limits.get(index)
            if not limits[1] and index != 4:
                half = max(map(abs, levels)) or 1.
            delta_levels = (-half, half) if half else levels
            images = []
            for data, scale in ((x, levels), (y, levels), (delta, delta_levels)):
                check()
                images.append(render.to_rgba(data, settings.cmap, scale))
            check()
            return delta, limits, base, images, _stats_labels(delta, bounds)

        def publish(frame):
            if isinstance(frame, Exception):
                self.readout.setText("暂无法预览")
                return
            self.timer.stop()
            self.clear_probe()
            self.position = position
            self.delta, self._limits, self._raw_base, images, labels = frame
            self.arrays = x, y, self.delta
            self._colors = None
            if (settings != self.host._display_settings() or shared != self.host._clim or
                    (index, manual) != (self.preset.currentIndex(), self._manual)):
                images = None
            self._sync_colors(images)
            if bounds == self.views[0].viewRange():
                self.summary.setText(labels[0])
                self.stats.setText(labels[1])
            else:
                self._update_stats()

        live.submit(work, publish)

    def _sync_colors(self, images=None):
        """共享主视图的精确上下限。AGC 的显示单位不能用于原始差值。"""
        settings = self.host._display_settings()
        mode = self.sources[self.indices[0]].mode
        raw = any(settings.agc_window_for(ds.mode) is not None for ds in self.sources.values())
        if raw:
            if self._raw_base is None:
                self._raw_base = shared_clim(self.arrays[:2], "auto")
            levels = self.host.pipeline.scale_window(self._raw_base, settings)
        else:
            levels = self.host._clim
        key = settings.cmap, levels, raw
        if self._colors == key:
            return
        self._colors = key
        self.cmap, self.original_levels, _ = key
        lo, hi = levels
        self.peak = self._limits[0] = (hi - lo) / 2
        self.preset.setItemText(0, "原图共享" if raw else "跟随主视图")
        text = f"±{hi:.5g}" if lo == -hi else f"{lo:.5g} … {hi:.5g}"
        label = "原始振幅 · 未用 AGC" if raw else "原图共享"
        self.scale.setText(f"{SLICE_LABELS[mode]} {self.position}    ·    {label} {text}")
        for i, img in enumerate(self.images[:2]):
            rgba = images[i] if images else render.to_rgba(self.arrays[i], self.cmap, levels)
            img.setImage(rgba, autoLevels=False)
        self._choose_limit(self.preset.currentIndex(), rgba=images[2] if images else None)

    def _read(self, view, point):
        if self.arrays is None or not view.sceneBoundingRect().contains(point):
            return
        p = view.mapSceneToView(point)
        x, y = math.floor(p.x()), math.floor(p.y())
        if not (0 <= y < self.delta.shape[0] and 0 <= x < self.delta.shape[1]):
            return
        ds = self.sources[self.indices[0]]
        timing = (f" · {y*ds.vol.dt*1000:g} ms" if ds.mode != "time"
                  and calibration.step(ds.vol, "time") else "")
        self.readout.setText(f"{self.axes[0]}  {x}     {self.axes[1]}  {y}{timing}")
        for item, data in zip(self.amplitudes, self.arrays):
            value = data[y, x]
            item.setText(f"{value:.6g}" if np.isfinite(value) else "—")

    def _allow_index(self):
        self._accepted_pair = tuple(self.sources[i].vol for i in self.indices)
        self._select()

    def _align_pair(self):
        # The first displayed panel is the reference even after swapping.
        i, j = self.indices
        a, b = self.sources[i], self.sources[j]
        host = self.host
        if (max(i, j) >= len(host.datasets) or host.datasets[i] is not a
                or host.datasets[j] is not b or grid_mismatch(a.vol, b.vol, index_only=True)):
            return
        host.tools.flush_seek()
        host._stop()
        b.mode = a.mode
        b.pos[a.mode] = a.pos[a.mode]
        if j == host.active:
            host.mode_ctl.set_value(b.mode)
            host._sync_gated_controls()
        host._refresh_all()
        host._update_face_info()
        self.sync()

    def _describe_pair(self):
        self._pair_labels()
        i, j = self.indices
        a, b = self.sources[i], self.sources[j]
        operation = f"数据 {j+1} − 数据 {i+1}"
        formula = f"{j+1} · {b.display_name}  −  {i+1} · {a.display_name}"
        self.heading.setText(f"A 基准  {i+1} · {a.display_name}     B 对比  {j+1} · {b.display_name}")
        self.restyle()
        for label, slot, role in zip(self.labels, self.indices, ("A 基准", "B 对比")):
            name = self.sources[slot].display_name
            label.setText(role if self.selectable else f"{role}   {slot+1} · {name}")
            label.setToolTip(self.sources[slot].hint)
        self.labels[2].setText(f"B − A    {operation}")
        self.labels[2].setToolTip(formula)
        self.swap.setToolTip("交换相减顺序\n" + formula)

    def _select(self):
        self.timer.stop()
        self.repaint_timer.stop()
        self._describe_pair()
        self.clear_probe()
        self._state = self._signature()
        self.delta = None
        self.arrays = None
        i, j = self.indices
        a, b = self.sources[i], self.sources[j]
        reason = grid_mismatch(a.vol, b.vol, index_only=True)
        self.origin_note = origin_warning(a.vol, b.vol)
        if self._accepted_pair and any(x is not y for x, y in zip(self._accepted_pair, (a.vol, b.vol))):
            self._accepted_pair = None
        if not reason and math.prod(face_shape(a.vol, a.mode)) > 8_000_000:
            reason = "差值图限 800 万点以内，请先裁剪输入数据。"
        different_slice = a.mode != b.mode or a.pos[a.mode] != b.pos[b.mode]
        pending = bool(not reason and not different_slice and self.origin_note and not self._accepted_pair)
        self.index_button.setVisible(pending)
        if pending:
            reason = self.origin_note + "。\n按索引比较会直接相减相同下标的样点，不做时间平移或空间插值。"
        verified = a.vol.meta.get("coordinate_digest") and b.vol.meta.get("coordinate_digest")
        self.alignment_note.setText("仅按索引 · 基准不同" if self.origin_note else
                                    "已核对道头 · 按索引" if verified else "按索引对齐")
        self.alignment_note.setToolTip(self.origin_note or ("已逐道核对炮检坐标和记录时间。请另行确认坐标系与振幅单位。" if
            a.vol.meta.get("coordinate_digest") and b.vol.meta.get("coordinate_digest")
            else "按索引比较，缺少完整的坐标核验依据。"))
        self.align.setVisible(not reason and different_slice)
        self.alignment_note.setVisible(bool(a.path or b.path) and not reason and not different_slice)
        if reason or different_slice:
            self.ready.emit(False)
            self.scale.clear()
            self.detail.setChecked(False)
            self.stats.clear()
            self.summary.clear()
            self.detail.hide()
            for img in self.images:
                img.clear()
            if self.navigation:
                self.navigation.suspend()
            self.preset.setEnabled(False)
            self.limit.setEnabled(False)
            self.pages.setCurrentIndex(1)
            self.fit_button.set_home(None)
            message = reason or (f"切片不同。将数据 {j+1} 切换到数据 {i+1} 的"
                                 f"{SLICE_LABELS[a.mode]} {a.pos[a.mode]}，仅同步本次切片。")
            self.reason.setText(f"数据 {i+1}    {a.display_name}    ·    {SLICE_LABELS[a.mode]} {a.pos[a.mode]}\n"
                                f"数据 {j+1}    {b.display_name}    ·    {SLICE_LABELS[b.mode]} {b.pos[b.mode]}\n\n"
                                + message)
            return

        self.position = self.navigation.bind(a, a.mode) if self.navigation else a.pos[a.mode]
        self.arrays = arrays = difference(a, b, position=self.position, index_only=bool(self._accepted_pair))
        self.delta = arrays[2]
        rows, cols = self.delta.shape
        self._raw_base = self._colors = None
        self._limits = _delta_limits(self.delta, self.preset.currentIndex())
        self.preset.setEnabled(True)
        self.limit.setEnabled(True)
        xlabel, ylabel = {"shot": ("检波点", "时间"), "recv": ("炮点", "时间"),
                          "time": ("检波点", "炮点")}[a.mode]
        self.axes = (xlabel, "采样点" if ylabel == "时间" else ylabel)
        grid = (a.mode, a.vol.shape, a.vol.dt, a.vol.dx, a.vol.ds)
        self.pages.setCurrentIndex(0)
        self.fit_button.set_home(((0, cols), (0, rows)))
        self.detail.show()
        self._syncing = True
        try:
            for plot in self.plots:
                vb = plot.getViewBox()
                plot.setLabel("bottom", xlabel + "索引", color=style.TEXT_DIM)
                timed = a.mode != "time" and calibration.step(a.vol, "time")
                plot.getAxis("left").setScale(a.vol.dt*1000 if timed else 1.)
                plot.setLabel("left", "时间 (ms)" if timed else self.axes[1], color=style.TEXT_DIM)
                vb.setLimits(xMin=0, xMax=cols, yMin=0, yMax=rows, minXRange=1, minYRange=1)
            self._sync_colors()
        finally:
            self._syncing = False
        if grid != self._grid:
            self._grid = grid
            self.reset()
        self.timer.stop()
        self._update_stats()
        self.ready.emit(True)

    def _sync_range(self, source, bounds, *_):
        if self._syncing or self.delta is None:
            return
        self._syncing = True
        try:
            for vb in self.views:
                if vb is not source:
                    vb.setRange(xRange=bounds[0], yRange=bounds[1], padding=0)
        finally:
            self._syncing = False
        self.timer.start()

    def _update_stats(self):
        if self.delta is not None:
            summary, stats = _stats_labels(self.delta, self.views[0].viewRange())
            self.summary.setText(summary)
            self.stats.setText(stats)

    def _click(self, event):
        if event.double() and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.reset()

    def reset(self):
        if self.delta is not None:
            rows, cols = self.delta.shape
            self._sync_range(None, ((0, cols), (0, rows)))
