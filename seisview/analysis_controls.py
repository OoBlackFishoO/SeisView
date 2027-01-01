"""Shared controls for the non-modal analysis workspace."""

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style
from .widgets import ActionButton, AnalysisComboBox

Qt = QtCore.Qt
ROW_HEIGHT = 32


class TransformTabs(QtWidgets.QFrame):
    """Keep actions in the same positions on Radon and full-section pages."""
    curves = ("linear", "parabolic", "hyperbolic")
    pages = ("shearlet", "velocity")

    def __init__(self, inspector, *, processing=False):
        from .analysis_dialog import button, segments
        from .tool_catalog import TOOLS_BY_KEY
        super().__init__()
        self.inspector = inspector
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.items = {}

        def action(key, title):
            item = button(title, "AnalysisTab")
            item.setCursor(Qt.PointingHandCursor)
            item.clicked.connect(lambda: inspector.navigate_to(key))
            row.addWidget(item)
            return item

        active = self.pages if processing else self.curves
        for keys, start in ((self.curves, 0), (self.pages, 1)):
            titles = [TOOLS_BY_KEY[k].title.removesuffix(" Radon") for k in keys]
            if keys == active:
                self.group = segments(row, titles, start=start)
                self.items.update(zip(keys, self.group.buttons()))
            else:
                self.items.update((k, action(k, title)) for k, title in zip(keys, titles))
        self.items["migration"] = action("migration", TOOLS_BY_KEY["migration"].title)
        for key in self.curves:
            self.items[key].setAccessibleName(TOOLS_BY_KEY[key].title)
            self.items[key].setToolTip(TOOLS_BY_KEY[key].hint)

    def sync(self):
        from .tool_catalog import TOOLS_BY_KEY, unavailable
        for key in (*self.pages, "migration"):
            tool = TOOLS_BY_KEY[key]
            reason = unavailable(tool, self.inspector.host, inspector=self.inspector)
            item = self.items[key]
            item.setEnabled(not reason)
            suffix = "（在独立窗口打开）" if key == "migration" else ""
            item.setToolTip(reason or tool.hint+suffix)


def swap_button(description, callback):
    swap = ActionButton()
    swap.setObjectName("Ghost")
    swap.setProperty("swapIcon", True)
    swap.setAccessibleName(description)
    swap.setToolTip(description)
    swap.setIcon(QtGui.QIcon(icons.swap(17, style.TEXT)))
    swap.setFixedSize(32, 30)
    swap.setAutoDefault(False)
    swap.setCursor(Qt.PointingHandCursor)
    swap.clicked.connect(callback)
    return swap


class SourcePicker(AnalysisComboBox):
    """Preserve both the dataset number and filename suffix at narrow widths."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(5)

    def restyle(self):
        with QtCore.QSignalBlocker(self):
            for row in range(self.count()):
                slot = self.itemData(row)
                self.setItemIcon(row, style.source_icon(row if slot is None else slot))

    def initStyleOption(self, option):
        super().initStyleOption(option)
        if not option.currentText:
            return
        style_api = QtWidgets.QStyle
        area = self.style().subControlRect(style_api.CC_ComboBox, option, style_api.SC_ComboBoxEditField, self)
        width = area.width()-option.iconSize.width()-10
        number, _, filename = option.currentText.partition(" · ")
        if filename:
            prefix = number + " · "
            fm = self.fontMetrics()
            room = width-fm.horizontalAdvance(prefix)
            option.currentText = (prefix + fm.elidedText(filename, Qt.ElideMiddle, room)
                                  if room >= fm.horizontalAdvance("a…b") else number)


class Inspector(QtWidgets.QFrame):
    """A keyboard-accessible popup. Its contents never affect the plot layout."""

    def __init__(self, anchor, title):
        super().__init__(anchor, Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("AnalysisInspector")
        self.setAccessibleName(title)
        self.anchor = anchor
        anchor.setIcon(QtGui.QIcon(icons.chevron(13, style.TEXT_DIM)))
        anchor.setIconSize(QtCore.QSize(13, 13))
        anchor.setLayoutDirection(Qt.RightToLeft)
        anchor.setCursor(Qt.PointingHandCursor)
        self.setLayoutDirection(Qt.LeftToRight)
        self.form = QtWidgets.QGridLayout(self)
        self.form.setContentsMargins(14, 12, 14, 12)
        self.form.setHorizontalSpacing(8)
        self.form.setVerticalSpacing(8)
        caption = QtWidgets.QLabel(title)
        caption.setObjectName("SourceName")
        self.form.addWidget(caption, 0, 0, 1, -1)
        anchor.clicked.connect(self.open)

    def open(self):
        self.ensurePolished()
        self.adjustSize()
        rect = self.anchor.screen().availableGeometry().adjusted(4, 4, -4, -4)
        at = self.anchor.mapToGlobal(QtCore.QPoint(0, 0))
        x = at.x() + self.anchor.width() - self.width()
        y = at.y() + self.anchor.height() + 5
        if y + self.height() > rect.bottom():
            y = at.y() - self.height() - 5
        self.move(max(rect.left(), min(x, rect.right()-self.width())), max(rect.top(), y))
        self.show()
        first = next((w for w in self.findChildren(QtWidgets.QAbstractSpinBox)
                      if w.isVisible() and w.isEnabled()), None)
        if first:
            first.setFocus(Qt.PopupFocusReason)
            first.selectAll()

    def mousePressEvent(self, event):
        if not self.rect().contains(event.pos()):
            # Clicking the anchor again should dismiss, not immediately reopen.
            self.setAttribute(Qt.WA_NoMouseReplay)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Escape, Qt.Key_Enter, Qt.Key_Return):
            self.close()
        else:
            super().keyPressEvent(event)


class RangeButton(ActionButton):
    """Keep the selection visible even while its precise index editor is closed."""

    def __init__(self, dialog):
        super().__init__()
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("RangeButton")
        self.setAccessibleName("编辑选区范围")
        self.setFixedWidth(138)
        self.editor = Inspector(self, "选区范围")
        form = self.editor.form
        for i, label in enumerate((dialog.xname, dialog.yname)):
            start, end = dialog.bounds[i*2:i*2+2]
            dash = dialog.xdash if i == 0 else QtWidgets.QLabel("–")
            for col, widget in enumerate((label, start, dash, end)):
                form.addWidget(widget, i+1, col)
        self.note = QtWidgets.QLabel()
        self.note.setObjectName("Hint")
        form.addWidget(self.note, 3, 0, 1, 4)
        done = ActionButton("完成")
        done.setObjectName("Ghost")
        done.setAutoDefault(False)
        done.clicked.connect(self.editor.close)
        form.addWidget(done, 4, 0, 1, 4, Qt.AlignRight)

    def configure(self, d, *, measure, difference, paired, bands):
        active = not measure and not difference
        self.setVisible(active)
        d.select.setVisible(active)
        d.instructions.setVisible(measure)
        d.reset.setVisible(not difference)
        d.reset.setText("清除测点" if measure else "")
        if measure or difference or style.reduce_motion:
            d.reset_sweep.stop()
        if measure or difference:
            d.reset.setIcon(QtGui.QIcon())
        else:
            d.reset_sweep.refresh()
        d.reset.setIconSize(QtCore.QSize(17, 17))
        d.reset.setFixedWidth(d.reset.fontMetrics().horizontalAdvance("清除测点")+22 if measure else 38)
        d.reset.setAccessibleName("清除测点" if measure else "全范围")
        d.reset.setToolTip("清除测点" if measure else "恢复全范围")
        location = "A 或 B" if paired else "任一子图" if bands else "左图"
        d.select.setToolTip(f"在{location}上拖动建立选区，松开后退出框选。")

    def update_range(self, d, limited, hint):
        a, b, c, e = d.box
        if d.single:
            a = d.trace
        x = "炮" if d.mode == "recv" else "道"
        y = "炮" if d.mode == "time" else "采样"
        prefix = "" if d.section.wave else (f"{x} {a}" if d.single else f"{x} {a}–{b}")
        detail = " · ".join(s for s in (prefix, f"{y} {c}–{e}") if s)
        if d.single:
            text = f"{e-c+1} 点" if d.section.wave and limited else prefix or "范围"
            if prefix and limited:
                text += f" · {e-c+1} 点"
        elif limited:
            text = f"{b-a+1} {x} × {e-c+1} {'炮' if d.mode == 'time' else '点'}"
        else:
            text = "范围"
        if self.fontMetrics().horizontalAdvance(text) > self.width()-40:
            text = f"{b-a+1}×{e-c+1}" if not d.single else prefix or text
        self.setText(self.fontMetrics().elidedText(text, Qt.ElideMiddle, self.width()-38))
        self.setToolTip(f"{detail}\n{hint}\n点击输入索引，↑ ↓ 微调，Enter 生效")
        self.note.setText(hint)
        self.setAccessibleDescription(detail)
