"""左侧设置栏：图标轨道、分组展开、轨道导航、UI 状态持久化与主题切换。"""

from __future__ import annotations

import os
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, icons, style
from .models import MAX_DATASETS
from .layout_config import KEY_PAIR, PANEL_ORDER
from .volume import SLICE_LABELS
from .preferences import PreferencesDialog
from .tool_catalog import SECTION_TOOLS
from .widgets import FoldCard, SegmentedControl, THREE_KEYS

_PERSIST_UI = not os.environ.get("SEISVIEW_NO_PERSIST")
_SETTINGS_HINT = "设置"


class SidebarController:
    """把左栏的显隐、分组状态、偏好设置与主题重刷从主窗口拆出来。"""

    def __init__(self, host) -> None:
        self.host = host
        self._jump_guard_until = 0.0
        self._anchor_revision = 0
        self._jump_token = 0
        self._window_widths = None
        self._left_anim = None

    def _sync_left_min_width(self) -> None:
        """把左栏的宽度下限钉成"内容真正需要的宽度"。

        侧边栏里好几行是并排控件（下拉框 + 数字框 + 色块），合起来最宽的那张卡片
        决定内容需要多宽。原先下限写死 300 —— 比内容窄，里层滚动区就被撑宽，
        于是底下凭空多出一条横向滚动条，而且**刚打开、还没有任何数据时就有**。
        这里按卡片实测宽度算：既不长出横条，也不裁切任何一行。
        """
        widest = max((c.minimumSizeHint().width() for c in self.host.cards.values()),
                     default=0)
        self.host._left_min_w = max(self.host.LEFT_MIN_W, widest + self.host.LEFT_CHROME_W)
        self.host.left_wrap.setMinimumWidth(self.host._left_min_w)
        # 上限也要跟着让路：否则内容比上限还宽时，minimum>maximum 会互相打架
        self.host.left_wrap.setMaximumWidth(max(self.host.LEFT_MAX_W, self.host._left_min_w))

    def _visible_groups(self):
        keys = self.host._rail_keys
        if len(self.host.datasets) == 1 and "data" in keys:
            keys = [k for k in keys if k != "compare"]
        if self.host.datasets and not self.host.compare_plan().modes:
            return [k for k in keys if k not in ("cut", "density")]
        return keys

    def _sync_left_empty_hint(self) -> None:
        """按 ``_rail_keys`` 决定哪些分组卡片在左栏里出现；一组都没有 → 显示引导文案。"""
        if not hasattr(self.host, "left_empty_hint"):
            return
        keys = self._visible_groups()
        h = self.host
        single = len(h.datasets) == 1 and "data" in keys
        # Keep a single action and preserve the comparison card's expanded state.
        layout = h.cards["data" if single else "compare"].body
        if layout.indexOf(h.btn_add) < 0:
            layout.insertWidget(1 if single else 2, h.btn_add)
            h.btn_add.setVisible(len(h.datasets) < MAX_DATASETS)
        for key, card in self.host.cards.items():
            card.setVisible(key in keys)
        self.host.left_empty_hint.setText("当前数据仅有单道。" if self.host._rail_keys else
                                          "在设置的「控制面板」中选择分组。")
        self.host.left_empty_hint.setVisible(not keys)
        self.host._sync_source_picker()

    def set_appearance(self, theme, compact):
        h = self.host
        if (theme, compact) == (h._theme_key, h._compact):
            return
        changed = compact != h._compact
        h._compact = style.compact = compact
        self.apply_theme_key(theme, persist=False, announce=False)
        if changed:
            for card in h.cards.values():
                gap = 7 if compact else 11
                card.layout().setContentsMargins(9, gap, 9, gap)
                card.layout().setSpacing(4 if compact else 8)
            if h._region_shown["left"]:
                self._sync_left_min_width()

    def open_preferences(self):
        h = self.host
        h._settings.sync()
        original = h._theme_key, h._compact
        dlg = PreferencesDialog(h.GROUP_ORDER, h.GROUP_TITLES, h._rail_keys, parent=h)
        try:
            if dlg.exec() != QtWidgets.QDialog.Accepted:
                self.set_appearance(*original)
                return
            style.reduce_motion = dlg.reduce_motion.isChecked()
            h._rail_keys = dlg.selected_keys()
            if h._active_group not in h._rail_keys:
                h._active_group = None
            h._sync_left_empty_hint()
            h._sync_rail()
            previous_mode = h._size_mode
            h._size_mode = dlg.window_mode.currentData()
            if h._size_mode != previous_mode:
                h._user_size = None
            coordinates = dlg.coordinates()
            if coordinates != h.coordinates:
                h.coordinates = coordinates
                if h.datasets:
                    h._scale_undo = None
                    calibration.share_missing((d.vol for d in h.datasets), coordinates)
                    h._refresh_all()
                    h._update_face_info()
                    h._remember_session()
            if _PERSIST_UI:
                coordinates.save(h._settings)
                h._settings.setValue("startup/animate", dlg.animate.isChecked())
                h._settings.setValue("startup/always_new", dlg.repeat.currentData())
                h._settings.setValue("session/restore", dlg.restore.isChecked())
                h._settings.setValue("ui/theme", h._theme_key)
                h._settings.setValue("ui/compact_controls", h._compact)
                h._settings.setValue("ui/reduce_motion", style.reduce_motion)
                h._settings.setValue("figure/enable_ai", dlg.enable_ai.isChecked())
                h._settings.setValue("figure/endpoint", dlg.url.text().strip())
                h._settings.setValue("figure/model", dlg.model.text().strip())
                h._settings.sync()
            if dlg.defaults.restored():
                h._on_restore_builtin_defaults()
            else:
                h._show_3d_on_open = dlg.defaults.show_3d.isChecked()
                four = dlg.defaults.four_layout.currentData()
                changed = four != h._four_layout_default
                h._four_layout_default = four
                if changed or dlg.defaults.choices() != dlg.initial_layout:
                    h.apply_layout_defaults(dlg.defaults.choices())
                else:
                    h._save_ui_state()
                    h.status.notify("设置已保存。")
            if dlg.reset_size.isChecked():
                h._restore_recommended_size()
            elif previous_mode != h._size_mode and h._follow_layout:
                h._relayout_content(animate=False)
        finally:
            dlg.deleteLater()

    def install_toggle(self, wrap):
        # Anchor the button above the clipped content throughout the transition.
        h = self.host
        button = h.btn_left_dock = self._rail_button(28, 28, 22)
        button.setParent(wrap)
        button.move((h.LEFT_RAIL_W - button.width()) // 2, 2)
        button.clicked.connect(lambda: self._set_region_visible("left", not h._region_shown["left"]))
        button.raise_()

    def build_header(self):
        h = self.host
        bar = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(h.LEFT_RAIL_W, 0, 7, 0)
        row.setSpacing(4)
        bar.setMinimumHeight(32)
        label = QtWidgets.QLabel("控制面板")
        label.setObjectName("SourceName")
        row.addWidget(label, 1)
        h.fold_groups = QtWidgets.QPushButton()
        h.fold_groups.setObjectName("Ghost")
        h.fold_groups.clicked.connect(h._toggle_all_groups)
        row.addWidget(h.fold_groups)
        h.sidebar_settings = self._rail_button(28, 28, 18)
        h.sidebar_settings.setToolTip(_SETTINGS_HINT)
        h.sidebar_settings.clicked.connect(h.open_preferences)
        row.addWidget(h.sidebar_settings)
        return bar

    def _build_rail(self) -> QtWidgets.QWidget:
        """控制面板收起后显示，点击分组图标可直达对应设置。"""
        rail = QtWidgets.QFrame()
        rail.setObjectName("Rail")
        rail.setFixedWidth(self.host.LEFT_RAIL_W)
        v = QtWidgets.QVBoxLayout(rail)
        v.setContentsMargins(5, 35, 5, 8)
        v.setSpacing(4)

        self.host._rail_sep_top = self.host._rail_separator()
        v.addWidget(self.host._rail_sep_top)

        self.host.rail_btns: dict[str, QtWidgets.QToolButton] = {}
        for key in self.host.GROUP_ORDER:
            btn = self.host._rail_button(28, 26, 18)
            btn.setCheckable(True)
            btn.setToolTip(self.host.GROUP_TITLES[key])
            btn.clicked.connect(lambda _c=False, k=key: self.host._goto_group(k))
            v.addWidget(btn, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
            self.host.rail_btns[key] = btn

        v.addWidget(self.host._rail_separator())
        self.host.btn_prefs = self.host._rail_button(28, 26, 18)
        self.host.btn_prefs.setIcon(QtGui.QIcon(icons.gear(18, style.TEXT_DIM)))
        self.host.btn_prefs.setToolTip(_SETTINGS_HINT)
        self.host.btn_prefs.clicked.connect(self.host.open_preferences)
        v.addWidget(self.host.btn_prefs, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        v.addStretch(1)
        self.host.rail = rail
        return rail

    @staticmethod
    def _rail_separator() -> QtWidgets.QFrame:
        sep = QtWidgets.QFrame()
        sep.setObjectName("HDivider")      # 与 _hdivider 同一套"行内样式需重刷"的处理
        sep.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {style.LINE}; background: {style.LINE}; max-height: 1px;")
        return sep

    @staticmethod
    def _rail_button(w: int, h: int, icon: int) -> QtWidgets.QToolButton:
        btn = QtWidgets.QToolButton()
        btn.setObjectName("RailBtn")
        btn.setIconSize(QtCore.QSize(icon, icon))
        btn.setFixedSize(w, h)
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        return btn

    def _sync_rail(self) -> None:
        """轨道图标跟着当前状态换形换色。

        分组图标**只代表"跳到某一组"**，不代表显隐 —— 所以它们不随分组收放变色，
        只在"刚跳过去"的那一刻点亮一下（``_active_group``）。是否显示由
        ``_rail_keys`` 决定（齿轮里勾了谁就有谁）。
        """
        shown = self.host._region_shown.get("left", True)
        self.host.btn_left_dock.setIcon(QtGui.QIcon(icons.dock(
            22, style.TEXT_DIM if shown else style.TEXT_MUTE, style.ACCENT,
            expanded=shown, side="left")))
        self.host.btn_left_dock.setAccessibleName("收起设置面板" if shown else "展开设置面板")

        joined = self._visible_groups()
        for key, btn in self.host.rail_btns.items():
            btn.setVisible(key in joined)
            on = key == self.host._active_group
            btn.blockSignals(True)
            btn.setChecked(on)
            btn.blockSignals(False)
            btn.setIcon(QtGui.QIcon(icons.group(
                key, 18, style.ON_ACCENT if on else style.TEXT_MUTE)))
        self.host._rail_sep_top.setVisible(bool(joined))

        # ⇕ 只管"已加入的那些组"：只要有一组开着，点击就是"全部收起"
        any_on = bool(joined) and any(self.host.cards[k].is_expanded() for k in joined)
        self.host.fold_groups.setVisible(bool(joined))
        self.host.fold_groups.setText("全部收起" if any_on else "全部展开")
        self.host.sidebar_settings.setIcon(QtGui.QIcon(icons.gear(18, style.TEXT_DIM)))

    def _goto_group(self, key: str) -> None:
        """轨道上的分组图标 = "打开这一组设置并转到它的位置"。

        和"只显示一种设置"不是一回事：这里**不动**别的分组，只保证这一组是展开的，
        然后把它滚到贴顶、标题行闪一下强调色、状态栏报一句 —— 让人明确知道
        "跳到了哪一组"，而不是把界面切换成另一个样子。
        """
        card = self.host.cards[key]
        self._jump_token += 1
        token = self._jump_token
        # 卡片自身的展开会触发 `_on_group_toggled` 的"保持原位置"定时器，
        # 它会在跳转滚动之后把滚动条拉回去。跳转期间先把这些定时器作废。
        self._jump_guard_until = time.monotonic() + 0.8
        was_closed = not self.host._region_shown.get("left", True)
        if was_closed:
            # 等左栏展开动画真正跑完再滚 —— 动画期间滚动区范围还没长出来。
            self.host._set_region_visible(
                "left", True,
                on_done=lambda c=card, t=token: self._jump_to_card(c, t))
        grew = not card.is_expanded()
        if grew:
            card.blockSignals(True)
            try:
                card.set_expanded(True)
            finally:
                card.blockSignals(False)
        self.host._active_group = key
        self.host._after_group_change()
        # 展开有动画：要等它跑完、内容长到最终高度、滚动区真的长出滚动条
        # 之后再滚 —— 否则此刻范围还是 0，怎么设都被夹在顶端，"贴顶"根本没发生。
        if not was_closed:
            QtCore.QTimer.singleShot(
                FoldCard.ANIM_MS + 20 if grew and not style.reduce_motion else 0, card,
                lambda c=card, t=token: self._jump_to_card(c, t))

        def finish_highlight() -> None:
            if token == self._jump_token:
                self.host._clear_active_group()

        QtCore.QTimer.singleShot(700, self.host, finish_highlight)
        self.host.status.notify(f"已跳到「{self.host.GROUP_TITLES[key]}」设置。")

    def _jump_to_card(self, card: QtWidgets.QWidget, token: int) -> None:
        """把目标卡片滚进视野；多拍执行以吃掉落后的布局刷新。"""
        if token != self._jump_token:
            return                       # 已经跳到别的组了

        def _beat() -> None:
            if token == self._jump_token:
                self._scroll_to_card(card)

        _beat()
        # 绑定到卡片，窗口销毁时取消待执行的滚动及锚点恢复。
        QtCore.QTimer.singleShot(60, card, _beat)
        QtCore.QTimer.singleShot(160, card, _beat)

    def _schedule_scroll_to_card(self, card: QtWidgets.QWidget, delay: int = 0) -> None:
        """滚动到某张卡片贴顶：分两拍做。

        第一拍等展开动画结束，第二拍再等一次布局刷新（滚动条范围要等布局算完才更新）。
        两拍都只是"尽力贴顶"—— 卡片接近底部时 ``setValue`` 会自动夹到能到的最大值。
        """
        def _do() -> None:
            self.host._scroll_to_card(card)
            QtCore.QTimer.singleShot(0, card, lambda: self.host._scroll_to_card(card))
        QtCore.QTimer.singleShot(max(0, int(delay)), card, _do)

    def _clear_active_group(self) -> None:
        if self.host._active_group is None:
            return
        self.host._active_group = None
        self.host._sync_rail()

    def _scroll_to_card(self, card: QtWidgets.QWidget) -> None:
        inner = self.host.left_body.widget()
        if inner is None:
            return
        top = card.mapTo(inner, QtCore.QPoint(0, 0)).y()
        self.host.left_body.verticalScrollBar().setValue(max(0, top - 8))

    def _toggle_all_groups(self) -> None:
        """⇕：把**已加入侧边栏的那些组**一并展开 / 一并收起。

        没加入的组不参与 —— 它们本来就不在界面上，⇕ 去动它们只会让人费解。
        一组都没加入时 ⇕ 无事可做（左栏自己的空状态文案已经指了路）。
        """
        joined = self._visible_groups()
        if not joined:
            return
        any_on = any(self.host.cards[k].is_expanded() for k in joined)
        self.host._set_all_groups(not any_on, keys=joined)

    def _set_all_groups(self, on: bool, keys: list[str] | None = None,
                        animate: bool = True) -> None:
        """把 ``keys`` 里的分组收放到 ``on``（默认 = 已加入侧边栏的那些组）。

        批量动画共用进度。单独点击的分组立即接管自己的高度，其他分组继续完成。
        """
        keys = [k for k in self.host.GROUP_ORDER if keys is None or k in keys]
        if not keys:
            self.host._after_group_change()
            return
        self._anchor_revision += 1
        previous = self.host._group_anim
        if previous is not None:
            previous.stop()
            self.host._group_anim = None
            for key, card in self.host.cards.items():
                if key not in keys and card._batch is previous:
                    card.end_anim()

        anim = QtCore.QVariantAnimation(self.host) if animate and not style.reduce_motion else None
        self.host._group_anim_busy = True
        try:
            cards = [self.host.cards[k] for k in keys]
            spans = [(card, card.begin_anim(on, anim)) for card in cards]
        finally:
            self.host._group_anim_busy = False

        if anim is None:
            for card in cards:
                card.end_anim()
            self.host._after_group_change()
            return

        anim.setDuration(FoldCard.ANIM_MS + 15)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(style.ease_out())

        # A single card may reverse mid-flight. Its own animation then owns its height.
        def _frame(v) -> None:
            for card, (start, target) in spans:
                if card._batch is anim:
                    card.set_anim_height(start + (target - start) * float(v))

        def _done() -> None:
            for card, (_start, target) in spans:
                if card._batch is anim:
                    card.set_anim_height(target)
                    card.end_anim()
            self.host._group_anim = None
            self.host._after_group_change()

        anim.valueChanged.connect(_frame)
        anim.finished.connect(_done)
        self.host._group_anim = anim
        anim.start(QtCore.QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _after_group_change(self, reset_scroll: bool = False) -> None:
        self.host._update_group_summaries()
        self.host._sync_rail()
        self.host._save_ui_state()
        self.host._sync_left_empty_hint()
        if reset_scroll:
            # 只有“清空数据/回到初始状态”才回顶部；普通展开/收起必须留在原地
            self.host.left_body.verticalScrollBar().setValue(0)

    def _on_group_toggled(self, key: str, on: bool) -> None:
        """某个分组被收放（点箭头 / 点整行）。

        不再有"手风琴"联动：多组可以自由同时展开，一组被收掉不影响其他组 ——
        这里是纯粹的"记状态 + 刷摘要"，把每个分组当成一件独立的事。
        滚动条位置要保住：内容高度变化后按标题行原来的屏幕位置反算，让被点的
        那一行留在原地（允许为容纳内容做最小必要位移）。
        """
        if self.host._group_anim_busy:
            return                       # 批量动画自己会收尾，这里不插手
        card = self.host.cards[key]
        bar = self.host.left_body.verticalScrollBar()
        inner = self.host.left_body.widget()
        top_before = (card.mapTo(inner, QtCore.QPoint(0, 0)).y() - bar.value()
                      if inner is not None else 0)
        self.host._after_group_change()
        self._anchor_revision += 1
        revision = self._anchor_revision

        def _keep_anchor() -> None:
            if revision != self._anchor_revision or time.monotonic() < self._jump_guard_until:
                return                    # 正在"跳到某组"，别把滚动拉回原位
            content = self.host.left_body.widget()
            if content is None:
                return
            # 让这张卡的标题行回到收放前的视口 y：滚动值 = 内容内 y − 目标视口 y
            target = card.mapTo(content, QtCore.QPoint(0, 0)).y() - top_before
            bar.setValue(max(0, target))

        # 展开动画结束后布局才算最终高度，再下一轮事件循环滚动范围才更新
        QtCore.QTimer.singleShot(0 if style.reduce_motion else FoldCard.ANIM_MS + 15, card, _keep_anchor)

    def _update_group_summaries(self) -> None:
        """给每张卡片的收起态写一行摘要：不展开也知道里面是什么值。

        只写**当前处于收起态**的卡片，并且内容不变就不写 —— 否则每次刷新都改
        一堆隐藏标签的文字，会让左栏反复重排（拖滑块时尤其明显）。
        """
        def put(key: str, text: str) -> None:
            card = self.host.cards[key]
            if not card.is_expanded() and card.summary_text() != text:
                card.set_summary(text)

        # 摘要刻意写得短：左栏一共三百来像素，太长会把标题行挤变形
        if self.host.datasets:
            vol = self.host.vol
            put("data", f"{vol.ns}×{vol.nr}×{vol.nt}")
            n = self.host._navigation_count() - 1
            put("cut", f"{SLICE_LABELS[self.host.mode]} {self.host._shown_pos(self.host.mode)}/{n}")
        else:
            put("data", "未载入数据")
            put("cut", "无数据")
        cmap = str(self.host.cmap_combo.currentText()).split("（")[0]
        agc = self.host.chk_agc.isChecked() and self.host.chk_agc.isEnabled()
        put("density", f"{cmap} · {self.host.contrast.value()}%" + (" · AGC" if agc else ""))
        mode = self.host.wave_mode.value()
        wave = {"pure": "仅波形", "overlay": "叠加", "off": "未叠加"}[mode]
        if mode != "off":
            wave += f" · {self.host.spin_wig.value()} 道"
        if self.host.wave_mode.isHidden():
            wave = "峰值归一化" if self.host.chk_norm.isChecked() else "原始振幅"
        elif self.host.chk_norm.isChecked():
            wave += " · 归一化"
        put("wave", wave)
        cnt = len(self.host.datasets)
        reached = sum(bool(self.host._limit_note(ds)) for ds in self.host.datasets) if cnt > 1 else 0
        status = (f"{reached} 份已到末尾" if reached else
                  "索引同步" if self.host.chk_sync.isChecked() else "")
        put("compare", "" if cnt < 2 else f"{cnt}/{MAX_DATASETS}" + (" · " + status if status else ""))

    def _load_ui_state(self) -> None:
        """恢复上次的左栏状态；读不到或格式不对就退回默认。

        ``SEISVIEW_NO_PERSIST=1`` 时**读写都不做**（只挡保存不够：测试里会被上次
        留下的状态污染，跑不出"全新启动"的行为）。
        """
        self.host.coordinates = calibration.Coordinates()
        if not _PERSIST_UI:
            self.host._group_expanded = dict(self.host.GROUP_DEFAULT)
            self.host._rail_keys = list(self.host.GROUP_ORDER)
            self.host._theme_key = style.DEFAULT_THEME
            self.host._compact = False
            style.reduce_motion = False
            self.host._follow_layout = True
            self.host._reset_layout_defaults()
            return
        s = self.host._settings
        self.host.coordinates = calibration.Coordinates.read(s)
        self.host._group_expanded = dict(self.host.GROUP_DEFAULT)
        self.host._region_shown["left"] = bool(s.value("ui/left_visible", True, type=bool))
        raw = str(s.value("ui/groups", "", type=str))
        parts = raw.split(",")
        # 仅在首次升级时替换旧版的初始组合，保留用户其他折叠方案。
        if raw == "1,0,0,0,0" and not s.contains("ui/compact_sidebar"):
            parts = []
        if len(parts) == len(self.host.GROUP_ORDER) and all(p in ("0", "1") for p in parts):
            self.host._group_expanded = {k: (v == "1")
                                    for k, v in zip(self.host.GROUP_ORDER, parts)}
        # 轨道里加入了哪几组。用逗号分隔的一组 key；空串 = 一组都不加（合法状态）。
        raw = str(s.value("ui/rail_keys", ",".join(self.host.GROUP_ORDER), type=str))
        keys = [k for k in raw.split(",") if k in self.host.GROUP_ORDER]
        self.host._rail_keys = keys
        # 主题（含 "system"）。认不出来的键在 style.set_theme 里会退回默认。
        self.host._compact = s.value("ui/compact_controls", False, type=bool)
        style.reduce_motion = s.value("ui/reduce_motion", False, type=bool)
        self.host._theme_key = str(s.value("ui/theme", style.DEFAULT_THEME, type=str))
        # rc7 persisted the default even when the user never visited Appearance.
        if self.host._theme_key == "deepblue" and not s.contains("ui/compact_controls"):
            self.host._theme_key = style.DEFAULT_THEME
        # 窗口大小是否跟随右侧排版自动调整（默认开）
        fallback = "smart" if s.value("ui/follow_layout", True, type=bool) else "fixed"
        self.host._size_mode = s.value("ui/window_mode", fallback, type=str)
        self.host._four_layout = s.value("ui/four_layout")
        # 默认布局，旧配置曾用三视图预设的存在与否控制导入行为。
        self.host._reset_layout_defaults()
        four = s.value("ui/four_layout_default", "last", type=str)
        if four in ("1x4", "2x2"):
            self.host._four_layout_default = four
        raw = str(s.value("ui/default3", "", type=str))
        if raw in THREE_KEYS:
            self.host._default3_key = raw
            order = self.host._parse_pair_order(
                str(s.value("ui/default3_order", "", type=str)),
                self.host._builtin_order_for(raw))
            if len(order) == 2:
                self.host._default3_order = order
        self.host._show_3d_on_open = s.value("ui/show_3d_on_open", bool(self.host._default3_key), type=bool)
        for key, pair in KEY_PAIR.items():
            order = self.host._parse_pair_order(
                str(s.value(f"ui/pair_default_{key}", "", type=str)),
                self.host._builtin_order_for(key))
            if len(order) == 2:
                self.host._pair_defaults[key] = order

    def _reset_layout_defaults(self) -> None:
        """把"默认布局"清成内置的那一套（启动 / 无持久化时用）。"""
        self.host._show_3d_on_open = False
        self.host._four_layout_default = "last"
        self.host._default3_key = ""
        self.host._default3_order = ()
        self.host._pair_defaults = {}

    @staticmethod
    def _parse_pair_order(raw: str, builtin: tuple) -> tuple:
        """把 ``"slice,right"`` 解析成先后元组；**必须**与内置集合一致，否则视为无效（返回空）。

        这一层的校验是必须的：默认先后是要塞给 splitter 树的，集合对不上会让
        `_free_pair()` 返回与当前组合不匹配的两块 → 整个工作区构图错乱。
        """
        keys = tuple(k for k in raw.split(",") if k in PANEL_ORDER)
        if len(keys) != 2 or len(set(keys)) != 2:
            return ()
        return keys if set(keys) == set(builtin) else ()

    def _save_ui_state(self) -> None:
        if not _PERSIST_UI:
            return
        if self.host.independent:
            return
        s = self.host._settings
        s.setValue("ui/left_visible", bool(self.host._region_shown.get("left", True)))
        s.setValue("ui/compact_sidebar", True)
        s.setValue("ui/groups", ",".join(
            "1" if self.host.cards[k].is_expanded() else "0" for k in self.host.GROUP_ORDER))
        s.setValue("ui/rail_keys", ",".join(k for k in self.host.GROUP_ORDER
                                            if k in self.host._rail_keys))
        s.setValue("ui/window_mode", self.host._size_mode)
        s.setValue("ui/four_layout", {"mode": self.host.section_grid.mode})
        s.setValue("ui/four_layout_default", self.host._four_layout_default)
        s.setValue("ui/show_3d_on_open", self.host._show_3d_on_open)
        s.setValue("ui/default3", self.host._default3_key)
        s.setValue("ui/default3_order", ",".join(self.host._default3_order))
        for key in KEY_PAIR:
            s.setValue(f"ui/pair_default_{key}",
                       ",".join(self.host._pair_defaults.get(key, ())))

    def apply_theme_key(self, key: str, persist: bool = True,
                        announce: bool = True) -> None:
        """切换界面主题（``key`` 可为 ``"system"``＝跟随系统）。

        换主题要动的**不只是样式表**：图标、pyqtgraph 画布底、三维 GL 底色、
        plot 图例、控件自己的行内样式，都是按"当时"的颜色现画的，必须逐个重刷。

        **导出图不在其中** —— 它固定用论文白底，与主题无关（见 style.PAPER_*）。
        """
        before = style.current_theme()
        style.set_theme(key, QtWidgets.QApplication.instance())
        self.host._theme_key = style.current_key()
        self.host._sync_color_scheme_hook()
        if before != style.current_theme():
            self.host._refresh_theme_widgets()
        if persist and _PERSIST_UI:
            self.host._settings.setValue("ui/theme", self.host._theme_key)
            self.host._settings.setValue("ui/compact_controls", self.host._compact)
            self.host._settings.sync()
        if not announce:
            return
        label = style.theme_label(self.host._theme_key)
        if self.host._theme_key == style.SYSTEM_KEY:
            light = style.current_theme() == "paper"
            label += f"（当前跟随到{'纸白' if light else '石墨蓝'}）"
        self.host.status.notify(f"已切换主题：{label}")

    def _sync_color_scheme_hook(self) -> None:
        """只在"跟随系统"时监听系统深浅变化，换到固定主题就把连接摘掉。"""
        follow = self.host._theme_key == style.SYSTEM_KEY
        if self.host._scheme_hook is not None:
            if not follow:
                QtCore.QObject.disconnect(self.host._scheme_hook)
                self.host._scheme_hook = None
            return
        if not follow:
            return
        hints = QtGui.QGuiApplication.styleHints()
        if hints is not None and hasattr(hints, "colorSchemeChanged"):
            self.host._scheme_hook = hints.colorSchemeChanged.connect(self.host._on_system_scheme_changed)

    def _on_system_scheme_changed(self, *_args) -> None:
        """系统切了浅色/深色：跟随系统时立刻跟着换（不写回偏好，偏好仍是 system）。"""
        if self.host._theme_key != style.SYSTEM_KEY:
            return
        self.host.apply_theme_key(style.SYSTEM_KEY, persist=False)

    def _refresh_theme_widgets(self) -> None:
        """把"按当时颜色现画"的东西全部重刷一遍。

        需要手工补的只有这几类：现画的图标、pyqtgraph 画布/图例、三维 GL 底、
        控件自带的行内样式（分段按钮、分组横线）。其余控件都吃全局 QSS，会自己变。
        """
        self.host._sync_rail()
        self.host.btn_prefs.setIcon(QtGui.QIcon(icons.gear(18, style.TEXT_DIM)))
        self.host.btn_start.setIcon(QtGui.QIcon(icons.tool("open", 18, style.BG)))
        self.host.btn_reset.setIcon(QtGui.QIcon(icons.reset_view(18, style.TEXT_DIM)))
        self.host._sync_panel_chips()
        for lab in self.host.findChildren(QtWidgets.QLabel, "GrabHandle"):
            lab.setPixmap(icons.grab(14, style.TEXT_MUTE))
        divider = f"color: {style.LINE}; background: {style.LINE}; max-height: 1px;"
        for line in self.host.findChildren(QtWidgets.QFrame, "HDivider"):
            line.setStyleSheet(divider)
        for card in self.host.cards.values():
            card.restyle()
        self.host.btn_render.restyle()
        self.host.btn_scales.restyle()
        for seg in self.host.findChildren(SegmentedControl):
            seg.restyle()
        for panel in self.host.panels:
            panel.restyle()
        self.host.tools.restyle_transport()
        self.host.trace_view.restyle()
        self.host._sync_trace_legend(force=True)
        if self.host.view3d is not None:
            self.host.view3d.restyle()
        if self.host._analysis is not None:
            self.host._analysis.restyle()
        # A system theme change can also arrive while a processing dialog
        # is open from the welcome screen, with no analysis window at all.
        for key in SECTION_TOOLS:
            dialog = getattr(self.host, f"_{key}_window", None)
            if dialog is not None:
                dialog.restyle()
        # 切片图是按当时的底色烘进 RGBA 的，缓存作废重画一遍
        if self.host.datasets:
            self.host.tools.sync_source()
            self.host._refresh_all(sync_controls=False)
        else:
            self.host.pipeline.panel_cache.clear()
        self.host.update()

    def _set_region_visible(self, key: str, on: bool, animate: bool = True,
                            on_done=None) -> None:
        """收起 / 展开**左侧设置面板**：收起后只剩那条常驻图标轨道。

        三维面板由 ``_toggle_content("right")`` 管 —— 它在工作区内部（要和剖面 /
        单道按预设组合），不是一根独立的外侧列。

        收起时**动画期间内容不隐藏**：让它留在原宽度被父容器一点点裁掉，
        看起来才是"被推出去"；等动画结束再真正隐藏（以前是点击瞬间就藏内容，
        于是画面先空一块、再慢慢收窄 —— 那才是"动画不对"）。
        宽度先在动画期间放开，动画结束再钉死 —— 钉住会让中间帧被钳住，
        看起来是"跳"过去而不是滑过去。
        """
        animate = animate and not style.reduce_motion
        if key != "left":
            self.host._toggle_content("right")
            return
        if self.host._region_shown.get("left", True) == bool(on):
            return
        reversing = self._left_anim is not None or id(self.host.body_split) in self.host._size_anims
        self._stop_left_anim()
        self.host._stop_size_anim(self.host.body_split)
        self.host._region_shown["left"] = bool(on)
        total = self.host._total(self.host.body_split)
        old_left = max(self.host.LEFT_RAIL_W, self.host.left_wrap.width())
        old_win = self.host.width()
        old_right = max(1, self.host.workspace.width())
        chrome = max(0, old_win - old_left - old_right)
        self.host._sync_rail()

        if not on:
            if not reversing:
                self.host._region_sizes["left"] = list(self.host.body_split.sizes())
            new_left = self.host.LEFT_RAIL_W
        else:
            saved = self.host._region_sizes.get("left")
            new_left = (saved[0] if saved and len(saved) == 2 and sum(saved) > 120
                        else self.host._left_min_w)

        # 先摆好内容可见性与宽度约束，动画结束时再钉死
        if not on:
            self.host.left_wrap.setMinimumWidth(0)
            self.host.left_wrap.setMaximumWidth(16777215)
            self.host._freeze_content_width(self.host.left_content.width())
            self.host.status.notify("已收起设置面板。")
            pin = self.host._pin_left_rail
        else:
            self.host.left_wrap.setMinimumWidth(0)
            self.host.left_wrap.setMaximumWidth(16777215)
            self.host.rail.hide()
            self.host.left_content.setVisible(True)
            self.host.btn_left_dock.raise_()
            # 同样先把内容钉在最终宽度上：动画里只有"露出来的部分"在变，内部不重排
            self.host._freeze_content_width(new_left)
            self.host.status.notify("已展开设置面板。")
            pin = self.host._pin_left_open

        def _finished() -> None:
            pin()
            if on_done is not None:
                on_done()

        # 侧边栏收起不是“空间不足”，不该让工作区去吸收它让出的宽度：
        # 总窗口等量反向变化，右侧各块维持原来的像素尺寸。
        duration = style.MOTION["sidebar"]
        if reversing:
            saved = self.host._region_sizes.get("left")
            full = max(1, (saved[0] if saved else self.host._left_min_w) - self.host.LEFT_RAIL_W)
            duration = style.travel_ms(duration, abs(new_left - old_left)/full)
        can_resize_window = self.host._follow_layout and not (self.host.isFullScreen() or self.host.isMaximized())
        if can_resize_window:
            avail = (self.host.screen() or QtGui.QGuiApplication.primaryScreen())
            max_w = (avail.availableGeometry().width() if avail is not None else 10 ** 6)
            # Remember both endpoints. At the window minimum a fold can only
            # shrink partway, so adding the entire sidebar width back causes drift.
            widths = self._window_widths
            if widths is None or (not reversing and (not on or widths[0] != old_win)):
                other = max(self.host.MIN_SIZE[0], min(old_win + new_left - old_left, max_w))
                widths = (old_win, other) if on else (other, old_win)
                self._window_widths = widths
            new_win = min(widths[int(on)], max_w)
            if animate and abs(new_win - old_win) > 1:
                self._animate_left_toggle(
                    old_left, new_left, float(old_win), float(new_win),
                    chrome, duration, on_done=_finished)
                self.host._save_ui_state()
                return
            # Even when a one-pixel step needs no window animation, land exactly
            # on the endpoint. A quick reversal otherwise loses that pixel on
            # each fold, and the next fold takes the smaller width as its origin.
            if new_win != old_win:
                self.host._resize_keeping_anchor(int(new_win), self.host.height())
            right_w = max(1, self.host.width() - new_left - chrome)
            actual_delta = self.host.width() - old_win
            if self.host._user_size is not None:
                self.host._user_size = (max(1, self.host._user_size[0] + actual_delta),
                                   self.host._user_size[1])
        else:
            # 全屏 / 最大化：窗口不能动，只能把空间在内部重新分配
            right_w = max(1, total - new_left)

        self.host._apply_sizes(self.host.body_split, [new_left, right_w],
                               animate, duration=duration, on_done=_finished)
        self.host._save_ui_state()

    def _stop_left_anim(self) -> None:
        """停掉未完成的侧栏收展动画，并归还窗口尺寸锁。"""
        anim, self._left_anim = self._left_anim, None
        if anim is None:
            return
        try:
            anim.stop()
        except RuntimeError:                     # DeleteWhenStopped 已经删了
            pass
        self._finish_left_resize()

    def _finish_left_resize(self):
        if self.host._left_animating:
            self.host._auto_resize_depth = max(0, self.host._auto_resize_depth - 1)
            self.host._left_animating = False
            self.host.body_split.setStretchFactor(0, 0)
            self.host.body_split.setStretchFactor(1, 1)
            if self.host._user_size is not None:
                self.host._user_size = (self.host.width(), self.host._user_size[1])

    def _animate_left_toggle(self, old_left: int, new_left: int,
                             old_win: float, new_win: float, chrome: int,
                             duration: int, on_done) -> None:
        """窗口宽度与 splitter 比例同一条进度：两边一起滑，不再先跳后补。"""
        self._stop_left_anim()
        anchor = self.host._frame_anchor()
        off = self.host._client_offset()
        # When the right pane can retain its width, let Qt assign all width changes
        # to the left pane. Avoid resizing every plot twice per native window resize.
        split = self.host.body_split
        fixed_right = abs((new_win - old_win) - (new_left - old_left)) < 1
        if fixed_right:
            split.setSizes([old_left, max(1, round(old_win) - old_left - chrome)])
            split.setStretchFactor(0, 1)
            split.setStretchFactor(1, 0)
        anim = QtCore.QVariantAnimation(self.host)
        anim.setDuration(duration)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QtCore.QEasingCurve.Type.InOutSine)
        self.host._left_animating = True
        self.host._auto_resize_depth += 1

        def frame(v) -> None:
            t = float(v)
            win = old_win + (new_win - old_win) * t
            left = int(round(old_left + (new_left - old_left) * t))
            width = int(round(win))
            if width != self.host.width():
                self.host.setGeometry(anchor.x() + off.x(), anchor.y() + off.y(),
                                      width, self.host.height())
            if not fixed_right and left != self.host.left_wrap.width():
                split.setSizes([left, max(1, width - left - chrome)])

        def done() -> None:
            self._left_anim = None
            self._finish_left_resize()
            width = int(round(new_win))
            self.host.setGeometry(anchor.x() + off.x(), anchor.y() + off.y(),
                                  width, self.host.height())
            self.host.body_split.setSizes(
                [int(new_left), max(1, width - int(new_left) - chrome)])
            self.host._hold_content_min()
            on_done()

        anim.valueChanged.connect(frame)
        anim.finished.connect(done)
        self._left_anim = anim
        # Even with a fixed workspace width, a native resize causes repeated
        # repaints of the moving plots. Reuse the frame until the sidebar settles.
        from .workspace import ResizePreview
        ResizePreview.attach(self.host, anim)
        anim.start(QtCore.QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _pin_left_rail(self) -> None:
        """收起动画结束：这时才真正隐藏内容，再把左栏钉在轨道宽度上。"""
        self.host.left_content.setVisible(False)
        self.host.rail.show()
        self.host.btn_left_dock.raise_()
        self.host._freeze_content_width(None)
        self.host.left_wrap.setMinimumWidth(self.host.LEFT_RAIL_W)
        self.host.left_wrap.setMaximumWidth(self.host.LEFT_RAIL_W)

    def _pin_left_open(self) -> None:
        """展开动画结束：解冻内容宽度，恢复左栏的可用宽度区间。"""
        self.host._freeze_content_width(None)
        self.host.left_wrap.setMinimumWidth(self.host._left_min_w)
        self.host.left_wrap.setMaximumWidth(max(self.host.LEFT_MAX_W, self.host._left_min_w))
