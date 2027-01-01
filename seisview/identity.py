"""Shared application badge, welcome heading and drop feedback."""
from __future__ import annotations

import math

from PySide6 import QtCore, QtGui, QtWidgets

from . import style
from .motion import roll

Qt = QtCore.Qt
Point = QtCore.QPointF


def tinted(ink, opacity):
    c = QtGui.QColor(ink)
    c.setAlphaF(opacity)
    return c


class WaveMark(QtWidgets.QWidget):
    """Use the same multiresolution icon as the Windows title bar."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(26, 26)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.icon = QtWidgets.QApplication.windowIcon()
        if self.icon.isNull():
            # The standalone preview and unit tests may skip app.main.
            from .app import asset_path
            path = asset_path("seisview.ico") or asset_path("seisview.png")
            if path:
                self.icon = QtGui.QIcon(str(path))

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            self.icon.paint(painter, self.rect())


class WelcomeHeading(QtWidgets.QLabel):
    """Keep the two ends of a single trace local to the heading, even on resize."""

    def __init__(self, parent):
        super().__init__("拖入地震数据", parent)
        self.setObjectName("Welcome")
        self.setAlignment(Qt.AlignCenter)
        self.setFixedWidth(474)
        self.trace = QtGui.QPainterPath(Point(0, 0))
        for x in range(1, 121):
            t = (x-77)/15
            self.trace.lineTo(x, -13 * math.exp(-t*t*.6) * math.sin(4.6*t))

    def paintEvent(self, event):
        super().paintEvent(event)
        gap = (self.width() - self.fontMetrics().horizontalAdvance(self.text())) / 2
        if gap < 80:
            return
        gradient = QtGui.QLinearGradient(0, 0, 120, 0)
        for x, opacity in ((0., 0.), (.36, .25), (.65, .8), (1., .2)):
            gradient.setColorAt(x, tinted(style.ACCENT, opacity))
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtGui.QPen(QtGui.QBrush(gradient), 1.45, Qt.SolidLine, Qt.RoundCap))
            p.translate(self.width()/2, self.height()/2)
            for side in (-1, 1):
                p.save()
                p.scale(side, 1)
                p.translate(-self.width()/2, 0)
                p.scale((gap-20)/120, 1)
                p.drawPath(self.trace)
                p.restore()


class WelcomeSurface(QtWidgets.QFrame):
    """A plain, theme-aware drop target around the centered actions."""
    def __init__(self):
        super().__init__()
        self.setObjectName("Chrome")
        self.heading = WelcomeHeading(self)
        self._drag = 0.
        self._fade = QtCore.QVariantAnimation(self)
        self._fade.setStartValue(0.)
        self._fade.setEndValue(1.)
        self._fade.setDuration(style.MOTION["fast"])
        self._fade.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        self._fade.valueChanged.connect(self._blend)

    def _blend(self, value):
        self._drag = value
        self.update()

    def highlight_drop(self, active):
        self.heading.setText("松开以打开数据" if active else "拖入地震数据")
        roll(self._fade, active, instant=not self.isVisible())

    def hideEvent(self, event):
        self.highlight_drop(False)
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drag:
            with QtGui.QPainter(self) as p:
                p.setRenderHint(QtGui.QPainter.Antialiasing)
                p.setPen(QtGui.QPen(tinted(style.ACCENT, .9*self._drag), 2))
                p.setBrush(tinted(style.ACCENT, .045*self._drag))
                p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1), 7, 7)
