"""Zero-offset section in the regular two-pane analysis workspace."""
from functools import partial

from PySide6 import QtCore, QtWidgets

from . import calibration, zero_offset
from .analysis_controls import ROW_HEIGHT
from .analysis_plots import Section
from .tasks import LatestTask
from .volume import SeisVolume, display_face
from .widgets import AnalysisComboBox, ElidedLabel


class ZeroOffsetPanel(QtWidgets.QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.d = dialog
        self.worker = LatestTask(self)
        self.key = self.path = self.volume = self.valid = None
        self.pending = False
        self._display_key = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(dialog.column.spacing())
        header = QtWidgets.QHBoxLayout()
        header.addStrut(ROW_HEIGHT)
        self.title = QtWidgets.QLabel("零偏移距剖面")
        self.title.setObjectName("SectionTitle")
        header.addWidget(self.title)
        header.addStretch()
        self.rule = AnalysisComboBox()
        self.rule.setAccessibleName("取道方式")
        self.rule.setToolTip("道头取道仅采用每炮唯一的重合道。同号取道按 S = R 提取。"
                             "按间距取道假设炮检同起点、同向，仅取位置重合的道。")
        self.rule.currentIndexChanged.connect(self._change_rule)
        header.addWidget(self.rule)
        from .analysis_dialog import button
        self.migrate = button("用此剖面成像")
        self.migrate.setToolTip("将右图逐炮提取的原始道送入恒速偏移，横向使用炮点间距。")
        self.migrate.clicked.connect(lambda: dialog.navigate_to("migration"))
        self.migrate.setEnabled(False)
        header.addWidget(self.migrate)
        layout.addLayout(header)
        self.plot = Section()
        self.plot.setAccessibleName("零偏移距剖面，单击任一列查看原始炮集")
        self.plot.picked.connect(lambda cell: self.d.index.setValue(cell[0]))
        layout.addWidget(self.plot, 1)
        self.message = QtWidgets.QLabel()
        self.message.setObjectName("Hint")
        self.message.setWordWrap(True)
        self.message.setAlignment(QtCore.Qt.AlignCenter)
        layout.addWidget(self.message, 1)
        self.note = ElidedLabel(tip_if_elided=True)
        self.note.setFixedHeight(20)
        self.note.setObjectName("Hint")
        layout.addWidget(self.note)
        self.guide = ElidedLabel(tip_if_elided=True)
        self.guide.setObjectName("Hint")
        dialog.bottom.insertWidget(0, self.guide, 1)

    def clear(self):
        self.worker.cancel()
        self.pending = False
        self.key = self.path = self.valid = self.volume = self._display_key = None
        self.header = None
        self.migrate.setEnabled(False)
        # Release the full matrix even when the page stays in the widget stack.
        self.plot.face = None

    def _change_rule(self):
        self._plan()
        self.d.schedule()

    def _notice(self, text):
        self.migrate.setEnabled(False)
        self.plot.hide()
        self.message.setText(text)
        self.message.show()

    def bind(self):
        vol = self.d.vol
        spacing = zero_offset.intervals(vol)
        key = id(vol), spacing
        if key == self.key:
            return
        self.clear()
        self.key = key
        enabled = zero_offset.available(vol)
        different = enabled and spacing is not None and spacing[0] != spacing[1]
        self.rule.setVisible(different)
        with QtCore.QSignalBlocker(self.rule):
            self.rule.clear()
            self.rule.addItem("同号取道")
            if different:
                self.rule.addItem("按间距取道")
            self.rule.setCurrentIndex(int(different))
        if not enabled:
            self._notice("请切换到多炮、多道的三维数据。\n单炮剖面无法逐炮抽道。")
            self.note.setText("")
            self.guide.setText("需要炮点 × 检波点 × 时间的三维数据")
            return
        filename = self.d.host.datasets[self.d.source.currentIndex()].path
        if filename and vol.meta.get("header_version"):
            self.pending = True
            self.rule.hide()
            self._notice("正在核对每一炮的道头…")
            self.note.setText("")
            self.guide.setText("核对炮检坐标与偏移距")
            self.worker.submit(partial(zero_offset.header_plan, filename,
                                       vol.meta["header_version"], vol.shape), self._headers_ready)
            return
        self._plan()

    def _headers_ready(self, result):
        self.pending = False
        if isinstance(result, Exception):
            self._notice(str(result) or "无法核对道头，请重新导入。")
            self.guide.setText("未能核对源文件")
            return
        self.header = result
        if result is not None:
            with QtCore.QSignalBlocker(self.rule):
                self.rule.addItem("按道头取道", "header")
                self.rule.setCurrentIndex(self.rule.count()-1)
        self.rule.setVisible(self.rule.count() > 1)
        self._plan()
        self.mark()
        self.compute()

    def _plan(self):
        vol = self.d.vol
        self.worker.cancel()
        self.pending = False
        self.volume = self.valid = self._display_key = None
        self.plot.face = None
        if self.rule.currentData() == "header":
            self.path = self.header
            self.guide.setText("按道头核对每炮的位置，缺失或多条匹配时留空")
        else:
            self.path = zero_offset.plan(vol, by_spacing=bool(self.rule.currentIndex()))
            if "header_scales" in vol.meta:
                self.guide.setText("按炮内道序预览，请确认各炮的检波点排列一致")
            else:
                self.guide.setText("每炮取一条原始道，按炮号从左到右排列")
        self._notice("正在逐炮提取原始道…")
        self.note.setText(self.path.assumption)

    def compute(self):
        if self.path is None or self.pending:
            return
        if self.volume is not None:
            self._ready()
            return
        if self.valid is not None:
            return  # This grid has no valid traces, even if the playhead moved.
        self.pending = True
        self.worker.submit(partial(zero_offset.extract, self.d.vol.data, self.path), self._publish)

    def _publish(self, result):
        self.pending = False
        if isinstance(result, Exception):
            self._notice(str(result) or "内存不足，请分段导入炮集。")
            return
        values, self.valid = result
        if not self.valid.any():
            self._notice("没有可用的重合道。请核对道序、间距和原始数据。")
            self.mark()
            return
        self.volume = SeisVolume("零偏移距剖面", values.T[None, ...])
        gaps = len(self.valid) - int(self.valid.sum())
        status = f"{gaps} 炮留空" if gaps else f"共 {len(self.valid)} 炮"
        self.note.setText(f"{status}   ·   {self.path.assumption}   ·   单击剖面查看原炮")
        self.message.hide()
        self.plot.show()
        self.migrate.setEnabled(True)
        self.plot.load(values, ("炮号 S", "采样点"))
        self._ready()

    def migration_source(self, traces, samples):
        from .section_tools import ExtractedSection
        v = self.d.vol
        m = v.meta
        face = self.plot.face
        if self.pending or self.volume is None or face is None or self.key[0] != id(v):
            reason = "请先等待右侧生成有效的零偏移距剖面。"
        elif face.shape[1] < traces or face.shape[0] < samples:
            reason = f"成像至少需要 {traces} 炮，每炮 {samples} 个采样点。"
        elif not self.valid.all():
            reason = f"有 {int((~self.valid).sum())} 炮留空。请先核对重合道，成像不会自动补零。"
        elif m.get("varying_delay") or m.get("delay_ms"):
            reason = "成像要求时间从 0 ms 开始，请先将各道校正到相同的零点。"
        elif face.size > 1_000_000:
            reason = "成像上限为 100 万个采样点，请先截取较小的剖面。"
        else:
            name = self.d.host.datasets[self.d.source.currentIndex()].display_name
            origin = "起点 0 ms" if m.get("delay_ms") == 0 else "请确认首样点为 0 ms"
            detail = f"{self.rule.currentText()}    ·    {face.shape[1]} 炮，无空炮    ·    {origin}"
            return ExtractedSection(face, calibration.axes(v, "recv"),
                                    f"{name}    ·    零偏移距剖面", detail)
        self.note.setText(reason)
        return None

    def _ready(self):
        self.plot.time_axis(("炮号 S", "采样点"), calibration.step(self.d.vol, "time"))
        self.recolor()
        self.mark()
        if not self.d.timer.isActive() and self.d._drawn == self.d.index.value():
            self.d._mark_ready()

    def recolor(self):
        if self.volume is None:
            return
        host = self.d.host
        settings = host._display_settings()
        key = settings.cmap, host._clim, settings.agc_window_for("shot")
        if self._display_key != key:
            image = display_face(self.volume, "shot", 0, max_side=1500, agc_window=key[2])
            self.plot.color_section(image, *key[:2])
            self._display_key = key

    def mark(self):
        d = self.d
        if self.path is None:
            d.section.mark(None, None, [])
            d.info.clear()
            return
        shot = d._drawn
        receiver = int(self.path.receivers[shot])
        missing = self.valid is not None and not self.valid[shot]
        d.section.mark(None, receiver if receiver >= 0 else None, [])
        label = "无重合道" if receiver < 0 else f"R {receiver}" + ("（缺失）" if missing else "")
        d.info.setText(f"S {shot}  →  {label}     ·     {self.path.description}")
        if self.volume is not None:
            self.plot.mark(None, shot, [])

    def matrix(self):
        dt = calibration.step(self.d.vol, "time")
        return self.plot.face, dict(
            metric="zero_offset", source=self.d.source_names[self.d.source.currentIndex()],
            axes=["sample", "shot"], index_base=0, dt_seconds=dt,
            method=self.path.method,
            assumption=self.path.assumption, spacing_m=self.path.spacing,
            receiver_by_shot=[int(r) if r >= 0 else None for r in self.path.receivers],
            valid_shots=self.valid.tolist(), missing="NaN", amplitude="raw")
