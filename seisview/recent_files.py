"""Two-line recent data entries shared by the start page and the recent menu."""
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import style
from .models import source_hint
from .session import recent_id

Qt = QtCore.Qt


def directory_text(entry, entries, fm, width):
    """When paths collide after elision, retain a distinguishing folder."""
    file = Path(entry.path)
    parent = file.parent
    elide = lambda p: fm.elidedText(str(p), Qt.ElideMiddle, width)
    label = elide(parent)
    if "…" not in label:
        return label
    peers = [Path(e.path).parent for e in entries
             if Path(e.path).name.casefold() == file.name.casefold()
             and Path(e.path).parent != parent and elide(Path(e.path).parent) == label]
    if not peers:
        return label
    for count in range(1, len(parent.parts)+1):
        tail = parent.parts[-count:]
        if all(tail != other.parts[-count:] for other in peers):
            return elide(Path(parent.anchor, "…", *tail)) if count < len(parent.parts) else label
    return label


class RecentRow(QtWidgets.QPushButton):
    def __init__(self, host, menu=None):
        super().__init__()
        self.host, self.menu = host, menu
        self.setObjectName("RecentRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setStyleSheet(f"""
            QPushButton#RecentRow {{background:transparent; border:1px solid transparent;
                                   border-radius:6px; padding:0;}}
            QLabel {{background:transparent; border:0; padding:0;}}
            QToolButton {{background:transparent; border:0; font-size:17px; color:{style.TEXT};}}
            QToolButton:hover {{background:{style.BTN_HOVER};}}
        """)
        self.setFixedHeight(max(48, self.fontMetrics().height()*2+12))
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(12, 4, 8 if menu else 12, 4)
        grid.setSpacing(1)
        grid.setColumnStretch(0, 1)
        self.title, self.directory = QtWidgets.QLabel(), QtWidgets.QLabel()
        for n, label in enumerate((self.title, self.directory)):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            label.setTextFormat(Qt.PlainText)
            label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
            if not menu:
                label.setAlignment(Qt.AlignCenter)
            grid.addWidget(label, n, 0)
        self.clicked.connect(self.open_entry)
        if menu:
            self.badge = QtWidgets.QLabel()
            self.badge.setAttribute(Qt.WA_TransparentForMouseEvents)
            grid.addWidget(self.badge, 0, 1, 2, 1)
            self.more = QtWidgets.QToolButton(self)
            self.more.setText("…")
            self.more.setAccessibleName("更多文件操作")
            self.more.setFixedSize(30, 28)
            self.more.clicked.connect(self.options)
            self.more.hide()
            grid.setColumnMinimumWidth(2, 32)
            self.setContextMenuPolicy(Qt.CustomContextMenu)
            self.customContextMenuRequested.connect(self.options)

    def bind(self, entry, entries):
        self.entry, self.entries = entry, entries
        self.missing = bool(self.menu and not entry.exists())
        identity = recent_id(entry.path, entry.key)
        loaded = next((i for i, ds in enumerate(self.host.datasets)
                       if ds.path and recent_id(ds.path, ds.key) == identity), None)
        color = style.TEXT_MUTE if self.missing else style.TEXT
        self.number = ""
        if loaded is not None and not self.missing:
            color = style.SCREEN_LINES[loaded]
            self.number = f"{loaded+1} · "
        self.title.setStyleSheet(f"color:{color}; font-size:14px; font-weight:600;")
        self.directory.setStyleSheet(f"color:{style.TEXT_MUTE if self.missing else style.TEXT_DIM}; font-size:12px;")
        if self.menu:
            self.badge.setText("重新定位" if self.missing else "")
            if loaded is not None and not self.missing:
                pix = QtGui.QPixmap(32, 32)
                pix.setDevicePixelRatio(2)
                pix.fill(Qt.transparent)
                painter = QtGui.QPainter(pix)
                painter.setRenderHint(QtGui.QPainter.Antialiasing)
                painter.setPen(QtGui.QPen(QtGui.QColor(style.OK), 1.7))
                painter.drawPolyline([QtCore.QPoint(2, 8), QtCore.QPoint(6, 12), QtCore.QPoint(14, 3)])
                painter.end()
                self.badge.setPixmap(pix)
            self.badge.setStyleSheet(f"color:{style.ACCENT};")
        self.setAccessibleName(entry.label() + " " + entry.path)
        self._labels()

    def _labels(self):
        if not hasattr(self, "entry"):
            return
        width = self.width()-26
        if self.menu:
            width -= self.badge.sizeHint().width()+36
        width = max(90, width)
        fm = self.title.fontMetrics()
        path = Path(self.entry.path)
        if (not self.menu and path.suffix.lower() == ".npy" and self.entry.key == path.stem
                and not self.entry.alias):
            title = fm.elidedText(path.name, Qt.ElideMiddle, width)
        else:
            title = self.number + self.host._recent_text(self.entry, "", fm, width - fm.horizontalAdvance(self.number))
        directory = directory_text(self.entry, self.entries, self.directory.fontMetrics(), width)
        self.title.setText(title)
        self.directory.setText(directory)
        self.setToolTip(source_hint(self.entry.path, self.entry.key) if "…" in title+directory else "")

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.menu:
            self.more.move(self.width() - 39, (self.height()-self.more.height()) // 2)
        self._labels()

    def paintEvent(self, ev):
        # Only the background and keyboard ring change. Keep child labels and layout intact.
        focus = self.property("keyFocus")
        if not focus and not self.property("pointed"):
            return
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtGui.QPen(QtGui.QColor(style.LINE_HI)) if focus else Qt.NoPen)
            if self.property("pointed"):
                p.setBrush(QtGui.QColor(style.BTN_HOVER))
            p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 6, 6)

    def _state(self, key, active):
        if bool(self.property(key)) != active:
            self.setProperty(key, active)
            self.update()

    def highlight(self, active):
        self._state("pointed", active)
        if self.menu:
            self.more.setVisible(active)

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        self._state("keyFocus", ev.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason,
                                                 Qt.ShortcutFocusReason))

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        self._state("keyFocus", False)

    def enterEvent(self, ev):
        super().enterEvent(ev)
        if self.menu:
            self.menu.point_at(self)
        else:
            self.highlight(True)

    def mouseMoveEvent(self, ev):
        super().mouseMoveEvent(ev)
        if self.menu and self.rect().contains(ev.position().toPoint()):
            self.menu.point_at(self)

    def leaveEvent(self, ev):
        super().leaveEvent(ev)
        if self.menu:
            if self.menu.current is self:
                self.menu.point_at(None)
        else:
            self.highlight(False)

    def hideEvent(self, ev):
        self.highlight(False)
        super().hideEvent(ev)

    def open_entry(self):
        if self.menu:
            self.menu.close()
        self.host._open_recent(self.entry)

    def options(self):
        popup = QtWidgets.QMenu(self)
        folder = popup.addAction("打开所在文件夹")
        folder.setEnabled(Path(self.entry.path).parent.is_dir())
        copy = popup.addAction("复制完整路径")
        forget = popup.addAction("从最近记录移除")
        self.menu.point_at(None)
        choice = popup.exec(self.mapToGlobal(QtCore.QPoint(self.width()-80, self.height()-5)))
        popup.deleteLater()
        if not choice:
            self.menu.sync_pointer()
            return
        self.menu.close()
        if choice is folder:
            url = QtCore.QUrl.fromLocalFile(str(Path(self.entry.path).absolute().parent))
            QtGui.QDesktopServices.openUrl(url)
        elif choice is copy:
            QtWidgets.QApplication.clipboard().setText(self.entry.path)
            self.host.status.setText("已复制文件路径。")
        elif choice is forget:
            self.host._forget_recent(self.entry)


class RecentMenu(QtWidgets.QMenu):
    """Keep the project, session and reload commands outside the scroll area."""
    def __init__(self, host):
        super().__init__(host.btn_recent)
        self.host = host
        self.current = None
        self.rows = []
        self.block = None

    def add_files(self, entries):
        self.current = None
        self.rows = []
        self.block = None
        if not entries:
            return
        header = QtWidgets.QWidgetAction(self)
        caption = QtWidgets.QLabel("最近文件")
        caption.setStyleSheet(f"background:{style.CARD}; color:{style.TEXT_MUTE}; padding:5px 12px;")
        header.setDefaultWidget(caption)
        header.setEnabled(False)
        self.addAction(header)
        self.block = QtWidgets.QWidgetAction(self)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(f"QScrollArea, QWidget#RecentList {{background:{style.CARD}; border:0;}}")
        body = QtWidgets.QWidget()
        body.setObjectName("RecentList")
        column = QtWidgets.QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for entry in entries:
            row = RecentRow(self.host, self)
            row.bind(entry, entries)
            self.rows.append(row)
            column.addWidget(row)
        self.scroll.setWidget(body)
        self.scroll.verticalScrollBar().valueChanged.connect(self.sync_pointer)
        area = self.host.screen().availableGeometry()
        h = self.rows[0].height()
        self.scroll.setMinimumWidth(min(420, area.width()-70))
        self.scroll.setFixedHeight(min(h*len(entries), h*6, max(h, area.height()-280)))
        self.block.setDefaultWidget(self.scroll)
        self.addAction(self.block)

    def point_at(self, current):
        previous, self.current = self.current, current
        if previous is current:
            return
        if previous is not None:
            previous.highlight(False)
        if current is not None:
            current.highlight(True)

    def hideEvent(self, ev):
        self.point_at(None)
        super().hideEvent(ev)

    def sync_pointer(self):
        # Scrolling moves the content even when the mouse never moves.
        if not self.block or not self.isVisible():
            return
        pos = QtGui.QCursor.pos()
        viewport = self.scroll.viewport()
        current = None
        if viewport.rect().contains(viewport.mapFromGlobal(pos)):
            body = self.scroll.widget()
            row = body.childAt(body.mapFromGlobal(pos))
            while row and row is not body and not isinstance(row, RecentRow):
                row = row.parentWidget()
            if isinstance(row, RecentRow):
                current = row
        self.point_at(current)

    def leaveEvent(self, ev):
        self.point_at(None)
        super().leaveEvent(ev)

    def keyPressEvent(self, event):
        if self.block and self.activeAction() is self.block:
            row = next((r for r in self.rows if r.hasFocus()), None)
            key = event.key()
            if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                (row or self.rows[0]).click()
                return
            if key in (Qt.Key_Up, Qt.Key_Down):
                index = ((self.rows.index(row) + (1 if key == Qt.Key_Down else -1)) if row
                         else (0 if key == Qt.Key_Down else len(self.rows)-1))
                if 0 <= index < len(self.rows):
                    self.rows[index].setFocus(Qt.TabFocusReason)
                    self.scroll.ensureWidgetVisible(self.rows[index])
                    self.point_at(None)
                    return
        super().keyPressEvent(event)
