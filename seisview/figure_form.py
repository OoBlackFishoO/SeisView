"""Compact figure controls. Plot state is owned by the export dialog."""
from PySide6 import QtCore, QtGui, QtWidgets as W

from . import icons
from .export_workspace import FigureLevels
from .figure_options import FONT_FAMILIES
from .export_dialog import LineStyleEditor
from .widgets import (ColormapCombo, MarkedCheckBox, WheelSafeComboBox,
                      WheelSafeDoubleSpinBox, WheelSafeSlider, WheelSafeSpinBox)


def column(widget):
    layout = W.QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    return layout


def row(layout, *fields):
    line = W.QHBoxLayout()
    line.setSpacing(7)
    for item in fields:
        if item is None:
            line.addStretch()
        elif isinstance(item, str):
            label = W.QLabel(item)
            label.setObjectName("Hint")
            line.addWidget(label)
        else:
            line.addWidget(item, int(isinstance(item, (W.QLineEdit, W.QComboBox))))
    layout.addLayout(line)


def combo(*pairs):
    box = WheelSafeComboBox()
    for name, key in pairs:
        box.addItem(name, key)
    return box


def number(low, high, value, suffix="", decimals=1, step=1):
    spin = WheelSafeDoubleSpinBox()
    spin.setDecimals(decimals)
    spin.setRange(low, high)
    spin.setValue(value)
    spin.setSuffix(suffix)
    spin.setSingleStep(step)
    return spin


def section(d, layout, name):
    button = W.QPushButton(name)
    button.setObjectName("Disclosure")
    button.setCheckable(True)
    button.setAutoDefault(False)
    body = W.QWidget()
    layout.addWidget(button)
    layout.addWidget(body)
    body.hide()

    def reveal(on):
        button.setIcon(QtGui.QIcon(icons.chevron(14, down=on)))
        body.setVisible(on)
        if on and d.isVisible():
            QtCore.QTimer.singleShot(0, d, scroll_into_view)

    def scroll_into_view():
        if not body.isVisible() or not button.isChecked():
            return
        top = button.mapTo(d.body, QtCore.QPoint()).y()
        end = body.mapTo(d.body, body.rect().bottomLeft()).y()
        scroll = d.scroll.verticalScrollBar()
        scroll.setValue(max(0, min(top, max(scroll.value(), end + 10 - d.scroll.viewport().height()))))

    reveal(False)
    button.toggled.connect(reveal)
    return button, body, column(body)


def build_figure_form(d):
    d.figure_body = W.QWidget()
    common = column(d.figure_body)
    d.body_lay.addWidget(d.figure_body)
    d.colorbar_box = W.QWidget()
    colors = column(d.colorbar_box)
    d.combo_cmap = ColormapCombo()
    d.combo_cmap.insertItem(0, "跟随主视图", "screen")
    d.combo_cmap.setCurrentIndex(0)
    if hasattr(d.parent(), "cmap_combo"):
        d.combo_cmap.setItemIcon(0, d.combo_cmap._gradient_icon(d.parent().cmap_combo.cmap()))
    d.combo_cmap.setAccessibleName("导出配色")
    d.chk_colorbar = MarkedCheckBox("色标")
    d.combo_cbar_pos = combo(("右侧", "right"), ("底部", "bottom"))
    d.chk_cbar_label = MarkedCheckBox("色标文字")
    d.chk_colorbar.toggled.connect(d._sync_bar_controls)
    row(colors, "配色", d.combo_cmap, d.chk_colorbar)
    row(colors, d.combo_cbar_pos, d.chk_cbar_label)
    common.addWidget(d.colorbar_box)
    d.levels = FigureLevels(WheelSafeComboBox, WheelSafeSlider)
    d.levels.reset.clicked.connect(lambda: d.combo_cmap.setCurrentIndex(0))
    common.addWidget(d.levels)

    d.time_body = W.QWidget()
    times = column(d.time_body)
    unit, precision, step = (" s", 4, .1) if d.timed_traces else ("", 0, 1)
    d.spin_t0, d.spin_t1 = [number(0, max(.001, d._time_max()), val, unit, precision, step=step)
                              for val in (0., d._time_max())]
    for spin in (d.spin_t0, d.spin_t1):
        spin.valueChanged.connect(lambda: d._refresh_texts())
    d.btn_time_all = W.QPushButton("全段")
    d.btn_time_all.clicked.connect(d._set_time_all)
    row(times, "时间" if d.timed_traces else "采样点", d.spin_t0, "至", d.spin_t1, d.btn_time_all)
    common.addWidget(d.time_body)

    d.btn_size, d.size_body, size = section(d, common, "图幅与分辨率")
    d.spin_w_mm = number(20, 500, 180, " mm")
    d.spin_h_mm = number(20, 500, 130, " mm")
    d.spin_dpi = WheelSafeSpinBox()
    d.spin_dpi.setRange(72, 600)
    d.spin_dpi.setValue(300)
    d.spin_dpi.setSuffix(" DPI")
    d.auto_frame = MarkedCheckBox("自动图幅")
    d.auto_frame.setChecked(True)
    d.auto_frame.setToolTip("按排版自动计算高度，修改宽高后关闭。")
    d.chk_transparent = MarkedCheckBox("透明背景")
    row(size, "分辨率", d.spin_dpi, None, d.auto_frame)
    row(size, "宽度", d.spin_w_mm, None, "高度", d.spin_h_mm)
    size.addWidget(d.chk_transparent)

    d.btn_axes, d.axis_label_row, axes = section(d, common, "标题与坐标")
    d.combo_lang = combo(("中文", "zh"), ("English", "en"))
    d.combo_lang.setMaximumWidth(100)
    d.title_edit = W.QLineEdit()
    d.title_edit.setPlaceholderText("图片标题（可选）")
    row(axes, "语言", d.combo_lang, d.title_edit)
    d.combo_xaxis = combo(("检波器", "receiver"), ("偏移距", "offset"), ("居中距离", "center"))
    d.combo_xaxis.setToolTip("居中距离以排列中点为零，偏移距以炮点为零")
    d.combo_yaxis = combo(("采样点", "samples"), ("时间 (s)", "seconds"))
    d.edit_xlabel, d.edit_ylabel = W.QLineEdit(), W.QLineEdit()
    for name, box, edit in (("横轴", d.combo_xaxis, d.edit_xlabel), ("纵轴", d.combo_yaxis, d.edit_ylabel)):
        box.setMaximumWidth(104)
        box.setAccessibleName(name + "坐标")
        edit.setAccessibleName(name + "标注")
        edit.setPlaceholderText("留空隐藏标题")
        row(axes, name, box, edit)
    d._axis_kind, d._positions = None, {}
    d.combo_xaxis.currentIndexChanged.connect(d._sync_axis_labels)
    d.combo_yaxis.currentIndexChanged.connect(d._vertical_changed)
    d.combo_lang.currentIndexChanged.connect(d._sync_axis_labels)

    d.btn_advanced, d.advanced, details = section(d, common, "字体与刻度")
    d.combo_font = combo(*[(name, name) for name in FONT_FAMILIES])
    d.spin_font_pt = number(5, 24, 14, " pt", step=.5)
    d.spin_font_pt.setAccessibleName("坐标轴字号")
    d.spin_font_pt.setKeyboardTracking(False)
    d.auto_font = MarkedCheckBox("自动字号")
    d.auto_font.setChecked(True)
    tip = "字号随图幅调整，手动输入可固定"
    d.auto_font.setToolTip(tip)
    d.spin_font_pt.setToolTip(tip)
    d.spin_line_pt = number(.3, 3, 1, " pt", step=.1)
    d.combo_ticks = combo(("内部", True), ("外部", False))
    row(details, "字体", d.combo_font)
    row(details, "字号", d.spin_font_pt, None, d.auto_font)
    d.btn_ticks, d.tick_options, ticks = section(d, details, "轴线、刻度与标注位置")
    row(ticks, "线宽", d.spin_line_pt, "刻度线", d.combo_ticks)
    for k, name, sides in (("x", "横轴", (("下方", "bottom"), ("上方", "top"))),
                           ("y", "纵轴", (("左侧", "left"), ("右侧", "right")))):
        numbers, label = combo(*sides), combo(*sides)
        setattr(d, "combo_"+k+"nums", numbers)
        setattr(d, "combo_"+k+"label_side", label)
        row(ticks, name+"数字", numbers, "标题", label)
        spin = number(0, 1_000_000, 0, decimals=3, step=.1)
        spin.setSpecialValueText("自动")
        spin.setMaximumWidth(126)
        spin.valueChanged.connect(lambda val, key=k: d._tick_edited.__setitem__(key, True))
        unit = W.QLabel()
        unit.setObjectName("Hint")
        edge = MarkedCheckBox("强制两端")
        edge.setToolTip("在轴端点补上刻度数字")
        row(ticks, name+"间隔", spin, unit, None, edge)
        setattr(d, "spin_"+k+"tick", spin)
        setattr(d, "unit_"+k+"tick", unit)
        setattr(d, "chk_"+k+"edge", edge)

    d.restore_ticks = W.QPushButton("恢复自动刻度")
    d.restore_ticks.setObjectName("Ghost")
    d.restore_ticks.setAutoDefault(False)
    d.restore_ticks.clicked.connect(d._restore_ticks)
    ticks.addWidget(d.restore_ticks)

    d.btn_lines, d.line_style_box, lines = section(d, common, "图例名称与线型")
    d.legend_row = W.QWidget()
    controls = W.QHBoxLayout(d.legend_row)
    controls.setContentsMargins(0, 0, 0, 0)
    d.chk_legend = MarkedCheckBox("显示图例")
    d.chk_legend.setChecked(True)
    d.legend_pos = combo(("右上", "top_right"), ("左上", "top_left"),
                         ("右下", "bottom_right"), ("左下", "bottom_left"), ("自定义", "custom"))
    d.legend_pos.setAccessibleName("图例位置")
    controls.addWidget(d.chk_legend)
    controls.addWidget(d.legend_pos, 1)
    common.insertWidget(common.indexOf(d.btn_size), d.legend_row)
    d.legend_custom = W.QWidget()
    d.legend_x = number(0, 100, 100, "%", 0)
    d.legend_y = number(0, 100, 0, "%", 0)
    d.legend_custom.setToolTip("从左上到右下，按图例可移动的范围定位。")
    row(column(d.legend_custom), "水平", d.legend_x, None, "垂直", d.legend_y)
    common.insertWidget(common.indexOf(d.btn_size), d.legend_custom)
    d.legend_pos.currentIndexChanged.connect(d._line_scope_changed)
    d.chk_legend.toggled.connect(d._line_scope_changed)
    d.line_style_editor = LineStyleEditor(count=max(1, len(d._entries)), styles=d._line_styles)
    for i, entry in enumerate(d._entries):
        field = d.line_style_editor.names[i]
        name = entry["display_name"].strip() or f"数据 {i+1}"
        field.setPlaceholderText(name if len(name) <= 18 else name[:8]+"…"+name[-9:])
        field.setToolTip("留空恢复默认")
    lines.addWidget(d.line_style_editor)
    common.insertWidget(common.indexOf(d.btn_size), d.btn_lines)
    common.insertWidget(common.indexOf(d.btn_size), d.line_style_box)
