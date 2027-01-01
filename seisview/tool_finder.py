"""Keyboard and mouse access to the same tools as the workspace and analysis tabs."""
from __future__ import annotations

import json

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style
from .identity import tinted
from .motion import Reveal
from .tool_catalog import (COMPARE, GROUPS, QUALITY, SECTION_TOOLS, TOOLS, TOOLS_BY_KEY,
                           WORK, matches, normalized, unavailable)
from .widgets import ActionButton

Qt = QtCore.Qt
ALL, STARRED = "全部", "收藏"


def _lens(painter, center, ink):
    painter.save()
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.translate(center)
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QtGui.QPen(QtGui.QColor(ink), 1.65, Qt.SolidLine, Qt.RoundCap))
    painter.drawEllipse(QtCore.QPointF(-1.5, -1.5), 5.4, 5.4)
    painter.drawLine(QtCore.QPointF(2.5, 2.5), QtCore.QPointF(7, 7))
    painter.restore()


class FinderButton(ActionButton):
    """Use a compact trigger when a file title or the range editor needs room."""

    def __init__(self, window, *, analysis=False):
        super().__init__()
        self.owner = window
        self.analysis = analysis
        self.host = window.host if analysis else window
        self.popup = None
        self.setObjectName("FinderButton")
        self.setAccessibleName("查找分析工具" if analysis else "查找工具")
        self.setToolTip(self.accessibleName() + "  ·  Ctrl+K\n操作指南  ·  F1")
        self.setCursor(Qt.PointingHandCursor)
        self.setAutoDefault(False)
        self.setFixedHeight(30)
        self.fit_width(window.width())
        if analysis:
            window.installEventFilter(self)
        self.clicked.connect(self.open)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+K"), window, self.open)
        QtGui.QShortcut(QtGui.QKeySequence("F1"), window, self.help)

    def fit_width(self, width):
        full, medium = (1190, 1030) if self.analysis else (980, 875)
        if not self.analysis and not self.host.datasets:
            full, medium = 580, 510
        target = 149 if width >= full else 93 if width >= medium else 34
        if self.minimumWidth() != target:
            self.setFixedWidth(target)

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize:
            self.fit_width(event.size().width())
        return False

    def paintEvent(self, event):
        super().paintEvent(event)
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            ink = style.ACCENT if self.underMouse() or self.hasFocus() else style.TEXT_DIM
            _lens(p, QtCore.QPointF(17, self.height()/2), ink)
            if self.width() > 60:
                p.setPen(QtGui.QColor(ink))
                p.drawText(32, 0, 60, self.height(), Qt.AlignVCenter | Qt.AlignLeft, "查找工具")
            if self.width() > 100:
                r = self.rect().adjusted(self.width()-57, 5, -6, -5)
                p.setPen(QtGui.QColor(style.LINE_HI))
                p.drawRoundedRect(r, 4, 4)
                font = p.font()
                font.setPixelSize(11)
                p.setFont(font)
                p.setPen(QtGui.QColor(style.TEXT_DIM))
                p.drawText(r, Qt.AlignCenter, "Ctrl+K")

    def help(self):
        if self.analysis and self.owner.processing and self.owner.processing.panel:
            self.owner.processing.panel.help_button.open()
            return
        if self.popup and self.popup.isVisible():
            self.popup.help_button.click()
            return
        key = self.owner.current_tool_key() if self.analysis else (
            "analysis" if self.host.datasets else "open")
        self.open(guide=key)

    def open(self, *_, guide=None):
        h = self.host
        if h._import_busy or h._restoring or h._drag:
            return
        if self.popup is None:
            self.popup = ToolFinder(self)
        self.popup.open(guide)


class _Library:
    """Share a short history between both windows, including in portable mode."""
    def __init__(self, host):
        self.host = host
        self.pins = self._read("pinned")
        self.recent = self._read("recent")[:6]

    def _read(self, name):
        if not self.host.tools.persist:
            return []
        raw = self.host._settings.value("finder/" + name, "[]", type=str)
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return []
        if not isinstance(data, list):
            return []
        return list(dict.fromkeys(k for k in data if isinstance(k, str) and k in TOOLS_BY_KEY))

    def _save(self, name, items):
        if self.host.tools.persist:
            self.host._settings.setValue("finder/" + name, json.dumps(items))

    def toggle(self, key):
        if key in self.pins:
            self.pins.remove(key)
        else:
            self.pins.insert(0, key)
        self._save("pinned", self.pins)

    def remember(self, key):
        self.recent = [key, *(k for k in self.recent if k != key)][:6]
        self._save("recent", self.recent)


class _Rows(QtWidgets.QStyledItemDelegate):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.symbols = {}

    def sizeHint(self, option, index):
        return QtCore.QSize(150, 54)

    def paint(self, p, option, index):
        key = index.data(Qt.UserRole)
        tool = TOOLS_BY_KEY[key]
        reason = self.panel.reasons.get(key)
        pinned = key in self.panel.library.pins
        active = bool(option.state & QtWidgets.QStyle.State_Selected)
        hover = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        box = option.rect.adjusted(1, 1, -1, -1)
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if active or hover:
            p.setBrush(tinted(style.ACCENT, .125) if active else QtGui.QColor(style.CARD))
            p.drawRoundedRect(box, 6, 6)
        if active:
            p.setBrush(QtGui.QColor(style.ACCENT))
            p.drawRoundedRect(box.left(), box.top()+11, 3, 30, 1.5, 1.5)
        ink = style.TEXT_MUTE if reason else style.ACCENT
        kind = tool.pair_method or key
        if (kind, ink) not in self.symbols:
            self.symbols[kind, ink] = icons.tool(kind, 19, ink)
        p.drawPixmap(box.left()+15, box.top()+16, self.symbols[kind, ink])
        r = box.adjusted(46, 0, -47, 0)
        f = QtGui.QFont(option.font)
        f.setPixelSize(12)
        p.setFont(f)
        fm = p.fontMetrics()
        flags = Qt.AlignVCenter | Qt.AlignLeft
        tag = reason or tool.shortcut or tool.group
        badge = QtCore.QRect(r.right()-fm.horizontalAdvance(tag)-12, box.top()+15,
                             fm.horizontalAdvance(tag)+13, 22)
        if reason:
            p.setBrush(tinted(style.TEXT_MUTE, .11))
            p.drawRoundedRect(badge, 5, 5)
        p.setPen(QtGui.QColor(style.TEXT_DIM if reason else style.TEXT_MUTE))
        p.drawText(badge, Qt.AlignCenter, tag)
        r.setRight(badge.left()-8)
        p.setPen(QtGui.QColor(style.TEXT_MUTE if reason else style.TEXT_DIM))
        p.drawText(r.adjusted(0, 25, 0, -4), flags, fm.elidedText(tool.hint, Qt.ElideRight, r.width()))
        f.setPixelSize(14)
        f.setWeight(QtGui.QFont.DemiBold)
        p.setFont(f)
        p.setPen(QtGui.QColor(style.TEXT_DIM if reason else style.TEXT))
        p.drawText(r.adjusted(0, 4, 0, -25), flags,
                   p.fontMetrics().elidedText(tool.title, Qt.ElideRight, r.width()))
        p.translate(box.right()-21, box.top()+26)
        path = QtGui.QPainterPath(QtCore.QPointF(-5, -7))
        for x, y in ((5, -7), (5, 7), (0, 3.5), (-5, 7)):
            path.lineTo(x, y)
        path.closeSubpath()
        c = QtGui.QColor(style.ACCENT if pinned else style.TEXT_MUTE if active or hover else style.LINE_HI)
        p.setPen(QtGui.QPen(c, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(c if pinned else Qt.NoBrush)
        p.drawPath(path)
        p.restore()


class ToolFinder(QtWidgets.QFrame):
    def __init__(self, trigger):
        from .tool_guide import ToolGuide
        super().__init__(trigger.owner, Qt.Popup | Qt.FramelessWindowHint)
        self.trigger, self.host = trigger, trigger.host
        self._bookmark_press = None
        self.setObjectName("ToolFinder")
        self.setAccessibleName(trigger.accessibleName())
        if not hasattr(self.host, "_tool_library"):
            self.host._tool_library = _Library(self.host)
        self.library = self.host._tool_library
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(6)
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(4, 0, 4, 0)
        layout.addLayout(head)
        self.query = QtWidgets.QLineEdit()
        self.query.setObjectName("FinderQuery")
        self.query.setAccessibleName("查找工具")
        self.query.setPlaceholderText("搜索工具，试试“小波”、“f-k”或“信噪比”")
        self.query.setClearButtonEnabled(True)
        head.addSpacing(22)
        head.addWidget(self.query, 1)
        self.help_button = ActionButton("指南  F1")
        self.help_button.setObjectName("FinderFilter")
        self.help_button.setAccessibleName("显示所选工具的操作指南")
        self.help_button.setToolTip("查看所选工具的准备、操作和读图提示  ·  F1")
        self.help_button.setCheckable(True)
        self.help_button.setAutoDefault(False)
        self.help_button.setCursor(Qt.PointingHandCursor)
        self.help_button.clicked.connect(self._toggle_guide)
        head.addWidget(self.help_button)
        close = ActionButton("Esc")
        close.setAccessibleName("关闭查找工具")
        close.setObjectName("FinderClose")
        close.clicked.connect(self.close)
        head.addWidget(close)
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(3)
        self.filters = QtWidgets.QButtonGroup(self)
        for name in (ALL, STARRED, *GROUPS):
            if trigger.analysis and name == WORK:
                continue
            b = ActionButton(name)
            b.setObjectName("FinderFilter")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            bar.addWidget(b)
            self.filters.addButton(b)
        bar.addStretch()
        self.filters.buttons()[0].setChecked(True)
        layout.addLayout(bar)
        self.results = QtWidgets.QListWidget()
        self.results.setObjectName("FinderResults")
        self.results.setAccessibleName("工具列表")
        self.results.setUniformItemSizes(True)
        self.results.setMouseTracking(True)
        self.results.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.results.setCursor(Qt.PointingHandCursor)
        self.results.setItemDelegate(_Rows(self))
        layout.addWidget(self.results, 1)
        self.empty = QtWidgets.QLabel()
        self.empty.setObjectName("Hint")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setFixedHeight(108)
        layout.addWidget(self.empty, 1)
        self.notes = ToolGuide()
        self.notes.hide()
        layout.addWidget(self.notes)
        bottom = QtWidgets.QHBoxLayout()
        bottom.setContentsMargins(6, 0, 4, 0)
        layout.addLayout(bottom)
        self.guide = QtWidgets.QLabel()
        self.guide.setObjectName("Hint")
        self.guide.setFixedHeight(30)
        bottom.addWidget(self.guide, 1)
        self.demo = ActionButton("用示例体验  Ctrl+Enter")
        self.demo.setObjectName("Primary")
        self.demo.setFixedHeight(28)
        self.demo.setAccessibleName("用示例体验当前工具")
        self.demo.setToolTip("载入内置示例并打开已选中的分析工具")
        self.demo.setCursor(Qt.PointingHandCursor)
        self.demo.clicked.connect(lambda: self.run(example=True))
        bottom.addWidget(self.demo)
        self.count = QtWidgets.QLabel()
        self.count.setObjectName("Hint")
        bottom.addWidget(self.count)
        self.query.textChanged.connect(self.refresh)
        self.filters.buttonClicked.connect(self.refresh)
        self.results.currentRowChanged.connect(self._guide)
        self.results.itemClicked.connect(self.run)
        for obj in (self.query, self.results, self.results.viewport(), self.help_button,
                    self.demo, close, *self.filters.buttons()):
            obj.installEventFilter(self)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QtGui.QPainter(self) as p:
            _lens(p, QtCore.QPointF(26, self.query.geometry().center().y()), style.ACCENT)
            p.setPen(QtGui.QColor(style.LINE))
            for y in (self.filters.buttons()[0].y()-4, self.guide.y()-3):
                p.drawLine(13, y, self.width()-13, y)

    def open(self, guide=None):
        if self.isVisible():
            self.close()
            return
        owner = self.trigger.owner
        bounds = owner.screen().availableGeometry().adjusted(8, 8, -8, -8)
        self.ensurePolished()
        self.setFixedWidth(min(626, bounds.width()))
        self._capacity = max(2, min(7, (min(owner.height(), bounds.height())-170)//54))
        group = COMPARE if guide and TOOLS_BY_KEY[guide].pair_method else ALL
        next(b for b in self.filters.buttons() if b.text() == group).setChecked(True)
        self.help_button.setChecked(bool(guide))
        with QtCore.QSignalBlocker(self.query):
            self.query.clear()
        self.refresh(keep=guide)
        at = owner.mapToGlobal(QtCore.QPoint((owner.width()-self.width())//2,
                                              max(18, (owner.height()-150-self._capacity*54)//4)))
        self.move(max(bounds.left(), min(at.x(), bounds.right()-self.width()+1)),
                  max(bounds.top(), min(at.y(), bounds.bottom()-self.height()+1)))
        self.show()
        self.query.setFocus(Qt.PopupFocusReason)
        Reveal.tint(self, style.PANEL, .55, style.MOTION["menu"])

    def selected(self):
        item = self.results.currentItem()
        return item.data(Qt.UserRole) if item else None

    def refresh(self, *_, keep=None):
        group = self.filters.checkedButton().text()
        query = normalized(self.query.text())
        direct = group == COMPARE or any(marker in query for marker in ("对比", "比较", "差", "ab"))
        known = self.library.pins + self.library.recent
        tools = [t for t in TOOLS_BY_KEY.values()
                 if not (self.trigger.analysis and t.group == WORK)
                 and not (t.needs == "empty" and self.host.datasets)
                 and (not t.pair_method or direct or t.key in known)
                 and (group == ALL or t.group == group or (group == STARRED and t.key in self.library.pins)
                      or (t.pair_method and direct and TOOLS_BY_KEY[t.pair_method].group == group))]
        inspector = self.trigger.owner if self.trigger.analysis else None
        self.reasons = {t.key: reason for t in tools if (reason := unavailable(t, self.host, inspector=inspector))}
        rows = matches(self.query.text(), tools, self.library.pins, self.library.recent, self.reasons)
        self.results.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.empty.setText("还没有收藏。点击工具右侧的书签，或按 Ctrl+D 收藏。"
                           if group == STARRED and not tools else "没有找到匹配的工具。试试简短的关键词或切换分类。")
        row = 0
        with QtCore.QSignalBlocker(self.results):
            self.results.clear()
            for i, tool in enumerate(rows):
                item = QtWidgets.QListWidgetItem(tool.title)
                item.setData(Qt.UserRole, tool.key)
                reason = self.reasons.get(tool.key)
                detail = tool.hint + (" · " + reason if reason else "")
                if tool.key in self.library.pins:
                    detail += " · 已收藏"
                item.setData(Qt.AccessibleDescriptionRole, detail)
                item.setToolTip(detail)
                self.results.addItem(item)
                if keep == tool.key:
                    row = i
            if rows:
                self.results.setCurrentRow(row)
                self.results.scrollToItem(self.results.currentItem())
        self.count.setText(f"{len(rows)} 项")
        self._guide()
        self.query.setFocus(Qt.OtherFocusReason)

    def _toggle_guide(self, *_):
        self._guide()
        self.query.setFocus(Qt.OtherFocusReason)

    def _guide(self, *_):
        key = self.selected()
        offer = key and not self.host.datasets and TOOLS_BY_KEY[key].group != WORK
        self.demo.setVisible(bool(offer))
        self.count.setVisible(not offer)
        toggle = "取消收藏" if key in self.library.pins else "收藏"
        self.guide.setText("↑ ↓  选择     " + ("" if key in self.reasons else "Enter  打开     ") +
                           f"Ctrl+D  {toggle}" if key else "Esc  关闭")
        expand = bool(key and self.help_button.isChecked())
        self.notes.setVisible(expand)
        capacity = self._capacity
        if expand:
            self.notes.describe(key, self.contentsRect().width()-24)
            # Keep the search box still. Make room for guidance in whole rows.
            capacity = max(1, capacity - (self.notes.height()+6+53)//54)
        self.results.setFixedHeight(54 * min(capacity, self.results.count()))
        self.layout().activate()
        self.resize(self.width(), self.layout().sizeHint().height())
        if key:
            self.results.scrollToItem(self.results.currentItem())

    def _pin(self, key):
        if key:
            self.library.toggle(key)
            self.refresh(keep=key)

    def eventFilter(self, obj, event):
        if obj is self.results.viewport() and event.type() in (
                QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.ToolTip):
            pos = event.pos() if event.type() == QtCore.QEvent.ToolTip else event.position().toPoint()
            item = self.results.itemAt(pos)
            pin = item.data(Qt.UserRole) if item and obj.width()-40 <= pos.x() < obj.width() else None
            if event.type() == QtCore.QEvent.ToolTip:
                if pin:
                    hint = "取消收藏" if pin in self.library.pins else "收藏"
                    QtWidgets.QToolTip.showText(event.globalPos(), hint + "  ·  Ctrl+D", obj)
                    return True
            elif event.button() == Qt.LeftButton:
                if event.type() == QtCore.QEvent.MouseButtonPress:
                    self._bookmark_press = pin
                    return bool(pin)
                start, self._bookmark_press = self._bookmark_press, None
                if start and start == pin:
                    self._pin(pin)
                if start or pin:
                    return True
        if event.type() != QtCore.QEvent.KeyPress:
            return False
        key = event.key()
        if key == Qt.Key_F1:
            self.help_button.click()
        elif key in (Qt.Key_Up, Qt.Key_Down):
            n = self.results.count()
            if n:
                self.results.setCurrentRow((self.results.currentRow() + (1 if key == Qt.Key_Down else -1)) % n)
        elif key in (Qt.Key_Tab, Qt.Key_Backtab) and event.modifiers() & Qt.ControlModifier:
            buttons = self.filters.buttons()
            backward = key == Qt.Key_Backtab or bool(event.modifiers() & Qt.ShiftModifier)
            index = buttons.index(self.filters.checkedButton()) + (-1 if backward else 1)
            buttons[index % len(buttons)].click()
        elif key == Qt.Key_D and event.modifiers() == Qt.ControlModifier:
            self._pin(self.selected())
        elif key == Qt.Key_Escape or (key == Qt.Key_K and event.modifiers() == Qt.ControlModifier):
            self.close()
        elif key in (Qt.Key_Enter, Qt.Key_Return) and obj in (self.query, self.results):
            self.run(example=self.demo.isVisible() and event.modifiers() == Qt.ControlModifier)
        else:
            return False
        return True

    def mousePressEvent(self, event):
        if not self.rect().contains(event.pos()):
            self.setAttribute(Qt.WA_NoMouseReplay)
        super().mousePressEvent(event)

    def run(self, *_, example=False):
        key = self.selected()
        h = self.host
        if not key or h._import_busy or h._restoring:
            return
        tool = TOOLS_BY_KEY[key]
        from .workbench import demo
        if example and not h.datasets and tool.group != WORK:
            self.close()
            if key in SECTION_TOOLS:
                self.library.remember(key)
                h.open_section_tool(key, sample=True)
                return
            if tool.needs in ("pair", "sections"):
                shifted = (key in ("correlation", "attribute_pair") or tool.group == QUALITY or
                           (tool.pair_method and TOOLS_BY_KEY[tool.pair_method].group == TOOLS))
                demo(h, delayed=shifted)
            else:
                h.btn_sample.click()
        inspector = self.trigger.owner if self.trigger.analysis else None
        if unavailable(tool, h, inspector=inspector):
            self.refresh(keep=key)
            return
        self.close()
        self.library.remember(key)
        if key in SECTION_TOOLS:
            h.open_section_tool(key, inspector)
            return
        if key == "zero_offset" and inspector is not None:
            with QtCore.QSignalBlocker(inspector.source):
                inspector.source.setCurrentIndex(inspector.section_source())
            inspector.navigate_to(key)
            return
        if tool.group != WORK:
            h.open_analysis(tool=key)
            return
        if key in ("grid", "reset"):
            h.focus_action.setChecked(False)
        actions = dict(open=h.open_file, demo=h.btn_sample.click, demo_pair=h.btn_compare_sample.click,
                       demo_delay=lambda: demo(h, delayed=True),
                       project=h.open_figure_project, settings=h.open_preferences, analysis=h.open_analysis,
                       export=h.export_volume, grid=h.section_grid.switch_layout, focus=h.focus_action.toggle,
                       trace=lambda: h._toggle_content("trace"), volume=lambda: h._toggle_content("right"),
                       reset=h.reset_panel_layout, rename=lambda: h.tools.rename(h.active))
        actions[key]()
