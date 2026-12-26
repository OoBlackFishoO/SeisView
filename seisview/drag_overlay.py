"""One transient surface for pickup, destination feedback and landing."""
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
        self.offsets = {k: 0. for k in rects}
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
        height = min(110, max(54, int(width*self.origin.height()/max(1, self.origin.width()))))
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
            image = self.origin.adjusted(1, min(33., self.origin.height()*.25), -1, -1)
            p.drawPixmap(QRectF(1, 32, width-2, height), self.frame, self._source_pixels(image))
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
        self.new_offsets = dict.fromkeys(self.rects, 0.)
        if plan and plan.line is not None:
            for slot, r in self.rects.items():
                if slot != self.source:
                    if abs(r.left()-plan.line) < 8:
                        self.new_offsets[slot] = 5.
                    elif abs(r.right()-plan.line) < 8:
                        self.new_offsets[slot] = -5.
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
        if style.reduce_motion:
            self.discard()
        else:
            self._play(self.finish, style.MOTION["base" if destinations else "target"])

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

    def paintEvent(self, event):
        t = self.progress
        with QtGui.QPainter(self) as p:
            p.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
            if not self.landing or not self.destinations:
                p.drawPixmap(0, 0, self.frame)
                for key, offset in self.offsets.items():
                    if abs(offset) < .5:
                        continue
                    r = QRectF(self.rects[key])
                    p.save()
                    p.setClipRect(r)
                    p.fillRect(r, QtGui.QColor(style.BG))
                    p.drawPixmap(r.translated(offset*(1-t), 0), self.frame, self._source_pixels(r))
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
                    p.save()
                    p.setOpacity((1-t/.55)*(.54+.46*(1-self.picked)))
                    p.drawPixmap(self.origin, self.frame, self._source_pixels(self.origin))
                    p.restore()
                for key, rect in self.rects.items():
                    if key != self.source:
                        start = QRectF(rect).translated(self.offsets[key], 0)
                        dest = tween(start, QRectF(self.destinations[key]), t)
                        p.drawPixmap(dest, self.frame, self._source_pixels(rect))
                p.restore()
            card = self._card_rect()
            if self.landing:
                dest = QRectF(self.destinations[self.source]) if self.destinations else self.origin
                card = tween(card, dest, t)
                if self.destinations:
                    p.setOpacity(min(1., (1-t)*5))
                    p.drawPixmap(card, self.frame, self._source_pixels(self.origin))
                    p.setOpacity(1.)
            if not self.landing or not self.destinations:
                p.fillRect(self.origin, tint(style.BG, .46*self.picked*(1-t)))
            self._hint(p)
            p.setOpacity(self.picked*max(0., 1-2*t))
            p.setPen(Qt.NoPen)
            for pad in (8, 5, 3, 1):
                p.setBrush(tint("#030a15", .09))
                p.drawRoundedRect(card.adjusted(-pad, 4-pad, pad, 4+pad), 9+pad, 9+pad)
            p.drawPixmap(card, self.card, QRectF(self.card.rect()))
