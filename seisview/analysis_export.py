"""Export a completed analysis without recomputing it or moving the workspace."""
import csv
import re
import json
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from . import analysis, style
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


def matrix(d):
    from .analysis_dialog import DIFFERENCE, FK
    if d.page == DIFFERENCE:
        p = d.difference
        i, j = p.indices
        ds = p.sources[i]
        pitch = analysis.spacing(ds.vol, ds.mode)
        return p.delta, dict(kind="difference", operation="minuend - reference",
                             minuend=d.names[j], reference=d.names[i], mode=ds.mode,
                             position=p.position, axes=list(reversed(p.axes)),
                             sampling_yx=list(reversed(pitch)) if pitch else None,
                             units_yx=["m" if ds.mode=="time" else "s", "m"] if pitch else None,
                             normalization="raw")
    spec, unit, (axis, xunit) = d.spectrum.sample_data
    pitch = analysis.spacing(d.vol, d.mode)
    fk = d.kind == FK
    win = list(d.regions[d.source.currentIndex()].shape) if fk else [round(1/(d.dt*spec.freq[1]))]
    meta = dict(kind="fk" if fk else "stft", source=d.names[d.source.currentIndex()],
                mode=d.mode, position=d.index.value(), selection_xy_inclusive=list(d.selection),
                axes=["frequency", "wavenumber" if fk else "time"],
                frequency=spec.freq.tolist(), frequency_unit=unit,
                x=spec.x.tolist(), x_unit=xunit or "sample", x_label=axis,
                dt=d.dt, dt_unit="s" if unit=="Hz" else "sample",
                dx=pitch[0] if pitch else 1, dx_unit="m" if pitch else "index",
                window=["periodic Hann" if length >= 4 else "rectangular" for length in win],
                window_samples=win, detrend="mean per trace" if fk else "mean per frame",
                value_unit="dB", normalization="20 log10(amplitude / reference_peak)",
                peak=spec.peak, reference_peak=max(item.peak for item in d.spectrum.samples),
                floor_db_relative_to_local_peak=-120, sources=[d.names[k] for k in d.regions])
    if fk:
        meta["transform"] = "rfft(time), ifft(space), fftshift(space)"
    else:
        meta["hop_samples"] = round((spec.x[1]-spec.x[0])/d.dt)
    return spec.db, meta


def write(d, path, kind):
    from .analysis_dialog import DIFFERENCE, MEASURE, REGION
    path = Path(path)
    if kind == "csv":
        with staged(path) as (draft,), draft.open("w", encoding="utf-8-sig", newline="") as out:
            writer = csv.writer(out)
            if d.page == REGION:
                for row in range(-1, d.table.rowCount()):
                    writer.writerow([(d.table.horizontalHeaderItem(col) if row < 0 else d.table.item(row, col)).text()
                                     for col in range(d.table.columnCount())])
            else:
                lines, unit = d.spectrum.sample_data
                writer.writerow(["Frequency_Hz" if unit == "Hz" else "Frequency_cycles_per_sample",
                                 *(d.names[i] for i, _, _ in lines)])
                writer.writerows(zip(lines[0][1], *(amp for _, _, amp in lines)))
    elif kind == "npy":
        array, meta = matrix(d)
        meta.update(shape=list(array.shape), dtype=str(array.dtype))
        with staged(path, path.with_suffix(".json")) as (draft, sidecar):
            with draft.open("wb") as out:
                np.save(out, array, allow_pickle=False)
            sidecar.write_text(json.dumps(meta, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8")
    elif d.page == DIFFERENCE:
        p = d.difference
        p.clear_probe()
        start = 0 if kind == "triple" else 2
        plot_file(path, p.plots[start:], [label.full_text() for label in p.labels[start:]])
    elif d.page == MEASURE:
        plot_file(path, [d.section], [d.caption])
    elif kind == "png":
        d.spectrum.save_png(path, d.caption)
    else:
        d.spectrum._hide_cursor()
        plot_file(path, [d.spectrum], [d.caption])


def suggested_name(d, name):
    from .analysis_dialog import DIFFERENCE
    if d.page == DIFFERENCE:
        a, b = d.difference.indices
        ds = d.difference.sources[b]
        mode = ds.mode
        name += f"_{b+1}减{a+1}"
    else:
        ds = d.host.datasets[d.source.currentIndex()]
        mode = d.mode
    stem = ds.alias or (Path(ds.path).stem if ds.path else ds.display_name)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem)[:72].strip(" .")
    axis = {"shot": "S", "recv": "R", "time": "T"}[mode]
    label, sep, source = name.partition("_数据")
    return f"{stem}_{label}_{axis}{d.index.value():04d}{sep}{source}"


def save(d, kind):
    from .analysis_dialog import DIFFERENCE, MEASURE, REGION
    if not d.ensure_result():
        return
    page = d.page
    name = {MEASURE:"两点测量", REGION:"区域统计",
            DIFFERENCE:"差值对比" if kind == "triple" else "差值"}.get(page)
    if not name:
        name = ("振幅谱", "时频图", "f-k谱")[d.kind]
        if d.source.count() > 1 and (d.kind or not d.overlay.isChecked()):
            name += f"_数据{d.source.currentIndex()+1}"
    ext = "png" if kind == "triple" else kind
    stem = suggested_name(d, name)
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        d, "导出" + name, str(Path(d.host._dir_hint())/f"{stem}.{ext}"), f"{ext.upper()} (*.{ext})")
    if not path:
        return
    dest = Path(path)
    if dest.suffix.lower() != "."+ext:
        dest = Path(path+"."+ext)
        if dest.exists():
            QtWidgets.QMessageBox.warning(d, "请另选文件名", "目标文件已存在。")
            return
    paths = [dest]
    if kind == "npy":
        paths.append(dest.with_suffix(".json"))
        if paths[1].exists() and QtWidgets.QMessageBox.question(
                d, "覆盖坐标文件", f"{paths[1].name} 已存在，是否同时覆盖？") != QtWidgets.QMessageBox.Yes:
            return
    if any(ds.path and Path(ds.path).resolve() in [p.resolve() for p in paths] for ds in d.host.datasets):
        QtWidgets.QMessageBox.warning(d, "请另选文件名", "不能覆盖当前已加载的数据。")
        return
    try:
        write(d, dest, kind)
        d.notify_success("已导出")
    except (OSError, ValueError, MemoryError) as exc:
        QtWidgets.QMessageBox.warning(d, "导出失败", str(exc))
