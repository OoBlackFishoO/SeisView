"""Atomic section exports, invalidated as soon as parameters or view change."""
from pathlib import Path

import numpy as np
from PySide6 import QtWidgets

from . import tasks
from .analysis_canvas import draw_labels, paint_layers
from .analysis_export import free_name
from .analysis_png import save_image
from .safe_write import staged


def write(dialog, path):
    path = Path(path)
    if any(ds.path and Path(ds.path).resolve() == path.resolve() for ds in dialog.host.datasets):
        raise ValueError("不能覆盖已打开的数据文件。")
    result = dialog.snapshot()
    generation = dialog.generation
    ext = path.suffix.lower()
    if ext == ".png":
        sheet = result.sheet()
        image, labels = tasks.run_offthread(lambda ctx: paint_layers(sheet, ctx.check),
                                            parent=dialog, label="正在绘制分析图…")
        draw_labels(image, labels)
        save_image(dialog, path, image, generation, parent=dialog)
        return

    def encode(ctx):
        ctx.check()
        if ext == ".npz":
            with draft.open("wb") as out:
                np.savez_compressed(out, **result.arrays())
        elif ext == ".csv" and hasattr(result, "write_picks"):
            result.write_picks(draft)
        else:
            raise ValueError("不支持该导出格式。")
        ctx.check()

    with staged(path) as (draft,):
        tasks.run_offthread(encode, parent=dialog, label="正在保存分析结果…")
        if generation != dialog.generation or not dialog.result_current():
            raise ValueError("分析条件已变化，请核对后重新导出。")


def save(dialog, ext):
    generation = dialog.generation
    default = free_name(dialog.folder, dialog.export_name(ext), ext)
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        dialog, "导出分析结果", str(default), f"{ext.upper()} (*.{ext})")
    if not path:
        return
    dest = Path(path)
    if dest.suffix.lower() != "."+ext:
        dest = Path(path+"."+ext)
        if dest.exists():
            QtWidgets.QMessageBox.warning(dialog, "请另选文件名", "目标文件已存在。")
            return
    try:
        if generation != dialog.generation:
            raise ValueError("分析条件已变化，请核对后重新导出。")
        write(dialog, dest)
    except tasks.Cancelled:
        return
    except (ValueError, MemoryError, OSError) as exc:
        QtWidgets.QMessageBox.warning(dialog, "导出失败", str(exc))
        return
    dialog.folder = dest.parent
    dialog.status.setText("已保存到 " + str(dest))
