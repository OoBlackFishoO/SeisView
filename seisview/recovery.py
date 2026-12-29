"""Unresolved workspace slots stay out of the live rendering/analysis arrays."""
from dataclasses import dataclass
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import calibration, icons, loaders, session, style, tasks
from .models import MAX_DATASETS
from .volume import compare_plan


@dataclass
class Missing:
    slot: int
    entry: session.Entry
    reason: str
    active: bool


class Recovery:
    def __init__(self, host):
        self.host = host
        self.items = []
        self.rows = []
        self.display = {}

    def capture(self, saved, restored, reasons):
        self.items = [Missing(i, entry, reasons.get(i, "无法并排"), i == saved.active)
                      for i, entry in enumerate(saved.entries[:MAX_DATASETS]) if i not in restored]
        self.display = saved.display

    def snapshot(self, live, active, display):
        entries = list(live)
        for item in self.items:
            entries.insert(item.slot, item.entry)
        current = next((i for i, e in enumerate(entries) if live and e is live[active]), 0)
        current = next((m.slot for m in self.items if m.active), current)
        return session.Session(entries, current, display if live else self.display)

    def removed_live(self, index):
        for item in self.items:
            if item.slot > index:
                item.slot -= 1
            else:
                index += 1

    def sync_rows(self):
        h = self.host
        for row in self.rows:
            h.source_rows.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows.clear()
        for item in self.items:
            row = QtWidgets.QPushButton()
            row.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            label = item.entry.alias or Path(item.entry.path).name
            title = row.fontMetrics().elidedText(label, QtCore.Qt.ElideMiddle, 94).replace("&", "&&")
            row.setText(f"{title} · {item.reason}")
            row.setIcon(QtGui.QIcon(icons.chevron(12, style.WARN)))
            row.setIconSize(QtCore.QSize(12, 12))
            row.setCursor(QtCore.Qt.PointingHandCursor)
            row.setToolTip(f"{item.entry.path}\n{item.reason}，点击重试、重新定位或移除")
            row.setStyleSheet(f"QPushButton {{color:{style.WARN};text-align:left;}}"
                              "QPushButton::menu-indicator {image:none;}")
            menu = QtWidgets.QMenu(row)
            self.actions(menu, item)
            row.setMenu(menu)
            h.source_rows.insertWidget(item.slot, row)
            self.rows.append(row)

    def actions(self, menu, item):
        menu.addAction("重试", lambda: self.retry(item))
        menu.addAction("重新定位…", lambda: self.retry(item, locate=True))
        menu.addSeparator()
        menu.addAction("移除待恢复记录", lambda: self.discard(item))

    def discard(self, item):
        h = self.host
        if item not in self.items or h._restoring or h._import_busy:
            return
        self.items.remove(item)
        for other in self.items:
            if other.slot > item.slot:
                other.slot -= 1
        self.sync_rows()
        if h._analysis is not None and h._analysis.isVisible():
            h._analysis.configure()
        h._preserve_session = False
        h._remember_session()
        h._sync_compare_controls()
        h.status.setText("已移除待恢复记录，原文件保留。")

    def retry(self, item, *, locate=False):
        h, entry = self.host, item.entry
        if h._import_busy or h._restoring or item not in self.items:
            return False
        path = entry.path
        if locate:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                h, "重新定位 " + Path(path).name, h._dir_hint(),
                "地震数据 (*.sgy *.segy *.su *.npy *.npz *.mat)")
            if not path:
                return False
        h._restoring = h._import_busy = True
        h._stop()
        try:
            stamp = loaders.source_version(path)
            if not stamp:
                raise ValueError("文件未找到")
            if not locate and entry.fingerprint and entry.fingerprint != stamp:
                if QtWidgets.QMessageBox.question(
                        h, "文件已更新", f"{entry.label()} 已变化，使用当前文件恢复？"
                        ) != QtWidgets.QMessageBox.Yes:
                    return False
            service = h.dataset_service
            infos = service.list_variables(path)
            if not infos:
                return False
            key = Path(path).stem if Path(path).suffix.lower() == ".npy" else entry.key
            info = next((v for v in infos if v.key == key), None)
            if info is None:
                raise ValueError("变量缺失")
            vol = service.build_variable_vol(path, key, info)
            if vol is None:
                return False
            if loaders.source_version(path) != stamp:
                raise ValueError("文件已更新")
            if entry.scales and (not entry.scale_roles or entry.scale_roles == tuple(vol.meta["source_roles"])):
                scales, origins = calibration.refresh(
                    entry.scales, entry.scale_sources or calibration.origins(vol),
                    {"meta": vol.meta, **dict(zip(calibration.FIELDS, calibration.values(vol)))})
                vol.dt, vol.dx, vol.ds = scales
                calibration.apply(vol, origins)
            index = item.slot - sum(m.slot < item.slot for m in self.items)
            volumes = [ds.vol for ds in h.datasets]
            volumes.insert(index, vol)
            if len(volumes) > MAX_DATASETS or not compare_plan(volumes).ok:
                raise ValueError("无法并排")
            previous = h.active
            display = self.display if not h.datasets else None
            with service.grouped_install(display=display):
                h.tools.remember_source(path, infos)
                if not service.append_dataset(vol, path, key):
                    return False
                ds = h.datasets[-1]
                ds.alias, ds.mode, ds.pos = entry.alias, entry.mode, dict(entry.pos)
                ds.clamp_pos()
                order = list(range(len(h.datasets)))
                order.insert(index, order.pop())
                h.datasets.insert(index, h.datasets.pop())
                h.pipeline.reorder(range(len(order)), order)
                h.active = index if item.active or len(order) == 1 else order.index(previous)
                self.items.remove(item)
                self.sync_rows()
        except (tasks.Cancelled, loaders.LoadCancelled):
            return False
        except (OSError, ValueError, loaders.LoadError) as exc:
            item.reason = str(exc) if len(str(exc)) <= 6 else "读取失败"
            self.sync_rows()
            h.status.setText(f"未恢复 {entry.label()}　{exc}")
            return False
        finally:
            h._restoring = h._import_busy = False
        h._remember_session()
        h.status.notify("已恢复 " + entry.label())
        return True
