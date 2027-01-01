"""Export dialog and line-style editor for data, slices and publication figures."""
from __future__ import annotations

from itertools import islice
import math
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets

from . import export as exporter
from . import calibration, style, view2d
from .figure_options import (DEFAULT_LINE_STYLES, FIGURE_TEXT,
                             LINE_COLORS, LINE_STYLES, ExportFigureOptions)
from .volume import SLICE_LABELS
from .widgets import (ElidedLabel, MarkedCheckBox, SectionLabel, WheelSafeComboBox,
                      WheelSafeDoubleSpinBox, WheelSafeSpinBox, _AutoHideLabel)


# ==================================================================== 导出线型
class LineStyleEditor(QtWidgets.QWidget):
    """导出用波形线型，按数据顺序选择颜色与线型。"""

    changed = QtCore.Signal()

    def __init__(self, count: int = 1, styles=None, parent=None):
        super().__init__(parent)
        self._rows: list[tuple[QtWidgets.QWidget, "WheelSafeComboBox",
                               "WheelSafeComboBox", QtWidgets.QLabel]] = []
        self.names = []
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        for i in range(len(DEFAULT_LINE_STYLES)):
            holder = QtWidgets.QWidget()
            row = QtWidgets.QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            lab = QtWidgets.QLineEdit()
            lab.setAccessibleName(f"数据 {i+1} 图例名称")
            lab.setMaxLength(48)
            lab.setMinimumWidth(65)
            lab.setClearButtonEnabled(True)
            self.names.append(lab)
            combo_color = WheelSafeComboBox()
            for name, hexv in LINE_COLORS:
                combo_color.addItem(name, hexv)
            combo_style = WheelSafeComboBox()
            for name, key in LINE_STYLES:
                combo_style.addItem(name, key)
            swatch = QtWidgets.QLabel()
            swatch.setFixedSize(26, 12)
            combo_color.currentIndexChanged.connect(self._on_change)
            combo_style.currentIndexChanged.connect(self._on_change)
            row.addWidget(lab, 2)
            row.addWidget(combo_color, 1)
            row.addWidget(combo_style, 1)
            row.addWidget(swatch)
            lay.addWidget(holder)
            self._rows.append((holder, combo_color, combo_style, swatch))
        btn_reset = QtWidgets.QPushButton("恢复默认线型")
        btn_reset.setObjectName("Ghost")
        btn_reset.clicked.connect(self.reset)
        lay.addWidget(btn_reset)
        self.set_styles(styles, count)

    def set_styles(self, styles, count: int | None = None) -> None:
        styles = list(styles or DEFAULT_LINE_STYLES)
        n = max(1, len(styles))
        for i, (_holder, combo_color, combo_style, _swatch) in enumerate(self._rows):
            color, dash = styles[i % n]
            combo_color.blockSignals(True)
            combo_style.blockSignals(True)
            combo_color.setCurrentIndex(max(0, combo_color.findData(color)))
            combo_style.setCurrentIndex(max(0, combo_style.findData(dash)))
            combo_color.blockSignals(False)
            combo_style.blockSignals(False)
        if count is not None:
            self.set_count(count)
        self._refresh_swatches()
        self.changed.emit()

    def set_count(self, count: int) -> None:
        for i, (holder, *_rest) in enumerate(self._rows):
            holder.setVisible(i < max(1, int(count)))

    def _refresh_swatches(self) -> None:
        for i, (_holder, combo_color, combo_style, swatch) in enumerate(self._rows):
            pair = (combo_color.currentData() or "#111827",
                    combo_style.currentData() or "solid")
            swatch.setPixmap(view2d.line_swatch_pixmap(pair, 26, 12))

    def _on_change(self, _index: int) -> None:
        self._refresh_swatches()
        self.changed.emit()

    def reset(self) -> None:
        self.set_styles(DEFAULT_LINE_STYLES)

    def line_styles(self) -> list[tuple[str, str]]:
        out = []
        for _holder, combo_color, combo_style, _swatch in self._rows:
            out.append((combo_color.currentData() or "#111827",
                        combo_style.currentData() or "solid"))
        return out


# ==================================================================== 导出对话框
def _nice_tick(span: float) -> float:
    """按轴跨度取一个「整齐」的主刻度间隔，约 10 格铺满整条轴。"""
    try:
        span = abs(float(span))
    except (TypeError, ValueError):              # pragma: no cover
        return 0.0
    if not math.isfinite(span) or span <= 0:
        return 0.0
    raw = span / 10.0
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 5, 10):
        step = mult * mag
        if step >= raw:
            return float(min(1_000_000.0, step))
    return float(min(1_000_000.0, 10 * mag))


class ExportDialog(QtWidgets.QDialog):
    """Unified image composition and data conversion workspace."""

    CONTENT_MODES = [("整卷数据", "volume"), ("逐剖面", "slices"),
                     ("剖面图", "slice_image"), ("波形剖面", "wiggle_image"),
                     ("波形图", "wave_image")]
    FORMATS = {
        "volume": [("NumPy 单文件 (.npy)", "npy"), ("NumPy 容器 (.npz)", "npz"),
                   ("MATLAB (.mat)", "mat"), ("SEG-Y (.sgy)", "sgy"),
                   ("Seismic Unix (.su)", "su")],
        "slices": [("NumPy 单文件 (.npy)", "npy"), ("NumPy 容器 (.npz)", "npz"),
                   ("MATLAB (.mat)", "mat")],
        "slice_image": [("PNG 位图", "png"), ("SVG 矢量图", "svg")],
        "wiggle_image": [("PNG 位图", "png"), ("SVG 矢量图", "svg")],
        "wave_image": [("PNG 位图", "png"), ("SVG 矢量图", "svg")],
    }
    IMAGE_MODES = ("slice_image", "wiggle_image", "wave_image")
    SUFFIX = {"npy": ".npy", "npz": ".npz", "mat": ".mat", "sgy": ".sgy",
              "su": ".su", "png": ".png", "svg": ".svg"}

    def __init__(self, entries, active: int, default_dir, default_stem: str,
                 line_styles=None, mode: str = "shot",
                 source_path: str = "", parent=None):
        super().__init__(parent)
        from .figure_studio import FigureStudio
        from .export_workspace import ExportNav, ShotSheet, DataReceipt, DataFormats
        self.setWindowTitle("导出 / 转换")
        self.setModal(True)
        self.setMinimumWidth(640)
        # entries: [{"label", "vol", "pos"}] —— 已载入的数据集（含各自的当前切片位置）
        self._entries = [{"display_name": e["vol"].name, "hint": e["vol"].name, **e} for e in entries]
        self._active = max(0, min(int(active), len(self._entries) - 1))
        self._vol = self._entries[self._active]["vol"]
        self.timed_traces = all(calibration.step(e["vol"], "time") for e in self._entries)
        self._dir = str(default_dir)
        self._stem = default_stem
        self._export_stem = (default_stem if default_stem.endswith("_export")
                             else f"{default_stem}_export")
        self._source_path = str(source_path or "")
        self._folder_mode = False
        self._formats_by_task = {}
        self._scopes = {"figure": int(len(self._entries) > 1)}
        self._last_task = ""
        self._slices_initialized = False
        self._line_styles = list(line_styles or DEFAULT_LINE_STYLES)
        self._mode = self._workspace_mode = mode
        self._auto_axes = ("", "")       # 上一次自动生成的 (横轴, 纵轴)
        self._tick_edited = {"x": False, "y": False}
        self._tick_state = None
        self._fitted = False                        # 首次弹出时统一一次尺寸

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        self.source_heading = head = ElidedLabel(self._entries[self._active]["display_name"])
        head.setTextFormat(QtCore.Qt.PlainText)
        head.setToolTip(self._entries[self._active]["hint"])
        head.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        head.setObjectName("SourceName")
        self.content_ctl = ExportNav(head)
        self.content_ctl.changed.connect(self._on_content)
        root.addWidget(self.content_ctl)

        # ---- 设置区：内容较长时只让中间滚动，标题 / 内容类型 / 底部按钮固定
        self.body = QtWidgets.QFrame()
        self.body.setObjectName("Panel")
        self.body_lay = QtWidgets.QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(12, 12, 12, 12)
        self.body_lay.setSpacing(10)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(0)
        self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        self.scroll.verticalScrollBar().setObjectName("SettingsScroll")
        self.scroll.setWidget(self.body)
        self.workspace = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.LeftToRight)
        self.workspace.setSpacing(16)
        self.workspace.addWidget(self.scroll)
        root.addLayout(self.workspace, 1)

        # ---- 数据源（只有对比模式、且内容不是整卷时才出现）
        self.scope_row = QtWidgets.QWidget()
        srow = QtWidgets.QHBoxLayout(self.scope_row)
        srow.setContentsMargins(0, 0, 0, 0)
        srow.setSpacing(8)
        slab = QtWidgets.QLabel("数据源")
        slab.setObjectName("Hint")
        self.combo_scope = WheelSafeComboBox()
        self.combo_scope.addItem("当前数据", "active")
        self.combo_scope.addItem("全部数据 · 分别导出", "all")
        self.combo_scope.currentIndexChanged.connect(lambda _i: self._refresh_texts())
        self.combo_overlay = WheelSafeComboBox()
        self.combo_overlay.addItem("全部叠加", "all")
        self.combo_overlay.addItem("仅当前数据", "active")
        self.combo_overlay.setAccessibleName("波形数据源")
        self.combo_overlay.currentIndexChanged.connect(self._line_scope_changed)
        srow.addWidget(slab)
        srow.addWidget(self.combo_scope, 1)
        srow.addWidget(self.combo_overlay, 1)
        self.body_lay.addWidget(self.scope_row)

        self.lab_fmt = QtWidgets.QLabel("目标格式")
        self.lab_fmt.setObjectName("Hint")
        self.combo_fmt = WheelSafeComboBox()
        self.combo_fmt.currentIndexChanged.connect(self._on_format)
        self.formats = DataFormats(self.combo_fmt)
        self.body_lay.addWidget(self.formats)

        # ---- 路径
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.lab_path = QtWidgets.QLabel("保存到")
        self.lab_path.setObjectName("Hint")
        self.path_edit = QtWidgets.QLineEdit()
        self.path_edit.setMinimumWidth(140)
        self.path_edit.setAccessibleName("保存位置")
        self.path_edit.textChanged.connect(self.path_edit.setToolTip)
        btn_browse = QtWidgets.QPushButton("浏览…")
        btn_browse.setObjectName("Ghost")
        btn_browse.clicked.connect(self._browse)
        row.addWidget(self.lab_path)
        row.addWidget(self.path_edit, 1)
        row.addWidget(btn_browse)
        row.addSpacing(6)
        row.addWidget(self.lab_fmt)
        row.addWidget(self.combo_fmt)
        self.combo_fmt.setMinimumWidth(126)
        destination = row

        # ---- 规模 / 提示
        self.scale_label = QtWidgets.QLabel("")
        self.scale_label.setObjectName("Hint")
        self.scale_label.setWordWrap(True)

        # ---- 逐剖面设置块
        self.slices_body = QtWidgets.QFrame()
        self.slices_body.setObjectName("SubPanel")
        body = QtWidgets.QVBoxLayout(self.slices_body)
        body.setContentsMargins(18, 0, 0, 2)
        body.setSpacing(6)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.combo_axis = WheelSafeComboBox()
        for title, key in exporter.SLICE_AXES:
            self.combo_axis.addItem(title, key)
        self.combo_axis.currentIndexChanged.connect(lambda _i: self._on_axis())
        self.edit_name = QtWidgets.QLineEdit(self._stem)     # 先填一个具体名字，用户可改
        self.edit_name.setPlaceholderText("可留空，留空就是 0 / 1 / 2 …")
        self.edit_name.textChanged.connect(lambda _t: self._refresh_texts())
        for i, (label, w) in enumerate([("剖面方向", self.combo_axis),
                                       ("文件名", self.edit_name)]):
            lb = QtWidgets.QLabel(label)
            lb.setObjectName("Hint")
            grid.addWidget(lb, i, 0)
            grid.addWidget(w, i, 1)
        body.addLayout(grid)

        # 片层范围（起 / 止，闭区间）+ 「设为当前」快捷按钮
        rrow = QtWidgets.QHBoxLayout()
        rrow.setContentsMargins(0, 0, 0, 0)
        rrow.setSpacing(8)
        rlab = QtWidgets.QLabel("片层范围")
        rlab.setObjectName("Hint")
        self.spin_start = WheelSafeSpinBox()
        self.spin_stop = WheelSafeSpinBox()
        for sp in (self.spin_start, self.spin_stop):
            sp.setRange(0, 0)
            sp.setMinimumWidth(78)
            sp.valueChanged.connect(lambda _v: self._refresh_texts())
        tilde = QtWidgets.QLabel("~")
        tilde.setObjectName("Hint")
        self.btn_cur = QtWidgets.QPushButton("当前")
        self.btn_cur.setObjectName("Ghost")
        self.btn_cur.clicked.connect(self._set_range_current)
        rrow.addWidget(rlab)
        rrow.addWidget(self.spin_start)
        rrow.addWidget(tilde)
        rrow.addWidget(self.spin_stop)
        rrow.addWidget(self.btn_cur)
        rrow.addStretch(1)
        body.addLayout(rrow)

        self.chk_current = MarkedCheckBox(
            "只导出当前剖面（含对比数据）")
        self.chk_current.toggled.connect(self._on_current_toggled)
        body.addWidget(self.chk_current)

        self.slice_preview = QtWidgets.QLabel("")
        self.slice_preview.setObjectName("Hint")
        self.slice_preview.setWordWrap(True)
        body.addWidget(self.slice_preview)
        self.body_lay.addWidget(self.slices_body)

        from .figure_form import build_figure_form
        build_figure_form(self)

        # ---- SEG-Y / SU 专用参数
        # 保留道头时只读文件采样间隔，重建道头时才开放编辑。
        self.seis_box = QtWidgets.QFrame()
        self.seis_box.setObjectName("Panel")
        sbox = QtWidgets.QVBoxLayout(self.seis_box)
        sbox.setContentsMargins(12, 10, 12, 10)
        sbox.setSpacing(7)
        sbox.addWidget(SectionLabel("道头参数"))

        dt_us = int(round(self._vol.dt * 1e6)) or 1000
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        lab_dt = self.dt_title = QtWidgets.QLabel("采样间隔（必填）")
        lab_dt.setObjectName("Hint")
        self.spin_dt_us = WheelSafeSpinBox()
        self.spin_dt_us.setRange(1, 65535)
        self.spin_dt_us.setValue(min(65535, max(1, dt_us)))
        self.spin_dt_us.setSuffix(" µs")
        self.spin_dt_us.setMinimumWidth(120)
        row.addWidget(lab_dt)
        row.addWidget(self.spin_dt_us, 1)
        self.file_dt = QtWidgets.QLabel()
        row.addWidget(self.file_dt, 1)
        sbox.addLayout(row)

        self.need_label = QtWidgets.QLabel(
            f"每道 {self._vol.nt} 个采样、共 {self._vol.ns * self._vol.nr} 道")
        self.need_label.setObjectName("Hint")
        self.need_label.setWordWrap(True)
        sbox.addWidget(self.need_label)

        sline = QtWidgets.QFrame()
        sline.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        sline.setStyleSheet(f"color: {style.LINE}; background: {style.LINE}; max-height: 1px;")
        sbox.addWidget(sline)

        self.geometry_choice = WheelSafeComboBox()
        self.geometry_choice.setAccessibleName("采集几何")
        if self._vol.meta.get("header_version") and self._source_path:
            self.geometry_choice.addItem("保留原始道头与道序", "original")
        self.geometry_choice.addItem("固定检波点 · 炮检同起点", "fixed")
        self.geometry_choice.addItem("随炮移动 · 每炮首道与炮点重合", "rolling")
        self.geometry_choice.addItem("仅写炮号、道号和采样参数", "none")
        sbox.addWidget(self.geometry_choice)
        self.geometry_hint = QtWidgets.QLabel()
        self.geometry_hint.setObjectName("Hint")
        self.geometry_hint.setWordWrap(True)
        sbox.addWidget(self.geometry_hint)

        self.coords_body = QtWidgets.QFrame()
        self.coords_body.setObjectName("SubPanel")
        body = QtWidgets.QVBoxLayout(self.coords_body)
        body.setContentsMargins(18, 0, 0, 2)
        body.setSpacing(6)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.spin_dx = WheelSafeDoubleSpinBox()
        self.spin_dx.setRange(0.0, 1e6)
        self.spin_dx.setDecimals(4)
        self.spin_dx.setValue(float(self._vol.dx))
        self.spin_dx.setSuffix(" m")
        self.spin_dx.setMinimumWidth(110)
        self.spin_ds = WheelSafeDoubleSpinBox()
        self.spin_ds.setRange(0.0, 1e6)
        self.spin_ds.setDecimals(4)
        self.spin_ds.setValue(float(self._vol.ds))
        self.spin_ds.setSuffix(" m")
        self.spin_ds.setMinimumWidth(110)
        for i, (name, w) in enumerate([("检波器间距 dx", self.spin_dx),
                                       ("炮点间距 ds", self.spin_ds)]):
            lb = QtWidgets.QLabel(name)
            lb.setObjectName("Hint")
            grid.addWidget(lb, i, 0)
            grid.addWidget(w, i, 1)
        body.addLayout(grid)
        sbox.addWidget(self.coords_body)
        self.geometry_choice.currentIndexChanged.connect(self._sync_coords_enabled)
        self.spin_dx.valueChanged.connect(self._sync_coords_enabled)
        self.spin_ds.valueChanged.connect(self._sync_coords_enabled)

        self.body_lay.addWidget(self.seis_box)
        self.body_lay.addStretch(1)
        self._sync_coords_enabled()

        self.error = _AutoHideLabel("")
        self.error.setStyleSheet(f"color: {style.ERR};")
        self.error.setWordWrap(True)
        root.addWidget(self.error)

        btns = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self._ok = btns.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self._ok.setText("导出")
        self._ok.setObjectName("Primary")
        btns.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btns.accepted.connect(self._validate)
        btns.rejected.connect(self.reject)
        destination.addSpacing(8)
        destination.addWidget(btns)
        footer = QtWidgets.QFrame()
        footer.setObjectName("Chrome")
        destination.setContentsMargins(10, 8, 10, 8)
        footer.setLayout(destination)
        root.addWidget(footer)
        self._ok.setMinimumWidth(94)

        self.sheet = ShotSheet(self, WheelSafeComboBox, WheelSafeSpinBox)
        self.sheet.changed.connect(self._on_layout)
        self.studio = FigureStudio(self, WheelSafeComboBox)
        self.levels.adjust.valueChanged.connect(self.studio.schedule)
        self.sheet.edited.connect(self.studio.schedule)
        self.sheet.edited.connect(self._sync_source_heading)
        self.body_lay.insertWidget(0, self.sheet.controls)
        self.body_lay.insertWidget(0, self.sheet)
        self.receipt = DataReceipt()
        self.workspace.addWidget(self.receipt, 1)
        self.body_lay.insertWidget(0, self.studio.presets)
        self.workspace.addWidget(self.studio.panel, 1)
        self._failed_field = None
        for edit in (self.path_edit, self.edit_name, self.levels.low, self.levels.high):
            edit.textChanged.connect(self._clear_validation)
        for field in (self.spin_start, self.spin_stop):
            field.valueChanged.connect(self._clear_validation)
        self.levels.mode.currentIndexChanged.connect(self._clear_validation)
        self._on_content()

    def _sync_bar_controls(self):
        visible = self.chk_colorbar.isChecked() and not self.sheet.enhanced()
        self.combo_cbar_pos.setVisible(visible)
        self.chk_cbar_label.setVisible(visible)

    def _on_layout(self):
        self._mode = self.sheet.display_mode()
        self.studio.fit_sheet()
        self._on_format()

    # ---------------------------------------------------------------- 取值
    def content(self) -> str:
        """导出内容：``volume`` 整卷 / ``slices`` 逐剖面 / ``image`` 当前剖面图片。"""
        return self.content_ctl.value() or "volume"

    def fmt(self) -> str:
        return self.combo_fmt.currentData() or "npy"

    def path(self) -> str:
        return self.path_edit.text().strip()

    def dt_us(self) -> int:
        return int(self.spin_dt_us.value())

    def dx(self) -> float:
        return float(self.spin_dx.value())

    def ds(self) -> float:
        return float(self.spin_ds.value())

    def geometry_mode(self) -> str:
        return self.geometry_choice.currentData()

    def with_coords(self) -> bool:
        return self.geometry_mode() != "none"

    def slice_axis(self) -> str:
        return self.combo_axis.currentData() or "shot"

    def slice_range(self) -> tuple[int, int]:
        """片层范围（起, 止），闭区间。"""
        return int(self.spin_start.value()), int(self.spin_stop.value())

    def current_only(self) -> bool:
        """是否只导出当前显示的剖面。"""
        return self.content() == "slices" and self.chk_current.isChecked()

    def name_prefix(self) -> str:
        """单片文件名的前缀（可留空，留空就是纯序号）。"""
        return self.edit_name.text().strip()

    def dataset_scope(self) -> str:
        """导出哪些数据源：``active`` 只导当前数据，``all`` 含全部对比数据。"""
        return "all" if self._scope_all() else "active"

    def entry_count(self) -> int:
        return len(self._entries)

    def is_image(self) -> bool:
        """是否是「图片导出」内容（剖面图 / 波形图）。"""
        return self.content() in self.IMAGE_MODES

    def line_styles(self) -> list[tuple[str, str]]:
        """导出波形图的线型（按数据顺序）。"""
        return self.line_style_editor.line_styles()

    def _time_max(self) -> float:
        """所有数据源里最长的一条记录时长（秒）。"""
        spans = []
        for entry in self._entries:
            vol = entry.get("vol")
            if vol is not None and int(vol.nt) > 0 and float(vol.dt) > 0:
                spans.append(float(vol.nt) * (float(vol.dt) if self.timed_traces else 1.))
        return max(spans, default=1.0)

    def _coordinates(self):
        density = self.content() == "slice_image"
        shot = self._mode == "shot" and self.content() in ("slice_image", "wiggle_image")
        return dict(offset_axis=shot and self.combo_xaxis.currentData() == "offset",
                    centered_axis=density and shot and self.combo_xaxis.currentData() == "center",
                    sample_axis=density and self._mode in ("shot", "recv")
                    and self.combo_yaxis.currentData() == "samples")

    def _vertical_changed(self):
        self._sync_axis_labels()
        self._tick_edited["y"] = False
        self._sync_tick_units()

    def _switch_axes(self, content):
        # 各种图分开记住横轴样式，单道曲线仍从底部读时间。
        if content == self._axis_kind or not self.is_image():
            return
        fields = self.combo_xaxis, self.combo_xnums, self.combo_xlabel_side
        if self._axis_kind:
            self._positions[self._axis_kind] = tuple(w.currentIndex() for w in fields)
        self._axis_kind = content
        density = content == "slice_image"
        default = (2, 1, 1) if density else (0, 0, 0)
        for control, idx in zip(fields, self._positions.get(content, default)):
            with QtCore.QSignalBlocker(control):
                control.setCurrentIndex(idx)
        self.combo_xaxis.model().item(2).setEnabled(density)

    def _sync_tick_units(self) -> None:
        """按当前内容 / 剖面方向更新刻度间隔的单位（s 或 m）。"""
        content = self.content()
        if content == "wave_image":
            xunit, yunit = ("s" if self.timed_traces else "点"), ""
        elif content in ("slice_image", "wiggle_image"):
            dx, dy = calibration.axes(self._vol, self._mode)
            xunit = "m" if dx else "点"
            yunit = "s" if self._mode in ("shot", "recv") else "m"
            if self._coordinates()["sample_axis"] or not dy:
                yunit = "点"
        else:
            xunit = yunit = ""
        for lab, unit in ((self.unit_xtick, xunit), (self.unit_ytick, yunit)):
            lab.setText(unit)
            lab.setVisible(bool(unit))
        # 米制轴点一下加 10 m；秒制轴保留 0.1 s 的细调步进。
        self.spin_xtick.setSingleStep(10.0 if xunit in ("m", "点") else 0.1)
        with QtCore.QSignalBlocker(self.spin_ytick):
            self.spin_ytick.setDecimals(0 if yunit == "点" else 4)
        self.spin_ytick.setSingleStep(10.0 if yunit in ("m", "点") else 0.1)
        self._sync_tick_defaults()

    def _restore_ticks(self):
        self._tick_edited = {"x": False, "y": False}
        self.chk_xedge.setChecked(False)
        self.chk_yedge.setChecked(False)
        self._sync_tick_defaults()
        self.studio.schedule()

    def _sync_tick_defaults(self) -> None:
        """未手动改过时，把刻度间隔填成当前轴跨度的整齐值，而不是「自动」。"""
        if not hasattr(self, "spin_xtick") or not self.is_image():
            return
        x_span, y_span = self._tick_spans()
        state = (self.content(), self._mode, self.sheet.active())
        if state != self._tick_state:
            self._tick_state = state
            self._tick_edited = {"x": False, "y": False}
        if not self._tick_edited["x"]:
            self._set_tick_value(self.spin_xtick, 0 if self.sheet.active() else _nice_tick(x_span))
        if not self._tick_edited["y"]:
            step = _nice_tick(y_span)
            if self._coordinates()["sample_axis"]:
                step = max(1, step)
            self._set_tick_value(self.spin_ytick, 0 if self.sheet.active() else step)

    @staticmethod
    def _set_tick_value(spin, value: float) -> None:
        spin.blockSignals(True)
        spin.setValue(float(value))
        spin.blockSignals(False)

    def _tick_spans(self) -> tuple[float, float]:
        """当前图片的横 / 纵轴数值跨度；用于给出初始刻度间隔。"""
        content = self.content()
        try:
            if content == "wave_image":
                span = self.time_range()
                lo, hi = span if span is not None else (0.0, self._time_max())
                return max(0.0, hi - lo), self._trace_amp_span()
            if content in ("slice_image", "wiggle_image"):
                x0, x1, y0, y1 = (float(v) for v in
                                  self._vol.extent_of(self._mode))
                return abs(x1 - x0), self._vol.nt if self._coordinates()["sample_axis"] else abs(y1 - y0)
        except Exception:                        # pragma: no cover
            pass
        return 0.0, 0.0

    def _trace_amp_span(self) -> float:
        """当前时间窗内单道振幅的跨度，供波形图纵轴刻度间隔取整。"""
        lo = hi = None
        span = self.time_range()
        for entry in self._entries:
            vol = entry.get("vol")
            pos = entry.get("pos") or {}
            if vol is None:
                continue
            try:
                s = max(0, min(int(pos.get("shot", 0)), int(vol.ns) - 1))
                r = max(0, min(int(pos.get("recv", 0)), int(vol.nr) - 1))
                amp = np.asarray(vol.data[s, r, :], dtype=float)
                t = np.arange(amp.size) * (float(vol.dt) if self.timed_traces else 1.)
                if span is not None:
                    amp = amp[(t >= span[0]) & (t <= span[1])]
                amp = amp[np.isfinite(amp)]
                if amp.size:
                    lo = float(amp.min()) if lo is None else min(lo, float(amp.min()))
                    hi = float(amp.max()) if hi is None else max(hi, float(amp.max()))
            except Exception:                    # pragma: no cover
                continue
        if lo is None or hi is None:
            return 1.0
        width = hi - lo
        return width if width > 0 else max(1.0, abs(hi) * 2)

    def _auto_axis_text(self) -> tuple[str, str]:
        """当前内容 / 语言 / 横轴选项下的自动轴标题。"""
        lang = self.combo_lang.currentData() or "zh"
        if self.content() == "wave_image":
            text = FIGURE_TEXT.get(lang, FIGURE_TEXT["zh"])
            x = text["wave_x"] if self.timed_traces else ("采样点" if lang == "zh" else "Sample index")
            return x, text["wave_y"]
        options = ExportFigureOptions(language=lang, **self._coordinates())
        _, x, y, _ = options.section_axes(self._vol, self._mode, 0)
        return x, y

    def _sync_axis_labels(self, *_args) -> None:
        """语言或内容变化时，未被用户改过的轴标题跟着自动文字走。"""
        if not hasattr(self, "edit_xlabel"):
            return
        auto = self._auto_axis_text()
        old = self._auto_axes
        for edit, was, now in ((self.edit_xlabel, old[0], auto[0]),
                               (self.edit_ylabel, old[1], auto[1])):
            if edit.text() == was:
                edit.setText(now)
        self._auto_axes = auto

    def time_range(self) -> tuple[float, float] | None:
        """波形图要导出的时间段（秒）；整段时返回 ``None`` 交给自动范围。"""
        if self.content() != "wave_image":
            return None
        lo = float(self.spin_t0.value())
        hi = float(self.spin_t1.value())
        if lo > hi:
            lo, hi = hi, lo
        full = self._time_max()
        if lo <= 1e-9 and hi >= full - 1e-9:
            return None
        if hi - lo <= 1e-9:
            return None
        return (lo, hi)

    def _set_time_all(self) -> None:
        for sp, val in ((self.spin_t0, 0.0), (self.spin_t1, self._time_max())):
            sp.blockSignals(True)
            sp.setValue(val)
            sp.blockSignals(False)
        self._refresh_texts()

    def figure_options(self) -> ExportFigureOptions:
        """当前「出图设置」的参数快照。"""
        auto = self._auto_axis_text()
        x_text = self.edit_xlabel.text()
        y_text = self.edit_ylabel.text()
        return ExportFigureOptions(
            width_mm=float(self.spin_w_mm.value()),
            height_mm=float(self.spin_h_mm.value()),
            dpi=int(self.spin_dpi.value()),
            font_family=self.combo_font.currentData() or "Arial",
            font_pt=float(self.spin_font_pt.value()),
            line_width_pt=float(self.spin_line_pt.value()),
            cmap=None if self.combo_cmap.currentIndex() == 0 else self.combo_cmap.cmap(),
            colorbar=bool(self.chk_colorbar.isChecked()),
            colorbar_pos=self.combo_cbar_pos.currentData() or "right",
            colorbar_label=bool(self.chk_cbar_label.isChecked()),
            legend=bool(self.chk_legend.isChecked()),
            legend_anchor=self.legend_anchor(),
            ticks_inside=bool(self.combo_ticks.currentData()),
            x_tick_major=float(self.spin_xtick.value()),
            y_tick_major=float(self.spin_ytick.value()),
            x_edge_ticks=bool(self.chk_xedge.isChecked()),
            y_edge_ticks=bool(self.chk_yedge.isChecked()),
            **self._coordinates(),
            x_numbers_side=self.combo_xnums.currentData() or "bottom",
            y_numbers_side=self.combo_ynums.currentData() or "left",
            xlabel_side=self.combo_xlabel_side.currentData() or "bottom",
            ylabel_side=self.combo_ylabel_side.currentData() or "left",
            # 没改过的轴标题不写死：这样导出全部对比数据时，
            # 每份数据仍能按自己的剖面方向生成对应的自动标题。
            xlabel_override=None if x_text == auto[0] else x_text,
            ylabel_override=None if y_text == auto[1] else y_text,
            transparent=bool(self.chk_transparent.isChecked()),
            title=self.title_edit.text().strip(),
            language=self.combo_lang.currentData() or "zh",
        )

    def overlay_enabled(self):
        return self.combo_overlay.currentData() == "all"

    def legend_name(self, k):
        field = self.line_style_editor.names[k]
        return field.text().strip() or field.placeholderText()

    def legend_anchor(self):
        pos = self.legend_pos.currentData()
        if pos == "custom":
            return self.legend_x.value()/100, self.legend_y.value()/100
        return (1. if "right" in pos else 0., 1. if "bottom" in pos else 0.)

    def _line_scope_changed(self, *_):
        if self.content() not in ("wave_image", "wiggle_image"):
            return
        slots = (self.studio.slots if self.content() == "wiggle_image" and self.studio.render
                 else tuple(range(self.entry_count())))
        if self.sheet.active():
            slots = self.sheet.eligible
        elif not self.overlay_enabled() and slots:
            slots = [self._active if self._active in slots else slots[0]]
        for i, (widget, *_) in enumerate(self.line_style_editor._rows):
            widget.setVisible(i in slots)
        multiple = (self.content() in ("wiggle_image", "wave_image")
                    and len(slots) > 1 and not self.sheet.active())
        self.legend_row.setVisible(multiple)
        named = multiple and self.chk_legend.isChecked()
        self.btn_lines.setText("图例名称与线型" if named else "波形线型")
        for field in self.line_style_editor.names:
            field.setVisible(named)
        self.legend_custom.setVisible(not self.legend_row.isHidden() and self.chk_legend.isChecked()
                                      and self.legend_pos.currentData() == "custom")
        self.legend_pos.setVisible(named)
        self._refresh_texts()
        self.studio.schedule()

    def _scope_all(self) -> bool:
        # 只用"条目数"判断而不是 isVisible()：弹出前（或离屏测试时）面板还没显示，
        # isVisible() 一律为 False，会把"全部对比数据"误判成"当前数据"。
        return (not self.sheet.active() and self.content() in ("slices", "slice_image")
                and len(self._entries) > 1
                and self.combo_scope.currentData() == "all")

    def _current_index(self, axis: str) -> int:
        return int(self._entries[self._active]["pos"].get(axis, 0))

    # ---------------------------------------------------------------- 状态同步
    def _sync_coords_enabled(self):
        mode = self.geometry_mode()
        self.coords_body.setVisible(mode in ("rolling", "fixed"))
        self.spin_dt_us.setVisible(mode != "original")
        self.file_dt.setVisible(mode == "original")
        self.dt_title.setText("原始采样间隔" if mode == "original" else "采样间隔（必填）")
        if mode == "original":
            interval = self._vol.meta["header_scales"][0]
            self.file_dt.setText(f"{interval*1e6:g} µs" if interval else "未记录，保留原值")
            text = "沿用文件中的采样间隔、起始时间、炮检坐标和偏移距。缺道保持缺失。"
            if self.fmt() == "su" and interval and self._vol.meta.get("blank_intervals"):
                text += "SU 无卷头，将为间隔为空的道补写文件采样间隔。"
            if self._vol.meta.get("dt_conflict"):
                text = "原文件的采样间隔有冲突，请核对后统一时间采样。"
            if calibration.conflicts(self._vol):
                text += "工作区手动修改的间距不会写入原始道头。"
            if self._vol.meta.get("feet") and self.fmt() == "su":
                text = "SU 无法保存英尺单位。请改选 SEG-Y 或确认按米重新生成坐标。"
        else:
            text = "重建道头，时间从 0 开始。"
            if mode == "none":
                text += "不写入坐标和偏移距。"
            elif mode == "rolling":
                text += "检波排列随炮点平移，每炮取 R0 为零偏移距道。"
            else:
                text += "各炮共用同一排检波点。"
                if self.dx() and self._vol.ns > 1:
                    r = self.ds() / self.dx()
                    match = f"R{round(r)}" if abs(r-round(r)) < 1e-7 and r < self._vol.nr else "无重合道"
                    text += f"零偏移距示例　S0 → R0，S1 → {match}。"
        count = self._vol.ns * self._vol.nr
        if mode == "original":
            count -= self._vol.meta.get("missing", 0)
        self.need_label.setText(f"每道 {self._vol.nt} 个采样、共 {count} 道")
        self.geometry_hint.setText(text)
        if self.fmt() in exporter.SEISMIC_KEYS:
            self.receipt.update_plan(self)

    def _sync_range(self, reset: bool = False) -> None:
        """把片层范围的上下限对到当前方向的片数，并按需摆好初值 / 置灰。"""
        axis = self.slice_axis()
        total = max(1, exporter.slice_count(self._vol.data, axis))
        hi = total - 1
        on = self.chk_current.isChecked()
        if on:
            start = stop = self._current_index(axis)
        elif reset:
            start, stop = 0, hi
        else:
            start, stop = self.spin_start.value(), self.spin_stop.value()
        start = max(0, min(start, hi))
        stop = max(0, min(stop, hi))
        for sp, val in ((self.spin_start, start), (self.spin_stop, stop)):
            sp.blockSignals(True)
            sp.setRange(0, hi)
            sp.setValue(val)
            sp.blockSignals(False)
        # 勾了「只导出当前剖面」时范围由程序决定，这几个控件置灰
        for w in (self.spin_start, self.spin_stop, self.btn_cur):
            w.setEnabled(not on)

    # ---------------------------------------------------------------- 交互
    def _on_content(self, _key: str = "") -> None:
        """切换导出内容：重建格式清单、显隐对应设置块。"""
        content = self.content()
        self._mode = self.sheet.display_mode()
        self.studio.fit_sheet()
        if self._last_task:
            self._formats_by_task[self._last_task] = self.fmt()
            self._scopes[self._last_task] = self.combo_scope.currentIndex()
        task = "figure" if self.is_image() else content
        self._last_task = task
        previous = self._formats_by_task.get(task, self.combo_fmt.currentData())
        with QtCore.QSignalBlocker(self.combo_scope):
            self.combo_scope.setCurrentIndex(self._scopes.get(task, 0))
        self.combo_fmt.blockSignals(True)
        self.combo_fmt.clear()
        for name, key in self.FORMATS[content]:
            self.combo_fmt.addItem(name, key)
        self.combo_fmt.setCurrentIndex(max(0, self.combo_fmt.findData(previous)))
        self.combo_fmt.blockSignals(False)
        if content == "slices":
            self._sync_range(reset=not self._slices_initialized)
            self._slices_initialized = True
        self.scroll.verticalScrollBar().setValue(0)
        self._on_format()

    def _on_format(self, _index: int | None = None) -> None:
        content = self.content()
        seis = content == "volume" and self.fmt() in exporter.SEISMIC_KEYS
        if self._fitted and self.workspace.direction() == QtWidgets.QBoxLayout.LeftToRight:
            self.scroll.setFixedWidth(356 if self.is_image() else 410)
        self.receipt.setVisible(not self.is_image())
        self._ok.setText(("导出 " if self.is_image() else "转换为 ") +
                         ("SEG-Y" if self.fmt() == "sgy" else self.fmt().upper()))
        self.lab_path.setText("输出目录" if content == "slices" else "保存到")
        self.combo_scope.setItemText(1, "全部数据 · 分别出图" if content == "slice_image" else "全部对比数据")
        self.lab_fmt.setVisible(self.is_image())
        self.combo_fmt.setVisible(self.is_image())
        self.formats.sync(self)
        self.sheet.sync()
        self._sync_bar_controls()
        self.seis_box.setVisible(seis)
        if seis:
            self._sync_coords_enabled()
        self.slices_body.setVisible(content == "slices")
        self.figure_body.setVisible(self.is_image())
        lines = content in ("wiggle_image", "wave_image")
        if not lines:
            self.legend_row.hide()
            self.legend_custom.hide()
        self.btn_lines.setVisible(lines)
        self.line_style_box.setVisible(lines and self.btn_lines.isChecked())
        self.colorbar_box.setVisible(content == "slice_image")
        self.levels.setVisible(content == "slice_image")
        self.auto_frame.setVisible(content == "slice_image")
        self.time_body.setVisible(content == "wave_image")
        self._switch_axes(content)
        self.combo_xaxis.setVisible(content in ("slice_image", "wiggle_image") and self._mode == "shot")
        self.combo_yaxis.setVisible(content == "slice_image" and self._mode in ("shot", "recv"))
        if self.is_image():
            self._sync_axis_labels()
        self._sync_tick_units()
        self.combo_overlay.setVisible(lines)
        self.combo_scope.setVisible(not lines)
        self.scope_row.setVisible(
            (lines or content in ("slices", "slice_image")) and not self.sheet.active() and len(self._entries) > 1)
        self._line_scope_changed()
        self._failed_field = None
        self.error.setText("")
        self._refresh_path()
        self.studio.sync()
        self._refresh_texts()

    def _on_axis(self) -> None:
        self._sync_range(reset=True)
        self._refresh_texts()

    def _on_current_toggled(self, checked: bool = False) -> None:
        # "当前剖面"这个快捷选项本身就是为了对比 —— 有多份数据时自动切到全部数据源，
        # 免得勾了却只导出一份，与勾选框文字说的不一致。
        if checked and len(self._entries) > 1:
            self.combo_scope.setCurrentIndex(1)
        self._sync_range()
        self._refresh_texts()

    def _set_range_current(self) -> None:
        """把范围设为当前剖面所在的那一片。"""
        cur = self._current_index(self.slice_axis())
        for sp in (self.spin_start, self.spin_stop):
            sp.blockSignals(True)
            sp.setValue(cur)
            sp.blockSignals(False)
        self._refresh_texts()

    def _refresh_texts(self) -> None:
        self._refresh_scale_label()
        self._refresh_slice_texts()
        self._sync_tick_defaults()
        if not self.is_image():
            self.receipt.update_plan(self)
        self.scale_label.setVisible(self.is_image())

    def _refresh_path(self) -> None:
        """Keep the typed filename while switching between files and slice folders."""
        folder = self.content() == "slices"
        cur = self.path()
        p = Path(cur) if cur else Path(self._dir)
        if cur and not self._folder_mode and p.name:
            self._export_stem = p.stem if p.suffix.lower() in self.SUFFIX.values() else p.name
            p = p.parent
        self._folder_mode = folder
        if not folder:
            p = p / (self._export_stem + self.SUFFIX[self.fmt()])
        self.path_edit.setText(str(p))

    def _sync_source_heading(self):
        """The analysis dialog may be on another source than the main window."""
        indices = [self._active]
        if self.content() == "slice_image":
            if self.sheet.active():
                indices = list(dict.fromkeys(k for i in range(len(self.sheet.cells()))
                                              for k in self.sheet.operands(i) if k is not None))
            elif self.sheet.single and not self._scope_all():
                indices = [self.sheet.single[0]]
        if not indices:
            return
        text = (self._entries[indices[0]]["display_name"] if len(indices) == 1
                else "拼图 · 数据 " + "、".join(str(k+1) for k in indices))
        self.source_heading.setText(text)
        self.source_heading.setToolTip("\n".join(
            f'{k+1} · {self._entries[k]["hint"] or self._entries[k]["display_name"]}' for k in indices))

    def _refresh_scale_label(self) -> None:
        """规模说明：只报数据的形状、片数与文件数。"""
        self._sync_source_heading()
        content = self.content()
        if content == "slices":
            axis = self.slice_axis()
            total = exporter.slice_count(self._vol.data, axis)
            rows, cols = exporter.slice_shape(self._vol.data, axis)
            n = self.entry_count() if self._scope_all() else 1
            if n > 1:
                a, b = self.slice_range()
                count = 1 if self.current_only() else abs(b - a) + 1
                scope = "各自当前片层" if self.current_only() else f"每份 {count} 片"
                self.scale_label.setText(
                    f"{n} 份数据    ·    {scope}    ·    {n * count} 个 {self.fmt().upper()} 文件")
            elif self.chk_current.isChecked():
                self.scale_label.setText(
                    f"沿「{exporter.SLICE_LABEL_OF.get(axis, axis)}」各数据源当前第 "
                    f"{self._current_index(axis)} 片（共 {total} 片），"
                    f"每片 {rows} × {cols}，共 {n} 个文件")
            else:
                a, b = self.slice_range()
                self.scale_label.setText(
                    exporter.describe_slices(self._vol.data, axis, self.fmt(), a, b))
        elif self.is_image():
            slots = self.studio.slots if self.studio.render else tuple(range(self.entry_count()))
            count = len(slots) if self._scope_all() else 1
            if self.sheet.active():
                rows, cols = self.sheet.shape()
                detail = f"{rows} × {cols} 拼图"
            elif content == "wave_image":
                span = self.time_range() or (0, self._time_max())
                unit = "s" if self.timed_traces else "点"
                detail = f"{self.entry_count() if self.overlay_enabled() else 1} 条波形    ·    {span[0]:g} – {span[1]:g} {unit}"
            elif content == "wiggle_image":
                detail = f"{len(slots)} 幅剖面叠加" if self.overlay_enabled() and len(slots) > 1 else "单幅波形剖面"
            elif self._scope_all():
                detail = "分别出图"
            elif self.sheet.single:
                k, mode, index, _ = self.sheet.single
                detail = f"数据 {k+1} · {SLICE_LABELS[mode]} {index}"
            else:
                detail = f"{SLICE_LABELS[self._mode]} {self._current_index(self._mode)}"
            suffix = self.fmt().upper()
            self._ok.setText(f"导出 {count} 张 {suffix}" if count > 1 else f"导出 {suffix}")
            self.lab_path.setText("命名基准" if count > 1 else "保存到")
            output = f"{count} 个 {suffix} 文件"
            self.scale_label.setText(f"{detail}    ·    {output}")
        else:
            self.scale_label.setText(exporter.describe(self._vol.matrix, self.fmt()))

    def _refresh_slice_texts(self) -> None:
        """逐剖面：只显示一两个即将生成的文件名示例。"""
        if self.content() != "slices":
            return
        axis = self.slice_axis()
        suffix = self.SUFFIX[self.fmt()]
        try:
            exporter.check_name(self.name_prefix())
        except exporter.ExportError as exc:
            self.slice_preview.setText(f"⚠ {exc}")
            return
        if self._scope_all() and hasattr(self, "output_paths"):
            try:
                names = [p.name for p in islice(self.output_paths(), 3)]
            except exporter.ExportError as exc:
                self.slice_preview.setText(str(exc))
                return
            self.slice_preview.setText("例：" + "、".join(names[:2]) + ("…" if len(names) > 2 else ""))
            return
        if self.chk_current.isChecked():
            self.slice_preview.setText(
                f"例：{exporter.slice_name(self.name_prefix(), self._current_index(axis), suffix)}")
            return
        a, b = self.slice_range()
        a2, b2 = min(a, b), max(a, b)
        names = [exporter.slice_name(self.name_prefix(), i, suffix)
                 for i in range(a2, min(a2 + 2, b2 + 1))]
        more = "…" if (b2 + 1 - a2) > len(names) else ""
        self.slice_preview.setText(f"例：{'、'.join(names)}{more}")

    @staticmethod
    def _bounded_height(pref: int, avail: int) -> int:
        """对话框高度不超过可用屏幕；低于 200 时仍保留基本可读性。"""
        return max(200, min(int(pref), int(avail)))

    def keyPressEvent(self, ev):
        if ev.key() == QtCore.Qt.Key_Escape and self.studio.expand.isChecked():
            self.studio.expand.setChecked(False)
            ev.accept()
            return
        super().keyPressEvent(ev)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._fitted:
            self._fitted = True
            bounds = self.screen().availableGeometry().adjusted(12, 30, -12, -20)
            stacked = bounds.width() < 1010
            if stacked:
                self.workspace.setDirection(QtWidgets.QBoxLayout.Direction.BottomToTop)
                self.studio.panel.setMinimumHeight(min(280, max(185, bounds.height()//3)))
                self.studio.normal_height = 315
                self.studio.panel.setMaximumHeight(315)
                self.body_lay.insertWidget(self.body_lay.count()-1, self.receipt)
                self.receipt.samples.setMinimumHeight(150)
                self.workspace.setStretch(0, 1)
            else:
                self.scroll.setFixedWidth(356 if self.is_image() else 410)
            center = self.geometry().center()
            self.resize(min(bounds.width(), 1320), min(bounds.height(), 800))
            self.move(max(bounds.left(), min(bounds.right()-self.width(), center.x()-self.width()//2)),
                      max(bounds.top(), min(bounds.bottom()-self.height(), center.y()-self.height()//2)))
        self.studio.schedule()

    def hideEvent(self, ev):
        self.studio.timer.stop()
        if self.studio.assistant is not None:
            self.studio.assistant.key.clear()
        super().hideEvent(ev)

    def _browse(self) -> None:
        if self.content() == "slices":                  # 逐剖面导出选的是文件夹
            folder = QtWidgets.QFileDialog.getExistingDirectory(
                self, "选择导出文件夹", self.path())
            if folder:
                self.path_edit.setText(folder)
            return
        fmt = self.fmt()
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出到", self.path(),
            f"{self.combo_fmt.currentText()} (*{self.SUFFIX[fmt]});;所有文件 (*)")
        if path:
            if not Path(path).suffix:
                path += self.SUFFIX[fmt]
            self.path_edit.setText(path)

    def _clear_validation(self, *_):
        if self._failed_field is not None:
            target = self._failed_field
            sender = self.sender()
            if sender is not None and sender is not target:
                limits = (self.levels.low, self.levels.high, self.levels.mode)
                bounds = (self.spin_start, self.spin_stop)
                if not any(target in group and sender in group for group in (limits, bounds)):
                    return
            self._failed_field = None
            self.error.setText("")

    def _fail(self, message: str, field=None) -> None:
        self.error.setText(message)
        self._failed_field = field if field is not None else self.path_edit
        if self._failed_field.isVisible():
            if self.body.isAncestorOf(self._failed_field):
                self.scroll.ensureWidgetVisible(self._failed_field, 10, 24)
            self._failed_field.setFocus()
            if hasattr(self._failed_field, "selectAll"):
                self._failed_field.selectAll()

    def summary(self) -> str:
        """把「这次导出到底要干什么」汇总成几行，给确认框用。"""
        content, fmt = self.content(), self.fmt()
        kind = dict((k, name) for name, k in self.CONTENT_MODES).get(content, content)
        lines = [f"导出内容：{kind}", f"格式：{self.combo_fmt.currentText()}"]
        scope = "全部对比数据" if self._scope_all() else "当前数据"

        if content in self.IMAGE_MODES:
            opt = self.figure_options()
            lines.append(self.scale_label.text())
            if self.sheet.active():
                for n, (k, s) in enumerate(self.sheet.cells()):
                    lines.append(f"{chr(65+n)}    {self.sheet.fields[n][1].currentText()}    {self.sheet.symbol} = {s}")
                if self.sheet.residual():
                    lines.append("C    B − A（原始振幅）" + ("   独立 P98" if self.sheet.enhanced() else "   共用色限"))
            lines.append(f"{opt.width_mm:g} × {opt.height_mm:g} mm · {opt.dpi} DPI")
            if self._scope_all() and len(self.studio.slots) > 1:
                lines.append(f"保存目录：{Path(self.path()).parent}")
            else:
                lines.append(f"保存到：{self.path()}")
            return "\n".join(lines)

        if content == "slices":
            axis = self.slice_axis()
            lines.append(f"数据源：{scope} · {exporter.SLICE_LABEL_OF.get(axis, axis)}")
            lines.append(self.scale_label.text())
            lines.append(f"文件夹：{self.path()}")
            lines.append(self.slice_preview.text())
            return "\n".join(lines)

        n_shot, n_r, n_t = (int(v) for v in self._vol.shape)
        size = exporter.size_text(self._vol.matrix.nbytes if fmt in exporter.MATRIX_KEYS else self._vol.data.size*4)
        if self._vol.complex_data is not None:
            lines.append("矩阵转换保留实部与虚部。")
        lines.append(f"内容：整卷数据 {n_shot} 炮 × {n_r} 道 × {n_t} 采样（约 {size}）")
        lines.append(f"保存到：{self.path()}")
        if fmt in exporter.SEISMIC_KEYS:
            if self.geometry_mode() != "original":
                lines.append(f"采样间隔：{self.dt_us()} µs")
                if self.with_coords():
                    lines.append(f"道距 {self.dx():g} m、炮距 {self.ds():g} m")
            lines.extend([self.geometry_choice.currentText(), self.geometry_hint.text()])
        return "\n".join(lines)

    def _confirm(self) -> bool:
        """导出前的最后确认：把动作信息摆出来，顺带把「要不要覆盖」一起问掉。

        覆盖原本是单独一个弹窗，两个框连着弹更容易点错，所以并成一次。
        """
        content = self.content()
        body = self.summary()
        try:
            paths = list(self.output_paths()) if hasattr(self, "output_paths") else (
                [] if content == "slices" else [Path(self.path())])
            sources = {Path(s).resolve() for s in getattr(self, "source_paths", [self._source_path]) if s}
            resolved = {p.resolve() for p in paths}
            if resolved & sources or len(resolved) != len(paths):
                self._fail("展开后的文件名与输入数据或其他输出重名，请更改文件名。")
                return False
            existing = [p.name for p in paths if p.exists()]
        except (OSError, RuntimeError, exporter.ExportError) as exc:
            self._fail(str(exc))
            return False
        exists = bool(existing)
        action = "导出" if self.is_image() else "转换"
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(f"确认{action}")
        box.setIcon(QtWidgets.QMessageBox.Warning if exists else QtWidgets.QMessageBox.Question)
        box.setTextFormat(QtCore.Qt.PlainText)
        count = len(paths)
        if exists:
            title = f"将覆盖 {len(existing)} 个已有文件"
            names = "、".join(existing[:3]) + ("…" if len(existing) > 3 else "")
        else:
            title = f"确认{action} {count} 个文件？" if count else f"确认{action}？"
            names = ""
        box.setText(title)
        if count > 1 and self.is_image():
            files = "\n".join(p.name for p in paths)
        elif count > 1:
            files = f"{paths[0].name}  …  {paths[-1].name}"
        else:
            files = paths[0].name if paths else ""
        location = str(paths[0].parent) if paths else self.path()
        info = [names if exists else files, self.scale_label.text(), location]
        if content == "volume" and self.fmt() in exporter.SEISMIC_KEYS:
            info[1:1] = [self.geometry_choice.currentText(), self.geometry_hint.text()]
        box.setInformativeText("\n".join(part for part in info if part))
        box.setDetailedText(body)
        info_label = box.findChild(QtWidgets.QLabel, "qt_msgbox_informativelabel")
        if info_label is not None:
            info_label.setMinimumWidth(380)
        # Qt 自带的详情按钮在展开和收起时会重新写入系统语言。
        details = box.findChild(QtWidgets.QTextEdit)
        for button in box.buttons():
            if details is not None and box.buttonRole(button) == QtWidgets.QMessageBox.ButtonRole.ActionRole:
                button.setText("查看详情")
                button.clicked.connect(lambda checked=False, btn=button: btn.setText(
                    "收起详情" if details.isVisible() else "查看详情"))
        ok = box.addButton("确认覆盖" if exists else action,
                           QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("取消", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        # 默认按钮 = 按回车时触发的那一个。凡是有覆盖风险的情况（目标文件已存在、
        # 或逐剖面导出可能覆盖一整批同名文件），都默认落在「取消」上。
        box.setDefaultButton(cancel if (exists or content == "slices") else ok)
        box.exec()
        return box.clickedButton() is ok

    @staticmethod
    def _is_source_path(path: str, source: str) -> bool:
        """目标路径是否就是当前数据源文件（不允许原地覆盖）。"""
        if not path or not source:
            return False
        try:
            return Path(path).resolve() == Path(source).resolve()
        except OSError:                              # pragma: no cover
            return False

    def _suffix_message(self, path: str) -> str | None:
        """保存后缀与所选格式不一致时返回给用户看的提示。"""
        p = Path(path)
        if not p.suffix:
            return None
        want = self.SUFFIX[self.fmt()]
        if p.suffix.lower() != want:
            return f"保存文件名后缀必须与所选格式一致：{want}（当前 {p.suffix}）。"
        return None

    def _validate(self) -> None:
        content, path = self.content(), self.path()
        if content == "slice_image":
            try:
                self.levels.manual_limits()
            except ValueError as exc:
                edit = self.levels.high if self.levels.low.isHidden() else self.levels.low
                self._fail(str(exc), edit)
                return
        if content == "slices":
            if not path:
                self._fail("请先指定导出文件夹。")
                return
            if not Path(path).is_dir():
                self._fail(f"文件夹不存在：{path}")
                return
            try:
                exporter.check_name(self.name_prefix())
            except exporter.ExportError as exc:
                self._fail(str(exc), self.edit_name)
                return
            if not self.chk_current.isChecked():
                a, b = self.slice_range()
                total = exporter.slice_count(self._vol.data, self.slice_axis())
                if not (0 <= a < total) or not (0 <= b < total):
                    self._fail(f"片层范围超出下标 0 ~ {total - 1}。", self.spin_start)
                    return
                if a > b:
                    self._fail(f"起点 {a} 大于终点 {b}，请调整片层范围。", self.spin_stop)
                    return
            if self._confirm():
                self.accept()
            return
        if not path:
            self._fail("请先指定保存路径。")
            return
        p = Path(path)
        if p.is_dir():
            self._fail("请在目录后填写保存文件名。")
            return
        if not p.parent.is_dir():
            self._fail(f"目录不存在：{p.parent}")
            return
        if not p.suffix:
            # 手动输入了不带后缀的名字：补成与格式一致的后缀（可见地写回输入框）
            p = p.with_suffix(self.SUFFIX[self.fmt()])
            self.path_edit.setText(str(p))
            path = str(p)
        if self._is_source_path(path, self._source_path):
            self._fail("不能覆盖当前数据源文件，请换一个文件名。")
            return
        if content == "volume" and self.fmt() in exporter.SEISMIC_KEYS:
            if self._vol.complex_data is not None:
                self._fail("复数矩阵请使用 NPY、NPZ 或 MAT 保留实部与虚部。")
                return
            if self.geometry_mode() == "original" and self._vol.meta.get("feet") and self.fmt() == "su":
                self._fail(self.geometry_hint.text(), self.geometry_choice)
                return
            if self.geometry_mode() in ("fixed", "rolling") and min(self.dx(), self.ds()) <= 0:
                self._fail("请设置大于零的道距和炮距。", self.spin_dx if not self.dx() else self.spin_ds)
                return
        suffix_msg = self._suffix_message(path)
        if suffix_msg:
            self._fail(suffix_msg)
            return
        if self._confirm():
            self.accept()
