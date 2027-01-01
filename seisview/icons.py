"""界面里的小图标：全部用 QPainter 现画。

为什么不用图片资源
------------------
图标要跟着状态换色换形（面板在 / 已收起、分组图标要跟识别色走），
代码绘制像随手调画笔一样方便，也不用维护一堆分辨率的位图文件。
这与 ``view2d.line_swatch_pixmap`` 是同一套思路，风格天然统一。

坐标系
------
所有图形按 18×18 的设计框绘制，再按请求的像素尺寸等比缩放 ——
所以线宽、圆角在不同尺寸下比例一致，不会"小图标线太粗"。

图标分工（避免用户混用）
------------------------
* ``dock``   —— 面板级：方框 + 一侧实心竖条。竖条在哪侧 = 面板停在哪侧；
                展开是宽条、收起只剩一条细线（正好映射真实的"细轨"）。
* ``group``  —— 分组级：方框 + 类型图形，只出现在左栏每个设置分组上。
* ``kind``   —— 面板类型级：给右侧悬浮胶囊用，三种面板各有识别色。
* ``collapse_all`` / ``grab`` —— 批量折叠、拖动抓手。
"""

from __future__ import annotations

import math

from PySide6 import QtCore, QtGui

from . import style

DESIGN = 18.0            # 设计框边长（所有绘制都用这套坐标）
_DPR = 2.0               # 统一 2 倍渲染再交给 Qt 缩放，1x 屏上也是清晰的

# 左栏分组的图标名，与 main_window 里的分组键一一对应
GROUP_ICONS = ("data", "cut", "density", "wave", "compare")
# 右侧胶囊的三种面板图标（按维度 1 → 2 → 3 排）
KIND_ICONS = ("trace", "slice", "side3d")

_BAND_W = 4.0            # 展开态竖条宽度
_BAND_THIN = 1.5         # 收起态细轨宽度


def _begin(size: int) -> tuple[QtGui.QPixmap, QtGui.QPainter]:
    px = max(2, int(round(size * _DPR)))
    # 注意：**先画、后标 devicePixelRatio**。QPainter 在已经标了 dpr 的 pixmap 上
    # 会自己再乘一次 dpr，若我们再乘一遍就是双重缩放 —— 早先的图标只画出左上角
    # 那一小块就是这个原因。画完再标，行为就是确定的。
    pm = QtGui.QPixmap(px, px)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    p.scale(px / DESIGN, px / DESIGN)
    return pm, p


def _end(p: QtGui.QPainter, pm: QtGui.QPixmap) -> QtGui.QPixmap:
    p.end()
    pm.setDevicePixelRatio(_DPR)
    return pm


def _col(color, alpha: float = 1.0) -> QtGui.QColor:
    c = QtGui.QColor(color)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def _pen(color, width: float = 1.4) -> QtGui.QPen:
    pen = QtGui.QPen(QtGui.QColor(color))
    pen.setWidthF(width)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    return pen


def _poly(*pts: tuple[float, float]) -> QtGui.QPolygonF:
    return QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in pts])


def _frame(p: QtGui.QPainter, pen: QtGui.QPen) -> None:
    """所有图标共用的"方框"底：圆角矩形，只描边不填充。"""
    p.setPen(pen)
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QtCore.QRectF(1.6, 2.6, 14.8, 12.8), 3.0, 3.0)


def _band_rect(side: str, width: float) -> QtCore.QRectF:
    """竖条的位置：贴着方框的那一侧内缘。"""
    x = 3.2 if side != "right" else 16.4 - 1.6 - width
    return QtCore.QRectF(x, 5.0, width, 8.0)


# ============================================================== 面板级：停靠
def dock(size: int = 18, ink=None, band=None,
         expanded: bool = True, side: str = "left") -> QtGui.QPixmap:
    """面板显隐用的"停靠"图标：方框 + 一侧竖条。

    ``expanded=True`` 竖条是宽的实心条（面板开着）；``False`` 只剩一条细轨。
    ``side`` 指明面板停靠在哪一侧，竖条就画在哪一侧 —— 与真实的收起方向一致。
    """
    # 颜色默认值一律写 None、进函数再取 style.*：写成 ``ink=style.TEXT_DIM``
    # 会在**定义时**就把当时的颜色固化住，换主题后默认色不会跟着变。
    ink = style.TEXT_DIM if ink is None else ink
    band = style.ACCENT if band is None else band
    pm, p = _begin(size)
    _frame(p, _pen(_col(ink, 1.0 if expanded else 0.6), 1.4))
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    if expanded:
        p.setBrush(QtGui.QColor(band))
        p.drawRoundedRect(_band_rect(side, _BAND_W), 1.1, 1.1)
    else:
        p.setBrush(_col(band, 0.5))
        p.drawRoundedRect(_band_rect(side, _BAND_THIN), 0.7, 0.7)
    return _end(p, pm)


# ============================================================== 分组级：图标
def group(name: str, size: int = 16, ink=None) -> QtGui.QPixmap:
    """左栏每个设置分组标题行上的小图标。"""
    ink = style.TEXT_DIM if ink is None else ink
    pm, p = _begin(size)
    _frame(p, _pen(ink, 1.4))
    mark = _pen(ink, 1.2)
    p.setPen(mark)
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)

    if name == "data":                      # 表格：三条横纹
        p.drawLine(QtCore.QPointF(4.4, 6.6), QtCore.QPointF(13.6, 6.6))
        p.drawLine(QtCore.QPointF(4.4, 9.0), QtCore.QPointF(13.6, 9.0))
        p.drawLine(QtCore.QPointF(4.4, 11.4), QtCore.QPointF(9.8, 11.4))
    elif name == "cut":                     # 剖切：一道切线 + 播放三角
        p.drawLine(QtCore.QPointF(9.0, 3.6), QtCore.QPointF(9.0, 14.4))
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(ink))
        p.drawPolygon(_poly((11.6, 6.8), (14.2, 9.0), (11.6, 11.2)))
    elif name == "density":                 # 密度图：高度递增的四条竖纹
        p.setPen(_pen(ink, 1.8))
        for x, top in ((4.8, 6.6), (7.4, 7.8), (10.0, 9.0), (12.6, 10.2)):
            p.drawLine(QtCore.QPointF(x, 12.2), QtCore.QPointF(x, top))
    elif name == "wave":                    # 波形：一条尖峰折线
        p.drawPolyline(_poly((4.4, 9.0), (6.4, 9.0), (7.4, 5.6), (8.4, 12.6),
                             (9.4, 7.4), (10.8, 9.0), (13.4, 9.0)))
    elif name == "compare":                 # 对比：两块不等高的数据块
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(_col(ink, 0.85))
        p.drawRoundedRect(QtCore.QRectF(4.4, 6.4, 3.6, 6.4), 1.1, 1.1)
        p.setBrush(_col(ink, 0.45))
        p.drawRoundedRect(QtCore.QRectF(9.6, 8.2, 3.6, 4.6), 1.1, 1.1)
    else:                                   # 兜底：画个点，别给出空白图标
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(_col(ink, 0.7))
        p.drawEllipse(QtCore.QPointF(9.0, 9.0), 2.2, 2.2)
    return _end(p, pm)


# ============================================================== 面板类型图标
def kind(name: str, size: int = 22, ink=None, band=None,
         on: bool = True, *, disabled: bool = False) -> QtGui.QPixmap:
    """右侧悬浮胶囊上的面板图标：左侧停靠条（亮 = 打开，细线 = 已收起）+ 类型图形。"""
    ink = style.TEXT_DIM if ink is None else ink
    band = style.ACCENT if band is None else band
    pm, p = _begin(size)
    mark = _col(ink, .48) if disabled else ink
    _frame(p, _pen(mark, 1.4))
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    if on:
        p.setBrush(QtGui.QColor(band))
        p.drawRoundedRect(_band_rect("left", _BAND_W), 1.1, 1.1)
    else:
        p.setBrush(mark if disabled else _col(band, .72))
        p.drawRoundedRect(_band_rect("left", _BAND_THIN), 0.7, 0.7)

    p.setPen(_pen(mark, 1.2))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    if name == "trace":                     # 1 维：一条道
        p.drawPolyline(_poly((7.6, 9.0), (9.0, 9.0), (9.8, 6.4), (10.6, 11.6),
                             (11.4, 7.6), (12.6, 9.0), (15.2, 9.0)))
    elif name == "slice":                   # 2 维：两条同相轴
        path = QtGui.QPainterPath()
        path.moveTo(7.6, 7.2)
        path.quadTo(10.8, 5.6, 15.4, 8.0)
        path.moveTo(7.6, 11.2)
        path.quadTo(10.8, 9.6, 15.4, 12.0)
        p.drawPath(path)
    elif name == "side3d":                  # 3 维：线框立方体
        p.drawRect(QtCore.QRectF(8.6, 8.2, 4.6, 5.2))
        p.drawRect(QtCore.QRectF(10.2, 6.8, 4.6, 5.2))
        p.drawLine(QtCore.QPointF(8.6, 8.2), QtCore.QPointF(10.2, 6.8))
        p.drawLine(QtCore.QPointF(13.2, 8.2), QtCore.QPointF(14.8, 6.8))
        p.drawLine(QtCore.QPointF(13.2, 13.4), QtCore.QPointF(14.8, 12.0))
        p.drawLine(QtCore.QPointF(8.6, 13.4), QtCore.QPointF(10.2, 12.0))
    else:
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(_col(mark, 0.7))
        p.drawEllipse(QtCore.QPointF(11.5, 9.0), 2.2, 2.2)
    return _end(p, pm)


# ============================================================== 批量折叠 / 抓手
def collapse_all(size: int = 18, ink=None) -> QtGui.QPixmap:
    """左栏轨道底部的"全部折叠 / 全部展开"：一对对向小箭头。"""
    ink = style.TEXT_DIM if ink is None else ink
    pm, p = _begin(size)
    p.setPen(_pen(ink, 1.4))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    p.drawPolyline(_poly((5.0, 6.4), (9.0, 2.6), (13.0, 6.4)))
    p.drawPolyline(_poly((5.0, 11.6), (9.0, 15.4), (13.0, 11.6)))
    return _end(p, pm)


def chevron(size: int = 12, ink=None, down: bool = True, *, rotation=0.) -> QtGui.QPixmap:
    """分组折叠用的**细线条箭头**：展开指向下、收起指向右。

    刻意与"面板级"的停靠图标长得完全不一样（细线条 vs 方框+实心条），
    这样"收掉一个分组"和"收掉整块面板"不会再被混为一谈。
    """
    ink = style.TEXT_MUTE if ink is None else ink
    pm, p = _begin(size)
    if rotation:
        p.translate(9., 9.)
        p.rotate(rotation)
        p.translate(-9., -9.)
    p.setPen(_pen(ink, 1.6))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    if down:
        p.drawPolyline(_poly((4.0, 6.6), (9.0, 11.6), (14.0, 6.6)))
    else:
        p.drawPolyline(_poly((6.6, 4.0), (11.6, 9.0), (6.6, 14.0)))
    return _end(p, pm)


def expand(size: int = 16, ink=None, restore: bool = False) -> QtGui.QPixmap:
    """大图编辑与还原。"""
    ink = style.TEXT_DIM if ink is None else ink
    pm, p = _begin(size)
    p.setPen(_pen(ink, 1.6))
    c = DESIGN / 2.0                      # 9：设计框正中
    outer = 2.8                           # 角括号离外沿的距离
    inner = 2.6                           # 还原态的角离中线的距离
    arm = 4.6
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        if restore:
            x, y = c + sx * inner, c + sy * inner
            ex, ey = x + sx * arm, y + sy * arm          # 臂朝外
        else:
            x = outer if sx < 0 else DESIGN - outer
            y = outer if sy < 0 else DESIGN - outer
            ex, ey = x - sx * arm, y - sy * arm          # 臂朝内
        p.drawLine(QtCore.QPointF(x, y), QtCore.QPointF(ex, y))
        p.drawLine(QtCore.QPointF(x, y), QtCore.QPointF(x, ey))
    return _end(p, pm)


def gear(size: int = 18, ink=None) -> QtGui.QPixmap:
    """齿轮：窗口设置的总入口（管哪些设置出现在侧边栏、外观等）。

    "齿轮 = 设置"是通用语言，不需要额外说明；它和旁边那些"跳到某一组"的图标
    在职责上完全不同，所以造型也刻意区分开。
    """
    ink = style.TEXT_DIM if ink is None else ink
    pm, p = _begin(size)
    p.setPen(_pen(ink, 1.3))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    cx, cy, r_out, r_in = DESIGN / 2, DESIGN / 2, DESIGN * 0.36, DESIGN * 0.18
    for i in range(8):                                   # 8 颗齿
        ang = i * math.pi / 4.0
        p.drawLine(QtCore.QPointF(cx + math.cos(ang) * r_out,
                                  cy + math.sin(ang) * r_out),
                   QtCore.QPointF(cx + math.cos(ang) * (r_out + DESIGN * 0.10),
                                  cy + math.sin(ang) * (r_out + DESIGN * 0.10)))
    p.drawEllipse(QtCore.QPointF(cx, cy), r_out * 0.86, r_out * 0.86)
    p.drawEllipse(QtCore.QPointF(cx, cy), r_in, r_in)
    return _end(p, pm)


def tool(key: str, size: int, ink) -> QtGui.QPixmap:
    """Compact glyphs for the finder. Coordinates use the common 18 px grid."""
    if key in ("settings", "focus", "reset"):
        return {"settings": gear, "focus": expand, "reset": reset_view}[key](size, ink)
    if key in ("volume", "trace"):
        return kind("side3d" if key == "volume" else key, size, ink, ink)
    pm, p = _begin(size)
    p.setPen(_pen(ink, 1.35))
    point, rect = QtCore.QPointF, QtCore.QRectF

    def stroke(*points):
        p.drawPolyline(_poly(*points))

    if key == "open":
        stroke((2, 14), (2, 3.5), (7, 3.5), (9, 5.5), (15, 5.5), (15, 7))
        p.drawPolygon(_poly((2, 14.5), (4.5, 8.5), (16.5, 8.5), (14, 14.5)))
    elif key in ("demo", "demo_pair", "demo_delay", "attribute_pair", "correlation"):
        pair = key != "demo"
        for row in range(1 + int(pair)):
            y, h = (5.5 + row*7, 2.7) if pair else (9., 5.5)
            shift = 2*row-1 if key in ("demo_delay", "correlation") else 0
            stroke((2, y), (5+shift, y), (7+shift, y-h), (9+shift, y+h),
                   (11+shift, y-h*.6), (13+shift, y), (16, y))
            p.setPen(_pen(_col(ink, .6)))
    elif key in ("project", "analysis"):
        _frame(p, _pen(ink, 1.3))
        stroke((4, 12), (7, 8), (10, 10), (14, 5.5))
    elif key == "export":
        stroke((2, 11), (2, 15), (16, 15), (16, 11))
        stroke((9, 12), (9, 2))
        stroke((5, 6), (9, 2), (13, 6))
    elif key == "grid":
        for x in (2, 10.5):
            for y in (2, 10.5):
                p.drawRoundedRect(rect(x, y, 5.5, 5.5), 1, 1)
    elif key == "rename":
        p.drawPolygon(_poly((3, 11), (12, 2), (16, 6), (7, 15), (2, 16)))
        stroke((10, 4), (14, 8))
    elif key == "shearlet":
        for x, y in ((14, 2), (16, 8), (16, 14)):
            p.drawLine(point(2, 15), point(x, y))
        p.setPen(_pen(_col(ink, .7)))
        stroke((8, 3), (11.6, 6), (13, 9.5), (13, 15))
    elif key == "migration":
        p.drawLine(point(2, 3), point(16, 3))
        stroke((2, 6), (9, 14), (16, 6))
        p.setBrush(QtGui.QColor(ink))
        p.drawEllipse(point(9, 14), 1.6, 1.6)
        p.setPen(_pen(_col(ink, .65)))
        p.drawLine(point(9, 6), point(9, 10))
    elif key == "velocity":
        stroke((5, 2), (5, 5), (10, 9), (13, 13), (13, 16))
        p.setBrush(QtGui.QColor(ink))
        for x, y in ((5, 5), (10, 9), (13, 13)):
            p.drawEllipse(point(x, y), 1.4, 1.4)
    elif key in ("linear", "parabolic", "hyperbolic", "radon_pair"):
        for offset in (0., 4.5):
            path = QtGui.QPainterPath(point(2, 11+offset))
            if key == "linear":
                path.lineTo(16, 2+offset)
            elif key == "parabolic":
                path.quadTo(9, -5+offset, 16, 11+offset)
            else:
                path.cubicTo(9, .25+offset, 9, .25+offset, 16, 11+offset)
            p.drawPath(path)
            p.setPen(_pen(_col(ink, .65)))
    elif key == "measure":
        for n in (4, 14):
            p.drawEllipse(point(n, 18-n), 2, 2)
        stroke((5.5, 12.5), (12.5, 5.5))
    elif key == "region":
        _frame(p, _pen(ink, 1.25))
        for x, top in ((5, 10), (9, 6), (13, 8)):
            stroke((x, top), (x, 12))
    elif key == "phase":
        p.drawEllipse(point(9, 9), 6.75, 6.75)
        stroke((13.5, 4.5), (9, 9), (16, 9))
    elif key in ("envelope", "cwt", "frequency", "autocorr"):
        def height(x):
            return 5.8*math.exp(-(x/4.8)**2)

        if key == "envelope":
            for sign in (-1, 1):
                stroke(*[(9+x, 9+sign*height(x)) for x in range(-7, 8)])
        else:
            wave = [(9+x, 9+(height(x) if key != "frequency" else 4.5)
                     * math.cos(1.42*x + (.08*x*x if key == "frequency" else 0)))
                    for x in (i/4 for i in range(-28, 29))]
            stroke(*wave)
    elif key == "fk":
        stroke((2, 3), (9, 15), (16, 3))
        stroke((9, 2), (9, 15))
    elif key in ("stft", "fx", "bands"):
        for x, y in ((2, 10), (6, 7), (10, 3), (14, 5)):
            p.setPen(_pen(_col(ink, .5), 2))
            stroke((x, 3), (x, 15))
            p.setPen(_pen(ink, 2))
            stroke((x, y), (x, y+4))
    elif key in ("spectral", "amplitude", "snr", "psnr"):
        for x, y in ((2, 11), (5.5, 7), (9, 2.5), (12.5, 5.5), (16, 9)):
            stroke((x, y), (x, 15))
    elif key in ("difference", "ssim", "pearson"):
        for x in (6, 12):
            p.drawEllipse(point(x, 9), 4.75, 4.75)
    else:
        stroke((2, 2), (2, 15), (16, 15))
        stroke((5, 11), (8, 7), (11, 9), (16, 3))
    return _end(p, pm)


def four_layout(single_row: bool) -> QtGui.QPixmap:
    """Current arrangement of the four sections in the workspace capsule."""
    pm, p = _begin(18)
    _frame(p, _pen(style.TEXT_DIM, 1.35))
    p.setPen(_pen(style.ACCENT, 1.25))
    for x in ((5.3, 9., 12.7) if single_row else (9.,)):
        p.drawLine(QtCore.QPointF(x, 3.3), QtCore.QPointF(x, 14.7))
    if not single_row:
        p.drawLine(QtCore.QPointF(2.3, 9.), QtCore.QPointF(15.7, 9.))
    return _end(p, pm)


def split_layout(size: int = 18, ink=None, on: bool = False) -> QtGui.QPixmap:
    """工作区胶囊上那颗「分屏」：一个方框被竖线一分为二。

    ``on`` 时右半边填成强调色 —— 一眼看出"现在是分屏"，而不是靠记住按钮状态。
    """
    ink = style.TEXT_DIM if ink is None else ink
    band = style.ACCENT if ink is None else ink
    pm, p = _begin(size)
    _frame(p, _pen(ink if on else _col(ink, 0.8), 1.4))
    if on:
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(_col(band, 0.55))
        p.drawRect(QtCore.QRectF(9.6, 3.4, 6.2, 11.2))
    p.setPen(_pen(ink, 1.3))
    p.drawLine(QtCore.QPointF(9.0, 3.4), QtCore.QPointF(9.0, 14.6))
    return _end(p, pm)


def reset_view(size: int = 18, ink=None, angle: float = 70.0) -> QtGui.QPixmap:
    """「复位」：一圈带箭头的回转弧。挂在三维标题行右侧与工作区胶囊的刷新键。

    ``angle`` 是弧的**起点角**（度，逆时针，箭头跟着走）。刷新键把它从 70° 连续
    转到 430°，画面上就是"绕一圈回到原位" —— 不必另做一套旋转素材。
    """
    ink = style.TEXT_DIM if ink is None else ink
    pm, p = _begin(size)
    p.setPen(_pen(ink, 1.5))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    p.drawArc(QtCore.QRectF(4.0, 4.0, 10.0, 10.0),
              int(angle * 16), int(250 * 16))
    a = math.radians(angle)                  # 箭头放在弧的起点
    cx = 9.0 + math.cos(a) * 5.0
    cy = 9.0 - math.sin(a) * 5.0
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(ink))
    # Keep the arrowhead tangent to the arc at every point of the sweep.
    p.translate(cx, cy)
    p.rotate(90.0 - angle)
    p.drawPolygon(_poly((2.5, 0), (-1.3, -2.3), (-1.3, 2.3)))
    return _end(p, pm)


def swap(size: int = 14, ink=None) -> QtGui.QPixmap:
    """摆法缩略图角上的「换谁当大的」：一对反向箭头。"""
    ink = style.TEXT_DIM if ink is None else ink
    pm, p = _begin(size)
    p.setPen(_pen(ink, 1.4))
    p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    p.drawLine(QtCore.QPointF(3.2, 6.4), QtCore.QPointF(14.8, 6.4))
    p.drawLine(QtCore.QPointF(14.8, 11.6), QtCore.QPointF(3.2, 11.6))
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(ink))
    p.drawPolygon(_poly((13.2, 3.9), (13.2, 8.9), (16.2, 6.4)))
    p.drawPolygon(_poly((4.8, 9.1), (4.8, 14.1), (1.8, 11.6)))
    return _end(p, pm)


def close(size: int = 14, ink=None) -> QtGui.QPixmap:
    """A consistent close glyph at all font sizes and Windows scale factors."""
    pm, painter = _begin(size)
    painter.setPen(_pen(ink or style.TEXT_DIM, 1.7))
    painter.drawLine(QtCore.QLineF(4.5, 4.5, 13.5, 13.5))
    painter.drawLine(QtCore.QLineF(4.5, 13.5, 13.5, 4.5))
    return _end(painter, pm)


def transport(action: str, size: int = 16) -> QtGui.QPixmap:
    """Play, pause and adjacent-slice symbols share a fixed logical box."""
    pm, painter = _begin(size)
    if action in ("prev", "next"):
        painter.setPen(_pen(style.TEXT_DIM, 2.))
        x, tip = (11., 6.) if action == "prev" else (7., 12.)
        painter.drawPolyline(_poly((x, 4.), (tip, 9.), (x, 14.)))
    else:
        painter.setBrush(QtGui.QColor(style.PLAY_TEXT))
        painter.setPen(QtCore.Qt.NoPen)
        if action == "play":
            painter.drawPolygon(_poly((4.5, 2.), (16., 9.), (4.5, 16.)))
        else:
            for x in (3.5, 10.5):
                painter.drawRoundedRect(QtCore.QRectF(x, 2., 4., 14.), 1., 1.)
    return _end(painter, pm)


def grab(size: int = 14, ink=None) -> QtGui.QPixmap:
    """面板标题栏最左侧的 6 点抓手：唯一的一个"这里能拖"提示。

    不用文字 tooltip / 状态栏提示 —— 抓手本身就是可拖动控件的通用语言，
    鼠标移上去还会变成握手光标（由控件自己设）。
    """
    ink = style.TEXT_DIM if ink is None else ink
    pm, p = _begin(size)
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(ink))
    for x in (6.7, 11.3):
        for y in (6.0, 9.0, 12.0):
            p.drawEllipse(QtCore.QPointF(x, y), 1.25, 1.25)
    return _end(p, pm)
