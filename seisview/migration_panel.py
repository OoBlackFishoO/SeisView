"""Linked zero-offset input and Stolt image, in time or constant-velocity depth."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from . import migration
from .analysis_canvas import Sheet, Stroke
from .analysis_dialog import button, segments
from .analysis_png import _heat
from .section_tools import ImagePanel, overlay_curve
from .wavefield import analytic_traces

Qt = QtCore.Qt


@dataclass(frozen=True)
class Focused:
    image: migration.Image
    envelope: np.ndarray
    input_limit: float
    output_limit: float
    envelope_limit: float

    @classmethod
    def compute(cls, plan, speed, check):
        image = migration.focus(plan, speed, check)
        envelope = np.abs(analytic_traces(image.values.T)).T.copy()
        check()
        # The focused events may occupy just a few samples. Use the actual
        # image peak and a separate input scale to make both panels legible.
        limit = float(np.max(np.abs(image.values))) or 1.
        if not np.isfinite(envelope).all():
            raise ValueError("成像包络超出数值范围，请核对原始振幅。")
        return cls(image, envelope, plan.scale, limit, float(envelope.max()) or 1.)


@dataclass(frozen=True)
class Result:
    name: str
    data: np.ndarray
    focused: Focused
    depth: bool
    envelope: bool
    pin: tuple[int, int] | None

    @property
    def y_axis(self):
        image = self.focused.image
        return (image.depth, "深度 (m)") if self.depth else (image.time*1000., "双程时间 (ms)")

    @property
    def field(self):
        if self.envelope:
            data = self.focused.envelope
            return data, (0., self.focused.envelope_limit), "viridis", "包络"
        limit = self.focused.output_limit
        return self.focused.image.values, (-limit, limit), "seismic", "振幅"

    def arrays(self):
        from . import __version__
        image = self.focused.image
        fields = dict(app_version=__version__, source=self.name, method="Stolt 2D", time_s=image.time, depth_m=image.depth,
                      distance_m=image.distance, dt_s=image.sampling.dt, dx_m=image.sampling.dx,
                      velocity_m_s=image.velocity, taper_percent=image.sampling.taper_pct,
                      taper_traces=image.edge, padded_shape=image.padded_shape,
                      migrated=image.values, envelope=self.focused.envelope)
        if self.pin is not None:
            i, j = self.pin
            fields.update(pick_time_s=image.time[i], pick_depth_m=image.depth[i],
                          pick_distance_m=image.distance[j])
        return fields

    def sheet(self):
        image = self.focused.image
        time, x = image.time, image.distance
        y, ylabel = self.y_axis
        limit = self.focused.input_limit
        raw = _heat("输入剖面", "测线距离 (m)", "双程时间 (ms)", x, time*1000.,
                    self.data, (-limit, limit), "seismic", "振幅")
        data, levels, palette, unit = self.field
        right = _heat("Stolt 偏移 · "+unit, "测线距离 (m)", ylabel, x, y, data, levels, palette, unit)
        s = image.sampling
        info = (f"恒速 {image.velocity:g} m/s    ·    Δt {s.dt*1000:g} ms    ·    Δx {s.dx:g} m"
                f"    ·    每侧渐消 {image.edge} 道")
        if self.pin is not None:
            i, j = self.pin
            curve = image.diffraction(x[j], time[i])
            raw.strokes.append(Stroke(x, curve*1000., "#ffac1e", pattern=Qt.DashLine, outline=True))
            right.strokes.append(Stroke(x[j:j+1], y[i:i+1], "#ffac1e", symbol="ring", outline=True))
            info += f"    ·    x {x[j]:g} m    t₀ {time[i]*1000:g} ms    z {image.depth[i]:g} m"
        return Sheet("二维零偏移距成像", self.name, info, [raw, right], layout="pair")


class MigrationPlots(QtWidgets.QWidget):
    reading = QtCore.Signal(str)
    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.raw = ImagePanel("输入剖面", "测线距离 (m)", "双程时间 (ms)", "seismic")
        self.output = ImagePanel("Stolt 偏移", "测线距离 (m)", "双程时间 (ms)", "seismic")
        self.fields = segments(self.output.head, ("振幅", "包络"), role="AnalysisOption")
        self.fields.idClicked.connect(self._display)
        self.clear = button("清除定位")
        self.clear.clicked.connect(lambda: self.pick(None))
        self.clear.setEnabled(False)
        self.raw.head.addWidget(self.clear)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._linking = False
        self.depth = False
        self.focused = self.pin = None
        for panel in (self.raw, self.output):
            layout.addWidget(panel.card, 1)
            panel.vb.sigRangeChanged.connect(self._sync)
            panel.hovered.connect(lambda p, view=panel: self._hover(view, p))
        self.output.scene().sigMouseClicked.connect(self._clicked)
        self.curve = overlay_curve(self.raw, "#ffbd2e", dashed=True)
        # The peak can occupy a single pixel. Keep its centre visible even
        # on a short screen, with a contrasting halo for both palettes.
        self.marker = []
        for color, width in (("#152b42", 4.), ("#ffb11d", 2.)):
            ring = pg.ScatterPlotItem(size=14, pen=pg.mkPen(color, width=width), brush=pg.mkBrush(None))
            ring.setZValue(8+len(self.marker))
            self.output.addItem(ring, ignoreBounds=True)
            self.marker.append(ring)

    def _sync(self, box, bounds, *_):
        if self._linking or self.focused is None:
            return
        ratio = self.focused.image.velocity/2000. if self.depth else 1.
        if box is self.raw.vb:
            target = self.output
        else:
            target, ratio = self.raw, 1./ratio
        self._linking = True
        try:
            target.vb.setRange(xRange=bounds[0], yRange=tuple(value*ratio for value in bounds[1]), padding=0)
        finally:
            self._linking = False

    def bind(self, name, data, focused):
        if self.focused and focused.image.sampling != self.focused.image.sampling:
            if self.focused.image.sampling.dt != focused.image.sampling.dt or (
                    self.focused.image.sampling.dx != focused.image.sampling.dx):
                self.pin = None
        self.name, self.data, self.focused = name, data, focused
        self._linking = True
        try:
            image = focused.image
            self.x = image.distance
            self.time = image.time
            self.milliseconds = self.time*1000.
            self.raw.grid(self.x, self.milliseconds)
            self.raw.display(data, (-focused.input_limit, focused.input_limit))
            self.raw.note.setText(f"全幅 ±{focused.input_limit:.4g}    ·    虚线为定位点的预测到时")
        finally:
            self._linking = False
        self._display()

    def snapshot(self):
        return Result(self.name, self.data, self.focused, self.depth, bool(self.fields.checkedId()), self.pin)

    def set_depth(self, index):
        self.depth = bool(index)
        self._display()

    def _display(self, *_):
        if self.focused is None:
            return
        result = self.snapshot()
        self.y, ylabel = result.y_axis
        values, levels, palette, _ = result.field
        self._linking = True
        try:
            self.output.axes("测线距离 (m)", ylabel)
            self.output.grid(self.x, self.y)
            self.output.set_palette(palette)
            self.output.display(values, levels)
        finally:
            self._linking = False
        self._sync(self.raw.vb, self.raw.vb.viewRange())
        prefix = "包络峰值 " if result.envelope else "全幅 ±"
        self.output.note.setText(f"{prefix}{levels[1]:.4g}    ·    恒速 {self.focused.image.velocity:g} m/s")
        self.pick(self.pin)

    def reset(self):
        self.raw.reset()
        self.output.reset()

    def _indices(self, point, axis):
        j = round(point.x()/self.x[1])
        i = round(point.y()/axis[1])
        if 0 <= i < len(axis) and 0 <= j < len(self.x):
            return i, j
        return None

    def _clicked(self, event):
        if not self.isEnabled() or self.focused is None or event.double():
            return
        p = event.scenePos()
        if not self.output.vb.sceneBoundingRect().contains(p):
            return
        if event.button() == Qt.RightButton:
            self.pick(None)
        elif event.button() == Qt.LeftButton:
            self.pick(self._indices(self.output.vb.mapSceneToView(p), self.y))

    def pick(self, index):
        self.pin = index
        self.clear.setEnabled(index is not None)
        self._probe(index)
        self.changed.emit()

    def _hover(self, view, point):
        if self.focused is None or not self.isEnabled():
            return
        if point is None:
            self._probe(self.pin)
        elif view is self.output:
            self._probe(self._indices(point, self.y))
        else:
            index = self._indices(point, self.milliseconds)
            if index is None:
                self._probe(self.pin)
            else:
                i, j = index
                self.raw.point(self.x[j], self.time[i]*1000.)
                self.reading.emit(f"输入    ·    x {self.x[j]:g} m    ·    t {self.time[i]*1000:g} ms"
                                  f"    ·    振幅 {self.data[i, j]:.5g}")

    def _probe(self, index):
        for panel in (self.raw, self.output):
            for cursor in panel.cursors:
                cursor.hide()
        if index is None:
            for ring in self.marker:
                ring.clear()
            self.curve.setData([], [])
            self.reading.emit("")
            return
        i, j = index
        x, time = self.x[j], self.time[i]
        image = self.focused.image
        for ring in self.marker:
            ring.setData([x], [self.y[i]])
        self.curve.setData(self.x, image.diffraction(x, time)*1000.)
        data = self.focused.envelope if self.fields.checkedId() else image.values
        unit = "包络" if self.fields.checkedId() else "振幅"
        self.reading.emit(f"x {x:g} m    ·    t₀ {time*1000:g} ms    ·    z {time*image.velocity/2:g} m"
                          f"    ·    {unit} {data[i, j]:.5g}")
