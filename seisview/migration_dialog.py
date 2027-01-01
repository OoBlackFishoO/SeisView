"""Interactive constant-velocity imaging. Never assume a shot gather is zero offset."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import migration, section_output, style, tasks
from .analysis_dialog import button, segments
from .identity import WaveMark
from .migration_panel import Focused, MigrationPlots
from .motion import Menu, Reveal
from .section_tools import ExtractedSection, SectionDialog, label
from .volume import compute_clim
from . import render
from .widgets import ElidedLabel, WheelSafeSpinBox, analysis_input

Qt = QtCore.Qt


class InputForm(QtWidgets.QFrame):
    submitted = QtCore.Signal(float, float, int)

    def __init__(self, source):
        super().__init__()
        self.setObjectName("Panel")
        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(26)
        data = source.data
        nt, nx = data.shape
        preview = QtWidgets.QVBoxLayout()
        preview.addWidget(label("待成像剖面", "SectionTitle"))
        sample = data[::max(1, (nt+599)//600), ::max(1, (nx+639)//640)]
        pixels = render.to_rgba(sample, "seismic", compute_clim(sample))
        image = QtGui.QImage(pixels.data, pixels.shape[1], pixels.shape[0],
                             pixels.strides[0], QtGui.QImage.Format_RGBA8888)
        self.preview = QtWidgets.QLabel()
        self.preview.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        self.preview.setPixmap(QtGui.QPixmap.fromImage(image.copy()))
        self.preview.setScaledContents(True)
        self.preview.setAccessibleName("成像输入矩阵预览，横向按道排列，时间向下")
        preview.addWidget(self.preview, 1)
        preview.addWidget(label(f"{nx} 道 × {nt} 采样点    ·    时间向下"))
        outer.addLayout(preview, 1)
        card = QtWidgets.QWidget()
        card.setFixedWidth(432)
        outer.addWidget(card, 0, Qt.AlignVCenter)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(label("确认零偏移距剖面", "Title"))
        if isinstance(source, ExtractedSection):
            guide = label(source.description + "\n输入为逐炮提取的原始道。请核对炮点间距，填写速度后成像。")
        else:
            guide = label("输入为当前切片。请确认它是等间距、从 0 ms 开始的零偏移距或叠后剖面。"
                          "多炮数据请先到「零偏移距剖面」逐炮取道。")
        guide.setWordWrap(True)
        layout.addWidget(guide)
        dx, dt = source.scales
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(12)
        self.dt, self.dx, self.speed = (QtWidgets.QLineEdit() for _ in range(3))
        for col, (title, box, value) in enumerate((
                ("采样间隔 (ms)", self.dt, dt*1000 if dt else None),
                ("成像点间距 (m)", self.dx, dx),
                ("恒定介质速度 (m/s)", self.speed, None))):
            grid.addWidget(label(title), 0, col)
            grid.addWidget(box, 1, col)
            box.setFixedHeight(31)
            box.setAccessibleName(title)
            box.setMaxLength(20)
            box.setPlaceholderText("请填写")
            box.setAlignment(Qt.AlignCenter)
            if value:
                box.setText(f"{value:.12g}")
        layout.addLayout(grid)
        self.message = label("", "SourceName")
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(38)
        layout.addWidget(self.message)
        row = QtWidgets.QHBoxLayout()
        row.addStretch()
        self.cancel = button("关闭")
        self.apply = button("确认并成像", "Primary")
        self.apply.clicked.connect(self._accept)
        row.addWidget(self.cancel)
        row.addWidget(self.apply)
        layout.addLayout(row)
        self.speed.returnPressed.connect(self._accept)

    def _accept(self):
        try:
            dt, dx = float(self.dt.text())/1000., float(self.dx.text())
            speed = int(self.speed.text())
        except ValueError:
            self.message.setText("请填写时间间隔、成像点间距和整数速度，单位依次为 ms、m 和 m/s。")
            return
        try:
            migration.Sampling(dt, dx).validate()
            if not 1 <= speed <= 100000:
                raise ValueError("请输入 1 至 100000 m/s 的恒定介质速度。")
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self.message.clear()
        self.submitted.emit(dt, dx, speed)


class MigrationDialog(SectionDialog):
    def __init__(self, host, parent, source):
        super().__init__(parent)
        self.setObjectName("AnalysisWindow")
        self.setWindowTitle("零偏移距成像 · SeisView")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.host = host
        self.folder = Path(host._dir_hint())
        self.sample = source is None
        self.plan = self.focused = self.sampling = None
        self._closed = False
        self.generation = 0
        self.worker = tasks.LatestTask(self)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=140)
        self.timer.timeout.connect(self._submit)
        if self.sample:
            self.data, self.sampling = migration.example()
            self.name = "合成零偏移距剖面    ·    3 个绕射点与 1 个水平反射"
        else:
            self.data, self.name = source.data, source.name
        self._build(source)
        bounds = parent.screen().availableGeometry()
        self.resize(min(1120, bounds.width()-40), min(740, bounds.height()-50))
        if self.sample:
            self._accept(self.sampling.dt, self.sampling.dx, int(migration.EXAMPLE_VELOCITY))
        else:
            self.edit_geometry()

    def _build(self, source):
        from .tool_guide import GuideButton
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        head = QtWidgets.QHBoxLayout()
        head.addWidget(WaveMark())
        head.addWidget(label("零偏移距成像", "Title"))
        head.addSpacing(8)
        name = ElidedLabel(self.name, tip_if_elided=True)
        name.setTextFormat(Qt.PlainText)
        name.setObjectName("Hint")
        head.addWidget(name, 1)
        self.edit = button("成像参数")
        self.edit.clicked.connect(self.edit_geometry)
        head.addWidget(self.edit)
        self.reset = button("复位视图")
        self.reset.clicked.connect(lambda: self.plots.reset())
        head.addWidget(self.reset)
        self.help_button = GuideButton(self, "migration")
        head.addWidget(self.help_button)
        layout.addLayout(head)
        self.pages = QtWidgets.QStackedWidget()
        layout.addWidget(self.pages, 1)
        if source is not None:
            self.form = InputForm(source)
            self.form.submitted.connect(self._accept)
            self.form.cancel.clicked.connect(self._back)
            self.pages.addWidget(self.form)
        self.work = QtWidgets.QWidget()
        self.pages.addWidget(self.work)
        inner = QtWidgets.QVBoxLayout(self.work)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        controls = QtWidgets.QFrame()
        controls.setObjectName("Panel")
        row = QtWidgets.QHBoxLayout(controls)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(6)
        row.addWidget(label("恒速 (m/s)"))
        self.speed = analysis_input(WheelSafeSpinBox())
        self.speed.setAccessibleName("恒定介质速度，米每秒")
        self.speed.setRange(1, 100000)
        self.speed.setSingleStep(50)
        self.speed.setFixedWidth(78)
        self.speed.valueChanged.connect(self.request)
        for text, step in (("−", -1), ("+", 1)):
            if step > 0:
                row.addWidget(self.speed)
            adjust = button(text)
            adjust.setFixedWidth(28)
            adjust.setAutoRepeat(True)
            adjust.setToolTip(("增加" if step > 0 else "降低")+" 50 m/s")
            adjust.clicked.connect(lambda checked=False, n=step: self.speed.stepBy(n))
            row.addWidget(adjust)
        row.addSpacing(8)
        row.addWidget(label("每侧渐消"))
        self.taper = analysis_input(WheelSafeSpinBox())
        self.taper.setRange(0, 25)
        self.taper.setValue(5)
        self.taper.setFixedWidth(61)
        self.taper.setSuffix(" %")
        self.taper.setAccessibleName("左右边缘各自渐消的道数比例")
        self.taper.setToolTip("沿测线两端使用余弦渐消以减轻边界伪影。0% 保留端点。")
        self.taper.valueChanged.connect(self.request)
        row.addWidget(self.taper)
        row.addSpacing(9)
        self.scale = ElidedLabel(tip_if_elided=True)
        self.scale.setObjectName("Hint")
        row.addWidget(self.scale, 1)
        self.units = segments(row, ("时间", "深度"), role="AnalysisOption")
        self.units.button(1).setToolTip("按 z = v × t₀ / 2 显示恒速等效深度")
        inner.addWidget(controls)
        self.body = QtWidgets.QStackedWidget()
        self.notice = label("正在成像…", "SourceName")
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setWordWrap(True)
        self.body.addWidget(self.notice)
        self.plots = MigrationPlots()
        self.body.addWidget(self.plots)
        self.units.idClicked.connect(self.plots.set_depth)
        self.plots.reading.connect(self._read)
        self.plots.changed.connect(self._view_changed)
        inner.addWidget(self.body, 1)
        footer = QtWidgets.QHBoxLayout()
        self.status = ElidedLabel(tip_if_elided=True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setObjectName("Hint")
        footer.addWidget(self.status, 1)
        self.example_point = button("下一定位点")
        self.example_point.setToolTip("依次查看三个已知绕射点，合成介质速度为 2000 m/s。")
        self.example_point.setVisible(self.sample)
        self.example_point.clicked.connect(self._next)
        footer.addWidget(self.example_point)
        self.reference = button("恢复 2000 m/s")
        self.reference.setVisible(self.sample)
        self.reference.clicked.connect(lambda: self.speed.setValue(int(migration.EXAMPLE_VELOCITY)))
        footer.addWidget(self.reference)
        self.export_button = button("导出结果", "Primary")
        menu = Menu(self.export_button)
        for title, ext in (("成像数据  ·  NPZ", "npz"), ("高清对照图  ·  PNG", "png")):
            action = menu.addAction(title)
            action.triggered.connect(lambda checked=False, kind=ext: section_output.save(self, kind))
        self.export_button.setMenu(menu)
        footer.addWidget(self.export_button)
        inner.addLayout(footer)

    def edit_geometry(self):
        self.pages.setCurrentWidget(self.form)
        self.form.cancel.setText("返回" if self.sampling else "关闭")
        self.edit.hide()
        self.reset.hide()
        if self.sampling:
            self.form.dt.setText(f"{self.sampling.dt*1000:.12g}")
            self.form.dx.setText(f"{self.sampling.dx:.12g}")
            self.form.speed.setText(str(self.speed.value()))
        self.form.message.clear()
        for item in (self.form.dt, self.form.dx, self.form.speed):
            if not item.text():
                item.setFocus()
                break

    def _back(self):
        if self.sampling is None:
            self.reject()
            return
        self.pages.setCurrentWidget(self.work)
        self.edit.setVisible(not self.sample)
        self.reset.show()
        self._sync_actions()

    def _accept(self, dt, dx, speed):
        self.sampling = migration.Sampling(dt, dx, self.taper.value())
        self.scale.setText(f"Δt {dt*1000:g} ms    ·    Δx {dx:g} m    ·    {self.data.shape[1]} 道")
        with QtCore.QSignalBlocker(self.speed):
            self.speed.setValue(speed)
        self._back()
        self.request(immediate=True)

    def request(self, *_, immediate=False):
        self.generation += 1
        self.worker.cancel()
        self.focused = None
        self.plots.setEnabled(False)
        self.status.setText("正在计算恒速 Stolt 偏移…")
        self.notice.setText("正在成像…")
        self._sync_actions()
        self.timer.start(0 if immediate else 140)

    def _submit(self):
        sampling = self.sampling = migration.Sampling(self.sampling.dt, self.sampling.dx, self.taper.value())
        if self.plan and self.plan.sampling != sampling:
            self.plan = None
        data, plan, speed = self.data, self.plan, self.speed.value()

        def work(check):
            prepared = plan or migration.prepare(data, sampling, check)
            return prepared, Focused.compute(prepared, speed, check)

        self.worker.submit(work, self._ready)

    def _ready(self, result):
        if isinstance(result, Exception):
            self.notice.setText(str(result))
            self.body.setCurrentWidget(self.notice)
            self.status.setText("请核对输入剖面及成像参数。")
        else:
            self.plan, self.focused = result
            first_frame = self.plots.focused is None
            self.plots.bind(self.name, self.data, self.focused)
            self.body.setCurrentWidget(self.plots)
            self.plots.setEnabled(True)
            if first_frame:
                if self.sample:
                    self._next()
                Reveal.tint(self.plots, style.PANEL, .24, style.MOTION["page"])
        self._sync_actions()

    def _next(self):
        if self.focused is None:
            return
        s = self.sampling
        locations = [(round(t/s.dt), round(x/s.dx)) for x, t in migration.EXAMPLE_POINTS]
        pin = self.plots.pin
        i = (locations.index(pin)+1) % len(locations) if pin in locations else 0
        self.plots.pick(locations[i])

    def _read(self, text):
        self.status.setText(text or "移动到右图回看原剖面的绕射曲线。单击定位，右击清除。")

    def _view_changed(self):
        self.generation += 1

    def result_current(self):
        return not self._closed and self.pages.currentWidget() is self.work and self.focused is not None

    def _sync_actions(self):
        ready = self.result_current()
        self.export_button.setEnabled(ready)
        self.example_point.setEnabled(ready)
        self.reset.setEnabled(ready)
        self.reference.setEnabled(self.speed.value() != migration.EXAMPLE_VELOCITY)
        for btn in self.units.buttons():
            btn.setEnabled(ready)

    def snapshot(self):
        if not self.result_current():
            raise ValueError("请等待当前成像参数计算完成。")
        return self.plots.snapshot()

    @staticmethod
    def export_name(ext):
        return "零偏移距成像"

    def done(self, result):
        self._closed = True
        self.worker.cancel()
        self.timer.stop()
        super().done(result)
