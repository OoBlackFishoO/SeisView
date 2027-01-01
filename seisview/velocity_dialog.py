"""A self-contained CMP workspace. Edits never modify a volume or the analysis selection."""
from __future__ import annotations

import csv
from collections import OrderedDict
from pathlib import Path
import queue
import weakref

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import style, tasks, velocity, velocity_output
from .analysis_dialog import button
from .identity import WaveMark
from .motion import Menu, Reveal, roll
from .section_tools import ImagePanel, OptionDrawer, SectionDialog, label
from .velocity_form import GeometryForm
from .velocity_plots import VelocityPlots
from .widgets import (AnalysisComboBox, ElidedLabel, WheelSafeDoubleSpinBox, WheelSafeSpinBox,
                      analysis_input)

Qt = QtCore.Qt


def create_velocity(host, parent, source):
    if source is None:
        return VelocityDialog(host, parent)
    vol, key = source.volume, source.key
    if not hasattr(host, "_velocity_drafts"):
        host._velocity_drafts = OrderedDict()
    drafts = host._velocity_drafts
    previous = drafts.get(key)
    draft = previous[1] if previous and previous[0]() is vol else None
    dialog = VelocityDialog(host, parent, source.data, source.name, source.scales[1], draft)
    if draft is None and vol.meta.get("header_version"):
        ds = next((item for item in host.datasets if item.vol is vol), None)
        if ds is not None and ds.path:
            dialog.suggest_headers(ds.path, vol.meta["header_version"], source.position,
                                   across=source.mode == "recv")

    def released():
        if dialog.geometry_spec is not None:
            # Reuse a confirmed setup only on the same slice and sampling grid.
            drafts[key] = weakref.ref(vol), dialog.draft()
            drafts.move_to_end(key)
            while len(drafts) > 8:
                drafts.popitem(last=False)

    dialog.finished.connect(released)
    return dialog


def _integer(title, minimum, maximum, value, width=65):
    box = analysis_input(WheelSafeSpinBox())
    box.setAccessibleName(title)
    box.setToolTip(title)
    box.setRange(minimum, maximum)
    box.setValue(value)
    box.setFixedWidth(width)
    return box


def _number(title):
    box = analysis_input(WheelSafeDoubleSpinBox())
    box.setAccessibleName(title)
    box.setDecimals(3)
    box.setFixedWidth(100)
    return box


class _ControlRow(QtWidgets.QWidget):
    """A clipping viewport. Preserve the full button sizes during a transition."""
    def __init__(self, card, layout):
        super().__init__()
        self.card = card
        self.progress = 0.
        self.setFixedHeight(0)
        card.setParent(self)
        layout.addWidget(self)

    def reveal(self, progress):
        self.progress = progress
        if self.card.parentWidget() is not self:
            self.setFixedHeight(0)
            return
        h = self.card.sizeHint().height()
        self.setFixedHeight(round(progress * (h + self.gap)))
        self.card.setGeometry(0, self.gap, self.width(), h)
        self.card.setVisible(progress > 0)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, progress < 1.)

    gap = 8

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reveal(self.progress)


class VelocityDialog(SectionDialog):
    def __init__(self, host, parent, data=None, name="", dt=None, draft=None):
        super().__init__(parent)
        self.setObjectName("AnalysisWindow")
        self.setWindowTitle("速度谱与动校正 · SeisView")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.host = host
        self.folder = Path(host._dir_hint())
        self.sample = data is None
        if self.sample:
            data, geom = velocity.example()
            name = "合成 CMP    ·    3 层已知反射"
            dt = geom.dt
            draft = geom, 0, data.shape[1]-1, velocity.Scan(), velocity.EXAMPLE_PICKS
        self.name = name
        self.original = data
        self.data = self.geometry_spec = self.spectrum = self.corrected = None
        self.generation = 0
        self._closed = False
        self.first = 0
        self.last = data.shape[1]-1
        self.picks = ()
        self.trial = self.trial_result = None
        self.edit_timer = QtCore.QTimer(self, interval=90, singleShot=True)
        self.edit_timer.timeout.connect(self._preview_edits)
        self.offer_trial = not self.sample
        self.history, self.future = [], []
        self.scan_worker = tasks.LatestTask(self)
        self.nmo_worker = tasks.LatestTask(self)
        self.timer = QtCore.QTimer(self, interval=120, singleShot=True)
        self.timer.timeout.connect(self._scan)
        self._reports = None
        self._progress_tick = QtCore.QTimer(self)
        self._progress_tick.timeout.connect(self._show_progress)
        self._build(dt)
        bounds = parent.screen().availableGeometry()
        self.resize(min(1260, bounds.width()-40), min(800, bounds.height()-48))
        if draft:
            geom, first, last, spec, self.picks = draft
            self.form.fill(geom, first, last)
            for box, value in zip(self.fields, (spec.minimum, spec.maximum, spec.step,
                                                spec.window_ms, spec.stretch_pct)):
                with QtCore.QSignalBlocker(box):
                    box.setValue(int(value))
            self._accept_geometry(geom, first, last)
        else:
            self.edit_geometry()

    def suggest_headers(self, path, version, position, *, across=False):
        from functools import partial
        from .velocity_source import gather_headers
        f = self.form
        f.start.clear()
        f.zero.clear()
        f.message.setText("正在读取道头中的全偏移距…")
        self.header_worker = tasks.LatestTask(self)
        for widget in (f.zero, f.step, f.start, f.dt):
            widget.textEdited.connect(self._cancel_headers)
        f.custom.textChanged.connect(self._cancel_headers)
        f.mode.idClicked.connect(self._cancel_headers)
        self.header_worker.submit(partial(gather_headers, path, version, position, self.original.shape,
                                          across=across, details=True), self._headers_ready)

    def _cancel_headers(self, *_):
        if getattr(self, "header_worker", None) is not None:
            self.header_worker.cancel()
            self.header_worker = None
            self.form.message.clear()

    def _headers_ready(self, result):
        self.header_worker = None
        f = self.form
        if isinstance(result, Exception):
            f.details.setChecked(True)
            f.message.setText(str(result) if isinstance(result,ValueError) else "无法读取完整道头，请手动核对参数。")
            return
        delay, offsets, feet, coordinates, across, conflict = result
        if delay is None:
            f.start.clear()
            f.details.setChecked(True)
        else:
            f.start.setText(f"{delay:g}")
        if offsets is None:
            f.message.setText("缺少完整、可区分的偏移距，请填写或粘贴。")
        else:
            f.fill_offsets(offsets, 0, len(offsets)-1)
            unit = "已从英尺换算为米" if feet else "请核对单位为米"
            f.message.setText(f"已读取道头全偏移距，{unit}。请确认各道属于同一 CMP。")
        if across and offsets is not None:
            f.message.setText("各道的 CMP 编号和中点一致。已按当前道序读取，请核对后试算。")
        if coordinates is not None:
            self.distance_options = offsets, coordinates
            f.offset_choice.setVisible(True)
            f.offset_choice.clicked.connect(self._switch_offsets)
            self._offer_offsets(True)
        if delay is None:
            f.message.setText("各道起始时间不一致或为负，请先核对时间基准。")
        if conflict:
            f.dt.clear()
            f.details.setChecked(True)
            f.message.setText("文件采样间隔有冲突，请核实并填写。若各道采样不同请先重采样。")

    def _offer_offsets(self, use_coordinates):
        values = self.distance_options[int(use_coordinates)]
        self._next_coordinates = use_coordinates
        title = "坐标距离" if use_coordinates else "道头偏移距"
        self.form.offset_choice.setText(f"改用{title}    {values[0]:g} 至 {values[-1]:g} m")
        self.form.offset_choice.setToolTip("水平坐标距离取炮检点平面距离，沿用偏移距正负号。"
                                           "道头偏移距按整单位记录，可能已取整。")

    def _switch_offsets(self):
        use_coords = self._next_coordinates
        values = self.distance_options[int(use_coords)]
        self.form.fill_offsets(values, 0, len(values)-1)
        self.form.message.setText("已用炮检水平距离，请核对坐标与单位。" if use_coords else "已用道头偏移距，请核对单位。")
        if self.distance_options[int(not use_coords)] is None:
            self.form.offset_choice.hide()
        else:
            self._offer_offsets(not use_coords)

    def _build(self, dt):
        from .tool_guide import GuideButton
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(9)
        head = QtWidgets.QHBoxLayout()
        if not self.embedded:
            head.addWidget(WaveMark())
            head.addWidget(label("速度谱与动校正", "Title"))
            head.addSpacing(8)
        self.source_label = ElidedLabel(self.name, tip_if_elided=True)
        self.source_label.setTextFormat(Qt.PlainText)
        self.source_label.setObjectName("Hint")
        head.addWidget(self.source_label, 1)
        self.edit = button("道集参数")
        self.edit.clicked.connect(self.edit_geometry)
        head.addWidget(self.edit)
        self.adjust = button("调整速度", "Toggle")
        self.adjust.setCheckable(True)
        self.adjust.toggled.connect(self._layout_mode)
        head.addWidget(self.adjust)
        self.advanced = button("扫描参数", "Toggle")
        self.advanced.setCheckable(True)
        self.advanced.setToolTip("展开或收起速度范围、步长、时窗与切除阈值")
        head.addWidget(self.advanced)
        self.reset = button("复位视图")
        self.reset.clicked.connect(lambda: self.plots.reset())
        head.addWidget(self.reset)
        self.help_button = GuideButton(self, "velocity")
        head.addWidget(self.help_button)
        outer.addLayout(head)
        self.pages = QtWidgets.QStackedWidget()
        outer.addWidget(self.pages, 1)
        self.setup = QtWidgets.QWidget()
        input_row = QtWidgets.QHBoxLayout(self.setup)
        input_row.setContentsMargins(0, 0, 0, 0)
        input_row.setSpacing(8)
        self.preview = ImagePanel("原始道集", "道号", "采样点", "seismic")
        input_row.addWidget(self.preview.card, 11)
        self.form = GeometryForm(self.original.shape, dt)
        input_row.addWidget(self.form, 10)
        self.form.submitted.connect(self._accept_geometry)
        self.form.cancel.clicked.connect(self._back)
        self.form.demo.clicked.connect(self._demo)
        self.pages.addWidget(self.setup)
        self._preview_ready = False
        self.work = QtWidgets.QWidget()
        self.pages.addWidget(self.work)
        layout = self.work_layout = QtWidgets.QVBoxLayout(self.work)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        controls = self.controls = QtWidgets.QFrame()
        controls.setObjectName("Panel")
        bar = QtWidgets.QHBoxLayout(controls)
        bar.setContentsMargins(10, 7, 10, 7)
        bar.setSpacing(6)
        self.fields = (_integer("速度下限 (m/s)", 1, 100000, 1000),
                       _integer("速度上限 (m/s)", 1, 100000, 4000),
                       _integer("扫描步长 (m/s)", 1, 50000, 25, 57),
                       _integer("相似系数时窗 (ms)", 0, 5000, 24, 53),
                       _integer("时差切除阈值 (%)", 1, 1000, 40, 53))
        self.fields[3].setToolTip("按采样间隔换算为居中奇数窗。填 0 只使用当前采样。")
        self.fields[4].setToolTip("若 (t − t₀) / t₀ 超过此百分比，速度谱和校正道集均排除此采样。")
        for i, (text, box) in enumerate(zip(("速度 (m/s)", "至", "步长", "时窗 (ms)", "时差切除 (%)"), self.fields)):
            if i >= 2:
                bar.addSpacing(9)
            bar.addWidget(label(text))
            bar.addWidget(box)
            box.valueChanged.connect(self.request_scan)
        self.geometry_label = ElidedLabel(tip_if_elided=True)
        self.geometry_label.setObjectName("Hint")
        self.geometry_label.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
        bar.addWidget(self.geometry_label, 1)
        self.drawer = OptionDrawer(layout, self.advanced, controls)
        self.body = QtWidgets.QStackedWidget()
        self.notice = label("", "SourceName")
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setWordWrap(True)
        self.body.addWidget(self.notice)
        self.plots = VelocityPlots()
        self.body.addWidget(self.plots)
        self.plots.stack_button.toggled.connect(self._view_changed)
        self.plots.picked.connect(self._pick_on_spectrum)
        self.plots.removed.connect(self.remove_pick)
        self.plots.reading.connect(self._read)
        self.drawer.stack.addWidget(self.body, 1)
        self._build_picking(layout)
        self.trial_bar = QtWidgets.QFrame()
        self.trial_bar.setObjectName("Panel")
        trial_row = self.trial_row = QtWidgets.QHBoxLayout(self.trial_bar)
        trial_row.setContentsMargins(10, 5, 9, 5)
        self.trial_label = ElidedLabel(tip_if_elided=True)
        self.trial_label.setObjectName("ResultValue")
        trial_row.addWidget(self.trial_label, 1)
        self.discard = button("取消试算")
        self.discard.clicked.connect(self._discard_trial)
        self.accept_trial = button("确认拾取", "Primary")
        self.accept_trial.clicked.connect(self._accept_trial)
        trial_row.addWidget(self.discard)
        trial_row.addWidget(self.accept_trial)
        self.trial_space = _ControlRow(self.trial_bar, self.drawer.stack)
        self.split_motion = self._transition(style.MOTION["reveal"], self._resize_split)
        self.trial_motion = self._transition(150, self.trial_space.reveal)
        self.trial_space.reveal(0.)
        self._layout_mode(False)
        footer = self.footer = QtWidgets.QHBoxLayout()
        self.status = ElidedLabel(tip_if_elided=True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setObjectName("Hint")
        footer.addWidget(self.status, 1)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setAccessibleName("速度扫描进度")
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(112, 7)
        self.progress.hide()
        footer.addWidget(self.progress)
        self.scan_action = button("停止扫描")
        self.scan_action.setToolTip("保留道集参数和已拾取的时间、速度。")
        self.scan_action.clicked.connect(self._stop_or_retry)
        self.scan_action.hide()
        footer.addWidget(self.scan_action)
        self.load = button("导入拾取")
        self.load.clicked.connect(self.import_picks)
        footer.addWidget(self.load)
        self.export_button = button("导出结果", "Primary")
        menu = Menu(self.export_button)
        self.actions = {}
        for text, ext in (("速度谱与校正数据  ·  NPZ", "npz"), ("速度拾取点  ·  CSV", "csv"),
                          ("高清三联图  ·  PNG", "png")):
            action = menu.addAction(text)
            action.triggered.connect(lambda checked=False, e=ext: velocity_output.save(self, e))
            self.actions[ext] = action
        self.export_button.setMenu(menu)
        footer.addWidget(self.export_button)
        layout.addLayout(footer)

    def restyle(self):
        super().restyle()
        self.plots.restyle_stack()

    def _build_picking(self, layout):
        card = self.pick_card = QtWidgets.QFrame()
        card.setObjectName("Panel")
        card.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        bar = self.pick_bar = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.LeftToRight, card)
        bar.setContentsMargins(9, 7, 9, 7)
        bar.setSpacing(6)
        self.entry_row = QtWidgets.QHBoxLayout()
        self.history_row = QtWidgets.QHBoxLayout()
        for row in (self.entry_row, self.history_row):
            row.setSpacing(6)
            bar.addLayout(row)
        self.choose = AnalysisComboBox()
        self.choose.setAccessibleName("已拾取的时间和速度")
        self.choose.setFixedWidth(139)
        self.choose.setMinimumContentsLength(12)
        self.choose.currentIndexChanged.connect(self.select_pick)
        self.time = _number("零偏移时间 (ms)")
        self.speed = _number("拾取速度 (m/s)")
        self.speed.setSingleStep(10.)
        self.commit = button("添加 / 更新")
        self.commit.setToolTip("时间与已有点相同时更新速度。新时间会增加一个拾取点。")
        self.commit.clicked.connect(lambda: self.add_pick(self.time.value()/1000, self.speed.value()))
        self.delete = button("删除")
        self.delete.clicked.connect(lambda: self.remove_pick(self.choose.currentIndex()))
        self.undo = button("撤销")
        self.undo.setShortcut("Ctrl+Z")
        self.undo.setToolTip("撤销拾取  ·  Ctrl+Z")
        self.undo.clicked.connect(lambda: self._travel(self.history, self.future))
        self.redo = button("重做")
        self.redo.setShortcut("Ctrl+Y")
        self.redo.setToolTip("重做拾取  ·  Ctrl+Y")
        self.redo.clicked.connect(lambda: self._travel(self.future, self.history))
        self.clear = button("清空")
        self.clear.clicked.connect(lambda: self._replace(()))
        self.editors = QtWidgets.QWidget()
        values = QtWidgets.QHBoxLayout(self.editors)
        values.setContentsMargins(0, 0, 0, 0)
        values.setSpacing(6)
        for w in (label("t₀ (ms)"), self.time, label("速度 (m/s)"), self.speed):
            values.addWidget(w)
        for box in (self.time, self.speed):
            box.setKeyboardTracking(False)
            box.lineEdit().textEdited.connect(self._trial_changed)
            box.valueChanged.connect(self._trial_changed)
            box.editingFinished.connect(self._trial_changed)
        for w in (self.choose, self.editors, self.commit, self.delete):
            self.entry_row.addWidget(w)
        self.history_row.addStretch()
        self.restore = button("恢复示例点")
        self.restore.setVisible(self.sample)
        self.restore.clicked.connect(lambda: self._replace(velocity.EXAMPLE_PICKS))
        for w in (self.undo, self.redo, self.clear, self.restore):
            self.history_row.addWidget(w)
        self.pick_space = _ControlRow(card, self.drawer.stack)

    def _transition(self, duration, update):
        anim = QtCore.QVariantAnimation(self)
        anim.setStartValue(0.)
        anim.setEndValue(1.)
        anim.setDuration(duration)
        anim.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        anim.valueChanged.connect(update)
        return anim

    def _resize_split(self, t):
        self.plots.set_split(t)
        self.pick_space.reveal(0. if self.trial is not None else t)

    def _place_editors(self):
        trial = self.trial is not None
        target = self.trial_bar if trial else self.pick_card
        if self.editors.parentWidget() is not target:
            if trial:
                self.trial_row.insertWidget(1, self.editors)
            else:
                self.entry_row.insertWidget(1, self.editors)
        self.editors.setVisible(not trial or self.adjust.isChecked())
        self.pick_space.reveal(0. if trial else self.plots.split_progress)
        if trial:
            time, speed = self.trial
            self.trial_label.setText("恒速试算" if self.adjust.isChecked() else
                                     f"恒速试算    {speed:g} m/s    ·    {time*1000:g} ms    ·    尚未拾取")
            self.trial_space.reveal(self.trial_space.progress)

    def _layout_mode(self, editing):
        self._place_editors()
        roll(self.split_motion, editing, instant=not self.plots.isVisible())
        if self.split_motion.state() != QtCore.QAbstractAnimation.Running:
            self._resize_split(float(editing))
        self.adjust.setText("收起速度谱" if editing else "调整速度")
        if hasattr(self, "load"):
            self.load.setVisible(editing)
            self._read("")

    def _demo(self):
        demo = VelocityDialog(self.host, self)
        demo.setAttribute(Qt.WA_DeleteOnClose)
        demo.open()

    def _show_input(self):
        if self._preview_ready:
            return
        self._preview_ready = True
        nt, nx = self.original.shape
        view = self.preview
        view.grid(range(nx), range(nt))
        image = self.original[::max(1, (nt+1199)//1200), ::max(1, (nx+1199)//1200)]
        finite = np.abs(image[np.isfinite(image)].astype(float))
        peak = (float(np.percentile(finite, 99.5)) or float(finite.max())) if finite.size else 0.
        peak = peak or 1.
        view.display(image, (-peak, peak))
        view.note.setText(f"{nx} 道    ·    每道 {nt} 个采样点    ·    原始振幅")
        self.form.dt.textChanged.connect(self._scale_preview)
        self.form.start.textChanged.connect(self._scale_preview)
        self._scale_preview()

    def _scale_preview(self, *_):
        try:
            dt, first = float(self.form.dt.text()), float(self.form.start.text())
            if not .001 <= dt <= 1000 or not 0 <= first <= 1.e7:
                raise ValueError
            axis = "时间 (ms)"
        except ValueError:
            dt, first, axis = 1., 0., "采样点"
        view = self.preview
        nt, nx = self.original.shape
        view.axes("道号", axis)
        view.bind_grid("preview", (0, nx-1), (first, first+(nt-1)*dt), 1., dt)
        view.rectangle = QtCore.QRectF(-.5, first-dt/2, nx, nt*dt)
        view.missing.setRect(view.rectangle)
        view.image.setRect(view.rectangle)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Allow a second row when fallback fonts or a short display leave no
        # room. Do not let the single-row minimum lock the window open.
        if hasattr(self, "pick_bar"):
            compact = event.size().height() < 405
            if compact != getattr(self, "_compact", False):
                self._compact = compact
                for panel in self.plots.views:
                    panel.fit_short_screen(compact)
                for plot in (self.plots.nmo, self.plots.spectrum, self.plots.stack_plot):
                    plot.setLabel("left", "t₀ (ms)" if compact else "零偏移时间 (ms)", color=style.TEXT_DIM)
                if compact:
                    self.trial_bar.setParent(self.work)
                    self.footer.insertWidget(0, self.trial_bar, 3)
                    self.trial_bar.setVisible(self.trial is not None)
                else:
                    self.footer.removeWidget(self.trial_bar)
                    self.trial_bar.setParent(self.trial_space)
                self._trial_visible(self.trial is not None, instant=True)
            short = event.size().height() < 540
            if short != getattr(self, "_short", False):
                self._short = short
                if not self.embedded:
                    self.layout().setContentsMargins(*((10, 5, 10, 5) if short else (14, 12, 14, 12)))
                self.layout().setSpacing(4 if short else 9)
                self.work_layout.setSpacing(4 if short else 8)
                self.choose.setFixedWidth(125 if short else 139)
                self.speed.setFixedWidth(86 if short else 100)
                self.time.setFixedWidth(90 if short else 100)
            margins = self.pick_bar.contentsMargins() + self.layout().contentsMargins()
            need = (self.entry_row.minimumSize().width() + self.history_row.minimumSize().width()
                    + margins.left() + margins.right() + self.pick_bar.spacing())
            box = QtWidgets.QBoxLayout
            self.pick_bar.setDirection(box.TopToBottom if event.size().width() < need else box.LeftToRight)
            for area in (self.pick_space, self.trial_space):
                area.gap = 4 if short else 8
                area.reveal(area.progress)

    def _spec(self):
        return velocity.Scan(*(box.value() for box in self.fields))

    def draft(self):
        return self.geometry_spec, self.first, self.last, self._spec(), self.picks

    def edit_geometry(self):
        self.edit.hide()
        self.reset.hide()
        self.adjust.hide()
        self.advanced.hide()
        self._show_input()
        self.form.message.setText("修改道集参数将清除当前拾取及撤销记录。可先返回导出 CSV。" if self.picks else "")
        self.form.cancel.setText("返回" if self.geometry_spec or self.embedded else "关闭")
        self.pages.setCurrentWidget(self.setup)
        if not self.form.dt.text():
            self.form.dt.setFocus()
        else:
            self.form.step.setFocus()

    def _back(self):
        if not self.geometry_spec:
            self.reject()
            return
        self.form.fill(self.geometry_spec, self.first, self.last)
        self.pages.setCurrentWidget(self.work)
        self.edit.setVisible(not self.sample)
        self.adjust.show()
        self.advanced.show()
        self.load.setVisible(self.adjust.isChecked())
        self.reset.show()
        self._sync_actions()

    def _accept_geometry(self, geom, lo, hi):
        self._cancel_headers()
        if self.geometry_spec is not None:
            if (self.geometry_spec, self.first, self.last) == (geom, lo, hi):
                self._back()
                return
            self.picks = ()
            self.history.clear()
            self.future.clear()
            self.offer_trial = True
        self.geometry_spec, self.first, self.last = geom, lo, hi
        self.data = self.original[:, lo:hi+1]
        self.geometry_label.setText(f"Δt {1000*geom.dt:g} ms    ·    全偏移距 {min(geom.offsets):g} 至 {max(geom.offsets):g} m")
        self._back()
        self.request_scan(immediate=True)

    def request_scan(self, *_, immediate=False):
        self.generation += 1
        self.scan_worker.cancel()
        self.nmo_worker.cancel()
        self._end_progress()
        self.spectrum = self.corrected = None
        self._clear_trial()
        self.plots.setEnabled(False)
        self.status.setText("正在扫描速度谱…")
        self.notice.setText("正在扫描速度谱…")
        self._sync_actions()
        self.timer.start(0 if immediate else 120)

    def _scan(self):
        geom, data, spec = self.geometry_spec, self.data, self._spec()
        try:
            velocities = spec.velocities()
            if any(not velocities[0] <= v <= velocities[-1] for _, v in self.picks):
                raise ValueError("当前扫描范围未覆盖所有拾取点，请调整速度范围或清空拾取。")
        except ValueError as exc:
            self._scan_ready(exc)
            return
        # Give each request its own queue. Superseded scans cannot update the
        # current count or reach a deleted dialog from the numerical thread.
        reports = self._reports = queue.SimpleQueue()
        self.progress.setRange(0, len(velocities))
        self.progress.setValue(0)
        self._progress_tick.start(360)
        self.scan_worker.submit(lambda check: velocity.scan_gather(data, geom, spec, check, reports.put),
                                self._scan_ready)

    def _show_progress(self):
        if self._reports is None:
            return
        if self.progress.isHidden():
            self._progress_tick.setInterval(80)
            self.progress.show()
            self.scan_action.show()
        done = self.progress.value()
        while True:
            try:
                done = self._reports.get_nowait()
            except queue.Empty:
                break
        self.progress.setValue(done)
        count = self.progress.maximum()
        self.status.setText(f"正在扫描速度谱    {done} / {count} 列    ·    {100*done//count}%")

    def _end_progress(self, stopped=False):
        self._reports = None
        self._progress_tick.stop()
        self.progress.hide()
        self.scan_action.setText("重新扫描" if stopped else "停止扫描")
        self.scan_action.setVisible(stopped)

    def _stop_or_retry(self):
        if self._reports is None:
            self.request_scan(immediate=True)
            return
        self.scan_worker.cancel()
        self._end_progress(stopped=True)
        self.body.setCurrentWidget(self.notice)
        self.notice.setText("速度扫描已停止。已保留道集参数和拾取点。")
        self.status.setText("调整参数后自动重扫，也可以直接点击「重新扫描」。")
        self._sync_actions()

    def _scan_ready(self, result):
        self._end_progress()
        if isinstance(result, Exception):
            self.body.setCurrentWidget(self.notice)
            self.advanced.setChecked(True)
            self.notice.setText(str(result))
            self.status.setText("参数变化后将自动重新扫描。")
            self._sync_actions()
            return
        self.spectrum = result
        self.body.setCurrentWidget(self.plots)
        self.plots.setEnabled(True)
        self.plots.show_scan(self.data, self.geometry_spec, self.first, result)
        self.time.setRange(1000*result.time[0], 1000*result.time[-1])
        self.time.setSingleStep(1000*self.geometry_spec.dt)
        self.speed.setRange(result.velocity[0], result.velocity[-1])
        i, j = np.unravel_index(np.nanargmax(result.semblance), result.semblance.shape)
        self.peak = float(result.time[i]), float(result.velocity[j])
        if not self.picks:
            self.time.setValue(self.peak[0]*1000)
            self.speed.setValue(self.peak[1])
        self._update_picks()
        Reveal.tint(self.plots, style.PANEL, .24, style.MOTION["page"])

    def _pick_on_spectrum(self, time, speed):
        if self.trial is None:
            self.add_pick(time, speed)
        else:
            self._trial_at(time, speed)

    def _trial_visible(self, visible, instant=False):
        compact = getattr(self, "_compact", False)
        if compact:
            self.trial_bar.setVisible(visible)
        roll(self.trial_motion, visible, instant=instant or compact or not self.plots.isVisible())
        if self.trial_motion.state() != QtCore.QAbstractAnimation.Running:
            self.trial_space.reveal(float(visible))

    def _clear_trial(self):
        self.edit_timer.stop()
        self.trial = self.trial_result = None
        self._place_editors()
        self._trial_visible(False, instant=self.adjust.isChecked())
        self.plots.nmo.title_label.setText("动校正")

    def _discard_trial(self):
        self.offer_trial = False
        self._update_picks()
        self.adjust.setChecked(True)

    def _candidate(self):
        # With keyboard tracking off, the value may still be the last committed
        # one while the displayed text already contains a new valid number.
        if not all(box.hasAcceptableInput() for box in (self.time, self.speed)):
            return None
        return (self.time.valueFromText(self.time.cleanText())/1000,
                self.speed.valueFromText(self.speed.cleanText()))

    def _trial_changed(self, *_):
        if self.trial is None or self.spectrum is None:
            return
        if self._edit_matches_trial():
            self.edit_timer.stop()
            self.accept_trial.setEnabled(self.trial_result is not None)
            return
        self.accept_trial.setEnabled(False)
        self.edit_timer.start()

    def _edit_matches_trial(self):
        point = self._candidate()
        return (self.trial is not None and point is not None and
                abs(point[0]-self.trial[0]) <= 5.01e-7 and
                abs(point[1]-self.trial[1]) <= .000501)

    def _preview_edits(self):
        if self.trial is not None and self.spectrum is not None and (point := self._candidate()):
            self._trial_at(*point, from_edit=True)

    def _accept_trial(self):
        if self.trial_result is not None and self._edit_matches_trial():
            self.add_pick(*self.trial)

    def _trial_at(self, time, speed, *, from_edit=False):
        self.generation += 1
        self.nmo_worker.cancel()
        self.edit_timer.stop()
        self.trial, self.trial_result = (time, speed), None
        self.accept_trial.setEnabled(False)
        self._place_editors()
        self._trial_visible(True, instant=self.adjust.isChecked())
        self.plots.nmo.title_label.setText("试算预览")
        if not from_edit:
            with QtCore.QSignalBlocker(self.time), QtCore.QSignalBlocker(self.speed):
                self.time.setValue(time*1000)
                self.speed.setValue(speed)
        self.plots.show_picks((self.trial,), 0)
        self.plots.pending_correction()
        self._read("")
        data, geom, trial, stretch = self.data, self.geometry_spec, (self.trial,), self._spec().stretch_pct
        self.nmo_worker.submit(lambda check: velocity.correct_gather(data, geom, trial, stretch, check),
                               self._nmo_ready)

    def add_pick(self, time, speed):
        if self.spectrum is None:
            return
        s = self.spectrum
        if not (s.time[0]-1.e-9 <= time <= s.time[-1]+1.e-9 and s.velocity[0] <= speed <= s.velocity[-1]):
            self.status.setText("拾取时间或速度超出本次扫描范围。")
            return
        # Ignore round-off when re-entering a time shown in milliseconds.
        points = [(t, v) for t, v in self.picks if abs(t-time) > 5.01e-7]
        points.append((time, speed))
        self._replace(tuple(sorted(points)), time)

    def remove_pick(self, index):
        if 0 <= index < len(self.picks):
            self._replace(self.picks[:index] + self.picks[index+1:])

    def _replace(self, points, selected_time=None):
        if points == self.picks:
            if selected_time is not None:
                self.choose.setCurrentIndex(next(i for i, (t, _) in enumerate(points) if t == selected_time))
            return
        self.offer_trial = False
        self.history.append(self.picks)
        self.history = self.history[-100:]
        self.future.clear()
        self.picks = points
        self._update_picks(selected_time)

    def _travel(self, source, target):
        if source:
            target.append(self.picks)
            self.picks = source.pop()
            self._update_picks()

    def _update_picks(self, selected_time=None):
        # Undo can restore points picked before the scan range was narrowed.
        if self.spectrum is None or any(
                not self.spectrum.velocity[0] <= v <= self.spectrum.velocity[-1] for _, v in self.picks):
            self.request_scan(immediate=True)
            return
        self.generation += 1
        self.nmo_worker.cancel()
        self.corrected = None
        self._clear_trial()
        with QtCore.QSignalBlocker(self.choose):
            current = min(max(0, self.choose.currentIndex()), len(self.picks)-1)
            self.choose.clear()
            if not self.picks:
                self.choose.setPlaceholderText("尚未拾取")
            for i, (t, v) in enumerate(self.picks):
                if t == selected_time:
                    current = i
                self.choose.addItem(f"{i+1}/{len(self.picks)}   {t*1000:g} ms")
                self.choose.setItemData(i, f"{t*1000:g} ms    ·    {v:g} m/s", Qt.ToolTipRole)
            self.choose.setCurrentIndex(current)
        self.select_pick(current)
        self._sync_actions()
        if not self.picks:
            self.plots.show_correction(None)
            if self.offer_trial:
                self._trial_at(*self.peak)
                return
            self.adjust.setChecked(True)
            self._read("")
            return
        self.status.setText("正在更新动校正…")
        self.plots.pending_correction()
        data, geom, picks, stretch = self.data, self.geometry_spec, self.picks, self._spec().stretch_pct
        self.nmo_worker.submit(lambda check: velocity.correct_gather(data, geom, picks, stretch, check),
                               self._nmo_ready)

    def select_pick(self, index):
        if self.spectrum is None:
            return
        if index >= 0:
            t, v = self.picks[index]
            self.time.setValue(t*1000)
            self.speed.setValue(v)
        self.plots.show_picks(self.picks, index)

    def _nmo_ready(self, result):
        if isinstance(result, Exception):
            self.plots.show_correction(None, error=str(result))
            self.status.setText(str(result))
        else:
            if self.trial is None:
                self.corrected = result
            else:
                self.trial_result = result
                self.accept_trial.setEnabled(self._edit_matches_trial() and not self.edit_timer.isActive())
            self.plots.show_correction(result)
            self._read("")
        self._sync_actions()

    def _view_changed(self, stack):
        self.generation += 1
        self.actions["png"].setText(("含叠加道" if stack else "高清")+"三联图  ·  PNG")

    def _read(self, text):
        if self.spectrum is None:
            return
        if not text and self.trial is not None:
            text = ("点选谱峰或编辑时间和速度。确认后加入拾取表。" if self.adjust.isChecked()
                    else "观察反射是否拉平。试算不会写入导出文件，可点「调整速度」换峰。")
        elif not text and self.sample and self.picks == velocity.EXAMPLE_PICKS and not self.adjust.isChecked():
            text = "对照 840 ms 附近的反射，观察校正后是否水平。点「调整速度」查看 3 个示例点。"
        elif not text and not self.adjust.isChecked():
            text = f"已拾取 {len(self.picks)} 个速度点，点「调整速度」查看速度谱。"
        self.status.setText(text or "单击速度谱拾取，Shift + 单击吸附邻近峰值，右击拾取点删除。")

    def _sync_actions(self):
        scanned = self.spectrum is not None
        self.commit.setEnabled(scanned and self.trial is None)
        for w in (self.load, self.time, self.speed, self.reset):
            w.setEnabled(scanned)
        for w in (self.delete, self.choose):
            w.setEnabled(scanned and bool(self.picks))
        self.undo.setEnabled(bool(self.history))
        self.redo.setEnabled(bool(self.future))
        self.clear.setEnabled(bool(self.picks))
        self.restore.setEnabled(scanned and self.picks != velocity.EXAMPLE_PICKS and
                                all(self.spectrum.velocity[0] <= v <= self.spectrum.velocity[-1]
                                    for _, v in velocity.EXAMPLE_PICKS))
        self.export_button.setEnabled(self.result_current())
        self.export_button.setText("导出结果" if self.picks else "导出速度谱")
        self.actions["npz"].setText(("速度谱与校正数据" if self.picks else "速度谱数据")+"  ·  NPZ")
        for ext, action in self.actions.items():
            action.setEnabled(self.result_current() and (ext == "npz" or bool(self.picks)))

    def result_current(self):
        return (not self._closed and self.isEnabled() and self.pages.currentWidget() is self.work and self.spectrum is not None
                and (not self.picks or self.corrected is not None))

    @staticmethod
    def export_name(ext):
        return "速度拾取" if ext == "csv" else "速度分析"

    def snapshot(self):
        if not self.result_current():
            raise ValueError("速度分析尚未完成，请等待最新结果。")
        return velocity_output.Result(self.name, self.first, self.data, self.geometry_spec, self._spec(),
                                      self.spectrum, self.picks, self.corrected, self.plots.stack_button.isChecked())

    def import_picks(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "导入速度拾取", str(self.folder), "CSV (*.csv)")
        if not path or self.spectrum is None:
            return
        try:
            points = velocity_output.read_picks(path, self.spectrum)
        except (OSError, ValueError, csv.Error) as exc:
            QtWidgets.QMessageBox.warning(self, "导入失败", str(exc))
            return
        self._replace(points)
        self.folder = Path(path).parent

    def done(self, result):
        self._closed = True
        self.edit_timer.stop()
        self.split_motion.stop()
        self.trial_motion.stop()
        self._cancel_headers()
        self.timer.stop()
        self._end_progress()
        self.scan_worker.cancel()
        self.nmo_worker.cancel()
        super().done(result)
