"""Review the variables, axis assignments and scales of a multi-file import."""
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets

from . import loaders
from .settings_cards import SettingsCards
from .widgets import WheelSafeComboBox
from .volume import compare_plan, compare_refusal


@dataclass
class Selection:
    infos: list
    info: loaders.VariableInfo
    roles: list
    scales: tuple
    remember: bool


class ImportRow:
    def __init__(self, grid, row, host, path, infos):
        self.infos = infos
        self.path = path
        self.variable = WheelSafeComboBox()
        self.axes = WheelSafeComboBox()
        self.variable.setMinimumWidth(170)
        self.variable.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.variable.setMinimumContentsLength(11)
        for info in sorted(infos, key=lambda v: -v.ndim):
            if 1 <= info.ndim <= 3 and min(info.shape) > 0:
                shape = " × ".join(map(str, info.shape))
                self.variable.addItem(f"{info.key}   {shape}", info)
        if not self.variable.count():
            raise loaders.LoadError(f"{Path(path).name} 没有可比较的一至三维数组。")
        self.extra = loaders.load_meta(path, self.variable.currentData().key)
        self.dt = SettingsCards._spin(0.001, 1000, 1000 * self.extra.get("dt", host.spin_dt.value()), 3, "")
        self.dx = SettingsCards._spin(0.01, 10000, self.extra.get("dx", host.spin_dx.value()), 3, "")
        self.ds = SettingsCards._spin(0.01, 10000, self.extra.get("ds", host.spin_ds.value()), 3, "")
        self.source = QtWidgets.QLabel()
        label = QtWidgets.QLabel(Path(path).name)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setMaximumWidth(160)
        label.setToolTip(str(path))
        for j, w in enumerate((label, self.variable, self.axes, self.dt, self.dx, self.ds, self.source)):
            grid.addWidget(w, row, j)
        self.variable.currentIndexChanged.connect(self.update_axes)
        self.update_axes()

    def update_axes(self):
        info = self.variable.currentData()
        self.variable.setToolTip(self.variable.currentText())
        memory = loaders.get_axis_memory(f"{loaders.file_fingerprint(self.path)}:{info.key}")
        guess = list(info.roles or memory or loaders.guess_roles(info.shape))
        self.axes.clear()
        choices = [("time",)] if info.ndim == 1 else (
            list(permutations(("recv", "time"))) if info.ndim == 2 else
            list(permutations(("shot", "recv", "time"))))
        for roles in choices:
            self.axes.addItem(" × ".join(role[0].upper() for role in roles), list(roles))
            if list(roles) == guess:
                self.axes.setCurrentIndex(self.axes.count() - 1)
        self.axes.setEnabled(not info.roles and info.ndim > 1)
        self.source.setText("道头" if info.roles else "已记住" if memory else "请核对")
        self.source.setToolTip(self.extra.get("meta", {}).get("summary", "无道头时沿用当前标尺，请核实单位。"))
        self.ds.setEnabled(info.ndim == 3)
        self.dx.setEnabled(info.ndim >= 2)

    def selection(self, remember):
        return Selection(self.infos, self.variable.currentData(), self.axes.currentData(),
                         (self.dt.value() / 1000, self.dx.value(), self.ds.value()), remember)


class BatchImport(QtWidgets.QDialog):
    def __init__(self, host, sources):
        super().__init__(host)
        self.setWindowTitle("打开并对比")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        title = QtWidgets.QLabel("核对变量和采样标尺")
        title.setObjectName("Title")
        layout.addWidget(title)
        layout.addWidget(QtWidgets.QLabel("S 炮点    R 检波点    T 时间    ·    轴序按原始维度填写。无道头时使用当前标尺作为初值。"))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        frame = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(frame)
        grid.setVerticalSpacing(12)
        for col, label in enumerate(("文件", "变量与形状", "轴序", "dt (ms)", "dx (m)", "ds (m)", "轴序来源")):
            grid.addWidget(QtWidgets.QLabel(label), 0, col)
        self.rows = [ImportRow(grid, i + 1, host, path, infos) for i, (path, infos) in enumerate(sources)]
        scroll.setWidget(frame)
        scroll.setMinimumHeight(frame.sizeHint().height() + 24)
        layout.addWidget(scroll)
        self.remember = QtWidgets.QCheckBox("记住这些变量的轴序，以便下次恢复")
        self.remember.setChecked(True)
        layout.addWidget(self.remember)
        self.note = QtWidgets.QLabel()
        self.note.setObjectName("Hint")
        layout.addWidget(self.note)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        controls.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        controls.rejected.connect(self.reject)
        self.submit = controls.addButton("确认并打开", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.submit.setObjectName("Primary")
        self.submit.clicked.connect(self.accept)
        layout.addWidget(controls)
        for row in self.rows:
            row.variable.currentIndexChanged.connect(self.validate)
            row.axes.currentIndexChanged.connect(self.validate)
            for spin in (row.dt, row.dx, row.ds):
                spin.valueChanged.connect(self.validate)
        self.validate()
        self.resize(min(host.screen().availableGeometry().width()-24, 1020), self.sizeHint().height())

    def validate(self):
        if any(r.axes.currentData() is None for r in self.rows):
            return
        selections = self.selections()
        # Validate with the live comparison rules, without reading any samples.
        volumes = [loaders.build_volume(s.info.key, np.broadcast_to(np.uint8(0), s.info.shape), s.roles)
                   for s in selections]
        plan = compare_plan(volumes)
        self.submit.setEnabled(plan.ok)
        if not plan.ok:
            self.note.setText(compare_refusal(volumes))
        elif not plan.trace_ok:
            self.note.setText("时间点数不同，仅部分切面可并排查看。")
        elif len({s.scales for s in selections}) > 1:
            self.note.setText("标尺不同，将按索引并排查看。数据不会自动重采样。")
        else:
            self.note.setText("默认按索引联动。位置和幅值单位还需结合数据来源确认。")

    def selections(self):
        return [r.selection(self.remember.isChecked()) for r in self.rows]
