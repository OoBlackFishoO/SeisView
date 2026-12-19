"""Primary workspace controls, shared by the embedded and floating views."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets

from . import style, view2d
from .widgets import ArrayViewDialog, ColormapCombo, MarkedCheckBox, PlayheadTrack, WheelSafeComboBox
from .volume import SeisVolume


def welcome(host):
    page = QtWidgets.QWidget()
    column = QtWidgets.QVBoxLayout(page)
    column.addStretch(2)
    for text, name in [("拖入地震数据，开始查看", "Welcome"),
                       ("NPY   /   NPZ   /   MAT   /   SEG-Y   /   SU", "Hint"),
                       ("同时拖入两至三份文件，可并排比较剖面与单道波形。", "Status")]:
        label = QtWidgets.QLabel(text)
        label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        label.setObjectName(name)
        column.addWidget(label)
    column.addSpacing(12)
    actions = QtWidgets.QHBoxLayout()
    actions.addStretch()
    host.btn_sample = QtWidgets.QPushButton("载入示例")
    host.btn_sample.setObjectName("Ghost")
    host.btn_sample.setToolTip("24 炮 × 72 检波点 × 700 采样，dt = 0.002 s")
    host.btn_sample.clicked.connect(host.load_sample)
    for label, callback in (("打开数据", host.open_file), ("体验 A/B 对比", lambda: demo(host))):
        button = QtWidgets.QPushButton(label)
        button.setObjectName("Primary" if label == "打开数据" else "Ghost")
        button.clicked.connect(callback)
        actions.addWidget(button)
    actions.addWidget(host.btn_sample)
    actions.addStretch()
    column.addLayout(actions)
    column.addStretch(3)
    return page


def demo(host):
    from .sample import make_volume
    host.load_sample()
    if not host.datasets:
        return
    host.vol.name = "A · 基准"
    host._append_dataset(SeisVolume("B · 双倍增益", make_volume(seed=7, noise=0.02) * 2,
                                    dt=0.002, dx=12.5, ds=25), "", "B")
    host._apply_layout("ST")
    host.status.setText("同一网格的合成数据。点选剖面查看原始振幅，或打开「差值」比较。")


SPEEDS = (("慢速", 150), ("中速", 70), ("快速", 35), ("极快", 16))
_FLAGS = ("chk_sync", "chk_norm", "chk_agc", "chk_loop")
_COMBOS = ("cmap_combo", "clim_combo", "combo_agc", "combo_dec", "speed_combo")
_VALUES = ("spin_manual", "spin_wig", "contrast", "gain")


def display_state(host):
    state = {k: getattr(host, k).isChecked() for k in _FLAGS}
    # 保持旧书签的两个布尔字段，界面用一个互斥选项表示。
    state["chk_wiggle"] = host.wave_mode.value() != "off"
    state["chk_pure"] = host.wave_mode.value() == "pure"
    state.update({k: getattr(host, k).currentData() for k in _COMBOS})
    state.update({k: getattr(host, k).value() for k in _VALUES})
    state["shown"] = [k for k, v in host._content_shown.items() if v]
    state["layout"] = host._layout_preset
    state["order"] = list(host._pair_order)
    return state


def apply_display(host, state):
    for name in _FLAGS + _COMBOS + _VALUES:
        w = getattr(host, name)
        val = state.get(name)
        with QtCore.QSignalBlocker(w):
            if name in _FLAGS and isinstance(val, bool):
                w.setChecked(val)
            elif name in _COMBOS and type(val) in (str, int):
                index = w.findData(val)
                if index >= 0:
                    w.setCurrentIndex(index)
            elif name in _VALUES and type(val) in (int, float) and 0 < val <= 1e9:
                if name in ("contrast", "gain"):
                    w.set_value(int(val))
                else:
                    w.setValue(val)
    if type(state.get("chk_pure")) is bool and type(state.get("chk_wiggle")) is bool:
        host.wave_mode.set_value("pure" if state["chk_pure"] else
                                 "overlay" if state["chk_wiggle"] else "off")
    host._clim_scale = 100 / max(1, host.contrast.value())
    host._sync_gated_controls()
    for k in range(len(host.datasets)):
        host._recompute_base_clim(k)
    shown = state.get("shown")
    if isinstance(shown, list) and shown and all(isinstance(k, str) and k in host._available_panels() for k in shown):
        host._content_shown = {k: k in shown for k in ("slice", "trace", "right")}
        if state.get("layout") in ("B", "A", "BT", "AL"):
            host._layout_preset = state["layout"]
        order = state.get("order")
        if isinstance(order, list) and all(isinstance(k, str) for k in order) and sorted(order) == sorted(host._free_pair()):
            host._pair_order = list(order)
        host._build_work_tree()
        host._relayout_content(animate=False)


class Workbench(QtWidgets.QFrame):
    """Single navigation strip beneath the panel splitter."""
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.sources = {}
        self.persist = False
        self.pending = None
        self.seek_timer = QtCore.QTimer(self, singleShot=True, interval=16)
        self.seek_timer.timeout.connect(self.flush_seek)
        host.btn_play = QtWidgets.QPushButton("播放")
        host.btn_play.setObjectName("Play")
        host.btn_play.clicked.connect(host._toggle_play)
        host.speed_combo = WheelSafeComboBox()
        host.speed_combo.setAccessibleName("播放速度")
        host.speed_combo.setToolTip("播放速度 · 播放中可直接切换")
        for name, interval in SPEEDS:
            host.speed_combo.addItem(name, interval)
        host.speed_combo.setCurrentIndex(1)
        host.speed_combo.setFixedWidth(max(66, host.speed_combo.sizeHint().width()))
        host.speed_combo.currentIndexChanged.connect(host._on_speed)
        host.chk_loop = MarkedCheckBox("循环")
        host.chk_loop.setChecked(True)
        host.chk_loop.setToolTip("播放到最后一片后从头开始")
        host.btn_prev = QtWidgets.QPushButton("‹")
        host.btn_next = QtWidgets.QPushButton("›")
        host.btn_prev.clicked.connect(lambda: host._step(-1))
        host.btn_next.clicked.connect(lambda: host._step(1))
        host.playhead = PlayheadTrack()
        host.playhead.setMinimumWidth(84)
        host.playhead.seek.connect(self.seek)
        self.setObjectName("Panel")
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(10, 5, 10, 5)
        row.setSpacing(8)
        for btn, tip in [(host.btn_prev, "上一切片"), (host.btn_next, "下一切片")]:
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setFixedWidth(34)
        self.transport = (host.btn_play, host.speed_combo, host.chk_loop,
                          host.btn_prev, host.playhead, host.btn_next)
        for w in self.transport:
            row.addWidget(w, 1 if w is host.playhead else 0)
        self.scale = QtWidgets.QLabel()
        self.scale.setObjectName("Status")
        self.scale.setMinimumWidth(0)
        self.scale.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Preferred)
        row.addWidget(self.scale, 0)
        row.addStretch(0)
        self.gradient = QtWidgets.QLabel()
        row.addWidget(self.gradient)
        self.diff = QtWidgets.QPushButton("差值")
        self.diff.clicked.connect(self.compare)
        row.addWidget(self.diff)
        self.bookmarks = QtWidgets.QPushButton("书签")
        self.bookmark_menu = QtWidgets.QMenu(self)
        self.bookmarks.setMenu(self.bookmark_menu)
        self.bookmark_menu.aboutToShow.connect(self.menu)
        row.addWidget(self.bookmarks)
        self._marks = {}
        self._cmap = None
        self.has_gradient = False
        self.source_buttons = []
        for i in range(3):
            button = QtWidgets.QPushButton()
            button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
            button.setMinimumHeight(29)
            button.clicked.connect(lambda _checked=False, k=i: host._on_active_changed(k))
            host.source_rows.addWidget(button)
            self.source_buttons.append(button)

    def seek(self, pos):
        self.host._stop()
        self.pending = pos
        if not self.seek_timer.isActive():
            self.seek_timer.start()

    def flush_seek(self):
        self.seek_timer.stop()
        value, self.pending = self.pending, None
        if value is not None:
            self.host._on_slice_index(value)

    def reset(self):
        self.pending = None
        self.seek_timer.stop()
        self.sources.clear()
        self.host.sources.hide()
        self.host.table.fill([])
        self.hide()
        self.source_visibility()

    def remember_source(self, path, infos):
        live = {d.path for d in self.host.datasets}
        self.sources = {k: v for k, v in self.sources.items() if k in live}
        self.sources[str(path)] = list(infos)
        self.source_visibility()

    def source_visibility(self):
        h = self.host
        multi = len(h.table.infos()) > 1
        h.table.setVisible(multi)
        h.btn_load.setVisible(multi or bool(h.src_path and h.table.infos() and h.table.infos()[0].ndim > 1
                                           and not h.table.infos()[0].roles))
        h.btn_load.setText("载入所选变量" if multi else "重新确认轴序")
        h.btn_values.setVisible(bool(h.datasets))

    def sync_source(self):
        h = self.host
        ds = h.datasets[h.active]
        h.sources.setVisible(len(h.datasets) > 1)
        colors = view2d.screen_line_styles(len(h.datasets))
        for k, button in enumerate(self.source_buttons):
            button.setVisible(k < len(h.datasets))
            if k >= len(h.datasets):
                continue
            v = h.datasets[k].vol
            label = f"{k+1}    {v.name}"
            button.setText(button.fontMetrics().elidedText(label, QtCore.Qt.TextElideMode.ElideMiddle, 196).replace("&", "&&"))
            button.setToolTip(f"{v.name}   ·   {v.dt * 1000:g} ms")
            bg = style.CARD if k == h.active else style.PANEL
            color = colors[k][0]
            border = color if k == h.active else style.LINE
            sheet = (f"QPushButton {{text-align:left; color:{color}; background:{bg};"
                                 f"border:1px solid {border}; padding:4px 9px; border-radius:5px;}}"
                                 f"QPushButton:hover {{background:{style.BTN_HOVER};}}")
            if sheet != button.styleSheet():
                button.setStyleSheet(sheet)
        path = str(ds.path or "")
        if path:
            p = Path(path)
            h.file_label.setText(f"{p.name}   /   {ds.key}")
            h.file_label.setToolTip(path)
            if path in self.sources:
                if h.src_path != path or not h.table.infos():
                    h.table.fill(self.sources[path])
                h.table.select_key(ds.key)
                h.btn_load.setEnabled(True)
            h.src_path = path
        else:
            h.src_path = ""
            h.table.fill([])
            h.btn_load.setEnabled(False)
            h.file_label.setText("示例数据")
            h.file_label.setToolTip(ds.vol.name)
        vol = ds.vol
        h.src_info.setText(vol.meta.get("summary") or
                           f"{vol.ns} 炮 × {vol.nr} 道 × {vol.nt} 采样")
        self.source_visibility()

    def show_values(self):
        h = self.host
        if not h.datasets:
            return
        h._stop()
        info = h.table.current_info()
        if info and info.ndim <= 1 and h.src_path:
            h._show_variable_values(h.src_path, info.key)
            return
        s, r = h.pos["shot"], h.pos["recv"]
        ArrayViewDialog(f"{h.vol.name}   S={s}   R={r}", h.vol.take_trace(s, r), h).exec()

    def sync(self):
        h = self.host
        self.show()
        slots = h.render_slots()
        can_step = h._navigation_count() > 1
        if not can_step and h._timer.isActive():
            h._stop()
        for w in self.transport:
            w.setVisible(bool(slots) or can_step)
            w.setEnabled(can_step)
        lo, hi = h._clim
        text = ("共享 " if len(slots) > 1 else "") + f"{lo:.3g} … {hi:.3g}"
        if h.chk_agc.isChecked() and h.mode != "time":
            text = "AGC  " + text
        self.scale.setText(text if slots else "单道波形")
        cmap = h.cmap_combo.cmap()
        if cmap != self._cmap:
            self._cmap = cmap
            self.gradient.setPixmap(ColormapCombo._gradient_icon(cmap).pixmap(64, 10).scaled(68, 9))
        self.has_gradient = bool(slots)
        if len(slots) >= 2:
            intervals = {(d.vol.dt, d.vol.dx, d.vol.ds) for d in h.datasets}
            if len(intervals) > 1:
                self.scale.setText("标尺不同 · " + text)
        self.scale.setToolTip(self.scale.text())
        self.gradient.setToolTip(self.scale.text())
        self.diff.setVisible(len(slots) >= 2)
        self.fit_legend()
        self.diff.setToolTip("按原始振幅计算两幅剖面之差。三幅剖面时可切换比较对象。")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_legend()

    def fit_legend(self):
        """优先保留可拖动的时间轴，空间紧张时只显示色带。"""
        row = self.layout()
        controls = [w for w in (*self.transport, self.diff, self.bookmarks)
                    if w is not self.host.playhead and not w.isHidden()]
        room = self.contentsRect().width() - row.contentsMargins().left() - row.contentsMargins().right()
        room -= sum(w.minimumSizeHint().boundedTo(w.maximumSize()).expandedTo(w.minimumSize()).width()
                    + row.spacing() for w in controls)
        gradient = self.has_gradient
        available = room - 135  # 为进度条保留拖动空间
        if gradient:
            available -= self.gradient.sizeHint().width() + row.spacing()
        self.gradient.setVisible(gradient and available >= 0)
        self.scale.setVisible(available >= self.scale.sizeHint().width() + row.spacing())

    def compare(self):
        from .quality import compare_faces
        self.host._stop()
        self.flush_seek()
        compare_faces(self.host)

    def menu(self):
        from .quality import bookmark_menu
        bookmark_menu(self.host, self.bookmark_menu, self._marks)
