"""Read gather header suggestions without inferring CMP membership or receiver pitch."""
from pathlib import Path

import numpy as np

from . import loaders


def gather_headers(filename, version, position, shape, check, *, across=False, details=False):
    """Preserve the exact mapping (including holes) used by the seismic loader."""
    p = Path(filename)
    if not version or loaders.source_version(p) != version:
        raise ValueError("源文件已变化，请重新导入后再读取道头。")
    info = loaders._scan_seismic(p)
    if across:
        if (info["n_r"] != 1 or position != 0 or shape != (info["ns"],info["n_shot"])
                or info["n_shot"] != info["n_traces"]):
            raise ValueError("只能按道序读取单个已分选的 CMP。")
        indices = [block[0] if kind == "range" else block[0][0] for kind,block in info["blocks"]]
        rows = np.arange(len(indices))
    else:
        if (info["ns"], info["n_r"]) != shape or not 0 <= position < info["n_shot"]:
            raise ValueError("道头与当前道集不匹配。")
        kind, block = info["blocks"][position]
        if kind == "range":
            start, stop, first = block
            indices = np.arange(start, stop)
            rows = first + np.arange(stop-start)
        else:
            indices, rows = block
    segyio = loaders._import_segyio()
    from .seismic_geometry import scaled
    tf = segyio.TraceField
    with loaders._open_seismic(p) as f:
        offsets = np.empty(len(indices), dtype=float)
        delays = np.empty(len(indices), dtype=float)
        scalars = np.empty_like(delays)
        coords = np.empty((7,len(indices)), dtype=float)
        fields = (tf.SourceX, tf.SourceY, tf.GroupX, tf.GroupY, tf.SourceGroupScalar, tf.CoordinateUnits, tf.CDP)
        for k, i in enumerate(indices):
            if k % 128 == 0:
                check()
            hdr = f.header[int(i)]
            coords[:,k] = [hdr[field] for field in fields]
            offsets[k] = hdr[tf.offset]
            delays[k] = hdr[tf.DelayRecordingTime]
            scalars[k] = hdr[tf.ScalarTraceHeader]
        delays = scaled(delays, scalars)
        feet = info["feet"]
    if loaders.source_version(p) != version:
        raise ValueError("读取道头时文件已变化，请重新导入。")
    if feet:
        offsets *= .3048
    delay = float(delays[0]) if np.ptp(delays) == 0 and delays[0] >= 0 else None
    sx, sy, gx, gy = scaled(coords[:4],coords[4]) * (.3048 if feet else 1.)
    metric = np.isin(coords[5], (0,1)).all() and bool(np.any(coords[:4]))
    if across:
        # A singleton receiver dimension alone does not identify a CMP.
        cdp = coords[6]
        if (not metric or cdp[0] == 0 or np.ptp(cdp) or np.ptp(sx+gx) > 1e-4 or np.ptp(sy+gy) > 1e-4):
            raise ValueError("炮号不同，未能核实唯一 CMP 编号与共同中点。请手动核对道集。")
    def ordered(values):
        if len(rows) != shape[1] or np.ptp(np.abs(values)) == 0:
            return None
        result = np.empty_like(values)
        result[rows] = values
        return result
    written = ordered(offsets)
    if not details:
        return delay, written, feet
    calc = None
    if metric and np.all(coords[5] == 1):
        distance = np.hypot(gx-sx,gy-sy)
        if not np.allclose(distance, np.abs(offsets), atol=1e-6, rtol=0):
            calc = ordered(np.copysign(distance,offsets))
    return delay, written, feet, calc, across, info["dt_conflict"]
