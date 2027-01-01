"""Numerical analysis of original samples. Sections are [sample, channel]."""
from dataclasses import dataclass, replace
from functools import lru_cache
import math

import numpy as np
from scipy import fft

from . import calibration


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


def amplitude(section, dt, check=lambda: None, *, subtract=None):
    """Mean of one-sided amplitudes, avoiding cancellation between opposed traces."""
    _check(section, dt)
    n, cols = section.shape
    window = _window(n)
    values = np.zeros(n//2+1)
    chunk = max(1, 500_000//n)
    for i in range(0, cols, chunk):
        check()
        block = _finite(section[:, i:i+chunk].T)
        if subtract is not None:
            block = block - _finite(subtract[:, i:i+chunk].T)
        values += _amplitudes(block, window).sum(axis=0)
    return fft.rfftfreq(n, dt), values/cols


def autocorrelation(trace, check=lambda: None):
    """Positive half of linear, demeaned autocorrelation, normalized at zero."""
    _check(trace, 1.)
    values = _finite(trace)
    if values.ndim != 1:
        raise ValueError("自相关需要一条地震道。")
    scale = np.max(np.abs(values))
    if not scale or values.min() == values.max():
        raise ValueError("时间窗内没有振幅变化，无法归一化自相关。")
    centered = values/scale
    centered -= centered.mean()
    check()
    size = fft.next_fast_len(2*len(trace)-1, real=True)
    spectrum = fft.rfft(centered, size)
    check()
    corr = fft.irfft(spectrum.real**2 + spectrum.imag**2, size)[:len(trace)]
    return corr / corr[0]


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
    edge: np.ndarray | None = None  # Morlet edge margin in horizontal-axis units


@dataclass(frozen=True)
class Magnitude:
    """Linear amplitudes before conversion to display dB or application of a floor."""
    x: np.ndarray | None
    freq: np.ndarray
    values: np.ndarray
    edge: np.ndarray | None = None

    def as_db(self, allow_silent):
        return replace(_image(self.x, self.freq, self.values, allow_silent), edge=self.edge)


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
            result.append(replace(image, db=image.db + np.float32(offset)))
    return result


def spectrogram(trace, dt, start=0, length=0, *, allow_silent=False):
    return stft_magnitude(trace, dt, start, length).as_db(allow_silent)


def stft_magnitude(trace, dt, start=0, length=0):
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
    return Magnitude(centers*dt, fft.rfftfreq(length, dt), _amplitudes(frames, _window(length)).T)


MORLET_ROWS = 128
MORLET_MAX = 65536


def morlet_grid(n, omega):
    """Uniform positive centre frequencies in cycles/sample, and scales in samples."""
    # Keep four Gaussian standard deviations across the gate at the lowest
    # frequency and two frequency-domain standard deviations below Nyquist.
    low, high = 2*omega/(np.pi*n), .5*omega/(omega+2)
    freq = np.linspace(low, high, min(MORLET_ROWS, n))
    return freq, omega/(2*np.pi*freq)


def _morlet_bank(size, scales, omega):
    # Analytic, zero-mean Morlet, L1 dilation (unit centre gain). Only positive
    # frequencies are needed. Doubling here compensates for the negative half
    # of a real sinusoid, as in the one-sided STFT amplitude.
    w = fft.rfftfreq(size) * (2*np.pi)
    z = scales[:, None]*w
    response = np.exp(-.5*(z-omega)**2) - np.exp(-.5*omega**2)*np.exp(-.5*z*z)
    response *= 2/(1-np.exp(-omega**2))
    response[:, 0] = 0.
    if size % 2 == 0:
        response[:, -1] *= .5
    return response.astype(np.float32)


@lru_cache(maxsize=4)
def _short_morlet_bank(n, size, omega):
    # Sample-relative frequencies make the same kernels reusable at any dt.
    return _morlet_bank(size, morlet_grid(n, omega)[1], omega)


def morlet(trace, dt, start=0, omega=6, *, allow_silent=False, check=lambda: None):
    image, scale = _morlet_transform(trace, dt, start, omega, check)
    image = image.as_db(allow_silent)
    return replace(image, peak=image.peak*scale)


def morlet_magnitude(trace, dt, start=0, omega=6, *, check=lambda: None):
    image, scale = _morlet_transform(trace, dt, start, omega, check)
    # The transform is computed on a scaled trace to keep the float32 FFT
    # well conditioned. Restore its actual amplitude before comparing sources.
    return replace(image, values=np.multiply(image.values, scale, dtype=np.float64))


def _morlet_transform(trace, dt, start, omega, check):
    """Complex Morlet CWT magnitude over one gate at every input sample."""
    if trace.ndim != 1:
        raise ValueError("Morlet CWT 需要一条地震道。")
    _check(trace, dt)
    n = len(trace)
    if n < 16:
        raise ValueError("Morlet CWT 至少需要 16 个采样点，请扩大选区。")
    if n > MORLET_MAX:
        raise ValueError("Morlet CWT 单次最多分析 65536 个采样点，请缩小时间选区。")
    if omega not in (4, 6, 10):
        raise ValueError("无效的 Morlet 分辨率参数。")
    check()
    values = _finite(trace)
    centered = values-values.mean()
    scale = float(np.max(np.abs(centered))) if values.max() != values.min() else 0.
    freqs, scales = morlet_grid(n, omega)
    size = fft.next_fast_len(2*n)
    amp = np.zeros((len(freqs), n), dtype=np.float32)
    if scale:
        spectrum = fft.rfft((centered/scale).astype(np.float32), n=size)
        bank = _short_morlet_bank(n, size, omega) if n <= 4096 else None
        batch = max(1, min(len(freqs), 524288//size))
        for i in range(0, len(freqs), batch):
            check()
            part = slice(i, i+batch)
            filters = bank[part] if bank is not None else _morlet_bank(size, scales[part], omega)
            coeff = np.zeros((len(filters), size), dtype=np.complex64)
            np.multiply(spectrum, filters, out=coeff[:, :len(spectrum)])
            result = fft.ifft(coeff, axis=1, overwrite_x=True, workers=1)
            np.abs(result[:, :n], out=amp[part])
    check()
    return Magnitude((start+np.arange(n))*dt, freqs/dt, amp, np.sqrt(2.)*scales*dt), scale


def fk(section, dt, spacing, *, allow_silent=False):
    return fk_magnitude(section, dt, spacing).as_db(allow_silent)


def fk_magnitude(section, dt, spacing):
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
    return Magnitude(fft.fftshift(fft.fftfreq(nx, spacing)), fft.rfftfreq(nt, dt), amp)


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
    return dict(有效点=f"{count} / {data.size}", 有效率=count/data.size,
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
    r = None
    if xx > 0 and yy > 0:
        r = (math.copysign(1., xy) if xx == yy == abs(xy)
             else float(np.clip(xy/math.sqrt(xx)/math.sqrt(yy), -1, 1)))
    return {"共同有效点": count, "相关系数": r,
            "相对误差": math.sqrt(error/energy) if energy else None}


def spacing(vol, mode):
    """Quantities such as velocity require both physical intervals."""
    x, y = calibration.axes(vol, mode)
    return (x, y) if x and y else None


def measure(vol, mode, a, b):
    x, y = abs(b[0]-a[0]), abs(b[1]-a[1])
    result = {"炮号差" if mode == "recv" else "道号差": str(x),
              "炮号差" if mode == "time" else "采样点差": str(y)}
    dx, dy = calibration.axes(vol, mode)
    if mode == "time":
        if dx:
            result["检波点距离"] = f"{x*dx:g} m"
        if dy:
            result["炮点距离"] = f"{y*dy:g} m"
    else:
        if dx and not vol.is_single_trace:
            result["水平距离"] = f"{x*dx:g} m"
        if dy and (vol.meta.get("geometry_known", True) or "scale_sources" in vol.meta):
            result["时间差"] = f"{y*dy*1000:g} ms"
        if dx and dy and not vol.is_single_trace:
            result["视速度"] = f"{x*dx/(y*dy):.6g} m/s" if y else None
    return result
