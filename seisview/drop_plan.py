"""Resolve pointer positions against frozen, work-host-local rectangles."""
from dataclasses import dataclass

from PySide6.QtCore import QRect

from .layout_config import EDGE_FRAC, GROUP_OF, PINNED_OF
from .widgets import pair_layout


@dataclass
class DropPlan:
    # Keyed by original slot, so a snapshot and its data have the same destination.
    rects: dict
    action: str
    order: tuple = ()
    preset: str = ""
    first: str = ""
    line: int | None = None


def reordered(slots, src, dst, side=None):
    order = list(slots)
    if side:
        order.remove(src)
        order.insert(order.index(dst) + int(side == "right"), src)
    else:
        i, j = order.index(src), order.index(dst)
        order[i], order[j] = dst, src
    return tuple(order)


class DropTargets:
    """Compute a layout only once per candidate. Never move a live drop target."""
    def __init__(self, host, source, rects):
        self.host, self.source, self.rects = host, source, rects
        self.area = host.work_host.rect()
        self.plans = {}
        self.last = None
        self.insertable = len(rects) == 3 or (len(rects) == 4 and not host.section_grid.two_rows)
        if isinstance(source, str):
            self.horizontal = (source != "trace" if len(rects) == 3
                               else pair_layout(tuple(rects))[1] == "H")

    def at(self, pos):
        key = None
        if self.area.contains(pos):
            if isinstance(self.source, int):
                key = self._section_target(pos)
            else:
                key = self._side(pos)
        self.last = key
        if key is None:
            return None
        if key not in self.plans:
            self.plans[key] = self._sections(*key) if isinstance(key, tuple) else self._layout(key)
        return self.plans[key]

    def _section_target(self, pos):
        # In a single row, reserve a narrow edge for insertion. Never infer
        # a cross-row insertion order from the seam of a 2 × 2 grid.
        for k, rect in self.rects.items():
            if k == self.source or not rect.contains(pos):
                continue
            if self.insertable:
                band = min(32, max(12, rect.width()//9))
                for side, dist in (("left", pos.x()-rect.left()), ("right", rect.right()-pos.x())):
                    if dist < band + (6 if self.last == (k, side) else 0):
                        return k, side
            return k, None
        if self.insertable:
            # The splitter itself is a valid seam, even when the pointer is
            # exactly between two plots.
            for k, rect in self.rects.items():
                if k != self.source and rect.adjusted(-6, 0, 6, 0).contains(pos):
                    return k, "left" if pos.x() < rect.left() else "right"
        return None

    def _sections(self, dst, side):
        order = reordered(self.rects, self.source, dst, side)
        if order == tuple(self.rects):
            return None
        line = None
        if side:
            r = self.rects[dst]
            line = r.left()-2 if side == "left" else r.right()+2
        return DropPlan(dict(zip(order, self.rects.values())), "插入" if side else "交换", order, line=line)

    def _side(self, pos):
        value, span = ((pos.x(), self.area.width()) if self.horizontal
                       else (pos.y(), self.area.height()))
        if value < span*EDGE_FRAC + (8 if self.last == "first" else 0):
            return "first"
        if value >= span*(1-EDGE_FRAC) - (8 if self.last == "second" else 0):
            return "second"
        return None

    def _layout(self, side):
        h, kind = self.host, self.source
        before = side == "first"
        if len(self.rects) == 2:
            key = pair_layout(tuple(self.rects))[0]
            first = kind if before else next(k for k in self.rects if k != kind)
        elif kind == "slice":
            key, first = "B", "slice" if before else "right"
        elif kind == "trace":
            key, first = ("BT" if before else "B"), ""
        else:
            key, first = ("AL" if before else "A"), ""
        pair = list(h._thumb_order(key))
        if set(pair) == set(h._pair_order):
            pair = list(h._pair_order)
        if first and first != pair[0]:
            pair.reverse()
        if h._layout_key() == key and tuple(pair) == tuple(h._slots()[:2]):
            return None
        rects = self._geometry(key, pair)
        return DropPlan(rects, "移动", preset=key, first=pair[0])

    def _geometry(self, key, pair):
        h = self.host
        if GROUP_OF[key] == 2:
            # Swapping the two panels preserves each panel's custom size.
            a, b = pair
            horizontal = self.horizontal
            size = self.rects[a].width() if horizontal else self.rects[a].height()
            return dict(zip(pair, self._split(self.area, horizontal, size)))
        # Same allocation as the real splitters. No temporary QWidget tree.
        tree = dict(preset=key, free=pair, inner=None, root=None)
        plans = h._compute_targets(h._effective_shown(), self.area.width(), self.area.height(), tree=tree)
        sizes = [h._distribute(total, items) for _, total, items in plans]
        horizontal = key in ("A", "AL")
        reverse = key in ("AL", "BT")
        outer = self._split(self.area, horizontal, sizes[1][0])
        inner, pinned = outer[::-1] if reverse else outer
        result = dict(zip(pair, self._split(inner, not horizontal, sizes[0][0])))
        result[PINNED_OF[key]] = pinned
        return result

    @staticmethod
    def _split(rect, horizontal, size):
        a, b = QRect(rect), QRect(rect)
        if horizontal:
            a.setWidth(size)
            b.setLeft(a.right()+5)
        else:
            a.setHeight(size)
            b.setTop(a.bottom()+5)
        return a, b
