"""左侧设置卡片的构建：数据、剖切、密度、波形、对比与线型。"""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .volume import SLICE_LABELS
from .widgets import (ActionButton, ColormapCombo, DisclosureButton, DisclosurePanel, FoldCard, MarkedCheckBox,
                      ScaleSpinBox,
                      SegmentedControl, SliderRow, VariableTable,
                      WheelSafeComboBox, WheelSafeDoubleSpinBox,
                      WheelSafeSpinBox)


# 抽稀上限：显示名 → 每边最多像素（0 表示不抽稀）
DOWNSAMPLE = [("不抽稀", 0), ("4096", 4096), ("2048", 2048), ("1024", 1024), ("512", 512)]
CLIM_MODES = [("自动", "auto"), ("P95", "p95"), ("P98", "p98"),
              ("P99", "p99"), ("手动", "manual")]
AGC_WINDOWS = [("整道", 0), ("11 点", 11), ("21 点", 21), ("51 点", 51),
               ("101 点", 101), ("201 点", 201), ("301 点", 301),
               ("501 点", 501), ("1001 点", 1001)]


def confirm_scale_overrides(parent, changes):
    """Ask once before replacing any differing file intervals in a batch."""
    lines = []
    for number, header, old, new, axes in changes:
        parts = []
        for i in axes:
            if header[i] is None or new[i] in (old[i], header[i]):
                continue
            factor, unit = (1000, "ms") if i == 0 else (1, "m")
            parts.append(f"{('dt', 'dx', 'ds')[i]} {old[i]*factor:g} → {new[i]*factor:g} {unit}")
        if parts:
            lines.append(f"数据 {number}    " + "，".join(parts))
    if not lines:
        return True
    box = QtWidgets.QMessageBox
    return box.question(parent, "覆盖文件标尺？",
                        "以下间隔与文件记录不同，仅修改工作区，不重采样。\n\n"
                        + "\n".join(lines) + "\n\n确定继续应用？",
                        box.Yes | box.Cancel, box.Cancel) == box.Yes


class SettingsCards:
    """每张卡片只负责把控件建出来并赋给宿主；业务逻辑仍在主窗口。"""

    def __init__(self, host) -> None:
        self.host = host

    def _fill_data_card(self, card: FoldCard) -> None:
        """「数据」：数据从哪来、物理标尺是多少。"""
        lay = card.body

        self.host.sources = QtWidgets.QWidget()
        self.host.source_rows = QtWidgets.QVBoxLayout(self.host.sources)
        self.host.source_rows.setContentsMargins(0, 0, 0, 0)
        self.host.source_rows.setSpacing(4)
        self.host.sources.hide()
        lay.addWidget(self.host.sources)
        self.host.table = VariableTable(compact=True)
        self.host.table.setMinimumHeight(86)
        self.host.table.hide()
        self.host.table.itemSelectionChanged.connect(self.host._on_variable_selected)
        self.host.table.itemDoubleClicked.connect(lambda _i: self.host.dataset_service.use_selected())
        lay.addWidget(self.host.table)

        self.host.btn_load = QtWidgets.QPushButton("替换当前")
        self.host.btn_load.setObjectName("Ghost")
        self.host.btn_load.setEnabled(False)
        self.host.btn_load.clicked.connect(lambda: self.host.dataset_service.use_selected(replace=True))
        self.host.btn_load.hide()
        actions = QtWidgets.QHBoxLayout()
        self.host.btn_variable_compare = QtWidgets.QPushButton("＋ 对比")
        self.host.btn_variable_compare.setObjectName("Primary")
        self.host.btn_variable_compare.clicked.connect(lambda: self.host.dataset_service.use_selected())
        self.host.btn_variable_compare.hide()
        actions.addWidget(self.host.btn_load, 1)
        actions.addWidget(self.host.btn_variable_compare, 1)
        lay.addLayout(actions)

        self.host.src_info = QtWidgets.QLabel("尚未载入数据")
        self.host.src_info.setObjectName("Hint")
        self.host.src_info.setWordWrap(True)
        lay.addWidget(self.host.src_info)
        actions = QtWidgets.QHBoxLayout()
        self.host.btn_values = QtWidgets.QPushButton("查看变量值")
        self.host.btn_values.setObjectName("Ghost")
        self.host.btn_values.hide()
        self.host.btn_values.clicked.connect(lambda: self.host.tools.show_values())
        actions.addWidget(self.host.btn_values, 1)
        self.host.btn_scales = DisclosureButton("物理标尺")
        self.host.btn_scales.setToolTip("设置当前数据的采样间隔、检波器间距和炮点间距")
        actions.addWidget(self.host.btn_scales, 1)
        section = QtWidgets.QVBoxLayout()
        section.setSpacing(0)
        section.addLayout(actions)
        lay.addLayout(section)
        scales = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(scales)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(5)
        section.addWidget(DisclosurePanel(self.host.btn_scales, scales))
        self.host.spin_dt = self.host._spin(0.000001, 1.0, 0.001, 6, " s", scale=True)
        self.host.spin_dx = self.host._spin(0.01, 10000.0, 12.5, 3, " m", scale=True)
        self.host.spin_ds = self.host._spin(0.01, 10000.0, 25.0, 3, " m", scale=True)
        self.host.scale_actions = []
        self.host.scale_labels = []
        for i, (name, w) in enumerate([("时间 dt", self.host.spin_dt),
                                       ("道距 dx", self.host.spin_dx),
                                       ("炮距 ds", self.host.spin_ds)]):
            lab = QtWidgets.QLabel(name)
            lab.setObjectName("Hint")
            grid.addWidget(lab, i, 0)
            grid.addWidget(w, i, 1)
            action = QtWidgets.QPushButton()
            action.setObjectName("ScaleOrigin")
            # Keep the spin boxes still when a preset becomes a manual override.
            action.setIconSize(QtCore.QSize(15, 15))
            action.setMinimumWidth(action.fontMetrics().horizontalAdvance("手动") + 34)
            action.clicked.connect(lambda checked=False, k=i: self.host._choose_scale(k))
            grid.addWidget(action, i, 2)
            self.host.scale_actions.append(action)
            self.host.scale_labels.append(lab)
        # 改完立刻生效（原先改了要重新载入才看得出差别），并同步三视图的标尺
        for w in (self.host.spin_dt, self.host.spin_dx, self.host.spin_ds):
            w.editingFinished.connect(self.host._apply_scales)
            w.stepped.connect(self.host._apply_scales)
        tools = QtWidgets.QHBoxLayout()
        tools.setSpacing(4)
        grid.addLayout(tools, 3, 0, 1, 3)
        self.host.confirm_scales = ActionButton("启用参考值")
        self.host.confirm_scales.setToolTip("将当前数据未设置的标尺按参考值手动设定")
        self.host.confirm_scales.clicked.connect(self.host._confirm_scales)
        self.host.apply_all_scales = ActionButton("应用到全部")
        self.host.apply_all_scales.setToolTip("仅复制已启用轴的标尺。保留原始文件和采样值。")
        self.host.apply_all_scales.clicked.connect(self.host._apply_all_scales)
        self.host.undo_scales = ActionButton("撤销")
        self.host.undo_scales.setToolTip("恢复上次批量应用之前的各份标尺")
        self.host.undo_scales.clicked.connect(self.host._undo_scales)
        for button in (self.host.confirm_scales, self.host.apply_all_scales, self.host.undo_scales):
            button.setObjectName("Ghost")
            button.setStyleSheet("QPushButton { padding: 4px 5px; }")
            tools.addWidget(button)
        self.host._scale_undo = None

    @staticmethod
    def _spin(lo: float, hi: float, val: float, decimals: int,
              suffix: str, *, scale=False) -> QtWidgets.QDoubleSpinBox:
        box = ScaleSpinBox() if scale else WheelSafeDoubleSpinBox()
        box.setDecimals(decimals)
        box.setRange(lo, hi)
        if scale:
            box.setKeyboardTracking(False)
            box.setToolTip("按末位非零数字增减。可直接输入数值，按 Enter 生效。")
        box.setValue(val)
        box.setSuffix(suffix)
        box.setSingleStep(10 ** (-decimals))
        box.setMinimumWidth(96)
        return box

    def _fill_compare_card(self, card: FoldCard) -> None:
        """多数据对比：切换当前数据、决定是否同步剖面参数与目标道。"""
        lay = card.body

        # 数据卡被收起或从左栏移除时，仍能在对比卡切换数据源。
        self.host.dataset_combo = WheelSafeComboBox()
        self.host.dataset_combo.setAccessibleName("当前数据")
        self.host.dataset_combo.currentIndexChanged.connect(self.host._on_active_changed)
        lay.addWidget(self.host.dataset_combo)

        self.host.chk_sync = MarkedCheckBox("同步切片与目标道")
        self.host.chk_sync.setChecked(True)
        self.host.chk_sync.toggled.connect(self.host._on_sync_toggle)
        lay.addWidget(self.host.chk_sync)
        probe = self.host.chk_probe = MarkedCheckBox("鼠标位置联动")
        probe.setToolTip("在切片、位置和网格一致的其他剖面上，用空心圈标出鼠标对应的采样点。保留各图的选道和缩放。")
        probe.toggled.connect(self.host.probe.invalidate)
        lay.addWidget(probe)
        highlight = self.host.chk_highlight = MarkedCheckBox("高亮当前剖面")
        highlight.setToolTip("为当前数据的剖面添加彩色边框和标题底色。关闭时仍可在数据列表中查看当前项。")
        highlight.toggled.connect(self.host._sync_section_highlight)
        lay.addWidget(highlight)
        shared = self.host.chk_common = MarkedCheckBox("仅播放共同范围")
        shared.setToolTip("按切片索引限制到最短的可滚动记录，固定切片保持不动。")
        shared.hide()
        shared.toggled.connect(self.host._common_changed)
        lay.addWidget(shared)

        self.host.btn_add = QtWidgets.QPushButton("＋ 添加数据")
        self.host.btn_add.clicked.connect(self.host.add_compare_file)
        lay.addWidget(self.host.btn_add)

        tip = QtWidgets.QLabel("")
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        self.host.compare_info = tip
        lay.addWidget(tip)
        return card

    def _fill_cut_card(self, card: FoldCard) -> None:
        """切片方向与精确索引。播放控件统一放在底部。"""
        lay = card.body

        self.host.mode_ctl = SegmentedControl(
            [("shot", SLICE_LABELS["shot"]), ("recv", SLICE_LABELS["recv"]),
             ("time", SLICE_LABELS["time"])])
        self.host.mode_ctl.changed.connect(self.host._on_mode)
        lay.addWidget(self.host.mode_ctl)

        self.host.btn_zero_offset = ActionButton("零偏移距剖面")
        self.host.btn_zero_offset.setToolTip("逐炮提取炮检重合道，查看完整时间剖面")
        self.host.btn_zero_offset.clicked.connect(lambda: self.host.open_analysis(tool="zero_offset"))
        lay.addWidget(self.host.btn_zero_offset)
        self.host.btn_zero_offset.hide()

        self.host.slice_slider = SliderRow("炮点 S", spin=True, inline=True)
        self.host.slice_slider.valueChanged.connect(self.host._on_slice_index)
        self.host.slice_slider.slider.hide()
        # The index editor shares the playback strip with the timeline.

        self.host.slice_info = QtWidgets.QLabel()
        self.host.slice_info.setObjectName("Hint")
        lay.addWidget(self.host.slice_info)
        self.host.slice_info.hide()

    def _fill_density_card(self, card: FoldCard) -> None:
        """常用色带和对比度优先，按需展开色限和抽稀。"""
        lay = card.body

        r1 = QtWidgets.QHBoxLayout()
        r1.setContentsMargins(0, 0, 0, 0)
        r1.setSpacing(8)
        lab1 = QtWidgets.QLabel("配色")
        lab1.setObjectName("Hint")
        self.host.cmap_combo = ColormapCombo()
        self.host.cmap_combo.setCurrentIndex(2)          # 默认红蓝，地震惯例
        self.host.cmap_combo.currentIndexChanged.connect(self.host._on_cmap)
        r1.addWidget(lab1)
        r1.addWidget(self.host.cmap_combo, 1)
        lay.addLayout(r1)

        self.host.contrast = SliderRow("对比度", spin=True, suffix=" %", log=True, inline=True)
        self.host.contrast.set_range(10, 1000, 100)
        self.host.contrast.valueChanged.connect(self.host._on_contrast)
        self.host.contrast.released.connect(self.host._flush_contrast)
        lay.addWidget(self.host.contrast)

        actions = QtWidgets.QHBoxLayout()
        self.host.chk_agc = MarkedCheckBox("自动增益")
        self.host.chk_agc.setToolTip("AGC 按道归一化，时间切片不适用")
        self.host.chk_agc.toggled.connect(self.host._on_gate_toggle)
        actions.addWidget(self.host.chk_agc)
        actions.addStretch(1)
        self.host.btn_render = DisclosureButton("色限与抽稀")
        actions.addWidget(self.host.btn_render)
        section = QtWidgets.QVBoxLayout()
        section.setSpacing(0)
        controls = QtWidgets.QVBoxLayout()
        controls.setSpacing(lay.spacing())
        controls.addLayout(actions)
        section.addLayout(controls)
        lay.addLayout(section)

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        lab3 = QtWidgets.QLabel("AGC 窗口")
        lab3.setObjectName("Hint")
        self.host.lab_agc = lab3
        self.host.combo_agc = WheelSafeComboBox()
        for name, points in AGC_WINDOWS:
            self.host.combo_agc.addItem(name, points)
        self.host.combo_agc.currentIndexChanged.connect(self.host._refresh_density)
        row.addWidget(lab3)
        row.addWidget(self.host.combo_agc, 1)
        controls.addLayout(row)

        advanced = QtWidgets.QWidget()
        section.addWidget(DisclosurePanel(self.host.btn_render, advanced))
        details = QtWidgets.QVBoxLayout(advanced)
        details.setContentsMargins(0, 0, 0, 0)
        r2 = QtWidgets.QHBoxLayout()
        self.host.lab_clim = QtWidgets.QLabel("振幅范围")
        self.host.lab_clim.setObjectName("Hint")
        self.host.clim_combo = WheelSafeComboBox()
        for name, key in CLIM_MODES:
            self.host.clim_combo.addItem(name, key)
        self.host.clim_combo.currentIndexChanged.connect(self.host._on_clim_mode)
        r2.addWidget(self.host.lab_clim)
        r2.addWidget(self.host.clim_combo, 1)
        details.addLayout(r2)
        self.host.spin_manual = self.host._spin(0.000001, 1e9, 1.0, 6, "")
        self.host.spin_manual.setPrefix("± ")
        self.host.spin_manual.setAccessibleName("手动振幅半宽")
        self.host.spin_manual.valueChanged.connect(self.host._on_clim_mode)
        details.addWidget(self.host.spin_manual)

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        lab4 = QtWidgets.QLabel("渲染抽稀")
        lab4.setObjectName("Hint")
        self.host.combo_dec = WheelSafeComboBox()
        for name, limit in DOWNSAMPLE:
            self.host.combo_dec.addItem(name, limit)
        self.host.combo_dec.setCurrentIndex(2)
        self.host.combo_dec.currentIndexChanged.connect(self.host._refresh_density)
        row.addWidget(lab4)
        row.addWidget(self.host.combo_dec, 1)
        details.addLayout(row)
        return card

    def _fill_wave_card(self, card: FoldCard) -> None:
        lay = card.body
        self.host.wave_mode = SegmentedControl([
            ("off", "关闭"), ("overlay", "叠加"), ("pure", "仅波形")])
        self.host.wave_mode.changed.connect(self.host._refresh_wiggles)
        lay.addWidget(self.host.wave_mode)

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        lab5 = QtWidgets.QLabel("波形道数")
        lab5.setObjectName("Hint")
        self.host.lab_wig = lab5
        self.host.spin_wig = WheelSafeSpinBox()
        self.host.spin_wig.setRange(1, 1000)
        self.host.spin_wig.setValue(60)
        self.host.spin_wig.setKeyboardTracking(False)   # 回车/失焦才提交，免得边敲边重绘
        self.host.spin_wig.valueChanged.connect(self.host._refresh_wiggles)
        row.addWidget(lab5)
        row.addWidget(self.host.spin_wig, 1)
        lay.addLayout(row)

        self.host.gain = SliderRow("幅度", spin=True, suffix=" %", inline=True)
        self.host.gain.set_range(10, 250, 100)
        self.host.gain.valueChanged.connect(self.host._refresh_wiggles)
        lay.addWidget(self.host.gain)

        self.host._fill_trace_card(card)

    def _fill_trace_card(self, card: FoldCard) -> None:
        lay = card.body

        self.host.chk_norm = MarkedCheckBox("单道曲线按峰值归一化")
        self.host.chk_norm.setChecked(False)
        self.host.chk_norm.toggled.connect(lambda _c: self.host._refresh_trace())
        lay.addWidget(self.host.chk_norm)
        return card

