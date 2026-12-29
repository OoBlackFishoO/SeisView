"""One transient surface for pickup, destination feedback and landing."""
import math

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, QPointF, QRectF

from . import style
from .drop_plan import DropPlan


def tint(color, alpha):
    c = QtGui.QColor(color)
    c.setAlphaF(max(0., min(1., alpha)))
    return c


def tween(a, b, t):
    return QRectF(a.topLeft()*(1-t) + b.topLeft()*t, a.size()*(1-t) + b.size()*t)


class RowOverlay(QtWidgets.QWidget):
    """Reorder all data rows, including trace-only sources. Keep hit areas fixed."""
    def __init__(self, host, source):
        super().__init__(host.sources)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(host.sources.rect())
        self.rects = [QRectF(b.geometry()) for b in host.tools.source_buttons[:len(host.datasets)]]
        self.frame = host.sources.grab()
        self.source = source
        self.origin = self.rects[source]
        self.home = tuple(range(len(self.rects)))
        self.order = self.home
        self._tops = [r.top() for r in self.rects]
        self._start = self._tops.copy()
        self.landing = False
        self.shift = QtCore.QVariantAnimation(self)
        self.shift.setStartValue(0.)
        self.shift.setEndValue(1.)
        self.shift.setDuration(style.MOTION["fast"])
        self.shift.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self.shift.valueChanged.connect(self._slide)
        self.finish = QtCore.QVariantAnimation(self)
        self.finish.setStartValue(0.)
        self.finish.setEndValue(1.)
        self.finish.setDuration(165)
        self.finish.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self.finish.valueChanged.connect(self._slide)
        self.finish.finished.connect(self.discard)
        self.show()
        self.raise_()

    def track(self, point):
        self._tops[self.source] = max(0., min(self.height()-self.origin.height(),
                                              point.y()-self.origin.height()/2))
        next_order = self.home
        if self.rect().adjusted(-6, -4, 6, 4).contains(point):
            order = [i for i in self.home if i != self.source]
            # The exact pixel at a row's centre counts as reaching it from either side.
            index = sum(point.y() >= self.rects[i].toRect().center().y() + (i < self.source)
                        for i in order)
            order.insert(index, self.source)
            next_order = tuple(order)
        if next_order != self.order:
            self.shift.stop()
            self.order = next_order
            self._start = self._tops.copy()
            if style.reduce_motion:
                self._slide(1.)
            else:
                self.shift.start()
        self.update()
        return self.order if self.order != self.home else None

    def _slide(self, t):
        for dest, i in enumerate(self.order):
            if self.landing or i != self.source:
                self._tops[i] = self._start[i]*(1-t) + self.rects[dest].top()*t
        self.update()

    def land(self, order=None):
        self.shift.stop()
        self._start = self._tops.copy()
        self.landing = True
        self.order = order or self.home
        self.finish.start()

    def discard(self):
        self.shift.stop()
        self.finish.stop()
        self.hide()
        self.deleteLater()

    def paintEvent(self, event):
        t = float(self.finish.currentValue() or 0.)
        scale = self.frame.devicePixelRatio()
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setOpacity(min(1., (1.-t)*4))
            p.fillRect(self.rect(), QtGui.QColor(style.PANEL))
            for i in (*[k for k in self.home if k != self.source], self.source):
                src = self.rects[i]
                r = QRectF(self.rects[self.order.index(i)])
                r.moveTop(self._tops[i])
                p.drawPixmap(r, self.frame, QRectF(src.topLeft()*scale, src.size()*scale))
                if i == self.source:
                    p.setPen(QtGui.QPen(QtGui.QColor(style.ACCENT), 1.5))
                    p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)


class DragOverlay(QtWidgets.QWidget):
    """All coordinates are logical pixels. Reuse one capture for the entire gesture."""
    def __init__(self, host, rects, source, name, color):
        area = host.work_host
        super().__init__(area)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setGeometry(area.rect())
        self.rects, self.source = rects, source
        self.origin = QRectF(rects[source])
        self.color = color
        self.name = name
        self.frame = area.grab()
        self.dpr = self.frame.devicePixelRatio()
        self.plan = None
        # Visual only. Returning to the original panel must not rebuild the layout.
        self.home = DropPlan(rects, "放回原位") if isinstance(source, str) else None
        self.aim = self.prev = self.goal = QRectF()
        self.pointer = QPointF()
        self.picked = self.strength = self.progress = 0.
        self.offsets = {k: QPointF() for k in rects}
        self.landing = False
        self.pickup = self._animation(self._lift)
        self.motion = self._animation(self._retarget)
        self.finish = self._animation(self._settle)
        self.finish.setEasingCurve(QtCore.QEasingCurve.InOutCubic)
        self.finish.finished.connect(self.discard)
        self.card = self._thumbnail()
        self.show()
        self.raise_()
        self._play(self.pickup, style.MOTION["fast"])

    def _animation(self, callback):
        animation = QtCore.QVariantAnimation(self)
        animation.setStartValue(0.)
        animation.setEndValue(1.)
        animation.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        animation.valueChanged.connect(callback)
        return animation

    def _play(self, animation, duration):
        animation.stop()
        animation.setDuration(0 if style.reduce_motion else duration)
        animation.start()

    def _source_pixels(self, rect):
        return QRectF(rect.x()*self.dpr, rect.y()*self.dpr,
                      rect.width()*self.dpr, rect.height()*self.dpr)

    def _thumbnail(self):
        width = min(198, max(128, self.width()//3))
        image = self.origin.adjusted(1, min(33., self.origin.height()*.25), -1, -1)
        size = image.size().scaled(width-2, min(174, self.height()*.30), Qt.KeepAspectRatio)
        height = max(38, round(size.height()))
        pm = QtGui.QPixmap(round(width*self.dpr), round((height+33)*self.dpr))
        pm.setDevicePixelRatio(self.dpr)
        pm.fill(Qt.transparent)
        with QtGui.QPainter(pm) as p:
            p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
            bounds = QRectF(.75, .75, width-1.5, height+31.5)
            clip = QtGui.QPainterPath()
            clip.addRoundedRect(bounds, 9, 9)
            p.setClipPath(clip)
            p.fillRect(bounds, QtGui.QColor(style.PANEL))
            p.fillRect(QRectF(0, 0, width, 32), tint(self.color, .08))
            p.setPen(Qt.NoPen)
            p.setBrush(QtGui.QColor(self.color))
            p.drawEllipse(QPointF(15, 16), 4, 4)
            p.setPen(QtGui.QColor(style.TEXT))
            font = p.font()
            font.setPixelSize(13)
            font.setWeight(QtGui.QFont.DemiBold)
            p.setFont(font)
            p.drawText(QRectF(27, 0, width-51, 32), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(self.name, Qt.ElideMiddle, width-51))
            p.setPen(Qt.NoPen)
            p.setBrush(QtGui.QColor(style.TEXT_DIM))
            for x in (width-16, width-12):
                for y in (12, 16, 20):
                    p.drawEllipse(QPointF(x, y), 1., 1.)
            image_rect = QRectF(QPointF(), size)
            image_rect.moveCenter(QPointF(width/2, 32+height/2))
            p.drawPixmap(image_rect, self.frame, self._source_pixels(image))
            p.setClipping(False)
            p.setBrush(Qt.NoBrush)
            p.setPen(QtGui.QPen(tint(self.color, .88), 1.25))
            p.drawPath(clip)
        return pm

    def _card_rect(self):
        size = self.card.deviceIndependentSize()*(.92+.08*self.picked)
        x, y = self.pointer.x()+16, self.pointer.y()+18
        return QRectF(min(max(8., x), self.width()-size.width()-9),
                      min(max(8., y), self.height()-size.height()-10), size.width(), size.height())

    def _lift(self, value):
        self.picked = value
        self.update()

    def track(self, point, plan):
        old = self._card_rect()
        self.pointer = QPointF(point)
        self.update(old.united(self._card_rect()).adjusted(-12, -12, 12, 16).toAlignedRect())
        if plan is None and self.origin.contains(self.pointer):
            plan = self.home
        if self.plan is plan:
            return
        self.motion.stop()
        self.plan = plan
        self.old_offsets = self.offsets.copy()
        self.new_offsets = dict.fromkeys(self.rects, QPointF())
        if plan and plan.line is not None:
            for slot, r in self.rects.items():
                if slot != self.source:
                    if abs(r.left()-plan.line) < 8:
                        self.new_offsets[slot] = QPointF(8, 0)
                    elif abs(r.right()-plan.line) < 8:
                        self.new_offsets[slot] = QPointF(-8, 0)
        elif plan and isinstance(self.source, int):
            for key, rect in self.rects.items():
                if key != self.source and rect != plan.rects[key]:
                    delta = self.origin.center()-QRectF(rect).center()
                    self.new_offsets[key] = delta*(7/max(1., math.hypot(delta.x(), delta.y())))
        self.start_strength = self.strength
        self.goal = QRectF(plan.rects[self.source]) if plan else self.aim
        self.prev = self.aim if self.strength > .01 else self.goal
        self._play(self.motion, style.MOTION["target" if self.strength else "hint"])
        self.update()

    def _retarget(self, value):
        self.aim = tween(self.prev, self.goal, value)
        for key in self.offsets:
            self.offsets[key] = self.old_offsets[key]*(1-value) + self.new_offsets[key]*value
        self.strength = self.start_strength*(1-value) + int(self.plan is not None)*value
        self.update()

    def land(self, destinations=None):
        self.pickup.stop()
        self.motion.stop()
        self.destinations = destinations
        self.landing = True
        self.bend = QPointF()
        duration = style.MOTION["target"]
        if destinations:
            delta = QRectF(destinations[self.source]).center()-self.origin.center()
            distance = math.hypot(delta.x(), delta.y())
            duration = round(240+60*min(1., distance/max(1., self.width()*.7)))
            if isinstance(self.source, int) and abs(delta.x()) > 10 and abs(delta.y()) > 10:
                self.bend = QPointF(-delta.y(), delta.x())*(min(38., distance*.065)/distance)
        if style.reduce_motion:
            self.discard()
        else:
            self._play(self.finish, duration)

    def _settle(self, value):
        self.progress = value
        if self.destinations and value >= .82 and self.testAttribute(Qt.WA_OpaquePaintEvent):
            self.setAttribute(Qt.WA_OpaquePaintEvent, False)
        self.update()

    def discard(self):
        for animation in (self.pickup, self.motion, self.finish):
            animation.stop()
        self.hide()
        self.deleteLater()

    def _hint(self, p):
        alpha = self.strength*(1-self.progress)
        if alpha < .01:
            return
        p.save()
        p.setOpacity(alpha)
        rect = self.aim.adjusted(3, 3, -3, -3)
        p.setBrush(tint(style.ACCENT, .17))
        p.setPen(QtGui.QPen(tint(style.BG, .52), 4))
        p.drawRoundedRect(rect, 8, 8)
        p.setBrush(Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(style.ACCENT), 2))
        p.drawRoundedRect(rect, 8, 8)
        if self.plan:
            if self.plan.line is not None:
                x = min(max(3, self.plan.line), self.width()-3)
                p.setPen(QtGui.QPen(QtGui.QColor(style.ACCENT), 4, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x, rect.top()+5), QPointF(x, rect.bottom()-5))
            # Keep the verb legible on both white seismic plots and dark traces.
            width = max(64, p.fontMetrics().horizontalAdvance(self.plan.action) + 24)
            pill = QRectF(0, 0, width, 28)
            pill.moveCenter(rect.center())
            # A short waveform strip has little vertical clearance. Prefer a
            # free side when the thumbnail overlaps both the centre and top.
            card = self._card_rect().adjusted(-6, -6, 6, 6)
            if card.intersects(pill):
                for center in (QPointF(rect.center().x(), rect.top()+24),
                               QPointF(rect.left()+width/2+12, rect.center().y()),
                               QPointF(rect.right()-width/2-12, rect.center().y())):
                    pill.moveCenter(center)
                    if not card.intersects(pill):
                        break
            p.setPen(Qt.NoPen)
            p.setBrush(QtGui.QColor(style.ACCENT))
            p.drawRoundedRect(pill, 14, 14)
            p.setPen(QtGui.QColor(style.BG))
            p.drawText(pill, Qt.AlignCenter, self.plan.action)
        p.restore()

    def _paint_lifted(self, painter, lift, opacity=1.):
        # Remove the full-size image before drawing the inset copy. Even a
        # faint remnant doubles fine axes, text and closely spaced events.
        painter.save()
        painter.fillRect(self.origin, QtGui.QColor(style.BG))
        size = self.origin.size()
        shrink = min(.03, 12 / max(1., size.width(), size.height())) * lift
        inset = QRectF(QPointF(), size * (1.-shrink))
        inset.moveCenter(self.origin.center())
        painter.setOpacity(opacity * (1.-.44*lift))
        painter.drawPixmap(inset, self.frame, self._source_pixels(self.origin))
        painter.restore()

    def paintEvent(self, event):
        t = self.progress
        with QtGui.QPainter(self) as p:
            p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
            if not self.landing or not self.destinations:
                p.drawPixmap(0, 0, self.frame)
                for key, offset in self.offsets.items():
                    if offset.manhattanLength() < .5:
                        continue
                    r = QRectF(self.rects[key])
                    p.save()
                    p.setClipRect(r)
                    p.fillRect(r, QtGui.QColor(style.BG))
                    p.drawPixmap(r.translated(offset*(1-t)), self.frame, self._source_pixels(r))
                    p.restore()
            else:
                # Clear the old footprints before the images cross paths.
                p.save()
                p.setOpacity(min(1., (1.-t)*6))
                p.drawPixmap(0, 0, self.frame)
                for rect in self.rects.values():
                    p.fillRect(rect, QtGui.QColor(style.BG))
                # Let the shaded source disappear gradually under the incoming pane.
                if t < .55:
                    self._paint_lifted(p, self.picked, 1-t/.55)
                for key, rect in self.rects.items():
                    if key != self.source:
                        start = QRectF(rect).translated(self.offsets[key])
                        dest = tween(start, QRectF(self.destinations[key]), t)
                        if self.destinations[key] != rect:
                            dest.translate(-self.bend*math.sin(math.pi*t))
                        p.drawPixmap(dest, self.frame, self._source_pixels(rect))
                p.restore()
            card = self._card_rect()
            if self.landing:
                dest = QRectF(self.destinations[self.source]) if self.destinations else self.origin
                # Switch from the compact card to the original panel as it
                # settles. Scale the seismic image uniformly during the flight.
                card = tween(card, dest, t).translated(self.bend*math.sin(math.pi*t))
                if self.destinations:
                    p.setOpacity(min(1., (1-t)*5))
                    flown = QRectF(QPointF(), self.origin.size().scaled(card.size(), Qt.KeepAspectRatio))
                    flown.moveCenter(card.center())
                    p.drawPixmap(tween(flown, card, t*t), self.frame, self._source_pixels(self.origin))
                    p.setOpacity(1.)
            if not self.landing or not self.destinations:
                self._paint_lifted(p, self.picked*(1-t))
            self._hint(p)
            p.setOpacity(self.picked*max(0., 1-2*t))
            if self.landing:
                center = card.center()
                card.setSize(self.card.deviceIndependentSize().scaled(card.size(), Qt.KeepAspectRatio))
                card.moveCenter(center)
            p.setPen(Qt.NoPen)
            for pad in (8, 5, 3, 1):
                p.setBrush(tint("#030a15", .09))
                p.drawRoundedRect(card.adjusted(-pad, 4-pad, pad, 4+pad), 9+pad, 9+pad)
            p.drawPixmap(card, self.card, QRectF(self.card.rect()))
