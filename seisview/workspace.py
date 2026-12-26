"""右侧工作区容器与内容面板标题行。"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style
from .widgets import SectionLabel


class WorkspaceStatus(QtWidgets.QLabel):
    """Keep brief results readable while playback updates the coordinates."""

    def __init__(self):
        super().__init__("就绪")
        self.setTextFormat(QtCore.Qt.PlainText)
        self._context = ("就绪", "")
        self._expiry = QtCore.QTimer(self, singleShot=True)
        self._expiry.timeout.connect(self._restore)

    def setText(self, text):
        self._expiry.stop()
        super().setText(text)
        self.setToolTip("")

    def set_context(self, text, tip=""):
        self._context = (text, tip)
        if not self._expiry.isActive():
            self._restore()

    def _restore(self):
        text, tip = self._context
        super().setText(text)
        self.setToolTip(tip)

    def notify(self, message, duration=3500):
        self.setText(message)
        self.setToolTip(message)
        self._expiry.start(duration)

    def paintEvent(self, event):
        if self._expiry.isActive():
            rect = self.contentsRect()
            shown = self.fontMetrics().elidedText(self.text(), QtCore.Qt.ElideMiddle, rect.width())
            with QtGui.QPainter(self) as painter:
                painter.setPen(QtGui.QColor(style.ACCENT))
                painter.drawText(rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, shown)
            return
        super().paintEvent(event)


class ResizePreview(QtWidgets.QWidget):
    """A temporary preview for sidebar motion, never retained during playback."""

    @classmethod
    def attach(cls, host, animation):
        area = host.work_host
        # Live GL surfaces must keep their own compositor and framebuffer.
        if (area.isVisible() and area.layout().isEnabled() and animation.duration()
                and not host._timer.isActive() and not host._content_shown.get("right")):
            cls(area, animation)

    def __init__(self, area, animation):
        super().__init__(area)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.frame = area.grab()
        area.layout().setEnabled(False)
        area.installEventFilter(self)
        self.setGeometry(area.rect())
        self.show()
        animation.stateChanged.connect(self._state)

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            painter.drawPixmap(self.rect(), self.frame)

    def eventFilter(self, area, event):
        if event.type() == QtCore.QEvent.Resize:
            self.setGeometry(area.rect())
        return False

    def _state(self, state, previous):
        # Stopped also covers reversal, clearing data and replacing the splitter.
        if state == QtCore.QAbstractAnimation.Stopped:
            area = self.parentWidget()
            area.removeEventFilter(self)
            area.layout().setEnabled(True)
            area.layout().invalidate()
            area.layout().activate()
            self.hide()
            self.deleteLater()


class Workspace(QtWidgets.QWidget):
    """右侧工作区容器：把悬浮胶囊摆到自己的右上角，。

    胶囊和预览都不进布局（是本控件的子控件 + raise_），所以不占高度、也不跟着
    面板收放移动；工作区因此比原来"顶部一整行按钮"多出约 40px 给画面。
    """

    MARGIN = 8
    def __init__(self, parent=None):
        super().__init__(parent)
        self.capsule: QtWidgets.QWidget | None = None

    def resizeEvent(self, ev) -> None:                  # noqa: N802 （Qt 接口名）
        super().resizeEvent(ev)
        self.place_capsule()

    def place_capsule(self) -> None:
        if self.capsule is None:
            return
        self.capsule.adjustSize()
        self.capsule.move(max(0, self.width() - self.capsule.width() - self.MARGIN),
                          self.MARGIN)
        self.capsule.raise_()


def pane_header(text: str, handle: bool = True):
    """内容面板的标题行：抓手 + 标题，返回 (控件, 水平布局, 标题标签)。

    与设置分组不同，这里的标题行**只有拖动一个手势**（调整布局或换序），
    没有折叠三角 —— 面板的种类级显隐统一交给右上角的胶囊。这也是为了避免
    再出现"两种三角长得一样、点下去收掉的东西不一样"的老问题。

    剖面区域的**组标题**也带抓手：拖动它移动的是整个剖面区域（含对比时的所有
    剖面面板）；组内单幅剖面的换序另用一个 ``⇄`` 小抓手，两者形状不同，不混淆。
    """
    header = QtWidgets.QWidget()
    header.setMouseTracking(True)
    h = QtWidgets.QHBoxLayout(header)
    h.setContentsMargins(2, 0, 2, 0)
    h.setSpacing(6)
    if handle:
        grab_label = QtWidgets.QLabel()
        grab_label.setObjectName("GrabHandle")      # 换主题时按这个名字统一重画
        grab_label.setFixedSize(14, 14)
        grab_label.setPixmap(icons.grab(14, style.TEXT_MUTE))
        h.addWidget(grab_label)
    label = SectionLabel(text)
    h.addWidget(label)
    h.addStretch(1)
    return header, h, label


def _hdivider() -> QtWidgets.QFrame:
    """面板里的分组横线：把"同一件事"的设置与别的设置隔开。

    颜色是行内样式（不走全局 QSS），所以换主题时要靠 ``HDivider`` 这个名字
    统一重刷，见 :meth:`MainWindow._refresh_theme_widgets`。
    """
    line = QtWidgets.QFrame()
    line.setObjectName("HDivider")
    line.setFrameShape(QtWidgets.QFrame.Shape.HLine)
    line.setStyleSheet(f"color: {style.LINE}; background: {style.LINE}; max-height: 1px;")
    return line


