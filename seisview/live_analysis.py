"""Bounded live previews. Only array operations run off the GUI thread."""
from PySide6 import QtCore

from . import analysis as calc, tasks


class LivePreview(QtCore.QObject):
    """Run one frame at a time, replacing any waiting frame with the newest."""

    finished = QtCore.Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.finished.connect(self._finish, QtCore.Qt.QueuedConnection)
        self._context = self._publish = self._waiting = None

    def cancel(self):
        self._waiting = self._publish = None
        if self._context is not None:
            self._context.request_cancel()

    def submit(self, work, publish):
        if self._context is not None:
            self._waiting = work, publish
            return
        self._context = context = tasks.Context()
        self._publish = publish
        finished = self.finished

        def run():
            try:
                result = work(context.check)
            except Exception as exc:
                result = exc
            try:
                finished.emit(result)
            except RuntimeError:
                pass  # The window has been destroyed.

        QtCore.QThreadPool.globalInstance().start(run)

    @QtCore.Slot(object)
    def _finish(self, result):
        publish, waiting = self._publish, self._waiting
        self._context = self._publish = self._waiting = None
        if waiting:
            self.submit(*waiting)
        if publish is not None:
            publish(result)


def spectrum_work(regions, dt, *, amplitude, time_frequency, start, length, spacing):
    def work(check):
        if amplitude:
            return [(i, *calc.amplitude(data, dt, check)) for i, data in regions.items()]
        images = []
        for i, data in regions.items():
            check()
            try:
                image = (calc.spectrogram(data[:, 0], dt, start, length, allow_silent=True)
                         if time_frequency else calc.fk(data, dt, spacing[0] if spacing else 1.,
                                                         allow_silent=True))
            except ValueError as exc:
                raise ValueError(f"数据 {i+1} · {exc}") from exc
            images.append(image)
        return calc.common_reference(images)

    return work


def statistics_work(regions, ref):
    def work(check):
        results = []
        for k, values in regions.items():
            stats = calc.statistics(values, check)
            if k != ref:
                stats.update(calc.compare(regions[ref], values, check))
            results.append(stats)
        return results

    return work
