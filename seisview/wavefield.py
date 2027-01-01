"""Radon stacks, analytic trace attributes and delays on raw [time, channel] windows."""
from dataclasses import dataclass

import numpy as np
from scipy import fft

SLOPE_BINS = 161
VELOCITY_BINS = 81
PREVIEW_BINS = 41
ATTRIBUTE_CACHE_POINTS = 1_048_576  # At most 8 MiB of float64 values per cached block.


@dataclass(frozen=True)
class Radon:
    slopes: np.ndarray     # sample / channel
    stack: np.ndarray      # [intercept sample, slope], signed


@dataclass(frozen=True)
class CurvedRadon:
    parameters: np.ndarray  # far-edge moveout in samples, or velocity in m/s
    stack: np.ndarray
    apex: float            # index relative to the first selected channel
    radius: float          # distance to the more distant edge in channels
    dx_over_dt: float | None = None
    origin_samples: float = 0.

    def trajectory(self, tau, x, column):
        """Absolute time in samples. x is relative to the first selected channel."""
        param = self.parameters[column]
        if self.dx_over_dt is None:
            return tau + param*((x-self.apex)/self.radius)**2
        return np.hypot(tau + self.origin_samples, (x-self.apex)*self.dx_over_dt/param) - self.origin_samples


@dataclass(frozen=True)
class Attribute:
    kind: str
    values: np.ndarray
    missing_traces: int
    floor: float
    levels: tuple


@dataclass(frozen=True)
class AttributeBlock:
    """Complete traces for one contiguous range of channels at a single slice."""
    first: int
    values: np.ndarray
    missing: np.ndarray


@dataclass(frozen=True)
class Correlation:
    lags: np.ndarray       # samples, positive when target arrives later
    coefficient: np.ndarray
    best: np.ndarray       # row of strongest absolute correlation, -1 if unavailable
    gain: np.ndarray       # target ~ gain * reference + constant at the selected lag
    refined: np.ndarray    # signed fractional lag, NaN when peak cannot be refined


def _validate_radon(data, check):
    nt, nx = data.shape
    if nx < 2 or nt < 4:
        raise ValueError("线性 Radon 至少需要两道和 4 个采样点。")
    if nt > 20000 or data.size > 2_000_000:
        raise ValueError("请框选不超过 2 万个时间采样、总计 200 万点的区域。")
    check()
    if not np.isfinite(data).all():
        raise ValueError("选区含缺失或非有限值，请换一个完整的选区。")


def _scan_grid(start, stop, count, nt, preview, seed):
    # Every preview (including coarser drag frames) samples the final grid.
    axis = np.linspace(start, stop, count)
    bins = PREVIEW_BINS if preview is True else preview
    if seed is not None:
        bins = seed.stack.shape[1]
    if preview or seed is not None:
        if bins < 2 or (count-1) % (bins-1):
            raise ValueError("预览与当前参数网格不匹配。")
        stride = (count-1)//(bins-1)
    if preview:
        axis = axis[::stride]
    stack = np.empty((nt, len(axis)), dtype=np.float64)
    missing = np.arange(len(axis))
    if seed is not None:
        seed_axis = seed.slopes if isinstance(seed, Radon) else seed.parameters
        if preview or seed.stack.shape != (nt, bins) or not np.array_equal(axis[::stride], seed_axis):
            raise ValueError("预览与当前参数网格不匹配。")
        stack[:, ::stride] = seed.stack
        missing = missing[missing % stride != 0]
    return axis, stack, missing


def linear_radon(data, limit, check=lambda: None, *, preview=False, seed=None):
    """Sample t = tau + p*(x - x_mid) by linear interpolation, zero outside the gate."""
    _validate_radon(data, check)
    if not np.isfinite(limit) or limit <= 0:
        raise ValueError("请检查慢度范围和工作区标尺。")
    nt, nx = data.shape
    x = np.arange(nx) - (nx-1)/2
    return Radon(*_shift_stack(data, limit, x, check, preview, seed))


def _shift_stack(data, limit, x, check, preview, seed):
    nt, nx = data.shape
    axis, result, missing = _scan_grid(-limit, limit, SLOPE_BINS, nt, preview, seed)
    # Keep each trace contiguous. The sliding windows are a strided view,
    # so gathering a shifted trace needs one index instead of nt indices.
    padded = np.zeros((nx, 3*nt+1), dtype=np.float64)
    padded[:, nt:2*nt] = data.T
    windows = np.lib.stride_tricks.sliding_window_view(padded, nt+1, axis=1)
    channels = np.arange(nx)
    for k in missing:
        check()
        offset = np.clip(axis[k]*x, -nt, nt)
        shift = np.floor(offset).astype(np.intp)
        values = windows[channels, nt+shift]
        frac = np.einsum("ij,i->j", values, offset-shift)
        result[:, k] = (values[:, :-1].sum(axis=0) + frac[1:] - frac[:-1]) / nx
    if not np.isfinite(result).all():
        raise ValueError("振幅超出可计算范围，请先调整原始数据。")
    return axis, result


def _aperture(data, apex, check):
    if data.shape[1] < 3:
        raise ValueError("曲线 Radon 至少需要三道。")
    _validate_radon(data, check)
    last = data.shape[1]-1
    if not 0 <= apex <= last:
        raise ValueError("请把顶点放在选区内。")
    return max(apex, last-apex)


def parabolic_radon(data, limit, apex, check=lambda: None, *, preview=False, seed=None):
    """Scan signed moveout at the edge farthest from the apex, in samples."""
    radius = _aperture(data, apex, check)
    if not np.isfinite(limit) or limit <= 0:
        raise ValueError("请检查边缘时差范围。")
    offsets = ((np.arange(data.shape[1])-apex)/radius)**2
    parameters, stack = _shift_stack(data, limit, offsets, check, preview, seed)
    return CurvedRadon(parameters, stack, apex, radius)


def hyperbolic_radon(data, velocities, apex, first, pitch, check=lambda: None, *, preview=False, seed=None, origin_samples=0.):
    """Scan t = hypot(tau, offset/v), using absolute sample numbers even for a cropped gate."""
    radius = _aperture(data, apex, check)
    if not pitch or not all(np.isfinite(s) and s > 0 for s in pitch):
        raise ValueError("双曲线需要有效的时间和空间标尺，请在「数据 → 物理标尺」中核对。")
    low, high = velocities
    if not 0 < low < high < np.inf:
        raise ValueError("请将速度上限设为大于下限的正数。")
    dx_over_dt = pitch[0]/pitch[1]
    offsets = (np.arange(data.shape[1])-apex)*dx_over_dt
    nt, nx = data.shape
    if seed is not None and seed.origin_samples != origin_samples:
        seed = None
    speeds, result, missing = _scan_grid(low, high, VELOCITY_BINS, nt, preview, seed)
    padded = np.pad(np.asarray(data, dtype=np.float64), ((0, 1), (0, 0))).ravel()
    first = first + origin_samples
    if not np.isfinite(first) or first < -1e-8:
        raise ValueError("时间窗含负走时。请从时间零点之后框选，或关闭道头起点。")
    first = max(0., first)
    times = first + np.arange(nt, dtype=float)
    # Exclude out-of-gate columns without changing the full aperture divisor.
    for k in missing:
        speed = speeds[k]
        check()
        moveout = (offsets/speed)**2
        columns = np.flatnonzero(moveout < nt*(2*first+nt)).astype(np.int32)
        if not len(columns):
            result[:, k] = 0.
            continue
        step = max(1, 180000//len(columns))
        for start in range(0, nt, step):
            check()
            part = slice(start, start+step)
            position = np.sqrt(times[part, None]**2 + moveout[columns])-first
            np.minimum(position, nt, out=position)
            index = position.astype(np.int32)
            fraction = position-index
            index = index*nx + columns
            lo = padded[index]
            hi = padded[np.minimum(index+nx, nt*nx)]
            result[part, k] = np.mean(lo + (hi-lo)*fraction, axis=1)*(len(columns)/nx)
    if not np.isfinite(result).all():
        raise ValueError("振幅超出可计算范围，请先调整原始数据。")
    return CurvedRadon(speeds, result, apex, radius, dx_over_dt, origin_samples)


def instantaneous(data, gate, kind, dt=None, floor=.01, check=lambda: None):
    """Form the analytic signal on complete traces before cropping to a [start, stop) gate."""
    values, missing = _attribute_samples(data, gate, kind, dt, floor, check)
    return _attribute_result(values, missing, kind, floor)


def attribute_region(face, bounds, kind, dt, floor, check, *, block=None, levels=None):
    """Reuse complete traces across time gates. Large requests keep the gate-only allocation."""
    a, b, c, e = bounds
    nt, nx = face.shape
    if not (0 <= a <= b < nx and 0 <= c <= e < nt):
        raise ValueError("瞬时属性需要有效选区。")
    capacity = ATTRIBUTE_CACHE_POINTS // nt
    if b-a+1 > capacity:
        values, missing = _attribute_samples(face[:, a:b+1], (c, e+1), kind, dt, floor, check)
        return _attribute_result(values, missing, kind, floor, levels), None
    if block is None or a < block.first or b >= block.first + block.values.shape[1]:
        # A moving narrow gate on a large volume needs only nearby channels.
        width = nx if nx <= capacity else min(capacity, max(128, 2*(b-a+1)))
        first = max(0, min(nx-width, (a+b+1-width)//2))
        values, missing = _attribute_samples(face[:, first:first+width], (0, nt), kind, dt, floor, check)
        block = AttributeBlock(first, values, missing)
    check()
    channels = slice(a-block.first, b+1-block.first)
    values = block.values[c:e+1, channels]
    return _attribute_result(values, block.missing[channels], kind, floor, levels), block


def analytic_traces(traces):
    """Analytic signals on the last axis. Keep DC and the even Nyquist bin."""
    nt = traces.shape[-1]
    spectrum = fft.rfft(traces, axis=-1)
    spectrum[..., 1:(nt+1)//2] *= 2
    return fft.ifft(spectrum, n=nt, axis=-1)


def _attribute_samples(data, gate, kind, dt, floor, check):
    nt, nx = data.shape
    start, stop = gate
    if nt < 4 or not 0 <= start < stop <= nt or nx < 1:
        raise ValueError("瞬时属性需要有效选区，且原始道至少包含 4 个时间采样点。")
    if data.size > 8_000_000 or nt > 200000:
        raise ValueError("按完整道计算，请减少道数。每道最多 20 万点，合计最多 800 万点。")
    if kind not in ("envelope", "phase", "frequency") or not 0 <= floor <= 1:
        raise ValueError("请检查瞬时属性类型和振幅门限。")
    if dt is not None and not 0 < dt < np.inf:
        raise ValueError("请检查时间间隔。")
    check()
    finite = np.isfinite(data).all(axis=0)
    valid = np.flatnonzero(finite)
    if not len(valid):
        raise ValueError("所选道均含无效值，请选择完整的道。")
    out = np.full((stop-start, nx), np.nan)
    block = max(1, 180000//nt)
    for i in range(0, len(valid), block):
        check()
        cols = valid[i:i+block]
        z = analytic_traces(np.asarray(data[:, cols].T, dtype=float))
        envelope = np.abs(z)
        if kind == "envelope":
            values = envelope
        else:
            mask = (envelope > 0) & (envelope >= floor*envelope.max(axis=1, keepdims=True))
            if kind == "phase":
                values = np.angle(z, deg=True)
            else:
                # Central difference of unwrapped phase, one-sided at actual trace endpoints.
                delta = np.angle(z[:, 1:]*z[:, :-1].conj())/(2*np.pi*(dt or 1.))
                delta[~(mask[:, :-1] & mask[:, 1:])] = np.nan
                values = np.empty_like(envelope)
                values[:, 1:-1] = (delta[:, 1:] + delta[:, :-1])*.5
                values[:, 0], values[:, -1] = delta[:, 0], delta[:, -1]
            values[~mask] = np.nan
        out[:, cols] = values[:, start:stop].T
    check()
    return out, ~finite


def _attribute_result(out, missing, kind, floor, levels=None):
    if missing.all():
        raise ValueError("所选道均含无效值，请选择完整的道。")
    if not np.isfinite(out).any():
        raise ValueError("选区内没有有效属性值，请调整选区或降低振幅门限。")
    if kind == "phase":
        levels = (-180., 180.)
    elif levels is None:
        scale = float(np.nanpercentile(np.abs(out), 99.5)) or float(np.nanmax(np.abs(out))) or 1.
        levels = (0. if kind == "envelope" else -scale, scale)
    return Attribute(kind, out, int(missing.sum()), floor, levels)


def _refine_peaks(lags, coeff, best):
    """Interpolate a locally isolated |r| peak. Do not extrapolate or cross a polarity flip."""
    refined = np.full(len(best), np.nan)
    cols = np.flatnonzero((best > 0) & (best < len(lags)-1))
    middle = best[cols]
    left, peak, right = (coeff[middle+k, cols] for k in (-1, 0, 1))
    isolated = np.abs(peak) > np.maximum(np.abs(left), np.abs(right)) + 1e-12
    # A perfect isolated match needs no interpolation, even for a one-sample pulse.
    exact = np.abs(peak) >= 1.-1e-12
    valid = isolated & (exact | ((left*peak > 0) & (right*peak > 0)))
    shift = np.zeros(len(cols))
    np.divide(.5*(left-right), left-2*peak+right, out=shift, where=valid & ~exact)
    refined[cols[valid]] = lags[middle[valid]] + shift[valid]
    return refined


def _complete_overlap(x, y, lags, check):
    """Overlap sums for finite traces, without FFTs of masks or squared samples."""
    a, b = (np.array(block, dtype=np.float64, order="C", copy=True) for block in (x, y))
    a -= a.mean(axis=1, keepdims=True)
    b -= b.mean(axis=1, keepdims=True)
    nt = a.shape[1]
    first = np.maximum(-lags, 0)
    stop = nt - np.maximum(lags, 0)
    prefix = np.empty((len(a), nt+1))
    prefix[:, 0] = 0.

    def sums(block):
        np.cumsum(block, axis=1, out=prefix[:, 1:])
        return (prefix[:, stop] - prefix[:, first]).T

    # Only the requested lags must be free of circular wraparound.
    nfft = fft.next_fast_len(nt+int(lags[-1]), real=True)
    product = fft.rfft(a, nfft, axis=1).conj() * fft.rfft(b, nfft, axis=1)
    check()
    xy = fft.irfft(product, nfft, axis=1)[:, lags].T
    return ((stop-first)[:, None], sums(a), sums(b)[::-1],
            sums(a*a), sums(b*b)[::-1], xy)


def correlate_traces(reference, target, max_lag, check=lambda: None):
    """Pearson r between reference[t] and target[t+lag] over valid overlap per trace."""
    if reference.shape != target.shape:
        raise ValueError("两份数据的选区形状不同。")
    nt, nx = reference.shape
    if nt < 8 or nx < 1:
        raise ValueError("互相关分析至少需要 8 个时间采样点。")
    if nt > 200000 or reference.size > 8_000_000:
        raise ValueError("请框选不超过 20 万个时间采样、总计 800 万点的区域。")
    limit = min(int(max_lag), nt//3)
    if limit < 1 or (2*limit+1)*nx > 4_000_000:
        raise ValueError("请缩小道数或调整最大时移。")
    lags = np.arange(-limit, limit+1)
    nfft = fft.next_fast_len(2*nt-1, real=True)
    coeff = np.full((len(lags), nx), np.nan)
    gain = np.full(nx, np.nan)
    best = np.full(nx, -1, dtype=int)
    # Break equal peaks in favor of the smallest shift.
    order = np.argsort(np.abs(lags), kind="stable")
    chunk = max(1, 150000//nt)

    def components(block):
        finite = np.isfinite(block)
        v = np.where(finite, block, 0.).astype(np.float64)
        v -= v.sum(axis=1, keepdims=True)/np.maximum(1, finite.sum(axis=1, keepdims=True))
        v[~finite] = 0.
        return tuple(fft.rfft(a, nfft, axis=1) for a in (finite.astype(float), v, v*v))

    def cross(a, b):
        check()
        return fft.irfft(a.conj()*b, nfft, axis=1)[:, lags].T

    for start in range(0, nx, chunk):
        check()
        part = slice(start, start+chunk)
        x, y = reference[:, part].T, target[:, part].T
        if np.isfinite(x).all() and np.isfinite(y).all():
            count, sx, sy, xx, yy, xy = _complete_overlap(x, y, lags, check)
        else:
            fa, a, aa = components(x)
            fb, b, bb = components(y)
            count = np.rint(cross(fa, fb))
            sx, sy = cross(a, fb), cross(fa, b)
            xx, yy = cross(aa, fb), cross(fa, bb)
            xy = cross(a, b)
        n = np.maximum(1, count)
        vx, vy = xx - sx*sx/n, yy - sy*sy/n
        cov = xy - sx*sy/n
        usable = ((count >= max(6, (nt+1)//2)) &
                  (vx > 1e-12*xx.max(axis=0)) & (vy > 1e-12*yy.max(axis=0)))
        rr = coeff[:, part]
        rr[usable] = np.clip(cov[usable]/np.sqrt(vx[usable]*vy[usable]), -1, 1)
        score = np.nan_to_num(np.abs(rr), nan=-1)
        winners = order[np.argmax(np.round(score[order], 12), axis=0)]
        col = np.flatnonzero(usable.any(axis=0))
        row = winners[col]
        best[start+col] = row
        gain[start+col] = cov[row, col]/vx[row, col]
    if not (best >= 0).any():
        raise ValueError("没有可匹配的道，请检查选区内的有效采样和振幅变化。")
    check()
    return Correlation(lags, coeff, best, gain, _refine_peaks(lags, coeff, best))
