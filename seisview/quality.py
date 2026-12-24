"""Read-only comparison of aligned sections in the analysis workspace."""
from __future__ import annotations

import math
from itertools import combinations
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import render, style
from .widgets import ElidedLabel, WheelSafeComboBox
from .view2d import FitButton
from .volume import SLICE_LABELS, face_shape, shared_clim


def mismatch(a, b):
    if a.mode != b.mode or a.pos[a.mode] != b.pos[b.mode]:
        return "切面或位置不同，请先同步切片。"
    return grid_mismatch(a.vol, b.vol)


def grid_mismatch(a, b):
    if a.shape != b.shape:
        return "网格形状不同。可按索引并排查看，暂不能相减。"
    for attr in ("dt", "dx", "ds"):
        if getattr(a, attr) != getattr(b, attr):
            return f"{attr} 不同。请核对原数据，必要时先在外部重采样。"
    if any(d.meta.get("geometry_known") is False for d in (a, b)):
        return "道头不足以确认网格，暂不能相减。"
    return ""


def difference(a, b):
    reason = mismatch(a, b)
    if reason:
        raise ValueError(reason)
    x, y = (d.vol.slice_view(d.mode, d.pos[d.mode]) for d in (a, b))
    return x, y, subtract(x, y)


def subtract(x, y):
    with np.errstate(invalid="ignore", over="ignore"):
        delta = np.subtract(y, x, dtype=np.float64)
    delta[~np.isfinite(delta)] = np.nan
    return delta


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


class DifferencePanel(QtWidgets.QWidget):
    """Compare one pair at a time, with one shared sample window."""

    def __init__(self, host, slots):
        super().__init__()
        self.setObjectName("Panel")
        self.resize(1080, 550)
        self.slots = tuple(slots)
        self._state = None
        self.arrays = None
        self.reversed = False
        self.sources = {i: host.datasets[i] for i in slots}
        self.delta = None
        self._grid = None
        self._syncing = False
        self.host = host
        self.timer = QtCore.QTimer(self, singleShot=True, interval=80)
        self.timer.timeout.connect(self._update_stats)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        top = QtWidgets.QHBoxLayout()
        layout.addLayout(top)
        self.pairs = list(combinations(slots, 2))
        self.pair = QtWidgets.QButtonGroup(self)
        for index, (i, j) in enumerate(self.pairs):
            button = QtWidgets.QPushButton(f"{j+1} − {i+1}")
            button.setObjectName("Toggle")
            button.setCheckable(True)
            button.setAutoDefault(False)
            self.pair.addButton(button, index)
            button.setChecked(index == 0)
            top.addWidget(button)
            button.setVisible(len(self.pairs) > 1)
        self.swap = QtWidgets.QPushButton("交换顺序")
        self.swap.setAutoDefault(False)
        self.swap.clicked.connect(self._swap)
        top.addWidget(self.swap)
        self.heading = ElidedLabel(tip_if_elided=True)
        self.heading.setTextFormat(QtCore.Qt.PlainText)
        self.heading.setObjectName("Title")
        top.addWidget(self.heading, 1)
        top.addWidget(QtWidgets.QLabel("差值色限"))
        self.preset = WheelSafeComboBox()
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
        self.limit.setFixedWidth(138)
        self.limit.editingFinished.connect(self._apply_limit)
        self.limit.textChanged.connect(self._limit_changed)
        top.addWidget(self.limit)
        self.preset.activated.connect(self._focus_custom)

        self.pages = QtWidgets.QStackedWidget()
        self.pages.setObjectName("Comparison")
        layout.addWidget(self.pages, 1)
        plots = QtWidgets.QWidget()
        self.pages.addWidget(plots)
        row = QtWidgets.QHBoxLayout(plots)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.views, self.images, self.labels = [], [], []
        self.plots = []
        for _ in range(3):
            col = QtWidgets.QVBoxLayout()
            row.addLayout(col, 1)
            label = ElidedLabel()
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setObjectName("SourceName")
            col.addWidget(label)
            self.labels.append(label)
            plot = pg.PlotWidget(background=style.GL_BG)
            col.addWidget(plot, 1)
            self.plots.append(plot)
            plot.setMenuEnabled(False)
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
        self.align = QtWidgets.QPushButton("同步并计算")
        self.align.setObjectName("Primary")
        self.align.setAutoDefault(False)
        self.align.clicked.connect(self._align_pair)
        center.addWidget(self.align, 0, QtCore.Qt.AlignHCenter)
        center.addStretch()

        self.readout = QtWidgets.QLabel()
        self.readout.setTextFormat(QtCore.Qt.PlainText)
        self.readout.setStyleSheet(f"background:{style.CARD}; border-radius:5px; padding:9px 11px;")
        layout.addWidget(self.readout)
        self.alignment_note = QtWidgets.QLabel("按索引对齐，未核验物理原点、道序和振幅单位。")
        self.alignment_note.setObjectName("Hint")
        layout.addWidget(self.alignment_note)
        bottom = QtWidgets.QHBoxLayout()
        self.stats = QtWidgets.QLabel()
        self.stats.setWordWrap(True)
        self.stats.setToolTip("按当前视窗覆盖的原始采样格统计，忽略非有限值。")
        self.summary = QtWidgets.QLabel()
        self.summary.setToolTip(self.stats.toolTip())
        self.detail = QtWidgets.QPushButton("统计详情")
        self.detail.setCheckable(True)
        self.detail.setAutoDefault(False)
        self.detail.toggled.connect(self.stats.setVisible)
        self.detail.toggled.connect(self.summary.setHidden)
        self.stats.hide()
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(self.stats, 1)
        bottom.addWidget(self.detail)
        self.scale = QtWidgets.QLabel()
        self.scale.setObjectName("Hint")
        bottom.insertWidget(2, self.scale)
        layout.addLayout(bottom)
        self.pair.idToggled.connect(self._pair_toggled)
        self._select()

    def sync(self):
        if self._state != self._signature():
            self._select()
        elif self.arrays is not None:
            self._sync_colors()

    def _signature(self):
        return tuple((id(d.vol), d.mode, d.pos[d.mode], d.vol.dt, d.vol.dx, d.vol.ds,
                      d.vol.meta.get("geometry_known"), d.display_name) for d in self.sources.values())

    def _swap(self):
        self.reversed = not self.reversed
        self._select()

    def _pair_labels(self):
        for k, (i, j) in enumerate(self.pairs):
            if self.reversed:
                i, j = j, i
            btn = self.pair.button(k)
            btn.setText(f"{j+1} − {i+1}")
            btn.setToolTip(f"{self.sources[j].display_name} − {self.sources[i].display_name}")
            btn.setAccessibleName(f"数据 {j+1} 减数据 {i+1}")

    def _focus_custom(self, index):
        if index == 4:
            self.limit.setFocus()
            self.limit.selectAll()

    def _limit_changed(self, text):
        if text:
            self.sign.setText("±")
        else:
            # 允许先删空再输入，焦点离开时补回当前数值。
            editing = self.limit.hasFocus()
            self._choose_limit(0)
            if editing:
                with QtCore.QSignalBlocker(self.limit):
                    self.limit.clear()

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

    def _choose_limit(self, index, dragging=False):
        if self.delta is None:
            return
        if index in (2, 3) and index not in self._limits:
            valid = np.abs(self.delta[np.isfinite(self.delta)])
            if valid.size:
                p99, p95 = np.percentile(valid, (99, 95), overwrite_input=True)
            else:
                p99 = p95 = 0
            self._limits.update({2: float(p99) or self._limits[1], 3: float(p95) or self._limits[1]})
        if index == 4:
            self._manual = self._manual or self.bar.value
            value = self._manual
        else:
            value = self._limits[index]
        with QtCore.QSignalBlocker(self.preset), QtCore.QSignalBlocker(self.limit):
            self.preset.setCurrentIndex(index)
            levels = self.original_levels if index == 0 or not value else (-value, value)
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
            self._paint_delta()

    def _paint_delta(self):
        self.images[2].setImage(render.to_rgba(self.delta, self.cmap, self.bar.levels), autoLevels=False)

    def _sync_colors(self):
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
        a = self.sources[self.indices[0]]
        self.scale.setText(f"{SLICE_LABELS[mode]} {a.pos[mode]}    ·    {label} {text}")
        for img, array in zip(self.images[:2], self.arrays[:2]):
            img.setImage(render.to_rgba(array, self.cmap, levels), autoLevels=False)
        self._choose_limit(self.preset.currentIndex())

    def _read(self, view, point):
        if self.arrays is None or not view.sceneBoundingRect().contains(point):
            return
        p = view.mapSceneToView(point)
        x, y = math.floor(p.x()), math.floor(p.y())
        if not (0 <= y < self.delta.shape[0] and 0 <= x < self.delta.shape[1]):
            return
        a, b, delta = (z[y, x] for z in self.arrays)
        i, j = self.indices
        self.readout.setText(f"{self.axes[0]} {x}    {self.axes[1]} {y}        "
                             f"数据 {i+1}    {a:.6g}        数据 {j+1}    {b:.6g}        "
                             f"差值 ({j+1} − {i+1})    {delta:.6g}")

    def _pair_toggled(self, index, checked):
        if checked:
            self._select()

    def _align_pair(self):
        # The first displayed panel is the reference even after swapping.
        i, j = self.indices
        a, b = self.sources[i], self.sources[j]
        host = self.host
        if (max(i, j) >= len(host.datasets) or host.datasets[i] is not a
                or host.datasets[j] is not b or grid_mismatch(a.vol, b.vol)):
            return
        host._stop()
        host.tools.flush_seek()
        b.mode = a.mode
        b.pos[a.mode] = a.pos[a.mode]
        if j == host.active:
            host.mode_ctl.set_value(b.mode)
            host._sync_gated_controls()
        host._refresh_all()
        host._update_face_info()
        self.sync()

    def _select(self):
        self.timer.stop()
        self.repaint_timer.stop()
        self._pair_labels()
        self._state = self._signature()
        self.delta = None
        self.arrays = None
        self.scale.clear()
        self.readout.hide()
        self.stats.clear()
        self.summary.clear()
        self.detail.hide()
        for img in self.images:
            img.clear()
        i, j = self.pairs[self.pair.checkedId()]
        if self.reversed:
            i, j = j, i
        self.indices = i, j
        a, b = self.sources[i], self.sources[j]
        operation = f"数据 {j+1} − 数据 {i+1}"
        formula = f"{j+1} · {b.display_name}  −  {i+1} · {a.display_name}"
        self.heading.setText(formula)
        reason = grid_mismatch(a.vol, b.vol)
        if not reason and math.prod(face_shape(a.vol, a.mode)) > 8_000_000:
            reason = "差值图限 800 万点以内，请先裁剪输入数据。"
        different_slice = a.mode != b.mode or a.pos[a.mode] != b.pos[b.mode]
        self.align.setVisible(not reason and different_slice)
        self.alignment_note.setVisible(bool(a.path or b.path) and not reason and not different_slice)
        if reason or different_slice:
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

        self.arrays = arrays = difference(a, b)
        self.delta = arrays[2]
        rows, cols = self.delta.shape
        self._raw_base = self._colors = None
        self._limits = {1: float(np.max(np.abs(self.delta[np.isfinite(self.delta)]), initial=0))}
        self.preset.setEnabled(True)
        self.limit.setEnabled(True)
        self.readout.setText("悬停查看同一位置的原始振幅与差值    ·    滚轮缩放，拖动平移，双击复位")
        self.readout.show()
        xlabel, ylabel = {"shot": ("检波点", "时间"), "recv": ("炮点", "时间"),
                          "time": ("检波点", "炮点")}[a.mode]
        self.axes = (xlabel, "采样点" if ylabel == "时间" else ylabel)
        titles = (f"数据 {i+1}    {a.display_name}", f"数据 {j+1}    {b.display_name}",
                  f"差值    {operation}")
        grid = (a.mode, a.pos[a.mode], a.vol.shape, a.vol.dt, a.vol.dx, a.vol.ds)
        self.pages.setCurrentIndex(0)
        self.fit_button.set_home(((0, cols), (0, rows)))
        self.detail.show()
        self._syncing = True
        try:
            for label, name, plot in zip(self.labels, titles, self.plots):
                label.setText(name)
                vb = plot.getViewBox()
                plot.setLabel("bottom", xlabel + "索引", color=style.TEXT_DIM)
                plot.setLabel("left", ylabel + "索引", color=style.TEXT_DIM)
                vb.setLimits(xMin=0, xMax=cols, yMin=0, yMax=rows, minXRange=1, minYRange=1)
            for label, slot in zip(self.labels, self.indices):
                label.setStyleSheet(f"color:{style.SCREEN_LINES[slot]};")
                label.setToolTip(self.sources[slot].hint)
            self._sync_colors()
        finally:
            self._syncing = False
        if grid != self._grid:
            self._grid = grid
            self.reset()
        self.timer.stop()
        self._update_stats()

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
