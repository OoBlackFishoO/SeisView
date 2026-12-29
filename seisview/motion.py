"""Short, interruptible transitions. No opacity effects on live plots or GL."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import style

Qt = QtCore.Qt


class ButtonFeedback:
    """Blend the native QSS states locally, without repolishing the window."""

    _hover = None
    _release = None

    def _roll(self, hovered):
        if style.reduce_motion or not self.isEnabled():
            return
        if self._hover is None:
            self._hover = QtCore.QVariantAnimation(self)
            self._hover.setStartValue(0.)
            self._hover.setEndValue(1.)
            self._hover.setDuration(style.MOTION["fast"])
            self._hover.setEasingCurve(QtCore.QEasingCurve.InOutSine)
            self._hover.valueChanged.connect(self.update)
        self._hover.setDirection(QtCore.QAbstractAnimation.Forward if hovered
                                 else QtCore.QAbstractAnimation.Backward)
        self._hover.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._roll(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._roll(False)

    def mousePressEvent(self, event):
        if self._release:
            self._release.stop()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if (self.isDown() and event.button() == Qt.LeftButton and self.hitButton(event.position().toPoint())
                and not style.reduce_motion):
            if self._release is None:
                self._release = QtCore.QVariantAnimation(self)
                self._release.setStartValue(1.)
                self._release.setEndValue(0.)
                self._release.setDuration(style.MOTION["press"])
                self._release.valueChanged.connect(self.update)
            self._release.start()
        super().mouseReleaseEvent(event)

    def hideEvent(self, event):
        for anim in (self._hover, self._release):
            if anim:
                anim.stop()
                anim.setCurrentTime(0)
        super().hideEvent(event)

    def paintEvent(self, event):
        running = QtCore.QAbstractAnimation.Running
        hover = self._hover and self._hover.state() == running
        pulse = self._release and self._release.state() == running
        if style.reduce_motion or self.isDown() or not self.isEnabled() or not (hover or pulse):
            return super().paintEvent(event)
        with QtWidgets.QStylePainter(self) as p:
            s = QtWidgets.QStyle
            if isinstance(self, QtWidgets.QToolButton):
                option = QtWidgets.QStyleOptionToolButton()
                draw, control = p.drawComplexControl, s.CC_ToolButton
            else:
                option = QtWidgets.QStyleOptionButton()
                draw, control = p.drawControl, s.CE_PushButton
            self.initStyleOption(option)
            if hover:
                option.state &= ~s.State_MouseOver
                draw(control, option)
                option.state |= s.State_MouseOver
                p.setOpacity(self._hover.currentValue())
            draw(control, option)
            if pulse:
                p.setRenderHint(QtGui.QPainter.Antialiasing)
                p.setOpacity(.12 * self._release.currentValue())
                p.setPen(Qt.NoPen)
                p.setBrush(QtGui.QColor(style.TEXT))
                p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 4, 4)


class ToolButton(ButtonFeedback, QtWidgets.QToolButton):
    pass


class Menu(QtWidgets.QMenu):
    """Keep native placement, hit testing and keyboard navigation from frame one."""

    def showEvent(self, event):
        super().showEvent(event)
        if not style.reduce_motion:
            # A translucent native popup can disrupt mouse tracking on Windows.
            tint = QtGui.QColor(style.CARD)
            tint.setAlpha(95)
            frame = QtGui.QPixmap(1, 1)
            frame.fill(tint)
            Reveal.start(self, frame, duration=style.MOTION["menu"])


class Reveal(QtWidgets.QWidget):
    """Fade a single outgoing frame over the new live content. Never queue fades."""

    @staticmethod
    def capture(area):
        if (style.reduce_motion or not area.isVisible() or area.window().isMinimized()
                or area.width()*area.height()*area.devicePixelRatioF()**2 > 8_500_000):
            return None
        return area.grab()

    @classmethod
    def start(cls, area, frame, *, center=False, duration=None):
        if frame is None or frame.isNull() or style.reduce_motion or not area.isVisible():
            return
        cls.cancel(area)
        return cls(area, frame, center, duration or style.MOTION["page"])

    @classmethod
    def cancel(cls, area):
        layer = getattr(area, "_reveal", None)
        if layer is not None:
            layer.dismiss()

    def __init__(self, area, frame, center, duration):
        # A direct child of a splitter would become an extra pane.
        super().__init__(area.parentWidget() if isinstance(area, QtWidgets.QSplitter) else area)
        self.area = area
        area._reveal = self
        self.center = center
        if center:
            # Fill the transparent welcome column once, including its spacers.
            opaque = QtGui.QPixmap(frame.size())
            opaque.setDevicePixelRatio(frame.devicePixelRatio())
            opaque.fill(QtGui.QColor(style.PANEL))
            with QtGui.QPainter(opaque) as painter:
                painter.drawPixmap(0, 0, frame)
            frame = opaque
        self.frame = frame
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.anim = QtCore.QVariantAnimation(self)
        self.anim.setDuration(duration)
        self.anim.setStartValue(.96)
        self.anim.setEndValue(0.)
        self.anim.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        self.anim.valueChanged.connect(self.update)
        self.anim.finished.connect(self.dismiss)
        area.installEventFilter(self)
        for view in area.findChildren(QtWidgets.QAbstractScrollArea):
            view.viewport().installEventFilter(self)
        self._place()
        self.show()
        self.raise_()
        self.anim.start()

    def _place(self):
        self.setGeometry(self.area.rect() if self.parentWidget() is self.area else self.area.geometry())

    def eventFilter(self, obj, event):
        e = QtCore.QEvent
        if obj is self.area and event.type() in (e.Move, e.Resize):
            self._place()
        elif (obj is self.area and event.type() == e.Hide) or event.type() in (e.MouseButtonPress, e.Wheel):
            self.dismiss()
        return False

    def dismiss(self):
        if self.area._reveal is self:
            self.area._reveal = None
            self.area.removeEventFilter(self)
            self.anim.stop()
            self.hide()
            self.deleteLater()

    def paintEvent(self, event):
        with QtGui.QPainter(self) as p:
            p.setOpacity(self.anim.currentValue())
            if self.center:
                size = self.frame.deviceIndependentSize().toSize()
                box = QtCore.QRect(QtCore.QPoint(), size)
                box.moveCenter(self.rect().center())
                p.setClipRegion(QtGui.QRegion(self.rect()).subtracted(QtGui.QRegion(box)))
                p.fillRect(self.rect(), QtGui.QColor(style.PANEL))
                p.setClipping(False)
                p.drawPixmap(box.topLeft(), self.frame)
            else:
                p.drawPixmap(self.rect(), self.frame)
