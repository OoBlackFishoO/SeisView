"""Keep the effective grid, its provenance and the original file header distinct."""
from __future__ import annotations

import math
from dataclasses import dataclass

FIELDS = ("dt", "dx", "ds")
DEFAULTS = (.001, 12.5, 25.)
SOURCES = {"file": "文件", "manual": "手动", "default": "参考", "inherited": "参考",
           "sample": "示例", "unknown": "参考", "shared": "同形", "reference": "参考",
           "preset": "预设"}
PENDING = ("default", "inherited", "unknown", "reference")


@dataclass(frozen=True)
class Coordinates:
    """Display policy. The stored file/manual intervals survive index mode."""
    mode: str = "auto"
    preset: tuple = DEFAULTS

    @classmethod
    def read(cls, settings):
        mode = settings.value("coordinates/mode", "auto", type=str)
        intervals = []
        for key, default, minimum, maximum in zip(FIELDS, DEFAULTS, (1e-6, .01, .01), (1, 10000, 10000)):
            try:
                value = float(settings.value("coordinates/" + key, default))
            except (TypeError, ValueError):
                value = default
            intervals.append(value if minimum <= value <= maximum else default)
        return cls(mode if mode in ("auto", "index", "physical") else "auto", tuple(intervals))

    def save(self, settings):
        settings.setValue("coordinates/mode", self.mode)
        for key, value in zip(FIELDS, self.preset):
            settings.setValue("coordinates/" + key, value)


def valid_sources(value):
    if isinstance(value, (list, tuple)) and len(value) == 3 and all(
            isinstance(x, str) and x in SOURCES for x in value):
        return tuple(value)
    return ()


def values(vol):
    return vol.dt, vol.dx, vol.ds


def origins(vol):
    return vol.meta.get("scale_sources", ("sample",) * 3)


def relevant(vol):
    return True, vol.nr > 1, vol.ns > 1


def step(vol, axis):
    """Usable coordinate interval, independently for T, R and S. None means index."""
    if vol.meta.get("index_coordinates"):
        return None
    i = {"time": 0, "recv": 1, "shot": 2}[axis]
    if origins(vol)[i] in PENDING:
        return None
    if i == 0:
        if not vol.meta.get("time_known", True):
            return None
    elif vol.meta.get("geometry_known") is False and not vol.meta.get("ordered_traces"):
        # Missing trace order is different from a missing pitch on another axis.
        return None
    value = values(vol)[i]
    return value if math.isfinite(value) and value > 0 else None


def axes(vol, mode):
    return (step(vol, "shot" if mode == "recv" else "recv"),
            step(vol, "shot" if mode == "time" else "time"))


def describe(vol, default="default", saved=()):
    """Initialize file metadata. Legacy snapshots lack provenance, so flag bare arrays."""
    meta = vol.meta
    header = meta.get("header_scales", (None,) * 3)
    fallback = "unknown" if "header_scales" in meta else default
    source = valid_sources(saved) or tuple(
        fallback if h is None else "file" if h == value else "manual"
        for h, value in zip(header, values(vol)))
    apply(vol, source)


def apply(vol, source):
    meta = vol.meta
    meta["scale_sources"] = tuple(source)
    meta["time_known"] = source[0] not in PENDING
    # A spacing override cannot reconstruct missing trace identities.
    if "header_scales" in meta:
        meta["geometry_known"] = bool(meta.get("ordered_traces") and all(
            s not in PENDING for s, needed in zip(source[1:], relevant(vol)[1:]) if needed))


def conflicts(vol):
    header = vol.meta.get("header_scales", (None,) * 3)
    return tuple(i for i, (s, h, v) in enumerate(zip(origins(vol), header, values(vol)))
                 if s in ("manual", "reference", "preset") and h is not None and h != v)


def snapshot(volumes):
    return tuple((id(v), values(v), origins(v)) for v in volumes)


def share_missing(volumes, coordinates=Coordinates()):
    """Resolve each axis separately after the entire import/restore is available.

    An inferred value may follow an authoritative peer. Two independent file
    headers or user edits never silently overwrite one another.
    """
    groups = {}
    for vol in volumes:
        if coordinates.mode == "index":
            vol.meta["index_coordinates"] = True
        else:
            vol.meta.pop("index_coordinates", None)
        if coordinates.mode != "physical" and "preset" in origins(vol):
            sources = list(origins(vol))
            header = vol.meta.get("header_scales", (None,)*3)
            for i, field in enumerate(FIELDS):
                if sources[i] == "preset":
                    has_header = header[i] is not None
                    setattr(vol, field, header[i] if has_header else DEFAULTS[i])
                    sources[i] = "file" if has_header else "default"
            apply(vol, sources)
        groups.setdefault(vol.shape, []).append(vol)
    for group in groups.values():
        for i, field in enumerate(FIELDS):
            if not relevant(group[0])[i]:
                continue
            # A built-in example has valid units for itself only. Matching its
            # dimensions says nothing about the acquisition of a user's file.
            trusted = [v for v in group if origins(v)[i] in ("file", "manual")
                       and (i or v.meta.get("time_known", True))]
            linked = [v for v in group if origins(v)[i] == "shared"]
            # A copied value must not keep its former owner locked after a
            # manual override is reset to the global preset.
            fallback = [] if coordinates.mode == "physical" else linked
            candidates = [getattr(v, field) for v in trusted or fallback]
            # Never resolve conflicting headers by whichever panel happens
            # to be on the left. Ambiguous axes remain indexed even with a preset.
            value = min(candidates) if candidates else None
            ambiguous = bool(candidates) and not (
                math.isfinite(value) and value > 0 and math.isclose(value, max(candidates), rel_tol=1e-9))
            for v in group:
                sources = list(origins(v))
                if sources[i] not in (*PENDING, "shared", "preset"):
                    continue
                if sources[i] == "reference" and v.meta.get("header_scales", (None,)*3)[i] is not None:
                    continue
                if field in v.meta.get("uncertain_axes", ()):
                    continue  # A peer cannot establish a uniform pitch on an irregular line.
                if ambiguous:
                    new, source = DEFAULTS[i], "unknown"
                elif value is not None:
                    new, source = value, "shared"
                elif coordinates.mode == "physical" and sources[i] != "reference":
                    new, source = coordinates.preset[i], "preset"
                else:
                    continue
                setattr(v, field, new)
                sources[i] = source
                apply(v, sources)


def reset_axis(volumes, active, index):
    """Restore the original source and unlink dependent copies of the edited value."""
    origin = volumes[active]
    for v in volumes:
        sources = list(origins(v))
        if v is not origin and (v.shape != origin.shape or sources[index] != "shared"):
            continue
        header = v.meta.get("header_scales", (None,)*3)[index]
        setattr(v, FIELDS[index], header if header is not None else DEFAULTS[index])
        sources[index] = "file" if header is not None else "default"
        apply(v, sources)


def copy_axes(source, target):
    return tuple(i for i, status in enumerate(origins(source))
                 if status not in PENDING and relevant(source)[i] and relevant(target)[i])


def copied_origin(source, value, header):
    """Use the same provenance rules for batch imports and workspace copies."""
    if source in PENDING:
        return "reference"
    if header == value:
        return "file"
    return "preset" if source == "preset" else "manual"


def copy_scales(source, target):
    """An explicit workspace override. Never infer a missing axis or modify samples."""
    sources = list(origins(target))
    header = target.meta.get("header_scales", (None,)*3)
    for i in copy_axes(source, target):
        field = FIELDS[i]
        value = getattr(source, field)
        if getattr(target, field) == value and sources[i] not in PENDING:
            continue
        setattr(target, field, value)
        sources[i] = copied_origin(origins(source)[i], value, header[i])
    apply(target, sources)


def reference_pitch(vol, mode):
    """A plotting assumption for hyperbolas only, never a measured velocity."""
    if mode == "time":
        return None
    i = 2 if mode == "recv" else 1
    return tuple(x if math.isfinite(x) and x > 0 else DEFAULTS[j]
                 for j, x in ((i, values(vol)[i]), (0, vol.dt)))


def refresh(scales, previous, extra):
    """Refresh file-owned axes independently, never discard a user choice."""
    result, source = list(scales), list(previous)
    header = extra.get("meta", {}).get("header_scales")
    if header:
        for i, h in enumerate(header):
            if source[i] not in ("manual", "reference"):
                source[i] = "file" if h is not None else "unknown"
                result[i] = h if h is not None else extra[FIELDS[i]]
    return tuple(result), tuple(source)


def summary(vol):
    text = vol.meta.get("summary")
    if not text:
        return f"{vol.ns} 炮 × {vol.nr} 道 × {vol.nt} 采样"
    if "header_scales" not in vol.meta:
        return text
    info = [f"{vol.ns} 炮 × {vol.nr} 道 × {vol.nt} 采样"]
    info.append("　".join(descriptions(vol)))
    notes = []
    if vol.meta.get("feet"):
        notes.append("英尺已换算为米")
    if vol.meta.get("linear") is False:
        notes.append("非长度坐标")
    elif set(vol.meta.get("uncertain_axes", ())) & {"dx","ds"}:
        notes.append("采集间距不规则，请核对标尺")
    if vol.meta.get("dt_conflict"):
        notes.append("文件采样间隔有冲突，请核对")
    if vol.meta.get("varying_delay"):
        notes.append("各道起始时间不同")
    elif vol.meta.get("delay_ms"):
        notes.append(f"起点 {vol.meta['delay_ms']:g} ms · 图中时间为相对值")
    if notes:
        info.append("　".join(notes))
    return "\n".join(info)


def descriptions(vol):
    parts = []
    for i, (axis, name) in enumerate((("time", "dt"), ("recv", "道距"), ("shot", "炮距"))):
        if relevant(vol)[i]:
            interval = step(vol, axis)
            unit = "索引" if interval is None else (f"{interval*1000:g} ms" if i == 0 else f"{interval:g} m")
            parts.append(f"{name} {unit}")
    return parts
