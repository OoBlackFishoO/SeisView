"""Stage output beside its destination. Never clean up a user-owned path."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory


@contextmanager
def staged(*paths):
    """Publish a file or a related pair after all writers have succeeded."""
    targets = [Path(p).absolute() for p in paths]
    parent = targets[0].parent
    if len(set(targets)) != len(targets) or any(p.parent != parent for p in targets):
        raise ValueError("输出文件必须位于同一目录，且不得重名。")
    with TemporaryDirectory(prefix=".seisview-", dir=parent) as temp:
        draft = [Path(temp) / p.name for p in targets]
        yield draft
        if not all(p.is_file() and p.stat().st_size for p in draft):
            raise OSError("导出未生成完整文件。")
        # Only earlier items need rollback if publishing the final file fails.
        undo = []
        try:
            for i, (src, dst) in enumerate(zip(draft, targets)):
                backup = None
                if i < len(targets) - 1 and dst.exists():
                    backup = Path(temp) / f".previous-{i}"
                    shutil.copy2(dst, backup)
                os.replace(src, dst)
                undo.append((dst, backup))
        except OSError:
            for dst, backup in reversed(undo):
                if backup is None:
                    dst.unlink(missing_ok=True)
                else:
                    os.replace(backup, dst)
            raise
