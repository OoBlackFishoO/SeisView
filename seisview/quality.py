"""Read-only comparison of aligned faces and local inspection bookmarks."""
from __future__ import annotations

import json
import math
from itertools import combinations
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from . import render, style
from .widgets import ElidedLabel
from .volume import SLICE_LABELS, face_shape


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


class DifferenceDialog(QtWidgets.QDialog):
    """Compare one pair at a time, with one shared sample window."""

    def __init__(self, host, slots):
        super().__init__(host)
        self.setWindowTitle("差值质控 · 原始振幅")
        self.resize(1110, 610)
        self.sources = {i: host.datasets[i] for i in slots}
        self.delta = None
        self._grid = None
        self._syncing = False
        self._confirmed = set()
        self.timer = QtCore.QTimer(self, singleShot=True, interval=80)
        self.timer.timeout.connect(self._update_stats)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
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
            button.setToolTip(f"{self.sources[j].vol.name} − {self.sources[i].vol.name}")
            button.setAccessibleName(f"数据 {j+1} 减数据 {i+1}")
            self.pair.addButton(button, index)
            button.setChecked(index == 0)
            top.addWidget(button)
            button.setVisible(len(self.pairs) > 1)
        self.heading = QtWidgets.QLabel()
        self.heading.setObjectName("Title")
        top.addWidget(self.heading, 1)
        hint = QtWidgets.QLabel("三图联动")
        hint.setToolTip("滚轮缩放，左键拖动平移，双击恢复全图")
        hint.setObjectName("Hint")
        top.addWidget(hint)
        self.restore = QtWidgets.QPushButton("恢复全图")
        self.restore.setToolTip("也可以在图上双击左键恢复全图")
        self.restore.clicked.connect(self.reset)
        top.addWidget(self.restore)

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

        notice = QtWidgets.QWidget()
        self.pages.addWidget(notice)
        center = QtWidgets.QVBoxLayout(notice)
        center.addStretch()
        self.reason = QtWidgets.QLabel()
        self.reason.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.reason.setWordWrap(True)
        self.reason.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        center.addWidget(self.reason)
        self.confirm = QtWidgets.QPushButton("确认对齐并计算")
        self.confirm.setObjectName("Primary")
        self.confirm.setAutoDefault(False)
        self.confirm.clicked.connect(self._confirm)
        center.addWidget(self.confirm, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        center.addStretch()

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
        close = QtWidgets.QPushButton("关闭")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        self.pair.idToggled.connect(self._pair_toggled)
        self._select()

    def _pair_toggled(self, index, checked):
        if checked:
            self._select()

    def _confirm(self):
        self._confirmed.add(self.pair.checkedId())
        self._select()

    def _select(self):
        self.timer.stop()
        self.stats.clear()
        self.summary.clear()
        self.detail.hide()
        self.delta = None
        for img in self.images:
            img.clear()
        i, j = self.pairs[self.pair.checkedId()]
        a, b = self.sources[i], self.sources[j]
        operation = f"数据 {j+1} − 数据 {i+1}"
        self.heading.setText(operation)
        reason = mismatch(a, b)
        if not reason and math.prod(face_shape(a.vol, a.mode)) > 8_000_000:
            reason = "差值图限 800 万点以内，请先裁剪输入数据。"
        pending = (a.path or b.path) and self.pair.checkedId() not in self._confirmed
        if reason or pending:
            self.pages.setCurrentIndex(1)
            self.restore.setEnabled(False)
            self.confirm.setVisible(not reason)
            self.reason.setText(
                f"数据 {i+1}    {a.vol.name}\n数据 {j+1}    {b.vol.name}\n\n" +
                (reason or "网格大小和间隔一致。请确认原点、道序和振幅单位也一致。"))
            return

        arrays = difference(a, b)
        self.delta = arrays[2]
        rows, cols = self.delta.shape
        peak = max(float(np.max(np.abs(z[np.isfinite(z)]), initial=0)) for z in arrays) or 1
        self.heading.setText(f"{SLICE_LABELS[a.mode]} {a.pos[a.mode]}    /    原始振幅    /    共享色限 ±{peak:.5g}")
        xlabel, ylabel = {"shot": ("检波点", "时间"), "recv": ("炮点", "时间"),
                          "time": ("检波点", "炮点")}[a.mode]
        titles = (f"数据 {i+1}    {a.vol.name}", f"数据 {j+1}    {b.vol.name}",
                  f"差值    {operation}")
        grid = (a.mode, a.pos[a.mode], a.vol.shape, a.vol.dt, a.vol.dx, a.vol.ds)
        self.pages.setCurrentIndex(0)
        self.restore.setEnabled(True)
        self.detail.show()
        self._syncing = True
        try:
            for label, name, plot, img, array in zip(self.labels, titles, self.plots, self.images, arrays):
                label.setText(name)
                label.setToolTip(name)
                vb = plot.getViewBox()
                plot.setLabel("bottom", xlabel + "索引", color=style.TEXT_DIM)
                plot.setLabel("left", ylabel + "索引", color=style.TEXT_DIM)
                vb.setLimits(xMin=0, xMax=cols, yMin=0, yMax=rows, minXRange=1, minYRange=1)
                img.setImage(render.to_rgba(array, "seismic", (-peak, peak)), autoLevels=False)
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


def compare_faces(host):
    slots = host.render_slots()
    if len(slots) < 2:
        return
    dialog = DifferenceDialog(host, slots)
    dialog.exec()
    dialog.deleteLater()


def bookmark_menu(host, menu, memory):
    from .workbench import display_state, apply_display
    menu.clear()
    host._stop()
    host.tools.flush_seek()
    if not host.datasets:
        return
    identity = json.dumps([(d.path, d.key, d.vol.name, d.vol.shape, d.vol.meta.get("file_version"))
                           for d in host.datasets], ensure_ascii=False)
    persistent = host.tools.persist and all(d.path for d in host.datasets)
    if persistent:
        try:
            saved = json.loads(host._settings.value("inspection/bookmarks", "{}", type=str))
            if isinstance(saved, dict):
                memory.update(saved)
        except (ValueError, TypeError):
            pass
    if not isinstance(memory.get(identity), list):
        memory[identity] = []
    marks = memory[identity]
    marks[:] = [m for m in marks if isinstance(m, dict) and isinstance(m.get("name"), str)
                and type(m.get("active")) is int and 0 <= m["active"] < len(host.datasets)
                and m.get("mode") in ("shot", "recv", "time")
                and isinstance(m.get("display"), dict) and isinstance(m.get("views"), dict)
                and isinstance(m.get("positions"), list) and len(m["positions"]) == len(host.datasets)
                and all(isinstance(p, dict) and all(type(p.get(k)) is int for k in SLICE_LABELS)
                        for p in m["positions"])]

    def save():
        if persistent:
            saved = {k: v for k, v in memory.items() if k != identity}
            saved[identity] = marks
            host._settings.setValue("inspection/bookmarks", json.dumps(dict(list(saved.items())[-40:])))

    def add():
        pos = host.pos
        text, ok = QtWidgets.QInputDialog.getText(host, "保存质控书签", "备注",
                   text=f"S{pos['shot']}  R{pos['recv']}  T{pos['time']}")
        if ok and text.strip():
            views = {str(i): host.panels[i].view.getViewBox().viewRange() for i in host.render_slots()}
            marks.insert(0, dict(name=text.strip(), active=host.active, positions=[dict(d.pos) for d in host.datasets],
                                 mode=host.mode, display=display_state(host), views=views))
            del marks[30:]
            save()
            host.status.setText("已保存书签。")

    def restore(mark):
        for d, pos in zip(host.datasets, mark["positions"]):
            d.pos.update(pos)
            d.clamp_pos()
            d.mode = mark["mode"]
        host.active = mark["active"]
        host.mode_ctl.set_value(host.mode)
        apply_display(host, mark["display"])
        host._refresh_all()
        for i in host.render_slots():
            region = mark["views"].get(str(i))
            if region:
                host.panels[i].view.setRange(xRange=region[0], yRange=region[1], padding=0)

    menu.addAction("保存当前位置…" if persistent else "保存当前位置（本次运行）…", add)
    menu.addSeparator()
    for mark in marks:
        menu.addAction(mark["name"], lambda checked=False, m=mark: restore(m))
    if marks:
        remove = menu.addMenu("删除书签")
        def delete(mark):
            marks.remove(mark)
            save()
        for mark in marks:
            remove.addAction(mark["name"], lambda checked=False, m=mark: delete(m))
