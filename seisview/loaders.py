"""文件读取层：.npy / .npz / .mat / .sgy / .segy / .su → SeisVolume。

设计要点
--------
1. **多键适配**：一个文件里可能有多个变量（.npz 的多个成员、.mat 的多个矩阵），
   先枚举出清单交用户选择，而不是自作主张取第一个。
2. **按需读取**：
   - ``.npy`` 用 ``mmap_mode='r'``，逐页惰性，最优；
   - ``.npz`` 只解压被选中的那一个成员，其余成员不碰；
   - ``.mat``（v4/v5/v7）无法按成员惰性读，必须整文件载入 —— 这一点会在
     变量清单里明确标注，并做一次缓存避免重复载入。
3. **轴序人工确认**：地震数据的轴序在全世界都不统一（MATLAB 常存 (T,R)、
   Python 常存 (R,T)），自动猜测必然时不时出错，而画错的图极难被发现。
   因此首次打开某个文件时要求确认一次，之后按文件指纹记住。
   SEG-Y/SU 例外：立方体是按道头现搭的，轴序由构造决定，无需确认。

不支持 .mat v7.3（HDF5）—— 会被明确拒绝并提示。

SEG-Y / SU
----------
两者共用同一套 240 字节道头，区别只在 SU 没有 3600 字节的文件头，
且 SU 的采样数与采样间隔只存在于道头里（没有二进制头可查），
所以 SU 走 ``segyio.su.open``，且必须按**本机字节序**读（x86 上是小端）。

从道头到立方体的映射是**固定**的：``FieldRecord → 炮点 S``、
``炮内 TraceNumber 顺序 → 检波器 R``、样点 → 时间 T。
这不是"空间立方体"：炮点和检波点不在同一个位置时，R 轴是炮内道序而不是
物理检波点坐标，第三维切片也是 (炮号, 道号) 索引平面而不是平面图 ——
这一点会在载入后的摘要里写明。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import time
import zipfile
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .volume import LABEL_TO_ROLE, ROLE_LABELS, ROLE_RECV, ROLE_SHOT, ROLE_TIME, SeisVolume

SUPPORTED_SUFFIXES = (".npy", ".npz", ".mat", ".sgy", ".segy", ".su")
SEISMIC_SUFFIXES = (".sgy", ".segy", ".su")

_NPY_MAGIC = b"\x93NUMPY"
_MAT_MAGIC = b"MATLAB 5.0 MAT-file"


# ====================================================================== 变量清单
@dataclass
class VariableInfo:
    """一个待选变量的元信息（尽量在不读数据的前提下拿到）。"""

    key: str
    shape: tuple[int, ...]
    dtype: str
    nbytes: int
    note: str = ""
    # 已知的轴角色。非 None 表示进不去轴序确认框（SEG-Y 的立方体是按道头搭的）
    roles: tuple[str, ...] | None = None
    grid_preview: str = ""

    @property
    def ndim(self) -> int:
        return len(self.shape)

    @property
    def size_text(self) -> str:
        n = self.nbytes
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
            n /= 1024.0
        return f"{n:.1f} GB"


class LoadCancelled(Exception):
    """载入被用户取消。**不是错误**，调用方应静默收尾。"""


class LoadError(RuntimeError):
    """读取失败（含不支持格式），消息面向用户，可直接显示。"""


class ComplexRequired(LoadError):
    def __init__(self, array):
        super().__init__("复数数据需要选择显示分量，请重新打开文件。")
        self.array = array


def _npy_header_meta(fp) -> tuple[str, tuple[int, ...], int]:
    """只读 .npy 文件头，拿到 dtype / shape / 数据区偏移，不碰数据。"""
    magic = fp.read(6)
    if len(magic) < 6 or magic != _NPY_MAGIC:
        raise LoadError("不是合法的 .npy 文件头（文件可能被截断）")
    major_raw = fp.read(1)
    minor_raw = fp.read(1)
    if not major_raw or not minor_raw:
        raise LoadError(".npy 文件头不完整（文件可能被截断）")
    major = major_raw[0]
    if major == 1:
        raw_len = fp.read(2)
        if len(raw_len) != 2:
            raise LoadError(".npy 文件头不完整（文件可能被截断）")
        hlen = int.from_bytes(raw_len, "little")
    else:
        raw_len = fp.read(4)
        if len(raw_len) != 4:
            raise LoadError(".npy 文件头不完整（文件可能被截断）")
        hlen = int.from_bytes(raw_len, "little")
    raw = fp.read(hlen)
    if len(raw) != hlen:
        raise LoadError(".npy 文件头不完整（文件可能被截断）")
    try:
        hdr = ast.literal_eval(raw.decode("latin1").strip())
    except (ValueError, SyntaxError) as exc:  # pragma: no cover - 损坏文件
        raise LoadError(f".npy 头解析失败：{exc}") from exc
    descr = str(hdr["descr"])
    shape = tuple(int(v) for v in hdr["shape"])
    offset = 6 + 2 + (2 if major == 1 else 4) + hlen
    return descr, shape, offset


def _itemsize_of(descr: str) -> int:
    try:
        return np.dtype(descr).itemsize
    except TypeError:
        return 0


def list_variables(path: str | os.PathLike) -> list[VariableInfo]:
    """枚举文件中所有可用的数值变量，尽量不读数据。"""
    p = Path(path)
    suffix = p.suffix.lower()
    try:
        if suffix == ".npy":
            return _list_npy(p)
        if suffix == ".npz":
            return _list_npz(p)
        if suffix == ".mat":
            return _list_mat(p)
        if suffix in SEISMIC_SUFFIXES:
            return _list_seismic(p)
        raise LoadError(
            f"不支持的扩展名：{suffix}（仅支持 .npy / .npz / .mat / .sgy / .segy / .su）")
    except (LoadError, LoadCancelled):
        raise
    except Exception as exc:
        raise LoadError(
            f"{p.name} 读取失败：文件可能已损坏或不是有效的 {suffix or '数据'} 文件"
            f"（{type(exc).__name__}）") from exc


def _list_npy(p: Path) -> list[VariableInfo]:
    with open(p, "rb") as fp:
        descr, shape, _ = _npy_header_meta(fp)
    if not _is_numeric_descr(descr):
        raise LoadError(f"{p.name} 的 dtype 不是数值类型（{descr}），无法作为体数据展示")
    nbytes = _itemsize_of(descr) * int(np.prod(shape, dtype=np.int64)) if shape else 0
    return [VariableInfo(key=p.stem, shape=shape, dtype=descr, nbytes=int(nbytes),
                         note="惰性")]


def _list_npz(p: Path) -> list[VariableInfo]:
    out: list[VariableInfo] = []
    with zipfile.ZipFile(p) as zf:
        for name in zf.namelist():
            if not name.endswith(".npy"):
                continue
            key = name[:-4]
            with zf.open(name) as fp:
                try:
                    descr, shape, _ = _npy_header_meta(fp)
                except LoadError:
                    continue
            if not _is_numeric_descr(descr):
                continue
            nbytes = _itemsize_of(descr) * int(np.prod(shape, dtype=np.int64)) if shape else 0
            out.append(VariableInfo(key=key, shape=shape, dtype=descr, nbytes=int(nbytes),
                                    note="按需"))
    if not out:
        raise LoadError(f"{p.name} 中没有数值型 .npy 成员")
    return out


def _lru_get(cache: "OrderedDict", key: str):
    """读缓存并把它移到最近使用的一端；未命中返回 None。"""
    try:
        value = cache[key]
    except KeyError:
        return None
    cache.move_to_end(key)
    return value


def _lru_put(cache: "OrderedDict", sizes: dict, key: str, value, size: int,
             max_files: int, max_bytes: int) -> None:
    """写入缓存并按文件数 / 字节数淘汰最久未使用的条目。"""
    # 外部可能直接对底层 dict 调用过 clear()（已有测试这样做），
    # 这里先清掉尺寸表里的孤儿项，避免按错误的字节数淘汰。
    for old_key in [k for k in sizes if k not in cache]:
        sizes.pop(old_key, None)
    cache[key] = value
    sizes[key] = max(0, int(size))
    cache.move_to_end(key)
    # 至少保留刚写入的这个文件：单个超大文件的缓存只是复用已有数组，
    # 不会额外占一份内存；立刻淘汰反而会导致紧接着的 load_array 重读整文件。
    while (len(cache) > 1
           and (len(cache) > max_files or sum(sizes.values()) > max_bytes)):
        old, _ = cache.popitem(last=False)
        sizes.pop(old, None)


_mat_cache: "OrderedDict[str, dict]" = OrderedDict()
_mat_cache_sizes: dict[str, int] = {}
_MAT_CACHE_MAX_FILES = 2
_MAT_CACHE_MAX_BYTES = 1_500_000_000


def _list_mat(p: Path) -> list[VariableInfo]:
    from scipy.io import whosmat
    with p.open("rb") as fp:
        if fp.read(128).startswith((b"MATLAB 7.3", b"\x89HDF")):
            raise LoadError("MAT v7.3 / HDF5 暂不支持，请另存为 v7 或 .npz。")
    try:
        variables = whosmat(str(p))
    except Exception as exc:
        raise LoadError(f"{p.name} 不是可解析的 MAT v4/v5 文件。") from exc
    out = []
    for key, shape, kind in variables:
        if kind not in ("single", "double", "int8", "int16", "int32", "int64",
                        "uint8", "uint16", "uint32", "uint64"):
            continue
        shape = tuple(int(n) for n in shape if n != 1)
        dtype = np.dtype(kind)
        out.append(VariableInfo(key, shape, str(dtype), int(np.prod(shape)) * dtype.itemsize,
                                note="整载" if len(variables) > 1 else ""))
    if not out:
        raise LoadError(f"{p.name} 中没有数值型矩阵变量")
    return out


def _version_key(path) -> str:
    p = Path(path)
    st = p.stat()
    return f"{p.resolve()}|{st.st_size}|{st.st_mtime_ns}|{st.st_ino}"


def source_version(path) -> str:
    """Version for session checks, independent of saved axis mappings."""
    try:
        return _version_key(path)
    except OSError:
        return ""


def _load_mat_cached(path: str) -> dict:
    """载入 .mat 并缓存在有上限的 LRU 里（避免整文件被无限期持有）。"""
    cache_key = _version_key(path)
    hit = _lru_get(_mat_cache, cache_key)
    if hit is not None:
        return hit
    from scipy.io import loadmat

    try:
        raw = loadmat(path, squeeze_me=True, struct_as_record=False)
    except NotImplementedError as exc:
        raise LoadError("这是 MAT v7.3（HDF5）文件，本工具暂不支持，"
                        "请另存为 v7 或导出为 .npz") from exc
    except Exception as exc:
        raise LoadError(
            f"{Path(path).name} 不是可解析的 MAT 文件或已损坏"
            f"（{type(exc).__name__}）") from exc
    data = {k: np.asarray(v) for k, v in raw.items() if not k.startswith("__")}
    size = sum(int(v.nbytes) for v in data.values()
               if isinstance(v, np.ndarray))
    _lru_put(_mat_cache, _mat_cache_sizes, cache_key, data, size,
             _MAT_CACHE_MAX_FILES, _MAT_CACHE_MAX_BYTES)
    return data


def _is_numeric_descr(descr: str) -> bool:
    try:
        dt = np.dtype(descr)
    except TypeError:
        return False
    return np.issubdtype(dt, np.number)


# ====================================================================== SEG-Y / SU
# 从道头搭一个 (炮, 道, 时间) 立方体。默认按 FieldRecord 分炮、炮内按
# TraceNumber 顺序排道；顺序由文件自身决定，不做空间重排，保证可复现。
SEISMIC_KEY = "体数据（炮 × 道 × 时间）"
# 立方体超过这个体积就拒绝，免得直接 OOM
_MAX_CUBE_BYTES = 6 * 1024 ** 3
_seismic_cache: "OrderedDict[str, dict]" = OrderedDict()
_seismic_cache_sizes: dict[str, int] = {}
_seismic_endian: dict[str, str] = {}
_import_choices: dict[str, dict] = {}


def _chosen(key, name):
    token = hashlib.sha256(key.encode("utf8")).hexdigest()
    if token not in _import_choices:
        saved = {} if os.environ.get("SEISVIEW_NO_PERSIST") else load_config().get("seismic", {})
        _import_choices[token] = saved.get(token, {})
    return _import_choices[token].get(name)


def choose_headers(key, name, value):
    """Keep manual interpretations tied to the exact source file version."""
    token = hashlib.sha256(key.encode("utf8")).hexdigest()
    _chosen(key, name)
    _import_choices[token][name] = value
    _seismic_cache.pop(key, None)
    _seismic_cache_sizes.pop(key, None)
    if not os.environ.get("SEISVIEW_NO_PERSIST"):
        cfg = load_config()
        cfg.setdefault("seismic", {})[token] = _import_choices[token]
        save_config(cfg)


_SEISMIC_CACHE_MAX_FILES = 4
_SEISMIC_CACHE_MAX_BYTES = 512 * 1024 ** 2

# 间距估计用抽样。联合分析另按排序后的完整道头核对坐标、时间与采样间隔。
_HEADER_SAMPLE = 128       # 估道距/炮距够用；再多只是多几百次道头读取
_SEGY_HEADER_BYTES = 3600          # 文本头 3200 + 二进制头 400
_TRACE_HEADER_BYTES = 240


def _import_segyio():
    try:
        import segyio
    except ImportError as exc:                       # pragma: no cover
        raise LoadError("读取 SEG-Y/SU 需要 segyio 库，请先执行：pip install segyio") from exc
    return segyio


class AmbiguousSU(LoadError):
    def __init__(self, key, descriptions):
        super().__init__("SU 大小端均符合文件结构，请在导入时确认字节序。")
        self.key, self.descriptions = key, descriptions


def _su_order(p):
    """Rank only structurally valid interpretations. ns alone is often ambiguous."""
    key = _version_key(p)
    choice = _chosen(key, "endian")
    if choice in ("little", "big"):
        return choice
    size = p.stat().st_size
    candidates = {}
    with p.open("rb") as stream:
        first = stream.read(240)
        if len(first) == 240:
            for endian in ("little", "big"):
                ns = int.from_bytes(first[114:116], endian)
                stride = 240 + 4 * ns
                if not ns or size % stride:
                    continue
                count = size // stride
                score = 0
                for index in np.unique(np.linspace(0, count-1, min(12, count), dtype=int)):
                    stream.seek(int(index) * stride)
                    h = stream.read(240 + 4*min(ns, 32))
                    if h[114:116] != first[114:116]:
                        break
                    dt = int.from_bytes(h[116:118], endian)
                    unit = int.from_bytes(h[88:90], endian)
                    numbers = [int.from_bytes(h[k:k+4], endian, signed=True) for k in (8, 12)]
                    samples = np.frombuffer(h, ("<" if endian == "little" else ">")+"f4", offset=240)
                    amps = np.abs(samples[samples != 0])
                    score += (2 if dt and dt <= 16000 else 0) + int(dt > 0 and dt % 50 == 0)
                    score += sum(2 for x in numbers if 0 < abs(x) < 10_000_000)
                    score += 2 if unit in (1, 2, 3, 4) else -2 if unit else 0
                    if amps.size and np.mean((amps >= 1e-30) & (amps <= 1e30)) > .95:
                        score += 1
                    if index == 0:
                        note = f"{ns} 点 · {dt} µs · 炮号 {numbers[0]} · 道号 {numbers[1]} · 首值 {samples[0]:.5g}"
                else:
                    candidates[endian] = score / min(count, 12), note
    if not candidates:
        raise LoadError("SU 记录长度或每道采样点数不一致，请检查文件。")
    if len(candidates) == 2:
        if abs(candidates["little"][0]-candidates["big"][0]) < 3:
            raise AmbiguousSU(key, {k: v[1] for k,v in candidates.items()})
    return max(candidates, key=lambda k: candidates[k][0])


def _open_seismic(p: Path):
    """打开 SEG-Y / SU。SU 无卷头，先核对记录长度和多个道头的字节序。"""
    segyio = _import_segyio()
    if p.suffix.lower() == ".su":
        endian = _su_order(p)
        try:
            f = segyio.su.open(p, "r", ignore_geometry=True, strict=False, endian=endian)
        except Exception as exc:
            raise LoadError(f"打不开 SU 文件 {p.name}：{exc}") from exc
        _seismic_endian[str(p)] = "<" if endian == "little" else ">"
        return f
    # Select byte order before opening. A wrong-endian probe may itself look valid.
    with p.open("rb") as stream:
        stream.seek(3224)
        fmt = stream.read(2)
    endian = "little" if int.from_bytes(fmt, "little") in range(1, 17) else "big"
    try:
        f = segyio.open(p, "r", ignore_geometry=True, strict=False, endian=endian)
    except Exception as exc:
        raise LoadError(f"打不开 SEG-Y 文件 {p.name}：{exc}") from exc
    _seismic_endian[str(p)] = "<" if endian == "little" else ">"
    return f


_FMT_SAMPLE_BYTES = {1: 4, 2: 4, 3: 2, 5: 4, 6: 8, 8: 1}


def _fast_seismic_headers(p: Path, n_traces: int, ns: int, fmt_code: int,
                          head_bytes: int):
    """用一块 strided 视图一次读全两种道头字段（比逐字段扫两遍快一个量级）。

    SEG-Y/SU 的每条道都是定长 ``[240B 道头][ns 样点]``，所以两种字段都能用
    同一个步长直接映射。**只在样点数整齐、文件长度对得上时使用**；任何可疑
    情况都抛异常，由调用方退回 segyio 的逐字段读取。
    """
    trace_bytes = _TRACE_HEADER_BYTES + _FMT_SAMPLE_BYTES[fmt_code] * ns
    endian = _seismic_endian[str(p)]
    if head_bytes + n_traces * trace_bytes != p.stat().st_size:
        raise LoadError("文件长度与道头推算不一致，无法按定长道读取。")

    mm = np.memmap(p, dtype=np.uint8, mode="r")
    try:
        def field(off: int, dtype: str, n: int = n_traces):
            return np.ndarray((n,), dtype=endian + dtype, buffer=mm,
                              offset=head_bytes + off, strides=(trace_bytes,))

        def one(off: int, dtype: str, trace: int = 0) -> int:
            return int(np.ndarray(
                (1,), dtype=endian + dtype, buffer=mm,
                offset=head_bytes + trace * trace_bytes + off, strides=(0,))[0])

        counts = field(114, "u2")
        if np.any((counts != ns) & (counts != 0)):
            raise LoadError("各道采样数不一致，暂不支持变长道。")
        field_rec = np.array(field(8, "i4"))
        tracl = np.array(field(12, "i4"), dtype=np.int64)
        interval = one(116, "u2")
    finally:
        del mm
    return field_rec, tracl, interval


def _seismic_info_bytes(info: dict) -> int:
    """估算一条 SEG-Y 索引缓存占用的字节数（只算真正的数组）。"""
    total = 0
    for key in ("shots", "tracl", "sx", "gx", "offset"):
        value = info.get(key)
        if isinstance(value, np.ndarray):
            total += int(value.nbytes)
    for kind, payload in info.get("blocks", ()):
        if kind == "index":
            idx, rows = payload
            total += int(idx.nbytes) + int(rows.nbytes)
    return total


def clear_caches() -> None:
    """清空 MAT / SEG-Y 的文件缓存（清空数据/移除数据后释放内存）。"""
    _mat_cache.clear()
    _mat_cache_sizes.clear()
    _seismic_cache.clear()
    _seismic_cache_sizes.clear()
    _seismic_endian.clear()


def _scan_seismic(p: Path) -> dict:
    """扫一遍道头，建立"炮 → 道"的索引。结果按路径缓存，载入时不再重扫。"""
    cache_key = _version_key(p)
    hit = _lru_get(_seismic_cache, cache_key)
    if hit is not None:
        return hit

    t_begin = time.perf_counter()
    segyio = _import_segyio()
    TF = segyio.TraceField
    with _open_seismic(p) as f:
        t_open = time.perf_counter()
        n_traces = int(f.tracecount)
        ns = int(len(f.samples))
        if n_traces <= 0 or ns <= 0:
            raise LoadError(f"{p.name} 里没有可用的道（道数 {n_traces}、每道采样 {ns}）")

        from .seismic_geometry import probe, verify_headers
        su = p.suffix.lower() == ".su"
        bf = segyio.BinField
        fmt_code = 5 if su else int(f.bin[bf.Format])
        dt_us = 0 if su else int(f.bin[bf.Interval]) & 0xffff
        ext = 0 if su else int(f.ext_headers)
        if not su and (ext < 0 or ext != int(f.bin[bf.ExtendedHeaders])):
            raise LoadError("扩展文本头数量不明确，无法安全定位首道。")
        head_bytes = 0 if su else _SEGY_HEADER_BYTES + ext * 3200
        if fmt_code not in _FMT_SAMPLE_BYTES:
            raise LoadError(f"暂不支持 SEG-Y 样点格式 {fmt_code}。")
        trace_bytes = _TRACE_HEADER_BYTES + _FMT_SAMPLE_BYTES[fmt_code] * ns
        if head_bytes + n_traces * trace_bytes != p.stat().st_size:
            raise LoadError("文件长度与道头不符，请检查扩展头、变长道或文件是否完整。")
        try:
            field, tracl, interval = _fast_seismic_headers(p, n_traces, ns, fmt_code, head_bytes)
        except (OSError, ValueError, MemoryError):
            field = np.asarray(f.attributes(TF.FieldRecord)[:])
            tracl = np.asarray(f.attributes(TF.TraceNumber)[:], dtype=np.int64)
            lengths = np.asarray(f.attributes(TF.TRACE_SAMPLE_COUNT)[:]) & 0xffff
            if np.any((lengths != ns) & (lengths != 0)):
                raise LoadError("各道采样数不一致，暂不支持变长道。")
            interval = int(f.header[0][TF.TRACE_SAMPLE_INTERVAL]) & 0xffff
        dt_us = dt_us or interval
        dt = dt_us / 1_000_000.0 if dt_us else 0.001
        shots, inv = np.unique(field, return_inverse=True)
        order = np.lexsort((tracl, inv))
        sorted_inv = inv[order]
        starts = np.searchsorted(sorted_inv, np.arange(shots.size), side="left")
        stops = np.searchsorted(sorted_inv, np.arange(shots.size), side="right")
        geometry = probe(f, TF, order, starts, stops, tracl,
                         not su and f.bin[bf.MeasurementSystem] == 2, _HEADER_SAMPLE)
        evidence = verify_headers(p, f, TF, head_bytes, trace_bytes, _seismic_endian[str(p)],
                                  order, starts, tracl, geometry["feet"])
        geometry.update(evidence)
        intervals = evidence["trace_intervals"]
        dt_conflict = len(intervals)>1 or bool(dt_us and intervals and dt_us != intervals[0])
        uncertain = set(geometry["uncertain_axes"])
        if dt_conflict:
            uncertain.add("dt")
        elif not dt_us and intervals:
            dt_us = intervals[0]
            dt = dt_us / 1e6
        if not evidence["linear"]:
            uncertain.update(("dx", "ds"))
            geometry.update(dx=1., ds=1., dx_ok=False, ds_ok=False, grid_origin=None, grid_anchors=())
        if evidence["mixed_sources"]:
            uncertain.add("ds")
            geometry.update(ds=1., ds_ok=False)
        geometry.update(uncertain_axes=tuple(sorted(uncertain)), dt_conflict=dt_conflict)
        sx, gx, probe_off = (geometry[k] for k in ("sx", "gx", "offset"))
        t_headers = time.perf_counter()
    if _version_key(p) != cache_key:
        raise LoadError("扫描期间源文件已改变，请重新打开。")

    counts = stops - starts

    # Recover a missing leading trace only with a common numbering grid.
    ordered = tracl[order].astype(np.int64)
    duplicates = int(np.count_nonzero((np.diff(ordered) == 0) & (np.diff(sorted_inv) == 0)))
    base = int(ordered.min())
    span = int(ordered.max()) - base + 1
    width = int(counts.max())
    shared_grid = np.all(ordered[starts] == base) or span == width
    grid_preview = ""
    if not duplicates and not shared_grid and width >= 2 and width < span <= width + max(1, width//2):
        # A narrow overlap suggests a common receiver grid, but cannot prove it.
        choice = _chosen(cache_key, "grid")
        if choice is None:
            gaps = len(shots)*span-len(ordered)
            rows = [f"共用道号 {base} 至 {base+span-1}，每炮 {span} 道，共 {gaps} 个空位。"]
            full = np.arange(base, base+span)
            for i in range(min(3, len(shots))):
                missing = np.setdiff1d(full, ordered[starts[i]:stops[i]], assume_unique=True)
                preview = "、".join(map(str, missing[:6])) + ("…" if len(missing) > 6 else "")
                rows.append(f"炮 {shots[i]} 空位道号  {preview}")
            grid_preview = "\n".join(rows)
        shared_grid = choice is True
    by_tracl = bool(not duplicates and shared_grid and span <= max(2 * width, width + 16))

    # 每炮：文件里的道索引 + 目标行号；两边都连续就走整块读，否则逐道读
    blocks: list[tuple[str, object]] = []
    holes = 0
    short = 0
    n_r = 0
    max_count = int(counts.max()) if counts.size else 0
    for k in range(int(shots.size)):
        idx = order[starts[k]:stops[k]].astype(np.int64)
        r = (tracl[idx] - base).astype(np.int64) if by_tracl \
            else np.arange(idx.size, dtype=np.int64)
        if idx.size < max_count:
            short += 1
        if r.size and (r[-1] - r[0] + 1) != r.size:
            holes += 1
        n_r = max(n_r, int(r[-1]) + 1 if r.size else 0)
        both_contig = (idx.size > 0 and np.all(np.diff(idx) == 1)
                       and np.all(np.diff(r) == 1))
        if both_contig:
            blocks.append(("range", (int(idx[0]), int(idx[-1]) + 1, int(r[0]))))
        else:
            blocks.append(("index", (idx, r)))

    if not by_tracl:
        geometry.update(dx=1., dx_ok=False)

    # 惰性视图的适用条件：各炮道数一致、炮块在文件里连续且按序排列，
    # 样点又是能直接映射到磁盘的定长格式（IEEE float / 定长整型）。
    # IBM 浮点必须做转换，所以只能整块读。
    regular = bool(blocks) and all(
        kind == "range" and tuple(payload) == (k * n_r, (k + 1) * n_r, 0)
        for k, (kind, payload) in enumerate(blocks))
    fmt_code_map = {5: "f4", 2: "i4", 3: "i2", 8: "i1", 6: "f8"}
    store_dtype = None
    if regular and fmt_code in fmt_code_map:
        store_dtype = _seismic_endian.get(str(p), ">") + fmt_code_map[fmt_code]

    # An int32 cannot always be represented exactly by float32. Preserve
    # integers on reordering, and use float64 when NaN holes are needed.
    missing = int(shots.size) * n_r - n_traces
    cube_dtype = fmt_code_map.get(fmt_code, "f4")
    if missing and cube_dtype.startswith("i"):
        cube_dtype = "f8" if fmt_code == 2 else "f4"
    nbytes = int(shots.size) * n_r * ns * np.dtype(cube_dtype).itemsize
    t_index = time.perf_counter()
    timing = {
        "open": t_open - t_begin,
        "headers": t_headers - t_open,
        "index": t_index - t_headers,
        "total": t_index - t_begin,
        "fallback": not bool(store_dtype),
        "traces": n_traces,
    }
    if os.environ.get("SEISVIEW_PROFILE"):
        print(
            f"[SeisView] {p.name}: 打开 {timing['open']:.3f}s / "
            f"扫道头 {timing['headers']:.3f}s / 建索引 {timing['index']:.3f}s / "
            f"合计 {timing['total']:.3f}s / 道数 {n_traces} / "
            f"{'整块读入(fallback)' if timing['fallback'] else '惰性 mmap 视图'}")
    info = {
        **geometry, "shots": shots, "tracl": tracl, "ext_headers": ext,
        "endian": _seismic_endian[str(p)],
        "n_traces": n_traces, "ns": ns, "dt": dt, "dt_us": dt_us, "fmt_code": fmt_code,
        "n_shot": int(shots.size), "n_r": n_r, "blocks": blocks, "regular": regular,
        "grid_preview": grid_preview, "first_trace": base,
        "counts": counts, "short": short, "holes": holes, "by_tracl": by_tracl,
        "missing": int(shots.size) * n_r - n_traces, "duplicates": duplicates,
        "nbytes": nbytes,
        "trace_bytes": trace_bytes, "first_sample": head_bytes + _TRACE_HEADER_BYTES,
        "store_dtype": store_dtype, "cube_dtype": cube_dtype, "timing": timing,
        "sx_range": (float(np.nanmin(sx)), float(np.nanmax(sx))) if sx.size else (0.0, 0.0),
        "gx_range": (float(np.nanmin(gx)), float(np.nanmax(gx))) if gx.size else (0.0, 0.0),
        "off_range": (float(np.nanmin(probe_off)), float(np.nanmax(probe_off)))
                     if probe_off.size else (0.0, 0.0),
    }
    info["summary"] = _seismic_summary(p, info)
    _lru_put(_seismic_cache, _seismic_cache_sizes, cache_key, info,
             _seismic_info_bytes(info), _SEISMIC_CACHE_MAX_FILES,
             _SEISMIC_CACHE_MAX_BYTES)
    return info


def _seismic_summary(p: Path, info: dict) -> str:
    lines = [
        f"当前：{p.name}",
        f"{info['n_shot']} 炮 × {info['n_r']} 道 × {info['ns']} 采样　"
        f"dt {info['dt'] * 1000:.4g} ms　记录长 {info['ns'] * info['dt']:.3f} s",
    ]
    if info["dx_ok"] and info["ds_ok"]:
        lines.append(f"道距 {info['dx']:.6g} m　炮距 {info['ds']:.6g} m")
    else:
        lines.append("道距或炮距未确认，未知间距暂按 1 显示。")
    if info["feet"]:
        lines.append("道头长度单位为英尺，已换算为米。")
    if not info["linear"]:
        lines.append("非长度坐标，未推断米制间距。")
    if info["varying_delay"]:
        lines.append("道头记录起始时间不统一，请按采样索引复核。")
    elif info["delay_ms"]:
        lines.append(f"记录起点 {info['delay_ms']:g} ms，图中时间相对于记录起点。")
    if info["dt_conflict"]:
        lines.append("卷头和各道采样间隔有冲突。按索引查看，请核对或重采样后再分析。")
    if info["dt_us"] <= 0:
        lines.append("时间间隔未知，暂按 1 ms 显示。")
    if not info["by_tracl"]:
        lines.append(f"道号映射不确定（重复 {info['duplicates']}），按炮内顺序排列，请复核。")
    if info["by_tracl"] and info["missing"]:
        lines.append(f"首列道号 {info['first_trace']}，各炮按共用道号排列。")
    if info["missing"]:
        lines.append(f"缺道或空位 {info['missing']}，以 NaN 标记，不计入统计。")
    return "\n".join(lines)


def _list_seismic(p: Path) -> list[VariableInfo]:
    info = _scan_seismic(p)
    kind = "SU" if p.suffix.lower() == ".su" else "SEG-Y"
    note = f"{kind} 惰性读取" if info["store_dtype"] else f"{kind} 道头分选"
    return [VariableInfo(
        key=SEISMIC_KEY,
        shape=(info["n_shot"], info["n_r"], info["ns"]),
        dtype=str(np.dtype(info["store_dtype"] or info["cube_dtype"])),
        nbytes=info["nbytes"],
        note=note,
        grid_preview=info["grid_preview"],
        roles=(ROLE_SHOT, ROLE_RECV, ROLE_TIME),
    )]


def _lazy_seismic(p: Path, info: dict):
    """建一个零拷贝的立方体视图：只有真正要看的那一片才会从磁盘读上来。

    每条道是 ``[240 字节道头][定长样点]`` 的定长记录，所以第 (s, r, t) 个样点在
    文件里的偏移可用步长表达。用只读 mmap 缓冲区构造有边界检查的 ndarray，
    把它当成 (炮, 道, 时间) 数组用，不必先把整个文件读进内存。
    实测：230 MB 文件建视图 1.3 ms（整块读要 0.6 s 且占同等内存）。

    条件不满足（各炮道数不一致、样点格式需要转换等）时返回 None，由调用方整块读。
    """
    if not info.get("store_dtype") or not info["regular"]:
        return None
    dtype = np.dtype(info["store_dtype"])
    expected = info["first_sample"] + (info["n_traces"] - 1) * info["trace_bytes"] + info["ns"] * dtype.itemsize
    if expected != p.stat().st_size:
        raise LoadError("源文件长度已变化，请重新打开。")
    if info["first_sample"] % dtype.itemsize:        # memmap 要求按元素对齐
        return None
    try:
        mm = np.memmap(p, dtype=dtype, mode="r", offset=info["first_sample"])
        view = np.ndarray((info["n_shot"], info["n_r"], info["ns"]), dtype=dtype,
                          buffer=mm, strides=(info["n_r"] * info["trace_bytes"],
                                              info["trace_bytes"], dtype.itemsize))
    except (ValueError, OSError, MemoryError):
        return None
    if view.nbytes != info["nbytes"]:                # 兜底：形状对不上就别用
        return None
    return view


def _load_seismic(p: Path, progress=None, cancel=None) -> np.ndarray:
    report = progress or (lambda frac, text: None)
    t0 = time.perf_counter()
    report(0., "正在扫描道头…")
    info = _scan_seismic(p)
    t1 = time.perf_counter()
    lazy = _lazy_seismic(p, info)
    t2 = time.perf_counter()
    if lazy is not None:
        # 惰性视图只要几毫秒，但取消语义要一致：用户按过取消就不该再交出结果
        if cancel is not None and cancel():
            raise LoadCancelled()
        report(1.0, "")
        if os.environ.get("SEISVIEW_PROFILE"):
            print(f"[SeisView] {p.name}: 扫道头 {t1 - t0:.3f}s / "
                  f"建 mmap 视图 {t2 - t1:.3f}s / 合计 {t2 - t0:.3f}s")
        return lazy                                  # 惰性：不预读数据
    if info["nbytes"] > _MAX_CUBE_BYTES:
        raise LoadError(
            f"从道头算出的立方体约 {info['nbytes'] / 1024 ** 3:.1f} GB，超出内存上限，"
            "请先在外部抽稀或只取一部分炮")
    cube = np.empty((info["n_shot"], info["n_r"], info["ns"]), dtype=info["cube_dtype"])
    if info["missing"]:
        cube.fill(np.nan)
    n_blocks = max(1, len(info["blocks"]))
    report(0., f"正在整块读入（{info['n_shot']} 炮）…")
    with _open_seismic(p) as f:
        for k, (kind, payload) in enumerate(info["blocks"]):
            if cancel is not None and cancel():
                raise LoadCancelled()
            if k % 16 == 0:
                report(k / n_blocks, f"正在读第 {k + 1}/{n_blocks} 炮…")
            if kind == "range":
                start, stop, r0 = payload
                cube[k, r0:r0 + (stop - start)] = np.asarray(
                    f.trace.raw[start:stop], dtype=cube.dtype)
            else:
                fidx, ridx = payload
                cube[k, ridx] = np.asarray([f.trace[int(i)] for i in fidx],
                                           dtype=cube.dtype)
    report(1.0, "")
    if os.environ.get("SEISVIEW_PROFILE"):
        t3 = time.perf_counter()
        print(f"[SeisView] {p.name}: 扫道头 {t1 - t0:.3f}s / "
              f"建视图失败 {t2 - t1:.3f}s / 整块读入 {t3 - t2:.3f}s / "
              f"合计 {t3 - t0:.3f}s（fallback）")
    return cube


def load_meta(path: str | os.PathLike, key: str) -> dict:
    """该变量附带的元信息（目前只有 SEG-Y/SU 有：dt 与摘要）。"""
    p = Path(path)
    if p.suffix.lower() not in SEISMIC_SUFFIXES:
        return {}
    info = _scan_seismic(p)
    return {"dt": info["dt"], "dx": info["dx"], "ds": info["ds"],
            "meta": {"summary": info["summary"], "source": "SEG-Y" if p.suffix.lower() != ".su" else "SU",
                     "header_version": source_version(p),
                     "grid_origin": info["grid_origin"], "grid_anchors": info["grid_anchors"],
                     "delay_ms": info["delay_ms"], "linear": info["linear"],
                     "uncertain_axes": info["uncertain_axes"],
                     "varying_delay": info["varying_delay"], "feet": info["feet"],
                     "dt_conflict": info["dt_conflict"], "blank_intervals": info["blank_intervals"],
                     "coordinate_digest": info["coordinate_digest"], "trace_grid": info["trace_grid"],
                     "missing": info["missing"], "time_known": info["dt_us"] > 0 and not info["dt_conflict"],
                     "ordered_traces": bool(info["by_tracl"]),
                     "first_trace": info["first_trace"] if info["by_tracl"] else None,
                     "header_scales": (info["dt"] if info["dt_us"] > 0 and not info["dt_conflict"] else None,
                                       info["dx"] if info["dx_ok"] else None,
                                       info["ds"] if info["ds_ok"] else None),
                     "geometry_known": bool(
                         info["dx_ok"] and info["ds_ok"] and info["dt_us"] > 0 and not info["dt_conflict"] and info["by_tracl"])}}


# ====================================================================== 载入数组
def load_array(path: str | os.PathLike, key: str,
               progress=None, cancel=None) -> np.ndarray:
    """载入指定变量。

    ``.npy`` 走 mmap（不占常驻内存），``.mat`` 走缓存，``.npz`` 只解压目标成员，
    ``.sgy``/``.segy``/``.su`` 按道头现搭 ``(炮, 道, 时间)`` 立方体。

    ``progress(frac, text)`` 与 ``cancel()`` 可选：SEG-Y 整块读的循环里会逐炮回报
    进度并检查取消（抛 :class:`LoadCancelled`）。``npz``/``mat`` 是一次到底的调用，
    中途中断不了 —— 取消只能在它返回后生效。
    """
    p = Path(path)
    suffix = p.suffix.lower()
    report = progress or (lambda frac, text: None)
    try:
        if suffix in SEISMIC_SUFFIXES:
            return _load_seismic(p, report, cancel)
        report(0., "正在读取…")
        arr = _load_array_plain(p, key, suffix)
        if cancel is not None and cancel():
            raise LoadCancelled()
        report(1.0, "")
        return arr
    except (LoadError, LoadCancelled):
        raise
    except Exception as exc:
        raise LoadError(
            f"{p.name} 读取失败：文件可能已损坏或不是有效的 {suffix or '数据'} 文件"
            f"（{type(exc).__name__}）") from exc


def _load_array_plain(p: Path, key: str, suffix: str) -> np.ndarray:
    """非 SEG-Y 的读法（一次到底，中途无法取消）。"""
    if suffix == ".npy":
        arr = np.load(p, mmap_mode="r", allow_pickle=False)
        if not np.issubdtype(arr.dtype, np.number):
            raise LoadError(f"{key} 不是数值数组（{arr.dtype}）")
        return arr
    if suffix == ".npz":
        with np.load(p, allow_pickle=False) as z:
            if key not in z.files:
                raise LoadError(f"{p.name} 中不存在变量 {key}")
            return z[key]
    if suffix == ".mat":
        data = _load_mat_cached(str(p))
        if key not in data:
            raise LoadError(f"{p.name} 中不存在变量 {key}")
        arr = data[key]
        if not isinstance(arr, np.ndarray):
            raise LoadError(f"{key} 不是矩阵变量（{type(arr).__name__}）")
        return arr
    raise LoadError(f"不支持的扩展名：{suffix}")


def load_estimate(path: str | os.PathLike, key: str) -> dict | None:
    """预估这次载入会占多少**常驻内存**（只对 SEG-Y/SU 有意义）。

    返回 ``{"bytes", "lazy", "shots", "recs", "samples"}``，非 SEG-Y 返回 None。
    ``lazy=True`` 表示能用零拷贝的 mmap 视图（:func:`_lazy_seismic`），此时几乎
    不吃内存；``False`` 才需要整块读进内存。
    """
    p = Path(path)
    if p.suffix.lower() not in SEISMIC_SUFFIXES:
        return None
    info = _scan_seismic(p)
    return {"bytes": int(info["nbytes"]),
            "lazy": _lazy_seismic(p, info) is not None,
            "shots": int(info["n_shot"]), "recs": int(info["n_r"]),
            "samples": int(info["ns"])}


def file_fingerprint(path: str | os.PathLike) -> str:
    """文件指纹：路径 + 大小 + 修改时间，用于记住轴序选择。"""
    p = Path(path)
    try:
        st = p.stat()
        raw = f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        raw = str(p)
    return hashlib.md5(raw.encode("utf-8", "replace")).hexdigest()[:16]


# ====================================================================== 轴序记忆
def _config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / "SeisView"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = Path.home() / ".seisview"
        d.mkdir(parents=True, exist_ok=True)
    return d / "config.json"


def load_config() -> dict:
    p = _config_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    try:
        _config_path().write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    except OSError:
        pass


def get_axis_memory(fingerprint: str) -> list[str] | None:
    return load_config().get("axes", {}).get(fingerprint)


def set_axis_memory(fingerprint: str, roles: list[str]) -> None:
    cfg = load_config()
    cfg.setdefault("axes", {})[fingerprint] = roles
    save_config(cfg)


# ====================================================================== 轴序 → 体数据
def guess_roles(shape: tuple[int, ...]) -> list[str]:
    """给出一个**默认猜测**供用户确认，绝不静默采用。

    只能保证"是个合理的起点"，用户必须过目。时间轴通常是最长的一维。
    """
    n = len(shape)
    if n == 1:
        return [ROLE_TIME]
    if n == 2:
        # 约定俗成的两种存法：(T, R) 与 (R, T)。长的那个更可能是时间。
        return [ROLE_TIME, ROLE_RECV] if shape[0] >= shape[1] else [ROLE_RECV, ROLE_TIME]
    if n == 3:
        return [ROLE_SHOT, ROLE_RECV, ROLE_TIME]
    return [ROLE_SHOT, ROLE_RECV, ROLE_TIME] + ["ignore"] * (n - 3)


def roles_to_order(roles: list[str]) -> tuple[list[int], list[str]]:
    """把每个轴的物理角色翻译成 (转置顺序, 补维说明)。

    返回 ``order``：``order[0]`` 是炮点轴、``order[1]`` 是检波器轴、``order[2]`` 是时间轴，
    取值 -1 表示该维度在源数据中不存在，需要插入长度为 1 的新轴。
    """
    order: list[int] = []
    missing: list[str] = []
    for want in (ROLE_SHOT, ROLE_RECV, ROLE_TIME):
        if want in roles:
            order.append(roles.index(want))
        else:
            order.append(-1)
            missing.append(ROLE_LABELS[want])
    if order[2] == -1:
        raise LoadError("必须指定哪一个轴是「时间」")
    return order, missing


def build_volume(name: str, arr: np.ndarray, roles: list[str], **kw) -> SeisVolume:
    """按确认后的轴序把原始数组规范化成 (S, R, T) 的 SeisVolume。"""
    if arr.ndim == 0 or int(np.min(arr.shape)) <= 0:
        raise LoadError(f"变量形状 {tuple(arr.shape)} 含 0 长度维度，无法载入")
    if arr.ndim != len(roles):
        raise LoadError(f"轴数不匹配：数据 {arr.ndim} 维，但指定了 {len(roles)} 个轴角色")
    order, _missing = roles_to_order(roles)

    # 先转置已有维度（忽略负索引），再补齐缺失维度
    present = [i for i in order if i >= 0]
    if len(set(present)) != len(present):
        raise LoadError("同一个轴被指定了多个角色，请重新确认轴序")
    data = np.transpose(arr, present) if len(present) == arr.ndim else arr
    for k, idx in enumerate(order):
        if idx == -1:
            data = np.expand_dims(data, axis=k)

    # 刻意不做 ascontiguousarray：.npy 的 mmap 一旦强制连续就会把整个文件读进内存，
    # 惰性加载的意义就没了。切片函数会在取出二维面时再拷贝成连续数组。
    return SeisVolume(name=name, data=data, **kw)


def describe_shape(shape: tuple[int, ...]) -> str:
    return " × ".join(str(v) for v in shape)


def role_options() -> list[str]:
    return [ROLE_LABELS[r] for r in (ROLE_SHOT, ROLE_RECV, ROLE_TIME)] + ["忽略"]


def label_to_role(label: str) -> str:
    return LABEL_TO_ROLE.get(label, "ignore")
