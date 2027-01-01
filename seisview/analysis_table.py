"""Present concise measurements without rounding the underlying export values."""
from decimal import Decimal

from PySide6 import QtCore, QtGui, QtWidgets

from . import style

Qt = QtCore.Qt


def cell_value(key, value, *, full=False):
    if value is None:
        return "—"
    if isinstance(value, (str, int)):
        return str(value)
    if key in ("有效率", "相对误差"):
        places = 2 if key == "有效率" else 3
        if full:
            # Keep the original ratio recoverable without adding binary
            # rounding artefacts when turning it into a percentage.
            percent = Decimal(str(value)).scaleb(2)
            return format(percent, f".{max(places, -percent.as_tuple().exponent)}f") + "%"
        if 0 < value < 10**(-places-2):
            return f"{value*100:.3g}%"
        if key == "有效率" and value < 1 and round(value*100, places) == 100:
            return "≈100%"
        return f"{value:.{places}%}"
    if full:
        return str(float(value))
    if key == "相关系数" and abs(value) < 1 and abs(float(f"{value:.6g}")) == 1:
        return "≈1" if value > 0 else "≈−1"
    return f"{value:.6g}"


class StatisticsHeader(QtWidgets.QHeaderView):
    """Keep each source dot and number together even in a wide column."""

    def paintSection(self, painter, rect, index):
        model = self.model()
        if index == 0 or model.headerData(index, Qt.Horizontal, Qt.UserRole) is None:
            super().paintSection(painter, rect, index)
            return
        source = model.headerData(index, Qt.Horizontal, Qt.UserRole)
        label = model.headerData(index, Qt.Horizontal)
        painter.save()
        painter.setClipRect(rect)
        painter.fillRect(rect, QtGui.QColor(style.CARD))
        painter.setPen(QtGui.QColor(style.LINE))
        painter.drawLine(rect.topRight(), rect.bottomRight())
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        font = painter.font()
        font.setPixelSize(11)
        font.setWeight(QtGui.QFont.DemiBold)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(label)
        x = rect.left() + (rect.width()-width-16)//2
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QtGui.QColor(style.SCREEN_LINES[source]))
        painter.drawEllipse(QtCore.QPointF(x+5, rect.center().y()+.5), 4.5, 4.5)
        painter.setPen(QtGui.QColor(style.TEXT_DIM))
        painter.drawText(rect.adjusted(x+16-rect.left(), 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, label)
        painter.restore()


class ResultTable(QtWidgets.QTableWidget):
    """One stable set of cells, plus a high-precision clipboard/CSV table."""

    def __init__(self):
        super().__init__()
        self.export_rows = []
        self._last_display = None
        self.setHorizontalHeader(StatisticsHeader(Qt.Horizontal, self))
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.setShowGrid(False)
        self.verticalHeader().setDefaultSectionSize(32)
        self.horizontalHeader().setMinimumSectionSize(64)
        self.setAlternatingRowColors(True)

    def restyle(self):
        if self._last_display is not None:
            self.display(*self._last_display)

    def display(self, headers, data, indices, ref, hints):
        self._last_display = headers, data, indices, ref, hints
        keys = list(dict.fromkeys(k for column in data for k in column))
        # Keep row selection and scroll position as the ROI moves.
        if self.columnCount() != len(headers):
            self.setColumnCount(len(headers))
        ref_col = 1 + indices.index(ref) if indices else None
        labels = [headers[0]] + [f"{k+1}  基准" if k == ref else str(k+1) for k in indices]
        self.setHorizontalHeaderLabels(labels if indices else headers)
        head = self.horizontalHeader()
        head.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents if indices
                                  else QtWidgets.QHeaderView.Stretch)
        for col, name in enumerate(headers):
            header = self.horizontalHeaderItem(col)
            header.setData(Qt.AccessibleTextRole, name)
            header.setData(Qt.UserRole, indices[col-1] if col and indices else None)
            if col and indices:
                index = indices[col-1]
                header.setIcon(style.source_icon(index))
                hint = hints[col-1]
                header.setToolTip(name + ("\n" + hint if hint else ""))
            else:
                header.setIcon(QtGui.QIcon())
                header.setToolTip("")
        if self.rowCount() != len(keys):
            self.setRowCount(len(keys))
        self.export_rows = []
        for row, key in enumerate(keys):
            label = {"相关系数": "与基准的相关系数", "相对误差": "相对误差 (L2)"}.get(key, key)
            values = [column.get(key) for column in data]
            cells = [label] + [cell_value(key, v) for v in values]
            full = [label] + [cell_value(key, v, full=True) for v in values]
            self.export_rows.append(full)
            for col, val in enumerate(cells):
                item = self.item(row, col)
                if item is None:
                    item = QtWidgets.QTableWidgetItem()
                    self.setItem(row, col, item)
                if item.text() != val:
                    item.setText(val)
                item.setBackground(QtGui.QColor(style.ACCENT_DIM) if col == ref_col
                                   else QtGui.QBrush())
                if col == 0:
                    item.setToolTip("")
                    if key == "能量":
                        item.setToolTip("有效采样的振幅平方和")
                    elif key in ("相关系数", "相对误差"):
                        item.setToolTip(f"{headers[ref_col]}，仅使用共同有效采样点。\n" +
                                        ("‖当前 − 基准‖₂ / ‖基准‖₂ × 100%" if key == "相对误差"
                                         else "与基准的 Pearson 相关系数，范围 −1 至 +1。"))
                if col:
                    item.setToolTip(full[col] if full[col] != val else "")
                    item.setTextAlignment((Qt.AlignRight if indices else Qt.AlignCenter) | Qt.AlignVCenter)
                accent = key in ("RMS", "相关系数", "相对误差", "视速度") and val != "—"
                item.setForeground(QtGui.QColor(style.ACCENT if accent else
                                               style.TEXT if col and val != "—" else style.TEXT_DIM))
