"""Quality diagnostics on raw [sample, trace] data, independent of display gain."""
import math

import numpy as np
from scipy.ndimage import uniform_filter


def _smooth(a, size):
    return uniform_filter(a, size=size, mode="constant", cval=0., output=np.float64)


def _active(a, window):
    # Running sums can leave roundoff after a strong event has left the window.
    # Count actual nonzero inputs instead of imposing a data-dependent amplitude floor.
    return _smooth(a != 0, window) * math.prod(window) > .5


def _ratio(a, b):
    return np.divide(a, b, out=np.full_like(b, np.nan, dtype=np.float64), where=b > 0)


def _paired(a, b, metric, window, peak):
    valid = np.isfinite(a) & np.isfinite(b)
    a, b = np.where(valid, a, 0.), np.where(valid, b, 0.)
    weight = _smooth(valid, window)
    enough = weight * math.prod(window) > 1.5

    def mean(v):
        return _ratio(_smooth(v, window), np.where(enough, weight, 0.))

    if metric != "psnr":
        aa = np.maximum(0., mean(a*a))
    if metric in ("snr", "pearson"):
        aa[~_active(a, window)] = 0.
    if metric in ("snr", "psnr"):
        residual = a-b
        mse = np.maximum(0., mean(residual**2))
        mse[~_active(residual, window)] = 0.
        power = aa if metric == "snr" else peak**2
        # Preserve exact matches (+inf) and zero signal (-inf); 0/0 is undefined.
        with np.errstate(divide="ignore", invalid="ignore"):
            out = 10*np.log10(power/mse)
    else:
        x, y = mean(a), mean(b)
        bb = np.maximum(0., mean(b*b))
        if metric == "pearson":
            bb[~_active(b, window)] = 0.
        vx, vy = np.maximum(aa-x*x, 0.), np.maximum(bb-y*y, 0.)
        cov = mean(a*b)-x*y
        if metric == "pearson":
            denom = np.sqrt(vx*vy)
            denom[(vx <= 1e-12*aa) | (vy <= 1e-12*bb)] = 0.
            out = _ratio(cov, denom)
        else:
            # Bipolar seismic amplitudes. The same dynamic range applies to every window.
            c1, c2 = (.01*2*peak)**2, (.03*2*peak)**2
            out = _ratio((2*x*y+c1)*(2*cov+c2), (x*x+y*y+c1)*(vx+vy+c2))
        np.clip(out, -1., 1., out=out)
    out[~valid | ~enough] = np.nan
    return out


def _structure(a, metric, window, cutoff, gradients=None):
    valid = np.isfinite(a)
    if metric == "semblance":
        # Conventional zero-moveout semblance, with actual fold at each time.
        a = np.where(valid, a, 0.)
        across, along = (1, window[1]), (window[0], 1)
        stack = _smooth(a, across)
        fold = _smooth(valid, across)
        good = fold*window[1] > 1.5
        denom = _smooth(np.where(good, fold*_smooth(a*a, across), 0.), along)
        out = _ratio(_smooth(np.where(good, stack**2, 0.), along), denom)
        out[~valid | ~good | ~_active(a, window)] = np.nan
        return np.clip(out, 0., 1.)
    # The principal gradient is normal to the reflector. Downwards time is positive.
    t, x = gradients if gradients is not None else np.gradient(np.where(valid, a, np.nan))
    usable = valid & np.isfinite(t) & np.isfinite(x)
    t[~usable] = x[~usable] = 0.
    tt, xx, tx = (_smooth(v, window) for v in (t*t, x*x, t*x))
    gap = np.hypot(tt-xx, 2*tx)
    coherence = np.clip(_ratio(gap, tt+xx), 0., 1.)
    supported = (_smooth(usable, window)*math.prod(window) > 1.5) & _active((t != 0) | (x != 0), window)
    coherence[~valid | ~supported] = np.nan
    if metric == "coherence":
        return coherence
    angle = -.5*np.arctan2(2*tx, tt-xx)
    angle[~np.isfinite(coherence) | (coherence < cutoff) | (gap <= 0.)] = np.nan
    if metric == "angle":
        return np.degrees(angle)
    angle[np.abs(np.cos(angle)) < 1e-6] = np.nan
    return np.tan(angle)


def _preview_grid(a, b, metric, window, peak, cutoff):
    """Sample uniformly across the original extent, keeping gradients in native units."""
    stride = math.ceil(math.sqrt(a.size / 100_000))
    if metric == "semblance":
        # Preserve fold and stack across the full receiver axis.
        steps = (stride**2, 1)
    else:
        steps = (stride, stride)
    def centers(length, step):
        n = min(length, max(3, math.ceil(length/step)))
        return ((np.arange(n)+.5)*length/n).astype(int)

    rows, cols = axes = tuple(centers(length, step) for length, step in zip(a.shape, steps))
    scaled = tuple(1 if width == 1 else max(3, 2*round((width-1)*len(axis)/(2*length))+1)
                   for width, axis, length in zip(window, axes, a.shape))
    grid = np.ix_(rows, cols)
    sample = np.asarray(a[grid], dtype=float)
    if b is not None:
        return _paired(sample, np.asarray(b[grid], dtype=float), metric, scaled, peak)
    if metric == "semblance":
        return _structure(sample, metric, scaled, cutoff)

    def derivative(axis):
        # Differentiate neighboring raw samples *before* thinning the output.
        # A gradient on the coarser image would change the apparent dip.
        lo = np.maximum(axes[axis]-1, 0)
        hi = np.minimum(axes[axis]+1, a.shape[axis]-1)
        def at(indices):
            index = np.ix_(rows, indices) if axis else np.ix_(indices, cols)
            return np.asarray(a[index], dtype=float)
        width = hi-lo
        with np.errstate(invalid="ignore"):
            return (at(hi)-at(lo)) / (width if axis else width[:, None])

    return _structure(sample, metric, scaled, cutoff, (derivative(0), derivative(1)))


def local_map(a, b, metric, window, cutoff=.3, check=lambda: None, *, preview=False):
    """Odd rectangular windows clipped to the selection. Halos avoid tile seams."""
    paired = metric in ("snr", "psnr", "pearson", "ssim")
    if metric not in ("angle", "slope", "coherence", "semblance") and not paired:
        raise ValueError("未知分析指标。")
    if a.ndim != 2 or (paired and (b is None or b.shape != a.shape)):
        raise ValueError("需要两份对齐的原始剖面。")
    if a.size > 8_000_000:
        raise ValueError("选区超过 800 万点，请缩小范围。")
    if min(a.shape) < 1 or a.shape[0] < 2 or (not paired and a.shape[1] < 2):
        raise ValueError("请至少选择两个采样点，相干和倾角分析还需两道以上。")
    if len(window) != 2 or any(n < 1 or n % 2 == 0 for n in window):
        raise ValueError("时间窗和空间窗均需为正奇数。")
    peak = None
    if metric in ("psnr", "ssim"):
        peak = 0.
        for start in range(0, len(a), 256):
            check()
            u, v = a[start:start+256], b[start:start+256]
            mask = np.isfinite(u) & np.isfinite(v)
            peak = max(peak, float(np.max(np.abs(u.astype(float, copy=False)), where=mask, initial=0.)))
        if not peak:
            raise ValueError("A 在共同有效范围内无非零振幅，无法确定参考峰值。")
    if preview and a.size > 100_000:
        check()
        reduced = _preview_grid(a, b if paired else None, metric, window, peak, cutoff)
        return reduced.astype(np.float32), peak
    result = np.empty(a.shape, dtype=np.float32)
    # Bound scratch arrays in both directions, including very wide time gates.
    for i in range(0, len(a), 384):
        for j in range(0, a.shape[1], 1024):
            check()
            y, x = max(0, i-window[0]//2-1), max(0, j-window[1]//2-1)
            end, right = min(len(a), i+384), min(a.shape[1], j+1024)
            box = np.s_[y:end+window[0]//2+1, x:right+window[1]//2+1]
            block = np.asarray(a[box], dtype=float)
            if paired:
                out = _paired(block, np.asarray(b[box], dtype=float), metric, window, peak)
            else:
                out = _structure(block, metric, window, cutoff)
            result[i:end, j:right] = out[i-y:end-y, j-x:right-x]
    return result, peak


def shot_curves(a, b, bounds, check=lambda: None, progress=lambda *_: None):
    """One row per shot: relative L2 (%), RMSE, Pearson r, common finite count."""
    if a.shape != b.shape or a.ns < 2:
        raise ValueError("逐炮曲线需要两份网格相同、至少含两炮的数据。")
    x0, x1, t0, t1 = bounds
    rows = np.full((a.ns, 4), np.nan)
    for i in range(a.ns):
        check()
        u, v = (vol.slice_view("shot", i)[t0:t1+1, x0:x1+1] for vol in (a, b))
        # Merge centered block moments to avoid cancellation on DC-biased data.
        n, mx, my, xx, yy, xy, error = 0, 0., 0., 0., 0., 0., 0.
        step = max(1, 262144//u.shape[1])
        for start in range(0, len(u), step):
            check()
            p, q = u[start:start+step], v[start:start+step]
            common = np.isfinite(p) & np.isfinite(q)
            x, y = p[common].astype(float), q[common].astype(float)
            m = len(x)
            if not m:
                continue
            error += np.square(x-y).sum()
            ex, ey = x.mean(), y.mean()
            dx, dy = ex-mx, ey-my
            x -= ex
            y -= ey
            weight = n*m/(n+m)
            xx += np.square(x).sum()+weight*dx*dx
            yy += np.square(y).sum()+weight*dy*dy
            xy += (x*y).sum()+weight*dx*dy
            n += m
            mx += dx*m/n
            my += dy*m/n
        rows[i, 3] = n
        if n:
            energy = xx+n*mx*mx
            if energy > 0:
                rows[i, 0] = 100*math.sqrt(error/energy)
            rows[i, 1] = math.sqrt(error/n)
            if xx > 0 and yy > 0:
                rows[i, 2] = np.clip(xy/math.sqrt(xx)/math.sqrt(yy), -1., 1.)
        if i % max(1, a.ns//100) == 0:
            progress(i+1, a.ns)
    return rows
