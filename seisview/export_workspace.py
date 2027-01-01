"""Task navigation, per-panel shot selection and the data export receipt."""
import math

from PySide6 import QtCore, QtWidgets

from . import style
from .motion import TabMarker
from .montage import LAYOUTS
from .volume import shared_clim, face_shape, can_render_face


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
        tabs = QtWidgets.QFrame()
        tabs.setObjectName("TaskTabs")
        tasks = QtWidgets.QHBoxLayout(tabs)
        tasks.setContentsMargins(3, 3, 3, 3)
        tasks.setSpacing(2)
        row.addWidget(tabs)
        self.stack.setStyleSheet(f"""
            QPushButton {{background: transparent; color:{style.TEXT_DIM}; border:none;
                          padding:6px 12px; border-radius:4px;}}
            QPushButton:hover {{background:{style.CARD}; color:{style.TEXT};}}
            QPushButton:checked {{color:{style.ACCENT}; background:{style.CARD}; font-weight:600;}}
            QStackedWidget, QWidget#Modes {{background:transparent;}}
        """)
        for i, label in enumerate(("绘制图像", "转换数据")):
            btn = action(label)
            btn.setObjectName("Task")
            self.group.addButton(btn, i)
            tasks.addWidget(btn)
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
        self.group.marker = TabMarker(self.group, pill=True)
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
        self.lower = QtWidgets.QLabel("下限")
        self.upper = QtWidgets.QLabel()
        for label in (self.lower, self.upper):
            label.setObjectName("Hint")
        row.addWidget(self.lower)
        row.addWidget(self.low, 1)
        row.addWidget(self.upper)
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
        self.lower.setVisible(mode == "manual")
        self.upper.setVisible(manual)
        self.upper.setText("对称半宽 ±" if mode == "symmetric" else "上限")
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
        self.previous = [0]*4
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        outer.addLayout(row)
        row.addWidget(QtWidgets.QLabel("排版"))
        for i, name in enumerate(("单图", "1 × 2", "1 × 3", "2 × 2")):
            btn = action(name)
            btn.setObjectName("Toggle")
            self.shapes.addButton(btn, i)
            row.addWidget(btn, 1)
            btn.setChecked(i == 0)
        self.match = QtWidgets.QPushButton("按当前对比排版")
        self.match.setObjectName("Ghost")
        self.match.setAutoDefault(False)
        self.match.clicked.connect(lambda: self.inherit())
        outer.addWidget(self.match)
        self.screen_limits = None
        self.single = None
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
        self.enhance.setToolTip("全部残差共用一组对称 P98 色限")
        self.enhance.toggled.connect(lambda _: self.changed.emit())

        from .widgets import PlayheadTrack
        stack = QtWidgets.QVBoxLayout(self.controls)
        stack.setContentsMargins(0, 0, 0, 0)
        top = QtWidgets.QHBoxLayout()
        self.direction = combo_type()
        for label, mode in (("共炮点", "shot"), ("共检波点", "recv"), ("时间切片", "time")):
            self.direction.addItem(label, mode)
        self.direction.currentIndexChanged.connect(self._direction)
        top.addWidget(self.direction, 1)
        self.linked = MarkedCheckBox("同步炮号")
        self.linked.toggled.connect(self._link)
        top.addWidget(self.linked)
        stack.addLayout(top)
        grid = self.grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        stack.addLayout(grid)
        self.nav = QtWidgets.QWidget()
        line = QtWidgets.QHBoxLayout(self.nav)
        line.setContentsMargins(0, 0, 0, 0)
        self.common = spin_type()
        self.common.setAccessibleName("同步位置")
        self.common.setKeyboardTracking(False)
        line.addWidget(self.common)
        self.track = PlayheadTrack()
        for symbol, step in (("‹", -1), ("›", 1)):
            btn = QtWidgets.QPushButton(symbol)
            btn.setObjectName("Ghost")
            btn.setAutoDefault(False)
            btn.setFixedWidth(30)
            btn.clicked.connect(lambda checked=False, step=step: self.common.stepBy(step))
            line.addWidget(btn)
            if step < 0:
                line.addWidget(self.track, 1)
        self.track.seek.connect(self.common.setValue)
        self.track.seekFinished.connect(self.common.setValue)
        self.common.valueChanged.connect(lambda v: self.fields[0][2].setValue(v))
        stack.addWidget(self.nav)
        diff = QtWidgets.QHBoxLayout()
        diff.addWidget(self.share_axes)
        diff.addWidget(self.delta)
        diff.addWidget(self.enhance)
        diff.addStretch()
        stack.addLayout(diff)
        from .panel_links import Links
        self.links = Links(self)
        self.link_button = QtWidgets.QPushButton("联动与范围…")
        self.link_button.setObjectName("Ghost")
        self.link_button.setAutoDefault(False)
        self.link_button.clicked.connect(self.links.edit)
        stack.addWidget(self.link_button)
        for n, letter in enumerate("ABCD"):
            cell = QtWidgets.QWidget()
            line = QtWidgets.QHBoxLayout(cell)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(5)
            mark = QtWidgets.QLabel(f"({letter.lower()})")
            mark.setObjectName("Value")
            line.addWidget(mark)
            source = combo_type()
            source.setAccessibleName(f"{letter} 数据源")
            source.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            for k in self.eligible:
                name = dialog._entries[k]["display_name"]
                source.addItem(style.source_icon(k), f"{k+1}  {name}", k)
                source.setItemData(source.count()-1, dialog._entries[k]["hint"], QtCore.Qt.ItemDataRole.ToolTipRole)
            if len(self.eligible) > 1:
                source.insertSeparator(source.count())
                source.addItem("选择差值…", "choose")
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

    @property
    def mode(self):
        return self.direction.currentData()

    @property
    def symbol(self):
        return {"shot": "S", "recv": "R", "time": "T"}[self.mode]

    def set_operands(self, n, k, other=None):
        combo = self.fields[n][1]
        if other is None:
            combo.setCurrentIndex(combo.findData(k))
            return
        value = f"{k}-{other}"
        if combo.findData(value) < 0:
            before = combo.findData("choose")
            if before > len(self.eligible)+1:
                with QtCore.QSignalBlocker(combo):
                    combo.setCurrentIndex(combo.findData(k))
                    combo.removeItem(before-1)
            row = combo.findData("choose")
            combo.insertItem(row, f"差值  {k+1} − {other+1}", value)
            names = " − ".join(self.d._entries[i].get("display_name") or self.d._entries[i]["label"] for i in (k, other))
            combo.setItemData(row, names, QtCore.Qt.ToolTipRole)
        combo.setCurrentIndex(combo.findData(value))

    def _choose_difference(self, n):
        from .widgets import WheelSafeComboBox
        from .quality import grid_mismatch
        dlg = QtWidgets.QDialog(self.d)
        dlg.setWindowTitle(f"子图 ({'abcd'[n]}) · 选择差值")
        stack = QtWidgets.QVBoxLayout(dlg)
        stack.setContentsMargins(18, 18, 18, 18)
        stack.setSpacing(14)
        row = QtWidgets.QHBoxLayout()
        stack.addLayout(row)
        first, second = self.operands(n)
        ref = second if second is not None else next(i for i in self.eligible if i != first)
        left, right = WheelSafeComboBox(), WheelSafeComboBox()
        for box, label, current in ((left, "被减数", first), (right, "参考数据", ref)):
            box.setAccessibleName(label)
            box.setMinimumWidth(180)
            box.setMaximumWidth(310)
            for k in self.eligible:
                entry = self.d._entries[k]
                box.addItem(style.source_icon(k), f"{k+1} · {entry['display_name']}", k)
                box.setItemData(box.count()-1, entry["hint"], QtCore.Qt.ToolTipRole)
            box.setCurrentIndex(box.findData(current))
            if box is right:
                row.addWidget(QtWidgets.QLabel("  −  "))
            row.addWidget(box)
        hint = QtWidgets.QLabel()
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        stack.addWidget(hint)
        buttons = QtWidgets.QDialogButtonBox()
        buttons.addButton("取消", QtWidgets.QDialogButtonBox.RejectRole).clicked.connect(dlg.reject)
        apply = buttons.addButton("应用", QtWidgets.QDialogButtonBox.AcceptRole)
        apply.clicked.connect(dlg.accept)
        stack.addWidget(buttons)

        def validate():
            i, j = left.currentData(), right.currentData()
            reason = "请选择两份不同的数据。" if i == j else grid_mismatch(
                self.d._entries[i]["vol"], self.d._entries[j]["vol"])
            hint.setText(reason or "使用同一位置的原始振幅相减，整组关闭 AGC。")
            apply.setEnabled(not reason)

        for box in (left, right):
            box.currentIndexChanged.connect(validate)
        validate()
        if dlg.exec():
            self.set_operands(n, left.currentData(), right.currentData())
        dlg.deleteLater()

    def operands(self, n):
        value = self.fields[n][1].currentData()
        if isinstance(value, str):
            return tuple(map(int, value.split("-")))
        return value, None

    def calculated(self):
        return [n for n in range(len(self.cells())) if self.operands(n)[1] is not None]

    def display_mode(self):
        if self.active():
            return self.mode
        if self.single and self.d.content() == "slice_image" and not self.d._scope_all():
            return self.single[1]
        return self.d._workspace_mode

    def _direction(self):
        self.links.windows = [None]*4
        self.single = None
        self.screen_limits = None
        for i in range(len(self.fields)):
            if self.eligible:
                self._source(i, initial=True)
        self.changed.emit()

    def _link(self, checked):
        self.links.shots = checked
        self.links.sync()
        self.edited.emit()

    def navigation(self, maximum, value):
        self.linked.setText({"shot": "同步炮号", "recv": "同步道号", "time": "同步采样点"}[self.mode])
        with QtCore.QSignalBlocker(self.linked):
            self.linked.setChecked(self.links.shots)
        self.nav.setVisible(self.links.shots)
        with QtCore.QSignalBlocker(self.common):
            self.common.setRange(0, maximum)
            self.common.setSuffix(f" / {maximum}")
            self.common.setValue(min(value, maximum))
        self.track.set_range(maximum+1, self.common.value())
        for _, _, spin in self.fields:
            spin.setVisible(not self.links.shots)

    def _shot_changed(self, n):
        self.links.sync(n)
        self.edited.emit()

    def _source(self, n, initial=False):
        _, source, spin = self.fields[n]
        if source.currentData() == "choose":
            with QtCore.QSignalBlocker(source):
                source.setCurrentIndex(self.previous[n])
            self._choose_difference(n)
            return
        self.previous[n] = source.currentIndex()
        k, _ = self.operands(n)
        entry = self.d._entries[k]
        count = entry["vol"].slice_index_range(self.mode)
        current = int(entry["pos"].get(self.mode, 0))
        index = (current + n//len(self.eligible)) % count if initial else spin.value()
        source.setToolTip(source.currentData(QtCore.Qt.ToolTipRole))
        spin.setPrefix(self.symbol + "  ")
        spin.setAccessibleName(f"{'ABCD'[n]} {self.direction.currentText()}索引")
        spin.setToolTip(f"索引 0 – {count-1}")
        with QtCore.QSignalBlocker(spin):
            spin.setRange(0, count-1)
            spin.setValue(index)
            spin.setEnabled(count > 1)
        if not initial:
            self.links.sync()
            self.enhance.setVisible(self.residual() or bool(self.calculated()))
            self.edited.emit()

    @staticmethod
    def view_window(view, vol, mode):
        if not view._shape[0]:
            return None
        return ShotSheet.index_window(view.viewRange(), vol, mode, view._extent)

    @staticmethod
    def index_window(bounds, vol, mode, extent=None):
        rows, cols = face_shape(vol, mode)

        def span(bounds, start, end, count):
            if count == 1:
                return 0, 0
            scale = count / (end-start)
            a, b = sorted((x-start)*scale for x in bounds)
            lo = max(0, min(count-2, math.floor(a+1e-6)))
            return lo, max(lo+1, min(count-1, math.ceil(b-1e-6)-1))
        x, y = bounds
        a, b, c, d = extent if extent is not None else (0, cols, 0, rows)
        box = (*span(x, a, b, cols), *span(y, c, d, rows))
        return None if box == (0, cols-1, 0, rows-1) else box

    def inherit(self, *, slots=None, position=None, mode=None, difference=False, analysis_view=None):
        d = self.d
        host = d.parentWidget()
        slots = tuple(host.render_slots() if slots is None else slots)
        mode = mode or host.mode
        slots = [k for k in slots if k in self.eligible and can_render_face(d._entries[k]["vol"], mode)]
        if not slots:
            return
        self.links.shots = self.links.ranges = False
        self.links.clim = True
        self.links.windows, self.links.limits = [None]*4, [None]*4
        self.single = None
        self.delta.setChecked(False)
        self.enhance.setChecked(False)
        self.direction.setCurrentIndex(self.direction.findData(mode))
        self.shapes.button(2 if difference else len(slots)-1).setChecked(True)
        # A separately scaled residual is an editable third cell. The standard
        # per-cell limits and crop then round-trip through .svfig unchanged.
        independent = bool(difference and analysis_view and
                           analysis_view["original"] != analysis_view["delta"])
        self.delta.setChecked(difference and not independent)
        d.combo_cmap.setCurrentIndex(0)
        d.levels._reset()
        levels = []
        for i, k in enumerate(slots):
            _, combo, spin = self.fields[i]
            entry = d._entries[k]
            combo.setCurrentIndex(combo.findData(k))
            spin.setValue(entry["pos"][mode] if position is None else position)
            if analysis_view:
                continue
            if mode == host.datasets[k].mode and k < len(host.panels):
                self.links.windows[i] = self.view_window(host.panels[k].view, entry["vol"], mode)
            levels.append(tuple(map(float, host._panel_image(k)[1])))
        if analysis_view:
            d.combo_cmap.set_cmap(analysis_view["cmap"])
            window = self.index_window(analysis_view["bounds"], d._entries[slots[0]]["vol"], mode)
            count = 3 if difference else len(slots)
            self.links.windows[:count] = [window]*count
            self.links.ranges = count > 1
            levels = [analysis_view["original"]]*len(slots)
            if independent:
                self.set_operands(2, slots[1], slots[0])
                self.fields[2][2].setValue(position)
                levels.append(analysis_view["delta"])
        elif difference:
            self.links.windows[1] = self.links.windows[0]
            levels = levels[:1]
        self.screen_limits = levels[0] if len(set(levels)) == 1 else None
        if self.screen_limits is None:
            self.links.clim = False
            self.links.limits[:len(levels)] = levels
        if len(slots) == 1:
            self.single = (slots[0], mode, self.fields[0][2].value(), self.links.windows[0])
            d.combo_scope.setCurrentIndex(d.combo_scope.findData("active"))
        else:
            self.links.shots = len({s for _, s in self.cells()}) == 1
        self.changed.emit()

    def swap_cells(self, a, b):
        if a == b or not self.active() or not 0 <= min(a, b) <= max(a, b) < len(self.cells()):
            return
        from dataclasses import replace
        canvas = self.d.studio.canvas
        marks = [replace(m, panel={a:b, b:a}.get(m.panel, m.panel)) for m in canvas.marks]
        values = [(self.operands(i), spin.value()) for i, (_, _, spin) in enumerate(self.fields)]
        for i, j in ((a, b), (b, a)):
            _, box, spin = self.fields[i]
            with QtCore.QSignalBlocker(box), QtCore.QSignalBlocker(spin):
                self.set_operands(i, *values[j][0])
                self._source(i, initial=True)
                spin.setValue(values[j][1])
        for items in (self.links.windows, self.links.limits):
            items[a], items[b] = items[b], items[a]
        canvas.sync()
        canvas.selected = None
        canvas.commit(marks)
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
        return (self.active() and not self.links.different_limits() and
                (self.residual() or bool(self.calculated())) and self.enhance.isChecked())

    def cells(self):
        rows, cols = self.shape()
        count = 2 if self.residual() else rows * cols
        return [(self.operands(i)[0], spin.value()) for i, (_, _, spin) in enumerate(self.fields[:count])]

    def sync(self):
        self.setVisible(bool(self.eligible) and self.d.content() in ("slice_image", "wiggle_image"))
        host = self.d.parentWidget()
        slots = host.render_slots() if self.d.content() == "slice_image" and hasattr(host, "render_slots") else ()
        self.match.setVisible(bool(slots))
        if slots:
            self.match.setText("按当前对比排版" if len(slots) > 1 else "恢复主视图单图")
            self.match.setToolTip("同步主视图的切片位置、显示范围和色限")
        self.controls.setVisible(self.active())
        rows, cols = self.shape()
        if self.residual():
            self.links.windows[1] = self.links.windows[0]
        self.links.sync()
        self.enhance.setVisible(self.residual() or bool(self.calculated()))
        self.delta.setVisible(len(self.eligible) >= 2 and self.d.content() == "slice_image" and (rows, cols) == (1, 3))
        for i, (cell, _, _) in enumerate(self.fields):
            combo = self.fields[i][1]
            if len(self.eligible) >= 2:
                allow = self.d.content() == "slice_image" and not self.residual()
                combo.model().item(combo.findData("choose")).setEnabled(allow)
            square = rows == 2
            self.grid.addWidget(cell, 2*(i//2) if square else i, i%2 if square else 0, 1, 1 if square else 2)
            line = cell.layout()
            spin = self.fields[i][2]
            if square and line.count() == 3:
                line.removeWidget(spin)
                self.grid.addWidget(spin, 2*(i//2)+1, i%2)
            elif not square and line.count() == 2:
                self.grid.removeWidget(spin)
                line.addWidget(spin)
            cell.setVisible(i < len(self.cells()))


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
        from .widgets import ElidedLabel
        from .models import MAX_DATASETS
        self.info = QtWidgets.QLabel()
        self.info.setTextFormat(QtCore.Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.setObjectName("ResultValue")
        layout.addWidget(self.info)
        sources = QtWidgets.QFrame()
        sources.setObjectName("ToolStrip")
        grid = QtWidgets.QGridLayout(sources)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 1)
        self.rows = []
        for i in range(MAX_DATASETS):
            title = ElidedLabel()
            title.setTextFormat(QtCore.Qt.PlainText)
            shape = QtWidgets.QLabel()
            shape.setObjectName("Hint")
            grid.addWidget(title, i, 0)
            grid.addWidget(shape, i, 1)
            self.rows.append((title, shape))
        layout.addWidget(sources)
        self.sample_title = ElidedLabel(tip_if_elided=True)
        self.sample_title.setObjectName("SourceName")
        self.sample_title.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.sample_title)
        self._sample_key = None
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

    def show_geometry(self, d):
        keep = d.geometry_mode() == "original"
        note = "保留原文件道序及每道的 240 字节道头。" if keep else "原始道头不会复制。"
        if keep and d.fmt() == "su":
            note += "SU 不含 SEG-Y 文本头和二进制头。"
        if keep:
            info = d._vol.meta
            count = d._vol.ns * d._vol.nr - info.get("missing", 0)
            self.info.setText(f"共 {count} 道　·　按原始道序写入")
        self.note.setText(f"{d.geometry_choice.currentText()}　·　{note}样点写为 IEEE float32。")

    def update_plan(self, d):
        self.heading.setText(("SEG-Y" if d.fmt() == "sgy" else d.fmt().upper()) + " 写入预览")
        indices = range(d.entry_count()) if d.dataset_scope() == "all" else (d._active,)
        for row, (title, shape) in enumerate(self.rows):
            title.setVisible(row < len(indices))
            shape.setVisible(row < len(indices))
            if row < len(indices):
                i = indices[row]
                entry = d._entries[i]
                v = entry["vol"]
                title.setText(f"{i+1}  ·  {entry['display_name']}")
                title.setToolTip(entry["hint"])
                shape.setText(f"{v.ns} 炮   ×   {v.nr} 道   ×   {v.nt} 采样")
        self.info.setText(d.scale_label.text() if d.content() == "slices"
                          else d.scale_label.text().split("\n")[-1])
        i = indices[0]
        entry = d._entries[i]
        axis = d.slice_axis() if d.content() == "slices" else "shot"
        index = entry["pos"].get(axis, 0)
        if d.content() == "slices" and not d.current_only():
            index = d.slice_range()[0]
        if d.fmt() in ("sgy", "su"):
            self.show_geometry(d)
        else:
            self.note.setText("保留原始采样值和缺道标记，不写入采样间隔、道间距或显示设置。")
        vol = entry["vol"]
        if vol.complex_data is not None:
            self.note.setText("矩阵转换保留完整复数。SEG-Y 和 SU 无法保留虚部，请选择矩阵格式。")
        # Typing a filename or changing a format does not change the sample.
        key = (i, axis, index)
        if self._sample_key == key:
            return
        self._sample_key = key
        if index >= vol.slice_index_range(axis):
            self.sample_title.setText("所选片层超出数据范围。")
            self.samples.setRowCount(0)
            return
        sample = vol.slice_view(axis, index)[:10, :4]
        if vol.complex_data is not None:
            data = vol.complex_data
            sample = (data[index].T if axis == "shot" else data[:, index].T if axis == "recv"
                      else data[:, :, index])[:10, :4]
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


class DataFormats(QtWidgets.QWidget):
    """Expose the data formats and trade-offs without a hidden dropdown."""
    FORMATS = {
        "npy": ("NPY", "NumPy 单数组，适合直接读取"),
        "npz": ("NPZ", "NumPy 容器，按变量名读取"),
        "mat": ("MAT", "MATLAB 矩阵，用于后续计算"),
        "sgy": ("SEG-Y", "地震数据交换，可保留或重建道头"),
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
