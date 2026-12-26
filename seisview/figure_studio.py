"""Figure presets and a debounced proof, scoped to a single export dialog."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import icons, style

from .figure_assistant import AI_LABEL
from .figure_options import FIGURE_PRESETS, panel_typography
from .figure_styles import SectionStyles
from .montage import shared_axes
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
        self._preview_source = self._requested_source = None
        self.timer = QtCore.QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.refresh)

        self.presets = QtWidgets.QWidget()
        group = QtWidgets.QVBoxLayout(self.presets)
        group.setContentsMargins(0, 0, 0, 0)
        group.setSpacing(8)
        self.heading = QtWidgets.QLabel("模板")
        self.heading.setObjectName("SourceName")
        toolbar = QtWidgets.QHBoxLayout()
        toolbar.addWidget(self.heading, 1)
        self.undo = QtWidgets.QPushButton("撤回")
        self.undo.setToolTip("撤回 AI 调整")
        self.undo.setAutoDefault(False)
        self.undo.clicked.connect(self.undo_suggestion)
        self.undo.hide()
        toolbar.addWidget(self.undo)
        self.styles = SectionStyles(self, toolbar)
        self.ai = QtWidgets.QPushButton(AI_LABEL)
        self.ai.setAutoDefault(False)
        self.ai.setToolTip("连接你指定的 API，先核对建议再应用")
        self.ai.clicked.connect(self.open_assistant)
        settings = getattr(dialog.parentWidget(), "_settings", None)
        self.ai.setVisible(bool(settings and settings.value("figure/enable_ai", False, type=bool)))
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
            button.setChecked(key == "default")
            button.setToolTip("恢复自动图幅、字号和线宽" if key == "default"
                              else f"{opt.width_mm:g} × {opt.height_mm:g} mm · {opt.dpi} DPI")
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
        title = self.preview_title = QtWidgets.QLabel("预览")
        title.setObjectName("SectionTitle")
        header.addWidget(title)
        self.source = combo_type()
        self.source.setAccessibleName("预览数据源")
        self.source.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(9)
        self.source.setMaximumWidth(170)
        self.source.currentIndexChanged.connect(self.sync)
        header.addWidget(self.source, 1)
        header.addStretch(1)
        self.canvas = ProofCanvas(self, combo_type)
        header.addWidget(self.canvas.tools)
        self.fit = QtWidgets.QPushButton("适应")
        self.fit.setAutoDefault(False)
        self.fit.setFixedWidth(64)
        self.fit.setObjectName("Ghost")
        self.fit.setToolTip("恢复整图  ·  Ctrl+0")
        self.fit.clicked.connect(self.canvas.reset_view)
        header.addWidget(self.fit)
        self.expand = QtWidgets.QPushButton()
        self.expand.setObjectName("Toggle")
        self.expand.setCheckable(True)
        self.expand.setAutoDefault(False)
        self.expand.setFixedWidth(38)
        self.expand.toggled.connect(self._expanded)
        self._expand_icon(False)
        header.addWidget(self.expand)
        QtGui.QShortcut(QtGui.QKeySequence("F11"), dialog,
                        lambda: self.expand.toggle() if dialog.is_image() else None)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+0"), dialog, self.canvas.reset_view)
        layout.addLayout(header)
        layout.addWidget(self.canvas, 1)
        self.size = QtWidgets.QLabel()
        self.size.setObjectName("Hint")
        self.size.setWordWrap(True)
        metrics = QtWidgets.QFrame()
        metrics.setObjectName("ToolStrip")
        info = QtWidgets.QHBoxLayout(metrics)
        info.setContentsMargins(10, 7, 10, 7)
        info.addWidget(self.size, 1)
        dialog.scale_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        dialog.scale_label.setObjectName("ResultValue")
        info.addWidget(dialog.scale_label, 1)
        from .figure_project import add_button
        self.save_project = add_button(dialog, dialog.content_ctl.layout())
        layout.addWidget(metrics)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.setObjectName("Hint")
        # A fixed slot keeps the canvas and handles still when a mark is selected.
        self.note.setMinimumHeight(self.canvas.inspector.height())
        self.note.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.note)
        layout.addWidget(self.canvas.inspector)

        self.auto_line = True
        dialog.spin_font_pt.valueChanged.connect(self._manual_font)
        dialog.spin_line_pt.valueChanged.connect(self._manual_line)
        dialog.auto_font.toggled.connect(self.fit_typography)
        for spin in (dialog.spin_w_mm, dialog.spin_h_mm):
            spin.valueChanged.connect(self._fixed_size)
        dialog.title_edit.textChanged.connect(self.fit_typography)
        dialog.chk_colorbar.toggled.connect(self.fit_typography)
        dialog.chk_cbar_label.toggled.connect(self.fit_typography)
        dialog.combo_cbar_pos.currentIndexChanged.connect(self.fit_typography)

        # Watch only drawing controls. Editing a filename should never redraw a plot.
        self.watch(dialog.figure_body)
        dialog.line_style_editor.changed.connect(self.schedule)
        dialog.combo_scope.currentIndexChanged.connect(self.sync)
        for spin in (dialog.spin_w_mm, dialog.spin_h_mm, dialog.spin_dpi,
                     dialog.spin_font_pt, dialog.spin_line_pt):
            spin.valueChanged.connect(self.custom)

    def _expand_icon(self, enabled):
        self.expand.setIcon(QtGui.QIcon(icons.expand(16, style.TEXT, restore=enabled)))
        self.expand.setAccessibleName("恢复设置" if enabled else "最大化编辑")
        self.expand.setToolTip("恢复设置  ·  Esc" if enabled else "最大化编辑  ·  F11")

    def _expanded(self, enabled):
        self.dialog.scroll.setVisible(not enabled)
        self.panel.setMaximumHeight(16777215 if enabled else self.normal_height)
        self._expand_icon(enabled)
        if enabled:
            self.was_maximized = self.dialog.isMaximized()
            if not self.was_maximized:
                self.dialog.showMaximized()
        elif not self.was_maximized:
            self.dialog.showNormal()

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
            name = self.dialog._entries[k]["display_name"]
            label = self.source.fontMetrics().elidedText(name, QtCore.Qt.ElideMiddle, 108)
            self.source.addItem(style.source_icon(k), f"{k+1}  {label}", k)
            self.source.setItemData(self.source.count()-1, self.dialog._entries[k]["hint"],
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
        d = self.dialog
        modes = (d.auto_frame.isChecked(), d.auto_font.isChecked(), self.auto_line)
        edited = dict(self.dialog._tick_edited)
        apply_patch(fields, changes)
        previous = {k: old for k, old in before.items() if value(fields[k][1]) != old}
        self._previous = fields, previous, selected, edited, modes
        self.schedule()
        self.undo.setVisible(bool(previous))

    def undo_suggestion(self):
        from .figure_assistant import apply_patch
        fields, old, selected, edited, modes = self._previous
        apply_patch(fields, old)
        auto_size, auto_font, self.auto_line = modes
        self.dialog.auto_frame.setChecked(auto_size)
        self.dialog.auto_font.setChecked(auto_font)
        self.fit_typography()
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
        self.fit_typography()

    def _manual_font(self):
        self.dialog.auto_font.setChecked(False)

    def _manual_line(self):
        self.auto_line = False

    def fit_typography(self):
        d = self.dialog
        if not d.is_image():
            return
        shape = d.sheet.shape() if d.sheet.active() else (1, 1)
        bar = None
        if d.content() == "slice_image" and d.chk_colorbar.isChecked():
            bar = "bottom" if d.sheet.enhanced() else d.combo_cbar_pos.currentData()
        font, line = panel_typography(
            d.spin_w_mm.value(), d.spin_h_mm.value(), shape,
            title=bool(d.title_edit.text().strip()), bar=bar,
            bar_label=d.chk_cbar_label.isChecked() and not d.sheet.enhanced())
        # Automatic writes must not look like manual edits to the spin boxes.
        if d.auto_font.isChecked():
            with QtCore.QSignalBlocker(d.spin_font_pt):
                d.spin_font_pt.setValue(font)
        if self.auto_line:
            with QtCore.QSignalBlocker(d.spin_line_pt):
                d.spin_line_pt.setValue(line)

    def apply(self, key):
        self.undo.hide()
        d = self.dialog
        _, opt = FIGURE_PRESETS[key]
        self.applying = True
        try:
            for name, button in self.buttons.items():
                button.setChecked(name == key)
            for spin, value in ((d.spin_w_mm, opt.width_mm), (d.spin_h_mm, opt.height_mm),
                                (d.spin_dpi, opt.dpi)):
                spin.setValue(value)
            d.auto_frame.setChecked(key == "default")
            if key == "default":
                d.auto_font.setChecked(True)
            self.auto_line = True
            self.fit_sheet()
        finally:
            self.applying = False
        self.schedule()

    def fit_sheet(self):
        self.undo.hide()
        d = self.dialog
        auto = d.auto_frame.isChecked()
        if auto and d.is_image():
            # 独立于出版尺寸预设。只在用户尚未指定图幅时让每格接近正方形。
            ratio = 130/180
            if d.content() == "slice_image":
                shape = d.sheet.shape() if d.sheet.active() else (1, 1)
                ratio = {(1, 1): 1, (1, 2): .52, (1, 3): .37, (2, 2): 1.02}[shape]
            with QtCore.QSignalBlocker(d.spin_h_mm):
                d.spin_h_mm.setValue(d.spin_w_mm.value()*ratio)
        self.fit_typography()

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
        self.save_project.setVisible(d.is_image())
        self.heading.setText("绘图模板" if d.content() == "slice_image" else "输出规格")
        self.styles.sync()
        self.panel.setVisible(d.is_image() and self.render is not None)
        batch = d.content() == "slice_image" and d.dataset_scope() == "all"
        batch = batch and len(self.slots) > 1
        self.source.setVisible(batch)
        if batch:
            self.preview_title.setText(f"预览 {self.source.currentIndex()+1}/{len(self.slots)}")
        else:
            self.preview_title.setText("拼图预览" if d.sheet.active() else "预览")
        k = self.source_index
        if k is not None:
            self.source.setToolTip(self.dialog._entries[k]["hint"])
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
        self.size.setText(f"{dimensions}    ·    {opt.dpi} DPI    ·    {opt.font_pt:g} pt")
        self.size.setToolTip("字号随每幅图的宽高调整" if d.auto_font.isChecked() else "字号已固定")
        if d.sheet.active():
            note = self._sheet_note(opt)
        elif d.content() == "slice_image" and d.dataset_scope() == "all":
            note = "每份数据单独出图，切换预览可分别标注"
        else:
            note = "滚轮缩放  ·  放大后拖动平移  ·  Ctrl+0 适应窗口"
        if opt.transparent:
            note = "透明区域以白色预览。 " + note
        self.note.setText(note)
        self.note.setToolTip("")
        self.note.setVisible(self.canvas.inspector.isHidden())
        # A different sheet needs new slices. Coalesce those changes longer than
        # text, palette or typography edits on an already rendered sheet.
        cells = tuple(d.sheet.cells()) if d.sheet.active() else ()
        source = (d.content(), d.dataset_scope(), self.source_index, d.sheet.shape(),
                  cells, self.canvas.context)
        self.timer.start(75 if self._preview_source == source else 150)
        self._requested_source = source
        self.canvas.set_pending(self._preview_source != source)

    def _sheet_note(self, opt):
        d = self.dialog
        notes = []
        if d.sheet.share_axes.isChecked():
            x, y = shared_axes(d, opt)
            if x and y:
                notes.append("横纵轴均共享")
            elif y:
                notes.append("共享纵轴" if d.sheet.shape()[0] == 1 else "仅共享纵轴，横轴范围或采样不同")
            elif x:
                notes.append("仅共享横轴，纵轴范围或采样不同")
            else:
                notes.append("坐标范围或采样不一致，已保留各图坐标")
        if d.sheet.residual():
            notes.extend(("C = B − A", "原始振幅，AGC 关闭",
                          "C 单独使用对称 P98" if d.sheet.enhanced() else "三幅图共用配色和色限"))
        if d.sheet.calculated():
            notes.append("原始振幅相减 · 残差共享 P98" if d.sheet.enhanced() else "原始振幅相减 · AGC 关闭")
        if d.auto_font.isChecked() and opt.font_pt == d.spin_font_pt.minimum():
            notes.append(f"已用最小字号 {opt.font_pt:g} pt，可加宽图幅。")
        if not notes:
            notes.append("拖动交换子图 · 放大后按住 Shift 拖动")
        return "   ·   ".join(notes)

    def refresh(self):
        self.timer.stop()
        d = self.dialog
        if not d.isVisible() or not d.is_image() or self.render is None:
            return
        if self.busy:
            self.timer.start(75)
            return
        if self.canvas.drag or self.canvas.panning:
            self.timer.start(75)
            return
        self.busy = True
        generation = self.generation
        try:
            if d.content() == "slice_image":
                try:
                    d.levels.manual_limits()
                except ValueError as exc:
                    # Intermediate input such as "1e-" must not destroy the proof.
                    self.canvas.set_pending(False)
                    if self._preview_source != self._requested_source:
                        self.canvas.display(message=str(exc))
                    self.note.setText("预览暂停  ·  " + str(exc))
                    self.note.setStyleSheet(f"color:{style.ERR};")
                    return
            if self.note.styleSheet():
                self.note.setStyleSheet("")
            self.styles.update_icons()
            image = self.render(d, quick=True)
            if self.generation == generation:
                self._preview_source = self._requested_source
                self.canvas.display(image)
        except Exception as exc:
            if self.generation == generation:
                self.canvas.display(message=f"无法生成预览\n{exc}")
        finally:
            self.busy = False
