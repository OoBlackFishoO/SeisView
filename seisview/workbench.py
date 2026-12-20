"""Primary workspace controls, shared by the embedded and floating views."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import style, view2d
from .widgets import ArrayViewDialog, ColormapCombo, MarkedCheckBox, PlayheadTrack, WheelSafeComboBox
from .volume import SeisVolume


class SampleButton(QtWidgets.QPushButton):
    """Show the amplitude relationship before opening either synthetic example."""
    def __init__(self, title, hint, *, compare=False):
        super().__init__()
        self.compare = compare
        self.setObjectName("SampleButton")
        self.setAccessibleName(title)
        self.setAccessibleDescription(hint)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(8, 54, 8, 12)
        column.setSpacing(4)
        for text, name in ((title, "SourceName"), (hint, "Hint")):
            label = QtWidgets.QLabel(text)
            label.setObjectName(name)
            label.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
            column.addWidget(label, 0, QtCore.Qt.AlignCenter)
        self.setMinimumHeight(column.minimumSize().height())
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.translate(self.width() / 2, 29)
        for i in reversed(range(2 if self.compare else 1)):
            p.setPen(QtGui.QPen(QtGui.QColor(style.SCREEN_LINES[i]), 1.5))
            gain = (i+1)*9 if self.compare else 15
            points = [QtCore.QPointF(x, -gain * math.sin(x*.45) * math.exp(-(x/22)**2))
                      for x in range(-49, 50)]
            p.drawPolyline(QtGui.QPolygonF(points))
        p.end()


class RecentShortcuts(QtWidgets.QWidget):
    """Recent variables use the same loader as the full menu, with no disk probes at startup."""
    def __init__(self, host):
        super().__init__()
        self.host = host
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        label = QtWidgets.QLabel("最近打开")
        label.setObjectName("Hint")
        column.addWidget(label, 0, QtCore.Qt.AlignHCenter)
        self.buttons = []
        for i in range(3):
            button = QtWidgets.QPushButton()
            button.setObjectName("Link")
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, n=i: host._open_recent(self.entries[n]))
            column.addWidget(button)
            self.buttons.append(button)

    def refresh(self, entries):
        self.entries = entries[:len(self.buttons)]
        for i, button in enumerate(self.buttons):
            button.setVisible(i < len(self.entries))
            if i < len(self.entries):
                item = self.entries[i]
                text = self.host._recent_text(item, "", button.fontMetrics())
                button.setText(text.replace("&", "&&"))
                button.setToolTip(item.path + (f"\n变量 {item.key}" if item.key else ""))
        self.setVisible(bool(self.entries))


def open_button(host, primary=False):
    button = QtWidgets.QToolButton()
    button.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
    button.setObjectName("OpenStart" if primary else "OpenFile")
    button.setText("打开文件")
    button.setMinimumSize(142 if primary else 98, 34 if primary else 30)
    button.setToolTip("打开文件  ·  Ctrl+O     新建窗口  ·  Ctrl+N")
    button.clicked.connect(host.open_file)
    menu = QtWidgets.QMenu(button)
    menu.addAction("打开文件\\tCtrl+O", host.open_file)
    menu.addAction("新建窗口\\tCtrl+N", lambda: host.new_window())
    button.setMenu(menu)
    return button


def welcome(host):
    page = QtWidgets.QFrame()
    page.setObjectName("Chrome")
    column = QtWidgets.QVBoxLayout(page)
    column.setSpacing(6)
    column.addStretch(4)
    center = QtCore.Qt.AlignHCenter
    for text, name in (("拖入地震数据", "Welcome"),
                       ("NPY、NPZ、MAT、SEG-Y、SU　最多 3 份", "Hint")):
        label = QtWidgets.QLabel(text)
        label.setObjectName(name)
        column.addWidget(label, 0, center)
    column.addSpacing(6)
    column.addWidget(open_button(host, primary=True), 0, center)
    host.recent_shortcuts = RecentShortcuts(host)
    column.addStretch(1)
    column.addWidget(host.recent_shortcuts, 0, center)
    column.addStretch(1)
    label = QtWidgets.QLabel("内置示例")
    label.setObjectName("Hint")
    column.addWidget(label, 0, center)
    examples = QtWidgets.QWidget()
    examples.setMaximumWidth(332)
    row = QtWidgets.QHBoxLayout(examples)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    host.btn_sample = SampleButton("浏览一份数据", "选道与逐炮播放")
    host.btn_sample.setToolTip("载入合成数据，点击剖面选道或播放 24 炮记录")
    host.btn_sample.clicked.connect(host.load_sample)
    host.btn_compare_sample = SampleButton("对比两份数据", "原始振幅与 2 倍增益", compare=True)
    host.btn_compare_sample.setToolTip("并排查看同一份数据放大前后的波形，可点「差值」比较")
    host.btn_compare_sample.clicked.connect(lambda: demo(host))
    row.addWidget(host.btn_sample, 1)
    row.addWidget(host.btn_compare_sample, 1)
    column.addWidget(examples, 0, center)
    column.addStretch(5)
    return page


def demo(host):
    if not host.btn_sample.isEnabled():
        return
    host.load_sample()
    if not host.datasets or host.datasets[0].path:
        return
    # Use the exact same noise realization. The sole difference is the gain.
    base = host.vol
    base.name = "A · 原始振幅"
    host._append_dataset(SeisVolume("B · 2 倍增益", base.data * 2,
                                    dt=base.dt, dx=base.dx, ds=base.ds), "", "B")
    host._apply_layout("ST")
    host.status.setText("B 是 A 的 2 倍。点「差值」查看 B − A，或点剖面比较同一道波形。")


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
        host.playhead.setMinimumWidth(62)
        host.playhead.seek.connect(self.seek)
        self._focus_state = None
        self.setObjectName("Chrome")
        row = QtWidgets.QGridLayout(self)
        row.setContentsMargins(8, 5, 8, 5)
        row.setSpacing(6)
        row.setColumnStretch(3, 1)
        self.navigation = QtWidgets.QWidget()
        seek = QtWidgets.QHBoxLayout(self.navigation)
        seek.setContentsMargins(0, 0, 0, 0)
        seek.setSpacing(5)
        self.wrapped = False
        for btn, tip in [(host.btn_prev, "上一切片"), (host.btn_next, "下一切片")]:
            btn.setToolTip(tip)
            btn.setAccessibleName(tip)
            btn.setFixedWidth(28)
        self.transport = (host.btn_play, host.speed_combo, host.chk_loop,
                          host.slice_slider, host.btn_prev, host.playhead, host.btn_next)
        for i, w in enumerate(self.transport[:3]):
            row.addWidget(w, 0, i)
        for w in self.transport[3:]:
            seek.addWidget(w, 1 if w is host.playhead else 0)
        row.addWidget(self.navigation, 0, 3)
        self.scale = QtWidgets.QLabel()
        self.scale.setObjectName("Status")
        self.scale.setMinimumWidth(0)
        self.scale.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Preferred)
        seek.addWidget(self.scale)
        seek.addStretch(0)
        self.gradient = QtWidgets.QLabel()
        seek.addWidget(self.gradient)
        self.diff = QtWidgets.QPushButton("差值")
        self.diff.clicked.connect(self.compare)
        row.addWidget(self.diff, 0, 4)
        self.bookmarks = QtWidgets.QPushButton("书签")
        self.bookmark_menu = QtWidgets.QMenu(self)
        self.bookmarks.setMenu(self.bookmark_menu)
        self.bookmark_menu.aboutToShow.connect(self.menu)
        row.addWidget(self.bookmarks, 0, 5)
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

    def focus_view(self, enabled):
        """Temporarily hide sibling branches without changing the layout model."""
        h = self.host
        if enabled:
            available = h._effective_shown()
            target = next((w for k, w in (("slice", h.slice_holder), ("trace", h.trace_holder),
                                            ("right", h.right_holder)) if available[k]), None)
            if target is None or h._drag or h._left_animating:
                h.btn_focus.setChecked(False)
                return
            h._stop_all_size_anims()
            h._stop_layout_anim()
            hidden = [h.left_wrap, h.capsule]
            splits = [(h.body_split, h.body_split.sizes())]
            while isinstance(target.parentWidget(), QtWidgets.QSplitter):
                sp = target.parentWidget()
                splits.append((sp, sp.sizes()))
                hidden.extend(sp.widget(i) for i in range(sp.count()) if sp.widget(i) != target)
                target = sp
            hidden = [widget for widget in hidden if not widget.isHidden()]
            self._focus_state = (hidden, splits)
            for widget in hidden:
                widget.hide()
            h.btn_focus.setText("退出专注")
        elif self._focus_state:
            hidden, splits = self._focus_state
            self._focus_state = None
            for widget in hidden:
                widget.show()
            for sp, sizes in splits:
                sp.setSizes(sizes)
            h.btn_focus.setText("专注")
            h._hold_content_min()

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
        name = Path(ds.path).name if ds.path else ds.vol.name
        count = f" 等 {len(h.datasets)} 份数据" if len(h.datasets) > 1 else ""
        h.setWindowTitle(f"{name}{count}")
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

    def show_values(self, trace=False):
        h = self.host
        if not h.datasets:
            return
        h._stop()
        info = h.table.current_info()
        if not trace and info and info.ndim <= 1 and h.src_path:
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

    def _row_metrics(self, outer_width):
        grid = self.layout()
        margins = grid.contentsMargins()
        width = outer_width - margins.left() - margins.right()

        def occupied(items, spacing):
            return sum(w.minimumSizeHint().boundedTo(w.maximumSize()).expandedTo(w.minimumSize()).width()
                       + spacing for w in items if not w.isHidden())

        buttons = occupied((*self.transport[:3], self.diff, self.bookmarks), grid.horizontalSpacing())
        spacing = self.navigation.layout().spacing()
        seek = occupied((self.host.slice_slider, self.host.btn_prev, self.host.btn_next), spacing)
        wrap = bool(seek) and width < buttons + seek + 105
        room = width - seek - (0 if wrap else buttons) - (128 if seek else 0)
        return wrap, room

    def height_at_width(self, width):
        """Predict the height after a layout switch, before the window is resized."""
        wrap, _ = self._row_metrics(width)
        extra = self.navigation.sizeHint().height() + self.layout().verticalSpacing()
        return self.sizeHint().height() + (int(wrap) - int(self.wrapped)) * extra

    def fit_legend(self):
        """Reserve a separate row for navigation when the viewport is narrow."""
        grid = self.layout()
        wrap, room = self._row_metrics(self.contentsRect().width())
        if wrap != self.wrapped:
            self.wrapped = wrap
            grid.removeWidget(self.navigation)
            if wrap:
                grid.addWidget(self.navigation, 1, 0, 1, 6)
            else:
                grid.addWidget(self.navigation, 0, 3)

        spacing = self.navigation.layout().spacing()
        if self.has_gradient:
            room -= self.gradient.sizeHint().width() + spacing
        self.gradient.setVisible(self.has_gradient and room >= 0)
        self.scale.setVisible(room >= self.scale.sizeHint().width() + spacing)

    def compare(self):
        from .quality import compare_faces
        self.host._stop()
        self.flush_seek()
        compare_faces(self.host)

    def menu(self):
        from .quality import bookmark_menu
        bookmark_menu(self.host, self.bookmark_menu, self._marks)
