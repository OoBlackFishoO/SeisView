"""Shearlet scale and direction selection, readout and full-section exports."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import shearlet, style
from .analysis_canvas import Sheet
from .analysis_png import _heat
from .section_tools import ImagePanel, overlay_curve
from .widgets import ActionButton

Qt = QtCore.Qt
VIEWS = ("系数", "重构", "剩余")


def percent(fraction):
    if 0. < fraction < .00005:
        return "<0.01%"
    return f"{100.*fraction:.2f}%"


def describe(band):
    if not band.level:
        return "低通分量    ·    "+percent(band.fraction)
    slope = f"{band.slope:+.3g} 点/道" if band.direction else "垂直方向"
    if band.slope == 0.:
        slope = "水平同相轴"
    angle = f"{band.angle:+.1f}°" if band.angle else "0°"
    return f"{angle}    ·    {slope}    ·    {percent(band.fraction)}"


@dataclass(frozen=True)
class Result:
    name: str
    frame: shearlet.Frame
    part: shearlet.Component
    index: int
    view: int
    common: bool
    x: np.ndarray
    time: np.ndarray

    @property
    def field(self):
        c = self.part
        return (c.coefficient, c.reconstructed, c.remainder)[self.view]

    @property
    def levels(self):
        limit = self.part.peaks[self.view]
        scale = self.frame.scale
        if self.common:
            return (max(limit, scale),)*2
        # Avoid magnifying floating point round-off into a full-scale image.
        return scale, limit if limit > 1.e-13*scale else scale

    def arrays(self):
        from . import __version__
        f, c = self.frame, self.part
        window = np.zeros(f.spectrum.shape)
        window.ravel()[c.band.bins] = np.sqrt(c.band.power)
        return dict(
            app_version=__version__, source=self.name, method="Undecimated real cone-adapted shearlets",
            trace_index=self.x, sample_index=self.time, band_index=self.index,
            band_levels=np.array([b.level for b in f.bands]),
            band_directions=np.array([b.direction for b in f.bands]),
            angle_deg=np.array([b.angle for b in f.bands], dtype=float),
            slope_samples_per_trace=np.array([b.slope for b in f.bands], dtype=float),
            energy_fraction=np.array([b.fraction for b in f.bands]),
            analysis_window_rfft=window, coefficient=c.coefficient,
            reconstructed=c.reconstructed, remainder=c.remainder)

    def sheet(self):
        a, b = self.levels
        raw = _heat("输入剖面", "道号", "采样点", self.x, self.time,
                    self.frame.data, (-a, a), "seismic", "振幅")
        title = self.part.band.title+" · "+VIEWS[self.view]
        right = _heat(title, "道号", "采样点", self.x, self.time, self.field, (-b, b),
                      "seismic", "系数" if self.view == 0 else "振幅")
        info = (f"系数能量占比 {percent(self.part.band.fraction)}    ·    角度按道号和采样点计算"
                "    ·    向右下为正    ·    周期边界")
        return Sheet("剪切波变换", self.name, info, [raw, right], layout="pair")


class DirectionButton(ActionButton):
    """Show an event tangent in sample coordinates and relative band energy."""
    def __init__(self):
        super().__init__()
        self.band = None
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("AnalysisOption")
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.setMinimumWidth(36)
        self.setFixedHeight(46)

    def bind(self, band, maximum):
        self.band = band
        self.ratio = band.fraction/maximum if maximum else 0.
        self.setAccessibleName(describe(band))
        self.setToolTip(describe(band)+("\n横条长度按本尺度最强方向归一化。" if band.level else ""))
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.band is None:
            return
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            color = QtGui.QColor(style.ON_ACCENT if self.isChecked() else style.TEXT_DIM)
            highlight = QtGui.QColor(style.ON_ACCENT if self.isChecked() else style.ACCENT)
            w = self.width()
            if self.band.level:
                wide = w >= 80
                p.save()
                p.translate(w/2-21 if wide else w/2, 19 if wide else 12)
                p.rotate(self.band.angle)
                pen = QtGui.QPen(highlight if self.isChecked() else color, 1.9)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                length = 10 if wide else 7
                p.drawLine(-length, 0, length, 0)
                p.setOpacity(.52)
                for offset in (-4, 4):
                    p.drawLine(-length+2, offset, length-2, offset)
                p.restore()
                p.setPen(color)
                font = QtGui.QFont(self.font())
                font.setPixelSize(12 if wide else 11)
                p.setFont(font)
                precision = 1 if wide and self.band.angle % 1. else 0
                text = f"{self.band.angle:+.{precision}f}°" if self.band.angle else "0°"
                box = QtCore.QRectF(w/2-7, 0, 45, 38) if wide else QtCore.QRectF(0, 21, w, 17)
                p.drawText(box, Qt.AlignCenter, text)
            else:
                p.setPen(color)
                p.drawText(self.rect(), Qt.AlignCenter,
                           "低通保留缓慢变化的背景，不区分方向")
                return
            track = QtCore.QRectF(6., 39., w-12., 3.)
            p.setPen(Qt.NoPen)
            color.setAlphaF(.2)
            p.setBrush(color)
            p.drawRoundedRect(track, 1.5, 1.5)
            if self.ratio > 0.:
                track.setWidth(track.width()*self.ratio)
                p.setBrush(highlight)
                p.drawRoundedRect(track, 1.5, 1.5)


class DirectionPlot(ImagePanel):
    """Shift-drag or use the drawing button, keeping ordinary pan intact."""
    drawn = QtCore.Signal(float, float)

    def __init__(self):
        super().__init__("输入剖面", "道号", "采样点", "seismic")
        self.draw = ActionButton("沿线选方向")
        self.draw.setObjectName("AnalysisOption")
        self.draw.setCheckable(True)
        self.draw.setAutoDefault(False)
        self.draw.setToolTip("在剖面上沿同相轴拖出线段。也可以直接按住 Shift 拖动。")
        self.draw.toggled.connect(self._cursor)
        self.head.addWidget(self.draw)
        self.guide = overlay_curve(self, "#ffb421")
        self.start = None

    def _cursor(self, enabled):
        self.viewport().setCursor(Qt.CrossCursor if enabled else Qt.ArrowCursor)

    def cancel(self):
        self.start = None
        self.guide.setData([], [])
        self.draw.setChecked(False)

    def _map(self, point):
        pos = self.vb.mapSceneToView(self.mapToScene(point))
        return np.array([max(0., min(v, limit[1]-.5)) for v, limit in zip(pos.toTuple(), self.full)])

    def mousePressEvent(self, event):
        if (self.draw.isEnabled() and event.button() == Qt.LeftButton
                and (self.draw.isChecked() or event.modifiers() & Qt.ShiftModifier)
                and self.vb.sceneBoundingRect().contains(self.mapToScene(event.position().toPoint()))):
            self.clear_cursor()
            self.start = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.guide.setData(*np.stack((self._map(self.start), self._map(event.position().toPoint()))).T)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.start is not None and event.button() == Qt.LeftButton:
            delta = self._map(event.position().toPoint())-self._map(self.start)
            valid = (event.position().toPoint()-self.start).manhattanLength() >= 6 and math.hypot(*delta) > 0.
            self.cancel()
            if valid:
                self.drawn.emit(*delta)
            event.accept()
            return
        super().mouseReleaseEvent(event)
