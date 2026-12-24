"""One temporary workspace for spectral, point and regional inspection."""
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import analysis as calc, icons, tasks, style
from .analysis_plots import Section, SpectrumPlot
from .quality import DifferencePanel, grid_mismatch
from .volume import display_face
from .widgets import ElidedLabel, MarkedCheckBox, WheelSafeComboBox, WheelSafeSpinBox

Qt = QtCore.Qt
SPECTRUM, MEASURE, REGION, DIFFERENCE = range(4)
AMPLITUDE, TIME_FREQ, FK = range(3)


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
        self.frequency = QtWidgets.QLabel()
        self.position = QtWidgets.QLabel()
        grid.addWidget(self.frequency, 0, 0)
        grid.addWidget(self.position, 1, 0)
        grid.setColumnMinimumWidth(0, self.fontMetrics().horizontalAdvance("频率  1.2345e+04 周/采样"))
        self.fields = []
        for col in range(1, 4):
            title, value = ElidedLabel(), QtWidgets.QLabel()
            title.setTextFormat(Qt.PlainText)
            grid.addWidget(title, 0, col)
            grid.addWidget(value, 1, col)
            self.fields.append((title, value))
        for label in (self.frequency, self.position, *(v for _, v in self.fields)):
            label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            label.setTextFormat(Qt.PlainText)
        self.key = None

    def bind(self, key, names, indices, axes):
        for col, (title, value) in enumerate(self.fields, 1):
            visible = col <= len(names)
            title.setVisible(visible)
            value.setVisible(visible)
            value.setMinimumWidth(self.fontMetrics().horizontalAdvance("−1.2345e−108") if visible else 0)
            self.layout().setColumnStretch(col, int(visible))
            if visible:
                title.setText(names[col-1])
                color = style.SCREEN_LINES[indices[col-1]]
                title.setStyleSheet(f"color:{color};")
                value.setStyleSheet(f"color:{style.TEXT}; font-weight:600;")
        if key != self.key:
            self.key = key
            self.display("移动鼠标查看读数", axes, ("—",)*len(names))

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
        available = host.screen().availableGeometry()
        self.resize(min(1140, available.width()-40), min(670, available.height()-65))
        self.timer = QtCore.QTimer(self, interval=90, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        self._loaded = None
        self._resume_refresh = False
        self.generation = 0
        self.points = []
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 15, 18, 15)
        root.setSpacing(12)
        top = QtWidgets.QHBoxLayout()
        root.addLayout(top)
        self.pages = segments(top, ("频谱分析", "测量与统计", "差值分析"))
        self.diff_tab = self.pages.button(2)
        self.difference = None
        top.addStretch()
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
        ink = style.BG
        self.cycle.setIcon(QtGui.QIcon(icons.swap(18, ink)))
        self.cycle.setIconSize(QtCore.QSize(18, 18))
        self.cycle.setCursor(Qt.PointingHandCursor)
        self.cycle.setStyleSheet(f"""
            QPushButton#CycleSource {{background:{style.ACCENT}; color:{ink}; border:1px solid {style.ACCENT};
                                     border-radius:5px; padding:6px 13px; font-weight:600;}}
            QPushButton#CycleSource:hover {{background:{QtGui.QColor(style.ACCENT).lighter(112).name()};}}
            QPushButton#CycleSource:pressed {{background:{QtGui.QColor(style.ACCENT).darker(112).name()};}}
        """)
        self.cycle.setToolTip("同步切换剖面与频谱  ·  Ctrl+Tab")
        top.addWidget(self.cycle)
        self.slice_label = QtWidgets.QLabel()
        self.index = spin("切片位置")
        top.addWidget(self.slice_label)
        top.addWidget(self.index)

        splitter = QtWidgets.QSplitter(Qt.Horizontal)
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
        self.section = Section()
        column.addWidget(self.section, 1)
        self.range_bar = QtWidgets.QWidget()
        line = QtWidgets.QHBoxLayout(self.range_bar)
        line.setContentsMargins(0, 0, 0, 0)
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
        self.instructions = hint()
        column.addWidget(self.instructions)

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
        self.scope.addItems(["单道", "范围平均"])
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
        self.output = QtWidgets.QStackedWidget()
        self.spectrum = SpectrumPlot()
        self.table = QtWidgets.QTableWidget()
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.message = hint()
        self.message.setAlignment(Qt.AlignCenter)
        for w in (self.spectrum, self.table, self.message):
            self.output.addWidget(w)
        results.addWidget(self.output, 1)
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
        splitter.setSizes([480, 590])

        bottom = QtWidgets.QHBoxLayout()
        root.addLayout(bottom)
        self.info = hint()
        bottom.addWidget(self.info, 1)
        self.action = button("导出频谱", "Primary")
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
        self.index.valueChanged.connect(self.configure)
        for i, field in enumerate(self.bounds):
            field.valueChanged.connect(lambda val, k=i: self.edit_bounds(k, val))
        self.section.picked.connect(self.pick)
        self.section.selected.connect(self.select_region)
        self.section.adjusted.connect(self.adjust_region)
        self.sources = ()
        if not prepare:
            self.bind_sources()

    def bind_sources(self):
        host = self.host
        self.sources = tuple(id(ds.vol) for ds in host.datasets)
        self._loaded = None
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

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() != QtCore.QEvent.WindowStateChange or not getattr(self, "sources", ()):
            return
        if self.isMinimized():
            self._resume_refresh = self.timer.isActive()
            self.timer.stop()
        elif event.oldState() & Qt.WindowMinimized and self.host.datasets:
            if self.sources != tuple(id(ds.vol) for ds in self.host.datasets):
                self.bind_sources()
            else:
                if self.source_names != [ds.display_name for ds in self.host.datasets]:
                    self.update_names(self.source.currentIndex())
                    self.configure()
                self.sync_display()
                if self._resume_refresh and self.page != DIFFERENCE:
                    self.timer.start(0)
            self._resume_refresh = False

    def done(self, result):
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

    def sync_display(self):
        self.sync_difference()
        if self.page != DIFFERENCE and self._loaded is not None:
            self._color_section()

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
            sr, sc = (max(1, (n+1499)//1500) for n in image.shape)
            self._image = image[::sr, ::sc]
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
            self.difference = DifferencePanel(self.host, self.host.render_slots())
            self.body.addWidget(self.difference)
        else:
            self.difference.sync()
        self.body.setCurrentWidget(self.difference)
        self.info.setText("按原始振幅统计当前视窗    ·    滚动或拖动右侧色标调整差值对比度，双击恢复共享色限")
        self.info.setToolTip("")

    def configure(self, *_):
        diff = self.page == DIFFERENCE
        self.source.setVisible(not diff and self.source.count() > 1)
        self.single_name.setVisible(not diff and self.source.count() == 1)
        if self.source.count() == 1:
            self.single_name.setText(self.source_names[0])
        for widget in (self.slice_label, self.action):
            widget.setVisible(not diff)
        if diff:
            self.cycle.hide()
            self.index.hide()
            self._show_difference()
            return
        self.body.setCurrentIndex(0)
        i = self.source.currentIndex()
        ds = self.host.datasets[i]
        v = ds.vol
        spectra = self.page == SPECTRUM
        # A comparison uses the analysis window's slice and selection even if
        # the main workspace has independent slice positions for each dataset.
        aligned = (spectra and self._loaded is not None and self.mode != "time"
                   and (i == self._loaded[0] or self.compatible(v)))
        mode = self.mode if aligned else ds.mode
        if spectra and mode == "time":
            mode = "shot"
        if self._loaded != (i, mode):
            self._loaded = (i, mode)
            self.vol, self.mode = v, mode
            if not aligned:
                with QtCore.QSignalBlocker(self.index):
                    self.index.setRange(0, v.slice_index_range(mode)-1)
                    self.index.setValue(ds.pos[mode])
                self.trace = ds.pos["shot" if mode == "recv" else "recv"]
                rows, cols = v.slice_view(mode, self.index.value()).shape
                self.set_bounds((0, cols-1, 0, rows-1), (cols, rows))
            self.slice_label.setText({"shot": "共炮点  S", "recv": "共检波点  R", "time": "时间切片  T"}[mode])
            self.source.setToolTip(ds.hint)
            self.labels = ("炮号" if mode == "recv" else "道号", "炮号" if mode == "time" else "采样点")
            self.yname.setText(self.labels[1])
            self._drawn = None
        self.index.setVisible(self.index.maximum() > 0)
        self.face = self.vol.slice_view(mode, self.index.value())
        if self._drawn != self.index.value():
            self.points = []
            self._drawn = self.index.value()
            self.section.load(self.face, self.labels)
            self._image_key = self._image = None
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
        self.reset.setText("清除测点" if measure else "清除选区")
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
            self.cycle.setText(f" 切换数据   {i+1}/{self.source.count()}")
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
        if active:
            msg = "拖出选区，首尾采样均计入。"
        elif self.page == MEASURE:
            msg = "点击两点测量，滚轮缩放，拖动平移，双击复位。"
        elif self.page == REGION:
            msg = "拖动框选，框内移动，边角缩放，框外重画。"
        elif self.kind != FK and not self.section.wave:
            msg = "拖动选道，框选限定范围。拖动框内移动，拖动边角缩放。"
        else:
            msg = "框选后拖动框内移动，拖动边角缩放。"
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

    def schedule(self, *_):
        bounds = self.box
        if self.single:
            bounds = (self.trace, self.trace, *bounds[2:])
        self.selection = bounds
        window = None if self.page == MEASURE else bounds
        if self.single and bounds[2:] == (0, self.section.rows-1):
            window = None
        self.section.mark(window,
                          self.trace if self.single else None,
                          self.points if self.page == MEASURE else [])
        self.action.setText("导出频谱" if self.page == SPECTRUM else "复制结果")
        self.action.setEnabled(False)
        self.generation += 1
        if not self.timer.isActive():
            self.timer.start(90)

    def refresh(self):
        self.timer.stop()
        if self.page == DIFFERENCE:
            self.difference.sync()
            return
        self.readout.setVisible(self.page == SPECTRUM)
        self.detail.setVisible(self.page != SPECTRUM)
        self.summary.clear()
        self.detail.clear()
        self.info.clear()
        self.action.setEnabled(False)
        v = self.vol
        spacing = calc.spacing(v, self.mode)
        known = v.dt > 0 and np.isfinite(v.dt) and v.meta.get("time_known", True)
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
                section = self.face[c:d+1, a:b+1]
                self.regions = {i: section}
                skipped = []
                compare = self.overlay if self.kind == AMPLITUDE else self.shared
                if self.page == REGION or compare.isChecked():
                    for j, other in enumerate(self.host.datasets):
                        if j == i:
                            continue
                        if not self.compatible(other.vol):
                            skipped.append(str(j+1))
                            continue
                        plane = other.vol.slice_view(self.mode, self.index.value())
                        self.regions[j] = plane[c:d+1, a:b+1]
                if skipped:
                    self.info.setText(self.info.text() + "    ·    网格不匹配，跳过数据 " + "、".join(skipped))
                if self.page == SPECTRUM:
                    self.regions = dict(sorted(self.regions.items()))
                self.caption = (f"数据 {i+1}    {self.slice_label.text()} = {self.index.value()}    "
                                f"{self.labels[0]} {a}–{b}    {self.labels[1]} {c}–{d}")
                if self.page == REGION:
                    self.statistics()
                else:
                    self.compute_spectrum(section, spacing)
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

    def spectral_result(self, work, spacing):
        # Keep just the current selection. Switching between aligned sources
        # reuses its transforms and their common reference.
        key = (self.kind, self.mode, self.index.value(), self.selection, tuple(self.regions),
               self.length.currentData(), self.dt, spacing)
        if self._spectra is None or self._spectra[0] != key:
            self._spectra = (key, self.compute(work))
        return self._spectra[1]

    def compute_spectrum(self, section, spacing):
        dt, unit = self.dt, self.unit
        active = self.source.currentIndex()
        regions = self.regions
        if self.kind == AMPLITUDE:
            def work(check):
                return [(i, *calc.amplitude(data, dt, check)) for i, data in regions.items()]

            lines = self.spectral_result(work, spacing)
            self.spectrum.curves(lines, unit, self.short_names, active)
            axes = "频率 · 振幅"
            metrics = []
            for i, freq, amp in lines:
                band = calc.band(freq, amp)
                label = (f"主频 {band[0]:.4g}   −3 dB  {band[1]:.4g}–{band[2]:.4g} {unit}"
                         if band else "无有效主频")
                metrics.append(f"{self.short_names[i]}    {label}")
            self.summary.setText("\n".join(metrics))
            name = "单道振幅谱" if self.single or self.section.wave else f"{section.shape[1]} 道平均振幅谱"
            detail = f"{name}    ·    去均值，Hann 窗    ·    Δf {1/(len(section)*dt):.4g} {unit}"
            if len(lines) > 1:
                self.caption = self.caption.split("    ", 1)[1]
        else:
            time_frequency = self.kind == TIME_FREQ
            length, start = self.length.currentData(), self.selection[2]
            pitch = spacing[0] if spacing else 1.

            def work(check):
                images = []
                for i, data in regions.items():
                    check()
                    try:
                        image = (calc.spectrogram(data[:, 0], dt, start, length, allow_silent=True)
                                 if time_frequency else calc.fk(data, dt, pitch, allow_silent=True))
                    except ValueError as exc:
                        raise ValueError(f"数据 {i+1} · {exc}") from exc
                    images.append(image)
                return calc.common_reference(images)

            specs = self.spectral_result(work, spacing)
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
        self.info.setText(self.info.text() + "    ·    " + detail)
        self.caption = name + "    " + self.caption
        self.output.setCurrentWidget(self.spectrum)
        self.action.setEnabled(True)

    def measure(self):
        labels = [f"{self.labels[0]} {x}   {self.labels[1]} {y}" for x, y in self.points]
        if len(labels) < 2:
            self.show_message("请在左图点击起点" if not labels else "起点已选，再点击终点")
            if labels:
                self.summary.setText("起点    "+labels[0])
            return
        values = {"起点": labels[0], "终点": labels[1]}
        values.update(calc.measure(self.vol, self.mode, *self.points))
        self.caption = f"{self.names[self.source.currentIndex()]}    {self.slice_label.text()} = {self.index.value()}"
        self.show_table(["测量项", "结果"], [values])
        self.detail.setText("距离和时间均取绝对差。请核对当前物理标尺。" if calc.spacing(self.vol, self.mode)
                            else "标尺不完整，仅报告索引差。")

    def statistics(self):
        regions = self.regions
        ref = self.source.currentIndex()

        def work(check):
            results = []
            for k, values in regions.items():
                stats = calc.statistics(values, check)
                if k != ref:
                    stats.update(calc.compare(regions[ref], values, check))
                results.append(stats)
            return results

        results = self.compute(work)
        self.caption = self.caption.replace(f"数据 {ref+1}    ", "", 1)
        self.show_table(["统计项"]+[self.names[k] for k in regions], results, list(regions))
        self.summary.setText(self.caption)
        detail = "能量为振幅平方和，忽略非有限值。"
        if len(results) > 1:
            detail += "首列数据为基准，按共同有效点计算相关系数及相对 L2 误差。"
        self.detail.setText(detail)

    def show_table(self, headers, data, indices=()):
        self.output.setCurrentWidget(self.table)
        keys = list(dict.fromkeys(k for column in data for k in column))
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setTextElideMode(Qt.ElideMiddle)
        for col, name in enumerate(headers):
            header = self.table.horizontalHeaderItem(col)
            if col and indices:
                index = indices[col-1]
                header.setForeground(QtGui.QColor(style.SCREEN_LINES[index]))
                header.setToolTip(self.host.datasets[index].hint)
        self.table.setRowCount(len(keys))
        lines = [self.caption, "\t".join(headers)]
        for row, key in enumerate(keys):
            cells = [key]+[text(values.get(key)) for values in data]
            for col, val in enumerate(cells):
                item = QtWidgets.QTableWidgetItem(val)
                self.table.setItem(row, col, item)
            lines.append("\t".join(cells))
        self.clipboard_text = "\n".join(lines)
        self.action.setEnabled(True)

    def export(self):
        if self.page != SPECTRUM:
            QtWidgets.QApplication.clipboard().setText(self.clipboard_text)
            self.action.setText("已复制")
            return
        name = ("振幅谱", "时频图", "f-k谱")[self.kind]
        if self.source.count() > 1 and (self.kind != AMPLITUDE or not self.overlay.isChecked()):
            name += f"_数据{self.source.currentIndex()+1}"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "导出频谱",
                    str(Path(self.host._dir_hint())/(name+".png")), "PNG 图像 (*.png)")
        if path:
            if not path.lower().endswith(".png"):
                path += ".png"
                if Path(path).exists():
                    QtWidgets.QMessageBox.warning(self, "请另选文件名", "目标图片已存在。")
                    return
            try:
                self.spectrum.save_png(path, self.caption)
                self.action.setText("已导出")
            except OSError as exc:
                QtWidgets.QMessageBox.warning(self, "导出失败", str(exc))
