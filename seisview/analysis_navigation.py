"""Shared slice navigation for the three analysis pages."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .motion import Menu
from .widgets import ActionButton, PlayheadTrack, WheelSafeSpinBox, analysis_input


class SliceTrack(PlayheadTrack):
    """A local playhead with a stable return point for the workspace slice."""

    resumeRequested = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self._pressed_marker = None
        self.reference_text = ""

    def _on_marker(self, x):
        return (self._reference is not None and self._reference != self._pos
                and abs(x-self._x_of(self._reference, self.width())) <= 5)

    def _probe_at(self, x):
        if not self._dragging and self._on_marker(x):
            return self._reference
        return super()._probe_at(x)

    def _clear_pointer(self):
        self._pressed_marker = None
        super()._clear_pointer()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._on_marker(event.position().x()):
            self._pressed_marker = event.position().x()
            event.accept()
            return
        self._pressed_marker = None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pressed_marker is not None:
            if abs(event.position().x()-self._pressed_marker) < QtWidgets.QApplication.startDragDistance():
                return
            self._pressed_marker = None
            self._dragging = True
            self._hover = -1
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pressed_marker is not None and event.button() == QtCore.Qt.LeftButton:
            self._pressed_marker = None
            if self._on_marker(event.position().x()):
                self.resumeRequested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def event(self, event):
        if event.type() == QtCore.QEvent.ToolTip and self._on_marker(event.pos().x()):
            QtWidgets.QToolTip.showText(event.globalPos(), self.reference_text, self)
            return True
        return super().event(event)


class AnalysisNavigation(QtWidgets.QFrame):
    """Follow the workspace until the user starts browsing locally.

    Store an index per matching grid and direction, never a copy of the data.
    During a drag, sample the latest request at most once per tick. Commit
    the exact final index, even if the last move event was coalesced.
    """

    changed = QtCore.Signal()
    preview = QtCore.Signal()
    moving = QtCore.Signal()
    applyRequested = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("Chrome")
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(7)
        self.label = QtWidgets.QLabel()
        self.index = analysis_input(WheelSafeSpinBox())
        self.index.setToolTip("直接输入切片编号，按 Enter 跳转。可用 ↑ ↓ 或左右按钮逐张切换。")
        self.track = SliceTrack()
        self.track.resumeRequested.connect(self.resume)
        self.track.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.track.customContextMenuRequested.connect(self._track_menu)
        self.track.setMinimumWidth(80)
        self.prev = self._step_button("‹", "上一切片", "PgUp", -1)
        self.next = self._step_button("›", "下一切片", "PgDown", 1)
        self.menu = Menu(self.track)
        self.return_action = self.menu.addAction("返回主界面位置")
        self.send_action = self.menu.addAction("在主界面查看")
        self.return_action.triggered.connect(self.resume)
        self.send_action.triggered.connect(self.applyRequested)
        self._scope = ""
        self._reference = None
        for widget in (self.label, self.index, self.prev, self.track, self.next):
            row.addWidget(widget, int(widget is self.track))

        self._local = {}
        self._key = None
        self._motion = QtCore.QTimer(self, singleShot=True, interval=33)
        self._motion.timeout.connect(self.preview)
        self.track.seek.connect(self._seek)
        self.track.seekFinished.connect(self._commit)
        self.track.stepped.connect(self.index.stepBy)
        self.index.valueChanged.connect(self._commit)
        self.hide()

    def _step_button(self, text, name, key, delta):
        button = ActionButton(text)
        button.setAccessibleName(name)
        button.setObjectName("Ghost")
        button.setAutoDefault(False)
        button.setAutoRepeat(True)
        button.setFixedWidth(30)
        button.clicked.connect(lambda: self.index.stepBy(delta))
        shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), button)
        shortcut.activated.connect(button.click)
        return button

    @staticmethod
    def key(vol, mode):
        # Unknown geometry must never propagate a position to another source.
        unique = id(vol) if vol.meta.get("geometry_known") is False else None
        return (mode, *vol.sampling_key(), unique)

    def recalibrate(self, datasets):
        """Keep the independent slice on its own source after a scale edit."""
        if self._key is None:
            return
        mode = self._key[0]
        current = next((ds for ds in datasets if id(ds.vol) == self._owner), None)
        if current is None:
            return
        new = self.key(current.vol, mode)
        if new != self._key:
            if self.following:
                self._local.pop(new, None)
            else:
                self._local[new] = self.index.value()
            self._key = new
        # Retain positions for other sources still using the old grid.
        grids = {self.key(ds.vol, axis) for ds in datasets for axis in ds.pos}
        self._local = {k: v for k, v in self._local.items() if k in grids}

    def select_slice(self, ds, mode, index):
        """Adopt the processing page's local slice without changing the workspace."""
        key = self.key(ds.vol, mode)
        if ds.pos[mode] == index:
            self._local.pop(key, None)
        else:
            self._local[key] = index

    def position(self, ds, mode):
        return self._local.get(self.key(ds.vol, mode), ds.pos[mode])

    def reset(self):
        self._local.clear()
        self.suspend()

    def suspend(self):
        self._motion.stop()
        self._key = None
        self.track.set_reference(None)
        self.hide()

    def bind(self, ds, mode, *, keep=False, can_apply=True):
        self._owner = id(ds.vol)
        key = self.key(ds.vol, mode)
        if keep and self._key == key and (self.index.value() != ds.pos[mode] or mode != ds.mode):
            self._local[key] = self.index.value()
        self._motion.stop()
        self._key = key
        count = ds.vol.slice_index_range(mode)
        self.label.setText({"shot": "共炮点  S", "recv": "共检波点  R", "time": "时间切片  T"}[mode])
        self.index.setAccessibleName(self.label.text())
        self.track.setAccessibleName(self.label.text() + "进度")
        with QtCore.QSignalBlocker(self.index):
            self.index.setRange(0, count-1)
            self.index.setSuffix(f"  / {count-1}")
            self.index.setFixedWidth(max(88, self.index.sizeHint().width()+8))
        value = self.position(ds, mode)
        self.track.set_range(count, value)
        self.send_action.setVisible(can_apply)
        self._reference = ds.pos[mode]
        self._display(value)
        self._sync_workspace()
        self.setVisible(count > 1)
        return value

    def _display(self, value):
        with QtCore.QSignalBlocker(self.index):
            self.index.setValue(value)
        self.track.set_position(value)
        self.prev.setEnabled(value > 0)
        self.next.setEnabled(value < self.index.maximum())

    @property
    def following(self):
        return self._key not in self._local

    def set_scope(self, scope):
        self._scope = scope
        if self._key is not None and not self.following:
            self._sync_workspace()

    def update_reference(self, reference):
        """Refresh the workspace marker while browsing an independent slice."""
        if reference != self._reference:
            self._reference = reference
            self._sync_workspace()

    def _track_menu(self, point):
        if self._key is not None and not self.following and not self.track._dragging:
            self.menu.popup(self.track.mapToGlobal(point))

    def _sync_workspace(self):
        self.track.set_reference(self._reference)
        if self.track._dragging:
            return
        value = self.index.value()
        if value == self._reference:
            self._local.pop(self._key, None)
        if self.following:
            self.track.setToolTip("拖动查看其他切片，点击标记回到主工作区位置。")
            self.menu.hide()
            return
        unit = {"shot": "炮", "recv": "道", "time": "个时间切片"}[self._key[0]]
        self.track.reference_text = f"主工作区 · 第 {self._reference} {unit}，单击返回，右键查看同步操作"
        self.track.setToolTip(self.track.reference_text)
        self.track.setAccessibleDescription(self.track.reference_text)
        self.return_action.setText(f"返回主界面的第 {self._reference} {unit}")
        self.send_action.setText(f"在主界面查看第 {value} {unit}{self._scope}")

    def resume(self):
        if self._key is None:
            return
        self._motion.stop()
        self._local.pop(self._key, None)
        self.changed.emit()

    def _seek(self, value):
        if self._key is None or value == self.index.value():
            return
        self._local[self._key] = value
        self._display(value)
        self.moving.emit()
        if not self._motion.isActive():
            self._motion.start()

    def _commit(self, value):
        if self._key is None:
            return
        self._motion.stop()
        self._local[self._key] = value
        self._display(value)
        self._sync_workspace()
        self.changed.emit()
