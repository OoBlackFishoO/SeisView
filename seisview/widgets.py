"""自定义控件：分段选择、参数滑杆、播放头轨道、变量表、轴序确认框、数组数值查看。"""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, render, style
from .motion import ButtonFeedback, ToolButton, roll
from .loaders import VariableInfo, guess_roles, role_options
from .volume import ROLE_LABELS, ROLE_RECV, ROLE_SHOT, ROLE_TIME


# ============================================================ 滚轮安全控件
class _NoWheelMixin:
    """禁止用滚轮改值。

    左栏是滚动区，鼠标扫过下拉框/数字框时很容易顺手把参数改掉（尤其是抽稀、
    AGC 窗口这种一改就重绘的项）。这里用 ``ev.ignore()`` 让事件继续往上传给
    父控件 —— 滚动区照常滚动，而值不变；直接"吞掉"事件会让滚轮在控件上失灵，
    体验反而更差。
    """

    def wheelEvent(self, ev) -> None:                        # noqa: N802 (Qt 命名)
        ev.ignore()


class ActionButton(ButtonFeedback, QtWidgets.QPushButton):
    """Keep keyboard focus and shortcuts, but draw the ring only for keyboard use."""

    _keyboard_focus = False

    def focusInEvent(self, event):
        reason = event.reason()
        if reason != QtCore.Qt.ActiveWindowFocusReason:
            self._keyboard_focus = reason in (QtCore.Qt.TabFocusReason, QtCore.Qt.BacktabFocusReason,
                                              QtCore.Qt.ShortcutFocusReason)
        super().focusInEvent(event)

    def mousePressEvent(self, event):
        self._keyboard_focus = False
        super().mousePressEvent(event)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        if not self._keyboard_focus:
            option.state &= ~QtWidgets.QStyle.State_HasFocus


class DisclosureButton(QtWidgets.QPushButton):
    """与分组标题共用折叠箭头，不依赖系统字体。"""

    def __init__(self, title):
        super().__init__(title)
        self.setObjectName("InlineDisclosure")
        self.setCheckable(True)
        self.setIconSize(QtCore.QSize(12, 12))
        self.toggled.connect(self.restyle)
        self.restyle()

    def restyle(self):
        ink = style.ACCENT if self.isChecked() else style.TEXT_DIM
        self.setIcon(QtGui.QIcon(icons.chevron(12, ink, down=self.isChecked())))


class DisclosurePanel(QtWidgets.QWidget):
    """Reveal extra fields below a fixed row without redistributing its space."""

    def __init__(self, button, fields):
        super().__init__()
        self.button = button
        self.fields = fields
        clip = QtWidgets.QVBoxLayout(self)
        clip.setContentsMargins(0, 8, 0, 0)
        clip.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        clip.addWidget(fields, 0, QtCore.Qt.AlignTop)
        self.animation = QtCore.QPropertyAnimation(self, b"maximumHeight", self)
        self.animation.setEasingCurve(style.ease_out())
        self.animation.setDuration(style.MOTION["target"])
        self.animation.finished.connect(self._settle)
        button.toggled.connect(self._toggle)
        self._settle()

    def _toggle(self, expanded):
        self.animation.stop()
        start = min(self.height(), self.maximumHeight()) if self.isVisible() else 0
        if style.reduce_motion or not self.button.isVisible():
            self._settle()
            return
        self.setMaximumHeight(start)
        self.show()
        height = self.fields.sizeHint().height()
        self.fields.setMinimumHeight(height)
        target = height + self.layout().contentsMargins().top() if expanded else 0
        if start == target:
            self._settle()
            return
        self.animation.setStartValue(start)
        self.animation.setEndValue(target)
        self.animation.start()

    def _settle(self):
        expanded = self.button.isChecked()
        self.fields.setMinimumHeight(0)
        self.setMaximumHeight(16777215 if expanded else 0)
        self.setVisible(expanded)


class MarkedCheckBox(QtWidgets.QCheckBox):
    """为主题中的纯色选框补上勾号，避免只能靠颜色判断。"""

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        opt = QtWidgets.QStyleOptionButton()
        self.initStyleOption(opt)
        rect = self.style().subElementRect(QtWidgets.QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.translate(rect.center())
        ink = "#101621" if QtGui.QColor(style.ACCENT).lightnessF() > .57 else "#ffffff"
        painter.setPen(QtGui.QPen(QtGui.QColor(ink), 1.6))
        painter.drawPolyline([QtCore.QPoint(-4, 0), QtCore.QPoint(-1, 3), QtCore.QPoint(4, -3)])
        painter.end()


class WheelSafeComboBox(_NoWheelMixin, QtWidgets.QComboBox):
    """下拉框：滚轮不改值；并且**不让"最长的条目"当硬性最小宽度**。

    后者是个很坑的默认行为：QComboBox 的 minimumSizeHint 会取最长的候选项，
    而左侧设置栏里的下拉框一旦放进很长的数据名（"数据 1　xxx·data"），这个下限
    就被撑大，而且**清空条目也不会缩回来**。侧边栏的宽度是有限的，于是底下凭空
    长出一条横向滚动条（而且会随载入过的数据名越来越宽）。
    这里给一个保守的下限，需要多宽交给 preferred 尺寸和布局的伸缩去决定。
    """

    def minimumSizeHint(self) -> QtCore.QSize:          # noqa: N802 （Qt 接口名）
        base = super().minimumSizeHint()
        w = max(self.minimumWidth(), 72)
        return QtCore.QSize(min(base.width(), w), base.height())

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QtGui.QPainter(self)
        ink = style.TEXT_DIM if self.isEnabled() else style.TEXT_OFF
        painter.drawPixmap(self.width()-18, (self.height()-12)//2, icons.chevron(12, ink))
        painter.end()


class AnalysisComboBox(WheelSafeComboBox):
    """List mode must apply before the widget is inserted into a lazy page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        # Refresh the native popup style even when first created without a parent.
        self.setStyleSheet("QComboBox { combobox-popup: 0; }")

    def showPopup(self):
        # Widen just the popup, never the toolbar containing it.
        view = self.view()
        view.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        view.setTextElideMode(QtCore.Qt.ElideMiddle)
        limit = min(620, self.screen().availableGeometry().width()-24)
        view.setMinimumWidth(min(limit, max(self.width(), view.sizeHintForColumn(0)+18)))
        super().showPopup()


class _SpinArrows:
    """Keep the step controls readable on both dark and light palettes."""

    def paintEvent(self, event):
        super().paintEvent(event)
        opt = QtWidgets.QStyleOptionSpinBox()
        self.initStyleOption(opt)
        if self.buttonSymbols() == QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons:
            return
        painter = QtGui.QPainter(self)
        sc = QtWidgets.QStyle.SubControl
        for sub in (sc.SC_SpinBoxUp, sc.SC_SpinBoxDown):
            rect = self.style().subControlRect(
                QtWidgets.QStyle.ComplexControl.CC_SpinBox, opt, sub, self)
            painter.save()
            painter.translate(rect.center())
            if sub == sc.SC_SpinBoxUp:
                painter.rotate(180)
            painter.drawPixmap(-5, -5, icons.chevron(10))
            painter.restore()
        painter.end()


class WheelSafeSpinBox(_SpinArrows, _NoWheelMixin, QtWidgets.QSpinBox):
    """整数框：滚轮不改值。"""


class WheelSafeDoubleSpinBox(_SpinArrows, _NoWheelMixin, QtWidgets.QDoubleSpinBox):
    """浮点框：滚轮不改值。"""


class ScaleSpinBox(WheelSafeDoubleSpinBox):
    """Step at the last significant decimal, independent of display precision."""

    stepped = QtCore.Signal()

    def stepBy(self, steps):
        self.interpretText()
        precision = 10 ** self.decimals()
        value = round(self.value() * precision)
        unit = 1
        while value and value % (unit * 10) == 0:
            unit *= 10
        # At 1 ms the next useful smaller value is 0.9 ms, not the minimum.
        if steps < 0 and value == unit and unit > 1:
            unit //= 10
        self.setValue((value + steps * unit) / precision)
        self.selectAll()
        self.stepped.emit()


def analysis_input(box):
    """Direct numeric entry with native arrow keys and no duplicate mouse controls."""
    box.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
    box.setKeyboardTracking(False)
    box.setAlignment(QtCore.Qt.AlignCenter)
    return box


class WheelSafeSlider(_NoWheelMixin, QtWidgets.QSlider):
    """滑杆：滚轮不改值。

    左栏本来就有好几条滑杆（切片位置、对比度、波形幅度），鼠标扫过时很容易
    被滚轮顺手拖走 —— 而且滑杆的"滚动"没有任何视觉提示，比下拉框更隐蔽。
    """

# ==================================================================== 小标题
class SectionLabel(QtWidgets.QLabel):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("SectionTitle")


class ValueLabel(QtWidgets.QLabel):
    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Value")
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)


class ElidedLabel(QtWidgets.QLabel):
    """放不下就在**末尾省略**的标签。

    用于分组收起后那行摘要：数据名或色标名可能很长，直接放会把标题行挤爆
    （实测会把右边的"恢复默认"按钮顶掉）。这里按当前宽度重算一次省略文本，
    所以窗口或左栏宽度变了以后也会重新算，而不是一开始就固定截断。
    """

    def __init__(self, text: str = "", parent=None, *, tip_if_elided=False):
        super().__init__("", parent)
        self._tip_if_elided = tip_if_elided
        self._full = ""
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def full_text(self) -> str:
        """完整文本（供外部比较用，避免和省略后的显示文本对不上）。"""
        return self._full

    # 关键：尺寸提示必须按**完整文本**算，而不是按当前显示的那段省略文字。
    # 否则会形成正反馈 —— 宽度变小 → 省略更狠 → 尺寸提示更小 → 宽度更小，
    # 最后整行摘要缩成 0 宽、什么都看不见。
    def sizeHint(self) -> QtCore.QSize:                  # noqa: N802 （Qt 接口名）
        fm = self.fontMetrics()
        return QtCore.QSize(fm.horizontalAdvance(self._full), fm.height())

    def minimumSizeHint(self) -> QtCore.QSize:           # noqa: N802 （Qt 接口名）
        return QtCore.QSize(0, self.fontMetrics().height())

    def setText(self, text: str) -> None:           # noqa: N802 （Qt 接口名）
        self._full = str(text)
        self.updateGeometry()
        self._apply()

    def resizeEvent(self, ev) -> None:              # noqa: N802 （Qt 接口名）
        super().resizeEvent(ev)
        self._apply()

    def _apply(self) -> None:
        width = max(0, self.width() - 2)
        fm = self.fontMetrics()
        super().setText(fm.elidedText(self._full, QtCore.Qt.TextElideMode.ElideRight,
                                      width) if width else self._full)
        if self._tip_if_elided:
            self.setToolTip(self._full if self.text() != self._full else "")


# ==================================================================== 分段控件
def _seg_qss() -> str:
    """分段按钮的样式：**现取**主题色（写死的话换主题时这一块颜色不变）。"""
    return f"""
QPushButton#Seg {{
    background: {style.PANEL};
    border: 1px solid {style.LINE};
    color: {style.TEXT_DIM};
    padding: 5px 4px;
    font-size: 12px;
}}
QPushButton#Seg:checked {{
    background: {style.ACCENT_DIM};
    border-color: {style.ACCENT};
    color: {style.ON_ACCENT};
    font-weight: 600;
}}
QPushButton#Seg:hover:!checked {{
    background: {style.CARD};
    color: {style.TEXT};
}}
"""


class SegmentedControl(QtWidgets.QWidget):
    """等宽分段按钮，替代下拉框，视觉上更像仪器面板。"""

    changed = QtCore.Signal(str)

    def __init__(self, options: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self._keys: list[str] = []
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._group = QtWidgets.QButtonGroup(self)
        self._group.setExclusive(True)
        for i, (key, label) in enumerate(options):
            btn = ActionButton(label)
            btn.setObjectName("Seg")
            btn.setCheckable(True)
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn.setProperty("segIndex", i)
            self._group.addButton(btn, i)
            lay.addWidget(btn)
            self._keys.append(key)
        self.setStyleSheet(_seg_qss())
        self._group.idClicked.connect(self._on_clicked)
        if self._keys:
            self.set_value(self._keys[0])

    def restyle(self) -> None:
        """换主题：控件自己的样式表（不跟着 app 的全局 QSS 走）要重拼一遍。"""
        self.setStyleSheet(_seg_qss())

    def _on_clicked(self, idx: int) -> None:
        self.changed.emit(self._keys[idx])

    def value(self) -> str:
        idx = self._group.checkedId()
        return self._keys[idx] if 0 <= idx < len(self._keys) else ""

    def set_value(self, key: str) -> None:
        if key not in self._keys:
            return
        self._group.button(self._keys.index(key)).setChecked(True)

    def set_enabled_keys(self, enabled: set[str]) -> None:
        for i, key in enumerate(self._keys):
            self._group.button(i).setEnabled(key in enabled)


# ==================================================================== 滑杆行
class SliderRow(QtWidgets.QWidget):
    """标题 + 滑杆（可选精细输入框）。

    ``spin=True`` 时提供可键入的数字框，inline 模式将标题、滑杆和数字放在同一行：滑杆拖不准，尤其
    对比度、波形幅度这类要精确复现的设定，有个能敲数值的地方顺手得多。
    两者双向同步，改动任一边都会发 ``valueChanged``。
    """

    valueChanged = QtCore.Signal(int)
    released = QtCore.Signal(int)

    # 对数滑杆的内部刻度数：位置 0 → 最小值，POSITIONS → 最大值，中点 = 几何中点
    LOG_POSITIONS = 1000

    def __init__(self, title: str, parent=None, *, spin: bool = False,
                 suffix: str = "", log: bool = False, inline: bool = False):
        super().__init__(parent)
        self._log = bool(log)
        self._lo, self._hi = 0, 0
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        self.title = QtWidgets.QLabel(title)
        self.title.setObjectName("Hint")
        self.readout = ValueLabel("0")
        self.readout.setFont(style.mono_font(9))
        if not inline:
            head = QtWidgets.QHBoxLayout()
            head.addWidget(self.title)
            head.addStretch(1)
            if not spin:
                head.addWidget(self.readout)
            lay.addLayout(head)

        self._suffix = suffix
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        if inline:
            row.addWidget(self.title)
        self.editor: WheelSafeSpinBox | None = None
        if spin:
            self.editor = WheelSafeSpinBox()
            self.editor.setRange(0, 0)
            self.editor.setSuffix(suffix)
            self.editor.setFixedWidth(70)
            self.editor.setKeyboardTracking(False)   # 回车/失焦才提交，免得边敲边重绘
            self.editor.valueChanged.connect(self._on_editor)
            if not inline:
                row.addWidget(self.editor)
        self.slider = WheelSafeSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.valueChanged.connect(self._on_change)
        self.slider.sliderReleased.connect(lambda: self.released.emit(self.value()))
        row.addWidget(self.slider, 1)
        if inline:
            row.addWidget(self.editor or self.readout)
        lay.addLayout(row)
        self._sync_editor(0)

    def _sync_editor(self, v: int) -> None:
        if self.editor is None:
            return
        self.editor.blockSignals(True)
        self.editor.setValue(int(v))
        self.editor.blockSignals(False)

    # ------------------------------------------------------------ 对数映射
    def _pos_of(self, value: int) -> int:
        """百分比 → 滑杆位置（对数）。范围非法时退回线性。"""
        lo, hi = self._lo, self._hi
        if lo <= 0 or hi <= lo:
            return int(max(0, min(int(value), self.LOG_POSITIONS)))
        v = max(lo, min(int(value), hi))
        frac = math.log(v / lo) / math.log(hi / lo)
        return int(round(frac * self.LOG_POSITIONS))

    def _value_of(self, pos: int) -> int:
        """滑杆位置 → 百分比（对数）。"""
        lo, hi = self._lo, self._hi
        if lo <= 0 or hi <= lo:
            return int(pos)
        frac = max(0.0, min(1.0, pos / self.LOG_POSITIONS))
        return int(round(lo * (hi / lo) ** frac))

    def set_tooltip(self, text: str) -> None:
        """整行设置提示。

        这一行由标题、滑杆（可能还有数字框）拼成，鼠标通常落在子控件上；
        只对自己的空白处设提示基本看不到，所以逐个设一遍。
        """
        for w in (self, self.title, self.slider, self.editor):
            if w is not None:
                w.setToolTip(text)

    def _show(self, v: int) -> None:
        self.readout.setText(str(int(v)) + self._suffix)
        self._sync_editor(v)

    def _on_editor(self, v: int) -> None:
        """数字框：用户敲的是真实百分比，需要反算成滑杆位置。"""
        v = int(v)
        pos = self._pos_of(v) if self._log else v
        if self.slider.value() != pos:
            self.slider.blockSignals(True)
            self.slider.setValue(int(pos))
            self.slider.blockSignals(False)
        self._show(v)
        self.valueChanged.emit(v)

    def _on_change(self, raw: int) -> None:
        v = self._value_of(raw) if self._log else int(raw)
        self._show(v)
        self.valueChanged.emit(v)

    def set_range(self, lo: int, hi: int, value: int | None = None) -> None:
        """设定范围（滑杆与输入框一起）并可选设初值。不主动发信号。"""
        lo, hi = int(lo), max(int(lo), int(hi))
        current = value if value is not None else self.value()
        current = max(lo, min(int(current), hi))
        self._lo, self._hi = lo, hi
        self.slider.blockSignals(True)
        if self._log:
            self.slider.setRange(0, self.LOG_POSITIONS)
            self.slider.setValue(self._pos_of(current))
        else:
            self.slider.setRange(lo, hi)
            self.slider.setValue(current)
        self.slider.blockSignals(False)
        if self.editor is not None:
            self.editor.blockSignals(True)
            self.editor.setRange(lo, hi)
            self.editor.setValue(current)
            self.editor.blockSignals(False)
        self._show(current)

    def configure(self, maximum: int, value: int = 0, suffix: str = "") -> None:
        self._suffix = suffix
        if self.editor is not None:
            self.editor.setSuffix(suffix)
        self.set_range(0, max(0, maximum), max(0, min(value, max(0, maximum))))

    def value(self) -> int:
        if self._log:
            return self._value_of(self.slider.value())
        return self.slider.value()

    def set_value(self, v: int) -> None:
        """程序化赋值：屏蔽信号，避免与外部状态互相触发。"""
        pos = self._pos_of(v) if self._log else int(v)
        self.slider.blockSignals(True)
        self.slider.setValue(int(pos))
        self.slider.blockSignals(False)
        self._on_change(self.slider.value())


# ==================================================================== 播放头
class PlayheadTrack(QtWidgets.QWidget):
    """细轨道 + 刻度 + 游标，支持点击与拖动定位。"""

    seek = QtCore.Signal(int)
    seekFinished = QtCore.Signal(int)
    stepped = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(26)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setAccessibleName("切片进度")
        self.setAccessibleDescription("方向键移动一片，Home 和 End 跳到首尾")
        self._keyboard = False
        self._count = 0
        self._pos = 0
        self._reference = None
        self._hover = -1
        self._dragging = False
        self._focus = QtCore.QVariantAnimation(self)
        self._focus.setStartValue(0.)
        self._focus.setEndValue(1.)
        self._focus.setDuration(style.MOTION["hint"])
        self._focus.setEasingCurve(style.ease_out())
        self._focus.valueChanged.connect(self.update)
        self._number = style.mono_font()
        self._number.setPixelSize(12)

    def set_range(self, count: int, pos: int = 0) -> None:
        count = max(0, int(count))
        pos = max(0, min(int(pos), max(0, count - 1)))
        if (self._count, self._pos) == (count, pos):
            return
        if self._count != count:
            self._clear_pointer()
        self._count, self._pos = count, pos
        self.update()

    def focusInEvent(self, event):
        self._keyboard = event.reason() in (QtCore.Qt.TabFocusReason, QtCore.Qt.BacktabFocusReason)
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):
        self._keyboard = False
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event):
        if not event.modifiers() and not self._dragging and self._count > 1:
            key = event.key()
            if key in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right, QtCore.Qt.Key_Home, QtCore.Qt.Key_End):
                self._clear_pointer()
                self._keyboard = True
                self.update()
                if key in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Right):
                    self.stepped.emit(1 if key == QtCore.Qt.Key_Right else -1)
                else:
                    pos = 0 if key == QtCore.Qt.Key_Home else self._count-1
                    self.seek.emit(pos)
                    self.seekFinished.emit(pos)
                event.accept()
                return
        super().keyPressEvent(event)

    def set_position(self, pos: int) -> None:
        pos = max(0, min(int(pos), max(0, self._count - 1)))
        if pos != self._pos:
            self._pos = pos
            self.update()

    def position(self) -> int:
        return self._pos

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, ev) -> None:
        if self._count <= 0:
            # **没有数据时什么都不画**：只画一条空轨道的话，看起来就是一个"空进度条"，
            # 用户会以为软件卡在某个进度上（软件刚打开时那条就是它）。高度保持不变，
            # 免得载入数据时左侧面板跳一下。
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        mid = h * 0.5

        # The handle follows the pointer immediately, even when a slice is
        # still being computed. The model remains the source of truth on release.
        hovering = 0 <= self._hover < self._count
        target = self._hover if self._dragging and hovering else self._pos
        x = self._x_of(target, w)
        accent = QtGui.QColor(style.ACCENT)
        if self._keyboard:
            p.setPen(QtGui.QPen(accent, 1))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 5, 5)
        p.setPen(QtGui.QPen(QtGui.QColor(style.LINE_HI), 2))
        p.drawLine(5, int(mid), w - 5, int(mid))
        spacing = max(1, min(10, w // 15))
        for i in range(0, self._count, max(1, self._count // spacing)):
            tick = round(self._x_of(i, w))
            p.drawLine(tick, int(mid - 2), tick, int(mid + 2))
        p.setPen(QtGui.QPen(accent, 2))
        p.drawLine(5, int(mid), round(x), int(mid))
        mark = None
        if self._reference is not None and self._reference != target:
            mark = round(self._x_of(self._reference, w))
            p.setPen(QtGui.QPen(QtGui.QColor(style.TEXT_DIM), 2))
            p.drawLine(mark, int(mid - 5), mark, int(mid + 6))
            p.setBrush(QtGui.QColor(style.TEXT_DIM))
            p.setPen(QtCore.Qt.NoPen)
            p.drawPolygon([QtCore.QPoint(mark-4, 3), QtCore.QPoint(mark+4, 3), QtCore.QPoint(mark, 8)])
        focus = float(self._focus.currentValue())
        if focus:
            halo = QtGui.QColor(accent)
            halo.setAlphaF(.18 * focus)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(halo)
            size = 4. + focus * (6. if self._dragging else 4.)
            p.drawEllipse(QtCore.QPointF(x, mid), size, size)
        if hovering and self._hover != target and self._hover != self._reference:
            xh = round(self._x_of(self._hover, w))
            p.setPen(QtGui.QPen(accent, 1))
            p.drawLine(xh, int(mid - 6), xh, int(mid + 6))
        radius = 5.0 if self._dragging else 3.5 + .8 * focus
        p.setBrush(accent)
        p.setPen(QtCore.Qt.NoPen)
        p.drawEllipse(QtCore.QPointF(x, mid), radius, radius)
        if hovering and self._count > 1 and (focus or self._dragging):
            label = str(self._hover)
            p.setFont(self._number)
            box = self._preview_box(p.fontMetrics().horizontalAdvance(label) + 14, x, mark)
            if box:
                p.setOpacity(1. if self._dragging else focus)
                p.setPen(QtGui.QColor(style.ACCENT if self._dragging else style.LINE_HI))
                p.setBrush(QtGui.QColor(style.CARD))
                p.drawRoundedRect(box, 5, 5)
                p.setPen(QtGui.QColor(style.TEXT))
                p.drawText(box, QtCore.Qt.AlignCenter, label)

    def _preview_box(self, width, handle, marker):
        """Use free track space only. Never cover a control or resize the bar."""
        x = round(self._x_of(self._hover, self.width()))
        for left in (x + 11, x - 11 - width):
            right = left + width
            if left < 1 or right >= self.width() - 1:
                continue
            if any(px is not None and left-7 < px < right+7 for px in (handle, marker)):
                continue
            return QtCore.QRect(left, (self.height()-20)//2, width, 20)
        return None

    def set_reference(self, index: int | None) -> None:
        if self._reference != index:
            self._reference = index
            self.update()

    def _x_of(self, index: int, w: int) -> float:
        if self._count <= 1:
            return w * 0.5
        return 5 + (w - 10) * (index / (self._count - 1))

    def _index_of(self, x: float) -> int:
        if self._count <= 1:
            return 0
        w = self.width()
        frac = (x - 5) / max(1.0, w - 10)
        return int(round(max(0.0, min(1.0, frac)) * (self._count - 1)))

    # ------------------------------------------------------------ 交互
    def _probe_at(self, x):
        return self._index_of(x)

    def _clear_pointer(self):
        self._dragging = False
        self._hover = -1
        roll(self._focus, False, instant=True)

    def hideEvent(self, ev) -> None:
        self._clear_pointer()
        super().hideEvent(ev)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.MouseButton.LeftButton and self._count > 0:
            self._keyboard = False
            self._dragging = True
            self._hover = self._index_of(ev.position().x())
            roll(self._focus, True, instant=True)
            self.update()
            self.seek.emit(self._hover)

    def mouseMoveEvent(self, ev) -> None:
        if self._count <= 0:
            return
        idx = self._probe_at(ev.position().x())
        if idx != self._hover:
            if self._hover < 0:
                roll(self._focus, True)
            self._hover = idx
            self.update()
            if self._dragging:
                self.seek.emit(idx)

    def mouseReleaseEvent(self, ev) -> None:
        if self._dragging and ev.button() == QtCore.Qt.LeftButton:
            self._dragging = False
            idx = self._index_of(ev.position().x())
            self.seekFinished.emit(idx)
            self._hover = (self._probe_at(ev.position().x())
                           if self.rect().contains(ev.position().toPoint()) else -1)
            roll(self._focus, self._hover >= 0)
        self.update()

    def leaveEvent(self, ev) -> None:
        if not self._dragging:
            self._hover = -1
            roll(self._focus, False)
            self.update()
        super().leaveEvent(ev)


# ==================================================================== 色带选择
class ColormapCombo(WheelSafeComboBox):
    """下拉项带渐变缩略图，比纯文字更容易选。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setIconSize(QtCore.QSize(64, 12))
        for label, key in render.COLORMAP_LABELS:
            self.addItem(self._gradient_icon(key), label, key)

    @staticmethod
    def _gradient_icon(key: str) -> QtGui.QIcon:
        strip = render.lut(key, 64)[None, :, :]
        img = QtGui.QImage(strip.tobytes(), 64, 1, 64 * 4,
                           QtGui.QImage.Format.Format_RGBA8888).copy()
        return QtGui.QIcon(QtGui.QPixmap.fromImage(img).scaled(64, 10))

    def cmap(self) -> str:
        return self.currentData() or "gray"

    def set_cmap(self, key: str) -> None:
        for i in range(self.count()):
            if self.itemData(i) == key:
                self.setCurrentIndex(i)
                return


# ==================================================================== 变量表
class VariableTable(QtWidgets.QTableWidget):
    # 列不要太多：左栏一共才三百来像素，把"读取方式"并进大小列，
    # 否则最后一列会被挤掉、看不见。
    HEADERS = ("变量", "形状", "dtype", "大小")

    def __init__(self, parent=None, *, compact=False):
        super().__init__(0, len(self.HEADERS), parent)
        self.compact = compact
        self.setHorizontalHeaderLabels(self.HEADERS)
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        hh = self.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for c in range(1, len(self.HEADERS)):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        if compact:
            # Keep file member names readable even at the narrowest sidebar width.
            self.hideColumn(2)
            self.hideColumn(3)
            hh.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
            self.setTextElideMode(QtCore.Qt.ElideMiddle)
            self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._infos: list[VariableInfo] = []

    def fill(self, infos: list[VariableInfo]) -> None:
        self._infos = infos
        self.setRowCount(len(infos))
        for r, info in enumerate(infos):
            # 表格列宽紧张，形状用紧凑写法（×两侧不留空格），完整信息放在提示里
            shape = "×".join(str(v) for v in info.shape) or "标量"
            cells = (info.key, shape, info.dtype, info.size_text)
            for c, text in enumerate(cells):
                item = QtWidgets.QTableWidgetItem(text)
                if c >= 1:
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.setItem(r, c, item)
        if infos:
            self.selectRow(0)
            if self.compact:
                rows = sum(self.rowHeight(i) for i in range(min(4, len(infos))))
                self.setFixedHeight(rows + self.horizontalHeader().sizeHint().height() + 2*self.frameWidth() + 2)

    def viewportEvent(self, event):
        if event.type() == QtCore.QEvent.ToolTip:
            item = self.itemAt(event.pos())
            if item and self.compact:
                info = self.info_of(item.row())
                if info:
                    shape = " × ".join(map(str, info.shape)) or "标量"
                    detail = f"{info.key}\n{shape}    ·    {info.dtype}    ·    {info.size_text}"
                    QtWidgets.QToolTip.showText(event.globalPos(), detail, self.viewport(), self.visualItemRect(item))
            elif item and self.fontMetrics().horizontalAdvance(item.text()) > self.visualItemRect(item).width()-8:
                QtWidgets.QToolTip.showText(event.globalPos(), item.text(), self.viewport(), self.visualItemRect(item))
            else:
                QtWidgets.QToolTip.hideText()
                event.ignore()
            return True
        return super().viewportEvent(event)

    def keys(self) -> list[str]:
        return [i.key for i in self._infos]

    def infos(self) -> list[VariableInfo]:
        """当前变量清单快照（导出/导入失败时恢复来源面板用）。"""
        return list(self._infos)

    def info_of(self, row: int) -> VariableInfo | None:
        return self._infos[row] if 0 <= row < len(self._infos) else None

    def current_info(self) -> VariableInfo | None:
        return self.info_of(self.currentRow())

    def info_of_key(self, key: str) -> VariableInfo | None:
        return next((i for i in self._infos if i.key == key), None)

    def select_key(self, key: str) -> None:
        """把选中行对到某个变量上（载入哪个就高亮哪个，免得和实际显示对不上）。"""
        for row in range(self.rowCount()):
            item = self.item(row, 0)
            if item is not None and self.info_of(row).key == key:
                self.selectRow(row)
                return


class MultiVariableTable(VariableTable):
    """Use row selection as the single source of truth, including keyboard selection."""
    def __init__(self, infos, parent=None):
        super().__init__(parent)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.fill(infos)
        initial = None
        for row, info in enumerate(infos):
            item = self.item(row, 0)
            item.setFlags(item.flags() & ~QtCore.Qt.ItemIsUserCheckable)
            if info.ndim > 3 or min(info.shape, default=1) < 1:
                for col in range(self.columnCount()):
                    self.item(row, col).setFlags(QtCore.Qt.NoItemFlags)
                    self.item(row, col).setToolTip("仅支持非空、最多三维的数值数组")
            elif initial is None or (not infos[initial].ndim and info.ndim):
                initial = row
        self.clearSelection()
        if initial is not None:
            self.setCurrentCell(initial, 0)
            self.selectRow(initial)
        self.itemSelectionChanged.connect(self._checks)
        self._checks()

    def selections(self):
        return [self.info_of(r) for r in sorted(index.row() for index in self.selectionModel().selectedRows())]

    def _checks(self):
        selected = {m.row() for m in self.selectionModel().selectedRows()}
        with QtCore.QSignalBlocker(self):
            for i in range(self.rowCount()):
                self.item(i, 0).setCheckState(QtCore.Qt.Checked if i in selected else QtCore.Qt.Unchecked)

    def mousePressEvent(self, ev):
        pos = ev.position().toPoint()
        index = self.indexAt(pos)
        if (ev.button() == QtCore.Qt.LeftButton and index.column() == 0
                and pos.x() - self.visualRect(index).left() < 30
                and index.flags() & QtCore.Qt.ItemIsEnabled):
            model = self.selectionModel()
            model.setCurrentIndex(index, model.SelectionFlag.NoUpdate)
            flag = (model.SelectionFlag.ClearAndSelect if self.selectionMode() == QtWidgets.QAbstractItemView.SingleSelection
                    else model.SelectionFlag.Toggle)
            model.select(index, flag | model.SelectionFlag.Rows)
            ev.accept()
            return
        super().mousePressEvent(ev)


class VariableGroup(list):
    """A one-time selection, including its axis confirmation policy."""
    share_axes = True


class VariableChoiceDialog(QtWidgets.QDialog):
    """A single variable follows the normal import path. A group is validated before reading."""
    def __init__(self, file_name, infos, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择变量")
        self.setMinimumWidth(545)
        self.host = parent
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)
        head = QtWidgets.QLabel(file_name)
        head.setTextFormat(QtCore.Qt.PlainText)
        head.setObjectName("Title")
        head.setWordWrap(True)
        root.addWidget(head)
        self.replace = False
        self.opened = {}
        self.capacity = 4
        self.hint = hint = QtWidgets.QLabel("勾选多个变量可并排对比，也可按 Ctrl 或 Shift 多选。")
        hint.setObjectName("Hint")
        root.addWidget(hint)
        self.table = MultiVariableTable(infos)
        self.table.resizeRowsToContents()
        shown = min(len(infos), 9)
        body = sum(self.table.rowHeight(r) for r in range(shown))
        self.table.setMinimumHeight(body + self.table.horizontalHeader().sizeHint().height() + 6)
        self.table.itemDoubleClicked.connect(lambda _: self.go.click())
        root.addWidget(self.table)
        self.same_axes = MarkedCheckBox("同形变量共用一次轴序确认")
        self.same_axes.setChecked(True)
        self.same_axes.setToolTip("保留每个变量已记住的轴序。关闭后可分别确认新变量的轴序。")
        root.addWidget(self.same_axes)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.setObjectName("Hint")
        root.addWidget(self.note)
        foot = QtWidgets.QHBoxLayout()
        self.summary = QtWidgets.QLabel()
        foot.addWidget(self.summary)
        foot.addStretch(1)
        cancel = QtWidgets.QPushButton("取消")
        cancel.setObjectName("Ghost")
        cancel.clicked.connect(self.reject)
        self.go = QtWidgets.QPushButton()
        self.go.setObjectName("Primary")
        self.go.clicked.connect(self.accept)
        self.go.setDefault(True)
        for b in (cancel, self.go):
            foot.addWidget(b)
        root.addLayout(foot)
        self.table.itemSelectionChanged.connect(self.update_selection)
        self.update_selection()

    def configure_source(self, path, replace):
        from .models import MAX_DATASETS
        self.replace = replace
        h = self.host
        self.capacity = MAX_DATASETS - len(h.datasets) - (len(h.recovery.items) if h.datasets else 0)
        self.opened = {}
        for row, info in enumerate(self.table.infos()):
            slot = h.dataset_service.variable_index(path, info.key)
            if slot is not None:
                self.opened[info.key] = slot
                self.table.item(row, 0).setText(f"{slot+1} · {info.key}   已载入")
        if replace:
            self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
            self.hint.setText("选择一个变量替换当前数据。")
        self.update_selection()

    def update_selection(self):
        from .models import MAX_DATASETS
        from .volume import compare_plan, compare_summary
        from .loaders import build_volume
        items = self.table.selections()
        n = len(items)
        new = [i for i in items if i.key not in self.opened]
        shapes = [i.shape for i in new if not i.roles and i.ndim >= 2]
        self.same_axes.setVisible(len(set(shapes)) < len(shapes))
        total = sum(i.nbytes for i in new)
        self.summary.setText(f"已选 {n} / {MAX_DATASETS}   ·   {VariableInfo('', (), '', total).size_text}")
        self.go.setText(f"载入并对比 {n} 份" if n > 1 else "载入所选变量")
        self.go.setEnabled(0 < n <= MAX_DATASETS)
        note = ""
        if self.replace:
            self.go.setEnabled(n == 1)
            self.go.setText("替换当前")
        elif n > MAX_DATASETS:
            note = f"每个工作区最多对比 {MAX_DATASETS} 份数据。"
        elif n and not new:
            self.go.setText(f"定位数据 {self.opened[items[0].key]+1}")
        elif n > 1 and len(new) > self.capacity:
            self.go.setEnabled(False)
            note = f"当前还可追加 {self.capacity} 份，可移除部分数据或在新窗口打开。"
        elif n > 1:
            self.go.setText(f"追加 {len(new)} 份对比" if len(new) < n else f"载入并对比 {n} 份")
            previews = [build_volume(i.key, np.broadcast_to(np.uint8(0), i.shape or (1,)),
                        list(i.roles or guess_roles(i.shape or (1,)))) for i in items]
            plan = compare_plan(previews)
            note = ("按默认轴序预计" + compare_summary(plan, n) if plan.ok else
                    "默认轴序下无法同时对比，可继续核对轴序。")
        self.note.setText(note)
        self.note.setVisible(bool(note))

    def selected(self):
        selected = VariableGroup(self.table.selections())
        selected.share_axes = self.same_axes.isChecked()
        return selected[0] if len(selected) == 1 else selected


# ==================================================================== 轴序确认
_ROLE_ORDER = (ROLE_SHOT, ROLE_RECV, ROLE_TIME)


class _AutoHideLabel(QtWidgets.QLabel):
    """没话说时自动收起来的标签。

    一直摆着的空 QLabel 会被全局样式刷上一层比面板底色更暗的背景，看着就是
    「一个一直用不到的框」（错误区、格式说明都踩过这个坑）。这里让 setText 顺带
    管显隐，调用方照旧只管 setText。
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setVisible(bool(text))                  # 构造时就按有没有话说定显隐

    def setText(self, text: str) -> None:            # noqa: N802 （Qt 接口名）
        super().setText(text)
        self.setVisible(bool(text))


class AxisOrderDialog(QtWidgets.QDialog):
    """轴序人工确认。自动猜测只作为默认值，必须由用户过目。"""

    def __init__(self, filename: str, shape: tuple[int, ...], roles: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("确认数据轴序")
        self.setModal(True)
        self.setMinimumWidth(430)
        self._shape = shape
        self._boxes: list[QtWidgets.QComboBox] = []

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QtWidgets.QLabel(filename)
        title.setObjectName("Title")
        root.addWidget(title)

        hint = QtWidgets.QLabel(f"数据形状：{' × '.join(str(v) for v in shape)}")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        opts = role_options()
        for i, n in enumerate(shape):
            lab = QtWidgets.QLabel(f"轴 {i}")
            lab.setObjectName("Hint")
            length = QtWidgets.QLabel(f"长度 {n}")
            length.setObjectName("Value")
            box = WheelSafeComboBox()
            box.addItems(opts)
            if i < len(roles):
                box.setCurrentText(ROLE_LABELS.get(roles[i], "忽略"))
            grid.addWidget(lab, i, 0)
            grid.addWidget(length, i, 1)
            grid.addWidget(box, i, 2)
            self._boxes.append(box)
        root.addLayout(grid)

        self.remember = MarkedCheckBox("记住此文件的选择（下次自动套用）")
        self.remember.setChecked(True)
        root.addWidget(self.remember)

        self.error = _AutoHideLabel("")
        self.error.setStyleSheet(f"color: {style.ERR};")
        self.error.setWordWrap(True)
        root.addWidget(self.error)

        btns = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        btns.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("确定")
        btns.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setObjectName("Primary")
        btns.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self._validate)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _validate(self) -> None:
        roles = self.roles()
        if roles.count(ROLE_SHOT) > 1 or roles.count(ROLE_RECV) > 1 or roles.count(ROLE_TIME) > 1:
            self.error.setText("同一个物理维度被指定了多次，请重新分配。")
            return
        if ROLE_TIME not in roles:
            self.error.setText("必须指定哪一维是「时间」。")
            return
        need = 3 if len(self._shape) >= 3 else 2 if len(self._shape) == 2 else 1
        used = sum(1 for r in roles if r != "ignore")
        if used < need:
            self.error.setText(f"{len(self._shape)} 维数据需要指定 {need} 个物理维度。")
            return
        self.accept()

    def roles(self) -> list[str]:
        return [_role_of(b.currentText()) for b in self._boxes]

    def should_remember(self) -> bool:
        return self.remember.isChecked()


def _role_of(label: str) -> str:
    from .loaders import label_to_role
    return label_to_role(label)


def ask_axis_order(filename: str, shape: tuple[int, ...],
                   initial: list[str] | None = None, parent=None
                   ) -> tuple[list[str], bool] | None:
    """弹出轴序确认框，返回 ``(roles, 是否记住)`` 或 None（用户取消）。"""
    roles = list(initial) if initial else guess_roles(shape)
    roles += ["ignore"] * (len(shape) - len(roles))
    dlg = AxisOrderDialog(filename, shape, roles, parent)
    if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
        return dlg.roles(), dlg.should_remember()
    return None


# ==================================================================== 折叠按钮
class ChevronButton(QtWidgets.QToolButton):
    """面板标题栏上的折叠/展开按钮。

    ``direction`` 决定箭头朝向，与面板的收缩方向一致：
    ``down`` 上下收（剖面 / 单道面板），``left`` 向左收（左侧设置面板），
    ``right`` 向右收（右侧三维面板）。
    """

    _GLYPH = {"down": ("▾", "▸"), "left": ("◀", "▶"), "right": ("▶", "◀")}

    def __init__(self, parent=None, direction: str = "down"):
        super().__init__(parent)
        self.setObjectName("Chevron")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)
        self._direction = direction if direction in self._GLYPH else "down"
        self._expanded = True
        self.set_expanded(True)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        on, off = self._GLYPH[self._direction]
        self.setText(on if self._expanded else off)
        self.setAccessibleName("折叠此面板" if self._expanded else "展开此面板")


# ==================================================================== 数组数值
class _SampleModel(QtCore.QAbstractTableModel):
    """Avoid allocating one or more Qt objects per sample."""

    def __init__(self, values, parent):
        super().__init__(parent)
        self.values = values

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.values)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else 2

    def headerData(self, section, orientation, role):
        if role == QtCore.Qt.ItemDataRole.DisplayRole and orientation == QtCore.Qt.Orientation.Horizontal:
            return ("序号", "原始数值")[section]

    def data(self, index, role):
        if index.isValid() and role == QtCore.Qt.ItemDataRole.DisplayRole:
            return str(index.row()) if not index.column() else str(self.values[index.row()])


class ArrayViewDialog(QtWidgets.QDialog):
    """查看一维（或标量）数组：既能读具体数值，也能看波形。

    这类变量往往是采样时间轴、坐标轴、单道记录或子波 —— 有时要"数值是多少"，
    有时要"波形长什么样"，所以上面给一张曲线、下面给一张数值表。
    """


    def __init__(self, title: str, arr, parent=None):
        super().__init__(parent)
        self.setWindowTitle("查看一维数据")
        self.setModal(True)
        self.resize(510, 660)
        self._values = np.asarray(arr).ravel()

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        head = QtWidgets.QLabel(title)
        head.setObjectName("Title")
        head.setWordWrap(True)
        root.addWidget(head)

        info = QtWidgets.QLabel(self._summary(arr))
        info.setObjectName("Hint")
        info.setWordWrap(True)
        root.addWidget(info)

        if self._values.size >= 2:
            self.plot = self._make_plot()
            root.addWidget(self.plot, 2)

        self.table = QtWidgets.QTableView()
        self.table.setModel(_SampleModel(self._values, self.table))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setFont(style.mono_font(9))
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        if self._values.size >= 2:
            self.jump = WheelSafeSpinBox()
            self.jump.setPrefix("序号 ")
            self.jump.setRange(0, len(self._values) - 1)
            self.jump.setKeyboardTracking(False)
            self.jump.valueChanged.connect(self._locate)
            self.jump.editingFinished.connect(self._commit_index)
            self.table.selectionModel().currentRowChanged.connect(self._mark_row)
            row.addWidget(self.jump)
        self.status = QtWidgets.QLabel("")
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        btn_copy = QtWidgets.QPushButton("复制选中行")
        btn_copy.setObjectName("Primary")
        btn_copy.clicked.connect(self._copy_selection)
        btn_copy.setShortcut(QtGui.QKeySequence.StandardKey.Copy)
        btn_close = QtWidgets.QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_copy)
        row.addWidget(btn_close)
        root.addLayout(row)

    def _make_plot(self) -> QtWidgets.QWidget:
        """数值曲线：单道记录、子波这类数据一眼就能看出波形。"""
        plot = pg.PlotWidget(background=style.GL_BG, enableMenu=False)
        plot.showGrid(x=True, y=True, alpha=0.12)
        plot.setMinimumHeight(150)
        plot.setLabel("bottom", "序号")
        plot.setLabel("left", "数值")
        vals = self._values
        if vals.size <= 200_000:
            plot.plot(np.arange(vals.size), vals.astype(np.float64),
                      pen=pg.mkPen(style.ACCENT, width=1))
        else:
            step = max(1, vals.size // 200_000)
            plot.plot(np.arange(0, vals.size, step),
                      vals[::step].astype(np.float64),
                      pen=pg.mkPen(style.ACCENT, width=1), downsampleMethod="subsample")
        plot.addItem(pg.InfiniteLine(pos=0.0, angle=0, movable=False,
                                     pen=pg.mkPen(style.LINE_HI, width=1)),
                     ignoreBounds=True)
        plot.getViewBox().setMouseMode(pg.ViewBox.PanMode)
        self.marker = pg.InfiniteLine(angle=90, movable=False,
                                      pen=pg.mkPen(style.TEXT, width=1, style=QtCore.Qt.DashLine))
        plot.addItem(self.marker, ignoreBounds=True)
        self.marker.hide()
        plot.scene().sigMouseClicked.connect(self._pick_value)
        plot.setToolTip("单击定位到原值表，拖动平移，滚轮缩放")
        return plot

    def _pick_value(self, event):
        view = self.plot.getViewBox()
        if event.button() == QtCore.Qt.LeftButton and view.sceneBoundingRect().contains(event.scenePos()):
            x = view.mapSceneToView(event.scenePos()).x()
            self._locate(max(0, min(len(self._values) - 1, round(x))))

    def _commit_index(self):
        if self.table.currentIndex().row() != self.jump.value():
            self._locate(self.jump.value())

    def _locate(self, row):
        self.table.selectRow(row)
        self.table.scrollTo(self.table.model().index(row, 0), QtWidgets.QAbstractItemView.PositionAtCenter)

    def _mark_row(self, index, previous):
        if not index.isValid():
            self.marker.hide()
            return
        row = index.row()
        with QtCore.QSignalBlocker(self.jump):
            self.jump.setValue(row)
        self.marker.setValue(row)
        self.marker.show()
        left, right = self.plot.viewRange()[0]
        if row < left or row > right:
            half = (right - left) / 2
            self.plot.setXRange(row - half, row + half, padding=0)

    @staticmethod
    def _summary(arr) -> str:
        a = np.asarray(arr)
        vals = np.asarray(a).ravel()
        shape = " × ".join(map(str, a.shape)) if a.ndim > 1 else (f"{vals.size} 个采样" if a.ndim else "标量")
        text = f"{shape}　{a.dtype}"
        if vals.size:
            finite = vals[np.isfinite(vals)] if vals.dtype.kind == "f" else vals
            if finite.size:
                text += (f"\n最小 {float(np.min(finite)):.6g}　"
                         f"最大 {float(np.max(finite)):.6g}　"
                         f"均值 {float(np.mean(finite)):.6g}")
        return text

    def _copy_selection(self) -> None:
        ranges = self.table.selectionModel().selection()
        selected = sorted((r.top(), r.bottom() + 1) for r in ranges)
        if not selected:
            self.status.setText("请先选择要复制的行。")
            return
        if sum(hi - lo for lo, hi in selected) > 200_000:
            self.status.setText("请分段复制，每次最多 20 万行。")
            return
        lines = [str(v.item()) for lo, hi in selected for v in self._values[lo:hi]]
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))
        self.status.setText(f"已复制 {len(lines)} 个数值")


def __getattr__(name):
    # Preserve the original public imports without a cycle through export_dialog.
    if name in ("ExportDialog", "LineStyleEditor", "_nice_tick"):
        from . import export_dialog
        return getattr(export_dialog, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ==================================================================== 悬浮胶囊
class PanelCapsule(QtWidgets.QFrame):
    """工作区右上角的「面板开关 + 四图排版 + 交换 + 复位」胶囊。

    浮在内容之上、不占布局高度。几个刻意的取舍：

    * 三个图标按维度 1 → 2 → 3（单道波形 / 剖面 / 三维）；
    * 每个图标 = 左侧停靠条 + 类型图形：条**宽而亮** = 这类面板开着，只剩细线 = 已收起；
      当前数据用不到的面板（一维的剖面/三维、二维的三维）直接**置灰不可点**；
    * 三个图标都是**纯开关** —— 点一下只会"显示↔收起"，含义与当前状态无关；
      "只看这一块"由快捷键 1/2/3、Tab 承担；
    * 「⇄」交换可换序的两块；刷新键 = 复位布局／找回所有面板；
    * 摆法默认值在「窗口设置 → 默认布局」里配，不再占用胶囊；
    * 「剖面」图标下方用 1–4 个圆点表示"当前可见剖面数量"。
      不写数字——数字会被读成"这块属于数据 2"，而它其实要表达"有 2 块"。
    """

    KINDS = ("trace", "slice", "side3d")
    DOT_ON = 3
    DOT_GAP = 2
    IDLE_OPACITY = 0.88

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Capsule")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(3, 2, 3, 2)
        lay.setSpacing(2)
        self.buttons: dict[str, QtWidgets.QToolButton] = {}
        for kind in self.KINDS:
            btn = ToolButton()
            btn.setObjectName("CapsuleBtn")
            btn.setIconSize(QtCore.QSize(20, 20))
            btn.setFixedSize(27, 24)
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            lay.addWidget(btn, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            self.buttons[kind] = btn
        sep = QtWidgets.QFrame()
        sep.setObjectName("CapsuleSep")
        sep.setFixedWidth(1)
        sep.setFixedHeight(22)
        lay.addWidget(sep, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.grid_btn = ToolButton()
        self.grid_btn.setObjectName("CapsuleBtn")
        self.grid_btn.setIconSize(QtCore.QSize(20, 20))
        self.grid_btn.setFixedSize(27, 24)
        self.grid_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.grid_btn.hide()
        lay.addWidget(self.grid_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        # 「交换主区」：交换主区那两块的先后（两块时就是这两块互换）。语义固定，
        # 只有"手上不足两块"时才置灰 —— 不再是"含义随状态变"。
        self.swap_btn = ToolButton()
        self.swap_btn.setObjectName("CapsuleBtn")
        self.swap_btn.setIconSize(QtCore.QSize(20, 20))
        self.swap_btn.setFixedSize(27, 24)
        self.swap_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        lay.addWidget(self.swap_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.reset_btn = ToolButton()
        self.reset_btn.setObjectName("CapsuleBtn")
        self.reset_btn.setIconSize(QtCore.QSize(20, 20))
        self.reset_btn.setFixedSize(27, 24)
        self.reset_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        lay.addWidget(self.reset_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.setFixedHeight(31)
        self._dots = 0
        self._effect = QtWidgets.QGraphicsOpacityEffect(self)
        self._effect.setOpacity(self.IDLE_OPACITY)
        self.setGraphicsEffect(self._effect)
        self._fade = QtCore.QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(style.MOTION["fast"])
        self._fade.setEasingCurve(style.ease_out())

    def set_slice_dots(self, count: int) -> None:
        count = count if count >= 2 else 0
        if self._dots != count:
            self._dots = count
            self.update()

    def enterEvent(self, ev) -> None:                   # noqa: N802 （Qt 接口名）
        self._fade_to(1.0)
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:                   # noqa: N802 （Qt 接口名）
        self._fade_to(self.IDLE_OPACITY)
        super().leaveEvent(ev)

    def _fade_to(self, value: float) -> None:
        self._fade.stop()
        if style.reduce_motion:
            self._effect.setOpacity(value)
            return
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(float(value))
        self._fade.start()

    def paintEvent(self, ev) -> None:                   # noqa: N802 （Qt 接口名）
        super().paintEvent(ev)
        if not self._dots:
            return
        btn = self.buttons["slice"]
        total = self._dots * self.DOT_ON + (self._dots - 1) * self.DOT_GAP
        x = btn.geometry().center().x() - total / 2.0 + self.DOT_ON / 2.0
        y = self.height() - 4.
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        color = QtGui.QColor(style.ACCENT)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(color)
        for _ in range(self._dots):
            p.drawEllipse(QtCore.QPointF(x, y), self.DOT_ON / 2.0, self.DOT_ON / 2.0)
            x += self.DOT_ON + self.DOT_GAP
        p.end()


# ============================================== 分屏摆法：规格 / 缩略图 / 选择面板
# 摆法只用三块：剖面(slice) / 单道波形(trace) / 三维(right)，顺序固定按维度 1→2→3。
KIND_ORDER = ("slice", "trace", "right")
KIND_SHORT = {"slice": "剖面", "trace": "单道", "right": "3D"}

# 一共七个**具体**摆法，按"要几块界面"分两组。三块的四个各自钉住一块：
#   B（默认）  单道波形**永远在底部通栏**，上面两块左右并排
#   A          三维**永远在右边一列**，左边两块上下叠放
#   BT         B 的镜像：单道波形**永远在顶部通栏**，下面两块左右并排
#   AL         A 的镜像：三维**永远在左边一列**，右边两块上下叠放
# BT/AL 原本只在"拖动落位"时才会出现；现在提升为一等公民，于是也能被选成默认布局。
# 两块的都是固定方向、固定默认顺序（可在设置里改默认先后）：
#   剖面+三维 → 左右（左剖面 右三维）
#   单道+三维 → 上下（上三维 下单道）
#   剖面+单道 → 上下（上剖面 下单道）
LAYOUT_KEYS = ("B", "A", "BT", "AL", "SR", "TR", "ST")
LAYOUT_GROUP = {"B": 3, "A": 3, "BT": 3, "AL": 3, "SR": 2, "TR": 2, "ST": 2}
LAYOUT_TITLE = {"B": "单道在下", "A": "三维在右",
                "BT": "单道在上", "AL": "三维在左",
                "SR": "剖面 ｜ 三维", "TR": "三维 ／ 单道", "ST": "剖面 ／ 单道"}
# 两块摆法：pair（排过序）→ (摆法键, 方向, 默认先后)
PAIR_LAYOUT = {("slice", "trace"): ("ST", "V", ("slice", "trace")),
               ("right", "slice"): ("SR", "H", ("slice", "right")),
               ("right", "trace"): ("TR", "V", ("right", "trace"))}
# 三块摆法里被"钉住"的那一块（剩余两块是可换序的）
THREE_PINNED = {"B": "trace", "A": "right", "BT": "trace", "AL": "right"}
# 三块构图的键（供"是不是三块摆法"的判定与设置校验用）
THREE_KEYS = tuple(k for k in LAYOUT_KEYS if LAYOUT_GROUP[k] == 3)


def pair_layout(pair):
    """两块界面的固定摆法：返回 ``(摆法键, 方向, 默认先后)``。"""
    key = tuple(sorted(pair))
    got = PAIR_LAYOUT.get(key)
    if got is not None:
        return got
    return ("SR", "H", key)                # 兜底（理论上到不了）


def three_free_pair(pinned: str, panels) -> tuple:
    """把 ``panels`` 里除 ``pinned`` 之外的两块的默认先后按 1→2→3 的次序取出来。"""
    pair = tuple(k for k in KIND_ORDER if k != pinned and k in panels)
    return pair


def layout_rects(key: str, order) -> list:
    """摆法的**示意矩形**：返回 ``[(kind, (x, y, w, h)), ...]``，坐标是 0~1 相对值。

    ``order`` 是"可换序那两块"的当前先后 —— 钉住的那块（B/BT 的单道、A/AL 的三维）
    由 ``key`` 自己决定，所以缩略图里"谁在底、谁在右"永远是真实的。
    """
    f1, f2 = order
    if key == "B":                          # 上排两块左右 + 单道底部通栏
        return [(f1, (0.0, 0.0, 0.62, 0.72)), (f2, (0.62, 0.0, 0.38, 0.72)),
                ("trace", (0.0, 0.72, 1.0, 0.28))]
    if key == "BT":                         # 单道顶部通栏 + 下排两块左右（B 的镜像）
        return [("trace", (0.0, 0.0, 1.0, 0.28)),
                (f1, (0.0, 0.28, 0.62, 0.72)), (f2, (0.62, 0.28, 0.38, 0.72))]
    if key == "A":                          # 左列两块上下 + 三维右列
        return [(f1, (0.0, 0.0, 0.62, 0.62)), (f2, (0.0, 0.62, 0.62, 0.38)),
                ("right", (0.62, 0.0, 0.38, 1.0))]
    if key == "AL":                         # 三维左列 + 右列两块上下（A 的镜像）
        return [("right", (0.0, 0.0, 0.38, 1.0)),
                (f1, (0.38, 0.0, 0.62, 0.62)), (f2, (0.38, 0.62, 0.62, 0.38))]
    if key == "SR":                         # 两块左右
        return [(f1, (0.0, 0.0, 0.62, 1.0)), (f2, (0.62, 0.0, 0.38, 1.0))]
    return [(f1, (0.0, 0.0, 1.0, 0.72)), (f2, (0.0, 0.72, 1.0, 0.28))]   # 两块上下


class LayoutThumb(QtWidgets.QAbstractButton):
    """One keyboard-accessible layout option in the default layout settings."""

    def __init__(self, key, label, parent=None):
        super().__init__(parent)
        self.key = key
        self.order = ("slice", "right")
        self.default = False
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setFixedSize(112, 74)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

    def set_spec(self, order, active: bool) -> None:
        self.order, self.default = tuple(order), active
        self.update()

    def paintEvent(self, ev) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(style.CARD if self.underMouse() else style.PANEL))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        border = style.ACCENT if self.default else (style.LINE_HI if self.hasFocus() else style.LINE)
        p.setPen(QtGui.QPen(QtGui.QColor(border), 2.0 if self.default else 1.0))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), 5, 5)
        pad = 6.0
        iw, ih = self.width() - 2 * pad, self.height() - 2 * pad
        p.setFont(style.mono_font(8))
        head = self.order[0] if self.order else ""
        for kind, (x, y, w, h) in layout_rects(self.key, self.order):
            r = QtCore.QRectF(pad + x * iw + 1, pad + y * ih + 1,
                              max(3.0, w * iw - 2), max(3.0, h * ih - 2))
            is_main = self.default and kind == head
            p.setBrush(QtGui.QColor(style.ACCENT_DIM if is_main else style.CARD))
            p.setPen(QtGui.QPen(QtGui.QColor(style.ACCENT if is_main else style.LINE), 1.0))
            p.drawRoundedRect(r, 2.5, 2.5)
            p.setPen(QtGui.QColor(style.ON_ACCENT if is_main else style.TEXT_DIM))
            if r.width() > 14 and r.height() > 12:
                p.drawText(r, QtCore.Qt.AlignmentFlag.AlignCenter, KIND_SHORT[kind])
        p.end()



# ==================================================================== 部件容器
def make_panel(title: str | None = None) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
    """统一的卡片式容器。"""
    frame = QtWidgets.QFrame()
    frame.setObjectName("Panel")
    lay = QtWidgets.QVBoxLayout(frame)
    lay.setContentsMargins(12, 10, 12, 12)
    lay.setSpacing(8)
    if title:
        lab = SectionLabel(title)
        lay.addWidget(lab)
    return frame, lay


class FoldCard(QtWidgets.QFrame):
    """可折叠的设置分组：标题行（细箭头 + 分组图标 + 组名 + 摘要 + 右侧插槽）+ 内容区。

    交互上的几个约定，都是为了解决"不知道里面是什么、点不中、分不清符号"：

    * **整行都能点**（不是只有那颗小三角），鼠标移上去整行高亮、光标变手形；
    * 箭头是**细线条**画在**左侧**，只作状态指示；整块面板的显隐用的是
      另一个"方框 + 实心条"的停靠图标 —— 两者形状完全不同，不会混；
    * **收起后标题行右侧留一行摘要**：不用展开就知道里面是什么值。

    左栏是普通 ``QVBoxLayout``（不是 splitter），所以收起只是把内容压到 0 高，
    不会像中间那些面板一样撞上"最小高度把面板顶回去"的问题。
    """

    # 折叠动画时长：短到不打断阅读、长到能看清"它是从这里收掉的"
    ANIM_MS = style.MOTION["fold"]

    # 展开状态变化时发出：主窗口用它同步图标轨道、把摘要写成最新值、记忆状态
    toggled = QtCore.Signal(bool)

    def __init__(self, title: str, parent=None, *, expanded: bool = True,
                 icon_name: str | None = None, summary: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("SettingGroup")
        outer = QtWidgets.QVBoxLayout(self)
        gap = 7 if style.compact else 11
        outer.setContentsMargins(9, gap, 9, gap)
        outer.setSpacing(4 if style.compact else 8)
        # A parent may still have the previous frame's height during a layout
        # pass. Keep surplus space below the fields, never above the header.
        outer.setAlignment(QtCore.Qt.AlignTop)

        self.header = QtWidgets.QWidget()
        self.header.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.header.installEventFilter(self)
        header = QtWidgets.QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)

        # 细箭头：形状 = 折叠状态；放下拉/右收，与"停靠图标"完全不同
        self.arrow = ToolButton()
        self.arrow.setObjectName("FoldArrow")
        self.arrow.setAutoRaise(True)
        self.arrow.setIconSize(QtCore.QSize(12, 12))
        self.arrow.setFixedSize(14, 14)
        self.arrow.clicked.connect(self.toggle)
        header.addWidget(self.arrow)

        # 分组图标：用户"每个设置项对应一个小图标"的要求
        self._icon_name = icon_name
        self.icon_label = QtWidgets.QLabel()
        self.icon_label.setFixedSize(16, 16)
        if icon_name:
            self.icon_label.setPixmap(icons.group(icon_name, 16, style.TEXT_DIM))
        else:
            self.icon_label.setVisible(False)
        header.addWidget(self.icon_label)

        self.title = SectionLabel(title)
        header.addWidget(self.title)
        header.addStretch(1)

        # 收起后才出现的摘要：这是"收起来也知道里面是什么"的关键
        self.summary = ElidedLabel(summary)
        self.summary.setObjectName("Value")
        self.summary.setVisible(False)
        # 右对齐：省略后的文字始终紧贴右边的按钮，不会飘在标题后面
        self.summary.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight
                                  | QtCore.Qt.AlignmentFlag.AlignVCenter)
        # 伸缩因子在 set_expanded 里与"弹簧"互相交换：摘要显示时由摘要吃掉多余空间
        # （于是它能按需省略），隐藏时由弹簧把右侧插槽推到底。两者都占着伸缩的话，
        # 摘要只能分到一半空间、文字会被挤成省略号。
        self._header_lay = header
        header.addWidget(self.summary)

        self.slot_lay = QtWidgets.QHBoxLayout()      # 标题行右侧的小控件插槽
        self.slot_lay.setContentsMargins(0, 0, 0, 0)
        self.slot_lay.setSpacing(6)
        header.addLayout(self.slot_lay)
        outer.addWidget(self.header)

        self._body = QtWidgets.QWidget()
        # 竖向策略必须是 Preferred（**不能**用 Ignored）：Qt 在算布局需求时，
        # 会把 Ignored 方向的需求直接当作 0，于是"卡片需要多高"这件事就整个失真 ——
        # 五组内容超过窗口时，排在后面的分组会被压成 0 高而滚动条又不出现，
        # 表现就是"点了展开却什么都没出来"。收起靠 setMaximumHeight(0) 就够，
        # 它会把这一项的有效需求一并压到 0（最大值优先于最小需求），不冲突。
        self._body.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                                 QtWidgets.QSizePolicy.Policy.Preferred)
        # 折叠动画只裁剪外壳，避免逐帧把内部输入框压扁后再撑开。
        clip = QtWidgets.QVBoxLayout(self._body)
        clip.setAlignment(QtCore.Qt.AlignTop)
        clip.setContentsMargins(0, 0, 0, 0)
        self._fields = QtWidgets.QWidget()
        clip.addWidget(self._fields, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        self.body = QtWidgets.QVBoxLayout(self._fields)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(8)
        outer.addWidget(self._body)

        self.body.setAlignment(QtCore.Qt.AlignTop)
        self.body.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
        self._batch = None
        self._anim = QtCore.QPropertyAnimation(self._body, b"maximumHeight", self)
        self._anim.setDuration(self.ANIM_MS)
        self._anim.setEasingCurve(style.ease_out())
        self._anim.finished.connect(self.end_anim)
        self._expanded = True
        self.set_expanded(expanded, animate=False)

    # ------------------------------------------------------------ 交互
    def eventFilter(self, obj, ev) -> bool:             # noqa: N802 （Qt 接口名）
        """整行可点：点在标题文字、图标或空白处都能收放。

        箭头与插槽里的小控件自己会接收点击，不会冒泡到这里，所以不会重复触发。
        """
        if obj is self.header:
            # A double-click is the second press. Only its release toggles.
            if ev.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
                return ev.button() == QtCore.Qt.LeftButton
            if ev.type() == QtCore.QEvent.Type.MouseButtonRelease \
                    and ev.button() == QtCore.Qt.MouseButton.LeftButton \
                    and self.header.rect().contains(ev.position().toPoint()):
                self.toggle()
                return True
        return super().eventFilter(obj, ev)

    def add_header_widget(self, widget: QtWidgets.QWidget) -> None:
        self.slot_lay.addWidget(widget)

    def set_summary(self, text: str) -> None:
        """收起后显示在标题行右侧的一行摘要（展开时自动隐藏）。"""
        self.summary.setText(text)


    def summary_text(self) -> str:
        """摘要的完整文本（不是被省略后的显示文本）。"""
        return self.summary.full_text()

    def is_expanded(self) -> bool:
        return self._expanded

    def in_motion(self) -> bool:
        return self._batch is not None or self._anim.state() == QtCore.QAbstractAnimation.Running

    def restyle(self) -> None:
        """换主题：标题行的小图标与折叠箭头重画一遍（两张图都是按当时颜色现画的）。"""
        if self._icon_name:
            self.icon_label.setPixmap(icons.group(self._icon_name, 16, style.TEXT_DIM))
        self.arrow.setIcon(QtGui.QIcon(icons.chevron(
            12, style.TEXT_DIM if self._expanded else style.TEXT_MUTE,
            down=self._expanded)))

    # ------------------------------------------------------------ 尺寸需求
    def minimumSizeHint(self) -> QtCore.QSize:          # noqa: N802 （Qt 接口名）
        """卡片**当前状态**下真正需要的尺寸（高度取"想要的高度"、宽度取"最小宽度"）。

        不显式给出会踩一个很隐蔽的坑：内容区为配合折叠动画，竖向尺寸策略一度被设成
        Ignored（于是它的最小高度算作 0）。五组设置的总高超过窗口时，父布局就会照
        "最小需求"把内容压扁 —— 排在后面的分组被压成 0 高，而滚动区又认为不需要滚动条，
        表现就是"点了展开却什么都没出来"。**高度**因此钉在"布局想要的尺寸"上。

        **宽度**则必须用"布局的最小宽度"（``minimumSize``）而不是"想要的宽度"：
        后者取的是各行的**首选**宽度，会把里层滚动区撑得比可视区还宽 ——
        于是侧边栏底下凭空多出一条横向滚动条（用户明确要求这条滚条不该存在）。
        宽度需求小一点没关系，布局会按可用空间分配。
        """
        layout = self.layout()
        if layout is None:                               # 构造期还没装好布局
            return QtCore.QSize(60, 30)
        want = layout.sizeHint()
        least = layout.minimumSize()
        # layout.sizeHint() excludes the QFrame border. The clipping widget
        # otherwise cuts off the last pixel of the segmented controls.
        m = self.contentsMargins()
        return QtCore.QSize(least.width() + m.left() + m.right(),
                            want.height() + m.top() + m.bottom())

    def sizeHint(self) -> QtCore.QSize:                 # noqa: N802 （Qt 接口名）
        return self.minimumSizeHint()

    def set_expanded(self, on: bool, animate: bool = True) -> None:
        """展开 / 收起内容区；``animate`` 时用最大高度插值推一下。

        **起点必须是"当前实际高度"**：展开态下 ``maximumHeight`` 一直被钉在
        ``QWIDGETSIZE_MAX``，若从那个值开始插值到 0，前 95% 的时长全在"从 1600 万
        降到一个没意义的大数"这段空转里，真正的收拢只发生在最后 1~2 帧 ——
        观感就是"点了没反应，然后突然全部收掉"。
        """
        start, target = self.begin_anim(on)
        if style.reduce_motion or not animate or start == target:
            self.set_anim_height(target)
            self.end_anim()
            return
        self._anim.stop()
        extent = max(1, self._fields.sizeHint().height())
        self._anim.setDuration(style.travel_ms(self.ANIM_MS, abs(target-start)/extent))
        self._anim.setStartValue(start)
        self._anim.setEndValue(target)
        self._anim.start()

    # ------------------------------------------------- 供主窗口统一进度驱动
    def begin_anim(self, on: bool, batch=None) -> tuple[int, int]:
        """摆好起始状态，返回这次动画的 ``(起点高度, 终点高度)``。

        供两种驱动共用：单张卡片自己跑 QPropertyAnimation，或者 ⇕ 用一个
        统一的进度一次性推所有卡片（后者每帧只触发布局一次，比五个动画各推
        一次顺得多）。
        """
        on = bool(on)
        self._anim.stop()
        # Two reversals can return to the same boolean state while an older
        # batch is still running. Only the latest owner may write this height.
        self._batch = batch
        self._expanded = on
        self.arrow.setIcon(QtGui.QIcon(icons.chevron(
            12, style.TEXT_DIM if on else style.TEXT_MUTE, down=on)))
        self.summary.setVisible(not on)
        # 交换弹簧与摘要的伸缩因子（布局下标：0 箭头 / 1 图标 / 2 标题 / 3 弹簧 /
        # 4 摘要 / 5 插槽）。展开时摘要藏着，由弹簧把右侧插槽推到底；
        # 收起时反过来，让摘要吃掉多余空间（于是它能按需省略）。
        self._header_lay.setStretch(3, 1 if on else 0)
        self._header_lay.setStretch(4, 0 if on else 1)
        height = self._fields.sizeHint().height()
        target = height if on else 0
        start = min(self._body.height(), self.anim_height) if self._body.isVisible() else 0
        self._body.setMaximumHeight(int(start))
        self.toggled.emit(on)
        return start, target

    def set_anim_height(self, value: float) -> None:
        """把内容区高度设到插值出的这一帧（批量折叠时由主窗口逐帧调用）。"""
        height = max(0, round(value))
        if height != self._body.maximumHeight():
            self._body.setMaximumHeight(height)

    def end_anim(self) -> None:
        """动画收尾：展开时放开上限（内容要能跟着布局长），收起时钉在 0。"""
        self._batch = None
        self._body.setMaximumHeight(16777215 if self._expanded else 0)

    @property
    def anim_height(self) -> int:
        return self._body.maximumHeight()

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)


# ==================================================================== 拖动辅助
class SplitDefaultsDialog(QtWidgets.QWidget):
    """四种面板组合的默认摆法；整块缩略图可点选。"""

    def __init__(self, groups, parent=None, *, show_3d=False, four_layout="last"):
        super().__init__(parent)
        self.setMinimumWidth(612)
        self._groups = list(groups or [])
        self._selected = {
            g["id"]: (g["selected"]["key"], tuple(g["selected"]["order"]))
            for g in self._groups
        }
        self._thumbs: list[tuple[str, str, tuple, LayoutThumb]] = []
        self._restored = False

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        hint = QtWidgets.QLabel("重新导入或复位布局时生效。当前面板仍可自由拖动。")
        hint.setObjectName("Hint")
        root.addWidget(hint)
        self.show_3d = MarkedCheckBox("打开三维数据文件时显示三维视图")
        self.show_3d.setChecked(show_3d)
        self.show_3d.toggled.connect(self._mark_changed)
        root.addWidget(self.show_3d)
        # Show only the relevant layouts so all settings fit on small displays.
        self.combinations = WheelSafeComboBox()
        self.pages = QtWidgets.QStackedWidget()
        line = QtWidgets.QHBoxLayout()
        line.addWidget(QtWidgets.QLabel("面板组合"))
        line.addWidget(self.combinations)
        line.addStretch()
        line.addWidget(QtWidgets.QLabel("四图默认排列"))
        self.four_layout = WheelSafeComboBox()
        self.four_layout.setAccessibleName("四图默认排列")
        self.four_layout.addItem("沿用上次排列", "last")
        self.four_layout.addItem("2 × 2 四宫格", "2x2")
        self.four_layout.addItem("1 × 4 横向并排", "1x4")
        self.four_layout.setCurrentIndex(max(0, self.four_layout.findData(four_layout)))
        self.four_layout.setToolTip("载入四幅剖面或复位布局时使用。恢复工作区时保留其中的排列。")
        self.four_layout.currentIndexChanged.connect(self._mark_changed)
        line.addWidget(self.four_layout)
        root.addLayout(line)
        root.addWidget(self.pages)
        for group in self._groups:
            self.combinations.addItem(group["title"], group["id"])
            page = QtWidgets.QWidget()
            grid = QtWidgets.QHBoxLayout(page)
            grid.setContentsMargins(0, 8, 0, 8)
            grid.setSpacing(16)
            self.pages.addWidget(page)
            for opt in group["options"]:
                col = QtWidgets.QVBoxLayout()
                col.setSpacing(4)
                thumb = LayoutThumb(opt["key"], opt["label"])
                thumb.clicked.connect(
                    lambda checked=False, gid=group["id"], k=opt["key"], o=opt["order"]:
                    self._choose(gid, k, o))
                col.addWidget(thumb)
                self._thumbs.append((group["id"], opt["key"], tuple(opt["order"]), thumb))
                lab = QtWidgets.QLabel(opt["label"])
                lab.setObjectName("Hint")
                lab.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                col.addWidget(lab)
                grid.addLayout(col)
            grid.addStretch()
        self.combinations.currentIndexChanged.connect(self.pages.setCurrentIndex)
        self.combinations.setCurrentIndex(0 if show_3d or len(self._groups) < 2 else 1)
        root.addStretch()
        self._refresh()

        brow = QtWidgets.QHBoxLayout()
        brow.setContentsMargins(0, 4, 0, 0)
        brow.setSpacing(8)
        btn_restore = QtWidgets.QPushButton("恢复内置默认布局")
        btn_restore.setObjectName("Ghost")
        btn_restore.clicked.connect(self._restore_builtin)
        brow.addWidget(btn_restore)
        brow.addStretch(1)
        root.addLayout(brow)

    def _choose(self, gid: str, key: str, order) -> None:
        self._selected[gid] = (key, tuple(order))
        self._restored = False
        self._refresh()

    def _refresh(self) -> None:
        for gid, key, order, thumb in self._thumbs:
            chosen = self._selected.get(gid)
            on = (chosen is not None and chosen[0] == key
                  and tuple(chosen[1]) == tuple(order))
            thumb.set_spec(order, active=on)

    def _mark_changed(self) -> None:
        self._restored = False

    def _restore_builtin(self) -> None:
        self.show_3d.setChecked(False)
        self.four_layout.setCurrentIndex(0)
        for group in self._groups:
            builtin = group.get("builtin")
            if builtin:
                self._selected[group["id"]] = (
                    builtin["key"], tuple(builtin["order"]))
        self._restored = True
        self._refresh()

    def choices(self) -> dict:
        return dict(self._selected)

    def restored(self) -> bool:
        return bool(self._restored)


# ==================================================================== 导入意图
class ImportIntentDialog(QtWidgets.QDialog):
    """导入时选择对比、替换或在新窗口打开，取消时保持当前数据。"""

    def __init__(self, file_name: str, shape_text: str, current_text: str,
                 *, allow_compare: bool, compare_blocked: bool = False,
                 dup_warning: str = "", compare_note: str = "",
                 refuse_reason: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("导入数据")
        self.setModal(True)
        self.setMinimumWidth(430)
        self.choice: str | None = None

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        head = QtWidgets.QLabel(f"要导入　{file_name}")
        head.setObjectName("Title")
        head.setWordWrap(True)
        root.addWidget(head)

        info = QtWidgets.QLabel(
            f"这份数据：{shape_text}\n"
            f"当前数据：{current_text}")
        info.setObjectName("Hint")
        info.setWordWrap(True)
        root.addWidget(info)

        if compare_blocked:
            blocked = QtWidgets.QLabel("当前窗口已满，可在新窗口打开，或替换当前数据。")
            blocked.setObjectName("Hint")
            blocked.setWordWrap(True)
            root.addWidget(blocked)
        elif dup_warning:
            warn = QtWidgets.QLabel(dup_warning)
            warn.setObjectName("Hint")
            warn.setWordWrap(True)
            root.addWidget(warn)
        elif allow_compare:
            ask = QtWidgets.QLabel("选择这份数据的打开方式。")
            ask.setObjectName("Hint")
            ask.setWordWrap(True)
            root.addWidget(ask)
            if compare_note:
                # 判定结果先摆出来：能并排哪几个面、还是只能叠波形 ——
                # 用户不用点完"对比"再自己发现"剖面区只有一块"。
                note = QtWidgets.QLabel(f"对比后可看：{compare_note}")
                note.setObjectName("Hint")
                note.setWordWrap(True)
                root.addWidget(note)
        else:
            text = (f"无法对比：{refuse_reason}\n可在新窗口打开或替换当前数据。" if refuse_reason
                    else "形状与当前数据不同，可在新窗口打开或替换当前数据。")
            ask = QtWidgets.QLabel(text)
            ask.setObjectName("Hint")
            ask.setWordWrap(True)
            root.addWidget(ask)

        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        foot.setSpacing(8)
        foot.addStretch(1)

        cancel = QtWidgets.QPushButton("取消")
        cancel.setObjectName("Ghost")
        cancel.clicked.connect(self.reject)

        separate = QtWidgets.QPushButton("新窗口打开")
        separate.clicked.connect(lambda: self._pick("new"))
        replace = QtWidgets.QPushButton("替换当前激活的一份" if compare_blocked else "替换")
        replace.setAutoDefault(False)
        replace.clicked.connect(lambda: self._pick("replace"))
        if allow_compare and not compare_blocked:
            foot.insertWidget(0, separate)
            primary = QtWidgets.QPushButton("对比")
            primary.clicked.connect(lambda: self._pick("compare"))
        else:
            primary = separate
        # Enter should never discard a loaded dataset.
        primary.setObjectName("Primary")
        primary.setDefault(True)
        primary.setFocus()
        for button in (cancel, replace, primary):
            foot.addWidget(button)
        root.addLayout(foot)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()

