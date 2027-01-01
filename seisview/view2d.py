"""二维切片视图：密度图 + wiggle 叠加 + 鼠标取点。

显示方向约定
------------
``ImageItem`` 的第 0 行画在矩形上沿，因此配合 ``invertY(True)`` 让 y=0 位于屏幕
顶部，正好实现"时间向下增大"的地震惯例。

关于 autoDownsample
-------------------
这里**必须关掉** ``autoDownsample``。pyqtgraph 的降采样用的是 ``array.mean()``，
会把 uint8 的 RGBA 图变成 float64，紧接着 ``makeARGB`` 会以
"levels argument is required for float input types" 抛异常，绘制直接中断 ——
表现就是切换切片模式后整块面板全黑，滚动缩放一次（缩放系数回到 1，不再降采样）
才恢复。我们自己已经在 ``volume.decimate`` 里按屏幕像素抽过稀了，不需要它再插一手。

交互
----
* 左键拖动 = 平移，滚轮 = 缩放（用 ``PanMode``；原来的 ``RectMode`` 是"框起来放大"，
  看剖面时更想直接拖着走）；
* 左键"按下-抬起几乎没动"才算取点，否则拖完顺手把单道波形换掉了；
* 双击复位视野。
"""

from __future__ import annotations

from html import escape

import re
from pathlib import Path

import math
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, render, style
from .figure_options import ExportFigureOptions
from .trace_cursor import HIT_RADIUS, trace_line, trace_pen

# 叠加波形的默认颜色：地震剖面上惯用黑色（底色多为白/红/蓝，黑色最跳）
_DEFAULT_WIGGLE_COLOR = "#111827"

# 判定"点击"（而非拖动）的位移上限，单位像素
_CLICK_SLOP = 4

# 线型：与「线型」分组里的选项一一对应
_PEN_STYLES = {
    "dash": QtCore.Qt.PenStyle.DashLine,
    "dot": QtCore.Qt.PenStyle.DotLine,
    "dashdot": QtCore.Qt.PenStyle.DashDotLine,
}


def line_pen(style_pair: tuple[str, str], width: float = 1.4):
    """``(颜色, 线型)`` → pyqtgraph 画笔。

    全项目只有这一处把"线型选项"翻译成画笔，保证面板上的曲线、剖面上叠加的
    wiggle、导出图三者看起来完全一致。
    """
    color, dash = style_pair
    pen = pg.mkPen(color, width=width)
    pen.setStyle(_PEN_STYLES.get(dash, QtCore.Qt.PenStyle.SolidLine))
    # 平头笔帽：虚线不会因方头笔帽向两端各伸长半个线宽，空位才是名义上的
    # 4:2 / 1:2 / 4:2:1:2（按线宽计），与传统制图线型一致。
    pen.setCapStyle(QtCore.Qt.PenCapStyle.FlatCap)
    return pen


def line_swatch_pixmap(style_pair: tuple[str, str], w: int = 24, h: int = 10):
    """画一条与实际曲线同色同线型的小横线，贴在标题旁边当图例。"""
    pm = QtGui.QPixmap(w, h)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pm)
    try:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(line_pen(style_pair, 2.0))
        painter.drawLine(1, h // 2, w - 2, h // 2)
    finally:
        painter.end()
    return pm


# 单道波形取自哪一道的提示线用**竖线**（angle=90）。
# 注意 angle=0 是横线，setValue 会去设 y 值 —— 两个轴量纲不同时线会跑到
# 视野外面（之前那根"莫名其妙的绿线"就是这么来的）。
# 颜色**现取** style.OK，不固化成常量：换主题时 restyle() 会重新刷上。
def _tag_brush():
    """提示线文字标签的底：当前主题的画布底色 + 一点透明度。"""
    c = QtGui.QColor(style.GL_BG)
    c.setAlpha(190)
    return pg.mkBrush(c)


# 屏幕曲线的颜色：按数据顺序取，与剖面板标题、右上角胶囊用的是同一套
# "数据识别色"，一眼能对上"哪条线是哪份数据"。
# 它**跟着主题走**：深色主题用亮色、浅色主题用深色（`style.SCREEN_LINES`）。
# 注意这和「导出线型」是两回事 —— 导出图（白底论文用图）用用户配的黑/红/蓝线型，
# 见 main_window.line_styles。
def screen_line_colors() -> tuple[str, ...]:
    return tuple(style.SCREEN_LINES)


# 线型与颜色一起构成**双编码**：只靠颜色区分数据源，红绿色弱的用户（约 8% 男性）
# 在 3 份数据叠加时会分不清哪条是哪条。顺序固定"实线优先"——第一份数据永远是
# 最"正常"的那条，读图时不会因为线型本身先被注意到。
_SCREEN_DASHES = ("solid", "dash", "dot", "dashdot")


def screen_line_styles(n: int) -> list[tuple[str, str]]:
    """屏幕要用的 ``(颜色, 线型)``：颜色 + 线型双编码，段数不叠加。"""
    colors = screen_line_colors()
    return [(colors[i % len(colors)], _SCREEN_DASHES[i % len(_SCREEN_DASHES)])
            for i in range(max(0, n))]


class _HoverLabel(QtWidgets.QLabel):
    """剖面右下角的坐标读数（HUD）。

    两条硬约束：

    1. **文本变化不能改变布局尺寸** —— 它浮在图像上、不进任何布局，所以这一点
       现在由"不参与布局"天然保证；但仍然把 ``minimumSizeHint`` 的宽度钉成 0，
       万一将来有人把它塞回布局，也不会重演"鼠标指到哪幅、哪幅就变宽"。
    2. **贴边不越界** —— 尺寸与位置由 :meth:`SlicePanel._place_hud` 统一算，
       面板再窄也不会让读数跑到画面外面去。

    多行：一行一项（索引 + 物理量）。等宽字体下两列自然对齐，数字跳动也不会让
    整块胶囊忽宽忽窄。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = "—"
        self.setIndent(0)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft
                          | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.setText("—")
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                           QtWidgets.QSizePolicy.Policy.Preferred)

    def sizeHint(self) -> QtCore.QSize:                 # noqa: N802
        fm = self.fontMetrics()
        lines = self._full.splitlines() or [""]
        width = max((fm.horizontalAdvance(ln) for ln in lines), default=0)
        # QSS padding and border are outside the drawable contents rectangle.
        margins = self.contentsMargins()
        return QtCore.QSize(width + margins.left() + margins.right() + 6,
                            fm.lineSpacing() * len(lines) + margins.top() + margins.bottom() + 4)

    def minimumSizeHint(self) -> QtCore.QSize:          # noqa: N802
        fm = self.fontMetrics()
        return QtCore.QSize(0, fm.height() * max(1, len(self._full.splitlines())) + 10)

    def set_full_text(self, text: str) -> None:
        if self._full == text:
            return
        self._full = str(text)
        self.setToolTip(self._full)
        self._apply_elide()

    def resizeEvent(self, ev) -> None:                  # noqa: N802
        super().resizeEvent(ev)
        self._apply_elide()

    def _apply_elide(self) -> None:
        # 逐行省略：elidedText 只处理单行，直接喂多行文本会得到一坨错位的东西
        width = max(0, self.contentsRect().width() - 2)
        if width < 20:
            # 还没被定位过（刚建出来、还没悬停过）：原样显示。
            # 否则"0 宽度 → 省略成 ⋯ → 更窄"会自我强化，占位符都显示不出来。
            if self.text() != self._full:
                self.setText(self._full)
            return
        fm = self.fontMetrics()
        shown = "\n".join(
            fm.elidedText(line, QtCore.Qt.TextElideMode.ElideMiddle, width)
            for line in self._full.splitlines())
        if shown != self.text():
            self.setText(shown)


class _TitleLabel(QtWidgets.QLabel):
    """剖面标题（数据名 + 切片位置），**不参与决定面板的最小宽度**。

    这是一个比读数更隐蔽的布局陷阱：普通 QLabel 的 ``minimumSizeHint`` 就是整段
    文字的宽度，于是标题越长，它所在面板的宽度下限越高。对比模式下三块并排时，
    三个长文件名（如 ``marchenko_2022_snm_wd1e-4_field``）会把各自面板的下限顶到
    300~550px；可用宽度不够时 QSplitter 只能**按最小宽度的比例**分配 —— 表现就是：

    * 名字最长的那块（通常是后加进来的第三块）最宽，而且拖不窄；
    * 刷新键里的"等分归位"调 ``setSizes`` 后又被最小值重新分配一遍，点了像没反应。

    这里把 ``minimumSizeHint`` 的宽度钉成 0、放不下时末尾省略（与 ``_HoverLabel``
    同一套做法），标题于是只影响"希望多宽"，不再决定"最少多宽"。
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__("", parent)
        self._full = ""
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred,
                           QtWidgets.QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)

    def full_text(self) -> str:
        """完整标题（仅供需要比较文本的调用方使用）。"""
        return self._full

    # sizeHint 仍按**完整文本**算：否则会形成"省略 → 更窄 → 省略更狠"的正反馈，
    # 最后标题缩成 0 宽什么都看不见（同 ElidedLabel 的注释）。
    def sizeHint(self) -> QtCore.QSize:                # noqa: N802 （Qt 接口名）
        fm = self.fontMetrics()
        return QtCore.QSize(fm.horizontalAdvance(self._full), fm.height())

    def minimumSizeHint(self) -> QtCore.QSize:         # noqa: N802 （Qt 接口名）
        return QtCore.QSize(0, self.fontMetrics().height())

    def setText(self, text: str) -> None:              # noqa: N802 （Qt 接口名）
        self._full = str(text)
        self.updateGeometry()
        self._apply()

    def resizeEvent(self, ev) -> None:                 # noqa: N802 （Qt 接口名）
        super().resizeEvent(ev)
        self._apply()

    def _apply(self) -> None:
        width = max(0, self.width() - 2)
        fm = self.fontMetrics()
        shown = (fm.elidedText(self._full, QtCore.Qt.TextElideMode.ElideRight, width)
                 if width else self._full)
        if shown != super().text():
            super().setText(shown)
        # 省略后鼠标悬停能看到全名（不省略时不挂 tooltip，免得画面上冒提示）
        self.setToolTip(self._full if shown != self._full else "")


class FitButton(QtWidgets.QToolButton):
    """复位视窗的浮动按钮，独立于绘图场景和导出的图像。"""

    def __init__(self, plot, reset, *, automatic=False):
        super().__init__(plot.viewport())
        self.vb = plot.getViewBox()
        self.full = None
        self.automatic = automatic
        self.setFixedSize(26, 26)
        self.setAccessibleName("恢复全图")
        self.setToolTip("恢复全图 · 双击图像也可复位")
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.clicked.connect(reset)
        self.restyle()
        self.hide()
        self.parentWidget().installEventFilter(self)
        if automatic:
            self.vb.sigStateChanged.connect(self.sync)
        else:
            self.vb.sigRangeChanged.connect(self.sync)

    def restyle(self):
        self.setIcon(QtGui.QIcon(icons.reset_view(16, style.TEXT)))
        self.setStyleSheet(f"QToolButton {{background:{style.CARD}; border:1px solid {style.LINE_HI};"
                           f"border-radius:6px; padding:0;}} QToolButton:hover {{background:{style.BTN_HOVER};}}")

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize:
            self.move(obj.width() - self.width() - 10, 12)
        return False

    def set_home(self, bounds):
        self.full = bounds
        self.sync()

    def sync(self):
        if self.automatic:
            self.setVisible(not all(self.vb.autoRangeEnabled()))
            return
        changed = self.full is not None and any(
            abs(current - target) > abs(home[1] - home[0]) * 1e-6
            for actual, home in zip(self.vb.viewRange(), self.full)
            for current, target in zip(actual, home))
        self.setVisible(changed)


class SliceView(pg.PlotWidget):
    """一个切片面的显示控件。"""

    rangeEdited = QtCore.Signal()
    picked = QtCore.Signal(int, int)            # (列号, 行号)，原始数据网格索引
    hovered = QtCore.Signal(int, int)           # (列号, 行号)，原始数据网格索引
    hover_left = QtCore.Signal()               # 鼠标离开画面 / 移到复位按钮上
    doubleClicked = QtCore.Signal()            # 双击复位视野（先发信号、再复位）
    referenceDragged = QtCore.Signal(int)      # 拖动绿线：新的横向列号
    traceStepped = QtCore.Signal(int)          # 聚焦时 ←/→：目标道 ±1

    def __init__(self, parent=None):
        super().__init__(parent, background=style.GL_BG, enableMenu=False)
        self.setMouseEnabled(x=True, y=True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        # The very first time tick is centered on the image's upper edge.
        # Give half a line of type room above it, including in the shared grid.
        self.getPlotItem().layout.setContentsMargins(2, 9, 6, 2)
        # Section labels already include their calibrated units. A resize
        # should only lay out new ticks, not rebuild four rich-text titles.
        for side in ("top", "bottom", "left", "right"):
            self.getAxis(side).enableAutoSIPrefix(False)

        vb = self.getViewBox()
        vb.setDefaultPadding(0.0)
        vb.invertY(True)
        vb.setMouseMode(pg.ViewBox.PanMode)     # 左键拖动平移，滚轮缩放

        self._img = pg.ImageItem(axisOrder="row-major", autoDownsample=False)
        self.addItem(self._img)

        self.hideButtons()
        self.fit_button = FitButton(self, self._reset_view)
        vb.sigRangeChangedManually.connect(lambda *_: self.rangeEdited.emit())

        # 单道波形取自哪一道的提示线：竖线 + 文字标签
        self._wiggles: list[pg.PlotDataItem] = []
        self._line = trace_line()
        self._line.setVisible(False)
        self.addItem(self._line, ignoreBounds=True)
        self._tag = pg.TextItem("", color=style.OK, anchor=(0, 0), fill=_tag_brush())
        self._tag.setVisible(False)
        self.addItem(self._tag, ignoreBounds=True)
        self._tag.setZValue(20)
        self._tag.setAcceptedMouseButtons(QtCore.Qt.NoButton)
        self._pointer = None
        self._reference_text = ""
        vb.sigRangeChanged.connect(self._position_tag)
        vb.sigResized.connect(self._position_tag)

        self._shape = (0, 0)      # (行=纵轴, 列=横轴)，当前显示数组
        self._full = (0, 0)       # 抽稀前的原始网格尺寸
        self._shared_axis = None
        self._axis_labels = {}
        self._label_ink = None
        self._extent = (0.0, 1.0, 0.0, 1.0)
        self._press: QtCore.QPointF | None = None
        self._ref_drag = False
        self._ref_origin = None
        self._picked_on_release = False
        self._skip_release = False
        self._ref_last_col: int | None = None
        self._ink = style.TEXT_DIM
        self._grid_on = True
        self._apply_style(grid=True)

    # ------------------------------------------------------------ 数据
    def recolor(self, img, cmap, clim):
        self.set_rgba(render.to_rgba(img, cmap, clim))

    def set_rgba(self, colors):
        self._img.setImage(colors, autoLevels=False, levels=None)

    def set_slice(self, img: np.ndarray, extent: tuple[float, float, float, float],
                  cmap: str, clim: tuple[float, float],
                  xlabel: str, ylabel: str,
                  full_shape: tuple[int, int] | None = None,
                  wiggle: int = 0, gain: float = 1.0,
                  wiggle_sets: list | None = None,
                  show_image: bool = True,
                  grid: bool = True) -> np.ndarray:
        """显示一个切片；``full_shape`` 是抽稀前的原始尺寸，用于把点击位置映射回原网格。

        ``show_image=False`` 时只画 wiggle 曲线（"仅显示波形"模式）：密度图隐藏，
        但几何仍按同一范围摆放，视图缩放与取点逻辑不受影响。
        ``wiggle_sets`` 是 ``[(切片, 色标, 幅度缩放, (颜色, 线型)), ...]`` —— 多数据
        对比时把各数据源的曲线按各自颜色叠在同一张剖面上。

        **屏幕永远是深底**：白底"论文用图"由导出的离屏绘图负责（``build_*_figure``），
        不在这条路径上 —— 这样屏上观感统一，也不会出现"屏上白底、导出台面"两套规则。
        """
        rows, cols = img.shape
        # 几何没变（同一模式换切片、只改色标/AGC/wiggle）时**不能**重置视野，
        # 否则放大看细节时一调参数就被拉回全图。只有换了一整幅几何才复位。
        same_geom = self._extent == extent and self._shape[0] > 0
        self._shape = (rows, cols)
        self._full = full_shape or (rows, cols)
        self._extent = extent

        self._apply_style(grid)
        self.recolor(img, cmap, clim)
        self._img.setVisible(show_image)
        # The preview may skip samples. Give pixel centres their true spacing
        # even when the input length isn't divisible by the stride.
        x0, x1, y0, y1 = extent
        nr, nc = self._full
        dx, dy = (x1 - x0) / nc, (y1 - y0) / nr
        sx, sy = -(-nc // cols), -(-nr // rows)
        x0 -= (sx - 1) * dx / 2
        y0 -= (sy - 1) * dy / 2
        self._sample_extent = (x0, x0 + cols * dx * sx, y0, y0 + rows * dy * sy)
        self._img.setRect(QtCore.QRectF(x0, y0, cols * dx * sx, rows * dy * sy))

        if not same_geom:
            self._fit_range()
        labels = {"bottom": xlabel, "left": ylabel}
        if labels != self._axis_labels or self._label_ink != self._ink:
            self._axis_labels = labels
            self._label_ink = self._ink
            for side, text in labels.items():
                self.setLabel(side, text, color=self._ink)
                if side == self._shared_axis:
                    self.getAxis(side).showLabel(False)
        self._update_wiggles(wiggle_sets, wiggle, gain)

    def share_axis(self, side):
        """Keep the tick marks and grid, sharing numbers and title with the outer plot."""
        if side == self._shared_axis:
            return
        self._shared_axis = side
        for key in ("bottom", "left"):
            axis = self.getAxis(key)
            axis.setStyle(showValues=key != side)
            axis.showLabel(key != side)

    def _apply_style(self, grid: bool) -> None:
        """画布底的外观：底色、网格、坐标轴文字色一次切好。

        颜色必须显式设 —— pyqtgraph 默认前景是黑色，在深色主题里等于看不见；
        浅色主题又反过来需要深色文字。所以这里每次都用**当前**主题色重设一遍。
        """
        self.setBackground(style.GL_BG)
        self._ink = style.TEXT_DIM
        want_grid = bool(grid)
        if want_grid != self._grid_on:
            self._grid_on = want_grid
            self.showGrid(x=want_grid, y=want_grid, alpha=0.14)
        for side in ("bottom", "left"):
            try:
                axis = self.getAxis(side)
                axis.setTextPen(pg.mkPen(self._ink))
                axis.setPen(pg.mkPen(self._ink))
            except Exception:                        # pragma: no cover
                pass

    def restyle(self) -> None:
        self._apply_style(self._grid_on)
        self._line.setPen(trace_pen())
        self.fit_button.restyle()
        self._tag.setColor(style.OK)
        self._tag.fill = _tag_brush()
        self._tag.update()

    def _reset_view(self):
        self._fit_range()
        self.rangeEdited.emit()
        # A cosmetic one-pixel pen can leave the old column in a partial
        # viewport update, especially with fractional display scaling.
        self.viewport().update()

    def _fit_range(self) -> None:
        """把视野复位到整幅数据。

        先一次性设好范围限制再 setRange：分两次 setXRange/setYRange 时，
        中间那一瞬间的范围可能不合法（尤其在不同模式之间跨度相差上千倍时），
        会把视图留在错误状态。

        实测 ``setRange`` 的结果与控件当前尺寸无关（它存的是数据坐标范围，
        像素映射是绘制时才换算的），所以这里可以放心在布局完成前调用 ——
        反过来"等尺寸够了再复位"才会留下一帧默认视野，看起来就是抖一下。
        """
        x0, x1, y0, y1 = self._extent
        vb = self.getViewBox()
        vb.setLimits(xMin=x0, xMax=x1, yMin=y0, yMax=y1)
        vb.disableAutoRange()
        vb.setRange(rect=QtCore.QRectF(x0, y0, x1 - x0, y1 - y0), padding=0.0)
        self.fit_button.set_home(((x0, x1), (y0, y1)))

    def slice_shape(self) -> tuple[int, int]:
        return self._shape

    def _update_wiggles(self, sets: list | None, want: int, gain: float) -> None:
        """画叠加波形；``sets`` = ``[(切片, 色标, 幅度缩放, (颜色, 线型)), ...]``。

        多数据对比时会有多组 —— 每组用自己的颜色/线型，叠在同一张剖面上，
        和单道波形面板的叠加方式保持一致。
        """
        # One path per style. NaN separators break connections between traces.
        visible = sets if want > 0 and sets else []
        while len(self._wiggles) > len(visible):
            self.removeItem(self._wiggles.pop())
        for j, (img, clim, scale, style_pair) in enumerate(visible):
            curves = render.wiggle_curves(img, self._sample_extent, clim, want, gain, scale)
            if len(self._wiggles) <= j:
                item = pg.PlotDataItem()
                self.addItem(item, ignoreBounds=True)
                self._wiggles.append(item)
            size = img.shape[0] + 1
            x = np.full((len(curves), size), np.nan)
            y = np.empty_like(x)
            y[:, -1] = np.nan
            for i, (xs, ys) in enumerate(curves):
                x[i, :-1], y[i, :-1] = xs, ys
            self._wiggles[j].setData(x.ravel(), y.ravel(), connect="finite",
                                     pen=line_pen(style_pair, 1.2))

    # ------------------------------------------------------------ 交互
    def _to_cell(self, view_pos: QtCore.QPointF) -> tuple[int, int] | None:
        rows, cols = self._full
        if rows == 0 or cols == 0:
            return None
        x0, x1, y0, y1 = self._extent
        fx = (view_pos.x() - x0) / (x1 - x0) if x1 > x0 else 0.0
        fy = (view_pos.y() - y0) / (y1 - y0) if y1 > y0 else 0.0
        col = int(np.clip(fx * cols, 0, cols - 1))
        row = int(np.clip(fy * rows, 0, rows - 1))
        return col, row

    def _line_pixel_x(self) -> float | None:
        """绿线在控件坐标里的 x；线不可见时返回 None。"""
        if not self._line.isVisible():
            return None
        vb = self.getViewBox()
        y0 = vb.viewRange()[1][0]
        scene = vb.mapViewToScene(QtCore.QPointF(self._line.getXPos(), y0))
        return float(self.mapFromScene(scene).x())

    def _on_reference_line(self, pos: QtCore.QPointF) -> bool:
        x = self._line_pixel_x()
        return (x is not None and abs(pos.x()-x) <= HIT_RADIUS
                and self.image_rect().contains(pos.toPoint()))

    def _position_tag(self, *_):
        # Place the label in screen pixels, including after zooming a linked panel.
        if (not self._reference_text or self._pointer is None or
                not (self._ref_drag or self._on_reference_line(self._pointer))):
            self._tag.hide()
            return
        vb = self.getViewBox()
        box = vb.sceneBoundingRect()
        x = vb.mapViewToScene(QtCore.QPointF(self._line.getXPos(), 0)).x()
        if not box.left() <= x <= box.right():
            self._tag.hide()
            return
        left, right = x-box.left(), box.right()-x
        tag = self._tag
        if tag.toPlainText() != self._reference_text:
            tag.setText(self._reference_text)
        width = tag.boundingRect().width()
        if max(left, right) < width+10:
            tag.setText(self._reference_text.replace("  ", "\n"))
            width = tag.boundingRect().width()
        start = x+6 if right >= width+10 or right >= left else x-width-6
        start = max(box.left()+2, min(start, box.right()-width-2))
        top = box.top()+5
        if self.fit_button.isVisible() and start + width + 3 >= self.fit_button.x():
            top = max(top, self.fit_button.geometry().bottom() + 4)
        tag.setPos(vb.mapSceneToView(QtCore.QPointF(start, top)))
        # TextItem.setVisible updates its device transform immediately, before the
        # first frame after a range change. QGraphicsItem.show bypasses that hook.
        tag.setVisible(True)

    def keyPressEvent(self, ev) -> None:                # noqa: N802 （Qt 接口名）
        if ev.matches(QtGui.QKeySequence.Copy):
            ev.ignore()  # Copy raw samples from the workspace, never plot pixels.
            return
        if (ev.modifiers() == QtCore.Qt.NoModifier and ev.key() in
                (QtCore.Qt.Key_Space, QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown)):
            ev.ignore()  # Let the main window operate playback instead of scrolling the scene.
            return
        if (ev.modifiers() == QtCore.Qt.KeyboardModifier.NoModifier
                and ev.key() in (QtCore.Qt.Key.Key_Left, QtCore.Qt.Key.Key_Right)
                and self._line.isVisible()):
            self.traceStepped.emit(
                -1 if ev.key() == QtCore.Qt.Key.Key_Left else 1)
            ev.accept()
            return
        super().keyPressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        self._pointer = ev.position()
        if self._ref_drag:
            if self._ref_origin is not None:
                if abs(ev.position().x()-self._ref_origin.x()) <= _CLICK_SLOP:
                    return
                self._ref_origin = None
            cell = self._to_cell(self.mapToView(ev.position()))
            if cell is not None and cell[0] != self._ref_last_col:
                self._ref_last_col = cell[0]
                self.referenceDragged.emit(cell[0])
            self._position_tag()
            return
        super().mouseMoveEvent(ev)
        self._position_tag()
        self.setCursor(QtCore.Qt.CursorShape.SizeHorCursor
                       if self._on_reference_line(ev.position())
                       else QtCore.Qt.CursorShape.ArrowCursor)
        cell = self._to_cell(self.mapToView(ev.position()))
        if (cell is not None and not ev.buttons()
                and self.image_rect().contains(ev.position().toPoint())):
            self.hovered.emit(cell[0], cell[1])
        else:
            self.hover_left.emit()

    def mousePressEvent(self, ev) -> None:
        self.hover_left.emit()
        is_left = ev.button() == QtCore.Qt.MouseButton.LeftButton
        self._picked_on_release = self._skip_release = False
        if is_left and self._on_reference_line(ev.position()):
            # 拖动绿线：不启动视野平移，也不要在松手时被当成一次取道
            self._ref_drag = True
            self._ref_origin = ev.position()
            self._pointer = ev.position()
            self._position_tag()
            self._ref_last_col = None
            self._press = None
            self.setFocus()
            return
        self._press = ev.position() if is_left and self._shape[0] else None
        if is_left:
            self.setFocus()
        super().mousePressEvent(ev)            # 交给 ViewBox 做平移

    def mouseReleaseEvent(self, ev) -> None:
        """左键"按下-抬起几乎没动"才算取点。

        拖动是平移，若在按下时就取点，每次拖完都会顺手把下方单道波形换掉。
        按在复位按钮上的那次点击不算 —— 否则复位会顺手把绿线挪到左下角。
        """
        self._pointer = ev.position()
        if self._skip_release and ev.button() == QtCore.Qt.MouseButton.LeftButton:
            self._skip_release = False
            self._position_tag()
            ev.accept()
            return
        if self._ref_drag:
            cell = self._to_cell(self.mapToView(ev.position()))
            self._ref_drag = False
            moved = self._ref_origin is None or abs(ev.position().x()-self._ref_origin.x()) > _CLICK_SLOP
            if not moved:
                # Select this panel and sync its viewport without rounding
                # the pointer's hit tolerance into a different trace.
                self.traceStepped.emit(0)
            elif cell is not None and cell[0] != self._ref_last_col:
                self.referenceDragged.emit(cell[0])
            self._ref_origin = self._ref_last_col = None
            self._position_tag()
            return
        pressed, self._press = self._press, None
        if (pressed is not None
                and ev.button() == QtCore.Qt.MouseButton.LeftButton
                and (ev.position() - pressed).manhattanLength() <= _CLICK_SLOP):
            cell = self._to_cell(self.mapToView(ev.position()))
            if cell is not None:
                self._picked_on_release = True
                self.picked.emit(cell[0], cell[1])
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev) -> None:
        """双击复位视野（放大看细节之后不用去别处找按钮）。"""
        if ev.button() == QtCore.Qt.MouseButton.LeftButton:
            # A click on the reference never emitted picked. An earlier
            # unrelated pick must not be undone by this double-click.
            self._press = self._ref_origin = self._ref_last_col = None
            self._ref_drag = False
            self._skip_release = True
            if self._picked_on_release:
                self.doubleClicked.emit()
            self._picked_on_release = False
            self._reset_view()
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)

    def leaveEvent(self, ev) -> None:          # noqa: N802 （Qt 接口名）
        self._pointer = None
        self._tag.hide()
        self.hover_left.emit()
        super().leaveEvent(ev)

    def image_rect(self) -> QtCore.QRect:
        """图像（ViewBox）在本控件坐标系里的矩形。

        浮层要贴在"图像右下角"，不能用整个控件的高度来算 —— 控件底下还压着
        坐标轴与刻度数字，按控件高度贴边会把刻度数字盖住。
        """
        vb = self.getViewBox()
        poly = self.mapFromScene(vb.mapToScene(vb.boundingRect()))
        return poly.boundingRect()

    def set_reference(self, value: float | None, text: str | None = None) -> None:
        """在剖面上标出下方单道波形取自哪一道。

        ``value`` 是横轴上的位置，``text`` 是要贴在线上的说明（如 ``S=200 R=200``）。
        传 ``None`` 表示整体隐藏（例如单道面板被收起时）。
        """
        self._reference_text = (text or "") if value is not None else ""
        self._line.setVisible(value is not None)
        if value is not None:
            self._line.setValue(value)
        self._position_tag()

    def reset(self) -> None:
        """清空显示内容。

        注意：这里刻意**不用** ``clear`` 作为方法名 —— ``PlotWidget.__init__`` 会把
        ``plotItem.clear`` 等一批方法直接塞进实例 ``__dict__``，任何子类同名方法都会
        被它遮蔽；而 ``PlotItem.clear()`` 会把已加入的图元从场景中移除且无法再回来。
        """
        self._shape = (0, 0)
        self._full = (0, 0)
        self.fit_button.set_home(None)
        self._img.clear()
        self._img.setVisible(True)
        for item in self._wiggles:
            self.removeItem(item)
        self._wiggles.clear()
        self._pointer = None
        self._press = self._ref_origin = self._ref_last_col = None
        self._picked_on_release = self._skip_release = self._ref_drag = False
        self.set_reference(None)
        self.hover_left.emit()


# ==================================================================== 剖面对比面板
class SlicePanel(QtWidgets.QFrame):
    """一个数据集对应的剖面面板：标题行（抓手 + 线型图例 + 数据源名）+ 剖面视图。

    多数据对比时并排出现若干块，每块标题带数据源识别色，方便一眼对上哪块是哪份数据。
    单份数据时收起整行标题，留出更多高度给剖面和坐标轴。

    **坐标读数不在标题行**，而是浮在剖面右下角（见 :attr:`hover`）：标题行要放
    "哪份数据 + 当前切片"，读数要放"光标处的索引与物理量"，两者的长度互不相干，
    挤在一行里时读数会被长文件名压成 0 宽。

    标题行负责组内数据换序，绘图区仍然使用平移和缩放手势。
    """

    picked = QtCore.Signal(int, int)            # (列号, 行号)
    hovered = QtCore.Signal(int, int)

    HUD_MARGIN = 10                             # 读数距剖面右边 / 下边的留白
    HUD_MIN_W = 96                              # 再窄也要够看清一行索引

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._accent = None
        self._line_style = None
        self._selected = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        self.header = QtWidgets.QWidget()
        self.header.setMouseTracking(True)
        head = QtWidgets.QHBoxLayout(self.header)
        head.setContentsMargins(2, 0, 2, 0)
        head.setSpacing(6)
        # 抓手：这是"这里能拖"的唯一提示（不加 tooltip、不加状态栏提示）
        self.grab_handle = QtWidgets.QLabel()
        self.grab_handle.setFixedSize(14, 14)
        self.grab_handle.setPixmap(icons.grab(14, style.TEXT_MUTE))
        head.addWidget(self.grab_handle)
        # 线型小图例：一眼看出这块面板上的曲线是用哪种颜色/线型画的
        self.swatch = QtWidgets.QLabel()
        self.swatch.setFixedSize(20, 10)
        self.swatch.setVisible(False)
        head.addWidget(self.swatch)
        self.title = _TitleLabel()
        self.title.setObjectName("PanelTitle")
        head.addWidget(self.title, 1)
        self.limit_note = QtWidgets.QLabel()
        self.limit_note.hide()
        head.addWidget(self.limit_note)
        self.remove_source = QtWidgets.QToolButton()
        self.remove_source.setObjectName("RailBtn")
        self.remove_source.setFixedSize(22, 22)
        self.remove_source.setIcon(QtGui.QIcon(icons.close(14, style.TEXT_DIM)))
        self.remove_source.setIconSize(QtCore.QSize(14, 14))
        self.remove_source.setCursor(QtCore.Qt.PointingHandCursor)
        head.addWidget(self.remove_source)
        lay.addWidget(self.header)

        self.view = SliceView()
        self.view.picked.connect(self.picked)
        self.view.hovered.connect(self.hovered)
        self.view.hover_left.connect(self.reset_hover)
        lay.addWidget(self.view, 1)
        # 坐标读数**浮在图像右下角**，不进标题行：对比模式下标题要显示数据名与
        # 切片位置，两者挤在一条 200px 的标题行里时读数会被压成 0 宽（一个字都
        # 显示不出来）。沉到图上以后，它与标题互不争抢，还更靠近视线落点。
        self._hud_left = False
        self.hover = _HoverLabel(self.view)
        self.hover.setObjectName("HoverHud")
        self.hover.setFont(style.mono_font(9))
        # 浮层不能挡住取点/拖动/滚轮
        self.hover.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hover.setVisible(False)
        self.hover.resize(self.HUD_MIN_W, self.hover.sizeHint().height())
        self.view.installEventFilter(self)
        self.set_title("", show=False)
        self.set_reorder_affordance(False)

    def set_title(self, text: str, color: tuple[int, int, int, int] | None = None,
                  show: bool = True,
                  line_style: tuple[str, str] | None = None) -> None:
        self.header.setVisible(bool(show) and bool(text))
        self.title.setText(text)
        self.title.setVisible(bool(show) and bool(text))
        self.remove_source.setVisible(bool(show) and bool(text))
        if show and text:
            self.remove_source.setAccessibleName(f"从对比移除 {text.split('　')[0]}")
        if self._accent != color:
            self._accent = color
            self.update()
        css = f"color: rgb({color[0]}, {color[1]}, {color[2]});" if color else ""
        if self.title.styleSheet() != css:
            self.title.setStyleSheet(css)
        if self._line_style != line_style:
            self._line_style = line_style
            if line_style:
                self.swatch.setPixmap(line_swatch_pixmap(line_style, self.swatch.width()))
            self.swatch.setVisible(line_style is not None)

    def set_selected(self, selected: bool) -> None:
        """Mirror the source rail selection without changing panel geometry."""
        if self._selected == selected:
            return
        self._selected = selected
        self.update(QtGui.QRegion(self.rect()).subtracted(QtGui.QRegion(self.view.geometry())))

    def frame_ink(self):
        if not self._selected or not self._accent or self.header.isHidden():
            return QtGui.QColor(style.LINE)
        color = QtGui.QColor(*self._accent)
        color.setAlpha(176)
        return color

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._selected or not self._accent or self.header.isHidden():
            return
        # A source-colored frame remains visible with the sidebar collapsed.
        # The tint is confined to the header, outside the seismic image.
        color = self.frame_ink()
        with QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            edge = QtCore.QRectF(self.rect()).adjusted(.75, .75, -.75, -.75)
            outline = QtGui.QPainterPath()
            outline.addRoundedRect(edge, 5, 5)
            painter.setPen(QtGui.QPen(color, 1.5))
            painter.drawPath(outline)
            painter.setClipPath(outline)
            color.setAlpha(20)
            painter.fillRect(0, 0, self.width(), self.view.y(), color)

    def set_hover(self, text: str) -> None:
        """鼠标在画面上移动：更新读数并把它贴到右下角（见 :meth:`_place_hud`）。"""
        self.hover.set_full_text(text)
        self._place_hud()
        if not self.hover.isVisible():
            self.hover.show()
            self.hover.raise_()

    def reset_hover(self) -> None:
        """鼠标离开画面：读数**收起来**。

        不再常驻显示破折号 —— 一块浮在图上、内容恒为"—"的胶囊只会挡住同相轴；
        "现在没有坐标"这件事，看不见就是最准确的表达。文本仍置为"—"，
        供需要读取当前状态的地方（含测试）使用。
        """
        self._hud_left = False
        self.hover.set_full_text("—")
        self.hover.hide()

    def _place_hud(self) -> None:
        """优先贴右下角，靠近光标时避让，保留少量回差以免闪动。"""
        if self.view.width() <= 0 or self.view.height() <= 0:
            return
        area = self.view.image_rect()
        if area.width() < 40 or area.height() < 40:     # 还没画出来：退回整块控件
            area = self.view.rect()
        hint = self.hover.sizeHint()
        avail = max(1, area.width() - 2 * self.HUD_MARGIN)
        # Reserve a signed scientific value so a change of sign or a digit
        # crossing does not move the entire readout under the cursor.
        reserve = self.hover.fontMetrics().horizontalAdvance("原值  -1.23456e-03") + 24
        width = min(max(hint.width(), self.HUD_MIN_W, reserve), avail)
        height = min(hint.height(), max(1, area.height() - 2*self.HUD_MARGIN))
        right = QtCore.QRect(area.right() - width - self.HUD_MARGIN + 1,
                             area.bottom() - height - self.HUD_MARGIN + 1, width, height)
        target = QtCore.QRect(right)
        pointer = self.view._pointer
        if pointer is not None:
            point = pointer.toPoint()
            gap = 22 if self._hud_left else 9
            self._hud_left = right.adjusted(-gap, -gap, gap, gap).contains(point)
            if self._hud_left:
                target.moveLeft(area.left() + self.HUD_MARGIN)
                if target.adjusted(-6, -6, 6, 6).contains(point):
                    target.moveTop(area.top() + self.HUD_MARGIN)
        if self.hover.geometry() != target:
            self.hover.setGeometry(target)

    def eventFilter(self, obj, ev) -> bool:                # noqa: N802 （Qt 接口名）
        """调整面板时旧坐标已失效，等下次移动鼠标再按新视口取值。"""
        if obj is self.view and ev.type() == QtCore.QEvent.Type.Resize and not self.hover.isHidden():
            self.reset_hover()
        return super().eventFilter(obj, ev)

    def set_reorder_affordance(self, on: bool) -> None:
        """对比模式才显示“换序”抓手；单数据时这里不该出现第二个六点。

        抓手换成 ``⇄`` 图标（而不是六点），明确它只负责交换数据顺序，
        整块移动统一由上方「剖面」组标题的六点承担。
        """
        if getattr(self, "_reorder_on", None) == bool(on):
            return
        self._reorder_on = bool(on)
        self.grab_handle.setVisible(bool(on))
        if on:
            self.grab_handle.setPixmap(icons.swap(14, style.TEXT_MUTE))
            self.grab_handle.setToolTip("拖到另一幅图交换位置。三图或四图横排时，拖到边缘亮线处插入。")
            self.header.setToolTip("")
            self.header.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        else:
            self.header.setToolTip("")
            self.header.setCursor(QtCore.Qt.CursorShape.ArrowCursor)

    def reset_view_state(self) -> None:
        """清空数据时把这一块彻底复位：图、叠加曲线、绿线、标题与坐标读数。"""
        self.view.reset()
        self.reset_hover()
        self.set_selected(False)
        self.set_title("", show=False)

    def restyle(self) -> None:
        """换主题：抓手图标、画布重刷一遍。

        标题色与线型小图例由主窗口在重画时一并写好（它手里才有"这份数据用哪种颜色"），
        这里不重复设，免得和那份状态打架。
        """
        # 单数据时抓手是隐藏的；对比模式下必须保持换序用的 ⇄ 图标，
        # 不能被换主题统一重刷成六点（否则又出现两套一样的抓手）。
        if getattr(self, "_reorder_on", False):
            self.grab_handle.setPixmap(icons.swap(14, style.TEXT_MUTE))
        else:
            self.grab_handle.setPixmap(icons.grab(14, style.TEXT_MUTE))
        self.remove_source.setIcon(QtGui.QIcon(icons.close(14, style.TEXT_DIM)))
        self.view.restyle()


# ================================================================ 论文用图导出
# 与屏幕上的交互面板不是一回事：这里**从数据重新画一张图**，白底、深色坐标轴，
# 横纵轴的读数直接用真实的 dt / dx / ds 换算成秒 / 米，导出 PNG（位图）或
# SVG（矢量），可以直接插进论文。
#
# 为什么不在控件上截屏：截屏会带上界面主题的面板底色、工具栏和当前的缩放平移，
# 那是"软件界面截图"，不是"论文用图"。
# **屏幕跟着主题走、导出永远白底**：这套白底配色只给这一节里的离屏绘图用，
# 屏幕上的 SliceView / TraceView 用的是当前主题的画布底色（见 style.GL_BG），
# 换成浅色主题时它们也会变白 —— 但导出图**不受主题影响**，永远是这一套。
_FIG_BG = style.PAPER_BG
_FIG_INK = style.PAPER_INK
# 叠加图里每条曲线的图例名（按数据顺序）。英文：期刊字体一般不保证中文字形。
FIGURE_CODE_LABELS = ["Data 1", "Data 2", "Data 3", "Data 4"]


def _pg_colormap(name: str) -> "pg.ColorMap":
    """把本项目的色带转成 pyqtgraph 的 ColorMap，供色条使用。

    **颜色要按 0–255 传**：pyqtgraph 的 ``ColorMap`` 内部用 ``mkColor`` 解析每个
    颜色，它把序列当成 0–255 的通道值。之前这里先把 uint8 除以 255 变成 0–1，
    再被 pyqtgraph 除一次，结果整条色条都画成了黑色（数值也对不上）。
    """
    lut = render.lut(name, 256)
    return pg.ColorMap(np.linspace(0.0, 1.0, len(lut)), lut[:, :3])


def _figure_background(options: ExportFigureOptions):
    if options.transparent:
        return QtGui.QColor(0, 0, 0, 0)
    return QtGui.QColor(_FIG_BG)


class _PaperAxis(pg.AxisItem):
    """论文图坐标轴：轴标题与刻度数字之间额外留出一段距离。

    pyqtgraph 默认把轴标题紧贴在刻度数字外侧（几乎零间距）。这里在
    自动尺寸的基础上加一段固定留白，标题会继续贴在图幅外沿，中间的空隙
    就是论文插图里常见的那个间隔。

    ``force_edges=True`` 时，在轴的两端各补一个刻度（即使它不落在用户设定的
    刻度间隔上）。自定义间隔（例如 80 m 一档、量程 900 m）最后会停在 880，
    900 就既没有刻度线也没有数字；补上端点后两端的数值一定看得见。
    """

    def __init__(self, orientation: str, *args, label_gap: int = 0,
                 force_edges: bool = False, samples: bool = False, **kwargs):
        self._samples = samples
        self._label_gap = max(0, int(label_gap))
        self._force_edges = bool(force_edges)
        super().__init__(orientation, *args, **kwargs)

    def _updateHeight(self) -> None:
        super()._updateHeight()
        if (self.fixedHeight is None and self.label is not None
                and self.label.isVisible()):
            h = self.maximumHeight() + self._label_gap
            self.setMaximumHeight(h)
            self.setMinimumHeight(h)

    def _updateWidth(self) -> None:
        super()._updateWidth()
        if (self.fixedWidth is None and self.label is not None
                and self.label.isVisible()):
            w = self.maximumWidth() + self._label_gap
            self.setMaximumWidth(w)
            self.setMinimumWidth(w)

    def tickValues(self, minVal, maxVal, size):
        """补上轴两端的刻度值；已经落在端点上的不重复添加。"""
        levels = super().tickValues(minVal, maxVal, size)
        if (levels and self._tickSpacing is None and self.orientation in ("bottom", "top")
                and size > 0 and maxVal > minVal):
            # Pixel spacing alone ignores the physical font at print DPI. Keep
            # evenly spaced major ticks and retain zero on centered sections.
            step, values = levels[0]
            if len(values) > 1 and step > 0:
                metrics = QtGui.QFontMetricsF(self.style.get("tickFont") or QtGui.QFont())
                labels = self.tickStrings(values, self.autoSIPrefixScale * self.scale, step)
                widths = [metrics.horizontalAdvance(label) for label in labels]
                anchor = min(range(len(values)), key=lambda i: abs(values[i]))
                pitch = size * step / (maxVal - minVal)
                for stride in range(1, len(values) + 1):
                    start = anchor % stride
                    neighbors = zip(widths[start::stride], widths[start+stride::stride])
                    if all((a+b)/2 + .5*metrics.height() <= pitch*stride for a, b in neighbors):
                        levels = [(step, values[start::stride]), *levels[1:]]
                        break
        if self._samples and levels:
            # 时间采样轴只有整数点。默认略过左上角的 0，避免与顶部负距离重叠。
            end = max(0, math.floor(max(minVal, maxVal)))
            if self._force_edges:
                minVal, maxVal = 0, end
            elif end > 1:
                return [(step, [v for v in values if v > 0 and float(v).is_integer()])
                        for step, values in levels]
        if not self._force_edges or not levels:
            return levels
        lo, hi = sorted((float(minVal), float(maxVal)))
        if hi <= lo:
            return levels
        spacing, values = levels[0]
        eps = max(1e-9, (hi - lo) * 1e-6)
        extra = [v for v in (lo, hi)
                 if all(abs(v - float(x)) > eps for x in values)]
        if not extra:
            return levels
        vals = sorted([float(x) for x in values] + extra)
        vals = self._drop_crowded(vals, lo, hi, size, spacing)
        levels = list(levels)
        levels[0] = (spacing, vals)
        return levels

    def _drop_crowded(self, vals: list[float], lo: float, hi: float,
                      size: float, spacing: float) -> list[float]:
        """端点刻度挤到相邻刻度时，删掉相邻的那个，避免数字叠在一起。

        是否挤在一起按实际字号量出来，而不是拍一个固定的比例：论文图里
        数字比刻度间距还宽的情况并不少见。
        """
        if size <= 0 or len(vals) < 2:
            return vals
        slot = abs(size / (hi - lo))
        font = self.style.get("tickFont") or QtGui.QFont()
        metrics = QtGui.QFontMetricsF(font)

        def extent(value: float) -> float:
            try:
                text = self.tickStrings(
                    [value], self.autoSIPrefixScale * self.scale, spacing)[0]
            except Exception:                    # pragma: no cover
                return 0.0
            if self.orientation in ("left", "right"):
                return metrics.height()
            return metrics.horizontalAdvance(text)

        def pos(value: float) -> float:
            return (value - lo) * slot

        out = list(vals)
        for edge, inner in ((out[-1], -2), (out[0], 1)):
            while len(out) >= 2:
                neighbor = out[inner]
                if ((abs(neighbor - lo) <= abs(hi - lo) * 1e-6
                     or abs(neighbor - hi) <= abs(hi - lo) * 1e-6)
                        and neighbor != edge):
                    break                        # 另一端也是端点：两个都保留
                limit = (extent(edge) + extent(neighbor)) / 2.0 + 1.0
                if abs(pos(edge) - pos(neighbor)) >= limit:
                    break
                out.pop(inner)
        return out


def common_tick_width(options, ranges, height):
    """Reserve one width for different time scales above/below a shared X axis."""
    font = _figure_font(options, "png")
    metrics = QtGui.QFontMetricsF(font)
    widest = 0.
    axis = _PaperAxis(options.y_numbers_side, samples=options.sample_axis,
                      force_edges=options.y_edge_ticks)
    try:
        axis.setStyle(tickFont=font)
        for lo, hi in ranges:
            step = _explicit_tick(options.y_tick_major, hi-lo)
            axis.setTickSpacing(levels=[(step, 0.)] if step else None)
            for pitch, values in axis.tickValues(lo, hi, height)[:1]:
                for text in axis.tickStrings(values, 1., pitch):
                    widest = max(widest, metrics.horizontalAdvance(text))
    finally:
        axis.deleteLater()
    return math.ceil(widest) + 2


def _figure_plot(options: ExportFigureOptions, px_w: int,
                 px_h: int) -> pg.PlotWidget:
    """建一个论文图专用的 PlotWidget：四边坐标轴、只保留主刻度。"""
    gap = max(4, int(round(1.5 / 25.4 * options.dpi)))
    axes = {side: _PaperAxis(
                side, label_gap=gap, samples=options.sample_axis and side in ("left", "right"),
                force_edges=(options.x_edge_ticks if side in ("bottom", "top")
                             else options.y_edge_ticks))
            for side in ("left", "right", "top", "bottom")}
    plot = pg.PlotWidget(background=_figure_background(options), axisItems=axes, enableMenu=False)
    plot.resize(px_w, px_h)
    _apply_figure_margins(plot, options)
    for side in ("left", "bottom", "top", "right"):
        plot.showAxis(side)
        axis = plot.getAxis(side)
        axis.setStyle(maxTickLevel=0, maxTextLevel=0)
        axis.setZValue(10)                     # 刻度压在图上面，内刻度才看得见
    return plot


def _figure_font(options: ExportFigureOptions, out_fmt: str) -> QtGui.QFont:
    """PNG / SVG 都用像素字号。

    SVG 的用户单位就是场景像素（根节点 viewBox = 目标像素尺寸），
    用磅值会被 QSvgGenerator 再按屏幕 DPI 换算一次，物理字号缩到约 1/3。
    这里统一按 ``font_px``（= pt × DPI / 72）给，落到毫米上才是真正的 font_pt。
    """
    font = QtGui.QFont(options.font_family)
    font.setPixelSize(options.font_px())
    return font


def _figure_css_size(options: ExportFigureOptions, out_fmt: str) -> str:
    """坐标轴标题 / 图例 / 图标题用的字号（场景像素，PNG 与 SVG 同一口径）。"""
    return f"{options.font_px()}px"


def _figure_title_args(options: ExportFigureOptions, out_fmt: str) -> dict:
    return {"color": _FIG_INK, "family": options.font_family,
            "size": _figure_css_size(options, out_fmt)}


def _figure_label_args(options: ExportFigureOptions, out_fmt: str) -> dict:
    """AxisItem 的标签走 CSS，键名必须是带连字符的 CSS 属性名。"""
    return {"color": _FIG_INK, "font-family": options.font_family,
            "font-size": _figure_css_size(options, out_fmt)}


def apply_figure_typography(plot,
                            options: ExportFigureOptions,
                            out_fmt: str = "png") -> None:
    """把字体族与字号应用到坐标轴刻度与图例。

    轴标题与图标题由 ``setLabel`` / ``setTitle`` 的 CSS 参数直接设定 ——
    ``LabelItem`` 内部是一个独立的 ``QGraphicsTextItem``，调用 ``setFont``
    并不会改到它，必须走 HTML 的 ``font-size`` / ``font-family``。
    """
    font = _figure_font(options, out_fmt)
    item = plot.getPlotItem() if hasattr(plot, "getPlotItem") else plot
    for side in ("bottom", "left", "right", "top"):
        try:
            item.getAxis(side).setStyle(tickFont=font)
        except Exception:                        # pragma: no cover
            pass
    try:
        legend = item.legend
        if legend is not None:
            size = _figure_css_size(options, out_fmt)
            # pyqtgraph 的 setLabelTextSize 只改 opts、不重排已有文字，
            # 这里逐条重设一遍，保证图例字号真的变了。
            for _sample, label in legend.items:
                try:
                    label.setText(label.text, size=size, color=_FIG_INK)
                except Exception:                # pragma: no cover
                    pass
    except Exception:                            # pragma: no cover
        pass


_MAX_EXPLICIT_TICKS = 300


def _explicit_tick(step: float, span: float | None) -> float:
    """自定义主刻度间隔；过密（超过 ``_MAX_EXPLICIT_TICKS`` 格）回退自动刻度。

    间隔为 0 / 非法或轴跨度未知时也返回 0（= 交给 pyqtgraph 自动算）。
    """
    try:
        step = float(step or 0.0)
        span = abs(float(span)) if span is not None else 0.0
    except (TypeError, ValueError):              # pragma: no cover
        return 0.0
    if step <= 0 or span <= 0:
        return 0.0
    return step if span / step <= _MAX_EXPLICIT_TICKS else 0.0


def _figure_axes(plot: pg.PlotWidget, xlabel: str, ylabel: str,
                 options: ExportFigureOptions | None = None,
                 out_fmt: str = "png",
                 x_span: float | None = None,
                 y_span: float | None = None) -> None:
    """白底图的坐标轴：文字与刻度一律深色（**不看界面主题**，导出图固定论文白底）。

    同时关掉 pyqtgraph 的自动 SI 前缀 —— 否则会把 0.002 s 显示成「2 (x0.001)」，
    论文图里读者还得自己做乘法，不如直接给带单位的原始数值。

    轴线与刻度线按 DPI 换算成真实线宽 / 长度：pyqtgraph 默认 1 px，
    在 300 DPI 的 180 mm 图里只有 0.085 mm，缩到预览尺寸就完全看不见了。

    ``x_span`` / ``y_span`` 是轴的数值跨度，只用于判断用户的自定义刻度间隔
    会不会画出几百条刻度线；间隔过密时回退自动刻度。
    """
    opt = options or ExportFigureOptions()
    args = _figure_label_args(opt, out_fmt)
    plot.setLabel(opt.xlabel_side, xlabel, **args)
    plot.setLabel(opt.ylabel_side, ylabel, **args)
    axis_pen = pg.mkPen(_FIG_INK, width=max(1.0, opt.line_width_px()))
    raw_len = max(4, int(round(1.2 / 25.4 * opt.dpi)))
    tick_len = -raw_len if opt.ticks_inside else raw_len
    tick_gap = max(3, int(round(1.2 / 25.4 * opt.dpi)))
    # 端点（0 / 最大值）的标签会探出坐标轴矩形；容差必须够大，否则 pyqtgraph
    # 会直接把探出过多的数字丢掉。真正的“别被图幅裁掉”由
    # ``_fit_tick_labels`` 在图幅内补足留白解决，这里只负责让标签先画出来。
    allow = max(16, int(round(opt.font_px() * 3.0)))
    number_sides = (opt.x_numbers_side, opt.y_numbers_side)
    x_tick = _explicit_tick(opt.x_tick_major, x_span)
    y_tick = _explicit_tick(opt.y_tick_major, y_span)
    # pyqtgraph 的 setTitle 把标题行高写死为 30 px；14 pt @300 DPI 有 58 px，
    # 不放开就会把标题上半截裁掉。这里按字号给足行高。
    title_label = plot.getPlotItem().titleLabel
    if title_label.text and title_label.isVisible():
        title_label.setMaximumHeight(
            max(30, int(round(opt.font_px() * 1.6))))
    for side in ("bottom", "left", "top", "right"):
        try:
            axis = plot.getAxis(side)
            axis.setTextPen(pg.mkPen(_FIG_INK))
            axis.setPen(axis_pen)
            axis.setStyle(tickLength=tick_len if side in number_sides else 0, tickTextOffset=tick_gap,
                          tickAlpha=255,
                          maxTickLevel=0, maxTextLevel=0,
                          showValues=side in number_sides,
                          hideOverlappingLabels=allow)
            axis.enableAutoSIPrefix(False)
            # 只给一个 level：没有次刻度，只画用户指定的主刻度。
            # 注意不能写成 setTickSpacing(major=…, minor=None) —— 那会生成
            # 一个 spacing=None 的层级，pyqtgraph 计算刻度值时直接报错。
            step = x_tick if side in ("bottom", "top") else y_tick
            if step > 0:
                axis.setTickSpacing(levels=[(step, 0.0)])
        except Exception:                        # pragma: no cover
            pass
    apply_figure_typography(plot, opt, out_fmt)


def _colorbar_gap(options: ExportFigureOptions) -> int:
    """绘图区与色标条之间的留白（约 2.5 mm，按 DPI 换算成像素）。"""
    return max(8, int(round(2.5 / 25.4 * options.dpi)))


def _style_colorbar(cbar: pg.ColorBarItem, label_text: str,
                    options: ExportFigureOptions, out_fmt: str) -> None:
    """给色标条补上正确的字号与标签样式。"""
    args = _figure_label_args(options, out_fmt)
    side = "bottom" if cbar.horizontal else "left"
    try:
        if label_text:
            cbar.getAxis(side).setLabel(label_text, **args)
        raw_len = max(4, int(round(1.2 / 25.4 * options.dpi)))
        cbar.axis.setStyle(
            tickFont=_figure_font(options, out_fmt),
            tickLength=-raw_len if options.ticks_inside else raw_len,
            tickTextOffset=max(3, int(round(0.8 / 25.4 * options.dpi))),
            maxTickLevel=0, maxTextLevel=0)
        # 色标刻度也用原始数值：否则 -0.8 会被显示成 -800 再加一个 (x0.001)。
        # pyqtgraph 的 enableAutoSIPrefix(False) 不会把已缓存的缩放清回 1，
        # 这里连缓存一起复位。
        cbar.axis.enableAutoSIPrefix(False)
        cbar.axis.autoSIPrefixScale = 1.0
        cbar.axis.picture = None
        cbar.axis.update()
        axis_pen = pg.mkPen(_FIG_INK, width=max(1.0, options.line_width_px()))
        for side in ("left", "right", "top", "bottom"):
            axis = cbar.getAxis(side)
            axis.setPen(axis_pen)
            axis.setTextPen(pg.mkPen(_FIG_INK))
        if not cbar.horizontal:
            cbar.axis.setWidth(max(45, options.font_px() * 4))
    except Exception:                            # pragma: no cover
        pass


def _reserve_figure_width(plot: pg.PlotWidget, width: int) -> None:
    """在图幅右侧留一段固定宽度的空白（色标在底部时用来保持绘图区宽高比）。"""
    if width <= 2:
        return
    try:
        lay = plot.getPlotItem().layout
        spacer = QtWidgets.QGraphicsWidget()
        spacer.setMinimumSize(QtCore.QSizeF(width, 0.0))
        spacer.setMaximumSize(QtCore.QSizeF(width, 0.0))
        lay.addItem(spacer, 2, 6)
        lay.activate()
        _refresh_plot_matrices(plot)
    except Exception:                            # pragma: no cover
        pass


def _keep_bottom_colorbar_aspect(plot: pg.PlotWidget) -> None:
    """色标条在底部时，按「没有色标」时的绘图区宽高比收窄绘图区。

    底部色标只会吃掉绘图区高度；若宽度仍铺满，剖面会比无色标时更宽扁。
    这里先让布局按最终尺寸落定，再算出多出来的那截宽度，留到图幅右侧：
    绘图区保持原有比例，色标条也自动与绘图区等宽。
    """
    try:
        _show_offscreen(plot)
        pi = plot.getPlotItem()
        vb = pi.getViewBox()
        width, height = pi.size().width(), pi.size().height()
        lm, tm, rm, bm = pi.layout.getContentsMargins()
        left = pi.getAxis("left").geometry().width()
        right = pi.getAxis("right").geometry().width()
        content_w = max(1.0, width - lm - rm)
        content_h = max(1.0, height - tm - bm)
        full_w = max(1.0, content_w - left - right)
        # 顶部（标题 / 上轴）与下方横轴仍然存在，只是底部色标额外多占了一段；
        # 用「横轴顶边 - 绘图区顶边」还原没有色标时绘图区应有的高度。
        top_used = vb.geometry().top() - tm
        bottom_axis = pi.getAxis("bottom").geometry().height()
        full_h = max(1.0, content_h - top_used - bottom_axis)
        vb_h = vb.geometry().height()
        reserve = full_w * (1.0 - min(1.0, vb_h / full_h))
        _reserve_figure_width(plot, int(round(reserve)))
    except Exception:                            # pragma: no cover
        pass


def _refresh_plot_matrices(plot: pg.PlotWidget) -> None:
    """布局尺寸变化后立刻重算绘图区（含色标条）的坐标变换。

    只调 ``layout.activate()`` 是不够的：PNG 导出要等到下一次绘制才刷新，
    SVG 导出则直接读到旧变换，图像与色条会伸出绘图区。
    """
    pi = plot.getPlotItem()
    pi.getViewBox().updateMatrix()
    layout = pi.layout
    for row, col in ((5, 1), (2, 5)):
        if row >= layout.rowCount() or col >= layout.columnCount():
            continue
        cbar = layout.itemAt(row, col)
        if isinstance(cbar, pg.PlotItem):
            cbar.getViewBox().updateMatrix()


def _tick_label_overflows(plot: pg.PlotWidget) -> tuple[float, float, float, float]:
    """算出刻度数字探出图幅四边各多少像素（左、上、右、下）。"""
    pi = plot.getPlotItem()
    width, height = pi.size().width(), pi.size().height()
    over = [0.0, 0.0, 0.0, 0.0]
    picture = QtGui.QPicture()
    painter = QtGui.QPainter(picture)
    try:
        for side in ("left", "right", "top", "bottom"):
            try:
                axis = pi.getAxis(side)
                if not axis.isVisible() or not axis.style.get("showValues"):
                    continue
                specs = axis.generateDrawSpecs(painter)
                if not specs:
                    continue
                for rect, _flags, _text in specs[2]:
                    mapped = axis.mapRectToParent(rect)
                    over[0] = max(over[0], -mapped.left())
                    over[1] = max(over[1], -mapped.top())
                    over[2] = max(over[2], mapped.right() - width)
                    over[3] = max(over[3], mapped.bottom() - height)
            except Exception:                    # pragma: no cover
                continue
    finally:
        painter.end()
    return tuple(max(0.0, v) for v in over)


def _fit_tick_labels(plot: pg.PlotWidget,
                     options: ExportFigureOptions) -> None:
    """把探出图幅的刻度数字留在图内：扩大对应一侧的内部留白。

    **不移动刻度数字**（否则数字与刻度线对不上）。做法是把图幅外框不变、
    绘图区往里收一点，让原本落在图幅外的数字正好落进新增的留白里。
    整幅导出尺寸仍是用户设定的物理尺寸，只是绘图区略窄/略矮。
    """
    try:
        _show_offscreen(plot)
        left, top, right, bottom = _tick_label_overflows(plot)
        if max(left, top, right, bottom) <= 0.5:
            return
        pad = max(2.0, round(0.5 / 25.4 * options.dpi))
        lay = plot.getPlotItem().layout
        lm, tm, rm, bm = lay.getContentsMargins()
        lay.setContentsMargins(
            lm + (left + pad if left > 0.5 else 0.0),
            tm + (top + pad if top > 0.5 else 0.0),
            rm + (right + pad if right > 0.5 else 0.0),
            bm + (bottom + pad if bottom > 0.5 else 0.0))
        lay.activate()
        _refresh_plot_matrices(plot)
    except Exception:                            # pragma: no cover
        pass


def _figure_size(options: ExportFigureOptions, size) -> tuple[int, int]:
    if size is not None:
        return (max(1, int(size[0])), max(1, int(size[1])))
    return options.pixel_size()


def _figure_margin(options: ExportFigureOptions) -> int:
    """图幅四周的留白（约 2 mm）：期刊排版时图不会顶到版心边缘。"""
    return max(4, int(round(2.0 / 25.4 * options.dpi)))


def _apply_figure_margins(plot: pg.PlotWidget,
                          options: ExportFigureOptions) -> None:
    try:
        m = _figure_margin(options)
        plot.getPlotItem().layout.setContentsMargins(m, m, m, m)
    except Exception:                            # pragma: no cover
        pass


def _set_export_range(vb: "pg.ViewBox", x0: float, x1: float,
                      y0: float, y1: float) -> None:
    """把视野钉到数据范围上，并向两端各让一丝（约 1e-9 相对量）。

    pyqtgraph 从视图反算坐标时会引入 1e-17 量级的浮点误差：范围下限变成
    ``6.9e-17`` 而不是 0，刻度起点用 ``ceil`` 一取整就跳到了下一个刻度，
    于是“0”这个刻度整个消失。这里把范围向外扩一个肉眼不可见的量，
    保证 0 落在范围内部、刻度能正常生成。
    """
    ex = max(1e-9, abs(x1 - x0) * 1e-9)
    ey = max(1e-9, abs(y1 - y0) * 1e-9)
    vb.setLimits(xMin=x0 - ex, xMax=x1 + ex, yMin=y0 - ey, yMax=y1 + ey)
    vb.disableAutoRange()
    vb.setRange(rect=QtCore.QRectF(x0 - ex, y0 - ey,
                                   (x1 - x0) + 2 * ex, (y1 - y0) + 2 * ey),
                padding=0.0)


def build_slice_figure(img: np.ndarray, extent: tuple[float, float, float, float],
                       cmap: str, clim: tuple[float, float],
                       xlabel: str, ylabel: str, invert_y: bool = True,
                       colorbar_label: str = "Amplitude", size=None,
                       grid: bool = False,
                       options: ExportFigureOptions | None = None,
                       out_fmt: str = "png", title: str = "") -> pg.PlotWidget:
    """离屏构建一张剖面图（白底、物理坐标轴、可选色条）。

    ``title`` 由用户输入，留空就不画标题；剖面序号 / 目标道号只在设置面板里显示，
    不画进图里。
    """
    opt = options or ExportFigureOptions()
    px_w, px_h = _figure_size(opt, size)
    plot = _figure_plot(opt, px_w, px_h)
    if grid:
        plot.showGrid(x=True, y=True, alpha=0.22)
    vb = plot.getViewBox()
    vb.setDefaultPadding(0.01)
    vb.invertY(bool(invert_y))

    item = pg.ImageItem(axisOrder="row-major", autoDownsample=False)
    missing = (0, 0, 0, 0) if opt.transparent else (255, 255, 255, 255)
    item.setImage(render.to_rgba(img, cmap, clim, missing_color=missing),
                  autoLevels=False, levels=None)
    x0, x1, y0, y1 = (float(v) for v in extent)
    item.setRect(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
    plot.addItem(item)
    if title:
        plot.setTitle(title, **_figure_title_args(opt, out_fmt))
    _figure_axes(plot, xlabel, ylabel, opt, out_fmt,
                 x_span=x1 - x0, y_span=y1 - y0)

    if opt.colorbar:
        lo, hi = float(clim[0]), float(clim[1])
        bar_w = max(14, int(round(px_w * 0.022)))
        gap = _colorbar_gap(opt)
        try:
            cbar = pg.ColorBarItem(
                values=(lo, hi), colorMap=_pg_colormap(cmap),
                label=None, interactive=False, width=bar_w,
                orientation=("horizontal" if opt.colorbar_pos == "bottom"
                             else "vertical"))
            # 只把色条插到布局里，**不要** setImageItem：图像已是 RGBA。
            # 间距用"空列 / 空行"的固定尺寸实现（pyqtgraph 自己的插法）；
            # 否则关掉色标文字后色条会直接贴住图像。
            lay = plot.getPlotItem().layout
            if opt.colorbar_pos == "bottom":
                lay.addItem(cbar, 5, 1)          # 底部坐标轴下面两行
                lay.setRowFixedHeight(4, gap)
            else:
                lay.addItem(cbar, 2, 5)          # 右轴右侧
                lay.setColumnFixedWidth(4, gap)
            _style_colorbar(cbar, colorbar_label if opt.colorbar_label else "",
                            opt, out_fmt)
            if opt.colorbar_pos == "bottom":
                # 按色标自身的尺寸提示补足行高：14 pt 时 pyqtgraph 会把
                # 轴标题只按 0.8 倍高度计入，底部一截会伸出图片。
                hint_h = int(round(
                    cbar.sizeHint(QtCore.Qt.SizeHint.PreferredSize).height()))
                extra = int(round(opt.font_px() * 0.4)) + 8
                lay.setRowFixedHeight(5, max(bar_w + opt.font_px() + 12,
                                             hint_h + extra))
        except Exception:                        # pragma: no cover
            pass                                 # 色条失败不影响出图
    assert item.levels is None, "ImageItem 不应被写入 levels（否则导出会洗白）"

    _set_export_range(vb, x0, x1, y0, y1)
    # 先给刻度数字留足图内空间，再按（同样留白下的）无色标比例收窄绘图区，
    # 这样有色标 / 无色标两种出图的剖面比例一致。
    _fit_tick_labels(plot, opt)
    if opt.colorbar and opt.colorbar_pos == "bottom":
        _keep_bottom_colorbar_aspect(plot)
    return plot


def _add_figure_legend(plot, opt, out_fmt):
    legend = plot.addLegend(offset=None, brush=pg.mkBrush(255, 255, 255, 215),
                            pen=pg.mkPen("#BBBBBB"), labelTextColor=_FIG_INK,
                            labelTextSize=_figure_css_size(opt, out_fmt))
    pos = opt.legend_anchor
    inset = max(3, round(opt.font_px() * .32))
    legend.anchor(itemPos=pos, parentPos=pos, offset=tuple((1-2*v)*inset for v in pos))
    return legend


def build_wiggle_figure(img: np.ndarray, extent: tuple[float, float, float, float],
                        xlabel: str, ylabel: str, sets: list,
                        n_traces: int = 60, gain: float = 1.0,
                        invert_y: bool = True,
                        labels: list[str] | None = None,
                        size=None,
                        options: ExportFigureOptions | None = None,
                        out_fmt: str = "png", title: str = "") -> pg.PlotWidget:
    """离屏构建一张"只有 wiggle 曲线"的图（白纸、无网格、无密度图）。"""
    opt = options or ExportFigureOptions()
    px_w, px_h = _figure_size(opt, size)
    plot = _figure_plot(opt, px_w, px_h)
    vb = plot.getViewBox()
    vb.setDefaultPadding(0.01)
    vb.invertY(bool(invert_y))

    legend = _add_figure_legend(plot, opt, out_fmt) if opt.legend and len(sets) > 1 else None
    width = opt.line_width_px()          # 场景像素：SVG 的用户单位也是场景像素
    for i, (src_img, clim, scale, style_pair) in enumerate(sets):
        pen = line_pen(style_pair, width)
        for xs, ys in render.wiggle_curves(src_img, extent, clim, n_traces, gain, scale):
            plot.plot(xs, ys, pen=pen)
        if legend is not None:
            # 图例只登记一条代理线，而不是给几十条曲线各写一行
            name = labels[i] if labels and i < len(labels) else FIGURE_CODE_LABELS[i % len(FIGURE_CODE_LABELS)]
            legend.addItem(pg.PlotDataItem([], [], pen=line_pen(style_pair, width * 1.8)), escape(name))

    x0, x1, y0, y1 = (float(v) for v in extent)
    plot.addItem(pg.InfiniteLine(pos=0.0, angle=0, movable=False,
                                 pen=pg.mkPen("#999999",
                                              width=max(1.0, opt.line_width_px() * 0.6))),
                 ignoreBounds=True)
    if title:
        plot.setTitle(title, **_figure_title_args(opt, out_fmt))
    _figure_axes(plot, xlabel, ylabel, opt, out_fmt,
                 x_span=x1 - x0, y_span=y1 - y0)
    _set_export_range(vb, x0, x1, y0, y1)
    _fit_tick_labels(plot, opt)
    return plot


def _trace_bounds(entries: list, x_range: tuple[float, float] | None):
    """按（可选）时间窗口算出波形图的 x / y 范围，y 留 6% 余量。"""
    arrays = [(np.asarray(t, dtype=float), np.asarray(a, dtype=float))
              for t, a, *_ in entries]
    arrays = [(t, a) for t, a in arrays if t.size and a.size]
    if not arrays:
        return None
    t_min = min(float(t.min()) for t, _ in arrays)
    t_max = max(float(t.max()) for t, _ in arrays)
    lo, hi = t_min, t_max
    if x_range is not None:
        try:
            a, b = (float(v) for v in x_range)
            lo, hi = max(t_min, min(a, b)), min(t_max, max(a, b))
        except (TypeError, ValueError):          # pragma: no cover
            lo, hi = t_min, t_max
        if not (hi > lo):
            lo, hi = t_min, t_max
    vals = [a[(t >= lo) & (t <= hi) & np.isfinite(a)] for t, a in arrays]
    vals = [v for v in vals if v.size]
    if not vals:
        y0, y1 = -1.0, 1.0
    else:
        y0 = min(float(np.min(v)) for v in vals)
        y1 = max(float(np.max(v)) for v in vals)
    pad = (y1 - y0) * 0.06 or 1.0
    return lo, hi, y0 - pad, y1 + pad


def build_trace_figure(entries: list, xlabel: str = "Time T (s)",
                       ylabel: str = "Amplitude", size=None,
                       options: ExportFigureOptions | None = None,
                       out_fmt: str = "png", title: str = "",
                       x_range: tuple[float, float] | None = None) -> pg.PlotWidget:
    """离屏构建一张单道波形图；``x_range`` 选定只导出哪一段（秒）。"""
    opt = options or ExportFigureOptions()
    px_w, px_h = _figure_size(opt, size)
    plot = _figure_plot(opt, px_w, px_h)
    plot.getViewBox().setDefaultPadding(0.02)
    # 图例必须在画曲线**之前**建：pyqtgraph 的图例只登记之后通过 plot(name=…)
    # 加进来的条目，反过来建就会得到一个空白的图例框。
    if opt.legend and len(entries) > 1:
        _add_figure_legend(plot, opt, out_fmt)
    width = opt.line_width_px()          # 场景像素：SVG 的用户单位也是场景像素
    for t, amp, style_pair, name in entries:
        plot.plot(t, amp, pen=line_pen(style_pair, width), name=escape(name))
    plot.addItem(pg.InfiniteLine(pos=0.0, angle=0, movable=False,
                                 pen=pg.mkPen("#999999",
                                              width=max(1.0, opt.line_width_px() * 0.6))),
                 ignoreBounds=True)
    if title:
        plot.setTitle(title, **_figure_title_args(opt, out_fmt))
    bounds = _trace_bounds(entries, x_range)
    _figure_axes(plot, xlabel, ylabel, opt, out_fmt,
                 x_span=(bounds[1] - bounds[0]) if bounds else None,
                 y_span=(bounds[3] - bounds[2]) if bounds else None)

    if bounds is not None:
        _set_export_range(plot.getViewBox(), *bounds)
    else:
        plot.enableAutoRange()
    _fit_tick_labels(plot, opt)
    return plot


def _show_offscreen(plot: pg.PlotWidget) -> None:
    if plot.isVisible():
        return
    plot.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    plot.show()
    QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)


def _image_exporter(plot: pg.PlotWidget, options: ExportFigureOptions):
    from pyqtgraph.exporters import ImageExporter
    exporter = ImageExporter(plot.getPlotItem())
    params = exporter.parameters()
    params["antialias"] = True
    bg = _figure_background(options)
    if options.transparent:
        bg.setAlpha(0)
    params["background"] = bg
    px_w, px_h = options.pixel_size()
    params["width"] = px_w
    params["height"] = px_h
    return exporter


def render_figure_image(plot: pg.PlotWidget,
                        options: ExportFigureOptions | None = None) -> QtGui.QImage:
    """把图渲染成 QImage（预览用，不落盘）。"""
    opt = options or ExportFigureOptions()
    _show_offscreen(plot)
    return _image_exporter(plot, opt).export(toBytes=True)


# ------------------------------------------------------------ SVG 兼容垫片
# Qt 6.10+ 的 QSvgGenerator 把路径写成 ``M 10 20 L 30 40``、矩阵写成
# ``matrix(1 0 0 1 0 0)``（SVG 标准允许的空格分隔）；pyqtgraph 0.14 的
# SVGExporter.correctCoordinates 却硬按 ``x,y`` / ``a,b,c,d,e,f`` 的逗号格式解析，
# 于是 ``x,y = c.split(',')`` 抛 ValueError，SVG 导出直接失败（CI 上 PySide6 6.12
# 首次暴露）。这里在 correctCoordinates 之前把 DOM 属性归一化成它认识的格式 —— 只改
# 属性字符串，不改绘制逻辑；旧版 Qt 的输出归一化后逐字节不变（幂等），两条路都保住。

_SVG_TOKEN = re.compile(r"[A-Za-z]|[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")


def _svg_pairs(text: str) -> str | None:
    """把坐标序列归一成 ``x,y x,y``；遇到无法安全改写的指令返回 ``None``。"""
    tokens = _SVG_TOKEN.findall(text)
    if not tokens:
        return None
    out: list[str] = []
    cmd = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            if tok in "Zz":
                # 闭合指令 pyqtgraph 解析不了：改成「连回起点」的显式线段
                if not out:
                    return None
                first = [t for t in _SVG_TOKEN.findall(out[0])
                         if not t.isalpha()]
                if len(first) < 2:
                    return None
                out.append(f"L{first[0]},{first[1]}")
                cmd = ""
                i += 1
                continue
            # H / V（单参数）、A（弧线）等无法两两配对，保持原文不动
            if cmd or tok not in "MLCQSTmlcqst":
                return None
            cmd = tok
            i += 1
            continue
        if i + 1 >= len(tokens) or tokens[i + 1][0].isalpha():
            return None
        out.append(f"{cmd}{tok},{tokens[i + 1]}")
        cmd = ""
        i += 2
    return " ".join(out)


def _svg_matrix(text: str) -> str | None:
    """``matrix(1 0 0 1 0 0)`` → ``matrix(1,0,0,1,0,0)``；已是逗号格式返回 None。"""
    m = re.fullmatch(r"\s*matrix\(([^()]*)\)\s*", text)
    if m is None or "," in m.group(1):
        return None
    vals = m.group(1).split()
    if len(vals) != 6:
        return None
    return f"matrix({','.join(vals)})"


def _normalize_svg_dom(node) -> None:
    """递归把 Qt 6.10+ 的空格分隔 SVG 属性改成 pyqtgraph 0.14 认识的逗号格式。"""
    try:
        elements = ([node] if hasattr(node, "getAttribute") else []) + \
                   list(node.getElementsByTagName("*"))
    except Exception:
        return
    for el in elements:
        if not hasattr(el, "getAttribute"):
            continue
        matrix = el.getAttribute("transform")
        if matrix:
            fixed = _svg_matrix(matrix)
            if fixed is not None and fixed != matrix:
                el.setAttribute("transform", fixed)
        tag = getattr(el, "tagName", "")
        attr = "d" if tag == "path" else ("points" if tag == "polyline" else "")
        if not attr:
            continue
        text = el.getAttribute(attr)
        if not text:
            continue
        fixed = _svg_pairs(text)
        if fixed is not None and fixed != text:
            el.setAttribute(attr, fixed)


def _patch_svg_exporter_for_qt6() -> None:
    """给 pyqtgraph 的 SVG 导出装一次兼容垫片（重复调用无副作用）。"""
    # pyqtgraph.exporters 的 __init__ 里 ``SVGExporter`` 是**类**，会把同名子模块
    # 盖掉；``import ... as`` 拿到的是类而不是模块，必须走 importlib。
    import importlib
    svgmod = importlib.import_module("pyqtgraph.exporters.SVGExporter")

    if getattr(svgmod, "_seisview_svg_patch", False):
        return
    original = svgmod.correctCoordinates

    def patched(node, *args, **kwargs):
        _normalize_svg_dom(node)
        return original(node, *args, **kwargs)

    svgmod.correctCoordinates = patched
    svgmod._seisview_svg_patch = True


def export_figure(plot: pg.PlotWidget, path: str, fmt: str,
                  options: ExportFigureOptions | None = None) -> str:
    """把构建好的图写出 PNG / SVG（物理尺寸、DPI、透明背景、字体已生效）。"""
    opt = options or ExportFigureOptions()
    _show_offscreen(plot)
    out = str(path)
    fmt = str(fmt).lower()
    if fmt == "svg":
        _patch_svg_exporter_for_qt6()
        from pyqtgraph.exporters import SVGExporter
        exporter = SVGExporter(plot.getPlotItem())
        params = exporter.parameters()
        px_w, px_h = opt.pixel_size()
        params["width"] = px_w
        params["height"] = px_h
        bg = _figure_background(opt)
        if opt.transparent:
            bg.setAlpha(0)
        params["background"] = bg
        xml = exporter.export(toBytes=True).decode("utf-8")
        # pyqtgraph 的 SVG 根节点通常只有 viewBox，没有 width/height；
        # 补上物理毫米尺寸，再交给排版软件时才是 1:1 的实际大小。
        match = re.search(r"<svg\b[^>]*>", xml)
        if match is not None:
            tag = match.group(0)
            tag = re.sub(r'\swidth="[^"]*"', "", tag)
            tag = re.sub(r'\sheight="[^"]*"', "", tag)
            tag = (tag[:-1]
                   + f' width="{opt.width_mm:g}mm"'
                   + f' height="{opt.height_mm:g}mm">')
            xml = xml[:match.start()] + tag + xml[match.end():]
        Path(out).write_text(xml, "utf-8")
    elif fmt == "png":
        image = _image_exporter(plot, opt).export(toBytes=True)
        dots = max(1, round(opt.dpi / 0.0254))
        image.setDotsPerMeterX(dots)
        image.setDotsPerMeterY(dots)
        if not image.save(out, "PNG"):
            raise RuntimeError(f"写不出 PNG：{out}")
    else:
        raise RuntimeError(f"不支持的图片格式：{fmt}")
    if not Path(out).exists() or Path(out).stat().st_size == 0:
        raise RuntimeError(f"图片没有成功写出：{out}")
    return out
