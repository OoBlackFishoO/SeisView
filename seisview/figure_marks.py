"""Annotation geometry is relative to a section, never to the page margins."""
from dataclasses import dataclass, replace
import math

from PySide6 import QtCore, QtGui

Point = QtCore.QPointF
Rect = QtCore.QRectF
Qt = QtCore.Qt


def clamp(v, lo=0., hi=1.):
    return min(hi, max(lo, v))


@dataclass(frozen=True)
class Mark:
    kind: str
    panel: int = 0
    # Arrow endpoints or opposite corners of the sampled rectangle.
    a: tuple = (.2, .2)
    b: tuple = (.34, .32)
    center: tuple = (.8, .8)
    color: str = "#00866B"
    width: float = 1.4
    head: float = 9.
    shape: str = "rect"
    zoom: float = 2.
    leader: bool = True
    group: int = 0

    def fit(self, aspect):
        if self.kind == "arrow":
            return self
        x, y = self.a
        u, v = self.b
        w, h = abs(u-x), abs(v-y)
        if self.shape == "circle":
            w = min(max(w, h/aspect), .95, .95/aspect)
            h = w*aspect
        # Keep the requested magnification, reducing the source if necessary.
        w = clamp(w, min(.025, .95/self.zoom), .95/self.zoom)
        h = clamp(h, min(.025, .95/self.zoom), .95/self.zoom)
        if self.shape == "circle":
            w = min(w, h/aspect)
            h = w*aspect
        left, top = clamp((x+u-w)/2, 0, 1-w), clamp((y+v-h)/2, 0, 1-h)
        cx, cy = self.center
        rw, rh = w*self.zoom/2, h*self.zoom/2
        return replace(self, a=(left, top), b=(left+w, top+h),
                       center=(clamp(cx, rw, 1-rw), clamp(cy, rh, 1-rh)))

    def geometry(self, area):
        def at(pos):
            return area.topLeft()+Point(pos[0]*area.width(), pos[1]*area.height())
        if self.kind == "arrow":
            return at(self.a), at(self.b)
        m = self.fit(area.width()/area.height())
        src = Rect(at(m.a), at(m.b))
        dst = Rect(0, 0, src.width()*m.zoom, src.height()*m.zoom)
        dst.moveCenter(at(m.center))
        return src, dst


def plot_area(plot, dest):
    page = plot.getPlotItem().sceneBoundingRect()
    view = plot.getViewBox().sceneBoundingRect()
    sx, sy = dest.width()/page.width(), dest.height()/page.height()
    return Rect(dest.x()+(view.x()-page.x())*sx, dest.y()+(view.y()-page.y())*sy,
                view.width()*sx, view.height()*sy)


def section_pixels(plot):
    """Reuse the color-mapped data, without ticks, annotation handles or other marks."""
    from pyqtgraph import ImageItem
    data = next(it.image for it in plot.getViewBox().addedItems if isinstance(it, ImageItem))
    h, w = data.shape[:2]
    # Keep an owning reference when the preview plot is destroyed.
    return QtGui.QImage(data.data, w, h, data.strides[0], QtGui.QImage.Format.Format_RGBA8888)


def draw_mark(p, m, area, image, pt):
    p.save()
    try:
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        color = QtGui.QColor(m.color)
        width = max(.7, m.width*pt)
        pen = QtGui.QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        a, b = m.geometry(area)
        if m.kind == "arrow":
            length = QtCore.QLineF(a, b).length()
            if length < .01:
                return
            along = (b-a)/length
            size = min(length*.85, max(width*1.7, m.head*pt))
            side = Point(-along.y(), along.x()) * (size*.39)
            base = b - along*size
            p.drawLine(a, base + along*(size*.2))
            p.setBrush(color)
            p.setPen(Qt.NoPen)
            p.drawPolygon(QtGui.QPolygonF([b, base+side, base-side]))
            return

        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        oval = m.shape != "rect"
        if m.leader and not a.intersects(b):
            delta = b.center()-a.center()
            def edge(box, direction):
                x, y = delta.x()/box.width(), delta.y()/box.height()
                factor = math.hypot(x, y) if oval else max(abs(x), abs(y))
                return box.center()+delta*(direction*.5/factor)
            p.setPen(QtGui.QPen(color, max(.6, width*.65), Qt.DashLine))
            p.drawLine(edge(a, 1), edge(b, -1))
            p.setPen(pen)
        crop = Rect((a.x()-area.x())/area.width()*image.width(),
                    (a.y()-area.y())/area.height()*image.height(),
                    a.width()/area.width()*image.width(), a.height()/area.height()*image.height())
        # Qt SVG does not reliably honor painter clip paths. Apply the oval mask
        # to just the inset pixels so borders, arrows and text stay vector paths.
        if oval:
            w, h = max(1, round(b.width())), max(1, round(b.height()))
            mask = QtGui.QImage(w, h, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            mask.fill(Qt.transparent)
            mp = QtGui.QPainter(mask)
            try:
                mp.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
                mp.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
                mp.setPen(Qt.NoPen)
                mp.setBrush(Qt.white)
                mp.drawEllipse(Rect(0, 0, w, h))
                mp.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceIn)
                mp.drawImage(Rect(0, 0, w, h), image, crop)
            finally:
                mp.end()
            p.drawImage(b, mask)
        else:
            p.drawImage(b, image, crop)
        outline = p.drawEllipse if oval else p.drawRect
        outline(a)
        outline(b)
    finally:
        p.restore()
