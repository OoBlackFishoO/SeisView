"""最近文件与会话快照 —— 纯数据层（JSON 字符串进、JSON 字符串出，不依赖 Qt）。

为什么要单独一层：这两样东西要**容错**。配置文件是用户机器上的普通文件，
可能被改坏、可能是旧版本写的、里面指的文件可能早被删了。判定"这条还能不能用"
的逻辑放在这里，可以用普通单元测试把各种坏输入喂一遍，不必起窗口。

存的内容（都进 QSettings 的一个字符串里）：

* ``session/last``   —— 上次关闭时的数据列表（路径、变量、切片方向与位置、激活项）
* ``session/recent`` —— 最近打开的文件（去重、置顶、截断）

**不存**布局与主题：那批键本来就有（``ui/*``），重复存会出现两份互相打架。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .calibration import valid_sources

MAX_RECENT = 30  # distinct files, with the member history of each file
SLICE_MODES = ("shot", "recv", "time")


def _clip_pos(pos) -> dict:
    """位置只接受三个已知键的整数；别的键/类型一律丢掉。"""
    out = {}
    for key in SLICE_MODES:
        try:
            out[key] = max(0, int((pos or {}).get(key, 0)))
        except (TypeError, ValueError):
            out[key] = 0
    return out


@dataclass(frozen=True)
class Entry:
    """一份数据：从哪个文件的哪个变量来、停在哪个切面。"""

    path: str
    key: str = ""
    name: str = ""
    mode: str = "shot"
    pos: dict = field(default_factory=lambda: {"shot": 0, "recv": 0, "time": 0})
    scales: tuple = ()
    fingerprint: str = ""
    alias: str = ""
    scale_sources: tuple = ()
    scale_roles: tuple = ()
    component: str = ""

    def label(self) -> str:
        """菜单里显示的名字：文件名 + 变量名（同一文件多个变量时才加）。"""
        base = Path(self.path).name or self.path or "（未知文件）"
        if self.alias:
            base = f"{self.alias} · {base}"
        if self.key and self.key not in base:
            return f"{base} · {self.key}"
        return base

    def exists(self) -> bool:
        try:
            return bool(self.path) and Path(self.path).exists()
        except OSError:                      # 路径非法 / 网络盘掉线
            return False


@dataclass(frozen=True)
class Session:
    entries: list[Entry] = field(default_factory=list)
    active: int = 0
    display: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.entries)


def _entry_from_dict(raw) -> Entry | None:
    if not isinstance(raw, dict):
        return None
    path = raw.get("path")
    if not isinstance(path, str) or not path:
        return None
    key = raw.get("key") if isinstance(raw.get("key"), str) else ""
    name = raw.get("name") if isinstance(raw.get("name"), str) else ""
    mode = raw.get("mode")
    if mode not in SLICE_MODES:
        mode = "shot"
    scales = raw.get("scales")
    if not (isinstance(scales, list) and len(scales) == 3 and all(
            type(v) in (int, float) and 0 < v <= 1e9 for v in scales)):
        scales = []
    roles = raw.get("scale_roles")
    if not (isinstance(roles, list) and 1 <= len(roles) <= 3 and all(r in SLICE_MODES for r in roles)):
        roles = []
    return Entry(path=path, key=key or "", name=name or "", scales=tuple(scales),
                 scale_roles=tuple(roles), component=str(raw.get("component") or ""),
                 alias=raw["alias"].strip()[:48] if isinstance(raw.get("alias"), str) else "",
                 fingerprint=str(raw.get("fingerprint", "")),
                 scale_sources=valid_sources(raw.get("scale_sources")) if scales else (),
                 mode=mode, pos=_clip_pos(raw.get("pos")))


def _entry_to_dict(entry: Entry) -> dict:
    return {"path": entry.path, "key": entry.key, "alias": entry.alias, "name": entry.name, "component": entry.component,
            "mode": entry.mode, "pos": _clip_pos(entry.pos),
            "scale_sources": list(entry.scale_sources), "scale_roles": list(entry.scale_roles),
            "scales": list(entry.scales), "fingerprint": entry.fingerprint}


# ------------------------------------------------------------------ 会话
def dump(session: Session) -> str:
    return json.dumps({"v": 1,
                       "active": int(session.active), "display": session.display,
                       "entries": [_entry_to_dict(e) for e in session.entries]},
                      ensure_ascii=False)


def parse(text: str | None) -> Session | None:
    """解析会话；坏数据返回 None（**不抛异常**：启动路径上不能因为配置坏了起不来）。"""
    if not text:
        return None
    try:
        raw = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    items = raw.get("entries")
    if not isinstance(items, list):
        return None
    entries = [e for e in (_entry_from_dict(item) for item in items) if e is not None]
    if not entries:
        return None
    try:
        active = int(raw.get("active", 0))
    except (TypeError, ValueError):
        active = 0
    active = max(0, min(active, len(entries) - 1))
    display = raw.get("display")
    return Session(entries=entries, active=active, display=display if isinstance(display, dict) else {})


def session_of(entries: list[Entry], active: int = 0) -> Session:
    return Session(entries=list(entries), active=max(0, min(active, len(entries) - 1)))


# ------------------------------------------------------------------ 最近文件
def recent_id(path: str, key: str) -> tuple[str, str]:
    """按当前系统的路径规则比较，保留变量名的大小写。无需访问磁盘。"""
    return os.path.normcase(os.path.normpath(path)), key


def recent_groups(items):
    groups = {}
    for item in items:
        groups.setdefault(recent_id(item.path, "")[0], []).append(item)
    return list(groups.values())


def _unique_recent(items, limit=MAX_RECENT):
    # 记录按新到旧排列。先合并旧版本留下的重复项，再截断。
    seen = set()
    files = set()
    result = []
    for item in items:
        if item is None or not item.path:
            continue
        identity = recent_id(item.path, item.key)
        if identity[0] not in files and len(files) >= limit:
            continue
        files.add(identity[0])
        if identity not in seen:
            seen.add(identity)
            result.append(item)
    return result


def push_recent(items: list[Entry], entry: Entry,
                limit: int = MAX_RECENT) -> list[Entry]:
    """把这条插到最前面；同路径同变量只留一条；超过上限截断。"""
    return _unique_recent([entry, *items], limit)


def dump_recent(items: list[Entry]) -> str:
    return json.dumps([_entry_to_dict(e) for e in _unique_recent(items)],
                      ensure_ascii=False)


def parse_recent(text: str | None) -> list[Entry]:
    if not text:
        return []
    try:
        raw = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    return _unique_recent(_entry_from_dict(item) for item in raw)
