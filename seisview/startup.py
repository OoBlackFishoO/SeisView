"""Animate startup independently of the main window and its numerical imports."""
import json
import math
from pathlib import Path
import sys
import time
import uuid

from PySide6 import QtCore, QtGui, QtWidgets, QtNetwork

from . import style, __version__

Qt = QtCore.Qt
CHANNEL_PREFIX = "SeisView-boot-"


def _ease(t):
    t = min(1., max(0., t))
    return t*t*(3-2*t)


def _traces():
    """A trace spreads into a gather with hyperbolic moveout."""
    for i in range(-13, 14):
        points = QtGui.QPainterPath()
        for x in range(0, 521, 2):
            amplitude = 0.
            for start, scale, polarity in ((144, 1., 1), (219, .82, -.68), (305, .67, .45)):
                u = (x - math.hypot(start, i*16*scale)) / 7.2
                amplitude += polarity * (1-2*u*u)*math.exp(-u*u)
            tail = .06 * math.sin(x*.28+i*.8) * math.cos(x*.08-i*.12)
            points.lineTo(x, amplitude + tail)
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
        self.percent = None
        self.skip = QtWidgets.QPushButton("跳过恢复", self)
        self.skip.setObjectName("Ghost")
        self.skip.setCheckable(True)
        self.skip.setGeometry(398, 215, 100, 32)
        self.skip.clicked.connect(lambda: self.skip.setEnabled(False))
        self.skip.hide()
        self.wave = None
        self.started = None
        self.elapsed = 0.
        self.timer = QtCore.QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.advance)
        self.timer.start()

    def advance(self):
        if self.started is not None:
            self.elapsed = time.perf_counter()-self.started
        self.update()

    def restoring(self):
        self.phase = "正在恢复工作区"
        self.percent = 0
        self.skip.show()
        self.repaint()

    def wasCanceled(self):
        return self.skip.isChecked()

    def setValue(self, value):
        self.percent = value

    def setLabelText(self, text):
        self.phase = text.splitlines()[0]

    def finish(self):
        self.skip.hide()
        self.percent = None
        if hasattr(self, "fade"):
            return
        self.fade = QtCore.QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.setDuration(style.MOTION["fast"])
        self.fade.setStartValue(1.)
        self.fade.setEndValue(0.)
        self.fade.finished.connect(self.timer.stop)
        self.fade.finished.connect(self.close)
        self.fade.start()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        try:
            self.draw(p)
        finally:
            p.end()
        if self.started is None:
            self.started = time.perf_counter()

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
            fm = p.fontMetrics()
            x = rect.left() if align == Qt.AlignLeft else rect.right()-fm.horizontalAdvance(value)
            y = rect.center().y() + (fm.ascent()-fm.descent())/2
            p.drawText(QtCore.QPointF(x, y), value)

        t = self.elapsed
        p.setOpacity(.7+.3*_ease(t/.18))
        p.drawPixmap(28, 26, 40, 40, self.windowIcon().pixmap(80, 80))
        text(QtCore.QRect(80, 16, 300, 56), "SeisView", 33, style.TEXT, QtGui.QFont.DemiBold)
        text(QtCore.QRect(300, 24, 191, 44), "v"+__version__, 14, style.TEXT_MUTE, align=Qt.AlignRight)
        p.setOpacity(1.)
        self.draw_wave(p, t, accent)
        if self.percent is not None:
            fm = QtGui.QFontMetrics(p.font())
            value = fm.elidedText(self.phase, Qt.ElideMiddle, 306)
            text(QtCore.QRect(28, 217, 357, 29), value, 13, style.TEXT_MUTE)
            p.fillRect(28, 249, 354, 2, QtGui.QColor(style.LINE))
            p.fillRect(28, 249, round(354*self.percent/100), 2, accent)
            return
        text(QtCore.QRect(28, 217, 400, 29), self.phase, 13, style.TEXT_MUTE)
        p.setPen(Qt.NoPen)
        for i in range(3):
            p.setOpacity(.28+.72*max(0., math.cos(t*6-i*1.25)))
            p.setBrush(accent)
            p.drawEllipse(QtCore.QPointF(466+i*11, 232), 2.5, 2.5)

    def draw_wave(self, p, t, accent):
        # Draw the gather once per screen scale. Only the light moving over it
        # changes each frame. The sweep starts and ends entirely outside the clip.
        ratio = self.devicePixelRatioF()
        if self.wave is None or self.wave.devicePixelRatio() != ratio:
            self.wave = QtGui.QPixmap(round(520*ratio), round(138*ratio))
            self.wave.setDevicePixelRatio(ratio)
            self.wave.fill(Qt.transparent)
            ink = QtGui.QPainter(self.wave)
            ink.setRenderHint(QtGui.QPainter.Antialiasing)
            for i, trace in self.traces:
                ink.save()
                ink.translate(0, 69+i*4.75)
                ink.scale(1, -7 if i else -8)
                ink.setOpacity(1. if not i else .84-.027*abs(i))
                pen = QtGui.QPen(Qt.white, 1.55 if not i else 1.25)
                pen.setCosmetic(True)
                ink.setPen(pen)
                ink.drawPath(trace)
                ink.restore()
            ink.end()

        layer = self.wave.copy()
        ink = QtGui.QPainter(layer)
        ink.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)
        base = QtGui.QLinearGradient(0, 0, 520, 0)
        for stop, alpha in ((0, 0), (.16, .78), (.5, .98), (.84, .78), (1, 0)):
            color = QtGui.QColor(accent)
            color.setAlphaF(alpha)
            base.setColorAt(stop, color)
        ink.fillRect(0, 0, 520, 138, base)
        ink.setCompositionMode(QtGui.QPainter.CompositionMode_SourceAtop)
        x = 780*((t/2.45+.12) % 1) - 130
        light = QtGui.QLinearGradient(x-130, 0, x+130, 0)
        for pos, a in ((0, 0), (.32, 70), (.5, 230), (.68, 70), (1, 0)):
            glow = QtGui.QColor(style.TEXT)
            glow.setAlpha(a)
            light.setColorAt(pos, glow)
        ink.fillRect(0, 0, 520, 138, light)
        ink.end()
        p.save()
        opening = _ease((t+.09)/.56)
        p.setClipRect(QtCore.QRectF(1, 77, 518*opening, 138))
        p.translate(0, 146)
        p.scale(1, .3+.7*opening)
        p.drawPixmap(0, -69, layer)
        # A pulse follows the centre trace as the highlight crosses the gather.
        if 0 < x < 520:
            y = -8*self.traces[13][1].pointAtPercent(x/520).y()
            p.setOpacity(min(1., x/55, (520-x)/55))
            halo = QtGui.QRadialGradient(x, y, 34)
            halo.setColorAt(0, accent)
            halo.setColorAt(1, Qt.transparent)
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QtCore.QPointF(x, y), 34, 34)
            p.setBrush(QtGui.QColor(style.TEXT))
            p.drawEllipse(QtCore.QPointF(x, y), 2.7, 2.7)
        p.restore()


class SplashProcess(QtCore.QObject):
    """Launch only after instance routing. A local, per-launch channel carries progress."""
    def __init__(self, app, theme):
        super().__init__(app)
        self.server = QtNetwork.QLocalServer(self)
        self.server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)
        name = CHANNEL_PREFIX + uuid.uuid4().hex
        if not self.server.listen(name):
            raise OSError(self.server.errorString())
        self.socket = None
        self.cancelled = False
        self.finished = False
        self.percent = None
        self._phase = "正在加载计算模块"
        self.server.newConnection.connect(self.connected)
        self.process = QtCore.QProcess(self)
        args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve().parents[1]/"main.py")]
        self.process.start(sys.executable, args + ["--startup-surface", name, theme])
        if not self.process.waitForStarted(1000):
            self.server.close()
            raise OSError(self.process.errorString())
        app.aboutToQuit.connect(self.finish)

    def connected(self):
        self.socket = self.server.nextPendingConnection()
        self.server.close()
        if self.socket is None:
            return
        self.socket.readyRead.connect(self.read)
        self.send()

    def read(self):
        if self.socket.readAll() == b"skip":
            self.cancelled = True

    def send(self):
        if self.socket and self.socket.isValid():
            data = json.dumps([self._phase, self.percent, self.finished]).encode()
            self.socket.write(data + b"\n")
            self.socket.flush()

    @property
    def phase(self):
        return self._phase

    @phase.setter
    def phase(self, value):
        if value != self._phase:
            self._phase = value
            self.send()

    def restoring(self):
        self.percent = 0
        self.phase = "正在恢复工作区"

    def wasCanceled(self):
        return self.cancelled

    def setValue(self, value):
        if self.percent != value:
            self.percent = value
            self.send()

    def setLabelText(self, text):
        self.phase = text.splitlines()[0]

    def finish(self):
        if not self.finished:
            self.finished = True
            self.server.close()
            self.send()


def run_surface(app, name, theme):
    """The startup process owns its widgets and exits if the workspace disappears."""
    token = name.removeprefix(CHANNEL_PREFIX)
    if token == name or len(token) != 32 or not all(c in "0123456789abcdef" for c in token):
        return 1
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(1500):
        return 1
    style.apply_theme(app, theme)
    surface = Startup()

    def update():
        while socket.canReadLine():
            phase, percent, finished = json.loads(bytes(socket.readLine()))
            if finished:
                surface.finish()
                surface.fade.finished.connect(app.quit)
                return
            if percent is not None and surface.percent is None:
                surface.restoring()
            surface.phase, surface.percent = phase, percent

    def skip():
        socket.write(b"skip")
        socket.flush()
        surface.phase = "正在取消恢复…"

    surface.skip.clicked.connect(skip)
    socket.readyRead.connect(update)
    socket.disconnected.connect(app.quit)
    surface.show()
    update()
    return app.exec()
