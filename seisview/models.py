"""数据模型：一份已载入的数据及其切片状态。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PureWindowsPath

from .volume import SLICE_LABELS, SeisVolume


MAX_DATASETS = 4


def source_hint(path, key):
    if not path:
        return ""
    if key and PureWindowsPath(path).suffix.lower() in (".mat", ".npz"):
        return f"{path}\n变量  {key}"
    return str(path)


@dataclass
class Dataset:
    """一份已载入的数据：体数据 + 它自己的剖面状态。

    多数据对比时每份数据各有一套 ``mode``（切片方向）与 ``pos``（三个轴的当前位置），
    「同步」打开时由主窗口把当前数据的选择广播给其余数据。
    """

    vol: SeisVolume
    path: str = ""
    key: str = ""
    mode: str = "shot"
    pos: dict = field(default_factory=dict)
    alias: str = ""
    auto_name: str = field(default="", init=False, compare=False)

    @property
    def display_name(self):
        return self.alias or self.auto_name or self.vol.name or self.key or "未命名"

    @property
    def hint(self):
        return source_hint(self.path, self.key)

    def __post_init__(self) -> None:
        if self.mode not in SLICE_LABELS:
            self.mode = "shot"
        self.reset_pos()

    def reset_pos(self) -> None:
        self.pos = {"shot": self.vol.ns // 2,
                    "recv": self.vol.nr // 2,
                    "time": max(0, self.vol.nt // 4)}

    def clamp_pos(self) -> None:
        """把三个切片位置钳到这份数据自己的范围内。

        对比时位置是**广播**给所有数据的，但低维数据在缺的那个轴上长度是 1：
        不钳的话 ``pos["shot"]`` 会留着"第 12 炮"这种它根本没有的取值，
        标题与读数就会显示一个不存在的位置（取片时虽然会被 clip 掩盖过去）。
        """
        self.pos["shot"] = min(max(int(self.pos.get("shot", 0)), 0), self.vol.ns - 1)
        self.pos["recv"] = min(max(int(self.pos.get("recv", 0)), 0), self.vol.nr - 1)
        self.pos["time"] = min(max(int(self.pos.get("time", 0)), 0), self.vol.nt - 1)


def source_label(path, same):
    """同名文件仅补充足以区分它们的目录，导入前后使用同一规则。"""
    others = set(same) - {path}
    parts = []
    for depth, part in enumerate(reversed(path.parent.parts), 1):
        if not others:
            break
        remaining = {p for p in others if len(p.parent.parts) >= depth
                     and p.parent.parts[-depth].casefold() == part.casefold()}
        if remaining != others:
            parts.insert(0, part.rstrip("\\/") or part)
            others = remaining
    return " / ".join([*parts, path.name])


def refresh_names(datasets):
    """按当前对比组命名。跳过相同的中间目录，保留能区分来源的最近目录。"""
    paths = [PureWindowsPath(ds.path) if ds.path else None for ds in datasets]
    for ds, path in zip(datasets, paths):
        if not path:
            ds.auto_name = ds.vol.name
            continue
        same = [p for p in paths if p and p.name.casefold() == path.name.casefold()]
        if ds.key and len(paths) > 1 and all(p == path for p in paths) and len({v.key for v in datasets}) > 1:
            ds.auto_name = ds.key
            continue
        name = source_label(path, same)
        if ds.key and (same.count(path) > 1 or (len(same) == 1 and path.suffix.lower() in (".mat", ".npz"))):
            name += " · " + ds.key
        ds.auto_name = name
