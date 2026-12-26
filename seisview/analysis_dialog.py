"""One temporary workspace for spectral, point and regional inspection."""

import sys
if sys.platform == "win32":
    from ctypes.wintypes import MSG

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import analysis as calc, icons, render, tasks, style
from .analysis_navigation import AnalysisNavigation
from .analysis_plots import Section, SpectrumPlot
from .live_analysis import LivePreview, spectrum_work, statistics_work
from .models import MAX_DATASETS
from .quality import DifferencePanel, grid_mismatch
from .volume import display_face
from .widgets import ElidedLabel, MarkedCheckBox, WheelSafeComboBox, WheelSafeSpinBox

Qt = QtCore.Qt
SPECTRUM, MEASURE, REGION, DIFFERENCE = range(4)
AMPLITUDE, TIME_FREQ, FK = range(3)


def _bounded_image(image):
    sr, sc = (max(1, (n+1499)//1500) for n in image.shape)
    return image[::sr, ::sc]


def button(name, role="Ghost"):
    btn = QtWidgets.QPushButton(name)
    btn.setObjectName(role)
    btn.setAutoDefault(False)
    return btn


def segments(layout, names, start=0):
    group = QtWidgets.QButtonGroup(layout)
    for i, name in enumerate(names):
        btn = button(name, "Toggle")
        btn.setCheckable(True)
        group.addButton(btn, i+start)
        btn.setChecked(i == 0)
        layout.addWidget(btn)
    return group


def hint():
    label = QtWidgets.QLabel()
    label.setObjectName("Hint")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def spin(name):
    w = WheelSafeSpinBox()
    w.setAccessibleName(name)
    w.setKeyboardTracking(False)
    w.setMinimumWidth(65)
    return w


def text(val):
    if val is None:
        return "—"
    return val if isinstance(val, str) else f"{val:.6g}"


class SpectrumReadout(QtWidgets.QFrame):
    """Stable columns keep the view still while the pointer moves."""
    def __init__(self):
        super().__init__()
        self.setObjectName("SpectrumReadout")
        self.setStyleSheet(f"QFrame#SpectrumReadout {{background:{style.CARD};border-radius:5px;}}")
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(11, 6, 11, 6)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)
        # Numeric values and Chinese placeholder text can use different fallback
        # fonts. Reserve both lines before the first pointer event.
        self.setFixedHeight(2 * (self.fontMetrics().height() + 3) + 14)
        self.frequency = QtWidgets.QLabel()
        self.frequency.setObjectName("ResultValue")
        self.position = QtWidgets.QLabel()
        grid.addWidget(self.frequency, 0, 0)
        grid.addWidget(self.position, 1, 0)
        grid.setColumnMinimumWidth(0, min(150, self.fontMetrics().horizontalAdvance("频率  1.2345e+04 周/采样")))
        self.metrics = []
        self.metric_labels = [QtWidgets.QLabel() for _ in range(2)]
        for row, label in enumerate(self.metric_labels, 2):
            label.setObjectName("Hint")
            grid.addWidget(label, row, 0)
        self.fields = []
        for col in range(1, MAX_DATASETS + 1):
            title, value = ElidedLabel(), QtWidgets.QLabel()
            title.setTextFormat(Qt.PlainText)
            grid.addWidget(title, 0, col)
            grid.addWidget(value, 1, col)
            self.fields.append((title, value))
            pair = [ElidedLabel(tip_if_elided=True) for _ in range(2)]
            for row, label in enumerate(pair, 2):
                label.setObjectName("Hint")
                grid.addWidget(label, row, col)
            self.metrics.append(pair)
        for label in (self.frequency, self.position, *(v for _, v in self.fields)):
            label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            label.setTextFormat(Qt.PlainText)
        self.key = None

    def bands(self, values, unit):
        for label, name in zip(self.metric_labels, ("主频", "−3 dB 频带")):
            label.setText(f"{name} ({unit})")
            label.setVisible(bool(values))
        for i, (peak, span) in enumerate(self.metrics):
            peak.setVisible(i < len(values))
            span.setVisible(i < len(values))
            if i < len(values):
                band = values[i]
                peak.setText(f"{band[0]:.4g}" if band else "—")
                span.setText(f"{band[1]:.4g}–{band[2]:.4g}" if band else "—")
        rows = 4 if values else 2
        self.setFixedHeight(rows * (self.fontMetrics().height()+3) + 14)

    def bind(self, key, names, indices, axes):
        for col, (title, value) in enumerate(self.fields, 1):
            visible = col <= len(names)
            title.setVisible(visible)
            value.setVisible(visible)
            value.setMinimumWidth(min(88, self.fontMetrics().horizontalAdvance("−1.2345e−108")) if visible else 0)
            self.layout().setColumnStretch(col, int(visible))
            if visible:
                title.setText(names[col-1])
                color = style.SCREEN_LINES[indices[col-1]]
                title.setStyleSheet(f"color:{color};")
                value.setStyleSheet(f"color:{style.TEXT}; font-weight:600;")
        if key != self.key:
            self.key = key
            self.display("光标读数", axes, ("—",)*len(names))

    def display(self, frequency, position, values):
        self.frequency.setText(frequency)
        self.position.setText(position)
        for (_, label), value in zip(self.fields, values):
            label.setText(value)


class AnalysisDialog(QtWidgets.QDialog):
    def __init__(self, host, *, prepare=False):
        super().__init__(host)
        self.host = host
        self.setWindowTitle("分析 · SeisView")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setWindowFlag(Qt.WindowMinimizeButtonHint)
        self.setSizeGripEnabled(True)
        if not hasattr(host, "_analysis_preferences"):
            size, share = QtCore.QSize(), 45
            if host.tools.persist:
                size = host._settings.value("analysis/size", size, type=QtCore.QSize)
                share = host._settings.value("analysis/left_percent", share, type=int)
            host._analysis_preferences = size, max(15, min(85, share))
        self._preferred_size, self._left_percent = host._analysis_preferences
        self._sizing = False
        self._fit_window()
        self.timer = QtCore.QTimer(self, interval=90, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        self._loaded = None
        self._resume_refresh = False
        self.parked = False
        self.live = LivePreview(self)
        self._scrubbing = False
        self.generation = 0
        self._ready_generation = -1
        self.points = []
        self.sources = ()
        self._assembly = self._build_controls()
        if not prepare:
            while not self.prepare_step():
                pass
            self.bind_sources()

    def prepare_step(self):
        """Finish one hidden group per idle turn. Explicit open drains the rest."""
        if self._assembly is not None:
            if next(self._assembly, False):
                return False
            self._assembly = None
            self.ensurePolished()
        return True

    def cancel_preparation(self):
        if self._assembly is not None:
            self._assembly.close()
            self._assembly = None

    def _build_controls(self):
        host = self.host
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(9)
        self.toolbar = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.LeftToRight)
        self.toolbar.setSpacing(16)
        root.addLayout(self.toolbar)
        top = QtWidgets.QHBoxLayout()
        self.toolbar.addLayout(top)
        tabs = self.tabs = QtWidgets.QFrame()
        tabs.setObjectName("TaskTabs")
        tab_row = QtWidgets.QHBoxLayout(tabs)
        tab_row.setContentsMargins(3, 3, 3, 3)
        tab_row.setSpacing(2)
        top.addWidget(tabs)
        self.pages = segments(tab_row, ("频谱分析", "测量与统计", "差值分析"))
        self.diff_tab = self.pages.button(2)
        self.difference = None
        top.addStretch()
        self.source_label = QtWidgets.QLabel()
        self.source_label.setObjectName("Hint")
        top.addWidget(self.source_label)
        self.source = WheelSafeComboBox()
        self.source.setAccessibleName("分析数据")
        self.source.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(12)
        self.source.setMaximumWidth(290)
        top.addWidget(self.source, 1)
        self.single_name = ElidedLabel(tip_if_elided=True)
        self.single_name.setTextFormat(Qt.PlainText)
        self.single_name.setMaximumWidth(290)
        self.single_name.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.addWidget(self.single_name, 1)
        self.cycle = button("切换数据", "CycleSource")
        self.cycle.setAccessibleName("切换数据")
        ink = style.ACCENT
        self.cycle.setIcon(QtGui.QIcon(icons.swap(18, ink)))
        self.cycle.setIconSize(QtCore.QSize(18, 18))
        self.cycle.setCursor(Qt.PointingHandCursor)
        self.cycle.setStyleSheet(f"""
            QPushButton#CycleSource {{background:{style.CARD}; color:{ink}; border:1px solid {ink};
                                     border-radius:5px; padding:6px 12px; font-weight:600;}}
            QPushButton#CycleSource:hover {{background:{style.PANEL};}}
        """)
        self.cycle.setToolTip("同步切换剖面与频谱  ·  Ctrl+Tab")
        top.addWidget(self.cycle)

        yield True
        self.splitter = splitter = QtWidgets.QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.body = QtWidgets.QStackedWidget()
        self.body.addWidget(splitter)
        root.addWidget(self.body, 1)
        left, right = QtWidgets.QFrame(), QtWidgets.QFrame()
        for card in (left, right):
            card.setObjectName("Panel")
        splitter.setHandleWidth(7)
        splitter.addWidget(left)
        splitter.addWidget(right)
        column = QtWidgets.QVBoxLayout(left)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(10)
        head = QtWidgets.QHBoxLayout()
        column.addLayout(head)
        self.heading = QtWidgets.QLabel()
        self.heading.setObjectName("Title")
        head.addWidget(self.heading, 1)
        self.select = button("框选", "Toggle")
        self.select.setCheckable(True)
        head.addWidget(self.select)
        self.reset = button("重置")
        head.addWidget(self.reset)
        yield True
        self.section = Section()
        column.addWidget(self.section, 1)
        yield True
        self.range_bar = QtWidgets.QFrame()
        self.range_bar.setObjectName("ToolStrip")
        line = QtWidgets.QHBoxLayout(self.range_bar)
        line.setContentsMargins(8, 5, 8, 5)
        line.setSpacing(4)
        self.xname, self.yname = QtWidgets.QLabel(), QtWidgets.QLabel()
        self.bounds = [spin(k) for k in ("横轴起点", "横轴终点", "纵轴起点", "纵轴终点")]
        for field in self.bounds:
            field.setMaximumWidth(93)
        self.xdash = QtWidgets.QLabel("–")
        for w in (self.xname, self.bounds[0], self.xdash, self.bounds[1]):
            line.addWidget(w)
        line.addStretch(1)
        line.addSpacing(8)
        for w in (self.yname, self.bounds[2], QtWidgets.QLabel("–"), self.bounds[3]):
            line.addWidget(w)
        column.addWidget(self.range_bar)
        self.instructions = ElidedLabel(tip_if_elided=True)
        self.instructions.setObjectName("Hint")
        self.instructions.setAlignment(Qt.AlignCenter)
        head.setStretch(0, 0)
        head.insertWidget(1, self.instructions, 1)
        self.select.setToolTip("在左图拖动框选，完成后恢复选道")
        self.select.setMinimumWidth(self.select.fontMetrics().horizontalAdvance("框选中") + 26)
        self.reset.setObjectName("Ghost")

        yield True
        results = QtWidgets.QVBoxLayout(right)
        results.setContentsMargins(12, 12, 12, 12)
        results.setSpacing(10)
        options = QtWidgets.QHBoxLayout()
        results.addLayout(options)
        self.kinds = segments(options, ("振幅谱", "时频图", "f-k 谱"))
        self.methods = segments(options, ("两点测量", "区域统计"), start=MEASURE)
        options.addStretch()
        self.scope = WheelSafeComboBox()
        self.scope.setAccessibleName("振幅谱范围")
        self.scope.addItems(["单道", "选区平均"])
        self.length = WheelSafeComboBox()
        self.length.setAccessibleName("时频窗长")
        self.length.addItem("自动窗长", 0)
        for size in (8, 16, 32, 64, 128, 256, 512, 1024):
            self.length.addItem(f"{size} 点窗", size)
        self.db = WheelSafeComboBox()
        self.db.setAccessibleName("动态范围")
        self.db.setToolTip("时频图和 f-k 谱的显示动态范围，峰值为 0 dB")
        for depth in (30, 40, 60, 80, 100):
            self.db.addItem(f"{depth} dB", depth)
        self.db.setCurrentIndex(2)
        self.overlay = MarkedCheckBox("叠加")
        self.overlay.setToolTip("叠加其他数据的振幅谱，当前曲线加粗")
        self.shared = MarkedCheckBox("统一色标")
        self.shared.setToolTip("以全部匹配数据的峰值为 0 dB")
        self.overlay.setChecked(True)
        self.shared.setChecked(True)
        for w in (self.scope, self.length, self.db, self.overlay, self.shared):
            options.addWidget(w)
        yield True
        self.output = QtWidgets.QStackedWidget()
        self.spectrum = SpectrumPlot()
        yield True
        self.table = QtWidgets.QTableWidget()
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setMinimumSectionSize(64)
        self.table.setAlternatingRowColors(True)
        self.message = hint()
        self.message.setAlignment(Qt.AlignCenter)
        for w in (self.spectrum, self.table, self.message):
            self.output.addWidget(w)
        results.addWidget(self.output, 1)
        yield True
        self.readout = SpectrumReadout()
        self.readout.hide()
        self.spectrum.reading.connect(self.readout.display)
        results.addWidget(self.readout)
        self.summary = QtWidgets.QLabel()
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet(f"color:{style.ACCENT};font-size:13px;")
        results.addWidget(self.summary)
        self.detail = hint()
        results.addWidget(self.detail)
        splitter.splitterMoved.connect(self._remember_split)

        yield True
        self.navigation = AnalysisNavigation()
        self.index = self.navigation.index
        self.slice_label = self.navigation.label
        self.playhead = self.navigation.track
        root.addWidget(self.navigation)
        yield True
        bottom = self.bottom = QtWidgets.QHBoxLayout()
        root.addLayout(bottom)
        self.info = hint()
        bottom.addWidget(self.info, 1)
        self.feedback = hint()
        self.feedback.setObjectName("ResultValue")
        self.feedback.setWordWrap(False)
        bottom.addWidget(self.feedback)
        self.feedback_timer = QtCore.QTimer(self, interval=1600, singleShot=True)
        self.feedback_timer.timeout.connect(self.feedback.clear)
        self.action = QtWidgets.QToolButton()
        self.action.setEnabled(False)
        self.action.setText("导出频谱")
        self.action.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.setStyleSheet(f"""
            QToolButton {{background:{style.ACCENT};color:{style.BG};border:none;border-radius:5px;
                          padding:8px 30px 8px 14px;font-weight:600;}}
            QToolButton:hover {{background:{QtGui.QColor(style.ACCENT).lighter(108).name()};}}
            QToolButton:disabled {{background:{style.CARD};color:{style.TEXT_MUTE};}}
            QToolButton::menu-button {{ width:21px;border-left:1px solid {style.BG}; }}
        """)
        self.menu = QtWidgets.QMenu(self.action)
        self.action.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._export_menu)
        bottom.addWidget(self.action)
        close = button("关闭")
        bottom.addWidget(close)
        close.clicked.connect(self.accept)
        self.action.clicked.connect(self.export)
        self.select.toggled.connect(self.selection_mode)
        self.reset.clicked.connect(self.clear_selection)
        self.pages.idClicked.connect(self.configure)
        self.methods.idClicked.connect(self.configure)
        self.kinds.idClicked.connect(self.configure)
        self.scope.currentIndexChanged.connect(self.configure)
        self.overlay.toggled.connect(self.schedule)
        self.shared.toggled.connect(self.schedule)
        self.length.currentIndexChanged.connect(self.schedule)
        self.db.currentIndexChanged.connect(lambda: self.spectrum.bar.setLevels((-self.db.currentData(), 0)))
        self.source.currentIndexChanged.connect(self.source_changed)
        self.cycle.clicked.connect(self.cycle_source)
        self.navigation.changed.connect(self._navigate)
        self.navigation.moving.connect(self._begin_preview)
        self.navigation.preview.connect(self._preview_slice)
        self.navigation.applyRequested.connect(self._apply_position)
        host.chk_sync.toggled.connect(self._sync_scope)
        for i, field in enumerate(self.bounds):
            field.valueChanged.connect(lambda val, k=i: self.edit_bounds(k, val))
        self.section.picked.connect(self.pick)
        self.section.selected.connect(self.select_region)
        self.section.adjusted.connect(self.adjust_region)
        self.section.dragFinished.connect(self._finish_adjustment)

    def bind_sources(self):
        self._stop_preview()
        host = self.host
        self.sources = tuple(id(ds.vol) for ds in host.datasets)
        self._loaded = self._point_key = None
        self._measurements = {}
        self.points = []
        self.navigation.reset()
        self.sync_difference(rebind=True)
        self._spectra = None
        self.readout.key = None
        self.update_names(host.active)
        self.configure()
        # Compute the first spectrum on the next event loop cycle.
        if self.page != DIFFERENCE:
            self.timer.start(0)

    def update_names(self, current):
        self.source_names = [ds.display_name for ds in self.host.datasets]
        self.names, self.short_names = [], []
        with QtCore.QSignalBlocker(self.source):
            self.source.clear()
            for i, ds in enumerate(self.host.datasets):
                name = ds.display_name
                self.source.addItem(style.source_icon(i), f"{i+1}   {name}")
                self.source.setItemData(i, ds.hint, Qt.ToolTipRole)
                self.names.append(f"{i+1} · {name}")
                self.short_names.append(f"{i+1} · {self.fontMetrics().elidedText(name, Qt.ElideMiddle, 125)}")
            self.source.setCurrentIndex(current)
            self.source.setToolTip(self.source.currentData(Qt.ToolTipRole) or "")

    def nativeEvent(self, event_type, message):
        # 在 Windows 创建最小化标题栏之前拦截标题栏按钮和系统菜单。
        if sys.platform == "win32" and bytes(event_type) == b"windows_generic_MSG":
            msg = MSG.from_address(int(message))
            if (msg.message == 0x0112 and msg.wParam & 0xfff0 == 0xf020
                    and getattr(self, "sources", ())):  # WM_SYSCOMMAND / SC_MINIMIZE
                self.park()
                return True, 0
        return super().nativeEvent(event_type, message)

    def park(self):
        """收纳到主窗口。保留选区、测量、独立切片和缩放。"""
        if self.parked:
            return
        self.parked = True
        self._resume_refresh = self.timer.isActive() or self._scrubbing
        self._stop_preview()
        self.timer.stop()
        if self.page == DIFFERENCE:
            label = self.diff_tab.text()
        else:
            group = self.kinds if self.page == SPECTRUM else self.methods
            label = group.checkedButton().text() + " · " + self.source.currentText()
        if not self.navigation.isHidden():
            label += f" · {self.slice_label.text()} {self.index.value()}"
        self.host.set_analysis_parked(label)
        if self.isMinimized():
            # showMinimized() 会在状态变化通知之后再次 show，等它完成再隐藏。
            QtCore.QTimer.singleShot(0, self._hide_parked)
        else:
            self._hide_parked()

    def _hide_parked(self):
        if self.parked:
            self.hide()
            self.host.activateWindow()

    def _resume_parked(self):
        self.parked = False
        self.host.set_analysis_parked()
        if self.sources != tuple(id(ds.vol) for ds in self.host.datasets):
            self.bind_sources()
        else:
            if self.source_names != [ds.display_name for ds in self.host.datasets]:
                self.update_names(self.source.currentIndex())
                self.configure()
            if self._resume_refresh:
                self.configure()
                if self.page != DIFFERENCE:
                    self.timer.start(0)
            else:
                self.sync_display()
        self._resume_refresh = False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() != QtCore.QEvent.WindowStateChange or not getattr(self, "sources", ()):
            return
        if self.isMinimized():
            self.park()
        elif self.parked and self.isVisible() and event.oldState() & Qt.WindowMinimized:
            self._resume_parked()

    def _fit_window(self):
        """所有分析页共用一个窗口尺寸。只在打开窗口时适配屏幕。"""
        if self.isMaximized() or self.isFullScreen() or self.isMinimized():
            return
        available = self.host.screen().availableGeometry()
        limit = available.size() - QtCore.QSize(40, 65)
        # 各页共用下限，避免 Qt 根据某一瞬间同时可见的控件改动外框。
        # 频谱读数从第 3 份数据起每列多占约 100 像素（含列间距）。
        minimum = QtCore.QSize(max(900, 680 + 100*len(self.host.datasets)), 540)
        preferred = self._preferred_size
        if preferred.isEmpty():
            preferred = QtCore.QSize(1140, 700)
        self._sizing = True
        try:
            self.setMinimumSize(minimum.boundedTo(limit))
            self.resize(preferred.boundedTo(limit))
            if self.isVisible():
                frame = self.frameGeometry()
                self.move(max(available.left(), min(frame.x(), available.right()-frame.width()+1)),
                          max(available.top(), min(frame.y(), available.bottom()-frame.height()+1)))
        finally:
            self._sizing = False

    def showEvent(self, event):
        super().showEvent(event)
        if self.parked and not self.isMinimized():
            self._resume_parked()
            return
        # Hidden toolbar controls can temporarily inflate Qt's minimum size.
        # Re-evaluate after their visibility and fonts have been resolved.
        self.layout().invalidate()
        self.layout().activate()
        self._fit_window()
        self.splitter.setSizes([self._left_percent*10, (100-self._left_percent)*10])

    def _remember_split(self, *_):
        sizes = self.splitter.sizes()
        if sum(sizes):
            self._left_percent = round(100*sizes[0]/sum(sizes))

    def done(self, result):
        if self.parked:
            self.host.set_analysis_parked()
        self.parked = self._resume_refresh = False
        self._stop_preview()
        prefs = self._preferred_size, self._left_percent
        if prefs != self.host._analysis_preferences:
            self.host._analysis_preferences = prefs
            if self.host.tools.persist:
                self.host._settings.setValue("analysis/size", self._preferred_size)
                self.host._settings.setValue("analysis/left_percent", self._left_percent)
        self.navigation.reset()
        self.timer.stop()
        super().done(result)

    @property
    def page(self):
        if self.diff_tab.isChecked():
            return DIFFERENCE
        return self.methods.checkedId() if self.pages.checkedId() else SPECTRUM

    @property
    def kind(self):
        return self.kinds.checkedId()

    @property
    def single(self):
        return self.page == SPECTRUM and (self.kind == TIME_FREQ or
                                          (self.kind == AMPLITUDE and not self.scope.currentIndex()))

    def cycle_source(self):
        self.source.setCurrentIndex((self.source.currentIndex()+1) % self.source.count())

    def source_changed(self):
        self.configure()
        if self.page == SPECTRUM:
            # Swap both panels in the same event, without the scrub debounce.
            self.refresh()

    def compatible(self, other):
        return not grid_mismatch(self.vol, other) and (
            self.page != SPECTRUM or
            self.vol.meta.get("time_known", True) == other.meta.get("time_known", True))

    def _sync_scope(self, *_):
        scope = "这两份数据" if self.page == DIFFERENCE else "当前数据"
        if self.host.chk_sync.isChecked():
            scope = "全部数据"
        self.navigation.set_scope(f"（{scope}）" if len(self.host.datasets) > 1 else "")

    def sync_display(self):
        self.sync_difference()
        if self.page != DIFFERENCE and self._loaded is not None:
            ds = self.host.datasets[self.source.currentIndex()]
            if self.navigation.following and self._workspace_position(ds) != self._watch:
                self.configure()
                self.timer.start(90)
            else:
                self._watch = self._workspace_position(ds)
                self.navigation.update_reference(ds.pos[self.mode])
                self._color_section()

    def _workspace_position(self, ds):
        mode = "shot" if self.page == SPECTRUM and ds.mode == "time" else ds.mode
        return self.navigation.key(ds.vol, mode), ds.pos[mode]

    def _navigate(self):
        releasing = self._scrubbing
        self._stop_preview()
        if self.page == DIFFERENCE:
            self._show_difference()
            self.difference.clear_probe()
        elif releasing and self._drawn == self.index.value() and self._ready_generation == self.generation:
            # A complete live frame already uses full-resolution data.
            return
        else:
            self.configure()
            self.timer.start(0 if releasing else 90)

    def _load_slice(self, position):
        if self._drawn == position:
            return
        if self._point_key is not None and self.points:
            self._measurements[self._point_key] = self.points
        self._point_key = self._loaded, position
        self.points = self._measurements.pop(self._point_key, [])
        self._drawn = position
        self.face = self.vol.slice_view(self.mode, position)
        self.section.load(self.face, self.labels)
        self._image_key = self._image = None

    def _begin_preview(self):
        if not self._scrubbing:
            self._scrubbing = True
            self.timer.stop()
            self.feedback_timer.stop()
            self.feedback.clear()
            if self.page == DIFFERENCE:
                self.difference.clear_probe()

    def _stop_preview(self):
        if self._scrubbing:
            self._scrubbing = False
            self.live.cancel()
            self.feedback.clear()

    def _preview_slice(self):
        if not self._scrubbing or self.isMinimized() or not self.sources:
            return
        position = self.index.value()
        if self.page == DIFFERENCE:
            self.difference.preview(position, self.live)
            return

        # Snapshot every GUI setting before handing array views to the worker.
        vol, mode = self.vol, self.mode
        wave = self.section.wave
        settings = self.host._display_settings()
        agc = settings.agc_window_for(mode)
        colors = settings.cmap, self.host._clim
        key = self._loaded, position, agc, settings.decimation
        calculate = None
        if self.page != MEASURE:
            regions, skipped = self._regions_at(position)
            calculate = (statistics_work(regions, self.source.currentIndex())
                         if self.page == REGION else self._spectrum_work(regions))

        def work(check):
            image = rgba = None
            if not wave:
                image = display_face(vol, mode, position, max_side=settings.decimation or 1500,
                                     agc_window=agc)
                image = _bounded_image(image)
                check()
                rgba = render.to_rgba(image, *colors)
            check()
            return image, rgba, calculate(check) if calculate else None

        def publish(frame):
            if isinstance(frame, Exception):
                self.feedback.setText("暂无法预览")
                return
            image, rgba, result = frame
            self._load_slice(position)
            if image is not None:
                self._image, self._image_key, self._colors = image, key, colors
                self.section.color_section(image, *colors, rgba)
                self._color_section()  # Honor workspace palette changes during calculation.
            self._mark_selection()
            self.generation += 1
            self.refresh((regions, skipped, result) if calculate else None)
            # Label the completed frame if the playhead has already moved on.
            self.feedback.setText(f"显示 {position}" if position != self.index.value() else "")

        self.live.submit(work, publish)

    def _apply_position(self):
        """Explicitly send only the selected slice, respecting workspace sync."""
        h = self.host
        if self.page == DIFFERENCE:
            slots = self.difference.indices
            mode = h.datasets[slots[0]].mode
        else:
            slots = (self.source.currentIndex(),)
            mode = self.mode
        if mode not in h.compare_plan().modes or h._import_busy or h._restoring:
            return
        position = self.index.value()
        h._stop()
        h.tools.flush_seek()
        targets = range(len(h.datasets)) if h.chk_sync.isChecked() else slots
        for k in targets:
            ds = h.datasets[k]
            ds.mode = mode
            ds.pos[mode] = min(position, ds.vol.slice_index_range(mode)-1)
        if h.active not in slots and not h.chk_sync.isChecked():
            h.active = slots[0]
            if h.section_grid.detail is not None:
                h.section_grid.show_detail(h.active)
        h.mode_ctl.set_value(h.mode)
        h._sync_gated_controls()
        h._refresh_all()
        h._update_face_info()
        self.navigation.resume()

    def _color_section(self):
        """仅更新底图。测量、频谱与统计始终使用未处理的 self.face。"""
        if self.section.wave:
            return
        host = self.host
        settings = host._display_settings()
        agc = settings.agc_window_for(self.mode)
        key = self._loaded, self._drawn, agc, settings.decimation
        colors = settings.cmap, host._clim
        if key != self._image_key:
            k = self.source.currentIndex()
            ds = host.datasets[k]
            if ds.mode == self.mode and ds.pos[ds.mode] == self._drawn:
                image, _ = host.pipeline.processed_image(k, host.datasets, settings)
            else:
                image = display_face(self.vol, self.mode, self._drawn,
                                     max_side=settings.decimation or 1500, agc_window=agc)
            # Keep the analysis preview bounded even when thinning is disabled.
            self._image = _bounded_image(image)
            self._image_key = key
            self._colors = None
        if self._colors != colors:
            self.section.color_section(self._image, *colors)
            self._colors = colors

    def sync_difference(self, rebind=False):
        slots = self.host.render_slots()
        available = len(slots) >= 2
        self.diff_tab.setEnabled(available)
        self.diff_tab.setVisible(available)
        if self.difference and (rebind or self.difference.slots != slots):
            for part in (self.difference.controls, self.difference.footer):
                part.hide()
                part.setParent(self.difference)
            self.body.removeWidget(self.difference)
            self.difference.deleteLater()
            self.difference = None
        if self.page != DIFFERENCE:
            return
        if not available:
            self.pages.button(0).setChecked(True)
        if not rebind:
            if self.difference:
                self.difference.sync()
            else:
                self.configure()

    def _show_difference(self):
        self.timer.stop()
        self.generation += 1
        if self.difference is None:
            self.difference = DifferencePanel(self.host, self.host.render_slots(), self.navigation)
            self._fit_toolbar()
            self.body.addWidget(self.difference)
            self.toolbar.addWidget(self.difference.controls, 1)
            self.bottom.insertWidget(1, self.difference.footer, 1)
            self.difference.ready.connect(self._difference_ready)
        else:
            self._fit_toolbar()
            self.difference.sync(entering=True)
        self.body.setCurrentWidget(self.difference)
        self._difference_ready(self.difference.delta is not None)
        self._sync_scope()
        self.difference.footer.show()
        self.difference.controls.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.isVisible() and not self._sizing and self.windowState() == Qt.WindowNoState:
            self._preferred_size = event.size()
        self._fit_toolbar()

    def _fit_toolbar(self):
        if getattr(self, "difference", None) is None or self.page != DIFFERENCE:
            return
        # Leave enough space to distinguish two filenames even at high DPI.
        required = self.tabs.sizeHint().width() + self.difference.controls.minimumSizeHint().width()
        wide = self.width() >= required + self.fontMetrics().horizontalAdvance("MMMMMMMMMMMM") + 48
        self.toolbar.setDirection(QtWidgets.QBoxLayout.LeftToRight if wide else QtWidgets.QBoxLayout.TopToBottom)
        self.toolbar.setSpacing(22 if wide else 8)

    def configure(self, *_):
        self._stop_preview()
        diff = self.page == DIFFERENCE
        self.info.setVisible(not diff)
        # 先腾出上一页的空间，再显示新工具栏，避免两个工具栏同时撑大窗口。
        if self.difference is not None and not diff:
            self.difference.footer.hide()
            self.difference.controls.hide()
        self.source.setVisible(not diff and self.source.count() > 1)
        self.single_name.setVisible(not diff and self.source.count() == 1)
        if self.source.count() == 1:
            self.single_name.setText(self.source_names[0])
        self.source_label.setVisible(not diff and self.source.count() > 1)
        self.source_label.setText("基准数据" if self.page == REGION else "当前数据")
        if diff:
            self.cycle.hide()
            self._show_difference()
            return
        self.toolbar.setDirection(QtWidgets.QBoxLayout.LeftToRight)
        self.body.setCurrentIndex(0)
        i = self.source.currentIndex()
        ds = self.host.datasets[i]
        v = ds.vol
        spectra = self.page == SPECTRUM
        switching = self._loaded is not None and i != self._loaded[0]
        aligned = (self._loaded is not None and self.compatible(v)
                   and (switching or not self.navigation.following))
        mode = self.mode if aligned else ds.mode
        if spectra and mode == "time":
            mode = "shot"
        self._watch = self._workspace_position(ds)
        position = self.navigation.bind(ds, mode, keep=switching and aligned,
                                        can_apply=mode in self.host.compare_plan().modes)
        self._sync_scope()
        if self._loaded != (i, mode):
            preserve = aligned and mode == self.mode
            self._loaded = (i, mode)
            self.vol, self.mode = v, mode
            if not preserve:
                self.trace = ds.pos["shot" if mode == "recv" else "recv"]
                rows, cols = v.slice_view(mode, position).shape
                self.set_bounds((0, cols-1, 0, rows-1), (cols, rows))
            self.source.setToolTip(ds.hint)
            self.labels = ("炮号" if mode == "recv" else "道号", "炮号" if mode == "time" else "采样点")
            self.yname.setText(self.labels[1])
            self._drawn = None
        self._load_slice(position)
        self._color_section()
        wave = self.section.wave
        if wave and self.kind == FK:
            self.kinds.button(AMPLITUDE).setChecked(True)
        self.kinds.button(FK).setEnabled(not wave)
        for btn in self.kinds.buttons():
            btn.setVisible(spectra and btn.isEnabled())
        measure = self.page == MEASURE
        for btn in self.methods.buttons():
            btn.setVisible(not spectra)
        self.reset.setText("清除测点" if measure else "恢复全范围")
        self.reset.setAccessibleName(self.reset.text())
        self.heading.setText("原始波形" if wave else "原始剖面")
        self.select.setChecked(False)
        self.select.setVisible(spectra)
        self.range_bar.setVisible(not measure)
        self.scope.setVisible(spectra and self.kind == AMPLITUDE and not wave)
        self.length.setVisible(spectra and self.kind == TIME_FREQ)
        self.db.setVisible(spectra and self.kind != AMPLITUDE)
        multiple = spectra and self.source.count() > 1
        self.cycle.setVisible(multiple)
        if multiple:
            self.cycle.setText(f" 下一份   {i+1}/{self.source.count()}")
            # QAbstractButton.setText resets the shortcut when the counter changes.
            self.cycle.setShortcut("Ctrl+Tab")
        self.overlay.setVisible(multiple and self.kind == AMPLITUDE)
        self.shared.setVisible(multiple and self.kind != AMPLITUDE)
        self.xname.setText(self.labels[0])
        self.xname.setVisible(not wave)
        self.bounds[0].setVisible(not wave)
        for w in (self.xdash, self.bounds[1]):
            w.setVisible(not wave and not self.single)
        self.section.navigation(spectra, self.single, self.page == REGION)
        self.restore_fields()
        self.selection_mode()
        self.schedule()

    def set_bounds(self, bounds, shape=None):
        self.box = bounds
        for i, (w, v) in enumerate(zip(self.bounds, bounds)):
            with QtCore.QSignalBlocker(w):
                if shape:
                    w.setRange(0, shape[i//2]-1)
                w.setValue(v)

    def restore_fields(self):
        self.set_bounds(self.box)
        if self.single:
            with QtCore.QSignalBlocker(self.bounds[0]):
                self.bounds[0].setValue(self.trace)

    def edit_bounds(self, i, val):
        if i == 0 and self.single:
            self.trace = val
        else:
            new = list(self.box)
            new[i] = val
            if new[i//2*2] > new[i//2*2+1]:
                new[i ^ 1] = val
            self.set_bounds(tuple(new))
            self.restore_fields()
        self.schedule()

    def selection_mode(self, *_):
        active = self.select.isChecked()
        self.section.selecting = active
        self.section.default_cursor = Qt.CrossCursor if active or self.page != SPECTRUM else Qt.ArrowCursor
        self.section.viewport().setCursor(self.section.default_cursor)
        self.select.setText("框选中" if active else "框选")
        self._selection_hint()

    def _selection_hint(self):
        if self.page == MEASURE:
            msg = ("点击起点", "点击终点", "再次点击重新测量")[len(self.points)]
            self.reset.setEnabled(bool(self.points))
        else:
            x0, x1, y0, y1 = self.box
            limited = (y0, y1) != (0, self.section.rows-1)
            if not self.single:
                limited |= (x0, x1) != (0, self.section.cols-1)
            self.reset.setEnabled(limited)
            if self.select.isChecked():
                msg = "拖动框选范围"
            elif limited:
                count = f"{y1-y0+1} 采样点"
                unit = "炮" if self.mode == "recv" else "道"
                msg = count if self.single else f"{x1-x0+1} {unit} × {count}"
                if self.mode == "time":
                    msg = f"{x1-x0+1} 道 × {y1-y0+1} 炮"
            elif self.page == REGION:
                msg = "拖动框选范围"
            elif self.kind == FK or self.section.wave or not self.single:
                msg = "全范围"
            else:
                msg = "拖动选道"
        if self.instructions.full_text() != msg:
            self.instructions.setText(msg)

    def clear_selection(self):
        if self.page == MEASURE:
            self.points = []
        else:
            self.set_bounds((0, self.section.cols-1, 0, self.section.rows-1))
        self.configure()

    def pick(self, pos):
        if self.page == MEASURE:
            if len(self.points) == 2:
                self.points = []
            self.points.append(pos)
            self.schedule()
        elif self.page == SPECTRUM and self.kind != FK:
            if self.trace == pos[0] and self.single:
                return
            self.trace = pos[0]
            if not self.single:
                self.scope.setCurrentIndex(0)
            else:
                self.restore_fields()
                self.schedule()

    def adjust_region(self, bounds):
        a, b, c, d = bounds
        if self.single:
            self.trace = a
            self.set_bounds((*self.box[:2], c, d))
            self.restore_fields()
        else:
            self.trace = (a+b)//2
            self.set_bounds(bounds)
        self.schedule()

    def select_region(self, bounds):
        self.set_bounds(bounds)
        a, b, _, _ = bounds
        self.trace = (a+b)//2
        if self.page == SPECTRUM and self.kind == AMPLITUDE:
            with QtCore.QSignalBlocker(self.scope):
                self.scope.setCurrentIndex(int(b > a))
        self.configure()

    def _mark_selection(self):
        bounds = self.box
        if self.single:
            bounds = (self.trace, self.trace, *bounds[2:])
        self.selection = bounds
        self._selection_hint()
        window = None if self.page == MEASURE else bounds
        if self.single and bounds[2:] == (0, self.section.rows-1):
            window = None
        self.section.mark(window,
                          self.trace if self.single else None,
                          self.points if self.page == MEASURE else [])

    def schedule(self, *_):
        if self._scrubbing:
            self._stop_preview()
            self._load_slice(self.index.value())
            self._color_section()
        self._mark_selection()
        caption = "导出频谱" if self.page == SPECTRUM else "复制结果"
        if self.action.text() != caption:
            self.action.setText(caption)
        self.feedback_timer.stop()
        self.feedback.clear()
        self.generation += 1
        if not self.timer.isActive():
            self.timer.start(90)

    def _finish_adjustment(self):
        if self.timer.isActive() and self.page != DIFFERENCE:
            self.refresh()

    def _mark_ready(self):
        self._ready_generation = self.generation
        if not self.action.isEnabled():
            self.action.setEnabled(True)

    def ensure_result(self):
        """Flush pending edits before using a result, even from the export menu."""
        if self._scrubbing:
            self._navigate()
        if self.page == DIFFERENCE:
            return self.action.isEnabled() and self.difference.delta is not None
        if self.timer.isActive():
            self.refresh()
        return self.action.isEnabled() and self._ready_generation == self.generation

    def notify_success(self, message):
        self.feedback.setText(message)
        self.feedback_timer.start()

    def _regions_at(self, position):
        a, b, c, d = self.selection
        i = self.source.currentIndex()
        regions = {i: self.vol.slice_view(self.mode, position)[c:d+1, a:b+1]}
        skipped = []
        compare = self.overlay if self.kind == AMPLITUDE else self.shared
        if self.page == REGION or compare.isChecked():
            for j, other in enumerate(self.host.datasets):
                if j == i:
                    continue
                if not self.compatible(other.vol):
                    skipped.append(str(j+1))
                    continue
                plane = other.vol.slice_view(self.mode, position)
                regions[j] = plane[c:d+1, a:b+1]
        if self.page == SPECTRUM:
            regions = dict(sorted(regions.items()))
        return regions, skipped

    def _time_known(self):
        v = self.vol
        return v.dt > 0 and np.isfinite(v.dt) and v.meta.get("time_known", True)

    def _spectrum_work(self, regions):
        return spectrum_work(regions, self.vol.dt if self._time_known() else 1.,
                             amplitude=self.kind == AMPLITUDE, time_frequency=self.kind == TIME_FREQ,
                             start=self.selection[2], length=self.length.currentData(),
                             spacing=calc.spacing(self.vol, self.mode))

    def refresh(self, prepared=None):
        self.timer.stop()
        if self.page == DIFFERENCE:
            self.difference.sync()
            return
        if self.section.drag is not None:
            a, b, c, d = self.selection
            # Don't start a modal progress dialog while the plot owns the mouse.
            if (b-a+1)*(d-c+1)*len(self.host.datasets) >= 300_000:
                self.feedback.setText("松开后更新结果")
                self.timer.start(90)
                return
        if self.feedback.text() == "松开后更新结果":
            self.feedback.clear()
        self.readout.setVisible(self.page == SPECTRUM)
        self.detail.setVisible(self.page != SPECTRUM)
        self.summary.setVisible(self.page != SPECTRUM or self.kind != AMPLITUDE)
        self.summary.clear()
        self.detail.clear()
        self.info.clear()
        v = self.vol
        spacing = calc.spacing(v, self.mode)
        known = self._time_known()
        self.dt = v.dt if known else 1.
        self.unit = "Hz" if known else "周/采样"
        if self.mode != "time":
            self.info.setText(f"原始采样    ·    Δt {self.dt*1000:g} ms" if self.unit == "Hz" else "按采样索引")
            if not self.section.wave:
                self.info.setText(self.info.text() +
                                  (f"    ·    Δx {spacing[0]:g} m" if spacing else "    ·    空间按索引"))
        else:
            self.info.setText("时间切片    ·    原始采样")
        self.info.setToolTip("物理量按主工作区标尺计算")
        try:
            if self.page == MEASURE:
                self.measure()
            else:
                a, b, c, d = self.selection
                i = self.source.currentIndex()
                if prepared is None:
                    self.regions, skipped = self._regions_at(self._drawn)
                    result = None
                else:
                    self.regions, skipped, result = prepared
                if skipped:
                    self.info.setText(self.info.text() + "    ·    网格不匹配，跳过数据 " + "、".join(skipped))
                self.caption = (f"数据 {i+1}    {self.slice_label.text()} = {self._drawn}    "
                                f"{self.labels[0]} {a}–{b}    {self.labels[1]} {c}–{d}")
                if self.page == REGION:
                    self.statistics(result)
                else:
                    self.compute_spectrum(self.regions[i], spacing, result)
        except (ValueError, MemoryError, tasks.Cancelled) as exc:
            self.show_message(str(exc) or "计算已取消或内存不足，请缩小选区。")

    def show_message(self, msg):
        self.readout.hide()
        self.readout.key = None
        self.output.setCurrentWidget(self.message)
        self.message.setText(msg)
        self.action.setEnabled(False)

    def compute(self, work):
        if sum(v.size for v in self.regions.values()) < 300_000:
            return work(lambda: None)
        generation = self.generation
        result = tasks.run_offthread(lambda ctx: work(ctx.check), parent=self, label="正在计算选区…")
        if generation != self.generation:
            self.timer.start(90)
            raise tasks.Cancelled()
        return result

    def spectral_result(self, spacing, prepared):
        # Keep just the current selection. Switching between aligned sources
        # reuses its transforms and their common reference.
        key = (self.kind, self.mode, self._drawn, self.selection, tuple(self.regions),
               self.length.currentData(), self.dt, spacing)
        if prepared is not None:
            self._spectra = key, prepared
        elif self._spectra is None or self._spectra[0] != key:
            self._spectra = key, self.compute(self._spectrum_work(self.regions))
        return self._spectra[1]

    def compute_spectrum(self, section, spacing, prepared=None):
        dt, unit = self.dt, self.unit
        active = self.source.currentIndex()
        regions = self.regions
        if self.kind == AMPLITUDE:
            lines = self.spectral_result(spacing, prepared)
            self.spectrum.curves(lines, unit, self.short_names, active)
            axes = "频率 · 振幅"
            self.readout.bands([calc.band(freq, amp) for _, freq, amp in lines], unit)
            name = "单道振幅谱" if self.single or self.section.wave else f"{section.shape[1]} 道平均振幅谱"
            detail = f"{name}    ·    去均值，Hann 窗    ·    Δf {1/(len(section)*dt):.4g} {unit}"
            if len(lines) > 1:
                self.caption = self.caption.split("    ", 1)[1]
        else:
            self.readout.bands([], unit)
            time_frequency = self.kind == TIME_FREQ
            specs = self.spectral_result(spacing, prepared)
            current = list(regions).index(active)
            spec = specs[current]
            multi = len(specs) > 1
            if time_frequency:
                axis = ("时间", "s") if unit == "Hz" else ("采样点", "")
                name = "时频图"
                summary = f"{self.labels[0]} {self.trace}    ·    {round(1/(dt*spec.freq[1]))} 点 Hann 窗"
                detail = "逐窗去均值，横轴为窗中心"
            else:
                name = "f-k 谱"
                k_unit = "1/m" if spacing else ("周/炮" if self.mode == "recv" else "周/道")
                axis = ("波数 k", k_unit)
                if spec.peak:
                    y, x = np.unravel_index(spec.db.argmax(), spec.db.shape)
                    summary = f"峰值    f={spec.freq[y]:.4g} {unit}    k={spec.x[x]:.4g} {k_unit}"
                else:
                    summary = "去均值后无能量"
                detail = "双向 Hann 窗，正 k 表示向横轴正向传播"
            names = [self.short_names[i] for i in regions]
            axes = f"频率 · {axis[0]}"
            self.spectrum.heat(specs, names, current, axis, unit, self.db.currentData())
            if multi:
                self.caption += "    ·    共同峰值 0 dB"
                detail += "    ·    共同峰值 0 dB"
            else:
                detail += "    ·    幅值相对全图峰值 (dB)"
            self.summary.setText(summary)
        self.readout.bind(self._spectra[0], [self.short_names[i] for i in regions],
                          list(regions), axes)
        # Keep sampling and comparability warnings visible. Put the processing
        # details on the same label without growing the footer when switching.
        self.info.setToolTip(self.info.toolTip() + "\n" + detail)
        if self.kind == AMPLITUDE:
            self.info.setText(self.info.text() + f"    ·    Δf {1/(len(section)*dt):.4g} {unit}")
        else:
            self.info.setText(self.info.text() + ("    ·    共同峰值 0 dB" if multi else "    ·    本图峰值 0 dB"))
        self.caption = name + "    " + self.caption
        self.output.setCurrentWidget(self.spectrum)
        self._mark_ready()

    def measure(self):
        labels = [f"{self.labels[0]} {x}   {self.labels[1]} {y}" for x, y in self.points]
        if len(labels) < 2:
            self.show_message("请在左图点击起点" if not labels else "起点已选，再点击终点")
            if labels:
                self.summary.setText("起点    "+labels[0])
            return
        values = {"起点": labels[0], "终点": labels[1]}
        values.update(calc.measure(self.vol, self.mode, *self.points))
        self.caption = f"{self.names[self.source.currentIndex()]}    {self.slice_label.text()} = {self._drawn}"
        self.show_table(["测量项", "结果"], [values])
        self.summary.hide()
        self.detail.setText("距离与时间取绝对差" if calc.spacing(self.vol, self.mode)
                            else "标尺不完整，仅报告索引差。")

    def statistics(self, results=None):
        regions = self.regions
        ref = self.source.currentIndex()
        if results is None:
            results = self.compute(statistics_work(regions, ref))
        self.caption = self.caption.replace(f"数据 {ref+1}    ", "", 1)
        self.show_table(["统计项"]+[self.names[k] for k in regions], results, list(regions))
        self.summary.setText(self.caption)
        self.detail.hide()

    def show_table(self, headers, data, indices=()):
        self.output.setCurrentWidget(self.table)
        keys = list(dict.fromkeys(k for column in data for k in column))
        # Keep row selection and scroll position as the ROI moves.
        if self.table.columnCount() != len(headers):
            self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setTextElideMode(Qt.ElideMiddle)
        for col, name in enumerate(headers):
            header = self.table.horizontalHeaderItem(col)
            if col and not indices:
                header.setForeground(QtGui.QColor(style.TEXT_DIM))
                header.setToolTip("")
            if col and indices:
                index = indices[col-1]
                header.setForeground(QtGui.QColor(style.SCREEN_LINES[index]))
                header.setToolTip(self.host.datasets[index].hint)
        if self.table.rowCount() != len(keys):
            self.table.setRowCount(len(keys))
        lines = [self.caption, "\t".join(headers)]
        for row, key in enumerate(keys):
            cells = [key]+[text(values.get(key)) for values in data]
            for col, val in enumerate(cells):
                item = self.table.item(row, col)
                if item is None:
                    item = QtWidgets.QTableWidgetItem()
                    self.table.setItem(row, col, item)
                if item.text() != val:
                    item.setText(val)
                if col == 0:
                    item.setToolTip("")
                    if key == "能量":
                        item.setToolTip("有效采样的振幅平方和")
                    elif key in ("相关系数", "相对误差"):
                        item.setToolTip("以首列数据为基准，使用共同有效点计算" +
                                        ("相对 L2 误差" if key == "相对误差" else "相关系数"))
                if col:
                    item.setTextAlignment((Qt.AlignRight if indices else Qt.AlignCenter) | Qt.AlignVCenter)
                accent = key in ("RMS", "相关系数", "相对误差", "视速度") and val != "—"
                item.setForeground(QtGui.QColor(style.ACCENT if accent else
                                               style.TEXT if col and val != "—" else style.TEXT_DIM))
            lines.append("\t".join(cells))
        self.clipboard_text = "\n".join(lines)
        self._mark_ready()

    def _difference_ready(self, ready):
        if self.page == DIFFERENCE:
            self._stop_preview()
            self.feedback.clear()
            if self.action.text() != "导出差值":
                self.action.setText("导出差值")
            self.action.setEnabled(ready)

    def _export_menu(self):
        from .analysis_export import save
        self.menu.clear()
        if self.page == SPECTRUM:
            data = ("振幅数据 · CSV", "csv") if self.kind == AMPLITUDE else ("频谱矩阵与坐标 · NPY + JSON", "npy")
            choices = [("频谱图 · PNG", "png"), ("矢量图 · SVG", "svg"), data]
        elif self.page == DIFFERENCE:
            choices = [("保存当前差值图 · PNG", "png"), ("保存三图对比 · PNG", "triple"),
                       ("导出差值数据 · NPY + JSON", "npy")]
        else:
            choices = [("复制结果", "copy"), ("带测量线的剖面 · PNG", "png") if self.page == MEASURE
                       else ("区域统计表 · CSV", "csv")]
        for label, kind in choices:
            self.menu.addAction(label).triggered.connect(
                lambda _, k=kind: self.export() if k == "copy" else save(self, k))
        if self.page == DIFFERENCE or self.source.currentIndex() in self.host.render_slots():
            self.menu.addSeparator()
            self.menu.addAction("进入科研绘图…").triggered.connect(self._figure)

    def _figure(self):
        if not self.ensure_result():
            return
        diff = self.page == DIFFERENCE
        view = None
        if diff:
            pair = self.difference
            slots = pair.indices
            mode = pair.sources[slots[0]].mode
            view = dict(bounds=pair.views[0].viewRange(), cmap=pair.cmap,
                        original=tuple(map(float, pair.original_levels)),
                        delta=tuple(map(float, pair.bar.levels)))
        else:
            slots = (self.source.currentIndex(),) if self.page == MEASURE else tuple(self.regions)
            mode = self.mode
        self.host.export_service.open_dialog(analysis=dict(
            slots=slots, position=self.index.value(), mode=mode, difference=diff, analysis_view=view))

    def export(self):
        if not self.ensure_result():
            return
        if self.page in (MEASURE, REGION):
            QtWidgets.QApplication.clipboard().setText(self.clipboard_text)
            self.notify_success("已复制")
        else:
            from .analysis_export import save
            save(self, "png")
