"""Interactive annotations over the cached proof. No plot rebuild on mouse moves."""
from dataclasses import replace
from PySide6 import QtCore, QtGui, QtWidgets

from . import style
from .figure_marks import Point, Rect, Qt, Mark, clamp, draw_mark


def corners(box):
    return box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft()


def _nearest_handle(points, pos, radius):
    distance, j = min(((point-pos).manhattanLength(), j) for j, point in enumerate(points))
    return j if distance < radius else None


def button(text, tip=""):
    b = QtWidgets.QPushButton(text)
    b.setAutoDefault(False)
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class ProofCanvas(QtWidgets.QWidget):
    def __init__(self, studio, combo_type):
        super().__init__()
        self.studio = studio
        self.image = QtGui.QImage()
        self.message = "正在生成预览…"
        self.pending = False
        self.setMinimumSize(150, 90)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.panels = {}
        self.swap_from = self.swap_to = None
        self.context = None
        self.history = {}
        self.defaults = {k: Mark(k) for k in ("arrow", "zoom")}
        self.selected = None
        self.drag = None
        self.factor = 1.
        self.pan = Point()
        self.panning = None
        self.proof_limit = 1200
        self.viewport_key = None
        self.tools = QtWidgets.QWidget()
        bar = QtWidgets.QHBoxLayout(self.tools)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.modes = QtWidgets.QButtonGroup(self)
        for i, (name, help_text) in enumerate((
                ("选择", "拖动标注或控制点，Delete 删除，方向键微调"),
                ("箭头", "从箭尾拖向目标，或单击放置默认箭头"),
                ("放大框", "拖出取样范围，再移动放大图或拖动角点"))):
            b = button(name, help_text)
            b.setObjectName("Toggle")
            b.setCheckable(True)
            self.modes.addButton(b, i)
            bar.addWidget(b)
        self.modes.button(0).setChecked(True)
        self.modes.idClicked.connect(self.tool_changed)
        self.undo = button("撤销", "撤销标注操作  Ctrl+Z")
        self.redo = button("重做", "重做标注操作  Ctrl+Y")
        for b, step in ((self.undo, -1), (self.redo, 1)):
            b.setFixedWidth(50)
            b.clicked.connect(lambda checked=False, s=step: self.travel(s))
            bar.addWidget(b)

        self.inspector = QtWidgets.QWidget()
        self.inspector.setFixedHeight(32)
        row = QtWidgets.QHBoxLayout(self.inspector)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.color = button("颜色")
        self.color.clicked.connect(self.choose_color)
        row.addWidget(self.color)
        self.shape = combo_type()
        self.shape.setAccessibleName("放大框形状")
        for name, key in (("矩形", "rect"), ("椭圆", "ellipse"), ("圆形", "circle")):
            self.shape.addItem(name, key)
        self.shape.currentIndexChanged.connect(lambda: self.modify(shape=self.shape.currentData()))
        row.addWidget(self.shape)

        def spin(key, title, low, high, suffix, step):
            from .widgets import WheelSafeDoubleSpinBox
            w = WheelSafeDoubleSpinBox()
            w.setAccessibleName(title)
            w.setToolTip(title)
            w.setRange(low, high)
            w.setPrefix(title+" ")
            w.setSuffix(suffix)
            w.setDecimals(1)
            w.setSingleStep(step)
            w.setKeyboardTracking(False)
            w.valueChanged.connect(lambda v: self.modify(**{key: v}))
            row.addWidget(w)
            return w

        self.width_box = spin("width", "线宽", .3, 8, " pt", .2)
        self.head = spin("head", "箭头", 3, 48, " pt", 1)
        self.zoom = spin("zoom", "倍率", 1.1, 12, "×", .1)
        self.leader = QtWidgets.QCheckBox("引线")
        self.leader.toggled.connect(lambda v: self.modify(leader=v))
        row.addWidget(self.leader)
        self.link = button("联动各图", "把选中的放大框复制到各图，之后可以一起移动和缩放")
        self.link.clicked.connect(self.toggle_link)
        row.addWidget(self.link)
        row.addStretch()
        remove = button("删除", "删除选中的标注  Delete")
        remove.clicked.connect(self.remove)
        row.addWidget(remove)
        self.delete = remove

    @property
    def tool(self):
        return ("", "arrow", "zoom")[self.modes.checkedId()]

    def sync(self):
        d = self.studio.dialog
        key = None
        if d.content() == "slice_image":
            if d.sheet.active():
                key = (d.sheet.shape(), d.sheet.mode, tuple(d.sheet.cells()), d.sheet.residual(),
                       tuple(d.sheet.operands(i) for i in range(len(d.sheet.cells()))),
                       tuple(d.sheet.links.windows[:len(d.sheet.cells())]))
            else:
                k = self.studio.source_index if d.dataset_scope() == "all" else None
                source = d.sheet.single[0] if d.sheet.single else d._active
                key = self.source_key(k if k is not None else source)
        viewport_key = (d.content(), d.sheet.shape() if d.sheet.active() else (1, 1))
        if self.viewport_key != viewport_key:
            self.viewport_key = viewport_key
            self.reset_view()
        if key != self.context:
            self.context = key
            self.panels.clear()
            self.modes.button(0).setChecked(True)
            self.tool_changed()
        self.tools.setVisible(key is not None)
        self.update_controls()

    def source_key(self, k):
        return ("single", k, self.studio.dialog._workspace_mode)

    def source_marks(self, k):
        return self._marks_for(self.source_key(k))

    def _marks_for(self, key):
        history = self.history.get(key)
        return history[0][-1] if history else ()

    @property
    def marks(self):
        return self._marks_for(self.context)

    def commit(self, marks):
        if self.context is None or tuple(marks) == self.marks:
            return
        if self.selected is not None and self.selected < len(marks):
            source = marks[self.selected]
            if source.group:
                marks = [replace(source, panel=m.panel) if m.group == source.group else m
                         for m in marks]
        past, future = self.history.setdefault(self.context, ([()], []))
        past.append(tuple(marks))
        del past[:-60]
        future.clear()
        self.update_controls()

    def travel(self, step):
        past, future = self.history.get(self.context, ([()], []))
        if step < 0 and len(past) > 1:
            future.append(past.pop())
        elif step > 0 and future:
            past.append(future.pop())
        self.tool_changed()

    def tool_changed(self):
        self.swap_from = self.swap_to = None
        self.selected = self.drag = self.panning = None
        self.setCursor(Qt.CrossCursor if self.tool else Qt.ArrowCursor)
        self.update_controls()

    def update_controls(self):
        past, future = self.history.get(self.context, ([()], []))
        self.undo.setEnabled(len(past) > 1)
        self.redo.setEnabled(bool(future))
        m = self.marks[self.selected] if self.selected is not None else self.defaults.get(self.tool)
        self.inspector.setVisible(bool(m))
        self.studio.note.setVisible(m is None)
        self.update()
        if not m:
            return
        icon = QtGui.QPixmap(16, 16)
        icon.fill(QtGui.QColor(m.color))
        self.color.setIcon(QtGui.QIcon(icon))
        for w, v in ((self.width_box, m.width), (self.head, m.head), (self.zoom, m.zoom)):
            with QtCore.QSignalBlocker(w):
                w.setValue(v)
        with QtCore.QSignalBlocker(self.shape), QtCore.QSignalBlocker(self.leader):
            self.shape.setCurrentIndex(self.shape.findData(m.shape))
            self.leader.setChecked(m.leader)
        self.head.setVisible(m.kind == "arrow")
        for w in (self.zoom, self.shape, self.leader):
            w.setVisible(m.kind == "zoom")
        self.delete.setEnabled(self.selected is not None)
        sheet = self.studio.dialog.sheet
        self.link.setVisible(sheet.active() and m.kind == "zoom" and self.selected is not None)
        self.link.setText("取消联动" if m.group else "联动各图")
        aligned = not sheet.active() or sheet.links.aligned()
        self.link.setEnabled(bool(m.group) or aligned)
        self.link.setToolTip("放大区域、位置和倍率一起调整" if aligned
                             else "各图网格或显示范围不同，请先对齐坐标。")

    def toggle_link(self):
        if self.selected is None:
            return
        items = list(self.marks)
        src = items[self.selected]
        sheet = self.studio.dialog.sheet
        if src.group:
            items = [replace(m, group=0) if m.group == src.group else m for m in items]
        elif src.kind == "zoom" and sheet.active() and sheet.links.aligned():
            group = max(m.group for m in items)+1
            items[self.selected] = replace(src, group=group)
            rows, cols = sheet.shape()
            items.extend(replace(src, panel=k, group=group) for k in range(rows*cols) if k != src.panel)
        self.commit(items)

    def choose_color(self):
        m = self.marks[self.selected] if self.selected is not None else self.defaults[self.tool]
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(m.color), self, "标注颜色")
        if color.isValid():
            self.modify(color=color.name())

    def modify(self, **changes):
        if self.selected is None:
            if self.tool:
                self.defaults[self.tool] = replace(self.defaults[self.tool], **changes)
                self.update_controls()
            return
        items = list(self.marks)
        m = items[self.selected]
        self.defaults[m.kind] = replace(self.defaults[m.kind], **changes)
        area = self.area(m.panel)
        items[self.selected] = replace(m, **changes).fit(area.width()/max(1, area.height()))
        self.commit(items)

    def remove(self):
        if self.selected is not None:
            items = list(self.marks)
            removed = items.pop(self.selected)
            if removed.group:
                items = [m for m in items if m.group != removed.group]
            self.selected = None
            self.commit(items)

    def set_pending(self, pending):
        if self.pending != pending:
            self.pending = pending
            self.update()

    def display(self, image=None, message=""):
        self.set_pending(False)
        self.image = image if image is not None else QtGui.QImage()
        self.message = message
        if self.image.isNull():
            self.panels.clear()
            self.tool_changed()
        self.update()

    def reset_view(self):
        self.pan = Point()
        self.panning = None
        self.factor = 1.
        self._zoom_changed()

    def _zoom_changed(self):
        self.studio.fit.setText("适应" if self.factor == 1 else f"{self.factor:.0%}")
        # Redraw at higher resolution after the wheel settles, with a memory cap.
        limit = 1200 if self.factor <= 1 else 2400 if self.factor <= 2 else 3600
        if limit != self.proof_limit:
            self.proof_limit = limit
            self.studio.timer.start()
        self.update()

    def image_rect(self):
        area = self.rect().adjusted(10, 10, -10, -10)
        size = self.image.size().scaled(area.size(), Qt.KeepAspectRatio)*self.factor
        box = QtCore.QRect(QtCore.QPoint(), size)
        x = max(0, (size.width()-area.width())/2)
        y = max(0, (size.height()-area.height())/2)
        self.pan = Point(clamp(self.pan.x(), -x, x), clamp(self.pan.y(), -y, y))
        box.moveCenter(area.center()+self.pan.toPoint())
        return box

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if self.image.isNull() or not delta or self.drag or self.panning:
            return
        target = clamp(self.factor*1.2**clamp(delta/120, -5, 5), 1., 12.)
        cursor = event.position()-Point(self.rect().center())
        self.pan = cursor - (cursor-self.pan)*(target/self.factor)
        self.factor = target
        self._zoom_changed()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and not self.tool and not self.drag:
            self.reset_view()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def area(self, panel):
        rect, _ = self.panels[panel]
        box = self.image_rect()
        return Rect(box.x()+rect.x()*box.width(), box.y()+rect.y()*box.height(),
                    rect.width()*box.width(), rect.height()*box.height())

    @staticmethod
    def local(area, pos):
        return (clamp((pos.x()-area.x())/area.width()), clamp((pos.y()-area.y())/area.height()))

    def hit(self, pos):
        for i in reversed(range(len(self.marks))):
            m = self.marks[i]
            if m.panel not in self.panels:
                continue
            area = self.area(m.panel)
            a, b = m.geometry(area)
            # A fixed hit target can cover the center of a small montage
            # panel. Leave room for swapping panels and prefer the nearest
            # handle when two targets overlap at fit-to-window zoom.
            radius = clamp(min(area.width(), area.height()) * .2, 5., 12.)

            if m.kind == "arrow":
                j = _nearest_handle((a, b), pos, radius)
                if j is not None:
                    return i, j
                path = QtGui.QPainterPath(a)
                path.lineTo(b)
                stroke = QtGui.QPainterPathStroker()
                stroke.setWidth(14*radius/12)
                if stroke.createStroke(path).contains(pos):
                    return i, "move"
            else:
                for k, box in ((1, b), (0, a)):
                    j = _nearest_handle(corners(box), pos, radius)
                    if j is not None:
                        return i, k*4+j
                    if box.contains(pos):
                        return i, "lens" if k else "move"
        return None, None

    def mousePressEvent(self, event):
        if self.pending or self.image.isNull() or event.button() not in (Qt.LeftButton, Qt.MiddleButton):
            return
        pos = event.position()
        if event.button() == Qt.MiddleButton:
            self.panning = (pos, self.pan)
            self.setCursor(Qt.ClosedHandCursor)
        elif self.tool:
            for n in self.panels:
                area = self.area(n)
                if area.contains(pos):
                    x, y = self.local(area, pos)
                    m = replace(self.defaults[self.tool], panel=n, a=(x, y), b=(x, y))
                    self.drag = (m, "new", pos, area, m)
                    break
        else:
            self.selected, handle = self.hit(pos)
            if self.selected is not None:
                m = self.marks[self.selected]
                self.drag = (m, handle, pos, self.area(m.panel), m)
            elif self.studio.dialog.sheet.active() and (self.factor <= 1 or event.modifiers() & Qt.ShiftModifier):
                self.swap_from = self._panel_at(pos)
            elif self.factor > 1:
                self.panning = (pos, self.pan)
                self.setCursor(Qt.ClosedHandCursor)
            self.update_controls()

    def _moved(self, pos):
        m, handle, start, area, _ = self.drag
        x, y = self.local(area, pos)
        ax, ay = m.a
        bx, by = m.b
        dx, dy = (pos.x()-start.x())/area.width(), (pos.y()-start.y())/area.height()
        aspect = area.width()/area.height()
        if handle == "new":
            if (pos-start).manhattanLength() < 5:
                if m.kind == "arrow":
                    return replace(m, a=(ax+(.16 if ax < .5 else -.16), ay+(.14 if ay < .5 else -.14)))
                ax, ay, x, y = ax-.07, ay-.06, x+.07, y+.06
            center = (.8 if ax+x < 1 else .2, .8 if ay+y < 1 else .2)
            return replace(m, a=(ax, ay), b=(x, y), center=center).fit(aspect)
        if handle == "move":
            dx = clamp(dx, -min(ax, bx), 1-max(ax, bx))
            dy = clamp(dy, -min(ay, by), 1-max(ay, by))
            return replace(m, a=(ax+dx, ay+dy), b=(bx+dx, by+dy))
        if handle == "lens":
            # Fit only the lens. Recomputing a circular source from its center
            # would move its sampling corners a little on every drag.
            lens = replace(m, center=(m.center[0]+dx, m.center[1]+dy)).fit(aspect)
            return replace(m, center=lens.center)
        if m.kind == "arrow":
            other = m.a if handle else m.b
            if abs(x-other[0])*area.width()+abs(y-other[1])*area.height() < 5:
                return self.drag[-1]
            return replace(m, **{"ab"[handle]: (x, y)})
        if handle < 4:
            anchor = (bx if handle in (0, 3) else ax, by if handle < 2 else ay)
            return replace(m, a=anchor, b=(x, y)).fit(aspect)
        src, dst = m.geometry(area)
        scale = max(2*abs(pos.x()-dst.center().x())/src.width(),
                    2*abs(pos.y()-dst.center().y())/src.height())
        limit = min(12., .95/(bx-ax), .95/(by-ay))
        return replace(m, zoom=clamp(round(scale, 1), 1.1, limit)).fit(aspect)

    def _panel_at(self, pos):
        count = len(self.studio.dialog.sheet.cells())
        return next((n for n in self.panels if n < count and self.area(n).contains(pos)), None)

    def mouseMoveEvent(self, event):
        if self.swap_from is not None:
            self.swap_to = self._panel_at(event.position())
            self.setCursor(Qt.ClosedHandCursor)
            self.update()
        elif self.panning:
            start, origin = self.panning
            self.pan = origin + (event.position()-start)
            self.update()
        elif self.drag:
            before = self.drag[-1]
            after = self._moved(event.position())
            if before == after:
                return
            self.drag = (*self.drag[:4], after)
            # Repaint only the union of the old and new overlays, including handles.
            area = self.drag[3]
            pt = self.image_rect().width()*25.4/self.studio.dialog.spin_w_mm.value()/72
            pad = 6 + max(after.head, 2*after.width)*pt
            for mark in (before, after):
                a, b = mark.geometry(area)
                box = Rect(a, b).normalized() if mark.kind == "arrow" else a.united(b)
                self.update(box.adjusted(-pad, -pad, pad, pad).toAlignedRect())
        elif not self.tool:
            _, handle = self.hit(event.position())
            self.setCursor((Qt.OpenHandCursor if self.factor > 1 else Qt.ArrowCursor) if handle is None else
                           Qt.SizeAllCursor if isinstance(handle, str) else Qt.CrossCursor)

    def mouseReleaseEvent(self, event):
        if self.swap_from is not None:
            a, b = self.swap_from, self._panel_at(event.position())
            self.swap_from = self.swap_to = None
            self.unsetCursor()
            if b is not None:
                self.studio.dialog.sheet.swap_cells(a, b)
            self.update()
            return
        if self.panning:
            start, origin = self.panning
            self.pan = origin + (event.position()-start)
            self.panning = None
            self.setCursor(Qt.CrossCursor if self.tool else Qt.OpenHandCursor)
            self.update()
            return
        if not self.drag or event.button() != Qt.LeftButton:
            return
        # Clicking a handle selects it without changing the observed size.
        if self.selected is not None and (event.position()-self.drag[2]).manhattanLength() < 2:
            self.drag = None
            self.update()
            return
        m = self._moved(event.position())
        self.drag = None
        items = list(self.marks)
        if self.selected is None:
            self.selected = len(items)
            items.append(m)
            self.modes.button(0).setChecked(True)
            self.setCursor(Qt.ArrowCursor)
        else:
            items[self.selected] = m
        self.commit(items)

    def keyPressEvent(self, e):
        if e.matches(QtGui.QKeySequence.Undo):
            self.travel(-1)
        elif e.matches(QtGui.QKeySequence.Redo):
            self.travel(1)
        elif e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.remove()
        elif e.key() == Qt.Key_Escape:
            if self.studio.expand.isChecked():
                self.studio.expand.setChecked(False)
            else:
                self.modes.button(0).setChecked(True)
                self.tool_changed()
        else:
            offsets = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                       Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
            if e.key() not in offsets or self.selected is None:
                return super().keyPressEvent(e)
            m = self.marks[self.selected]
            self.drag = (m, "move", Point(), self.area(m.panel), m)
            moved = self._moved(Point(*offsets[e.key()]) * (10 if e.modifiers() & Qt.ShiftModifier else 1))
            self.drag = None
            items = list(self.marks)
            items[self.selected] = moved
            self.commit(items)
        e.accept()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        try:
            p.fillRect(self.rect(), QtGui.QColor(style.BG))
            if self.image.isNull():
                p.setPen(QtGui.QColor(style.TEXT_DIM))
                p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap, self.message)
                return
            box = self.image_rect()
            p.fillRect(box, Qt.white)
            p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(box, self.image)
            if self.pending:
                veil = QtGui.QColor(style.BG)
                veil.setAlpha(155)
                p.fillRect(box, veil)
                p.setPen(QtGui.QColor(style.TEXT))
                p.drawText(self.rect(), Qt.AlignCenter, "正在更新预览…")
                return
            if self.swap_to in self.panels and self.swap_to != self.swap_from:
                p.setPen(QtGui.QPen(QtGui.QColor("#159bd8"), 3))
                p.drawRect(self.area(self.swap_to))
            marks = list(self.marks)
            selected = self.selected
            if self.drag:
                if selected is None:
                    selected = len(marks)
                    marks.append(self.drag[-1])
                else:
                    marks[selected] = self.drag[-1]
            for i, m in enumerate(marks):
                if m.panel not in self.panels:
                    continue
                area = self.area(m.panel)
                pt = box.width()*25.4/self.studio.dialog.spin_w_mm.value()/72
                draw_mark(p, m, area, self.panels[m.panel][1], pt)
                if selected == i:
                    a, b = m.geometry(area)
                    points = (a, b) if m.kind == "arrow" else corners(a)+corners(b)
                    p.setPen(QtGui.QPen(QtGui.QColor("#0968b4"), 1.5))
                    p.setBrush(Qt.white)
                    for point in points:
                        p.drawEllipse(point, 3.8, 3.8)
        finally:
            p.end()
