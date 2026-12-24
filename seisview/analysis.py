"""Numerical analysis of original samples. Sections are [sample, channel]."""
from dataclasses import dataclass
import math

import numpy as np
from scipy import fft


def _window(n):
    return np.hanning(n+1)[:-1] if n >= 4 else np.ones(n)


def _check(section, dt):
    if section.shape[0] < 4:
        raise ValueError("时间窗至少需要 4 个采样点。")
    if not math.isfinite(dt) or dt <= 0:
        raise ValueError("请先设置有效的时间采样间隔。")
    if section.shape[0] > 2_000_000:
        raise ValueError("时间窗过长，请缩小至 200 万个采样点以内。")


def _finite(block):
    if not np.isfinite(block).all():
        raise ValueError("选区含缺失或无穷值，请缩小选区或切换数据。")
    return np.asarray(block, dtype=np.float64)


def _amplitudes(block, window):
    centered = block - block.mean(axis=-1, keepdims=True)
    values = np.abs(fft.rfft(centered*window, axis=-1)) / window.sum()
    values[..., 1:(None if len(window) % 2 else -1)] *= 2
    return values


def amplitude(section, dt, check=lambda: None):
    """Mean of one-sided amplitudes, avoiding cancellation between opposed traces."""
    _check(section, dt)
    n, cols = section.shape
    window = _window(n)
    values = np.zeros(n//2+1)
    chunk = max(1, 500_000//n)
    for i in range(0, cols, chunk):
        check()
        block = _finite(section[:, i:i+chunk].T)
        values += _amplitudes(block, window).sum(axis=0)
    return fft.rfftfreq(n, dt), values/cols


def band(freq, values):
    """Peak and contiguous half-power bandwidth (frequency bins, excluding DC)."""
    i = 1+np.argmax(values[1:])
    if values[i] <= 0:
        return None
    threshold = values[i]/math.sqrt(2)
    a = b = i
    while a > 1 and values[a-1] >= threshold:
        a -= 1
    while b+1 < len(values) and values[b+1] >= threshold:
        b += 1
    return freq[i], freq[a], freq[b]


@dataclass(frozen=True)
class Spectrum:
    x: np.ndarray
    freq: np.ndarray
    db: np.ndarray
    peak: float


def _image(x, freq, amp, allow_silent):
    peak = amp.max()
    if peak == 0 and allow_silent:
        return Spectrum(x, freq, np.full(amp.shape, -120, dtype=np.float32), 0.)
    if peak <= 0 or not np.isfinite(peak):
        raise ValueError("去均值后无有效频谱。")
    db = 20*np.log10(np.maximum(amp/peak, 1e-6))
    return Spectrum(x, freq, db.astype(np.float32), float(peak))


def common_reference(images):
    """Shift amplitude dB to one reference without mutating the individual spectra."""
    reference = max(image.peak for image in images)
    if reference == 0:
        raise ValueError("去均值后无有效频谱。")
    result = []
    for image in images:
        if image.peak in (0, reference):
            result.append(image)
        else:
            offset = 20 * (math.log10(image.peak) - math.log10(reference))
            result.append(Spectrum(image.x, image.freq, image.db + np.float32(offset), image.peak))
    return result


def spectrogram(trace, dt, start=0, length=0, *, allow_silent=False):
    _check(trace, dt)
    n = len(trace)
    if n < 8:
        raise ValueError("时频图至少需要 8 个采样点。")
    length = length or min(256, max(4, 2**int(math.log2(n/4))))
    if not 4 <= length < n or length > 4096:
        raise ValueError("窗长需小于选中采样数，请调整窗长或选择自动。")
    hop = min(max(1, length//8, math.ceil(n/4096)), n-length)
    frames = np.lib.stride_tricks.sliding_window_view(_finite(trace), length)[::hop]
    centers = start + np.arange(len(frames))*hop + (length-1)/2
    return _image(centers*dt, fft.rfftfreq(length, dt), _amplitudes(frames, _window(length)).T, allow_silent)


def fk(section, dt, spacing, *, allow_silent=False):
    """Positive temporal frequency. cos(2π(ft-kx)) peaks at +k, in cycles per unit."""
    _check(section, dt)
    nt, nx = section.shape
    if nx < 2:
        raise ValueError("f-k 谱需要至少两道，请扩大选区。")
    if section.size > 8_000_000:
        raise ValueError("f-k 谱选区超过 800 万点，请先框选更小的范围。")
    if not math.isfinite(spacing) or spacing <= 0:
        raise ValueError("空间采样间隔无效。")
    data = _finite(section)
    centered = data - data.mean(axis=0)
    centered *= _window(nt)[:, None]
    centered *= _window(nx)
    values = fft.rfft(centered, axis=0, overwrite_x=True)
    values = fft.ifft(values, axis=1, overwrite_x=True)
    amp = fft.fftshift(np.abs(values), axes=1)
    return _image(fft.fftshift(fft.fftfreq(nx, spacing)), fft.rfftfreq(nt, dt), amp, allow_silent)


def _blocks(data):
    step = max(1, 400_000//data.shape[1])
    for i in range(0, len(data), step):
        yield np.asarray(data[i:i+step], dtype=np.float64)


def statistics(data, check=lambda: None):
    count = 0
    total = energy = 0.
    low, high = math.inf, -math.inf
    for block in _blocks(data):
        check()
        valid = block[np.isfinite(block)]
        if valid.size:
            count += valid.size
            low, high = min(low, valid.min()), max(high, valid.max())
            total += valid.sum()
            energy += np.square(valid).sum()
    return dict(有效点=f"{count} / {data.size}", 有效率=f"{count/data.size:.2%}",
                最小值=low if count else None, 最大值=high if count else None,
                均值=total/count if count else None, RMS=math.sqrt(energy/count) if count else None,
                能量=energy if count else None)


def compare(reference, other, check=lambda: None):
    """Pearson r and relative L2 error on common finite samples only."""
    if reference.shape != other.shape:
        raise ValueError("选区大小不一致。")
    count = 0
    mx = my = xx = yy = xy = error = energy = 0.
    for a, b in zip(_blocks(reference), _blocks(other)):
        check()
        mask = np.isfinite(a) & np.isfinite(b)
        x, y = a[mask], b[mask]
        n = len(x)
        if not n:
            continue
        error += np.square(x-y).sum()
        energy += np.square(x).sum()
        # Merge centered moments so large constant offsets do not spoil r.
        u, v = x.mean(), y.mean()
        dx, dy = u-mx, v-my
        x -= u
        y -= v
        weight = count*n/(count+n)
        count += n
        mx += dx*n/count
        my += dy*n/count
        xx += np.square(x).sum() + weight*dx*dx
        yy += np.square(y).sum() + weight*dy*dy
        xy += (x*y).sum() + weight*dx*dy
    r = np.clip(xy/math.sqrt(xx*yy), -1, 1) if xx > 0 and yy > 0 else None
    return {"共同有效点": str(count), "相关系数": r,
            "相对误差": f"{math.sqrt(error/energy):.3%}" if energy else None}


def spacing(vol, mode):
    x = vol.ds if mode == "recv" else vol.dx
    y = vol.ds if mode == "time" else vol.dt
    if mode != "time" and vol.meta.get("time_known") is False:
        return None
    if vol.meta.get("geometry_known") is False or not all(
            math.isfinite(v) and v > 0 for v in (x, y)):
        return None
    return x, y


def measure(vol, mode, a, b):
    x, y = abs(b[0]-a[0]), abs(b[1]-a[1])
    result = {"炮号差" if mode == "recv" else "道号差": str(x),
              "炮号差" if mode == "time" else "采样点差": str(y)}
    step = spacing(vol, mode)
    if not step:
        return result
    delta, duration = x*step[0], y*step[1]
    if mode == "time":
        result.update(检波点距离=f"{delta:g} m", 炮点距离=f"{duration:g} m")
    else:
        if not vol.is_single_trace:
            result["水平距离"] = f"{delta:g} m"
        result["时间差"] = f"{duration*1000:g} ms"
        if not vol.is_single_trace:
            result["视速度"] = f"{delta/duration:.6g} m/s" if duration else None
    return result
