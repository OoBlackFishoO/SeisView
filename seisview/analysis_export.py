"""Export a completed analysis without recomputing it or moving the workspace."""
import csv
import re
import json
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from . import __version__, analysis, calibration, style, tasks
from .analysis_png import PNG_KINDS, save_image, write_png
from .safe_write import staged


def plot_file(path, plots, titles):
    """Draw the current plot viewports while omitting floating controls."""
    widths = [plot.width()*2 for plot in plots]
    size = QtCore.QSize(sum(widths), max(plot.height() for plot in plots)*2+72)
    svg = Path(path).suffix.lower() == ".svg"
    with staged(path) as (draft,):
        if svg:
            target = QtSvg.QSvgGenerator()
            target.setFileName(str(draft))
            target.setSize(size)
            target.setViewBox(QtCore.QRect(QtCore.QPoint(), size))
            target.setTitle(" · ".join(titles))
        else:
            target = QtGui.QImage(size, QtGui.QImage.Format_RGB32)
        painter = QtGui.QPainter(target)
        if not painter.isActive():
            raise OSError("无法创建图像。")
        try:
            painter.fillRect(0, 0, size.width(), size.height(), QtGui.QColor(style.GL_BG))
            x = 0
            for plot, caption, width in zip(plots, titles, widths):
                painter.setPen(QtGui.QColor(style.TEXT))
                font = plot.font()
                font.setPixelSize(24)
                painter.setFont(font)
                painter.drawText(QtCore.QRect(x+18, 0, width-36, 72), QtCore.Qt.AlignCenter,
                                 painter.fontMetrics().elidedText(caption, QtCore.Qt.ElideMiddle, width-36))
                plot.render(painter, QtCore.QRectF(x, 72, width, plot.height()*2))
                x += width
        finally:
            painter.end()
        if not svg and not target.save(str(draft), "PNG"):
            raise OSError("无法写入 PNG。")
        del target


def _completed_field(d):
    panel = d.wavefield
    if (panel.result is None or panel.pending or panel.previewing or d._scrubbing
            or d._ready_generation != d.generation or d._drawn != d.index.value()
            or d.pair.field_active != (panel.comparison is not None)):
        raise ValueError("请等待当前切片的完整分析结果。")
    return panel


def matrix(d):
    from .analysis_dialog import DIFFERENCE
    if d.pair.active:
        _validate(d)
    data, meta = _matrix(d)
    vol = d.difference.sources[d.difference.indices[0]].vol if d.page == DIFFERENCE else d.vol
    if "preset" in calibration.origins(vol):
        meta["scale_sources"] = dict(zip(calibration.FIELDS, calibration.origins(vol)))
    return data, meta


def _component_matrix(d, *, bands=False):
    dx = calibration.axes(d.vol, d.mode)[0]
    meta = dict(source=d.names[d.source.currentIndex()], mode=d.mode, position=int(d._drawn),
                dt=d.dt, dt_unit="s" if d._time_known() else "sample",
                dx=dx or 1, dx_unit="m" if dx else "index", frequency_unit=d.unit,
                normalization="raw", transition="cosine", axes=["sample", "shot" if d.mode == "recv" else "receiver"])
    if bands:
        values = d._spectra[1][0]
        bounds = d.band_grid.bounds
        meta.update(kind="frequency_bands", order=["low", "mid", "high"],
                    band_edges=list(d.band_grid.edges), padding="reflect")
        meta["axes"].insert(0, "band")
    else:
        link = d.links
        if link.component is None:
            raise ValueError("请先选择频带或方向，等待分量预览完成。")
        values, bounds = link.component, link.bounds
        meta.update(operation="exclude" if link.operation.currentIndex() else "keep")
        if link.band.isChecked():
            meta.update(kind="band_filter", band_edges=list(link.limits), padding="reflect")
        else:
            meta.update(kind="fk_filter", padding="zero", detrend="mean per trace",
                        slopes_samples_per_trace=[v if np.isfinite(v) else None for v in link.limits],
                        direction=["", "positive_k", "negative_k", "fan"][link.direction.currentIndex()])
    meta["selection_xy_inclusive"] = list(map(int, bounds))
    if "preset" in calibration.origins(d.vol):
        meta["scale_sources"] = dict(zip(calibration.FIELDS, calibration.origins(d.vol)))
    return values, meta


def _matrix(d):
    from .analysis_dialog import DIFFERENCE, FK, FX, BANDS, WAVEFIELD, DIAGNOSTIC, ZERO_OFFSET
    if not d.result_current():
        raise ValueError("请等待当前切片和标尺的完整分析结果。")
    if d.page == ZERO_OFFSET:
        return d.zero_offset.matrix()
    if d.page == DIAGNOSTIC:
        from .diagnostic_panel import SHOTS
        p = d.diagnostic
        if p.kind == SHOTS:
            raise ValueError("逐炮曲线请使用 CSV 导出。")
        meta = dict(metric=p.metric, unit=p.unit, mode=d.mode, position=int(d._drawn),
                    reference=d.names[d.source.currentIndex()],
                    selection_xy_inclusive=list(map(int, d.selection)),
                    window_samples_traces=list(p.window), boundary="clip", x=p.x.tolist(), y=p.y.tolist(),
                    x_unit="shot" if d.mode == "recv" else "receiver",
                    y_unit="ms" if d._time_known() else "sample",
                    color_limits=list(p.levels), missing="NaN")
        if p.paired:
            meta["target"] = d.names[p.target.currentData()]
            if p.peak is not None:
                meta["reference_abs_peak"] = p.peak
            if p.metric == "ssim":
                meta.update(data_range=2*p.peak, k1=.01, k2=.03, covariance="population")
        if p.metric in ("angle", "slope"):
            meta.update(min_coherence=p.cutoff, positive="time increases to the right",
                        coordinates="sample and trace indices")
        return p.values, meta
    if d.page == WAVEFIELD:
        from .wavefield_panel import PARABOLIC, HYPERBOLIC
        p = _completed_field(d)
        a, b, _, _ = map(int, d.selection)
        channel = "shot" if d.mode == "recv" else "receiver"
        result = p.result
        meta = dict(reference=d.names[d.source.currentIndex()], mode=d.mode, position=d._drawn,
                    selection_xy_inclusive=list(map(int, d.selection)), sampling_ms=p.dt_ms,
                    spacing_m=calibration.axes(d.vol, d.mode)[0], y=p.y.tolist(), x=p.x.tolist(),
                    y_unit="ms" if p.dt_ms else "sample")
        if p.comparison:
            meta.update(target=d.names[d.pair.indices[1]], comparison="B - A",
                        reference_is="A", target_is="B", common_display_limits=list(p.comparison_scale(0)[0]),
                        display_limits=list(p.comparison_scale(2)[0]))
            if p.attributes:
                meta.update(validity="finite in both fields after independent trace gating",
                            missing_traces_definition="no jointly valid sample in selected gate")
                if p.comparison.phase:
                    meta.update(comparison="wrapped B - A", wrap_degrees=[-180, 180],
                                half_turn="retain sign of unwrapped difference")
            else:
                meta.update(value_unit="amplitude", quantity="signed stack difference", normalization="none")
        if p.attributes:
            units = {"envelope": "amplitude", "phase": "degree",
                     "frequency": "Hz" if p.dt_ms else "cycles/sample"}
            meta.update(kind="instantaneous_"+result.kind, axes=["time", channel], x_unit="index",
                        value_unit=units[result.kind], transform="analytic signal on complete trace",
                        masked_value="NaN", missing_traces=result.missing_traces,
                        trace_peak_fraction=result.floor if result.kind != "envelope" else None,
                        display_limits=list(result.levels))
            if result.kind == "frequency":
                meta["derivative"] = "centered phase difference, one-sided at trace endpoints"
            return result.values, meta
        if p.paired:
            meta.update(kind="correlation", target=d.names[p.target.currentData()],
                        axes=["lag", channel], x_unit="index",
                        operation="Pearson r(reference[t], target[t+lag]), finite overlap",
                        lag_samples=p.result.lags.tolist(), positive_lag="target delayed",
                        best_row=p.result.best.tolist(), invalid_best=-1,
                        subsample_lag_samples=[float(v) if np.isfinite(v) else None for v in result.refined],
                        subsample_method="three-point parabolic peak, null if unavailable",
                        gain_at="integer lag, best_row",
                        gain=[float(v) if np.isfinite(v) else None for v in p.result.gain])
            return p.result.coefficient, meta
        if p.radon in (PARABOLIC, HYPERBOLIC):
            meta.update(apex_index=a+result.apex, radius_indices=result.radius,
                        operation="signed mean, linear interpolation, zero padding")
            if p.radon == PARABOLIC:
                meta.update(kind="parabolic_radon", axes=["tau", "edge_moveout"], x_unit=meta["y_unit"],
                            trajectory="t = tau + edge_moveout * ((index-apex_index)/radius_indices)^2",
                            edge_moveout_samples=result.parameters.tolist())
            else:
                meta.update(kind="hyperbolic_radon", axes=["tau", "velocity"], x_unit="m/s",
                            trajectory="t_ms = hypot(tau_ms, 1000*(index-apex_index)*spacing_m/velocity)",
                            time_origin_ms=result.origin_samples * (p.dt_ms or 1.),
                            tau_basis="recording delay" if result.origin_samples else "first sample")
                if p.reference:
                    meta.update(reference_only=True, assumed_spacing_m=p.reference[0],
                                assumed_sampling_ms=p.reference[1]*1000,
                                trajectory=("t_ms = hypot(tau_ms, 1000*(index-apex_index)*assumed_spacing_m/velocity)"
                                            if p.dt_ms else "t_sample = hypot(tau_sample, "
                                            "1000*(index-apex_index)*assumed_spacing_m/(velocity*assumed_sampling_ms))"))
            return result.stack, meta
        meta.update(kind="linear_radon", axes=["tau", "p"], center_index=(a+b)/2,
                    x_unit="ms/km" if p.pitch else "samples/index",
                    slope_samples_per_index=p.result.slopes.tolist(),
                    operation="signed mean at t=tau+p*(x-center), linear interpolation, zero padding")
        return p.result.stack, meta
    if d.page == DIFFERENCE:
        p = d.difference
        i, j = p.indices
        ds = p.sources[i]
        dx, dy = calibration.axes(ds.vol, ds.mode)
        return p.delta, dict(kind="difference", operation="minuend - reference",
                             alignment="index", origin_warning=p.origin_note,
                             header_check="all trace coordinates and timing" if all(
                                 p.sources[n].vol.meta.get("coordinate_digest") for n in (i, j)) else "partial",
                             origins=[{k: p.sources[n].vol.meta.get(k) for k in
                                       ("grid_origin", "delay_ms", "varying_delay")} for n in (i, j)],
                             minuend=d.names[j], reference=d.names[i], mode=ds.mode,
                             position=p.position, axes=list(reversed(p.axes)),
                             sampling_yx=[dy or 1, dx or 1],
                             units_yx=[("m" if ds.mode=="time" else "s") if dy else "index",
                                       "m" if dx else "index"],
                             normalization="raw")
    if d.kind == BANDS:
        return _component_matrix(d, bands=True)
    spec, unit, (axis, xunit) = d.spectrum.sample_data
    dx = calibration.axes(d.vol, d.mode)[0]
    fk = d.kind == FK
    meta = dict(kind="fk" if fk else "cwt" if d.morlet_omega else "stft",
                source=d.names[d.source.currentIndex()],
                mode=d.mode, position=d.index.value(), selection_xy_inclusive=list(d.selection),
                axes=["frequency", "wavenumber" if fk else "time"],
                frequency=spec.freq.tolist(), frequency_unit=unit,
                x=spec.x.tolist(), x_unit=xunit or "sample", x_label=axis,
                dt=d.dt, dt_unit="s" if unit=="Hz" else "sample",
                dx=dx or 1, dx_unit="m" if dx else "index", sources=[d.names[k] for k in d.regions])
    if d.pair.active:
        pair = d.pair.result
        a, b = pair.indices
        meta.update(comparison=pair.operation, value_unit="dB" if pair.operation == "gain" else "amplitude",
                    reference=d.names[a], target=d.names[b], common_peak=pair.peak,
                    formula=pair.formula, normalization="none", valid_bins=pair.valid,
                    display_limits={name: d.pair.scale(pair, i)[0]
                                    for i, name in enumerate(("A", "B", "result"))})
        if pair.operation == "gain":
            meta.update(normalization="20 log10(magnitude_B / magnitude_A)",
                        minimum_db_relative_to_common_peak=-pair.floor_db,
                        missing="NaN if either magnitude is zero or below the common threshold")
    else:
        meta.update(value_unit="dB", normalization="20 log10(amplitude / reference_peak)",
                    peak=spec.peak, reference_peak=max(item.peak for item in d.spectrum.samples),
                    floor_db_relative_to_local_peak=-120)
    if d.kind == FX:
        meta.update(kind="fx", x_unit="index", axes=["frequency", "shot" if d.mode == "recv" else "receiver"],
                    window=["periodic Hann"], window_samples=[d.selection[3]-d.selection[2]+1],
                    detrend="mean per trace", transform="one-sided rfft(time)",
                    per_trace=not d.pair.active and d.per_trace.isChecked())
        if meta["per_trace"]:
            meta.update(normalization="20 log10(amplitude / trace_peak)")
    elif d.morlet_omega:
        _, scales = analysis.morlet_grid(len(spec.x), d.morlet_omega)
        meta.update(wavelet="complex Morlet", omega0=d.morlet_omega,
                    scales_samples=scales.tolist(), edge_margin_samples=(spec.edge/d.dt).tolist(),
                    detrend="mean over selected trace segment", padding="zero", hop_samples=1,
                    transform="analytic zero-mean Morlet, L1 dilation, unit centre gain, one-sided amplitude",
                    frequency_grid="linear, omega0 / (2*pi*scale_samples*dt)")
    else:
        win = list(d.regions[d.source.currentIndex()].shape) if fk else [round(1/(d.dt*spec.freq[1]))]
        meta.update(window=["periodic Hann" if length >= 4 else "rectangular" for length in win],
                    window_samples=win, detrend="mean per trace" if fk else "mean per frame")
        if fk:
            meta["transform"] = "rfft(time), ifft(space), fftshift(space)"
        else:
            meta["hop_samples"] = round((spec.x[1]-spec.x[0])/d.dt)
    return (pair.values if d.pair.active else spec.db), meta


def _validate(d):
    from .analysis_dialog import WAVEFIELD
    if not d.result_current():
        raise ValueError("请等待当前选区的完整分析结果。")
    if d.auto_signal and (d.autocorr is None or d._ready_generation != d.generation
                          or d._scrubbing or d._drawn != d.index.value()):
        raise ValueError("请等待当前道的自相关结果。")
    if d.page == WAVEFIELD:
        _completed_field(d)


def write(d, path, kind):
    from .analysis_dialog import REGION, WAVEFIELD, DIAGNOSTIC
    _validate(d)
    path = Path(path)
    if kind in PNG_KINDS:
        write_png(d, path, kind)
    elif kind == "csv":
        with staged(path) as (draft,), draft.open("w", encoding="utf-8-sig", newline="") as out:
            writer = csv.writer(out)
            if d.page == DIAGNOSTIC:
                writer.writerow(["shot", "relative_l2_percent", "rmse", "pearson_r", "valid_samples"])
                for i, row in enumerate(d.diagnostic.curves):
                    writer.writerow([i, *(v if np.isfinite(v) else "" for v in row[:3]), int(row[3])])
            elif d.page == WAVEFIELD:
                p = d.wavefield
                r = p.result
                writer.writerow(["shot" if d.mode == "recv" else "receiver", "lag_samples",
                                 "lag_ms", "pearson_r", "gain_target_over_reference",
                                 "subsample_lag_samples", "subsample_lag_ms"])
                for i, row in enumerate(r.best):
                    if row < 0:
                        writer.writerow([p.x[i]] + [""]*6)
                    else:
                        estimate = r.refined[i]
                        valid = np.isfinite(estimate)
                        writer.writerow([p.x[i], r.lags[row], p.y[row] if p.dt_ms else "",
                                         r.coefficient[row, i], r.gain[i], estimate if valid else "",
                                         estimate*p.dt_ms if valid and p.dt_ms else ""])
            elif d.auto_signal:
                p = d.autocorr
                writer.writerow(["lag_samples", "lag_ms", "normalized_autocorrelation"])
                for k in p.lags:
                    writer.writerow([k, k*p.step if d._time_known() else "", p.data[abs(k)]])
            elif d.page == REGION:
                writer.writerow(d.table_headers)
                writer.writerows(d.table.export_rows)
            elif d.pair.active:
                pair = d.pair.result
                a, b = pair.indices
                label = {"delta": "magnitude_B_minus_magnitude_A",
                         "residual": "magnitude_of_B_minus_A",
                         "gain": f"gain_B_over_A_dB_floor_minus_{pair.floor_db}_dB"}[pair.operation]
                writer.writerow(["Frequency_Hz" if d.unit == "Hz" else "Frequency_cycles_per_sample",
                                 f"A {d.names[a]}", f"B {d.names[b]}", label])
                writer.writerows((f, x, y, v if np.isfinite(v) else "")
                                 for f, x, y, v in zip(pair.a.freq, pair.a.values, pair.b.values, pair.values))
            else:
                lines, unit = d.spectrum.sample_data
                writer.writerow(["Frequency_Hz" if unit == "Hz" else "Frequency_cycles_per_sample",
                                 *(d.names[i] for i, _, _ in lines)])
                writer.writerows(zip(lines[0][1], *(amp for _, _, amp in lines)))
    elif kind in ("npy", "component_npy"):
        array, meta = matrix(d) if kind == "npy" else _component_matrix(d)
        from .analysis_dialog import DIFFERENCE, DIAGNOSTIC, WAVEFIELD
        primary = d.difference.indices[0] if d.page == DIFFERENCE else d.source.currentIndex()
        slots = [primary]
        if d.page == DIFFERENCE:
            slots = list(d.difference.indices)
        elif d.pair.selecting and d.pair.indices:
            slots = list(d.pair.indices)
        elif d.page == WAVEFIELD and d.wavefield.paired:
            slots.append(d.wavefield.target.currentData())
        elif d.page == DIAGNOSTIC and d.diagnostic.paired:
            slots.append(d.diagnostic.target.currentData())
        meta.update(shape=list(array.shape), dtype=str(array.dtype), app_version=__version__)
        meta["inputs"] = []
        for i in slots:
            ds = d.host.datasets[i]
            v = ds.vol
            meta["inputs"].append(dict(name=ds.display_name, file=Path(ds.path).name if ds.path else None,
                                       variable=ds.key, shape=list(v.shape), component=v.meta.get("complex_component"),
                                       scale_sources=dict(zip(calibration.FIELDS, calibration.origins(v))),
                                       dt_s=calibration.step(v, "time"), dx_m=calibration.step(v, "recv"),
                                       ds_m=calibration.step(v, "shot"), delay_ms=v.meta.get("delay_ms"),
                                       first_trace_xy_m=v.meta.get("grid_origin")))
        with staged(path, path.with_suffix(".json")) as (draft, sidecar):
            with draft.open("wb") as out:
                np.save(out, array, allow_pickle=False)
            sidecar.write_text(json.dumps(meta, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8")
    else:
        d.spectrum._hide_cursor()
        plot_file(path, [d.spectrum], [d.caption])


def suggested_name(d, name):
    from .analysis_dialog import DIFFERENCE, MEASURE, ZERO_OFFSET
    if d.page == DIFFERENCE:
        a, b = d.difference.indices
        ds = d.difference.sources[b]
        mode = ds.mode
        name += f"_{b+1}减{a+1}"
    else:
        ds = d.host.datasets[d.source.currentIndex()]
        mode = d.mode
    stem = ds.alias or (Path(ds.path).stem if ds.path else ds.display_name)
    if (not ds.alias and ds.path and ds.key
            and Path(ds.path).suffix.lower() in (".mat", ".npz") and ds.key != stem):
        stem += "_" + ds.key
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem)[:72].strip(" .")
    if d.page == ZERO_OFFSET:
        return f"{stem}_{name}_全部炮"
    axis = {"shot": "S", "recv": "R", "time": "T"}[mode]
    label, sep, source = name.partition("_数据")
    suffix = ""
    if d.page == MEASURE and len(d.points) == 2:
        suffix = "_" + "_".join(f"{x}-{y}" for x, y in d.points)
    elif d.page != DIFFERENCE:
        x0, x1, y0, y1 = d.selection
        xaxis = "S" if mode == "recv" else "R"
        if d.section.cols > 1 and (d.single or (x0, x1) != (0, d.section.cols-1)):
            suffix += f"_{xaxis}{x0:04d}" + (f"-{x1:04d}" if x0 != x1 else "")
        if (y0, y1) != (0, d.section.rows-1):
            if mode == "time":
                suffix += f"_S{y0:04d}-{y1:04d}"
            elif d._time_known():
                suffix += f"_{y0*d.vol.dt*1000:g}-{y1*d.vol.dt*1000:g}ms"
            else:
                suffix += f"_T{y0:04d}-{y1:04d}"
    from .analysis_dialog import DIAGNOSTIC
    from .diagnostic_panel import SHOTS
    scope = "全部炮" if d.page == DIAGNOSTIC and d.diagnostic.kind == SHOTS else f"{axis}{d.index.value():04d}"
    return f"{stem}_{label}_{scope}{suffix}{sep}{source}"


def free_name(folder, stem, ext):
    """Propose an unused name for the image or both members of a matrix export."""
    candidate = folder / f"{stem}.{ext}"
    n = 1
    while candidate.exists() or (ext == "npy" and candidate.with_suffix(".json").exists()):
        n += 1
        candidate = folder / f"{stem}_{n}.{ext}"
    return candidate


def save(d, kind):
    if not d.ensure_result():
        return
    generation = d.generation
    if kind not in PNG_KINDS:
        _save_as(d, kind, generation, d)
        return

    from .analysis_preview import PngPreview
    try:
        _validate(d)
        preview = PngPreview(d, kind, lambda parent, image: _save_as(
            d, kind, generation, parent, image))
    except (OSError, ValueError, MemoryError) as exc:
        QtWidgets.QMessageBox.warning(d, "无法生成预览", str(exc))
        return
    try:
        preview.exec()
    finally:
        preview.deleteLater()


def _save_as(d, kind, generation, parent, image=None):
    from .analysis_dialog import DIFFERENCE, MEASURE, REGION, WAVEFIELD, DIAGNOSTIC, ZERO_OFFSET
    if d.generation != generation or not d.result_current():
        QtWidgets.QMessageBox.warning(parent, "导出失败", "分析条件已变化，请关闭预览后重新导出。")
        return False
    page = d.page
    name = {MEASURE:"两点测量", REGION:"区域统计", ZERO_OFFSET:"零偏移距剖面",
            DIFFERENCE:"差值对比" if kind == "triple" else "差值"}.get(page)
    if page == DIAGNOSTIC:
        name = d.diagnostic.name + f"_数据{d.source.currentIndex()+1}"
        if d.diagnostic.paired:
            name += f"与{d.diagnostic.target.currentData()+1}"
    if page == WAVEFIELD:
        name = d.wavefield.name
        if d.wavefield.paired:
            name += f"_数据{d.source.currentIndex()+1}与{d.wavefield.target.currentData()+1}"
        elif d.pair.field_active:
            a, b = d.pair.indices
            name += f"_差值_数据{b+1}减{a+1}"
    if not name:
        tf = "时频图_Morlet-CWT" if d.morlet_omega else "时频图_STFT"
        name = ("振幅谱", tf, "f-k谱", "单道自相关", "f-x谱", "频带分解")[d.kind]
        if kind in ("component", "component_npy"):
            name += "_筛选分量"
        if d.pair.active:
            a, b = d.pair.indices
            name += f"_{d.pair.operation.currentText().split()[0]}_数据{a+1}与{b+1}"
        elif d.source.count() > 1 and (d.kind or not d.overlay.isChecked()):
            name += f"_数据{d.source.currentIndex()+1}"
    ext = "png" if kind in PNG_KINDS else "npy" if kind == "component_npy" else kind
    if kind == "attributes":
        name = "全部瞬时属性"
    if kind in ("result", "marked", "combined"):
        tag = {"result": "单图", "marked": "含标记", "combined": "组合图"}[kind]
        title, sep, source = name.partition("_数据")
        name = f"{title}_{tag}{sep}{source}"
    stem = suggested_name(d, name)
    folder = getattr(d, "_export_folder", None)
    default = free_name(folder if folder and folder.is_dir() else Path(d.host._dir_hint()), stem, ext)
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        parent, "导出" + name, str(default), f"{ext.upper()} (*.{ext})")
    if not path:
        return
    dest = Path(path)
    if dest.suffix.lower() != "."+ext:
        dest = Path(path+"."+ext)
        if dest.exists():
            QtWidgets.QMessageBox.warning(parent, "请另选文件名", "目标文件已存在。")
            return
    paths = [dest]
    if ext == "npy":
        paths.append(dest.with_suffix(".json"))
        if paths[1].exists() and QtWidgets.QMessageBox.question(
                parent, "覆盖坐标文件", f"{paths[1].name} 已存在，是否同时覆盖？") != QtWidgets.QMessageBox.Yes:
            return
    if any(ds.path and Path(ds.path).resolve() in [p.resolve() for p in paths] for ds in d.host.datasets):
        QtWidgets.QMessageBox.warning(parent, "请另选文件名", "不能覆盖当前已加载的数据。")
        return
    try:
        if d.generation != generation or not d.result_current():
            raise ValueError("分析条件已变化，请检查当前结果后重新导出。")
        if image is None:
            write(d, dest, kind)
        else:
            _validate(d)
            save_image(d, dest, image, generation, parent=parent)
        d.exported(dest)
        return True
    except tasks.Cancelled:
        return False
    except (OSError, ValueError, MemoryError) as exc:
        QtWidgets.QMessageBox.warning(parent, "导出失败", str(exc))
        return False
