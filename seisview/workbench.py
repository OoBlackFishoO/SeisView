"""Primary workspace controls, shared by the embedded and floating views."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, icons, style, view2d
from .identity import WelcomeSurface
from .models import MAX_DATASETS
from .recent_files import RecentRow
from .motion import Menu, TabMarker, ToolButton, roll
from .widgets import ActionButton, ArrayViewDialog, ColormapCombo, MarkedCheckBox, PlayheadTrack, WheelSafeComboBox


class SampleButton(ActionButton):
    """Draw the expected trace or travel times for each synthetic example."""
    def __init__(self, title, hint, kind):
        super().__init__()
        self.kind = kind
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
        hover = self._hover.currentValue() if self._hover and not style.reduce_motion else 0.
        p.scale(1.+.14*hover, 1.+.09*hover)
        if self.kind == "velocity":
            for i, (top, rate) in enumerate(((-15., .45), (-4., .36), (6., .29))):
                p.setPen(QtGui.QPen(QtGui.QColor(style.SCREEN_LINES[i]), 1.5))
                points = [QtCore.QPointF(x, top + math.hypot(9, x*rate)-9) for x in range(-45, 46)]
                p.drawPolyline(QtGui.QPolygonF(points))
        elif self.kind == "migration":
            for i, (cx, cy) in enumerate(((-25, -13), (0, -2), (24, -8))):
                ink = QtGui.QColor(style.SCREEN_LINES[i])
                p.setPen(QtGui.QPen(ink, 1.5))
                p.drawEllipse(QtCore.QPointF(cx, cy), 2.6, 2.6)
                path = [QtCore.QPointF(cx+x, cy+math.hypot(5, .72*x))
                        for x in range(-31, 32) if abs(cx+x) < 48]
                p.drawPolyline(QtGui.QPolygonF(path))
        elif self.kind == "shearlet":
            for i, (start, end) in enumerate(((-15, 10), (14, -11), (6, 6))):
                p.setPen(QtGui.QPen(QtGui.QColor(style.SCREEN_LINES[i]), 1.7))
                p.drawLine(-44, start, 44, end)
        else:
            for i in reversed(range(1 if self.kind == "single" else 2)):
                p.setPen(QtGui.QPen(QtGui.QColor(style.SCREEN_LINES[i]), 1.5))
                gain = (i+1)*9 if self.kind == "gain" else 15
                shift = (2*i-1)*9 if self.kind == "delay" else 0
                points = [QtCore.QPointF(x+shift, -gain * math.sin(x*.45) * math.exp(-(x/22)**2))
                          for x in range(-49, 50)]
                p.drawPolyline(QtGui.QPolygonF(points))
        p.end()


class SamplePages(QtWidgets.QWidget):
    """Move only the six small cards. Reversals start at the current offset."""
    def __init__(self, host):
        super().__init__()
        self.setFixedWidth(474)
        self.selected = 0
        self.pages = [QtWidgets.QWidget(self) for _ in range(2)]
        self.motion = QtCore.QVariantAnimation(self)
        self.motion.setStartValue(0.)
        self.motion.setEndValue(1.)
        self.motion.setDuration(style.MOTION["base"])
        self.motion.setEasingCurve(QtCore.QEasingCurve.InOutCubic)
        self.motion.valueChanged.connect(self._place)
        host.btn_sample = SampleButton("浏览一份数据", "选道与逐炮播放", "single")
        host.btn_sample.clicked.connect(host.load_sample)
        host.btn_compare_sample = SampleButton("对比两份数据", "原始振幅与 2 倍增益", "gain")
        host.btn_compare_sample.clicked.connect(lambda: demo(host))
        host.btn_delay_sample = SampleButton("时移示例", "B 比 A 延后 6 ms", "delay")
        host.btn_delay_sample.clicked.connect(lambda: demo(host, delayed=True))
        host.btn_velocity_sample = SampleButton("速度谱拾取", "合成 CMP 与动校正", "velocity")
        host.btn_migration_sample = SampleButton("零偏移距成像", "三个绕射点的聚焦", "migration")
        host.btn_shearlet_sample = SampleButton("剪切波变换", "分离交叉同相轴", "shearlet")
        self.groups = ((host.btn_sample, host.btn_compare_sample, host.btn_delay_sample),
                       (host.btn_velocity_sample, host.btn_migration_sample, host.btn_shearlet_sample))
        for item in self.groups[1]:
            item.clicked.connect(lambda checked=False, key=item.kind: host.open_section_tool(key, sample=True))
        for page, group in zip(self.pages, self.groups):
            page.setObjectName("SamplePage")
            row = QtWidgets.QHBoxLayout(page)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            for card in group:
                row.addWidget(card, 1)
        self.setFixedHeight(max(card.minimumHeight() for group in self.groups for card in group))
        self.select(0)
        self._place(0.)

    def select(self, index):
        self.selected = index
        for i, (page, group) in enumerate(zip(self.pages, self.groups)):
            page.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, i != index)
            for card in group:
                card.setFocusPolicy(QtCore.Qt.StrongFocus if i == index else QtCore.Qt.NoFocus)
        roll(self.motion, bool(index), instant=not self.isVisible())

    def _place(self, amount):
        stride = self.width()+12
        for i, page in enumerate(self.pages):
            x = i*stride-round(stride*amount)
            page.setGeometry(x, 0, self.width(), self.height())
            page.setVisible(abs(x) < self.width())

    def hideEvent(self, event):
        roll(self.motion, bool(self.selected), instant=True)
        super().hideEvent(event)


class RecentShortcuts(QtWidgets.QWidget):
    """Recent variables use the same loader as the full menu, with no disk probes at startup."""
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.entries = []
        self.heading = QtWidgets.QLabel("最近打开", self)
        self.heading.setObjectName("Hint")
        self.heading.setAlignment(QtCore.Qt.AlignCenter)
        self.setMinimumWidth(320)
        self.setMaximumWidth(400)
        self.buttons = [RecentRow(host) for _ in range(3)]
        for button in self.buttons:
            button.setParent(self)
        self.hide()

    def sizeHint(self):
        return QtCore.QSize(400, self.heading.sizeHint().height()+len(self.entries)*(self.buttons[0].height()+5))

    def minimumSizeHint(self):
        return QtCore.QSize(320, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        # Do not let three recent paths push the example buttons off a
        # short screen. The complete history remains in the toolbar menu.
        title = self.heading.sizeHint().height()
        stride = self.buttons[0].height()+5
        count = min(len(self.entries), max(0, (self.height()-title)//stride))
        y = max(0, (self.height()-title-count*stride)//2)
        self.heading.setGeometry(0, y, self.width(), title)
        self.heading.setVisible(count > 0)
        for i, button in enumerate(self.buttons):
            button.setGeometry(0, y+title+5+i*stride, self.width(), stride-5)
            button.setVisible(i < count)

    def refresh(self, entries):
        from .session import recent_groups
        self.entries = [group[0] for group in recent_groups(entries)[:len(self.buttons)]]
        for button, entry in zip(self.buttons, self.entries):
            button.bind(entry, self.entries)
        self.setVisible(bool(self.entries))
        self.updateGeometry()
        self._fit()


def open_button(host, primary=False):
    button = ToolButton()
    button.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
    button.setObjectName("OpenStart" if primary else "OpenFile")
    button.setText("打开文件")
    if primary:
        button.setIcon(QtGui.QIcon(icons.tool("open", 18, style.BG)))
        button.setIconSize(QtCore.QSize(18, 18))
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    button.setMinimumSize(174 if primary else 104, 40 if primary else 30)
    button.setCursor(QtCore.Qt.PointingHandCursor)
    button.setToolTip("打开数据文件  ·  Ctrl+O")
    button.setAccessibleDescription("点击打开文件，右侧箭头展开更多操作")
    button.clicked.connect(host.open_file)
    menu = Menu(button)
    menu.addAction("打开数据文件\tCtrl+O", host.open_file)
    menu.addAction("打开绘图工程…", host.open_figure_project)
    if not primary:
        reload = menu.addAction("重新载入当前数据\tF5", lambda: host.file_refresh.reload())
        menu.aboutToShow.connect(lambda: reload.setVisible(
            bool(host.datasets and host.datasets[host.active].path)))
    menu.addAction("新建窗口\tCtrl+N", lambda: host.new_window())
    button.setMenu(menu)
    button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
    button.customContextMenuRequested.connect(lambda _: menu.popup(button.mapToGlobal(QtCore.QPoint(0, button.height()))))
    return button


def welcome(host):
    page = WelcomeSurface()
    # 只对中间的首页控件做透明度合成，避免高分屏每帧复制整个窗口。
    row_layout = QtWidgets.QHBoxLayout(page)
    row_layout.setContentsMargins(0, 0, 0, 0)
    host.welcome_content = QtWidgets.QWidget()
    host.welcome_content.setMaximumWidth(510)
    row_layout.addWidget(host.welcome_content, 1)
    column = QtWidgets.QVBoxLayout(host.welcome_content)
    column.setSpacing(6)
    column.addStretch(5)
    center = QtCore.Qt.AlignHCenter
    column.addWidget(page.heading, 0, center)
    column.addSpacing(4)
    formats = QtWidgets.QWidget()
    line = QtWidgets.QHBoxLayout(formats)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(5)
    for text in ("NPY", "NPZ", "MAT", "SEG-Y", "SU"):
        badge = QtWidgets.QLabel(text)
        badge.setObjectName("FileFormat")
        line.addWidget(badge)
    formats.setToolTip(f"支持拖入文件，最多同时查看 {MAX_DATASETS} 份数据")
    column.addWidget(formats, 0, center)
    column.addSpacing(14)
    host.btn_start = open_button(host, primary=True)
    host.btn_start.setToolTip(f"打开数据文件  ·  Ctrl+O\n最多同时查看 {MAX_DATASETS} 份数据")
    column.addWidget(host.btn_start, 0, center)
    host.recent_shortcuts = RecentShortcuts(host)
    column.addStretch(1)
    column.addWidget(host.recent_shortcuts, 0, center)
    column.addStretch(1)
    column.addSpacing(6)
    tabs = QtWidgets.QFrame()
    tabs.setObjectName("TaskTabs")
    tabs.setAccessibleName("内置示例")
    row = QtWidgets.QHBoxLayout(tabs)
    row.setContentsMargins(3, 3, 3, 3)
    row.setSpacing(2)
    host.sample_tabs = group = QtWidgets.QButtonGroup(tabs)
    for i, text in enumerate(("浏览与对比", "剖面处理")):
        tab = ActionButton(text)
        tab.setFixedWidth(108)
        tab.setToolTip(f"内置示例 · {text}")
        tab.setCheckable(True)
        tab.setCursor(QtCore.Qt.PointingHandCursor)
        group.addButton(tab, i)
        row.addWidget(tab)
    group.button(0).setChecked(True)
    group.marker = TabMarker(group, pill=True)
    column.addWidget(tabs, 0, center)
    column.addSpacing(1)
    host.sample_pages = SamplePages(host)
    group.idClicked.connect(host.sample_pages.select)
    column.addWidget(host.sample_pages, 0, center)
    column.addStretch(5)
    return page


def demo(host, *, delayed=False):
    from .sample import comparison_volume
    if host.datasets or not host.btn_sample.isEnabled():
        return
    with host.dataset_service.grouped_install():
        host.load_sample()
        if not host.datasets or host.datasets[0].path:
            return
        base = host.vol
        base.name = "A · 原始振幅"
        host._append_dataset(comparison_volume(base, delayed=delayed), "", "B")
        # Start with the labelled baseline before the grouped refresh. Otherwise
        # the last loaded dataset becomes A in spectrum and attribute comparisons.
        host.active = 0
        host._content_shown["right"] = False
        host._align_pair_order("slice")
    if delayed:
        host.status.setText("B 比 A 延后 3 个采样点（6 ms），开头补零。可用「互相关时移」核对。")
    else:
        host.status.setText("B 是 A 的 2 倍。点「分析 → 对比分析 → 差值分析」查看 B − A，或点剖面比较同一道波形。")


SPEEDS = (("慢速", 150), ("中速", 70), ("快速", 35), ("极快", 16))
_FLAGS = ("chk_sync", "chk_probe", "chk_highlight", "chk_common", "chk_norm", "chk_agc", "chk_loop")
_COMBOS = ("cmap_combo", "clim_combo", "combo_agc", "combo_dec", "speed_combo")
_VALUES = ("spin_manual", "spin_wig", "contrast", "gain")


def display_state(host):
    state = {k: getattr(host, k).isChecked() for k in _FLAGS}
    # 保留工作区的两个布尔字段，界面用一个互斥选项表示。
    state["chk_wiggle"] = host.wave_mode.value() != "off"
    state["chk_pure"] = host.wave_mode.value() == "pure"
    state.update({k: getattr(host, k).currentData() for k in _COMBOS})
    state.update({k: getattr(host, k).value() for k in _VALUES})
    shown, preset, order = host.section_grid.preferred_layout()
    state["shown"] = [k for k, v in shown.items() if v]
    state["layout"] = preset
    state["order"] = list(order)
    if host.section_grid.quad:
        state["four_layout"] = host.section_grid.preferences()
    return state


def _apply_fields(host, state, names):
    for name in names:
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


def prepare_display_limits(host, state):
    # Match the worker's saved CLim before the very first dataset installation.
    _apply_fields(host, state, ("clim_combo", "spin_manual"))


def apply_display(host, state, *, relayout=True):
    _apply_fields(host, state, _FLAGS + _COMBOS + _VALUES)
    host.probe.invalidate()
    host._sync_section_highlight()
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
        host.section_grid.apply_saved_layout(state.get("four_layout"))
        if relayout:
            host._relayout_content(animate=False)


class SourceTitle(QtWidgets.QLabel):
    renameRequested = QtCore.Signal()

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self.text():
            self.renameRequested.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class NameEditor(QtWidgets.QLineEdit):
    """An in-place alias edit. Only Return commits it."""
    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != QtCore.Qt.PopupFocusReason:
            self.hide()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.deleteLater()


class SourceButton(QtWidgets.QPushButton):
    """独立的更多操作按钮，点击时不切换数据。"""

    renameRequested = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.single = False
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.setMinimumHeight(30)
        self.full_name = self.source_tip = ""
        self.more = QtWidgets.QToolButton(self)
        self.more.setText("…")
        self.more.setCursor(QtCore.Qt.PointingHandCursor)
        self.more.setFixedSize(26, 22)
        self.more.setFocusPolicy(QtCore.Qt.NoFocus)
        self.more.hide()

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.renameRequested.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def bind(self, number, ds, single=False):
        self.single = single
        self.more.setVisible(single or self.underMouse())
        self.full_name = ds.display_name if single else f"{number}  {ds.display_name}"
        self.more.setAccessibleName(f"管理数据 {number}")
        self.setAccessibleName(self.full_name)
        self.setAccessibleDescription("双击重命名" if single else "拖动排序，双击重命名")
        self.source_tip = ds.hint
        self._elide()

    def _elide(self):
        text = self.fontMetrics().elidedText(self.full_name, QtCore.Qt.ElideMiddle, max(1, self.width()-46))
        self.setText(text.replace("&", "&&"))
        self.setToolTip(self.source_tip or (self.full_name if text != self.full_name else ""))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.more.move(self.width()-31, (self.height()-self.more.height())//2)
        self._elide()

    def enterEvent(self, ev):
        super().enterEvent(ev)
        self.more.show()

    def leaveEvent(self, ev):
        super().leaveEvent(ev)
        self.more.setVisible(self.single)
        QtWidgets.QToolTip.hideText()

    def hideEvent(self, ev):
        self.more.setVisible(self.single)
        super().hideEvent(ev)


class Workbench(QtWidgets.QFrame):
    """Single navigation strip beneath the panel splitter."""
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.sources = {}
        self.persist = False
        self.pending = None
        self.seek_timer = QtCore.QTimer(self, singleShot=True, interval=16)
        self.seek_timer.timeout.connect(self._preview_seek)
        host.btn_play = ActionButton("播放")
        host.btn_play.setObjectName("Play")
        host.btn_play.setIconSize(QtCore.QSize(14, 14))
        host.btn_play.setCursor(QtCore.Qt.PointingHandCursor)
        host.btn_play.setToolTip("播放或暂停  ·  空格")
        host.btn_play.clicked.connect(host._toggle_play)
        host.speed_combo = WheelSafeComboBox()
        host.speed_combo.setAccessibleName("播放速度")
        for name, interval in SPEEDS:
            host.speed_combo.addItem(name, interval)
        host.speed_combo.setCurrentIndex(1)
        host.speed_combo.setFixedWidth(max(66, host.speed_combo.sizeHint().width()))
        host.speed_combo.currentIndexChanged.connect(host._on_speed)
        host.chk_loop = MarkedCheckBox("循环")
        host.chk_loop.setChecked(True)
        host.btn_prev = ActionButton()
        host.btn_next = ActionButton()
        host.btn_prev.clicked.connect(lambda: host._step(-1))
        host.btn_next.clicked.connect(lambda: host._step(1))
        host.playhead = PlayheadTrack()
        host.playhead.setMinimumWidth(62)
        host.playhead.seek.connect(self.seek)
        host.playhead.seekFinished.connect(self.finish_seek)
        host.playhead.stepped.connect(lambda delta: host.playback.step(delta, wrap=False))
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
        for btn, tip, shortcut in [(host.btn_prev, "上一切片", "PgUp"), (host.btn_next, "下一切片", "PgDown")]:
            btn.setAccessibleName(tip)
            btn.setToolTip(f"{tip}  ·  {shortcut}")
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            # Keep transport buttons the height of the slice editor. A 16 px
            # icon plus native button padding silently takes 2 px from the plots.
            btn.setIconSize(QtCore.QSize(14, 14))
            btn.setAutoRepeat(True)
            btn.setFixedWidth(28)
        self.restyle_transport()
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
        self.legend = QtWidgets.QWidget()
        legend = QtWidgets.QHBoxLayout(self.legend)
        legend.setContentsMargins(0, 0, 0, 0)
        legend.setSpacing(seek.spacing())
        legend.addWidget(self.scale)
        self.gradient = QtWidgets.QLabel()
        legend.addWidget(self.gradient)
        seek.addWidget(self.legend)
        self._cmap = None
        self.has_gradient = False
        self.source_buttons = []
        for i in range(MAX_DATASETS):
            button = SourceButton()
            button.installEventFilter(host)
            host._drag_watch[button] = i
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.more.clicked.connect(
                lambda checked=False, k=i, b=button: self.source_menu(k, b, b.more.geometry().bottomLeft()))
            button.clicked.connect(lambda _checked=False, k=i: host._on_active_changed(k) if host.active != k else None)
            button.renameRequested.connect(lambda k=i: self.rename(k))
            button.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            button.customContextMenuRequested.connect(
                lambda pt, k=i, b=button: self.source_menu(k, b, pt))
            host.source_rows.addWidget(button)
            self.source_buttons.append(button)

        self.rename_key = QtGui.QShortcut(QtGui.QKeySequence("F2"), host, lambda: self.rename(host.active))
        self.rename_key.setAutoRepeat(False)
        host.file_label.renameRequested.connect(lambda: self.rename(host.active, host.file_label))
        for widget in (host.file_label, host.dataset_combo):
            widget.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            widget.customContextMenuRequested.connect(
                lambda pt, item=widget: self.source_menu(host.active, item, pt))

    def rename(self, index, parent=None):
        h = self.host
        if not 0 <= index < len(h.datasets) or h._import_busy or h._restoring:
            return
        ds = h.datasets[index]
        if parent is None:
            parent = self.source_buttons[index]
        if not parent.isVisible():
            parent = h.file_label
        if parent.width() < 100:
            parent = self.source_buttons[index] if self.source_buttons[index].isVisible() else h.file_label
        if isinstance(QtWidgets.QApplication.focusWidget(), NameEditor):
            return
        editor = NameEditor(parent)
        editor.setAccessibleName("显示名称")
        editor.setPlaceholderText(ds.auto_name)
        editor.setMaxLength(48)
        editor.setText(ds.display_name)
        editor.setGeometry(parent.rect())
        editor.setStyleSheet("QLineEdit {padding: 0 6px; min-height: 0;}")
        def commit():
            name = editor.text().strip()
            editor.hide()
            if index < len(h.datasets) and h.datasets[index] is ds:
                self.set_alias(index, "" if name == ds.auto_name else name)
        editor.returnPressed.connect(commit)
        editor.show()
        editor.setFocus()
        editor.selectAll()

    def source_menu(self, index, widget, point):
        h = self.host
        if not 0 <= index < len(h.datasets):
            return
        ds = h.datasets[index]
        menu = QtWidgets.QMenu()
        rename = menu.addAction("修改显示名称")
        restore = menu.addAction("恢复自动命名")
        restore.setVisible(bool(ds.alias))
        infos = self.sources.get(str(ds.path))
        if infos is None and ds.path and h.src_path == ds.path:
            infos = h.table.infos()
        info = next((item for item in infos or () if item.key == ds.key), None)
        axes = menu.addAction("重新确认轴序…")
        axes.setVisible(bool(info and 1 < info.ndim <= 3 and not info.roles))
        axes.setEnabled(not (h._import_busy or h._restoring))
        copy = menu.addAction("复制文件路径")
        folder = menu.addAction("打开所在文件夹")
        copy.setVisible(bool(ds.path))
        folder.setVisible(bool(ds.path))
        menu.addSeparator()
        replace = menu.addAction("替换数据…")
        remove = menu.addAction("移除数据" if len(h.datasets) == 1 else "从对比移除")
        chosen = menu.exec(widget.mapToGlobal(point))
        if not chosen or index >= len(h.datasets) or h.datasets[index] is not ds:
            return
        if chosen is rename:
            self.rename(index, widget if widget is h.file_label else None)
        elif chosen is restore:
            self.set_alias(index, "")
        elif chosen is axes:
            previous = h.active
            if previous != index:
                h._on_active_changed(index)
            if not h.load_variable(ds.key) and previous != index:
                h._on_active_changed(previous)
        elif chosen is replace:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                h, "替换 " + ds.display_name, h._dir_hint(),
                "地震数据 (*.sgy *.segy *.su *.npy *.npz *.mat)")
            if path and index < len(h.datasets) and h.datasets[index] is ds:
                previous = h.active
                if previous != index:
                    h._on_active_changed(index)
                if not h._import_paths([path], replace_current=True) and previous != index:
                    h._on_active_changed(previous)
        elif chosen is copy:
            QtWidgets.QApplication.clipboard().setText(ds.path)
        elif chosen is folder:
            directory = str(Path(ds.path).absolute().parent)
            if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(directory)):
                h.status.setText(f"无法打开目录 {directory}")
        elif chosen is remove:
            if len(h.datasets) == 1:
                h.clear_data()
            else:
                h.dataset_service.remove_dataset(index)

    def set_alias(self, index, name):
        h = self.host
        ds = h.datasets[index]
        name = name.strip()[:48]
        if ds.alias != name:
            ds.alias = name
            h._refresh_all()
            h._remember_session()

    def focus_view(self, enabled):
        """Temporarily hide sibling branches without changing the layout model."""
        h = self.host
        if enabled:
            available = h._effective_shown()
            target = next((w for k, w in (("slice", h.slice_holder), ("trace", h.trace_holder),
                                            ("right", h.right_holder)) if available[k]), None)
            if target is None or h._drag or h._left_animating:
                h.focus_action.setChecked(False)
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
        elif self._focus_state:
            hidden, splits = self._focus_state
            self._focus_state = None
            for widget in hidden:
                widget.show()
            for sp, sizes in splits:
                sp.setSizes(sizes)
            h._hold_content_min()

    def seek(self, pos):
        self.host._show_live_workspace()
        if self.host._timer.isActive():
            self.host._stop()
        self.pending = pos
        if not self.seek_timer.isActive():
            self.seek_timer.start()

    def _preview_seek(self):
        value, self.pending = self.pending, None
        if value is not None:
            self.host.playback.request(value)

    def finish_seek(self, pos):
        # Release can land between two coalesced mouse moves.
        self.seek_timer.stop()
        self.pending = None
        self.host.playback.request(pos, final=True)

    def flush_seek(self):
        self.seek_timer.stop()
        value, self.pending = self.pending, None
        if value is not None:
            self.host._on_slice_index(value)
        else:
            self.host.playback.finish_seek()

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
        h.btn_load.setVisible(multi)
        h.btn_variable_compare.setVisible(multi)
        if multi:
            for i, info in enumerate(h.table.infos()):
                slot = h.dataset_service.variable_index(h.src_path, info.key)
                item = h.table.item(i, 0)
                item.setText(f"{slot+1} · {info.key}" if slot is not None else info.key)
                item.setForeground(QtGui.QBrush(QtGui.QColor(style.SCREEN_LINES[slot]))
                                   if slot is not None else QtGui.QBrush())
        self.sync_variable_values()

    def sync_variable_values(self):
        h = self.host
        info = h.table.current_info()
        slot = h.dataset_service.variable_index(h.src_path, info.key) if info and h.src_path else None
        available = bool(info and info.ndim <= 3 and min(info.shape, default=1) > 0)
        full = len(h.datasets) + len(h.recovery.items) >= MAX_DATASETS
        h.btn_load.setEnabled(available and slot is None)
        h.btn_variable_compare.setEnabled(available and slot is None and not full)
        tip = (f"已载入数据 {slot+1}，双击变量可定位。" if slot is not None else
               "已达 4 份，可替换当前数据或在新窗口打开。" if full else
               "双击变量也可追加对比。")
        h.btn_variable_compare.setToolTip(tip)
        h.table.setToolTip(tip)
        h.btn_values.setVisible(bool(h.datasets and h.src_path and info and info.ndim == 1
                                     and info.key != h.datasets[h.active].key))

    def sync_source(self):
        h = self.host
        ds = h.datasets[h.active]
        name = ds.display_name
        count = f" 等 {len(h.datasets)} 份数据" if len(h.datasets) > 1 else ""
        h.setWindowTitle(f"{name}{count}")
        single = len(h.datasets) == 1
        h.sources.show()
        colors = view2d.screen_line_styles(len(h.datasets))
        for k, button in enumerate(self.source_buttons):
            button.setVisible(k < len(h.datasets))
            if k >= len(h.datasets):
                continue
            button.bind(k+1, h.datasets[k], single)
            bg = style.CARD if k == h.active else style.PANEL
            color = colors[k][0]
            border = color if not single and k == h.active else style.LINE
            if single:
                color, bg = style.TEXT, style.PANEL
            sheet = (f"QPushButton {{text-align:left; color:{color}; background:{bg};"
                                 f"border:1px solid {border}; padding:4px 32px 4px 9px; border-radius:5px;}}"
                                 f"QPushButton:hover {{background:{style.BTN_HOVER};}}"
                                 f"QToolButton {{background:transparent; color:{style.TEXT_DIM if single else color}; font-size:16px;"
                                 f"padding:0 0 4px; border:0; border-radius:4px;}}"
                                 f"QToolButton:hover {{background:{style.LINE_HI};}}")
            if sheet != button.styleSheet():
                button.setStyleSheet(sheet)
        path = str(ds.path or "")
        if path and len(h.datasets) > 1 and all(d.path and Path(d.path) == Path(path) for d in h.datasets):
            name = Path(path).name + "  ·  " + str(len(h.datasets)) + " 个变量"
        h.file_label.setText(name)
        h.file_label.setToolTip(ds.hint)
        if path:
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
        vol = ds.vol
        h.src_info.setText(calibration.summary(vol))
        h.src_info.setToolTip(vol.meta.get("summary", ""))
        h._sync_scale_origins()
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
        ArrayViewDialog(f"{h.datasets[h.active].display_name}   S={s}   R={r}", h.vol.take_trace(s, r), h).exec()

    def restyle_transport(self):
        h = self.host
        self._play_icons = {key: QtGui.QIcon(icons.transport(key, 14)) for key in ("play", "pause")}
        self.show_play_state(h.btn_play.text() == "暂停")
        h.btn_prev.setIcon(QtGui.QIcon(icons.transport("prev", 14)))
        h.btn_next.setIcon(QtGui.QIcon(icons.transport("next", 14)))

    def show_play_state(self, playing):
        btn = self.host.btn_play
        btn.setText("暂停" if playing else "播放")
        btn.setIcon(self._play_icons["pause" if playing else "play"])

    def sync(self):
        h = self.host
        self.show()
        slots = h.render_slots()
        can_step = h._navigation_count() > 1
        if not can_step and h._timer.isActive():
            h._stop()
        for w in self.transport:
            w.setVisible(can_step)
            w.setEnabled(can_step)
        lo, hi = h._clim
        limits = f"±{hi:.3g}" if -lo == hi and hi > 0 else f"{lo:.3g} … {hi:.3g}"
        text = ("共享 " if len(slots) > 1 else "") + limits
        if h.chk_agc.isChecked() and h.mode != "time":
            text = "AGC  " + text
        cmap = h.cmap_combo.cmap()
        if cmap != self._cmap:
            self._cmap = cmap
            self.gradient.setPixmap(ColormapCombo._gradient_icon(cmap).pixmap(64, 10).scaled(68, 9))
        self.has_gradient = bool(slots)
        if not slots:
            text = "单道波形"
        elif len(slots) >= 2:
            intervals = {tuple(calibration.step(h.datasets[i].vol, axis)
                               for axis in ("time", "recv", "shot")) for i in slots}
            if len(intervals) > 1:
                text = "标尺不同 · " + text
        if text != self.scale.text():
            # QLabel includes its previous minimum in the next size hint.
            # Drop that constraint before measuring a shorter color range.
            self.scale.setMinimumWidth(0)
            self.scale.setText(text)
            self.gradient.setToolTip(text)
            self.gradient.setAccessibleName("当前色限 " + text)
        self.fit_legend()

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

        buttons = occupied(self.transport[:3], grid.horizontalSpacing())
        spacing = self.navigation.layout().spacing()
        seek = occupied((self.host.slice_slider, self.host.btn_prev, self.host.btn_next), spacing)
        minimum = buttons + seek + (130 if seek else 0)
        wrap = bool(seek) and width < minimum
        room = width - buttons - (0 if wrap else seek + (130 if seek else 0))
        return wrap, room, minimum + margins.left() + margins.right()

    def single_row_width(self):
        return self._row_metrics(self.width())[2]

    def height_at_width(self, width):
        """Predict the height after a layout switch, before the window is resized."""
        wrap, _, _ = self._row_metrics(width)
        extra = self.navigation.sizeHint().height() + self.layout().verticalSpacing()
        return self.sizeHint().height() + (int(wrap) - int(self.wrapped)) * extra

    def fit_legend(self):
        """Reserve a separate row for navigation when the viewport is narrow."""
        grid = self.layout()
        wrap, room, _ = self._row_metrics(self.contentsRect().width())
        if wrap != self.wrapped:
            self.wrapped = wrap
            grid.removeWidget(self.navigation)
            if wrap:
                grid.addWidget(self.navigation, 1, 0, 1, 4)
                grid.addWidget(self.legend, 0, 3, QtCore.Qt.AlignRight)
            else:
                self.navigation.layout().addWidget(self.legend)
                grid.addWidget(self.navigation, 0, 3)
            self.legend.show()

        spacing = self.navigation.layout().spacing()
        if self.has_gradient:
            room -= self.gradient.sizeHint().width() + spacing
        self.gradient.setVisible(self.has_gradient and room >= 0)
        # Reserve a little room for fractional-DPI rounding and fallback glyphs.
        needed = self.scale.sizeHint().width() + 6
        self.scale.setMinimumWidth(needed)
        self.scale.setVisible(room >= needed + spacing)
