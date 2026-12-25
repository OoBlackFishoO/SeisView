"""Linked shot indices and full-resolution, inclusive data windows for montage cells."""
from PySide6 import QtCore, QtWidgets

from .volume import face_shape
from .widgets import MarkedCheckBox, WheelSafeSpinBox


def full(vol, mode="shot"):
    rows, cols = face_shape(vol, mode)
    return (0, cols-1, 0, rows-1)


def valid_window(box, vol, mode="shot"):
    rows, cols = face_shape(vol, mode)
    return (len(box) == 4 and all(type(i) is int for i in box)
            and 0 <= box[0] < box[1] < cols and 0 <= box[2] <= box[3] < rows)


def extent_for(opt, vol, shot, box, mode="shot"):
    rows, cols = face_shape(vol, mode)
    extent, x, y, label = opt.section_axes(vol, mode, shot)
    if box is None or not valid_window(box, vol, mode):
        return extent, x, y, label
    a, b, c, d = box
    x0, x1, y0, y1 = extent
    dx, dy = (x1-x0)/cols, (y1-y0)/rows
    return (x0+a*dx, x0+(b+1)*dx, y0+c*dy, y0+(d+1)*dy), x, y, label


class Links:
    def __init__(self, sheet):
        self.sheet = sheet
        self.shots = False
        self.clim = True
        self.ranges = False
        self.windows = [None]*4
        self.limits = [None]*4

    def volumes(self):
        return [self.sheet.d._entries[k]["vol"] for k, _ in self.sheet.cells()]

    def aligned(self, *, check_windows=True, same_shot=False):
        cells = self.sheet.cells()
        opt = self.sheet.d.figure_options()
        keys = []
        multi = len({k for k, _ in cells}) > 1
        for i, (v, (_, shot)) in enumerate(zip(self.volumes(), cells)):
            if multi and v.meta.get("geometry_known") is False:
                return False
            shot = cells[0][1] if same_shot else shot
            limits = opt.section_axes(v, self.sheet.mode, shot)[0]
            keys.append((face_shape(v, self.sheet.mode), v.dx, v.dt, v.ds, limits, self.windows[i] if check_windows else None))
        return len(set(keys)) == 1

    def different_limits(self):
        return self.sheet.d.content() == "slice_image" and not self.clim and not self.sheet.residual()

    def sync(self, index=0):
        s = self.sheet
        if not s.active():
            return
        if self.ranges and self.aligned(check_windows=False, same_shot=self.shots):
            for i in range(1, len(s.cells())):
                self.windows[i] = self.windows[0]
        n = min(v.slice_index_range(s.mode) for v in self.volumes())
        if self.shots:
            value = min(n-1, s.fields[index][2].value())
            for _, _, spin in s.fields[:len(s.cells())]:
                with QtCore.QSignalBlocker(spin):
                    spin.setValue(value)
        s.navigation(n-1, s.fields[0][2].value())
        s.enhance.setEnabled(not self.different_limits())
        labels = []
        if self.different_limits():
            labels.append("独立色限")
        if self.ranges:
            labels.append("同范围")
        elif any(self.windows[:len(s.cells())]):
            labels.append("局部范围")
        s.link_button.setText("联动与范围" + ("   ·   " + " / ".join(labels) if labels else "…"))

    def edit(self):
        dlg = RangeDialog(self)
        if dlg.exec():
            self.sync()
            self.sheet.edited.emit()


class RangeDialog(QtWidgets.QDialog):
    def __init__(self, links):
        super().__init__(links.sheet.d)
        self.setWindowTitle("多图联动与显示范围")
        self.links = links
        s = links.sheet
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(20, 18, 20, 18)
        row = QtWidgets.QHBoxLayout()
        layout.addLayout(row)
        self.shots = MarkedCheckBox(s.linked.text())
        self.clim = MarkedCheckBox("共用色限")
        self.ranges = MarkedCheckBox("同步显示范围")
        for b, checked in ((self.shots, links.shots), (self.ranges, links.ranges or s.residual()),
                           (self.clim, not links.different_limits())):
            b.setChecked(checked)
            row.addWidget(b)
        row.addStretch()
        self.clim.setVisible(s.d.content() == "slice_image")
        self.clim.setEnabled(not s.residual())
        self.ranges.setEnabled(not s.residual())
        min_shots = min(v.slice_index_range(s.mode) for v in links.volumes())
        hint = QtWidgets.QLabel(f"同步以 A 为准，公共 {s.symbol} 索引 0–{min_shots-1}。范围包含首尾采样，从 0 开始。")
        hint.setObjectName("Hint")
        layout.addWidget(hint)
        grid = QtWidgets.QGridLayout()
        layout.addLayout(grid)
        self.optional = []
        x = "炮" if s.mode == "recv" else "道"
        y = "炮" if s.mode == "time" else "采样点"
        for i, text in enumerate(("子图", "首"+x, "末"+x, "首"+y, "末"+y, "色限下界", "色限上界")):
            label = QtWidgets.QLabel(text)
            grid.addWidget(label, 0, i)
            if i > 4:
                self.optional.append(label)
        self.rows = []
        for i, vol in enumerate(links.volumes()):
            letter = "ABCD"[i]
            grid.addWidget(QtWidgets.QLabel(letter), i+1, 0)
            fields = []
            shape = face_shape(vol, s.mode)
            for j, val in enumerate(links.windows[i] or full(vol, s.mode)):
                w = WheelSafeSpinBox()
                w.setRange(0, (shape[1] if j < 2 else shape[0])-1)
                w.setValue(val)
                w.setMinimumWidth(88)
                grid.addWidget(w, i+1, j+1)
                fields.append(w)
            for j, val in enumerate(links.limits[i] or ("", "")):
                w = QtWidgets.QLineEdit(str(val))
                w.setPlaceholderText("自动")
                w.setFixedWidth(95)
                self.optional.append(w)
                grid.addWidget(w, i+1, 5+j)
                fields.append(w)
            self.rows.append(fields)
        for w in self.rows[0][:4]:
            w.valueChanged.connect(self.update_rows)
        self.ranges.toggled.connect(self.update_rows)
        self.clim.toggled.connect(self.update_rows)
        self.error = QtWidgets.QLabel()
        self.error.setObjectName("Hint")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QtWidgets.QDialogButtonBox()
        buttons.addButton("恢复全图", QtWidgets.QDialogButtonBox.ButtonRole.ResetRole).clicked.connect(self.reset)
        buttons.addButton("取消", QtWidgets.QDialogButtonBox.ButtonRole.RejectRole).clicked.connect(self.reject)
        buttons.addButton("应用", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole).clicked.connect(self.accept)
        layout.addWidget(buttons)
        self.update_rows()

    def reset(self):
        for row, v in zip(self.rows, self.links.volumes()):
            for w, val in zip(row, full(v, self.links.sheet.mode)):
                w.setValue(val)
        self.update_rows()

    def update_rows(self, *_):
        for widget in self.optional:
            widget.setVisible(not self.clim.isChecked())
        for row in self.rows[1:]:
            for src, dst in zip(self.rows[0][:4], row):
                dst.setEnabled(not self.ranges.isChecked())
                if self.ranges.isChecked():
                    dst.setValue(src.value())
        message = "请核对各图的原点和道序。"
        if not self.clim.isChecked():
            message += " 独立色限留空时沿用当前色限模式。"
        self.error.setText(message)
        self.adjustSize()

    def accept(self):
        state = self.links
        if self.ranges.isChecked() and not state.aligned(
                check_windows=False, same_shot=self.shots.isChecked()):
            self.error.setText("各图坐标或采样不同，请先统一标尺和炮号，或关闭同步显示范围。")
            return
        windows, limits = [None]*4, [None]*4
        for i, (fields, vol) in enumerate(zip(self.rows, state.volumes())):
            box = tuple(w.value() for w in fields[:4])
            if not valid_window(box, vol, state.sheet.mode):
                self.error.setText("请检查起止顺序，每幅图至少需要两列。")
                return
            if box != full(vol, state.sheet.mode):
                windows[i] = box
            if not self.clim.isChecked() and any(w.text().strip() for w in fields[4:]):
                try:
                    lo, hi = (float(w.text()) for w in fields[4:])
                    if not 1e-37 <= hi-lo <= 3e38 or max(abs(lo), abs(hi)) > 3e38:
                        raise ValueError
                    limits[i] = (lo, hi)
                except ValueError:
                    self.error.setText("请填写有效的色限上下界，或同时留空。")
                    return
        state.shots = self.shots.isChecked()
        state.ranges = self.ranges.isChecked()
        state.clim = self.clim.isChecked()
        state.windows, state.limits = windows, limits
        super().accept()
