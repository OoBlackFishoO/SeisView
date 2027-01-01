"""A direction explorer for one time section. The original stays read-only."""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import section_output, shearlet, style, tasks
from .analysis_dialog import button, segments
from .identity import WaveMark
from .motion import Menu, Reveal
from .section_tools import ImagePanel, OptionDrawer, SectionDialog, label
from .shearlet_panel import DirectionButton, DirectionPlot, Result, VIEWS, describe, percent
from .widgets import ElidedLabel, MarkedCheckBox

Qt = QtCore.Qt


class ShearletDialog(SectionDialog):
    def __init__(self, host, parent, source):
        super().__init__(parent)
        self.setObjectName("AnalysisWindow")
        self.setWindowTitle("剪切波变换 · SeisView")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.host = host
        self.folder = Path(host._dir_hint())
        self.sample = source is None
        if self.sample:
            data = shearlet.example()
            self.name = "合成交叉同相轴    ·    每道 +0.5 点、−0.5 点与水平反射"
        else:
            data, self.name = source.data, source.name
        self.worker = tasks.LatestTask(self)
        self.frame = self.component = self.index = self._input_limit = None
        self._closed = self._linking = False
        self._recent = OrderedDict()
        self._capacity = min(4, max(1, 32_000_000//(data.size*3*8)))
        self.generation = 0
        self._build()
        # Reserve space for all directions before the user first selects the
        # finest scale, so the window never expands when changing levels.
        self.setMinimumWidth(max(680, self.minimumSizeHint().width()))
        bounds = parent.screen().availableGeometry()
        self.resize(min(1120, bounds.width()-40), min(740, bounds.height()-50))

        def prepare(check):
            frame = shearlet.prepare(data, check)
            index = frame.dominant()
            return frame, index, frame.extract(index, check)

        self.worker.submit(prepare, self._prepared)

    def _build(self):
        from .tool_guide import GuideButton
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        head = QtWidgets.QHBoxLayout()
        if not self.embedded:
            head.addWidget(WaveMark())
            head.addWidget(label("剪切波变换", "Title"))
            head.addSpacing(8)
        name = ElidedLabel(self.name, tip_if_elided=True)
        name.setTextFormat(Qt.PlainText)
        name.setObjectName("Hint")
        head.addWidget(name, 1)
        self.advanced = button("方向与尺度", "Toggle")
        self.advanced.setCheckable(True)
        self.advanced.setToolTip("展开或收起尺度、方向与系数选项")
        self.advanced.toggled.connect(self._show_controls)
        head.addWidget(self.advanced)
        self.strongest = button("最强分量")
        self.strongest.setEnabled(False)
        self.strongest.setToolTip("从低通与三个尺度的 28 个方向中选择系数能量最高的一项。")
        self.strongest.clicked.connect(lambda: self.select(self.frame.dominant()))
        head.addWidget(self.strongest)
        self.reset = button("复位视图")
        self.reset.setEnabled(False)
        self.reset.clicked.connect(lambda: self.raw.reset())
        head.addWidget(self.reset)
        self.help_button = GuideButton(self, "shearlet")
        head.addWidget(self.help_button)
        layout.addLayout(head)
        self.pages = QtWidgets.QStackedWidget()
        self.notice = label("正在分解剖面…", "SourceName")
        self.notice.setWordWrap(True)
        self.notice.setAlignment(Qt.AlignCenter)
        self.pages.addWidget(self.notice)
        self.work = QtWidgets.QWidget()
        self.pages.addWidget(self.work)
        layout.addWidget(self.pages, 1)
        main = QtWidgets.QVBoxLayout(self.work)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(8)
        self._build_controls(main)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self.raw = DirectionPlot()
        self.raw.drawn.connect(self._drawn)
        self.output = ImagePanel("方向分量", "道号", "采样点", "seismic")
        self.views = segments(self.output.head, ("保留该方向", "去掉该方向", "系数"),
                              ids=(1, 2, 0), role="AnalysisOption")
        self.views.button(1).setChecked(True)
        for i, tip in enumerate(("所选剪切波的分析系数。", "该子带对原图重构的贡献。",
                                 "剔除当前子带的重构贡献后保留的部分。")):
            self.views.button(i).setToolTip(tip)
        self.views.idClicked.connect(self._display)
        # Uncover the coefficient option at the same rate as the direction row.
        # Keep the chart header's height and the button's text metrics constant.
        coeff = self.views.button(0)
        self.output.head.removeWidget(coeff)
        self.coefficients = QtWidgets.QWidget()
        self.coefficient_fade = QtWidgets.QGraphicsOpacityEffect(self.coefficients)
        self.coefficients.setGraphicsEffect(self.coefficient_fade)
        clip = QtWidgets.QHBoxLayout(self.coefficients)
        clip.setContentsMargins(0, 0, 0, 0)
        clip.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        clip.addWidget(coeff)
        self.output.head.addWidget(self.coefficients)
        self.drawer.progress.connect(self._reveal_coefficients)
        self._reveal_coefficients(0.)
        self.raw.draw.setObjectName("Toggle")
        self.raw.draw.toggled.connect(self._drawing)
        for panel in (self.raw, self.output):
            row.addWidget(panel.card, 1)
            panel.vb.sigRangeChanged.connect(self._sync)
            panel.hovered.connect(self._hover)
        self.drawer.stack.addLayout(row, 1)
        footer = QtWidgets.QHBoxLayout()
        self.status = ElidedLabel(tip_if_elided=True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setObjectName("Hint")
        footer.addWidget(self.status, 1)
        self.common = MarkedCheckBox("统一色标")
        self.common.setToolTip("让输入和结果使用相同的振幅范围。")
        self.common.toggled.connect(self._display)
        footer.addWidget(self.common)
        self.export_button = button("导出结果", "Primary")
        self.export_button.setEnabled(False)
        menu = Menu(self.export_button)
        for text, ext in (("系数与重构数据  ·  NPZ", "npz"), ("高清对照图  ·  PNG", "png")):
            action = menu.addAction(text)
            action.triggered.connect(lambda checked=False, kind=ext: section_output.save(self, kind))
        self.export_button.setMenu(menu)
        footer.addWidget(self.export_button)
        main.addLayout(footer)

    def _build_controls(self, layout):
        panel = self.controls = QtWidgets.QFrame()
        panel.setObjectName("Panel")
        controls = QtWidgets.QVBoxLayout(panel)
        controls.setContentsMargins(9, 6, 9, 6)
        controls.setSpacing(4)
        row = QtWidgets.QHBoxLayout()
        controls.addLayout(row)
        row.setSpacing(4)
        self.levels = segments(row, shearlet.TITLES, role="AnalysisTab")
        self.levels.idClicked.connect(self._level)
        row.addSpacing(10)
        self.level_label = ElidedLabel(tip_if_elided=True)
        self.level_label.setObjectName("Hint")
        row.addWidget(self.level_label, 1)
        self.summary = label("", "ResultValue")
        self.summary.setToolTip("当前方向按道号与采样点等长计算，向右下为正。百分比是该子带系数能量占全剖面的比例。")
        row.addWidget(self.summary)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(3)
        self.directions = QtWidgets.QButtonGroup(panel)
        for i in range(max(shearlet.COUNTS)):
            item = DirectionButton()
            self.directions.addButton(item, i)
            row.addWidget(item, 1)
        self.directions.idClicked.connect(self._direction)
        controls.addLayout(row)
        self.drawer = OptionDrawer(layout, self.advanced, panel)
        for key, step in ((Qt.Key_Left, -1), (Qt.Key_Right, 1)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self)
            shortcut.activated.connect(lambda n=step: self._step(n))

    def _reveal_coefficients(self, fraction):
        item = self.views.button(0)
        width = item.sizeHint().width()
        item.setMinimumWidth(width)
        self.coefficients.setFixedWidth(round(fraction*width))
        self.coefficient_fade.setOpacity(max(0., 2*fraction-1.))
        item.setVisible(fraction > 0.)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().height() < 365
        if hasattr(self, "output") and compact != getattr(self, "_compact", False):
            self._compact = compact
            self.work.layout().setSpacing(4 if compact else 8)
            for panel in (self.raw, self.output):
                panel.fit_short_screen(compact)

    def _show_controls(self, show):
        self.coefficients.setEnabled(show)
        if not show and self.views.checkedId() == 0:
            self.views.button(1).click()
        if self.frame is not None:
            self.raw.draw.setEnabled(bool(self.levels.checkedId()) or not show)

    def _drawing(self, active):
        self.raw.draw.setText("取消画线" if active else "沿线选方向")
        self._hover(None)

    def _prepared(self, result):
        if isinstance(result, Exception):
            self.notice.setText(str(result))
            return
        self.frame, index, part = result
        nt, nx = self.frame.data.shape
        self.x, self.time = np.arange(nx), np.arange(nt)
        self._memory = [self.frame.dominant(level) for level in range(4)]
        self._linking = True
        try:
            for panel in (self.raw, self.output):
                panel.grid(self.x, self.time)
        finally:
            self._linking = False
        self._recent[index] = part
        self.select(index)
        self.pages.setCurrentWidget(self.work)
        self.strongest.setEnabled(True)
        self.reset.setEnabled(True)
        Reveal.tint(self.work, style.PANEL, .25, style.MOTION["page"])

    def _level(self, level):
        self.select(self._memory[level])

    def _direction(self, direction):
        self.select(shearlet.STARTS[self.levels.checkedId()]+direction)

    def _step(self, step):
        if self.frame is not None and self.pages.currentWidget() is self.work:
            current = self.frame.bands[self.index]
            self._direction((current.direction+step) % shearlet.COUNTS[current.level])

    def _drawn(self, dx, dt):
        level = self.levels.checkedId() or 2
        self.select(self.frame.nearest(level, dx, dt))

    def _directions(self, level):
        self.levels.button(level).setChecked(True)
        start, count = shearlet.STARTS[level], shearlet.COUNTS[level]
        items = self.frame.bands[start:start+count]
        total = sum(b.fraction for b in items)
        maximum = max(b.fraction for b in items)
        self.level_label.setText(f"{count} 个方向    ·    本尺度 {percent(total)}" if level else "不分方向")
        for i in range(max(shearlet.COUNTS)):
            item = self.directions.button(i)
            if i < count:
                item.bind(items[i], maximum)
            item.setVisible(i < count)
        self.raw.draw.setEnabled(bool(level) or not self.advanced.isChecked())
        self.views.button(1).setText("保留该方向" if level else "低通分量")
        self.views.button(2).setText("去掉该方向" if level else "去掉低通")

    def select(self, index):
        if self.index == index and self.component is not None:
            return
        self.worker.cancel()
        self.generation += 1
        self.raw.cancel()
        previous = self.index
        self.index = index
        self.component = None
        self.export_button.setEnabled(False)
        band = self.frame.bands[index]
        self._memory[band.level] = index
        if previous is None or self.frame.bands[previous].level != band.level:
            self._directions(band.level)
        self.summary.setText(describe(band))
        self.directions.button(band.direction).setChecked(True)
        self._hover(None)
        if index in self._recent:
            self._publish(self._recent[index])
        else:
            frame = self.frame
            self.worker.submit(lambda check: frame.extract(index, check), self._publish)

    def _publish(self, result):
        if isinstance(result, Exception):
            self.status.setText(str(result))
            self.output.image.clear()
            self.output.note.clear()
            return
        self.component = result
        self._recent[self.index] = result
        self._recent.move_to_end(self.index)
        while len(self._recent) > self._capacity:
            self._recent.popitem(last=False)
        self._display()
        self.export_button.setEnabled(True)

    def _display(self, *_):
        self.generation += 1
        if self.component is None:
            return
        result = self.snapshot()
        a, b = result.levels
        if a != self._input_limit:
            self._input_limit = a
            self.raw.display(self.frame.data, (-a, a))
            self.raw.note.setText(f"色限 ±{a:.4g}    ·    角度按道号与采样点等长计算")
        self.output.display(result.field, (-b, b))
        band = self.component.band
        self.output.title_label.setText(("分析系数", "重构结果", "剩余剖面")[result.view])
        self.output.note.setText(f"{band.title}    ·    能量 {percent(band.fraction)}    ·    色限 ±{b:.4g}")
        self._hover(None)

    def _sync(self, box, bounds, *_):
        if self._linking or self.frame is None:
            return
        other = self.output if box is self.raw.vb else self.raw
        self._linking = True
        try:
            other.vb.setRange(xRange=bounds[0], yRange=bounds[1], padding=0)
        finally:
            self._linking = False

    def _hover(self, point):
        if self.frame is None:
            return
        if self.component is None:
            text = "正在提取所选方向…"
        elif self.raw.draw.isChecked():
            text = "在左图沿想保留的反射拖一条线，松开查看结果。Esc 取消。"
        elif point is None:
            text = ("在左图点「沿线选方向」，沿反射拖线。也可按住 Shift 拖动。"
                    if self.raw.draw.isEnabled() else "低通保留缓慢变化的背景。选择其他尺度可按方向提取。")
        else:
            i, j = round(point.y()), round(point.x())
            if 0 <= i < len(self.time) and 0 <= j < len(self.x):
                for panel in (self.raw, self.output):
                    panel.point(j, i)
                v = self.views.checkedId()
                self.status.setText(f"道 {j}    ·    采样点 {i}    ·    输入 {self.frame.data[i, j]:.5g}"
                                    f"    ·    {VIEWS[v]} {self.snapshot().field[i, j]:.5g}")
                return
            text = ""
        for panel in (self.raw, self.output):
            for line in panel.cursors:
                line.hide()
        self.status.setText(text)

    def result_current(self):
        return not self._closed and self.isEnabled() and self.component is not None

    def snapshot(self):
        if not self.result_current():
            raise ValueError("请等待当前子带计算完成。")
        return Result(self.name, self.frame, self.component, self.index, self.views.checkedId(),
                      self.common.isChecked(), self.x, self.time)

    def export_name(self, ext):
        return "剪切波变换-子带"+str(self.index)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and (self.raw.draw.isChecked() or self.raw.start is not None):
            self.raw.cancel()
            event.accept()
        else:
            super().keyPressEvent(event)

    def done(self, result):
        self._closed = True
        self.worker.cancel()
        super().done(result)
