"""Paired seismic spectra. Arithmetic always precedes display normalization."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from . import analysis as calc, frequency


@dataclass(frozen=True)
class SpectralPair:
    indices: tuple[int, int]
    operation: str
    a: calc.Magnitude
    b: calc.Magnitude
    values: np.ndarray
    peak: float
    limit: float
    floor_db: int | None
    valid: int
    strongest: float

    @property
    def unit(self):
        return "dB" if self.operation == "gain" else "振幅"

    @property
    def formula(self):
        return {"delta": "|F(B)| − |F(A)|", "gain": "20 log₁₀ (|F(B)| / |F(A)|)",
                "residual": "|F(B − A)|"}[self.operation]

    def scale(self, view, gain_range=12):
        if view in (0, 1):
            return (0., self.peak or 1.), "viridis", "振幅"
        if self.operation == "residual":
            return (0., self.limit or self.peak or 1.), "viridis", "振幅"
        high = gain_range if self.operation == "gain" else (self.limit or self.peak or 1.)
        return (-high, high), "balance", self.unit

    def array(self, view):
        return (self.a.values, self.b.values, self.values)[view]

    def singletons(self):
        """Valid gain bins with neither neighbour present need a marker."""
        if self.operation != "gain" or self.values.ndim != 1:
            return None
        valid = np.isfinite(self.values)
        isolated = valid.copy()
        isolated[1:] &= ~valid[:-1]
        isolated[:-1] &= ~valid[1:]
        return np.flatnonzero(isolated)


def _gain(x, y, floor, check):
    """Bound temporary masks and peak searches, even for a full 128 × 65536 CWT."""
    values = np.full_like(x, np.nan)
    rows = max(1, 262_144 // (x.shape[1] if x.ndim == 2 else 1))
    valid = 0
    peak = reading = 0.
    for start in range(0, len(x), rows):
        check()
        block = slice(start, start+rows)
        a, b, out = x[block], y[block], values[block]
        mask = (a >= floor) & (b >= floor) & (a > 0) & (b > 0)
        count = int(np.count_nonzero(mask))
        if not count:
            continue
        valid += count
        np.divide(b, a, out=out, where=mask)
        np.log10(out, out=out, where=mask)
        out *= 20.
        index = np.argmax(np.where(mask, a, 0.))
        if a.flat[index] > peak:
            # Report the gain at the strongest usable A bin, not the largest
            # ratio in a weak tail. Ties use the first bin in frequency order.
            peak = a.flat[index]
            reading = float(out.flat[index])
    return values, valid, reading


def paired_spectra(regions, dt, operation, *, amplitude=False, time_frequency=False,
                   start=0, length=0, spacing=None, morlet_omega=None, fx_start=None,
                   floor_db=60, check=lambda: None, previous=None):
    """F is the selected magnitude operator, including trace averaging if requested.

    The sources must already be on the same acquisition grid. One ordered pair,
    gate and transform specification are used for every array. Don't subtract
    pre-normalized spectra, even when the single-source view normalizes traces.
    """
    if len(regions) != 2:
        raise ValueError("请选择两份网格一致的数据。")
    (ia, a), (ib, b) = regions.items()
    if a.shape != b.shape:
        raise ValueError("选区形状不同，无法逐点对比。")

    def transform(data):
        check()
        if amplitude:
            freq, amp = calc.amplitude(data, dt, check)
            return calc.Magnitude(None, freq, amp)
        if fx_start is not None:
            return frequency.fx_magnitude(data, dt, fx_start, check=check)
        if time_frequency:
            if morlet_omega:
                return calc.morlet_magnitude(data[:, 0], dt, start, morlet_omega, check=check)
            return calc.stft_magnitude(data[:, 0], dt, start, length)
        return calc.fk_magnitude(data, dt, spacing or 1.)

    # The caller verifies the sampling, position, time gate and transform key.
    # Only the display operation or ordering may differ.
    if previous is not None and previous.indices == (ia, ib):
        left, right = previous.a, previous.b
    elif previous is not None and previous.indices == (ib, ia):
        left, right = previous.b, previous.a
    else:
        left, right = transform(a), transform(b)
    check()
    x, y = left.values, right.values
    maxima = float(x.max()), float(y.max())
    if not all(map(math.isfinite, maxima)):
        raise ValueError("振幅超出可计算范围。")
    peak = max(maxima)
    valid = x.size
    if operation == "delta":
        values = y - x
    elif operation == "residual":
        # Subtract the original samples before averaging, windowing and taking
        # magnitudes. Opposite polarities then survive an equal-amplitude test.
        if amplitude:
            # Average amplitudes are streamed, even for very large memmaps.
            values = calc.amplitude(b, dt, check, subtract=a)[1]
        else:
            values = transform(np.subtract(b, a, dtype=np.float64)).values
    elif operation == "gain":
        if not 0 < floor_db <= 120:
            raise ValueError("门限须在 −120 与 0 dB 之间。")
        floor = peak * 10.**(-floor_db/20.)
        values, valid, reading = _gain(x, y, floor, check)
    else:
        raise ValueError("未识别的频谱对比方式。")
    check()
    strongest = 0.
    if valid:
        lo, hi = float(np.nanmin(values)), float(np.nanmax(values))
        strongest = lo if abs(lo) > abs(hi) else hi
    limit = abs(strongest)
    if not math.isfinite(limit):
        raise ValueError("振幅差超出可计算范围。")
    if operation == "gain":
        strongest = reading
    return SpectralPair((ia, ib), operation, left, right, values, peak, limit,
                        floor_db if operation == "gain" else None, valid, strongest)
