"""Visual recipes for density sections. The output size is chosen independently."""
import json
from contextlib import nullcontext

from PySide6 import QtCore, QtGui, QtWidgets

from . import instances, render, style
from .figure_assistant import apply_patch, controls, value
from .volume import shared_clim

RECIPES = {
    "paper": ("论文剖面", "灰度 · 顶部横轴 · 内刻度，保留当前排版"),
    "difference": ("残差分析", "两份同网格数据的同一炮，第三格显示 B − A。仅使用原始振幅"),
}


def thumbnail(images, width=108, height=38):
    image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor("white"))
    painter = QtGui.QPainter(image)
    try:
        for i, (arr, cmap, limits) in enumerate(images):
            rgba = render.to_rgba(arr, cmap, limits)
            h, w = arr.shape
            src = QtGui.QImage(rgba.tobytes(), w, h, w*4, QtGui.QImage.Format.Format_RGBA8888)
            x, end = i*width//len(images), (i+1)*width//len(images)
            painter.drawImage(QtCore.QRect(x+1, 1, end-x-2, height-2), src)
    finally:
        painter.end()
    return QtGui.QIcon(QtGui.QPixmap.fromImage(image))


class SectionStyles(QtWidgets.QWidget):
    def __init__(self, studio, toolbar):
        super().__init__()
        self.studio = studio
        self.d = studio.dialog
        self.signature = None
        self.buttons = {}
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.tiles = []
        for key in (*RECIPES, 0, 1):
            name, hint = RECIPES.get(key, ("＋ 保存为模板", "保存当前图幅、配色与坐标样式"))
            button = QtWidgets.QToolButton()
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QtCore.QSize(66, 31))
            button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
            button.setFixedHeight(65)
            button.setText(name)
            button.setToolTip(hint)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            if key in RECIPES:
                self.buttons[key] = button
                button.clicked.connect(lambda checked=False, k=key: self.apply(k))
            else:
                self.tiles.append(button)
                button.clicked.connect(lambda checked=False, n=key: self._tile(n))
            button.setStyleSheet(
                f"QToolButton {{padding:2px; border:1px solid {style.LINE}; border-radius:6px;}}"
                f"QToolButton:hover, QToolButton:focus {{border-color:{style.ACCENT}; background:{style.CARD};}}")
            row.addWidget(button, 1)
        self.store = getattr(self.d.parent(), "_settings", None)
        self.reload()
        self.mine = QtWidgets.QPushButton("我的模板")
        self.mine.setAutoDefault(False)
        self.menu = QtWidgets.QMenu(self.mine)
        self.mine.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._menu)
        toolbar.addWidget(self.mine)
        self.buttons["difference"].setEnabled(len(self.d.sheet.eligible) >= 2)
        self.buttons["difference"].setVisible(len(self.d.sheet.eligible) >= 2)

    def sync(self):
        show = self.d.content() == "slice_image" and bool(self.d.sheet.eligible)
        self.setVisible(show)
        self.mine.setVisible(show and self.store is not None)

    def _pair(self):
        """Use import order for A and B until the user chooses the cells."""
        d = self.d
        if d.sheet.active():
            return d.sheet.cells()[:2]
        i = d.sheet.eligible[0]
        j = d.sheet.eligible[1] if len(d.sheet.eligible) > 1 else i
        shot = d._entries[i]["pos"].get(d._mode, 0)
        count = d._entries[j]["vol"].slice_index_range(d._mode)
        return [(i, shot), (j, (shot+1) % count if i == j else min(shot, count-1))]

    def update_icons(self):
        d = self.d
        if self.isHidden():
            return
        cells = self._pair()
        k = self.studio.source_index if d.dataset_scope() == "all" else d._active
        single = cells[0] if d.sheet.active() or k not in d.sheet.eligible else (
            k, d._entries[k]["pos"].get(d._mode, 0))
        signature = d._mode, tuple(cells), single
        if self.signature == signature:
            return

        def sample(k, shot):
            v = d._entries[k]["vol"]
            face = v.slice_view(d._mode, shot)
            return face[::max(1, face.shape[0]//100), ::max(1, face.shape[1]//180)]

        a, b = (sample(*cell) for cell in cells)
        current = a if single == cells[0] else sample(*single)
        bounds = shared_clim([a, b], "p98")
        pair = [(x, "gray", bounds) for x in (a, b)]
        diff = []
        if a.shape == b.shape and cells[0][0] != cells[1][0] and cells[0][1] == cells[1][1]:
            from .quality import grid_mismatch, subtract
            if not grid_mismatch(*(d._entries[k]["vol"] for k, _ in cells)):
                delta = subtract(a, b)
                diff = [(delta, "gray", bounds)]
        self.buttons["paper"].setIcon(thumbnail([(current, "gray", shared_clim([current], "p98"))]))
        self.buttons["difference"].setIcon(thumbnail(pair+diff))
        for tile, data in zip(self.tiles, self.templates.values()):
            cmap = data.get("cmap")
            if cmap == "screen":
                source = getattr(d.parent(), "cmap_combo", None)
                cmap = source.cmap() if source else "gray"
            if isinstance(cmap, str) and d.combo_cmap.findData(cmap) >= 0:
                level = data.get("levels")
                if level not in ("p95", "p98", "p99"):
                    level = "p98"
                low, high = shared_clim([current], level)
                adjust = data.get("adjust")
                if isinstance(adjust, int) and -100 <= adjust <= 100:
                    half = (high-low)/2 * 2**(-adjust/10)
                    mid = (high+low)/2
                    low, high = mid-half, mid+half
                tile.setIcon(thumbnail([(current, cmap, (low, high))]))
        self.signature = signature

    def apply(self, key):
        d = self.d
        sheet = d.sheet
        residual = key == "difference"
        self.studio.applying = True
        try:
            if residual:
                sheet.direction.setCurrentIndex(sheet.direction.findData(d._mode))
                for (_, source, spin), (k, shot) in zip(sheet.fields, self._pair()):
                    source.setCurrentIndex(source.findData(k))
                    spin.setValue(shot)
                _, first, shot = sheet.fields[0]
                _, second, other = sheet.fields[1]
                if first.currentData() == second.currentData():
                    k = next(k for k in sheet.eligible if k != first.currentData())
                    second.setCurrentIndex(second.findData(k))
                other.setValue(shot.value())
                sheet.shapes.button(2).click()
            sheet.enhance.setChecked(False)
            sheet.delta.setChecked(residual)
            fields = controls(d)
            apply_patch(fields, dict(cmap="gray",
                                     ticks_inside=True, x_numbers_side="top", xlabel_side="top",
                                     y_numbers_side="left", ylabel_side="left"))
            d.combo_xaxis.setCurrentIndex(d.combo_xaxis.findData("center"))
            d.combo_yaxis.setCurrentIndex(d.combo_yaxis.findData("samples"))
            d.levels.mode.setCurrentIndex(d.levels.mode.findData("screen"))
            d.levels.adjust.setValue(0)
            self.studio.fit_sheet()
            d.spin_xtick.setValue(0)
            d.spin_ytick.setValue(0)
        finally:
            self.studio.applying = False
        self.studio.sync()

    def fields(self):
        d = self.d
        fields = controls(d)
        # Annotations and file-specific ranges stay with their original figure.
        for k in ("title", "xlabel", "ylabel", "x_tick_major", "y_tick_major"):
            fields.pop(k)
        fields.update(xaxis=("", d.combo_xaxis), yaxis=("", d.combo_yaxis),
                      auto=("", d.auto_frame), levels=("", d.levels.mode),
                      adjust=("", d.levels.adjust))
        return fields

    def _read_templates(self):
        if self.store is None:
            return {}
        self.store.sync()
        try:
            data = json.loads(self.store.value("figure/templates", "{}"))
            if not self.store.contains("figure/templates") and self.store.contains("figure/style"):
                data = {"我的样式": json.loads(self.store.value("figure/style"))}
            if isinstance(data, dict):
                return {k: v for k, v in data.items() if k.strip() and isinstance(v, dict)}
        except (ValueError, TypeError):
            pass
        return {}

    def reload(self):
        self.templates = self._read_templates()
        names = list(self.templates)
        for n, tile in enumerate(self.tiles):
            tile.setVisible(self.store is not None and n <= len(names))
            name = names[n] if n < len(names) else ""
            tile.setIcon(QtGui.QIcon())
            tile.setText(tile.fontMetrics().elidedText(name, QtCore.Qt.ElideRight, 69)
                         if name else "＋ 保存模板")
            tile.setToolTip(name or "保存当前图幅、配色与坐标样式")
        self.signature = None

    def _tile(self, n):
        if n < len(self.templates):
            self.restore(list(self.templates)[n])
        else:
            self.prompt()

    def _menu(self):
        self.reload()
        self.update_icons()
        # QMenu.clear removes actions but keeps the named submenus as children.
        for submenu in self.menu.findChildren(QtWidgets.QMenu):
            submenu.deleteLater()
        self.menu.clear()
        self.menu.addAction("＋ 保存为新模板", lambda: self.prompt())
        if self.templates:
            self.menu.addSeparator()
        for name in self.templates:
            menu = self.menu.addMenu(name.replace("&", "&&"))
            menu.addAction("应用", lambda checked=False, k=name: self.restore(k))
            menu.addAction("用当前样式更新", lambda checked=False, k=name: self.save(k))
            menu.addAction("重命名", lambda checked=False, k=name: self.prompt(k))
            menu.addAction("删除", lambda checked=False, k=name: self.remove(k))

    def prompt(self, old=None):
        name, ok = QtWidgets.QInputDialog.getText(
            self, "重命名" if old else "保存为模板",
            "模板名称（最多 24 个字）" if old else
            "保存图幅、字体、配色和坐标样式。数据、标注、标题与手动色限留在本图。\n模板名称（最多 24 个字）",
            text=old or "")
        name = name.strip()
        if not ok or name == old:
            return
        if not name or len(name) > 24 or name in self.templates or name in {v[0] for v in RECIPES.values()}:
            QtWidgets.QMessageBox.warning(self, "模板名称", "请输入未使用的名称，长度为 1 至 24 个字。")
            return
        if old:
            self._write(name, remove=old)
        else:
            self.save(name)

    def remove(self, name):
        if QtWidgets.QMessageBox.question(self, "删除模板", f"删除「{name}」？") == QtWidgets.QMessageBox.Yes:
            self._write(remove=name)

    def _write(self, name=None, data=None, *, remove=None):
        # Merge a single edit into the latest list across open export dialogs.
        router = getattr(self.d.parent(), "router", None)
        guard = instances.locked(router.folder, "templates.lock") if router else nullcontext()
        try:
            with guard:
                current = self._read_templates()
                if remove:
                    data = current.pop(remove, None)
                if name:
                    if data is None:  # Move the last applied template to the front.
                        data = current.get(name)
                    if data is None or (name in current and name not in self.templates):
                        self.d.error.setText("模板已在其他窗口更改，请重新选择。")
                        self.reload()
                        self.update_icons()
                        return
                    current.pop(name, None)
                    current = {name: data, **current}
                self.store.setValue("figure/templates", json.dumps(current))
                self.store.sync()
        except OSError:
            self.d.error.setText("其他窗口正在保存模板，请稍后重试。")
            return
        self.reload()
        self.update_icons()

    def save(self, name):
        data = {k: value(w) for k, (_, w) in self.fields().items()}
        data["auto_font"] = self.d.auto_font.isChecked()
        data["auto_line"] = self.studio.auto_line
        data["share_axes"] = self.d.sheet.share_axes.isChecked()
        if data["levels"] in ("manual", "symmetric"):
            data["levels"] = "screen"
        self._write(name, data)

    def restore(self, name):
        fields = self.fields()
        try:
            data = self.templates[name]
            for key, (_, w) in fields.items():
                v = data[key]
                if type(v) is not type(value(w)):
                    raise ValueError
                if isinstance(w, QtWidgets.QAbstractSpinBox) and not w.minimum() <= v <= w.maximum():
                    raise ValueError
                if isinstance(w, QtWidgets.QComboBox) and w.findData(v) < 0:
                    raise ValueError
        except (ValueError, TypeError, KeyError):
            self.d.error.setText("模板不兼容，请重新保存。")
            return
        self.studio.applying = True
        try:
            self.d.auto_font.setChecked(False)
            self.studio.auto_line = False
            apply_patch(fields, data)
            # Older user templates only stored absolute point sizes. Keep them.
            self.d.auto_font.setChecked(data.get("auto_font") is True)
            self.studio.auto_line = data.get("auto_line") is True
            self.d.sheet.share_axes.setChecked(data.get("share_axes") is True)
        finally:
            self.studio.applying = False
        self.d.error.setText("")
        if name != next(iter(self.templates)):
            self._write(name)
        self.studio.custom()
        self.studio.fit_sheet()
        self.studio.sync()
