"""Transient same-sample readout for the main workspace's linked sections."""
from __future__ import annotations

from dataclasses import dataclass
import math

from PySide6 import QtCore, QtGui, QtWidgets

from . import style

Qt = QtCore.Qt


def amplitude(value, digits=6):
    if not math.isfinite(value):
        return "—"
    if 0 < abs(value) < .01:
        return f"{value:+.{digits-1}e}"
    return f"{value:+.{digits}g}"


@dataclass(frozen=True)
class Reading:
    source: int
    # Full-resolution indices, independent of viewport, display stride and AGC.
    indices: tuple[int, int, int]
    values: tuple[tuple[int, float, str], ...]
    coordinates: str = ""

    def tabular_text(self):
        """Preserve the original precision and leave invalid cells empty."""
        names = ["炮号 S", "道号 R", "采样点 T"]
        fields = [str(index) for index in self.indices]

        def append(name, value):
            names.append(name)
            fields.append(str(value) if math.isfinite(value) else "")

        for i, value, _ in self.values:
            append(f"数据 {i+1}", value)
        if len(self.values) == 2:
            (a, x, _), (b, y, _) = self.values
            append(f"差值 {b+1} − {a+1}", y-x)
        return "\t".join(names) + "\n" + "\t".join(fields)

    def draw(self, painter, bounds):
        """Leave the normal status geometry, tooltip and message timer intact."""
        metrics = painter.fontMetrics()
        title = " ".join(self.coordinates.split()) + "   原值" if self.coordinates else "同索引原值"
        s, r, t = self.indices
        short = f"S{s} R{r} T{t}点  原值" if self.coordinates else "原值"
        cells = [(str(i+1), value, ink) for i, value, ink in self.values]
        if len(cells) == 2:
            (a, first, _), (b, second, _) = cells
            cells.append((f"{b} − {a}", second-first, style.TEXT_DIM))
        headings = [metrics.horizontalAdvance(name) + 6 for name, _, _ in cells]
        # Reserve constant widths so signs, exponents and missing readings
        # never make adjacent values slide around during a sweep.
        for nameplate, digits, padding in ((title, 6, 16), (title, 5, 10), (short, 5, 8),
                                          (short, 4, 5), ("原值", 3, 4)):
            label_width = metrics.horizontalAdvance(nameplate) + padding
            span = metrics.horizontalAdvance(amplitude(-1.234567e-105, digits)) + padding
            available = (bounds.width() - label_width - sum(headings) + padding) // len(cells)
            if span <= available:
                break
            if digits == 3 and all(metrics.horizontalAdvance(amplitude(v, digits)) + padding <= available
                                   for _, v, _ in cells):
                span = available
                break
        else:
            # Even in a narrow window with file refresh actions, keep at least
            # the exact hovered sample available when the floating HUD is off.
            if not self.coordinates:
                return False
            value = next(v for i, v, _ in self.values if i == self.source)
            painter.setPen(QtGui.QColor(style.TEXT))
            painter.drawText(bounds, Qt.AlignVCenter | Qt.AlignLeft, short+"  "+amplitude(value))
            return True
        flags = Qt.AlignVCenter | Qt.AlignLeft
        rect = QtCore.QRect(bounds)
        painter.setPen(QtGui.QColor(style.TEXT_DIM))
        painter.drawText(rect, flags, nameplate)
        rect.setLeft(rect.x()+label_width)
        for (name, value, ink), width in zip(cells, headings):
            painter.setPen(QtGui.QColor(ink))
            painter.drawText(rect, flags, name)
            painter.setPen(QtGui.QColor(style.TEXT))
            painter.drawText(rect.adjusted(width, 0, 0, 0), flags, amplitude(value, digits))
            rect.setLeft(rect.x()+width+span)
        return True


class _Target(QtWidgets.QWidget):
    """Small hollow marker in viewport coordinates, outside the graphics scene."""

    def __init__(self, view):
        super().__init__(view.viewport())
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFixedSize(19, 19)

    def point_at(self, view, col, row, ink):
        rows, cols = view._full
        if not (0 <= col < cols and 0 <= row < rows):
            self.hide()
            return
        x0, x1, y0, y1 = view._extent
        location = QtCore.QPointF(x0+(col+.5)*(x1-x0)/cols, y0+(row+.5)*(y1-y0)/rows)
        scene = view.getViewBox().mapViewToScene(location)
        point = view.mapFromScene(scene)
        area = view.image_rect()
        if not area.contains(point):
            self.hide()
            return
        self.ink = ink
        self.move(point-self.rect().center())
        self.clip = area.translated(-self.pos())
        self.show()
        self.update()

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            painter.setClipRect(self.clip)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.translate(9.5, 9.5)
            for ink, width in (("#ffffff", 4.), ("#101a26", 3.), (self.ink, 1.25)):
                painter.setPen(QtGui.QPen(QtGui.QColor(ink), width))
                painter.drawEllipse(QtCore.QPointF(), 5.5, 5.5)


class SectionProbe(QtCore.QObject):
    """Sample only compatible, visible slices. Never change a pick or a viewport."""

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.current = None
        self.pending = None
        self.timer = QtCore.QTimer(self, singleShot=True, interval=15)
        self.timer.timeout.connect(self._flush)

    def invalidate(self, *_):
        # A stationary pointer no longer identifies the same cell after zoom,
        # a seek or a layout change. Clear the original HUD as well.
        for panel in self.host.panels:
            if not panel.hover.isHidden():
                panel.reset_hover()
        self.clear()

    def clear(self, *_):
        self.pending = None
        self.timer.stop()
        if self.current is None:
            return
        self.current = None
        if self.host.status.reading is None:
            return
        self.host.status.set_reading(None)
        for panel in self.host.panels:
            if hasattr(panel, "_probe_target"):
                panel._probe_target.hide()

    def move(self, source, indices, coordinates=""):
        h = self.host
        # Synchronized panels share raw readings even when markers are off.
        # Independent panels can still be probed if they show the same grid.
        sync = (len(h.datasets) > 1 and h.section_grid.detail is None
                and (h.chk_sync.isChecked() or h.chk_probe.isChecked()))
        if (h._timer.isActive() or h._drag or h._import_busy or h._restoring
                or h._window_anim_running() or h._layout_animating() or h._left_animating):
            self.clear()
            return False
        self.pending = source, indices, coordinates, sync
        if not self.timer.isActive():
            self._flush()
        return self.current is not None and bool(coordinates)

    def copy_text(self):
        self._flush()  # The last mouse move may still be waiting for its frame.
        if self.current is None or self.host._timer.isActive():
            return ""
        return self.current.tabular_text()

    def _flush(self):
        if self.pending is None:
            return
        from .view2d import screen_line_colors
        h = self.host
        source, indices, coordinates, sync = self.pending
        self.pending = None
        if (source >= len(h.datasets) or len(h.datasets) != len(h.panels) or
                not h.panels[source].view.isVisible() or h._timer.isActive()):
            self.clear()
            return
        a = h.datasets[source]
        s, r, t = indices
        if not (0 <= s < a.vol.ns and 0 <= r < a.vol.nr and 0 <= t < a.vol.nt):
            self.clear()
            return
        colors = screen_line_colors()
        targets = [source]
        if sync:
            from .quality import mismatch
            targets = [i for i, ds in enumerate(h.datasets)
                       if i == source or (h.panels[i].view.isVisible() and not mismatch(a, ds))]
        values = tuple((i, float(h.datasets[i].vol.data[s, r, t]), colors[i % len(colors)])
                       for i in targets)
        self.current = Reading(source, indices, values, coordinates)
        reading = self.current if len(values) > 1 or coordinates else None
        changed = h.status.reading != reading
        if changed:
            h.status.set_reading(reading)
        if changed and h.chk_probe.isChecked() and len(h.datasets) > 1:
            col, row = (s if a.mode == "recv" else r), (s if a.mode == "time" else t)
            linked = {i: ink for i, _, ink in values if i != source or coordinates}
            for i, panel in enumerate(h.panels):
                if i in linked:
                    if not hasattr(panel, "_probe_target"):
                        panel._probe_target = _Target(panel.view)
                    panel._probe_target.point_at(panel.view, col, row, linked[i])
                elif hasattr(panel, "_probe_target"):
                    panel._probe_target.hide()
        # Apply the first move straight away. Coalesce high-rate pointer events
        # but always display the final sample when the pointer stops moving.
        self.timer.start()
