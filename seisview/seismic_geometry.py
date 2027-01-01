"""Header-derived scales and alignment evidence in logical cube order."""
from __future__ import annotations

import numpy as np


def scaled(values, scalar):
    v = np.asarray(values, dtype=np.float64)
    s = np.asarray(scalar, dtype=np.float64)
    s = np.where(s == 0, 1., s)
    return np.where(s > 0, v * s, v / np.abs(s))


def _pitch(lengths):
    if not len(lengths):
        return None
    pitch = float(np.median(lengths))
    if not .05 <= pitch <= 5000 or not np.allclose(lengths, pitch, rtol=1e-4, atol=1e-5):
        return None
    return round(pitch, 9)


def probe(f, tf, order, starts, stops, traces, feet, limit):
    """Read a bounded set of sorted traces, sampling multiple gathers and line ends."""
    def indices(n, count):
        return np.linspace(0, n - 1, min(n, count), dtype=int)

    # Include the first trace of adjacent shots, even for very wide gathers.
    groups = indices(len(starts), 8)
    parts = [starts[:limit]]
    for s in groups:
        size = int(stops[s] - starts[s])
        parts.append(starts[s] + indices(size, max(2, limit // len(groups))))
    logical = np.unique(np.concatenate(parts))
    raw = order[logical]
    shot = np.searchsorted(starts, logical, side="right") - 1
    channel = traces[raw]
    fields = (tf.SourceGroupScalar, tf.SourceX, tf.SourceY, tf.GroupX, tf.GroupY,
              tf.offset, tf.CoordinateUnits, tf.DelayRecordingTime, tf.ScalarTraceHeader)
    values = np.array([[h[k] for k in fields] for h in
                       (f.header[int(i)] for i in raw)], dtype=np.int64).T
    scalar, x, y, rx, ry, off, units, delay, timescale = values
    factor = .3048 if feet else 1.
    sx, sy, gx, gy = scaled([x, y, rx, ry], scalar) * factor
    offset = off * factor
    times = scaled(delay, timescale)
    linear = bool(np.isin(units, (0, 1)).all())
    # Only infer spacing within a shot. Missing receiver indices span multiple steps.
    same = np.diff(shot) == 0
    steps = np.diff(channel)[same]
    dx = ds = None
    unreliable = set() if linear else {"dx", "ds"}
    if linear:
        if len(steps) and np.all(steps > 0):
            distances = np.hypot(np.diff(gx), np.diff(gy))[same]
            if not np.any(gx) and not np.any(gy):
                distances = np.abs(np.diff(offset)[same])
            dx = _pitch(distances / steps)
            if dx is None and np.any(distances):
                unreliable.add("dx")
        first = np.r_[True, ~same]
        if not np.any(np.diff(sx)[same]) and not np.any(np.diff(sy)[same]):
            adjacent = np.diff(shot[first]) == 1
            distances = np.hypot(np.diff(sx[first]), np.diff(sy[first]))[adjacent]
            ds = _pitch(distances)
            if ds is None and np.any(distances):
                unreliable.add("ds")
        else:
            unreliable.add("ds")
    # Store physical anchors only, never use an index difference as a distance.
    origin = None
    anchors = ()
    if linear and (np.any(sx) or np.any(sy) or np.any(gx) or np.any(gy)):
        origin = tuple(float(v[0]) for v in (sx, sy, gx, gy))
        # Sparse matching anchors also distinguish fixed and rolling receivers
        # when both arrays start at exactly the same position.
        first = np.r_[True, np.diff(shot) != 0]
        last = np.r_[np.diff(shot) != 0, True]
        sample = np.flatnonzero((first | last) & np.isin(shot, groups))
        anchors = tuple((int(shot[i]), int(channel[i] - traces[raw[0]]),
                         *(round(float(v[i]), 6) for v in (sx, sy, gx, gy))) for i in sample)
    return dict(dx=dx or 1., ds=ds or 1., dx_ok=dx is not None, ds_ok=ds is not None,
                sx=sx, gx=gx, offset=offset, probed=len(raw), feet=feet, linear=linear,
                grid_origin=origin, grid_anchors=anchors, uncertain_axes=tuple(sorted(unreliable)),
                delay_ms=float(times[0]),
                varying_delay=bool(np.ptp(times)))


def verify_headers(path, f, tf, head, stride, endian, order, starts, traces, feet):
    """Verify the logical grid once at import, including unsampled shots.

    Retain small fingerprints, not a second copy of the survey. Group boundaries
    and logical trace numbers participate in the comparison. Offsets are not
    coordinates and are deliberately not substituted for them here.
    """
    import hashlib
    fields = (tf.TRACE_SAMPLE_INTERVAL, tf.DelayRecordingTime, tf.ScalarTraceHeader,
              tf.SourceGroupScalar, tf.SourceX, tf.SourceY, tf.GroupX, tf.GroupY,
              tf.CoordinateUnits)
    names = tuple("abcdefghj")
    dtype = np.dtype(dict(names=names, formats=[endian+t for t in
        ("u2","i2","i2","i2","i4","i4","i4","i4","i2")],
        offsets=[int(k)-1 for k in fields], itemsize=stride))
    try:
        data = np.memmap(path, mode="r", offset=head, dtype=dtype, shape=(len(order),))
    except (ValueError, MemoryError, OSError):
        data = None
    intervals = set()
    empty_dt = 0
    coords = hashlib.blake2b(digest_size=20)
    grid = hashlib.blake2b(digest_size=20)
    grid.update(starts.astype("<i8", copy=False).tobytes())
    mixed = np.zeros(len(starts), bool)
    first_time = None
    changing = present = False
    linear = True
    previous = None
    factor = .3048 if feet else 1.
    for lo in range(0, len(order), 32768):
        idx = order[lo:lo+32768]
        if data is None:
            vals = np.asarray([[h[k] for k in fields] for h in
                               (f.header[int(i)] for i in idx)], dtype=np.int64).T
        else:
            # Gather only the needed fields. Fancy indexing a full record
            # would also copy every amplitude into a temporary array.
            vals = [data[name][idx] for name in names]
        interval, delay, ts, cs, sx, sy, gx, gy, units = vals
        intervals.update(int(v) & 65535 for v in np.unique(interval) if v)
        empty_dt += int(np.count_nonzero(interval == 0))
        times = scaled(delay, ts)
        if first_time is None:
            first_time = float(times[0])
        changing |= bool(np.any(times != first_time))
        linear &= bool(np.isin(units, (0,1)).all())
        xy = (scaled([sx,sy,gx,gy], cs)*factor).T.round(6)
        xy[xy == 0] = 0.  # Canonicalize negative zero.
        present |= bool(xy.any())
        coords.update(xy.astype("<f8",copy=False).tobytes())
        grid.update((traces[idx]-traces[order[0]]).astype("<i8",copy=False).tobytes())
        # Record sources varying within the same shot (including zero placeholders).
        sxy = xy[:, :2]
        if previous is None:
            previous = sxy[0]
        changes = np.flatnonzero(np.any(np.diff(sxy, axis=0, prepend=previous[None,:]),axis=1))+lo
        shot = np.searchsorted(starts, changes, side="right")-1
        mixed[shot[changes != starts[shot]]] = True
        previous = sxy[-1].copy()
    return dict(trace_intervals=tuple(sorted(intervals)), blank_intervals=empty_dt,
                delay_ms=first_time, varying_delay=changing, linear=linear,
                coordinate_digest=coords.hexdigest() if linear and present else None,
                trace_grid=grid.hexdigest(), mixed_sources=tuple(map(int,np.flatnonzero(mixed))))
