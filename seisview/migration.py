"""Two-dimensional constant-velocity Stolt migration of one zero-offset line.

Time is two-way vertical time, full medium velocity is in m/s and the spatial
axis is regular midpoint distance. See docs/migration.md for the convention.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import fft


@dataclass(frozen=True)
class Sampling:
    dt: float
    dx: float
    taper_pct: int = 5

    def validate(self):
        if not 1.e-6 <= self.dt <= 1:
            raise ValueError("采样间隔须在 0.001 至 1000 ms 之间。")
        if not 1.e-4 <= self.dx <= 1.e6:
            raise ValueError("请填写有效的相邻成像点间距，单位为米。")
        if not 0 <= self.taper_pct <= 25:
            raise ValueError("每侧渐消比例应在 0% 到 25% 之间。")


@dataclass(frozen=True)
class Prepared:
    """Only the forward transform can be reused when velocity changes."""
    sampling: Sampling
    shape: tuple[int, int]
    nfft: int
    spectrum: np.ndarray
    scale: float
    edge: int


@dataclass(frozen=True)
class Image:
    sampling: Sampling
    velocity: float
    values: np.ndarray
    edge: int
    padded_shape: tuple[int, int]

    @property
    def time(self):
        return np.arange(len(self.values))*self.sampling.dt

    @property
    def distance(self):
        return np.arange(self.values.shape[1])*self.sampling.dx

    @property
    def depth(self):
        return self.time*(.5*self.velocity)

    def diffraction(self, at, t0):
        """Point-diffractor arrival in the *input* section for a given image location."""
        return np.hypot(t0, 2.*(self.distance-at)/self.velocity)


def prepare(section, sampling: Sampling, check=lambda: None):
    """Pad in time and space, transform space × time, centre phase for interpolation."""
    sampling.validate()
    check()
    data = np.asarray(section)
    if data.ndim != 2 or data.dtype.kind not in "fiu":
        raise ValueError("零偏移距成像需要实数时间剖面。")
    nt, nx = data.shape
    if nt < 16 or nx < 8:
        raise ValueError("零偏移距成像需要至少 8 道、每道 16 个采样点。")
    if data.size > 1_000_000:
        raise ValueError("剖面超过 100 万点，请先截取较小的剖面。")
    if not np.isfinite(data).all():
        raise ValueError("剖面含无效采样，请先核对缺失道和坏点。")
    scale = max(abs(float(data.min())), abs(float(data.max())))
    if not scale or not np.isfinite(scale):
        raise ValueError("剖面没有可用于成像的有效振幅。")
    traces = np.array(data.T, dtype=np.float64, order="C", copy=True)
    traces /= scale
    edge = round(nx*sampling.taper_pct/100)
    if edge:
        ramp = .5-.5*np.cos(np.pi*np.arange(edge)/edge)
        traces[:edge] *= ramp[:, None]
        traces[-edge:] *= ramp[::-1, None]
    # Extra temporal samples allow accurate interpolation of the complex
    # spectrum. Spatial padding separates opposite ends of the finite line.
    ntf = fft.next_fast_len(4*nt, real=True)
    nxf = fft.next_fast_len(2*nx)
    check()
    spectrum = fft.rfft2(traces, s=(nxf, ntf))
    check()
    centre = np.pi*(nt-1)/ntf
    spectrum *= np.exp(1j*centre*np.arange(spectrum.shape[1]))
    return Prepared(sampling, data.shape, ntf, spectrum, scale, edge)


def _interpolate(spectrum, q):
    """Four-point Lagrange interpolation, linear in the two boundary intervals."""
    row = np.arange(len(spectrum))[:, None]
    last = spectrum.shape[1]-1
    i = np.minimum(q.astype(np.intp), last-1)
    r = q-i
    a, b = spectrum[row, i], spectrum[row, i+1]
    value = a + r*(b-a)
    left = spectrum[row, np.maximum(i-1, 0)]
    right = spectrum[row, np.minimum(i+2, last)]
    # Newton's divided differences, written as a correction to the secant.
    curvature = (2-r)*(left-2*a+b) + (1+r)*(a-2*b+right)
    value += np.where((i > 0) & (i+1 < last), r*(r-1)*curvature/6, 0.)
    return value


def focus(plan: Prepared, velocity, check=lambda: None):
    """Map vertical-time frequency to input frequency with its Jacobian."""
    if not 1 <= velocity <= 100000:
        raise ValueError("请输入 1 至 100000 m/s 的恒定介质速度。")
    check()
    s = plan.sampling
    nt, nx = plan.shape
    nxf, nf = plan.spectrum.shape
    # With two-way time, the exploding-reflector speed is v/2. In FFT bins
    # q = sqrt(k_tau² + (v k_x / (2 df))²). Real time traces supply the
    # negative-frequency half by conjugate symmetry in the inverse rfft2.
    horizontal = fft.fftfreq(nxf, s.dx)*(.5*velocity*s.dt*plan.nfft)
    vertical = np.arange(nf, dtype=np.float64)
    centre = np.pi*(nt-1)/plan.nfft
    mapped = np.empty_like(plan.spectrum)
    block = max(1, 100_000//nf)
    for start in range(0, nxf, block):
        check()
        part = slice(start, start+block)
        q = np.hypot(horizontal[part, None], vertical)
        # No extrapolation beyond the measured band. Preserve the joint DC.
        weight = np.divide(vertical, q, out=np.ones_like(q), where=q > 0)
        weight[q > nf-1] = 0.
        np.minimum(q, nf-1, out=q)
        values = _interpolate(plan.spectrum[part], q)
        mapped[part] = values*weight*np.exp(-1j*centre*q)
    check()
    result = fft.irfft2(mapped, s=(nxf, plan.nfft), overwrite_x=True)
    check()
    with np.errstate(over="ignore"):
        data = np.ascontiguousarray(result[:nx, :nt].T)*plan.scale
    if not np.isfinite(data).all():
        raise ValueError("成像振幅超出数值范围，请核对原始数据。")
    return Image(s, velocity, data, plan.edge, (plan.nfft, nxf))


EXAMPLE_VELOCITY = 2000.
EXAMPLE_POINTS = ((400., .32), (800., .68), (1200., .46))


def example():
    """Three known point responses and a horizontal event on a regular line."""
    sampling = Sampling(.002, 8.)
    time = np.arange(601)*sampling.dt
    distance = np.arange(201)*sampling.dx
    traces = np.zeros((len(time), len(distance)))

    def wavelet(delay):
        phase = (np.pi*24.*delay)**2
        return (1-2*phase)*np.exp(-phase)

    for (x, t0), amplitude in zip(EXAMPLE_POINTS, (1., -.95, .78)):
        arrival = np.sqrt(t0*t0 + (2.*(distance-x)/EXAMPLE_VELOCITY)**2)
        traces += amplitude*wavelet(time[:, None]-arrival)
    traces += .35*wavelet(time[:, None]-.94)
    return traces.astype(np.float32), sampling
