"""One temporary workspace for spectral, point and regional inspection."""

import sys
if sys.platform == "win32":
    from ctypes.wintypes import MSG

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import analysis as calc, calibration, icons, render, tasks, style
from .motion import Menu, PaneSplitter, ResetSweep, Reveal, TabMarker, ToolButton
from .analysis_controls import Inspector, RangeButton, ROW_HEIGHT, SourcePicker
from .analysis_navigation import AnalysisNavigation
from .analysis_plots import Section, SpectrumPlot, restyle_plots
from .analysis_table import ResultTable
from .live_analysis import LivePreview, spectrum_work, statistics_work
from .models import MAX_DATASETS
from .quality import DifferencePanel, grid_mismatch
from .volume import display_face
from .widgets import (ActionButton, ElidedLabel, MarkedCheckBox, AnalysisComboBox,
                      WheelSafeSpinBox, analysis_input)

Qt = QtCore.Qt
SPECTRUM, MEASURE, REGION, DIFFERENCE, WAVEFIELD, DIAGNOSTIC, ZERO_OFFSET = range(7)
# Navigation categories are independent of the result renderer used by a tool.
SPECTRA_TAB, TOOLS_TAB, COMPARE_TAB, TRANSFORM_TAB, QUALITY_TAB = range(5)
AMPLITUDE, TIME_FREQ, FK, AUTO_CORR, FX, BANDS = range(6)


def _bounded_image(image):
    sr, sc = (max(1, (n+1499)//1500) for n in image.shape)
    return image[::sr, ::sc]


def button(name, role="Ghost"):
    btn = ActionButton(name)
    btn.setObjectName(role)
    btn.setAutoDefault(False)
    return btn


def segments(layout, names, start=0, *, ids=None, role="AnalysisTab"):
    group = QtWidgets.QButtonGroup(layout)
    for i, name in enumerate(names):
        btn = button(name, role)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setCheckable(True)
        group.addButton(btn, ids[i] if ids is not None else i+start)
        btn.setChecked(i == 0)
        layout.addWidget(btn)
    if role in ("AnalysisPage", "AnalysisTab"):
        group.marker = TabMarker(group, pill=role == "AnalysisPage")
    return group


def hint():
    label = QtWidgets.QLabel()
    label.setObjectName("Hint")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def spin(name):
    w = analysis_input(WheelSafeSpinBox())
    w.setAccessibleName(name)
    w.setMinimumWidth(48)
    return w




class SpectrumReadout(QtWidgets.QFrame):
    """Stable value columns. Short windows use a two-row strip across both plots."""
    def __init__(self):
        super().__init__()
        self.setObjectName("SpectrumReadout")
        self.indices = ()
        self.key = self._grid_key = None
        self.compact = False
        self.band_count, self.unit = 0, ""
        self._position = ""
        self.frequency = QtWidgets.QLabel()
        self.frequency.setObjectName("ResultValue")
        self.position = ElidedLabel(tip_if_elided=True)
        grid = QtWidgets.QGridLayout(self)
        grid.setVerticalSpacing(2)
        grid.addWidget(self.frequency, 0, 0)
        grid.addWidget(self.position, 1, 0)
        self.metric_labels = [ElidedLabel(tip_if_elided=True) for _ in range(2)]
        for row, label in enumerate(self.metric_labels, 2):
            label.setObjectName("Hint")
            grid.addWidget(label, row, 0)
        self.fields, self.metrics = [], []
        for _ in range(MAX_DATASETS):
            title, value = ElidedLabel(tip_if_elided=True), QtWidgets.QLabel()
            title.setTextFormat(Qt.PlainText)
            self.fields.append((title, value))
            pair = [ElidedLabel(tip_if_elided=True) for _ in range(2)]
            for label in pair:
                label.setObjectName("Hint")
            self.metrics.append(pair)
        for label in (self.frequency, self.position, *(v for _, v in self.fields)):
            label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            label.setTextFormat(Qt.PlainText)
        self.fit_columns(False)

    def fit_columns(self, compact):
        key = compact, len(self.indices), self.band_count, self.unit
        if self._grid_key == key:
            return
        self.compact, self._grid_key = compact, key
        grid = self.layout()
        paired = compact and self.band_count > 0
        grid.setContentsMargins(*((8, 3, 8, 3) if compact else (11, 6, 11, 6)))
        grid.setHorizontalSpacing(6 if compact else 10)
        grid.setColumnMinimumWidth(0, min(158, self.fontMetrics().horizontalAdvance("频率  1.2345e+04 周/采样")))
        for col in range(1, 2*MAX_DATASETS+1):
            grid.setColumnStretch(col, 0)
        for label in self.metric_labels:
            label.setVisible(bool(self.band_count) and not paired)
        for i, ((title, value), (peak, span)) in enumerate(zip(self.fields, self.metrics)):
            col = 2*i+1 if paired else i+1
            live = i < len(self.indices)
            grid.addWidget(title, 0, col)
            grid.addWidget(value, 0 if paired else 1, col+int(paired))
            grid.addWidget(peak, 1 if paired else 2, col)
            grid.addWidget(span, 1 if paired else 3, col+int(paired))
            grid.setColumnStretch(col, int(live))
            if paired:
                grid.setColumnStretch(col+1, int(live))
            title.setVisible(live)
            value.setVisible(live)
            value.setMinimumWidth((78 if paired else 88) if live else 0)
            peak.setVisible(i < self.band_count)
            span.setVisible(i < self.band_count)
        rows = 4 if self.band_count and not paired else 2
        self.setFixedHeight(rows*(self.fontMetrics().height()+3) + (8 if compact else 14))
        self._show_position()

    def _show_position(self):
        self.position.setText(f"主频 / −3 dB 频带 ({self.unit})"
                              if self.compact and self.band_count else self._position)

    def bands(self, values, unit):
        self.band_count, self.unit = len(values), unit
        for label, name in zip(self.metric_labels, ("主频", "−3 dB 频带")):
            label.setText(f"{name} ({unit})")
        for (peak, span), band in zip(self.metrics, values):
            peak.setText(f"{band[0]:.4g}" if band else "—")
            span.setText(f"{band[1]:.4g}–{band[2]:.4g}" if band else "—")

    def bind(self, key, names, indices, axes):
        for (title, _), name in zip(self.fields, names):
            title.setText(name)
        if self.indices != tuple(indices):
            self.indices = tuple(indices)
            self.restyle()
        self.fit_columns(self.compact)
        if key != self.key:
            self.key = key
            self.display("光标读数", axes, ("—",)*len(names))

    def restyle(self):
        for (title, value), index in zip(self.fields, self.indices):
            color = style.SCREEN_LINES[index] if index >= 0 else style.TEXT
            title.setStyleSheet(f"color:{color};")
            value.setStyleSheet(f"color:{style.TEXT}; font-weight:600;")

    def display(self, frequency, position, values):
        self.frequency.setText(frequency)
        if self._position != position:
            self._position = position
            self._show_position()
        for (_, label), value in zip(self.fields, values):
            label.setText(value)


class AnalysisDialog(QtWidgets.QDialog):
    def __init__(self, host, *, prepare=False):
        super().__init__(host)
        self.host = host
        from .analysis_memory import AnalysisMemory
        self.memory = AnalysisMemory(host)
        self.diagnostic = None
        self.zero_offset = None
        self.processing = None
        self.setObjectName("AnalysisWindow")
        self.setWindowTitle("分析 · SeisView")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setWindowFlag(Qt.WindowMinimizeButtonHint)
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
        self._visible_tool = None
        self._resume_refresh = False
        self.parked = False
        self.live = LivePreview(self)
        self.roi_worker = LivePreview(self)
        self._roi_pending = False
        self._scrubbing = False
        self._idle_panel = QtCore.QTimer(self, singleShot=True, interval=300)
        self._idle_panel.timeout.connect(self._prepare_panel)
        self.generation = 0
        self._ready_generation = -1
        self.points = []
        self.sources = ()
        self._ink_theme = style.current_theme()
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
            if self._ink_theme != style.current_theme():
                self.restyle()
        return True

    def restyle(self):
        """Refresh theme-bound graphics without reloading data or resetting picks."""
        self._ink_theme = style.current_theme()
        self.figure_button.setIcon(QtGui.QIcon(icons.kind("slice", 18)))
        self.cycle.setIcon(QtGui.QIcon(icons.swap(18, style.ACCENT)))
        if not self.reset.icon().isNull():
            self.reset_sweep.refresh()
        for popup in self.findChildren(Inspector):
            popup.anchor.setIcon(QtGui.QIcon(icons.chevron(13, style.TEXT_DIM)))
        for picker in self.findChildren(SourcePicker):
            picker.restyle()
        for btn in self.findChildren(QtWidgets.QPushButton):
            if btn.property("swapIcon"):
                btn.setIcon(QtGui.QIcon(icons.swap(17, style.TEXT)))
        restyle_plots(self)
        for item in (self.spectrum, self.readout, self.table, self.autocorr,
                     self.diagnostic, self.wavefield, self.difference):
            if item is not None:
                item.restyle()

    def cancel_preparation(self):
        if self._assembly is not None:
            self._assembly.close()
            self._assembly = None

    def _build_controls(self):
        host = self.host
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.regular = QtWidgets.QWidget()
        outer.addWidget(self.regular)
        root = QtWidgets.QVBoxLayout(self.regular)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)
        self.toolbar = QtWidgets.QVBoxLayout()
        self.toolbar.setSpacing(5)
        root.addLayout(self.toolbar)
        top = self.top = QtWidgets.QHBoxLayout()
        self.toolbar.addLayout(top)
        tabs = self.tabs = QtWidgets.QFrame()
        tabs.setObjectName("TaskTabs")
        tab_row = QtWidgets.QHBoxLayout(tabs)
        tab_row.setContentsMargins(3, 3, 3, 3)
        tab_row.setSpacing(2)
        top.addWidget(tabs)
        self.pages = segments(tab_row, ("信号分析", "变换域分析", "属性与测量", "对比分析", "质量分析"),
                              ids=(SPECTRA_TAB, TRANSFORM_TAB, TOOLS_TAB, COMPARE_TAB, QUALITY_TAB),
                              role="AnalysisPage")
        self.transform_tab = self.pages.button(TRANSFORM_TAB)
        self.tools_tab = self.pages.button(TOOLS_TAB)
        self.compare_tab = self.pages.button(COMPARE_TAB)
        self.quality_tab = self.pages.button(QUALITY_TAB)
        self.quality_tab.setToolTip("信噪比、局部相关性、逐炮曲线、相干性和同相轴倾角")
        self.compare_row = QtWidgets.QHBoxLayout()
        self.compare_row.setSpacing(4)
        self.compare_row.addStrut(ROW_HEIGHT)
        self.toolbar.addLayout(self.compare_row)
        self.comparisons = segments(self.compare_row, ("差值分析", "互相关时移"))
        self.diff_tab, self.correlation_tab = self.comparisons.buttons()
        self.kinds = segments(self.compare_row, ("振幅谱", "时频图", "f-x 谱", "f-k 谱", "频带分解", "单道自相关"),
                              ids=(AMPLITUDE, TIME_FREQ, FX, FK, BANDS, AUTO_CORR))
        self.band_grid = None
        self.methods = segments(self.compare_row, ("瞬时属性", "两点测量", "区域统计", "零偏移距剖面"),
                                ids=(WAVEFIELD, MEASURE, REGION, ZERO_OFFSET))
        self.methods.button(MEASURE).setChecked(True)
        self.attributes_tab = self.methods.button(WAVEFIELD)
        self.method_tabs = QtWidgets.QHBoxLayout()
        self.method_tabs.setSpacing(4)
        self.compare_row.addLayout(self.method_tabs)
        self.compare_row.addStretch(1)
        self.has_difference = False
        self._comparison_pair = None
        self.difference = None
        self.wavefield = None
        top.addStretch()
        from .tool_finder import FinderButton
        self.btn_find = FinderButton(self, analysis=True)
        top.addWidget(self.btn_find)
        self.pending_label = QtWidgets.QLabel()
        self.pending_label.setObjectName("AnalysisWarning")
        self.pending_label.hide()
        top.addWidget(self.pending_label)
        self.source_label = QtWidgets.QLabel()
        self.source_label.setObjectName("Hint")
        self.source = SourcePicker()
        self.source.setAccessibleName("分析数据")
        self.single_name = ElidedLabel(tip_if_elided=True)
        self.single_name.setTextFormat(Qt.PlainText)
        self.single_name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.cycle = button("切换数据", "CycleSource")
        self.cycle.setAccessibleName("切换数据")
        ink = style.ACCENT
        self.cycle.setIcon(QtGui.QIcon(icons.swap(18, ink)))
        self.cycle.setIconSize(QtCore.QSize(18, 18))
        self.cycle.setCursor(Qt.PointingHandCursor)
        self.cycle.setToolTip("同步切换剖面与结果  ·  Ctrl+Tab")

        yield True
        self.splitter = splitter = PaneSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.body = QtWidgets.QStackedWidget()
        self.body.setObjectName("AnalysisBody")
        self.body.addWidget(splitter)
        root.addWidget(self.body, 1)
        left, right = QtWidgets.QFrame(), QtWidgets.QFrame()
        for card in (left, right):
            card.setObjectName("Panel")
        splitter.setHandleWidth(7)
        splitter.addWidget(left)
        splitter.addWidget(right)
        column = self.column = QtWidgets.QVBoxLayout(left)
        column.setContentsMargins(8, 6, 8, 6)
        column.setSpacing(6)
        head = self.section_head = QtWidgets.QHBoxLayout()
        column.addLayout(head)
        self.heading = QtWidgets.QLabel()
        self.heading.setObjectName("SectionTitle")
        head.addStrut(ROW_HEIGHT)
        head.setSpacing(6)
        head.addWidget(self.source_label)
        head.addWidget(self.source, 1)
        head.addWidget(self.single_name, 1)
        head.addWidget(self.heading)
        head.addWidget(self.cycle)
        self.select = button("框选", "Toggle")
        self.select.setCheckable(True)
        top.addWidget(self.select)
        self.reset = button("重置")
        self.reset_sweep = ResetSweep(self.reset, 17)
        yield True
        self.section = Section()
        column.addWidget(self.section, 1)
        yield True
        self.xname, self.yname = QtWidgets.QLabel(), QtWidgets.QLabel()
        self.bounds = [spin(k) for k in ("横轴起点", "横轴终点", "纵轴起点", "纵轴终点")]
        for field in self.bounds:
            field.setMaximumWidth(82)
            field.setToolTip("直接输入后按 Enter 生效，↑ ↓ 微调一个点。")
        self.xdash = QtWidgets.QLabel("–")
        self.range_bar = RangeButton(self)
        top.addWidget(self.range_bar)
        self.instructions = ElidedLabel(tip_if_elided=True)
        self.instructions.setObjectName("Hint")
        self.instructions.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.instructions.setFixedWidth(160)
        top.addWidget(self.instructions)
        top.addWidget(self.reset)
        self.select.setMinimumWidth(self.select.fontMetrics().horizontalAdvance("框选中") + 26)
        self.reset.setObjectName("Ghost")

        yield True
        results = self.results_column = QtWidgets.QVBoxLayout(right)
        results.setContentsMargins(8, 6, 8, 6)
        results.setSpacing(6)
        self.signal_options = QtWidgets.QFrame()
        self.signal_options.setFixedHeight(ROW_HEIGHT)
        results.addWidget(self.signal_options)
        options = QtWidgets.QHBoxLayout(self.signal_options)
        options.setContentsMargins(0, 0, 0, 0)
        options.setSpacing(6)
        self.signal_parameter = QtWidgets.QLabel()
        options.addWidget(self.signal_parameter)
        self.scope = AnalysisComboBox()
        self.scope.setAccessibleName("振幅谱范围")
        self.scope.addItems(["单道", "选区平均"])
        self.tf_method = AnalysisComboBox()
        self.tf_method.setAccessibleName("时频分析方法")
        self.tf_method.addItem("STFT", "stft")
        self.tf_method.addItem("Morlet CWT", "cwt")
        self.tf_method.setToolTip("STFT 使用固定窗长。Morlet 连续小波变换的时间窗口随频率升高而缩短。")
        self.resolution = AnalysisComboBox()
        self.resolution.setAccessibleName("Morlet 时频分辨率")
        for label, omega in (("时间优先", 4), ("均衡", 6), ("频率优先", 10)):
            self.resolution.addItem(label, omega)
        self.resolution.setCurrentIndex(1)
        self.resolution.setToolTip("Morlet 参数 ω₀ 依次为 4、6、10。较小值便于分开相邻事件，较大值便于分辨相邻频率。")
        self.length = AnalysisComboBox()
        self.length.setAccessibleName("时频窗长")
        self.length.addItem("自动窗长", 0)
        for size in (8, 16, 32, 64, 128, 256, 512, 1024):
            self.length.addItem(f"{size} 点窗", size)
        self.db = AnalysisComboBox()
        self.db.setAccessibleName("动态范围")
        self.db.setToolTip("时频图、f-x 谱和 f-k 谱的显示动态范围，峰值为 0 dB")
        for depth in (30, 40, 60, 80, 100):
            self.db.addItem(f"{depth} dB", depth)
        self.db.setCurrentIndex(2)
        self.overlay = MarkedCheckBox("叠加")
        self.overlay.setToolTip("叠加其他数据的振幅谱，当前曲线加粗")
        self.shared = MarkedCheckBox("统一色标")
        self.shared.setToolTip("以全部匹配数据的峰值为 0 dB")
        self.overlay.setChecked(True)
        self.shared.setChecked(True)
        for w in (self.scope, self.tf_method, self.length, self.resolution, self.db):
            options.addWidget(w)
        self.per_trace = MarkedCheckBox("逐道归一")
        self.per_trace.setToolTip("每道以自身峰值为 0 dB，便于对比频率组成。关闭后保留道间能量差异。")
        options.addWidget(self.per_trace)
        options.addStretch()
        for w in (self.overlay, self.shared):
            options.addWidget(w)
        from .spectrum_pair_ui import SpectrumComparison
        self.pair = SpectrumComparison(self, options)
        yield True
        self.output = QtWidgets.QStackedWidget()
        self.output.setObjectName("AnalysisResults")
        # An inactive diagnostic plot can be taller than the active spectrum.
        # It must not push the current axes or readings out of the card.
        self.output.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Ignored)
        self.spectrum = SpectrumPlot()
        from .spectral_tools import SpectralTools
        self.links = SpectralTools(self, results)
        self.links.row.setFixedHeight(ROW_HEIGHT)
        self.pair_legend = ElidedLabel(tip_if_elided=True)
        self.pair_legend.setObjectName("Hint")
        self.pair_legend.setFixedHeight(ROW_HEIGHT)
        self.pair_legend.hide()
        results.insertWidget(1, self.pair_legend)
        self.autocorr = None
        yield True
        self.table = ResultTable()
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
        self.summary.setObjectName("AnalysisSummary")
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
        bottom.setSpacing(8)
        root.addLayout(bottom)
        self.info = hint()
        self.info.setFixedHeight(ROW_HEIGHT)
        self.info.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        bottom.addWidget(self.info, 1)
        self.feedback = hint()
        self.feedback.setObjectName("ResultValue")
        self.feedback.setWordWrap(False)
        self.feedback.setMinimumWidth(self.feedback.fontMetrics().horizontalAdvance("正在更新选区…"))
        bottom.addWidget(self.feedback)
        self.feedback_timer = QtCore.QTimer(self, interval=1600, singleShot=True)
        self.feedback_timer.timeout.connect(self.feedback.clear)
        self.open_folder = QtWidgets.QPushButton("打开所在文件夹")
        self.open_folder.setObjectName("Link")
        self.open_folder.setCursor(Qt.PointingHandCursor)
        self.open_folder.hide()
        self.open_folder.clicked.connect(self._show_export_folder)
        bottom.addWidget(self.open_folder)
        self.feedback_timer.timeout.connect(self.open_folder.hide)
        self._region_notice = QtCore.QTimer(self, interval=160, singleShot=True)
        self._region_notice.timeout.connect(self._show_pending_region)
        self.figure_button = button("剖面排版", "FigureButton")
        self.figure_button.setIcon(QtGui.QIcon(icons.kind("slice", 18)))
        self.figure_button.setIconSize(QtCore.QSize(18, 18))
        self.figure_button.setCursor(Qt.PointingHandCursor)
        self.figure_button.setEnabled(False)
        self.figure_button.clicked.connect(self._figure)
        bottom.addWidget(self.figure_button)
        self.action = ToolButton()
        self.action.setEnabled(False)
        self.action.setText("导出频谱")
        self.action.setToolTip("预览并保存高清 PNG，展开菜单可选布局、背景或其他格式")
        self.action.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.setObjectName("AnalysisExport")
        self.menu = Menu(self.action)
        self.action.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._export_menu)
        bottom.addWidget(self.action)
        self.action.setFixedWidth(self.action.fontMetrics().horizontalAdvance("导出自相关") + 54)
        for btn in (self.figure_button, self.action):
            btn.setFixedHeight(34)
        self.action.clicked.connect(self.export)
        self.select.toggled.connect(self.selection_mode)
        self.reset.clicked.connect(self.clear_selection)
        self.pages.idClicked.connect(self.change_tool)
        self.comparisons.idClicked.connect(self._choose_comparison)
        self.methods.idClicked.connect(self._choose_tool)
        self.kinds.idClicked.connect(self.change_tool)
        self.memory.bind("signal", self, "scope length db overlay shared tf_method resolution per_trace")
        self.per_trace.toggled.connect(self.configure)
        self.tf_method.currentIndexChanged.connect(self._change_time_frequency)
        self.resolution.currentIndexChanged.connect(self._change_time_frequency)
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
        self.section.drafting.connect(self._draft_region)
        self.section.adjusted.connect(self.adjust_region)
        self.section.dragFinished.connect(self._finish_adjustment)

    def bind_sources(self):
        self.leave_processing()
        self.links.reset()
        self.pair.reset()
        if self.band_grid is not None:
            self.band_grid.release_images()
        self._stop_preview()
        host = self.host
        if self.diagnostic is not None:
            self.diagnostic.cancel()
            self.diagnostic.cache = self.diagnostic.curves = self.diagnostic.values = None
            self.diagnostic.display_values = None
            self.diagnostic.image.clear()
        self.sources = tuple(id(ds.vol) for ds in host.datasets)
        self._sampling = self._sampling_signature()
        self._loaded = self._point_key = None
        self._measurements = {}
        self.points = []
        self.navigation.reset()
        self.sync_difference(rebind=True)
        self._spectra = None
        self.regions = {}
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
                self.source.addItem(style.source_icon(i), f"{i+1} · {name}")
                self.source.setItemData(i, ds.hint, Qt.ToolTipRole)
                self.names.append(f"{i+1} · {name}")
                self.short_names.append(f"{i+1} · {self.fontMetrics().elidedText(name, Qt.ElideMiddle, 125)}")
            self.source.setCurrentIndex(current)
            self.source.setToolTip(self.source.currentData(Qt.ToolTipRole) or "")
        if self.pair.selecting:
            self.pair.bind()

    def reorder_sources(self, order):
        """A permutation preserves the volumes, local slice, windows and picks.

        order[new slot] is the previous slot, including any trace-only rows.
        Keep pending work that uses volume references. Jobs carrying old column
        numbers must be cancelled before they can publish their results.
        """
        if not self.sources or len(self.sources) != len(order) or tuple(self.sources[i] for i in order) != tuple(
                id(ds.vol) for ds in self.host.datasets):
            return  # A parked dialog may still refer to a replaced workspace.
        dest = {old: new for new, old in enumerate(order)}
        if self.processing:
            self.processing.names(dest[self.processing.picker.currentIndex()])
        interrupted = self._scrubbing or self._roi_pending
        self._stop_preview()
        self.sources = tuple(self.sources[i] for i in order)
        self._sampling = tuple(self._sampling[i] for i in order)
        if self._loaded:
            self._loaded = dest[self._loaded[0]], self._loaded[1]
        if self._comparison_pair:
            self._comparison_pair = tuple(dest[i] for i in self._comparison_pair)
        if self.pair.indices:
            self.pair.indices = tuple(dest[i] for i in self.pair.indices)
        self.update_names(dest[self.source.currentIndex()])
        if self.source.count() > 1:
            self.cycle.setText(f" 下一份   {self.source.currentIndex()+1}/{self.source.count()}")
            self.cycle.setShortcut("Ctrl+Tab")
        if self.difference:
            self.difference.reorder(dest)
        for panel in (self.wavefield, self.diagnostic):
            if panel is None or not panel.target.count():
                continue
            box = panel.target
            selected = dest.get(box.currentData())
            with QtCore.QSignalBlocker(box):
                box.clear()
                for i, name in enumerate(self.names):
                    if i != self.source.currentIndex():
                        box.addItem(style.source_icon(i), name, i)
                box.setCurrentIndex(max(0, box.findData(selected)))
                box.setToolTip(box.currentText())
        if self.diagnostic:
            self.diagnostic.previous = dest.get(self.diagnostic.previous)
        if self.wavefield:
            self.wavefield.reorder(dest)
        if self.page == SPECTRUM and self.kind == BANDS and self.band_grid:
            self.band_grid.bind()
        if self.auto_signal and self.regions:
            # Renumber the selected trace without resetting a manually picked lag.
            self.regions = {dest[i]: region for i, region in self.regions.items()}
        from .domain_compare import SpectralPair
        if self._spectra and isinstance(self._spectra[1], SpectralPair):
            # A/B order is semantic. Preserve identities rather than sorting
            # the data by the new slot numbers as in an overlaid spectrum.
            from dataclasses import replace
            key, pair = self._spectra
            slots = tuple(dest[i] for i in pair.indices)
            self._spectra = (*key[:4], slots, *key[5:]), replace(pair, indices=slots)
        elif self._spectra:
            key, data = self._spectra
            cols = key[4]
            indices = sorted(range(len(cols)), key=lambda j: dest[cols[j]])
            if key[0] == AMPLITUDE:
                data = [(dest[cols[j]], *data[j][1:]) for j in indices]
            elif key[0] != AUTO_CORR:
                data = [data[j] for j in indices]
            self._spectra = (*key[:4], tuple(dest[cols[j]] for j in indices), *key[5:]), data
        self.readout.key = None
        if interrupted or self._sampling != self._sampling_signature():
            if self.parked:
                self._resume_refresh = True
            else:
                self.configure()
        elif self.page in (MEASURE, REGION, SPECTRUM) and not self.auto_signal:
            # Render the reordered headers/legend from the cached numeric results.
            if self.parked:
                self._resume_refresh = True
            elif self.page == REGION and self.result_current():
                regions, skipped = self._regions_at(self._drawn)
                self.refresh((regions, skipped, [self._stats_by_volume[id(self.host.datasets[i].vol)]
                                                 for i in regions]))
            else:
                self.timer.start(0)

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
        self._resume_refresh = self.timer.isActive() or self._scrubbing or self._roi_pending
        self._stop_preview()
        self.timer.stop()
        if self.page == DIFFERENCE:
            label = self.diff_tab.text()
        elif self.page == ZERO_OFFSET:
            label = "零偏移距剖面 · " + self.source.currentText()
            if self.zero_offset.pending:
                self.zero_offset.clear()
                self._resume_refresh = True
        elif self.page == DIAGNOSTIC:
            label = self.diagnostic.name + " · " + self.source.currentText()
            if self.diagnostic.running is not None:
                self.diagnostic.cancel()
                self._resume_refresh = True
        elif self.page == WAVEFIELD:
            label = self.wavefield.name + " · " + self.source.currentText()
            if self.wavefield.pending:
                self.wavefield.cancel()
                self._resume_refresh = True
        else:
            group = self.kinds if self.page == SPECTRUM else self.methods
            label = group.checkedButton().text() + " · " + self.source.currentText()
        if not self.navigation.isHidden():
            label += f" · {self.slice_label.text()} {self.index.value()}"
        if self.processing:
            from .tool_catalog import TOOLS_BY_KEY
            label = TOOLS_BY_KEY[self.processing.key].title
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
            self._fit_readout()
            if self.isVisible():
                frame = self.frameGeometry()
                self.move(max(available.left(), min(frame.x(), available.right()-frame.width()+1)),
                          max(available.top(), min(frame.y(), available.bottom()-frame.height()+1)))
        finally:
            self._sizing = False

    def showEvent(self, event):
        super().showEvent(event)
        self._idle_panel.start()
        if self.parked and not self.isMinimized():
            self._resume_parked()
            return
        # Hidden toolbar controls can temporarily inflate Qt's minimum size.
        # Re-evaluate after their visibility and fonts have been resolved.
        self.layout().invalidate()
        self.layout().activate()
        self._fit_window()
        self.splitter.setSizes([self._left_percent*10, (100-self._left_percent)*10])

    def _add_field(self):
        from .wavefield_panel import WavefieldPanel
        self.wavefield = WavefieldPanel(self)
        self.memory.bind("field", self.wavefield,
                         "curve attribute trajectory slow slope moveout vmin vmax floor depth lag")
        self.wavefield.requested_lag = self.wavefield.lag.value()
        self.wavefield.pair_controls.hide()
        self.wavefield.tools.hide()
        self.wavefield.parameters.hide()
        self.output.addWidget(self.wavefield)

    def _add_autocorrelation(self):
        from .autocorrelation import AutoCorrelationPanel
        self.autocorr = AutoCorrelationPanel(self)
        self.memory.bind("autocorr", self.autocorr, "positive limit")
        self.autocorr.requested_limit = self.autocorr.limit.value()
        self.output.addWidget(self.autocorr)

    def _add_diagnostic(self):
        from .diagnostic_panel import DiagnosticPanel, COHERENCE
        self.diagnostic = DiagnosticPanel(self)
        self.output.addWidget(self.diagnostic)
        if self.source.count() == 1 and self.diagnostic.paired:
            self.diagnostic.tools.button(COHERENCE).setChecked(True)

    def _prepare_panel(self):
        """Build one hidden renderer per idle turn. Never bind or calculate here."""
        if not self.isVisible() or self.isMinimized() or self.parked:
            return
        if (self.timer.isActive() or self._scrubbing or self._roi_pending
                or QtWidgets.QApplication.mouseButtons() or QtWidgets.QApplication.activeModalWidget()
                or self.host._timer.isActive() or (self.wavefield and self.wavefield.pending)):
            self._idle_panel.start()
        elif self.wavefield is None:
            self._add_field()
            self._idle_panel.start()
        elif self.autocorr is None:
            self._add_autocorrelation()
            self._idle_panel.start()
        elif self.has_difference and self.difference is None and self.page != DIFFERENCE:
            self._add_difference()

    def _remember_split(self, *_):
        sizes = self.splitter.sizes()
        if sum(sizes):
            self._left_percent = round(100*sizes[0]/sum(sizes))

    def done(self, result):
        self.leave_processing()
        if hasattr(self, "links"):
            self.links.reset()
        if self.band_grid is not None:
            self.band_grid.release_images()
        if self.parked:
            self.host.set_analysis_parked()
        self.parked = self._resume_refresh = False
        if self.diagnostic is not None:
            self.diagnostic.cancel()
        if self.zero_offset is not None:
            self.zero_offset.clear()
        self._stop_preview()
        if self.wavefield is not None:
            self.wavefield.cancel()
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
        category = self.pages.checkedId()
        if category == QUALITY_TAB:
            return DIAGNOSTIC
        if category == SPECTRA_TAB:
            return SPECTRUM
        if category == TOOLS_TAB:
            return self.methods.checkedId()
        if category == COMPARE_TAB and self.diff_tab.isChecked():
            return DIFFERENCE
        return WAVEFIELD

    def change_tool(self, *_):
        self.leave_processing()
        # Keep the same ordered pair across the shared comparison workspaces.
        if (self.page == SPECTRUM or self.pair.field_active) and self.compare_tab.isVisible():
            pair = None
            if self.difference is not None and self.difference.isVisible():
                pair = self.difference.indices
            elif self.wavefield is not None and self.wavefield.pair_controls.isVisible():
                pair = self.source.currentIndex(), self.wavefield.target.currentData()
            if pair and None not in pair:
                self.pair.indices = pair
                # The ordinary spectrum and region statistics share an independent
                # source. Only an active spectral comparison follows reference A.
                if self.pair.selecting:
                    with QtCore.QSignalBlocker(self.source):
                        self.source.setCurrentIndex(pair[0])
        elif (self.compare_tab.isChecked() and self.pair.swap.isVisible() and self.pair.indices
              and all(i in self.host.render_slots() for i in self.pair.indices)):
            self._comparison_pair = self.pair.indices
        # Paired views replace the complete splitter. Within the other tools
        # leave the user's live section, crosshair and navigation uncovered.
        whole = (self.compare_tab.isChecked() or self.body.currentWidget() is not self.splitter
                 or (self.page == SPECTRUM and self.kind == BANDS))
        area = self.body if whole else self.splitter.widget(1)
        Reveal.cancel(self.body)
        Reveal.cancel(self.splitter.widget(1))
        self.configure()
        self.layout().activate()
        if self.page != DIFFERENCE:
            self._enable_outputs(False)
            # Debounce edits, never an explicit change of tool. Let Qt present
            # the clicked tab before the next calculation begins.
            self.timer.start(0)
        Reveal.tint(area, style.PANEL, .35, style.MOTION["page"])

    def _choose_tool(self, *_):
        self.tools_tab.setChecked(True)
        self.change_tool()

    def open_processing(self, key, slot, source):
        if self.processing is None:
            from .processing_workspace import ProcessingWorkspace
            self.regular.hide()
            self.processing = ProcessingWorkspace(self)
            self.layout().addWidget(self.processing)
            self.processing.show()
        return self.processing.open(key, slot, source)

    def leave_processing(self):
        if self.processing is not None:
            page, self.processing = self.processing, None
            page.dispose()
            self.regular.show()

    def continue_processing(self):
        """Only the explicit back action restores the former inspector state."""
        page = self.processing
        if page is None:
            return
        slot, source = page.picker.currentIndex(), page.source
        self.leave_processing()
        if not 0 <= slot < len(self.host.datasets):
            return
        ds = self.host.datasets[slot]
        with QtCore.QSignalBlocker(self.source):
            self.source.setCurrentIndex(slot)
        if source and source.volume is ds.vol:
            self.navigation.select_slice(ds, source.mode, source.position)
            self._handoff = source
        if self.pair.indices and slot != self.pair.indices[0]:
            a, b = self.pair.indices
            self.pair.indices = slot, a if b == slot else b

    def section_source(self):
        """The comparison picker replaces the usual source box on this page."""
        if self.processing is not None:
            return self.processing.picker.currentIndex()
        if self.page == DIFFERENCE and self.difference is not None and self.difference.indices:
            return self.difference.indices[0]
        return self.source.currentIndex()

    def section_mode(self, ds):
        if self.processing and self.processing.source and self.processing.source.volume is ds.vol:
            return self.processing.source.mode
        if self.page != DIFFERENCE and getattr(self, "vol", None) is ds.vol:
            return self.mode
        return self._analysis_mode(ds.mode)

    def current_tool_key(self):
        """Describe visible controls, including changes made outside the finder."""
        if self.processing:
            return self.processing.key
        if self.page == SPECTRUM:
            key = {AMPLITUDE: "amplitude", TIME_FREQ: self.tf_method.currentData(),
                   FX: "fx", FK: "fk", BANDS: "bands", AUTO_CORR: "autocorr"}[self.kind]
        elif self.page == DIAGNOSTIC:
            return self.diagnostic.metric
        elif self.page != WAVEFIELD:
            return {DIFFERENCE: "difference", MEASURE: "measure", REGION: "region",
                    ZERO_OFFSET: "zero_offset"}[self.page]
        elif self.compare_tab.isChecked():
            return "correlation"
        elif self.transform_tab.isChecked():
            key = ("linear", "parabolic", "hyperbolic")[self.wavefield.radon]
        else:
            key = self.wavefield.attribute_kind
        return "pair_" + key if self.pair.selecting else key

    def navigate_to(self, key):
        """Select the requested controls, then run the usual page change once."""
        from .tool_catalog import TOOLS_BY_KEY, SIGNAL, TRANSFORM, TOOLS, QUALITY, SECTION_TOOLS
        if key in SECTION_TOOLS:
            return self.host.open_section_tool(key, self)
        self.continue_processing()
        target = TOOLS_BY_KEY[key].pair_method
        if target:
            key = target
        group = TOOLS_BY_KEY[key].group
        if group == SIGNAL or key == "spectral":
            self.pages.button(SPECTRA_TAB).setChecked(True)
            if target or key == "spectral":
                if not target and self.kind not in (AMPLITUDE, TIME_FREQ, FX, FK):
                    self.kinds.button(AMPLITUDE).setChecked(True)
                with QtCore.QSignalBlocker(self.pair.toggle):
                    self.pair.toggle.setChecked(True)
                self.pair.views.button(2).setChecked(True)
            if key != "spectral":
                kinds = dict(amplitude=AMPLITUDE, stft=TIME_FREQ, cwt=TIME_FREQ,
                             fx=FX, fk=FK, bands=BANDS, autocorr=AUTO_CORR)
                self.kinds.button(kinds[key]).setChecked(True)
                if key in ("stft", "cwt"):
                    with QtCore.QSignalBlocker(self.tf_method):
                        self.tf_method.setCurrentIndex(self.tf_method.findData(key))
                    self.memory.save("signal/tf_method", self.tf_method.currentIndex())
        elif group in (TRANSFORM, TOOLS) or key in ("radon_pair", "attribute_pair"):
            if target or key in ("radon_pair", "attribute_pair"):
                with QtCore.QSignalBlocker(self.pair.field_toggle):
                    self.pair.field_toggle.setChecked(True)
                if self.wavefield is None:
                    self._add_field()
                self.wavefield.views.button(2).setChecked(True)
                if not target:
                    key = ("linear", "parabolic", "hyperbolic")[self.wavefield.curve.checkedId()] if (
                        key == "radon_pair") else self.wavefield.attribute_kind
            if group == TRANSFORM or key in ("linear", "parabolic", "hyperbolic"):
                self.transform_tab.setChecked(True)
                if self.wavefield is None:
                    self._add_field()
                index = ("linear", "parabolic", "hyperbolic").index(key)
                self.wavefield.curve.button(index).setChecked(True)
                self.memory.save("field/curve", index)
            else:
                self.tools_tab.setChecked(True)
                method = {"measure": MEASURE, "region": REGION, "zero_offset": ZERO_OFFSET}.get(key, WAVEFIELD)
                self.methods.button(method).setChecked(True)
                if method == WAVEFIELD:
                    from .wavefield_panel import ATTRIBUTES
                    if self.wavefield is None:
                        self._add_field()
                    index = ATTRIBUTES.index(key)
                    self.wavefield.attribute.button(index).setChecked(True)
                    self.memory.save("field/attribute", index)
        elif group == QUALITY:
            from .diagnostic_panel import OPTIONS
            if self.diagnostic is None:
                self._add_diagnostic()
            self.quality_tab.setChecked(True)
            index = next(k for k, options in enumerate(OPTIONS) if key in dict(options))
            self.diagnostic.tools.button(index).setChecked(True)
            box = self.diagnostic.choices[index]
            with QtCore.QSignalBlocker(box):
                box.setCurrentIndex(box.findData(key))
            self.memory.save("diagnostic/tool", index)
            self.memory.save(f"diagnostic/{index}/metric", box.currentIndex())
        else:
            (self.diff_tab if key == "difference" else self.correlation_tab).setChecked(True)
            self._choose_comparison()
            return
        self.change_tool()

    def _choose_comparison(self, *_):
        # Use the same reference and target when switching between comparisons.
        self.compare_tab.setChecked(True)
        if self.correlation_tab.isChecked() and self.difference and self.difference.isVisible():
            self._comparison_pair = self.difference.indices
            with QtCore.QSignalBlocker(self.source):
                self.source.setCurrentIndex(self._comparison_pair[0])
        elif (self.diff_tab.isChecked() and self.wavefield is not None
              and self.wavefield.pair_controls.isVisible()):
            pair = self.source.currentIndex(), self.wavefield.target.currentData()
            if all(i in self.host.render_slots() for i in pair):
                self._comparison_pair = pair
        self.change_tool()

    @property
    def kind(self):
        return self.kinds.checkedId()

    @property
    def single(self):
        return self.page == SPECTRUM and (self.kind in (TIME_FREQ, AUTO_CORR) or
                                          (self.kind == AMPLITUDE and not self.scope.currentIndex()))

    @property
    def morlet_omega(self):
        if self.page == SPECTRUM and self.kind == TIME_FREQ and self.tf_method.currentData() == "cwt":
            return self.resolution.currentData()
        return None

    def _time_frequency_controls(self):
        active = self.page == SPECTRUM and self.kind == TIME_FREQ
        self.signal_parameter.setVisible(not active)
        self.tf_method.setVisible(active)
        self.length.setVisible(active and self.morlet_omega is None)
        self.resolution.setVisible(active and self.morlet_omega is not None)

    def _change_time_frequency(self, *_):
        if self.page != SPECTRUM or self.kind != TIME_FREQ:
            return
        self._time_frequency_controls()
        self._prepare_result()
        self._cancel_region()
        self._enable_outputs(False)
        self.schedule()
        self.timer.start(0)

    @property
    def auto_signal(self):
        return self.page == SPECTRUM and self.kind == AUTO_CORR

    @property
    def section_drag(self):
        if self.page == WAVEFIELD and self.wavefield is not None and self.wavefield.paired:
            view = self.wavefield.pair_view
            if view is not None and view.attached and view.other.drag is not None:
                return view.other.drag
        return self.section.drag

    @property
    def live_field_region(self):
        drag = self.section_drag
        return self.page == WAVEFIELD and drag is not None and drag[0] != "trace"

    def cycle_source(self):
        if self.pair.selecting:
            self.pair.exchange()
            return
        self.source.setCurrentIndex((self.source.currentIndex()+1) % self.source.count())

    def source_changed(self):
        if (self.page == WAVEFIELD and self.wavefield is not None
                and self.wavefield.paired and self._loaded is not None
                and self.source.currentIndex() == self.wavefield.target.currentData()):
            self._comparison_pair = self.source.currentIndex(), self._loaded[0]
        self.configure()
        if self.page == SPECTRUM:
            # Swap both panels in the same event, without the scrub debounce.
            self.refresh()

    def compatible(self, other):
        return not grid_mismatch(self.vol, other)

    def _sampling_signature(self):
        # Other sources can affect the common dB reference, statistics or B
        # of a comparison even when A and the local playhead never moved.
        return tuple((id(ds.vol), ds.vol.sampling_key()) for ds in self.host.datasets)

    def _check_sampling(self):
        signature = self._sampling_signature()
        if self._sampling == signature:
            return False
        self._sampling = signature
        self._stop_preview()
        self._enable_outputs(False)
        self._ready_generation = -1
        self._spectra = None
        self.navigation.recalibrate(self.host.datasets)
        if self.wavefield is not None:
            self.wavefield.cancel()
        return True

    def _sync_scope(self, *_):
        pair = (self.compare_tab.isChecked() or self.pair.selecting or
                (self.page == DIAGNOSTIC and self.diagnostic.paired))
        scope = "这两份数据" if pair and len(self.host.datasets) > 1 else "当前数据"
        if self.host.chk_sync.isChecked():
            scope = "全部数据"
        self.navigation.set_scope(f"（{scope}）" if len(self.host.datasets) > 1 else "")

    def sync_display(self):
        if self.processing:
            self.processing.sync()
        changed = self._check_sampling()
        self.sync_difference()
        if self.page != DIFFERENCE and self._loaded is not None:
            ds = self.host.datasets[self.source.currentIndex()]
            if changed or (self.navigation.following and self._workspace_position(ds) != self._watch):
                self.configure()
                if self.page == DIAGNOSTIC and not changed:
                    self.diagnostic.preview_current()
                self.timer.start(0 if changed else 90)
            else:
                self._watch = self._workspace_position(ds)
                self.navigation.update_reference(ds.pos[self.mode])
                self._color_section()
                if self.page == WAVEFIELD and self.wavefield.paired:
                    self.wavefield.pair_view.recolor()
                if self.page == ZERO_OFFSET:
                    self.zero_offset.recolor()

    def _analysis_mode(self, mode):
        if self.page == ZERO_OFFSET:
            return "shot"
        if self.page == DIAGNOSTIC:
            from .diagnostic_panel import SHOTS
            if self.diagnostic.kind == SHOTS or mode == "time":
                return "shot"
        return "shot" if self.page in (SPECTRUM, WAVEFIELD) and mode == "time" else mode

    def _workspace_position(self, ds):
        mode = self._analysis_mode(ds.mode)
        return self.navigation.key(ds.vol, mode), ds.pos[mode]

    def _navigate(self):
        releasing = self._scrubbing
        self._stop_preview()
        if self.page == DIFFERENCE:
            self._show_difference()
            self.difference.clear_probe()
        elif (releasing and self.page == WAVEFIELD and self._drawn == self.index.value()
              and self.wavefield.release_radon()):
            return
        elif releasing and self._drawn == self.index.value() and self._ready_generation == self.generation:
            # A complete live frame already uses full-resolution data.
            return
        else:
            self.configure()
            if self.page == DIAGNOSTIC and not releasing:
                self.diagnostic.preview_current()
            self.timer.start(0 if releasing else 90)

    def _load_slice(self, position):
        if self._drawn == position:
            return
        if self._point_key is not None and self.points:
            self._measurements[self._point_key] = self.points
        self._point_key = id(self.vol), self.mode, position
        self.points = self._measurements.pop(self._point_key, [])
        self.links.invalidate()
        self._drawn = position
        self.face = self.vol.slice_view(self.mode, position)
        self.section.load(self.face, self.labels)
        self._image_key = self._image = None

    def _begin_preview(self):
        self._cancel_region()
        if self.page == WAVEFIELD:
            self.wavefield.moving()
        if not self._scrubbing:
            self._scrubbing = True
            self.timer.stop()
            self.feedback_timer.stop()
            self.open_folder.hide()
            self.feedback.clear()
            if self.page == DIFFERENCE:
                self.difference.clear_probe()
            elif self.page == WAVEFIELD:
                self.wavefield.invalidate("正在预览…")
            elif self.page == DIAGNOSTIC:
                from .diagnostic_panel import SHOTS
                if self.diagnostic.kind != SHOTS:
                    self.diagnostic.cancel()
                self._enable_outputs(False)

    def _stop_preview(self):
        self._cancel_region()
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
        field = self.page == WAVEFIELD
        quality = self.page == DIAGNOSTIC
        spectral_pair = self.pair.active
        if field:
            try:
                calculate = self.wavefield.work_for(position, preview=True)
            except ValueError as exc:
                self.wavefield.error(str(exc))
        elif quality:
            try:
                request = self.diagnostic.request(position)
            except ValueError as exc:
                # Even when the pair is incompatible, keep browsing the left section.
                request = None
                calculate = lambda check, error=exc: error
            if request is not None:
                calculate = lambda check: request.run(check, preview=True)
        elif self.page not in (MEASURE, ZERO_OFFSET):
            regions, skipped = self._regions_at(position)
            calculate = (statistics_work(regions, self.source.currentIndex())
                         if self.page == REGION else self._spectrum_work(regions, reuse=False))

        def work(check):
            image = rgba = None
            if not wave:
                image = display_face(vol, mode, position, max_side=settings.decimation or 1500,
                                     agc_window=agc)
                image = _bounded_image(image)
                check()
                rgba = render.to_rgba(image, *colors)
            check()
            try:
                result = calculate(check) if calculate else None
            except (ValueError, MemoryError) as exc:
                if not (field or quality or spectral_pair):
                    raise
                result = exc
            return image, rgba, result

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
            if field:
                # Both panels commit the same slice in one event. A preview
                # never marks the full result ready, even at the final index.
                if result is not None:
                    self.wavefield.display(result, preview=True)
                elif self.wavefield.paired:
                    self.wavefield.pair_view.show_target()
            elif quality:
                # Commit the section and its map as one frame. Do not start a
                # second cancelable job after the section has already advanced.
                self.diagnostic.publish_preview(request, result)
            elif spectral_pair and isinstance(result, Exception):
                # A mismatch prevents comparison, not navigation of source A.
                self.show_message(str(result) or "无法计算当前选区，请缩小范围。")
            else:
                self.refresh((regions, skipped, result) if calculate else None)
            # Label the completed frame if the playhead has already moved on.
            self.feedback.setText(f"预览 {position}" if field else
                                  (f"显示 {position}" if position != self.index.value() else ""))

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
            if self.pair.selecting and not self.pair.reason:
                slots = self.pair.indices
            if self.page == WAVEFIELD and self.wavefield.paired and self.wavefield.target.count():
                slots += (self.wavefield.target.currentData(),)
            if self.page == DIAGNOSTIC and self.diagnostic.paired and self.diagnostic.target.count():
                slots += (self.diagnostic.target.currentData(),)
        if mode not in h.compare_plan().modes or h._import_busy or h._restoring:
            return
        position = self.index.value()
        h.tools.flush_seek()
        h._stop()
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

    def _section_image(self, k, settings):
        """Reuse the workspace slice for either side of an aligned comparison."""
        host = self.host
        ds = host.datasets[k]
        if ds.mode == self.mode and ds.pos[self.mode] == self._drawn:
            image, _ = host.pipeline.processed_image(k, host.datasets, settings)
        else:
            image = display_face(ds.vol, self.mode, self._drawn,
                                 max_side=settings.decimation or 1500,
                                 agc_window=settings.agc_window_for(self.mode))
        return _bounded_image(image)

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
            self._image = self._section_image(self.source.currentIndex(), settings)
            self._image_key = key
            self._colors = None
        if self._colors != colors:
            self.section.color_section(self._image, *colors)
            self._colors = colors
            self.links.recolor()
            if self.band_grid and self.body.currentWidget() is self.band_grid:
                self.band_grid.recolor()

    def sync_difference(self, rebind=False):
        slots = self.host.render_slots()
        self.has_difference = len(slots) >= 2
        self.diff_tab.setEnabled(self.has_difference)
        self.diff_tab.setVisible(self.compare_tab.isChecked() and self.has_difference)
        if rebind:
            self._comparison_pair = None
            if not self.compare_tab.isChecked() and self.has_difference and self.wavefield is None:
                self.diff_tab.setChecked(True)
        if self.difference and (rebind or self.difference.slots != slots):
            for part in (self.difference.controls, self.difference.footer):
                part.hide()
                part.setParent(self.difference)
            self.body.removeWidget(self.difference)
            self.difference.deleteLater()
            self.difference = None
        if self.page != DIFFERENCE:
            return
        if not self.has_difference:
            self.pages.button(0).setChecked(True)
        if not rebind:
            if self.difference:
                self.difference.sync()
            else:
                self.configure()

    def _add_difference(self):
        # Build hidden controls without loading data or changing navigation.
        panel = self.difference = DifferencePanel(self.host, self.host.render_slots(),
                                                  self.navigation, prepare=True)
        self.memory.bind("difference", panel, "preset")
        panel.controls.hide()
        panel.footer.hide()
        self.body.addWidget(panel)
        self.compare_row.addWidget(panel.controls)
        self.bottom.insertWidget(1, panel.footer, 1)
        panel.ready.connect(self._difference_ready)

    def _show_difference(self):
        self.timer.stop()
        self.generation += 1
        pair = self._comparison_pair
        self._comparison_pair = None
        if self.difference is None:
            self._add_difference()
        self.difference.sync(entering=True, indices=pair)
        self.body.setCurrentWidget(self.difference)
        self._difference_ready(self.difference.delta is not None)
        self._sync_scope()
        self.difference.footer.show()
        self.difference.controls.show()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_readout()
        if self.wavefield is not None and self.transform_tab.isChecked():
            self.wavefield.fit_parameters()
        if self.isVisible() and not self._sizing and self.windowState() == Qt.WindowNoState:
            self._preferred_size = event.size()

    def _fit_readout(self):
        short = self.height() < 550
        if hasattr(self, "readout") and self.readout.compact != short:
            # A short screen has room for two rows across both charts.
            root = self.regular.layout()
            root.setContentsMargins(*((12, 6, 12, 6) if short else (16, 12, 16, 12)))
            root.setSpacing(4 if short else 8)
            for column in (self.column, self.results_column):
                column.setSpacing(4 if short else 6)
            if self.zero_offset is not None:
                self.zero_offset.layout().setSpacing(self.column.spacing())
            self.readout.fit_columns(short)
            visible = not self.readout.isHidden()
            if short:
                root.insertWidget(root.indexOf(self.body)+1, self.readout)
            else:
                self.results_column.insertWidget(self.results_column.indexOf(self.output)+1, self.readout)
            self.readout.setVisible(visible)
            if not self.compare_tab.isChecked():
                self.section.setMinimumHeight(112 if short else 170)
            self.spectrum.setMinimumHeight(112 if short else 170)
            self.spectrum.compact_legend(short)

    def _prepare_result(self):
        """Clear incompatible renderers only on a real method change."""
        key = (self.page, self.kind if self.page == SPECTRUM else None,
               self.tf_method.currentData() if self.page == SPECTRUM and self.kind == TIME_FREQ else None,
               self.pair.active)
        if self._visible_tool == key:
            return
        self._visible_tool = key
        if self.page in (MEASURE, REGION, SPECTRUM):
            self.output.setCurrentWidget(self.message)
            self.message.setText("正在计算…")
            for widget in (self.readout, self.summary, self.detail):
                widget.hide()
            self.info.clear()

    def _arrange_readings(self):
        """One stable footer for the current result, scale notes beside the input."""
        field, quality = self.page == WAVEFIELD, self.page == DIAGNOSTIC
        if self.wavefield:
            self.wavefield.readout.setVisible(field)
        if self.diagnostic:
            self.diagnostic.reading.setVisible(quality)
        if self.zero_offset is not None:
            self.zero_offset.guide.setVisible(self.page == ZERO_OFFSET)
            self.figure_button.setVisible(self.page != ZERO_OFFSET)
        if self.autocorr:
            self.autocorr.reading.setVisible(self.auto_signal)
        beside_input = ((field or quality or self.auto_signal or self.page == ZERO_OFFSET)
                        and not self.compare_tab.isChecked())
        if beside_input and self.column.indexOf(self.info) < 0:
            self.info.setFixedHeight(20)
            self.column.addWidget(self.info)
        elif not beside_input and self.bottom.indexOf(self.info) < 0:
            self.info.setFixedHeight(ROW_HEIGHT)
            self.bottom.insertWidget(0, self.info, 1)
        self.info.setVisible(not self.compare_tab.isChecked())

    def configure(self, *_):
        self._stop_preview()
        self._check_sampling()
        spectra = self.page == SPECTRUM
        if not spectra or self.kind in (BANDS, AUTO_CORR):
            self.readout.hide()
        self.pair.set_visible(False)
        if self.band_grid is not None and not (spectra and self.kind == BANDS):
            self.band_grid.release_images()
        if not spectra:
            self.links.bind(None)
        # These groups share the same row even when their body is created lazily.
        for btn in self.kinds.buttons():
            btn.setVisible(spectra and btn.isEnabled())
        for btn in self.methods.buttons():
            btn.setVisible(self.tools_tab.isChecked())
        quality = self.page == DIAGNOSTIC
        if quality and self.diagnostic is None:
            self._add_diagnostic()
        if self.diagnostic is not None:
            self.diagnostic.strip.setVisible(quality)
            self.diagnostic.sources.setVisible(quality and self.diagnostic.paired)
            if not quality:
                self.diagnostic.cancel()
        zero = self.page == ZERO_OFFSET
        if self.zero_offset is not None and not zero and self.zero_offset.key is not None:
            self.zero_offset.clear()
        compare = self.compare_tab.isChecked()
        if compare and not self.has_difference:
            self.correlation_tab.setChecked(True)
        diff = self.page == DIFFERENCE
        field = self.page == WAVEFIELD
        paired = compare and not diff
        unresolved = self.host.recovery.items
        self.pending_label.setVisible(bool(unresolved) and (compare or self.pair.selecting
                                                          or self.page in (REGION, DIAGNOSTIC)))
        if unresolved:
            self.pending_label.setText(f"{len(unresolved)} 份待恢复，请核对基准")
            self.pending_label.setToolTip("\n".join(m.entry.label() for m in unresolved))
        self.diff_tab.setVisible(compare and self.has_difference)
        self.correlation_tab.setVisible(compare)
        if self.wavefield is not None and not paired:
            if self.wavefield.pair_view is not None:
                self.wavefield.pair_view.leave()
            self.wavefield.pair_controls.hide()
        if not field and self.wavefield is not None and self.output.currentWidget() is self.wavefield:
            self.wavefield.cancel()
            self.output.setCurrentWidget(self.message)
        if self.wavefield is not None:
            self.wavefield.tools.setVisible(self.transform_tab.isChecked())
            self.wavefield.parameters.setVisible(field and not paired)
        self._prepare_result()
        self.range_bar.configure(self, measure=self.page == MEASURE, difference=diff or zero, paired=paired,
                                 bands=spectra and self.kind == BANDS)
        # 先腾出上一页的空间，再显示新工具栏，避免两个工具栏同时撑大窗口。
        if self.difference is not None and not diff:
            self.difference.footer.hide()
            self.difference.controls.hide()
        self.source.setVisible(not diff and (paired or self.source.count() > 1))
        self.single_name.setVisible(not compare and self.source.count() == 1)
        if self.source.count() == 1:
            self.single_name.setText(self.source_names[0])
        self.source_label.setVisible(not compare and (self.source.count() > 1 or quality and self.diagnostic.paired))
        self.source_label.setText("A 基准" if quality and self.diagnostic.paired else
                                  "基准数据" if self.page == REGION or paired else "当前数据")
        self.figure_button.setEnabled(False)
        handoff = getattr(self, "_handoff", None)
        self._handoff = None
        if diff:
            if handoff:
                slot = self.source.currentIndex()
                slots = self.host.render_slots()
                partner = next((s for s in slots if s != slot), None)
                if slot in slots and partner is not None:
                    self._comparison_pair = slot, partner
            self._arrange_readings()
            self.cycle.hide()
            self._show_difference()
            return
        if not paired:
            self.body.setCurrentIndex(0)
        i = self.source.currentIndex()
        ds = self.host.datasets[i]
        v = ds.vol
        switching = self._loaded is not None and i != self._loaded[0]
        aligned = (self._loaded is not None and self.compatible(v)
                   and (switching or not self.navigation.following))
        mode = self.mode if aligned else ds.mode
        if handoff and handoff.volume is v:
            mode = handoff.mode
            switching = False  # Do not overwrite the transferred position in bind().
        mode = self._analysis_mode(mode)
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
                self._windows = {}
                self._full_box = (0, cols-1, 0, rows-1)
                for j, widget in enumerate(self.bounds):
                    with QtCore.QSignalBlocker(widget):
                        widget.setRange(0, (cols, rows)[j//2]-1)
            self.source.setToolTip(ds.hint)
            self.labels = ("炮号" if mode == "recv" else "道号", "炮号" if mode == "time" else "采样点")
            self.yname.setText(self.labels[1])
            self._drawn = None
        self._load_slice(position)
        self.section.time_axis(self.labels, v.dt if self._time_known() else None,
                               in_seconds=spectra and self.kind == TIME_FREQ)
        self._color_section()
        wave = self.section.wave
        if wave and self.kind in (FK, FX, BANDS):
            self.kinds.button(AMPLITUDE).setChecked(True)
        self.box = self._windows.get(self._window_key(), self._full_box)
        for method in (FX, FK, BANDS):
            self.kinds.button(method).setEnabled(not wave)
            self.kinds.button(method).setVisible(spectra and not wave)
        self.pair.bind()
        comparing = self.pair.active
        self.links.bind(self.kind if spectra and not wave and (not comparing or self.kind == FX) else None)
        # Replace the single-spectrum selection tools in place with the comparison
        # readout. Keep the plotted area anchored when toggling A/B on and off.
        amp_pair = comparing and self.kind == AMPLITUDE and not wave
        self.pair_legend.setVisible(comparing and self.kind == FK)
        if amp_pair != getattr(self, "_summary_above", False):
            self._summary_above = amp_pair
            self.results_column.removeWidget(self.summary)
            self.summary.setMinimumHeight(ROW_HEIGHT if amp_pair else 0)
            if amp_pair:
                self.results_column.insertWidget(1, self.summary)
            else:
                self.results_column.insertWidget(self.results_column.indexOf(self.detail), self.summary)
        self.per_trace.setVisible(spectra and self.kind == FX and not comparing)
        if spectra and self.kind == BANDS:
            if self.band_grid is None:
                from .band_view import BandGrid
                self.band_grid = BandGrid(self)
                self.body.addWidget(self.band_grid)
            self.band_grid.bind()
            self.body.setCurrentWidget(self.band_grid)
        self.heading.setText("原始炮集" if zero else "原始波形" if wave else "原始剖面")
        self.select.setChecked(False)
        self.heading.setVisible(self.source.count() == 1 and not (quality and self.diagnostic.paired))
        self.scope.setVisible(spectra and self.kind == AMPLITUDE and not wave)
        self._time_frequency_controls()
        self.db.setVisible(spectra and self.kind in (TIME_FREQ, FK, FX) and not comparing)
        multiple = (spectra or zero or (field and not paired) or
                    (quality and not self.diagnostic.paired)) and self.source.count() > 1
        self.cycle.setVisible(multiple and not self.pair.selecting)
        if multiple:
            self.cycle.setText(f" 下一份   {i+1}/{self.source.count()}")
            # QAbstractButton.setText resets the shortcut when the counter changes.
            self.cycle.setShortcut("Ctrl+Tab")
        self.overlay.setVisible(spectra and multiple and self.kind == AMPLITUDE and not comparing)
        self.shared.setVisible(spectra and multiple and not comparing and (self.kind in (TIME_FREQ, FK)
                              or (self.kind == FX and not self.per_trace.isChecked())))
        self.signal_options.setVisible(spectra and not self.auto_signal and not
                                       (self.kind == AMPLITUDE and wave and not multiple))
        self.signal_parameter.setText(("叠加显示" if wave else "分析范围") if self.kind == AMPLITUDE
                                      else "时频方法" if self.kind == TIME_FREQ else "动态范围")
        if comparing and (wave or self.kind in (FX, FK)):
            self.signal_parameter.setText("查看频谱")
        self.xname.setText(self.labels[0])
        self.xname.setVisible(not wave)
        self.bounds[0].setVisible(not wave)
        for w in (self.xdash, self.bounds[1]):
            w.setVisible(not wave and not self.single)
        self.section.navigation(spectra, self.single, self.page in (REGION, WAVEFIELD, DIAGNOSTIC) and not paired,
                                trace_pick=paired or (spectra and self.kind == FX))
        if zero or quality:
            for widget in (self.readout, self.summary, self.detail):
                widget.hide()
        if zero:
            if self.zero_offset is None:
                from .zero_offset_panel import ZeroOffsetPanel
                self.zero_offset = ZeroOffsetPanel(self)
                self.output.addWidget(self.zero_offset)
            self.output.setCurrentWidget(self.zero_offset)
            self.zero_offset.bind()
        if quality:
            self.output.setCurrentWidget(self.diagnostic)
            self.diagnostic.bind()
        if field:
            if self.wavefield is None:
                self._add_field()
            for widget in (self.readout, self.summary, self.detail):
                widget.hide()
            self.output.setCurrentWidget(self.wavefield)
            self.wavefield.bind(self._comparison_pair[1] if self._comparison_pair else None)
            self._comparison_pair = None
        if self.auto_signal and self.autocorr is None:
            self._add_autocorrelation()
        self._arrange_readings()
        self.restore_fields()
        self.selection_mode()
        self.schedule()

    def _window_key(self):
        # The active trace follows the user. Only a tool's own gate can trim it.
        if self.page == SPECTRUM:
            return SPECTRA_TAB, self.kind, self.single
        return self.pages.checkedId(), self.page

    def set_bounds(self, bounds):
        self.box = bounds
        self._windows[self._window_key()] = bounds
        for w, v in zip(self.bounds, bounds):
            with QtCore.QSignalBlocker(w):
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
        sections = [self.section]
        if self.page == WAVEFIELD and self.section.trace_pick and self.wavefield.pair_view is not None:
            sections.append(self.wavefield.pair_view.other)
        for section in sections:
            section.selecting = active
            section.default_cursor = (Qt.CrossCursor if active or self.page == MEASURE
                                      else Qt.ArrowCursor)
            section.viewport().setCursor(section.default_cursor)
        if self.band_grid is not None:
            self.band_grid.selecting(active)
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
            elif self.page in (REGION, WAVEFIELD, DIAGNOSTIC):
                msg = "全范围"
            elif self.kind == FK or self.section.wave or not self.single:
                msg = "全范围"
            else:
                msg = "拖动选道"
            if self.mode != "time" and self._time_known():
                scale = self.vol.dt*1000
                duration = f"{y0*scale:g}–{y1*scale:g} ms"
                if limited and not self.select.isChecked():
                    msg += " · " + duration
                for i, y in ((2, y0), (3, y1)):
                    self.bounds[i].setToolTip(f"采样点 {y} · {y*scale:g} ms")
            else:
                for field in self.bounds[2:]:
                    field.setToolTip("")
        if self.page != MEASURE:
            self.range_bar.update_range(self, limited, msg)
        if self.instructions.full_text() != msg:
            self.instructions.setText(msg)

    def clear_selection(self):
        if self.page == MEASURE:
            self.points = []
        else:
            self.set_bounds((0, self.section.cols-1, 0, self.section.rows-1))
            if not style.reduce_motion:
                self.reset_sweep.stop()
                self.reset_sweep.start()
        self.configure()

    def pick(self, pos):
        if self.page == MEASURE:
            if len(self.points) == 2:
                self.points = []
            self.points.append(pos)
            self.schedule()
        elif self.page == SPECTRUM and self.kind == FX:
            self.links.select_trace(pos[0])
        elif self.page == SPECTRUM and self.kind not in (FK, BANDS):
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

    def _draft_region(self, bounds):
        if self.page not in (SPECTRUM, WAVEFIELD, DIAGNOSTIC):
            return
        self._set_region(bounds)
        self.restore_fields()
        self.schedule()

    def _set_region(self, bounds):
        a, b, _, _ = bounds
        self.trace = (a+b)//2
        if self.page == SPECTRUM and self.kind == AMPLITUDE:
            with QtCore.QSignalBlocker(self.scope):
                self.scope.setCurrentIndex(int(b > a))
        self.set_bounds(bounds)

    def select_region(self, bounds):
        if self.live_field_region and self.wavefield.paired:
            # The drag already updated both sections. Avoid rebinding the pair
            # and losing a complete frame when the last mouse position matches.
            self.select.setChecked(False)
            if bounds != self.selection:
                self._draft_region(bounds)
            return
        self._set_region(bounds)
        self.configure()

    def _mark_selection(self):
        bounds = self.box
        if self.single:
            bounds = (self.trace, self.trace, *bounds[2:])
        self.selection = bounds
        self._selection_hint()
        if self.page == ZERO_OFFSET:
            self.zero_offset.mark()
            return
        window = None if self.page == MEASURE else bounds
        if self.single and bounds[2:] == (0, self.section.rows-1):
            window = None
        linked_trace = self.page == SPECTRUM and self.kind == FX
        self.section.mark(window,
                          self.trace if self.single or linked_trace else None,
                          self.points if self.page == MEASURE else [])

    def schedule(self, *_):
        if self._scrubbing:
            self._stop_preview()
            self._load_slice(self.index.value())
            self._color_section()
        self._mark_selection()
        if self.section_drag is None:
            self._cancel_region()
        caption = {MEASURE: "导出测量", REGION: "导出统计"}.get(self.page, "导出频谱")
        if self.page == ZERO_OFFSET:
            caption = "导出剖面"
            self._enable_outputs(False)
        if self.page == SPECTRUM:
            caption = ("导出频谱", "导出时频图", "导出 f-k 谱", "导出自相关", "导出 f-x 谱", "导出分频")[self.kind]
            if self.pair.active:
                caption = "导出对比"
                self._enable_outputs(False)
        if self.page == WAVEFIELD:
            self.wavefield.invalidate()
            caption = ("导出对比" if self.pair.field_active else "导出时移" if self.wavefield.paired else
                       "导出属性" if self.wavefield.attributes else "导出变换")
        if self.morlet_omega is not None:
            self._enable_outputs(False)
        if self.page == DIAGNOSTIC:
            from .diagnostic_panel import SHOTS
            caption = "导出曲线" if self.diagnostic.kind == SHOTS else "导出分布图"
            self._enable_outputs(False)
        if self.action.text() != caption:
            self.action.setText(caption)
        self.feedback_timer.stop()
        self.open_folder.hide()
        if self.section_drag is None:
            self.feedback.clear()
        self.generation += 1
        if self.live_field_region or (self.page in (SPECTRUM, DIAGNOSTIC) and self.section.drag is not None):
            delay = 45 if self.transform_tab.isChecked() else 25
            if not self.timer.isActive() or self.timer.remainingTime() > delay:
                self.timer.start(delay)
        elif self.page == WAVEFIELD or not self.timer.isActive():
            self.timer.start(90)

    def _show_pending_region(self):
        if self._roi_pending and self.section.drag is None:
            self.feedback.setText("正在更新选区…")

    def _cancel_region(self):
        if self._roi_pending:
            self._region_notice.stop()
            self.feedback.clear()
            self.roi_worker.cancel()
            self._roi_pending = False

    def _queue_region(self):
        bounds, generation = self.selection, self.generation
        regions, skipped = self._regions_at(self._drawn)
        spacing = calibration.axes(self.vol, self.mode)[0]
        signature = self._spectrum_key(bounds, regions, spacing)
        self._roi_pending = True
        if self.section.drag is None:
            self._enable_outputs(False)
            self._region_notice.start()

        def publish(result):
            current = self.generation == generation
            if current:
                self._roi_pending = False
                self._region_notice.stop()
                if self.section.drag is None:
                    self.feedback.clear()
            if not current:
                # A slightly older rectangle is useful while dragging. A result
                # for a different transform, grid or source pair never is.
                if self.section.drag is None or self.page != SPECTRUM:
                    return
                latest, _ = self._regions_at(self._drawn)
                if signature != self._spectrum_key(bounds, latest, calibration.axes(self.vol, self.mode)[0]):
                    return
            if isinstance(result, Exception):
                if current and self.section.drag is None:
                    self.show_message(str(result) or "计算失败，请缩小选区。")
                return
            self.refresh((regions, skipped, result), drawn_bounds=bounds)
            if not current or self.section.drag is not None:
                self._ready_generation = -1
                self.feedback.setText("预览" if current else "正在更新选区…")

        self.roi_worker.submit(self._spectrum_work(regions), publish)

    def _finish_adjustment(self):
        if self.page == DIAGNOSTIC:
            self.refresh()
            return
        if self.page == WAVEFIELD:
            self.timer.stop()
            self._cancel_region()
            if self.wavefield.paired and (self.wavefield.pending or self.wavefield.commit_gate()):
                return
            if not self.wavefield.release_radon() and self._ready_generation != self.generation:
                self.wavefield.compute()
            return
        if self.page == SPECTRUM:
            self.timer.stop()
            self.feedback.clear()
            self._cancel_region()
            regions, _ = self._regions_at(self._drawn)
            if (self._spectra and self._spectra[0][:4] == (self.kind, self.mode, self._drawn, self.selection)
                    and tuple(regions) == self._spectra[0][4]):
                self.refresh()
            elif sum(a.size for a in regions.values()) >= 300_000:
                self._queue_region()
            else:
                self.refresh()
            return
        if self.timer.isActive() and self.page != DIFFERENCE:
            self.refresh()

    def _mark_ready(self):
        if self.page == SPECTRUM and self.section.drag is not None:
            self._ready_generation = -1
            return
        self._ready_generation = self.generation
        self._enable_outputs(True)

    def _enable_outputs(self, ready):
        self.action.setEnabled(ready)
        # The studio edits seismic sections. Processed maps, curves and tables
        # remain available on the adjacent export / copy button.
        diff = self.page == DIFFERENCE
        supported = diff or (not self.section.wave and self.source.currentIndex() in self.host.render_slots())
        self.figure_button.setEnabled(ready and supported and self.page != ZERO_OFFSET)
        if self.page == ZERO_OFFSET:
            tip = "使用「导出剖面」保存全部炮的图像或原始振幅矩阵。"
        elif not supported:
            tip = "科研绘图需要二维剖面。当前波形的分析结果可直接导出。"
        elif diff:
            tip = "绘制两幅原始剖面和差值，沿用当前顺序、视野和色限。"
        elif self.pair.selecting:
            tip = "按共同选区排版 A、B 两幅原始剖面。分析图与计算结果请用「导出对比」。"
        elif self.page == WAVEFIELD and self.wavefield.paired:
            tip = "按共同选区绘制 A、B 两幅原始剖面。互相关图和逐道时移请用「导出时移」。"
        else:
            tip = "在科研绘图中排版当前切片的原始剖面，优先采用框选范围。分析结果可用右侧按钮保存。"
        self.figure_button.setToolTip(tip)
        self.figure_button.setAccessibleDescription(tip)

    def ensure_result(self):
        """Flush pending edits before using a result, even from the export menu."""
        if self._sampling != self._sampling_signature():
            self.sync_display()
            return False
        if self._roi_pending or self.section_drag is not None:
            return False
        if self._scrubbing:
            self._navigate()
        if self.page != DIFFERENCE and self.timer.isActive():
            self.refresh()
        return self.result_current()

    def result_current(self):
        """Read-only guard shared by file, clipboard and studio exports."""
        if (self._scrubbing or self._roi_pending or self.section_drag is not None
                or self._sampling != self._sampling_signature() or not self.action.isEnabled()):
            return False
        if self.page == DIFFERENCE:
            pair = self.difference
            return (pair is not None and pair.delta is not None
                    and pair.position == self.index.value() and pair._state == pair._signature())
        if self.page == DIAGNOSTIC and self.diagnostic.previewing:
            return False
        return (self._ready_generation == self.generation and self._drawn == self.index.value()
                and not self.timer.isActive())

    def exported(self, path):
        self._export_folder = path.parent
        self.open_folder.setToolTip(str(path))
        self.notify_success("已导出")
        self.open_folder.show()
        self.feedback_timer.start(5500)

    def _show_export_folder(self):
        url = QtCore.QUrl.fromLocalFile(str(self._export_folder))
        if not QtGui.QDesktopServices.openUrl(url):
            QtWidgets.QMessageBox.information(self, "导出位置", str(self._export_folder))

    def notify_success(self, message):
        self.open_folder.hide()
        self.feedback.setText(message)
        self.feedback_timer.start(1600)

    def _regions_at(self, position):
        a, b, c, d = self.selection
        i = self.source.currentIndex()
        regions = {i: self.vol.slice_view(self.mode, position)[c:d+1, a:b+1]}
        if self.pair.active:
            return self.pair.regions(position, regions)
        skipped = {}
        compare = self.overlay if self.kind == AMPLITUDE else self.shared
        if self.page == REGION or (not self.auto_signal and self.kind != BANDS
                                  and not (self.kind == FX and self.per_trace.isChecked()) and compare.isChecked()):
            for j, other in enumerate(self.host.datasets):
                if j == i:
                    continue
                reason = grid_mismatch(self.vol, other.vol, operation="联合分析")
                if reason:
                    skipped[str(j+1)] = f"数据 {j+1} · {other.display_name}  {reason}"
                    continue
                plane = other.vol.slice_view(self.mode, position)
                regions[j] = plane[c:d+1, a:b+1]
        if self.page in (SPECTRUM, REGION):
            # The reference changes the comparison, never the source order.
            regions = dict(sorted(regions.items()))
        return regions, skipped

    def _time_known(self):
        return calibration.step(self.vol, "time") is not None

    def _spectrum_work(self, regions, *, reuse=True):
        if self.auto_signal:
            trace = regions[self.source.currentIndex()][:, 0]
            return lambda check: calc.autocorrelation(trace, check)
        dt = self.vol.dt if self._time_known() else 1.
        args = dict(amplitude=self.kind == AMPLITUDE, time_frequency=self.kind == TIME_FREQ,
                    start=self.selection[2], length=self.length.currentData(),
                    morlet_omega=self.morlet_omega,
                    fx_start=self.selection[0] if self.kind == FX else None,
                    spacing=calibration.axes(self.vol, self.mode)[0])
        if self.pair.active:
            previous = None
            if reuse and self._spectra:
                key, old = self._spectra
                now = self._spectrum_key(self.selection, regions, args["spacing"])
                if (key[-1] is not None and key[:4] == now[:4] and key[5:-1] == now[5:-1]
                        and set(key[4]) == set(now[4])):
                    previous = old
            return self.pair.work(regions, dt, args, previous=previous)
        return spectrum_work(regions, dt, **args, per_trace=self.per_trace.isChecked(),
                             edges=self.band_grid.edges if self.kind == BANDS else None)

    def refresh(self, prepared=None, *, drawn_bounds=None):
        if self._check_sampling():
            self.configure()
            prepared = drawn_bounds = None
        if drawn_bounds is None:
            self.timer.stop()
        if self.page == DIFFERENCE:
            self.difference.sync()
            return
        if self.page == ZERO_OFFSET:
            self.zero_offset.compute()
            return
        if self.page == DIAGNOSTIC:
            from .diagnostic_panel import SHOTS
            if self.section_drag is not None:
                if self.diagnostic.kind == SHOTS:
                    self.feedback.setText("松开后逐炮计算")
                else:
                    self.diagnostic.preview_current()
                return
            self.feedback.clear()
            self.diagnostic.compute()
            return
        if self.page == WAVEFIELD:
            if self.live_field_region:
                self.wavefield.preview_region()
            else:
                self.wavefield.compute()
            return
        if self.pair.active and self.pair.reason:
            self.show_message(self.pair.reason)
            return
        if (prepared is None and self.page == SPECTRUM and
                (self.pair.active or self.morlet_omega is not None or self.kind in (FX, BANDS))):
            # CWT work scales with output pixels, not just input sample count.
            # Switching between already aligned sources can reuse the whole bank.
            regions, _ = self._regions_at(self._drawn)
            key = self._spectrum_key(self.selection, regions, calibration.axes(self.vol, self.mode)[0])
            if self._spectra is None or self._spectra[0] != key:
                self._queue_region()
                return
        if self.section.drag is not None and prepared is None:
            if self.page == SPECTRUM:
                self._queue_region()
                return
            a, b, c, d = self.selection
            # Don't start a modal progress dialog while the plot owns the mouse.
            if (b-a+1)*(d-c+1)*len(self.host.datasets) >= 300_000:
                self.feedback.setText("松开后更新结果")
                self.timer.start(90)
                return
        if self.feedback.text() == "松开后更新结果":
            self.feedback.clear()
        self.readout.setVisible(self.page == SPECTRUM and self.kind not in (AUTO_CORR, BANDS))
        self.detail.setVisible(self.page != SPECTRUM)
        self.summary.setVisible(self.page != SPECTRUM or self.kind in (TIME_FREQ, FK, FX) or self.pair.active)
        self.summary.clear()
        self.detail.clear()
        self.info.clear()
        v = self.vol
        spacing = calibration.axes(v, self.mode)[0]
        known = self._time_known()
        self.dt = v.dt if known else 1.
        self.unit = "Hz" if known else "周/采样"
        if self.mode != "time":
            self.info.setText(f"原始采样    ·    Δt {self.dt*1000:g} ms" if self.unit == "Hz" else "按采样索引")
            if not self.section.wave:
                self.info.setText(self.info.text() +
                                  (f"    ·    Δx {spacing:g} m" if spacing else "    ·    空间按索引"))
        else:
            self.info.setText("时间切片    ·    原始采样")
        self.info.setToolTip("物理量按主工作区标尺计算")
        try:
            if self.page == MEASURE:
                self.measure()
            else:
                self._displayed_bounds = drawn_bounds or self.selection
                a, b, c, d = self._displayed_bounds
                i = self.source.currentIndex()
                if prepared is None:
                    self.regions, skipped = self._regions_at(self._drawn)
                    result = None
                else:
                    self.regions, skipped, result = prepared
                if skipped:
                    self.info.setText(self.info.text() + "    ·    网格不匹配，跳过数据 " + "、".join(skipped))
                    self.info.setToolTip(self.info.toolTip() + "\n" + "\n".join(skipped.values()))
                self.caption = (f"数据 {i+1}    {self.slice_label.text()} = {self._drawn}    "
                                f"{self.labels[0]} {a}–{b}    {self.labels[1]} {c}–{d}")
                if self.page == REGION:
                    self.statistics(result)
                else:
                    self.compute_spectrum(self.regions[i], spacing, result)
        except (ValueError, MemoryError, tasks.Cancelled) as exc:
            self.show_message(str(exc) or "计算已取消或内存不足，请缩小选区。")

    def show_message(self, msg):
        if self.page == SPECTRUM:
            self.links.invalidate()
            if self.kind == BANDS and self.band_grid:
                self.band_grid.notice(msg)
        self.summary.clear()
        self.detail.clear()
        self.readout.hide()
        self.readout.key = None
        self.output.setCurrentWidget(self.message)
        if self.auto_signal and self.autocorr is not None:
            self.autocorr.reading.clear()
        self.message.setText(msg)
        self._enable_outputs(False)

    def compute(self, work):
        if sum(v.size for v in self.regions.values()) < 300_000:
            return work(lambda: None)
        generation = self.generation
        result = tasks.run_offthread(lambda ctx: work(ctx.check), parent=self, label="正在计算选区…")
        if generation != self.generation:
            self.timer.start(90)
            raise tasks.Cancelled()
        return result

    def _spectrum_key(self, bounds, regions, spacing):
        dt = self.vol.dt if self._time_known() else 1.
        method = ("morlet", self.morlet_omega) if self.morlet_omega else self.length.currentData()
        if self.kind == FX:
            method = self.per_trace.isChecked()
        elif self.kind == BANDS:
            method = self.band_grid.edges
        return self.kind, self.mode, self._drawn, bounds, tuple(regions), method, dt, spacing, self.pair.key

    def spectral_result(self, spacing, prepared):
        # Keep just the current selection. Switching between aligned sources
        # reuses its transforms and their common reference.
        key = self._spectrum_key(self._displayed_bounds, self.regions, spacing)
        if prepared is not None:
            self._spectra = key, prepared
        elif self._spectra is None or self._spectra[0] != key:
            self._spectra = key, self.compute(self._spectrum_work(self.regions))
        return self._spectra[1]

    def compute_spectrum(self, section, spacing, prepared=None):
        dt, unit = self.dt, self.unit
        active = self.source.currentIndex()
        regions = self.regions
        if self.pair.active:
            self.pair.draw(self.spectral_result(spacing, prepared), spacing)
            return
        if self.kind == BANDS:
            self.band_grid.display(self.spectral_result(spacing, prepared)[0])
            self.caption = "频带分解 · " + self.caption
            self._mark_ready()
            return
        if self.auto_signal:
            result = self.spectral_result(spacing, prepared)
            self.autocorr.display(result, section[:, 0], self._displayed_bounds[2],
                                  self.dt*1000 if self._time_known() else None,
                                  moving=self.section.drag is not None or self._scrubbing)
            self.info.setText(self.info.text()+"    ·    去均值，零延迟归一化")
            self.caption = "单道自相关    ·    "+self.caption
            self.output.setCurrentWidget(self.autocorr)
            self._mark_ready()
            return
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
                name = "Morlet CWT" if self.morlet_omega else "STFT"
                summary = f"{self.labels[0]} {self._displayed_bounds[0]}    ·    "
                if self.morlet_omega:
                    summary += (f"ω₀ {self.morlet_omega}    ·    {spec.freq[0]:.3g}–{spec.freq[-1]:.4g} {unit}"
                                "    ·    留意边缘效应")
                    detail = "选区去均值，复 Morlet 小波。距边界小于 √2 倍尺度的读数标记为边缘。"
                else:
                    summary += f"{round(1/(dt*spec.freq[1]))} 点 Hann 窗"
                    detail = "逐窗去均值，横轴为窗中心"
            elif self.kind == FX:
                name = "f-x 谱"
                axis = (self.labels[0], "")
                summary = f"{len(spec.x)} 道  ·  " + ("逐道峰值 0 dB" if self.per_trace.isChecked() else "点击频谱定位道")
                detail = "逐道去均值，Hann 窗，沿时间轴计算单边振幅谱"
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
            normalized = self.kind == FX and self.per_trace.isChecked()
            if normalized:
                detail += "    ·    逐道峰值归一化"
            elif multi:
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
            self.info.setText(self.info.text() + ("    ·    逐道峰值 0 dB" if normalized else
                                            "    ·    共同峰值 0 dB" if multi else "    ·    本图峰值 0 dB"))
        self.caption = name + "    " + self.caption
        self.output.setCurrentWidget(self.spectrum)
        self.links.rendered()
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
                            else "按各轴可用单位显示差值")

    def statistics(self, results=None):
        regions = self.regions
        ref = self.source.currentIndex()
        if results is None:
            results = self.compute(statistics_work(regions, ref))
        self._stats_by_volume = {id(self.host.datasets[i].vol): row
                                 for i, row in zip(regions, results)}
        self.caption = "基准 · " + self.caption
        headers = [("基准 · " if k == ref else "") + self.names[k] for k in regions]
        self.show_table(["统计项"] + headers, results, list(regions), ref)
        self.summary.setText(self.caption)
        self.detail.hide()

    def show_table(self, headers, data, indices=(), ref=None):
        self.output.setCurrentWidget(self.table)
        self.table_headers = headers
        hints = [self.host.datasets[k].hint for k in indices]
        self.table.display(headers, data, indices, ref, hints)
        rows = ["\t".join(headers), *("\t".join(row) for row in self.table.export_rows)]
        self.clipboard_text = "\n".join([self.caption, *rows])
        self._mark_ready()

    def _difference_ready(self, ready):
        if self.page == DIFFERENCE:
            self._stop_preview()
            self.feedback.clear()
            if self.action.text() != "导出差值":
                self.action.setText("导出差值")
            self._enable_outputs(ready)

    def _export_menu(self):
        from .analysis_export import save
        from .analysis_png import png_option
        self.menu.clear()
        only = ("仅分析结果 · PNG", "result")
        marked = ("带标记的组合图 · PNG", "marked")
        if self.page == ZERO_OFFSET:
            choices = [("全部炮剖面 · PNG", "png"), ("原始振幅与炮道对应表 · NPY + JSON", "npy")]
        elif self.page == DIAGNOSTIC:
            from .diagnostic_panel import SHOTS
            if self.diagnostic.kind == SHOTS:
                choices = [("误差与相关曲线 · PNG", "png"), ("逐炮指标 · CSV", "csv")]
            else:
                choices = [("剖面与分布图 · PNG", "png"), only, ("矩阵与坐标 · NPY + JSON", "npy")]
        elif self.auto_signal:
            choices = [("波形与自相关 · PNG", "png"), only, marked, ("自相关曲线 · CSV", "csv")]
        elif self.page == SPECTRUM:
            svg = ("矢量图 · SVG", "svg")
            if self.pair.active:
                numeric = (("两份振幅与对比结果 · CSV", "csv") if self.kind == AMPLITUDE else
                           ("对比矩阵与坐标 · NPY + JSON", "npy"))
                choices = [("A、B 与对比结果 · PNG", "png"), only, numeric]
            elif self.kind == BANDS:
                choices = [("四图分频对比 · PNG", "png"), ("低中高频分量 · NPY + JSON", "npy")]
            elif self.kind == AMPLITUDE:
                choices = [("振幅谱 · PNG", "png"), svg, ("振幅数据 · CSV", "csv"),
                           ("原始数据与振幅谱 · PNG", "combined")]
                if self.selection[0] != self.selection[1]:
                    choices.append(marked)
            else:
                title = {TIME_FREQ: "波形与时频图", FK: "剖面与 f-k 谱", FX: "剖面与 f-x 谱"}[self.kind]
                choices = [(title+" · PNG", "png"), only]
                if self.kind in (FK, FX):
                    choices.append(marked)
                choices.extend([svg, ("频谱矩阵与坐标 · NPY + JSON", "npy")])
            if self.links.component is not None:
                choices += [("原始与筛选分量 · PNG", "component"), ("筛选分量 · NPY + JSON", "component_npy")]
        elif self.page == DIFFERENCE:
            choices = [("三图对比 · PNG", "triple"), ("仅差值图 · PNG", "png"),
                       ("导出差值数据 · NPY + JSON", "npy")]
        elif self.pair.field_active:
            choices = [("A、B 与差值 · PNG", "png"), ("仅差值图 · PNG", "result"),
                       ("差值矩阵与坐标 · NPY + JSON", "npy")]
        elif self.page == WAVEFIELD:
            title = "三图对比" if self.wavefield.paired else "剖面与结果"
            choices = [(title+" · PNG", "png"), only, marked]
            if self.wavefield.attributes:
                choices.append(("全部瞬时属性（2×2） · PNG", "attributes"))
            choices.append(("矩阵与坐标 · NPY + JSON", "npy"))
            if self.wavefield.paired:
                choices.append(("逐道时移与增益 · CSV", "csv"))
        else:
            title = "测量线与结果" if self.page == MEASURE else "区域统计表"
            choices = [(title+" · PNG", "png"), ("复制结果", "copy")]
            if self.page == REGION:
                choices.append(("区域统计表 · CSV", "csv"))
        for label, kind in choices:
            self.menu.addAction(label).triggered.connect(
                lambda checked=False, k=kind: self._copy_result() if k == "copy" else save(self, k))
        self.menu.addSeparator()
        for key, name in (("bare", "PNG 仅保留图表"), ("theme", "PNG 背景跟随软件主题")):
            item = self.menu.addAction(name)
            item.setCheckable(True)
            item.setChecked(png_option(self, key))
            item.toggled.connect(lambda enabled, k=key: self._set_png_option(k, enabled))

    def _set_png_option(self, key, enabled):
        setattr(self, "_png_"+key, enabled)
        if self.host.tools.persist:
            self.host._settings.setValue("analysis/png_"+key, enabled)

    def _figure_bounds(self):
        # Section samples are centered on integers, while the studio takes
        # pixel edges. A single trace constrains time only, never a 1-column image.
        x, y = ([v+.5 for v in axis] for axis in self.section.vb.viewRange())
        a, b, c, e = self.selection
        if self.single:
            if (c, e) != (0, self.section.rows-1):
                y = [c, e+1]
        elif self.page != MEASURE and self.selection != self._full_box:
            x, y = [a, b+1], [c, e+1]
        return x, y

    def _figure(self):
        if not self.ensure_result() or not self.figure_button.isEnabled():
            return
        diff = self.page == DIFFERENCE
        if diff:
            pair = self.difference
            slots = pair.indices
            mode = pair.sources[slots[0]].mode
            view = dict(bounds=pair.views[0].viewRange(), cmap=pair.cmap,
                        original=tuple(map(float, pair.original_levels)),
                        delta=tuple(map(float, pair.bar.levels)))
        else:
            i = self.source.currentIndex()
            if self.pair.selecting:
                slots = self.pair.indices
            elif self.page == WAVEFIELD and self.wavefield.paired:
                slots = (i, self.wavefield.target.currentData())
            elif self.page == DIAGNOSTIC and self.diagnostic.paired:
                slots = (i, self.diagnostic.target.currentData())
            elif self.page == REGION or (self.page == SPECTRUM and self.kind == AMPLITUDE):
                slots = tuple(self.regions)
            else:
                slots = (i,)
            mode = self.mode
            view = dict(bounds=self._figure_bounds(), cmap=self.host._display_settings().cmap,
                        original=tuple(map(float, self.host._clim)))
        self.host.export_service.open_dialog(analysis=dict(
            slots=slots, position=self.index.value(), mode=mode, difference=diff, analysis_view=view))

    def _copy_result(self):
        if self.ensure_result():
            QtWidgets.QApplication.clipboard().setText(self.clipboard_text)
            self.notify_success("已复制")

    def export(self):
        from .analysis_export import save
        save(self, "triple" if self.page == DIFFERENCE else "png")
