"""Refresh a file-backed volume without rebuilding the comparison or its layout."""
from pathlib import Path
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, loaders, tasks
from .dataset_service import read_samples


def source_roles(ds):
    roles = ds.vol.meta.get("source_roles")
    if roles:
        return list(roles)
    if ds.vol.ns == ds.vol.nr == 1:
        return ["time"]
    raise ValueError("未记录轴序，请重新打开原文件。")


def read_checked(path, key, roles, shape, scales, ctx, *, sources=(), component=None, wait=False, clim=("auto", 1.)):
    """Never replace a working volume if the source changes during the read."""
    stamp = loaders.source_version(path)
    if not stamp:
        raise ValueError("找不到源文件")
    if wait:
        for _ in range(12):
            time.sleep(.25)
            ctx.check()
            latest = loaders.source_version(path)
            if latest and latest == stamp:
                break
            stamp = latest
        else:
            raise ValueError("文件仍在写入，请稍后重试")
    infos = loaders.list_variables(path)
    entry = next((v for v in infos if v.key == key), None)
    if entry is None:
        raise ValueError(f"找不到变量 {key}")
    expected = tuple(shape[("shot", "recv", "time").index(r)] for r in roles)
    if (entry.shape or (1,)) != expected or (entry.roles and tuple(roles) != tuple(entry.roles)):
        raise ValueError("维度或轴序已变化，请重新打开文件")
    extra = loaders.load_meta(path, key)
    extra["component"] = component
    if sources:
        scales, sources = calibration.refresh(scales, sources, extra)
    vol = read_samples(path, key, roles, scales, extra, ctx, ctx.report, clim)
    calibration.describe(vol, saved=sources)
    ctx.check()
    if tuple(vol.shape) != tuple(shape) or loaders.source_version(path) != stamp:
        raise ValueError("读取期间文件已变化，请稍后重试")
    vol.meta["file_version"] = stamp
    return vol, infos


class FileRefresh(QtCore.QObject):
    def __init__(self, host, row):
        super().__init__(host)
        self.host = host
        self.watcher = QtCore.QFileSystemWatcher(self)
        self.settle = QtCore.QTimer(self, singleShot=True, interval=750)
        self.settle.timeout.connect(self.check)
        self.watcher.fileChanged.connect(self.changed)
        self.watcher.directoryChanged.connect(self.changed)
        self.ignored = {}
        self.pending = None
        self.reload_button = QtWidgets.QPushButton()
        self.reload_button.setObjectName("Link")
        self.reload_button.clicked.connect(self.reload_pending)
        self.ignore = QtWidgets.QPushButton("忽略")
        self.ignore.setObjectName("Link")
        self.ignore.clicked.connect(self.dismiss)
        for b in (self.reload_button, self.ignore):
            b.hide()
            row.addWidget(b)
        QtGui.QShortcut(QtGui.QKeySequence("F5"), host, self.reload)

    def track(self):
        paths = self.watcher.files() + self.watcher.directories()
        if paths:
            self.watcher.removePaths(paths)
        self.ignored.clear()
        self.check()

    def changed(self, *_):
        self.settle.start()

    def check(self):
        self.pending = None
        watched = set(self.watcher.files() + self.watcher.directories())
        for i, ds in enumerate(self.host.datasets):
            if not ds.path:
                continue
            path = str(ds.path)
            # An atomic replacement drops the watch on the old inode.
            for item in (str(Path(path).parent), path):
                if item not in watched and self.watcher.addPath(item):
                    watched.add(item)
            version = loaders.source_version(path)
            if (self.pending is None and version and version != ds.vol.meta.get("file_version")
                    and version != self.ignored.get(i)):
                self.pending = i, version
                self.reload_button.setText(f"数据 {i+1} 已更新 · 重新载入")
                self.reload_button.setToolTip(ds.hint)
        for b in (self.reload_button, self.ignore):
            b.setVisible(self.pending is not None)

    def dismiss(self):
        if self.pending:
            i, stamp = self.pending
            self.ignored[i] = stamp
            self.check()

    def reload_pending(self):
        if self.pending:
            self.refresh(self.pending[0])

    def reload(self):
        self.refresh(self.host.active)

    def refresh(self, index):
        h = self.host
        if h._import_busy or h._restoring or not 0 <= index < len(h.datasets):
            return False
        ds = h.datasets[index]
        if not ds.path:
            h.status.setText("内置示例无需刷新。")
            return False
        h.tools.flush_seek()
        h._stop()
        h._import_busy = True
        try:
            v = ds.vol
            args = ds.path, ds.key, source_roles(ds), v.shape, calibration.values(v)
            sources = calibration.origins(v)
            clim = h.clim_combo.currentData(), h.spin_manual.value()
            vol, infos = h.dataset_service.run_load(
                ds.path, lambda ctx: read_checked(*args, ctx, sources=sources, component=v.meta.get("complex_component"), wait=True, clim=clim), "正在重新载入数据…")
            if index >= len(h.datasets) or h.datasets[index] is not ds:
                return False
            ds.vol = vol
            h._scale_undo = None
            calibration.share_missing((d.vol for d in h.datasets), h.coordinates)
            h.tools.remember_source(ds.path, infos)
            if h.active == index:
                h.table.fill(infos)
            h._recompute_base_clim(index)
            h._refresh_all()
            h._remember_session()
            self.check()
            h.status.setToolTip("")
            note = "　标尺冲突，请核对「物理标尺」" if calibration.conflicts(vol) else ""
            h.status.setText(f"已刷新数据 {index+1}　{ds.display_name}{note}")
            return True
        except (tasks.Cancelled, loaders.LoadCancelled):
            h.status.setText("已取消刷新。")
        except Exception as exc:
            h.status.setText(f"刷新失败　{exc}")
            h.status.setToolTip(str(exc))
        finally:
            h._import_busy = False
        return False
