"""Resolution-independent painting for analysis PNGs. No widgets or live view state."""
from collections.abc import Callable
from dataclasses import dataclass, field
import math

import numpy as np
from PySide6 import QtCore, QtGui

from . import render

Qt = QtCore.Qt
Rect = QtCore.QRectF
Color = QtGui.QColor
Point = QtCore.QPointF


@dataclass
class Stroke:
    x: np.ndarray
    y: np.ndarray
    color: str | int  # Fixed marker color, or a series index in the sheet palette.
    label: str = ""
    pattern: Qt.PenStyle = Qt.SolidLine
    symbol: str = ""
    outline: bool = False
    key: str = ""
    phase: bool = False


@dataclass
class Panel:
    title: str
    xlabel: str
    ylabel: str
    # Data coordinates of the outer pixel edges, in painting order.
    bounds: tuple
    values: np.ndarray | Callable[[], np.ndarray] | None = None
    levels: tuple = ()
    palette: str = ""
    unit: str = ""
    strokes: list[Stroke] = field(default_factory=list)
    integer_x: bool = False
    integer_y: bool = False
    image_x: tuple = ()
    missing_color: str = ""


@dataclass
class Table:
    headers: list
    rows: list
    reference: int = -1
    indices: tuple = ()


@dataclass
class Sheet:
    title: str
    source: str | tuple[str, ...]
    footer: str
    panels: list = field(default_factory=list)
    layout: str = "single"
    note: str = ""
    bare: bool = False
    paper: str = "#ffffff"
    ink: str = "#16283b"
    muted: str = "#465e74"
    colors: tuple = ("#007584", "#c3560b", "#8746ad", "#2754b4")


def _ticks(lo, hi, count, integer):
    lo, hi = sorted((lo, hi))
    target = max((hi-lo)/count, 1 if integer else 1.e-100)
    base = 10.**math.floor(math.log10(target))
    steps = (1, 2, 5, 10) if integer else (1, 2, 2.5, 5, 10)
    step = next(s*base for s in steps if s*base >= target*.999999)
    first = math.ceil(lo/step - 1.e-9)
    last = math.floor(hi/step + 1.e-9)
    for i in range(first, last+1):
        value = i*step
        yield value, f"{value:.{max(5, len(str(abs(i)))+2)}g}"


def _points(x, y, width):
    """Keep peaks in long curves. A nonfinite sample always breaks the line."""
    if len(x) <= 3*width:
        return x, y
    stride = math.ceil(len(x)/width)
    blocks = len(x)//stride
    a = y[:blocks*stride].reshape(blocks, stride)
    pairs = np.sort(np.stack([a.argmin(1), a.argmax(1)], axis=1), axis=1)
    indices = (pairs + np.arange(blocks)[:, None]*stride).ravel()
    indices = np.r_[0, indices, np.arange(blocks*stride, len(x)), len(x)-1].astype(int)
    return x[indices], y[indices]


def _phase_points(x, y):
    """Break a wrapped phase curve at the half-turn, not across zero."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    valid = np.isfinite(y[:-1]) & np.isfinite(y[1:])
    i = np.flatnonzero(valid & (np.abs(np.diff(y)) > 180.))
    if not len(i):
        return x, y
    edge = np.copysign(180., y[i])
    before = np.abs(edge - y[i])
    total = before + np.abs(-edge - y[i+1])
    # +180 and -180 at consecutive samples are the same direction. Split
    # their constant segment midway to preserve both signed endpoint values.
    fraction = np.divide(before, total, out=np.full_like(total, .5), where=total > 1e-10)
    crossing = x[i] + (x[i+1] - x[i])*fraction
    at = np.repeat(i+1, 3)
    angles = np.column_stack((edge, np.full_like(edge, np.nan), -edge))
    return np.insert(x, at, np.repeat(crossing, 3)), np.insert(y, at, angles.ravel())


def _raster(values, palette, levels, background):
    rgba = render.to_rgba(values, palette, levels, missing_color=Color(background).getRgb())
    h, w = rgba.shape[:2]
    return QtGui.QImage(rgba.data, w, h, rgba.strides[0],
                        QtGui.QImage.Format_RGBA8888).copy()


class Canvas:
    def __init__(self, painter, sheet):
        self.p, self.s = painter, sheet
        self.labels = []
        self.rule = Color(sheet.muted)
        self.rule.setAlpha(78)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing)

    def text(self, rect, text, size=34, color=None, align=Qt.AlignLeft, bold=False):
        self.labels.append((self.p.transform(), rect, str(text), size, color or self.s.ink, align, bold))

    def line(self, x, y, u, v, color, width=2):
        self.p.setPen(QtGui.QPen(Color(color), width))
        self.p.drawLine(Point(x, y), Point(u, v))

    def stroke_color(self, stroke):
        value = stroke.color
        return Color(value if isinstance(value, str) else self.s.colors[value])

    def header(self, w):
        """Keep the legend in one row above all panels, even for stacked plots."""
        s = self.s
        legend = [stroke for item in s.panels if isinstance(item, Panel)
                  for stroke in item.strokes if stroke.label]
        if s.bare and not legend:
            return 24
        left = 76
        if not s.bare:
            self.text(Rect(left, 18, 485, 84), s.title, 53, bold=True)
            left += 510
        if s.layout == "table":
            return 126  # File names align with columns in table().
        if legend:
            labels = [stroke.key if s.bare else stroke.label for stroke in legend]
        else:
            labels = (s.source,) if isinstance(s.source, str) else s.source
        if labels:
            cell = (w-left-74)/len(labels)
            width = min(380 if s.bare else 860, cell)
            start = (w-width*len(labels))/2 if s.bare else w-74-width*len(labels)
            for j, label in enumerate(labels):
                x = start+j*width
                pad = 0
                if legend:
                    stroke = legend[j]
                    self.p.setPen(QtGui.QPen(self.stroke_color(stroke), 6, stroke.pattern))
                    self.p.drawLine(Point(x+22, 62), Point(x+122, 62))
                    pad = 145
                self.text(Rect(x+pad, 22, width-pad-10, 76), label, 36, s.ink if legend else s.muted,
                          Qt.AlignLeft if legend else Qt.AlignRight)
        return 126

    def paint(self, w, h, check):
        s = self.s
        top = self.header(w)
        bottom = h-18
        if not s.bare:
            bottom -= 92
            # A separate, removable margin. No captions or file names between plots.
            size = 38 if w >= 3200 else 34
            if s.note:
                if w < 3200:
                    bottom -= 56
                    self.text(Rect(72, bottom+70, w-144, 60), s.note, size, s.ink)
                else:
                    self.text(Rect(w*.5, bottom+16, w*.5-76, 66), s.note, size,
                              s.ink, Qt.AlignRight)
            width = w*.5-90 if s.note and w >= 3200 else w-144
            self.text(Rect(72, bottom+16, width, 66), s.footer, size, s.muted)
        for item, area in zip(s.panels, _areas(s, w, top, bottom)):
            check()
            if isinstance(item, Table):
                self.table(item, area)
            else:
                self.chart(item, area)

    def table(self, table, area):
        """Three horizontal rules. Keep the reference identifiable in monochrome."""
        paired = self.s.layout == "pair"
        # Place the measurement table beside the plot at a comfortable row pitch.
        # A sparse two-column table should never stretch to the full panel height.
        center = area.center().y() - (44 if paired else 0)
        columns = len(table.headers)-1
        width = min(area.width()-100, 1380 if paired else 1300+460*columns)
        first = width*(.37 if paired else .24 if columns >= 3 else .34)
        stride = (width-first)/columns
        pitch = min(142 if paired else 116, (area.height()-92)/(len(table.rows)+1.12))
        height = pitch*(len(table.rows)+1.12)
        left = area.center().x()-width/2
        top = center-height/2
        middle = top+1.12*pitch
        for y, thickness in ((top, 6), (middle, 3), (top+height, 6)):
            self.line(left, y, left+width, y, self.s.ink, thickness)
        for i, row in enumerate([table.headers, *table.rows]):
            y = top if not i else middle+(i-1)*pitch
            for j, value in enumerate(row):
                x = left if not j else left+first+(j-1)*stride
                cell = Rect(x, y, stride if j else first, pitch if i else 1.12*pitch)
                if not i and j and table.indices:
                    if not self.s.bare:
                        self.text(Rect(x+14, 22, stride-28, 76), self.s.source[j-1], 36,
                                  self.s.muted, Qt.AlignCenter)
                    value = f"数据 {table.indices[j-1]+1}"
                    if j == table.reference and columns > 1:
                        value += "（基准）"
                self.text(cell.adjusted(34, 0, -34, 0), value, 46 if i else 48,
                          align=Qt.AlignCenter if j else Qt.AlignLeft, bold=not i)

    def chart(self, item, area):
        top = 72 if item.values is not None or item.title else 38
        if item.title:
            self.text(Rect(area.x()+222, area.y(), area.width()-472, 64),
                      item.title, 40, align=Qt.AlignCenter, bold=True)
        reserve = item.values is not None or self.s.layout == "timefreq"
        frame = area.adjusted(222, top, -250 if reserve else -114, -159)
        x0, x1, y0, y1 = item.bounds
        sx, sy = frame.width()/(x1-x0), frame.height()/(y1-y0)
        l, r, t, b = frame.left(), frame.right(), frame.top(), frame.bottom()
        if item.values is not None:
            # Preserve sample boundaries and avoid averaging across missing values.
            values = item.values() if callable(item.values) else item.values
            sy_step, sx_step = (max(1, math.ceil(n/3600)) for n in values.shape)
            im = _raster(values[::sy_step, ::sx_step], item.palette, item.levels,
                         item.missing_color or self.s.paper)
            target = Rect(frame)
            if item.image_x:
                target.setLeft(l+(item.image_x[0]-x0)*sx)
                target.setRight(l+(item.image_x[1]-x0)*sx)
            self.p.drawImage(target, im)
            self.colorbar(item, Rect(r+39, t, 34, b-t))
        for value, label in _ticks(x0, x1, max(2, int((r-l)/205)), item.integer_x):
            u = l+(value-x0)*sx
            if item.values is None:
                self.line(u, t, u, b, self.rule, 1)
            self.line(u, b, u, b+12, self.s.muted)
            self.text(Rect(u-100, b+14, 200, 53), label, 31, self.s.muted, Qt.AlignCenter)
        ticks = _ticks(y0, y1, max(2, int((b-t)/119)), item.integer_y)
        if any(s.phase for s in item.strokes):
            ticks = ((v, str(v)) for v in (-180, -90, 0, 90, 180))
        for value, label in ticks:
            v = t+(value-y0)*sy
            if item.values is None:
                self.line(l, v, r, v, self.rule, 1)
            self.line(l-12, v, l, v, self.s.muted)
            self.text(Rect(l-169, v-30, 147, 60), label, 30, self.s.muted, Qt.AlignRight)
        self.text(Rect(l, b+69, r-l, 63), item.xlabel, 36, align=Qt.AlignCenter)
        self.p.save()
        self.p.translate(area.x()+29, b)
        self.p.rotate(-90)
        self.text(Rect(0, -28, b-t, 56), item.ylabel, 36, align=Qt.AlignCenter)
        self.p.restore()
        self.p.setPen(QtGui.QPen(Color(self.s.muted), 2))
        self.p.drawRect(frame)
        self.p.save()
        self.p.setClipRect(frame.adjusted(-2, -2, 2, 2))
        for stroke in item.strokes:
            self.stroke(stroke, frame, x0, y0, sx, sy)
        self.p.restore()

    def colorbar(self, item, rect):
        lo, hi = item.levels
        ramp = np.linspace(hi, lo, 256)[:, None]
        self.p.drawImage(rect, _raster(ramp, item.palette, (lo, hi), self.s.paper))
        x = rect.right()
        self.text(Rect(x-40, rect.y()-61, 195, 54), item.unit, 30, bold=True)
        for k in range(5):
            y = rect.y()+rect.height()*k/4
            value = hi+(lo-hi)*k/4
            self.line(x, y, x+10, y, self.s.muted)
            self.text(Rect(x+17, y-28, 158, 56), f"{value:.4g}", 29, self.s.muted)

    def stroke(self, stroke, frame, x0, y0, sx, sy):
        x, y = np.asarray(stroke.x), np.asarray(stroke.y)
        if not stroke.symbol and not stroke.outline:
            # Clip increasing x only. A vertical stack trace is ordered by y.
            if len(x) > frame.width()*3 and np.all(x[1:] >= x[:-1]):
                first, end = np.searchsorted(x, [x0, x0+frame.width()/sx])
                visible = slice(max(0, first-1), end+1)
                x, y = x[visible], y[visible]
            x, y = _points(x, y, int(frame.width()))
            if stroke.phase:
                x, y = _phase_points(x, y)
        u = frame.left()+(x.astype(float)-x0)*sx
        v = frame.top()+(y.astype(float)-y0)*sy
        path = QtGui.QPainterPath()
        start = True
        for a, b in zip(u, v):
            if not math.isfinite(a) or not math.isfinite(b):
                start = True
            elif stroke.symbol:
                radius = {"dot": 6, "ring": 16, "peak": 12}[stroke.symbol]
                path.addEllipse(Point(a, b), radius, radius)
            elif start:
                path.moveTo(a, b)
                start = False
            else:
                path.lineTo(a, b)
        p = self.p
        if stroke.outline:
            p.setPen(QtGui.QPen(Color("#192941"), 10, stroke.pattern))
            p.drawPath(path)
        if stroke.symbol in ("dot", "peak"):
            p.fillPath(path, self.stroke_color(stroke))
        else:
            p.setPen(QtGui.QPen(self.stroke_color(stroke), 6 if stroke.outline else 4, stroke.pattern,
                                 Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)


def _areas(sheet, w, top, bottom):
    region = Rect(36, top, w-72, bottom-top)
    layout = sheet.layout
    if layout in ("timefreq", "stack"):
        split = region.height()*(.38 if layout == "timefreq" else .5)
        yield Rect(36, region.top(), region.width(), split)
        yield region.adjusted(0, split, 0, 0)
        return
    if layout == "pair_trace":
        wave = region.adjusted(0, region.height()*.66, 0, 0)
        region.setBottom(wave.top())
    rows = 2 if layout == "grid" else 1
    cols = 3 if layout == "pair_trace" else len(sheet.panels)//rows
    width, height = region.width()/cols, region.height()/rows
    for i in range(cols*rows):
        yield Rect(36+i%cols*width, region.top()+i//cols*height, width, height)
    if layout == "pair_trace":
        yield wave


SIZES = {"single": (2400, 1730), "portrait": (1800, 2400), "stack": (3200, 2430),
         "timefreq": (3200, 2640), "pair": (3600, 2100), "triple": (4560, 1990),
         "pair_trace": (4560, 2880), "grid": (3800, 3600), "table": (3200, 1560)}


def paint_layers(sheet, check=lambda: None):
    w, h = SIZES[sheet.layout]
    image = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
    if image.isNull():
        raise MemoryError("内存不足，无法创建分析图。")
    image.fill(Color(sheet.paper))
    painter = QtGui.QPainter(image)
    try:
        canvas = Canvas(painter, sheet)
        canvas.paint(w, h, check)
    finally:
        painter.end()
    return image, canvas.labels


def draw_labels(image, labels):
    """Keep Qt platform font resolution and glyph caches on the GUI thread."""
    with QtGui.QPainter(image) as painter:
        painter.setRenderHint(QtGui.QPainter.TextAntialiasing)
        for transform, rect, text, size, color, align, bold in labels:
            font = QtGui.QFont("Microsoft YaHei UI")
            font.setPixelSize(size)
            font.setBold(bold)
            painter.setTransform(transform)
            painter.setFont(font)
            painter.setPen(Color(color))
            width = painter.fontMetrics().horizontalAdvance(text)
            if width > rect.width():
                font.setPixelSize(max(22, int(size*rect.width()/width)))
                painter.setFont(font)
                text = painter.fontMetrics().elidedText(text, Qt.ElideMiddle, int(rect.width()))
            painter.drawText(rect, align | Qt.AlignVCenter, text)
