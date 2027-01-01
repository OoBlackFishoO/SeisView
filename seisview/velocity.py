"""CMP velocity analysis on a time × trace gather, with full signed offsets in metres."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class Geometry:
    dt: float                 # seconds
    first_time: float         # seconds, start of input and output record
    offsets: tuple[float, ...]

    def axes(self, shape):
        nt, nx = shape
        if nx < 3 or nt < 8:
            raise ValueError("速度分析至少需要 3 道、每道 8 个采样点。")
        if not (1.e-6 <= self.dt <= 1 and 0 <= self.first_time <= 1.e4):
            raise ValueError("请核对采样间隔和记录起始时间，时间单位为秒。")
        offsets = np.asarray(self.offsets, dtype=float)
        if offsets.shape != (nx,) or not np.isfinite(offsets).all() or np.max(np.abs(offsets)) > 1.e7:
            raise ValueError(f"请按道序提供 {nx} 个有限的全偏移距，单位为米。")
        if np.ptp(np.abs(offsets)) == 0:
            raise ValueError("所有道的绝对偏移距相同，无法区分扫描速度。")
        return self.first_time + np.arange(nt)*self.dt, offsets


@dataclass(frozen=True)
class Scan:
    minimum: float = 1000.
    maximum: float = 4000.
    step: float = 25.
    window_ms: float = 24.
    stretch_pct: float = 40.

    def velocities(self):
        if not (1 <= self.minimum < self.maximum <= 100000 and 0 < self.step <= self.maximum-self.minimum):
            raise ValueError("速度下限须小于上限，步长须为正且不大于扫描范围。")
        count = (self.maximum-self.minimum) / self.step
        if count > 600.000001:
            raise ValueError("速度采样超过 601 列，请增大步长或缩小速度范围。")
        if not (0 <= self.window_ms <= 5000 and 0 < self.stretch_pct <= 1000):
            raise ValueError("请核对时窗和拉伸切除阈值。")
        return self.minimum + self.step*np.arange(1+math.floor(count+1.e-9))


@dataclass(frozen=True)
class Spectrum:
    time: np.ndarray
    velocity: np.ndarray
    semblance: np.ndarray
    fold: np.ndarray
    min_fold: int
    window_samples: int
    amplitude_limit: float


@dataclass(frozen=True)
class Correction:
    velocity: np.ndarray
    gather: np.ndarray
    fold: np.ndarray
    stack: np.ndarray


def travel_time(t0, velocity, offsets):
    """PP hyperbola. The offsets are source-to-receiver distances, never half-offsets."""
    return np.hypot(np.asarray(t0)[..., None], np.asarray(offsets)/np.asarray(velocity)[..., None])


def _resample(data, geom, t0, arrival, stretch_pct):
    """Linear interpolation. Reject gaps and extrapolation, retain exact samples at gaps."""
    q = (arrival-geom.first_time) / geom.dt
    nearest = np.rint(q)
    np.copyto(q, nearest, where=np.abs(q-nearest) <= 1.e-8)
    valid = (q >= 0) & (q <= len(data)-1)
    valid &= arrival <= t0[:, None]*(1.+stretch_pct/100.) + 1.e-12
    np.clip(q, 0, len(data)-1, out=q)
    lo = q.astype(np.intp)
    q -= lo
    columns = np.arange(data.shape[1])
    # Advanced indexing gives independent blocks. Reuse them for both
    # interpolation weights without modifying even a strided input gather.
    a = data[lo, columns].astype(float, copy=False)
    lo += 1
    np.minimum(lo, len(data)-1, out=lo)
    b = data[lo, columns].astype(float, copy=False)
    with np.errstate(invalid="ignore", over="ignore"):
        b[q == 0.] = 0.  # A missing next sample does not invalidate an exact hit.
        b *= q
        np.subtract(1., q, out=q)
        a *= q
        a += b
    a[~valid | ~np.isfinite(a)] = np.nan
    return a


def _sample_gather(data, geom, t0, offsets, velocity, stretch_pct, check):
    """Bound temporary arrays on long gathers and allow superseded work to exit."""
    # About 128 KiB per float64 work array. Long gathers yield to cancellation
    # several times per velocity column instead of waiting for a whole plane.
    block = max(1, 16384 // len(offsets))
    previous = None
    for start in range(0, len(t0), block):
        check()
        section = slice(start, start+block)
        times = t0[section]
        speed = velocity[section] if np.ndim(velocity) else velocity
        arrival = travel_time(times, speed, offsets)
        samples = _resample(data, geom, times, arrival, stretch_pct)
        if np.ndim(velocity):
            # A steep picked velocity increase can fold the map back onto
            # earlier input samples. Do not replay those arrivals as new events.
            live = np.where(np.isfinite(samples), arrival, -np.inf)
            if previous is not None:
                samples[0, live[0] <= previous] = np.nan
                np.maximum(live[0], previous, out=live[0])
            latest = np.maximum.accumulate(live, axis=0)
            samples[1:][live[1:] <= latest[:-1]] = np.nan
            previous = latest[-1].copy()
        yield section, samples


def scan_gather(gather, geom: Geometry, scan=Scan(), check=lambda: None, progress=None):
    """Windowed semblance, S = Σₜ(Σₓ a)² / Σₜ(N_live Σₓ a²).

    A point needs a valid central fold, even if its time window spans a live
    neighbour. Energy-free or insufficiently sampled cells remain missing.
    """
    check()
    data = np.asarray(gather)
    if data.ndim != 2 or data.dtype.kind not in "iuf":
        raise ValueError("请选择实数的时间 × 道号二维道集。")
    nt, nx = data.shape
    velocities = scan.velocities()
    if nt*nx > 2_000_000 or nt*len(velocities) > 6_000_000:
        raise ValueError("扫描网格过大，请选择较小的道集或增大速度步长。")
    t0, offsets = geom.axes(data.shape)
    finite = np.abs(data[np.isfinite(data)].astype(float))
    if not finite.size or finite.max() == 0:
        raise ValueError("道集没有可用于速度分析的非零振幅。")
    extent = float(np.percentile(finite, 99.5)) or float(finite.max())
    data = np.asarray(data, dtype=float)/finite.max()
    half = min((nt-1)//2, round(scan.window_ms/(2000*geom.dt)))
    window = np.ones(2*half+1)
    if len(window) > 2001:
        raise ValueError("时窗超过 2001 个采样点，请缩短时窗。")
    # Require at least a quarter of the gather so two late surviving traces
    # cannot create an apparently perfect peak on an otherwise muted record.
    min_fold = max(3, math.ceil(nx/4))
    scores = np.full((nt, len(velocities)), np.nan, dtype=float)
    folds = np.zeros_like(scores, dtype=np.int32)
    sums, energy = np.empty(nt), np.empty(nt)
    for k, v in enumerate(velocities):
        for rows, a in _sample_gather(data, geom, t0, offsets, v, scan.stretch_pct, check):
            valid = np.isfinite(a)
            folds[rows, k] = valid.sum(axis=1)
            a[~valid] = 0.
            sums[rows] = a.sum(axis=1)
            energy[rows] = np.einsum("ij,ij->i", a, a)
        supported = folds[:, k] >= min_fold
        sums[~supported] = energy[~supported] = 0.
        top = np.convolve(sums*sums, window, "same")
        bottom = np.convolve(energy*folds[:, k], window, "same")
        np.divide(top, bottom, out=scores[:, k], where=supported & (bottom > 0))
        if progress is not None:
            progress(k+1)
    check()
    if not np.isfinite(scores).any():
        raise ValueError(f"没有有效速度谱。请核对偏移距、时间、拉伸切除和有效道数（至少 {min_fold} 道）。")
    np.clip(scores, 0., 1., out=scores)
    return Spectrum(t0, velocities, scores, folds, min_fold, len(window), extent)


def velocity_curve(time, picks):
    """Interpolate stacking velocity in zero-offset time. Hold both end velocities."""
    pairs = np.asarray(picks, dtype=float)
    if pairs.ndim != 2 or pairs.shape[1] != 2 or not len(pairs) or not np.all(np.isfinite(pairs)):
        raise ValueError("请先拾取有效的时间和速度。")
    t, v = pairs[np.argsort(pairs[:, 0])].T
    if np.any(np.diff(t) <= 0) or t[0] < time[0]-1.e-9 or t[-1] > time[-1]+1.e-9:
        raise ValueError("拾取时间必须落在记录范围内且不能重复。")
    if np.any(v < 1) or np.any(v > 100000):
        raise ValueError("拾取速度须在 1 至 100000 m/s 之间。")
    return np.interp(time, t, v)


def correct_gather(gather, geom: Geometry, picks, stretch_pct=40., check=lambda: None):
    """Pull input at t(t₀, x) onto a regular t₀ grid. No amplitude compensation or AGC."""
    check()
    data = np.asarray(gather)
    if data.ndim != 2 or data.dtype.kind not in "iuf" or data.size > 2_000_000:
        raise ValueError("请输入不超过 200 万点的实数二维道集。")
    if not 0 < stretch_pct <= 1000:
        raise ValueError("请核对拉伸切除阈值。")
    t0, offsets = geom.axes(data.shape)
    speed = velocity_curve(t0, picks)
    moved = np.empty(data.shape, dtype=float)
    for rows, a in _sample_gather(data, geom, t0, offsets, speed, stretch_pct, check):
        moved[rows] = a
    check()
    fold = np.isfinite(moved).sum(axis=1)
    stack = np.full(len(t0), np.nan)
    np.divide(np.nansum(moved, axis=1), fold, out=stack, where=fold > 0)
    return Correction(speed, moved, fold, stack)


EXAMPLE_PICKS = ((.40, 1600.), (.84, 2200.), (1.24, 2800.))


def example():
    """One synthetic CMP, independent of the shot-gather examples on the home screen."""
    geom = Geometry(.002, 0., tuple(float(x) for x in range(40, 1641, 40)))
    time, x = geom.axes((841, len(geom.offsets)))
    data = np.random.default_rng(602).normal(0, .032, (len(time), len(x)))
    for (t0, v), gain in zip(EXAMPLE_PICKS, (1., -.8, .65)):
        # Continuous wavelet centres avoid rounding the synthetic arrivals to bins.
        a = (np.pi * 28 * (time[:, None]-travel_time(t0, v, x)))**2
        data += gain*(1-2*a)*np.exp(-a)
    return data.astype("f4"), geom
