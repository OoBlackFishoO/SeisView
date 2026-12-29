"""Handle title drags. Live panels stay in their splitters until release."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt, QEvent, QPoint, QRect

from . import style
from .drag_overlay import DragOverlay, RowOverlay
from .drop_plan import DropTargets, reordered
from .layout_config import PANEL_LABELS
from .view2d import SlicePanel, screen_line_styles


class DockingController(QtCore.QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.overlay = None
        self.paused = False

    def _freeze(self):
        h = self.host
        h.tools.flush_seek()
        if h._timer.isActive():
            self.paused = True
            h._timer.stop()
        h.playback.cancel()

    def _resume(self):
        h = self.host
        if self.paused:
            self.paused = False
            if h.datasets and h._navigation_count() > 1 and not h._import_busy:
                h._timer.start(int(h.speed_combo.currentData()))

    def _watch_drag(self, header, target):
        header.installEventFilter(self.host)
        header.setCursor(Qt.OpenHandCursor)
        self.host._drag_watch[header] = target

    def _drag_kind(self, target):
        if target is self.host.trace_frame:
            return "trace"
        if target is self.host.right_frame:
            return "right"
        return "slice"

    def _begin_drag(self, header, target, pos, modifiers=0):
        h = self.host
        self.cancel(immediate=True)
        reorder = isinstance(target, SlicePanel)
        row = isinstance(target, int)
        if (h._left_animating or not h.datasets or h._import_busy or h._restoring
                or (row and len(h.datasets) < 2) or (reorder and h.section_grid.detail is not None)):
            return False
        h._drag = dict(header=header, target=target, press=pos, active=False,
                       group=target is h.slice_wrap, reorder_only=reorder, row=row, intent=None)
        return False

    def _rects(self, reorder):
        h = self.host
        if reorder:
            targets = ((k, h.panels[k]) for k in h.render_slots())
        else:
            targets = ((k, getattr(h, h._LEAF_OF[k])) for k in h._layout_vis())
        return {key: QRect(w.mapTo(h.work_host, QPoint()), w.size())
                for key, w in targets if w.isVisible() and w.width() and w.height()}

    def _lift(self, d):
        h = self.host
        target = d["target"]
        reorder = d["reorder_only"]
        if not d["row"]:
            rects = self._rects(reorder)
            source = target.slot if reorder else self._drag_kind(target)
            if len(rects) < 2 or source not in rects:
                return False
        h._stop_layout_anim()
        h._stop_all_size_anims()
        self._freeze()
        d["active"] = True
        d["header"].setCursor(Qt.ClosedHandCursor)
        d["sources"] = tuple(map(id, h.datasets))
        if d["row"]:
            d["header"].setDown(False)
            self.overlay = RowOverlay(h, target)
        else:
            name = h.datasets[source].display_name if reorder else PANEL_LABELS[source]
            color = screen_line_styles(len(h.datasets))[source][0] if reorder else style.ACCENT
            d["targets"] = DropTargets(h, source, rects)
            self.overlay = DragOverlay(h, rects, source, name, color)
        self.overlay.finish.finished.connect(self._finished)
        QtWidgets.QApplication.instance().installEventFilter(self)
        return True

    def _finished(self):
        self.overlay = None
        self._resume()

    def _move_drag(self, pos):
        d = self.host._drag
        if not d:
            return
        if not d["active"]:
            if (pos - d["press"]).manhattanLength() <= self.host._DRAG_SLOP:
                return
            if not self._lift(d):
                self.cancel()
                return
        if d["row"]:
            d["intent"] = self.overlay.track(self.host.sources.mapFromGlobal(pos))
            return
        local = self.host.work_host.mapFromGlobal(pos)
        plan = d["targets"].at(local)
        if (pos - d["press"]).manhattanLength() <= self.host._DRAG_SLOP:
            plan = None
        d["intent"] = plan
        self.overlay.track(local, plan)

    def _end(self):
        h = self.host
        d, h._drag = h._drag, None
        QtWidgets.QApplication.instance().removeEventFilter(self)
        if d:
            d["header"].setCursor(Qt.PointingHandCursor if d["row"] else Qt.OpenHandCursor)
        return d

    def cancel(self, *, immediate=False):
        if self.host._drag:
            self._end()
        if self.overlay:
            if immediate or style.reduce_motion:
                self.overlay.discard()
                self._finished()
            elif not self.overlay.landing:
                self.overlay.land()

    def _finish_drag(self, pos):
        h = self.host
        d = h._drag
        if not d or not d["active"]:
            self._end()
            return
        # A fast flick may finish at a different position than the last move.
        self._move_drag(pos)
        self._end()
        plan = d["intent"]
        if (not plan or d["sources"] != tuple(map(id, h.datasets))
                or self.overlay.size() != self.overlay.parentWidget().size()):
            self.cancel()
            return
        if d["row"]:
            self._commit_order(plan, all_rows=True)
            if style.reduce_motion:
                self.cancel(immediate=True)
            elif self.overlay:
                self.overlay.land(plan)
            return
        if d["reorder_only"]:
            self._commit_order(plan.order)
            after = self._rects(True)
            destinations = dict(zip(plan.order, after.values()))
        else:
            h.layout_engine.apply_drop(plan)
            destinations = self._rects(False)
        if not self.overlay:
            return
        if style.reduce_motion or destinations.keys() != self.overlay.rects.keys():
            self.cancel(immediate=True)
        else:
            self.overlay.land(destinations)

    def _swap_panel_order(self, src, target):
        self._commit_order(reordered(self.host.render_slots(), src.slot, target.slot))

    def _commit_order(self, order, *, all_rows=False):
        h = self.host
        slots = tuple(range(len(h.datasets))) if all_rows else h.render_slots()
        if tuple(order) == tuple(slots):
            return
        # Hidden trace-only datasets keep their slots. Restore each dataset's
        # own viewport even when unsynchronized plots have identical geometry.
        datasets = list(h.datasets)
        ranges = {k: h.panels[k].view.viewRange() for k in h.render_slots()}
        permutation = list(range(len(datasets)))
        active = h.active
        for dst, src in zip(slots, order):
            permutation[dst] = src
            h.datasets[dst] = datasets[src]
            if src == active:
                h.active = dst
        h.pipeline.reorder(slots, order)
        dest = {old: new for new, old in enumerate(permutation)}
        h._pick_undo = None
        if h._analysis is not None:
            h._analysis.reorder_sources(permutation)
        if h.section_grid.detail is not None:
            h.section_grid.show_detail(dest[h.section_grid.detail])
        watcher = h.file_refresh
        watcher.ignored = {dest[i]: v for i, v in watcher.ignored.items() if i in dest}
        if watcher.pending:
            watcher.check()
        h._refresh_all()
        for src, (x, y) in ranges.items():
            h.panels[dest[src]].view.setRange(xRange=x, yRange=y, padding=0)
        h.section_grid.sync_axes()
        h._update_face_info()
        h._remember_session()

    def eventFilter(self, obj, ev):
        # Installed on the application only during a drag, including when
        # keyboard focus is still inside a spin box or a plot.
        kind = ev.type()
        if kind == QEvent.KeyPress and ev.key() == Qt.Key_Escape:
            self.cancel()
            return True
        if kind == QEvent.ApplicationDeactivate or (obj is self.host and kind == QEvent.WindowDeactivate):
            self.cancel()
        elif (obj is self.host.work_host or obj is self.host.sources) and kind in (QEvent.Resize, QEvent.Hide):
            self.cancel(immediate=True)
        return False

    def event_filter(self, obj, ev):
        h = self.host
        target = h._drag_watch.get(obj)
        if target is None:
            return False
        kind = ev.type()
        if kind == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            return h._begin_drag(obj, target, ev.globalPosition().toPoint(), ev.modifiers())
        if kind == QEvent.MouseButtonDblClick and ev.button() == Qt.LeftButton:
            if isinstance(target, int):
                self.cancel(immediate=True)
                return False
            if isinstance(target, SlicePanel) and h.section_grid.quad:
                self.cancel(immediate=True)
                h.section_grid.toggle(target.slot)
                return True
        if kind == QEvent.MouseMove and h._drag:
            self._move_drag(ev.globalPosition().toPoint())
            return True
        if kind == QEvent.MouseButtonRelease and h._drag and ev.button() == Qt.LeftButton:
            consumed = h._drag["active"] or not h._drag["row"]
            self._finish_drag(ev.globalPosition().toPoint())
            return consumed
        return False
