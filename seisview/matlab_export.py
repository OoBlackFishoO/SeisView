"""把论文用图导出成 **MATLAB 脚本**（``.m`` + 同名 ``.mat``）。

为什么不是直接写 ``.fig``
--------------------------
``.fig`` 本质是一个 MAT 文件，里面塞着 ``hgS_070000`` 那棵**未公开**的图形对象树；
属性名随 MATLAB 版本变（HG1 / HG2 就不同），写错了 MATLAB 只会沉默地打开一张空白图，
而且没有 MATLAB 就无法回归测试。反过来，脚本是纯文本：可读、可改、能进版本管理，
拿到任何版本的 MATLAB 都能跑；末尾留一行 ``savefig``，跑一次就得到**原生 .fig**
（由 MATLAB 自己写，格式必然合法）。

生成的东西
----------
* ``xxx.m``   —— 直接运行即可重建这张图，之后按普通 figure 继续编辑；
* ``xxx_data.mat`` —— 数据、坐标与色带 LUT（``colormap`` 用它，颜色与 PNG 完全一致）。

这个模块只做**文本与数组**，不碰 Qt，可单独测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .figure_options import ExportFigureOptions

# 线型 → MATLAB LineStyle
_DASH_TO_MATLAB = {"solid": "-", "dash": "--", "dot": ":", "dashdot": "-."}


# ------------------------------------------------------------------ 小工具
def _num(value: float) -> str:
    """放进脚本里的数字：去掉多余尾零，保留到 10 位有效数字。"""
    return f"{float(value):.10g}"


def _mat_str(text: str) -> str:
    """MATLAB 单引号字符串（内部单引号要成对转义）。"""
    return "'" + str(text).replace("'", "''") + "'"


def _rgb(color: str) -> str:
    """``#RRGGBB`` → MATLAB 的 ``[r g b]``（0–1）。"""
    c = color.lstrip("#")
    if len(c) != 6:
        return "[0 0 0]"
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return f"[{r:.4f} {g:.4f} {b:.4f}]"


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(text))


def _font_name(options: ExportFigureOptions, *texts: str) -> str:
    """中文字形在 Arial / Times 里不一定有，中文图注要换成中文字体。

    不换的话 MATLAB 会把中文画成一排方块 —— 这是导出脚本最容易被忽略的坑。
    """
    if any(_has_cjk(t) for t in texts):
        return "Microsoft YaHei"
    return options.font_family


def _linestyle(dash: str) -> str:
    return _DASH_TO_MATLAB.get(str(dash), "-")


# ------------------------------------------------------------------ 规格
@dataclass
class MatlabSpec:
    """一张图在 MATLAB 里重建所需的全部信息（尺寸、样式、数据）。"""

    kind: str                                   # slice / wiggle / trace
    options: ExportFigureOptions = field(default_factory=ExportFigureOptions)
    xlabel: str = ""
    ylabel: str = ""
    title: str = ""
    # 剖面
    x: np.ndarray | None = None                 # 横轴坐标（道 / 距离）
    y: np.ndarray | None = None                 # 纵轴坐标（时间 / 炮点）
    data: np.ndarray | None = None              # (行=纵轴, 列=横轴)
    cmap: np.ndarray | None = None              # (n, 3)，0–1
    clim: tuple[float, float] | None = None
    colorbar_label: str = ""
    # wiggle：多条折线（每条长度一致）
    curves: list = field(default_factory=list)  # [(X, Y, color_hex, dash), ...]
    legend_items: list = field(default_factory=list)   # [(color_hex, dash, name), ...]
    # 波形
    t: np.ndarray | None = None
    amps: np.ndarray | None = None              # (采样点, 曲线数)
    trace_styles: list = field(default_factory=list)   # [(color_hex, dash, name), ...]
    t_range: tuple[float, float] | None = None

    def texts(self) -> tuple[str, ...]:
        """脚本里会真正画出来的文字（用来决定要不要换成中文字体）。"""
        parts = [self.xlabel, self.ylabel, self.title]
        # 色标标题没开就不算：否则一个根本不显示的色标名也会把字体换掉
        if self.options.colorbar and self.options.colorbar_label:
            parts.append(self.colorbar_label)
        parts += [name for _c, _d, name in self.legend_items]
        parts += [name for _c, _d, name in self.trace_styles]
        return tuple(parts)


# ------------------------------------------------------------------ 生成脚本
def script_text(spec: MatlabSpec, mat_name: str) -> str:
    """生成 .m 脚本文本。"""
    opt = spec.options
    font = _font_name(opt, *spec.texts())
    width_cm = opt.width_mm / 10.0
    height_cm = opt.height_mm / 10.0
    tick_dir = "in" if opt.ticks_inside else "out"
    line_width = max(0.1, float(opt.line_width_pt))

    lines: list[str] = []
    add = lines.append

    add("%% SeisView 导出的 MATLAB 脚本")
    add(f"% 数据在同目录的 {mat_name} 里；直接运行本脚本即可重建这张图，")
    add("% 之后可以像普通 figure 一样继续编辑（字体、坐标轴、加箭头、拼版...）。")
    add("% 需要 .fig 文件时，把最后一行 savefig 的注释去掉再跑一次。")
    add("")
    add("clear; close all;")
    add("")
    add(f"S = load({_mat_str(mat_name)});")
    add("")
    add(f"FONT = {_mat_str(font)};")
    add(f"FS   = {_num(opt.font_pt)};")
    add(f"LW   = {_num(line_width)};")
    add("")
    add(f"fig = figure('Units','centimeters', ...")
    add(f"             'Position',[2 2 {_num(width_cm)} {_num(height_cm)}], ...")
    add(f"             'Color','w'" + (f", 'Name',{_mat_str(spec.title)}" if spec.title else "") + ");")
    add("ax  = axes('Parent',fig);")
    add("")

    if spec.kind == "slice":
        lines.extend(_slice_block(spec, tick_dir))
    elif spec.kind == "wiggle":
        lines.extend(_wiggle_block(spec, tick_dir))
    else:
        lines.extend(_trace_block(spec, tick_dir))

    add("")
    add("set(ax, 'FontName',FONT, 'FontSize',FS, 'LineWidth',LW, ...")
    add(f"         'TickDir',{_mat_str(tick_dir)}, 'Box','on');")
    if spec.xlabel:
        add(f"xlabel(ax, {_mat_str(spec.xlabel)}, 'FontName',FONT, 'FontSize',FS);")
    if spec.ylabel:
        add(f"ylabel(ax, {_mat_str(spec.ylabel)}, 'FontName',FONT, 'FontSize',FS);")
    if spec.title:
        add(f"title(ax, {_mat_str(spec.title)}, 'FontName',FONT, 'FontSize',FS);")
    if opt.x_numbers_side == "top":
        add("set(ax, 'XAxisLocation','top');")
    if opt.y_numbers_side == "right":
        add("set(ax, 'YAxisLocation','right');")
    add("")
    stem = Path(mat_name).stem
    add("% 导出（需要哪种就把对应那行取消注释）：")
    add(f"% print(fig, '-dpng', '-r{int(round(opt.dpi))}', {_mat_str(stem + '.png')});"
        f"   % 位图：严格按 {width_cm:g}×{height_cm:g} cm 出图")
    add(f"% print(fig, '-dsvg', {_mat_str(stem + '.svg')});      % 矢量")
    add(f"% savefig(fig, {_mat_str(stem + '.fig')});             % 原生 .fig")
    add("%")
    add("% 注意：用 exportgraphics(fig, ...) 会**裁到内容边界**，得到的像素尺寸比上面")
    add("% 设定的小一圈（实测 18×13 cm 会变成约 16.2×12.1 cm）；要精确尺寸用 print。")
    add("")
    return "\n".join(lines) + "\n"


def _axis_major(name: str, step: float, lo: float, hi: float) -> str:
    """自定义主刻度：MATLAB 用 ``xticks(lo:step:hi)``。"""
    if not step or step <= 0:
        return ""
    return (f"{name}ticks(ax, {_num(lo)}:{_num(step)}:{_num(hi)});")


def _slice_block(spec: MatlabSpec, tick_dir: str) -> list[str]:
    opt = spec.options
    out: list[str] = []
    out.append("imagesc(ax, S.x, S.y, S.data);")
    out.append("set(ax, 'YDir','reverse');          % 时间向下增大（地震惯例）")
    out.append("colormap(ax, S.cmap);")
    out.append("axis(ax, 'tight');")
    if spec.clim:
        lo, hi = spec.clim
        out.append(f"caxis(ax, [{_num(lo)} {_num(hi)}]);   % R2022a 起也可写 clim(ax, [...])")
    if spec.x is not None and opt.x_tick_major:
        out.append(_axis_major("x", opt.x_tick_major,
                               float(spec.x[0]), float(spec.x[-1])))
    if spec.y is not None and opt.y_tick_major:
        out.append(_axis_major("y", opt.y_tick_major,
                               float(spec.y[0]), float(spec.y[-1])))
    if opt.colorbar:
        loc = "southoutside" if opt.colorbar_pos == "bottom" else "eastoutside"
        out.append(f"cb = colorbar(ax, 'Location',{_mat_str(loc)});")
        out.append(f"set(cb, 'TickDirection',{_mat_str(tick_dir)}, "
                   "'FontName',FONT, 'FontSize',FS);")
        if opt.colorbar_label and spec.colorbar_label:
            out.append(f"ylabel(cb, {_mat_str(spec.colorbar_label)}, "
                       "'FontName',FONT, 'FontSize',FS);")
    return out


def _wiggle_block(spec: MatlabSpec, tick_dir: str) -> list[str]:
    opt = spec.options
    out: list[str] = ["hold(ax, 'on');"]
    # 图例代表线**必须先建、且在 hold on 期间建**：MATLAB 的 legend 若不指定句柄，
    # 会按创建顺序取前几个对象 —— 那会把前几道波形错标成"数据 1/数据 2"；
    # 而 hold off 之后任何 plot 都会清空坐标轴，把波形全抹掉。
    handles: list[str] = []
    if opt.legend and len(spec.legend_items) > 1:
        for j, (color, dash, _name) in enumerate(spec.legend_items, start=1):
            # 代表线要带上该数据源的**线型**，否则图例画实线、曲线却是虚线
            out.append(f"h{j} = plot(ax, nan, nan, 'Color',{_rgb(color)}, "
                       f"'LineStyle',{_mat_str(_linestyle(dash))}, "
                       f"'LineWidth',LW);          % 仅用于图例")
            handles.append(f"h{j}")
    for i, (X, Y, color, dash) in enumerate(spec.curves, start=1):
        out.append(f"plot(ax, S.X(:,{i}), S.y, 'Color',{_rgb(color)}, "
                   f"'LineStyle',{_mat_str(_linestyle(dash))}, 'LineWidth',LW);")
    out.append("hold(ax, 'off');")
    out.append("set(ax, 'YDir','reverse');          % 时间向下增大（地震惯例）")
    if spec.x is not None and spec.y is not None:
        out.append(f"xlim(ax, [{_num(float(spec.x[0]))} {_num(float(spec.x[-1]))}]);")
        out.append(f"ylim(ax, [{_num(float(spec.y[0]))} {_num(float(spec.y[-1]))}]);")
    if handles:
        names = ", ".join(_mat_str(name) for _c, _d, name in spec.legend_items)
        out.append(f"lgd = legend(ax, [{' '.join(handles)}], "
                   f"{{{names}}}, 'Location','northeast');")
        # wiggle 图例下面永远压着密密的波形，必须给白底才读得清（不要边框）
        out.append("set(lgd, 'FontName',FONT, 'FontSize',FS, 'Box','on', ...")
        out.append("         'Color','w', 'EdgeColor','none');")
    return out


def _trace_block(spec: MatlabSpec, tick_dir: str) -> list[str]:
    opt = spec.options
    out: list[str] = ["hold(ax, 'on');"]
    handles: list[str] = []
    for i, (color, dash, _name) in enumerate(spec.trace_styles, start=1):
        out.append(f"h{i} = plot(ax, S.t, S.amps(:,{i}), 'Color',{_rgb(color)}, "
                   f"'LineStyle',{_mat_str(_linestyle(dash))}, 'LineWidth',LW);")
        handles.append(f"h{i}")
    out.append("hold(ax, 'off');")
    if spec.t_range:
        out.append(f"xlim(ax, [{_num(spec.t_range[0])} {_num(spec.t_range[1])}]);")
    if opt.legend and len(handles) > 1:
        names = ", ".join(_mat_str(name) for _c, _d, name in spec.trace_styles)
        out.append(f"lgd = legend(ax, [{' '.join(handles)}], "
                   f"{{{names}}}, 'Location','northeast');")
        out.append("set(lgd, 'FontName',FONT, 'FontSize',FS, 'Box','off');")
    return out


# ------------------------------------------------------------------ 数据
def mat_payload(spec: MatlabSpec) -> dict:
    """要写进 .mat 的变量（与脚本里 S.xxx 一一对应）。"""
    data: dict[str, np.ndarray] = {}
    if spec.kind == "slice":
        data["x"] = np.asarray(spec.x, dtype=np.float64)
        data["y"] = np.asarray(spec.y, dtype=np.float64)
        data["data"] = np.asarray(spec.data, dtype=np.float32)
        data["cmap"] = np.asarray(spec.cmap, dtype=np.float64)
    elif spec.kind == "wiggle":
        if spec.curves:
            data["X"] = np.column_stack([c[0] for c in spec.curves]).astype(np.float32)
        else:
            data["X"] = np.zeros((0, 0), dtype=np.float32)
        data["y"] = np.asarray(spec.y, dtype=np.float64)
    else:
        data["t"] = np.asarray(spec.t, dtype=np.float64)
        data["amps"] = np.asarray(spec.amps, dtype=np.float32)
    return data


def write(spec: MatlabSpec, path: str | Path) -> list[str]:
    """写出 ``xxx.m`` 与配套的 ``xxx_data.mat``，返回这两个路径（.m 在前）。"""
    from scipy.io import savemat

    m_path = Path(path)
    if m_path.suffix.lower() != ".m":
        m_path = m_path.with_suffix(".m")
    # 配套数据加 ``_data`` 后缀：否则和"整卷数据导出成 .mat"同名的那个文件会互相覆盖
    mat_path = m_path.with_name(f"{m_path.stem}_data.mat")

    text = script_text(spec, mat_path.name)
    try:
        m_path.write_text(text, encoding="utf-8")
        savemat(str(mat_path), mat_payload(spec), do_compression=True, oned_as="row")
    except Exception:
        # 只写出 .m 没写出 .mat（或反之）等于留了一对坏文件，用户点开会一头雾水
        for partial in (m_path, mat_path):
            try:
                if partial.exists():
                    partial.unlink()
            except OSError:
                pass
        raise
    return [str(m_path), str(mat_path)]
