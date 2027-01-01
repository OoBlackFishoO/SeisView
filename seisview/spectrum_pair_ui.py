"""Shared A/B source selection, plus signal-domain display controls."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from . import style
from .analysis_controls import SourcePicker, swap_button
from .domain_compare import SpectralPair, paired_spectra
from .quality import grid_mismatch
from .widgets import AnalysisComboBox

Qt = QtCore.Qt


class SpectrumComparison:
    def __init__(self, dialog, options):
        from .analysis_dialog import button, segments
        d = self.d = dialog
        self.indices = None
        self.reason = ""
        self.toggle = button("频谱对比", "Toggle")
        self.toggle.setCheckable(True)
        self.toggle.setToolTip("比较同一炮、同一选区的两份数据。振幅谱、时频图、f-x 与 f-k 共用 A、B。")
        self.operation = AnalysisComboBox()
        self.operation.setAccessibleName("频谱对比方式")
        for text, key, tip in (
            ("幅值差  B − A", "delta", "B 的线性幅值减去 A 的线性幅值，红色增加，蓝色减小。"),
            ("增益  B / A", "gain", "按 20 log₁₀(B/A) 计算。弱于共同峰值门限的频点留空。"),
            ("残差谱", "residual", "先将原始采样 B − A，再计算频谱。可看出极性或相位差异。"),
        ):
            self.operation.addItem(text, key)
            self.operation.setItemData(self.operation.count()-1, tip, Qt.ToolTipRole)
        self.operation.setFixedWidth(max(125, self.operation.sizeHint().width()))
        d.compare_row.addWidget(self.operation)
        d.compare_row.addWidget(self.toggle)
        self.field_toggle = button("变换对比", "Toggle")
        self.field_toggle.setCheckable(True)
        self.field_toggle.toggled.connect(self._toggle)
        d.compare_row.addWidget(self.field_toggle)

        self.swap = swap_button("交换基准 A 与对比 B  ·  Ctrl+Tab", self.exchange)
        self.label = QtWidgets.QLabel("B")
        self.label.setObjectName("Hint")
        self.target = SourcePicker()
        self.target.setAccessibleName("频谱对比数据 B")
        d.section_head.addWidget(self.swap)
        d.section_head.addWidget(self.label)
        d.section_head.addWidget(self.target, 1)
        self.floor = AnalysisComboBox()
        self.floor.setAccessibleName("增益有效门限")
        self.floor.setToolTip("A、B 的幅值都达到共同峰值的此门限才计算增益。其余频点在图中为灰色，在曲线上留空。")
        for depth in (30, 40, 60, 80, 100):
            self.floor.addItem(f"门限 −{depth} dB", depth)
        self.floor.setCurrentIndex(2)
        self.gain_range = AnalysisComboBox()
        self.gain_range.setAccessibleName("增益色标范围")
        self.gain_range.setToolTip("只调整增益的显示色标，光标读数和导出的数值保留原值。")
        for span in (6, 12, 24, 48, 80):
            self.gain_range.addItem(f"±{span} dB", span)
        self.gain_range.setCurrentIndex(1)
        self.linear_range = AnalysisComboBox()
        self.linear_range.setAccessibleName("线性频谱色限")
        self.linear_range.setToolTip("下调色限可看清弱能量。A、B 按共同峰值取百分比，结果按自身绝对峰值取百分比。"
                                     "只改变着色，读数和导出的矩阵保留原值。")
        for percent in (100, 50, 25, 10, 5, 2, 1):
            self.linear_range.addItem(f"色限 {percent}%", percent)
        width = max(self.linear_range.sizeHint().width(), self.gain_range.sizeHint().width())
        for box in (self.linear_range, self.gain_range):
            box.setFixedWidth(width)
        d.compare_row.insertWidget(d.compare_row.indexOf(self.operation), self.floor)
        d.compare_row.insertWidget(d.compare_row.indexOf(self.operation), self.gain_range)
        d.compare_row.insertWidget(d.compare_row.indexOf(self.operation), self.linear_range)
        self.views = segments(options, ("A", "B", "结果"), role="AnalysisTab")
        for i, (hint, obj) in enumerate(zip(("查看基准 A", "查看对比 B", "查看计算结果"), self.views.buttons())):
            obj.setAccessibleName(hint)
            obj.setToolTip(hint)
            obj.setMinimumWidth(32 if i < 2 else 50)
        self.views.button(2).setChecked(True)
        # Persist analysis settings, never the identity of a file or an active
        # comparison across a replacement workspace.
        d.memory.bind("spectral_pair", self, "operation floor gain_range linear_range")
        self.toggle.toggled.connect(self._toggle)
        self.target.currentIndexChanged.connect(self._target_changed)
        self.operation.currentIndexChanged.connect(self._operation_changed)
        self.floor.currentIndexChanged.connect(self._refresh)
        self.gain_range.currentIndexChanged.connect(self._refresh)
        self.linear_range.currentIndexChanged.connect(self._refresh)
        self.views.idClicked.connect(self._view_changed)
        self.set_visible(False)

    @property
    def available(self):
        from .analysis_dialog import SPECTRUM, AMPLITUDE, TIME_FREQ, FX, FK
        d = self.d
        return d.page == SPECTRUM and d.kind in (AMPLITUDE, TIME_FREQ, FX, FK) and d.source.count() > 1

    @property
    def active(self):
        """Spectral comparison only. Field maps have their own scale and controls."""
        return self.toggle.isChecked() and self.available

    @property
    def field_available(self):
        from .analysis_dialog import WAVEFIELD
        d = self.d
        return (d.page == WAVEFIELD and not d.compare_tab.isChecked() and d.source.count() > 1
                and (not d.transform_tab.isChecked()
                     or not d.host.datasets[d.source.currentIndex()].vol.is_single_trace))

    @property
    def field_active(self):
        return self.field_toggle.isChecked() and self.field_available

    @property
    def selecting(self):
        return self.active or self.field_active

    @property
    def key(self):
        if not self.active:
            return None
        operation = self.operation.currentData()
        return operation, self.floor.currentData() if operation == "gain" else None

    @property
    def result(self):
        state = self.d._spectra
        if (not self.active or self.reason or not self.d.result_current() or not state
                or not isinstance(state[1], SpectralPair) or state[1].indices != self.indices
                or state[0][-1] != self.key):
            raise ValueError("请等待频谱对比完成。")
        return state[1]

    def reset(self):
        for toggle in (self.toggle, self.field_toggle):
            with QtCore.QSignalBlocker(toggle):
                toggle.setChecked(False)
        self.indices = None
        self.views.button(2).setChecked(True)
        self.d.spectrum.comparison = None

    def _toggle(self, *_):
        self.views.button(2).setChecked(True)
        if self.d.wavefield is not None:
            self.d.wavefield.views.button(2).setChecked(True)
        self.d.change_tool()

    def _operation_changed(self, *_):
        self.views.button(2).setChecked(True)
        self._view_changed()

    def _view_changed(self, *_):
        self.set_visible(self.active)
        self._refresh()

    def _refresh(self, *_):
        if self.selecting:
            self.d.schedule()
            self.d.timer.start(0)

    def exchange(self):
        if self.selecting and self.indices:
            self.d.source.setCurrentIndex(self.indices[1])

    def _target_changed(self, *_):
        if self.selecting and self.target.currentData() is not None:
            self.indices = self.d.source.currentIndex(), self.target.currentData()
            self._check_pair()
            self._refresh()

    def _check_pair(self):
        a, b = self.indices
        datasets = self.d.host.datasets
        self.reason = grid_mismatch(datasets[a].vol, datasets[b].vol,
                                    operation="逐点对比" if self.field_active else "频谱对比")
        self.target.setToolTip(self.reason or datasets[b].hint)

    def set_visible(self, visible):
        from .analysis_dialog import AMPLITUDE
        self.toggle.setVisible(self.available)
        self.field_toggle.setVisible(self.field_available)
        if self.field_available:
            radon = self.d.transform_tab.isChecked()
            self.field_toggle.setText("变换对比" if radon else "属性对比")
            self.field_toggle.setToolTip("比较相同扫描网格的带符号叠加振幅。结果为 B − A，不取绝对值或分贝。"
                                         if radon else "比较同一位置的属性值。相位取最短角差，双方都有效才计算 B − A。")
        for item in (self.swap, self.label, self.target):
            item.setVisible(visible)
        visible = visible and self.active
        self.operation.setToolTip(self.operation.currentData(Qt.ToolTipRole))
        gain = visible and self.operation.currentData() == "gain"
        self.floor.setVisible(gain)
        heat = visible and self.d.kind != AMPLITUDE
        gain_map = gain and self.views.checkedId() == 2
        self.gain_range.setVisible(heat and gain_map)
        self.linear_range.setVisible(heat and not gain_map)
        for item in (self.operation, *self.views.buttons()):
            item.setVisible(visible)

    def bind(self):
        d = self.d
        self.set_visible(self.selecting)
        if not self.active:
            d.spectrum.comparison = None
        if not self.selecting:
            return
        self.target.setAccessibleName("对比数据 B" if self.field_active else "频谱对比数据 B")
        a = d.source.currentIndex()
        other = None
        if self.indices:
            other = self.indices[1] if a != self.indices[1] else self.indices[0]
        candidates = [k for k in range(d.source.count()) if k != a]
        if other not in candidates:
            datasets = d.host.datasets
            other = next((i for i in candidates if not grid_mismatch(datasets[a].vol, datasets[i].vol)),
                         candidates[0])
        self.indices = a, other
        with QtCore.QSignalBlocker(self.target):
            self.target.clear()
            for i in candidates:
                self.target.addItem(style.source_icon(i), d.names[i], i)
                self.target.setItemData(self.target.count()-1, d.host.datasets[i].hint, Qt.ToolTipRole)
            self.target.setCurrentIndex(self.target.findData(other))
        self._check_pair()
        d.source_label.setText("A")
        self.swap.setShortcut("Ctrl+Tab")

    def regions(self, position, original):
        if self.reason:
            return original, {}
        d = self.d
        a, b, c, e = d.selection
        other = self.indices[1]
        section = d.host.datasets[other].vol.slice_view(d.mode, position)
        original[other] = section[c:e+1, a:b+1]
        return original, {}

    def work(self, regions, dt, parameters, *, previous=None):
        operation, gate = self.key
        reason = self.reason

        def run(check):
            if reason:
                raise ValueError(reason)
            return paired_spectra(regions, dt, operation, floor_db=gate, check=check,
                                  previous=previous, **parameters)
        return run

    def scale(self, pair, view):
        levels, palette, unit = pair.scale(view, self.gain_range.currentData())
        if pair.values.ndim == 2 and unit != "dB":
            scale = self.linear_range.currentData() / 100.
            levels = tuple(v * scale for v in levels)
        return levels, palette, unit

    def draw(self, pair, spacing):
        from .analysis_dialog import AMPLITUDE, TIME_FREQ, FX
        d = self.d
        a, b = pair.indices
        view = self.views.checkedId()
        levels, palette, ylabel = self.scale(pair, view)
        values = pair.array(view)
        operation = self.operation.currentText().split()[0]
        labels = (f"A  {d.short_names[a]}", f"B  {d.short_names[b]}", operation)
        domain = d.kinds.checkedButton().text()
        if d.kind == AMPLITUDE:
            from .analysis import band
            # A signed difference or a gain in dB has no amplitude passband.
            metrics = [band(item.freq, item.values) for item in (pair.a, pair.b)]
            metrics.append(band(pair.a.freq, pair.values) if pair.operation == "residual" else None)
            d.readout.bands(metrics, d.unit)
            index = (a, b, -1)[view]
            limits = levels if pair.operation != "gain" or view < 2 else (-pair.limit or -1., pair.limit or 1.)
            d.spectrum.curves([(index, pair.a.freq, values)], d.unit, [*d.short_names, operation],
                              index, ylabel=ylabel, limits=limits, points=pair.singletons() if view == 2 else None,
                              quantity=pair.operation if view == 2 else "magnitude")
            axes = "频率 · 幅值"
        else:
            d.readout.bands([], d.unit)
            d.pair_legend.setText(f"{pair.formula}    ·    A、B 使用相同选区和波数网格")
            if d.kind == TIME_FREQ:
                axis = ("时间", "s") if d.unit == "Hz" else ("采样点", "")
                domain = "Morlet CWT" if d.morlet_omega else "STFT"
            elif d.kind == FX:
                axis = (d.labels[0], "")
            else:
                axis = ("波数 k", "1/m" if spacing else ("周/炮" if d.mode == "recv" else "周/道"))
            d.spectrum.pair_heat(pair, values, axis, d.unit, levels, palette, ylabel)
            axes = f"频率 · {axis[0]}"
        d.spectrum.comparison = pair
        d.readout.bind(d._spectra[0], labels, (a, b, -1), axes)
        d.summary.setVisible(True)
        if pair.operation == "gain":
            note = (f"A 峰值处增益   {pair.strongest:+.2f} dB    ·    有效频点 {pair.valid/pair.values.size:.1%}"
                    if pair.valid else "两份数据没有同时达到门限的频点")
        elif pair.operation == "delta":
            note = f"最大幅值差   {pair.strongest:+.5g}    ·    B − A"
        else:
            note = f"残差谱峰值   {pair.strongest:.5g}    ·    原始采样 B − A"
        d.summary.setText(note)
        tip = pair.formula + "\n" + self.operation.toolTip()
        if pair.operation == "gain":
            tip += "\n峰值在 A、B 均达到门限的频点中按 A 的幅值选取。"
            if d.kind != AMPLITUDE:
                tip += "\n灰色表示未达到门限的频点，增益无效。"
        d.summary.setToolTip(tip)
        d.info.setToolTip(d.info.toolTip()+"\n"+self.operation.toolTip()+"\nA 与 B 使用相同选区、参数和线性幅值标尺。")
        d.caption = f"{domain}   {operation}   A {a+1}   B {b+1}   {d.caption}"
        d.output.setCurrentWidget(d.spectrum)
        d.links.rendered()
        d._mark_ready()
