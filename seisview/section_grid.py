"""Section splitters and temporary detail view within the section pane."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets


class SectionGrid(QtWidgets.QSplitter):
    """Keep each plot alive when switching between one row and a 2 × 2 grid."""

    def __init__(self, host):
        super().__init__(QtCore.Qt.Vertical)
        self.host = host
        self.quad = False
        # Global settings remember the arrangement only. Older versions also
        # wrote temporary pane switches here, which must not affect a new set.
        saved = getattr(host, "_four_layout", None)
        self.mode = "1x4" if isinstance(saved, dict) and saved.get("mode") == "1x4" else "2x2"
        self._reset_panes()
        self.detail = None
        self._shared_axis = None
        self._custom_split = False
        self._other_split = None
        self._saved_sizes = None
        self._before_compare = None
        self._before_grid = None
        self.setChildrenCollapsible(False)
        self.setHandleWidth(3)
        self.rows = [QtWidgets.QSplitter(QtCore.Qt.Horizontal) for _ in range(2)]
        for index, row in enumerate(self.rows):
            row.setChildrenCollapsible(False)
            row.setHandleWidth(3)
            self.addWidget(row)
            self.setStretchFactor(index, 1)
            row.splitterMoved.connect(lambda pos, i, r=row: self._match_columns(r))
        self.rows[1].hide()
        self.splitterMoved.connect(self._mark_custom)
        self._keys = []
        for key, action in (("Ctrl+Tab", self.cycle), ("Esc", self.restore)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self)
            shortcut.activated.connect(action)
            shortcut.setEnabled(False)
            self._keys.append(shortcut)

    @property
    def two_rows(self):
        return self.quad and self.mode == "2x2"

    def _reset_panes(self):
        self._panes = {"2x2": {"trace": False, "right": False},
                       "1x4": {"trace": True, "right": False}}

    def preferences(self):
        """Workspace snapshot, including temporary switches in both modes."""
        return {"mode": self.mode, **{k: dict(v) for k, v in self._panes.items()}}

    def load_preferences(self, saved):
        if not isinstance(saved, dict):
            return
        if saved.get("mode") in ("2x2", "1x4"):
            self.mode = saved["mode"]
        for name, panes in self._panes.items():
            values = saved.get(name)
            if isinstance(values, dict):
                for key in panes:
                    if isinstance(values.get(key), bool):
                        panes[key] = values[key]

    def remember_panes(self):
        h = self.host
        if self.quad and h._content_shown["slice"]:
            for key in self._panes[self.mode]:
                if key in h._available_panels():
                    self._panes[self.mode][key] = h._content_shown[key]
            h._remember_session()

    def switch_layout(self):
        h = self.host
        if not self.quad or h._is_dragging_active() or h._left_animating:
            return
        next_mode = "1x4" if self.two_rows else "2x2"
        self._transition(next_mode, self._panes[next_mode])
        h._save_ui_state()
        h._remember_session()
        h.status.notify("四图对比　" + ("2 × 2 四宫格" if self.two_rows else "1 × 4 横向并排"))

    def toggle_trace(self):
        h = self.host
        shown = not h._content_shown["trace"]
        self._transition(self.mode, {"trace": shown, "right": False})
        self.remember_panes()
        h.status.notify("已显示「单道波形」。" if shown else "已收起「单道波形」。")

    def _transition(self, next_mode, panes):
        from .workspace import GridPreview
        h = self.host
        reflow = next_mode != self.mode
        before = GridPreview.capture(h, panes)
        h._stop_layout_anim()
        # Splitters may resize each plot several times while moving its siblings.
        # Let the empty holders take those intermediate sizes.
        layouts = [w.layout() for w in h.panel_holders if w.layout().isEnabled()]
        for layout in layouts:
            layout.setEnabled(False)
        h.work_host.setUpdatesEnabled(False)
        h._suppress_window_resize = True
        try:
            previous = None
            if reflow:
                self.restore()
                previous = self._other_split
                self._other_split = self._split_sizes() if self._custom_split else None
                self.mode = next_mode
                self.sync(h.render_slots())
                self.apply_defaults()
            else:
                h._content_shown["trace"] = panes["trace"]
            h._sync_layout_for_count()
            if h._content_shown["right"]:
                h._ensure_view3d()
                h._refresh_faces()
            self.sync_axes()
            h._relayout_content(animate=False, keep_window=self.quad)
            if previous:
                self._custom_split = True
                self._set_split_sizes(previous)
        finally:
            for layout in layouts:
                layout.setEnabled(True)
                layout.invalidate()
                layout.activate()
            h._suppress_window_resize = False
            h.work_host.setUpdatesEnabled(True)
        width = h.layout_engine.four_switch_width() if reflow else h.width()
        height = h.height()
        if not self.quad and h._window_target is not None:
            width, height = h._window_target
        if before is not None:
            GridPreview(h, before, reflow=reflow, width=width, height=height)
        elif (width, height) != (h.width(), h.height()):
            h._resize_keeping_anchor(width, height)
            h._ensure_on_screen()

    def _mark_custom(self, *_):
        self._custom_split = True

    def _split_sizes(self):
        return self.sizes(), self.rows[0].sizes()

    def _set_split_sizes(self, sizes):
        heights, widths = sizes
        for row in self.rows:
            if row.count():
                row.setSizes(widths)
        self.setSizes(heights)

    def _match_columns(self, source):
        self._mark_custom()
        if self.two_rows and self.detail is None:
            other = self.rows[1] if source is self.rows[0] else self.rows[0]
            other.setSizes(source.sizes())

    def sync(self, slots):
        """Distribute holders by renderable faces, keeping trace-only slots hidden."""
        quad = len(slots) == 4
        changed = quad != self.quad
        if changed:
            self.restore()
            self._other_split = None
            self.quad = quad
        if quad and (changed or self._before_grid is None):
            self._use_default_mode()
        if self.detail is None:
            self.rows[1].setVisible(self.two_rows)
        for k, holder in enumerate(self.host.panel_holders):
            row = self.rows[k // 2 if self.two_rows else 0]
            if holder.parentWidget() is not row:
                row.insertWidget(k % 2 if self.two_rows else k, holder)
                changed = True
            visible = k in slots and self.detail in (None, k)
            if visible == holder.isHidden():
                holder.setVisible(visible)
                changed = True
        if changed:
            self._fit_width()
            for row in self.rows:
                for i in range(row.count()):
                    row.setStretchFactor(i, 1)
            self.host.layout_engine._equalize_slice_panels()
        many = len(slots) >= 3
        if many != self.many or quad != (self._before_grid is not None):
            self._adapt_panes(many)

    @property
    def many(self):
        return self._before_compare is not None

    def _adapt_panes(self, many):
        """Apply defaults only when crossing a threshold, never on ordinary refresh."""
        h = self.host
        if not many:
            self._restore_layout(self._before_compare)
            self._before_compare = self._before_grid = None
        else:
            if not self.many:
                self._before_compare = self._current_layout()
                h._content_shown.update(slice=True, right=False)
            if self.quad:
                self._before_grid = self._current_layout()
                # New fourth section, including a remove / append round trip.
                # Explicit session restore applies its snapshot after this.
                self._reset_panes()
                self.apply_defaults()
            elif self._before_grid is not None:
                self._restore_layout(self._before_grid)
                self._before_grid = None
        h._sync_layout_for_count(force_default=self.quad)

    def _restore_layout(self, layout):
        h = self.host
        available = h._available_panels()
        shown, h._layout_preset, h._pair_order = layout
        for key, on in shown.items():
            h._content_shown[key] = on and key in available
        if not any(h._content_shown.values()):
            h._content_shown["slice" if "slice" in available else "trace"] = True

    def preferred_layout(self):
        """Keep the small-comparison preference when saving three or four sections."""
        return self._before_compare or self._current_layout()

    def _current_layout(self):
        h = self.host
        return dict(h._content_shown), h._layout_preset, list(h._pair_order)

    def apply_saved_layout(self, saved=None):
        if self.many:
            self._before_compare = self._current_layout()
            self.host._content_shown.update(slice=True, right=False)
            if self.quad:
                self._before_grid = self._current_layout()
                self.load_preferences(saved)
                self.sync(self.host.render_slots())
                self.apply_defaults()
            self.host._sync_pair_order()

    def _use_default_mode(self):
        # A fixed preference only applies to new groups and explicit resets.
        mode = self.host._four_layout_default
        if mode in ("1x4", "2x2") and mode != self.mode:
            self.mode = mode
            self._other_split = None
            return True
        return False

    def apply_defaults(self, *, reset=False):
        h = self.host
        h._content_shown.update(slice=True, right=False)
        if self.quad:
            if reset:
                if self._use_default_mode():
                    self.restore()
                    self.sync(h.render_slots())
                    self.sync_axes()
                self._panes[self.mode].update(trace=not self.two_rows, right=False)
            available = h._available_panels()
            for key, on in self._panes[self.mode].items():
                h._content_shown[key] = on and key in available

    def reset_sources(self):
        """Forget temporary visibility when replacing or clearing the whole set."""
        self.restore()
        self._other_split = None
        self._shared_axis = None
        for panel in self.host.panels:
            panel.view.share_axis(None)
        self._before_compare = self._before_grid = None

    def equalize(self):
        self.restore()
        self._custom_split = False
        self._balance()

    def _balance(self):
        """Allocate equal *data* rectangles, allowing for shared outer axes."""
        if not self.quad or self.detail is not None or self._custom_split:
            return
        if self.two_rows:
            height = self.height() - self.handleWidth()
            extra = self._axis_space("bottom")
            first = max(1, (height - extra) // 2)
            self.setSizes([first, max(1, height - first)])
            for row in self.rows:
                row.setSizes([10000, 10000])
        else:
            row = self.rows[0]
            extra = self._axis_space("left")
            width = max(1, (self.contentsRect().width() - 3 * row.handleWidth() - extra) // 4)
            row.setSizes([width + extra, width, width, width])

    def _axis_space(self, side):
        if self._shared_axis != side:
            return 0
        axis = self.host.panels[-1 if side == "bottom" else 0].view.getAxis(side)
        return round(axis.minimumHeight() if side == "bottom" else axis.minimumWidth())

    def sync_axes(self):
        """Only omit repeated marks while all four sections share one viewport."""
        h = self.host
        shared = None
        if self.quad and self.detail is None and len(h.datasets) == 4 and h.chk_sync.isChecked():
            views = [p.view for p in h.panels]
            first = views[0]
            ranges = first.viewRange()
            if (first._full[0] and all(ds.mode == h.datasets[0].mode for ds in h.datasets)
                    and all(v._full == first._full and v._extent == first._extent
                            and v._axis_labels == first._axis_labels
                            and v.viewRange() == ranges for v in views[1:])):
                shared = "bottom" if self.two_rows else "left"
        if shared != self._shared_axis:
            self._shared_axis = shared
            for i, p in enumerate(h.panels):
                inner = i < 2 if self.two_rows else i > 0
                p.view.share_axis(shared if inner else None)
            self._balance()

    def _fit_width(self):
        # Only the single row has an aspect cap on ultra-wide screens. Both
        # rows of a 2x2 grid always extend to the edges of the section area.
        margin = 0
        if self.quad and not self.two_rows and self.detail is None:
            plot_h = max(0, self.height() - 80)
            limit = 4 * max(232, 64 + 1.12 * plot_h)
            margin = max(0, int((self.width() - limit) / 2))
        if margin != self.contentsMargins().left():
            self.setContentsMargins(margin, 0, margin, 0)

    def resizeEvent(self, event):
        self._fit_width()
        super().resizeEvent(event)
        self._balance()

    def toggle(self, slot):
        if self.detail is not None:
            self.restore()
        elif self.quad:
            self._saved_sizes = self._split_sizes()
            self.show_detail(slot)
            if self.host.active != slot:
                self.host._on_active_changed(slot)
            self.host.status.setText("单幅查看　Ctrl+Tab 切换数据　Esc 或双击标题返回四图")

    def cycle(self):
        if self.detail is not None:
            self.host._on_active_changed((self.detail + 1) % len(self.host.panels))

    def show_detail(self, slot):
        self.host.back_to_grid.show()
        self.detail = slot
        self.host.renderer.reveal()
        self._fit_width()
        self.sync_axes()
        for key in self._keys:
            key.setEnabled(True)
        for i, row in enumerate(self.rows):
            row.setVisible(i == (slot // 2 if self.two_rows else 0))
        for i, holder in enumerate(self.host.panel_holders):
            holder.setVisible(i == slot)

    def restore(self):
        if self.detail is None:
            return
        self.detail = None
        self.host.renderer.reveal()
        self.host.back_to_grid.hide()
        for key in self._keys:
            key.setEnabled(False)
        for holder in self.host.panel_holders:
            holder.show()
        self._fit_width()
        self.rows[1].setVisible(self.two_rows)
        self.rows[0].show()
        self.sync_axes()
        self._set_split_sizes(self._saved_sizes)
        self._saved_sizes = None
        self._balance()
        self.host.status.setText("已返回四图对比。")
