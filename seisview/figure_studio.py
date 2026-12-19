"""Figure presets and a debounced proof, scoped to a single export dialog."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .figure_options import FIGURE_PRESETS
from .figure_styles import SectionStyles
from .annotation_editor import ProofCanvas


class FigureStudio(QtCore.QObject):
    def __init__(self, dialog, combo_type):
        super().__init__(dialog)
        self.dialog = dialog
        self.render = None
        self.slots = ()
        self.busy = False
        self.applying = False
        self.generation = 0
        self.assistant = None
        self.timer = QtCore.QTimer(self, singleShot=True, interval=230)
        self.timer.timeout.connect(self.refresh)

        self.presets = QtWidgets.QWidget()
        group = QtWidgets.QVBoxLayout(self.presets)
        group.setContentsMargins(0, 0, 0, 0)
        group.setSpacing(8)
        self.heading = QtWidgets.QLabel("绘图模板")
        self.heading.setObjectName("SourceName")
        toolbar = QtWidgets.QHBoxLayout()
        toolbar.addWidget(self.heading, 1)
        self.undo = QtWidgets.QPushButton("撤回 AI 调整")
        self.undo.setAutoDefault(False)
        self.undo.clicked.connect(self.undo_suggestion)
        self.undo.hide()
        toolbar.addWidget(self.undo)
        self.styles = SectionStyles(self, toolbar)
        self.ai = QtWidgets.QPushButton("AI 微调")
        self.ai.setAutoDefault(False)
        self.ai.setToolTip("连接你指定的 API，先核对建议再应用")
        self.ai.clicked.connect(self.open_assistant)
        toolbar.addWidget(self.ai)
        group.addLayout(toolbar)
        group.addWidget(self.styles)
        row = QtWidgets.QHBoxLayout()
        group.addLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(QtWidgets.QLabel("规格"))
        self.buttons = {}
        for key, (name, opt) in FIGURE_PRESETS.items():
            button = QtWidgets.QPushButton(name)
            button.setAutoDefault(False)
            button.setObjectName("Toggle")
            button.setCheckable(True)
            button.setToolTip(f"{opt.width_mm:g} × {opt.height_mm:g} mm · {opt.dpi} DPI · {opt.font_pt:g} pt")
            button.clicked.connect(lambda checked=False, key=key: self.apply(key))
            self.buttons[key] = button
            row.addWidget(button, 1)
        dialog.auto_frame.clicked.connect(self._auto_frame)

        self.panel = QtWidgets.QFrame()
        self.panel.setObjectName("Panel")
        layout = QtWidgets.QVBoxLayout(self.panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        header = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("预览")
        title.setObjectName("SourceName")
        header.addWidget(title)
        self.source = combo_type()
        self.source.setAccessibleName("预览数据源")
        self.source.currentIndexChanged.connect(self.sync)
        header.addWidget(self.source)
        header.addStretch()
        self.canvas = ProofCanvas(self, combo_type)
        header.addWidget(self.canvas.tools)
        self.expand = QtWidgets.QPushButton("大图编辑")
        self.expand.setCheckable(True)
        self.expand.setAutoDefault(False)
        self.expand.toggled.connect(self._expanded)
        header.addWidget(self.expand)
        header.addWidget(dialog.btn_preview)
        layout.addLayout(header)
        layout.addWidget(self.canvas, 1)
        self.size = QtWidgets.QLabel()
        self.size.setObjectName("SourceName")
        self.size.setWordWrap(True)
        info = QtWidgets.QHBoxLayout()
        info.addWidget(self.size, 1)
        dialog.scale_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        info.addWidget(dialog.scale_label, 1)
        layout.addLayout(info)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(32)
        self.note.setObjectName("Hint")
        layout.addWidget(self.note)
        layout.addWidget(self.canvas.inspector)

        # Watch only drawing controls. Editing a filename should never redraw a plot.
        self.watch(dialog.figure_body)
        dialog.line_style_editor.changed.connect(self.schedule)
        dialog.combo_scope.currentIndexChanged.connect(self.sync)
        for spin in (dialog.spin_w_mm, dialog.spin_h_mm, dialog.spin_dpi,
                     dialog.spin_font_pt, dialog.spin_line_pt):
            spin.valueChanged.connect(self.custom)
        for spin in (dialog.spin_w_mm, dialog.spin_h_mm):
            spin.valueChanged.connect(self._fixed_size)
        dialog.chk_cbar_label.toggled.connect(self.custom)
        dialog.line_style_editor.changed.connect(self.custom)

    def _expanded(self, enabled):
        self.dialog.scroll.setVisible(not enabled)
        self.panel.setMaximumHeight(16777215 if enabled else self.normal_height)
        self.expand.setText("显示设置" if enabled else "大图编辑")

    normal_height = 16777215

    def watch(self, parent):
        for widget in parent.findChildren(QtWidgets.QComboBox):
            widget.currentIndexChanged.connect(self.schedule)
        for widget in parent.findChildren(QtWidgets.QAbstractSpinBox):
            widget.valueChanged.connect(self.schedule)
        for widget in parent.findChildren(QtWidgets.QCheckBox):
            widget.toggled.connect(self.schedule)
        for widget in parent.findChildren(QtWidgets.QLineEdit):
            if not isinstance(widget.parent(), QtWidgets.QAbstractSpinBox):
                widget.textChanged.connect(self.schedule)

    def bind(self, render, slots):
        self.render = render
        self.slots = tuple(slots)
        for k in self.slots:
            self.source.addItem(f"数据 {k+1}", k)
            self.source.setItemData(self.source.count()-1, self.dialog._entries[k]["vol"].name,
                                    QtCore.Qt.ItemDataRole.ToolTipRole)
        if self.dialog._active in self.slots:
            self.source.setCurrentIndex(self.slots.index(self.dialog._active))
        self.sync()

    @property
    def source_index(self):
        return self.source.currentData()

    def commit_suggestion(self, fields, changes):
        from .figure_assistant import apply_patch, value
        # Include automatic axis text changes from a language switch.
        before = {k: value(w) for k, (_, w) in fields.items()}
        selected = next((key for key, b in self.buttons.items() if b.isChecked()), None)
        auto_size = self.dialog.auto_frame.isChecked()
        edited = dict(self.dialog._tick_edited)
        apply_patch(fields, changes)
        previous = {k: old for k, old in before.items() if value(fields[k][1]) != old}
        self._previous = fields, previous, selected, edited, auto_size
        self.schedule()
        self.undo.setVisible(bool(previous))

    def undo_suggestion(self):
        from .figure_assistant import apply_patch
        fields, old, selected, edited, auto_size = self._previous
        apply_patch(fields, old)
        self.dialog.auto_frame.setChecked(auto_size)
        self.dialog._tick_edited = edited
        if selected:
            self.buttons[selected].setChecked(True)
        self.undo.hide()
        self.schedule()

    def _auto_frame(self, enabled):
        self.custom()
        self.fit_sheet()
        self.schedule()

    def _fixed_size(self):
        self.dialog.auto_frame.setChecked(False)

    def apply(self, key):
        self.dialog.auto_frame.setChecked(False)
        self.undo.hide()
        d = self.dialog
        _, opt = FIGURE_PRESETS[key]
        self.applying = True
        try:
            for name, button in self.buttons.items():
                button.setChecked(name == key)
            for spin, value in ((d.spin_w_mm, opt.width_mm), (d.spin_h_mm, opt.height_mm),
                                (d.spin_dpi, opt.dpi), (d.spin_font_pt, opt.font_pt),
                                (d.spin_line_pt, opt.line_width_pt)):
                spin.setValue(value)
            d.chk_cbar_label.setChecked(opt.colorbar_label)
            self.fit_sheet()
        finally:
            self.applying = False
        self.schedule()

    def fit_sheet(self):
        self.undo.hide()
        d = self.dialog
        key = next((k for k, b in self.buttons.items() if b.isChecked()), None)
        auto = d.auto_frame.isChecked()
        if auto and d.is_image():
            # 独立于出版尺寸预设。只在用户尚未指定图幅时让每格接近正方形。
            ratio = 130/180
            if d.content() == "slice_image":
                shape = d.sheet.shape() if d.sheet.active() else (1, 1)
                ratio = {(1, 1): 1, (1, 2): .52, (1, 3): .37, (2, 2): 1.02}[shape]
            with QtCore.QSignalBlocker(d.spin_h_mm):
                d.spin_h_mm.setValue(d.spin_w_mm.value()*ratio)
        if not (key or auto):
            return
        opt = FIGURE_PRESETS[key or "paper"][1]
        factor = 1.0
        if d.sheet.active():
            factor = .59 if d.sheet.shape()[1] == 3 else .72
        with QtCore.QSignalBlocker(d.spin_font_pt), QtCore.QSignalBlocker(d.spin_line_pt):
            if d.spin_font_pt.value() == getattr(self, "_last_font", opt.font_pt) or key:
                self._last_font = max(5, round(opt.font_pt*factor, 1))
                d.spin_font_pt.setValue(self._last_font)
            if d.spin_line_pt.value() == getattr(self, "_last_line", opt.line_width_pt) or key:
                self._last_line = max(.3, round(opt.line_width_pt*factor, 1))
                d.spin_line_pt.setValue(self._last_line)

    def open_assistant(self):
        from .figure_assistant import AssistantDialog
        if self.assistant is None:
            self.assistant = AssistantDialog(self.dialog)
        self.assistant.start()

    def custom(self):
        if not self.applying:
            for button in self.buttons.values():
                button.setChecked(False)

    def sync(self):
        d = self.dialog
        if not d.is_image():
            self.expand.setChecked(False)
        self.presets.setVisible(d.is_image())
        self.styles.sync()
        self.panel.setVisible(d.is_image() and self.render is not None)
        batch = d.content() == "slice_image" and d.dataset_scope() == "all"
        self.source.setVisible(batch and len(self.slots) > 1)
        self.canvas.sync()
        if d.is_image() and self.render is not None:
            self.schedule()
        else:
            self.timer.stop()
            self.generation += 1

    def schedule(self):
        self.undo.hide()
        d = self.dialog
        if self.applying or self.render is None or not d.is_image():
            return
        self.canvas.sync()
        self.generation += 1
        opt = d.figure_options()
        w, h = opt.pixel_size()
        dimensions = f"{opt.width_mm:g} × {opt.height_mm:g} mm"
        if d.fmt() == "png":
            dimensions += f"    ·    {w} × {h} px"
        self.size.setText(f"{dimensions}    ·    {opt.dpi} DPI")
        if d.sheet.residual():
            note = "C = B − A   ·   原始振幅，AGC 关闭   ·   " + (
                "C 单独使用对称 P98" if d.sheet.enhanced() else "三幅图共用配色和色限")
        elif d.sheet.active():
            note = "每格独立选择数据源和炮号，炮号从 0 开始。"
        elif d.content() == "slice_image" and d.dataset_scope() != "all":
            note = "选择箭头或放大框后在图中拖绘。拖动端点或边角可调整，Delete 删除。"
        else:
            note = "快速预览使用显示采样，原尺寸预览可检查完整细节。"
        if opt.transparent:
            note = "透明区域以白色预览。 " + note
        self.note.setText(note)
        self.timer.start(230)

    def refresh(self):
        d = self.dialog
        if not d.isVisible() or not d.is_image() or self.render is None:
            return
        if self.busy:
            self.timer.start()
            return
        self.busy = True
        generation = self.generation
        try:
            self.styles.update_icons()
            image = self.render(d, quick=True)
            if self.generation == generation:
                self.canvas.display(image)
        except Exception as exc:
            if self.generation == generation:
                self.canvas.display(message=f"无法生成预览\n{exc}")
        finally:
            self.busy = False
