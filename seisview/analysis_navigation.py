"""Shared slice navigation for the three analysis pages."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .widgets import PlayheadTrack, WheelSafeSpinBox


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
        self.index = WheelSafeSpinBox()
        self.index.setKeyboardTracking(False)
        self.track = PlayheadTrack()
        self.track.setMinimumWidth(80)
        self.prev = self._step_button("‹", "上一切片", "PgUp", -1)
        self.next = self._step_button("›", "下一切片", "PgDown", 1)
        self.workspace = QtWidgets.QToolButton()
        self.workspace.setObjectName("Recent")
        self.workspace.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.workspace.setCursor(QtCore.Qt.PointingHandCursor)
        self.menu = QtWidgets.QMenu(self.workspace)
        self.workspace.setMenu(self.menu)
        self.return_action = self.menu.addAction("返回主界面位置")
        self.send_action = self.menu.addAction("在主界面查看")
        self.return_action.triggered.connect(self.resume)
        self.send_action.triggered.connect(self.applyRequested)
        self.workspace.hide()
        self._scope = ""
        self._reference = None
        for widget in (self.label, self.index, self.prev, self.track, self.next, self.workspace):
            row.addWidget(widget, int(widget is self.track))

        self._local = {}
        self._key = None
        self._motion = QtCore.QTimer(self, singleShot=True, interval=33)
        self._motion.timeout.connect(self.preview)
        self.track.seek.connect(self._seek)
        self.track.seekFinished.connect(self._commit)
        self.index.valueChanged.connect(self._commit)
        self.hide()

    def _step_button(self, text, name, key, delta):
        button = QtWidgets.QPushButton(text)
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
        return mode, tuple(vol.shape), vol.dt, vol.dx, vol.ds, vol.meta.get("time_known", True), unique

    def position(self, ds, mode):
        return self._local.get(self.key(ds.vol, mode), ds.pos[mode])

    def reset(self):
        self._local.clear()
        self.suspend()

    def suspend(self):
        self._motion.stop()
        self._key = None
        self.track.set_reference(None)
        self.workspace.hide()
        self.hide()

    def bind(self, ds, mode, *, keep=False, can_apply=True):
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

    def _sync_workspace(self):
        # Showing a button during a drag would move the track under the pointer.
        self.track.set_reference(self._reference)
        if self.track._dragging:
            return
        value = self.index.value()
        if value == self._reference:
            self._local.pop(self._key, None)
        if self.following:
            self.workspace.hide()
            return
        unit = {"shot": "炮", "recv": "道", "time": "个时间切片"}[self._key[0]]
        self.workspace.setText(f"主界面 {self._reference}")
        self.return_action.setText(f"返回主界面的第 {self._reference} {unit}")
        self.send_action.setText(f"在主界面查看第 {value} {unit}{self._scope}")
        self.workspace.show()

    def resume(self):
        if self._key is None:
            return
        self._motion.stop()
        self._local.pop(self._key, None)
        self.workspace.hide()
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
