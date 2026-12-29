"""右侧工作区容器与内容面板标题行。"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style
from .widgets import SectionLabel


class WorkspaceStatus(QtWidgets.QLabel):
    """Keep brief results readable while playback updates the coordinates."""

    def __init__(self):
        super().__init__("就绪")
        self.setTextFormat(QtCore.Qt.PlainText)
        self._context = ("就绪", "")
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

    def paintEvent(self, event):
        if self._expiry.isActive():
            rect = self.contentsRect()
            shown = self.fontMetrics().elidedText(self.text(), QtCore.Qt.ElideMiddle, rect.width())
            with QtGui.QPainter(self) as painter:
                painter.setPen(QtGui.QColor(style.ACCENT))
                painter.drawText(rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, shown)
            return
        super().paintEvent(event)


class ResizePreview(QtWidgets.QWidget):
    """A temporary preview for sidebar motion, never retained during playback."""

    @classmethod
    def attach(cls, host, animation):
        area = host.work_host
        # Live GL surfaces must keep their own compositor and framebuffer.
        if (area.isVisible() and area.layout().isEnabled() and animation.duration()
                and not host._timer.isActive() and not host._content_shown.get("right")):
            cls(area, animation)

    def __init__(self, area, animation, frame=None):
        super().__init__(area)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.frame = frame if frame is not None else area.grab()
        area.layout().setEnabled(False)
        self.animation = animation
        area._preview = self
        area.installEventFilter(self)
        for view in area.findChildren(QtWidgets.QGraphicsView):
            view.viewport().installEventFilter(self)
        self.setGeometry(area.rect())
        self.show()
        animation.stateChanged.connect(self._state)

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
            area._preview = None
            area.removeEventFilter(self)
            area.layout().setEnabled(True)
            area.layout().invalidate()
            area.layout().activate()
            self.hide()
            self.deleteLater()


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
        tiles = [scale.mapRect(cls._rect(w, grid)) for w in host.panel_holders]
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
                            preview.row_phase(), preview.trace_phase(), preview.end_width)
            return None
        positions = cls._positions(host)
        image = host.trace_holder.grab() if positions[1] is not None else None
        return (cls._sections(host), positions, image, float(not host.section_grid.two_rows),
                float(image is not None), host.width())

    def __init__(self, host, before, *, reflow, width, height):
        anim = host._layout_anim = QtCore.QVariantAnimation(host)
        anim.setStartValue(0.)
        anim.setEndValue(1.)
        ((frame, self.sources, self.insets), (self.origins, self.old_trace), self.trace_image,
         self.row_start, self.trace_start, previous_width) = before
        self.elapsed = self.progress = 0.
        self.destination = []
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
        if self.trace is not None and self.trace_image is None:
            self.trace_image = host.trace_holder.grab()
        anim.valueChanged.connect(self._advance)
        # Start the clock only once all reparenting and trace preparation is done.
        anim.start(QtCore.QAbstractAnimation.DeleteWhenStopped)

    @staticmethod
    def _smooth(t):
        t = min(1., max(0., t))
        return t*t*(3.-2.*t)

    def row_phase(self):
        return self.row_start + (float(self.to_row)-self.row_start)*self.elapsed

    def trace_phase(self):
        return self.trace_start + (float(self.trace is not None)-self.trace_start)*self.progress

    def _advance(self, elapsed):
        self.elapsed = elapsed
        self.progress = progress = self._smooth(elapsed)
        if (self.delta_width or self.delta_height) and not (self.host.isMaximized() or self.host.isFullScreen()):
            width = self.start_width + round(self.delta_width * progress)
            height = self.start_height + round(self.delta_height * progress)
            if self.host.width() != width or self.host.height() != height:
                self.host._resize_keeping_anchor(width, height)
        # Collect at most one final plot per tick. A single large grab in the
        # middle would interrupt the fastest part of the motion.
        if len(self.destination) < len(self.targets):
            i = len(self.destination)
            image = self.host.panel_holders[i].grab()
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
                    rect = QtCore.QRectF(box.topLeft()/dpr, box.size()/dpr)
                    insets[i] = self._tile(p, i, rect)
        return frame, self.sources, insets

    def positions(self):
        t = self.progress
        # Separate the rows horizontally before expanding them vertically, so
        # one gather never passes in front of another. Reverse the same path.
        tx = ty = t
        if self.reflow:
            split = self.first_phase
            early = self._smooth(self.elapsed/split) if split else 1.
            late = self._smooth((self.elapsed-split)/(1.-split))
            tx, ty = (early, late) if self.to_row else (late, early)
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
    def _draw_section(painter, box, margins, image, source, original):
        # Draw the header and four axis margins separately. Scaling whole
        # screenshots would superimpose two different locations for one trace.
        def bands(rect, edges, ratio):
            l, t, r, b = edges
            return ((rect.left(), rect.left()+l*ratio, rect.right()-r*ratio, rect.right()),
                    (rect.top(), rect.top()+t*ratio, rect.bottom()-b*ratio, rect.bottom()))

        x, y = bands(box, margins, 1.)
        u, v = bands(source, original, image.devicePixelRatio())
        for j in range(3):
            for k in range(3):
                dst = QtCore.QRectF(x[k], y[j], x[k+1]-x[k], y[j+1]-y[j])
                src = QtCore.QRectF(u[k], v[j], u[k+1]-u[k], v[j+1]-v[j])
                if not dst.isEmpty() and not src.isEmpty():
                    painter.drawPixmap(dst, image, src)

    def _tile(self, painter, i, box):
        blend = self._blend() if i < len(self.destination) else 0.
        margins = self.insets[i]
        if blend:
            image, final = self.destination[i]
            margins = tuple(a*(1-blend) + b*blend for a, b in zip(margins, final))
        if blend < 1.:
            self._draw_section(painter, box, margins, self.frame, self.sources[i], self.insets[i])
        if blend:
            painter.setOpacity(blend)
            self._draw_section(painter, box, margins, image, QtCore.QRectF(image.rect()), final)
            painter.setOpacity(1.)
        return margins

    def paintEvent(self, event):
        tiles, trace = self.positions()
        with QtGui.QPainter(self) as p:
            p.fillRect(self.rect(), QtGui.QColor(style.PANEL))
            area = QtCore.QRectF(self.rect())
            if trace is not None and trace.height() > 0:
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
        self.place_capsule()

    def place_capsule(self) -> None:
        if self.capsule is None:
            return
        self.capsule.adjustSize()
        self.capsule.move(max(0, self.width() - self.capsule.width() - self.MARGIN),
                          self.MARGIN)
        self.capsule.raise_()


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


