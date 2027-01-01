"""主题：调色板、字体、QSS。

主题机制
--------
界面颜色不再是一组写死的常量，而是**一份调色板**（:data:`THEMES`）。模块顶层的那些
名字（``BG`` / ``PANEL`` / ``TEXT`` …）在 :func:`set_theme` 时会被就地改写 ——
其它模块都是在**用的时候**才读 ``style.XXX``（画图标、画滑块、拼样式表都是如此），
所以换主题只要改这批全局名 + 重装样式表即可，不必到处传参。

两套颜色，互不干扰：

* **屏幕**：跟着主题走（``GL_BG`` / ``SCREEN_LINES`` …）。深色主题是深底亮线，
  浅色主题是白底深线 —— 屏幕曲线用的是"数据识别色"，每套主题各配一组。
* **导出**：永远是论文白底（``PAPER_*``），**与主题无关**。导出的 PNG/SVG 是要
  贴进论文/报告的，不能因为界面换了个皮就跟着变。
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

# ------------------------------------------------------------------ 动效
# 时长与缓动**只在这里定义**，其它模块按语义取，不要再各写一个数字。
# 语义：
#   fast  —— 悬停淡入、图标之类的即时反馈（短到"感觉到但不等待"）
#   base  —— 布局重排 / 尺寸插值（主力值；三块面板的收放都走它）
#   slow  —— 窗口几何这类大范围变化
#   sweep —— 一次性的"扫过"反馈（刷新键绕一圈）
MOTION = {
    "hint": 80, "fast": 120, "press": 90, "menu": 130, "target": 120, "fold": 160,
    "sidebar": 270, "base": 200, "grid": 420, "slow": 280, "sweep": 320, "camera": 360,
    "page": 180, "home": 360, "reveal": 200,
}
reduce_motion = False


def travel_ms(duration: int, fraction: float) -> int:
    """Keep short reversals responsive without cutting a long movement short."""
    return round(duration * max(.32, min(1., fraction) ** .5)) if fraction > 0 else 0


def ease_out() -> QtCore.QEasingCurve:
    """统一缓动：快起慢收。

    以前散着用 ``InOutCubic``（两头都慢），在"用户已经确认动作、只想快点落定"的
    场合会显得拖沓；``OutQuart`` 起步即走、尾段收得干净，更像仪器的响应。
    """
    return QtCore.QEasingCurve(QtCore.QEasingCurve.Type.OutQuart)

# ------------------------------------------------------------------ 调色板
# 每组键与模块顶层的名字一一对应；set_theme 会把它们原样装回全局。
_DEEPBLUE = {
    "label": "经典深蓝",
    "BG": "#0B0E14", "PANEL": "#111620", "CARD": "#1A2130",
    "LINE": "#232C3D", "LINE_HI": "#3D4A63",
    "ACCENT": "#38BDF8", "ACCENT_DIM": "#1E5C78", "ON_ACCENT": "#EAF7FF",
    "PRIMARY_HOVER": "#24708F",
    "OK": "#34D399", "WARN": "#FBBF24", "ERR": "#F87171",
    "TEXT": "#E6EDF7", "TEXT_DIM": "#B1C2D5", "TEXT_MUTE": "#899BB2",
    "TEXT_OFF": "#3B4453",
    "BTN_HOVER": "#222B3C", "BTN_PRESSED": "#17202E",
    "DISABLED_BG": "#131A26", "DISABLED_BORDER": "#1C2434",
    "PLAY_BG": "#123B2E", "PLAY_TEXT": "#CFFCE9", "PLAY_HOVER": "#17513E",
    "TABLE_ALT": "#141B28", "SLIDER_HANDLE": "#D8E6F5",
    "CAPSULE_BG": "rgba(11, 14, 20, 200)",
    "GL_BG": "#0B0E14", "GL_BOX": "#3D4A63",
    # 屏幕上的数据识别色（按下标取）：深底用亮色
    "SCREEN_LINES": ("#38BDF8", "#FACC15", "#F472B6", "#A78BFA"),
}

_MIDNIGHT = {
    "label": "极夜黑",
    "BG": "#000000", "PANEL": "#0A0A0C", "CARD": "#141417",
    "LINE": "#1E1E23", "LINE_HI": "#34343B",
    "ACCENT": "#22D3EE", "ACCENT_DIM": "#145E6B", "ON_ACCENT": "#E6FBFF",
    "PRIMARY_HOVER": "#17707F",
    "OK": "#34D399", "WARN": "#FBBF24", "ERR": "#F87171",
    "TEXT": "#EDEDED", "TEXT_DIM": "#9A9AA3", "TEXT_MUTE": "#6B6B74",
    "TEXT_OFF": "#45454C",
    "BTN_HOVER": "#191920", "BTN_PRESSED": "#101014",
    "DISABLED_BG": "#0C0C10", "DISABLED_BORDER": "#17171C",
    "PLAY_BG": "#06301F", "PLAY_TEXT": "#CFFCE9", "PLAY_HOVER": "#0A4530",
    "TABLE_ALT": "#0E0E12", "SLIDER_HANDLE": "#D6E4F0",
    "CAPSULE_BG": "rgba(0, 0, 0, 205)",
    "GL_BG": "#000000", "GL_BOX": "#34343B",
    "SCREEN_LINES": ("#22D3EE", "#FACC15", "#F472B6", "#A78BFA"),
}

_PAPER = {
    "label": "纸白（浅色）",
    "BG": "#F1F3F7", "PANEL": "#FFFFFF", "CARD": "#EAEEF4",
    "LINE": "#D5DBE4", "LINE_HI": "#AEB8C6",
    "ACCENT": "#2563EB", "ACCENT_DIM": "#2563EB", "ON_ACCENT": "#FFFFFF",
    "PRIMARY_HOVER": "#1D4ED8",
    "OK": "#0E9F6E", "WARN": "#B45309", "ERR": "#DC2626",
    "TEXT": "#171A20", "TEXT_DIM": "#525A68", "TEXT_MUTE": "#7C8698",
    "TEXT_OFF": "#AEB6C2",
    "BTN_HOVER": "#E4E9F1", "BTN_PRESSED": "#D6DCE6",
    "DISABLED_BG": "#F0F2F6", "DISABLED_BORDER": "#E1E5EC",
    "PLAY_BG": "#0E9F6E", "PLAY_TEXT": "#FFFFFF", "PLAY_HOVER": "#0B8A5F",
    "TABLE_ALT": "#F5F7FA", "SLIDER_HANDLE": "#8FA3BE",
    "CAPSULE_BG": "rgba(255, 255, 255, 216)",
    "GL_BG": "#FFFFFF", "GL_BOX": "#AEB8C6",
    # 白底上要用深色线，才看得清
    "SCREEN_LINES": ("#0369A1", "#B45309", "#BE185D", "#6D28D9"),
}

_CONTRAST = {
    "label": "高对比",
    "BG": "#000000", "PANEL": "#0A0A0A", "CARD": "#1A1A1A",
    "LINE": "#3A3A3A", "LINE_HI": "#707070",
    "ACCENT": "#FFD400", "ACCENT_DIM": "#6B5900", "ON_ACCENT": "#FFFBD6",
    "PRIMARY_HOVER": "#8A7400",
    "OK": "#00E676", "WARN": "#FFB300", "ERR": "#FF5252",
    "TEXT": "#FFFFFF", "TEXT_DIM": "#D6D6D6", "TEXT_MUTE": "#A8A8A8",
    "TEXT_OFF": "#6E6E6E",
    "BTN_HOVER": "#242424", "BTN_PRESSED": "#141414",
    "DISABLED_BG": "#0F0F0F", "DISABLED_BORDER": "#2A2A2A",
    "PLAY_BG": "#004D2E", "PLAY_TEXT": "#FFFFFF", "PLAY_HOVER": "#006B41",
    "TABLE_ALT": "#121212", "SLIDER_HANDLE": "#FFFFFF",
    "CAPSULE_BG": "rgba(0, 0, 0, 226)",
    "GL_BG": "#000000", "GL_BOX": "#707070",
    "SCREEN_LINES": ("#FFD400", "#00E5FF", "#FF5EC8", "#9DFF6B"),
}

# 玫瑰红：深酒红底 + 粉珊瑚强调色，适合长时间看剖面的暖色主题
_ROSE = {
    "label": "玫瑰红",
    "BG": "#140B10", "PANEL": "#1E1018", "CARD": "#2C1622",
    "LINE": "#40202E", "LINE_HI": "#65364A",
    "ACCENT": "#FB7185", "ACCENT_DIM": "#7C2D3E", "ON_ACCENT": "#FFF1F4",
    "PRIMARY_HOVER": "#B2455A",
    "OK": "#34D399", "WARN": "#FBBF24", "ERR": "#F87171",
    "TEXT": "#F7E8EE", "TEXT_DIM": "#C29AA9", "TEXT_MUTE": "#8A6374",
    "TEXT_OFF": "#4F3240",
    "BTN_HOVER": "#351A27", "BTN_PRESSED": "#27121D",
    "DISABLED_BG": "#1A0D14", "DISABLED_BORDER": "#2E1723",
    "PLAY_BG": "#5B1F31", "PLAY_TEXT": "#FFE4EB", "PLAY_HOVER": "#7A2B43",
    "TABLE_ALT": "#20121B", "SLIDER_HANDLE": "#FFD6E0",
    "CAPSULE_BG": "rgba(20, 11, 16, 205)",
    "GL_BG": "#140B10", "GL_BOX": "#65364A",
    "SCREEN_LINES": ("#FB7185", "#FBBF24", "#38BDF8", "#A78BFA"),
}

# 磨砂灰：低反差、低饱和的冷灰层，面板用比底色浅一档的表面色模拟“雾面”
_FROST = {
    "label": "磨砂灰（低反差）",
    "BG": "#141A1F", "PANEL": "#1C232A", "CARD": "#252E36",
    "LINE": "#323D46", "LINE_HI": "#4E5D68",
    "ACCENT": "#8BD3E6", "ACCENT_DIM": "#3A6C7A", "ON_ACCENT": "#F2FBFF",
    "PRIMARY_HOVER": "#57A9BC",
    "OK": "#5FD3A6", "WARN": "#E8C15A", "ERR": "#F08A8A",
    "TEXT": "#EAF2F7", "TEXT_DIM": "#A9BBC7", "TEXT_MUTE": "#788B98",
    "TEXT_OFF": "#4A5A64",
    "BTN_HOVER": "#2D373F", "BTN_PRESSED": "#232B32",
    "DISABLED_BG": "#1A2026", "DISABLED_BORDER": "#2A333A",
    "PLAY_BG": "#1E4A3E", "PLAY_TEXT": "#DFF8EE", "PLAY_HOVER": "#2A6150",
    "TABLE_ALT": "#202830", "SLIDER_HANDLE": "#DCEBF3",
    "CAPSULE_BG": "rgba(20, 26, 31, 200)",
    "GL_BG": "#141A1F", "GL_BOX": "#4E5D68",
    "SCREEN_LINES": ("#8BD3E6", "#F3D27A", "#F2A7C3", "#B9A7F0"),
}

DEFAULT_THEME = "graphite"
_GRAPHITE = {
    **_DEEPBLUE, "label": "石墨蓝",
    "BG": "#10171E", "PANEL": "#172029", "CARD": "#23313D",
    "LINE": "#2C3B48", "LINE_HI": "#536777",
    "ACCENT": "#83D5DF", "ACCENT_DIM": "#204650", "ON_ACCENT": "#E4FAFC",
    "PRIMARY_HOVER": "#31606B", "TEXT": "#ECF2F6", "TEXT_DIM": "#B9CBD9",
    "TEXT_MUTE": "#9BAFBE", "TEXT_OFF": "#748796",
    "BTN_HOVER": "#2C3E4B", "BTN_PRESSED": "#1B2934",
    "PLAY_BG": "#83D5DF", "PLAY_HOVER": "#9FE0E6", "PLAY_TEXT": "#10262F",
    "TABLE_ALT": "#19242D", "SLIDER_HANDLE": "#BCE9EF",
    "CAPSULE_BG": "rgba(23, 32, 41, 238)", "GL_BG": "#10171E",
    "GL_BOX": "#586E7F", "SCREEN_LINES": ("#60D6E1", "#FFBB69", "#E1A0F7", "#9EDDAC"),
}

THEMES: dict[str, dict] = {
    "graphite": _GRAPHITE,
    "deepblue": _DEEPBLUE,
    "midnight": _MIDNIGHT,
    "paper": _PAPER,
    "contrast": _CONTRAST,
    "rose": _ROSE,
    "frost": _FROST,
}
# 可选主题的顺序（界面里就按这个列）
THEME_ORDER = ("graphite", "paper", "contrast", "deepblue", "midnight", "rose", "frost")
# "跟随系统"：浅色系统 → 纸白，深色系统 → 石墨蓝
SYSTEM_KEY = "system"
_SYSTEM_LIGHT = "paper"
_SYSTEM_DARK = DEFAULT_THEME

# "论文用图"观感：**只给导出的 png/svg 用**（屏幕上一律走主题）。
# 白底 + 深色坐标轴是论文里最通用的样子，也是黑/红/蓝细线能看清的前提。
# 这三个值**不随主题变** —— 导出图不该因为界面换皮而改变。
PAPER_BG = "#FFFFFF"
PAPER_INK = "#111111"
PAPER_GRID = "#DCE3EC"

UI_FONT = "Segoe UI"
MONO_FONT = "Cascadia Mono"

# 当前主题键（"system" 也照原样记着，便于界面回显）
_current_key = DEFAULT_THEME
_current_resolved = DEFAULT_THEME
compact = False


def _install(name: str) -> None:
    """把某套调色板装到模块全局名上，并重算样式表。"""
    global QSS, _current_resolved
    for key, value in THEMES[name].items():
        if key == "label":
            continue
        globals()[key] = value
    _current_resolved = name
    QSS = _build_qss()


def system_color_scheme() -> str:
    """系统当前是深色还是浅色（''hints' 拿不到时按深色算）。"""
    hints = QtGui.QGuiApplication.styleHints()
    if hints is None:                                   # pragma: no cover
        return "dark"
    try:
        scheme = hints.colorScheme()
    except Exception:                                   # pragma: no cover
        return "dark"
    if scheme == QtCore.Qt.ColorScheme.Light:
        return "light"
    if scheme == QtCore.Qt.ColorScheme.Dark:
        return "dark"
    return "dark"                                       # Unknown：按深色兜底


def resolve_key(key: str) -> str:
    """"system" → 具体主题键；其它键原样返回（不在表里的退回默认）。"""
    if key == SYSTEM_KEY:
        return _SYSTEM_LIGHT if system_color_scheme() == "light" else _SYSTEM_DARK
    return key if key in THEMES else DEFAULT_THEME


def theme_label(key: str) -> str:
    if key == SYSTEM_KEY:
        return "跟随系统"
    return THEMES.get(key, THEMES[DEFAULT_THEME])["label"]


def theme_choices() -> list[tuple[str, str]]:
    """界面用：``[(主题键, 显示名), ...]``，含"跟随系统"。"""
    items = [(SYSTEM_KEY, theme_label(SYSTEM_KEY))]
    items += [(k, THEMES[k]["label"]) for k in THEME_ORDER]
    return items


def swatch_colors(key: str) -> tuple[str, str, str]:
    """界面预览用的一组色块：``(底色, 面板色, 强调色)``。"""
    name = resolve_key(key)
    p = THEMES[name]
    return (p["BG"], p["PANEL"], p["ACCENT"])


def set_theme(key: str, app=None) -> str:
    """切换主题（``key`` 可为 ``"system"``）。返回实际生效的主题键。

    加载顺序很要紧：**先装调色板、再重装样式表**。QSS 是一整块字符串，重装时
    Qt 会把所有控件重新走一遍样式匹配 —— 颜色立刻生效，不需要重建控件。
    """
    global _current_key
    _current_key = key if (key in THEMES or key == SYSTEM_KEY) else DEFAULT_THEME
    _install(resolve_key(_current_key))
    if app is not None and app.styleSheet() != QSS:
        app.setStyleSheet(QSS)
    return _current_resolved


def current_key() -> str:
    """当前**选择**的主题键（可能是 "system"）。"""
    return _current_key


def current_theme() -> str:
    """当前实际生效的主题键（不会是 "system"）。"""
    return _current_resolved


def _build_qss() -> str:
    """按**当前**调色板拼出整份样式表。

    每套主题都要重来一遍，所以它是个函数而不是一个常量。QSS 里所有颜色都走
    ``{TOKEN}`` —— 不留写死的十六进制"漏色点"，否则换主题时会有一两处颜色不变。
    """
    secondary = 11 if compact else 12
    danger = "#A32B33" if QtGui.QColor(PANEL).lightnessF() > .55 else "#FFA3A3"
    scale_warning = QtGui.QColor(WARN)
    scale_warning.setHslF(scale_warning.hslHueF(), .47, scale_warning.lightnessF())
    return f"""
QWidget {{
    background-color: {BG};
    color: {TEXT};
    font-family: "{UI_FONT}", "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: {12 if compact else 13}px;
}}
QLabel {{ background-color: transparent; }}
QPushButton#Version:hover {{ background: {ACCENT_DIM}; color: {ON_ACCENT}; }}
QLabel#Version, QPushButton#Version {{
    border: none; min-height: 0;
    color: {TEXT_DIM};
    background: {CARD};
    font-family: "{MONO_FONT}", Consolas, monospace;
    font-size: 11px;
    padding: 3px 7px;
    border-radius: 4px;
}}
QLabel#SourceName {{ font-size: 13px; font-weight: 600; color: {TEXT}; }}
QLabel#Welcome {{ color: {TEXT}; font-size: 26px; font-weight: 600; letter-spacing: 1px; }}
QLabel#FileFormat {{
    color: {TEXT_DIM}; background: {CARD}; font: 600 12px "{MONO_FONT}";
    padding: 3px 7px; border-radius: 4px;
}}
QPushButton#FinderButton {{
    background: {CARD}; border: 1px solid {LINE}; border-radius: 6px; padding: 0;
}}
QPushButton#FinderButton:hover, QPushButton#FinderButton:focus {{
    background: {BTN_HOVER}; border-color: {LINE_HI};
}}
QPushButton#FinderButton:pressed {{ background: {BTN_PRESSED}; border-color: {ACCENT}; }}
QFrame#ToolFinder {{
    color: {TEXT}; background: {PANEL}; border: 1px solid {LINE_HI};
}}
QFrame#ToolGuide {{
    background: {CARD}; border: none; border-radius: 7px;
}}
QLabel#GuideNote, QLabel#GuideStep {{
    background: transparent; color: {TEXT}; font-size: 13px; padding: 0;
}}
QLabel#GuideStep {{ color: {ACCENT}; font-weight: 600; }}
QLineEdit#FinderQuery {{
    background: transparent; border: none; font-size: 16px; padding: 3px 6px;
    min-height: 30px; max-height: 30px;
    color: {TEXT}; selection-background-color: {ACCENT_DIM}; selection-color: {ON_ACCENT};
}}
QListWidget#FinderResults, QListWidget#FinderResults QWidget {{
    background: {PANEL}; border: none; outline: 0;
}}
QPushButton#FinderClose, QPushButton#FinderFilter {{
    padding: 4px 10px; background: transparent; color: {TEXT_DIM};
    border: 1px solid transparent; border-radius: 5px; min-height: 18px;
}}
QPushButton#FinderClose {{
    padding: 2px 8px; border-color: {LINE_HI}; font-size: 12px;
}}
QPushButton#FinderClose:hover, QPushButton#FinderFilter:hover {{ background: {CARD}; color: {TEXT}; }}
QPushButton#FinderFilter:checked {{ background: {ACCENT_DIM}; color: {ON_ACCENT}; }}
QPushButton#FinderFilter:focus, QPushButton#FinderClose:focus {{ border-color: {ACCENT}; }}
QToolTip {{
    background-color: {CARD};
    color: {TEXT};
    border: 1px solid {LINE_HI};
    padding: 5px 8px;
    border-radius: 4px;
}}

/* ---------------------------------------------------------- 面板 / 卡片 */
QWidget#LeftSurface, QFrame#SettingGroup {{
    background: {PANEL};
}}
QFrame#SettingGroup {{
    border: none;
    border-top: 1px solid {LINE};
}}
QFrame#Chrome > .QWidget, QFrame#Chrome > .QWidget > .QWidget,
QFrame#SettingGroup .QWidget, QWidget#LeftSurface > .QWidget {{
    background: transparent;
}}
QFrame#Chrome {{
    background: {PANEL};
    border: none;
    border-radius: 5px;
}}
QPushButton#Link {{
    padding: 4px 6px; border: none; color: {ACCENT}; background: transparent;
}}
QPushButton#Link:hover {{background: {CARD};}}
QPushButton#ScaleOrigin, QPushButton#ScaleOrigin:disabled {{
    background: transparent; border: none; padding: 3px; color: {TEXT_MUTE};
}}
QPushButton#ScaleOrigin:hover, QPushButton#ScaleOrigin:focus {{ color: {TEXT}; }}
QPushButton#ScaleOrigin[conflict="true"] {{ color: {scale_warning.name()}; }}
QPushButton#Disclosure {{
    padding: 7px 4px; text-align: left; border: none;
    border-top: 1px solid {LINE}; background: transparent; color: {TEXT}; font-weight: 600;
}}
QPushButton#Disclosure:hover {{color: {ACCENT};}}
QToolButton#ThemeCard {{border:1px solid {LINE}; border-radius:7px; background:{PANEL}; color:{TEXT};}}
QToolButton#ThemeCard:hover {{border-color:{TEXT_DIM};}}
QToolButton#ThemeCard:checked {{border:2px solid {ACCENT}; background:{CARD}; color:{ACCENT};}}
/* Primary task navigation in analysis and export. */
QFrame#TaskTabs {{
    background: {CARD}; border: none; border-radius: 7px;
}}
QFrame#TaskTabs QPushButton {{
    border: 1px solid transparent; border-radius: 4px;
    padding: {4 if compact else 5}px 13px; color: {TEXT_DIM}; background: transparent;
}}
QFrame#TaskTabs QPushButton:hover {{ color: {TEXT}; background: {PANEL}; }}
QFrame#TaskTabs QPushButton:checked {{ background: transparent; color: {TEXT}; font-weight: 600; }}
QFrame#TaskTabs QPushButton:focus {{ border-color: {LINE_HI}; }}
QFrame#TaskTabs QPushButton:pressed {{ background: {ACCENT_DIM}; color: {ON_ACCENT}; }}
QDialog#AnalysisWindow {{background: {BG};}}
QScrollArea#GatherFields, QScrollArea#GatherFields > QWidget,
QScrollArea#GatherFields > QWidget > QWidget {{background: {PANEL}; border: none;}}
QStackedWidget#GeometryFields, QStackedWidget#GeometryFields > QWidget {{background: transparent;}}
QFrame#SpectrumReadout, QStackedWidget#FieldReading, QFrame#DifferenceDetails {{
    background: {CARD}; border-radius: 5px;
}}
QLabel#AnalysisSummary {{color:{ACCENT}; font-size:13px;}}
QLabel#BandMessage {{background:{PANEL}; color:{TEXT_DIM};}}
QLabel#AnalysisWarning {{color:{WARN};}}
QToolButton#AnalysisExport {{
    background:{ACCENT}; color:{BG}; border:none; border-radius:5px;
    padding:8px 30px 8px 14px; font-weight:600;
}}
QToolButton#AnalysisExport:hover {{background:{QtGui.QColor(ACCENT).lighter(108).name()};}}
QToolButton#AnalysisExport:disabled {{background:{CARD}; color:{TEXT_MUTE};}}
QToolButton#AnalysisExport::menu-button {{width:21px; border-left:1px solid {BG};}}
QToolButton#AnalysisExport::menu-button:hover {{background:{ACCENT_DIM};}}
QFrame#AnalysisInspector {{
    background: {PANEL}; border: 1px solid {LINE_HI}; border-radius: 7px;
}}
QDialog#AnalysisWindow QFrame#Panel {{
    border: none; background: {PANEL}; border-radius: 6px;
}}
QDialog#AnalysisWindow QPushButton#RangeButton,
QDialog#AnalysisWindow QPushButton#Ghost, QDialog#AnalysisWindow QPushButton#Toggle,
QDialog#AnalysisWindow QPushButton#CycleSource, QDialog#AnalysisWindow QPushButton#FigureButton {{
    background: transparent; color: {TEXT_DIM}; border: 1px solid {LINE};
    border-radius: 5px; padding: 4px 9px; min-height: 18px;
}}
QDialog#AnalysisWindow QPushButton#RangeButton {{background: {CARD}; color: {TEXT};}}
QDialog#AnalysisWindow QPushButton#Ghost:hover, QDialog#AnalysisWindow QPushButton#RangeButton:hover,
QDialog#AnalysisWindow QPushButton#Toggle:hover, QDialog#AnalysisWindow QPushButton#CycleSource:hover,
QDialog#AnalysisWindow QPushButton#FigureButton:hover {{
    color: {ACCENT}; border-color: {LINE_HI}; background: {CARD};
}}
QDialog#AnalysisWindow QPushButton#Toggle:checked, QDialog#AnalysisWindow QPushButton#Ghost:pressed,
QDialog#AnalysisWindow QPushButton#Toggle:pressed, QDialog#AnalysisWindow QPushButton#RangeButton:pressed {{
    background: {ACCENT_DIM}; color: {ON_ACCENT}; border-color: {ACCENT};
}}
QDialog#AnalysisWindow QPushButton#RangeButton:focus, QDialog#AnalysisWindow QPushButton#Ghost:focus,
QDialog#AnalysisWindow QPushButton#Toggle:focus {{border-color: {ACCENT};}}
QDialog#AnalysisWindow QPushButton#Ghost:disabled, QDialog#AnalysisWindow QPushButton#Toggle:disabled,
QDialog#AnalysisWindow QPushButton#FigureButton:disabled {{color: {TEXT_MUTE}; border-color: {LINE};}}
QDialog#AnalysisWindow QComboBox, QDialog#AnalysisWindow QSpinBox, QDialog#AnalysisWindow QDoubleSpinBox {{
    padding-top: 3px; padding-bottom: 3px; min-height: 20px;
}}
AnalysisComboBox QAbstractItemView::item {{
    min-height: 28px; padding: 0 6px;
}}
AnalysisComboBox QAbstractItemView::item:selected {{
    background: {ACCENT_DIM}; color: {TEXT};
}}
QDialog#AnalysisWindow QPushButton#AnalysisTab {{ padding: 4px 9px; }}
QDialog#AnalysisWindow QFrame#TaskTabs QPushButton {{ padding: 4px 12px; }}
QDialog#AnalysisWindow QSplitter::handle {{ background: {BG}; }}
QDialog#AnalysisWindow QSplitter::handle:hover {{ background: {LINE_HI}; }}
QStackedWidget#AnalysisBody, QStackedWidget#AnalysisResults,
QStackedWidget#AnalysisResults > QWidget, QWidget#FieldVertex {{
    background: transparent;
}}
QPushButton#AnalysisTab {{
    background: transparent; color: {TEXT_DIM};
    border: 1px solid transparent; border-bottom: 2px solid transparent;
    border-radius: 0; padding: 5px 10px 6px;
}}
QPushButton#AnalysisTab:hover {{background: {CARD}; color: {TEXT};}}
QPushButton#AnalysisTab:focus {{border-color: {LINE_HI};}}
QPushButton#AnalysisTab:checked {{
    color: {ACCENT}; font-weight: 600;
}}
QPushButton#AnalysisOption {{
    color: {TEXT_DIM}; background: transparent; border: 1px solid transparent;
    border-radius: 4px; padding: 4px 9px;
}}
QPushButton#AnalysisOption:hover {{color: {TEXT}; background: {CARD};}}
QPushButton#AnalysisOption:checked {{color: {ON_ACCENT}; background: {ACCENT_DIM};}}
QPushButton#AnalysisOption:focus {{border-color: {ACCENT};}}
QPushButton#CycleSource, QPushButton#FigureButton {{
    color: {TEXT}; background: {PANEL}; border: 1px solid {LINE_HI};
    border-radius: 5px; padding: 6px 11px;
}}
QPushButton#CycleSource:hover, QPushButton#FigureButton:hover,
QPushButton#CycleSource:focus, QPushButton#FigureButton:focus {{
    color: {ACCENT}; border-color: {ACCENT};
}}
QPushButton#CycleSource:pressed, QPushButton#FigureButton:pressed {{
    background: {ACCENT_DIM}; color: {ON_ACCENT};
}}
QPushButton#FigureButton:disabled {{color: {TEXT_MUTE}; border-color: {LINE};}}
QLabel#FieldHint {{color: {TEXT_DIM}; font-size: 12px;}}
QLabel#TraceReading {{
    color: {ACCENT}; background: {CARD}; border-radius: 5px;
    font-size: {12 if compact else 13}px; font-weight: 600; padding: 5px 10px;
}}
QFrame#ToolStrip {{ background: {CARD}; border: none; border-radius: 5px; }}
QFrame#ToolStrip > .QWidget {{ background: transparent; }}
QLabel#ResultValue {{ color: {ACCENT}; font-size: {12 if compact else 13}px; font-weight: 600; }}
QTabWidget::pane {{ border:none; background:{BG}; }}
QTabBar::tab {{
    border-bottom: 2px solid transparent; padding: 9px 15px; color:{TEXT_DIM};
}}
QTabBar::tab:selected {{border-bottom-color:{ACCENT}; color:{ACCENT}; font-weight:600;}}
QTabBar::tab:hover {{background:{CARD};}}
QFrame#Panel {{
    background-color: {PANEL};
    border: 1px solid {LINE};
    border-radius: 6px;
}}
/* 没有数据时剖面区里的引导文字 */
QLabel#EmptyHint {{
    color: {TEXT_MUTE};
    font-size: 13px;
    line-height: 170%;
}}
QLabel#SectionTitle {{
    color: {TEXT};
    font-size: {13 if compact else 14}px;
    font-weight: 600;
    letter-spacing: 0px;
    padding: 1px 0px;
}}
QLabel#Title {{
    color: {TEXT};
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 1px;
}}
QLabel#Value {{
    font-family: "{MONO_FONT}", Consolas, monospace;
    color: {ACCENT};
    font-size: {secondary}px;
}}
QLabel#Hint {{
    color: {TEXT_MUTE};
    font-size: 12px;
}}
QToolButton#OpenStart, QToolButton#OpenFile {{
    color: {TEXT};
    background: {PANEL};
    border: 1px solid {LINE};
    border-radius: 5px;
    padding: 3px 29px 3px 9px;
}}
QToolButton#OpenStart {{
    background: {ACCENT};
    color: {BG};
    padding-left: 35px;
    font-size: 14px;
    border-color: {ACCENT};
    border-radius: 7px;
    font-weight: 600;
}}
QToolButton#OpenStart:hover {{ background: {PRIMARY_HOVER}; color: {ON_ACCENT}; }}
QToolButton#OpenFile:hover {{
    background: {BTN_HOVER};
    border-color: {ACCENT};
}}
QToolButton#OpenFile::menu-button, QToolButton#OpenStart::menu-button {{
    width: 24px;
    border-left: 1px solid {LINE_HI};
    border-top-right-radius: 4px;
    border-bottom-right-radius: 4px;
}}
QToolButton#OpenFile::menu-button:hover, QToolButton#OpenStart::menu-button:hover {{
    background: {ACCENT_DIM};
}}
QToolButton#Recent {{
    background: transparent;
    border: 1px solid {LINE};
    border-radius: 4px;
    padding: 4px 12px 4px 6px;
    color: {TEXT_DIM};
}}
QToolButton#Recent:hover {{ border-color: {LINE_HI}; color: {TEXT}; }}
QToolButton#Recent::menu-indicator {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    right: 4px;
}}
QFrame#Panel > .QWidget, QFrame#Panel > .QWidget > .QWidget,
QStackedWidget#Comparison, QStackedWidget#Comparison > .QWidget {{ background: transparent; }}
QLabel#Status {{
    font-family: "{MONO_FONT}", Consolas, monospace;
    color: {TEXT_DIM};
    font-size: {secondary}px;
}}
/* 对比面板的小标题：带数据源识别色（颜色由控件的行内样式覆盖） */
QLabel#PanelTitle {{
    color: {TEXT_DIM};
    font-size: {secondary}px;
    font-weight: 600;
    letter-spacing: 0.4px;
}}

/* ---------------------------------------------------------------- 按钮 */
QPushButton {{
    background-color: {CARD};
    border: 1px solid {LINE};
    border-radius: 4px;
    padding: {4 if compact else 6}px 10px;
    color: {TEXT};
}}
QPushButton:hover {{
    background-color: {BTN_HOVER};
    border-color: {LINE_HI};
}}
QPushButton:pressed {{
    background-color: {BTN_PRESSED};
}}
QPushButton:disabled {{
    color: {TEXT_MUTE};
    background-color: {DISABLED_BG};
    border-color: {DISABLED_BORDER};
}}
QPushButton#Primary {{
    background-color: {ACCENT_DIM};
    border-color: {ACCENT};
    color: {ON_ACCENT};
    font-weight: 600;
}}
QPushButton#Primary:hover {{
    background-color: {PRIMARY_HOVER};
}}
QWidget#SamplePage {{ background: transparent; }}
QPushButton#SampleButton {{
    background: {CARD};
    border: 1px solid {LINE};
    border-radius: 8px;
    padding: 0;
    min-width: 144px;
}}
QPushButton#SampleButton:hover, QPushButton#SampleButton:focus {{
    background: {BTN_HOVER};
    border-color: {ACCENT};
}}
QPushButton#SampleButton:pressed {{ background: {ACCENT_DIM}; }}
QPushButton#Ghost, QPushButton#ClearData {{
    background-color: transparent;
    border: 1px solid {LINE};
    color: {TEXT_DIM};
}}
QPushButton#Ghost:hover {{
    color: {TEXT};
    border-color: {LINE_HI};
}}
QPushButton#Ghost[parked="true"] {{
    color: {ACCENT};
    border-color: {ACCENT_DIM};
    background-color: {CARD};
    padding-left: 4px;
    padding-right: 4px;
}}
QPushButton#ClearData {{ border-color: transparent; color: {TEXT_MUTE}; }}
QPushButton#ClearData:hover {{ color: {danger}; border-color: {danger}; }}
QPushButton#InlineDisclosure {{
    color: {TEXT_DIM}; border: 1px solid transparent;
    padding: 4px 6px; background-color: transparent;
}}
QPushButton#InlineDisclosure:checked {{ color: {ACCENT}; }}
QPushButton#InlineDisclosure:hover {{ background-color: {CARD}; }}
QPushButton#Play {{
    background-color: {PLAY_BG};
    border-color: {PLAY_BG};
    color: {PLAY_TEXT};
    font-weight: 600;
}}
QPushButton#Play:hover {{
    background-color: {PLAY_HOVER};
}}
/* 顶栏的面板开关：勾选状态 = 该面板当前可见（旧版切换条留下的样式，仍被别处复用） */
QPushButton#Toggle {{
    background-color: transparent;
    border: 1px solid {LINE};
    color: {TEXT_MUTE};
}}
QPushButton#Toggle:hover {{
    color: {TEXT};
    border-color: {LINE_HI};
}}
QPushButton#Toggle:checked {{
    background-color: {ACCENT_DIM};
    border-color: {ACCENT};
    color: {ON_ACCENT};
    font-weight: 600;
}}

QPushButton#Ghost:pressed, QPushButton#ClearData:pressed, QPushButton#InlineDisclosure:pressed,
QPushButton#Toggle:pressed, QToolButton#OpenFile:pressed, QToolButton#Recent:pressed {{
    background-color: {BTN_PRESSED}; color: {TEXT};
}}
QPushButton#Play:pressed, QPushButton#Primary:pressed, QToolButton#OpenStart:pressed {{
    background-color: {ACCENT_DIM}; color: {ON_ACCENT}; border-color: {LINE_HI};
}}
/* 具名按钮优先级高于通用 disabled 规则，选中和悬停也要服从禁用态。 */
QPushButton#InlineDisclosure:disabled, QPushButton#ClearData:disabled,
QPushButton#Primary:disabled, QPushButton#Play:disabled,
QPushButton#Toggle:disabled, QPushButton#Ghost:disabled,
QPushButton#SampleButton:disabled, QPushButton#Link:disabled,
QPushButton#Disclosure:disabled, QPushButton#CycleSource:disabled {{
    background-color: {DISABLED_BG};
    border-color: {DISABLED_BORDER};
    color: {TEXT_OFF};
}}

/* --------------------------------------------------------------- 折叠按钮 */
QToolButton#Chevron {{
    background: transparent;
    border: none;
    color: {TEXT_DIM};
    font-size: 13px;
    padding: 0px 3px;
}}
QToolButton#Chevron:hover {{
    color: {ACCENT};
}}
/* 设置分组的细箭头：纯图形按钮，不要边框与内边距，免得把标题行撑高 */
QToolButton#FoldArrow {{
    background: transparent;
    border: none;
    padding: 0px;
    margin: 0px;
}}

/* ------------------------------------------------------------ 图标轨道 */
/* 左栏最左侧那条常驻的图标轨道：收起整栏后只剩它 */
QFrame#Rail {{
    background-color: {PANEL};
    border: 1px solid {LINE};
    border-radius: 6px;
}}
QToolButton#RailBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 2px;
}}
QToolButton#RailBtn:hover {{
    background: {CARD};
}}
QToolButton#RailBtn:checked {{
    background: {ACCENT_DIM};
}}

/* ---------------------------------------------------------- 悬浮图标胶囊 */
/* 工作区右上角的面板开关：浮在内容之上，不占布局高度 */
QFrame#Capsule {{
    background-color: {CAPSULE_BG};
    border: 1px solid {LINE};
    border-radius: 8px;
}}
QToolButton#CapsuleBtn {{
    background: transparent;
    border: none;
    border-radius: 5px;
    padding: 1px;
}}
QToolButton#CapsuleBtn:hover {{
    background: {CARD};
}}
QToolButton#CapsuleBtn:focus, QToolButton#CapsuleBtn:pressed {{
    background: {CARD};
    border: 1px solid {ACCENT};
    padding: 0;
}}
/* 胶囊上的分隔线与「分屏」按钮 */
QFrame#CapsuleSep {{
    background: {LINE};
    border: none;
}}
QToolButton#CapsuleBtnSplit {{
    background: transparent;
    border: none;
    border-radius: 5px;
    padding: 1px 2px;
    color: {TEXT_DIM};
    font-size: 11px;
}}
QToolButton#CapsuleBtnSplit:hover {{
    background: {CARD};
    color: {TEXT};
}}
/* 面板标题行右侧的小图标按钮（三维的「复位视角」） */
QToolButton#HeadBtn {{
    background: transparent;
    border: none;
    border-radius: 4px;
    padding: 1px;
}}
QToolButton#HeadBtn:hover {{ background: {CARD}; }}
QMenu {{
    background-color: {CARD};
    border: 1px solid {LINE_HI};
    padding: 4px;
}}
QMenu::item {{
    padding: 5px 22px 5px 12px;
    border-radius: 4px;
    color: {TEXT};
}}
QMenu::item:selected {{
    background-color: {ACCENT_DIM};
    color: {ON_ACCENT};
}}
QMenu::item:disabled {{ color: {TEXT_OFF}; background-color: transparent; }}
QMenu::separator {{
    height: 1px;
    background: {LINE};
    margin: 4px 6px;
}}
QMenu::indicator {{
    width: 12px;
    height: 12px;
    margin-left: 6px;
}}

/* --------------------------------------------------------------- 下拉框 */
QComboBox {{
    background-color: {CARD};
    border: 1px solid {LINE};
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 18px;
}}
QComboBox:hover {{ border-color: {LINE_HI}; }}
QComboBox:focus, QComboBox:on {{ border-color: {ACCENT}; }}
QPushButton:focus, QPushButton#Ghost:focus, QPushButton#InlineDisclosure:focus,
QPushButton#Toggle:focus, QToolButton#Recent:focus, QToolButton#OpenFile:focus {{
    border-color: {ACCENT};
}}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox::down-arrow {{
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {TEXT_DIM};
    margin-right: 6px;
}}
WheelSafeComboBox::down-arrow {{ image: none; border: none; }}
WheelSafeSpinBox::up-button, WheelSafeSpinBox::down-button,
WheelSafeDoubleSpinBox::up-button, WheelSafeDoubleSpinBox::down-button {{
    width: 15px;
    background: transparent;
    border: none;
}}
WheelSafeSpinBox::up-arrow, WheelSafeSpinBox::down-arrow,
WheelSafeDoubleSpinBox::up-arrow, WheelSafeDoubleSpinBox::down-arrow {{ image: none; }}
QComboBox QAbstractItemView {{
    background-color: {CARD};
    border: 1px solid {LINE_HI};
    selection-background-color: {ACCENT_DIM};
    outline: none;
}}

/* --------------------------------------------------------------- 数字框 */
QSpinBox, QDoubleSpinBox {{
    background-color: {CARD};
    border: 1px solid {LINE};
    border-radius: 4px;
    padding: 3px 6px;
    font-family: "{MONO_FONT}", Consolas, monospace;
}}
QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}

/* --------------------------------------------------------------- 输入框 */
QLineEdit {{
    background-color: {CARD};
    border: 1px solid {LINE};
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 18px;
    selection-background-color: {ACCENT_DIM};
}}
QLineEdit:hover {{ border-color: {LINE_HI}; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit:read-only {{ color: {TEXT_DIM}; }}

/* ------------------------------------------------------------ 禁用态外观 */
/* 控件被禁用时必须一眼看出来。之前这几个控件的 QSS 没写 :disabled 规则，
   灰掉之后和正常状态几乎一样，结果被当成"坏了、改不动值"。 */
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QLineEdit:disabled, QCheckBox:disabled {{
    color: {TEXT_MUTE};
    background-color: {BG};
    border-color: {LINE};
}}
/* 标签的禁用态要单独写：QSS 里 id 选择器（QLabel#Hint）优先级高于伪类，
   不然 QLabel:disabled 会被 QLabel#Hint 盖掉，置灰看不出来。 */
QLabel:disabled, QLabel#Hint:disabled, QLabel#Value:disabled, QLabel#Status:disabled {{
    color: {TEXT_OFF};
}}
QSlider::sub-page:horizontal:disabled {{ background: {LINE}; }}
QSlider::handle:horizontal:disabled {{ background: {LINE_HI}; }}

/* ---------------------------------------------------------------- 滑块 */
QSlider::groove:horizontal {{
    height: 2px;
    background: {LINE_HI};
    border-radius: 1px;
}}
QSlider::sub-page:horizontal {{
    background: {ACCENT};
    height: 2px;
    border-radius: 1px;
}}
QSlider::handle:horizontal {{
    background: {SLIDER_HANDLE};
    width: 8px;
    height: 8px;
    margin: -4px 0;
    border-radius: 4px;
}}
QSlider::handle:horizontal:hover {{
    background: {ACCENT};
    width: 10px;
    height: 10px;
    margin: -5px 0;
    border-radius: 5px;
}}

/* ---------------------------------------------------------------- 勾选 */
QCheckBox {{ background: transparent; spacing: 6px; color: {TEXT_DIM}; }}
QCheckBox::indicator {{
    width: 13px; height: 13px;
    border: 1px solid {LINE_HI};
    border-radius: 3px;
    background: {CARD};
}}
QCheckBox::indicator:checked {{
    background: {ACCENT};
    border-color: {ACCENT};
}}

/* ---------------------------------------------------------------- 表格 */
QTableView {{
    color: {TEXT};
    background-color: {PANEL};
    alternate-background-color: {TABLE_ALT};
    border: 1px solid {LINE};
    border-radius: 6px;
    gridline-color: {LINE};
    selection-background-color: {ACCENT_DIM};
    selection-color: {ON_ACCENT};
}}
QTableView::item {{ padding: 3px 6px; }}
QTableView::item:selected {{ background-color: {ACCENT_DIM}; color: {ON_ACCENT}; }}
QHeaderView::section {{
    background-color: {CARD};
    color: {TEXT_DIM};
    border: none;
    border-right: 1px solid {LINE};
    border-bottom: 1px solid {LINE};
    padding: 5px 6px;
    font-size: 11px;
    font-weight: 600;
}}
QTableCornerButton::section {{ background-color: {CARD}; border: none; }}

/* ---------------------------------------------------------------- 滚动条 */
QScrollBar:vertical {{
    background: transparent; width: 10px; margin: 0px;
}}
QScrollBar::handle:vertical {{
    background: {LINE_HI}; border-radius: 5px; min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{ background: {ACCENT_DIM}; }}
QScrollBar#SettingsScroll::handle:vertical:disabled {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0px; }}
QScrollBar::handle:horizontal {{
    background: {LINE_HI}; border-radius: 5px; min-width: 24px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0px; width: 0px; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---------------------------------------------------------------- 分割条 */
QSplitter::handle {{ background-color: {LINE}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter::handle:hover {{ background-color: {ACCENT}; }}

/* ---------------------------------------------------------------- 对话框 */
QDialog {{ background-color: {PANEL}; }}

/* ------------------------------------------------- 对话框里的分级子块 */
/* 左侧一条竖线 + 缩进：让人一眼看出这几项是从属于上面那个复选框的，
   不用靠文字说明去解释"勾了才要填" */
QFrame#SubPanel {{
    border: none;
    border-left: 2px solid {LINE_HI};
    background: transparent;
}}
QGroupBox {{
    border: 1px solid {LINE};
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 8px;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    color: {TEXT_DIM};
    font-size: 11px;
}}
QProgressBar {{
    background-color: {CARD};
    border: 1px solid {LINE};
    border-radius: 3px;
    text-align: center;
    color: {TEXT_DIM};
    font-size: {secondary}px;
}}
QProgressBar::chunk {{ background-color: {ACCENT}; border-radius: 2px; }}

/* 剖面右下角的坐标读数（HUD）。浮在图像之上，所以底色要够沉才读得清，
   但保留一点透明度，不至于把同相轴整块盖死。 */
QLabel#HoverHud {{
    background-color: {CAPSULE_BG};
    color: {TEXT};
    border: 1px solid {LINE};
    border-radius: 6px;
    padding: 3px 9px;
    font-size: {secondary}px;
}}
"""


class _WorkspaceStyle(QtWidgets.QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QtWidgets.QStyle.SH_ToolTip_WakeUpDelay:
            return 600
        if hint == QtWidgets.QStyle.SH_ToolTip_FallAsleepDelay:
            return 0
        return super().styleHint(hint, option, widget, returnData)


def apply_theme(app, key: str = DEFAULT_THEME) -> str:
    """启动时装配：Fusion 风格 + 字号 + 指定主题的样式表。返回实际生效的主题键。

    启动时先用默认主题铺一遍（避免窗口还没建好就是一片系统默认灰），主窗口随后
    会按本地记下的偏好再调一次 :func:`set_theme`。
    """
    app.setStyle(_WorkspaceStyle("Fusion"))
    font = QtGui.QFont(UI_FONT, 9)
    if app.platformName() == "windows":
        # The workbench uses cached frames while moving panels. Grayscale
        # antialiasing keeps small labels free of RGB fringes in those frames.
        font.setStyleStrategy(QtGui.QFont.PreferAntialias | QtGui.QFont.NoSubpixelAntialias)
        font.setHintingPreference(QtGui.QFont.PreferNoHinting)
    app.setFont(font)
    return set_theme(key, app)


def mono_font(size: int = 9) -> QtGui.QFont:
    f = QtGui.QFont(MONO_FONT, size)
    f.setStyleHint(QtGui.QFont.StyleHint.Monospace)
    return f


# 导入时就把默认主题装上：模块顶层的那些颜色名（BG/PANEL/TEXT…）与 QSS
# 需要有值，其它模块一 import 就能直接用。
_install(DEFAULT_THEME)


def source_icon(index):
    """数据序号对应的识别色，仅用于界面。"""
    pixmap = QtGui.QPixmap(16, 16)
    pixmap.fill(QtCore.Qt.transparent)
    with QtGui.QPainter(pixmap) as painter:
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(SCREEN_LINES[index % len(SCREEN_LINES)]))
        painter.drawEllipse(3, 3, 10, 10)
    return QtGui.QIcon(pixmap)
