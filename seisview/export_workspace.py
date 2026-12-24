"""Task navigation, per-panel shot selection and the data export receipt."""
import math

from PySide6 import QtCore, QtWidgets

from . import style
from .montage import LAYOUTS
from .volume import shared_clim


def action(text):
    button = QtWidgets.QPushButton(text)
    button.setCheckable(True)
    button.setAutoDefault(False)
    button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    return button


class ExportNav(QtWidgets.QWidget):
    changed = QtCore.Signal(str)

    def __init__(self, name):
        super().__init__()
        self.keys = (("slice_image", "wiggle_image", "wave_image"), ("volume", "slices"))
        self.last = [0, 0]
        self.group = QtWidgets.QButtonGroup(self)
        self.stack = QtWidgets.QStackedWidget()
        self.buttons = {}
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.setStyleSheet(f"""
            QPushButton {{background: transparent; color:{style.TEXT_DIM}; border:none;
                          padding:7px 14px; border-radius:5px; font-size:13px;}}
            QPushButton:hover {{background:{style.CARD}; color:{style.TEXT};}}
            QPushButton:checked {{color:{style.ACCENT}; background:{style.CARD}; font-weight:600;}}
            QPushButton#Task:checked {{color:{style.ON_ACCENT}; background:{style.ACCENT_DIM};}}
            QStackedWidget, QWidget#Modes {{background:transparent;}}
        """)
        for i, label in enumerate(("绘制图像", "转换数据")):
            btn = action(label)
            btn.setObjectName("Task")
            self.group.addButton(btn, i)
            row.addWidget(btn)
            page = QtWidgets.QWidget()
            page.setObjectName("Modes")
            line = QtWidgets.QHBoxLayout(page)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(2)
            choices = QtWidgets.QButtonGroup(page)
            labels = (("剖面图", "波形剖面", "单道曲线"), ("整卷数据", "逐剖面"))[i]
            for key, text in zip(self.keys[i], labels):
                mode = action(text)
                choices.addButton(mode)
                line.addWidget(mode)
                self.buttons[key] = mode
                mode.clicked.connect(lambda checked=False, key=key: self._select(key))
            line.addStretch()
            self.stack.addWidget(page)
        self.group.idClicked.connect(lambda i: self._select(self.keys[i][self.last[i]]))
        sep = QtWidgets.QFrame()
        sep.setFixedSize(1, 20)
        sep.setStyleSheet(f"background:{style.LINE_HI}")
        row.addSpacing(6)
        row.addWidget(sep)
        row.addSpacing(6)
        row.addWidget(self.stack)
        row.addWidget(name, 1)
        name.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.set_value("volume")

    def _select(self, key):
        if self.value() != key:
            self.set_value(key)
            self.changed.emit(key)

    def value(self):
        return self._key

    def set_value(self, key):
        i = int(key in self.keys[1])
        self.last[i] = self.keys[i].index(key)
        self._key = key
        self.group.button(i).setChecked(True)
        self.stack.setCurrentIndex(i)
        self.buttons[key].setChecked(True)


class FigureLevels(QtWidgets.QWidget):
    """Export-only amplitude limits. Manual values are final, even with AGC."""

    def __init__(self, combo_type, slider_type):
        super().__init__()
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        column.addLayout(row)
        row.setSpacing(8)
        label = QtWidgets.QLabel("色限")
        label.setObjectName("Hint")
        row.addWidget(label)
        self.mode = combo_type()
        self.mode.setAccessibleName("振幅色限 CLim")
        for name, key in (("跟随主视图", "screen"), ("P95", "p95"), ("P98", "p98"),
                          ("P99", "p99"), ("手动 ±", "symmetric"), ("自定上下限", "manual")):
            self.mode.addItem(name, key)
        self.mode.setToolTip("按绝对振幅的百分位设定色限，原值不变")
        row.addWidget(self.mode, 1)
        self.adjust = slider_type(QtCore.Qt.Orientation.Horizontal)
        self.adjust.setRange(-40, 40)
        self.adjust.setValue(0)
        self.adjust.setMinimumWidth(75)
        self.adjust.setAccessibleName("导出对比度")
        self.adjust.setToolTip("向右增强对比度，中点复位")
        self.low = QtWidgets.QLineEdit()
        self.high = QtWidgets.QLineEdit()
        for edit, name in ((self.low, "下限"), (self.high, "上限")):
            edit.setPlaceholderText(name)
            edit.setAccessibleName(name)
            edit.setToolTip("可输入小数或科学计数法，例如 2.5e-5")
            edit.setMinimumWidth(60)
        self.result = QtWidgets.QLabel()
        self.result.setObjectName("Value")
        self.reset = QtWidgets.QPushButton("重置")
        self.reset.setAutoDefault(False)
        self.reset.setObjectName("Ghost")
        self.reset.setToolTip("恢复主视图的配色、色限和对比度")
        row.addWidget(self.reset)
        row = QtWidgets.QHBoxLayout()
        column.addLayout(row)
        row.addWidget(self.adjust, 1)
        row.addWidget(self.result)
        row.addWidget(self.low, 1)
        row.addWidget(self.high, 1)
        self.last = None
        self.mode.currentIndexChanged.connect(self._changed)
        self.reset.clicked.connect(self._reset)
        self._changed()

    def _reset(self):
        self.mode.setCurrentIndex(0)
        self.adjust.setValue(0)

    def _changed(self):
        mode = self.mode.currentData()
        manual = mode in ("manual", "symmetric")
        self.adjust.setValue(0)
        self.adjust.setVisible(not manual)
        self.result.setVisible(not manual)
        self.low.setVisible(mode == "manual")
        self.high.setVisible(manual)
        self.high.setAccessibleName("对称半宽" if mode == "symmetric" else "上限")
        self.high.setPlaceholderText(self.high.accessibleName())
        if manual and self.last is not None:
            a, b = self.last
            if mode == "symmetric":
                b = max(abs(a), abs(b))
            self.low.setText(str(a))
            self.high.setText(str(b))

    def manual_limits(self):
        mode = self.mode.currentData()
        if mode not in ("manual", "symmetric"):
            return None
        try:
            hi = float(self.high.text())
            lo = -hi if mode == "symmetric" else float(self.low.text())
        except ValueError:
            raise ValueError("请输入有效的振幅色限，可使用科学计数法。") from None
        if not math.isfinite(hi-lo) or lo >= hi:
            raise ValueError("对称半宽必须大于 0。" if mode == "symmetric" else "色限下限必须小于上限且均为有限数。")
        if hi-lo < 1e-37 or hi-lo > 3e38 or max(abs(lo), abs(hi)) > 3e38:
            raise ValueError("色限跨度超出可绘制范围。")
        return lo, hi

    def resolve(self, inherited, samples):
        limits = self.manual_limits()
        if limits is None:
            mode = self.mode.currentData()
            lo, hi = inherited if mode == "screen" else shared_clim(samples(), mode)
            if self.adjust.value():
                mid = (lo+hi)/2
                half = (hi-lo)/2 * 2**(-self.adjust.value()/10)
                lo, hi = mid-half, mid+half
            limits = float(lo), float(hi)
            self.result.setText(f"{lo:.4g} … {hi:.4g}")
            self.result.setToolTip(f"CLim = [{lo:.12g}, {hi:.12g}]")
        self.last = limits
        return limits


class ShotSheet(QtWidgets.QWidget):
    """Independent source and zero-based index for each cell, kept across layouts."""
    changed = QtCore.Signal()
    edited = QtCore.Signal()

    def __init__(self, dialog, combo_type, spin_type):
        super().__init__()
        self.d = dialog
        self.eligible = [i for i, entry in enumerate(dialog._entries) if entry["vol"].nr > 1]
        self.shapes = QtWidgets.QButtonGroup(self)
        self.controls = QtWidgets.QWidget()
        self.fields = []
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QtWidgets.QLabel("排版"))
        for i, name in enumerate(("单图", "1 × 2", "1 × 3", "2 × 2")):
            btn = action(name)
            btn.setObjectName("Toggle")
            self.shapes.addButton(btn, i)
            row.addWidget(btn, 1)
            btn.setChecked(i == 0)
        self.shapes.idToggled.connect(self._layout_changed)
        from .widgets import MarkedCheckBox
        self.share_axes = MarkedCheckBox("共享坐标轴")
        self.share_axes.setToolTip("仅共享范围和采样一致的坐标轴")
        self.share_axes.toggled.connect(lambda _: self.edited.emit())
        self.delta = MarkedCheckBox("C = B − A")
        self.delta.setEnabled(len(self.eligible) >= 2)
        self.delta.setToolTip("同炮、同网格相减，三图均不使用 AGC")
        self.delta.toggled.connect(lambda _: self.changed.emit())
        self.enhance = MarkedCheckBox("增强残差")
        self.enhance.setToolTip("仅将 C 的色限改为残差的对称 P98")
        self.enhance.toggled.connect(lambda _: self.changed.emit())

        grid = QtWidgets.QGridLayout(self.controls)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(7)
        diff = QtWidgets.QHBoxLayout()
        diff.addWidget(self.share_axes)
        diff.addWidget(self.delta)
        diff.addWidget(self.enhance)
        diff.addStretch()
        grid.addLayout(diff, 4, 0)
        from .panel_links import Links
        self.links = Links(self)
        self.link_button = QtWidgets.QPushButton("联动与范围…")
        self.link_button.setObjectName("Ghost")
        self.link_button.setAutoDefault(False)
        self.link_button.clicked.connect(self.links.edit)
        grid.addWidget(self.link_button, 5, 0)
        for n, letter in enumerate("ABCD"):
            cell = QtWidgets.QWidget()
            line = QtWidgets.QHBoxLayout(cell)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(5)
            mark = QtWidgets.QLabel(letter)
            mark.setObjectName("Value")
            line.addWidget(mark)
            source = combo_type()
            source.setAccessibleName(f"{letter} 数据源")
            source.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            for k in self.eligible:
                name = dialog._entries[k]["display_name"]
                source.addItem(style.source_icon(k), f"{k+1}  {name}", k)
                source.setItemData(source.count()-1, dialog._entries[k]["hint"], QtCore.Qt.ItemDataRole.ToolTipRole)
            line.addWidget(source, 1)
            shot = spin_type()
            shot.setAccessibleName(f"{letter} 炮索引")
            shot.setPrefix("S  ")
            shot.setMinimumWidth(78)
            line.addWidget(shot)
            grid.addWidget(cell, n, 0)
            self.fields.append((cell, source, shot))
            if self.eligible:
                source.setCurrentIndex(n % len(self.eligible))
                self._source(n, initial=True)
            source.currentIndexChanged.connect(lambda index, n=n: self._source(n))
            shot.valueChanged.connect(lambda _, n=n: self._shot_changed(n))
        self.controls.hide()

    def _shot_changed(self, n):
        self.links.sync(n)
        self.edited.emit()

    def _source(self, n, initial=False):
        _, source, spin = self.fields[n]
        entry = self.d._entries[source.currentData()]
        vol = entry["vol"]
        offset = n//len(self.eligible) if initial else 0
        current = int(entry["pos"].get("shot", 0))
        index = (current + offset) % vol.ns if initial else min(spin.value(), vol.ns-1)
        source.setToolTip(entry["hint"])
        spin.setToolTip(f"炮索引 0 – {vol.ns-1}")
        with QtCore.QSignalBlocker(spin):
            spin.setRange(0, vol.ns-1)
            spin.setValue(index)
            spin.setEnabled(vol.ns > 1)
        if not initial:
            self.links.sync()
            self.edited.emit()

    def _layout_changed(self, index, checked):
        if checked:
            self.changed.emit()

    def shape(self):
        return LAYOUTS[self.shapes.checkedId()]

    def active(self):
        return (bool(self.eligible) and self.shapes.checkedId() > 0 and
                self.d.content() in ("slice_image", "wiggle_image"))

    def residual(self):
        return (self.active() and self.d.content() == "slice_image"
                and self.shape() == (1, 3) and self.delta.isChecked())

    def enhanced(self):
        return self.residual() and self.enhance.isChecked()

    def cells(self):
        rows, cols = self.shape()
        count = 2 if self.residual() else rows * cols
        return [(src.currentData(), spin.value()) for _, src, spin in self.fields[:count]]

    def sync(self):
        self.setVisible(bool(self.eligible) and self.d.content() in ("slice_image", "wiggle_image"))
        self.controls.setVisible(self.active())
        rows, cols = self.shape()
        if self.residual():
            self.links.windows[1] = self.links.windows[0]
        self.links.sync()
        self.enhance.setVisible(self.residual())
        self.delta.setVisible(len(self.eligible) >= 2 and self.d.content() == "slice_image" and (rows, cols) == (1, 3))
        for i, (cell, _, _) in enumerate(self.fields):
            cell.setVisible(i < (2 if self.residual() else rows * cols))


class DataReceipt(QtWidgets.QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("Panel")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        self.heading = QtWidgets.QLabel()
        self.heading.setObjectName("Title")
        layout.addWidget(self.heading)
        self.files = QtWidgets.QLabel()
        self.files.setObjectName("SourceName")
        self.files.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.files.setWordWrap(True)
        layout.addWidget(self.files)
        self.info = QtWidgets.QLabel()
        self.info.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        self.info.setObjectName("Hint")
        layout.addWidget(self.info)
        self.sample_title = QtWidgets.QLabel()
        self.sample_title.setObjectName("SourceName")
        self.sample_title.setTextFormat(QtCore.Qt.PlainText)
        self.sample_title.setWordWrap(True)
        layout.addWidget(self.sample_title)
        self.samples = QtWidgets.QTableWidget()
        self.samples.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.samples.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.samples.setMinimumSize(0, 0)
        self.samples.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.samples.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.samples.verticalHeader().setDefaultSectionSize(25)
        self.samples.setAlternatingRowColors(True)
        layout.addWidget(self.samples, 1)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.setObjectName("Hint")
        layout.addWidget(self.note)

    def update_plan(self, d):
        self.heading.setText(("SEG-Y" if d.fmt() == "sgy" else d.fmt().upper()) + " 写入预览")
        indices = range(d.entry_count()) if d.dataset_scope() == "all" else (d._active,)
        details = []
        for i in indices:
            v = d._entries[i]["vol"]
            details.append(f"{i+1}    {d._entries[i]['display_name']}\n      {v.ns} 炮  ×  {v.nr} 道  ×  {v.nt} 采样")
        self.files.setText("\n\n".join(details))
        self.info.setText(d.scale_label.text() if d.content() == "slices"
                          else d.scale_label.text().split("\n")[-1])
        i = indices[0]
        entry = d._entries[i]
        axis = d.slice_axis() if d.content() == "slices" else "shot"
        index = entry["pos"].get(axis, 0)
        if d.content() == "slices" and not d.current_only():
            index = d.slice_range()[0]
        vol = entry["vol"]
        if index >= vol.slice_index_range(axis):
            self.sample_title.setText("所选片层超出数据范围。")
            self.samples.setRowCount(0)
            return
        sample = vol.slice_view(axis, index)[:10, :4]
        name = {"shot": "共炮点", "recv": "共检波点", "time": "时间切片"}[axis]
        self.sample_title.setText(f"原值节选     ·     {i+1} · {entry['display_name']}    ·    {name} {index}")
        self.samples.setRowCount(sample.shape[0])
        self.samples.setColumnCount(sample.shape[1])
        self.samples.setHorizontalHeaderLabels([f"列 {j}" for j in range(sample.shape[1])])
        self.samples.setVerticalHeaderLabels([f"行 {j}" for j in range(sample.shape[0])])
        for r, values in enumerate(sample):
            for c, val in enumerate(values):
                cell = QtWidgets.QTableWidgetItem(f"{val:.6g}")
                cell.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.samples.setItem(r, c, cell)
        self.note.setText("按所选道头参数生成规则网格。原文件中的其他道头字段不会复制。"
                          if d.fmt() in ("sgy", "su") else
                          "矩阵保留原始采样值和缺道标记，不包含采样间隔、道间距或显示设置。")



class DataFormats(QtWidgets.QWidget):
    """Expose the data formats and trade-offs without a hidden dropdown."""
    FORMATS = {
        "npy": ("NPY", "NumPy 单数组，适合直接读取"),
        "npz": ("NPZ", "NumPy 容器，按变量名读取"),
        "mat": ("MAT", "MATLAB 矩阵，用于后续计算"),
        "sgy": ("SEG-Y", "地震数据交换，生成规则道头"),
        "su": ("SU", "Seismic Unix 道集"),
    }

    def __init__(self, combo):
        super().__init__()
        self.combo = combo
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        heading = QtWidgets.QLabel("选择文件格式")
        heading.setObjectName("SourceName")
        column.addWidget(heading)
        self.buttons = {}
        self.group = QtWidgets.QButtonGroup(self)
        for key, (fmt, help_text) in self.FORMATS.items():
            button = action("")
            button.setAccessibleName(f"{fmt}  {help_text}")
            button.setObjectName("Toggle")
            button.setFixedHeight(48)
            row = QtWidgets.QHBoxLayout(button)
            row.setContentsMargins(16, 0, 16, 0)
            label = QtWidgets.QLabel(fmt)
            label.setFixedWidth(76)
            label.setStyleSheet("font-size:14px; font-weight:600; background:transparent;")
            hint = QtWidgets.QLabel(help_text)
            hint.setStyleSheet("background:transparent;")
            for widget in (label, hint):
                widget.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
                row.addWidget(widget)
            row.addStretch()
            def highlight(checked, tag=label, desc=hint):
                tag.setStyleSheet("font-size:14px; font-weight:600; background:transparent; color:" +
                                  (style.ON_ACCENT if checked else style.TEXT))
                desc.setStyleSheet("background:transparent; color:" +
                                   (style.ON_ACCENT if checked else style.TEXT_DIM))
            highlight(False)
            button.toggled.connect(highlight)
            self.group.addButton(button)
            column.addWidget(button)
            self.buttons[key] = button
            button.clicked.connect(lambda checked=False, k=key: combo.setCurrentIndex(combo.findData(k)))

    def sync(self, dialog):
        self.setVisible(not dialog.is_image())
        if not dialog.is_image():
            for key, button in self.buttons.items():
                button.setVisible(self.combo.findData(key) >= 0)
                button.setChecked(key == dialog.fmt())
