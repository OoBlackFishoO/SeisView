"""Co-registered signed Radon stacks and instantaneous attributes."""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .wavefield import Attribute, CurvedRadon, Radon

Field = Radon | CurvedRadon | Attribute


@dataclass(frozen=True)
class FieldPair:
    reference: Field
    target: Field
    delta: Field
    common: tuple[float, float]
    limits: tuple[float, float]

    @property
    def phase(self):
        return isinstance(self.delta, Attribute) and self.delta.kind == "phase"

    def view(self, index):
        return (self.reference, self.target, self.delta)[index]

    def values(self, index):
        field = self.view(index)
        return field.values if isinstance(field, Attribute) else field.stack

    def scale(self, index):
        if index == 2:
            return self.limits, "phase_delta" if self.phase else "seismic"
        palette = "seismic"
        if isinstance(self.reference, Attribute):
            palette = {"phase": "phase", "envelope": "viridis", "frequency": "seismic"}[self.reference.kind]
        return self.common, palette


def _check_grid(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, Attribute):
        return a.kind == b.kind and a.floor == b.floor and a.values.shape == b.values.shape
    if a.stack.shape != b.stack.shape:
        return False
    if isinstance(a, Radon):
        return np.array_equal(a.slopes, b.slopes)
    return (a.apex == b.apex and a.radius == b.radius and a.dx_over_dt == b.dx_over_dt
            and a.origin_samples == b.origin_samples
            and np.array_equal(a.parameters, b.parameters))


def compare_fields(a: Field, b: Field, check=lambda: None, *, limits=None) -> FieldPair:
    """Subtract physical values before applying any color limits or dB mapping.

    Both transforms are made from the same acquisition grid, gate and settings
    by the caller. Keep the input objects intact for preview refinement.
    """
    check()
    if not _check_grid(a, b):
        raise ValueError("A、B 的变换参数或网格不同，无法对比。")
    attributes = isinstance(a, Attribute)
    x, y = (a.values, b.values) if attributes else (a.stack, b.stack)
    with np.errstate(over="ignore", invalid="ignore"):
        delta = np.subtract(y, x, dtype=np.float64)
    check()
    if np.isinf(delta).any():
        raise ValueError("差值超出可计算范围，请先调整原始振幅。")
    if attributes:
        valid = np.isfinite(delta)
        if not valid.any():
            raise ValueError("A、B 在选区内没有共同有效的属性值，请调整选区或振幅门限。")
        common = min(a.levels[0], b.levels[0]), max(a.levels[1], b.levels[1])
        if a.kind == "phase":
            # Both phases are in [-180, 180]. Preserve the sign at exactly
            # half a turn, so swapping A and B always negates the result.
            delta[delta > 180.] -= 360.
            delta[delta < -180.] += 360.
            limits = (-180., 180.)
        elif limits is None:
            span = float(np.percentile(np.abs(delta[valid]), 99.5))
            span = span or float(np.nanmax(np.abs(delta))) or 1.
            limits = (-span, span)
        diff = replace(a, values=delta, levels=limits, missing_traces=int((~valid.any(axis=0)).sum()))
    else:
        if not np.isfinite(delta).all():
            raise ValueError("选区含无效振幅，无法对比。")
        peak = max(float(np.abs(x).max()), float(np.abs(y).max())) or 1.
        common = (-peak, peak)
        span = float(np.abs(delta).max()) or peak
        limits = (-span, span)
        diff = replace(a, stack=delta)
    check()
    return FieldPair(a, b, diff, common, limits)
