"""导出论文用图与线型设置的共享定义。

放在独立模块里，供导出对话框、导出服务、离屏绘图与主窗口共同使用，
避免 ``widgets`` ↔ ``settings_cards`` ↔ ``export_service`` 之间循环依赖。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import calibration

LINE_COLORS = [
    ("黑", "#111827"), ("红", "#D62828"), ("蓝", "#1D4ED8"),
    ("绿", "#15803D"), ("橙", "#C2410C"), ("紫", "#7E22CE"),
    ("青", "#0E7490"), ("灰", "#6B7280"), ("白", "#FFFFFF"), ("纯黑", "#000000"),
]
LINE_STYLES = [("实线", "solid"), ("虚线", "dash"),
               ("点线", "dot"), ("点划线", "dashdot")]
DEFAULT_LINE_STYLES = [("#111827", "solid"),
                       ("#D62828", "solid"),
                       ("#1D4ED8", "dash"),
                       ("#15803D", "dashdot")]

FONT_FAMILIES = ("Arial", "Times New Roman", "DejaVu Sans")

# 论文图里的文字：中文 / 英文两套，随「图注语言」切换。
# 放在共享模块里，导出对话框（只改字段）与导出服务（真正画图）用同一份。
FIGURE_TEXT = {
    "zh": {
        "shot": ("检波器 R (m)", "时间 T (s)", "振幅"),
        "recv": ("炮点 S (m)", "时间 T (s)", "振幅"),
        "time": ("检波器 R (m)", "炮点 S (m)", "振幅"),
        "offset": "偏移距 (m)",
        "wave_x": "时间 T (s)",
        "wave_y": "振幅",
        "data": "数据",
    },
    "en": {
        "shot": ("Receiver R (m)", "Time T (s)", "Amplitude"),
        "recv": ("Source S (m)", "Time T (s)", "Amplitude"),
        "time": ("Receiver R (m)", "Source S (m)", "Amplitude"),
        "offset": "Offset (m)",
        "wave_x": "Time T (s)",
        "wave_y": "Amplitude",
        "data": "Data",
    },
}


def figure_labels(mode: str, language: str = "zh",
                  offset: bool = False) -> tuple[str, str, str]:
    """某一面 / 某种语言下的 (横轴, 纵轴, 色标) 文字。

    ``offset=True`` 只对共炮点剖面有效：横轴改用「偏移距（R − S）」。
    """
    text = FIGURE_TEXT.get(language, FIGURE_TEXT["zh"])
    if mode == "shot" and offset:
        return text["offset"], text["shot"][1], text["shot"][2]
    return text.get(mode, text["shot"])


@dataclass(frozen=True)
class ExportFigureOptions:
    """一张论文用图的尺寸、字体、线宽与标注口径。"""

    width_mm: float = 180.0
    height_mm: float = 130.0
    dpi: int = 300
    font_family: str = "Arial"
    font_pt: float = 14.0
    line_width_pt: float = 1.0
    colorbar: bool = False
    colorbar_pos: str = "right"       # right / bottom
    colorbar_label: bool = False      # 论文插图通常只留刻度数字，不加“振幅”
    legend: bool = True               # wiggle / 波形图：多份数据叠加时显示图例
    legend_anchor: tuple[float, float] = (1., 0.)
    ticks_inside: bool = True         # True 刻度朝图内 / False 朝图外
    x_tick_major: float = 0.0         # >0 = 自定义横轴主刻度间隔（s 或 m）
    y_tick_major: float = 0.0         # >0 = 自定义纵轴主刻度间隔
    x_edge_ticks: bool = False        # 强制在横轴两端补刻度数字
    y_edge_ticks: bool = False        # 强制在纵轴两端补刻度数字
    offset_axis: bool = False         # 共炮点剖面：横轴用偏移距 R − S
    x_numbers_side: str = "bottom"    # 横轴刻度数字：bottom / top
    y_numbers_side: str = "left"      # 纵轴刻度数字：left / right
    xlabel_side: str = "bottom"       # 横轴标题：bottom / top
    ylabel_side: str = "left"         # 纵轴标题：left / right
    xlabel_override: str | None = None   # None = 跟随图注语言；"" = 不显示
    ylabel_override: str | None = None
    transparent: bool = False
    title: str = ""
    language: str = "zh"              # 图注语言：zh 中文 / en 英文

    sample_axis: bool = False
    centered_axis: bool = False
    cmap: str | None = None            # None 表示沿用主视图色带

    def section_axes(self, vol, mode, shot):
        """Return the labeling and matching half-cell boundaries for this section."""
        x0, x1, y0, y1 = vol.extent_of(mode)
        dx, dy = calibration.axes(vol, mode)
        offset = self.offset_axis and dx and calibration.step(vol, "shot")
        x, y, bar = figure_labels(mode, self.language, bool(offset))
        zh = self.language == "zh"
        if not dx:
            x = ("炮号" if zh else "Source index") if mode == "recv" else ("道号" if zh else "Trace index")
        if not dy and mode == "time":
            y = "炮号" if zh else "Source index"
        if mode == "shot" and dx:
            shift = 0.
            if self.centered_axis:
                shift = (x0+x1)/2
                x = "横向距离 (m)" if self.language == "zh" else "Lateral distance (m)"
            elif offset:
                shift = vol.ds * shot
            x0, x1 = x0-shift, x1-shift
        if (self.sample_axis or not dy) and mode in ("shot", "recv"):
            y0, y1 = -.5, vol.nt-.5
            y = "时间采样点序号" if self.language == "zh" else "Time sample number"
        return (x0, x1, y0, y1), x, y, bar

    def pixel_size(self) -> tuple[int, int]:
        """按物理尺寸与 DPI 换算成最终像素尺寸。"""
        return (max(1, round(self.width_mm / 25.4 * self.dpi)),
                max(1, round(self.height_mm / 25.4 * self.dpi)))

    def font_px(self) -> int:
        return max(1, round(self.font_pt * self.dpi / 72))

    def line_width_px(self) -> float:
        return max(0.3, self.line_width_pt * self.dpi / 72)


# Output styles never change the active slice, data range, captions or destination.
FIGURE_PRESETS = {
    "default": ("默认", ExportFigureOptions()),
    "paper": ("论文双栏", ExportFigureOptions()),
    "column": ("论文单栏", ExportFigureOptions(
        width_mm=90, height_mm=70, dpi=600, font_pt=8, line_width_pt=0.6)),
}


# The montage leaves these margins in units of the final font size.
PANEL_GAP_EM = .65
PANEL_LETTER_EM = 1.4


def panel_typography(width_mm, height_mm, shape, *, title=False, bar=None, bar_label=False):
    '''Choose type and stroke in physical units, independent of proof resolution.

    Interpolate between the single-column, double-column and widescreen styles.
    Limit the effective width for very short panels to the 16:9 aspect ratio.
    '''
    rows, cols = shape
    column, paper = (FIGURE_PRESETS[k][1] for k in ("column", "paper"))
    # Keep the previous interpolation for manually specified large figures.
    large = ExportFigureOptions(width_mm=254, font_pt=18, line_width_pt=1.5)

    def interpolate(width, height):
        size = min(width, height * 16 / 9)
        a, b = (column, paper) if size <= paper.width_mm else (paper, large)
        fraction = (size - a.width_mm) / (b.width_mm - a.width_mm)
        font = a.font_pt + fraction * (b.font_pt - a.font_pt)
        stroke = a.line_width_pt + fraction * (b.line_width_pt - a.line_width_pt)
        return round(max(5., min(24., font)), 1), round(max(.3, min(3., stroke)), 1)

    base = interpolate(width_mm / cols, height_mm / rows)
    if shape == (1, 1):
        return base
    # Estimate the shared margins once using the initial size. Start from the
    # page dimensions on every edit so switching layouts never compounds scale.
    em = base[0] * 25.4 / 72
    width = width_mm - (cols + 1) * PANEL_GAP_EM * em
    height = height_mm - ((rows + 1) * PANEL_GAP_EM + rows * PANEL_LETTER_EM) * em
    if title:
        height -= 1.8 * em
    if bar == "bottom":
        height -= (4.1 if bar_label else 2.65) * em
    elif bar == "right":
        width -= (6.7 if bar_label else 5.2) * em  # allow for numeric labels
    return interpolate(width / cols, height / rows)
