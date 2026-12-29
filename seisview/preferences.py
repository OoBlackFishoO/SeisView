"""One settings dialog. Appearance previews are reversible until Save."""
import math
from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, style
from .settings_cards import SettingsCards
from .about import show_about
from .figure_assistant import AI_LABEL, endpoint
from .widgets import MarkedCheckBox, SplitDefaultsDialog, WheelSafeComboBox


def preview(key):
    """Draw the same section, waveform and selection against each palette."""
    c = style.THEMES[style.resolve_key(key)]
    pm = QtGui.QPixmap(168, 88)
    pm.fill(QtGui.QColor(c["BG"]))
    p = QtGui.QPainter(pm)
    try:
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(4, 4, 39, 80, QtGui.QColor(c["PANEL"]))
        p.fillRect(8, 10, 31, 10, QtGui.QColor(c["ACCENT_DIM"]))
        p.fillRect(8, 10, 3, 10, QtGui.QColor(c["ACCENT"]))
        for y, w in [(30, 25), (41, 18), (64, 29)]:
            p.fillRect(9, y, w, 2, QtGui.QColor(c["TEXT_MUTE"]))
        p.fillRect(48, 4, 116, 54, QtGui.QColor("#898989"))
        p.setClipRect(48, 4, 116, 54)
        for k in range(6):
            for d, color in [(0, "#191919"), (2, "#eeeeee")]:
                p.setPen(QtGui.QPen(QtGui.QColor(color), 1.8))
                p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(106+x, 8+d+7*k+math.hypot(x*.58, 6+k)-6)
                                                for x in range(-59, 60)]))
        p.setClipping(False)
        p.setPen(QtGui.QPen(QtGui.QColor(c["SCREEN_LINES"][0]), 1.4))
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(48+x, 72+math.sin(x*.7)*10*math.exp(-((x-42)/23)**2))
                                        for x in range(116)]))
    finally:
        p.end()
    return QtGui.QIcon(pm)


class PreferencesDialog(QtWidgets.QDialog):
    def __init__(self, group_order, group_titles, selected, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 14)
        self.tabs = QtWidgets.QTabWidget()
        root.addWidget(self.tabs)
        look = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(look)
        column.setContentsMargins(16, 20, 16, 14)
        column.setSpacing(16)
        self.tabs.addTab(look, "外观")
        cards = QtWidgets.QHBoxLayout()
        self.themes = QtWidgets.QButtonGroup(self)
        self.themes.setExclusive(True)
        self.theme_buttons = {}
        keys = ("graphite", "paper", "contrast")
        for key in keys:
            b = QtWidgets.QToolButton()
            b.setText("纸白" if key == "paper" else style.theme_label(key))
            b.setAutoRaise(False)
            b.setToolButtonStyle(QtCore.Qt.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setIcon(preview(key))
            b.setIconSize(QtCore.QSize(168, 88))
            b.setMinimumHeight(136)
            b.setObjectName("ThemeCard")
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.themes.addButton(b)
            self.theme_buttons[key] = b
            b.clicked.connect(lambda checked=False, k=key: self.pick(k))
            cards.addWidget(b)
        column.addLayout(cards)
        self.other = WheelSafeComboBox()
        self.other.addItem("其他主题…", "")
        for k, label in style.theme_choices():
            if k not in keys:
                self.other.addItem(label, k)
        self.other.model().item(0).setEnabled(False)
        self.other.currentIndexChanged.connect(lambda: self.pick(self.other.currentData()))
        self.density = WheelSafeComboBox()
        self.density.addItem("舒适", False)
        self.density.addItem("紧凑", True)
        self.density.setCurrentIndex(int(parent._compact))
        form = QtWidgets.QFormLayout()
        form.setVerticalSpacing(12)
        form.addRow("更多外观", self.other)
        form.addRow("字号与间距", self.density)
        self.reduce_motion = MarkedCheckBox("减少动态效果")
        self.reduce_motion.setChecked(style.reduce_motion)
        form.addRow("", self.reduce_motion)
        column.addLayout(form)
        hint = QtWidgets.QLabel("主题仅改变工作区外观，导出图片保留自己的配色。")
        hint.setObjectName("Hint")
        column.addWidget(hint)
        column.addStretch()
        self.pick(parent._theme_key)
        self.density.currentIndexChanged.connect(self.preview_appearance)

        panel = QtWidgets.QWidget()
        self.tabs.addTab(panel, "控制面板")
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(16)
        layout.addWidget(QtWidgets.QLabel("侧边栏显示"))
        self._checks = {}
        for k in group_order:
            check = MarkedCheckBox(group_titles[k])
            self._checks[k] = check
            check.setChecked(k in selected)
            layout.addWidget(check)
        reset = QtWidgets.QPushButton("显示全部分组")
        reset.setObjectName("Link")
        reset.clicked.connect(self.show_all)
        layout.addWidget(reset, 0, QtCore.Qt.AlignLeft)
        layout.addStretch()
        self.defaults = SplitDefaultsDialog(parent.layout_default_groups(), self,
                                            show_3d=parent._show_3d_on_open,
                                            four_layout=parent._four_layout_default)
        self.initial_layout = self.defaults.choices()
        self.tabs.addTab(self.defaults, "默认布局")
        startup = QtWidgets.QWidget()
        self.tabs.addTab(startup, "启动与窗口")
        actions = QtWidgets.QVBoxLayout(startup)
        actions.setContentsMargins(18, 22, 18, 20)
        actions.setSpacing(16)
        self.animate = MarkedCheckBox("显示启动动画")
        self.animate.setChecked(parent._settings.value("startup/animate", True, type=bool))
        self.restore = MarkedCheckBox("启动时恢复上次的主工作区")
        self.restore.setChecked(parent._restore_enabled())
        self.repeat = WheelSafeComboBox()
        self.repeat.addItem("激活已有窗口", False)
        self.repeat.addItem("始终新建窗口", True)
        self.repeat.setCurrentIndex(int(parent._settings.value("startup/always_new", False, type=bool)))
        for widget in (self.animate, self.restore):
            actions.addWidget(widget)
        repeat_row = QtWidgets.QFormLayout()
        repeat_row.addRow("重复启动时", self.repeat)
        self.window_mode = WheelSafeComboBox()
        for label, mode in (("智能适应", "smart"), ("保持当前尺寸", "fixed"), ("始终适应数据", "auto")):
            self.window_mode.addItem(label, mode)
        self.window_mode.setCurrentIndex(self.window_mode.findData(parent._size_mode))
        repeat_row.addRow("主窗口尺寸", self.window_mode)
        actions.addLayout(repeat_row)
        self.reset_size = MarkedCheckBox("保存时恢复推荐尺寸")
        actions.addWidget(self.reset_size)
        explanation = QtWidgets.QLabel()
        explanation.setObjectName("Hint")
        explanation.setWordWrap(True)
        def describe_mode():
            explanation.setText({
                "smart": "根据数据和排版调整，手动调整后优先保持你的尺寸。",
                "fixed": "更换数据或切换布局时，只调整窗口内部的排版。",
                "auto": "更换数据、剖面方向或排版时，重新计算推荐尺寸。",
            }[self.window_mode.currentData()])
        self.window_mode.currentIndexChanged.connect(describe_mode)
        describe_mode()
        actions.addWidget(explanation)
        hint = QtWidgets.QLabel("按 Ctrl+N 新建空白窗口，再从「最近」恢复独立工作区。")
        hint.setWordWrap(True)
        hint.setObjectName("Hint")
        actions.addWidget(hint)
        actions.addStretch()
        self._coordinate_tab(parent.coordinates)
        self.ai = QtWidgets.QWidget()
        self.tabs.addTab(self.ai, "实验性功能")
        api = QtWidgets.QFormLayout(self.ai)
        api.setContentsMargins(18, 24, 18, 18)
        api.setVerticalSpacing(16)
        self.enable_ai = MarkedCheckBox("启用 " + AI_LABEL)
        self.enable_ai.setChecked(parent._settings.value("figure/enable_ai", False, type=bool))
        api.addRow(self.enable_ai)
        hint = QtWidgets.QLabel("开启后，绘图工具栏会显示 AI 微调入口。")
        hint.setObjectName("Hint")
        api.addRow(hint)
        self.api_fields = QtWidgets.QWidget()
        api.addRow(self.api_fields)
        api = QtWidgets.QFormLayout(self.api_fields)
        api.setContentsMargins(0, 8, 0, 0)
        api.setVerticalSpacing(14)
        self.api_fields.setVisible(self.enable_ai.isChecked())
        self.enable_ai.toggled.connect(self.api_fields.setVisible)
        api.addRow(QtWidgets.QLabel("Chat Completions 兼容服务"))
        self.url = QtWidgets.QLineEdit(parent._settings.value("figure/endpoint", "", type=str))
        self.url.setPlaceholderText("https://…/v1/chat/completions")
        self.model = QtWidgets.QLineEdit(parent._settings.value("figure/model", "", type=str))
        self.model.setPlaceholderText("模型名称")
        api.addRow("完整地址", self.url)
        api.addRow("默认模型", self.model)
        note = QtWidgets.QLabel("仅在本机记住地址和模型。请在导出时填写密钥，密钥不会保存。")
        note.setObjectName("Hint")
        api.addRow(note)
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        api.addRow(self.error)
        actions = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        actions.button(QtWidgets.QDialogButtonBox.Save).setText("保存")
        actions.button(QtWidgets.QDialogButtonBox.Save).setObjectName("Primary")
        actions.button(QtWidgets.QDialogButtonBox.Cancel).setText("取消")
        about = actions.addButton("关于 SeisView", QtWidgets.QDialogButtonBox.HelpRole)
        about.setObjectName("Link")
        about.clicked.connect(lambda: show_about(self))
        actions.rejected.connect(self.reject)
        actions.accepted.connect(self.accept)
        root.addWidget(actions)
        for b in self.findChildren(QtWidgets.QPushButton):
            b.setAutoDefault(False)
        self.resize(700, self.sizeHint().height())

    def _coordinate_tab(self, current):
        page = QtWidgets.QWidget()
        self.tabs.addTab(page, "坐标与标尺")
        column = QtWidgets.QVBoxLayout(page)
        column.setContentsMargins(20, 22, 20, 18)
        column.setSpacing(16)
        form = QtWidgets.QFormLayout()
        column.addLayout(form)
        self.coordinate_mode = WheelSafeComboBox()
        for name, key in (("自动", "auto"), ("索引坐标", "index"), ("物理坐标 · 缺失时使用预设", "physical")):
            self.coordinate_mode.addItem(name, key)
        self.coordinate_mode.setCurrentIndex(self.coordinate_mode.findData(current.mode))
        form.addRow("默认坐标", self.coordinate_mode)
        description = QtWidgets.QLabel()
        description.setWordWrap(True)
        description.setObjectName("Hint")
        column.addWidget(description)
        fields = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(fields)
        form.setContentsMargins(0, 8, 0, 4)
        form.setVerticalSpacing(12)
        dt, dx, ds = current.preset
        self.presets = (
            SettingsCards._spin(.001, 1000, dt*1000, 3, " ms", scale=True),
            SettingsCards._spin(.01, 10000, dx, 3, " m", scale=True),
            SettingsCards._spin(.01, 10000, ds, 3, " m", scale=True))
        for label, box in zip(("时间采样间隔 dt", "检波点间距 dx", "炮点间距 ds"), self.presets):
            form.addRow(label, box)
        column.addWidget(fields)
        note = QtWidgets.QLabel("仅改变坐标和分析单位。保留文件标尺与手动设置，不修改原始采样。")
        note.setWordWrap(True)
        note.setObjectName("Hint")
        column.addStretch()
        column.addWidget(note)

        def update_mode():
            mode = self.coordinate_mode.currentData()
            fields.setEnabled(mode == "physical")
            description.setText({
                "auto": "各轴独立使用已有标尺。没有间隔信息时直接显示采样点、道号或炮号。",
                "index": "剖面和波形使用索引，频率按周/采样显示。切回自动后恢复已有的物理单位。",
                "physical": "为缺少标尺的轴设置常用间隔，来源显示为「预设」。同形数据标尺冲突时，缺失的轴仍按索引显示。",
            }[mode])
        self.coordinate_mode.currentIndexChanged.connect(update_mode)
        update_mode()

    def coordinates(self):
        dt, dx, ds = (box.value() for box in self.presets)
        return calibration.Coordinates(self.coordinate_mode.currentData(), (dt/1000, dx, ds))

    def pick(self, key):
        if not key:
            return
        with QtCore.QSignalBlocker(self.other):
            self.other.setCurrentIndex(max(0, self.other.findData(key)))
        self.themes.setExclusive(False)
        for k, b in self.theme_buttons.items():
            b.setChecked(k == key)
        self.themes.setExclusive(True)
        self.theme = key
        self.preview_appearance()

    def preview_appearance(self):
        self.parent().sidebar.set_appearance(self.theme, self.density.currentData())

    def show_all(self):
        for cb in self._checks.values():
            cb.setChecked(True)

    def selected_keys(self):
        return [k for k, cb in self._checks.items() if cb.isChecked()]

    def accept(self):
        url = self.url.text().strip()
        if self.enable_ai.isChecked() and url:
            try:
                endpoint(url)
            except ValueError as exc:
                self.error.setText(str(exc))
                self.tabs.setCurrentWidget(self.ai)
                self.url.setFocus()
                return
        super().accept()
