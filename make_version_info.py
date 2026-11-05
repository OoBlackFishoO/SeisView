"""从 ``seisview.__version__`` 生成 ``assets/version_info.txt``（exe 版本资源）。

版本号以前写在三个地方（``__init__.py`` / ``version_info.txt`` / 测试里的字面量），
发版时漏一处就前功尽弃。现在只有一个来源：

* 源：``seisview/__init__.py`` 的 ``__version__``
* 模板：``assets/version_info.txt.in``
* 产物：``assets/version_info.txt``（由本脚本生成，PyInstaller 引用它）

``build.bat`` 打包前会自动跑一次；手动改完版本号也可以直接
``python make_version_info.py``。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:            # 允许从任意目录直接运行本脚本
    sys.path.insert(0, str(ROOT))

from seisview import __version__        # noqa: E402  （必须在 sys.path 之后）

TEMPLATE = ROOT / "assets" / "version_info.txt.in"
TARGET = ROOT / "assets" / "version_info.txt"


def version_tuple(version: str = __version__, fields: int = 4) -> tuple[int, ...]:
    """``"0.4.0"`` → ``(0, 4, 0, 0)``；缺的位补 0。

    Windows 的 FixedFileInfo 要四位整数元组，而 ``__version__`` 是 PEP 440 风格
    字符串（可能带 ``-rc1`` / ``.dev4`` 后缀）。这里只取**每段开头的数字** ——
    不能把整段里的数字都捞出来，否则 ``0.5.0-rc1`` 会算成 ``(0, 5, 1, 0)``
    （把 rc 的 1 当成修订号了）。
    """
    parts: list[int] = []
    for chunk in str(version).split(".")[:fields]:
        match = re.match(r"\d+", chunk.strip())
        if not match:                       # 遇到 dev/rc 之类的前缀段就停
            break
        parts.append(int(match.group()))
    while len(parts) < fields:
        parts.append(0)
    return tuple(parts)


def render(version: str = __version__) -> str:
    """渲染模板（返回 LF 换行文本，落盘时统一成 CRLF）。"""
    text = TEMPLATE.read_text("utf-8")
    return (text.replace("{filevers}", ", ".join(str(v) for v in version_tuple(version)))
                .replace("{version}", str(version)))


def main() -> int:
    if not TEMPLATE.exists():
        print(f"找不到模板：{TEMPLATE}", file=sys.stderr)
        return 1
    TARGET.write_text(render(), "utf-8", newline="\r\n")
    print(f"已生成 {TARGET.relative_to(ROOT)}　版本 {__version__}"
          f"　filevers={version_tuple()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
