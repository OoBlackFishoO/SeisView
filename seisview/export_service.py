"""导出服务：整卷 / 逐剖面 / 论文用图的对话框编排与进度控制。

业务规则（格式、切片范围、文件名、论文图取数）都在这里；MainWindow 只负责
把按钮与快捷键接过来。
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import export as exporter
from . import calibration, montage, view2d
from .figure_options import (DEFAULT_LINE_STYLES, ExportFigureOptions,
                             FIGURE_TEXT, figure_labels as localize_figure)
from .safe_write import staged
from .volume import SLICE_LABELS
from .export_dialog import ExportDialog

_LOG = logging.getLogger("seisview.export")



def _failure_text(failures: list[tuple[str, BaseException]], made: int) -> str:
    """把批量导出里的失败合成一条消息（逐个弹框会点到手软）。"""
    lines = [f"{len(failures)} 个文件导出失败（成功 {made} 个）："]
    for name, exc in failures[:6]:
        lines.append(f"· {name}：{type(exc).__name__}: {exc}")
    if len(failures) > 6:
        lines.append(f"· 其余 {len(failures) - 6} 个略")
    lines.append("")
    lines.append("写了一半的文件已删除；详细堆栈见日志。")
    return "\n".join(lines)


class ExportService:
    def __init__(self, host) -> None:
        self.host = host

    # ------------------------------------------------------------ 入口
    def open_dialog(self, *, project=None, analysis=None) -> None:
        """打开「导出 / 转换」对话框并按选择执行。"""
        host = self.host
        if not host.datasets:
            host.status.setText("请先打开数据或载入示例，再导出。")
            return
        host.tools.flush_seek()
        playing = host._timer.isActive()
        host._stop()
        entries = [{"label": host._dataset_label(k), "vol": ds.vol, "pos": dict(ds.pos),
                    "display_name": ds.display_name, "hint": ds.hint}
                   for k, ds in enumerate(host.datasets)]
        active_ds = host.datasets[host.active]
        src = Path(active_ds.path) if active_ds.path else None
        if analysis and len(analysis["slots"]) == 1:
            path = host.datasets[analysis["slots"][0]].path
            src = Path(path) if path else None
        dlg = ExportDialog(entries, host.active,
                           src.parent if src else Path.home(),
                           src.stem if src else "seisview_export",
                           line_styles=list(host.line_styles),
                           mode=active_ds.mode,
                           source_path=str(src) if src else "",
                           parent=host)
        initial = self._snapshot()
        dlg.output_paths = lambda: self.output_paths(dlg)
        dlg.snapshot = initial
        dlg.source_paths = [ds.path for ds in host.datasets if ds.path]
        dlg.studio.bind(self.preview_figure, host.render_slots())
        section = analysis is not None or host.active in host.render_slots()
        dlg.content_ctl.set_value("slice_image" if section else "wave_image")
        dlg._on_content()
        try:
            if analysis is not None:
                dlg.sheet.inherit(**analysis)
            if project is not None:
                from .figure_project import apply
                apply(dlg, *project)
            if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                if playing:
                    host._toggle_play()
                host.status.setText("已取消导出。")
                return
            if self._snapshot() != initial:
                host._error("导出已停止", "当前数据或显示参数已改变，请重新打开导出窗口。")
                return
            self.run(dlg)
        finally:
            dlg.deleteLater()

    def run(self, dlg) -> None:
        """带进度与取消地跑一次导出。"""
        host = self.host
        prog = QtWidgets.QProgressDialog("正在导出…", "取消", 0, 100, host)
        prog.setWindowTitle("导出 / 转换")
        prog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(300)
        prog.setAutoClose(False)
        prog.setAutoReset(False)
        prog.setValue(0)
        # 显示值平滑追赶真实目标：算得出的段给真实百分比，算不出的段（序列化）
        # 停在 99% + 确定性文案。全程只增不减、不跳变。
        chaser = {"shown": 0, "target": 0, "text": ""}

        def tick() -> None:
            shown, target = chaser["shown"], chaser["target"]
            if shown >= target:
                return
            step = max(1, int(np.ceil((target - shown) * 0.25)))
            chaser["shown"] = min(target, shown + step)
            prog.setValue(chaser["shown"])

        timer = QtCore.QTimer(prog)
        timer.setInterval(40)
        timer.timeout.connect(tick)
        timer.start()

        def on_progress(frac: float, text: str) -> None:
            pct = int(max(0.0, min(1.0, frac)) * 100)
            chaser["target"] = max(chaser["target"], pct)
            if text != chaser["text"]:
                chaser["text"] = text
                prog.setLabelText(text)
            # 即使百分比没变也要泵事件：序列化写盘期间界面靠这里保持重绘
            QtWidgets.QApplication.processEvents()

        host._stop()
        if dlg.content() in ("wave_image", "wiggle_image"):
            # 线型在导出图对话框里编辑；导出前同步回宿主，保持会话内一致
            host.line_styles = dlg.line_styles()
        try:
            content = dlg.content()
            if content in ("slice_image", "wiggle_image", "wave_image"):
                targets = 1
                if content == "slice_image" and dlg.dataset_scope() == "all" and not montage.selected(dlg):
                    targets = len(self._slice_slots(dlg))
                if targets <= 1:
                    # 单张图无法中途取消，隐藏无效的取消按钮
                    prog.setCancelButton(None)
                made = self.export_figures(
                    dlg, on_progress,
                    prog.wasCanceled if targets > 1 else None)
                timer.stop()
                canceled = prog.wasCanceled() and len(made) < targets
                if not canceled:
                    prog.setValue(100)
                prog.close()
                if canceled:
                    where = f" → {Path(made[0]).parent}" if made else "。"
                    host.status.notify(
                        f"已取消导出：已写出 {len(made)} / {targets} 张图{where}")
                elif content == "wave_image":
                    host.status.notify(f"已导出波形图 → {made[0]}")
                elif content == "wiggle_image":
                    host.status.notify(f"已导出 wiggle 剖面图 → {made[0]}")
                elif made:
                    host.status.notify(
                        f"已导出 {len(made)} 张剖面图 → {Path(made[0]).parent}")
                else:
                    host.status.notify("没有生成任何图片。")
                return
            if content == "slices":
                made = self.export_slices(dlg, on_progress, prog.wasCanceled)
                timer.stop()
                prog.setValue(100)
                prog.close()
                host.status.notify(
                    f"已逐剖面导出 {len(made)} 个 "
                    f"{exporter.LABEL_OF.get(dlg.fmt(), dlg.fmt())} "
                    f"文件 → {dlg.path()}")
                return
            out = exporter.export(dlg.path(), host.vol.matrix, dlg.fmt(),
                                  dt_us=dlg.dt_us(), dx=dlg.dx(), ds=dlg.ds(),
                                  geometry=dlg.geometry_mode(), source=host.datasets[host.active].path,
                                  version=host.vol.meta.get("header_version"),
                                  progress=on_progress, cancel=prog.wasCanceled)
        except exporter.ExportError as exc:
            timer.stop()
            prog.close()
            host._error("导出失败", str(exc))
            return
        except Exception as exc:                            # pragma: no cover
            timer.stop()
            prog.close()
            host._error("导出失败", f"{type(exc).__name__}: {exc}")
            return
        else:
            timer.stop()
            prog.setValue(100)
            prog.close()
            size = Path(out).stat().st_size
            host.status.notify(
                f"已导出 {exporter.LABEL_OF.get(dlg.fmt(), dlg.fmt())} → {out}"
                f"（{size / 1024 ** 2:.1f} MB）")
        finally:
            prog.deleteLater()

    # ------------------------------------------------------------ 逐剖面
    def _snapshot(self):
        h = self.host
        return (h.active, h._display_settings(), tuple(
            (id(d.vol), d.mode, tuple(d.pos.items()), d.vol.dt, d.vol.dx, d.vol.ds)
            for d in h.datasets))

    def _slice_slots(self, dlg):
        slots = self.host.render_slots()
        if not slots:
            raise exporter.ExportError("当前没有可导出的二维剖面。")
        if dlg.dataset_scope() == "all":
            return slots
        single = getattr(getattr(dlg, "sheet", None), "single", None)
        if single and dlg.content() == "slice_image":
            return (single[0],)
        if self.host.active not in slots:
            raise exporter.ExportError("当前数据没有二维剖面，请先选中要导出的面板。")
        return (self.host.active,)

    def _figure_paths(self, dlg):
        base = Path(dlg.path())
        slots = self._slice_slots(dlg)
        for k in slots:
            yield k, (base if len(slots) == 1 else
                      base.with_name(f"{base.stem}_d{k + 1}{base.suffix or ExportDialog.SUFFIX[dlg.fmt()]}"))

    def output_paths(self, dlg):
        """Use the writer's selection and naming rules for conflict checks."""
        if dlg.content() == "slices":
            for ds, a, b, name in self._slice_jobs(dlg):
                if b >= ds.vol.slice_index_range(dlg.slice_axis()):
                    raise exporter.ExportError(f"{ds.display_name} 的片层范围不足，请缩小导出范围。")
                for i in range(a, b + 1):
                    yield Path(dlg.path()) / exporter.slice_name(name, i, exporter.SUFFIX_OF[dlg.fmt()])
            return
        if montage.selected(dlg):
            montage.validate(self.host, dlg)
            yield Path(dlg.path())
            return
        paths = (self._figure_paths(dlg) if dlg.content() == "slice_image"
                 else [(None, Path(dlg.path()))])
        for _, path in paths:
            yield path

    def _slice_jobs(self, dlg):
        host = self.host
        scope_all = dlg.dataset_scope() == "all"
        sel = [k for k in range(len(host.datasets)) if scope_all or k == host.active]
        axis = dlg.slice_axis()
        prefix = dlg.name_prefix()
        multi = len(sel) > 1
        jobs: list[tuple] = []
        for k in sel:
            ds = host.datasets[k]
            if dlg.current_only():
                idx = int(np.clip(ds.pos.get(axis, 0), 0,
                                 ds.vol.slice_index_range(axis) - 1))
                a = b = idx
            else:
                a, b = dlg.slice_range()
                a, b = min(a, b), max(a, b)
            name = prefix if not multi else (f"{prefix}_d{k + 1}" if prefix else f"d{k + 1}")
            jobs.append((ds, a, b, name))
        return jobs

    def export_slices(self, dlg, progress, cancel) -> list[str]:
        jobs = self._slice_jobs(dlg)
        axis = dlg.slice_axis()
        counts = [max(0, b - a + 1) for _ds, a, b, _n in jobs]
        total = max(1, sum(counts))

        made: list[str] = []
        base_count = 0
        for i, (ds, a, b, name) in enumerate(jobs):
            unit = max(1, counts[i])

            def cb(frac, text, base=base_count, unit=unit, i=i):
                progress((base + max(0.0, min(1.0, frac)) * unit) / total,
                         f"数据 {i + 1}：{text}")

            part = exporter.export_slices(
                dlg.path(), ds.vol.matrix, dlg.fmt(), mode=axis, name=name,
                start=a, stop=b, progress=cb, cancel=cancel)
            made.extend(part)
            base_count += unit
        return made

    # ------------------------------------------------------------ 论文用图
    @staticmethod
    def figure_labels(mode: str, language: str = "zh",
                      offset: bool = False) -> tuple[str, str, str]:
        """论文图的坐标轴文字，按所选语言返回（中 / 英）。"""
        return localize_figure(mode, language, offset)

    @staticmethod
    def _data_label(k: int, language: str) -> str:
        return f"{FIGURE_TEXT.get(language, FIGURE_TEXT['zh'])['data']} {k + 1}"

    def _figure_title(self, k: int, dlg, kind: str) -> str:
        """标题完全由用户输入；留空就不画标题。"""
        return self._options_of(dlg).title

    @staticmethod
    def _options_of(dlg) -> ExportFigureOptions:
        fn = getattr(dlg, "figure_options", None)
        return fn() if fn is not None else ExportFigureOptions()

    @staticmethod
    def _styles_of(dlg, host) -> list:
        fn = getattr(dlg, "line_styles", None)
        return list(fn()) if fn is not None else list(host.line_styles)

    def build_slice_plot(self, k: int, dlg, *, quick=False) -> view2d.pg.PlotWidget:
        host = self.host
        ds = host.datasets[k]
        settings = host._display_settings()
        options = self._render_options(dlg, quick)
        single = getattr(getattr(dlg, "sheet", None), "single", None)
        if single and single[0] == k and dlg.dataset_scope() == "active":
            from .panel_links import extent_for
            from .volume import display_face
            _, mode, index, window = single
            img = display_face(ds.vol, mode, index, max_side=1200 if quick else None,
                               agc_window=settings.agc_window_for(mode), window=window)
            clim = dlg.sheet.screen_limits or host._panel_image(k)[1]
            extent, xlabel, ylabel, cbar = extent_for(options, ds.vol, index, window, mode)
        else:
            img, clim = host._panel_image(k, full=not quick)
            extent, xlabel, ylabel, cbar = options.section_axes(ds.vol, ds.mode, ds.pos["shot"])
        if hasattr(dlg, "levels"):
            clim = dlg.levels.resolve(clim, lambda: (
                host._panel_image(i, full=False)[0] for i in self._slice_slots(dlg)))
        if options.xlabel_override is not None:
            xlabel = options.xlabel_override
        if options.ylabel_override is not None:
            ylabel = options.ylabel_override
        # 剖面图永远是密度图；纯 wiggle 走单独的「wiggle 剖面」导出。
        plot = view2d.build_slice_figure(
            img, extent, options.cmap or settings.cmap, clim,
            xlabel, ylabel, invert_y=True,
            colorbar_label=cbar, grid=False,
            options=options, out_fmt=dlg.fmt(),
            title=self._figure_title(k, dlg, "slice"))
        return plot

    def _wiggle_source(self, dlg):
        slots = self.host.render_slots()
        if not slots:
            raise exporter.ExportError("当前没有可叠加的剖面。")
        k = self.host.active if self.host.active in slots else slots[0]
        ds = self.host.datasets[k]
        if not self._overlay(dlg):
            return k
        for j in slots:
            other = self.host.datasets[j]
            if (other.mode != ds.mode or other.vol.extent_of(other.mode) != ds.vol.extent_of(ds.mode)
                    or other.vol.slice_view(other.mode, 0).shape != ds.vol.slice_view(ds.mode, 0).shape
                    or (ds.mode == "shot" and self._options_of(dlg).offset_axis
                        and other.pos["shot"]*other.vol.ds != ds.pos["shot"]*ds.vol.ds)):
                raise exporter.ExportError("剖面方向或采样范围不一致，无法共用波形坐标轴。请改选「仅当前数据」。")
        return k

    @staticmethod
    def _overlay(dlg):
        return not hasattr(dlg, "overlay_enabled") or dlg.overlay_enabled()

    def _legend_name(self, dlg, k, lang):
        return dlg.legend_name(k) if hasattr(dlg, "legend_name") else self._data_label(k, lang)

    def build_wiggle_plot(self, dlg, *, quick=False) -> view2d.pg.PlotWidget:
        """纯 wiggle 剖面：对比模式下把所有数据源叠加在同一张图里。"""
        host = self.host
        options = self._render_options(dlg, quick)
        lang = options.language
        settings = host._display_settings()
        source = self._wiggle_source(dlg)
        active = host.datasets[source]
        extent, xlabel, ylabel, _ = options.section_axes(active.vol, active.mode, active.pos["shot"])
        if options.xlabel_override is not None:
            xlabel = options.xlabel_override
        if options.ylabel_override is not None:
            ylabel = options.ylabel_override
        styles = self._styles_of(dlg, host) or list(DEFAULT_LINE_STYLES)
        # 只叠**能出当前这个面**的数据源：对比组里可能混着低维数据（三维组里的
        # 二维剖面、二维组里的一条道），它们的切面尺寸与这张图对不上，硬叠会错位。
        slots = host.render_slots() if self._overlay(dlg) else (source,)
        sets = [self.figure_wiggle_set(k, line_styles=styles, quick=quick) for k in slots]
        if len(sets) > 1 and not settings.normalize_traces:
            # Independent scales would hide amplitude differences (e.g. A vs 2A).
            scale = max(item[2] for item in sets)
            sets = [(img, limits, scale, pen) for img, limits, _, pen in sets]
        labels = [self._legend_name(dlg, k, lang) for k in slots]
        return view2d.build_wiggle_figure(
            sets[0][0] if sets else np.zeros((1, 1), dtype=np.float32),
            extent, xlabel, ylabel, sets,
            n_traces=settings.wiggle_traces, gain=settings.wiggle_gain,
            invert_y=True,
            labels=labels if len(sets) > 1 else None,
            options=options, out_fmt=dlg.fmt(),
            title=self._figure_title(host.active, dlg, "wiggle"))

    def build_wave_plot(self, dlg, *, quick=False) -> view2d.pg.PlotWidget:
        host = self.host
        options = self._render_options(dlg, quick)
        lang = options.language
        text = FIGURE_TEXT.get(lang, FIGURE_TEXT["zh"])
        styles = self._styles_of(dlg, host) or list(DEFAULT_LINE_STYLES)
        multi = len(host.datasets) > 1
        xlabel = (options.xlabel_override if options.xlabel_override is not None
                  else text["wave_x"])
        if options.xlabel_override is None and not all(calibration.step(d.vol, "time") for d in host.datasets):
            xlabel = "采样点" if lang == "zh" else "Sample index"
        ylabel = (options.ylabel_override if options.ylabel_override is not None
                  else text["wave_y"])
        entries = [(t, amp, styles[k % len(styles)],
                    self._legend_name(dlg, k, lang) if multi else name)
                   for k, (t, amp, _screen_style, name)
                   in enumerate(host._traces()[0]) if self._overlay(dlg) or k == host.active]
        rng = getattr(dlg, "time_range", None)
        return view2d.build_trace_figure(
            entries, xlabel=xlabel, ylabel=ylabel,
            options=options, out_fmt=dlg.fmt(),
            title=self._figure_title(host.active, dlg, "wave"),
            x_range=rng() if rng is not None else None)

    def export_figures(self, dlg, progress, cancel=None) -> list[str]:
        """导出论文用图（白底、物理坐标轴）：剖面图 / wiggle / 波形图。"""
        if dlg.fmt() not in ("png", "svg"):
            raise exporter.ExportError("图像仅支持 PNG 和 SVG。")
        if montage.selected(dlg):
            with staged(dlg.path()) as (path,):
                montage.compose(self.host, dlg, dlg.figure_options(), path=path)
            progress(1.0, "多图排版已完成")
            return [dlg.path()]
        content = dlg.content()
        if content == "wave_image":
            return [self.export_wave_figure(dlg)]
        if content == "wiggle_image":
            return [self.export_wiggle_figure(dlg)]
        return self.export_slice_figures(dlg, progress, cancel)

    def export_slice_figures(self, dlg, progress, cancel=None) -> list[str]:
        """把每份数据的当前剖面重画成一张密度图。"""
        host = self.host
        paths = list(self._figure_paths(dlg))
        options = self._options_of(dlg)
        made: list[str] = []
        failures: list[tuple[str, BaseException]] = []
        count = len(paths)
        for i, (k, out) in enumerate(paths):
            if cancel is not None and cancel():
                break
            names = host._dataset_label(k)
            plot = None
            try:
                plot = self.build_slice_plot(k, dlg)
                with staged(out) as (draft,):
                    marks = dlg.studio.canvas.source_marks(k) if hasattr(dlg, "studio") else ()
                    if marks:
                        montage.annotated_single(plot, dlg, options, draft, marks=marks)
                    else:
                        view2d.export_figure(plot, str(draft), dlg.fmt(), options)
                made.append(str(out))
            except Exception as exc:          # 一张失败不该拖垮整批
                failures.append((names, exc))
                _LOG.warning("剖面图导出失败：%s", names, exc_info=True)
            finally:
                if plot is not None:
                    plot.close()
            progress((i + 1) / count, f"绘制第 {i + 1}/{count} 张图：{names}")
        if failures:                          # 汇总成一条，别逐个弹框
            raise exporter.ExportError(_failure_text(failures, len(made)))
        return made

    def figure_wiggle_set(self, k: int, shared: float | None = None,
                          line_styles=None, *, quick=False) -> tuple:
        """导出图里用的 wiggle 数据组（全分辨率 + 该数据的色标 + 线型）。"""
        host = self.host
        img, clim = host._panel_image(k, full=not quick)
        finite = np.abs(img[np.isfinite(img)]) if img.size else np.empty(0)
        scale = (float(shared) if shared
                 else (float(np.percentile(finite, 99)) if finite.size else 0.0))
        styles = list(line_styles or host.line_styles)
        return (img, clim, scale or 1.0, styles[k % len(styles)])

    def export_wave_figure(self, dlg) -> str:
        """把当前单道波形重画成一张论文图（白底、无网格、坐标轴带单位、带图例）。"""
        plot = self.build_wave_plot(dlg)
        out = str(dlg.path())
        try:
            with staged(out) as (draft,):
                view2d.export_figure(plot, str(draft), dlg.fmt(), self._options_of(dlg))
        except Exception as exc:
            _LOG.warning("波形图导出失败：%s", exc, exc_info=True)
            raise
        finally:
            plot.close()
        return out

    def export_wiggle_figure(self, dlg) -> str:
        """纯 wiggle 剖面导出（对比模式叠加为一张）。"""
        plot = self.build_wiggle_plot(dlg)
        out = str(dlg.path())
        try:
            with staged(out) as (draft,):
                view2d.export_figure(plot, str(draft), dlg.fmt(), self._options_of(dlg))
        except Exception as exc:
            _LOG.warning("wiggle 剖面导出失败：%s", exc, exc_info=True)
            raise
        finally:
            plot.close()
        return out

    def _render_options(self, dlg, quick: bool) -> ExportFigureOptions:
        options = self._options_of(dlg)
        if not quick:
            return options
        # Bound interactive redraws even for 500 mm / 600 DPI print layouts.
        canvas = getattr(getattr(dlg, "studio", None), "canvas", None)
        limit = getattr(canvas, "proof_limit", 1200)
        dpi = min(options.dpi, int(limit * 25.4 / max(options.width_mm, options.height_mm)))
        return replace(options, dpi=dpi)

    def preview_figure(self, dlg, *, quick=False) -> QtGui.QImage:
        """Quick proof uses display resolution. Full preview uses the export path."""
        if hasattr(dlg, "snapshot") and self._snapshot() != dlg.snapshot:
            raise exporter.ExportError("当前数据或显示参数已改变，请重新打开导出窗口。")
        content = dlg.content()
        options = self._render_options(dlg, quick)
        if montage.selected(dlg):
            return montage.compose(self.host, dlg, options, quick=quick)
        if content == "wave_image":
            plot = self.build_wave_plot(dlg, quick=quick)
        elif content == "wiggle_image":
            plot = self.build_wiggle_plot(dlg, quick=quick)
        else:
            slots = self._slice_slots(dlg)
            selected = getattr(getattr(dlg, "studio", None), "source_index", None)
            k = selected if selected in slots else self.host.active
            plot = self.build_slice_plot(k if k in slots else slots[0], dlg, quick=quick)
        try:
            canvas = getattr(getattr(dlg, "studio", None), "canvas", None)
            if not quick and canvas is not None and canvas.marks:
                return montage.annotated_single(plot, dlg, options)
            image = view2d.render_figure_image(plot, options)
            if quick and content == "slice_image" and canvas is not None and canvas.context:
                page = QtCore.QRectF(0, 0, *options.pixel_size())
                montage.annotate(None, plot, page, dlg, options, 0, True)
            return image
        finally:
            plot.close()
            plot.deleteLater()
