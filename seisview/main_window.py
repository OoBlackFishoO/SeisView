"""主窗口：把读取、切片、三维与显示参数装配成一条完整工作流。

交互主线
--------
打开文件 → 选变量 → 确认轴序 → 体数据入位：
三维面板先给整体印象，剖面面板给剖面细节，波形面板给单道细节；
在三维面上点一下或在剖面上点一下，都能把当前 (S, R, T) 位置传下去。

多数据对比
----------
最多载入四份兼容数据，前三幅剖面并排，四幅剖面可切换 2 × 2 和 1 × 4 排列，
设置面板里的「多数据对比」卡片负责切换当前数据、决定是否同步剖面参数与目标道；
单道波形面板把各数据源的同一条道用不同颜色叠在一起比较。

面板布局
--------
右栏是"设置面板"：最左边一条**常驻图标轨道**（停靠图标 → 已加入侧边栏的分组图标 →
⇕ 一键收放这些分组 → 齿轮打开「窗口设置」），右边是内容区。收起整栏后只剩轨道，
图标位置不变，本身就是内容的索引；哪些分组出现在这里由齿轮里的勾选决定。

左侧工作区里三块内容面板（剖面 / 单道波形 / 三维）装在同一棵 splitter 树里 ——
开关某一块只是把尺寸插值过去（190ms、绝不 reparent），所以三维的 GL 上下文与剖面的
视野都不会被重置。排版一共**七个具体摆法**：

* **三块全开**时才谈"怎么排"，四套，各自钉住一块：
  ``B 主+侧+底``（**默认**：两块在上排左右并排，单道永远在底部通栏）、
  ``A 左叠右``（两块在左列上下叠放，三维永远在右边一列）、
  ``BT 单道在上``（B 的镜像：单道顶部通栏，两块在下排左右并排）、
  ``AL 三维在左``（A 的镜像：三维在左边一列，两块在右列上下叠放）。
  刻意不做"三段纵向 / 三列并排"：三维挤进细列、波形挤进细列都只会变成一块没法看的东西。
* **只有两块**时方向由"哪两块"直接决定（剖面+三维 → 左右；单道+三维 → 上下、三维在上；
  剖面+单道 → 上下、剖面在上），不再让用户选方向。

入口是工作区**右上角那枚悬浮胶囊**（不占布局高度）：① 单道 ② 剖面 ③ 三维三个图标是
**纯开关**（亮=在显示、暗=已收起，点一下只做这一件事，含义与当前状态无关）；「⇄」
在既定方向里翻转先后。默认位置在「窗口设置 → 默认布局」中保存，复位按钮恢复默认位置。
快捷键 1/2/3 独看、Tab 循环。拖动面板标题预览布局，组内拖动调整数据顺序。
松手仅提交有效落点，Esc 取消。拖动调整布局不会改变主窗口尺寸。

拖入文件
--------
把数据文件拖进窗口即导入：还没数据就直接载入；已经有数据时弹一个意图确认框 ——
形状与当前数据相同就给「对比 / 替换 / 取消」，不同就给「替换 / 取消」，
已达对比上限则提示后只给「替换当前激活的一份 / 取消」。一次拖多个文件时，
第一个照流程走，后面同形状的自动追加为对比数据。

主题
----
配色主题（深蓝 / 极夜黑 / 纸白 / 高对比 / 跟随系统）从左侧轨道的齿轮里进
（见 :meth:`MainWindow.open_preferences`）。切换是**运行时**的：装上新调色板、
重装样式表，再把"按当时颜色现画"的东西重刷一遍（图标、pyqtgraph 画布与图例、
三维 GL 底、控件自带的行内样式），见 :meth:`MainWindow._refresh_theme_widgets`。

两条界线在主题里也是硬规则：**屏幕跟着主题走**（含屏幕曲线用的数据识别色 ——
浅色主题配深色线）；**导出图永远是论文白底**，不随主题变（``style.PAPER_*``）。
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import APP_NAME, __version__
from .about import show_about
from . import calibration, icons, loaders, session, style, view2d
from .section_grid import SectionGrid
from .motion import ToolButton, Menu
from .workbench import SourceTitle, Workbench, welcome, open_button, display_state, prepare_display_limits
from . import instances, tasks
from .app_state import DisplaySettings, WorkspaceState
from .dataset_service import DatasetService, restore_sources
from .docking import DockingController
from .display_pipeline import DisplayPipeline
from .workspace_render import WorkspaceRenderer
from .workspace_probe import SectionProbe, amplitude
from .volume_faces import VolumeFaces
from .playback import Playback
from .layout_config import CAPSULE_KEY
from .layout_engine import LayoutEngine
from .figure_options import DEFAULT_LINE_STYLES
from .loaders import LoadError
from .models import MAX_DATASETS, Dataset, refresh_names
from .settings_cards import SettingsCards, confirm_scale_overrides
from .sidebar import SidebarController
from .view2d import SlicePanel
from .view_trace import TraceView
from .volume import (SLICE_LABELS, SeisVolume, can_render_face, compare_plan,
                     compare_refusal, compare_summary, volume_rank)
from .workspace import CompactReading, Workspace, WorkspaceStatus, pane_header
from .widgets import (ActionButton, FoldCard, ImportIntentDialog,
                      PanelCapsule, ValueLabel, WheelSafeSpinBox, make_panel)

AXIS_TITLES = {"shot": "炮点 S", "recv": "检波器 R", "time": "时间 T"}

# 左栏的收起状态与分组展开状态会被记住（下次启动还原）。
# 设 SEISVIEW_NO_PERSIST=1 可以关掉，方便反复做"全新启动"的测试。
_PERSIST_UI = not os.environ.get("SEISVIEW_NO_PERSIST")
_LOG = logging.getLogger("seisview.window")

# 分屏摆法、面板次序、胶囊键与贴边判定常量见 layout_config.py


class MainWindow(QtWidgets.QMainWindow):
    # 期望尺寸 / 可接受的最小尺寸。实际会按屏幕可用区域收窄，见 _place_window。
    # 开场刻意小一点：这时还没有数据，画面里只有"拖文件进来"的引导；
    # 之后总窗口尺寸由 _fit_window_to_layout 按**当前排版**与数据规模随时重算。
    DESIRED_SIZE = (1080, 740)
    # 可接受的最小尺寸：只是窗口管理器层面的兜底。**自动适配排版时不用它** ——
    # 那里用的是"当前组合真正需要的最小尺寸"，这样窗口才能缩到与数据形状相称的大小。
    MIN_SIZE = (700, 480)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新工作区")
        self.router = None
        # A cancelled startup import must not erase the previous workspace.
        self._preserve_session = True
        self._cleared = None
        self._session_id = str(time.time_ns())
        from .recovery import Recovery
        self.recovery = Recovery(self)

        # ---------------------------------------------------------- 状态
        self.datasets: list[Dataset] = []
        self.active = 0
        self.src_path = ""                  # 变量表里当前列出的文件
        self.pipeline = DisplayPipeline()   # 色标、AGC、缓存与统计
        self.renderer = WorkspaceRenderer(self)
        self.probe = SectionProbe(self)
        self.playback = Playback(self)
        self.dataset_service = DatasetService(self)
        self._export_service = None
        self._analysis = None
        self._pending_analysis = None
        self._analysis_loader = None
        self._open_when_ready = False
        self._requested_tool = None
        self._requested_example = False
        self._prepare_analysis = QtCore.QTimer(self, singleShot=True)
        self._prepare_analysis.timeout.connect(self._prepare_analysis_step)
        self.workspace_state = WorkspaceState(    # 分屏布局与面板停靠状态
            content_shown={"slice": True, "trace": False, "right": False},
            pair_order=["slice", "right"],
            layout_preset="B",
        )
        self.layout_engine = LayoutEngine(self)
        self.docking = DockingController(self)
        self.sidebar = SidebarController(self)
        self.settings_cards = SettingsCards(self)
        self._clim_scale = 1.0              # 色标半窗宽的倍数（对比度滑块的换算结果）
        self.panels: list[SlicePanel] = []
        # 线型按"数据顺序槽位"保存（1→黑实、2→红实、3→蓝虚），与数据份数无关：
        # 删掉中间某份数据后，剩下的会顶到前面的槽位，配色跟着"从左到右"走。
        self.line_styles: list[tuple[str, str]] = list(DEFAULT_LINE_STYLES)
        # 双击复位的“撤销一次取道”：第一次 release 已经改过位置，双击时还原
        self._pick_undo: dict | None = None
        # 用户手动 resize 后的尺寸锚：切换构图不再主动缩小（见 _fit_window_to_layout）
        self._user_size: tuple[int, int] | None = None
        self._auto_resize_depth = 0        # 程序化改窗口尺寸时加锁，不写入用户锚
        # 最大化 / 全屏前的窗口几何；退出全屏时显式恢复它（见 changeEvent）
        self._pre_big_geometry: QtCore.QRect | None = None
        self._left_animating = False       # 侧栏收展动画中：窗口尺寸由动画驱动
        self._region_sizes: dict[str, list[int]] = {}
        # 拖动绿线时三维切片跟随：合并高频刷新，避免每个像素都重算三个面
        self._face_timer = QtCore.QTimer(self)
        self._face_timer.setSingleShot(True)
        self._face_timer.timeout.connect(self._refresh_faces)
        # 左栏的收起状态（三维面板的显隐由 _content_shown 统一管）
        self._region_shown: dict[str, bool] = {"left": True}

        # ---- 右侧工作区：三块内容面板（剖面 / 单道波形 / 三维）的显隐状态 + 排版。
        # 胶囊上三个图标是**纯开关**（亮=在显示、暗=已收起），含义与当前状态无关；
        # 「只看一块」由快捷键 1/2/3、Tab 承担。
        # 三块装在同一棵 splitter 树里，开关只是把尺寸插值过去（不 reparent）；
        # 换摆法才重建 splitter 树（三块容器本身不销毁）。
        # ``_pair_order`` 是"可换序那两块"的先后：三块时是没被钉住的两块（B 里
        # 剖面/三维、A 里 剖面/单道），两块时就是这两块；「⇄」只翻转它们。
        self._content_shown: dict[str, bool] = {"slice": True, "trace": False,
                                                "right": False}
        self._pair_order: list[str] = ["slice", "right"]
        self._layout_preset = "B"          # 三块摆法 B / A / BT / AL；两块时由"哪两块"决定
        # 用户配置的默认布局。是否在导入文件时显示三维视图单独保存。
        #   _default3_key   "" | "B" | "A" | "BT" | "AL"（空 = 内置 B）
        #   _default3_order 三块构图里"可换序那两块"的先后（空 = 内置 three_free_pair）
        #   _pair_defaults  两块构图每组合各自的先后，键 "SR"/"TR"/"ST"（缺 = 内置 PAIR_LAYOUT）
        self._show_3d_on_open = False
        self._default3_key = ""
        self._default3_order: tuple = ()
        self._pair_defaults: dict[str, tuple] = {}
        self._suppress_window_resize = False   # 换摆法时先别动窗口，交给 _animate_layout_change
        self._window_target: tuple[int, int] | None = None    # 最近一次算出的目标窗口尺寸
        self._layout_anim: QtCore.QVariantAnimation | None = None
        self._three_auto_closed = False    # 三维是被"二维数据"自动收起的
        self._is_2d = False                # 当前数据集是不是二维（ns == 1）
        self._is_1d = False                # 当前数据集是不是单道（ns == nr == 1）
        self._size_anims: dict[int, QtCore.QVariantAnimation] = {}
        # 树里的分割器；三块容器与叶子模态见 _build_work_tree
        self._tree: dict | None = None
        self._tree_splitters: list[QtWidgets.QSplitter] = []
        # 拖动手势：标题行 → 被拖走的面板；以及一次拖动过程中的临时状态
        self._drag_watch: dict[QtWidgets.QWidget, QtWidgets.QWidget] = {}
        self._drag: dict | None = None
        self._import_busy = False          # 拖入导入进行中（读文件 / 弹意图框）
        self._restoring = False            # 正在还原上次会话（此间不写会话，免得存成半截）
        self._relocating = None
        self._pending_entry = None
        self._pending_var_key: str | None = None   # 从「最近」打开时指定要载入的变量
        # 左栏状态（先从本地记的设置里读回来，再建界面）
        # 设置默认进注册表；设了 SEISVIEW_SETTINGS 就改用指定的 INI ——
        # 便携版（放 U 盘里带着走）和跨进程测试都需要这个口子。
        self._settings = instances.settings()
        self._left_min_w = self.LEFT_MIN_W   # 建完卡片后按内容实测再校正（见 _sync_left_min_width）
        self._group_expanded: dict[str, bool] = dict(self.GROUP_DEFAULT)
        # 加入侧边栏轨道的分组（齿轮里勾选的那几组）；默认全部加入
        self._rail_keys: list[str] = list(self.GROUP_ORDER)
        self._active_group: str | None = None    # 轨道上高亮的那一组（跳转后短暂点亮）
        self._theme_key = style.DEFAULT_THEME        # 主题选择（可为 "system"＝跟随系统）
        self._scheme_hook = None            # "跟随系统"时挂上的 colorSchemeChanged 连接
        self._group_anim: QtCore.QVariantAnimation | None = None
        self._group_anim_busy = False       # 批量收放中（外部驱动，单卡动画让位）
        self.panel_holders: list[QtWidgets.QWidget] = []
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        # 刷新键的"绕一圈"动画（见 LayoutEngine._animate_reset_button）
        self._reset_anim: QtCore.QVariantAnimation | None = None
        # 对比度拖动合并刷新：滑杆每移一格都会发 valueChanged，逐次全量重绘会明显卡顿
        self._clim_timer = QtCore.QTimer(self)
        self._clim_timer.setSingleShot(True)
        self._clim_timer.setInterval(16)
        self._clim_timer.timeout.connect(self._apply_contrast)

        self._place_done = False
        self._load_ui_state()              # 先把上次的左栏状态读回来，再照着建界面
        # 主题也先装上：界面要在**正确的调色板**下建出来，免得开场闪一下默认配色
        style.compact = self._compact
        style.set_theme(self._theme_key, QtWidgets.QApplication.instance())
        self._build_ui()
        self._sync_color_scheme_hook()     # 选了"跟随系统"就跟着系统深浅走
        self._place_window()

        # 快捷键：键盘党最常用的两个
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+O"), self, self.open_file)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+N"), self, lambda: self.new_window())
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+E"), self, self.export_volume)
        self.setAcceptDrops(True)

    # ------------------------------------------------------------ 便捷访问
    @property
    def vol(self) -> SeisVolume | None:
        """当前（激活的）数据体。"""
        return self.datasets[self.active].vol if self.datasets else None

    @property
    def pos(self) -> dict:
        """当前数据的切片位置。"""
        return self.datasets[self.active].pos if self.datasets else {}

    @property
    def mode(self) -> str:
        return self.datasets[self.active].mode if self.datasets else "shot"

    @mode.setter
    def mode(self, value: str) -> None:
        if self.datasets and value in SLICE_LABELS:
            self.datasets[self.active].mode = value

    # ---------------------------------------------------------- 维度相容
    # 对比组允许维度不同（三维 + 二维剖面、二维 + 单道），于是"跟谁走"需要一条
    # 明确规则：**基准数据 = 维度最高的那一份**（并列时优先当前数据）。三维面板、
    # 窗口尺寸与默认排版都跟它走 —— 否则激活到低维那份时，三维面板会变成一块
    # 压扁的立方体。
    @property
    def reference_index(self) -> int:
        if not self.datasets:
            return 0
        return max(range(len(self.datasets)),
                   key=lambda i: (volume_rank(self.datasets[i].vol), i == self.active, -i))

    @property
    def reference_vol(self) -> SeisVolume | None:
        return self.datasets[self.reference_index].vol if self.datasets else None

    def compare_plan(self):
        """当前这组数据的对比方案（能切哪些面、谁能出剖面、能不能叠波形）。"""
        return compare_plan([d.vol for d in self.datasets])

    def render_slots(self) -> tuple[int, ...]:
        """当前模式下**能出剖面**的数据下标；其余数据只进单道波形面板。"""
        if not self.datasets:
            return ()
        return self.compare_plan().render.get(self.mode, ())

    def _shown_pos(self, mode: str) -> int:
        """同步播放以该轴最长的数据为准，避免在较短数据的最后一片卡住。"""
        if not self.datasets:
            return 0
        ds = self.datasets[self.active]
        if self.chk_sync.isChecked():
            active = ds
            ds = max(self.datasets, key=lambda item: (item.vol.slice_index_range(mode), item is active))
        return int(ds.pos[mode])

    # --------------------------------------------------- 显示管线兼容视图
    # 外部（现有测试）仍按原字段名读取；真实状态由 DisplayPipeline 持有。
    @property
    def _clims(self) -> list[tuple[float, float]]:
        return self.pipeline.clims

    @property
    def _raw_cache(self) -> dict:
        return self.pipeline.raw_cache

    @property
    def _stats(self) -> dict:
        return self.pipeline.stats

    @property
    def _clim(self) -> tuple[float, float]:
        return self.pipeline.active_clim

    # --------------------------------------------------- 工作区状态兼容视图
    @property
    def _user_size(self):
        return self.workspace_state.user_size

    @_user_size.setter
    def _user_size(self, value):
        self.workspace_state.user_size = value

    @property
    def _region_shown(self):
        return self.workspace_state.region_shown

    @_region_shown.setter
    def _region_shown(self, value):
        self.workspace_state.region_shown = value

    @property
    def _content_shown(self):
        return self.workspace_state.content_shown

    @_content_shown.setter
    def _content_shown(self, value):
        self.workspace_state.content_shown = value

    @property
    def _pair_order(self):
        return self.workspace_state.pair_order

    @_pair_order.setter
    def _pair_order(self, value):
        self.workspace_state.pair_order = value

    @property
    def _layout_preset(self):
        return self.workspace_state.layout_preset

    @_layout_preset.setter
    def _layout_preset(self, value):
        self.workspace_state.layout_preset = value

    @property
    def _default3_key(self):
        return self.workspace_state.default3_key

    @_default3_key.setter
    def _default3_key(self, value):
        self.workspace_state.default3_key = value

    @property
    def _default3_order(self):
        return self.workspace_state.default3_order

    @_default3_order.setter
    def _default3_order(self, value):
        self.workspace_state.default3_order = value

    @property
    def _pair_defaults(self):
        return self.workspace_state.pair_defaults

    @_pair_defaults.setter
    def _pair_defaults(self, value):
        self.workspace_state.pair_defaults = value

    @property
    def _size_mode(self):
        return self.workspace_state.size_mode

    @_size_mode.setter
    def _size_mode(self, mode):
        self.workspace_state.size_mode = mode if mode in ("smart", "auto", "fixed") else "smart"

    @property
    def _follow_layout(self):
        return self._size_mode != "fixed"

    @_follow_layout.setter
    def _follow_layout(self, value):
        self._size_mode = "smart" if value else "fixed"

    def _restore_recommended_size(self):
        self._user_size = None
        if self.isMaximized() or self.isFullScreen():
            return
        previous = self._size_mode
        try:
            self._size_mode = "auto"
            if self.datasets:
                self._relayout_content(animate=False)
            else:
                self._resize_keeping_anchor(*self._default_window_size())
            self._ensure_on_screen()
        finally:
            self._size_mode = previous

    @property
    def _window_target(self):
        return self.workspace_state.window_target

    @_window_target.setter
    def _window_target(self, value):
        self.workspace_state.window_target = value

    @property
    def _three_auto_closed(self):
        return self.workspace_state.three_auto_closed

    @_three_auto_closed.setter
    def _three_auto_closed(self, value):
        self.workspace_state.three_auto_closed = value

    @property
    def _is_2d(self):
        return self.workspace_state.is_2d

    @_is_2d.setter
    def _is_2d(self, value):
        self.workspace_state.is_2d = value

    @property
    def _is_1d(self):
        return self.workspace_state.is_1d

    @_is_1d.setter
    def _is_1d(self, value):
        self.workspace_state.is_1d = value

    def _place_window(self) -> None:
        """按目标屏幕的可用区域定初始尺寸与位置。

        多屏 + 混合缩放的坑：副屏可能只有 1463×866 的逻辑可用区域（1.75 倍缩放），
        一旦写死的初始尺寸比它还大，窗口管理器居中后四条边全在屏幕外，
        标题栏跑到屏幕上方就再也拖不回来了。所以初始尺寸必须按目标屏幕的
        可用区域收窄，并用 setGeometry 显式摆到屏幕内（而不是听天由命）。
        """
        gui = QtGui.QGuiApplication
        screen = (gui.screenAt(QtGui.QCursor.pos())
                  or gui.primaryScreen() or self.screen())
        if screen is None:
            self.resize(*self.DESIRED_SIZE)
            return
        avail = screen.availableGeometry()
        w, h = self._size_for_screen(avail)
        # 最小尺寸也不能超过屏幕，否则照样缩不进屏幕里
        self.setMinimumSize(min(self.MIN_SIZE[0], w), min(self.MIN_SIZE[1], h))
        self._auto_resize_depth += 1
        try:
            self.setGeometry(avail.left() + max(0, (avail.width() - w) // 2),
                             avail.top() + max(0, (avail.height() - h) // 4),
                             w, h)
        finally:
            self._auto_resize_depth -= 1

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if not self._place_done:
            # 标题栏和边框的尺寸只有 show 之后才拿得到，所以此时再精确校正一次
            self._place_done = True
            if self.windowHandle():
                self.windowHandle().screenChanged.connect(self._screen_changed)
            QtCore.QTimer.singleShot(0, self._first_layout)

    def _screen_changed(self, screen):
        if screen and self.isVisible() and not (self.isMaximized() or self.isFullScreen()):
            self._ensure_on_screen()

    def _first_layout(self) -> None:
        """窗口真正显示之后再来一遍：此时 splitter 的尺寸才是真实像素，
        按它算出来的分栏比例才不会一开场就偏掉（不带动画，免得开场抖一下）。"""
        self._ensure_on_screen()
        self._relayout_content(animate=False)
        # 上次退出时左栏如果是收起的，这里**直接落到收起的终态**（不带动画）。
        # 不能调 _set_region_visible(False)：它开头有"状态没变就直接 return"的短路，
        # 而这里 _region_shown 早就是 False 了 —— 短路之后 left_content 根本没被隐藏，
        # 只被压成十几像素的一条，于是**启动时侧边栏位置会露出半截内容、它的竖向滚动条
        # 还压在图标轨道上**；打开一次设置面板再关掉才恢复正常（用户看到的就是这个）。
        if not self._region_shown.get("left", True):
            self.left_wrap.setMinimumWidth(self.LEFT_RAIL_W)
            self.left_wrap.setMaximumWidth(self.LEFT_RAIL_W)
            self._pin_left_rail()
            self._sync_rail()

    def _default_window_size(self) -> tuple[int, int]:
        """刚打开软件时用的窗口尺寸（与 _place_window 同一套屏幕余量口径）。"""
        gui = QtGui.QGuiApplication
        screen = self.screen() or gui.primaryScreen()
        if screen is None:
            return self.DESIRED_SIZE
        return self._size_for_screen(screen.availableGeometry())

    def _size_for_screen(self, avail):
        # Reserve the window frame even on short high-DPI laptop screens.
        return (min(self.DESIRED_SIZE[0], max(320, int(avail.width() * .92))),
                min(self.DESIRED_SIZE[1], max(240, int(avail.height() * .92))))

    def _ensure_on_screen(self) -> None:
        """把整个窗口（含标题栏与边框）校正到当前屏幕的可用区域内。"""
        screen = self.screen() or QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        geo, frame = self.geometry(), self.frameGeometry()
        lm = geo.left() - frame.left()          # 左边框宽
        tm = geo.top() - frame.top()            # 标题栏高
        rm = frame.right() - geo.right()        # 右边框宽
        bm = frame.bottom() - geo.bottom()      # 下边框高
        max_w = max(320, avail.width() - lm - rm)
        max_h = max(240, avail.height() - tm - bm)
        w, h = min(geo.width(), max_w), min(geo.height(), max_h)
        self._auto_resize_depth += 1
        try:
            self.setMinimumSize(min(self.MIN_SIZE[0], max_w),
                                min(self.MIN_SIZE[1], max_h, max(240, avail.height()-40)))
            self.setGeometry(
                max(avail.left() + lm, min(geo.left(), avail.right() + 1 - w - rm)),
                max(avail.top() + tm, min(geo.top(), avail.bottom() + 1 - h - bm)),
                w, h)
        finally:
            self._auto_resize_depth -= 1

    # --------------------------------------------------- 位置锚点（auto-fit 不搬窗口）
    def _frame_anchor(self) -> QtCore.QPoint:
        """当前窗口**外框**的左上角 —— 改尺寸时以它为锚点。"""
        return self.frameGeometry().topLeft()

    def _client_offset(self) -> QtCore.QPoint:
        """客户区相对外框的偏移（标题栏高度 + 左边框宽度）。"""
        return self.geometry().topLeft() - self.frameGeometry().topLeft()

    def _resize_keeping_anchor(self, w: int, h: int,
                               anchor: QtCore.QPoint | None = None) -> None:
        """改窗口尺寸，但**外框左上角不动**。

        auto-fit 只该改大小，绝不该搬窗口 —— 原先直接调 ``resize``，尺寸一变 Qt 就
        重算外框与客户区的偏移，位置被当成"尺寸的副产品"每帧重算，于是每点一次胶囊
        窗口就往左上挪一个边框宽度（离屏 2px，真机是标题栏+边框），累积成"一步步
        跑到屏幕上方"。这里改成以改尺寸之前的外框左上角为准落回去。
        """
        if anchor is None:
            anchor = self._frame_anchor()
        off = self._client_offset()
        self._auto_resize_depth += 1
        try:
            self.setGeometry(anchor.x() + off.x(), anchor.y() + off.y(),
                             max(1, int(w)), max(1, int(h)))
        finally:
            self._auto_resize_depth -= 1

    def _restore_anchor(self, anchor: QtCore.QPoint | None) -> None:
        """把外框左上角拉回 ``anchor``（改尺寸过程中可能被隐式 resize 挪走）。"""
        if anchor is None or not self.isVisible():
            return
        if self.frameGeometry().topLeft() == anchor:
            return
        off = self._client_offset()
        self._auto_resize_depth += 1
        try:
            self.setGeometry(anchor.x() + off.x(), anchor.y() + off.y(),
                             self.width(), self.height())
        finally:
            self._auto_resize_depth -= 1

    # ================================================================== 界面
    def _build_ui(self) -> None:
        root = QtWidgets.QWidget()
        self.setCentralWidget(root)
        outer = QtWidgets.QVBoxLayout(root)
        outer.setContentsMargins(10, 10, 10, 8)
        outer.setSpacing(8)
        # 状态栏先建：中间的折叠逻辑在构造期就会往状态栏写提示，得先有它
        statusbar = self._build_statusbar()
        outer.addWidget(self._build_topbar())

        # 结构：左边"设置栏（图标轨道 + 内容区）" ｜ 右侧工作区。
        # 工作区里再按预设自由组合三块内容面板（剖面/单道上下，三维与它们左右）。
        self.body_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        self.body_split.setChildrenCollapsible(False)
        self.body_split.addWidget(self._build_left())
        self.workspace = self._build_workspace()
        self.body_split.addWidget(self.workspace)
        self.body_split.setStretchFactor(0, 0)
        self.body_split.setStretchFactor(1, 1)
        self.body_split.setSizes([self._left_min_w, 1190])
        self.slice_empty = welcome(self)
        outer.addWidget(self.slice_empty, 1)
        outer.addWidget(self.body_split, 1)
        outer.addWidget(statusbar)

        # 初始排版：只有剖面（单道与三维默认收起，不带动画，免得开场抖一下）
        self._relayout_content(animate=False)
        self._sync_panel_chips()
        self._sync_empty_hint()

    # ------------------------------------------------------------ 工作区
    def _build_workspace(self) -> Workspace:
        """右侧工作区 = 三块内容面板的容器 + 悬浮在右上角的胶囊。

        三块容器（剖面 / 单道 / 三维）**先各自建好**，再由 :meth:`_build_work_tree`
        按当前分屏方式把它们装进不同的 splitter 树里。这样切分屏方式只动 splitter，
        容器和里面的视图一律不动（三维的 GL 上下文、剖面面板的视野都不会被重置）。
        """
        wrap = Workspace()
        v = QtWidgets.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self._build_slice()
        self._build_trace()
        self._build_right()
        # 三块容器都允许被压到 0：单视图/分屏切换就是"把尺寸插值到 0"。
        for w in (self.slice_holder, self.slice_wrap,
                  self.trace_holder, self.right_holder):
            w.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                            QtWidgets.QSizePolicy.Policy.Ignored)

        self.work_host = QtWidgets.QWidget()
        self._work_host_layout = QtWidgets.QVBoxLayout(self.work_host)
        self._work_host_layout.setContentsMargins(0, 0, 0, 0)
        self._work_host_layout.setSpacing(0)
        v.addWidget(self.work_host, 1)
        self.tools = Workbench(self)
        self.tools.persist = _PERSIST_UI
        v.addWidget(self.tools)
        self.tools.hide()
        self._build_work_tree()

        # 胶囊：浮层，不进布局
        self.capsule = PanelCapsule(wrap)
        for kind, btn in self.capsule.buttons.items():
            key = CAPSULE_KEY[kind]
            # 单击 = 纯开关（显示↔收起）
            btn.clicked.connect(lambda _c=False, k=key: self._toggle_content(k))
        self.capsule.swap_btn.clicked.connect(self._swap_main)
        self.capsule.grid_btn.clicked.connect(self.section_grid.switch_layout)
        self.capsule.reset_btn.clicked.connect(self.reset_panel_layout)
        wrap.capsule = self.capsule
        wrap.place_capsule()
        self._sync_reset_entry()

        # 三块面板的标题行都挂上拖动：剖面拖的是**整个剖面区域**（组），
        # 单道/三维拖的是各自的面板。对比时组内每幅剖面另有“只换序”的手势。
        self._watch_drag(self.slice_header, self.slice_wrap)
        self._watch_drag(self.trace_header, self.trace_frame)
        self._watch_drag(self.right_header, self.right_frame)

        # 三块标题行右端各留一个"可伸缩的空白"：右上角那一块要给悬浮胶囊让位，
        # 否则标题行右侧的读数会被盖住（见 _sync_header_pads）。
        self._head_pads: dict[str, QtWidgets.QSpacerItem] = {}
        for key, head in (("slice", self.slice_head), ("trace", self.trace_head),
                          ("right", self.right_head)):
            item = QtWidgets.QSpacerItem(0, 0, QtWidgets.QSizePolicy.Policy.Fixed,
                                         QtWidgets.QSizePolicy.Policy.Minimum)
            head.addSpacerItem(item)
            self._head_pads[key] = item
        return wrap

    # ---------------------------------------------------------------- 顶栏
    def _build_topbar(self) -> QtWidgets.QFrame:
        bar, lay = make_panel()
        lay.setContentsMargins(14, 10, 12, 10)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        bar.setObjectName("Chrome")
        from .identity import WaveMark
        row.addWidget(WaveMark())
        title = self.brand_label = QtWidgets.QLabel("SeisView")
        title.setObjectName("Title")
        row.addWidget(title)
        self.version_label = ActionButton(f"v{__version__}")
        self.version_label.setObjectName("Version")
        self.version_label.setCursor(QtCore.Qt.PointingHandCursor)
        self.version_label.setAccessibleName(f"关于 SeisView v{__version__}")
        self.version_label.setToolTip("关于 SeisView · 更新日志与检查更新")
        self.version_label.clicked.connect(lambda: show_about(self))
        row.addWidget(self.version_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(4)

        self.file_label = SourceTitle("")
        self.file_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                      QtWidgets.QSizePolicy.Policy.Preferred)
        self.file_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.file_label.setObjectName("SourceName")
        row.addWidget(self.file_label, 1)

        from .tool_finder import FinderButton
        self.btn_find = FinderButton(self)
        row.addWidget(self.btn_find)
        self.btn_open = open_button(self)

        # 「最近」：下拉菜单里是最近打开过的文件；会话恢复的开关也放在这个菜单底部
        self.btn_recent = ToolButton()
        self.btn_recent.setText("最近")
        self.btn_recent.setObjectName("Recent")
        self.btn_recent.setMinimumWidth(64)
        self.btn_recent.setPopupMode(
            QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        from .recent_files import RecentMenu
        self.recent_menu = RecentMenu(self)
        self.project_menu = Menu("最近绘图工程", self.btn_recent)
        self.session_menu = Menu("恢复独立工作区", self.btn_recent)
        # 默认是关的：不开的话下面 setToolTip 设的完整路径根本不会显示
        self.recent_menu.setToolTipsVisible(True)
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self.btn_recent.setMenu(self.recent_menu)

        self.btn_clear = ActionButton("清空数据")
        self.btn_clear.setObjectName("ClearData")
        self.btn_clear.setMinimumWidth(66)
        self.btn_clear.hide()
        self.btn_clear.clicked.connect(self.clear_data)

        self.btn_export = ActionButton("导出 / 转换")
        self.btn_export.setObjectName("Primary")
        self.btn_export.setMinimumWidth(104)
        self.btn_export.setEnabled(False)
        self.btn_export.hide()
        self.btn_export.clicked.connect(self.export_volume)

        row.addWidget(self.btn_open)
        row.addWidget(self.btn_recent)
        self.welcome_settings = ActionButton("设置")
        self.welcome_settings.setObjectName("Ghost")
        self.welcome_settings.clicked.connect(self.open_preferences)
        row.addWidget(self.welcome_settings)
        row.addWidget(self.btn_clear)
        self.focus_action = QtGui.QAction(self)
        self.focus_action.setCheckable(True)
        self.focus_action.toggled.connect(lambda on: self.tools.focus_view(on))
        QtGui.QShortcut(QtGui.QKeySequence("F8"), self,
                        lambda: self.focus_action.toggle() if self.datasets else None)
        self.btn_analysis = ActionButton("分析")
        self.btn_analysis.setObjectName("Ghost")
        self.btn_analysis.setToolTip("打开分析窗口  ·  F6")
        self.btn_analysis.clicked.connect(self.open_analysis)
        self.btn_analysis.hide()
        QtGui.QShortcut(QtGui.QKeySequence("F6"), self, self.open_analysis)
        row.addWidget(self.btn_analysis)
        row.addWidget(self.btn_export)
        lay.addLayout(row)
        return bar

    def _fit_topbar(self):
        # Preserve room for the active file at narrow widths. The wave mark
        # remains visible if a wide fallback font leaves no space for the name.
        empty = not self.datasets
        self.btn_find.fit_width(self.width())
        self.version_label.setVisible(empty or self.width() >= 810)
        self.brand_label.setVisible(empty or self.width() >= 650 + self.brand_label.sizeHint().width())

    # ------------------------------------------------------------ 左侧控制
    # 分组顺序 = 使用链路：拿到数据 → 决定切哪一刀 → 决定怎么画 → 决定怎么比。
    # 「波形」与「对比」属于"要用时才找"的组，默认收起。
    GROUP_ORDER = ("data", "cut", "density", "wave", "compare")
    GROUP_TITLES = {"data": "数据", "cut": "切片方向", "density": "剖面显示",
                    "wave": "波形", "compare": "对比"}
    GROUP_DEFAULT = {"data": True, "cut": True, "density": True,
                     "wave": False, "compare": False}
    # 「最近」菜单里名字的最大宽度（像素）：再长就中间省略，完整路径看工具提示
    RECENT_NAME_W = 400
    RECENT_KEY_W = 260
    # 左栏最左侧那条常驻图标轨道的宽度
    LEFT_RAIL_W = 38
    # 左栏的宽度下限/上限（下限太窄会让并排的控件把滚动区撑出横向滚动条）
    LEFT_MIN_W = 256
    LEFT_MAX_W = 430
    # 内容宽度 = 左栏宽 − 竖向滚动条 − 内容右边距
    # （竖向滚动条按 24 留余量：滚动条宽度随样式变化，多留一点免得贴着边界出横条）
    LEFT_CHROME_W = 24 + 6

    def _build_left(self) -> QtWidgets.QWidget:
        """展开时显示控制面板，收起时切换为分组快捷图标。"""
        wrap = QtWidgets.QWidget()
        wrap.setMinimumWidth(self.LEFT_MIN_W)     # 建完卡片后按内容实测再校正一次
        wrap.setMaximumWidth(self.LEFT_MAX_W)
        # 横向尺寸策略设成 Ignored：让 splitter 完全说了算。否则左栏内容的
        # minimumSizeHint（约 113px）会在展开动画的前半段把宽度顶住，前几帧
        # 几乎不动、后面突然窜上去 —— 看着就不顺。
        wrap.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Preferred)
        h = QtWidgets.QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(self._build_rail())
        self.rail.hide()

        content = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(content)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addWidget(self.sidebar.build_header())
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        # 侧边栏**不该有横向滚动条**：整栏本来就能收起/展开，横向滚动在这里没有意义，
        # 而且它会随载入过的数据名越来越宽（见 WheelSafeComboBox）。两道保险：
        #   1) 里层横向策略设成 Ignored —— 滚动区就按可视宽度给它，不会要求更宽；
        #   2) 横向滚动条直接关掉。
        # 内容本身放得下由 _sync_left_min_width 保证（它把左栏下限按内容实测钉好）。
        scroll.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 固定滚动条槽位，分组展开、AGC 或手动色限切换时不改变整列宽度。
        scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        scroll.verticalScrollBar().setObjectName("SettingsScroll")
        self.left_body = scroll
        inner = QtWidgets.QWidget()
        inner.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                            QtWidgets.QSizePolicy.Policy.Preferred)
        col = QtWidgets.QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 6, 12)
        col.setSpacing(0)
        inner.setObjectName("LeftSurface")
        content.setObjectName("LeftSurface")

        self.cards: dict[str, FoldCard] = {}
        for key in self.GROUP_ORDER:
            card = FoldCard(self.GROUP_TITLES[key],
                            expanded=self._group_expanded.get(key,
                                                              self.GROUP_DEFAULT[key]),
                            icon_name=key)
            card.toggled.connect(lambda on, k=key: self._on_group_toggled(k, on))
            self.cards[key] = card
            col.addWidget(card)
        self._fill_data_card(self.cards["data"])
        self._fill_cut_card(self.cards["cut"])
        self._fill_density_card(self.cards["density"])
        self._fill_wave_card(self.cards["wave"])
        self._fill_compare_card(self.cards["compare"])
        # 一组都没加入侧边栏时显示的引导文案（平时隐藏，不占位）
        self.left_empty_hint = QtWidgets.QLabel("在设置的「控制面板」中选择分组。")
        self.left_empty_hint.setObjectName("EmptyHint")
        self.left_empty_hint.setWordWrap(True)
        self.left_empty_hint.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        self.left_empty_hint.setVisible(False)
        col.addWidget(self.left_empty_hint)
        col.addStretch(1)
        scroll.setWidget(inner)
        v.addWidget(scroll, 1)
        h.addWidget(content, 1)

        self.left_content = content
        self.left_wrap = wrap
        self.sidebar.install_toggle(wrap)
        self._sync_gated_controls()
        self._sync_compare_controls()
        self._sync_left_min_width()        # 按卡片实测宽度校正左栏下限（避免横向滚动条）
        self._update_group_summaries()
        self._sync_left_empty_hint()
        self._sync_rail()
        return wrap

    # ---------------------------------------------------- 图标轨道：状态同步

    # ---------------------------------------------------- 分组摘要（收起时显示）

    # ---------------------------------------------------- 左栏状态记忆

    # ---------------------------------------------------- 主题切换

    # ------------------------------------------------------- 线型（颜色 / 线型）
    # 画笔与图例都交给 view2d 里那一个实现，保证面板 / wiggle / 导出图完全一致

    def _sync_gated_controls(self) -> None:
        """只显示当前模式可调的细项，切换模式时保留之前的值。"""
        time_mode = bool(self.datasets) and self.mode == "time"
        agc_on = self.chk_agc.isChecked() and not time_mode
        self.chk_agc.setVisible(not time_mode)
        self.chk_agc.setEnabled(not time_mode)
        self.lab_agc.setVisible(agc_on)
        self.combo_agc.setVisible(agc_on)
        self.lab_clim.setVisible(not agc_on)
        self.clim_combo.setVisible(not agc_on)
        self.spin_manual.setVisible(not agc_on and self.clim_combo.currentData() == "manual")
        self.btn_render.setText("渲染抽稀" if agc_on else "色限与抽稀")
        trace_only = bool(self.datasets) and not self.compare_plan().modes
        self.wave_mode.setVisible(not trace_only)
        wig_on = not trace_only and self.wave_mode.value() != "off"
        for widget in (self.lab_wig, self.spin_wig, self.gain):
            widget.setVisible(wig_on)
        n = len(self.datasets)
        self.chk_sync.setEnabled(n > 1)
        self.btn_add.setEnabled(n + len(self.recovery.items) < MAX_DATASETS)

    def _on_gate_toggle(self) -> None:
        self._sync_gated_controls()
        self._refresh_density()

    def _refresh_wiggles(self) -> None:
        """波形叠加只影响二维剖面，保留原始切片、三维纹理和单道曲线。"""
        self._sync_gated_controls()
        if self.datasets:
            self.renderer.draw(self._display_settings())
            self._update_group_summaries()

    def _refresh_density(self) -> None:
        if self.datasets:
            self._draw_sections()
            self._update_status()
            self._update_group_summaries()

    # -------------------------------------------------------------- 剖面区
    def _build_slice(self) -> None:
        """剖面容器：一行剖面或四图网格+ 空状态引导。

        剖面区在布局树里是一个整体：**组标题行**承担“整块移动 / 换分屏”，
        对比时组内的每幅剖面只保留“交换数据顺序”的专用抓手。这样三个界面的
        六点抓手都在各自区域的左上角，语义也一致。
        """
        holder = QtWidgets.QWidget()
        hl = QtWidgets.QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(0)
        self.slice_holder = holder

        wrap, lay = make_panel()
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.slice_header, self.slice_head, self.slice_title = pane_header(
            "剖面", handle=True)
        self.slice_title.setToolTip("点击选道，拖动平移，滚轮缩放，双击复位。\n"
                                    "同步时悬停查看同网格的原始振幅。按 Ctrl+C 复制索引和原值。")
        lay.addWidget(self.slice_header)
        self.slice_frame = wrap

        self.section_grid = SectionGrid(self)
        self.back_to_grid = ActionButton("返回四图")
        self.back_to_grid.setObjectName("Link")
        self.back_to_grid.setStyleSheet("padding: 0 6px;")
        self.back_to_grid.clicked.connect(self.section_grid.restore)
        self.back_to_grid.hide()
        self.slice_head.insertWidget(2, self.back_to_grid)
        self.slice_split = self.section_grid.rows[0]
        lay.addWidget(self.section_grid, 1)
        self.slice_wrap = wrap
        hl.addWidget(wrap)

    # -------------------------------------------------------------- 单道波形
    def _build_trace(self) -> None:
        """容器负责分栏尺寸，内部面板负责显示波形。"""
        holder = QtWidgets.QWidget()
        th = QtWidgets.QVBoxLayout(holder)
        th.setContentsMargins(0, 0, 0, 0)
        th.setSpacing(0)
        wrap2, lay2 = make_panel()
        lay2.setContentsMargins(8, 8, 8, 8)
        lay2.setSpacing(6)
        self.trace_header, self.trace_head, _trace_label = pane_header("单道波形")
        self.target_index = WheelSafeSpinBox()
        self.target_index.setKeyboardTracking(False)
        self.target_index.setMinimumWidth(78)
        self.target_index.setAccelerated(True)
        self.target_index.valueChanged.connect(self._edit_target)
        self.trace_head.insertWidget(2, self.target_index)
        self.trace_info = CompactReading()
        self.trace_info.setObjectName("Value")
        self.trace_info.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.trace_head.addWidget(self.trace_info, 2)
        # 紧凑图例：只有对比模式才出现，小色条 + 数据序号，替代屏上那块大图例
        self.trace_legend = QtWidgets.QWidget()
        self._trace_legend_lay = QtWidgets.QHBoxLayout(self.trace_legend)
        self._trace_legend_lay.setContentsMargins(0, 0, 0, 0)
        self._trace_legend_lay.setSpacing(4)
        self.trace_legend.setVisible(False)
        self._trace_legend_key: tuple | None = None
        self.trace_head.addWidget(self.trace_legend)
        self.trace_values = QtWidgets.QPushButton("原值")
        self.trace_values.setObjectName("Link")
        self.trace_values.clicked.connect(lambda: self.tools.show_values(trace=True))
        self.trace_head.addWidget(self.trace_values)
        self.trace_head.addStretch(0)
        lay2.addWidget(self.trace_header)
        self.trace_view = TraceView()
        lay2.addWidget(self.trace_view, 1)
        th.addWidget(wrap2)
        self.trace_frame = wrap2
        self.trace_frame.installEventFilter(self)
        self.trace_holder = holder

    # ------------------------------------------------ 内容面板显隐 + 布局预设
    def _is_single(self) -> bool:
        """现在是不是"只看一块"。"""
        return sum(1 for v in self._content_shown.values() if v) == 1

    def _swap_main(self) -> None:
        self.layout_engine._swap_main()



    # -------------------------------------------------------------- 复位 / 找回

    # ------------------------------------------------------ 胶囊 / 快捷键入口

    # ------------------------------------------------ 排版（预设）与动画
    # 三块容器的"静止最小尺寸"（只在动画结束后生效；动画期间必须放开，
    # 否则"收起到 0"会被最小尺寸顶回来）。上限值见 _panel_metrics 的自然尺寸。
    WS_CENTER_MIN = 320      # 剖面列的最小宽度
    CS_TRACE_MIN = 150       # 单道波形的最小高度


    # 剖面画布的"显示比例"下限（宽 / 高）：数据面本身可能很细长（例如 72 道 × 700 采样的
    # 共炮点面，天然比例只有约 0.1），宽度被 400 的下限抬起来后就成了"又高又窄"的竖长条，
    # 会把下方单道波形挤没。这里给高度再夹一个上限：高 ≤ 宽 / 下限（即宽:高 至少 4:5）。
    # 横长的数据面不受影响（那时宽 / 高远大于该下限）。
    SLICE_MIN_DISPLAY_ASPECT = 0.8


    # 让位时"后面的项还剩多少可视为下限"：不是它们的最小尺寸，而是一个很小的可见值。
    # 这样高优先级那块能拿满自己的自然尺寸，低优先级那块也不会缩成 0 看不见。
    SQUEEZE_FLOOR_FRAC = 0.4
    SQUEEZE_FLOOR_PX = 64.0



    _LEAF_OF = {"slice": "slice_holder", "trace": "trace_holder", "right": "right_holder"}

    # 换摆法时的过渡时长：窗口尺寸从旧值滑到新值（面板按伸缩因子等比例铺开）
    LAYOUT_ANIM_MS = style.MOTION["base"]

    # 窗口尺寸的"边框开销"：左右外边距 + body 手柄 + 顶栏 + 状态栏（估算兜底用；
    # 实测拿得到时优先用实测值，见 _fit_window_to_layout）。
    CHROME_W = 34
    CHROME_H = 105



    def changeEvent(self, ev) -> None:           # noqa: N802 （Qt 接口名）
        """最大化 / 全屏切换时显式恢复“进全屏前”的几何。

        Windows 上无边框/自定义布局窗口有时只改了 ``windowState``，几何仍停在
        最大化尺寸，看起来就是“点了还原按钮却没缩小”。这里在状态回到 NoState
        时主动把 normalGeometry 再落一次，保证缩回进全屏前的大小。
        """
        super().changeEvent(ev)
        if ev.type() != QtCore.QEvent.Type.WindowStateChange:
            return
        state = self.windowState()
        if not self.datasets and self._window_anim_running():
            self._stop_layout_anim()
        if state & (QtCore.Qt.WindowState.WindowMaximized
                    | QtCore.Qt.WindowState.WindowFullScreen):
            geo = self.normalGeometry()
            if geo.isValid() and not geo.isNull():
                self._pre_big_geometry = QtCore.QRect(geo)
            return
        if state & QtCore.Qt.WindowState.WindowMinimized:
            return
        geo, self._pre_big_geometry = self._pre_big_geometry, None
        if geo is None or not geo.isValid() or not self.isVisible():
            return
        self._auto_resize_depth += 1
        try:
            self.setGeometry(geo)
        finally:
            self._auto_resize_depth -= 1
        # 恢复后的尺寸就是用户尺寸锚，后续排版不会把它撑回去
        self._user_size = (geo.width(), geo.height())

    def resizeEvent(self, ev) -> None:           # noqa: N802 （Qt 接口名）
        """窗口尺寸一变，就按新的可用空间重新判定各块的最小尺寸约束。

        空间不够时 ``_hold_content_min`` 会自动放开约束，避免子控件被裁切 ——
        这样"窗口被用户拖小"不会把某一块压出画面。动画进行中不插手。

        同时记录**用户尺寸锚**：只有用户自己拖动窗口（非程序化、非最大化/全屏、
        非换构图动画）才更新 ``_user_size``；换构图只在这个锚点放不下时才扩容。
        """
        super().resizeEvent(ev)
        self._fit_topbar()
        if (self._auto_resize_depth == 0
                and getattr(self, "_place_done", False)
                and not self._window_anim_running()
                and self.windowState() == QtCore.Qt.WindowState.WindowNoState
                and self.isVisible()):
            self._user_size = (self.width(), self.height())
        # right_holder 是这几块里最晚建出来的，它有 = 工作区各控件都齐了
        if (not self.datasets or getattr(self, "right_holder", None) is None
                or self._layout_animating() or self._left_animating or self._window_anim_running()):
            return
        self._hold_content_min()

    def keyPressEvent(self, ev) -> None:         # noqa: N802 （Qt 接口名）
        """键盘入口：1 / 2 / 3 独看三块，Tab 在三块之间循环。

        用 keyPressEvent 而不是 QShortcut：焦点在数字框 / 输入框里时，那些键会被
        控件自己吃掉（根本传不到这里），于是"往抽稀框里敲 4096"不会被当成快捷键 ——
        这正是我们要的。焦点在普通按钮上时才会落到这里。
        """
        mod = ev.modifiers()
        if (ev.key() == QtCore.Qt.Key.Key_Escape
                and mod == QtCore.Qt.KeyboardModifier.NoModifier):
            if self.focus_action.isChecked():
                self.focus_action.setChecked(False)
                return
            if self.isFullScreen() or self.isMaximized():
                normal = self.normalGeometry()
                self._auto_resize_depth += 1
                try:
                    self.showNormal()
                    if normal.isValid():
                        self.setGeometry(normal)
                finally:
                    self._auto_resize_depth -= 1
                if normal.isValid():
                    self._user_size = (normal.width(), normal.height())
                return

        focus = QtWidgets.QApplication.focusWidget()
        if isinstance(focus, (QtWidgets.QAbstractSpinBox, QtWidgets.QLineEdit,
                              QtWidgets.QComboBox)):
            super().keyPressEvent(ev)
            return
        if ev.matches(QtGui.QKeySequence.Copy) and not ev.isAutoRepeat():
            text = self.probe.copy_text()
            if text:
                QtWidgets.QApplication.clipboard().setText(text)
                self.status.notify("已复制采样位置与原始振幅，可直接粘贴到表格。", 1400)
                ev.accept()
                return
        if (ev.key() == QtCore.Qt.Key_Z and mod == QtCore.Qt.ControlModifier
                and self._cleared and not self.datasets):
            self.restore_cleared()
            return
        if mod == QtCore.Qt.KeyboardModifier.NoModifier:
            key = ev.key()
            if self.datasets and self.btn_play.isVisible() and not (self._import_busy or self._restoring):
                if key == QtCore.Qt.Key_Space:
                    if not ev.isAutoRepeat():
                        self._toggle_play()
                    ev.accept()
                    return
                if key in (QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown):
                    self._step(-1 if key == QtCore.Qt.Key_PageUp else 1)
                    ev.accept()
                    return
            if key in (QtCore.Qt.Key.Key_1, QtCore.Qt.Key.Key_2, QtCore.Qt.Key.Key_3):
                # ① 单道 ② 剖面 ③ 三维（按维度 1 → 2 → 3，与胶囊一致）
                self._focus_panel(("trace", "slice", "right")[key - QtCore.Qt.Key.Key_1])
                return
            if key == QtCore.Qt.Key.Key_Tab:
                self._cycle_panel()
                return
        super().keyPressEvent(ev)

    # ============================================================== 拖动统一手势
    _DRAG_SLOP = 6                       # 小于这个位移算点击，不启动拖动

    # ---------------------------------------------------------------- 右侧
    def _build_right(self) -> None:
        """三维面板和视角操作。

        原来底部占了四行：一行"定位到面"的说明 + 三个方向按钮 + 「复位视角」+
        四行状态说明。其中三个方向按钮是**纯冗余** —— 在三维体上点某一面、或在左栏
        「切片定位」里选方向，本来就会切到那一面（见 :meth:`_on_mode` /
        :meth:`_focus_face`）。现在只留**一行**：当前在哪一面的紧凑读数 +
        「复位视角」图标按钮；长说明交给 tooltip（见 :meth:`_update_face_info`）。
        """
        holder = QtWidgets.QWidget()
        holder.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                             QtWidgets.QSizePolicy.Policy.Ignored)
        self.right_holder = holder
        hh = QtWidgets.QVBoxLayout(holder)
        hh.setContentsMargins(0, 0, 0, 0)
        hh.setSpacing(0)

        wrap = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        self.right_header, self.right_head, self.right_title = pane_header("数据体")
        v.addWidget(self.right_header)
        self.right_frame = wrap

        card, lay = make_panel()
        self.right_body = card
        self._right_body_layout = lay
        # Import pyqtgraph.opengl lazily. A four-section workspace can
        # prime the actual view once the layout and input settle.
        self.view3d = None
        self._view3d_failed = False
        self._view3d_creating = False
        self._gl_loader = tasks.LatestTask(self)
        self._volume_faces = VolumeFaces(self)
        self._primed_view = None
        self._gl_loading = False
        self._gl_async = QtGui.QGuiApplication.platformName() not in ("offscreen", "minimal")
        self._gl_ready = not self._gl_async
        self._gl_warmup = QtCore.QTimer(self, singleShot=True)
        self._gl_warmup.timeout.connect(self._warm_gl)
        self._gl_attach = QtCore.QTimer(self, singleShot=True)
        self._gl_attach.timeout.connect(self._attach_view3d)
        self._view3d_slot = QtWidgets.QWidget()
        self._gl_surface_hint = None
        # On Windows, adding the first QOpenGLWidget to a visible top-level
        # window can recreate its native surface and stall all four plots.
        # Let Qt choose the right surface before show(). This hidden child
        # never draws, allocates no textures and is replaced by the real view.
        if QtGui.QGuiApplication.platformName() == "windows":
            shared = QtGui.QOpenGLContext.globalShareContext()
            if shared is not None and shared.isValid():
                from PySide6.QtOpenGLWidgets import QOpenGLWidget
                self._gl_surface_hint = QOpenGLWidget(self._view3d_slot)
                self._gl_surface_hint.hide()
        self._view3d_slot_lay = QtWidgets.QVBoxLayout(self._view3d_slot)
        self._view3d_slot_lay.setContentsMargins(0, 0, 0, 0)
        self._view3d_slot_lay.setSpacing(0)
        self._view3d_placeholder = QtWidgets.QLabel("正在加载三维视图…")
        self._view3d_placeholder.setObjectName("Hint")
        self._view3d_placeholder.setWordWrap(True)
        self._view3d_placeholder.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._view3d_slot_lay.addWidget(self._view3d_placeholder, 1)
        lay.addWidget(self._view3d_slot, 1)

        # 底部一行：当前面的紧凑读数 + 「复位视角」
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.face_info = QtWidgets.QLabel("--")
        self.face_info.setObjectName("Status")
        self.face_info.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft
                                    | QtCore.Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.face_info, 1)
        self.btn_reset = QtWidgets.QToolButton()
        self.btn_reset.setObjectName("HeadBtn")
        self.btn_reset.setIcon(QtGui.QIcon(icons.reset_view(18, style.TEXT_DIM)))
        self.btn_reset.setIconSize(QtCore.QSize(18, 18))
        self.btn_reset.setFixedSize(24, 24)
        self.btn_reset.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_reset.setToolTip("复位三维视角")
        self.btn_reset.clicked.connect(
            lambda: self.view3d and self.view3d.reset_view())
        row.addWidget(self.btn_reset)
        lay.addLayout(row)

        v.addWidget(card, 1)
        self.right_wrap = wrap
        hh.addWidget(wrap)

    def _workspace_busy(self):
        """Let interaction and visible transitions finish before warming hidden UI."""
        return bool(self._import_busy or self._restoring or self._timer.isActive()
                    or self.playback.requested is not None or self.tools.seek_timer.isActive()
                    or self._window_anim_running() or self._layout_animating() or self._left_animating
                    or self._group_anim is not None or any(c.in_motion() for c in self.cards.values())
                    or self.isMinimized() or QtWidgets.QApplication.activeModalWidget()
                    or QtWidgets.QApplication.mouseButtons())

    def _warm_gl(self):
        if not self._gl_ready:
            self._prepare_gl()
            return
        if (not self.datasets or not self._gl_async or self.view3d is not None or self._view3d_failed
                or not self.section_grid.quad or self._content_shown["right"]
                or "right" not in self._available_panels() or not self.isVisible()):
            return
        if self._workspace_busy():
            self._gl_warmup.start(350)
            return
        # A QOpenGLWidget and its context must stay on the GUI thread.
        # Separate native surface creation and first shader use by an idle turn.
        if self._primed_view is None:
            from .view3d import create_view3d
            view = create_view3d(self._view3d_slot)
            if view is not None:
                view.hide()
                self._primed_view = view
                self._gl_warmup.start(160)
            return
        view = self._primed_view
        try:
            view.resize(112, 112)
            # Only 2x2 placeholder textures. Do not read the user's other planes.
            view.set_volume(self.reference_vol)
            view.grabFramebuffer()
        finally:
            view.clear_volume()

    def _prepare_gl(self):
        """Import dependencies only. Widget and GL context creation stay on the GUI thread."""
        if (self._gl_ready or self._gl_loading or self._view3d_failed
                or not self.datasets or "right" not in self._available_panels()):
            return
        self._gl_loading = True

        def load(check):
            check()
            from importlib import import_module
            return import_module("pyqtgraph.opengl")

        self._gl_loader.submit(load, self._gl_loaded)

    def _gl_loaded(self, result):
        self._gl_loading = False
        if isinstance(result, Exception):
            self._view3d_failed = True
            self._volume_faces.cancel()
            self._view3d_placeholder.setText("三维视图不可用。")
            self._view3d_placeholder.setToolTip(str(result))
            return
        self._gl_ready = True
        if self.datasets and self._content_shown.get("right") and "right" in self._available_panels():
            self._ensure_view3d()
        elif self._gl_async and self.section_grid.quad:
            self._gl_warmup.start(400)

    def _ensure_view3d(self):
        """按需创建三维视图；创建失败就在原位给出说明。

        导入尚未完成时占位，完成后用最新的数据与可见性决定是否创建。
        """
        if self.view3d is not None or self._view3d_failed or self._view3d_creating:
            return self.view3d
        if not self._gl_ready:
            self._prepare_gl()
            return None
        self._gl_warmup.stop()
        if self._gl_async:
            # Present the pane and its loading state before the driver initializes.
            if not self._gl_attach.isActive():
                self._gl_attach.start(32)
            return None
        return self._attach_view3d()

    def _attach_view3d(self):
        if (not self.datasets or not self._content_shown["right"]
                or "right" not in self._available_panels() or self.view3d is not None
                or self._view3d_failed):
            return self.view3d
        if self._gl_async and (self._left_animating or self._layout_animating()):
            self._gl_attach.start(32)
            return None
        if self._gl_async and self._window_anim_running():
            # Avoid allocating the first framebuffer at an intermediate size.
            anim = self._layout_anim
            self._gl_attach.start(max(16, anim.duration()-anim.currentTime()))
            return None
        self._view3d_creating = True
        self.status.setText("正在准备三维视图…")
        try:
            from . import view3d as view3d_mod
            view = self._primed_view or view3d_mod.create_view3d(self._view3d_slot)
            self._primed_view = None
            if view is None:
                self._view3d_failed = True
                self._volume_faces.cancel()
                self._view3d_placeholder.setText("三维视图不可用。")
                self._view3d_placeholder.setVisible(True)
                self.status.setText("三维视图不可用。")
                return None
            self.view3d = view
            if self._gl_surface_hint is not None:
                self._gl_surface_hint.deleteLater()
                self._gl_surface_hint = None
            view.faceClicked.connect(self._focus_face)
            view.hide()
            self._view3d_slot_lay.addWidget(view, 1)
            if self.datasets:
                view.set_volume(self.reference_vol)
                self._face_timer.start(16 if self._gl_async else 0)
            return view
        finally:
            self._view3d_creating = False



    # ------------------------------------------------- 面板显隐（左栏 + 三维）

    def _build_statusbar(self) -> QtWidgets.QFrame:
        bar, lay = make_panel()
        bar.setObjectName("Chrome")
        lay.setContentsMargins(12, 5, 12, 5)
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.status = WorkspaceStatus()
        self.status.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                  QtWidgets.QSizePolicy.Policy.Preferred)
        self.status.setObjectName("Status")
        row.addWidget(self.status, 1)
        from .file_refresh import FileRefresh
        self.file_refresh = FileRefresh(self, row)
        self.stats_label = ValueLabel("")
        row.addWidget(self.stats_label)
        lay.addLayout(row)
        return bar

    # ============================================================ 布局引擎（转发）
    def _shown_list(self, *args, **kwargs):
        return self.layout_engine._shown_list(*args, **kwargs)

    def _layout_vis(self, *args, **kwargs):
        return self.layout_engine._layout_vis(*args, **kwargs)

    def _layout_key(self, *args, **kwargs):
        return self.layout_engine._layout_key(*args, **kwargs)

    def _builtin_order_for(self, *args, **kwargs):
        return self.layout_engine._builtin_order_for(*args, **kwargs)

    def _thumb_order(self, *args, **kwargs):
        return self.layout_engine._thumb_order(*args, **kwargs)

    def _free_pair(self, *args, **kwargs):
        return self.layout_engine._free_pair(*args, **kwargs)

    def _sync_pair_order(self, *args, **kwargs):
        return self.layout_engine._sync_pair_order(*args, **kwargs)

    def _align_pair_order(self, *args, **kwargs):
        return self.layout_engine._align_pair_order(*args, **kwargs)

    def _slots(self, *args, **kwargs):
        return self.layout_engine._slots(*args, **kwargs)

    def _build_work_tree(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.layout_engine._build_work_tree(*args, **kwargs)

    def _apply_layout(self, *args, **kwargs):
        return self.layout_engine._apply_layout(*args, **kwargs)

    def _sync_layout_for_count(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.layout_engine._sync_layout_for_count(*args, **kwargs)

    def reset_panel_layout(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.layout_engine.reset_panel_layout(*args, **kwargs)

    def _sync_panel_chips(self, *args, **kwargs):
        return self.layout_engine._sync_panel_chips(*args, **kwargs)

    def _available_panels(self, *args, **kwargs):
        return self.layout_engine._available_panels(*args, **kwargs)

    def _sync_reset_entry(self, *args, **kwargs):
        return self.layout_engine._sync_reset_entry(*args, **kwargs)

    def layout_default_groups(self, *args, **kwargs):
        return self.layout_engine.layout_default_groups(*args, **kwargs)

    def apply_layout_defaults(self, *args, **kwargs):
        return self.layout_engine.apply_layout_defaults(*args, **kwargs)

    def _capsule_tip(self, *args, **kwargs):
        return self.layout_engine._capsule_tip(*args, **kwargs)

    def _toggle_content(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.layout_engine._toggle_content(*args, **kwargs)

    def _focus_panel(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.layout_engine._focus_panel(*args, **kwargs)

    def _cycle_panel(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.layout_engine._cycle_panel(*args, **kwargs)

    def _solo(self, *args, **kwargs):
        return self.layout_engine._solo(*args, **kwargs)

    def _on_restore_builtin_defaults(self, *args, **kwargs):
        return self.layout_engine._on_restore_builtin_defaults(*args, **kwargs)

    def _relayout_content(self, *args, **kwargs):
        return self.layout_engine._relayout_content(*args, **kwargs)

    def _panel_metrics(self, *args, **kwargs):
        return self.layout_engine._panel_metrics(*args, **kwargs)

    def _distribute(self, *args, **kwargs):
        return self.layout_engine._distribute(*args, **kwargs)

    def _compute_targets(self, *args, **kwargs):
        return self.layout_engine._compute_targets(*args, **kwargs)

    def _prio_of(self, *args, **kwargs):
        return self.layout_engine._prio_of(*args, **kwargs)

    def _squeeze_floor(self, *args, **kwargs):
        return self.layout_engine._squeeze_floor(*args, **kwargs)

    def _extent_along(self, *args, **kwargs):
        return self.layout_engine._extent_along(*args, **kwargs)

    def _min_along(self, *args, **kwargs):
        return self.layout_engine._min_along(*args, **kwargs)

    def _natural_along(self, *args, **kwargs):
        return self.layout_engine._natural_along(*args, **kwargs)

    def _relax_content_min(self, *args, **kwargs):
        return self.layout_engine._relax_content_min(*args, **kwargs)

    def _hold_content_min(self, *args, **kwargs):
        return self.layout_engine._hold_content_min(*args, **kwargs)

    def _fit_window_to_layout(self, *args, **kwargs):
        return self.layout_engine._fit_window_to_layout(*args, **kwargs)

    def _is_dragging_active(self, *args, **kwargs):
        return self.layout_engine._is_dragging_active(*args, **kwargs)

    def _animate_layout_change(self, *args, **kwargs):
        return self.layout_engine._animate_layout_change(*args, **kwargs)

    def _stop_layout_anim(self, *args, **kwargs):
        return self.layout_engine._stop_layout_anim(*args, **kwargs)

    def _window_anim_running(self, *args, **kwargs):
        return self.layout_engine._window_anim_running(*args, **kwargs)

    def _size_changed_enough(self, *args, **kwargs):
        return self.layout_engine._size_changed_enough(*args, **kwargs)

    def _layout_animating(self, *args, **kwargs):
        return self.layout_engine._layout_animating(*args, **kwargs)

    def _set_split_stretch(self, *args, **kwargs):
        return self.layout_engine._set_split_stretch(*args, **kwargs)

    def _total(self, *args, **kwargs):
        return self.layout_engine._total(*args, **kwargs)

    def _apply_sizes(self, *args, **kwargs):
        return self.layout_engine._apply_sizes(*args, **kwargs)

    def _stop_all_size_anims(self, *args, **kwargs):
        return self.layout_engine._stop_all_size_anims(*args, **kwargs)

    def _stop_size_anim(self, *args, **kwargs):
        return self.layout_engine._stop_size_anim(*args, **kwargs)

    def _rebuild_slice_panels(self, *args, **kwargs):
        return self.layout_engine._rebuild_slice_panels(*args, **kwargs)

    def _sync_empty_hint(self, *args, **kwargs):
        return self.layout_engine._sync_empty_hint(*args, **kwargs)

    def _top_right_owner(self, *args, **kwargs):
        return self.layout_engine._top_right_owner(*args, **kwargs)

    def _sync_header_pads(self, *args, **kwargs):
        return self.layout_engine._sync_header_pads(*args, **kwargs)

    def _effective_shown(self, *args, **kwargs):
        return self.layout_engine._effective_shown(*args, **kwargs)

    def _freeze_content_width(self, *args, **kwargs):
        return self.layout_engine._freeze_content_width(*args, **kwargs)

    # ============================================================ 标题栏拖动
    def _watch_drag(self, *args, **kwargs):
        return self.docking._watch_drag(*args, **kwargs)

    def _drag_kind(self, *args, **kwargs):
        return self.docking._drag_kind(*args, **kwargs)

    def _begin_drag(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.docking._begin_drag(*args, **kwargs)

    def _move_drag(self, *args, **kwargs):
        return self.docking._move_drag(*args, **kwargs)

    def _finish_drag(self, *args, **kwargs):
        return self.docking._finish_drag(*args, **kwargs)

    def _swap_panel_order(self, *args, **kwargs):
        return self.docking._swap_panel_order(*args, **kwargs)

    def eventFilter(self, obj, ev) -> bool:            # noqa: N802 （Qt 接口名）
        if ev.type() == QtCore.QEvent.Resize and obj is self.trace_header:
            self._fit_trace_legend()
        elif ev.type() == QtCore.QEvent.Resize and obj is self.trace_frame:
            layout = obj.layout()
            tight = ev.size().height() < 125
            if tight != (layout.spacing() == 2):
                pad = 4 if tight else 8
                layout.setContentsMargins(8, pad, 8, pad)
                layout.setSpacing(2 if tight else 6)
        return self.docking.event_filter(obj, ev)

    # ============================================================ 侧栏/主题（转发）
    def _sync_left_min_width(self, *args, **kwargs):
        return self.sidebar._sync_left_min_width(*args, **kwargs)

    def _sync_left_empty_hint(self, *args, **kwargs):
        return self.sidebar._sync_left_empty_hint(*args, **kwargs)

    def open_preferences(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.sidebar.open_preferences(*args, **kwargs)

    def _build_rail(self, *args, **kwargs):
        return self.sidebar._build_rail(*args, **kwargs)

    def _rail_separator(self, *args, **kwargs):
        return self.sidebar._rail_separator(*args, **kwargs)

    def _rail_button(self, *args, **kwargs):
        return self.sidebar._rail_button(*args, **kwargs)

    def _sync_rail(self, *args, **kwargs):
        return self.sidebar._sync_rail(*args, **kwargs)

    def _goto_group(self, *args, **kwargs):
        return self.sidebar._goto_group(*args, **kwargs)

    def _schedule_scroll_to_card(self, *args, **kwargs):
        return self.sidebar._schedule_scroll_to_card(*args, **kwargs)

    def _clear_active_group(self, *args, **kwargs):
        return self.sidebar._clear_active_group(*args, **kwargs)

    def _scroll_to_card(self, *args, **kwargs):
        return self.sidebar._scroll_to_card(*args, **kwargs)

    def _toggle_all_groups(self, *args, **kwargs):
        return self.sidebar._toggle_all_groups(*args, **kwargs)

    def _set_all_groups(self, *args, **kwargs):
        return self.sidebar._set_all_groups(*args, **kwargs)

    def _after_group_change(self, *args, **kwargs):
        return self.sidebar._after_group_change(*args, **kwargs)

    def _on_group_toggled(self, *args, **kwargs):
        return self.sidebar._on_group_toggled(*args, **kwargs)

    def _update_group_summaries(self, *args, **kwargs):
        return self.sidebar._update_group_summaries(*args, **kwargs)

    def _load_ui_state(self, *args, **kwargs):
        return self.sidebar._load_ui_state(*args, **kwargs)

    def _reset_layout_defaults(self, *args, **kwargs):
        return self.sidebar._reset_layout_defaults(*args, **kwargs)

    def _parse_pair_order(self, *args, **kwargs):
        return self.sidebar._parse_pair_order(*args, **kwargs)

    def _save_ui_state(self, *args, **kwargs):
        return self.sidebar._save_ui_state(*args, **kwargs)

    def apply_theme_key(self, *args, **kwargs):
        return self.sidebar.apply_theme_key(*args, **kwargs)

    def _sync_color_scheme_hook(self, *args, **kwargs):
        return self.sidebar._sync_color_scheme_hook(*args, **kwargs)

    def _on_system_scheme_changed(self, *args, **kwargs):
        return self.sidebar._on_system_scheme_changed(*args, **kwargs)

    def _refresh_theme_widgets(self, *args, **kwargs):
        return self.sidebar._refresh_theme_widgets(*args, **kwargs)

    def _set_region_visible(self, *args, **kwargs):
        self.focus_action.setChecked(False)
        return self.sidebar._set_region_visible(*args, **kwargs)

    def _pin_left_rail(self, *args, **kwargs):
        return self.sidebar._pin_left_rail(*args, **kwargs)

    def _pin_left_open(self, *args, **kwargs):
        return self.sidebar._pin_left_open(*args, **kwargs)

    # ============================================================ 设置卡片（转发）
    def _fill_data_card(self, *args, **kwargs):
        return self.settings_cards._fill_data_card(*args, **kwargs)

    def _spin(self, *args, **kwargs):
        return self.settings_cards._spin(*args, **kwargs)

    def _fill_compare_card(self, *args, **kwargs):
        return self.settings_cards._fill_compare_card(*args, **kwargs)

    def _fill_cut_card(self, *args, **kwargs):
        return self.settings_cards._fill_cut_card(*args, **kwargs)

    def _fill_density_card(self, *args, **kwargs):
        return self.settings_cards._fill_density_card(*args, **kwargs)

    def _fill_wave_card(self, *args, **kwargs):
        return self.settings_cards._fill_wave_card(*args, **kwargs)

    def _fill_trace_card(self, *args, **kwargs):
        return self.settings_cards._fill_trace_card(*args, **kwargs)

    # ================================================================== 打开
    @property
    def independent(self):
        return bool(self.router and self.router.secondary)

    def refresh_shared_preferences(self):
        if not _PERSIST_UI or QtWidgets.QApplication.activeModalWidget():
            return
        s = self._settings
        s.sync()
        style.reduce_motion = s.value("ui/reduce_motion", False, type=bool)
        if s.contains("ui/compact_controls"):
            self.sidebar.set_appearance(s.value("ui/theme", style.DEFAULT_THEME, type=str),
                                        s.value("ui/compact_controls", False, type=bool))
        if not self.datasets:
            self.recent_shortcuts.refresh(self._recent_entries())

    def new_window(self, paths=(), selections=None):
        if instances.new_window(paths, selections):
            self.status.setText("正在打开独立窗口…")
            return True
        self._error("无法新建窗口", "请检查程序路径和可用内存。")
        return False

    def open_external(self, paths):
        """Shell requests must not replace a dataset or change an active import."""
        if not all(self._is_supported(path) for path in paths):
            self.status.setText("请选择支持的地震数据文件。")
            return
        if len(paths) == 1:
            for i, ds in enumerate(self.datasets):
                if ds.path and instances.file_id(ds.path) == instances.file_id(paths[0]):
                    self._on_active_changed(i)
                    self.status.setText(f"已定位到 {ds.display_name}")
                    return
        self._import_paths(paths)

    def prepare_numerics(self):
        """Load SciPy after the first paint, independent of the GL and UI tasks."""
        if self._analysis_loader is not None:
            return
        # On Windows the first FFT could fault when the Qt worker that
        # imported SciPy was reused. Initialise the backend on a one-shot
        # Python thread and keep all subsequent computations in the pool.
        self._analysis_loader = tasks.LatestTask(self, thread_name="seisview-numerics")

        def load(check):
            check()
            from . import analysis
            check()
            analysis.fft.rfft(np.zeros(8))
            return analysis

        def loaded(result):
            loader, self._analysis_loader = self._analysis_loader, None
            loader.deleteLater()
            requested, self._open_when_ready = self._open_when_ready, False
            tool, self._requested_tool = self._requested_tool, None
            example, self._requested_example = self._requested_example, False
            if isinstance(result, Exception):
                _LOG.warning("分析模块预加载失败: %s", result)
                if requested:
                    self.status.notify("分析模块加载失败，请重试。")
            elif requested and example:
                if self.isVisible() and not self.datasets:
                    self.open_section_tool(tool, sample=True)
            elif self.datasets and self.isVisible():
                if requested:
                    self.open_analysis(tool=tool)
                elif self._analysis is None:
                    self._prepare_analysis.start(160)

        self._analysis_loader.submit(load, loaded)

    def _prepare_analysis_step(self, *, immediate=False):
        if self._analysis_loader is not None:
            return
        if self._analysis is not None or not self.datasets or not self.isVisible():
            return
        if not immediate and self._workspace_busy():
            self._prepare_analysis.start(200)
            return
        if self._pending_analysis is None:
            from .analysis_dialog import AnalysisDialog
            self._pending_analysis = AnalysisDialog(self, prepare=True)
        while not self._pending_analysis.prepare_step():
            if not immediate:
                self._prepare_analysis.start(24)
                return
        self._analysis, self._pending_analysis = self._pending_analysis, None

    def _warm_analysis(self):
        self._prepare_analysis.stop()
        self._prepare_analysis_step(immediate=True)

    def set_analysis_parked(self, description=""):
        button = self.btn_analysis
        button.setProperty("parked", bool(description))
        button.setText("● 分析" if description else "分析")
        button.setAccessibleName("恢复分析窗口" if description else "分析")
        button.setToolTip(f"{description}\n恢复分析窗口  ·  F6" if description else "打开分析窗口  ·  F6")
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()

    def _drop_analysis(self):
        self._open_when_ready = False
        self._requested_tool = None
        self._requested_example = False
        self._prepare_analysis.stop()
        if self._pending_analysis is not None:
            self._pending_analysis.cancel_preparation()
            self._pending_analysis.deleteLater()
            self._pending_analysis = None
        if self._analysis is not None:
            if self._analysis.parked:
                self.set_analysis_parked()
            self._analysis.timer.stop()
            self._analysis.close()
            self._analysis.deleteLater()
            self._analysis = None

    def open_velocity(self, inspector=None, *, sample=False):
        return self.open_section_tool("velocity", inspector, sample=sample)

    def _defer_analysis(self, tool, sample=False):
        if self._analysis_loader is None:
            return False
        self._open_when_ready = True
        self._requested_tool = tool
        self._requested_example = sample
        self.status.notify("正在准备分析模块…")
        return True

    def open_section_tool(self, key, inspector=None, *, sample=False):
        if self._import_busy or self._restoring or self._drag:
            return
        if inspector is None and self._defer_analysis(key, sample):
            return
        from .section_tools import open_tool
        if key == "velocity":
            from .velocity_dialog import create_velocity as factory
        elif key == "migration":
            from .migration_dialog import MigrationDialog as factory
        elif key == "shearlet":
            from .shearlet_dialog import ShearletDialog as factory
        else:
            raise KeyError(key)
        return open_tool(self, key, factory, inspector, sample=sample)

    def open_analysis(self, *, tool=None):
        from .tool_catalog import SECTION_TOOLS
        if not self.datasets or self._import_busy or self._restoring:
            return
        if tool in SECTION_TOOLS:
            return self.open_section_tool(tool)
        self.tools.flush_seek()
        self._stop()
        if self._defer_analysis(tool):
            return
        self._warm_analysis()
        dialog = self._analysis
        if dialog is None:
            return
        if dialog.isMinimized():
            dialog.setWindowState(dialog.windowState() & ~QtCore.Qt.WindowMinimized)
        if not dialog.isVisible():
            if not dialog.parked:
                dialog.bind_sources()
            dialog.show()
        if tool:
            if tool == "zero_offset":
                with QtCore.QSignalBlocker(dialog.source):
                    dialog.source.setCurrentIndex(self.active)
            dialog.navigate_to(tool)
        dialog.raise_()
        dialog.activateWindow()

    def open_figure_project(self):
        from .figure_project import browse
        browse(self)

    def open_file(self) -> None:
        """「打开文件」（含 Ctrl+O）：与拖放走**同一条**导入流程。

        以前这里直接 ``open_source(reset=True)``，已经有数据时会**静默替换**
        当前那一份 —— 用户以为只是"再打开一个看看"，正在看的数据就被换掉了，
        而且没有任何确认。现在统一走 :meth:`_import_one`：读完变量、拿到形状后，
        有数据就问一句"对比还是替换"，没数据才直接载入。
        """
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "打开数据或绘图工程", self._dir_hint(),
            "数据和绘图工程 (*.sgy *.segy *.su *.npy *.npz *.mat *.svfig);;"
            "SeisView 绘图工程 (*.svfig);;"
            "地震数据 (*.sgy *.segy *.su *.npy *.npz *.mat);;"
            "SEG-Y / SU (*.sgy *.segy *.su);;"
            "NumPy (*.npy *.npz);;MATLAB (*.mat);;所有文件 (*)")
        if paths:
            self._import_paths(paths)

    def open_path(self, path: str) -> None:
        """按路径直接打开（命令行参数）：优先载入高维变量，不弹选变量框。

        命令行多半是脚本化调用，多一个模态框就卡住了；想看别的变量可以在左栏换。
        """
        self._import_paths([path], pick=False)

    # ------------------------------------------------------------ 数据装配（转发）
    def add_compare_file(self) -> None:
        self.dataset_service.add_compare_file()

    def remove_dataset(self) -> None:
        self.dataset_service.remove_dataset()

    def _dir_hint(self) -> str:
        return self.dataset_service.dir_hint()

    def _open_source(self, path: str, reset: bool) -> bool:
        return self.dataset_service.open_source(path, reset)

    def _load_selected_variable(self) -> None:
        self.dataset_service.load_selected_variable()

    def load_variable(self, key: str, target: str | None = None) -> bool:
        return self.dataset_service.load_variable(key, target)

    def _show_variable_values(self, path: str, key: str) -> bool:
        return self.dataset_service.show_variable_values(path, key)

    def _build_variable_vol(self, path: str, key: str,
                            info=None) -> SeisVolume | None:
        return self.dataset_service.build_variable_vol(path, key, info)

    def load_sample(self) -> None:
        self.dataset_service.load_sample()

    def clear_data(self) -> None:
        """清空已载入的数据，把界面恢复成「刚打开」的样子。"""
        if self._import_busy or self._restoring or not self.datasets:
            return
        from .figure_project import reference
        self.tools.flush_seek()
        self._stop()
        try:
            sources = [reference(ds) for ds in self.datasets]
            for src, ds in zip(sources, self.datasets):
                src["stamp"] = ds.vol.meta.get("file_version")
            self._cleared = dict(sources=sources, active=self.active, display=display_state(self),
                                 pending=list(self.recovery.items))
        except ValueError:  # Temporary arrays without a reproducible source.
            self._cleared = None
        self.recovery.items.clear()
        self.recovery.sync_rows()
        self.dataset_service.clear_data()
        if self._cleared:
            message = f"已清空 {len(sources)} 份数据，可在最近文件中恢复。"
            self.status.set_context(self.status.text())
            self.status.notify(message, 4500)

    def restore_cleared(self):
        if self.datasets or self._import_busy or self._restoring or not self._cleared:
            return
        from .figure_project import restore_group
        snapshot = self._cleared
        self._restoring = True
        self.centralWidget().setEnabled(False)
        try:
            restore_group(self, snapshot, "正在恢复数据")
            self.recovery.items = snapshot.get("pending", [])
            self.recovery.sync_rows()
            self._cleared = None
            self.status.notify(f"已恢复清空前的 {len(self.datasets)} 份数据。")
        except (tasks.Cancelled, loaders.LoadCancelled):
            self.status.setText("已取消恢复，可再次尝试。")
        except Exception as exc:
            self._error("无法恢复清空前的数据", str(exc))
        finally:
            self.centralWidget().setEnabled(True)
            self._restoring = False
        if self.datasets:
            self._remember_session()

    @staticmethod
    def _default_mode(vol: SeisVolume) -> str:
        return DatasetService.default_mode(vol)

    def _install_primary(self, vol: SeisVolume, path: str, key: str) -> bool:
        return self.dataset_service.install_primary(vol, path, key)

    def _append_dataset(self, vol: SeisVolume, path: str, key: str) -> bool:
        return self.dataset_service.append_dataset(vol, path, key)

    def _replace_active(self, vol: SeisVolume, path: str, key: str) -> bool:
        return self.dataset_service.replace_active(vol, path, key)

    def _after_dataset_change(self, animate_layout: bool = True) -> None:
        self.dataset_service.after_dataset_change(animate_layout)

    def _default_view_for(self, vol: SeisVolume | None) -> None:
        self.dataset_service.default_view_for(vol)

    def _sync_dimensional_defaults(self) -> None:
        self.dataset_service.sync_dimensional_defaults()

    def _reset_ui_after_clear(self) -> None:
        """清空数据后的界面复位（数据状态已由 DatasetService 清掉）。"""
        # ---- 数据来源
        self.tools.reset()
        self.file_refresh.track()
        self._preserve_session = False
        self.src_path = ""
        self.setWindowTitle("新工作区")
        if self.router:
            self.router.publish([])
        self._name_sources = ()
        self.file_label.setText("")
        self.file_label.setToolTip("")
        self.table.fill([])
        self.btn_load.setEnabled(False)
        self.btn_export.setEnabled(False)
        self.btn_export.hide()
        self.btn_clear.hide()
        self.src_info.setText("尚未载入数据")

        # ---- 显示设置回默认
        self.cmap_combo.setCurrentIndex(2)          # 红蓝（地震惯例）
        self.clim_combo.setCurrentIndex(0)          # 自动
        self.spin_manual.setValue(1.0)
        self.contrast.set_range(10, 1000, 100)
        self._clim_scale = 1.0                      # set_range 不发声，得手动同步内部状态
        self.chk_agc.setChecked(False)
        self.combo_agc.setCurrentIndex(0)
        self.combo_dec.setCurrentIndex(2)
        self.wave_mode.set_value("off")
        self.btn_scales.setChecked(False)
        self.btn_render.setChecked(False)
        self.spin_wig.setValue(60)
        self.gain.set_range(10, 250, 100)
        self.chk_norm.setChecked(False)
        self.chk_sync.setChecked(True)
        self.chk_probe.setChecked(False)
        self.chk_highlight.setChecked(False)
        self.chk_common.setChecked(False)
        self.speed_combo.setCurrentIndex(1)
        self.chk_loop.setChecked(True)
        self.line_styles = list(DEFAULT_LINE_STYLES)
        for spin, val in ((self.spin_dt, 0.001), (self.spin_dx, 12.5), (self.spin_ds, 25.0)):
            spin.setValue(val)

        # ---- 切片 / 目标道
        self.mode_ctl.set_enabled_keys({"shot", "recv", "time"})
        self.mode_ctl.set_value("shot")
        self.slice_slider.title.setText(AXIS_TITLES["shot"])
        self.slice_slider.set_range(0, 0, 0)
        self.playhead.set_range(0, 0)
        self.slice_title.setText("剖面")
        self.slice_info.clear()
        self.slice_info.hide()
        self.btn_analysis.hide()
        self.target_index.hide()
        self.trace_info.setText("—")
        self.trace_view.clear()
        self._sync_trace_legend(force=True)

        # ---- 面板布局：只开剖面（与刚打开一致），构图回到默认
        self._content_shown = {"slice": True, "trace": False, "right": False}
        self._sync_pair_order()
        self._layout_preset = self._default3_key or "B"
        self._gl_warmup.stop()
        self._gl_attach.stop()
        self._volume_faces.cancel()
        if self.view3d is not None:
            self.view3d.clear_volume()

        # 分组与侧栏开合属于工作区偏好，清空数据时保留。
        # ---- 统一收尾
        self.section_grid.reset_sources()
        self._rebuild_slice_panels()      # 清掉剖面面板，换回"拖文件进来"的引导
        self._sync_panel_chips()
        self._sync_gated_controls()
        self._sync_compare_controls()
        self._after_group_change(reset_scroll=True)
        # The hidden splitter tree is reusable. Fit it when the next data arrives.
        self._update_status()
        self.status.setText("已清空数据。")

    def _base_sample(self, k: int) -> np.ndarray:
        """第 k 份数据用于估计基准色标的代表样本（兼容代理）。"""
        return self.pipeline.base_sample(self.datasets[k].vol)

    def _recompute_base_clim(self, k: int) -> None:
        """重算第 k 份数据的基准色标。"""
        self.pipeline.recompute_base_clim(k, self.datasets[k].vol,
                                          self._display_settings())

    def _recommended_manual_halfwidth(self) -> float | None:
        """推荐的手动半宽（兼容代理）。"""
        return self.pipeline.recommended_manual_halfwidth(self.datasets)

    # ============================================================== 导出 / 转换
    @property
    def export_service(self):
        if self._export_service is None:
            from .export_service import ExportService
            self._export_service = ExportService(self)
        return self._export_service

    def export_volume(self) -> None:
        """导出：整卷数据 / 逐剖面 / 当前剖面图片（转发到 ExportService）。"""
        self.export_service.open_dialog()

    def _run_export(self, dlg) -> None:
        self.export_service.run(dlg)

    def _export_slices(self, dlg, progress, cancel) -> list[str]:
        return self.export_service.export_slices(dlg, progress, cancel)

    @staticmethod
    def _figure_labels(mode: str) -> tuple[str, str, str]:
        from .export_service import ExportService
        return ExportService.figure_labels(mode)

    def _export_figures(self, dlg, progress, cancel=None) -> list[str]:
        return self.export_service.export_figures(dlg, progress, cancel)

    def _export_slice_figures(self, dlg, progress, cancel=None) -> list[str]:
        return self.export_service.export_slice_figures(dlg, progress, cancel)

    def _figure_wiggle_set(self, k: int, shared: float | None = None) -> tuple:
        return self.export_service.figure_wiggle_set(k, shared)

    def _export_wave_figure(self, dlg) -> str:
        return self.export_service.export_wave_figure(dlg)

    # ================================================================== 刷新
    def _display_settings(self) -> DisplaySettings:
        """读取当前控件值，生成一轮刷新/导出使用的显示参数快照。

        同一轮刷新内只取一次：后续的切片、AGC、色标、wiggle、导出全部使用这个
        快照，避免计算过程中反复访问控件导致前后不一致。
        """
        return DisplaySettings(
            cmap=self.cmap_combo.cmap(),
            clim_mode=self.clim_combo.currentData(),
            manual_halfwidth=float(self.spin_manual.value()),
            contrast=self._clim_scale,
            agc_on=self.chk_agc.isChecked(),
            agc_window=int(self.combo_agc.currentData() or 0),
            decimation=self.combo_dec.currentData() or None,
            wiggle_on=self.wave_mode.value() != "off",
            pure_waveform=self.wave_mode.value() == "pure",
            wiggle_traces=int(self.spin_wig.value()),
            wiggle_gain=self.gain.value() / 100.0,
            normalize_traces=self.chk_norm.isChecked(),
        )

    def _refresh_all(self, sync_controls: bool = True, *, colors=None) -> None:
        if not self.datasets:
            return
        sources = tuple((id(ds), ds.path, ds.key, ds.vol.name) for ds in self.datasets)
        if sources != getattr(self, "_name_sources", None):
            refresh_names(self.datasets)
            self._name_sources = sources
        if sync_controls and self.chk_sync.isChecked() and self.chk_common.isChecked():
            end = self._navigation_count() - 1
            for ds in self.datasets:
                ds.pos[self.mode] = min(ds.pos[self.mode], end)
        self._sync_panel_slots()
        settings = self._display_settings()
        self._draw_sections(settings=settings, colors=colors)
        self._refresh_trace(settings)
        if sync_controls:
            self._sync_controls()
        else:
            self._update_slice_info()
            current = self._shown_pos(self.mode)
            self.playhead.set_position(current)
            self.slice_title.setText("剖面　" + self.vol.axis_labels_of(self.mode, current)[2])
        self._update_status()
        self._update_group_summaries()

    def _draw_sections(self, *, settings=None, colors_only=False, colors=None) -> None:
        settings = settings or self._display_settings()
        self.renderer.draw(settings, colors_only=colors_only, colors=colors)
        self._refresh_faces(settings)
        # 分析窗口在共享色限确定后更新，避免读到上一帧或触发重新选点。
        dialog = self._analysis
        if dialog and dialog.parked:
            return  # The dialog catches up in one pass when restored.
        if dialog and dialog.sources and dialog.sources != tuple(id(ds.vol) for ds in self.datasets):
            if dialog.isVisible():
                dialog.bind_sources()
            else:
                self._drop_analysis()
        elif dialog and dialog.sources:
            if dialog.source_names != [ds.display_name for ds in self.datasets]:
                dialog.update_names(dialog.source.currentIndex())
                dialog.configure()
            if dialog.isVisible():
                dialog.sync_display()

    def _refresh_clim(self) -> None:
        """只重新上色，保留已经过 AGC 的切片。"""
        if self.datasets:
            self.pipeline.invalidate_color()
            self._draw_sections(colors_only=True)
            self.tools.sync()

    def _sync_panel_slots(self) -> None:
        """按"这份数据能不能出当前这个面"显隐剖面面板。

        低维对比数据（二维组里的那一维道）不该在剖面区占一块 —— 它只叠在单道
        波形里。**隐藏而不是销毁**：``panel.slot`` 就是数据下标，销毁会让下标与
        面板的对应关系整体错位，切回能出面的模式时还得重建一遍。
        QSplitter 会跳过隐藏的子控件（尺寸按 0 处理），所以隐藏后剩下的那块
        自然铺满，不必手动腾位置。
        """
        self.section_grid.sync(self.render_slots())


    def _agc_window(self, mode: str) -> int | None:
        """当前设置下这一面该用的 AGC 窗口（兼容代理）。"""
        return self.pipeline.agc_window(mode, self._display_settings())

    def _processed_image(self, k: int, full: bool = False):
        """第 k 份数据当前切片 → ``(抽稀/AGC 后的二维数组, 是否施加了 AGC)``。

        统一走 ``DisplayPipeline``；这里只是为现有调用点保留的兼容代理。
        """
        return self.pipeline.processed_image(
            k, self.datasets, self._display_settings(), full)

    def _shared_base_clim(self) -> tuple[float, float]:
        """对比模式下三块面板共用的基准色标窗口（兼容代理）。"""
        return self.pipeline.shared_base_clim(
            self.datasets, self._display_settings())

    def _scale_window(self, base: tuple[float, float]) -> tuple[float, float]:
        """把基准窗口按对比度围绕中点对称缩放（兼容代理）。"""
        return self.pipeline.scale_window(base, self._display_settings())

    def _panel_image(self, k: int, full: bool = False):
        """第 k 份数据当前切片 → ``(显示用数组, 全体共享的色标窗口)``（兼容代理）。"""
        return self.pipeline.panel_image(
            k, self.datasets, self._display_settings(), full)

    def _clim_for_face(self, mode: str) -> tuple[float, float]:
        """三维里非当前两个面的色标（兼容代理）。"""
        return self.pipeline.clim_for_face(
            self.datasets, mode, self._display_settings(), self.active, self.mode)

    def _wiggle_set(self, k: int, shared: float | None = None) -> tuple:
        """第 k 份数据在剖面上叠加用的 wiggle 数据组（兼容代理）。"""
        return self.pipeline.wiggle_set(
            k, self.datasets, self._display_settings(),
            view2d.screen_line_styles(len(self.datasets)), shared)

    def _update_references(self) -> None:
        # 清空数据时面板是先于 datasets 移除的，期间索引必须按两者较小值来走
        for k in range(min(len(self.panels), len(self.datasets))):
            self._update_reference_panel(k)

    def _update_reference_panel(self, k: int) -> None:
        """在第 k 块剖面上标出它的单道波形取自哪一炮哪一道。

        横轴对应哪个物理量取决于切片模式：共炮点面横轴是检波器、共检波点面是
        炮点。弄错就会把线画到别的轴上去（前几版那根"莫名其妙的绿线"就是把
        x 值喂给了横线、又用错了轴）。

        时间切片上**不画**：它是 (炮号, 道号) 索引平面而不是剖面，标"第几道"
        没有物理意义。四图模式下保留定位线，其他模式单道面板看不见时不画。
        """
        if k >= len(self.panels):
            return
        if k >= len(self.datasets):
            self.panels[k].view.set_reference(None)
            return
        panel = self.panels[k]
        ds = self.datasets[k]
        vol, mode = ds.vol, ds.mode
        trace_visible = self._effective_shown()["trace"]
        if mode == "time" or not (trace_visible or self.section_grid.quad):
            panel.view.set_reference(None)
            return
        if mode == "shot":          # 共炮点面：横轴是检波器
            idx, total = ds.pos["recv"], vol.nr
        else:                       # 共检波点面：横轴是炮点
            idx, total = ds.pos["shot"], vol.ns
        x0, x1, _y0, _y1 = vol.extent_of(mode)
        frac = (idx + 0.5) / total
        s = min(max(ds.pos["shot"], 0), vol.ns - 1)
        r = min(max(ds.pos["recv"], 0), vol.nr - 1)
        panel.view.set_reference(x0 + (x1 - x0) * frac, f"S={s}  R={r}")

    def _refresh_faces(self, settings=None) -> None:
        self._face_timer.stop()
        if not self.datasets or not self._content_shown.get("right"):
            self._volume_faces.cancel()
            return
        if self.view3d is None:
            self._ensure_view3d()
            if self._view3d_failed or (self.view3d is None and not self._gl_async):
                return
        self._volume_faces.refresh(settings or self._display_settings())

    def _traces(self, settings=None) -> tuple[list, list, tuple[int, int]]:
        """每个数据源一条道：返回 ``(叠加曲线, 各道峰值, 当前数据的 (S, R))``。"""
        # 屏上按"数据识别色"上色；导出的白底论文图另走 line_styles（见 _export_*）
        screen_styles = view2d.screen_line_styles(len(self.datasets))
        labels = [self._dataset_label(k) for k in range(len(self.datasets))]
        return self.pipeline.traces(
            self.datasets, self.active, settings or self._display_settings(),
            screen_styles, labels)

    def _sync_trace_legend(self, force: bool = False) -> None:
        """标题行右侧的紧凑图例：小色条 + 数据序号，只有对比模式才显示。

        屏上不再画那块的 pyqtgraph 大图例（它会盖住波形）；导出的论文图仍由
        ``view2d.build_*_figure`` 带完整图例。
        """
        if not hasattr(self, "trace_legend"):
            return
        limits = [self._limit_note(ds) for ds in self.datasets]
        key = (tuple(ds.display_name for ds in self.datasets), self._theme_key, tuple(limits))
        if not force and key == self._trace_legend_key:
            return
        self._trace_legend_key = key
        lay = self._trace_legend_lay
        while lay.count():
            item = lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        if len(self.datasets) <= 1:
            self.trace_legend.setVisible(False)
            return
        styles = view2d.screen_line_styles(len(self.datasets))
        for k, style_pair in enumerate(styles):
            swatch = QtWidgets.QLabel()
            swatch.setFixedSize(18, 10)
            # 小色条必须带上**线型**：图例要和画面上那条线长得一样，
            # 否则"颜色 + 线型"的双编码在图例这一层就断掉了
            swatch.setPixmap(view2d.line_swatch_pixmap(style_pair, 18, 10))
            lay.addWidget(swatch)
            ds = self.datasets[k]
            name = CompactReading(str(k+1))
            name.setTextFormat(QtCore.Qt.PlainText)
            if limits[k]:
                name.setToolTip(ds.hint)
                name.setText(f"{k+1} · {limits[k]}")
            elif len(self.datasets) == MAX_DATASETS:
                name.setToolTip(ds.display_name)
                name.setText(str(k + 1))
            else:
                name.setToolTip(ds.hint)
                name.setText(f"{k+1} · " + name.fontMetrics().elidedText(ds.display_name, QtCore.Qt.ElideMiddle, 82))
            name.setStyleSheet(f"color: {style_pair[0]}; font-size: 11px;")
            lay.addWidget(name)
        self.trace_legend.setVisible(True)
        self._fit_trace_legend()

    def _fit_trace_legend(self):
        if self.trace_legend.isHidden():
            return
        # Keep the peak and index legible by switching all legend entries to
        # numbered swatches together. Don't rebuild the row on every resize.
        pad = getattr(self, "_head_pads", {}).get("trace")
        width = self.trace_header.width() - (pad.sizeHint().width() if pad else 0)
        need = self._trace_legend_lay.sizeHint().width() + 350
        target = self._trace_legend_lay.minimumSize().width() if width < need else 16777215
        if self.trace_legend.maximumWidth() != target:
            self.trace_legend.setMaximumWidth(target)

    def _edit_target(self, value):
        if self.datasets:
            self._stop()
            self._apply_target_index(self.active, self._target_axis_for(self.mode), value)

    def _refresh_trace(self, settings=None) -> None:
        """Catch up a closed waveform panel only when it is reopened."""
        if not self.datasets:
            return
        self.renderer.trace_deferred = not self._content_shown["trace"]
        if self.renderer.trace_deferred:
            return
        self._sync_trace_legend()
        settings = settings or self._display_settings()
        key = (self.active, self.mode, settings.normalize_traces, self._theme_key,
               tuple((id(ds.vol.data), ds.pos["shot"], ds.pos["recv"], ds.vol.dt,
                      calibration.step(ds.vol, "time"))
                     for ds in self.datasets))
        if key == self.renderer.trace_key:
            return
        traces, peaks, (s, r) = self._traces(settings)
        self.trace_view.set_traces(traces)
        unknown = any(not calibration.step(ds.vol, "time") for ds in self.datasets)
        self.trace_view.set_time_axis(not unknown)
        self.renderer.trace_key = key
        label = "归一化" if self.chk_norm.isChecked() else "原幅"
        peak = f"{peaks[self.active]:.3g}" if np.isfinite(traces[self.active][1]).any() else "无有效值"
        axis = self._target_axis_for(self.mode)
        count = self.vol.nr if axis == "recv" else self.vol.ns
        self.target_index.setVisible(bool(axis) and count > 1)
        if axis:
            with QtCore.QSignalBlocker(self.target_index):
                self.target_index.setRange(0, count-1)
                self.target_index.setPrefix("R  " if axis == "recv" else "S  ")
                self.target_index.setAccessibleName("检波点索引" if axis == "recv" else "炮点索引")
                self.target_index.setValue(r if axis == "recv" else s)
        self.trace_info.short = f"峰值 {peak}"
        self.trace_info.setText(f"{label}   峰值 {peak}")
        self.trace_info.setToolTip(f"S={s}　R={r}　{self.trace_info.text()}")

    def _update_slice_info(self) -> None:
        """索引已有独立输入框，补充选中道的位置。"""
        if not hasattr(self, "slice_info"):
            return
        if not self.datasets:
            self.slice_info.clear()
            return
        ds = self.datasets[max(0, min(self.active, len(self.datasets) - 1))]
        if getattr(self, "chk_sync", None) is not None and self.chk_sync.isChecked():
            ds = self.datasets[self.reference_index]     # 同步时以基准数据为准
        self.slice_info.setVisible(self.mode == "time")
        self.slice_info.setText(f"目标道 S = {ds.pos['shot']}  R = {ds.pos['recv']}")

    def _sync_section_highlight(self) -> None:
        enabled = len(self.datasets) > 1 and self.chk_highlight.isChecked()
        for k, panel in enumerate(self.panels):
            panel.set_selected(enabled and k == self.active)

    def _sync_controls(self) -> None:
        """让左侧各控件与**当前数据**的状态对齐（全部屏蔽信号，避免循环触发）。"""
        self._update_slice_info()
        self._sync_section_highlight()
        from .zero_offset import available
        self.btn_zero_offset.setVisible(bool(self.datasets) and available(self.vol))
        if not self.datasets:
            return
        vol = self.vol
        mode = self.mode
        # 可扫范围取**全体最大值**：对比组里可能有只能在某轴上取 0 的低维数据，
        # 用激活那份的范围会让滑杆在激活到低维数据时缩成 1 格，扫不动高维那份。
        count = self._navigation_count()
        self.slice_slider.title.setText(AXIS_TITLES[mode])
        current = min(self._shown_pos(mode), count - 1)
        self.slice_slider.configure(count - 1, current, f" / {count - 1}")
        editor = self.slice_slider.editor
        # Include the real suffix, font and spin arrows, also at fractional DPI.
        editor.setFixedWidth(max(85, editor.sizeHint().width() + 8))
        self.playhead.set_range(count, current)
        _x, _y, suffix = vol.axis_labels_of(mode, current)
        self.slice_title.setText(f"剖面　{suffix}")

        for spin, val in ((self.spin_dt, vol.dt), (self.spin_dx, vol.dx),
                          (self.spin_ds, vol.ds)):
            spin.blockSignals(True)
            spin.setValue(float(val))
            spin.blockSignals(False)

        self._scale_baseline = tuple(s.value() for s in (self.spin_dt, self.spin_dx, self.spin_ds))
        self._sync_compare_controls()
        self.tools.sync_source()

    def _dataset_label(self, k: int) -> str:
        ds = self.datasets[k]
        return f"数据 {k + 1}　{ds.display_name}" if len(self.datasets) > 1 else ds.display_name

    def _sync_source_picker(self) -> None:
        show = "data" not in self._rail_keys or not self.cards["data"].is_expanded()
        self.dataset_combo.setVisible(show and len(self.datasets) > 1)

    def _sync_compare_controls(self) -> None:
        """同步「多数据对比」卡片（数据源下拉、按钮与依赖开关的可用性）。"""
        n = len(self.datasets)
        self._sync_source_picker()
        combo = self.dataset_combo
        with QtCore.QSignalBlocker(combo):
            while combo.count() > n:
                combo.removeItem(combo.count() - 1)
            for k in range(n):
                label = self._dataset_label(k)
                if k >= combo.count():
                    combo.addItem(label, k)
                elif combo.itemText(k) != label:
                    combo.setItemText(k, label)
                if combo.itemData(k, QtCore.Qt.UserRole + 1) != self._theme_key:
                    combo.setItemIcon(k, style.source_icon(k))
                    combo.setItemData(k, self._theme_key, QtCore.Qt.UserRole + 1)
                if combo.itemData(k, QtCore.Qt.ToolTipRole) != self.datasets[k].hint:
                    combo.setItemData(k, self.datasets[k].hint, QtCore.Qt.ToolTipRole)
            combo.setCurrentIndex(min(self.active, n - 1))
        self.chk_sync.setEnabled(n > 1)
        self.btn_add.setEnabled(n + len(self.recovery.items) < MAX_DATASETS)
        self.chk_sync.setVisible(n > 1)
        self.chk_probe.setVisible(n > 1)
        self.chk_highlight.setVisible(n > 1)
        self.chk_common.setVisible(n > 1 and self.chk_sync.isChecked()
                                   and len(set(self._moving_lengths())) > 1)
        self.btn_add.setText("＋ 添加对比数据" if n == 1 else "＋ 添加数据")
        self.btn_add.setVisible(n < MAX_DATASETS)
        if not n:
            self.compare_info.setText("未载入数据。")
        elif n == 1:
            self.compare_info.setText(
                f"已载入 1 / {MAX_DATASETS} 份数据。可再导入数据作对比。")
        else:
            self.compare_info.setText(
                f"已载入 {n} / {MAX_DATASETS} 份数据。{compare_summary(self.compare_plan(), n)}")

    def _update_status(self) -> None:
        if not self.datasets:
            self.status.set_context("就绪")
            self.stats_label.setToolTip("")
            self.stats_label.setText("")
            return
        self.tools.sync()
        vol = self.vol
        mode = self.mode
        s, r, t = self.pos["shot"], self.pos["recv"], self.pos["time"]
        info = self._stats
        prefix = f"数据{self.active + 1}｜" if len(self.datasets) > 1 else ""
        if all(ds.vol.is_single_trace for ds in self.datasets):
            position = f"{prefix}单道波形　{vol.nt} 采样　dt {vol.dt * 1000:g} ms"
        else:
            position = f"{prefix}S {s}   R {r}   T {t * vol.dt:.3f} s"
        if not calibration.step(vol, "time"):
            position = (f"{prefix}单道波形　{vol.nt} 采样" if vol.is_single_trace else
                        f"{prefix}S {s}   R {r}   采样点 {t}")
        self.status.set_context(position, "   ".join(calibration.descriptions(vol)))
        if not self.pipeline.has_valid_stats:
            self.stats_label.setText("抽样无有效值")
            self.stats_label.setToolTip("")
            return
        self.stats_label.setText(f"抽样 RMS  {info['rms']:.3g}")
        self.stats_label.setToolTip(
            f"最小 {info['min']:.6g}   最大 {info['max']:.6g}   RMS {info['rms']:.6g}\n"
            "按当前显示值抽样，受增益和抽稀影响。原始采样请查看「分析 → 区域统计」。")

    def _update_face_info(self) -> None:
        """三维标题行右侧的一行紧凑读数；长说明放在 tooltip 里（不占布局高度）。

        原来那四行说明有三行与状态栏重复（状态栏已经报了 S/R/T），而底部又摆了
        一行"定位到面"的提示 + 三个按钮 —— 全是冗余：在三维面上点一下、或在左栏
        选切片方向本来就会切到那一面。这里只留"当前在哪一面、序号与物理量"。
        """
        vol = self.reference_vol
        if vol is None:
            self.face_info.setText("--")
            self.face_info.setToolTip("")
            return
        ref = self.datasets[self.reference_index]
        mode = ref.mode
        s, r, t = ref.pos["shot"], ref.pos["recv"], ref.pos["time"]
        self.face_info.setText(
            f"{SLICE_LABELS[mode]} {ref.pos[mode]}／{vol.slice_index_range(mode) - 1}")
        step = calibration.step(vol, mode)
        unit = "s" if mode == "time" else "m"
        coordinate = f"{ref.pos[mode]*step:g} {unit}" if step else f"索引 {ref.pos[mode]}"
        self.face_info.setToolTip(coordinate)

    def _on_variable_selected(self) -> None:
        self.tools.sync_variable_values()
        info = self.table.current_info()
        if info is not None:
            self.status.setText(
                f"已选中 {info.key}　形状 {' × '.join(str(v) for v in info.shape)}　"
                f"{info.dtype}　{info.size_text}")

    def _on_active_changed(self, index: int) -> None:
        """切换当前数据：三维面板、左侧设置、波形都跟着这份数据走。"""
        if not self.datasets or not (0 <= index < len(self.datasets)):
            return
        self.tools.flush_seek()
        if self.section_grid.detail is not None and self.section_grid.detail != index:
            self.section_grid.show_detail(index)
            # show_detail catches up the newly visible panel. The other three
            # need no repaint until the grid or a different detail is shown.
            cached = self.pipeline.panel_cache.get((index, False))
            if (cached is not None and self.mode == self.datasets[index].mode
                    and not self._content_shown["right"]):
                self.active = int(index)
                self.renderer.update_statistics(index, self._display_settings())
                self._sync_controls()
                self._refresh_trace()
                self._update_status()
                self._update_group_summaries()
                self._update_face_info()
                return
        self.active = int(index)
        self.mode_ctl.set_value(self.mode)
        if self._content_shown.get("right"):
            self._ensure_view3d()
        if self.view3d is not None and self._content_shown.get("right"):
            self.view3d.set_volume(self.reference_vol)
        self._sync_gated_controls()          # 各数据源模式可能不同 → AGC 可用性跟着变
        self._refresh_all()
        self._update_face_info()

    def _on_sync_toggle(self, checked: bool) -> None:
        """打开同步时，把当前数据的选择一次性广播给其余数据。"""
        if checked and self.datasets:
            src = self.datasets[self.active]
            for k, ds in enumerate(self.datasets):
                if k == self.active:
                    continue
                ds.mode = src.mode
                ds.pos = {"shot": min(src.pos["shot"], ds.vol.ns - 1),
                          "recv": min(src.pos["recv"], ds.vol.nr - 1),
                          "time": min(src.pos["time"], ds.vol.nt - 1)}
            self.status.notify("剖面参数已同步。")
        self._sync_compare_controls()
        self._sync_gated_controls()
        if self.datasets:
            self._refresh_all()
            if checked:
                self.sync_viewports(self.active)

    def _on_mode(self, key: str) -> None:
        self.tools.flush_seek()
        if not self.datasets or key not in self.pos:
            return
        changed = self.mode != key
        self.mode = key
        if self.chk_sync.isChecked():
            for ds in self.datasets:
                ds.mode = key
        self._sync_gated_controls()      # 时间切片要把 AGC 置灰
        self._refresh_all()
        if self._content_shown.get("right"):
            self._ensure_view3d()
        if self.view3d is not None and self._content_shown.get("right"):
            self.view3d.focus_face(key)
        if changed and self._size_mode == "auto":
            self._relayout_content(animate=False)

    def _limit_note(self, ds):
        if not self.chk_sync.isChecked() or ds.mode != self.mode:
            return ""
        count = ds.vol.slice_index_range(ds.mode)
        if count <= 1 or self._shown_pos(ds.mode) < count:
            return ""
        unit = {"shot": "末炮 S", "recv": "末道 R", "time": "末帧 T"}[ds.mode]
        return f"{unit}={count-1}"

    def _moving_lengths(self):
        return [n for ds in self.datasets if (n := ds.vol.slice_index_range(self.mode)) > 1]

    def _common_changed(self):
        if self.datasets:
            self._stop()
            self._refresh_all()

    def _navigation_count(self) -> int:
        if not self.chk_sync.isChecked():
            return self.vol.slice_index_range(self.mode)
        lengths = self._moving_lengths()
        return (min if self.chk_common.isChecked() else max)(lengths, default=1)

    def _show_live_workspace(self):
        """A fresh selection or seek takes precedence over a transition frame."""
        if getattr(self.body_split, "_reveal", None):
            self.body_split._reveal.dismiss()
        preview = getattr(self.work_host, "_preview", None)
        if preview:
            preview.finish()

    def _on_slice_index(self, value: int) -> None:
        self._show_live_workspace()
        self.playback.move(value)

    def _step(self, delta: int) -> None:
        self.playback.step(delta)

    def _sync_scale_origins(self):
        v = self.vol
        indexed = self.coordinates.mode == "index"
        sources = calibration.origins(v)
        conflict = calibration.conflicts(v)
        unsure = False
        for i, button in enumerate(self.scale_actions):
            source = sources[i]
            pending = source in calibration.PENDING
            needed = calibration.relevant(v)[i]
            unsure |= pending and needed
            label = calibration.SOURCES[source]
            tip = label
            resettable = source == "manual" or i in conflict
            if i in conflict:
                value = v.meta["header_scales"][i]
                unit = f"{value*1000:g} ms" if not i else f"{value:g} m"
                tip = f"当前为{label}值，点击恢复文件标尺 {unit}"
            elif pending:
                tip = "此轴使用索引。编辑间隔或点击下方「启用参考值」后使用物理单位。"
            elif source == "shared":
                tip = "取自工作区中同形数据的标尺，可在左侧输入框覆盖。"
            elif resettable:
                tip = "恢复自动来源。优先使用文件或同形标尺，缺失时按设置使用预设或索引。"
            elif source == "preset":
                tip = "跟随「设置 → 坐标与标尺」中的预设。"
            button.setText(label)
            button.setIcon(QtGui.QIcon(icons.reset_view(15, style.TEXT_MUTE)) if resettable else QtGui.QIcon())
            button.setEnabled(needed and not indexed and resettable)
            button.setCursor(QtCore.Qt.PointingHandCursor if button.isEnabled() else QtCore.Qt.ArrowCursor)
            if button.property("conflict") != (i in conflict):
                button.setProperty("conflict", i in conflict)
                button.style().unpolish(button)
                button.style().polish(button)
            button.setVisible(needed)
            self.scale_labels[i].setVisible(needed)
            spin = getattr(self, "spin_" + calibration.FIELDS[i])
            spin.setVisible(needed)
            spin.setEnabled(not indexed)
            button.setToolTip(tip)
            button.setAccessibleName(calibration.FIELDS[i] + " " + tip)
        self.confirm_scales.setVisible(unsure and not indexed)
        self.apply_all_scales.setVisible(len(self.datasets) > 1 and not indexed)
        self.apply_all_scales.setEnabled(any(calibration.copy_axes(v, ds.vol)
                                             for ds in self.datasets if ds.vol is not v))
        self.undo_scales.setVisible(self._scale_undo is not None)
        kinds = {"index" if s in calibration.PENDING else s
                 for s, needed in zip(sources, calibration.relevant(v)) if needed}
        state = ("索引" if indexed else "有冲突" if conflict else
                 "预设" if kinds == {"preset"} else "自动" if kinds == {"index"} else "")
        self.btn_scales.setText("物理标尺" + (f" · {state}" if state else ""))
        self.btn_scales.setToolTip("可在「设置 → 坐标与标尺」切换默认坐标。缺少标尺的轴自动使用索引。")

    def _choose_scale(self, index):
        if not self.datasets or self.coordinates.mode == "index":
            return
        vol = self.vol
        if calibration.origins(vol)[index] != "manual" and index not in calibration.conflicts(vol):
            return
        calibration.reset_axis([ds.vol for ds in self.datasets], self.active, index)
        self._commit_scales(calibration.origins(vol))

    def _commit_scales(self, sources):
        calibration.apply(self.vol, sources)
        self._scale_undo = None
        calibration.share_missing((ds.vol for ds in self.datasets), self.coordinates)
        self._refresh_all()
        self._remember_session()
        self.status.notify(f"已更新数据 {self.active+1} 的标尺。")

    def _confirm_scales(self):
        if self.datasets:
            self._commit_scales(["manual" if needed and s in calibration.PENDING else s
                                 for s, needed in zip(calibration.origins(self.vol), calibration.relevant(self.vol))])

    def _apply_all_scales(self):
        if len(self.datasets) > 1:
            self._apply_scales()
            self.copy_scales(self.active, range(len(self.datasets)))

    def copy_scales(self, source, indices):
        volumes = [ds.vol for ds in self.datasets]
        origin = volumes[source]
        targets = [i for i in indices if i != source]
        changes = [(i+1, volumes[i].meta.get("header_scales", (None,)*3),
                    calibration.values(volumes[i]), calibration.values(origin),
                    calibration.copy_axes(origin, volumes[i])) for i in targets]
        if not any(row[-1] for row in changes):
            self.status.notify("请先启用参考值或输入标尺。")
            return
        if not confirm_scale_overrides(self, changes):
            return
        before = calibration.snapshot(volumes)
        for i in targets:
            calibration.copy_scales(origin, volumes[i])
        after = calibration.snapshot(volumes)
        if after == before:
            self.status.notify("所选数据已使用相同的标尺。")
            return
        self._scale_undo = before, after
        self._refresh_all()
        self._remember_session()
        self.status.notify(f"已应用数据 {source+1} 的标尺，可在「物理标尺」中撤销。")

    def _undo_scales(self):
        volumes = [ds.vol for ds in self.datasets]
        saved, self._scale_undo = self._scale_undo, None
        if not saved or sorted(calibration.snapshot(volumes)) != sorted(saved[1]):
            self.undo_scales.hide()
            return
        original = {key: (values, sources) for key, values, sources in saved[0]}
        for vol in volumes:
            values, sources = original[id(vol)]
            vol.dt, vol.dx, vol.ds = values
            calibration.apply(vol, sources)
        self._refresh_all()
        self._remember_session()
        self.status.notify("已恢复各份数据原来的标尺。")

    def _apply_scales(self) -> None:
        """只改当前数据实际编辑过的字段，避免控件舍入改变其他标尺。"""
        if not self.datasets:
            return
        spins = self.spin_dt, self.spin_dx, self.spin_ds
        values = tuple(s.value() for s in spins)
        if values == self._scale_baseline:
            return
        sources = list(calibration.origins(self.vol))
        for i, (old, new) in enumerate(zip(self._scale_baseline, values)):
            if old != new:
                setattr(self.vol, calibration.FIELDS[i], new)
                header = self.vol.meta.get("header_scales", (None,)*3)[i]
                if new == header:
                    sources[i] = "file"
                elif (self.coordinates.mode == "physical" and header is None
                      and abs(new - self.coordinates.preset[i]) < 1.e-12):
                    sources[i] = "preset"
                else:
                    sources[i] = "manual"
        self._commit_scales(sources)

    def _on_cmap(self) -> None:
        self._refresh_clim()

    def _on_clim_mode(self) -> None:
        mode = self.clim_combo.currentData()
        # 首次切到「手动」且还没填过值时，用 P98(|振幅|) 给一个推荐起点；
        # 之后用户改过的值不再覆盖。
        if (mode == "manual" and self.datasets
                and getattr(self, "_clim_mode_prev", None) != "manual"
                and abs(float(self.spin_manual.value()) - 1.0) <= 1e-12):
            value = self._recommended_manual_halfwidth()
            if value is not None:
                self.spin_manual.blockSignals(True)
                self.spin_manual.setValue(value)
                self.spin_manual.blockSignals(False)
                self.status.setText(f"手动半宽：{value:.6g}")
        self._clim_mode_prev = mode
        self._sync_gated_controls()
        if self.datasets:
            for k in range(len(self.datasets)):
                self._recompute_base_clim(k)
            self._refresh_density()

    def _on_contrast(self, value: int) -> None:
        # 方向：数值越大 → 半窗宽越小 → 裁掉的样点越多、画面越「硬」。
        # 也就是 200% 表示窗口减半、对比度翻倍，和滑块名字一致。
        self._clim_scale = 100.0 / max(1, int(value))
        if self.datasets and not self._clim_timer.isActive():
            # 不重启已经排队的帧，连续拖动时也能看到中间结果。
            self._clim_timer.start()

    def _flush_contrast(self, _value: int | None = None) -> None:
        """滑杆松手 / 输入框提交：立刻补上最后一次对比度变化。"""
        if self._clim_timer.isActive():
            self._clim_timer.stop()
            self._apply_contrast()

    def _apply_contrast(self) -> None:
        if self.datasets:
            self._refresh_clim()

    @staticmethod
    def _target_axis_for(mode: str) -> str | None:
        """当前切片下，绿线可移动的那一根轴。时间切片不提供选道。"""
        if mode == "shot":
            return "recv"
        if mode == "recv":
            return "shot"
        return None

    def sync_viewports(self, slot):
        """Match the visible window only when the selected sample grids agree."""
        if not self.chk_sync.isChecked() or slot not in self.render_slots():
            return
        source = self.panels[slot].view
        xr, yr = source.viewRange()
        for k in self.render_slots():
            if k == slot or self.datasets[k].mode != self.datasets[slot].mode:
                continue
            target = self.panels[k].view
            if (source._full == target._full and source._extent == target._extent
                    and target.viewRange() != [xr, yr]):
                target.setRange(xRange=xr, yRange=yr, padding=0)
        self.section_grid.sync_axes()

    def _apply_target_index(self, slot: int, axis: str | None, value: int) -> None:
        """把某个数据源的目标道切到 ``value``；同步打开时广播到全部数据源。"""
        if axis is None or not (0 <= slot < len(self.datasets)):
            return
        self.sync_viewports(slot)
        switched = self.active != slot
        self.active = slot
        limit = {"shot": "ns", "recv": "nr", "time": "nt"}[axis]
        for k, ds in enumerate(self.datasets):
            if k != slot and not self.chk_sync.isChecked():
                continue
            ds.pos[axis] = int(np.clip(value, 0, getattr(ds.vol, limit) - 1))
        if switched:
            self._on_active_changed(slot)
            return
        # 只换目标道：单道波形与绿线更新，剖面图本身不动。
        self._refresh_trace()
        self._update_references()
        self._update_slice_info()
        self._update_status()
        # 三维里另一根轴上的切片要跟着走；时间切片位置不变。
        if self._content_shown.get("right") and not self._face_timer.isActive():
            self._face_timer.start(32)

    def _on_reference_drag(self, slot: int, col: int) -> None:
        """拖动绿线：``col`` 是视图映射回原始网格的横向列号。"""
        if not self.datasets or not (0 <= slot < len(self.datasets)):
            return
        axis = self._target_axis_for(self.datasets[slot].mode)
        self._apply_target_index(slot, axis, int(col))

    def _on_trace_step(self, slot: int, delta: int) -> None:
        """聚焦剖面时 ←/→：目标道单步移动。"""
        if not self.datasets or not (0 <= slot < len(self.datasets)):
            return
        ds = self.datasets[slot]
        axis = self._target_axis_for(ds.mode)
        if axis is None:
            return
        self._apply_target_index(slot, axis, int(ds.pos.get(axis, 0)) + int(delta))

    def _on_pick(self, k: int, col: int, row: int) -> None:
        """剖面点击 → 把位置传给另外两个轴，并更新单道波形。

        多数据对比时，被点的那块升为当前数据；同步打开时把点击位置的物理道
        同步给所有数据源（"对比模式下同步更改所有数据显示的道"）。
        """
        if not self.datasets or not (0 <= k < len(self.datasets)):
            return
        self._show_live_workspace()
        self.sync_viewports(k)
        # 双击复位的第一次 release 也会走到这里：先留一份撤销快照，双击时还原
        self._pick_undo = {
            "slot": k,
            "t": time.monotonic(),
            "active": self.active,
            "pos": [dict(d.pos) for d in self.datasets],
        }
        self.active = k
        ds = self.datasets[k]
        vol, mode = ds.vol, ds.mode

        def apply(target: Dataset, tcol: int, trow: int) -> None:
            tv = target.vol
            if mode == "shot":        # 固定 S，横轴 R、纵轴 T
                target.pos["recv"] = int(np.clip(tcol, 0, tv.nr - 1))
                target.pos["time"] = int(np.clip(trow, 0, tv.nt - 1))
            elif mode == "recv":      # 固定 R，横轴 S、纵轴 T
                target.pos["shot"] = int(np.clip(tcol, 0, tv.ns - 1))
                target.pos["time"] = int(np.clip(trow, 0, tv.nt - 1))
            else:                     # 固定 T，横轴 R、纵轴 S
                target.pos["recv"] = int(np.clip(tcol, 0, tv.nr - 1))
                target.pos["shot"] = int(np.clip(trow, 0, tv.ns - 1))

        apply(ds, col, row)
        if self.chk_sync.isChecked():
            for other in self.datasets:
                if other is not ds:
                    apply(other, col, row)
        if self._pick_undo["active"] != k:
            self._on_active_changed(k)
            return
        self._refresh_faces()
        self._refresh_trace()
        self._update_references()
        self._sync_controls()
        self._update_status()

    def _on_view_double_click(self, slot: int) -> None:
        """双击复位视野：把双击手势里第一次 release 造成的取道撤回去。

        双击在 Qt 里是 ``press → release → dblclick → release``，第一个 release
        已经发过 ``picked``。若不在双击时还原，绿线与单道波形会留在双击点，
        看起来就像"复位把绿线挪走了"。
        """
        undo, self._pick_undo = self._pick_undo, None
        if undo is None or undo["slot"] != slot:
            return
        limit = (QtWidgets.QApplication.doubleClickInterval() / 1000.0) * 1.5
        if time.monotonic() - undo["t"] > limit:
            return
        if len(undo["pos"]) != len(self.datasets):
            return
        for ds, pos in zip(self.datasets, undo["pos"]):
            ds.pos = dict(pos)
        self.active = min(max(undo["active"], 0), len(self.datasets) - 1)
        self._refresh_all()
        self._update_face_info()

    def _on_hover(self, k: int, col: int, row: int) -> None:
        if not (0 <= k < len(self.datasets)) or k >= len(self.panels):
            return
        ds = self.datasets[k]
        vol, mode = ds.vol, ds.mode
        # 两行、每行"索引 + 物理量"，固定列宽：等宽字体下两列对齐，数字位数变化
        # 也不会让胶囊忽宽忽窄。**刻意压到 14 字符一行** —— 三块并排时每块面板
        # 只有 200px 出头，读数再宽就得在窄面板里省略掉数值，那就没意义了。
        if mode == "shot":
            left = f"R {col:<4d}{col * vol.dx:>7.1f} m"
            right = f"T {row:<4d}{row * vol.dt:>7.3f} s"
        elif mode == "recv":
            left = f"S {col:<4d}{col * vol.ds:>7.1f} m"
            right = f"T {row:<4d}{row * vol.dt:>7.3f} s"
        else:
            left = f"R {col:<4d}{col * vol.dx:>7.1f} m"
            right = f"S {row:<4d}{row * vol.ds:>7.1f} m"
        x_step, y_step = calibration.axes(vol, mode)
        if not x_step:
            left = f"炮号 {col}" if mode == "recv" else f"道号 {col}"
        if not y_step:
            right = f"炮号 {row}" if mode == "time" else f"采样点 {row}"
        s = col if mode == "recv" else row if mode == "time" else ds.pos["shot"]
        r = ds.pos["recv"] if mode == "recv" else col
        t = ds.pos["time"] if mode == "time" else row
        raw = vol.data[s, r, t] if 0 <= s < vol.ns and 0 <= r < vol.nr and 0 <= t < vol.nt else np.nan
        amp = amplitude(raw) if np.isfinite(raw) else "缺失 / 无效"
        panel = self.panels[k]
        area = panel.view.image_rect()
        compact = ((area.height() < 135 or area.width() < 160)
                   and self.status.can_show_coordinates())
        coords = f"{left}    {right}" if compact else ""
        if self.probe.move(k, (s, r, t), coords):
            panel.reset_hover()
        else:
            panel.set_hover(f"{left}\n{right}\n原值  {amp}")

    def _focus_face(self, key: str) -> None:
        """切到某个面的切片模式，并把三维相机转到正视该面的方位。"""
        if not self.datasets:
            return
        self.mode_ctl.set_value(key)
        self._on_mode(key)

    # ================================================================== 播放
    def _toggle_play(self) -> None:
        if self._timer.isActive() or self.docking.paused:
            self._stop()
        elif self.datasets and self._navigation_count() > 1:
            self._show_live_workspace()
            self.tools.flush_seek()
            self._timer.start(int(self.speed_combo.currentData()))
            self.tools.show_play_state(True)

    def _stop(self) -> None:
        self.docking.paused = False
        self._timer.stop()
        self.playback.cancel()
        if self.btn_play.text() != "播放":
            self.tools.show_play_state(False)

    def _on_speed(self) -> None:
        """播放中改速度立刻生效。

        定时器只有在 start() 那一刻取一次间隔，之后下拉框怎么变它都不管 ——
        所以播放中改挡位原先毫无反应，得手动把新间隔塞回去。
        没在播放时不用动：下次 start 会读新值。
        """
        if self._timer.isActive():
            self._timer.setInterval(int(self.speed_combo.currentData()))

    def _tick(self) -> None:
        self.playback.tick()

    # ============================================================== 拖放导入
    def dragEnterEvent(self, ev) -> None:               # noqa: N802 （Qt 接口名）
        if self._import_busy:
            ev.ignore()          # 上一次导入（弹框 / 读文件）还没结束：忽略后续拖放
            return
        if ev.mimeData().hasUrls() and any(
                self._is_supported(u.toLocalFile()) for u in ev.mimeData().urls()):
            if self.slice_empty.isVisible():
                self.slice_empty.highlight_drop(True)
            ev.acceptProposedAction()
        else:
            ev.ignore()

    def dragLeaveEvent(self, ev) -> None:
        self.slice_empty.highlight_drop(False)
        super().dragLeaveEvent(ev)

    def dragMoveEvent(self, ev) -> None:                # noqa: N802 （Qt 接口名）
        if ev.mimeData().hasUrls() and not self._import_busy:
            ev.acceptProposedAction()

    def dropEvent(self, ev) -> None:                    # noqa: N802 （Qt 接口名）
        """拖入文件即导入。

        拖一个文件 = 打开；一次拖多个 = 依次导入（第一个照流程走，后面同形状的
        自动作为对比数据追加）。

        **载入动作要推迟一帧再做**：拖放事件此时还压在 Windows 的拖放循环里没退干净，
        若在这里直接弹模态框（轴序 / 意图确认），会把整个桌面的拖放输入一起冻住 ——
        表现就是"连资源管理器窗口都拖不动了"。``singleShot(0)`` 让 dropEvent 先返回，
        拖放循环彻底结束，再开始读文件 / 弹框。
        """
        self.slice_empty.highlight_drop(False)
        if self._import_busy:
            ev.ignore()
            return
        paths = [u.toLocalFile() for u in ev.mimeData().urls()]
        paths = [p for p in paths if self._is_supported(p)]
        if not paths:
            return                      # 不支持的类型：保持原有的"静默忽略"，不弹意图框
        ev.acceptProposedAction()
        QtCore.QTimer.singleShot(0, self, lambda items=list(paths): self._import_paths(items))

    def open_selections(self, paths, specs):
        """Restore an explicit new-window handoff without a second axis prompt."""
        from .batch_import import Selection
        if not 1 <= len(paths) == len(specs) <= MAX_DATASETS:
            raise LoadError("文件和变量数量不匹配。")
        choices = []
        for path, spec in zip(paths, specs):
            infos = self.dataset_service.list_variables(path)
            if not infos:
                return
            choices.append(Selection.unpack(infos, spec))
        self._import_paths(paths, choices=choices)

    def _import_paths(self, paths: list[str], pick: bool = True, choices=None, *, replace_current=False, variables=None) -> bool | None:
        """多选时集中核对变量和轴序，单文件沿用原有导入流程。"""
        if not paths:
            return
        if self._import_busy or (replace_current and (len(paths) != 1 or not self.datasets)):
            return False
        if any(Path(p).suffix.lower() == ".svfig" for p in paths):
            if len(paths) > 1:
                self._error("请单独打开绘图工程", "一次只能打开一个 .svfig 工程。")
                return
            from .figure_project import open_project
            open_project(self, Path(paths[0]).absolute())
            return
        # 扫掠播放中先停表：导入会改变切片位置，边播边载必然错乱
        if self._timer.isActive():
            self._stop()
            self.status.setText("已停止扫掠播放。")
        from .loading import LoadCard
        service = self.dataset_service
        card = service.card = LoadCard(self, paths)
        self._import_busy = True
        try:
            if variables:
                return self._import_variables(paths[0], *variables, replace_current=replace_current)
            selections = choices or [None] * len(paths)
            if choices is None and pick and len(paths) > 1:
                from .batch_import import BatchImport
                if len(paths) > MAX_DATASETS:
                    self._error("文件过多", f"一次最多对比 {MAX_DATASETS} 份数据。")
                    return
                try:
                    sources = []
                    for card.index, path in enumerate(paths):
                        infos = service.list_variables(path)
                        if not infos:
                            return
                        sources.append((path, infos))
                    dialog = BatchImport(self, sources)
                except (OSError, LoadError) as exc:
                    self._error("无法读取文件", str(exc))
                    return
                card.pause()
                if not dialog.exec():
                    self.status.setText("已取消导入。")
                    dialog.deleteLater()
                    return
                selections = dialog.selections()
                paths = [row.path for row in dialog.rows]
                dialog.deleteLater()
            return self._install_paths(paths, selections, pick, replace_current)
        finally:
            service.card = None
            self._import_busy = False
            card.finish()

    def _import_variables(self, path, infos, items, *, replace_current=False):
        service = self.dataset_service
        # Already visible members remain in place when a file is opened again.
        new = [info for info in items if service.variable_index(path, info.key) is None]
        if not new:
            return bool(items) and service.locate(service.variable_index(path, items[0].key))
        reserved = len(self.datasets) + len(self.recovery.items) if self.datasets else 0
        if (replace_current and len(new) > 1) or reserved + len(new) - int(replace_current) > MAX_DATASETS:
            self._error("已达上限", "替换当前数据时只能选择一个变量。" if replace_current else
                        f"最多同时对比 {MAX_DATASETS} 份数据，可在新窗口打开。")
            return False
        choices = service.prepare_variables(path, infos, new,
                    separate=not getattr(items, "share_axes", True))
        if not choices:
            self.status.setText("已取消载入。")
            return False
        return self._install_paths([path] * len(new), choices, True, replace_current, explicit=True)

    def _install_paths(self, paths, selections, pick, replace_current, *, explicit=False):
        service = self.dataset_service
        card = service.card
        card.paths = list(paths)
        if explicit:
            base = [d.vol for i, d in enumerate(self.datasets) if not (replace_current and i == self.active)]
            combined = base + [c.preview() for c in selections]
            if len(combined) + (len(self.recovery.items) if self.datasets else 0) > MAX_DATASETS:
                self._error("已达上限", "最多同时对比 4 份数据。可移除部分数据或在新窗口打开。")
                return False
            if not compare_plan(combined).ok:
                self._error("无法一起载入", compare_refusal(combined))
                return False
        if len(selections) > 1 and all(selections):
            from .dataset_service import LARGE_LOAD_BYTES
            total = sum(c.info.nbytes for c in selections if c.info.ndim <= 3
                        and len(c.infos) > 1)
            if total >= LARGE_LOAD_BYTES:
                service.pause_progress()
                if QtWidgets.QMessageBox.question(self, "多变量载入",
                        f"所选变量解压后合计约 {total / 1024**3:.2f} GiB，显示和分析还会占用额外内存。继续载入？",
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
                        QtWidgets.QMessageBox.Cancel) != QtWidgets.QMessageBox.Yes:
                    return False
        staged = [] if len(paths) > 1 and all(selections) else None
        snap = service._source_snapshot()
        for i, (path, choice) in enumerate(zip(paths, selections)):
            card.index = i
            remaining = list(zip(paths[i+1:], selections[i+1:]))
            if not self._import_one(path, first=(i == 0), pick=pick, choice=choice, staged=staged,
                                    remaining=remaining, replace_current=replace_current, explicit=explicit):
                if staged is not None:
                    service._restore_source(snap)
                return False
        if staged:
            originals = [ds.vol for ds in self.datasets]
            if staged[0][3] == "replace":
                originals.pop(self.active)
            volumes = originals + [vol for vol, *_ in staged]
            reserved = len(self.recovery.items) if self.datasets else 0
            if len(volumes) + reserved > MAX_DATASETS or not compare_plan(volumes).ok:
                service._restore_source(snap)
                self._error("无法一起载入", f"最多同时对比 {MAX_DATASETS} 份数据。"
                            if len(volumes) + reserved > MAX_DATASETS else compare_refusal(volumes))
                return False
            with service.grouped_install():
                for vol, path, choice, intent in staged:
                    self.tools.remember_source(path, choice.infos)
                    install = self._apply_replace if intent == "replace" else self._append_dataset
                    if not install(vol, path, choice.info.key):
                        return False
            self.status.setText(f"已载入 {len(staged)} 份数据。")
        return True

    def _choose_variable(self, path: str, infos: list, ask: bool = True, *, replace=False):
        """这次要载入哪个变量。

        优先级：「最近」里指定的那个 → 只有一个变量就直接用 → 其余情况问用户。
        """
        want = self._pending_var_key
        if want:
            hit = next((i for i in infos if i.key == want), None)
            if hit is not None:
                return hit
        if not infos:
            return None
        if len(infos) == 1:
            return infos[0]
        if not ask:
            candidates = [v for v in infos if 1 <= len(v.shape) <= 3 and min(v.shape) > 0]
            if self.datasets:
                previous = self.datasets[-1]
                for item in candidates:
                    if item.key == previous.key and sorted(item.shape) == sorted(previous.vol.shape[-len(item.shape):]):
                        return item
            return max(candidates or infos, key=lambda item: len(item.shape))
        return self.dataset_service.pick_variable(path, infos, replace=replace)

    def _import_one(self, path: str, first: bool = False,
                    pick: bool = True, choice=None, remaining=(), replace_current=False, staged=None, explicit=False) -> bool:
        """导入单个文件：读变量清单 → 选变量 → 轴序 → （有数据时）问对比还是替换 → 装配。

        **变量在载入前就选好**：以前是"先载第一个、再在左栏换"，换一次要重读整个文件、
        还得再选一遍轴序；现在一次导入只读一次盘、只问一次轴序。
        """
        if not path or not Path(path).exists():
            self._error("文件不存在", f"找不到 {path}")
            return False
        try:
            infos = choice.infos if choice else self.dataset_service.list_variables(path)
        except LoadError as exc:
            self._error("无法读取文件", str(exc))
            return False
        except Exception as exc:                        # pragma: no cover
            self._error("无法读取文件", f"{type(exc).__name__}: {exc}")
            return False
        if not infos:
            self.status.setText("扫描已取消或文件没有可用变量。")
            return False

        if self._relocating and self._pending_var_key and not any(
                v.key == self._pending_var_key for v in infos):
            self._error("无法重新定位", f"所选文件中没有变量 {self._pending_var_key}，已保留原记录。")
            return False
        snap = self.dataset_service._source_snapshot()
        p = Path(path)
        self.src_path = path
        self.file_label.setText(f"{p.parent}  ▸  {p.name}")
        self.table.fill(infos)
        self.btn_load.setEnabled(True)
        self.src_info.setText(f"共 {len(infos)} 个可用变量。")
        info = choice.info if choice else self._choose_variable(path, infos, ask=pick, replace=replace_current)
        if isinstance(info, list):
            self.dataset_service._restore_source(snap)
            return self._import_variables(path, infos, info, replace_current=replace_current)
        if info is None:
            self.dataset_service._restore_source(snap)
            self.status.setText("已取消导入。")
            return False
        if (not replace_current and choice is None and first and not self._relocating
                and (len(infos) > 1 or self._pending_var_key)):
            existing = self.dataset_service.variable_index(path, info.key)
            if existing is not None:
                self.dataset_service._restore_source(snap)
                return self.dataset_service.locate(existing)
        intent = None
        if staged or (explicit and not replace_current):
            intent = "compare"
        elif self.datasets:
            if choice is None:
                from .batch_import import Selection
                if info.ndim > 3 or min(info.shape, default=1) < 1:
                    self.dataset_service._restore_source(snap)
                    self._error("无法载入", "请选择非空的一至三维数据。")
                    return False
                resolved = self.dataset_service.resolve_roles(path, info)
                if resolved is None:
                    self.dataset_service._restore_source(snap)
                    return False
                roles, remember = resolved
                extra = loaders.load_meta(path, info.key)
                scales = tuple(float(extra.get(name) or spin.value()) for name, spin in
                               (("dt", self.spin_dt), ("dx", self.spin_dx), ("ds", self.spin_ds)))
                choice = Selection(infos, info, roles, scales, remember)
            try:
                proxy = choice.preview()
            except LoadError as exc:
                self.dataset_service._restore_source(snap)
                self._error("轴序不正确", str(exc))
                return False
            intent = "replace" if replace_current else self._ask_import_intent(proxy, path, first=first)
            if intent not in ("compare", "replace"):
                self.dataset_service._restore_source(snap)
                if intent == "new":
                    batch = [(path, choice), *remaining]
                    self.new_window([p for p, _ in batch], [c.packet() for _, c in batch])
                else:
                    self.status.setText("已取消导入。")
                return False
        self.table.select_key(info.key)
        if staged is None:
            self.tools.remember_source(path, infos)
        if len(info.shape) <= 1:
            vol = self.dataset_service.build_trace_vol(path, info.key, info)
        else:
            if choice:
                from dataclasses import replace
                vol = self._build_variable_vol(path, info.key, replace(info, roles=tuple(choice.roles)))
            else:
                vol = self._build_variable_vol(path, info.key, info)
        if vol is not None and choice:
            vol.dt, vol.dx, vol.ds = choice.scales
            if choice.scale_sources:
                calibration.apply(vol, choice.scale_sources)
            elif choice.reviewed:
                header = vol.meta.get("header_scales", (None,) * 3)
                calibration.apply(vol, [
                    ("file" if h == v else "manual") if needed else old
                    for h, v, needed, old in zip(header, choice.scales, calibration.relevant(vol),
                                                  calibration.origins(vol))])
            if choice.remember and not info.roles and info.ndim > 1:
                loaders.set_axis_memory(f"{loaders.file_fingerprint(path)}:{info.key}", choice.roles)
        if vol is not None and not (choice and choice.reviewed):
            saved = self._remembered_scales(path, info.key, vol.meta.get("source_roles", ()))
            if any(saved):
                origins = list(calibration.origins(vol))
                for i, field in enumerate(calibration.FIELDS):
                    if saved[i] is not None:
                        setattr(vol, field, saved[i])
                        origins[i] = "manual"
                calibration.apply(vol, origins)
        if vol is None:
            self.dataset_service._restore_source(snap)
            return False
        if staged is not None:
            staged.append((vol, path, choice, intent))
            return True
        if not self.datasets:
            # 没有数据：直接载入，不弹意图框
            ok = self._install_primary(vol, path, info.key)
            if not ok:
                self.dataset_service._restore_source(snap)
            return ok

        ok = (self._append_dataset(vol, path, info.key) if intent == "compare"
              else self._apply_replace(vol, path, info.key))
        if not ok:
            self.dataset_service._restore_source(snap)
        return ok

    @staticmethod
    def _shape_text(vol: SeisVolume) -> str:
        """尺寸文案带上维度标签：对比时"1 × 72 × 700"光看数字分不清是二维还是一维。"""
        tag = {0: "单道", 1: "二维剖面", 2: "三维"}[volume_rank(vol)]
        return f"{tag}　{vol.ns} × {vol.nr} × {vol.nt}（S × R × T）"

    def _ask_import_intent(self, vol: SeisVolume, path: str,
                           first: bool = False) -> str | None:
        """按维度选择对比、替换、新窗口打开或取消，尚未读入完整数据。"""
        vols = [d.vol for d in self.datasets] + [vol]
        plan = compare_plan(vols)
        blocked = plan.ok and len(self.datasets) + len(self.recovery.items) >= MAX_DATASETS
        if not first and plan.ok and not blocked:
            self.status.notify("已追加为对比数据。")
            return "compare"
        base = self.reference_vol or self.datasets[0].vol
        dup = self.dataset_service.variable_index(path, vol.name) is not None
        self.dataset_service.pause_progress()
        dlg = ImportIntentDialog(
            Path(path).name, self._shape_text(vol), self._shape_text(base),
            allow_compare=plan.ok and not blocked,
            compare_blocked=blocked,
            dup_warning="此变量已在工作区中。" if dup and not blocked else "",
            compare_note=compare_summary(plan, len(vols)) if plan.ok else "",
            refuse_reason="" if plan.ok else compare_refusal(vols),
            parent=self)
        dlg.exec()
        return dlg.choice

    def _apply_replace(self, vol: SeisVolume, path: str, key: str) -> bool:
        """「替换」的落地：单份时替换它，对比模式下替换当前激活的那一份。

        形状与当前激活的一份相同 → 沿用它的切片位置与模式（``_replace_active``）；
        不同 → 当作换了一份新数据，重新给默认模式并让窗口自适应（``_install_primary``）。
        """
        if len(self.datasets) <= 1:
            if tuple(vol.shape) == tuple(self.datasets[0].vol.shape):
                return self._replace_active(vol, path, key)
            return self._install_primary(vol, path, key)
        return self._replace_active(vol, path, key)

    # ============================================================ 会话 / 最近
    # 两件事放在一起：「最近」是"我想再打开那个文件"，会话恢复是"把我上次的
    # 一整套摆回来"。都存 QSettings，都容忍"文件已经不在了"。
    def _remembered_scales(self, path, key, roles):
        """Apply manual values only to the same file version, variable and axis order."""
        if _PERSIST_UI:
            identity = session.recent_id(path, key)
            recent = next((e for e in self._recent_entries()
                           if session.recent_id(e.path, e.key) == identity), None)
            if (recent and recent.fingerprint and "manual" in recent.scale_sources
                    and recent.scale_roles == tuple(roles)
                    and recent.fingerprint == loaders.source_version(path)):
                return tuple(x if s == "manual" else None
                             for x, s in zip(recent.scales, recent.scale_sources))
        return (None,) * 3

    def _recent_entries(self) -> list:
        return session.parse_recent(
            self._settings.value("session/recent", "", type=str))

    def _save_recent(self, items) -> None:
        self._settings.setValue("session/recent", session.dump_recent(items))
        self._settings.sync()
        if not self.datasets:
            self.recent_shortcuts.refresh(self._recent_entries())

    def _forget_recent(self, entry) -> None:
        identity = session.recent_id(entry.path, entry.key)
        keep = [e for e in self._recent_entries()
                if session.recent_id(e.path, e.key) != identity]
        self._save_recent(keep)

    def _restore_enabled(self) -> bool:
        return bool(self._settings.value("session/restore", True, type=bool))

    def _set_restore_enabled(self, on: bool) -> None:
        self._settings.setValue("session/restore", bool(on))
        self.status.setText("下次启动将恢复上次的数据。" if on
                            else "下次启动不再自动恢复数据。")

    def _recent_text(self, entry, mark: str, fm, width=None) -> str:
        """菜单里那一行文字：文件名可以省略，**变量名尽量完整保留**。

        同一目录下常放同一份数据的多个处理结果，文件名几乎一样，
        真正用来区分的是变量名 —— 所以优先省略文件名（中间省略，留头留尾）。
        """
        elide = QtCore.Qt.TextElideMode.ElideMiddle
        name = Path(entry.path).name or entry.path
        if entry.alias:
            name = f"{entry.alias}  ·  {name}"
        key = f" · {entry.key}" if entry.key else ""
        # 变量名太长（比如 seismic_marchenko_result）时它自己也省略一下
        width = width or self.RECENT_NAME_W
        key_width = min(self.RECENT_KEY_W, width-65)
        if fm.horizontalAdvance(key) > key_width:
            key = " · " + fm.elidedText(entry.key, elide,
                                        key_width - fm.horizontalAdvance(" · "))
        budget = width - fm.horizontalAdvance(key) \
            - fm.horizontalAdvance(mark)
        return fm.elidedText(name, elide, max(60, budget)) + key + mark

    def _fill_recent_menu(self) -> None:
        """每次弹出时现读设置 —— 免得维护一份和配置不同步的缓存。"""
        self._settings.sync()
        menu = self.recent_menu
        menu.clear()
        self.project_menu.clear()
        self.session_menu.clear()
        from .figure_project import recent
        projects = recent(self)
        history = self._other_sessions()
        for item in self.recovery.items:
            group = menu.addMenu(f"待恢复 · {item.entry.label()} · {item.reason}".replace("&", "&&"))
            self.recovery.actions(group, item)
        if self._cleared and not self.datasets:
            menu.addAction(f"恢复清空前的 {len(self._cleared['sources'])} 份数据\tCtrl+Z", self.restore_cleared)
            menu.addSeparator()
        items = self._recent_entries()
        if not items and not projects and not self.recovery.items and not (not self.datasets and (history or self._cleared)):
            empty = menu.addAction("（还没有打开过文件）")
            empty.setEnabled(False)
        fm = menu.fontMetrics()
        menu.add_files(items)
        if items:
            menu.addAction("清空最近记录", self._clear_recent_history)
        if items and (projects or (history and not self.datasets)):
            menu.addSeparator()
        if projects:
            previous = self.project_menu
            menu.addMenu(previous)
            for path in projects:
                file = Path(path)
                label = f"{file.name}　·　{file.parent.name}".replace("&", "&&")
                action = previous.addAction(fm.elidedText(label, QtCore.Qt.ElideMiddle, 390))
                action.setToolTip(path)
                action.triggered.connect(lambda checked=False, p=path: self.open_path(p))
        if history and not self.datasets:
            others = self.session_menu
            menu.addMenu(others)
            for saved in history:
                name = saved.entries[saved.active].label().replace("&", "&&")
                if len(saved.entries) > 1:
                    name += f" 等 {len(saved.entries)} 份"
                action = others.addAction(fm.elidedText(name, QtCore.Qt.ElideMiddle, 390))
                action.setToolTip(saved.entries[saved.active].path)
                action.triggered.connect(lambda checked=False, value=saved: self.restore_last_session(value))

    def _clear_recent_history(self):
        if QtWidgets.QMessageBox.question(self, "清空最近记录",
                "清空文件和变量的打开历史？不会删除文件或关闭当前工作区。",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
                QtWidgets.QMessageBox.Cancel) == QtWidgets.QMessageBox.Yes:
            self._save_recent([])

    def _open_recent(self, entry) -> None:
        """打开一条最近记录：仍然走标准导入流程（会问对比还是替换）。"""
        path = entry.path
        if not entry.exists():
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, f"重新定位 {Path(entry.path).name}", self._dir_hint(),
                "地震数据 (*.sgy *.segy *.su *.npy *.npz *.mat);;所有文件 (*)")
            if not path or Path(path).suffix.lower() == ".svfig":
                return
        # 记住"要载入哪个变量"：多变量文件里用户上次选的未必是第一个
        self._pending_entry = (entry, path)
        self._pending_var_key = entry.key or None
        self._relocating = (entry, path) if path != entry.path else None
        try:
            if self._import_paths([path]) and path != entry.path:
                self.status.notify(f"已重新定位至 {path}")
        finally:
            self._pending_entry = None
            self._pending_var_key = None
            self._relocating = None

    def _other_sessions(self):
        keys = sorted((k for k in self._settings.allKeys() if k.startswith("session/extra/")), reverse=True)
        return [saved for k in keys if (saved := session.parse(self._settings.value(k, "", type=str)))]

    def _archive_unavailable(self):
        """A new, unrelated group must not compete with four offline slots."""
        if self.datasets or not self.recovery.items:
            return
        if _PERSIST_UI:
            offline = self.recovery.snapshot([], 0, {})
            if offline not in self._other_sessions():
                self._settings.setValue(f"session/extra/{time.time_ns()}", session.dump(offline))
                self._trim_workspaces()
                self._settings.sync()
        self.recovery.items.clear()
        self.recovery.sync_rows()

    def _trim_workspaces(self):
        keys = sorted(k for k in self._settings.allKeys() if k.startswith("session/extra/"))
        for old in keys[:-5]:
            self._settings.remove(old)

    def _remember_session(self, *, closing=False) -> None:
        if not self.datasets:
            self._recent_live = {}
        if not _PERSIST_UI or self._restoring:
            return
        if not self.datasets and self._preserve_session:
            return
        key = f"session/extra/{self._session_id}" if self.independent else "session/last"
        if not self.datasets and not self.recovery.items:
            self._settings.remove(key)
            self._settings.sync()
            return
        self._preserve_session = False
        entries = [session.Entry(path=ds.path or "", key=ds.key or "",
                                 name=ds.vol.name, alias=ds.alias, mode=ds.mode, pos=dict(ds.pos),
                                 scales=calibration.values(ds.vol),
                                 scale_sources=calibration.origins(ds.vol),
                                 scale_roles=tuple(ds.vol.meta.get("source_roles", ())),
                                 component=ds.vol.meta.get("complex_component", ""),
                                 fingerprint=ds.vol.meta.get("file_version", ""))
                   for ds in self.datasets]
        state = self.recovery.snapshot(entries, self.active, display_state(self))
        snapshot = session.dump(state)
        if self.independent and not any(e.path for e in state.entries):
            self._settings.remove(key)
        else:
            self._settings.setValue(key, snapshot)
        self._settings.sync()
        if self.independent:
            self._trim_workspaces()
        if not closing:
            self._update_recent(entries)
        self._settings.sync()

    def _update_recent(self, entries):
        if not any(e.path for e in entries):
            return
        if self.router:
            try:
                with instances.locked(self.router.folder, "recent.lock"):
                    self._settings.sync()
                    self._merge_recent(entries)
                return
            except OSError:
                _LOG.warning("最近文件记录正忙")
                return
        self._merge_recent(entries)

    def _merge_recent(self, entries):
        items = self._recent_entries()
        # Replace the missing record before enforcing MAX_RECENT, inside the
        # normal successful import's settings lock.
        if self._relocating:
            old, target = self._relocating
            if any(e.path and Path(e.path) == Path(target) for e in entries):
                identity = session.recent_id(old.path, old.key)
                items = [e for e in items if session.recent_id(e.path, e.key) != identity]
        # A view/scale update may change metadata but must never reorder history
        # or add back a record that the user deliberately removed.
        previous = getattr(self, "_recent_live", {})
        current = {}
        updated, opened = {}, []
        for entry, dataset in zip(entries, self.datasets):
            if not entry.path:
                continue
            identity = session.recent_id(entry.path, entry.key)
            current[identity] = id(dataset)
            if previous.get(identity) != id(dataset):
                opened.append(entry)
            updated[identity] = entry
        self._recent_live = current
        items = [updated.get(session.recent_id(e.path, e.key), e) for e in items]
        for entry in opened:
            items = session.push_recent(items, entry)
        self._save_recent(items)

    def startup_session(self):
        if _PERSIST_UI and not self.independent and self._restore_enabled():
            return session.parse(self._settings.value("session/last", "", type=str))

    def restore_last_session(self, saved=None, *, progress=None) -> bool:
        """Restore a checked snapshot, with a single cancellable read for the entire group."""
        if not _PERSIST_UI or self.datasets or self._restoring:
            return False
        if saved is None:
            saved = self.startup_session()
        if not saved:
            return False
        self._restoring = True
        self._preserve_session = True
        restored = 0
        try:
            restored_active = 0
            defaults = (self.spin_dt.value(), self.spin_dx.value(), self.spin_ds.value())
            self.status.setText("正在恢复工作区…")
            self.centralWidget().setEnabled(False)
            try:
                failures = {}
                ready = tasks.run_offthread(lambda ctx: restore_sources(saved, defaults, ctx, failures),
                                            parent=self, label="正在恢复工作区…", progress=progress)
            except tasks.Cancelled:
                self.status.setText("已取消恢复。上次的工作区已保留。")
                return False
            finally:
                self.centralWidget().setEnabled(True)
            if progress is not None:
                progress.setValue(95)
                progress.setLabelText("正在准备剖面和工作区…")
            successful = set()
            if self.recovery.items and [m.entry for m in self.recovery.items] != saved.entries:
                self._archive_unavailable()
            self.recovery.items.clear()
            if ready:
                prepare_display_limits(self, saved.display)
            with self.dataset_service.grouped_install(display=saved.display):
                for i, entry, infos, vol in ready:
                    if self.datasets and not compare_plan(
                            [d.vol for d in self.datasets] + [vol]).ok:
                        continue                   # 当初能对比，现在对不上：静默跳过
                    self.tools.remember_source(entry.path, infos)
                    ok = (self._install_primary(vol, entry.path, entry.key)
                          if not self.datasets
                          else self._append_dataset(vol, entry.path, entry.key))
                    if not ok:
                        continue
                    ds = self.datasets[-1]
                    ds.alias = entry.alias
                    if entry.mode in SLICE_LABELS:
                        ds.mode = entry.mode
                    ds.pos.update({k: v for k, v in entry.pos.items() if k in ds.pos})
                    ds.clamp_pos()
                    if i == saved.active:
                        restored_active = restored
                    successful.add(i)
                    restored += 1
                self.recovery.capture(saved, successful, failures)
                self.recovery.sync_rows()
                if restored:
                    self.active = restored_active
                    if progress is not None:
                        progress.setValue(98)
                        progress.setLabelText("正在恢复显示设置…")
            if not restored:
                # 一份都没恢复（文件被移动、或当初没勾"记住轴序"）：得说一句，
                # 否则用户看到的是"软件起来了但空的"，会以为坏了。
                self.status.setText(
                    "上次的数据未能自动恢复，可在「最近 → 待恢复」查看原因、重试或重新定位。")
                _LOG.info("未能恢复上次会话：%d 份都没能载入", len(saved.entries))
                return False
            missing = len(saved.entries) - restored
            self._preserve_session = False
            self.status.setText(f"已恢复上次的 {restored} 份数据"
                                + (f"（{missing} 份待恢复，请在数据列表中核对）" if missing else "。"))
            _LOG.info("已恢复上次会话：%d/%d 份（%s）", restored,
                      len(saved.entries), "、".join(ds.vol.name for ds in self.datasets))
            return True
        finally:
            self._restoring = False
            self._recent_live = {session.recent_id(d.path, d.key): id(d) for d in self.datasets if d.path}

    @staticmethod
    def _is_supported(path: str) -> bool:
        return bool(path) and Path(path).suffix.lower() in (*loaders.SUPPORTED_SUFFIXES, ".svfig")

    # ================================================================== 杂项
    def _confirm_large_load(self, estimate: dict) -> bool:
        """SEG-Y 用不了零拷贝视图时要整块读进内存，载入前把体量摊给用户看。

        不静默开读的原因：内存不足时失败点会落在很深的地方（分配失败 / 系统卡死），
        用户很难把"点了打开"和"整机变慢"联系起来。
        """
        gb = estimate["bytes"] / 1024 ** 3
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        box.setWindowTitle("这份数据占内存较多")
        box.setText(f"预计需要约 {gb:.1f} GB 内存。")
        box.setInformativeText(
            f"{estimate['shots']} 炮 × {estimate['recs']} 道 × "
            f"{estimate['samples']} 个采样点。\n"
            "这个文件的道头不规整，无法边走边读，只能整块载入。\n"
            "内存不足会导致载入失败，建议先抽稀或只取一部分炮。")
        go = box.addButton("继续载入", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(go)
        box.exec()
        return box.clickedButton() is go

    def _error(self, title: str, message: str) -> None:
        """统一的错误提示：带一个"打开日志"按钮。

        打包版没有控制台，用户报障时只说得清"弹了这个框"。把日志入口直接放在
        框上，能省掉一轮"日志在哪"的来回。
        """
        from . import diagnostics
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(message)
        log_path = diagnostics.current_log()
        if log_path is not None:
            box.setInformativeText(f"日志：{log_path.name}（点「打开日志」查看目录）")
        box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
        open_btn = (box.addButton("打开日志",
                                  QtWidgets.QMessageBox.ButtonRole.ActionRole)
                    if log_path is not None else None)
        box.exec()
        if open_btn is not None and box.clickedButton() is open_btn:
            diagnostics.open_log_folder()
        self.status.setText(f"{title}：{message}")

    def closeEvent(self, ev) -> None:
        if self._analysis_loader is not None:
            self._analysis_loader.cancel()
        self._gl_warmup.stop()
        self._gl_attach.stop()
        self._gl_loader.cancel()
        self._volume_faces.cancel()
        self._gl_loading = False
        self._stop()
        self._stop_layout_anim()
        self._drop_analysis()
        self._remember_session(closing=True)
        self._save_ui_state()          # 记住左栏状态，下次启动照着还原
        self.docking.cancel(immediate=True)
        super().closeEvent(ev)
