"""Turn a completed analysis into a self-contained PNG without grabbing widgets."""
from functools import partial

import numpy as np
from PySide6.QtCore import Qt

from . import analysis, calibration, render, style, tasks
from .analysis_canvas import Panel, Sheet, Stroke, Table, draw_labels, paint_layers
from .safe_write import staged
from .volume import display_face
from .wavefield import instantaneous

PNG_KINDS = {"png", "result", "combined", "marked", "triple", "attributes", "component"}
ATTRIBUTES = ("envelope", "phase", "frequency")
PATTERNS = (Qt.SolidLine, Qt.DashLine, Qt.DotLine, Qt.DashDotLine)
GOLD, GREEN, ORANGE = "#ffcf47", "#00d699", "#ff952c"


def png_option(d, name):
    key = "_png_"+name
    if not hasattr(d, key):
        setattr(d, key, d.host._settings.value("analysis/png_"+name, False, type=bool))
    return getattr(d, key)


def _metadata(vol, mode, position, bounds=None):
    label = {"shot": "炮号", "recv": "检波点", "time": "时间切片"}[mode]
    parts = [f"{label} {position}"]
    known = calibration.step(vol, "time")
    step = float(vol.dt)*1000 if known and mode != "time" else None
    xlabel = "炮号" if mode == "recv" else "道号"
    ylabel = "炮号" if mode == "time" else "时间 (ms)" if step else "采样点"
    if bounds is not None:
        a, b, c, e = bounds
        parts.append(f"{xlabel} {a}" + (f"–{b}" if b != a else ""))
        parts.append(f"{c*step:g}–{e*step:g} ms" if step else f"{ylabel} {c}–{e}")
    dx, dy = calibration.axes(vol, mode)
    dt_src, dx_src, ds_src = calibration.origins(vol)
    if step:
        parts.append(f"Δt {step:g} ms" + ("（预设）" if dt_src == "preset" else ""))
    if dx and (bounds is None or bounds[0] != bounds[1]):
        source = ds_src if mode == "recv" else dx_src
        parts.append(f"{'炮距' if mode == 'recv' else '道距'} {dx:g} m" + ("（预设）" if source == "preset" else ""))
    if mode == "time" and dy:
        parts.append(f"炮距 {dy:g} m" + ("（预设）" if ds_src == "preset" else ""))
    return "     ·     ".join(parts), (xlabel, ylabel, step)


def _curve(title, xlabel, ylabel, strokes, limits=None):
    x0 = min(s.x[0] for s in strokes)
    x1 = max(s.x[-1] for s in strokes)
    if x0 == x1:
        x0, x1 = x0-.5, x1+.5
    if limits is None:
        lo = min(np.min(s.y, initial=0., where=np.isfinite(s.y)) for s in strokes)
        hi = max(np.max(s.y, initial=0., where=np.isfinite(s.y)) for s in strokes)
        margin = (float(hi)-float(lo) or 1.)*.07
        limits = hi+margin, lo-margin
    return Panel(title, xlabel, ylabel, (x0, x1, *limits), strokes=strokes)


def _heat(title, xlabel, ylabel, x, y, values, levels, palette, unit, **kw):
    dx = (x[-1]-x[0])/(len(x)-1) if len(x) > 1 else 1.
    dy = (y[-1]-y[0])/(len(y)-1) if len(y) > 1 else 1.
    return Panel(title, xlabel, ylabel, (x[0]-dx/2, x[-1]+dx/2, y[0]-dy/2, y[-1]+dy/2),
                 values, tuple(levels), palette, unit, **kw)


def _use_view(panel, plot):
    """Export the zoomed result, rounding heatmap bounds out to whole bins."""
    (left, right), (low, high) = plot.vb.viewRange()
    if np.allclose(plot.full, ((left, right), (low, high)), atol=1.e-12, rtol=1.e-8):
        return
    x0, x1, y0, y1 = panel.bounds
    if panel.values is None:
        left, right = max(x0, left), min(x1, right)
        if left < right and high > low:
            panel.bounds = left, right, high, low
        return

    def indices(start, end, lo, hi, count):
        scale = (end-start)/count
        u, v = sorted(((lo-start)/scale, (hi-start)/scale))
        first = int(np.clip(np.floor(u+1.e-8), 0, count-1))
        stop = int(np.clip(np.ceil(v-1.e-8), first+1, count))
        return slice(first, stop), start+first*scale, start+stop*scale

    rows, cols = panel.values.shape
    xs, left, right = indices(x0, x1, left, right, cols)
    ys, top, bottom = indices(y0, y1, low, high, rows)
    panel.values = panel.values[ys, xs]
    panel.bounds = left, right, top, bottom


def _mark(item, curve, color=GOLD, symbol="ring", scale=1.):
    x, y = curve.getData()
    if x is not None and len(x):
        item.strokes.append(Stroke(x, y*scale, color, symbol=symbol, outline=True))


def _wave(title, values, start, axes, color, seconds=False):
    _, ylabel, step = axes
    if seconds and step:
        ylabel, step = "时间 (s)", step/1000
    x = (np.arange(len(values))+start)*(step or 1.)
    return _curve(title, ylabel, "振幅", [Stroke(x, values, color)])


def _section(d, axes, title, index, *, crop=False, marked=False, trace=None):
    xlabel, ylabel, step = axes
    a, b, c, e = d.selection
    rows, cols = d.face.shape
    left, right, top, bottom = (a, b, c, e) if crop else (0, cols-1, 0, rows-1)
    vol = d.host.datasets[index].vol
    if left == right:
        raw = vol.slice_view(d.mode, d._drawn)[top:bottom+1, left]
        return _wave(title, raw, top, axes, "#0a94a3")
    settings = d.host._display_settings()
    agc = settings.agc_window_for(d.mode)
    values = partial(display_face, vol, d.mode, d._drawn, max_side=3200, agc_window=agc,
                     window=(left, right, top, bottom))
    dy = step or 1.
    item = Panel(title, xlabel, ylabel, (left-.5, right+.5, (top-.5)*dy, (bottom+.5)*dy),
                 values, tuple(d.host._clim), settings.cmap, "AGC" if agc is not None else "振幅",
                 integer_x=True, integer_y=not step)
    if marked:
        if a != b and (a, b, c, e) != (left, right, top, bottom):
            item.strokes.append(Stroke([a-.5, b+.5, b+.5, a-.5, a-.5],
                                       np.array([c-.5, c-.5, e+.5, e+.5, c-.5])*dy,
                                       ORANGE, outline=True))
        if trace is not None:
            item.strokes.append(Stroke([trace, trace], [(c-.5)*dy, (e+.5)*dy], GREEN,
                                       outline=True))
    return item


def _difference(d, sheet, kind):
    p = d.difference
    i, j = p.indices
    ds = p.sources[i]
    sheet.title = "差值分析 · 仅按索引，基准不同" if p.origin_note else "差值分析"
    sheet.source = (f"A   {d.source_names[i]}", f"B   {d.source_names[j]}")
    sheet.footer, (xlabel, ylabel, step) = _metadata(ds.vol, ds.mode, p.position)
    rows, cols = p.arrays[0].shape
    (x0, x1), (y0, y1) = p.views[0].viewRange()
    a, b = max(0, int(x0)), min(cols, int(np.ceil(x1)))
    c, e = max(0, int(y0)), min(rows, int(np.ceil(y1)))
    dy = step or 1.
    bounds = a-.5, b-.5, (c-.5)*dy, (e-.5)*dy
    triple = kind in ("triple", "combined")
    sheet.layout = "triple" if triple else "portrait"
    for k in ((0, 1, 2) if triple else (2,)):
        title = ("A", "B", "B − A")[k]
        levels = p.bar.levels if k == 2 else p.original_levels
        sheet.panels.append(Panel(title, xlabel, ylabel, bounds, p.arrays[k][c:e, a:b],
                                  tuple(levels), p.cmap, "振幅", integer_x=True,
                                  integer_y=not step))


def _table(d, sheet, axes, measure):
    rows = [[d.table.item(i, j).text() for j in range(d.table.columnCount())]
            for i in range(d.table.rowCount())]
    index = d.source.currentIndex()
    if measure:
        sheet.title, sheet.layout = "两点测量", "pair"
        section = _section(d, axes, "", index)
        x, y = np.array(d.points).T
        if d.section.wave:
            x, y = y*(axes[2] or 1.), d.face[y, x]
        else:
            y = y*(axes[2] or 1.)
        section.strokes.extend([Stroke(x, y, ORANGE, outline=True),
                                Stroke(x[:1], y[:1], GREEN, symbol="peak", outline=True),
                                Stroke(x[1:], y[1:], ORANGE, symbol="peak", outline=True)])
        sheet.note = "起点（绿）     ·     终点（橙）"
        sheet.panels = [section, Table(d.table_headers, rows)]
    else:
        sheet.title, sheet.layout = "区域统计", "table"
        indices = tuple(d.regions)
        sheet.source = tuple(d.names[k] for k in indices)
        sheet.panels = [Table(d.table_headers, rows, indices.index(index)+1, indices)]


def _sections(d, sheet, bands):
    if bands:
        grid = d.band_grid
        sheet.title, sheet.layout = "频带分解", "grid"
        bounds = grid.bounds
        titles, values, limits, cmap = grid.titles, grid.maps, grid.limits, grid.cmap
        sheet.note = "统一色标" if grid.common.isChecked() else "各图独立色标"
    else:
        link = d.links
        if link.component is None:
            raise ValueError("请等待分量预览完成。")
        bounds = link.bounds
        a, b, c, e = bounds
        sheet.title, sheet.layout = ("频带筛选" if link.band.isChecked() else "f-k 分量"), "pair"
        titles = ("原始剖面", link.description)
        values = (d.face[c:e+1, a:b+1], link.component)
        cmap = d.host._display_settings().cmap
        limits = [tuple(d.host._clim)]*2
    sheet.footer, (xlabel, ylabel, step) = _metadata(d.vol, d.mode, d._drawn, bounds)
    a, b, c, e = bounds
    x, y = np.arange(a, b+1), np.arange(c, e+1)*(step or 1.)
    for title, image, levels in zip(titles, values, limits):
        sheet.panels.append(_heat(title, xlabel, ylabel, x, y, image, levels, cmap, "振幅",
                                  integer_x=True, integer_y=not step))


def _spectral_pair(d, sheet, kind):
    from .analysis_dialog import AMPLITUDE, TIME_FREQ
    pair = d.pair.result
    a, b = pair.indices
    name = d.kinds.checkedButton().text()
    if d.kind == TIME_FREQ:
        name = "Morlet CWT" if d.morlet_omega else "STFT"
        sheet.footer += (f"     ·     ω₀ {d.morlet_omega}" if d.morlet_omega else
                         f"     ·     {round(1/(d.dt*pair.a.freq[1]))} 点窗")
    sheet.title = name
    sheet.source = f"A  {d.names[a]}", f"B  {d.names[b]}"
    sheet.note = pair.formula
    if pair.operation == "gain":
        sheet.note += f"     ·     门限 −{pair.floor_db} dB     ·     有效 {pair.valid/pair.values.size:.1%}"
        if d.kind != AMPLITUDE and pair.valid < pair.values.size:
            sheet.note += "     ·     灰色低于门限"
    single = kind == "result"
    sheet.layout = "single" if single else "triple"
    labels = ("A", "B", d.pair.operation.currentText().split()[0])
    frequency = f"频率 ({d.unit})"
    for i in ((2,) if single else (0, 1, 2)):
        values = pair.array(i)
        levels, palette, ylabel = d.pair.scale(pair, i)
        if d.kind == AMPLITUDE:
            if i == 2 and pair.operation == "gain":
                limit = pair.limit or 1.
                levels = -limit, limit
            limits = levels[1]*1.1, levels[0]*1.1
            panel = _curve(labels[i], frequency, ylabel, [Stroke(pair.a.freq, values, (a, b, 0)[i])],
                           limits)
            points = pair.singletons() if i == 2 else None
            if points is not None and len(points):
                panel.strokes.append(Stroke(pair.a.freq[points], values[points], 0, symbol="dot"))
            # All plots share the selected frequency interval. The result may
            # use a signed scale or dB, so don't apply its ordinate to A and B.
            _use_view(panel, d.spectrum)
            if (i == 2) != (d.pair.views.checkedId() == 2):
                panel.bounds = (*panel.bounds[:2], *limits)
        else:
            axis, unit = d.spectrum.sample_data[2]
            label = f"{axis} ({unit})" if unit else axis
            panel = _heat(labels[i], label, frequency, pair.a.x, pair.a.freq[::-1],
                          values[::-1], levels, palette, ylabel)
            if i == 2 and pair.operation == "gain":
                panel.missing_color = render.GAIN_GAP
            _use_view(panel, d.spectrum)
        sheet.panels.append(panel)


def _spectrum(d, sheet, axes, kind):
    from .analysis_dialog import AMPLITUDE, TIME_FREQ, FX, FK, BANDS
    if d.pair.active:
        return _spectral_pair(d, sheet, kind)
    if d.kind == BANDS or kind == "component":
        return _sections(d, sheet, d.kind == BANDS)
    index = d.source.currentIndex()
    a, b, c, e = d.selection
    single = kind == "result"
    if d.auto_signal:
        p = d.autocorr
        sheet.title = "单道自相关"
        lag = _curve("", f"延迟 ({p.unit})", "自相关系数",
                     [Stroke(p.lags*p.step, p.data[np.abs(p.lags)], 0)],
                     (1.1, -1.1))
        _mark(lag, p.peaks, symbol="peak")
        _mark(lag, p.mirror, "#a6b7c9", "dot")
        _use_view(lag, p.plot)
        x, y = p.peaks.getData()
        if x is not None and len(x):
            sheet.note = f"非零正峰  {x[0]:g} {p.unit}     ·     自相关 {y[0]:.4g}"
        if kind == "marked":
            _mark(lag, p.marker, GREEN)
            x, y = p.marker.getData()
            if x is not None and len(x):
                sheet.note = f"延迟 {x[0]:g} {p.unit}     ·     自相关 {y[0]:.4g}"
        if not single:
            sheet.layout = "stack"
            wave = _curve("", axes[1], "振幅", [Stroke(*p.raw_line.getData(), 0)])
            _use_view(wave, p.raw)
            sheet.panels.append(wave)
        sheet.panels.append(lag)
        return
    if d.kind == AMPLITUDE:
        lines, unit = d.spectrum.sample_data
        sheet.title = "振幅谱" if a == b else "平均振幅谱"
        strokes = [Stroke(x, y, i, d.names[i] if len(lines) > 1 else "",
                          PATTERNS[i], key=f"数据 {i+1}") for i, x, y in lines]
        result = _curve("", f"频率 ({unit})", "振幅", strokes)
        _use_view(result, d.spectrum)
        if kind in ("combined", "marked"):
            sheet.layout = "pair"
            if len(lines) > 1:
                sheet.note = f"{'波形' if a == b else '剖面'}取自数据 {index+1}"
            if a == b:
                section = _wave("", d.face[c:e+1, a], c, axes, index)
                sheet.layout = "stack"
            else:
                section = _section(d, axes, "", index, crop=kind != "marked",
                                   marked=kind == "marked")
            sheet.panels.append(section)
    else:
        spec, unit, axis = d.spectrum.sample_data
        time_frequency = d.kind == TIME_FREQ
        sheet.title = "f-x 谱" if d.kind == FX else "f-k 谱"
        if d.kind == FX and d.per_trace.isChecked():
            sheet.note = "逐道峰值归一化"
        if time_frequency:
            sheet.title = "Morlet CWT" if d.morlet_omega else "STFT"
            if d.morlet_omega:
                sheet.footer += f"     ·     ω₀ {d.morlet_omega}"
        label = f"{axis[0]} ({axis[1]})" if axis[1] else axis[0]
        result = _heat("", label, f"频率 ({unit})",
                       spec.x, spec.freq[::-1], spec.db[::-1], (-d.db.currentData(), 0),
                       "viridis", "dB")
        full_x = result.bounds[:2]
        _use_view(result, d.spectrum)
        if len(d.spectrum.samples) > 1:
            sheet.note = "0 dB 为共同峰值"
        if not single and time_frequency:
            sheet.layout = "timefreq"
            wave = _wave("", d.face[c:e+1, a], c, axes, 0, seconds=True)
            # STFT samples are window centres. Keep the unsampled edges blank.
            if not d.morlet_omega and np.allclose(result.bounds[:2], full_x):
                result.image_x = result.bounds[:2]
                result.bounds = (*wave.bounds[:2], *result.bounds[2:])
            else:
                wave.bounds = (*result.bounds[:2], *wave.bounds[2:])
            sheet.panels.append(wave)
        elif not single:
            sheet.layout = "pair"
            section = _section(d, axes, "", index, crop=kind != "marked",
                               marked=kind == "marked", trace=d.trace if d.kind == FX else None)
            if kind == "marked":
                if d.kind == FX:
                    result.strokes.append(Stroke([d.trace, d.trace], result.bounds[2:], GREEN, outline=True))
                elif d.kind == FK and d.links.pinned is not None:
                    _mark(result, d.links.marker, ORANGE)
                    _mark(section, d.links.guide, ORANGE, symbol="", scale=axes[2] or 1.)
                    sheet.note = d.summary.text()
                elif d.kind == FK and d.links.fan is not None:
                    poly = d.links.fan_shape.path().toFillPolygon()
                    result.strokes.append(Stroke([p.x() for p in poly], [p.y() for p in poly], ORANGE, outline=True))
            sheet.panels.append(section)
    sheet.panels.append(result)


def _correlation(d, sheet, axes, kind):
    from .correlation_view import ridge_data
    p = d.wavefield
    v = p.pair_view
    i, j = d.source.currentIndex(), p.target.currentData()
    sheet.source = (f"A   {d.source_names[i]}", f"B   {d.source_names[j]}")
    result = _heat("", axes[0], f"时移 B − A ({p.t_unit})", p.x, p.y,
                   p.result.coefficient, (-1., 1.), "seismic", "r", integer_x=True)
    _use_view(result, p.plot)
    mode = v.mode.currentIndex()
    if mode != 3:
        line = mode == 2 or (mode == 0 and len(p.x) > 100)
        x, y, join, visible, faint = ridge_data(p.result, p.x, p.y, p.dt_ms or 1.,
                                                v.threshold.value(), line, not line)
        if line and join.any():
            breaks = np.flatnonzero(~join)+1
            result.strokes.append(Stroke(np.insert(x.astype(float), breaks, np.nan),
                                         np.insert(y, breaks, np.nan), GOLD, outline=True))
        result.strokes.append(Stroke(x[visible], y[visible], GOLD, symbol="dot", outline=True))
        result.strokes.append(Stroke(x[faint], y[faint], "#997a7f87", symbol="dot"))
        sheet.footer += f"     ·     |r| ≥ {v.threshold.value():g}"
    marked = kind == "marked"
    if kind != "result":
        sheet.layout = "triple"
        for index, name in ((i, "A"), (j, "B")):
            sheet.panels.append(_section(d, axes, name, index,
                                         crop=not marked, marked=marked, trace=v.selected_channel))
    sheet.panels.append(result)
    expanded = v.expand.isChecked() and v.pick is not None and kind != "result"
    if (marked or expanded) and v.pick is not None:
        _mark(result, p.marker, GREEN)
        channel, delay = v.pick
        sheet.note = f"{axes[0]} {channel}"
        if delay is not None:
            col = int(channel-p.x[0])
            row = p.result.best[col]
            sheet.note += (f"     ·     时移 {delay*(p.dt_ms or 1.):+.5g} {p.t_unit}"
                           f"     ·     r {p.result.coefficient[row, col]:+.3f}"
                           f"     ·     增益 {p.result.gain[col]:+.3g}")
            if abs(p.result.lags[row]) == p.lag.value():
                sheet.note += "（时移达上限）"
        else:
            sheet.note += "     ·     时移无效"
    if expanded:
        aligned = v.align.isChecked() and v.pick[1] is not None
        if aligned:
            sheet.note += "     ·     B 已对齐"
        keys = ("A", "B（对齐）" if aligned else "B")
        lines = [Stroke(*curve.getData(), k, label, PATTERNS[k], key=key)
                 for k, key, label, curve in zip((i, j), keys, sheet.source, v.traces)]
        sheet.panels.append(_curve("", axes[1], "振幅", lines))
        sheet.layout = "pair_trace"


def _attribute_curve(title, axis, unit, x, y, color, phase):
    return _curve(title, axis, unit, [Stroke(x, y, color, phase=phase)],
                  limits=(190., -190.) if phase else None)


def _attribute(result, axes, x, y):
    unit = {"envelope": "包络", "phase": "相位 (°)",
            "frequency": "频率 (Hz)" if axes[2] else "频率 (周/点)"}
    palette = {"envelope": "viridis", "phase": "phase", "frequency": "seismic"}
    key = result.kind
    if len(x) == 1:
        return _attribute_curve("", axes[1], unit[key], y, result.values[:, 0], 0, key == "phase")
    return _heat("", axes[0], axes[1], x, y, result.values,
                 result.levels, palette[key], unit[key], integer_x=True, integer_y=not axes[2],
                 missing_color=render.GATED_COLOR)


def _field_comparison(d, sheet, axes, kind):
    p = d.wavefield
    pair = p.comparison
    if pair is None or not d.result_current():
        raise ValueError("请等待两份数据的完整对比结果。")
    a, b = d.pair.indices
    sheet.source = f"A  {d.names[a]}", f"B  {d.names[b]}"
    sheet.layout = "single" if kind == "result" else "triple"
    sheet.note = "差值 B − A"
    labels = ("A", "B", "B − A")
    if p.attributes:
        attr = pair.delta
        unit = {"envelope": "包络", "phase": "相位 (°)",
                "frequency": "频率 (Hz)" if axes[2] else "频率 (周/点)"}[attr.kind]
        if pair.phase:
            sheet.note = "最短相位差 B − A（±180°）"
        if attr.kind != "envelope":
            sheet.note += f"     ·     逐道门限 {attr.floor:.0%}"
        if np.isnan(attr.values).any():
            sheet.note += "     ·     " + ("无效采样留空" if len(p.x) == 1 else "灰色为无效采样")
    else:
        xlabel = (f"p ({p.p_unit})", f"边缘时差 Δt ({p.t_unit})", p.velocity_label + " (m/s)")[p.radon]
        sheet.note = "带符号叠加振幅 B − A"
        if p.reference:
            sheet.footer += f"     ·     参考 Δt {p.reference[1]*1000:g} ms，Δx {p.reference[0]:g} m，仅看形态"
        if p.radon:
            sheet.footer += f"     ·     顶点{p.axis}号 {p.apex.value():g}"
            if p.radon == 2 and p.delay_ms:
                sheet.footer += f"    ·    起点 {p.result.origin_samples*(p.dt_ms or 1):g} ms"
    for i in ((2,) if kind == "result" else (0, 1, 2)):
        levels, palette = p.comparison_scale(i)
        values = pair.values(i)
        if p.attributes and len(p.x) == 1:
            panel = _attribute_curve(labels[i], axes[1], unit, p.y, values[:, 0], (a, b, 0)[i], pair.phase)
            # Channel images become time curves. Only transfer the time zoom.
            lo, hi = p.plot.vb.viewRange()[1]
            left, right = max(panel.bounds[0], lo), min(panel.bounds[1], hi)
            if left < right:
                panel.bounds = left, right, *panel.bounds[2:]
        else:
            if p.attributes:
                panel = _heat(labels[i], axes[0], axes[1], p.x, p.y, values, levels, palette,
                              unit, integer_x=True, integer_y=not axes[2], missing_color=render.GATED_COLOR)
            else:
                panel = _heat(labels[i], xlabel, f"τ ({p.t_unit})", p.x, p.y, values,
                              levels, palette, "振幅")
            _use_view(panel, p.plot)
        sheet.panels.append(panel)
    if p.attributes and len(p.x) == 1 and kind != "result":
        first, second = sheet.panels[:2]
        bounds = first.bounds
        first.bounds = second.bounds = (*bounds[:2], max(bounds[2], second.bounds[2]),
                                         min(bounds[3], second.bounds[3]))


def _field(d, sheet, axes, kind):
    p = d.wavefield
    sheet.title = p.name
    if d.pair.field_active:
        return _field_comparison(d, sheet, axes, kind)
    if p.paired:
        _correlation(d, sheet, axes, kind)
        return
    marked = kind == "marked"
    if kind != "result":
        crop = not marked
        section = _section(d, axes, "", d.source.currentIndex(), crop=crop,
                           marked=marked, trace=d.trace if d.single else None)
        sheet.panels.append(section)
        sheet.layout = "pair"
    if p.attributes:
        result = _attribute(p.result, axes, p.x, p.y)
        if kind == "attributes":
            sheet.title, sheet.layout = "瞬时属性", "grid"
            # Only the extra two attributes are computed. Freeze all settings before
            # running the Hilbert transforms away from the GUI thread.
            a, b, c, e = d.selection
            trace_data = d.face[:, a:b+1]
            dt = d.vol.dt if axes[2] else None
            floor, current, x, y = p.floor.value()/100., p.attribute_kind, p.x, p.y

            def complete(check):
                for name in ATTRIBUTES:
                    check()
                    if name == current:
                        sheet.panels.append(result)
                    else:
                        attr = instantaneous(trace_data, (c, e+1), name, dt, floor, check)
                        sheet.panels.append(_attribute(attr, axes, x, y))
            return complete
    else:
        label = (f"p ({p.p_unit})", f"边缘时差 Δt ({p.t_unit})", p.velocity_label + " (m/s)")[p.radon]
        result = _heat("", label, f"τ ({p.t_unit})", p.x, p.y, p.image.image,
                       (-p.depth.currentData(), 0), "viridis", "dB")
        if p.reference:
            sheet.footer += f"     ·     参考 Δt {p.reference[1]*1000:g} ms，Δx {p.reference[0]:g} m，仅看形态"
        if p.radon:
            sheet.footer += f"     ·     顶点{p.axis}号 {p.apex.value():g}"
            if p.radon == 2 and p.delay_ms:
                sheet.footer += f"    ·    起点 {p.result.origin_samples*(p.dt_ms or 1):g} ms"
    if result.values is not None:
        _use_view(result, p.plot)
    if marked:
        if p.attributes and len(p.x) == 1:
            x, y = p.marker.getData()
            if x is not None and len(x):
                row = np.argmin(np.abs(p.y-y[0]))
                result.strokes.append(Stroke(y, p.result.values[row], GOLD, symbol="ring", outline=True))
        else:
            _mark(result, p.marker)
        if p.overlay is not None and p.overlay.isVisible():
            if d.section.wave:
                x, y = p.overlay.getData()
                if x is not None and len(x):
                    section.strokes.append(Stroke(x*(axes[2] or 1.), y, GOLD,
                                                  symbol="ring", outline=True))
            else:
                _mark(section, p.overlay, GOLD, "ring" if p.attributes else "", axes[2] or 1.)
        # The live reading label also carries instructions while there is no pick.
        # Include only numeric measurements corresponding to an exported symbol.
        mx, my = p.marker.getData()
        if mx is not None and len(mx):
            row = int(np.argmin(np.abs(p.y-my[0])))
            col = int(np.argmin(np.abs(p.x-mx[0])))
            if p.attributes:
                sheet.note = p._attribute_reading(row, col)
            else:
                param = (f"p {mx[0]:+.5g} {p.p_unit}", f"Δt {mx[0]:+.5g} {p.t_unit}",
                         f"{p.velocity_label} {mx[0]:g} m/s")[p.radon]
                sheet.note = f"{param}     ·     τ {my[0]:g} {p.t_unit}     ·     振幅 {p.result.stack[row, col]:.4g}"
    sheet.panels.append(result)


def presented(sheet, bare, theme):
    """Reuse the captured panels without changing an in-flight render."""
    result = Sheet(sheet.title, sheet.source, sheet.footer, panels=sheet.panels,
                   layout=sheet.layout, note=sheet.note, bare=bare)
    if theme:
        result.paper, result.ink = style.GL_BG, style.TEXT
        result.muted, result.colors = style.TEXT_DIM, tuple(style.SCREEN_LINES)
    return result


def _diagnostic(d, sheet, axes, kind):
    from .diagnostic_panel import SHOTS, DIP
    p = d.diagnostic
    i, j = d.source.currentIndex(), p.target.currentData()
    sheet.title = p.name
    if p.paired:
        sheet.source = (f"A  {d.source_names[i]}", f"B  {d.source_names[j]}")
    if p.kind == SHOTS:
        sheet.layout = "stack"
        sheet.footer = "全部炮     ·     " + sheet.footer.partition("     ·     ")[2]
        for idx in (p.error_index, 2):
            label = ("相对误差 L2 (%)", "RMSE", "相关系数 r")[idx]
            sheet.panels.append(_curve("", "炮号", label, [Stroke(p.x, p.curves[:, idx], int(idx == 2))],
                                       p.r_limits if idx == 2 else None))
        return
    sheet.footer += f"     ·     窗长 {p.window[0]} 点 × {p.window[1]} " + ("炮" if d.mode == "recv" else "道")
    if p.kind == DIP:
        sheet.footer += f"     ·     索引坐标，相干 ≥ {p.cutoff:g}"
    if kind != "result":
        sheet.layout = "triple" if p.paired else "pair"
        sheet.panels.append(_section(d, axes, "A 基准" if p.paired else "", i, crop=True))
        if p.paired:
            sheet.panels.append(_section(d, axes, "B 对比", j, crop=True))
    sheet.panels.append(_heat(p.name if kind != "result" else "", axes[0], p.ylabel,
                              p.x, p.y, p.display_values, p.levels, p.palette, p.unit, integer_x=True))


def snapshot(d, kind):
    """Capture GUI state once. Workers receive only arrays, values and volume references."""
    from .analysis_dialog import DIFFERENCE, MEASURE, REGION, WAVEFIELD, DIAGNOSTIC, ZERO_OFFSET
    sheet = Sheet("", "", "")
    complete = None
    if d.page == DIFFERENCE:
        _difference(d, sheet, kind)
    elif d.page == ZERO_OFFSET:
        p = d.zero_offset
        sheet.title = "零偏移距剖面"
        sheet.source = d.source_names[d.source.currentIndex()]
        sheet.footer = (f"{p.path.description}     ·     {p.path.assumption}"
                        f"     ·     有效 {p.valid.sum()} / {d.vol.ns} 炮")
        settings = d.host._display_settings()
        agc = settings.agc_window_for("shot")
        values = partial(display_face, p.volume, "shot", 0, max_side=3200, agc_window=agc)
        dy = d.vol.dt*1000 if d._time_known() else 1.
        sheet.panels.append(Panel("", "炮号 S", "时间 (ms)" if d._time_known() else "采样点",
                                  (-.5, d.vol.ns-.5, -.5*dy, (d.vol.nt-.5)*dy),
                                  values, tuple(d.host._clim), settings.cmap,
                                  "AGC" if agc is not None else "振幅", integer_x=True,
                                  integer_y=not d._time_known()))
    else:
        sheet.source = d.source_names[d.source.currentIndex()]
        sheet.footer, axes = _metadata(d.vol, d.mode, d._drawn, None if d.page == MEASURE else d.selection)
        if d.page in (MEASURE, REGION):
            _table(d, sheet, axes, d.page == MEASURE)
        elif d.page == DIAGNOSTIC:
            _diagnostic(d, sheet, axes, kind)
        elif d.page == WAVEFIELD:
            complete = _field(d, sheet, axes, kind)
        else:
            _spectrum(d, sheet, axes, kind)
    return presented(sheet, png_option(d, "bare"), png_option(d, "theme")), complete


def write_png(d, path, kind):
    sheet, complete = snapshot(d, kind)
    generation = d.generation

    def prepare(ctx):
        if complete:
            complete(ctx.check)
        return paint_layers(sheet, ctx.check)

    image, labels = tasks.run_offthread(prepare, parent=d, label="正在生成高清分析图…")
    draw_labels(image, labels)
    save_image(d, path, image, generation, parent=d)


def save_image(d, path, image, generation, *, parent):
    """Commit the exact rendered image, even when the preview is zoomed."""
    def encode(ctx):
        ctx.check()
        if not image.save(str(draft), "PNG"):
            raise OSError("无法写入 PNG 文件，请检查磁盘空间及文件权限。")
        ctx.check()

    with staged(path) as (draft,):
        tasks.run_offthread(encode, parent=parent, label="正在保存 PNG…")
        if generation != d.generation or not d.result_current():
            raise ValueError("分析条件已变化，请检查当前结果后重新导出。")
