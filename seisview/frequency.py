"""Frequency/trace imaging and phase-preserving, read-only component previews.

The vertical axis is sample time. Positive horizontal k follows the convention
in analysis.fk: cos(2π(ft-kx)). Mask parameters use cycles/sample and
samples/trace internally, so indexed inputs need no assumed physical units.
"""
from dataclasses import dataclass
import math

import numpy as np
from scipy import fft

from . import analysis


def _check(section, dt):
    analysis._check(section, dt)
    if section.shape[1] < 2:
        raise ValueError("至少需要两道，请扩大选区。")
    if section.size > 8_000_000:
        raise ValueError("选区超过 800 万点，请缩小范围。")


def fx(section, dt, first=0, *, per_trace=False, check=lambda: None):
    return fx_magnitude(section, dt, first, per_trace=per_trace, check=check).as_db(True)


def fx_magnitude(section, dt, first=0, *, per_trace=False, check=lambda: None):
    """Keep each column of the same one-sided spectrum used in the amplitude tab."""
    _check(section, dt)
    nt, nx = section.shape
    win = analysis._window(nt)
    amp = np.empty((nt//2+1, nx), dtype=np.float32)
    block = max(1, 500_000//nt)
    for i in range(0, nx, block):
        check()
        data = analysis._finite(section[:, i:i+block].T)
        values = analysis._amplitudes(data, win)
        if per_trace:
            peaks = values.max(axis=1, keepdims=True)
            np.divide(values, peaks, out=values, where=peaks > 0)
        amp[:, i:i+block] = values.T
    check()
    return analysis.Magnitude(first + np.arange(nx), fft.rfftfreq(nt, dt), amp)


def _ramp(x):
    return .5 - .5*np.cos(np.pi*np.clip(x, 0., 1.))


def _lowpass(freq, edge, width):
    return _ramp((edge + width - freq)/(2*width))


def _bounds(low, high, nyquist):
    if not (0 <= low < high <= nyquist):
        raise ValueError("频率范围应在 0 至奈奎斯特频率之间，下限须小于上限。")


@dataclass(frozen=True)
class Transform:
    """Complex coefficients stay local to the current slice and transform kind."""
    spectrum: np.ndarray
    shape: tuple
    pad: tuple
    scale: float
    spatial: bool

    def inverse(self, weight, check):
        nt, nx = self.shape
        pt, px = self.pad
        check()
        data = self.spectrum * weight
        if self.spatial:
            data = fft.fft(data, axis=1, overwrite_x=True)
        check()
        data = fft.irfft(data, n=nt+2*pt, axis=0, overwrite_x=True)
        out = np.ascontiguousarray(data[pt:pt+nt, px:px+nx])
        out *= self.scale
        return out

    def band(self, low, high, dt, check=lambda: None):
        _bounds(low, high, .5/dt)
        n = self.shape[0] + 2*self.pad[0]
        f = fft.rfftfreq(n, dt).astype('f')[:, None]
        w = min((high-low)*.25, max(1./(n*dt), .06*(high-low)))
        left = _lowpass(f, low, w) if low else 0.
        right = _lowpass(f, high, w) if high < .5/dt else np.ones_like(f)
        return self.inverse(right-left, check)

    def fan(self, lo, hi, check=lambda: None):
        """Taper both fan edges by roughly one horizontal Fourier bin."""
        if not self.spatial or not lo < hi:
            raise ValueError("请拖动选择有宽度的扇形区域。")
        n = self.shape[0] + 2*self.pad[0]
        m = self.spectrum.shape[1]
        f = fft.rfftfreq(n).astype('f')[:, None]
        k = fft.fftfreq(m).astype('f')[None, :]
        weight = np.ones(self.spectrum.shape, dtype='f')
        if math.isfinite(lo):
            weight *= _ramp(.5 + (k-lo*f)*m)
        check()
        if math.isfinite(hi):
            weight *= _ramp(.5 + (hi*f-k)*m)
        # DC and Nyquist bins have no unambiguous propagation direction.
        weight[0] = 0
        if n % 2 == 0:
            weight[-1] = 0
        if m % 2 == 0:
            weight[:, m//2] = 0
        return self.inverse(weight, check)


def transform(section, spatial=False, check=lambda: None):
    """Reflect in time for bands. Zero-pad f-k without extending edge traces into false events."""
    _check(section, 1.)
    if not np.isfinite(section).all():
        raise ValueError("选区含缺失或无穷值，请缩小选区。")
    nt, nx = section.shape
    pt = min(96, nt//3)
    px = min(32, nx//4) if spatial else 0
    check()
    scale = max(abs(float(section.min())), abs(float(section.max()))) or 1.
    data = np.divide(section, scale, dtype=np.float64).astype('f')
    if spatial:
        # The f-k display also removes each trace's DC component. Do this
        # before padding so a constant offset never contributes to a fan.
        data -= data.mean(axis=0, dtype=np.float64, keepdims=True)
    data = np.pad(data, ((pt, pt), (px, px)), mode="constant" if spatial else "reflect")
    check()
    spec = fft.rfft(data, axis=0, overwrite_x=True)
    if spatial:
        check()
        spec = fft.ifft(spec, axis=1, overwrite_x=True)
    return Transform(spec, section.shape, (pt, px), scale, spatial)


def split(section, dt, edges, check=lambda: None):
    """Complementary cosine transitions. Reconstruct the original, including its mean."""
    low, high = edges
    _bounds(low, high, .5/dt)
    if low == 0 or high >= .5/dt:
        raise ValueError("两个分频点须在 0 与奈奎斯特频率之间。")
    tr = transform(section, check=check)
    n = tr.shape[0]+2*tr.pad[0]
    f = fft.rfftfreq(n, dt).astype('f')[:, None]
    w = min(low, (.5/dt-high), (high-low)/3, max(1./(n*dt), (high-low)*.08))
    lp = _lowpass(f, low, w)
    hp = 1-_lowpass(f, high, w)
    result = np.empty((3, *section.shape), dtype='f')
    result[0] = tr.inverse(lp, check)
    result[2] = tr.inverse(hp, check)
    check()
    result[1] = section - result[0] - result[2]
    return result


def slopes(f, k, dt, pitch):
    """Return signed samples/trace plus apparent velocity when calibrated."""
    if f <= 0 or not np.isfinite(f+k):
        return None, None
    return k*(pitch or 1.) / (f*(dt or 1.)), f/k if dt and pitch and k else None
