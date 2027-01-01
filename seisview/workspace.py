"""右侧工作区容器与内容面板标题行。"""

from __future__ import annotations

from contextlib import contextmanager

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style
from .widgets import SectionLabel


@contextmanager
def defer_plot_layouts(holders):
    """Let splitters move empty holders, then resize each live plot only once."""
    layouts = [w.layout() for w in holders if w.layout().isEnabled()]
    for layout in layouts:
        layout.setEnabled(False)
    try:
        yield
    finally:
        for layout in layouts:
            layout.setEnabled(True)
            layout.invalidate()
            layout.activate()


class WorkspaceStatus(QtWidgets.QLabel):
    """Keep brief results readable while playback updates the coordinates."""

    def __init__(self):
        super().__init__("就绪")
        self.setTextFormat(QtCore.Qt.PlainText)
        self._context = ("就绪", "")
        self.reading = None
        self._expiry = QtCore.QTimer(self, singleShot=True)
        self._expiry.timeout.connect(self._restore)

    def setText(self, text):
        self._expiry.stop()
        super().setText(text)
        self.setToolTip("")

    def set_context(self, text, tip=""):
        self._context = (text, tip)
        if not self._expiry.isActive():
            self._restore()

    def _restore(self):
        text, tip = self._context
        super().setText(text)
        self.setToolTip(tip)

    def notify(self, message, duration=3500):
        self.setText(message)
        self.setToolTip(message)
        self._expiry.start(duration)

    def set_reading(self, reading):
        self.reading = reading
        self.update()

    def can_show_coordinates(self):
        """A temporary notice needs the full width until it expires."""
        return self.contentsRect().width() > 380 and not self._expiry.isActive()

    def paintEvent(self, event):
        if self._expiry.isActive():
            rect = self.contentsRect()
            shown = self.fontMetrics().elidedText(self.text(), QtCore.Qt.ElideMiddle, rect.width())
            with QtGui.QPainter(self) as painter:
                painter.setPen(QtGui.QColor(style.ACCENT))
                painter.drawText(rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, shown)
            return
        if self.reading is not None:
            with QtGui.QPainter(self) as painter:
                if self.reading.draw(painter, self.contentsRect()):
                    return
        super().paintEvent(event)


class CompactReading(QtWidgets.QLabel):
    """Fit a waveform legend or peak readout without clipping a number in half."""

    def __init__(self, short=""):
        super().__init__()
        self.short = short
        self._reserve = short
        self.setTextFormat(QtCore.Qt.PlainText)

    def minimumSizeHint(self):
        return QtCore.QSize(self.fontMetrics().horizontalAdvance(self._reserve),
                            self.fontMetrics().height())

    def paintEvent(self, event):
        fm = self.fontMetrics()
        r = self.contentsRect()
        if fm.horizontalAdvance(self.text()) <= r.width():
            super().paintEvent(event)
        elif self.short and fm.horizontalAdvance(self.short) <= r.width():
            with QtGui.QPainter(self) as p:
                p.setPen(self.palette().color(QtGui.QPalette.WindowText))
                p.drawText(r, self.alignment(), self.short)


class _FixedControls(QtWidgets.QWidget):
    """Reuse stationary controls while Windows reallocates the backing store.

    Leave the live filename, playhead or status cell uncovered. The two ends
    move with their own edges and never scale text, icons or the color legend.
    """
    def __init__(self, area, stretch=None):
        super().__init__(area)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.stretch = stretch
        self.frame = area.grab()
        self.original = area.size()
        self.setGeometry(area.rect())
        if stretch is not None:
            self.start, self.end = self._ends()
            self._clip()
        area.installEventFilter(self)
        self.show()

    def _ends(self):
        left = self.stretch.mapTo(self.parentWidget(), QtCore.QPoint()).x()
        return left, self.parentWidget().width() - left - self.stretch.width()

    def _clip(self):
        self.setMask(QtGui.QRegion(0, 0, self.start, self.height()) |
                     QtGui.QRegion(self.width()-self.end, 0, self.end, self.height()))

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize:
            if (obj.height() != self.original.height() or
                    (self.stretch is None and obj.width() != self.original.width()) or
                    (self.stretch is not None and self._ends() != (self.start, self.end))):
                # Narrow transport bars may wrap or drop the legend mid-flight.
                self.hide()
            elif self.stretch is not None:
                self.setGeometry(obj.rect())
                self._clip()
        return False

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            painter.fillRect(self.rect(), QtGui.QColor(style.BG))
            if self.stretch is None:
                painter.drawPixmap(0, 0, self.frame)
                return
            painter.setClipRect(0, 0, self.start, self.height())
            painter.drawPixmap(0, 0, self.frame)
            painter.setClipRect(self.width()-self.end, 0, self.end, self.height())
            painter.drawPixmap(self.width()-self.original.width(), 0, self.frame)

    def release(self):
        self.parentWidget().removeEventFilter(self)
        self.hide()
        self.deleteLater()


class ResizePreview(QtWidgets.QWidget):
    """A temporary preview for sidebar motion, never retained during playback."""

    @classmethod
    def attach(cls, host, animation):
        area = host.work_host
        # Live GL surfaces must keep their own compositor and framebuffer.
        if (area.isVisible() and area.layout().isEnabled() and animation.duration()
                and not host._timer.isActive() and not host._content_shown.get("right")):
            preview = cls(area, animation)
            if host._left_animating:
                preview.cache_controls(host)

    def __init__(self, area, animation, frame=None):
        super().__init__(area)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.frame = frame if frame is not None else area.grab()
        self.controls = []
        area.layout().setEnabled(False)
        self.animation = animation
        area._preview = self
        area.installEventFilter(self)
        for view in area.findChildren(QtWidgets.QGraphicsView):
            view.viewport().installEventFilter(self)
        self.setGeometry(area.rect())
        self.show()
        animation.stateChanged.connect(self._state)

    def cache_controls(self, host):
        for widget, gap in ((host.left_content, None),
                            (host.file_label.parentWidget(), host.file_label),
                            (host.tools, host.playhead),
                            (host.status.parentWidget(), host.status)):
            if (widget.isVisible() and (gap is None or gap.isVisible())
                    and widget.width()*widget.height()*widget.devicePixelRatioF()**2 <= 2_000_000):
                self.controls.append(_FixedControls(widget, gap))

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            painter.drawPixmap(self.rect(), self.frame)

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize and obj is self.parentWidget():
            self.setGeometry(obj.rect())
        elif event.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.Wheel) and self.isVisible():
            self.finish()
        return False

    def finish(self):
        self.animation.setCurrentTime(self.animation.duration())

    def _state(self, state, previous):
        # Stopped also covers reversal, clearing data and replacing the splitter.
        if state == QtCore.QAbstractAnimation.Stopped:
            area = self.parentWidget()
            for control in self.controls:
                control.release()
            self.controls.clear()
            area._preview = None
            area.removeEventFilter(self)
            area.layout().setEnabled(True)
            area.layout().invalidate()
            area.layout().activate()
            self.hide()
            self.deleteLater()


class _PreviewAxes:
    """Stable-sized labels for the changing aspect ratio of a section preview."""
    def __init__(self, view):
        # Keep the displayed coordinates, including any zoom. SliceView uses
        # a downward-increasing time axis. Ask the live axes for their formats.
        self.font = QtWidgets.QApplication.font()
        self.font.setPixelSize(11 if style.compact else 12)
        metrics = QtGui.QFontMetrics(self.font)
        self.height = metrics.height()
        self.axes = []
        for side, (low, high) in zip(("bottom", "left"), view.viewRange()):
            axis = view.getAxis(side)
            ticks = axis.tickValues(low, high, 300)
            marks = []
            if ticks and high > low:
                spacing, values = ticks[0]
                for n, text in zip(values, axis.tickStrings(values, 1., spacing)):
                    marks.append(((n-low)/(high-low), text, metrics.horizontalAdvance(text)))
            title = view._axis_labels.get(side, "")
            self.axes.append((marks, title, metrics.horizontalAdvance(title)))

    def draw(self, painter, plot, data):
        painter.save()
        painter.setClipRect(plot)
        painter.setPen(QtGui.QColor(style.TEXT_DIM))
        painter.setFont(self.font)
        half = self.height/2
        for horizontal, (marks, title, width) in zip((True, False), self.axes):
            length = data.width() if horizontal else data.height()
            space = plot.bottom()-data.bottom() if horizontal else data.left()-plot.left()
            if space < 8:
                continue
            previous = -1.e6
            size = self.height if horizontal else max((m[2] for m in marks), default=0)
            if space >= size+3:
                for fraction, label, w in marks:
                    extent = w if horizontal else self.height
                    pos = length*fraction
                    if pos-extent/2 < previous+4:
                        continue
                    previous = pos+extent/2
                    if horizontal:
                        x = min(max(plot.left(), data.left()+pos-w/2), plot.right()-w)
                        y = data.bottom()+3
                    else:
                        x, y = data.left()-w-4, data.top()+pos-half
                    painter.drawText(QtCore.QRectF(x, y, w+1, self.height), QtCore.Qt.AlignCenter, label)
            if space >= size+self.height+5 and width <= length:
                painter.save()
                if horizontal:
                    painter.translate(data.center().x(), plot.bottom()-half-1)
                else:
                    painter.translate(plot.left()+half+1, data.center().y())
                    painter.rotate(-90)
                painter.drawText(QtCore.QRectF(-width/2-1, -half, width+2, self.height),
                                 QtCore.Qt.AlignCenter, title)
                painter.restore()
        painter.restore()


class GridPreview(ResizePreview):
    """Move the plots and reveal the trace on one clock, even in a fixed window."""

    @staticmethod
    def _rect(widget, root):
        return QtCore.QRectF(QtCore.QPointF(widget.mapTo(root, QtCore.QPoint())),
                             QtCore.QSizeF(widget.size()))

    @classmethod
    def _positions(cls, host):
        # Store panel positions relative to the grid. Its height varies as the
        # waveform opens and its width follows the outer window independently.
        grid = host.section_grid
        scale = QtGui.QTransform.fromScale(1/max(1, grid.width()), 1/max(1, grid.height()))
        tiles = [QtCore.QRectF() if w.isHidden() else scale.mapRect(cls._rect(w, grid))
                 for w in host.panel_holders]
        trace = cls._rect(host.trace_holder, host.work_tree) if host._content_shown["trace"] else None
        return tiles, trace

    @classmethod
    def _sections(cls, host):
        holder = host.slice_holder
        pixmap = holder.grab()
        dpr = pixmap.devicePixelRatio()
        scale = QtGui.QTransform.fromScale(dpr, dpr)
        tiles = [scale.mapRect(cls._rect(w, holder)) for w in host.panel_holders]
        return pixmap, tiles, [cls._insets(host, i) for i in range(len(tiles))]

    @staticmethod
    def _insets(host, i):
        """Logical margins around the seismic image, including title and shared axes."""
        holder = host.panel_holders[i]
        view = host.panels[i].view
        bounds = view.viewportTransform().mapRect(view.getViewBox().sceneBoundingRect())
        bounds.translate(view.viewport().mapTo(holder, QtCore.QPoint()))
        return tuple(max(0., x) for x in (bounds.left(), bounds.top(),
                                         holder.width()-bounds.right(), holder.height()-bounds.bottom()))

    @classmethod
    def capture(cls, host, target):
        area = host.work_host
        host.probe.invalidate()
        if (style.reduce_motion or not area.isVisible() or host._timer.isActive()
                or host.section_grid.detail is not None or host._content_shown["right"]
                or target["right"] or not host._content_shown["slice"]):
            return None
        if not area.layout().isEnabled():
            # A second click starts at the current positions, without rendering
            # the previous destination or taking another snapshot of the plots.
            for preview in area.findChildren(cls):
                if preview.isVisible():
                    return (preview._snapshot(), preview.positions(), preview.trace_image,
                            preview.row_phase(), preview.trace_phase(), preview.end_width, None)
            return None
        clock = QtCore.QElapsedTimer()
        clock.start()
        offset = host.slice_holder.mapTo(host.work_tree, QtCore.QPoint())
        positions = cls._positions(host)
        image = host.trace_holder.grab() if positions[1] is not None else None
        return (cls._sections(host), positions, image, float(not host.section_grid.two_rows),
                float(image is not None), host.width(), (clock, offset))

    def __init__(self, host, before, *, reflow, width, height):
        anim = host._layout_anim = QtCore.QVariantAnimation(host)
        anim.setStartValue(0.)
        anim.setEndValue(1.)
        ((frame, self.sources, self.insets), (self.origins, self.old_trace), self.trace_image,
         self.row_start, self.trace_start, previous_width, self.original) = before
        self.elapsed = self.progress = 0.
        self._between_ticks = 0.
        self.destination = []
        self._axes = {}
        self.host = host
        self.start_width = host.width()
        self.start_height = host.height()
        self.delta_height = height - self.start_height
        self.end_width = width if reflow or not host.section_grid.quad else previous_width
        self.delta_width = self.end_width - self.start_width
        super().__init__(host.work_host, anim, frame)
        root = host.work_tree
        # With the live splitter frozen, prepare final axes only once. The
        # snapshot follows the changing outer width on the same animation clock.
        self._needs_controls = bool(self.delta_width or self.delta_height)
        if self.delta_width or self.delta_height:
            root.resize(root.width() + self.delta_width, root.height() + self.delta_height)
            anim.finished.connect(host._hold_content_min)
            anim.finished.connect(host._ensure_on_screen)
        self.targets, self.trace = self._positions(host)
        self.to_row = not host.section_grid.two_rows
        distance = abs(float(self.to_row) - self.row_start)
        self.reflow = distance > 0.
        # Only run the remaining phases. Turning back early must not spend
        # half the transition moving an axis already at its destination.
        self.first_phase = max(0., 1. - .5/distance) if distance else 0.
        trace_distance = abs(float(self.trace is not None) - self.trace_start)
        anim.setDuration(max(1, style.travel_ms(style.MOTION["grid"], distance),
                             style.travel_ms(style.MOTION["slow"], trace_distance)))
        grid = self._rect(host.section_grid, host.slice_holder)
        self.header = grid.top()
        self.padding = (grid.left(), grid.top(), grid.right()-host.slice_holder.width(),
                        grid.bottom()-host.slice_holder.height())
        self.gutter = root.handleWidth()
        anim.valueChanged.connect(self._advance)
        # Present the original grid before allocating a newly revealed waveform.
        anim.start(QtCore.QAbstractAnimation.DeleteWhenStopped)
        if self.original and self.reflow:
            QtCore.QTimer.singleShot(0, self, self._begin_motion)

    def _begin_motion(self):
        # Layout and capture may already have taken a full frame. Use that time
        # for the first small motion, capped at one refresh to avoid a jump.
        # A reversal or an animation already advanced by Qt owns its own clock.
        if self.elapsed or not self.isVisible() or self.parentWidget()._preview is not self:
            return
        hz = max(60., self.screen().refreshRate())
        interval = max(1, round(1000/hz))
        elapsed = min(self.original[0].elapsed(), interval)
        # Leave the waveform and the native resize for the next regular tick.
        # The first reveal is a very narrow, nearly transparent strip.
        with QtCore.QSignalBlocker(self.animation):
            self.animation.setCurrentTime(elapsed)
        self.elapsed = self.animation.currentValue()
        self.progress = self._smooth(self.elapsed)
        self.update()
        if not self.delta_height and (not self.delta_width or not self.to_row):
            # Qt can spend one refresh registering with the shared animation
            # timer. Interpolate only if that first tick still hasn't arrived.
            # Returning to two rows starts vertically, so the native window
            # stays still just as it does in a fixed-size workspace.
            self._between_ticks = (elapsed + interval*.5) / self.animation.duration()
            QtCore.QTimer.singleShot(interval, self, self._interpolate_start)

    def _interpolate_start(self):
        if (not self._between_ticks or not self.isVisible() or self.parentWidget()._preview is not self
                or self.animation.state() != QtCore.QAbstractAnimation.Running):
            return
        self.elapsed = self._between_ticks
        self.progress = self._smooth(self.elapsed)
        self.update()

    @staticmethod
    def _smooth(t):
        t = min(1., max(0., t))
        return t*t*(3.-2.*t)

    def row_phase(self):
        return self.row_start + (float(self.to_row)-self.row_start)*self.elapsed

    def trace_phase(self):
        return self.trace_start + (float(self.trace is not None)-self.trace_start)*self.progress

    def _axis_progress(self):
        if not self.reflow:
            return self.progress, self.progress
        # Separate the rows horizontally before expanding them vertically.
        # A reversal traverses only the unfinished part of the same path.
        split = self.first_phase
        early = self._smooth(self.elapsed/split) if split else 1.
        late = self._smooth((self.elapsed-split)/(1.-split))
        return (early, late) if self.to_row else (late, early)

    def _prepare_controls(self):
        if self._needs_controls and self.isVisible() and self.parentWidget()._preview is self:
            self._needs_controls = False
            self.cache_controls(self.host)

    def _advance(self, elapsed):
        if self._between_ticks and elapsed < self.elapsed:
            return  # The animation clock must catch up without a backward step.
        self._between_ticks = 0.
        self.elapsed = elapsed
        self.progress = progress = self._smooth(elapsed)
        if (self.delta_width or self.delta_height) and not (self.host.isMaximized() or self.host.isFullScreen()):
            if elapsed < 1.:
                self._prepare_controls()
            # Resize the native window only while the columns move. Windows
            # can reuse its backing store throughout the vertical phase.
            horizontal, _ = self._axis_progress()
            width = self.start_width + round(self.delta_width * horizontal)
            height = self.start_height + round(self.delta_height * progress)
            if self.host.width() != width or self.host.height() != height:
                self.host._resize_keeping_anchor(width, height)
        # Capture only one new plot per tick. A waveform that starts closed
        # costs nothing before the first paint, or on an immediate reversal.
        if self.trace is not None and self.trace_image is None:
            self.trace_image = self.host.trace_holder.grab()
        elif len(self.destination) < len(self.targets):
            i = len(self.destination)
            image = (self.host.panel_holders[i].grab() if not self.targets[i].isEmpty()
                     else QtGui.QPixmap())
            self.destination.append((image, self._insets(self.host, i)))
        self.update()

    def _blend(self):
        return min(1., max(0., (self.progress-.25)/.5))

    def _snapshot(self):
        """Retain the visible axis labels on a reversal late in the transition."""
        frame = self.frame
        insets = list(self.insets)
        if self._blend() and self.destination:
            frame = frame.copy()
            with QtGui.QPainter(frame) as p:
                dpr = frame.devicePixelRatio()
                for i, box in enumerate(self.sources):
                    if self.origins[i].isEmpty():
                        continue
                    rect = QtCore.QRectF(box.topLeft()/dpr, box.size()/dpr)
                    insets[i] = self._tile(p, i, rect)
        return frame, self.sources, insets

    def positions(self):
        t = self.progress
        tx, ty = self._axis_progress()
        tiles = [QtCore.QRectF(a.x()*(1-tx) + b.x()*tx, a.y()*(1-ty) + b.y()*ty,
                               a.width()*(1-tx) + b.width()*tx, a.height()*(1-ty) + b.height()*ty)
                 for a, b in zip(self.origins, self.targets)]
        old, new = self.old_trace, self.trace
        if old is None and new is None:
            return tiles, None
        height = (old.height() if old is not None else 0)*(1-t)
        height += (new.height() if new is not None else 0)*t
        top = (new if new is not None else old).top() == 0
        return tiles, QtCore.QRectF(0, 0 if top else self.height()-height, self.width(), height)

    @staticmethod
    def _caption(painter, box, image, source, height):
        """Keep the drag handle, source name and close icon at native scale."""
        dpr = image.devicePixelRatio()
        width = source.width()/dpr
        end = min(32., box.width()/2, width/2)
        start = min(box.width(), width) - end
        gap = box.width()-start-end

        def piece(x, w, origin, length):
            target = QtCore.QRectF(box.x()+x, box.y(), w, height)
            src = QtCore.QRectF(source.x()+origin*dpr, source.y(), length*dpr, height*dpr)
            painter.drawPixmap(target, image, src)

        piece(0, start, 0, start)
        if gap > .5:
            # The left inset is a solid strip before the drag handle.
            piece(start, gap, 6., 1.)
        piece(box.width()-end, end, width-end, end)

    @staticmethod
    def _image_rect(rect, margins, ratio=1.):
        l, t, r, b = margins
        return rect.adjusted(l*ratio, t*ratio, -r*ratio, -b*ratio)

    def _tile(self, painter, i, box):
        blend = self._blend() if i < len(self.destination) else 0.
        margins = self.insets[i]
        image, source = self.frame, self.sources[i]
        if box.isEmpty():
            return margins
        if blend:
            destination, final = self.destination[i]
            target = QtCore.QRectF(destination.rect())
            margins = tuple(a*(1-blend) + b*blend for a, b in zip(margins, final))
            if blend >= .5:
                image, source = destination, target
        if (blend in (0., 1.) and
                source.size() == box.size()*image.devicePixelRatio()):
            painter.drawPixmap(box, image, source)
            return margins

        content = self._image_rect(box, margins)
        if content.isEmpty():
            return margins
        panel = self.host.panels[i]
        header = min(margins[1], panel.view.y())
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.setPen(QtGui.QPen(panel.frame_ink(), 1.25))
        painter.drawRoundedRect(box.adjusted(.75, .75, -.75, -.75), 5, 5)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
        self._caption(painter, box, image, source, header)
        plot = box.adjusted(7, header, -7, -7)
        painter.fillRect(plot, QtGui.QColor(style.GL_BG))

        # Crossfade only the seismic samples. Axis numbers change intervals
        # when a plot narrows and cannot be overprinted or scaled as pixels.
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        if blend < 1.:
            rect = self._image_rect(self.sources[i], self.insets[i], self.frame.devicePixelRatio())
            painter.drawPixmap(content, self.frame, rect)
        if blend:
            rect = self._image_rect(target, final, destination.devicePixelRatio())
            painter.setOpacity(blend)
            painter.drawPixmap(content, destination, rect)
            painter.setOpacity(1.)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
        if i not in self._axes:
            self._axes[i] = _PreviewAxes(panel.view)
        self._axes[i].draw(painter, plot, content)
        return margins

    def paintEvent(self, event):
        # Show the original sections before grabbing stationary toolbar
        # controls. An immediate reversal never needs those extra snapshots.
        if self._needs_controls and (self.elapsed or not self.reflow):
            QtCore.QTimer.singleShot(0, self, self._prepare_controls)
        with QtGui.QPainter(self) as p:
            p.fillRect(self.rect(), QtGui.QColor(style.PANEL))
            if self.original and not self.elapsed:
                # Before anything moves, not even fractional DPI rounding
                # should force four resamples of an identical frame.
                p.drawPixmap(self.original[1], self.frame)
                if self.old_trace is not None:
                    p.drawPixmap(self.old_trace.topLeft().toPoint(), self.trace_image)
                return
            tiles, trace = self.positions()
            area = QtCore.QRectF(self.rect())
            if trace is not None and trace.height() > 0 and self.trace_image is not None:
                # Slide a full-height waveform through a moving clip instead of
                # compressing its amplitudes or fading out a still-visible trace.
                h = self.trace_image.deviceIndependentSize().height()
                if self.trace is not None and self.old_trace is not None:
                    h += (self.trace.height()-h)*self.progress
                fraction = min(1., trace.height()/max(1., h))
                gap = self.gutter*fraction
                top = trace.top() == 0
                if top:
                    area.setTop(trace.bottom()+gap)
                else:
                    area.setBottom(trace.top()-gap)
                p.save()
                p.setClipRect(trace)
                p.setOpacity(min(1., 1.6*fraction))
                box = QtCore.QRectF(trace)
                if top:
                    box.setTop(box.bottom()-max(trace.height(), h))
                else:
                    box.setHeight(max(trace.height(), h))
                p.drawPixmap(box.toRect(), self.trace_image)
                p.restore()

            dpr = self.frame.devicePixelRatio()
            header = QtCore.QRectF(area.left(), area.top(),
                                   min(area.width(), self.frame.width()/dpr), self.header)
            p.drawPixmap(header, self.frame, QtCore.QRectF(0, 0, header.width()*dpr, self.header*dpr))
            area.adjust(*self.padding)
            scale = QtGui.QTransform.fromTranslate(area.left(), area.top())
            scale.scale(area.width(), area.height())
            for i, tile in enumerate(tiles):
                self._tile(p, i, scale.mapRect(tile))


class Workspace(QtWidgets.QWidget):
    """右侧工作区容器：把悬浮胶囊摆到自己的右上角，。

    胶囊和预览都不进布局（是本控件的子控件 + raise_），所以不占高度、也不跟着
    面板收放移动；工作区因此比原来"顶部一整行按钮"多出约 40px 给画面。
    """

    MARGIN = 8
    def __init__(self, parent=None):
        super().__init__(parent)
        self.capsule: QtWidgets.QWidget | None = None

    def resizeEvent(self, ev) -> None:                  # noqa: N802 （Qt 接口名）
        super().resizeEvent(ev)
        # Only its anchor changes during a resize. Re-polishing the buttons and
        # recalculating the size belongs to changes of the visible actions.
        if self.capsule is not None:
            self._move_capsule()

    def place_capsule(self) -> None:
        if self.capsule is None:
            return
        self.capsule.adjustSize()
        self._move_capsule()
        self.capsule.raise_()

    def _move_capsule(self):
        self.capsule.move(max(0, self.width() - self.capsule.width() - self.MARGIN),
                          3)


def pane_header(text: str, handle: bool = True):
    """内容面板的标题行：抓手 + 标题，返回 (控件, 水平布局, 标题标签)。

    与设置分组不同，这里的标题行**只有拖动一个手势**（调整布局或换序），
    没有折叠三角 —— 面板的种类级显隐统一交给右上角的胶囊。这也是为了避免
    再出现"两种三角长得一样、点下去收掉的东西不一样"的老问题。

    剖面区域的**组标题**也带抓手：拖动它移动的是整个剖面区域（含对比时的所有
    剖面面板）；组内单幅剖面的换序另用一个 ``⇄`` 小抓手，两者形状不同，不混淆。
    """
    header = QtWidgets.QWidget()
    header.setMouseTracking(True)
    # Reserve the toolbar's vertical clearance even with compact system fonts.
    header.setMinimumHeight(20)
    h = QtWidgets.QHBoxLayout(header)
    h.setContentsMargins(2, 0, 2, 0)
    h.setSpacing(6)
    if handle:
        grab_label = QtWidgets.QLabel()
        grab_label.setObjectName("GrabHandle")      # 换主题时按这个名字统一重画
        grab_label.setFixedSize(14, 14)
        grab_label.setPixmap(icons.grab(14, style.TEXT_MUTE))
        h.addWidget(grab_label)
    label = SectionLabel(text)
    h.addWidget(label)
    h.addStretch(1)
    return header, h, label


def _hdivider() -> QtWidgets.QFrame:
    """面板里的分组横线：把"同一件事"的设置与别的设置隔开。

    颜色是行内样式（不走全局 QSS），所以换主题时要靠 ``HDivider`` 这个名字
    统一重刷，见 :meth:`MainWindow._refresh_theme_widgets`。
    """
    line = QtWidgets.QFrame()
    line.setObjectName("HDivider")
    line.setFrameShape(QtWidgets.QFrame.Shape.HLine)
    line.setStyleSheet(f"color: {style.LINE}; background: {style.LINE}; max-height: 1px;")
    return line


