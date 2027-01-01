"""Wavefield inspection on the analysis dialog's current raw time section."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import analysis, calibration, render, style
from .analysis_controls import ROW_HEIGHT, SourcePicker, TransformTabs, swap_button
from .analysis_plots import HeatmapPlot, PlotKey, restyle_colorbar
from .field_compare import FieldPair, compare_fields
from .live_analysis import LivePreview
from .quality import grid_mismatch
from .volume import display_face
from .wavefield import (SLOPE_BINS, VELOCITY_BINS, attribute_region, correlate_traces,
                        hyperbolic_radon, linear_radon, parabolic_radon)
from .widgets import (ElidedLabel, MarkedCheckBox, AnalysisComboBox,
                      WheelSafeDoubleSpinBox, analysis_input)

Qt = QtCore.Qt
LINEAR, PARABOLIC, HYPERBOLIC = range(3)
ATTRIBUTES = ("envelope", "phase", "frequency")

# One hollow symbol with a light band and dark edges stays visible on both
# ends of a diverging map, including flat white differences and dark ridges.
_PICK_RING = QtGui.QPainterPath()
_PICK_RING.addEllipse(QtCore.QPointF(), .5, .5)
_PICK_RING.addEllipse(QtCore.QPointF(), .30, .30)
_PICK_EDGE = "#132a41"


class WavefieldPanel(QtWidgets.QWidget):
    def __init__(self, dialog):
        from .analysis_dialog import button, hint, segments
        super().__init__(dialog.output)
        self.setObjectName("Wavefield")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("QWidget#Wavefield { background: transparent; }")
        self.d = dialog
        self._bound_method = None
        self.worker = LivePreview(self)
        self.pair_view = None
        self.refinement = QtCore.QTimer(self, singleShot=True, interval=140)
        self.refinement.timeout.connect(self._refine)
        self._refining = False
        self.pending = False
        self.requested_lag = 20
        self._gate_generation = None
        self.follow_center = True
        self.attribute_pick = None
        self._attribute_cache = None
        self._target_cache = self._delta_limits = None
        self.comparison = None
        self._slant = None
        self.result = self.overlay = None
        self.previewing = False
        self.last_frame = None
        self._palette = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        modes = QtWidgets.QHBoxLayout()
        modes.setSpacing(4)
        layout.addLayout(modes)
        self.heading = QtWidgets.QLabel()
        self.heading.setObjectName("SectionTitle")
        modes.addWidget(self.heading)
        modes.addStrut(ROW_HEIGHT)
        self.tools = TransformTabs(dialog)
        dialog.method_tabs.addWidget(self.tools)
        self.curve = self.tools.group
        self.attribute = segments(modes, ("瞬时振幅", "瞬时相位", "瞬时频率"), role="AnalysisOption")
        self.attribute.button(0).setToolTip("瞬时振幅（解析信号的包络）")
        modes.addStretch()
        self.views = segments(modes, ("A", "B", "B − A"))
        self.views.button(2).setChecked(True)
        for item, tip in zip(self.views.buttons(), ("基准 A · 共同色标", "对比 B · 共同色标", "差值 B − A")):
            item.setToolTip(tip)
            item.setAccessibleName(tip)
            item.hide()
        self.views.idClicked.connect(self._change_view)
        self.origin = MarkedCheckBox("道头起点")
        self.origin.setChecked(True)
        self.origin.setToolTip("选中时按记录起点计算绝对走时 τ，左图仍是相对记录时间。取消后将首样点视为 0。")
        self.origin.toggled.connect(self._change_limit)
        modes.addWidget(self.origin)
        self.trajectory = MarkedCheckBox("显示轨迹")
        self.trajectory.setChecked(True)
        self.trajectory.setToolTip("在原剖面上用黄虚线显示当前参数对应的叠加路径。")
        self.trajectory.toggled.connect(self._show_trajectory)
        modes.addWidget(self.trajectory)
        self.peak = button("定位主峰")
        modes.addWidget(self.peak)
        self._build_options(layout)
        # Keep the comparison action at the trailing edge on every domain.
        dialog.compare_row.addWidget(dialog.pair.field_toggle)
        self._build_plot(layout)
        self.readout = QtWidgets.QStackedWidget()
        self.readout.setObjectName("FieldReading")
        self.readout.setFixedHeight(ROW_HEIGHT)
        self.reading, self.hover = hint(), hint()
        for label in (self.reading, self.hover):
            label.setContentsMargins(9, 0, 9, 0)
            label.setObjectName("ResultValue")
            label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
            self.readout.addWidget(label)
        self.help = ElidedLabel(tip_if_elided=True)
        self.help.setFixedHeight(20)
        self.help.setObjectName("FieldHint")
        dialog.bottom.insertWidget(1, self.readout, 1)
        self.readout.hide()
        layout.addWidget(self.help)
        self.key = PlotKey()
        layout.addWidget(self.key)
        self.curve.idClicked.connect(dialog.change_tool)
        self.attribute.idClicked.connect(dialog.change_tool)
        self.target.currentIndexChanged.connect(dialog.schedule)
        self.peak.clicked.connect(self.locate_peak)
        self.plot.scene().sigMouseClicked.connect(self._clicked)
        self.plot.hovered.connect(self._hover)

    def _build_options(self, layout):
        from .analysis_dialog import button, hint, spin
        self.parameters = QtWidgets.QFrame()
        self.d.compare_row.addWidget(self.parameters)
        self.parameter_line = QtWidgets.QHBoxLayout()
        self.d.toolbar.addLayout(self.parameter_line)
        row = QtWidgets.QHBoxLayout(self.parameters)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.pair_controls = QtWidgets.QFrame()
        self.d.compare_row.addWidget(self.pair_controls)
        pair = QtWidgets.QHBoxLayout(self.pair_controls)
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(6)
        self.target = SourcePicker(self.pair_controls)
        self.target.hide()
        self.target.setAccessibleName("互相关对比数据")
        self.swap = swap_button("交换 A、B，改变时移与增益的参考方向", self._swap_pair)
        self.swap.setParent(self.pair_controls)
        self.swap.hide()
        pair.addWidget(QtWidgets.QLabel("搜索 ±"))
        self.lag = spin("最大时移（采样点）")
        self.lag.setRange(1, 1000)
        self.lag.setValue(self.requested_lag)
        self.lag.valueChanged.connect(self._change_limit)
        pair.addWidget(self.lag)
        self.lag_units = QtWidgets.QLabel("点")
        pair.addWidget(self.lag_units)
        self.range_label = QtWidgets.QLabel()
        row.addWidget(self.range_label)

        def parameter(name, initial, step, limit, minimum=1):
            field = spin(name)
            field.setRange(minimum, limit)
            field.setSingleStep(step)
            field.setValue(initial)
            field.valueChanged.connect(self._change_limit)
            row.addWidget(field)
            return field

        self.slow = parameter("慢度上限（毫秒每千米）", 600, 100, 50000)
        self.slope = parameter("斜率上限（采样点每通道）", 4, 1, 500)
        self.moveout = parameter("抛物线远端时差上限", 100, 10, 50000)
        self.vmin = parameter("扫描速度下限", 1000, 100, 50000)
        self.dash = QtWidgets.QLabel("–")
        row.addWidget(self.dash)
        self.vmax = parameter("扫描速度上限", 5000, 100, 50000)
        self.floor = parameter("振幅门限（每道峰值的百分比）", 1, 1, 99, 0)
        self.floor.setToolTip("按每条完整道的包络峰值计算，低于门限的相位和频率留空。")
        self.units = QtWidgets.QLabel()
        row.addWidget(self.units)
        row.addStretch()
        self.scale = hint()
        row.addWidget(self.scale)
        self.depth = AnalysisComboBox()
        self.depth.setAccessibleName("Radon 动态范围")
        self.depth.setToolTip("调整峰值下方的显示范围，导出的叠加振幅不变。")
        for index in range(self.d.db.count()):
            self.depth.addItem(self.d.db.itemText(index), self.d.db.itemData(index))
        self.depth.setCurrentIndex(self.depth.findData(40))
        self.depth.currentIndexChanged.connect(self._update_depth)
        row.addWidget(self.depth)
        self.clip = AnalysisComboBox()
        self.clip.setAccessibleName("叠加振幅色限")
        self.clip.setToolTip("A、B 按共同绝对峰值取色限，差值按自身绝对峰值。只影响着色。")
        for value in (100, 50, 25, 10, 5, 2, 1):
            self.clip.addItem(f"色限 {value}%", value)
        self.clip.currentIndexChanged.connect(self._change_view)
        row.addWidget(self.clip)

        self.vertex_row = QtWidgets.QWidget()
        self.vertex_row.setObjectName("FieldVertex")
        vertex = QtWidgets.QHBoxLayout(self.vertex_row)
        vertex.setContentsMargins(0, 0, 0, 0)
        self.vertex_label = QtWidgets.QLabel()
        vertex.addWidget(self.vertex_label)
        self.apex = analysis_input(WheelSafeDoubleSpinBox())
        self.apex.setDecimals(1)
        self.apex.setSingleStep(.5)
        self.apex.setAccessibleName("曲线顶点索引")
        self.apex.valueChanged.connect(self._change_limit)
        vertex.addWidget(self.apex)
        self.center = button("居中")
        self.center.setToolTip("让顶点跟随选区中心")
        self.center.clicked.connect(self._reset_apex)
        vertex.addWidget(self.center)
        vertex.addStretch()
        row.addWidget(self.vertex_row)

    def _build_plot(self, layout):
        from .analysis_dialog import hint
        self.stack = QtWidgets.QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.message = hint()
        self.message.setAlignment(Qt.AlignCenter)
        self.notice = QtWidgets.QWidget()
        notice = QtWidgets.QVBoxLayout(self.notice)
        notice.setSpacing(12)
        notice.addStretch()
        notice.addWidget(self.message)
        notice.addStretch()
        self.stack.addWidget(self.notice)
        self.plot = HeatmapPlot()
        self.plot.setMinimumHeight(135)
        self.stack.addWidget(self.plot)
        self.plot.vb.invertY(True)
        self.image = pg.ImageItem(axisOrder="row-major")
        self.plot.addItem(self.image)
        self.bar = pg.ColorBarItem(values=(-40, 0), width=12, interactive=False)
        self.bar.axis.enableAutoSIPrefix(False)
        self.bar.axis.setTextPen(style.TEXT_DIM)
        self.bar.axis.setPen(style.LINE_HI)
        self.bar.setImageItem(self.image, insert_in=self.plot.getPlotItem())
        self.ridge = self.plot.plot(pen=None, symbol="o", symbolSize=5,
                                    symbolPen="#172e48", symbolBrush="w")
        self.marker = self.plot.plot(pen=None, symbol=_PICK_RING, symbolSize=14,
                                     symbolPen=pg.mkPen(_PICK_EDGE, width=1.2), symbolBrush="w")

    def _marker_style(self, automatic=False):
        self.marker.setSymbol("o" if automatic else _PICK_RING)
        self.marker.setSymbolBrush("#ffcf47" if automatic else "w")

    def restyle(self):
        restyle_colorbar(self.bar)
        self._trajectory_key(self.trajectory.isChecked())
        if self.pair_view is not None:
            self.pair_view.restyle()
        if isinstance(self.overlay, pg.PlotDataItem) and self.overlay.opts.get("symbol") is _PICK_RING:
            self.overlay.setSymbolBrush(style.ACCENT)

    @property
    def paired(self):
        return self.d.compare_tab.isChecked() and self.d.correlation_tab.isChecked()

    @property
    def attributes(self):
        return self.d.tools_tab.isChecked() and self.d.attributes_tab.isChecked()

    @property
    def attribute_kind(self):
        return ATTRIBUTES[self.attribute.checkedId()]

    @property
    def radon(self):
        return self.curve.checkedId() if self.d.transform_tab.isChecked() else None

    @property
    def name(self):
        if self.attributes:
            return self.attribute.checkedButton().text()
        return "互相关时移" if self.paired else self.curve.checkedButton().text()+" Radon"

    def _swap_pair(self):
        i = self.target.currentData()
        if i is not None:
            self.d.source.setCurrentIndex(i)

    def _update_depth(self):
        if self.radon is not None and self.result is not None and self.comparison is None:
            self.bar.setLevels((-self.depth.currentData(), 0))

    def _change_limit(self, value):
        if self.sender() is self.lag:
            self.requested_lag = value
        if self.sender() is self.apex:
            self.follow_center = False
        self.d.schedule()

    def _reset_apex(self):
        self.follow_center = True
        self.d.schedule()

    @staticmethod
    def _source_label(slots):
        return "数据 " + " → ".join(str(i+1) for i in slots)

    def reorder(self, dest):
        if self.pair_view:
            self.pair_view._sync_identity()
        if self.last_frame:
            old = self.last_frame
            label = self._source_label(self._frame_slots)
            self._frame_slots = tuple(dest[i] for i in self._frame_slots)
            self.last_frame = old.replace(label, self._source_label(self._frame_slots), 1)
            if old in self.reading.text():
                self.reading.setText(self.reading.text().replace(old, self.last_frame))

    def _sync_apex(self):
        a, b = self.d.selection[:2]
        if not a <= self.apex.value() <= b:
            self.follow_center = True
        with QtCore.QSignalBlocker(self.apex):
            self.apex.setRange(a, b)
            if self.follow_center:
                self.apex.setValue((a+b)/2)
        self.center.setEnabled(not self.follow_center)

    def bind(self, target=None):
        d = self.d
        # A cached lag map must never be labelled as a Radon/attribute result.
        method = self.name, id(d.vol), d.mode, d.pair.field_active
        if method != self._bound_method:
            self.cancel()
            self._bound_method = method
        self.pitch = analysis.spacing(d.vol, d.mode)
        self.reference = (calibration.reference_pitch(d.vol, d.mode)
                          if self.radon == HYPERBOLIC and not self.pitch else None)
        self.velocity_label = "参考速度" if self.reference else "速度"
        self.delay_ms = d.vol.meta.get("delay_ms") or 0.
        self.origin.setVisible(self.radon == HYPERBOLIC and bool(self.delay_ms) and d._time_known())
        self.origin.setText(f"起点 {self.delay_ms:+g} ms")
        self.dt_ms = float(d.vol.dt)*1000 if d._time_known() else None
        self.axis = "炮" if d.mode == "recv" else "道"
        self.p_unit = "ms/km" if self.pitch else f"点/{self.axis}"
        self.t_unit = "ms" if self.dt_ms else "采样点"
        paired = self.paired
        previous = self.target.currentData() if target is None else target
        with QtCore.QSignalBlocker(self.target):
            self.target.clear()
            for i, name in enumerate(d.names):
                if i != d.source.currentIndex():
                    self.target.addItem(style.source_icon(i), name, i)
            self.target.setCurrentIndex(max(0, self.target.findData(previous)))
        self.pair_controls.setVisible(paired)
        self.tools.setVisible(self.radon is not None)
        if self.radon is not None:
            self.tools.sync()
        self.parameters.setVisible(not paired)
        self.swap.setEnabled(bool(self.target.count()))
        self._set_options()
        if paired:
            if self.pair_view is None:
                from .correlation_view import CorrelationView
                self.pair_view = CorrelationView(self)
                d.memory.bind("correlation", self.pair_view, "threshold mode align")
            self.pair_view.enter()
        info = f"Δt {self.dt_ms:g} ms" if self.dt_ms else "时间按索引"
        horizontal = calibration.axes(d.vol, d.mode)[0]
        info += f"    ·    Δx {horizontal:g} m" if horizontal else "    ·    空间按索引"
        if self.reference:
            info = f"仅看形态    ·    参考 Δt {self.reference[1]*1000:g} ms，Δx {self.reference[0]:g} m"
        elif paired:
            info = ("时移按采样点" if not self.dt_ms else f"Δt {self.dt_ms:g} ms") + "    ·    正时移表示 B 较晚"
        d.info.setText(info if self.reference or paired else "原始采样    ·    " + info)
        d.info.setToolTip("物理量按工作区标尺换算，请核对时间采样间隔和等间距假设。")

    def _set_options(self):
        curve = self.radon
        comparing = self.d.pair.field_active
        for btn in self.views.buttons():
            btn.setVisible(comparing)
        for btn in self.curve.buttons():
            btn.setVisible(curve is not None)
        for btn in self.attribute.buttons():
            btn.setVisible(self.attributes)
        self.heading.setVisible(not self.attributes and not comparing)
        self.heading.setText("互相关系数" if self.paired else "Radon")
        self.slow.setVisible(curve == LINEAR and bool(self.pitch))
        self.slope.setVisible(curve == LINEAR and not self.pitch)
        self.moveout.setVisible(curve == PARABOLIC)
        for w in (self.vmin, self.dash, self.vmax):
            w.setVisible(curve == HYPERBOLIC)
        self.vertex_row.setVisible(curve in (PARABOLIC, HYPERBOLIC))
        self.vertex_label.setText("顶点"+self.axis+"号")
        envelope = self.attributes and self.attribute_kind == "envelope"
        self.floor.setVisible(self.attributes and not envelope)
        self.range_label.setVisible(not envelope and not self.paired)
        self.units.setVisible(not envelope and not self.paired)
        self.scale.setVisible(curve == LINEAR or self.attributes)
        self.depth.setVisible(curve is not None and not comparing)
        self.clip.setVisible(curve is not None and comparing)
        self.scale.setText(("带符号振幅" if comparing else "峰值 0 dB") if curve == LINEAR else "完整道计算")
        self.trajectory.setVisible(curve is not None)
        self.peak.setText("最强相关" if self.paired else ("清除" if comparing else "清除拾取")
                          if self.attributes else "定位主峰")
        if self.paired:
            label, unit = "时移 ±", "点"
            tip = "点击选道。正时移表示对比数据较晚。白点为估计时移，r 和增益取整数峰。"
        elif self.attributes:
            label, unit = "振幅门限", "%"
            tip = "空心圈对应两图中的同一采样点。"
            if comparing:
                tip = ("最短角差，白色为零，±180° 同为紫色。" if self.attribute_kind == "phase"
                       else "A、B 共用色标，差值为 B − A。")
            if not envelope:
                tip += ("灰色为无效值。差值要求两侧均通过门限。" if comparing else "灰色为低于门限或无效的采样。")
            self._attribute_tip = tip
        elif curve == PARABOLIC:
            label, unit = "边缘时差 ±", self.t_unit
            self.vertex_label.setToolTip(f"{SLOPE_BINS} 条曲线  ·  峰值 0 dB")
            tip = "Δt 为边缘时差，正值表示两侧较晚。"
        elif curve == HYPERBOLIC:
            label, unit = self.velocity_label, "m/s"
            self.vertex_label.setToolTip(f"{VELOCITY_BINS} 个速度  ·  峰值 0 dB")
            tip = "速度仅用于匹配双曲线。"
        else:
            label, unit = ("慢度 ±" if self.pitch else "斜率 ±"), self.p_unit
            tip = "τ 为选区中心截距，p 为斜率。"
        self.range_label.setText(label)
        self.units.setText(unit)
        self.help.setVisible(curve is None)
        self.key.setVisible(curve is not None)
        if curve is not None:
            self.heading.setToolTip("点击变换域拾取参数，左图的黄虚线表示叠加路径。"+tip)
            self.key.setToolTip(self.heading.toolTip())
            self._trajectory_key(self.trajectory.isChecked())
        self.help.setText(tip)
        self.fit_parameters()

    def fit_parameters(self):
        """Keep the six actions readable when the velocity and vertex fields need more room."""
        row, extra = self.d.compare_row, self.parameter_line
        margins = self.d.regular.layout().contentsMargins()
        available = self.d.width()-margins.left()-margins.right()
        # One shared threshold for all curves, including two five-digit speeds
        # and the vertex controls. Let the combo boxes shrink to their minimum
        # hints before wrapping. Hysteresis avoids reflow near the threshold.
        fm = self.parameters.fontMetrics()
        reserve = (self.vmin.minimumWidth() + self.vmax.minimumWidth()
                   + self.depth.minimumSizeHint().width() + self.vertex_row.minimumSizeHint().width()
                   + fm.horizontalAdvance("速度 – m/s") + 6*self.parameters.layout().spacing())
        needed = (self.tools.sizeHint().width() + self.d.pair.field_toggle.sizeHint().width()
                  + max(reserve, self.parameters.minimumSizeHint().width()) + 4*row.spacing())
        wrap = self.radon is not None and needed + (10 if extra.count() else 0) > available
        if wrap and not extra.count():
            row.removeWidget(self.parameters)
            extra.addWidget(self.parameters, 0, Qt.AlignLeft)
        elif not wrap and extra.count():
            extra.removeWidget(self.parameters)
            row.insertWidget(row.indexOf(self.pair_controls), self.parameters)

    def _trajectory_key(self, checked):
        items = [("point", "#ffcf47", "自动主峰"), ("ring", style.TEXT, "手动拾取")]
        if checked:
            items.append(("dash", "#ffcf47", "原始剖面叠加路径"))
        self.key.set_items(*items)

    def _show_trajectory(self, checked):
        self._trajectory_key(checked)
        if self.radon is not None and self.overlay is not None:
            self.overlay.setVisible(checked)

    def _clear_pick(self):
        self._slant = None
        self.plot.clear_cursor()
        self.marker.setData([], [])
        if self.overlay is not None:
            self.d.section.removeItem(self.overlay)
            self.overlay = None

    def cancel(self, *, keep_image=False, keep_pick=False):
        self.refinement.stop()
        self._refining = False
        self.worker.cancel()
        self.result = None
        self.comparison = None
        self.pending = False
        self.previewing = False
        self._gate_generation = None
        if not keep_pick:
            self._clear_pick()
        if not keep_image:
            self._attribute_cache = None
            self._target_cache = self._delta_limits = None
            self.last_frame = None
            self.image.clear()
            self.ridge.setData([], [])

    def error(self, message):
        self.last_frame = None
        self.result = None
        self.comparison = None
        self.previewing = False
        self._clear_pick()
        self.image.clear()
        self.ridge.setData([], [])
        if self.paired:
            self.pair_view.clear_ridge()
        self.reading.clear()
        self.message.setText(message)
        if self.paired:
            self.pair_view.clear_details()
        self.stack.setCurrentWidget(self.notice)

    def invalidate(self, message="正在计算…"):
        # Retain the last image until its replacement is ready. It is never
        # eligible for a new pick, readout or export during the transition.
        moving = (self.paired and self.d.live_field_region and
                  self.pair_view.target_key == self.pair_view.key())
        self.cancel(keep_image=True, keep_pick=moving)
        self.d._ready_generation = -1
        self.d._enable_outputs(False)
        self.peak.setEnabled(False)
        if moving and self.last_frame:
            self.reading.setText(self.last_frame)
        elif self.last_frame:
            self.reading.setText(f"{message}    ·    暂显 {self.last_frame}")
        else:
            self.reading.clear()
            self.stack.setCurrentWidget(self.notice)
            self.message.setText(message)
        if self.radon in (PARABOLIC, HYPERBOLIC):
            self._sync_apex()
        if self.paired:
            if self.pair_view.target_key != self.pair_view.key() and not self.d._scrubbing:
                self.last_frame = None
                self.message.setText(message)
                self.stack.setCurrentWidget(self.notice)
                self.reading.clear()
            self.pair_view.invalidate(moving=moving)
            self.target.setToolTip(self.target.currentText())
            nt = self.d.selection[3] - self.d.selection[2] + 1
            with QtCore.QSignalBlocker(self.lag):
                self.lag.setMaximum(max(1, min(1000, nt//3)))
                self.lag.setValue(self.requested_lag)
            self.lag_units.setText(f"点（{self.lag.value()*self.dt_ms:g} ms）" if self.dt_ms else "点")
            self.lag.setToolTip("搜索范围最多为选区长度的三分之一，且不超过 1000 点。")

    def correlation_target(self):
        i = self.target.currentData()
        if i is None:
            raise ValueError("请再加载一份网格相同的数据，以比较逐道时移。")
        other = self.d.host.datasets[i].vol
        reason = grid_mismatch(self.d.vol, other, operation="逐道匹配")
        if reason:
            raise ValueError(reason)
        return other

    def work_for(self, position, *, preview=False, seed=None):
        """Snapshot all settings on the GUI thread. Only array work runs in the pool."""
        d = self.d
        a, b, c, e = d.selection
        face = d.vol.slice_view(d.mode, position)
        ref = face[c:e+1, a:b+1]
        if self.paired:
            other = self.correlation_target()
            mode = d.mode
            target_face = other.slice_view(mode, position)
            target = target_face[c:e+1, a:b+1]
            limit = self.lag.value()
            if not preview:
                # Both sections are already on screen. Only update the lag map.
                return lambda check: correlate_traces(ref, target, limit, check)

            # A moving playhead still publishes both sections and the map together.
            settings = d.host._display_settings()
            agc = settings.agc_window_for(mode)

            def work(check):
                result = correlate_traces(ref, target, limit, check)
                check()
                image = display_face(other, mode, position,
                                     max_side=min(1500, settings.decimation or 1500), agc_window=agc)
                return result, target_face, image
            return work

        comparing = d.pair.field_active
        if comparing and d.pair.reason:
            raise ValueError(d.pair.reason)
        if comparing and self.reference:
            other = d.host.datasets[d.pair.indices[1]].vol
            # Otherwise swapping A and B could change the entire velocity scan.
            if not np.allclose(self.reference, calibration.reference_pitch(other, d.mode),
                               rtol=1e-9, atol=0):
                raise ValueError("双曲线扫描所用的参考标尺不同。请先统一时间和空间间隔。")
        jobs = []
        for k, i in enumerate(d.pair.indices if comparing else (d.source.currentIndex(),)):
            vol = d.host.datasets[i].vol
            section = vol.slice_view(d.mode, position) if k else face
            if self.attributes:
                cache = self._target_cache if k else self._attribute_cache
                jobs.append(self._attribute_job(vol, section, position, cache, preview))
            else:
                initial = seed.view(k) if isinstance(seed, FieldPair) else seed
                jobs.append(self._radon_job(section[c:e+1, a:b+1], preview, initial))
        if not comparing:
            return jobs[0]
        attributes = self.attributes
        limits = self._delta_limits if attributes and preview and d.section.drag is not None else None

        def compare(check):
            first = jobs[0](check)
            check()
            second = jobs[1](check)
            if attributes:
                pair = compare_fields(first[0], second[0], check, limits=limits)
                return pair, (first[1], second[1])
            return compare_fields(first, second, check)
        return compare

    def _attribute_job(self, vol, face, position, cache, preview):
        kind = self.attribute_kind
        floor = self.floor.value()/100.
        dt = self.dt_ms/1000 if self.dt_ms else None
        key = (id(vol), self.d.mode, position, kind, dt, floor)
        bounds = self.d.selection
        block = levels = None
        if cache and cache[0] == key:
            _, block, previous = cache
            if preview and self.d.section.drag is not None:
                levels = previous  # Hold the color scale until mouse release.

        def work(check):
            result, cached = attribute_region(face, bounds, kind, dt, floor, check,
                                              block=block, levels=levels)
            return result, (key, cached, result.levels)
        return work

    def _radon_job(self, ref, preview, seed):
        a, _, c, _ = self.d.selection
        if self.radon == PARABOLIC:
            limit = self.moveout.value()/(self.dt_ms or 1.)
            apex = self.apex.value()-a

            def work(check):
                return parabolic_radon(ref, limit, apex, check, preview=preview, seed=seed)
        elif self.radon == HYPERBOLIC:
            speeds = (self.vmin.value(), self.vmax.value())
            apex, pitch = self.apex.value()-a, self.pitch or self.reference
            meta = self.d.vol.meta
            if meta.get("varying_delay"):
                raise ValueError("各道记录起点不同，请统一时间基准后再做双曲线扫描。")
            if meta.get("dt_conflict") and not self.dt_ms:
                raise ValueError("文件采样间隔有冲突，请先核对时间标尺。")
            origin = self.delay_ms/self.dt_ms if self.dt_ms and self.origin.isChecked() else 0.

            def work(check):
                return hyperbolic_radon(ref, speeds, apex, c, pitch, check, preview=preview, seed=seed,
                                        origin_samples=origin)
        else:
            self.factor = 1e6*self.pitch[1]/self.pitch[0] if self.pitch else 1.
            limit = self.slow.value()/self.factor if self.pitch else self.slope.value()

            def work(check):
                return linear_radon(ref, limit, check, preview=preview, seed=seed)
        return work


    def preview_region(self):
        """Coalesce moving gates separately from the full result and slider."""
        d = self.d
        bounds, generation = d.selection, d.generation
        a, b, c, e = bounds
        # A correlation gate uses the exact same samples and lags as a final
        # result. A and B are already visible, so only compute the coefficients.
        preview = not self.paired
        if self.paired and e-c+1 < 8:
            self.reading.setText("互相关分析至少需要 8 个时间采样点")
            return
        if self.radon is not None:
            size = (b-a+1)*(e-c+1)
            if b == a or e-c < 3 or size > 2_000_000 or e-c >= 20_000:
                self.reading.setText("请调整选区，松开后检查范围")
                return
            cost = size * (5 if self.radon == HYPERBOLIC else 1)
            preview = 41 if cost < 100_000 else 21 if cost < 320_000 else 9 if cost < 900_000 else 5
        try:
            work = self.work_for(d._drawn, preview=preview)
        except ValueError as exc:
            self.reading.setText(str(exc))
            return
        d._roi_pending = True

        def publish(result):
            if not d.live_field_region:
                return
            current = generation == d.generation
            if current:
                d._roi_pending = False
            if isinstance(result, Exception):
                if current:
                    self.reading.setText(str(result))
                return
            # An in-flight frame may trail the pointer. Show its actual gate,
            # never use it for a pick, refinement or export at the new gate.
            if self.paired and current:
                self._gate_generation = generation
            self.display(result, preview=True, bounds=bounds)
            if not current:
                self.result = None

        d.roi_worker.submit(work, publish)

    def commit_gate(self):
        """Promote a matching full-resolution drag frame without another FFT."""
        if self._gate_generation != self.d.generation or self.result is None or not self.previewing:
            return False
        self._gate_generation = None
        self.previewing = False
        self.last_frame = self.last_frame.removesuffix(" 预览")
        self.peak.setEnabled(True)
        self.pair_view.strongest.setEnabled(True)
        self.pair_view.more.setEnabled(self.pair_view.pick is not None and self.pair_view.pick[1] is not None)
        self.d._mark_ready()
        return True

    def moving(self):
        self.refinement.stop()
        if self._refining:
            self.worker.cancel()
            self._refining = self.pending = False

    def release_radon(self):
        """Commit the current frame without discarding a running refinement."""
        if self.radon is None or not self.previewing or self.result is None:
            return False
        self.refinement.stop()
        bins = VELOCITY_BINS if self.radon == HYPERBOLIC else SLOPE_BINS
        if self.result.stack.shape[1] == bins:
            self.display(self.comparison or self.result)
        else:
            self.reading.setText("正在补全扫描参数…    ·    " + self.last_frame)
            self._refine()
        return True

    def _refine(self):
        d = self.d
        if (self._refining or not self.previewing or self.radon is None
                or d._drawn != d.index.value() or self.result is None):
            return
        generation = d.generation
        seed = self.result
        self._refining = self.pending = True

        def publish(result):
            if generation != d.generation or self.result is not seed:
                return
            self._refining = self.pending = False
            self.display(result, preview=d._scrubbing)

        self.worker.submit(self.work_for(d._drawn, seed=self.comparison or seed), publish)

    def compute(self):
        d = self.d
        self.invalidate()
        try:
            work = self.work_for(d._drawn)
        except ValueError as exc:
            self.error(str(exc))
            return
        generation = d.generation

        def publish(result):
            if generation != d.generation:
                return
            self.pending = False
            self.display(result)

        self.pending = True
        self.worker.submit(work, publish)

    def display(self, result, *, preview=False, bounds=None):
        if isinstance(result, Exception):
            self.error(str(result) or "选区过大，请缩小范围。")
            return
        self._clear_pick()
        self.previewing = preview
        if self.attributes:
            result, cache = result
            if isinstance(result, FieldPair):
                self._attribute_cache, self._target_cache = cache
                self._delta_limits = result.limits
            else:
                self._attribute_cache = cache
        self.comparison = result if isinstance(result, FieldPair) else None
        if self.comparison:
            # Keep the numerical result independent of which preview is visible.
            result = self.comparison.delta
        self._marker_style()
        if not self.paired:
            self.ridge.setData([], [])
        a, b, c, e = bounds or self.d.selection
        dt = self.dt_ms or 1.
        if self.paired:
            if preview and bounds is None:
                result, face, image = result
                self.pair_view.display(face, image)
                self.pair_view.mark_selection()
            self.pair_view.strongest.setEnabled(not preview)
            self.x = np.arange(a, b+1)
            self.y = result.lags * dt
            values, levels, palette = result.coefficient, (-1, 1), "seismic"
            self.plot.axes(self.axis+"号", f"时移 ({self.t_unit})")
            self.bar.axis.setLabel("r", color=style.TEXT_DIM)
            valid = np.flatnonzero(result.best >= 0)
            edge = np.count_nonzero(np.abs(result.lags[result.best[valid]]) == result.lags[-1])
            summary = f"有效 {len(valid)}/{len(self.x)} {self.axis}"
            if edge:
                summary += f"，{edge} {self.axis}达到时移上限"
            self.help.setText(summary+"。正时移表示对比数据较晚，r 和增益取整数峰。")
            self.pair_view.set_summary(summary, len(valid), edge)
            self.strongest = int(valid[np.argmax(np.abs(values[result.best[valid], valid]))])
        elif self.attributes:
            self.x = np.arange(a, b+1)
            self.y = np.arange(c, e+1)*dt
            values, levels = result.values, result.levels
            palette = {"envelope": "viridis", "phase": "phase", "frequency": "seismic"}[result.kind]
            self.value_unit = {"envelope": "", "phase": "°",
                               "frequency": "Hz" if self.dt_ms else "周/点"}[result.kind]
            if bounds is None or self._palette != palette:
                self.plot.axes(self.axis+"号", f"时间 ({self.t_unit})" if self.dt_ms else "采样点")
                self.bar.axis.setLabel(self.value_unit or "振幅", color=style.TEXT_DIM)
            if not preview:
                self.overlay = pg.PlotDataItem(pen=None, symbol=_PICK_RING, symbolSize=14,
                                               symbolPen=pg.mkPen(_PICK_EDGE, width=1.2),
                                               symbolBrush=style.ACCENT)
            if not preview:
                if self.comparison and result.missing_traces:
                    self.help.setText(f"{result.missing_traces} 道无共同有效值。"+self._attribute_tip)
                else:
                    self.help.setText(f"含缺失值的 {result.missing_traces} 道已留空。点击右图查看原始振幅与属性值。"
                                      if result.missing_traces else self._attribute_tip)
        else:
            if self.radon == LINEAR:
                self.x = result.slopes*self.factor
                xlabel = f"p ({self.p_unit})"
            elif self.radon == PARABOLIC:
                self.x = result.parameters*dt
                xlabel = f"边缘时差 Δt ({self.t_unit})"
            else:
                self.x = result.parameters
                xlabel = self.velocity_label + " (m/s)"
            if self.radon in (PARABOLIC, HYPERBOLIC):
                unit = "条曲线" if self.radon == PARABOLIC else "个速度"
                scale = "带符号振幅" if self.comparison else "峰值 0 dB"
                self.vertex_label.setToolTip(f"{len(self.x)} {unit}  ·  {scale}")
            self.y = np.arange(c, e+1)*dt
            if self.radon == HYPERBOLIC:
                self.y = self.y + result.origin_samples * dt
            if not self.comparison:
                values = np.abs(result.stack)
                self.strongest = np.unravel_index(values.argmax(), values.shape)
                peak = values[self.strongest]
                if not peak:
                    self.error("叠加振幅全为零，请调整选区或扫描范围。")
                    return
                values = 20*np.log10(np.maximum(values/peak, 1.e-6))
                levels, palette = (-self.depth.currentData(), 0), "viridis"
            self.plot.axes(xlabel, f"τ ({self.t_unit})")
            self.bar.axis.setLabel("振幅" if self.comparison else "dB", color=style.TEXT_DIM)
            if not preview:
                self.overlay = pg.PlotDataItem(pen=pg.mkPen("#ffcf47", width=2.5, style=Qt.DashLine),
                                               shadowPen=pg.mkPen("#17384e", width=4))
                self.overlay.setVisible(self.trajectory.isChecked())
        if self.overlay is not None:
            self.overlay.setZValue(5)
            self.d.section.addItem(self.overlay, ignoreBounds=True)
        self.result = result
        if self.paired:
            self.pair_view.ridge()
        if self.comparison:
            self._paint_comparison()
        else:
            self._paint_map(values, levels, palette)
        dx = 1 if self.radon is None else (self.x[-1]-self.x[0])/(len(self.x)-1)
        left, top = self.x[0]-dx/2, self.y[0]-dt/2
        self.image.setRect(QtCore.QRectF(left, top, len(self.x)*dx, len(self.y)*dt))
        self.stack.setCurrentWidget(self.plot)
        bins = VELOCITY_BINS if self.radon == HYPERBOLIC else SLOPE_BINS
        full_dx = 1 if self.radon is None else (self.x[-1]-self.x[0])/(bins-1)
        key = (self.d.mode, self.radon, self.paired, self.p_unit, self.t_unit,
               getattr(result, "origin_samples", 0.))
        self.plot.bind_grid(key, self.x, self.y, full_dx, dt)
        self._frame_slots = (self.d.source.currentIndex(),)
        if self.paired:
            self._frame_slots += (self.target.currentData(),)
        elif self.comparison:
            self._frame_slots = self.d.pair.indices
        source = self._source_label(self._frame_slots)
        self.last_frame = f"{self.name} · {source} · {self.d.slice_label.text()} {self.d._drawn}"
        if self.radon is not None or bounds is not None:
            self.last_frame += f" · {self.axis} {a}–{b} · 采样 {c}–{e}"
        self.peak.setEnabled(not preview)
        if preview:
            if self.radon is not None and len(self.x) < bins:
                self.last_frame += f" · 全道预览 {len(self.x)}/{bins}"
                if bounds is None and self.d._drawn == self.d.index.value():
                    self.refinement.start()
            elif self.radon is not None:
                self.last_frame += " · 参数已补全"
            else:
                self.last_frame += " 预览"
            if self.paired and bounds is not None and self._gate_generation == self.d.generation:
                x = self.pair_view.selected_channel
                self.select_trace(self.strongest if x is None else int(x-a))
            else:
                self.reading.setText(self.last_frame)
            return
        if self.attributes and self.attribute_pick and self.attribute_pick[0] == (self.d.mode, self.d.selection):
            self.select_attribute(*self.attribute_pick[1:])
        elif (self.paired and self.pair_view.selected_channel is not None
              and a <= self.pair_view.selected_channel <= b):
            self.select_trace(int(self.pair_view.selected_channel-a))
        else:
            self.locate_peak()
        self.d._mark_ready()

    def _paint_map(self, values, levels, palette):
        gap = render.GATED_COLOR if self.attributes else None
        if self.plot.vb.state["background"] != gap:
            self.plot.vb.setBackgroundColor(gap)
        if palette != self._palette:
            if palette == "phase":
                # Both ends represent the same phase. Avoid a color seam at ±180°.
                cmap = pg.ColorMap(np.linspace(0, 1, 7), list(render.PHASE_COLORS))
            else:
                cmap = pg.ColorMap(np.linspace(0, 1, 256), render.lut(palette))
            self.bar.setColorMap(cmap)
            self._palette = palette
        self.bar.setLevels(levels)
        self.image.setImage(values, autoLevels=False, levels=levels)

    def comparison_scale(self, index):
        levels, palette = self.comparison.scale(index)
        if not self.attributes:
            levels = tuple(v*self.clip.currentData()/100. for v in levels)
        return levels, palette

    def _paint_comparison(self):
        index = self.views.checkedId()
        values = self.comparison.values(index)
        if not self.attributes:
            magnitude = np.abs(values)
            peak = np.unravel_index(magnitude.argmax(), values.shape)
            self.strongest = peak if magnitude[peak] else None
        self._paint_map(values, *self.comparison_scale(index))

    def _change_view(self, *_):
        # Purely a display change. Never launch another transform or reset zoom.
        if self.comparison is None or self.result is None:
            return
        self._paint_comparison()
        if not self.previewing and not self.attributes:
            self.peak.setEnabled(self.strongest is not None)
            if not self._slant or self._slant[2]:
                self.locate_peak()

    def locate_peak(self):
        if self.result is None or self.previewing:
            return
        self.plot.clear_cursor()
        if self.paired:
            self.select_trace(self.strongest)
        elif self.attributes:
            self.attribute_pick = None
            self.overlay.setData([], [])
            self.marker.setData([], [])
            self.peak.setEnabled(False)
            self.reading.setText("悬停查看 A、B 和差值，点击右图固定拾取点。" if self.comparison
                                 else "悬停查看属性值，点击右图固定拾取点。")
        elif self.strongest is None:
            self.overlay.setData([], [])
            self.marker.setData([], [])
            self._slant = None
            self.peak.setEnabled(False)
            self.reading.setText("当前差值全为零。" if self.views.checkedId() == 2 else "当前叠加振幅全为零。")
        else:
            self.select_slant(*self.strongest, automatic=True)

    def _cell(self, point):
        col = 0 if len(self.x) == 1 else round((point.x()-self.x[0])/(self.x[1]-self.x[0]))
        row = round((point.y()-self.y[0])/(self.dt_ms or 1.))
        return max(0, min(row, len(self.y)-1)), max(0, min(col, len(self.x)-1))

    def _hover(self, point):
        if point is None:
            self.readout.setCurrentWidget(self.reading)
            return
        if self.result is None or self.previewing:
            return
        row, col = self._cell(point)
        x, y = self.x[col], self.y[row]
        self.plot.point(x, y)
        if self.paired:
            r = self.result.coefficient[row, col]
            value = f"{r:+.4f}" if np.isfinite(r) else "—"
            text = f"{self.axis}号 {x}    ·    时移 {y:+g} {self.t_unit}    ·    r {value}"
        elif self.attributes:
            text = self._attribute_reading(row, col)
        else:
            param = (f"p {x:+.5g} {self.p_unit}", f"Δt {x:+.5g} {self.t_unit}",
                     f"{self.velocity_label} {x:g} m/s")[self.radon]
            if self.comparison:
                text = f"{param}  ·  τ {y:g} {self.t_unit}  ·  {self._pair_reading(row, col)}"
            else:
                db = self.image.image[row, col]
                level = f"{db:.2f} dB" if db > -120 else "≤ −120 dB"
                text = (f"{param}    ·    τ {y:g} {self.t_unit}    ·    "
                        f"振幅 {self.result.stack[row, col]:.4g}    ·    {level}")
        self.hover.setText(text)
        self.readout.setCurrentWidget(self.hover)

    def _clicked(self, event):
        pos = event.scenePos()
        if (event.button() != Qt.LeftButton or self.result is None or self.previewing
                or not self.plot.vb.sceneBoundingRect().contains(pos)):
            return
        point = self.plot.vb.mapSceneToView(pos)
        if not self.image.sceneBoundingRect().contains(pos):
            return
        self.plot.clear_cursor()
        row, col = self._cell(point)
        if self.paired:
            self.select_trace(col)
        else:
            if self.attributes:
                self.select_attribute(row, col)
            else:
                self.select_slant(row, col)

    def select_attribute(self, row, col):
        d = self.d
        self.peak.setEnabled(True)
        self.attribute_pick = ((d.mode, d.selection), row, col)
        x, t = int(self.x[col]), d.selection[2]+row
        self.marker.setData([x], [self.y[row]])
        raw = d.face[t, x]
        if d.section.wave:
            if np.isfinite(raw):
                self.overlay.setData([t], [raw])
            else:
                self.overlay.setData([], [])
        else:
            self.overlay.setData([x], [t])
        self.reading.setText(self._attribute_reading(row, col))

    def _pair_reading(self, row, col):
        def number(index):
            value = self.comparison.values(index)[row, col]
            return f"{value:.4g}" if np.isfinite(value) else "—"
        unit = self.value_unit if self.attributes else ""
        return f"A {number(0)}   B {number(1)}   Δ {number(2)} {unit}".rstrip()

    def _attribute_reading(self, row, col):
        x = int(self.x[col])
        if self.comparison:
            return f"{self.axis}号 {x}  ·  {self.y[row]:g} {self.t_unit}  ·  {self._pair_reading(row, col)}"
        raw = self.d.face[self.d.selection[2]+row, x]
        value = self.result.values[row, col]
        reading = f"{value:.5g} {self.value_unit}" if np.isfinite(value) else "无效"
        amplitude = f"{raw:.5g}" if np.isfinite(raw) else "无效"
        return (f"{self.axis}号 {x}    ·    {self.y[row]:g} {self.t_unit}"
                f"    ·    振幅 {amplitude}    ·    {self.name} {reading}")

    def select_slant(self, row, col, *, automatic=False):
        a, b, c, e = self.d.selection
        self._slant = row, col, automatic
        self._marker_style(automatic)
        label = "主峰" if automatic else "手动拾取"
        if self.comparison:
            label = "主峰" if automatic else "拾取"
            param = (f"p {self.x[col]:+.5g} {self.p_unit}", f"Δt {self.x[col]:+.5g} {self.t_unit}",
                     f"{self.x[col]:g} m/s")[self.radon]
            self.reading.setText(f"{label} · {param} · τ {self.y[row]:g} {self.t_unit}"
                                 f"  ·  {self._pair_reading(row, col)}")
        if self.radon != LINEAR:
            # Include the apex itself, including at the first/last time in the gate.
            x = np.r_[np.linspace(0, self.result.apex, 401),
                      np.linspace(self.result.apex, b-a, 401)[1:]]
            y = self.result.trajectory(c+row, x, col)
            inside = (y >= c) & (y <= e)
            self.overlay.setData(x[inside]+a, y[inside])
            self.marker.setData([self.x[col]], [self.y[row]])
            param = (f"Δt {self.x[col]:+.5g} {self.t_unit}" if self.radon == PARABOLIC
                     else f"{self.velocity_label} {self.x[col]:g} m/s")
            if not self.comparison:
                self.reading.setText(f"{label} · {param}    ·    τ {self.y[row]:g} {self.t_unit}"
                                     f"    ·    振幅 {self.result.stack[row, col]:.4g}")
            return
        mid = (a+b)/2
        slope = self.result.slopes[col]
        if slope:
            lo, hi = sorted((mid-row/slope, mid+(e-c-row)/slope))
            a, b = max(a, lo), min(b, hi)
        xs = np.array([a, b])
        self.overlay.setData(xs, c+row+slope*(xs-mid))
        p, tau = self.x[col], self.y[row]
        self.marker.setData([p], [tau])
        if self.comparison:
            return
        speed = f"    ·    视速度 {1e6/abs(p):.0f} m/s" if p and self.pitch else ""
        self.reading.setText(f"{label} · p {p:+.5g} {self.p_unit}    ·    τ {tau:g} {self.t_unit}{speed}"
                             f"    ·    振幅 {self.result.stack[row, col]:.4g}")

    def select_trace(self, col):
        row = self.result.best[col]
        x = self.x[col]
        if row < 0:
            self.pair_view.select(x, None)
            self.marker.setData([], [])
            self.pair_view.clear_details()
            self.reading.setText(f"{self.axis}号 {x}    ·    有效采样不足或振幅不变")
            return
        lag = self.result.lags[row]
        estimate = self.result.refined[col]
        available = np.isfinite(estimate)
        delay = estimate if available else lag
        self.pair_view.select(x, delay)
        self.marker.setData([x], [delay*(self.dt_ms or 1.)])
        r = self.result.coefficient[row, col]
        at_limit = abs(lag) == self.lag.value()
        flags = []
        if at_limit:
            flags.append("达到时移上限")
        elif not available:
            flags.append("仅整数峰")
        if r <= -.8:
            flags.append("反相匹配")
        # Keep the sign convention explicit. Small non-zero offsets must not
        # round to "0 ms" while the direction still says earlier/later.
        value = delay*(self.dt_ms or 1.)
        magnitude = f"{abs(value):.3f}".rstrip("0").rstrip(".") if abs(value) >= .001 else f"{abs(value):.2g}"
        direction = "B 比 A 晚" if delay > 0 else "B 比 A 早"
        sign = "+" if delay > 0 else ""
        shift = f"{direction} {sign}{magnitude} {self.t_unit}" if delay else "A 与 B 同时到达"
        self.reading.setText("    ·    ".join([f"{self.axis}号 {x}", shift, f"r {r:+.3f}", *flags]))
        self.pair_view.set_details(x, delay, lag, r, self.result.gain[col], available, flags)
