"""One small, non-blocking progress surface for a file or a batch."""
import math
from pathlib import Path
import time

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import style, tasks


class LoadingSignal(QtWidgets.QWidget):
    """Animate just the waveform and track, leaving the plots untouched."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedHeight(40)
        self.progress = None
        self.completed = 0
        self.total = 1

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        phase = time.monotonic() / 1.6 % 1
        wave = QtGui.QPainterPath()
        for i in range(145):
            x = (i - 72) / 72
            y = 13 + 11 * math.exp(-7*x*x) * math.sin(25*x - math.tau*phase)
            point = QtCore.QPointF(self.width()/2 + i - 72, y)
            (wave.lineTo if i else wave.moveTo)(point)
        p.setPen(QtGui.QPen(QtGui.QColor(style.ACCENT), 1.6))
        p.drawPath(wave)
        width = self.width()
        p.fillRect(0, 36, width, 3, QtGui.QColor(style.LINE_HI))
        # Each file owns one segment. A moving light marks work with no known duration.
        start = round(width * self.completed / self.total)
        end = round(width * (self.completed + 1) / self.total)
        accent = QtGui.QColor(style.ACCENT)
        p.fillRect(0, 36, start, 3, accent)
        if self.progress is None:
            p.setClipRect(start, 36, end-start, 3)
            x = start + round((end-start+88)*phase) - 88
            ink = QtGui.QLinearGradient(x, 0, x+88, 0)
            ink.setColorAt(0, Qt.transparent)
            ink.setColorAt(.5, QtGui.QColor(style.ACCENT))
            ink.setColorAt(1, Qt.transparent)
            p.fillRect(x, 36, 88, 3, ink)
        else:
            p.fillRect(start, 36, round((end-start)*self.progress/100), 3, accent)
        p.end()


class LoadCard(QtWidgets.QFrame):
    """Progress adapter for tasks.run_offthread. Only guard input during worker waits."""
    def __init__(self, host, paths):
        super().__init__(host)
        self.host = host
        self.cover = None
        self.paths = list(paths)
        self.index = 0
        self.cancelled = self.running = False
        self.started = None
        self.setObjectName("LoadCard")
        self.setStyleSheet(f"""QFrame#LoadCard {{background:{style.CARD}; border:1px solid
            {style.LINE_HI}; border-radius:12px;}}
            QFrame#LoadCard QLabel {{background:transparent; border:none; color:{style.TEXT_DIM};}}
            QFrame#LoadCard QLabel#LoadTitle {{font-weight:600; color:{style.TEXT};}}""")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 15, 20, 13)
        layout.setSpacing(6)
        self.title = QtWidgets.QLabel(objectName="LoadTitle")
        self.file = QtWidgets.QLabel()
        self.signal = LoadingSignal(self)
        for widget in (self.title, self.file, self.signal):
            layout.addWidget(widget)
        footer = QtWidgets.QHBoxLayout()
        self.status = QtWidgets.QLabel()
        self.stop = QtWidgets.QPushButton("取消")
        self.stop.setFixedWidth(60)
        self.stop.clicked.connect(self.cancel)
        footer.addWidget(self.status, 1)
        footer.addWidget(self.stop)
        layout.addLayout(footer)
        for label in (self.title, self.file, self.status):
            label.setTextFormat(Qt.PlainText)
            label.setMinimumWidth(0)
        self.setFixedWidth(340)
        self.tick = QtCore.QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.tick.timeout.connect(self.advance)
        self.fade = QtWidgets.QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.fade)
        self.animation = QtCore.QPropertyAnimation(self.fade, b"opacity", self)
        self.animation.setEasingCurve(style.ease_out())

    def center(self):
        home = getattr(self.host, "slice_empty", None)
        if home is not None and home.isVisible():
            if self.cover is None:
                self.cover = QtWidgets.QFrame(home, objectName="Chrome")
                self.cover.show()
            self.cover.setGeometry(home.rect())
        self.move(self.host.rect().center() - self.rect().center())

    def uncover(self):
        if self.cover is not None:
            self.cover.hide()
            self.cover.deleteLater()
            self.cover = None

    def advance(self):
        if not self.isVisible():
            if time.monotonic() - self.started < .15 or not self.host.isVisible():
                return
            self.fade.setOpacity(0.)
            self.adjustSize()
            self.center()
            self.show()
            self.raise_()
            self.animate(1., 100)
        self.signal.update()

    def animate(self, target, duration):
        self.animation.stop()
        self.animation.setStartValue(self.fade.opacity())
        self.animation.setEndValue(target)
        self.animation.setDuration(duration)
        self.animation.start()

    def pause(self):
        self.tick.stop()
        self.hide()
        self.uncover()
        self.started = None

    def finish(self):
        self.tick.stop()
        self.uncover()
        if self.isVisible():
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.animation.finished.connect(self.deleteLater)
            self.animate(0., 160)
        else:
            self.deleteLater()

    def cancel(self):
        if self.running:
            self.cancelled = True
            self.signal.progress = None
            self.status.setText("正在取消，等待读取结束…")
            self.stop.setEnabled(False)

    def wasCanceled(self):
        return self.cancelled

    def setValue(self, value):
        self.signal.progress = value if not self.cancelled and 0 < value < 100 else None

    def setLabelText(self, text):
        if not self.cancelled:
            if self.signal.progress is not None:
                text += f"  {self.signal.progress}%"
            self.status.setText(self.status.fontMetrics().elidedText(text, Qt.ElideRight, 222))

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.host and kind == QtCore.QEvent.Resize and self.isVisible():
            self.center()
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                    QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.Wheel, QtCore.QEvent.KeyPress,
                    QtCore.QEvent.KeyRelease, QtCore.QEvent.Shortcut, QtCore.QEvent.Close,
                    QtCore.QEvent.Drop, QtCore.QEvent.TouchBegin):
            if isinstance(obj, QtWidgets.QWidget) and obj.window() is self.host and obj is not self.stop:
                if kind == QtCore.QEvent.KeyPress and event.key() == Qt.Key_Escape:
                    self.cancel()
                if kind == QtCore.QEvent.Close:
                    event.ignore()
                return True
        return False

    def run(self, work, label, *, title=None):
        self.started = self.started or time.monotonic()
        self.running = True
        count = len(self.paths)
        self.signal.completed, self.signal.total = self.index, count
        if title is None:
            title = "正在扫描文件" if "扫描" in label else "正在载入数据"
            if "重新载入" in label:
                title = "正在刷新数据"
        if count > 1:
            title += f"    {self.index+1} / {count}"
        self.title.setText(title)
        name = Path(self.paths[self.index]).name
        self.file.setText(self.file.fontMetrics().elidedText(name, Qt.ElideMiddle, 296))
        self.stop.setEnabled(True)
        self.setValue(0)
        self.setLabelText(label)
        app = QtWidgets.QApplication.instance()
        app.installEventFilter(self)
        self.tick.start()
        self.advance()
        try:
            result = tasks.run_offthread(work, parent=self.host, progress=self)
            if self.cancelled:
                raise tasks.Cancelled()
            self.setValue(0)
            self.setLabelText("正在整理变量…" if "扫描" in label else "正在准备剖面…")
            self.stop.setEnabled(False)
            self.advance()
            if self.isVisible():
                self.repaint()
            return result
        except Exception:
            self.pause()
            raise
        finally:
            self.running = False
            app.removeEventFilter(self)
            self.tick.stop()
