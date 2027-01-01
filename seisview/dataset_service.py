"""数据装配服务：打开文件、选变量、确认轴序、安装/追加/替换/移除/清空。

只负责数据状态机与载入流程；面板刷新、布局重建等 UI 收尾仍通过宿主
（MainWindow）的既有方法完成，保证行为不变。
"""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtWidgets

from . import calibration, loaders, style, tasks
from .display_pipeline import DisplayPipeline
from .loaders import ComplexRequired, LoadCancelled, LoadError
from .models import MAX_DATASETS, Dataset
from .volume import (SeisVolume, compare_plan, compare_refusal, compare_summary,
                     volume_rank)
from .widgets import ArrayViewDialog, VariableChoiceDialog, ask_axis_order

_LOG = logging.getLogger("seisview.dataset")

# 超过这个体量、且 SEG-Y 用不了零拷贝视图时，载入前先问一句
LARGE_LOAD_BYTES = int(1.5 * 1024 ** 3)


COMPONENTS = {"实部": np.real, "虚部": np.imag, "幅值": np.abs, "相位（弧度）": np.angle}


def project_volume(vol, component):
    if not np.iscomplexobj(vol.data):
        if component:
            raise LoadError("原复数变量已变为实数，请重新打开。")
        return
    if component not in COMPONENTS:
        raise ComplexRequired(vol.data)
    vol.complex_data = vol.data
    vol.data = COMPONENTS[component](vol.data)
    vol.meta["complex_component"] = component
    vol.meta["summary"] = (f"{vol.ns} 炮 × {vol.nr} 道 × {vol.nt} 采样\n"
                           f"复数 · {component}用于显示与分析，矩阵转换保留复数")
    vol.name += " · " + component


def read_samples(path, key, roles, scales, extra, ctx, report, clim=("auto", 1.0)):
    """Read on a worker with no references to Qt widgets."""
    def reading(fraction, message):
        if fraction < 1:
            report(fraction, message)

    arr = extra.get("_array")
    if arr is None:
        arr = loaders.load_array(path, key, progress=reading, cancel=ctx.cancelled)
    ctx.check()
    name = f"{Path(path).stem}·{key}"
    dt, dx, ds = scales
    if arr.ndim < 2:
        arr = np.asarray(arr).ravel()
        roles = ["time"]
    vol = loaders.build_volume(name, arr, roles, dt=dt, dx=dx, ds=ds,
                               meta={**extra.get("meta", {}), "source_roles": list(roles)})
    project_volume(vol, extra.get("component"))
    ctx.check()
    if clim[0] != "manual":
        report(0., "正在计算显示色限…")
        DisplayPipeline.prepare_clim(vol, *clim, ctx.check)
    ctx.check()
    report(1., "正在准备剖面…")
    return vol


def restore_sources(saved, defaults, ctx, failures=None):
    """Read the whole group before touching the workspace. Cancellation discards the group."""
    result = []
    failures = {} if failures is None else failures
    entries = saved.entries[:MAX_DATASETS]
    for i, entry in enumerate(entries):
        ctx.check()
        path = entry.path
        label = f"恢复 {i+1}/{len(entries)}"

        # Per-stage counters may restart at zero. The startup bar spans the whole group.
        peak = 0.
        def report(frac, text):
            nonlocal peak
            peak = max(peak, frac)
            ctx.report(.95 * (i + .9*peak) / len(entries), f"{label}　{text}　{Path(path).name}")

        report(0., "正在检查文件…")
        try:
            if not entry.exists():
                failures[i] = "未找到"
                continue
            if entry.fingerprint and entry.fingerprint != loaders.source_version(path):
                failures[i] = "已变更"
                continue
            infos = loaders.list_variables(path)
            ctx.check()
            info = next((v for v in infos if v.key == entry.key), None)
            if not info or info.ndim > 3:
                failures[i] = "变量缺失" if not info else "维度变化"
                continue
            roles = info.roles or (["time"] if info.ndim < 2 else
                                   loaders.get_axis_memory(f"{loaders.file_fingerprint(path)}:{entry.key}"))
            if not roles or len(roles) != max(1, info.ndim):
                failures[i] = "核对轴序"
                continue
            if entry.scale_roles and tuple(roles) != entry.scale_roles:
                failures[i] = "轴序变化"
                continue
            extra = loaders.load_meta(path, entry.key)
            extra["component"] = getattr(entry, "component", "")
            scales = entry.scales or tuple(extra.get(name) or fallback
                                           for name, fallback in zip(("dt", "dx", "ds"), defaults))
            mode = saved.display.get("clim_combo", "auto")
            vol = read_samples(path, entry.key, roles, scales, extra, ctx, report, (mode, 1.))
            calibration.describe(vol, saved=entry.scale_sources)
            result.append((i, entry, infos, vol))
            ctx.report(.95 * (i + 1) / len(entries), f"{label}　已读取 {Path(path).name}")
        except (LoadCancelled, tasks.Cancelled):
            raise tasks.Cancelled() from None
        except Exception:
            failures[i] = "读取失败"
            _LOG.warning("跳过不能恢复的数据 %s", Path(path).name, exc_info=True)
    ctx.check()
    return result


class DatasetService:
    def __init__(self, host) -> None:
        self.host = host
        self.card = None
        self.defer_refresh = False

    def pause_progress(self):
        if self.card is not None:
            self.card.pause()

    def run_load(self, path, work, label):
        if self.card is not None:
            return self.card.run(work, label)
        from .loading import LoadCard
        card = LoadCard(self.host, [path])
        try:
            return card.run(work, label)
        finally:
            card.finish()

    @contextlib.contextmanager
    def grouped_install(self, *, display=None):
        """Install a validated group, then build panels and assign the GL volume once."""
        first = not self.host.datasets
        self.defer_refresh = True
        try:
            yield
        finally:
            self.defer_refresh = False
            if self.host.datasets:
                self.after_dataset_change(animate_layout=not first, display=display)

    # ------------------------------------------------------------ 忙碌 / 来源
    @contextlib.contextmanager
    def _busy(self, text: str):
        """同步扫描 / 读取大文件时至少给用户一个"正在忙"的反馈。"""
        QtWidgets.QApplication.setOverrideCursor(
            QtCore.Qt.CursorShape.WaitCursor)
        self.host.status.setText(text)
        QtWidgets.QApplication.processEvents()
        try:
            yield
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def list_variables(self, path: str):
        """Keep metadata and header scans off the UI thread."""
        try:
            return self._scan_variables(path)
        except tasks.Cancelled:
            self.host.status.setText("已取消扫描。")
            return []

    def _scan_variables(self, path):
        def scan():
            def work(ctx):
                try:
                    return loaders.list_variables(path)
                except loaders.AmbiguousSU as exc:
                    return exc.with_traceback(None)
            result = self.run_load(path, work, "正在扫描文件…")
            if isinstance(result, loaders.AmbiguousSU):
                raise result
            return result

        version = loaders.source_version(path)
        try:
            infos = scan()
        except loaders.AmbiguousSU as exc:
            self.pause_progress()
            choices = [f"{label}    {exc.descriptions[order]}" for label, order in
                       (("小端", "little"), ("大端", "big"))]
            item, ok = QtWidgets.QInputDialog.getItem(
                self.host, "确认 SU 字节序", f"{Path(path).name} 的两种字节序都符合记录长度。请核对首道。", choices, 0, False)
            if not ok:
                return []
            loaders.choose_headers(exc.key, "endian", ("little", "big")[choices.index(item)])
            infos = scan()
        if infos and infos[0].grid_preview:
            self.pause_progress()
            choices = ["按共用道号排列，空位保留为 NaN", "按各炮道序紧排，不推断缺道"]
            item, ok = QtWidgets.QInputDialog.getItem(
                self.host, "核对共用道号", f"{Path(path).name} 可能存在缺道。请确认各炮使用同一套道号。\n"
                + infos[0].grid_preview, choices, 0, False)
            if not ok:
                return []
            if loaders.source_version(path) != version:
                raise LoadError("核对期间文件发生变化，请重新打开。")
            loaders.choose_headers(version, "grid", item == choices[0])
            infos = scan()
        return infos

    def _source_snapshot(self) -> tuple:
        """保存「数据」卡片当前的来源状态，失败时恢复。"""
        host = self.host
        return (host.src_path, host.file_label.text(), host.table.infos(),
                host.btn_load.isEnabled(), host.src_info.text())

    def _restore_source(self, snap: tuple) -> None:
        path, label, infos, load_enabled, info = snap
        host = self.host
        host.src_path = path
        host.file_label.setText(label)
        host.table.fill(infos)
        host.tools.source_visibility()
        host.btn_load.setEnabled(load_enabled)
        host.src_info.setText(info)

    # ------------------------------------------------------------ 打开/加载
    def add_compare_file(self) -> None:
        """再选一份文件载入为对比数据（形状必须与第一份一致）。"""
        host = self.host
        if len(host.datasets) >= MAX_DATASETS:
            host._error("已达上限", f"最多同时对比 {MAX_DATASETS} 份数据。")
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            host, "添加对比数据", self.dir_hint(),
            "地震数据 (*.sgy *.segy *.su *.npy *.npz *.mat);;所有文件 (*)")
        if path:
            self.open_source(path, reset=False)

    def remove_dataset(self, index=None) -> None:
        """移除当前数据；至少保留一份。"""
        host = self.host
        if len(host.datasets) <= 1:
            return
        idx = host.active if index is None else index
        if not 0 <= idx < len(host.datasets):
            return
        host.recovery.removed_live(idx)
        removed = host.datasets.pop(idx)
        if host.recovery.items:
            host.recovery.sync_rows()
        host.pipeline.pop_base_clim(idx)
        host.active = min(host.active - int(idx < host.active), len(host.datasets) - 1)
        if removed.path and not any(d.path == removed.path for d in host.datasets):
            host.tools.sources.pop(str(removed.path), None)
        self.after_dataset_change()
        host.status.setText(f"已从对比移除 {removed.display_name}。")

    def dir_hint(self) -> str:
        host = self.host
        ds = host.datasets[host.active] if host.datasets else None
        if ds is not None and ds.path:
            return str(Path(ds.path).parent)
        return str(Path.home())

    def open_source(self, path: str, reset: bool) -> bool:
        """列出文件里的变量并载入第一个。

        ``reset=True`` 替换主数据，``False`` 追加为对比数据。返回是否成功载入。
        """
        host = self.host
        if not path or not Path(path).exists():
            host._error("文件不存在", f"找不到 {path}")
            return False
        if not reset and len(host.datasets) >= MAX_DATASETS:
            host._error("已达上限", f"最多同时对比 {MAX_DATASETS} 份数据。")
            return False
        try:
            infos = self.list_variables(path)
        except LoadError as exc:
            host._error("无法读取文件", str(exc))
            return False
        except Exception as exc:                        # pragma: no cover
            host._error("无法读取文件", f"{type(exc).__name__}: {exc}")
            return False

        if not infos:
            return False
        snap = self._source_snapshot()
        host.src_path = path
        p = Path(path)
        host.file_label.setText(f"{p.parent}  ▸  {p.name}")
        host.table.fill(infos)
        host.btn_load.setEnabled(True)
        host.src_info.setText(f"共 {len(infos)} 个可用变量，正在载入第一个…")
        host.status.setText(f"已识别 {len(infos)} 个变量。")
        # 先把要载入的变量定下来（多个变量时才问），再去确认轴序：
        # 这样一次导入只读一次盘，不会出现"先读了第一个、又换一个重读"。
        host.tools.remember_source(path, infos)
        info = self.pick_variable(path, infos)
        if isinstance(info, list):
            self._restore_source(snap)
            return host._import_paths([path], variables=(infos, info))
        if info is None:
            host.status.setText("已取消载入。")
            self._restore_source(snap)
            return False
        try:
            ok = self.load_variable(info.key,
                                    target="reset" if reset else "append")
        except Exception:
            self._restore_source(snap)
            raise
        if not ok:
            self._restore_source(snap)
        return ok

    def pick_variable(self, path: str, infos: list, *, replace=False):
        """多变量文件支持一次选择多项，替换当前数据时仅选一项。

        返回 ``None`` 表示用户取消。**只有一个变量时不弹框** —— 弹一个"只有一个选项"
        的模态框只是多一次点击。
        """
        if not infos:
            return None
        if len(infos) == 1:
            return infos[0]
        dlg = VariableChoiceDialog(Path(path).name, infos, self.host)
        if hasattr(dlg, "configure_source"):
            dlg.configure_source(path, replace)
        self.pause_progress()
        try:
            return dlg.selected() if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted else None
        finally:
            if hasattr(dlg, "deleteLater"):
                dlg.deleteLater()

    def variable_index(self, path, key):
        from .session import recent_id
        uid = recent_id(path, key)
        return next((i for i, d in enumerate(self.host.datasets)
                     if d.path and recent_id(d.path, d.key) == uid), None)

    def locate(self, index):
        h = self.host
        h._on_active_changed(index)
        h.status.notify(f"已定位到数据 {index+1} · {h.datasets[index].key}")
        return True

    def prepare_variables(self, path, infos, items, *, separate=False):
        """Resolve a file's selections once, without loading any of its members."""
        from .batch_import import Selection
        host = self.host
        shared = {}
        choices = []
        for item in items:
            if min(item.shape, default=1) < 1 or item.ndim > 3:
                host._error("无法载入", f"{item.key} 需要非空且不超过三维的数组。")
                return []
            if item.ndim <= 1 or item.roles:
                roles, remember = list(item.roles or ("time",)), False
            else:
                # Explicit per-variable memory wins over this import's shared answer.
                remembered = self.resolve_roles(path, item, silent=True)
                answer = remembered or shared.get(item.shape) or self.resolve_roles(path, item)
                if not answer:
                    return []
                roles, remember = answer
                if not separate and not remembered:
                    shared[item.shape] = answer
            extra = loaders.load_meta(path, item.key)
            scales = tuple(float(extra.get(k) or spin.value()) for k, spin in
                           zip(calibration.FIELDS, (host.spin_dt, host.spin_dx, host.spin_ds)))
            choices.append(Selection(infos, item, roles, scales, remember))
        return choices

    def use_selected(self, replace=False):
        h = self.host
        info = h.table.current_info()
        if info is None or not h.src_path or h._import_busy:
            return False
        existing = self.variable_index(h.src_path, info.key)
        if existing is not None:
            return self.locate(existing)
        if not replace and len(h.datasets) + len(h.recovery.items) >= MAX_DATASETS:
            h.status.notify("已达 4 份，可替换当前数据或在新窗口打开。")
            return False
        return h._import_paths([h.src_path], variables=(h.table.infos(), [info]),
                               replace_current=replace)

    def load_selected_variable(self) -> None:
        self.use_selected(replace=True)

    def load_variable(self, key: str, target: str | None = None) -> bool:
        """载入 ``key`` 变量。

        ``target`` 为 ``"reset"`` 时替换主数据、``"append"`` 时追加为对比数据、
        ``None``（默认）时替换**当前**数据。返回是否成功。
        """
        host = self.host
        if not host.src_path:
            return False
        info = host.table.info_of_key(key)
        if info is None:
            return False
        if len(info.shape) <= 1:
            # 一维/标量：当作一条单道记录载入主界面（只留单道波形面板）。
            vol = self.build_trace_vol(host.src_path, key, info)
        else:
            vol = self.build_variable_vol(host.src_path, key, info)
        if vol is None:
            return False

        if target == "reset":
            return self.install_primary(vol, host.src_path, key)
        if target == "append":
            return self.append_dataset(vol, host.src_path, key)
        return self.replace_active(vol, host.src_path, key)

    def show_variable_values(self, path: str, key: str) -> bool:
        """一维/标量变量：直接把数值列表显示出来（不进体数据）。"""
        host = self.host
        try:
            arr = tasks.run_offthread(lambda ctx: loaders.load_array(path, key), parent=host)
        except tasks.Cancelled:
            return False
        except (LoadError, OSError) as exc:
            host._error("读取失败", str(exc))
            return False
        ArrayViewDialog(f"{Path(path).name}  ▸  {key}", arr, host).exec()
        host.status.setText(f"已查看 {key} 的数值。")
        return True

    def build_trace_vol(self, path: str, key: str, info=None, silent=False) -> SeisVolume | None:
        """把一维/标量变量读成 ``(1, 1, T)`` 的单道体数据（只读，不装配）。"""
        host = self.host
        try:
            arr = self.run_load(path, lambda ctx: np.asarray(loaders.load_array(path, key)).ravel(),
                                 "正在读取单道…")
        except tasks.Cancelled:
            return None
        except LoadError as exc:
            if silent:
                return None
            host._error("读取失败", str(exc))
            return None
        except Exception as exc:                        # pragma: no cover
            if silent:
                return None
            host._error("读取失败", f"{type(exc).__name__}: {exc}")
            return None
        if arr.size == 0:
            if silent:
                return None
            host._error("数据为空", f"变量 {key} 里没有数值。")
            return None
        extra = loaders.load_meta(path, key)
        dt = float(extra.get("dt") or host.spin_dt.value())
        data = arr.reshape(1, 1, -1)
        vol = SeisVolume(name=f"{Path(path).stem}·{key}", data=data, dt=dt,
                          dx=float(host.spin_dx.value()),
                          ds=float(host.spin_ds.value()),
                          meta={**extra.get("meta", {}), "source_roles": ["time"]})
        if np.iscomplexobj(data):
            if silent or not (choice := self._component()):
                return None
            project_volume(vol, choice)
        calibration.describe(vol, "inherited" if host.datasets else "default")
        return vol

    def _component(self):
        self.pause_progress()
        value, ok = QtWidgets.QInputDialog.getItem(
            self.host, "选择复数分量", "显示、分析和图片使用所选分量。\n"
            "转换为 NPY、NPZ 或 MAT 时保留完整复数。", list(COMPONENTS), 0, False)
        return value if ok else None

    def read_volume(self, path: str, key: str, roles, dt: float, dx: float,
                    ds: float, extra: dict) -> SeisVolume:
        """在工作线程里"读数组 + 规范化成 (S,R,T)"，主线程显示进度。

        为什么要挪出去：`.npz`/`.mat` 的读取是几秒级的一次性调用，SEG-Y 整块读更长 ——
        全在主线程跑时窗口会变成"未响应"，用户只能等或强杀。这里复用
        :mod:`seisview.tasks` 的"后台算 + 主线程泵事件"，并提供取消入口。
        """
        clim = self.host.clim_combo.currentData(), self.host.spin_manual.value()

        def work(ctx):
            try:
                return read_samples(path, key, roles, (dt, dx, ds), extra, ctx, ctx.report, clim)
            except ComplexRequired as exc:
                return exc.with_traceback(None)

        result = self.run_load(path, work, "正在读取数据…")
        if isinstance(result, ComplexRequired):
            if extra.get("_silent") or not (choice := self._component()):
                raise tasks.Cancelled()
            # The first pass already put the data into canonical axis order.
            # Apply the chosen component without re-reading a large NPZ or MAT.
            extra = dict(extra, component=choice, _array=result.array)
            original_roles = roles
            roles = ["shot", "recv", "time"]
            vol = self.run_load(path, work, "正在读取复数分量…")
            vol.meta["source_roles"] = list(original_roles)
            return vol
        return result

    def resolve_roles(self, path, info, silent=False):
        host, key = self.host, info.key
        if info.ndim <= 1:
            return ["time"], False
        fingerprint = f"{loaders.file_fingerprint(path)}:{key}"
        remember = False
        if info.roles:
            # SEG-Y/SU：立方体是按道头现搭的，轴序由构造决定，不必再确认
            roles = list(info.roles)
            host.status.setText(f"已按道头分选出 {key}，正在载入…")
        else:
            initial = loaders.get_axis_memory(fingerprint)
            if not initial or len(initial) != len(info.shape):
                initial = None          # 空列表 / 轴数对不上，都算"没记过"
            if silent or (initial and host._import_busy):
                # 静默模式（启动恢复）：有记住的轴序就直接用，没有就跳过这一份
                if initial is None:
                    return None
                roles = list(initial)
            else:
                self.pause_progress()
                answer = ask_axis_order(f"{Path(path).name}  ▸  {key}", info.shape,
                                        initial, host)
                if answer is None:
                    host.status.setText("已取消载入。")
                    return None
                roles, remember = answer
                if len(roles) != len(info.shape):
                    host._error("轴序不完整", "每一个维度都需要指定一个物理含义。")
                    return None

        return roles, remember

    def build_variable_vol(self, path: str, key: str,
                           info=None, silent: bool = False) -> SeisVolume | None:
        """把 ``path`` 里的 ``key`` 读成规范化 (S,R,T) 体数据（只读，不装配）。

        ``silent=True`` 用于**启动时还原上次会话**：一律不弹框 —— 轴序用以前记下的，
        没记过就返回 None（这一份跳过）。启动路径上任何模态框都会把用户堵在那里。
        """
        host = self.host
        if info is None:
            info = host.table.info_of_key(key)
        if info is None:
            return None
        if len(info.shape) <= 1:
            return self.build_trace_vol(path, key, info, silent=silent)
        if len(info.shape) > 3:
            host._error("暂不支持", f"变量 {key} 是 {len(info.shape)} 维，无法载入。")
            return None
        if min(info.shape, default=0) <= 0:
            host._error("数据为空",
                        f"变量 {key} 的形状 {' × '.join(map(str, info.shape))} "
                        "含 0 长度维度，无法载入。")
            return None

        resolved = self.resolve_roles(path, info, silent)
        if resolved is None:
            return None
        roles, remember = resolved

        # SEG-Y 的 dt / 道距来自道头；非 SEG-Y 用界面上的当前值做默认
        extra = loaders.load_meta(path, key)
        dt = float(extra.get("dt") or host.spin_dt.value())
        dx = float(extra.get("dx") or host.spin_dx.value())
        ds = float(extra.get("ds") or host.spin_ds.value())

        # SEG-Y 走不了零拷贝视图时要整块读进内存 —— 先估一下，大了就问一句
        estimate = loaders.load_estimate(path, key)
        if (not silent and estimate is not None and not estimate["lazy"]
                and estimate["bytes"] >= LARGE_LOAD_BYTES):
            self.pause_progress()
            if not host._confirm_large_load(estimate):
                host.status.setText("已取消载入。")
                return None

        try:
            vol = self.read_volume(path, key, roles, dt, dx, ds, dict(extra, _silent=silent))
        except (LoadCancelled, tasks.Cancelled):
            host.status.setText("已取消载入。")
            return None
        except LoadError as exc:
            if silent:
                _LOG.warning("静默载入失败：%s", exc)
                return None
            host._error("载入失败", str(exc))
            return None
        except Exception as exc:                        # pragma: no cover
            if silent:
                _LOG.warning("静默载入失败：%s: %s", type(exc).__name__, exc,
                             exc_info=True)
                return None
            host._error("载入失败", f"{type(exc).__name__}: {exc}")
            return None

        calibration.describe(vol, "inherited" if host.datasets else "default")
        if remember:
            loaders.set_axis_memory(f"{loaders.file_fingerprint(path)}:{key}", roles)
        return vol

    def load_sample(self) -> None:
        host = self.host
        if not host.btn_sample.isEnabled():     # _busy 里的 processEvents 可能重入
            return
        host.btn_sample.setEnabled(False)
        try:
            def generate(ctx):
                from .sample import build_sample_volume
                return build_sample_volume()

            try:
                vol = tasks.run_offthread(generate, parent=host, label="正在准备示例数据…")
            except tasks.Cancelled:
                host.status.setText("已取消载入示例。")
                return
            host.src_path = ""
            host.file_label.setText("示例数据")
            host.table.fill([])
            host.btn_load.setEnabled(False)
            vol.meta["demo_gain"] = 1
            self.install_primary(vol, "", "示例", show_3d=host._show_3d_on_open)
            host.src_info.setText(
                f"示例数据　{vol.ns} 炮 × {vol.nr} 检波点 × {vol.nt} 采样\n"
                f"dt {vol.dt * 1000:g} ms")
            host.status.setText("点剖面查看单道波形，或点「播放」逐炮浏览示例。")
        finally:
            host.btn_sample.setEnabled(True)

    # ------------------------------------------------------------ 清空
    def clear_data(self) -> None:
        """清空数据状态；界面复位交给宿主的 ``_reset_ui_after_clear``。"""
        host = self.host
        host._pick_undo = None
        host.focus_action.setChecked(False)
        host._stop()
        host._drop_analysis()
        host._stop_layout_anim()
        host._stop_all_size_anims()       # 面板/树马上要销毁，别让旧动画继续摸它们
        host.docking.cancel(immediate=True)

        # 清理期间不绘制中间状态。恢复绘制后再启动首页与窗口的同步过渡。
        host.setUpdatesEnabled(False)
        try:
            self._clear_workspace()
        finally:
            host.setUpdatesEnabled(True)
            host.update()
        host.layout_engine.show_home()

    def _clear_workspace(self):
        host = self.host
        host.body_split.hide()
        # 先把每块面板的图 / 叠加曲线 / 提示线 / 读数显式复位，再移除面板与数据。
        # 只依赖 deleteLater 的话，对比多面板 + 缓存的组合下容易留残影。
        for panel in list(host.panels):
            panel.reset_view_state()

        host.datasets = []
        host.active = 0
        host.pipeline.reset()
        host._pick_undo = None
        loaders.clear_caches()
        # 清空数据 = 回到“刚打开”的状态：用户尺寸锚也要一并清掉，
        # 否则窗口会一直保持清空前那个（可能被对比数据撑大的）尺寸。
        host._user_size = None
        host._window_target = None
        host._is_2d = False
        host._is_1d = False
        host._three_auto_closed = False
        host._reset_ui_after_clear()

    # ------------------------------------------------------------ 数据集装配
    @staticmethod
    def default_mode(vol: SeisVolume) -> str:
        """默认落在"成像面积最大"的那一面。"""
        areas = {"shot": vol.nr * vol.nt, "recv": vol.ns * vol.nt,
                 "time": vol.ns * vol.nr}
        return max(areas, key=lambda m: areas[m])

    def install_primary(self, vol: SeisVolume, path: str, key: str,
                        *, show_3d: bool | None = None) -> bool:
        """替换整个数据集为这一份数据。"""
        host = self.host
        if min(vol.shape) <= 0:
            host._error("数据为空", f"形状 {' × '.join(map(str, vol.shape))} "
                                    "含 0 长度维度，无法载入。")
            return False
        first_load = not host.datasets
        if first_load and not host._restoring:
            host._archive_unavailable()
        if path:
            vol.meta["file_version"] = loaders.source_version(path)
        ds = Dataset(vol=vol, path=path, key=key)
        ds.mode = self.default_mode(vol)
        host.section_grid.reset_sources()
        host.datasets = [ds]
        host.active = 0
        host.pipeline.set_base_clims([(-1.0, 1.0)])
        host._recompute_base_clim(0)
        # 刚载入：按数据维度给一次默认排版
        if show_3d is None:
            show_3d = host._show_3d_on_open if path else True
        self.default_view_for(vol, show_3d=show_3d)
        host._is_2d = bool(vol.is_single_shot)
        host._is_1d = bool(vol.is_single_trace)
        # 首次载入不做窗口尺寸动画：空窗口 → 有数据是一次性跳变
        self.after_dataset_change(animate_layout=not first_load)
        return True

    def append_dataset(self, vol: SeisVolume, path: str, key: str) -> bool:
        """追加一份对比数据。

        相容性不再是"三元组必须完全相等"，而是按维度判定（见
        :func:`seisview.volume.compare_plan`）：三维可以和它的二维剖面并排，
        二维可以和单独一道叠波形；只有"连波形都比不了"（时间轴长度都不一样）
        才会被拒绝。
        """
        host = self.host
        if min(vol.shape) <= 0:
            host._error("数据为空", f"形状 {' × '.join(map(str, vol.shape))} "
                                    "含 0 长度维度，无法载入。")
            return False
        if not host.datasets:
            return self.install_primary(vol, path, key)
        reserved = 0 if host._restoring else len(host.recovery.items)
        if len(host.datasets) + reserved >= MAX_DATASETS:
            host._error("已达上限", f"最多同时对比 {MAX_DATASETS} 份数据。" +
                        ("请先恢复或移除待恢复记录。" if reserved else ""))
            return False
        vols = [d.vol for d in host.datasets] + [vol]
        plan = compare_plan(vols)
        if not plan.ok and not self.defer_refresh:
            host._error("无法对比", compare_refusal(vols))
            return False
        if path:
            vol.meta["file_version"] = loaders.source_version(path)
        ds = Dataset(vol=vol, path=path, key=key)
        ds.mode = host.datasets[0].mode
        ds.pos = dict(host.datasets[0].pos)
        ds.clamp_pos()
        host.datasets.append(ds)
        host.active = len(host.datasets) - 1
        host.pipeline.append_base_clim()
        host._recompute_base_clim(host.active)
        self.after_dataset_change()
        if host.section_grid.quad:
            host.status.setText("四图对比　双击标题放大　拖动标题换位")
        else:
            host.status.setText(f"已作为第 {host.active + 1} 份对比数据载入。"
                                f"（{compare_summary(plan, len(vols))}）")
        return True

    def replace_active(self, vol: SeisVolume, path: str, key: str) -> bool:
        """用新变量替换当前数据；形状一致时保留切片位置。"""
        host = self.host
        if min(vol.shape) <= 0:
            host._error("数据为空", f"形状 {' × '.join(map(str, vol.shape))} "
                                    "含 0 长度维度，无法载入。")
            return False
        if not host.datasets:
            return self.install_primary(vol, path, key)
        k = host.active
        old = host.datasets[k]
        if len(host.datasets) > 1:
            # 对比模式下替换：不能只看新旧是否同形，要看**换完之后整组还能不能对比**
            others = [d.vol for i, d in enumerate(host.datasets) if i != k]
            plan = compare_plan(others + [vol])
            if not plan.ok:
                host._error("无法对比",
                            "替换后这份数据与其余数据无法对比。\n"
                            + compare_refusal(others + [vol]))
                return False
        if path:
            vol.meta["file_version"] = loaders.source_version(path)
        ds = Dataset(vol=vol, path=path, key=key)
        if path and Path(path) == Path(old.path) and key == old.key:
            ds.alias = old.alias
        same = tuple(vol.shape) == tuple(old.vol.shape)
        if same:
            ds.mode = old.mode
            ds.pos = {"shot": min(old.pos.get("shot", 0), vol.ns - 1),
                      "recv": min(old.pos.get("recv", 0), vol.nr - 1),
                      "time": min(old.pos.get("time", 0), vol.nt - 1)}
        else:
            ds.mode = self.default_mode(vol)
            if not host.section_grid.quad:
                self.default_view_for(vol, show_3d=host._show_3d_on_open if path else True)
        host.datasets[k] = ds
        host._recompute_base_clim(k)
        self.after_dataset_change()
        return True

    def after_dataset_change(self, animate_layout: bool = True, *, display=None) -> None:
        """数据集合发生变化后统一收尾。"""
        if self.defer_refresh:
            return
        self.host.docking.cancel(immediate=True)
        host = self.host
        host._pick_undo = None
        host.focus_action.setChecked(False)
        host._stop()
        host.tools.pending = None
        host.tools.seek_timer.stop()
        host._stop_layout_anim()
        host._stop_all_size_anims()
        from .motion import Reveal
        host._scale_undo = None
        calibration.share_missing((ds.vol for ds in host.datasets), host.coordinates)
        Reveal.cancel(host.body_split)
        arriving = host.slice_empty.isVisible()
        host._window_target = None
        host._suppress_window_resize = True
        host.setUpdatesEnabled(False)
        try:
            # 兼容性判定放在最前：切片模式键、面板可见性、三维归属都依赖它
            plan = compare_plan([d.vol for d in host.datasets])
            for ds in host.datasets:
                ds.clamp_pos()                 # 低维数据在缺的轴上只能取 0
            host.mode_ctl.set_enabled_keys(set(plan.modes) or {"shot"})
            if plan.modes and host.mode not in plan.modes:
                for ds in host.datasets:
                    ds.mode = plan.primary_mode
            host.mode_ctl.set_value(host.mode)
            self.sync_dimensional_defaults()
            host._rebuild_slice_panels()
            if display is not None:
                from .workbench import apply_display
                apply_display(host, display, relayout=False)
            host._sync_panel_chips()           # 剖面块数圆点跟着**可见块数**走
            host.btn_export.setEnabled(True)
            host.btn_clear.show()
            host.btn_analysis.show()
            if host._analysis is None:
                host._prepare_analysis.start(400)
            host.btn_export.show()
            if host.router:
                host.router.publish([d.path for d in host.datasets])
            host.file_refresh.track()
            if host._pending_entry:
                ds = host.datasets[host.active]
                entry, path = host._pending_entry
                if ds.key == entry.key and Path(ds.path) == Path(path):
                    ds.alias = entry.alias
            host._remember_session()
            host.trace_view.clear()
            if host._content_shown.get("right"):
                host._ensure_view3d()          # 三维数据/面板要显示时才建 GL 控件
            elif (host._gl_async and host.view3d is None and host._primed_view is None
                  and "right" in host._available_panels()
                  and (not host._gl_ready or host.section_grid.quad)):
                host._gl_warmup.start(200)
            if host.view3d is not None:
                host.view3d.set_volume(host.reference_vol)   # 三维永远跟最高维那份
            # 单道视图的读数靠左，避开右上角浮动按钮。
            host.trace_head.setStretch(host.trace_head.indexOf(host.trace_info) - 1, int(bool(plan.modes)))
            host.trace_head.setStretch(host.trace_head.count() - 1, 0 if plan.modes else 1)
            host._sync_gated_controls()
            host._sync_left_empty_hint()
            host._sync_rail()
            host._refresh_all()
            if host.section_grid.quad:
                host.sync_viewports(0)
            host._update_face_info()
            if host.vol.meta.get("summary"):
                host.src_info.setText(calibration.summary(host.vol))
            # Only now are the pane count, saved view, controls and size hints final.
            host._relayout_content(animate=False)
            if not animate_layout and host._window_target is not None:
                host._resize_keeping_anchor(*host._window_target)
                host._ensure_on_screen()
        finally:
            host._suppress_window_resize = False
            host.setUpdatesEnabled(True)
        if arriving:
            # Let the new data show through from frame one. Old sample labels
            # would otherwise be drawn on top of unrelated traces during entry.
            Reveal.tint(host.body_split, style.PANEL, .57, style.MOTION["reveal"])
        if animate_layout:
            host._animate_layout_change()
        host.update()

    def default_view_for(self, vol: SeisVolume | None, *, show_3d: bool = True) -> None:
        """按数据维度给一次默认排版。

        * 一维（单道）：只留单道波形；
        * 三维：根据导入偏好决定是否同时打开三维面板。
        """
        host = self.host
        if vol is not None and vol.is_single_trace:
            host._content_shown = {"slice": False, "trace": True, "right": False}
        elif vol is not None and vol.is_single_shot:
            host._content_shown = {"slice": True, "trace": True, "right": False}
        else:
            host._content_shown = {"slice": True, "trace": True, "right": show_3d}
        host._layout_preset = host._default3_key or "B"
        host._pair_order = list(host._free_pair())
        host._three_auto_closed = False

    def sync_dimensional_defaults(self) -> None:
        """数据维度变化后修正默认可见集合：一维只剩单道，最高维是二维时收起三维。

        混合维度（三维 + 二维、二维 + 一维）一律以**最高维那份**为准 ——
        三维在场时三维面板就该能开；只有二维时收起；只有一维时只留单道。
        低维的对比数据不改变这个判断（它只是不进入剖面/三维区）。
        """
        host = self.host
        ranks = [volume_rank(d.vol) for d in host.datasets]
        if not ranks:
            return
        top = max(ranks)
        one_d = top == 0
        was_trace_only = host._is_1d
        host._is_1d = one_d
        two_d = top <= 1
        if was_trace_only and not one_d:
            host._content_shown.update(slice=True, trace=True)
            host._sync_layout_for_count()
        if one_d:
            host._is_2d = True
            shown = {"slice": False, "trace": True, "right": False}
            if dict(host._content_shown) != shown:
                host._content_shown = shown
                host._sync_layout_for_count()
            return
        if two_d == host._is_2d:
            return
        host._is_2d = two_d
        shown = dict(host._content_shown)
        if two_d:
            if not shown.get("right"):
                return
            shown["right"] = False
            if not any(shown.values()):
                shown["slice"] = True
            host._three_auto_closed = True
        elif host._three_auto_closed:
            shown["right"] = True
            host._three_auto_closed = False
        else:
            return
        host._content_shown = shown
        host._sync_layout_for_count()
