"""Explicit acquisition geometry for one CMP. Never infer offsets from receiver pitch."""
from __future__ import annotations

import re

import numpy as np
from PySide6 import QtCore, QtWidgets

from .analysis_dialog import button, segments
from .section_tools import label
from .velocity import Geometry
from .widgets import WheelSafeSpinBox, analysis_input

Qt = QtCore.Qt


def offsets_from_text(text, count, first=0, last=None):
    """One full offset per trace. Accept spreadsheet rows or columns, including signed offsets."""
    if len(text) > 2_000_000:
        raise ValueError("偏移距列表过长，请只粘贴一行或一列数值。")
    tokens = re.split(r"[\s,，;；]+", text.strip()) if text.strip() else []
    last = count-1 if last is None else last
    selected = last-first+1
    if len(tokens) == count:
        tokens = tokens[first:last+1]
    elif len(tokens) != selected:
        portion = f"或所选 {selected} 道" if selected != count else ""
        raise ValueError(f"需要整组 {count} 道{portion}的全偏移距，实际读到 {len(tokens)} 个。")
    try:
        return np.asarray(tokens, dtype=float)
    except ValueError as exc:
        raise ValueError("偏移距只须填写数值，用空格、逗号或换行分隔。") from exc


class GeometryForm(QtWidgets.QFrame):
    submitted = QtCore.Signal(object, int, int)

    def __init__(self, shape, dt):
        super().__init__()
        self.setObjectName("Panel")
        self.nt, self.nx = shape
        main = QtWidgets.QVBoxLayout(self)
        main.setContentsMargins(16, 9, 16, 9)
        main.addStretch()
        # Only the input fields scroll. Keep errors and the action row in view.
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("GatherFields")
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignCenter)
        scroll.setSizeAdjustPolicy(QtWidgets.QAbstractScrollArea.AdjustToContents)
        scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        main.addWidget(scroll)
        center = QtWidgets.QWidget()
        center.setMaximumWidth(555)
        center.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        scroll.setWidget(center)
        layout = QtWidgets.QVBoxLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(label("核对共中心点道集（CMP）", "Title"))
        note = label("各道应来自同一中心点。全偏移距是炮点到检波点的距离，不能直接套用检波器间距。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.details = button("采样与道号范围", "Toggle")
        self.details.setCheckable(True)
        self.details.setToolTip("修改采样间隔、记录起始时间或起止道号")
        layout.addWidget(self.details)
        self.more = QtWidgets.QWidget()
        self.details.toggled.connect(self.more.setVisible)
        grid = QtWidgets.QGridLayout(self.more)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(5)
        layout.addWidget(self.more)

        def entry(title, text):
            edit = QtWidgets.QLineEdit(text)
            edit.setAccessibleName(title)
            edit.setAlignment(Qt.AlignCenter)
            edit.setPlaceholderText("请填写")
            edit.setMaxLength(20)
            edit.setMinimumWidth(44)
            edit.setFixedHeight(30)
            return edit

        self.first, self.last = (analysis_input(WheelSafeSpinBox()) for _ in range(2))
        self.dt = entry("采样间隔，毫秒", f"{dt*1000:.12g}" if dt else "")
        self.start = entry("记录起始时间，毫秒", "0")
        for i, (title, widget) in enumerate((("采样间隔 (ms)", self.dt), ("起始时间 (ms)", self.start),
                                             ("起始道号", self.first), ("结束道号", self.last))):
            grid.addWidget(label(title), 0, i)
            grid.addWidget(widget, 1, i)
            grid.setColumnStretch(i, 1)
            if i >= 2:
                widget.setAccessibleName(title)
                widget.setRange(0, self.nx-1)
        self.last.setValue(self.nx-1)
        self.more.setVisible(not dt)
        self.details.setChecked(not dt)
        for box in (self.dt, self.start):
            box.textChanged.connect(self._summary)
        for box in (self.first, self.last):
            box.valueChanged.connect(self._summary)
        self._summary()
        row = QtWidgets.QHBoxLayout()
        self.mode = segments(row, ("等间隔偏移距", "逐道粘贴"), role="AnalysisOption")
        row.addStretch()
        layout.addLayout(row)
        self.options = QtWidgets.QStackedWidget()
        self.options.setObjectName("GeometryFields")
        regular = QtWidgets.QWidget()
        fields = QtWidgets.QGridLayout(regular)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(6)
        self.zero, self.step = entry("第 0 道全偏移距，米", "0"), entry("每道全偏移距增量，米", "")
        for i, (title, widget) in enumerate((("第 0 道全偏移距 (m)", self.zero),
                                             ("相邻道全偏移距增量 (m)", self.step))):
            fields.addWidget(label(title), 0, i)
            fields.addWidget(widget, 1, i)
        self.offset_hint = label("可填负数。增量为相邻两道全偏移距之差。")
        self.offset_hint.setWordWrap(True)
        fields.addWidget(self.offset_hint, 2, 0, 1, 2)
        self.zero.textChanged.connect(self._summary)
        self.step.textChanged.connect(self._summary)
        self.custom = QtWidgets.QPlainTextEdit()
        self.custom.setAccessibleName("整组或所选各道的全偏移距，米")
        self.custom.setPlaceholderText(f"按原始道序粘贴全部 {self.nx} 道或仅所选各道的全偏移距（m）。可用空格、逗号或换行分隔。")
        self.options.addWidget(regular)
        self.options.addWidget(self.custom)
        self.options.setFixedHeight(max(94, fields.minimumSize().height()))
        self.mode.idClicked.connect(self.options.setCurrentIndex)
        layout.addWidget(self.options)
        self.offset_choice = button("使用坐标距离")
        self.offset_choice.hide()
        main.addWidget(self.offset_choice)
        self.message = label("", "SourceName")
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(32)
        main.addWidget(self.message)
        bottom = QtWidgets.QHBoxLayout()
        self.cancel = button("返回")
        self.demo = button("用示例体验")
        self.apply = button("确认 CMP 并试算", "Primary")
        self.apply.clicked.connect(self._submit)
        bottom.addWidget(self.demo)
        bottom.addStretch()
        bottom.addWidget(self.cancel)
        bottom.addWidget(self.apply)
        main.addLayout(bottom)
        main.addStretch()

    def _summary(self, *_):
        lo, hi = self.first.value(), self.last.value()
        def value(field):
            return field.text() if len(field.text()) <= 9 else field.text()[:8]+"…"

        self.details.setText(f"采样 {value(self.dt) or '待填'} ms   ·   起始 {value(self.start) or '待填'} ms"
                             f"   ·   道 {lo}–{hi}     修改")
        if hasattr(self, "step"):
            try:
                a, b = float(self.zero.text()), float(self.step.text())
                self.offset_hint.setText(f"所选范围    {a+b*lo:g} 至 {a+b*hi:g} m    ·    共 {hi-lo+1} 道")
            except ValueError:
                self.offset_hint.setText("可填负数。增量为相邻两道全偏移距之差。")

    def fill(self, geom, left, right):
        self.dt.setText(f"{geom.dt*1000:.12g}")
        self.start.setText(f"{geom.first_time*1000:.12g}")
        self.first.setValue(left)
        self.last.setValue(right)
        self.fill_offsets(geom.offsets, left, right)

    def fill_offsets(self, values, left, right):
        delta = np.diff(values)
        if np.allclose(delta, delta[0], atol=1.e-9, rtol=1.e-10):
            self.mode.button(0).click()
            self.zero.setText(f"{values[0]-left*delta[0]:.12g}")
            self.step.setText(f"{delta[0]:.12g}")
        else:
            self.mode.button(1).click()
            # Preserve a full pasted list when the user changes just the trace
            # range. A reopened draft can also contain the selected subset alone.
            try:
                offsets = offsets_from_text(self.custom.toPlainText(), self.nx, left, right)
            except ValueError:
                offsets = None
            if not np.array_equal(offsets, values):
                self.custom.setPlainText(" ".join(str(x) for x in values))

    def values(self):
        lo, hi = self.first.value(), self.last.value()
        if hi-lo < 2:
            raise ValueError("请选择至少连续 3 道。")
        if self.nt*(hi-lo+1) > 2_000_000:
            raise ValueError("选中道集超过 200 万点，请缩小道号范围。")
        try:
            dt, first = float(self.dt.text())/1000, float(self.start.text())/1000
        except ValueError as exc:
            raise ValueError("请填写采样间隔和起始时间，单位为毫秒。") from exc
        if not 1.e-6 <= dt <= 1 or not 0 <= first <= 1.e4:
            raise ValueError("采样间隔须为 0.001 至 1000 ms，记录起始时间须为非负数。")
        if self.mode.checkedId() == 0:
            try:
                zero, step = float(self.zero.text()), float(self.step.text())
            except ValueError as exc:
                raise ValueError("请填写第 0 道全偏移距和每道增量，单位为米。") from exc
            offsets = zero + step*np.arange(lo, hi+1)
        else:
            offsets = offsets_from_text(self.custom.toPlainText(), self.nx, lo, hi)
        geom = Geometry(dt, first, tuple(map(float, offsets)))
        geom.axes((self.nt, hi-lo+1))
        return geom, lo, hi

    def _submit(self):
        try:
            geom, lo, hi = self.values()
        except ValueError as exc:
            if any(word in str(exc) for word in ("采样", "时间", "道号", "连续")):
                self.details.setChecked(True)
            self.message.setText(str(exc))
            return
        self.submitted.emit(geom, lo, hi)
