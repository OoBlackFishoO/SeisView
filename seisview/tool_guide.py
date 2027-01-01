"""Small offline guides shared by tool search and standalone section dialogs."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style
from .guide_text import guide_for
from .motion import Reveal
from .tool_catalog import TOOLS_BY_KEY
from .widgets import ActionButton

Qt = QtCore.Qt


class ToolGuide(QtWidgets.QFrame):
    """Show the selected tool without navigating or changing the user's data."""

    def __init__(self):
        super().__init__()
        self.setObjectName("ToolGuide")
        self.key = None
        self.lines = []
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setHorizontalSpacing(13)
        layout.setVerticalSpacing(6)
        for i, text in enumerate(("准备", "操作", "提示")):
            label = QtWidgets.QLabel(text)
            label.setObjectName("GuideStep")
            label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            detail = QtWidgets.QLabel()
            detail.setObjectName("GuideNote")
            detail.setTextFormat(Qt.PlainText)
            detail.setWordWrap(True)
            detail.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            label.setBuddy(detail)
            layout.addWidget(label, i, 0)
            layout.addWidget(detail, i, 1)
            self.lines.append(detail)
        layout.setColumnStretch(1, 1)

    def describe(self, key, width):
        self.key = key
        self.setAccessibleName(TOOLS_BY_KEY[key].title + "操作指南")
        for line, text in zip(self.lines, guide_for(key)):
            line.setText(text)
        self.ensurePolished()
        self.layout().invalidate()
        self.setFixedHeight(self.layout().totalHeightForWidth(width))


class GuideButton(ActionButton):
    """Direct access from a section tool, including while setting its geometry."""

    def __init__(self, owner, key):
        super().__init__("指南  F1")
        self.owner, self.key = owner, key
        self.popup = None
        self.setObjectName("Ghost")
        self.setAccessibleName("查看" + TOOLS_BY_KEY[key].title + "指南")
        self.setToolTip(self.accessibleName() + "  ·  F1")
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        self.clicked.connect(self.open)
        if not getattr(owner, "embedded", False):
            QtGui.QShortcut(QtGui.QKeySequence("F1"), owner, self.open)

    def _build(self):
        self.popup = frame = QtWidgets.QFrame(self.owner, Qt.Popup | Qt.FramelessWindowHint)
        frame.setObjectName("ToolFinder")
        frame.setAccessibleName(self.accessibleName())
        frame.setAttribute(Qt.WA_NoMouseReplay)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(5, 0, 3, 0)
        head.setSpacing(10)
        self.icon = QtWidgets.QLabel()
        head.addWidget(self.icon)
        title = QtWidgets.QLabel(TOOLS_BY_KEY[self.key].title)
        title.setObjectName("Title")
        head.addWidget(title, 1)
        close = ActionButton("Esc")
        close.setObjectName("FinderClose")
        close.setAccessibleName("关闭指南")
        close.setAutoDefault(False)
        close.clicked.connect(frame.close)
        head.addWidget(close)
        layout.addLayout(head)
        self.guide = ToolGuide()
        layout.addWidget(self.guide)
        for key in ("Esc", "F1"):
            QtGui.QShortcut(QtGui.QKeySequence(key), frame, frame.close)

    def open(self):
        if self.popup is None:
            self._build()
        frame = self.popup
        if frame.isVisible():
            frame.close()
            return
        bounds = self.owner.screen().availableGeometry().adjusted(8, 8, -8, -8)
        width = min(610, bounds.width(), self.owner.width()-32)
        self.icon.setPixmap(icons.tool(self.key, 19, style.ACCENT))
        frame.ensurePolished()
        self.guide.describe(self.key, width-20-2*frame.frameWidth())
        frame.layout().activate()
        frame.resize(width, frame.layout().sizeHint().height())
        at = self.mapToGlobal(QtCore.QPoint(self.width()-width, self.height()+7))
        frame.move(max(bounds.left(), min(at.x(), bounds.right()-width+1)),
                   max(bounds.top(), min(at.y(), bounds.bottom()-frame.height()+1)))
        frame.show()
        Reveal.tint(frame, style.PANEL, .45, style.MOTION["menu"])
