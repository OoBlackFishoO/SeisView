"""Full-section processing pages hosted inside the existing analysis window."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from . import style
from .analysis_controls import ROW_HEIGHT, SourcePicker, TransformTabs
from .analysis_dialog import TRANSFORM_TAB, button, segments
from .analysis_navigation import AnalysisNavigation
from .motion import Reveal
from .section_tools import TimeSection, label
from .tool_catalog import SECTION_TOOLS

Qt = QtCore.Qt


class ProcessingWorkspace(QtWidgets.QWidget):
    """The original inspector stays intact behind the full-section page.

    Navigation starts on the caller's local slice. Processing a different slice
    or source never changes the original selection or the workspace playhead.
    """
    def __init__(self, inspector):
        super().__init__(inspector)
        self.inspector = inspector
        self.host = inspector.host
        self.key = self.panel = self.source = None
        self.setProperty("processingWorkspace", True)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(6)
        head = QtWidgets.QHBoxLayout()
        layout.addLayout(head)
        tabs = QtWidgets.QFrame()
        tabs.setObjectName("TaskTabs")
        row = QtWidgets.QHBoxLayout(tabs)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        pages = inspector.pages
        self.categories = segments(row, [b.text() for b in pages.buttons()],
                                   ids=[pages.id(b) for b in pages.buttons()], role="AnalysisPage")
        self.categories.button(TRANSFORM_TAB).setChecked(True)
        self.categories.idClicked.connect(self._category)
        head.addWidget(tabs)
        head.addStretch()
        head.addWidget(inspector.btn_find)
        inspector.btn_find.show()
        back = button("返回原分析")
        back.setToolTip("返回打开工具前的分析方法、切片和选区")
        back.clicked.connect(inspector.leave_processing)
        head.addWidget(back)

        methods = QtWidgets.QHBoxLayout()
        methods.setSpacing(4)
        layout.addLayout(methods)
        methods.addStrut(ROW_HEIGHT)
        self.tabs = TransformTabs(inspector, processing=True)
        methods.addWidget(self.tabs)
        self.methods = self.tabs.group
        self.methods.idClicked.connect(self._method)
        methods.addStretch()
        self.picker = SourcePicker()
        self.picker.setAccessibleName("当前处理数据")
        self.picker.setMaximumWidth(340)
        methods.addWidget(self.picker, 1)
        self.picker.currentIndexChanged.connect(self._select)
        self.cycle = button("下一份", "CycleSource")
        self.cycle.setShortcut("Ctrl+Tab")
        self.cycle.clicked.connect(lambda: self.picker.setCurrentIndex(
            (self.picker.currentIndex()+1) % self.picker.count()))
        methods.addWidget(self.cycle)
        self.content = QtWidgets.QVBoxLayout()
        layout.addLayout(self.content, 1)
        self.notice = label("")
        self.notice.setWordWrap(True)
        self.notice.setAlignment(Qt.AlignCenter)
        self.content.addWidget(self.notice)
        self.navigation = AnalysisNavigation()
        self.navigation.changed.connect(self._browse)
        self.navigation.moving.connect(self._moving)
        layout.addWidget(self.navigation)
        self.hide()

    def _category(self, index):
        d = self.inspector
        d.continue_processing()
        d.pages.button(index).click()

    def _method(self, index):
        self.open(self.tabs.pages[index-1], self.picker.currentIndex())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        short = event.size().height() < 600
        self.layout().setContentsMargins(*((10, 5, 10, 5) if short else (16, 10, 16, 10)))
        self.layout().setSpacing(4 if short else 6)

    def names(self, slot):
        datasets = self.host.datasets
        with QtCore.QSignalBlocker(self.picker):
            self.picker.clear()
            for i, ds in enumerate(datasets):
                self.picker.addItem(style.source_icon(i), f"{i+1} · {ds.display_name}")
                self.picker.setItemData(i, ds.hint, Qt.ToolTipRole)
            self.picker.setCurrentIndex(slot)
        self.picker.setVisible(len(datasets) > 1)
        self.cycle.setVisible(len(datasets) > 1)

    def open(self, key, slot, source=None):
        self.names(slot)
        self.key = key
        self.tabs.items[key].setChecked(True)
        self._select(slot, source)
        return self.panel

    def _select(self, slot, initial=None):
        if not 0 <= slot < len(self.host.datasets):
            return
        self.tabs.sync()
        ds = self.host.datasets[slot]
        vol = ds.vol
        traces, samples = SECTION_TOOLS[self.key]
        if max(vol.ns, vol.nr) < traces or vol.nt < samples:
            self._release()
            self.navigation.suspend()
            self.notice.setText(f"当前数据至少需要 {traces} 道、{samples} 个采样点，请切换数据。")
            self.notice.show()
            return
        mode = initial.mode if initial else (self.source.mode if self.source else ds.mode)
        if mode == "time" or (vol.nr if mode == "shot" else vol.ns) < traces:
            mode = "shot" if vol.nr >= traces else "recv"
        self.mode = mode
        self.navigation.bind(ds, mode, keep=initial is None, can_apply=False)
        if self.key == "velocity":
            self.navigation.label.setText("道集编号")
        if initial and initial.position != self.navigation.index.value():
            self.navigation.index.setValue(initial.position)
        else:
            self._browse()

    def _moving(self):
        if self.panel:
            self.panel.setEnabled(False)
        self.notice.setText("松开后处理所选切片")
        self.notice.show()
        if self.panel:
            self.panel.hide()

    def _browse(self):
        ds = self.host.datasets[self.picker.currentIndex()]
        mode = self.mode
        position = self.navigation.index.value()
        axis = "S" if mode == "shot" else "R"
        source = TimeSection(ds.vol, mode, position, f"{ds.display_name}    ·    {axis} = {position}")
        self.picker.setToolTip(ds.hint)
        self.notice.hide()
        if self.panel is not None and self.bound == (self.key, source.key):
            self.panel.setEnabled(True)
            self.panel.show()
            return
        self._release()
        self.source = source
        self.bound = self.key, source.key
        if self.key == "velocity":
            from .velocity_dialog import create_velocity
            panel = create_velocity(self.host, self, source)
        else:
            from .shearlet_dialog import ShearletDialog
            panel = ShearletDialog(self.host, self, source)
        panel.mount()
        self.panel = panel
        panel.setEnabled(True)
        self.attr = f"_{self.key}_window"
        setattr(self.host, self.attr, panel)
        self.content.addWidget(panel, 1)
        panel.finished.connect(self._closed)
        panel.show()
        Reveal.tint(panel, style.PANEL, .2, style.MOTION["page"])

    def sync(self):
        if self.source is None:
            return
        slot = next((i for i, ds in enumerate(self.host.datasets) if ds.vol is self.source.volume), None)
        if slot is None:
            self.inspector.leave_processing()
            return
        ds = self.host.datasets[slot]
        if self.picker.currentIndex() != slot or self.picker.count() != len(self.host.datasets):
            self.names(slot)
        if self.navigation.track._dragging:
            return
        if self.bound[1] != self.source.key or self.navigation.position(ds, self.source.mode) != self.source.position:
            self._select(slot)
        else:
            self.navigation.update_reference(ds.pos[self.source.mode])

    def _closed(self):
        self._release(closed=True)
        self.inspector.leave_processing()

    def _release(self, closed=False):
        panel, self.panel = self.panel, None
        self.source = None
        if panel is None:
            return
        panel.finished.disconnect(self._closed)
        if not closed:
            panel.reject()
        if getattr(self.host, self.attr, None) is panel:
            setattr(self.host, self.attr, None)
        self.content.removeWidget(panel)
        panel.hide()
        panel.deleteLater()

    def dispose(self):
        self._release()
        self.navigation.suspend()
        self.inspector.top.insertWidget(2, self.inspector.btn_find)
        self.inspector.btn_find.show()
        self.inspector.layout().removeWidget(self)
        self.hide()
        self.deleteLater()
