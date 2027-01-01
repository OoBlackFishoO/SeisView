"""Self-describing velocity results and portable picks. The source gather stays read-only."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .analysis_canvas import Panel, Sheet, Stroke
from .analysis_png import _heat
from .section_output import save, write
from .velocity import Correction, Geometry, Scan, Spectrum, velocity_curve

AMP, SCORE = "seismic", "viridis"
CSV_HEADER = ("time_ms", "velocity_m_s")


@dataclass(frozen=True)
class Result:
    source: str
    first_trace: int
    data: np.ndarray
    geometry: Geometry
    scan: Scan
    spectrum: Spectrum
    picks: tuple
    corrected: Correction | None
    show_stack: bool = False

    @property
    def traces(self):
        return self.first_trace + np.arange(self.data.shape[1])

    def arrays(self):
        from . import __version__
        s = self.spectrum
        pairs = np.asarray(self.picks, dtype=float).reshape(-1, 2)
        fields = dict(app_version=__version__, source=self.source, dt_s=self.geometry.dt,
                      trace_index=self.traces, full_offset_m=np.asarray(self.geometry.offsets),
                      time_s=s.time, scan_velocity_m_s=s.velocity,
                      semblance=s.semblance, scan_fold=s.fold, min_fold=s.min_fold,
                      window_samples=s.window_samples, moveout_limit_pct=self.scan.stretch_pct,
                      pick_time_s=pairs[:, 0], pick_velocity_m_s=pairs[:, 1])
        if self.corrected is not None:
            c = self.corrected
            fields.update(nmo=c.gather, nmo_velocity_m_s=c.velocity, nmo_fold=c.fold, stack=c.stack)
        return fields

    def write_picks(self, draft):
        if not self.picks:
            raise ValueError("请先完成速度拾取。")
        with draft.open("w", newline="", encoding="utf-8-sig") as out:
            writer = csv.writer(out)
            writer.writerow(CSV_HEADER)
            writer.writerows((f"{t*1000.:.14g}", f"{v:.14g}") for t, v in self.picks)

    def sheet(self):
        if self.corrected is None or not self.picks:
            raise ValueError("请先拾取速度，等待校正完成。")
        s, c = self.spectrum, self.corrected
        time = s.time*1000.
        levels = (-s.amplitude_limit, s.amplitude_limit)
        args = dict(integer_x=True, missing_color="#dde4ec")
        raw = _heat("原始 CMP 道集", "道号", "时间 (ms)", self.traces, time,
                    self.data, levels, AMP, "振幅", **args)
        scan = _heat("速度谱与拾取", "叠加速度 (m/s)", "零偏移时间 (ms)", s.velocity, time,
                     s.semblance, (0., 1.), SCORE, "相似系数", missing_color="#dde4ec")
        points = np.asarray(self.picks)
        scan.strokes.extend((Stroke(c.velocity, time, "#ffffff", outline=True),
                             Stroke(points[:, 1], points[:, 0]*1000., "#ffa62d", symbol="peak", outline=True)))
        if self.show_stack:
            peak = float(np.max(np.abs(c.stack), where=np.isfinite(c.stack), initial=0.)) or 1.
            bounds = (-1.06*peak, 1.06*peak, *raw.bounds[2:])
            nmo = Panel("NMO 平均叠加道", "平均振幅", "零偏移时间 (ms)", bounds,
                        strokes=[Stroke(c.stack, time, 0)])
        else:
            nmo = _heat("NMO 动校正", "道号", "零偏移时间 (ms)", self.traces, time,
                        c.gather, levels, AMP, "振幅", **args)
        x = np.asarray(self.geometry.offsets)
        info = (f"全偏移距 {x.min():g} 至 {x.max():g} m    ·    Δt {self.geometry.dt*1000:g} ms"
                f"    ·    时窗 {s.window_samples} 点    ·    最少 {s.min_fold} 道"
                f"    ·    时差切除 {self.scan.stretch_pct:g}%    ·    {len(points)} 个拾取点")
        return Sheet("速度谱与动校正", self.source, info, [raw, scan, nmo], layout="triple")


def read_picks(path, spectrum):
    if Path(path).stat().st_size > 2_000_000:
        raise ValueError("拾取表过大。请选择两列 CSV 文件。")
    rows = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        if tuple(next(reader, ())) != CSV_HEADER:
            raise ValueError("CSV 首行应为 time_ms,velocity_m_s，时间用毫秒，速度用 m/s。")
        for index, row in enumerate(reader, 2):
            if not row:
                continue
            try:
                time, speed = map(float, row)
            except ValueError as exc:
                raise ValueError(f"第 {index} 行须填写时间和速度两个数值。") from exc
            if not spectrum.velocity[0] <= speed <= spectrum.velocity[-1]:
                raise ValueError(f"第 {index} 行速度超出当前扫描范围。")
            rows.append((time*.001, speed))
            if len(rows) > len(spectrum.time):
                raise ValueError("拾取点数超过道集的时间采样数，请核对时间列。")
    velocity_curve(spectrum.time, rows)
    return tuple(sorted(rows))
