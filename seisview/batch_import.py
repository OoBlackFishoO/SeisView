"""Review the variables, axis assignments and scales of a multi-file import."""
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets

from . import calibration, loaders
from .models import MAX_DATASETS, source_label
from .settings_cards import SettingsCards, confirm_scale_overrides
from .widgets import MarkedCheckBox, WheelSafeComboBox
from .volume import compare_plan, compare_refusal


@dataclass
class Selection:
    infos: list
    info: loaders.VariableInfo
    roles: list
    scales: tuple
    remember: bool
    reviewed: bool = False
    scale_sources: tuple = ()

    def preview(self):
        # Use just the shape for comparison, including before a new-window handoff.
        shape = self.info.shape or (1,)
        return loaders.build_volume(self.info.key, np.broadcast_to(np.uint8(0), shape), self.roles)

    def packet(self):
        return dict(key=self.info.key, shape=list(self.info.shape), roles=list(self.roles),
                    scales=list(self.scales), remember=self.remember, reviewed=self.reviewed,
                    scale_sources=list(self.scale_sources))

    @classmethod
    def unpack(cls, infos, spec):
        info = next((v for v in infos if v.key == spec["key"] and list(v.shape) == spec["shape"]), None)
        if info is None:
            raise loaders.LoadError("文件或所选变量已发生变化，请重新打开。")
        return cls(infos, info, spec["roles"], tuple(spec["scales"]), spec["remember"],
                   bool(spec.get("reviewed")), calibration.valid_sources(spec.get("scale_sources")))


class ImportRow:
    def __init__(self, grid, row, host, path, infos):
        self.infos = infos
        self.path = path
        self.variable = WheelSafeComboBox()
        self.axes = WheelSafeComboBox()
        self.variable.setMinimumWidth(208)
        self.variable.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.variable.setMinimumContentsLength(11)
        for info in sorted(infos, key=lambda v: -v.ndim):
            if 1 <= info.ndim <= 3 and min(info.shape) > 0:
                shape = " × ".join(map(str, info.shape))
                self.variable.addItem(f"{info.key}   {shape}", info)
        if not self.variable.count():
            raise loaders.LoadError(f"{Path(path).name} 没有可比较的一至三维数组。")
        self.extra = loaders.load_meta(path, self.variable.currentData().key)
        self.dt = SettingsCards._spin(0.001, 1000, 1000 * self.extra.get("dt", host.spin_dt.value()), 3, "", scale=True)
        self.dx = SettingsCards._spin(0.01, 10000, self.extra.get("dx", host.spin_dx.value()), 3, "", scale=True)
        self.ds = SettingsCards._spin(0.01, 10000, self.extra.get("ds", host.spin_ds.value()), 3, "", scale=True)
        self.fields = self.dt, self.dx, self.ds
        self.header = self.extra.get("meta", {}).get("header_scales", (None,)*3)
        self.origins = ["file" if v is not None else "default" for v in self.header]
        self.defaults = tuple(box.value() for box in self.fields)
        for i, field in enumerate(self.fields):
            field.valueChanged.connect(lambda _, j=i: self.edited(j))
        self.source = QtWidgets.QLabel()
        self.label = label = QtWidgets.QLabel(Path(path).name)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setMaximumWidth(160)
        label.setToolTip(str(path))
        for j, w in enumerate((label, self.variable, self.axes, self.dt, self.dx, self.ds, self.source)):
            grid.addWidget(w, row, j)
        self.edits = set()
        self.exact = list(self.header)
        self.saved_scales = host._remembered_scales
        self.variable.currentIndexChanged.connect(self.update_axes)
        self.axes.currentIndexChanged.connect(self.restore_scales)
        self.update_axes()

    def update_axes(self):
        info = self.variable.currentData()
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
        self.source.setToolTip(self.extra.get("meta", {}).get("summary", "沿用当前标尺，请核对单位"))
        self.ds.setEnabled(info.ndim == 3)
        self.dx.setEnabled(info.ndim >= 2)

    def restore_scales(self):
        roles = self.axes.currentData()
        if not roles:
            return
        saved = self.saved_scales(self.path, self.variable.currentData().key, roles)
        for i, box in enumerate(self.fields):
            if i in self.edits:
                continue  # An explicit edit in this dialog has priority.
            self.exact[i] = self.header[i] if saved[i] is None else saved[i]
            self.origins[i] = ("manual" if saved[i] is not None else
                               "file" if self.header[i] is not None else "default")
            with QtCore.QSignalBlocker(box):
                box.setValue(self.defaults[i] if saved[i] is None else saved[i] * (1000 if i == 0 else 1))

    def edited(self, i):
        self.edits.add(i)
        self.exact[i] = None
        self.origins[i] = "manual"

    def selection(self, remember):
        values = (self.dt.value() / 1000, self.dx.value(), self.ds.value())
        # Preserve the precision of a file header even when copied to other rows.
        scales = tuple(x if x is not None else value for x, value in zip(self.exact, values))
        return Selection(self.infos, self.variable.currentData(), self.axes.currentData(),
                         scales, remember, reviewed=True, scale_sources=tuple(self.origins))


class BatchImport(QtWidgets.QDialog):
    def __init__(self, host, sources):
        super().__init__(host)
        self.coordinates = host.coordinates
        self.setWindowTitle("打开并对比")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        title = QtWidgets.QLabel("选择变量与轴序")
        title.setObjectName("Title")
        layout.addWidget(title)
        guide = QtWidgets.QLabel("S 炮点　 R 检波点　 T 时间　　 同形数据共用缺失的标尺，未知时可直接按参考值查看。")
        guide.setObjectName("Hint")
        guide.setToolTip("轴序按文件原始维度填写")
        layout.addWidget(guide)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        frame = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(frame)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)
        for col, label in enumerate(("文件", "变量与形状", "轴序", "dt (ms)", "dx (m)", "ds (m)", "轴序来源")):
            grid.addWidget(QtWidgets.QLabel(label), 0, col)
        self.grid = grid
        self.rows = [ImportRow(grid, i + 1, host, path, infos) for i, (path, infos) in enumerate(sources)]
        paths = [Path(row.path) for row in self.rows]
        for row, path in zip(self.rows, paths):
            same = [src for src in paths if src.name.casefold() == path.name.casefold()]
            text = source_label(path, same)
            fm = row.label.fontMetrics()
            row.label.setText(fm.elidedText(text, QtCore.Qt.ElideMiddle, row.label.maximumWidth()))
            row.label.setAccessibleName(text)
        scroll.setWidget(frame)
        scroll.setMinimumHeight(frame.sizeHint().height() + 24)
        layout.addWidget(scroll)
        actions = QtWidgets.QHBoxLayout()
        self.remember = MarkedCheckBox("记住轴序")
        self.remember.setChecked(True)
        actions.addWidget(self.remember)
        actions.addStretch()
        self.share = QtWidgets.QPushButton("沿用首份标尺")
        self.share.setAutoDefault(False)
        self.share.setVisible(len(self.rows) > 1)
        self.share.setToolTip("仅将首份已启用的标尺应用到其余行，跳过未启用的参考值。")
        self.share.clicked.connect(self.share_scales)
        actions.addWidget(self.share)
        layout.addLayout(actions)
        self.note = QtWidgets.QLabel()
        self.note.setObjectName("Hint")
        layout.addWidget(self.note)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        controls.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        controls.rejected.connect(self.reject)
        self.submit = controls.addButton("打开并对比", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.submit.setObjectName("Primary")
        self.submit.clicked.connect(self.accept)
        layout.addWidget(controls)
        self.initial = len(self.rows)
        self.scroll = scroll
        for i, row in enumerate(self.rows):
            self._connect(row, i+1)
        self.validate()
        self.resize(min(host.screen().availableGeometry().width()-24, 1020), self.sizeHint().height())

    def _connect(self, row, index, *, extra=False):
        row.variable.currentIndexChanged.connect(self.validate)
        row.axes.currentIndexChanged.connect(self.validate)
        for spin in row.fields:
            spin.valueChanged.connect(self.validate)
        row.change = None
        if row.variable.count() > 1 and self.initial < MAX_DATASETS:
            row.change = QtWidgets.QPushButton("移除" if extra else "＋ 变量")
            row.change.setAutoDefault(False)
            row.change.setObjectName("Ghost")
            row.change.setToolTip("移除此行" if extra else "从同一文件再选一个变量")
            row.change.clicked.connect(lambda: self._change_rows(row, extra))
            self.grid.addWidget(row.change, index, 7)

    def _available(self, row):
        used = {r.variable.currentData().key for r in self.rows if r.path == row.path}
        return next((i for i in range(row.variable.count())
                     if row.variable.itemData(i).key not in used), None)

    def _change_rows(self, row, remove):
        if remove:
            self.rows.remove(row)
            for widget in (row.label, row.variable, row.axes, *row.fields, row.source, row.change):
                self.grid.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
        else:
            idx = self._available(row)
            if len(self.rows) >= MAX_DATASETS or idx is None:
                return
            slot = next(i for i in range(self.initial+1, MAX_DATASETS+1)
                        if self.grid.itemAtPosition(i, 0) is None)
            other = ImportRow(self.grid, slot, self.parentWidget(), row.path, row.infos)
            other.label.setText(row.label.text())
            other.variable.setCurrentIndex(idx)
            if (row.variable.currentData().shape == other.variable.currentData().shape
                    and not other.variable.currentData().roles
                    and not loaders.get_axis_memory(f"{loaders.file_fingerprint(row.path)}:{other.variable.currentData().key}")):
                other.axes.setCurrentIndex(row.axes.currentIndex())
            self.rows.insert(slot-1, other)
            self._connect(other, slot, extra=True)
        self.scroll.setMinimumHeight(self.scroll.widget().sizeHint().height()+24)
        self.validate()

    def share_scales(self):
        choices = self.selections()
        scales = choices[0].scales
        copies = [(n, row.header, choices[n-1].scales, scales, self._copy_axes(row))
                  for n, row in enumerate(self.rows[1:], 2)]
        if not confirm_scale_overrides(self, copies):
            return
        for n, header, old, _, axes in copies:
            row = self.rows[n-1]
            for i in axes:
                if old[i] == scales[i] and row.origins[i] not in calibration.PENDING:
                    continue
                row.edits.add(i)
                row.exact[i] = scales[i]
                row.origins[i] = calibration.copied_origin(
                    self.rows[0].origins[i], scales[i], header[i])
        self.validate()

    def _copy_axes(self, row):
        first = self.rows[0]
        return tuple(i for i, source in enumerate(first.origins)
                     if source not in calibration.PENDING
                     and first.fields[i].isEnabled() and row.fields[i].isEnabled())

    def validate(self):
        if any(r.axes.currentData() is None for r in self.rows):
            return
        for row in self.rows[:self.initial]:
            if row.change is not None:
                row.change.setEnabled(len(self.rows) < MAX_DATASETS and self._available(row) is not None)
        for row in self.rows[self.initial:]:
            if any(r is not row and r.path == row.path and r.variable.currentData().key == row.variable.currentData().key
                   for r in self.rows):
                self.submit.setEnabled(False)
                self.note.setText("同一文件中已选择此变量，请更换变量或移除重复行。")
                self.note.show()
                return
        selections = self.selections()
        # Validate with the live comparison rules, without reading any samples.
        volumes = [s.preview() for s in selections]
        for row, v, choice in zip(self.rows, volumes, selections):
            for i, field in enumerate(calibration.FIELDS):
                if row.origins[i] in ("shared", "preset", "unknown"):
                    row.origins[i] = "default"
                value = choice.scales[i]
                if row.origins[i] == "default":
                    value = row.defaults[i] / (1000 if i == 0 else 1)
                setattr(v, field, value)
            calibration.apply(v, row.origins)
        calibration.share_missing(volumes, self.coordinates)
        for row, v in zip(self.rows, volumes):
            row.origins = list(calibration.origins(v))
            row.exact = list(calibration.values(v))
            for i, box in enumerate(row.fields):
                with QtCore.QSignalBlocker(box):
                    box.setValue(row.exact[i] * (1000 if i == 0 else 1))
                box.setToolTip(calibration.SOURCES[row.origins[i]] + "标尺，按末位非零数字增减，可直接输入。")
        selections = self.selections()
        self.share.setEnabled(any(self._copy_axes(row) for row in self.rows[1:]))
        plan = compare_plan(volumes)
        self.submit.setEnabled(plan.ok)
        if not plan.ok:
            self.note.setText(compare_refusal(volumes))
        elif not plan.trace_ok:
            self.note.setText("时间点数不同，仅部分切面可并排查看。")
        elif len({s.scales for s in selections}) > 1:
            self.note.setText("标尺不同，将按索引并排查看。数据不会自动重采样。")
        else:
            self.note.clear()
        self.note.setVisible(bool(self.note.text()))

    def selections(self):
        return [r.selection(self.remember.isChecked()) for r in self.rows]
