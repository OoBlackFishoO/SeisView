"""Persist analysis controls by tool, independently of files, picks and positions."""
import json
import math

from PySide6 import QtCore, QtWidgets


class AnalysisMemory:
    key = "analysis/parameters_v1"

    def __init__(self, host):
        self.host = host
        if not hasattr(host, "_analysis_parameters"):
            raw = host._settings.value(self.key, "{}", type=str) if host.tools.persist else "{}"
            try:
                data = json.loads(raw)
            except (ValueError, TypeError):
                data = {}
            host._analysis_parameters = data if isinstance(data, dict) else {}
        self.data = host._analysis_parameters

    def save(self, name, value):
        if name == "difference/preset" and value == 4:
            # A manual amplitude limit is specific to the current pair.
            return
        self.data[name] = value
        if self.host.tools.persist:
            self.host._settings.setValue(self.key, json.dumps(self.data))

    def bind(self, prefix, panel, names):
        for attr in names.split():
            self.watch(prefix + "/" + attr, getattr(panel, attr))

    def watch(self, name, widget):
        value = self.data.get(name)
        with QtCore.QSignalBlocker(widget):
            if isinstance(widget, QtWidgets.QComboBox):
                signal = widget.currentIndexChanged
                if type(value) is int and 0 <= value < widget.count():
                    widget.setCurrentIndex(value)
            elif isinstance(widget, QtWidgets.QButtonGroup):
                signal = widget.idClicked
                if type(value) is int and widget.button(value):
                    widget.button(value).setChecked(True)
            elif isinstance(widget, QtWidgets.QAbstractButton):
                signal = widget.toggled
                if isinstance(value, bool):
                    widget.setChecked(value)
            else:
                signal = widget.valueChanged
                if (type(value) in (int, float) and widget.minimum() <= value <= widget.maximum()
                        and math.isfinite(value)):
                    widget.setValue(value if isinstance(widget, QtWidgets.QDoubleSpinBox) else int(value))
        signal.connect(lambda v: self.save(name, v))
