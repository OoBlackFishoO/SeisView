"""Shared screen geometry and pointer behavior for the current seismic channel."""
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

Qt = QtCore.Qt
GREEN = "#00ba82"
HIT_RADIUS = 6


def trace_pen():
    return pg.mkPen(GREEN, width=1.5)


def trace_line():
    return pg.InfiniteLine(angle=90, movable=False, pen=trace_pen())


class TraceCursor(QtCore.QObject):
    """The line stays in data coordinates, the hit area and label use screen pixels.

    Sections arbitrate corner grips and trace picks themselves. Result plots
    pass a pick callback to consume only drags that start over the line.
    """
    def __init__(self, plot, label, pick=None, enabled=None):
        super().__init__(plot)
        self.plot, self.label, self.pick, self.enabled = plot, label, pick, enabled
        self.line = trace_line()
        self.line.setZValue(2)
        self.line.hide()
        self.start = None
        self.tag = QtWidgets.QLabel(plot.viewport())
        self.tag.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.tag.setStyleSheet("QLabel { color:#e1fff4; background:#103d38; padding:2px 6px; border-radius:4px; }")
        self.tag.hide()
        self.line.visibleChanged.connect(self._visibility)
        plot.viewport().installEventFilter(self)

    def _visibility(self):
        if not self.line.isVisible():
            self.cancel()

    def cancel(self):
        self.start = None
        if not self.tag.isHidden():
            self.tag.hide()
            self.plot.viewport().unsetCursor()

    def hit(self, pos):
        if not self.line.isVisible():
            return False
        p = self.plot.mapToScene(pos)
        vb = self.plot.vb
        return (vb.sceneBoundingRect().contains(p) and
                abs(vb.mapViewToScene(QtCore.QPointF(self.line.value(), 0)).x()-p.x()) <= HIT_RADIUS)

    def indicate(self, show):
        if not show or not self.line.isVisible():
            self.tag.hide()
            return
        view = self.plot.vb
        rect = self.plot.mapFromScene(view.sceneBoundingRect()).boundingRect()
        x = self.plot.mapFromScene(view.mapViewToScene(QtCore.QPointF(self.line.value(), 0))).x()
        text = f"{self.label()} {round(self.line.value())}"
        if self.tag.text() != text:
            self.tag.setText(text)
            self.tag.adjustSize()
        width = self.tag.width()
        self.tag.move(x+5 if x+width+6 < rect.right() else x-width-5, rect.top()+5)
        self.tag.show()

    def eventFilter(self, obj, event):
        t = event.type()
        if t == QtCore.QEvent.Hide:
            self.cancel()
        elif t == QtCore.QEvent.Leave and self.start is None:
            self.cancel()
        if self.pick is None or t not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseMove,
                                           QtCore.QEvent.MouseButtonRelease):
            return False
        if not self.line.isVisible() or (self.enabled and not self.enabled()):
            return False
        pos = event.position().toPoint()
        if t == QtCore.QEvent.MouseButtonPress:
            self.start = pos if event.button() == Qt.LeftButton and self.hit(pos) else None
        if self.start is not None:
            if pos != self.start:
                x = self.plot.vb.mapSceneToView(self.plot.mapToScene(pos)).x()
                self.pick(round(x))
                self.start = pos
            if t == QtCore.QEvent.MouseButtonRelease:
                self.start = None
            obj.setCursor(Qt.SizeHorCursor)
            self.indicate(True)
            if self.start is None and not self.hit(pos):
                self.cancel()
            return True
        if t == QtCore.QEvent.MouseMove and not event.buttons():
            if self.hit(pos):
                obj.setCursor(Qt.SizeHorCursor)
                self.indicate(True)
            else:
                self.cancel()
        return False
