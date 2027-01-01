"""Short, interruptible transitions. No opacity effects on live plots or GL."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style

Qt = QtCore.Qt


def roll(animation, active, *, instant=False):
    """Reverse in place. Qt restarts a stopped backward animation at its end."""
    target = animation.duration() if active else 0
    if instant or style.reduce_motion or animation.currentTime() == target:
        animation.stop()
        animation.setCurrentTime(target)
        return
    animation.setDirection(QtCore.QAbstractAnimation.Forward if active
                           else QtCore.QAbstractAnimation.Backward)
    if animation.state() != QtCore.QAbstractAnimation.Running:
        animation.start()


class ResetSweep(QtCore.QVariantAnimation):
    """One turn for a reset action. The caller owns the button's enabled state."""

    def __init__(self, button, size):
        super().__init__(button)
        self.size = size
        self.setStartValue(70.)
        self.setEndValue(430.)
        self.setDuration(style.MOTION["sweep"])
        self.setEasingCurve(style.ease_out())
        self.valueChanged.connect(self.refresh)
        self.finished.connect(self.refresh)

    def refresh(self):
        spinning = self.state() == QtCore.QAbstractAnimation.Running
        angle = self.currentValue() if spinning else 70.
        pix = icons.reset_view(self.size, style.ACCENT if spinning else style.TEXT_DIM, angle)
        icon = QtGui.QIcon(pix)
        if spinning:
            # Reset usually disables itself immediately. Keep the feedback legible.
            icon.addPixmap(pix, QtGui.QIcon.Disabled)
        self.parent().setIcon(icon)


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
        roll(self._hover, hovered)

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


class _PaneHandle(QtWidgets.QSplitterHandle):
    """A short grip within the existing hit area, including at fractional DPI."""

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.tint = QtCore.QVariantAnimation(self)
        self.tint.setStartValue(0.)
        self.tint.setEndValue(1.)
        self.tint.setDuration(style.MOTION["fast"])
        self.tint.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        self.tint.valueChanged.connect(self.update)

    def enterEvent(self, event):
        super().enterEvent(event)
        roll(self.tint, True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        roll(self.tint, False)

    def hideEvent(self, event):
        roll(self.tint, False, instant=True)
        super().hideEvent(event)

    def paintEvent(self, event):
        split = self.splitter()
        at = split.indexOf(self)
        sizes = split.sizes()
        with QtGui.QPainter(self) as painter:
            painter.fillRect(self.rect(), QtGui.QColor(style.BG))
            # The layout engine parks unused panes at zero, leaving their
            # handles visible. Avoid a row of false grips at the window edge.
            if not 0 < at < len(sizes) or not sizes[at] or not any(sizes[:at]):
                return
            level = self.tint.currentValue()
            upright = self.orientation() == Qt.Horizontal
            length = self.height() if upright else self.width()
            if length < 16:
                return
            size = min(length-8, 30 + 22*level)
            bar = QtCore.QRectF(0, 0, 2, size) if upright else QtCore.QRectF(0, 0, size, 2)
            bar.moveCenter(QtCore.QRectF(self.rect()).center())
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor(style.LINE_HI))
            painter.drawRoundedRect(bar, 1, 1)
            if level:
                painter.setOpacity(level)
                painter.setBrush(QtGui.QColor(style.ACCENT))
                painter.drawRoundedRect(bar, 1, 1)


class PaneSplitter(QtWidgets.QSplitter):
    def createHandle(self):
        return _PaneHandle(self.orientation(), self)


class TabMarker(QtWidgets.QWidget):
    """One moving selection per tab group, without changing button geometry."""
    current = None

    def __init__(self, group, *, pill=False):
        parent = group.buttons()[0].parentWidget()
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.pill = pill
        self.hide()
        self.travel = QtCore.QVariantAnimation(self)
        self.travel.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self.travel.setDuration(style.MOTION["fold"])
        self.travel.valueChanged.connect(self.setGeometry)
        for btn in group.buttons():
            btn.installEventFilter(self)
        group.buttonToggled.connect(self._select)
        if group.checkedButton() is not None:
            self._select(group.checkedButton(), True)

    def _target(self):
        rect = self.current.geometry()
        if not self.pill:
            rect.adjust(3, rect.height()-2, -3, 0)
        return rect

    def _select(self, button, checked):
        if not checked:
            return
        self.travel.stop()
        self.current = button
        if not button.isVisible():
            self.hide()
        elif style.reduce_motion or not self.isVisible() or button.parentWidget() is not self.parentWidget():
            self._place()
        else:
            # A rapid second click departs from the visible marker.
            self.travel.setStartValue(self.geometry())
            self.travel.setEndValue(self._target())
            self.travel.start()

    def _place(self):
        self.travel.stop()
        # A row may be populated before it joins the form. An unparented
        # marker would be a separate top-level window and steal key focus.
        parent = self.current.parentWidget()
        if parent is None:
            self.hide()
            return
        if self.parentWidget() is not parent:
            self.setParent(parent)
        self.setGeometry(self._target())
        self.show()
        if self.pill:
            self.lower()
        else:
            self.raise_()

    def eventFilter(self, obj, event):
        if obj is self.current:
            t = event.type()
            if t == QtCore.QEvent.Hide:
                self.travel.stop()
                self.hide()
            elif t == QtCore.QEvent.Show or (t in (QtCore.QEvent.Move, QtCore.QEvent.Resize)
                                             and obj.isVisible()):
                self._place()
        return False

    def paintEvent(self, event):
        with QtGui.QPainter(self) as p:
            ink = QtGui.QColor(style.ACCENT)
            if self.pill:
                p.setRenderHint(QtGui.QPainter.Antialiasing)
                ink.setAlphaF(.45)
                p.setPen(ink)
                ink.setAlphaF(.15)
                p.setBrush(ink)
                p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 5, 5)
            else:
                p.fillRect(self.rect(), ink)


class Menu(QtWidgets.QMenu):
    """Keep native placement, hit testing and keyboard navigation from frame one."""

    def showEvent(self, event):
        super().showEvent(event)
        if not style.reduce_motion:
            # A translucent native popup can disrupt mouse tracking on Windows.
            Reveal.tint(self, style.CARD, .37, style.MOTION["menu"])


class Reveal(QtWidgets.QWidget):
    """Fade in live content without a copy of its previous pixels or labels."""

    @classmethod
    def tint(cls, area, color, opacity, duration):
        """Expose new labels immediately, without capturing or mixing the old data."""
        cls.cancel(area)
        if style.reduce_motion or not area.isVisible() or area.window().isMinimized():
            return
        return cls(area, color, opacity, duration)

    @classmethod
    def cancel(cls, area):
        layer = getattr(area, "_reveal", None)
        if layer is not None:
            layer.dismiss()

    def __init__(self, area, color, opacity, duration):
        # A direct child of a splitter would become an extra pane.
        super().__init__(area.parentWidget() if isinstance(area, QtWidgets.QSplitter) else area)
        self.area = area
        area._reveal = self
        self.color = QtGui.QColor(color)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.anim = QtCore.QVariantAnimation(self)
        self.anim.setDuration(duration)
        self.anim.setStartValue(float(opacity))
        self.anim.setEndValue(0.)
        self.anim.setEasingCurve(QtCore.QEasingCurve.OutQuad)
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
            p.fillRect(event.rect(), self.color)
