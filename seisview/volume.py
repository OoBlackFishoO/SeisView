"""数据模型与切片引擎。

核心约定
--------
所有体数据在内部一律规范化为 ``(S, R, T)`` = ``(炮点, 检波器, 时间)``。
二维数据升维为 ``(1, R, T)``，于是二维 / 三维走完全相同的代码路径。

三种标准正交面
--------------
============ ==================== ==========
切片模式      固定                 得到
============ ==================== ==========
共炮点 shot   S = s0               (R, T)
共检波点 recv R = r0               (S, T)
时间切片 time T = t0               (S, R)
============ ==================== ==========
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import calibration
from .sampling import LIMIT_BUDGET, section_sample

# 轴角色标识 —— 与界面下拉框的顺序一致
ROLE_SHOT = "shot"
ROLE_RECV = "recv"
ROLE_TIME = "time"

ROLE_LABELS = {
    ROLE_SHOT: "炮点",
    ROLE_RECV: "检波器",
    ROLE_TIME: "时间",
}
LABEL_TO_ROLE = {v: k for k, v in ROLE_LABELS.items()}

SLICE_MODES = ("shot", "recv", "time")
SLICE_LABELS = {"shot": "共炮点", "recv": "共检波点", "time": "时间切片"}


@dataclass
class SeisVolume:
    """一个已规范化为 (S, R, T) 的体数据。"""

    name: str
    data: np.ndarray
    dt: float = 0.001  # 时间采样间隔 (s)
    dx: float = 12.5   # 检波器间距 (m)
    ds: float = 25.0   # 炮点间距 (m)
    meta: dict = field(default_factory=dict)
    # Bounded worker-computed state, never saved to session metadata.
    initial_clim: tuple | None = field(default=None, init=False, repr=False, compare=False)
    initial_sample: np.ndarray | None = field(default=None, init=False, repr=False, compare=False)

    complex_data: np.ndarray | None = field(default=None, init=False, repr=False, compare=False)

    @property
    def matrix(self):
        """Original values in the same canonical axis order, before display projection."""
        return self.data if self.complex_data is None else self.complex_data

    def sampling_key(self) -> tuple:
        """Immutable description of the current grid, independent of the playhead."""
        return (self.shape, self.dt, self.dx, self.ds, self.meta.get("time_known", True),
                self.meta.get("geometry_known", True),
                self.meta.get("ordered_traces", False),
                self.meta.get("index_coordinates", False),
                tuple(s in calibration.PENDING for s in calibration.origins(self)))

    # ---------------------------------------------------------------- 尺寸
    @property
    def ns(self) -> int:
        return int(self.data.shape[0])

    @property
    def nr(self) -> int:
        return int(self.data.shape[1])

    @property
    def nt(self) -> int:
        return int(self.data.shape[2])

    @property
    def shape(self) -> tuple[int, int, int]:
        return (self.ns, self.nr, self.nt)

    @property
    def is_single_shot(self) -> bool:
        return self.ns == 1

    @property
    def is_single_trace(self) -> bool:
        """单道/一维数据：只有一个炮点、一个检波点，沿时间轴一条记录。"""
        return self.ns == 1 and self.nr == 1

    def extent_of(self, mode: str) -> tuple[float, float, float, float]:
        """返回某一面的物理坐标范围 (x0, x1, y0, y1)。

        返回像素外边界，索引 i 的中心物理坐标为 i × spacing。
        """
        rows, cols = face_shape(self, mode)
        x, y = (step or 1. for step in calibration.axes(self, mode))
        return (-x / 2, (cols - 0.5) * x, -y / 2, (rows - 0.5) * y)

    def axis_labels_of(self, mode: str, index: int) -> tuple[str, str, str]:
        """返回 (横轴名, 纵轴名, 标题后缀)。"""
        receiver = "检波器相对位置 (m)" if calibration.step(self, "recv") else "道号 R"
        shot = "炮点相对位置 (m)" if calibration.step(self, "shot") else "炮号 S"
        time = "时间 T (s)" if calibration.step(self, "time") else "采样点 T"
        if mode == "shot":
            return receiver, time, f"共炮点  S = {index}"
        if mode == "recv":
            return shot, time, f"共检波点  R = {index}"
        return receiver, shot, f"时间切片  T = {index}"

    def is_time_vertical(self, mode: str) -> bool:
        return mode in ("shot", "recv")

    # ---------------------------------------------------------------- 切片
    def slice_index_range(self, mode: str) -> int:
        """该模式下可扫掠的切片数量。"""
        return {"shot": self.ns, "recv": self.nr, "time": self.nt}[mode]

    def take_slice(self, mode: str, index: int) -> np.ndarray:
        return np.ascontiguousarray(self.slice_view(mode, index))

    def slice_view(self, mode: str, index: int) -> np.ndarray:
        """取出一个二维面，**行 = 纵轴、列 = 横轴**。

        返回视图，供抽稀后再复制。
        """
        index = int(np.clip(index, 0, max(0, self.slice_index_range(mode) - 1)))
        if mode == "shot":
            arr = self.data[index, :, :].T         # (R, T) → (T, R)
        elif mode == "recv":
            arr = self.data[:, index, :].T         # (S, T) → (T, S)
        else:
            arr = self.data[:, :, index]           # (S, R)
        return arr

    def take_face(self, mode: str, index: int) -> np.ndarray:
        """取出三维视图中使用的面，**行 = 局部 x（横）、列 = 局部 y（纵）**。

        需要在三维立方体里贴图，坐标轴顺序与二维面板不同，因此单独提供。
        """
        index = int(np.clip(index, 0, max(0, self.slice_index_range(mode) - 1)))
        if mode == "shot":
            arr = self.data[index, :, :]           # (R, T)：x=R, y=T
        elif mode == "recv":
            arr = self.data[:, index, :]           # (S, T)：x=S, y=T
        else:
            arr = self.data[:, :, index].T         # (S, R) → (R, S)：x=R, y=S
        return np.ascontiguousarray(arr)

    def take_trace(self, s: int, r: int) -> np.ndarray:
        """取一条一维道：固定 (S, R)，沿时间轴。"""
        s = int(np.clip(s, 0, self.ns - 1))
        r = int(np.clip(r, 0, self.nr - 1))
        return np.ascontiguousarray(self.data[s, r, :])


# -------------------------------------------------------------------- 抽稀
def decimate(arr: np.ndarray, max_cols: int = 2048, max_rows: int = 2048) -> np.ndarray:
    """按整数步长抽稀到不超过 max_cols / max_rows。

    屏幕只有千余像素宽，几千道的剖面没有必要全画。
    先抽稀再上色，是保证拖动跟手的关键一步。
    """
    return np.ascontiguousarray(decimated_view(arr, max_cols, max_rows))


def decimated_view(arr: np.ndarray, max_cols: int, max_rows: int) -> np.ndarray:
    """Keep strided planes lazy when only a small sample is needed."""
    r, c = arr.shape
    step_r = max(1, -(-r // max_rows))
    step_c = max(1, -(-c // max_cols))
    return arr[::step_r, ::step_c]


# -------------------------------------------------------------------- 增益
# 滑动 AGC 窗口的下限（再小就只剩几个样点，统计没有意义）
AGC_MIN_WINDOW = 3


def _window_sum(values: np.ndarray, width: int) -> np.ndarray:
    """Centered sums on the last axis, replicating the end samples.

    A window crosses at most two blocks of its own width. Combine a suffix
    and a prefix, never subtract two large trace-wide energy totals. Even
    the first weak sample after a very loud arrival retains its precision.
    """
    n = values.shape[-1]
    pad = width // 2
    length = n + 2 * pad
    extra = -length % width
    padded = np.empty((*values.shape[:-1], length + extra), values.dtype)
    padded[..., :pad] = values[..., :1]
    padded[..., pad:pad+n] = values
    padded[..., pad+n:] = values[..., -1:]
    blocks = padded.reshape(*values.shape[:-1], -1, width)
    prefix = np.cumsum(blocks[..., 1:, :-1], axis=-1, dtype=values.dtype)
    reverse = blocks[..., ::-1]
    np.cumsum(reverse, axis=-1, out=reverse)
    blocks[..., :-1, 1:] += prefix
    return padded[..., :n]


def agc(arr: np.ndarray, window: int = 0, axis: int = 0) -> np.ndarray:
    """Normalize by local RMS on the original time samples, excluding gaps."""
    a = np.asarray(arr)
    if not a.size:
        return a.astype(np.float32, copy=False)
    # Work along contiguous traces. Double precision is needed *before*
    # squaring, including for int32 input and extreme float32 amplitudes.
    traces = np.moveaxis(a, axis, -1)
    valid = np.isfinite(traces)
    complete = valid.all()
    data = traces if complete else np.where(valid, traces, 0.)
    power = np.square(data, dtype=np.float64, order="C")
    if window is None or window <= 1:
        total = power.sum(axis=-1, keepdims=True)
        count = traces.shape[-1] if complete else valid.sum(axis=-1, keepdims=True)
    else:
        width = int(window) | 1
        total = _window_sum(power, width)
        count = width if complete else _window_sum(valid.astype(np.int32), width)
    if not complete:
        np.maximum(count, 1, out=count)
    np.divide(total, count, out=total)
    np.sqrt(total, out=total)
    total[total == 0] = 1
    out = np.divide(data, total, dtype=np.float64, out=power)
    if not complete:
        out[~valid] = np.nan
    return np.ascontiguousarray(np.moveaxis(out, -1, axis), dtype=np.float32)


def display_face(vol: SeisVolume, mode: str, index: int, *,
                 max_side: int | None = None,
                 agc_window: int | None = None, window=None) -> np.ndarray:
    """**二维剖面与三维贴图共用的唯一显示数组入口。**

    先选取需要显示的道，按原始时间采样做 AGC，最后抽稀时间轴。
    行 = 纵轴、列 = 横轴，与二维面板完全一致；三维贴图只需再转置/翻转。

    max_side 同时限制行与列（0 / None = 不抽稀）。

    ``mode == "time"``（时间切片）没有时间轴，AGC 在这里**统一挡掉** ——
    不再由界面各自判断。滑动窗口必须是非负奇数（0/1 = 整道归一化）。
    """
    assert mode in SLICE_MODES, f"未知切片方向：{mode}"
    if agc_window is not None and agc_window > 1:
        assert agc_window >= AGC_MIN_WINDOW, \
            f"AGC 窗口至少 {AGC_MIN_WINDOW} 点，收到 {agc_window}"
        assert agc_window % 2 == 1, f"AGC 滑动窗口必须是奇数，收到 {agc_window}"

    img = vol.slice_view(mode, index)
    first, end = 0, len(img)
    if window is not None:
        left, right, first, last = window
        img = img[:, left:right+1]
        end = last+1
    if agc_window is None or mode == "time":
        img = img[first:end]
        if max_side:
            return decimate(img, max_cols=int(max_side), max_rows=int(max_side))
        return np.ascontiguousarray(img)
    rows, cols = img.shape
    sr = max(1, -(-(end-first) // max_side)) if max_side else 1
    sc = max(1, -(-cols // max_side)) if max_side else 1
    selected = img[:, ::sc]
    # Bound temporary AGC buffers on long records.
    chunk = max(1, 1_000_000 // max(1, rows + 2 * int(agc_window)))
    out = np.empty((len(range(first, end, sr)), selected.shape[1]), dtype=np.float32)
    for j in range(0, selected.shape[1], chunk):
        out[:, j:j+chunk] = agc(selected[:, j:j+chunk], int(agc_window), axis=0)[first:end:sr]
    return out


# -------------------------------------------------------------------- 色标
def compute_clim(arr: np.ndarray, mode: str = "auto", value: float = 1.0,
                 sigma: float = 8.0) -> tuple[float, float]:
    """计算色标上下限（对称窗口，中心为中位数）。

    auto   —— ``max(8 × 1.4826 × MAD, P99(|x|))``。
              MAD 反映数据"安静部分"的宽度，对高斯数据给出 8σ 的干净窗口；
              重尾数据上 8×MAD 会过窄，因此用 P99(|x|) 兜底，默认约 1% 样点饱和。
    p95/p98/p99 —— 分别取 ``P95/P98/P99(|x|)``；P95 约 5%、P98 约 2%、
              P99 约 1% 的样点被压成端色。
    manual —— 对称取 ±value（value 是半宽，不是数据最大幅值）。

    NaN / Inf 一律不参与统计：`np.median` 会把中间值本身变成 NaN，一个坏点就能让
    整个窗口失效（整幅图变成一块纯色）。坏点位置交给渲染层单独画成"洞"。
    """
    if arr.size == 0:
        return (-1.0, 1.0)
    if mode == "manual":
        return (-abs(value), abs(value))
    sample = section_sample(arr, LIMIT_BUDGET)
    if sample.dtype.kind != "f" or sample.dtype.itemsize < 4:
        sample = sample.astype(np.float64)
    sample = sample[np.isfinite(sample)]
    if sample.size == 0:                       # 全是坏点：跟空数据一样兜底
        return (-1.0, 1.0)
    med = float(np.median(sample))
    abs_sample = np.abs(sample)
    if mode in ("p95", "p98", "p99"):
        q = {"p95": 95.0, "p98": 98.0, "p99": 99.0}[mode]
        v = float(np.percentile(abs_sample, q))
    else:
        mad = float(np.median(np.abs(sample - med)))
        v = 1.4826 * mad * sigma
        floor = float(np.percentile(abs_sample, 99.0))
        if not np.isfinite(v) or v <= 0:
            v = floor
        v = max(v, floor)
    if not np.isfinite(v) or v <= 0:
        v = float(np.max(abs_sample)) or 1.0
    return (med - v, med + v)


def shared_clim(arrays, mode: str = "auto", value: float = 1.0,
                sigma: float = 8.0) -> tuple[float, float]:
    """把多份二维显示数组合成**同一个**色标窗口（对比模式用）。

    每张图最多取 5 万个分层样本；单份数据与直接调用 compute_clim 一致。
    """
    if mode == "manual":
        return -abs(value), abs(value)
    images = [a for a in map(np.asarray, arrays) if a.size]
    if not images:
        return (-1.0, 1.0)
    if len(images) == 1:
        return compute_clim(images[0], mode, value, sigma)
    parts = [section_sample(a) for a in images]
    return compute_clim(np.concatenate(parts), mode, value, sigma)


def residual_limits(delta):
    """Symmetric around zero even when the residual has a nonzero median."""
    low, high = shared_clim([delta], "p98")
    half = (high - low) / 2
    return -half, half


def stats(arr: np.ndarray) -> dict:
    """当前显示数据的四个读数。坏点不算进去，免得整行都显示 nan。"""
    if arr.size == 0:
        return {"min": 0.0, "max": 0.0, "mean": 0.0, "rms": 0.0}
    values = np.asarray(arr, dtype=np.float64).ravel()
    values = values[np.isfinite(values)]
    if values.size == 0:
        return {"min": 0.0, "max": 0.0, "mean": 0.0, "rms": 0.0}
    return {
        "min": float(values.min()),
        "max": float(values.max()),
        "mean": float(values.mean()),
        "rms": float(np.sqrt(np.mean(values ** 2))),
    }


# ====================================================================== 对比相容性
# 多数据对比过去要求"(S, R, T) 三元组完全相等"。这挡住了最常见的用法：
# 三维数据体想和它的一张二维剖面并排看，或者二维剖面想和单独一道叠在一起比波形。
#
# 这里改成按**维度**判定，核心只有两条：
#
# 1. **面**必须有真正的两个维度。二维数据在"共检波点 / 时间切片"下也能切出数组，
#    但那只是一列/一行像素（(T,1) 或 (1,R)），不是能并排看的剖面 —— 所以判据是
#    "形状两维都 > 1"，而不是"切得出来"。
# 2. **并排比面的前提是同形状**：同一模式下两份数据的面尺寸必须一致，否则并排
#    没有意义（比如 72 道 vs 60 道）。
#
# 缺某个轴的那份数据不需要"补齐"，它只是**不参与那个面**：三维 + 一维时只有三维
# 出剖面，那道一维待在单道波形面板里。


def volume_rank(vol: SeisVolume) -> int:
    """维度等级：单道 0 / 二维剖面 1 / 三维体 2。

    对比时以**等级最高**的那份为基准（三维 + 二维时以三维为准），
    二维 + 一维时以二维为准 —— 这样"该显示哪些面板"就有唯一答案。
    """
    if vol.is_single_trace:
        return 0
    if vol.is_single_shot:
        return 1
    return 2


def face_shape(vol: SeisVolume, mode: str) -> tuple[int, int]:
    """某个模式切出来的二维面 ``(行, 列)``。纯推算，不碰数据。

    与 :meth:`SeisVolume.take_slice` 的实际输出一致：竖直面（共炮点 / 共检波点）
    行是时间，时间切片行是炮点。
    """
    if mode == "shot":
        return (vol.nt, vol.nr)
    if mode == "recv":
        return (vol.nt, vol.ns)
    return (vol.ns, vol.nr)


def can_render_face(vol: SeisVolume, mode: str) -> bool:
    """这份数据在该模式下能不能出一个**真正的面**（两维都大于 1）。

    二维数据的共检波点 / 时间切片、一维数据的所有模式都会得到一列或一行，
    那本质上是"一条道"，不该占一块剖面面板。
    """
    rows, cols = face_shape(vol, mode)
    return rows > 1 and cols > 1


@dataclass(frozen=True)
class ComparePlan:
    """一组数据能不能对比、能怎么对比。

    ``modes``    —— 界面上可切的切片模式（按 shot/recv/time 固定顺序）。
    ``render``   —— 每个模式下**实际能出剖面**的数据下标；并排时它们的面同尺寸。
    ``trace_ok`` —— 这些数据的时间轴采样点数是否一致（一致才能叠波形）。
    ``usable``   —— 是否**每一份**都有去处（出剖面，或叠进波形）。
    """

    modes: tuple[str, ...] = ()
    render: dict[str, tuple[int, ...]] = field(default_factory=dict)
    trace_ok: bool = False
    usable: bool = True

    @property
    def comparable_modes(self) -> tuple[str, ...]:
        """真正能"并排两幅以上"的模式 —— 只有这些才算剖面对比。"""
        return tuple(m for m in self.modes if len(self.render.get(m, ())) >= 2)

    @property
    def ok(self) -> bool:
        """有任何一种对比形式（并排剖面 / 叠波形），且没有"两头不靠"的数据。"""
        return (bool(self.comparable_modes) or self.trace_ok) and self.usable

    @property
    def primary_mode(self) -> str:
        return self.modes[0] if self.modes else "shot"


def compare_plan(vols: list[SeisVolume]) -> ComparePlan:
    """给出这组数据的对比方案（不读数据，只算形状）。"""
    vols = list(vols)
    if not vols:
        return ComparePlan(modes=SLICE_MODES,
                           render={m: () for m in SLICE_MODES}, trace_ok=False)

    # 基准 = 维度最高的那一份；等级相同时取排在前面的（第一份）
    ref_i = max(range(len(vols)), key=lambda i: (volume_rank(vols[i]), -i))
    ref = vols[ref_i]

    # 每个模式下，**与基准数据面尺寸一致**的那一组（基准是维度最高那份）。
    # 并排对比以基准为准：同组凑够两份才叫"能并排"，凑不够的模式不开放。
    # 这条规则对三份混合同样成立，不会因为夹了一份尺寸不同的数据就把整个模式禁掉。
    groups: dict[str, list[int]] = {}
    for mode in SLICE_MODES:
        cands = [i for i, v in enumerate(vols) if can_render_face(v, mode)]
        if not cands:
            continue
        want = (face_shape(ref, mode) if can_render_face(ref, mode)
                else face_shape(vols[cands[0]], mode))
        groups[mode] = [i for i in cands if face_shape(vols[i], mode) == want]

    modes = [m for m in SLICE_MODES if len(groups.get(m, ())) >= 2]
    if not modes:
        # 没有任何"能并排"的面（例如二维 + 一维、三维 + 一维）：退回基准数据
        # 自己能出的面，低维那份只是不进入剖面区，仍然待在波形面板里。
        modes = [m for m in SLICE_MODES if can_render_face(ref, m)]

    render = {m: tuple(groups.get(m, ())) for m in modes}

    # 波形叠加要求时间轴同长：采样点数不同，两条道的时间刻度就对不上
    trace_ok = len({v.nt for v in vols}) == 1
    # 每份数据都得有去处：要么出某一块剖面，要么叠进波形。否则它导进来之后
    # 在界面上**哪儿都不出现** —— 看起来像"载入成功但没显示"，比直接拒绝更糟。
    usable = all(trace_ok or any(i in render[m] for m in modes)
                 for i in range(len(vols)))
    return ComparePlan(tuple(modes), render, trace_ok, usable)


def compare_summary(plan: ComparePlan, n: int) -> str:
    """给导入确认框 / 对比卡片用的一句话：这份数据能怎么对比。"""
    labels = "、".join(SLICE_LABELS[m] for m in plan.comparable_modes)
    if labels and plan.trace_ok:
        return f"可并排：{labels}；另可叠加单道波形"
    if labels:
        return f"可并排：{labels}"
    if plan.trace_ok:
        return "只能叠加单道波形（维度不同，无法并排剖面）"
    return f"{n} 份数据维度与采样点数都不匹配，无法对比"


def compare_refusal(vols: list[SeisVolume]) -> str:
    """为什么不能对比 —— 面向用户的具体原因。"""
    vols = list(vols)
    if len(vols) < 2:
        return ""
    plan = compare_plan(vols)
    if plan.ok:
        return ""
    ref_i = max(range(len(vols)), key=lambda i: (volume_rank(vols[i]), -i))
    ref = vols[ref_i]
    for i, vol in enumerate(vols):
        if i == ref_i:
            continue
        # 找到那份"既出不了面、也叠不进波形"的数据，针对它给原因
        if plan.trace_ok or any(i in plan.render[m] for m in plan.modes):
            continue
        if vol.nt != ref.nt:
            return (f"时间轴采样点数不同（{vol.nt} vs {ref.nt}），"
                    "波形无法叠加，剖面也无法并排。")
        return "数据维度与各轴长度都不匹配，无法对比。"
    return "这几份数据无法对比。"
