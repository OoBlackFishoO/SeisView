"""The branded surface runs on the GUI thread during numerical library imports."""
import math
import time
from PySide6 import QtCore, QtGui, QtWidgets

from . import style, __version__

Qt = QtCore.Qt


def _ease(t):
    t = min(1., max(0., t))
    return t*t*(3-2*t)


def _traces():
    """A trace spreads into a gather with hyperbolic moveout."""
    for i in range(-13, 14):
        points = QtGui.QPolygonF()
        for x in range(0, 521, 2):
            amplitude = 0.
            for start, scale, polarity in ((144, 1., 1), (219, .82, -.68), (305, .67, .45)):
                u = (x - math.hypot(start, i*16*scale)) / 7.2
                amplitude += polarity * (1-2*u*u)*math.exp(-u*u)
            tail = .06 * math.sin(x*.28+i*.8) * math.cos(x*.08-i*.12)
            points.append(QtCore.QPointF(x, amplitude + tail))
        yield i, points


class Startup(QtWidgets.QWidget):
    def __init__(self):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(520, 266)
        screen = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or self.screen()
        self.move(screen.availableGeometry().center() - self.rect().center())
        self.phase = "正在加载计算模块"
        self.traces = list(_traces())
        self.started = time.perf_counter()
        self.elapsed = 0.
        self.timer = QtCore.QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.advance)
        self.timer.start()

    def advance(self):
        self.elapsed = time.perf_counter()-self.started
        self.update()

    def finish(self):
        self.timer.stop()
        self.fade = QtCore.QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.setDuration(125)
        self.fade.setStartValue(1.)
        self.fade.setEndValue(0.)
        self.fade.finished.connect(self.close)
        self.fade.start()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        try:
            self.draw(p)
        finally:
            p.end()

    def draw(self, p):
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor(style.BG))
        p.setPen(QtGui.QColor(style.LINE))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        accent = QtGui.QColor(style.SCREEN_LINES[0])
        def text(rect, value, size, color, weight=QtGui.QFont.Normal, align=Qt.AlignLeft):
            font = QtGui.QFont(style.UI_FONT)
            font.setPixelSize(size)
            font.setWeight(weight)
            p.setFont(font)
            p.setPen(QtGui.QColor(color))
            p.drawText(rect, align | Qt.AlignVCenter, value)

        t = self.elapsed
        p.setOpacity(.7+.3*_ease(t/.18))
        p.drawPixmap(28, 26, 40, 40, self.windowIcon().pixmap(80, 80))
        text(QtCore.QRect(80, 16, 300, 56), "SeisView", 33, style.TEXT, QtGui.QFont.DemiBold)
        text(QtCore.QRect(300, 24, 191, 44), "v"+__version__, 14, style.TEXT_MUTE, align=Qt.AlignRight)
        p.setOpacity(1.)
        p.save()
        p.setClipRect(1, 77, 518, 138)
        spread = _ease((t-.22)/.62)
        scan = 520*_ease((t+.12)/.64)
        gradient = QtGui.QLinearGradient(0, 0, 520, 0)
        for stop, alpha in ((0, 0), (.16, .75), (.36, 1.), (.72, .9), (1., 0)):
            c = QtGui.QColor(accent)
            c.setAlphaF(alpha)
            gradient.setColorAt(stop, c)
        p.setClipRect(QtCore.QRectF(1, 77, scan, 138), Qt.IntersectClip)
        for i, trace in self.traces:
            if i and spread < .01:
                continue
            p.save()
            p.translate(0, 146+i*4.75*spread)
            p.scale(1, -(4.4 if i else 28-22*spread))
            p.setOpacity(1. if not i else spread*(.68-.028*abs(i)))
            pen = QtGui.QPen(QtGui.QBrush(gradient), 1.65 if not i else 1.)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.drawPolyline(trace)
            p.restore()
        p.restore()
        text(QtCore.QRect(28, 217, 400, 29), self.phase, 13, style.TEXT_MUTE)
        p.setPen(Qt.NoPen)
        for i in range(3):
            p.setOpacity(.28+.72*max(0., math.cos(t*6-i*1.25)))
            p.setBrush(accent)
            p.drawEllipse(QtCore.QPointF(466+i*11, 232), 2.5, 2.5)
