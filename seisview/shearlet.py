"""Undecimated, real, cone-adapted shearlets on a periodic 2D section.

The construction uses smooth windows on the Cartesian FFT grid. At every
frequency the squared analysis windows sum to one. See docs/shearlet.md for
the finite-grid and Nyquist conventions and the relation to FFST.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from scipy import fft


# First channel is the low-pass, followed by three directional scales.
COUNTS = (1, 4, 8, 16)
STARTS = (0, 1, 5, 13)
TITLES = ("低通", "粗尺度", "中尺度", "细尺度")


@dataclass(frozen=True)
class Band:
    level: int
    direction: int
    bins: np.ndarray
    power: np.ndarray
    fraction: float

    @property
    def slope(self):
        """Central event slope in samples per trace. Vertical is unbounded."""
        if self.level == 0:
            return None
        d, m = self.direction, COUNTS[self.level]//4
        if d == 0:
            return -math.inf
        if d < m:
            return -m/d
        if d <= 3*m:
            return d/m-2.
        return m/(4*m-d)

    @property
    def angle(self):
        """Index-plane event angle, positive towards later samples on the right."""
        return math.degrees(math.atan(self.slope)) if self.level else None

    @property
    def title(self):
        if not self.level:
            return TITLES[0]
        angle = self.angle
        return TITLES[self.level] + " · " + ("垂直" if not self.direction else
                                            f"{angle:+.1f}°" if angle else "水平")


@dataclass(frozen=True)
class Component:
    band: Band
    coefficient: np.ndarray
    reconstructed: np.ndarray
    remainder: np.ndarray
    peaks: tuple[float, float, float]


@dataclass(frozen=True)
class Frame:
    data: np.ndarray
    scale: float
    spectrum: np.ndarray
    bands: tuple[Band, ...]

    def dominant(self, level=None):
        start = STARTS[level] if level is not None else 0
        end = start+COUNTS[level] if level is not None else len(self.bands)
        return max(range(start, end), key=lambda k: self.bands[k].fraction)

    def nearest(self, level, dx, dt):
        """Match a line in sample coordinates, independent of drawing order."""
        if level not in (1, 2, 3) or not math.isfinite(math.hypot(dx, dt)) or (dx == dt == 0.):
            raise ValueError("请在方向尺度中沿同相轴拖出线段。")
        angle = math.degrees(math.atan2(dt, dx))
        start = STARTS[level]
        return min(range(start, start+COUNTS[level]),
                   key=lambda i: abs((self.bands[i].angle-angle+90.) % 180.-90.))

    def extract(self, index, check=lambda: None):
        """Apply W for the coefficients and W* W for this contribution."""
        if not 0 <= index < len(self.bands):
            raise ValueError("剪切波子带编号超出范围。")
        band = self.bands[index]
        check()
        work = np.zeros_like(self.spectrum, order="C")
        values = self.spectrum.ravel()[band.bins]

        def invert(multiplier):
            work.fill(0.)
            work.ravel()[band.bins] = values*multiplier
            a = fft.irfft2(work, s=self.data.shape, norm="ortho", overwrite_x=True)
            with np.errstate(over="ignore"):
                a *= self.scale
            if not np.isfinite(a).all():
                raise ValueError("分量超出数值范围，请核对原始振幅。")
            check()
            return a

        coeff = invert(np.sqrt(band.power))
        reconstruction = invert(band.power)
        with np.errstate(over="ignore"):
            remaining = self.data-reconstruction
        if not np.isfinite(remaining).all():
            raise ValueError("剩余振幅超出数值范围，请核对原始数据。")
        peaks = tuple(float(np.max(np.abs(values))) for values in (coeff, reconstruction, remaining))
        return Component(band, coeff, reconstruction, remaining, peaks)


def _rise(t):
    """Monotone squared response from 0 to 1, flat at both ends."""
    u = np.clip(t, 0., 1.)
    return np.sin((np.pi/2)*u*u*(3.-2.*u))**2


def _directional(level, radial, coordinate, nyquist, check):
    """Generate sparse squared windows. Adjacent directions share seams."""
    count = COUNTS[level]
    indices = np.flatnonzero(radial).astype(np.int32)
    radius = radial.ravel()[indices]
    position = coordinate.ravel()[indices]*(count//4)
    start = np.floor(position)
    second = radius*_rise(position-start)
    first = radius-second
    base = start.astype(np.uint8) % count
    following = (base+1) % count
    # On an even grid the two signs of a Nyquist frequency denote the same
    # bin. Split power across mirrored directions before taking square roots.
    edge = np.flatnonzero(nyquist.ravel()[indices])
    b, f, left, right = base[edge], following[edge], first[edge], second[edge]
    for k in range(count):
        check()
        power = np.where(base == k, first, np.where(following == k, second, 0.))
        mirror = (-k) % count
        if mirror != k and len(edge):
            reflected = np.where(b == mirror, left, np.where(f == mirror, right, 0.))
            power[edge] = .5*(power[edge]+reflected)
        keep = power > 0.
        yield k, indices[keep], power[keep]


def prepare(section, check=lambda: None):
    """Split energy by scale and direction without storing all coefficient images."""
    check()
    data = np.asarray(section)
    if data.ndim != 2 or data.dtype.kind not in "fiu":
        raise ValueError("剪切波变换需要二维实数时间剖面。")
    nt, nx = data.shape
    if min(nt, nx) < 16:
        raise ValueError("剪切波变换需要至少 16 道，每道至少 16 个采样点。")
    if data.size > 1_000_000:
        raise ValueError("剖面超过 100 万点，请先截取较小的剖面。")
    if not np.isfinite(data).all():
        raise ValueError("剖面含无效采样，请先核对缺失道和坏点。")
    scale = max(abs(float(data.min())), abs(float(data.max())))
    if not scale or not np.isfinite(scale):
        raise ValueError("剖面没有可供分解的有效振幅。")
    spectrum = fft.rfft2(np.asarray(data, dtype=np.float64)/scale, norm="ortho")
    check()
    energy = np.abs(spectrum)**2
    energy[:, 1:(nx+1)//2] *= 2.  # include the conjugate half-plane
    energy /= np.sum(energy)
    energy = energy.ravel()
    bands = []

    def add(level, k, bins, power):
        fraction = float(np.sum(energy[bins]*power))
        bands.append(Band(level, k, bins, power, fraction))

    # x increases by one trace, t by one sample. Event slope is -fx/ft.
    # Traverse both frequency cones on one periodic shear coordinate, with
    # seams at 1 and 3, horizontal events at 2, and vertical events at 0.
    ft = fft.fftfreq(nt)[:, None]
    fx = fft.rfftfreq(nx)[None, :]
    radius = np.maximum(abs(ft), fx)
    temporal = (abs(ft) >= fx) & (ft != 0.)
    coordinate = np.zeros_like(radius)
    np.divide(ft, fx, out=coordinate, where=fx > abs(ft))
    np.divide(-fx, ft, out=coordinate, where=temporal)
    coordinate[temporal] += 2.
    coordinate %= 4.
    nyquist = np.zeros_like(temporal)
    if nt % 2 == 0:
        nyquist[nt//2, :] = True
    if nx % 2 == 0:
        nyquist[:, -1] = True
    check()
    # Parabolic scaling increases radial frequency by four and halves the
    # spacing of adjacent shears. The outer band reaches the FFT boundary.
    high = _rise(128.*radius-1.)
    low = 1.-high
    indices = np.flatnonzero(low).astype(np.int32)
    add(0, 0, indices, low.ravel()[indices])
    del low
    for level in (1, 2, 3):
        following = _rise((128./4**level)*radius-1.) if level < 3 else 0.
        radial = high-following
        for k, bins, power in _directional(level, radial, coordinate, nyquist, check):
            add(level, k, bins, power)
        high = following
    return Frame(data, scale, spectrum, tuple(bands))


def example():
    """Three intersecting events, with slopes +1/2, -1/2 and zero."""
    i = np.arange(384)[:, None]
    j = np.arange(256)[None, :]-128

    def pulse(delay):
        a = (np.pi*.09*delay)**2
        return (1.-2.*a)*np.exp(-a)

    raw = pulse(i-158-.5*j) - .84*pulse(i-185+.5*j) + .68*pulse(i-202)
    return raw.astype(np.float32)
