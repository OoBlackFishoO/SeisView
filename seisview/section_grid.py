"""Section splitters and temporary detail view within the section pane."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets


class SectionGrid(QtWidgets.QSplitter):
    """Keep each plot alive when switching between one row and a 2 × 2 grid."""

    def __init__(self, host):
        super().__init__(QtCore.Qt.Vertical)
        self.host = host
        self.quad = False
        self.detail = None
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
        self._keys = []
        for key, action in (("Ctrl+Tab", self.cycle), ("Esc", self.restore)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self)
            shortcut.activated.connect(action)
            shortcut.setEnabled(False)
            self._keys.append(shortcut)

    def _match_columns(self, source):
        if self.quad and self.detail is None:
            other = self.rows[1] if source is self.rows[0] else self.rows[0]
            other.setSizes(source.sizes())

    def sync(self, slots):
        """Distribute holders by renderable faces, keeping trace-only slots hidden."""
        quad = len(slots) == 4
        changed = quad != self.quad
        if changed:
            self.restore()
            self.quad = quad
            self.rows[1].setVisible(quad)
        for k, holder in enumerate(self.host.panel_holders):
            row = self.rows[k // 2 if quad else 0]
            if holder.parentWidget() is not row:
                row.insertWidget(k % 2 if quad else k, holder)
                changed = True
            visible = k in slots and self.detail in (None, k)
            if visible == holder.isHidden():
                holder.setVisible(visible)
                changed = True
        if changed:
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

    def compact(self):
        h = self.host
        height = h.screen().availableGeometry().height() * .94
        if h._size_mode == "fixed" or (h._size_mode == "smart" and h._user_size):
            height = min(height, h.height())
        chrome = max(h.CHROME_H, h.height() - h.work_host.height())
        return height - chrome < 2*245 + 150 + 2*self.handleWidth()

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

    def apply_saved_layout(self):
        if self.many:
            self._before_compare = self._current_layout()
            self.host._content_shown.update(slice=True, right=False)
            if self.quad:
                self._before_grid = self._current_layout()
                self.apply_defaults()
            self.host._sync_pair_order()

    def apply_defaults(self):
        h = self.host
        h._content_shown.update(slice=True, right=False)
        if self.quad and self.compact():
            h._content_shown["trace"] = False

    def reset_sources(self):
        """Forget temporary visibility when replacing or clearing the whole set."""
        self.restore()
        self._before_compare = self._before_grid = None

    def equalize(self):
        self.restore()
        self.setSizes([10000, 10000])
        for row in self.rows:
            row.setSizes([10000, 10000])

    def toggle(self, slot):
        if self.detail is not None:
            self.restore()
        elif self.quad:
            self._saved_sizes = (self.sizes(), self.rows[0].sizes())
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
        for key in self._keys:
            key.setEnabled(True)
        for i, row in enumerate(self.rows):
            row.setVisible(i == slot // 2)
        for i, holder in enumerate(self.host.panel_holders):
            holder.setVisible(i == slot)

    def restore(self):
        if self.detail is None:
            return
        self.detail = None
        self.host.back_to_grid.hide()
        for key in self._keys:
            key.setEnabled(False)
        heights, widths = self._saved_sizes
        self._saved_sizes = None
        for holder in self.host.panel_holders:
            holder.show()
        for row in self.rows:
            row.show()
            row.setSizes(widths)
        self.setSizes(heights)
        self.host.status.setText("已返回四图对比。")
