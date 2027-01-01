"""Time-section selection and plot cards shared by stand-alone processing tools."""
from __future__ import annotations

from dataclasses import dataclass

import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, icons, render, style
from .analysis_plots import HeatmapPlot, restyle_plots
from .motion import roll
from .tool_catalog import SECTION_TOOLS
from .volume import SeisVolume
from .widgets import ElidedLabel

Qt = QtCore.Qt


@dataclass(frozen=True)
class TimeSection:
    volume: SeisVolume
    mode: str
    position: int
    name: str

    @property
    def data(self):
        return self.volume.slice_view(self.mode, self.position)

    @property
    def scales(self):
        return calibration.axes(self.volume, self.mode)

    @property
    def key(self):
        return id(self.volume.data), self.volume.sampling_key(), self.mode, self.position


@dataclass(frozen=True)
class ExtractedSection:
    data: object
    scales: tuple
    name: str
    description: str


def current_section(host, inspector=None, *, traces, samples):
    """Read the displayed time slice without writing local position into the workspace."""
    idx = inspector.section_source() if inspector is not None else host.active
    if not 0 <= idx < len(host.datasets):
        return None
    ds = host.datasets[idx]
    vol = ds.vol
    mode = inspector.section_mode(ds) if inspector is not None else ds.mode
    if mode == "time" or (vol.nr if mode == "shot" else vol.ns) < traces:
        mode = "shot" if vol.nr >= traces else "recv"
    if (vol.nr if mode == "shot" else vol.ns) < traces or vol.nt < samples:
        host.status.notify(f"当前工具至少需要 {traces} 道、每道 {samples} 个采样点。")
        return None
    if inspector is None:
        position = ds.pos[mode]
    else:
        nav = inspector.processing.navigation if inspector.processing else inspector.navigation
        position = nav.position(ds, mode)
    name = f"{ds.display_name}    ·    {'S' if mode == 'shot' else 'R'} = {position}"
    return TimeSection(vol, mode, position, name)


def open_tool(host, key, factory, inspector=None, *, sample=False):
    """Open one instance using the section shown by the calling window."""
    attr = f"_{key}_window"
    existing = getattr(host, attr, None)
    if existing is not None and existing.isWindow():
        existing.raise_()
        existing.activateWindow()
        return existing
    host.tools.flush_seek()
    host._stop()
    source = None
    if not sample:
        traces, samples = SECTION_TOOLS[key]
        if key == "migration" and inspector is not None and inspector.current_tool_key() == "zero_offset":
            source = inspector.zero_offset.migration_source(traces, samples)
        else:
            source = current_section(host, inspector, traces=traces, samples=samples)
        if source is None:
            return
        if key in ("shearlet", "velocity"):
            slot = inspector.section_source() if inspector else host.active
            if inspector is None:
                host.open_analysis()
                inspector = host._analysis
            if inspector is None:
                return
            return inspector.open_processing(key, slot, source)
    dialog = factory(host, inspector or host, source)
    setattr(host, attr, dialog)
    dialog.finished.connect(lambda: setattr(host, attr, None))
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.open()
    return dialog


def label(text, name="Hint"):
    widget = QtWidgets.QLabel(text)
    widget.setObjectName(name)
    widget.setTextFormat(Qt.PlainText)
    return widget


class OptionDrawer(QtWidgets.QWidget):
    """Slide a full-size settings card above live charts without squeezing its rows."""
    progress = QtCore.Signal(float)

    def __init__(self, layout, button, card):
        super().__init__()
        self.button = button
        self.card = card
        self.card.setParent(self)
        self.card.hide()
        self.fade = QtWidgets.QGraphicsOpacityEffect(self.card)
        self.card.setGraphicsEffect(self.fade)
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setIconSize(QtCore.QSize(13, 13))
        self.button.toggled.connect(self._toggle)
        self.animation = QtCore.QVariantAnimation(self)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.setDuration(style.MOTION["reveal"])
        self.animation.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        self.animation.valueChanged.connect(self._update)
        self.animation.finished.connect(self._settle)
        # The gap is part of the animation, including the very first and last pixel.
        self.stack = QtWidgets.QVBoxLayout()
        self.stack.setSpacing(0)
        layout.addLayout(self.stack, 1)
        self.stack.addWidget(self)
        self.setFixedHeight(0)
        self.restyle()

    def restyle(self):
        t = self.animation.currentValue()
        ink = style.ON_ACCENT if self.button.isChecked() else style.TEXT_DIM
        arrow = icons.chevron(13, ink, down=False, rotation=90*t)
        self.button.setIcon(QtGui.QIcon(arrow))

    def _toggle(self, expanded):
        if expanded:
            self.card.show()
        self.card.setAttribute(Qt.WA_TransparentForMouseEvents, not expanded)
        roll(self.animation, expanded, instant=not self.isVisible())
        if self.animation.state() != QtCore.QAbstractAnimation.Running:
            self._settle()

    def _update(self, t):
        self.restyle()
        self.fade.setOpacity(t)
        self.setFixedHeight(round(t * (self.card.sizeHint().height()+8)))
        self.progress.emit(t)

    def _settle(self):
        self.card.setVisible(self.button.isChecked())
        self._update(float(self.button.isChecked()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height = self.card.sizeHint().height()
        self.card.setGeometry(0, round((self.height()-height-8)*.12), self.width(), height)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.animation.state() == QtCore.QAbstractAnimation.Running:
            roll(self.animation, self.button.isChecked(), instant=True)
            self._settle()


class SectionDialog(QtWidgets.QDialog):
    """Refresh theme-bound graphics without rebuilding the data or the view."""

    def __init__(self, parent):
        super().__init__(parent)
        self.embedded = bool(parent.property("processingWorkspace"))

    def mount(self):
        if self.embedded:
            self.setWindowFlags(Qt.Widget)
            self.layout().setContentsMargins(0, 0, 0, 0)
            self.layout().setSpacing(6)

    def restyle(self):
        restyle_plots(self)
        for drawer in self.findChildren(OptionDrawer):
            drawer.restyle()
        for panel in self.findChildren(ImagePanel):
            panel.missing.setBrush(pg.mkBrush(style.CARD))


class ImagePanel(HeatmapPlot):
    def __init__(self, title, x, y, palette, *, score=False):
        super().__init__()
        self.setAccessibleName(title)
        self.axes(x, y)
        self.vb.invertY()
        self.missing = QtWidgets.QGraphicsRectItem()
        self.missing.setPen(pg.mkPen(None))
        self.missing.setBrush(pg.mkBrush(style.CARD))
        self.missing.setZValue(-2)
        self.addItem(self.missing, ignoreBounds=True)
        self.image = pg.ImageItem(axisOrder="row-major")
        self.addItem(self.image)
        self.setMinimumSize(190, 118)
        self.getAxis("left").setWidth(66)
        self.card = QtWidgets.QFrame()
        self.card.setObjectName("Panel")
        column = QtWidgets.QVBoxLayout(self.card)
        column.setContentsMargins(8, 7, 8, 6)
        column.setSpacing(6)
        head = self.head = QtWidgets.QHBoxLayout()
        head.addStrut(28)
        self.title_label = label(title, "SectionTitle")
        head.addWidget(self.title_label)
        head.addStretch()
        if score:
            head.addWidget(label("0"))
        self.strip = QtWidgets.QLabel()
        self.set_palette(palette)
        head.addWidget(self.strip)
        if score:
            head.addWidget(label("1"))
        column.addLayout(head)
        self.pages = QtWidgets.QStackedWidget()
        self.pages.addWidget(self)
        column.addWidget(self.pages, 1)
        self.note = ElidedLabel(tip_if_elided=True)
        self.note.setObjectName("Hint")
        self.note.setFixedHeight(22)
        column.addWidget(self.note)

    def fit_short_screen(self, compact):
        """Keep the axes inside their card and expose the full note on hover."""
        column = self.card.layout()
        column.setContentsMargins(*((6, 3, 6, 3) if compact else (8, 7, 8, 6)))
        column.setSpacing(2 if compact else 6)
        for i in range(self.pages.count()):
            self.pages.widget(i).setMinimumHeight(92 if compact else 118)
        self.note.setVisible(not compact)
        if compact:
            self.title_label.installEventFilter(self)
        else:
            self.title_label.removeEventFilter(self)

    def eventFilter(self, obj, event):
        if (event.type() == QtCore.QEvent.ToolTip and obj is self.title_label
                and self.note.isHidden() and self.note.full_text()):
            QtWidgets.QToolTip.showText(event.globalPos(), self.note.full_text(), obj)
            return True
        return super().eventFilter(obj, event)

    def set_palette(self, palette):
        self.image.setLookupTable(render.lut(palette))
        strip = render.gradient_strip(palette, 64)
        image = QtGui.QImage(strip.data, 64, 1, strip.strides[0] or 256, QtGui.QImage.Format_RGBA8888)
        self.strip.setPixmap(QtGui.QPixmap.fromImage(image).scaled(64, 7))
        for cursor in self.cursors:
            ink = "#344758" if palette == "seismic" else "#ffed9c"
            cursor.setPen(pg.mkPen(ink, width=1, style=Qt.DashLine))

    def grid(self, x, y):
        dx, dy = x[1]-x[0], y[1]-y[0]
        self.rectangle = QtCore.QRectF(x[0]-dx/2, y[0]-dy/2, len(x)*dx, len(y)*dy)
        self.bind_grid(self.accessibleName(), x, y, dx, dy)

    def display(self, data, levels):
        self.missing.setRect(self.rectangle)
        self.image.setImage(data, autoLevels=False, levels=levels)
        self.image.setRect(self.rectangle)


def overlay_curve(view, color, *, dashed=False):
    stroke = pg.mkPen(color, width=1.8, style=Qt.DashLine if dashed else Qt.SolidLine)
    item = pg.PlotCurveItem(pen=stroke, shadowPen=pg.mkPen("#1d2f46", width=3.5), antialias=True)
    item.setZValue(5)
    view.addItem(item, ignoreBounds=True)
    return item
