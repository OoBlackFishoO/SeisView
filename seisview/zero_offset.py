"""Extract coincident traces using acquisition headers or a co-origin S/R grid."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import calibration


def available(vol):
    return min(vol.shape) >= 2


@dataclass(frozen=True)
class TracePath:
    # One receiver per shot. -1 denotes a gap, never a Python index.
    receivers: np.ndarray
    spacing: tuple[float, float] | None
    header: str = ""

    @property
    def method(self):
        return self.header or ("spacing" if self.spacing else "same_index")

    @property
    def description(self):
        if self.header:
            return "道头炮检坐标重合" if self.header == "coordinates" else "道头偏移距为零"
        if self.spacing is None:
            return "同号取道 · S = R"
        ds, dx = self.spacing
        return f"炮距 {ds:g} m · 道距 {dx:g} m"

    @property
    def assumption(self):
        if self.header:
            return "每炮仅取唯一匹配道"
        if self.spacing is None:
            return "假设同号炮点与检波点同址"
        return "假设炮检同起点、同向，各自等间距"


def intervals(vol):
    ds, dx = calibration.step(vol, "shot"), calibration.step(vol, "recv")
    return (ds, dx) if ds and dx else None


def plan(vol, *, by_spacing=False):
    if not available(vol):
        raise ValueError("需要多炮、多道的三维数据。请先核对炮、道、时间轴。")
    spacing = intervals(vol) if by_spacing else None
    if by_spacing and spacing is None:
        raise ValueError("请先在物理标尺中确认炮距与道距。")
    receivers = np.arange(vol.ns)
    if spacing:
        ds, dx = spacing
        position = receivers * (ds / dx)
        nearest = np.rint(position)
        # Only tolerate floating point roundoff, never snap to a nearby trace.
        valid = (np.abs(position - nearest) <= 1e-7) & (nearest < vol.nr)
        receivers.fill(-1)
        receivers[valid] = nearest[valid].astype(np.intp)
    else:
        receivers[receivers >= vol.nr] = -1
    return TracePath(receivers, spacing)


def header_plan(filename, version, shape, check=lambda: None):
    """Read headers only on demand. Use the same file-to-cube mapping as import."""
    from . import loaders

    p = Path(filename)
    if not version or version != loaders.source_version(p):
        raise ValueError("源文件已变化或无法读取，请重新导入。")
    info = loaders._scan_seismic(p)
    if shape != (info["n_shot"], info["n_r"], info["ns"]):
        raise ValueError("数据轴序和道头不一致，请核对炮、道、时间轴。")
    n = info["n_traces"]
    hits = np.empty(n, dtype=bool)
    offsets = np.empty(n, dtype=bool)
    have_source = have_receiver = False
    tf = loaders._import_segyio().TraceField
    with loaders._open_seismic(p) as f:
        fields = [f.attributes(key) for key in (tf.SourceX, tf.SourceY, tf.GroupX, tf.GroupY, tf.offset)]
        for start in range(0, n, 8192):
            check()
            part = slice(start, min(start+8192, n))
            sx, sy, gx, gy, offset = (a[part] for a in fields)
            have_source |= bool(sx.any() or sy.any())
            have_receiver |= bool(gx.any() or gy.any())
            # Each trace has a common nonzero coordinate scale for S and R.
            hits[part] = (sx == gx) & (sy == gy)
            offsets[part] = offset == 0
    if version != loaders.source_version(p):
        raise ValueError("读取期间源文件已变化，请重新导入。")
    if have_source and have_receiver:
        hits &= offsets  # Explicit nonzero offset contradicts a coordinate match.
        method = "coordinates"
    elif not offsets.all():
        hits = offsets
        method = "offset"
    else:
        return None  # Unpopulated headers are common. Zero-filled fields prove nothing.
    receivers = np.full(shape[0], -1, dtype=np.intp)
    # A zero-filled position cannot establish coincidence when the other
    # records in that shot identify a different source. Keep true (0,0).
    inconsistent = set(info.get("mixed_sources", ()))
    for s, (kind, block) in enumerate(info["blocks"]):
        if s % 256 == 0:
            check()
        if kind == "range":
            start, stop, first = block
            matches = np.flatnonzero(hits[start:stop]) + first
        else:
            indices, rows = block
            matches = rows[hits[indices]]
        if matches.size == 1 and not (method == "coordinates" and s in inconsistent):
            receivers[s] = matches[0]
    return TracePath(receivers, None, method)


def extract(data, path, check=lambda: None):
    """Return (sample, shot) without interpolation, stacking, gain or migration."""
    ns, _, nt = data.shape
    dtype = np.result_type(data.dtype, np.float32)
    if ns * nt * dtype.itemsize > 512 * 1024**2:
        raise ValueError("剖面超过 512 MB，请分段导入炮集。")
    check()
    traces = np.full((ns, nt), np.nan, dtype=dtype)
    valid = np.zeros(ns, dtype=bool)
    shots = np.flatnonzero(path.receivers >= 0)
    # Bounded paired indexing avoids materializing any intermediate shot gathers.
    block = max(1, min(256, 1048576 // nt))
    for start in range(0, len(shots), block):
        check()
        s = shots[start:start+block]
        part = data[s, path.receivers[s], :]
        traces[s] = part
        valid[s] = np.isfinite(part).any(axis=1)
    check()
    return traces.T, valid
