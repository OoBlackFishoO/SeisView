"""左侧设置卡片的构建：数据、剖切、密度、波形、对比与线型。"""

from __future__ import annotations

from PySide6 import QtWidgets

from .volume import SLICE_LABELS
from .widgets import (ColormapCombo, DisclosureButton, FoldCard, MarkedCheckBox,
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
        self.host.table = VariableTable()
        self.host.table.setMinimumHeight(86)
        self.host.table.hide()
        self.host.table.itemSelectionChanged.connect(self.host._on_variable_selected)
        self.host.table.itemDoubleClicked.connect(lambda _i: self.host._load_selected_variable())
        lay.addWidget(self.host.table)

        self.host.btn_load = QtWidgets.QPushButton("载入所选变量")
        self.host.btn_load.setObjectName("Primary")
        self.host.btn_load.setEnabled(False)
        self.host.btn_load.clicked.connect(self.host._load_selected_variable)
        self.host.btn_load.hide()
        lay.addWidget(self.host.btn_load)

        self.host.src_info = QtWidgets.QLabel("尚未载入数据")
        self.host.src_info.setObjectName("Hint")
        self.host.src_info.setWordWrap(True)
        lay.addWidget(self.host.src_info)
        actions = QtWidgets.QHBoxLayout()
        self.host.btn_values = QtWidgets.QPushButton("查看原值")
        self.host.btn_values.setObjectName("Ghost")
        self.host.btn_values.hide()
        self.host.btn_values.clicked.connect(lambda: self.host.tools.show_values())
        actions.addWidget(self.host.btn_values, 1)
        self.host.btn_scales = DisclosureButton("物理标尺")
        self.host.btn_scales.setToolTip("设置当前数据的采样间隔、检波器间距和炮点间距")
        actions.addWidget(self.host.btn_scales, 1)
        lay.addLayout(actions)
        scales = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(scales)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(5)
        scales.hide()
        self.host.btn_scales.toggled.connect(scales.setVisible)
        lay.addWidget(scales)
        self.host.spin_dt = self.host._spin(0.000001, 1.0, 0.001, 6, " s")
        self.host.spin_dx = self.host._spin(0.01, 10000.0, 12.5, 3, " m")
        self.host.spin_ds = self.host._spin(0.01, 10000.0, 25.0, 3, " m")
        for i, (name, w) in enumerate([("采样间隔 dt", self.host.spin_dt),
                                       ("检波器间距 dx", self.host.spin_dx),
                                       ("炮点间距 ds", self.host.spin_ds)]):
            lab = QtWidgets.QLabel(name)
            lab.setObjectName("Hint")
            grid.addWidget(lab, i, 0)
            grid.addWidget(w, i, 1)
        # 改完立刻生效（原先改了要重新载入才看得出差别），并同步三视图的标尺
        for w in (self.host.spin_dt, self.host.spin_dx, self.host.spin_ds):
            w.editingFinished.connect(self.host._apply_scales)

    @staticmethod
    def _spin(lo: float, hi: float, val: float, decimals: int,
              suffix: str) -> QtWidgets.QDoubleSpinBox:
        box = WheelSafeDoubleSpinBox()          # 滚轮不改值，见 widgets._NoWheelMixin
        box.setRange(lo, hi)
        box.setDecimals(decimals)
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

        brow = QtWidgets.QHBoxLayout()
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setSpacing(6)
        self.host.btn_add = QtWidgets.QPushButton("＋ 添加数据")
        self.host.btn_add.clicked.connect(self.host.add_compare_file)
        self.host.btn_remove = QtWidgets.QPushButton("移除当前")
        self.host.btn_remove.setObjectName("Ghost")
        self.host.btn_remove.clicked.connect(self.host.remove_dataset)
        brow.addWidget(self.host.btn_add, 1)
        brow.addWidget(self.host.btn_remove, 1)
        lay.addLayout(brow)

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
        lay.addLayout(actions)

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
        lay.addLayout(row)

        advanced = QtWidgets.QWidget()
        advanced.hide()
        self.host.btn_render.toggled.connect(advanced.setVisible)
        lay.addWidget(advanced)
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

