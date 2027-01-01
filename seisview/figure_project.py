"""Portable, editable figures. Only references and drawing settings go on disk."""
from dataclasses import asdict
import hashlib
import json
import math
import os
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import __version__, loaders, montage, tasks
from .models import MAX_DATASETS
from .figure_assistant import apply_patch, controls, value
from .figure_marks import Mark
from .file_refresh import read_checked, source_roles
from .sample import DELAYED
from .volume import compare_plan
from .workbench import display_state, prepare_display_limits

FILTER = "SeisView 绘图工程 (*.svfig)"
MAX_BYTES = 2_000_000
AXES = ("shot", "recv", "time")


def require(ok, message="绘图工程格式不正确或版本不兼容。"):
    if not ok:
        raise ValueError(message)


def number(x, low, high):
    return type(x) in (int, float) and low <= x <= high and math.isfinite(x)


def line_fields(d):
    if d.content() not in ("wiggle_image", "wave_image"):
        return {}
    names = {f"legend_name_{i}": ("", field)
             for i, field in enumerate(d.line_style_editor.names[:d.entry_count()])}
    return dict(overlay=("", d.combo_overlay), legend_pos=("", d.legend_pos),
                legend_x=("", d.legend_x), legend_y=("", d.legend_y), **names)


def fields(d):
    return dict(xaxis=("", d.combo_xaxis), yaxis=("", d.combo_yaxis),
                **controls(d), **line_fields(d), xedge=("", d.chk_xedge), yedge=("", d.chk_yedge),
                start=("", d.spin_t0), end=("", d.spin_t1),
                levels=("", d.levels.mode), adjust=("", d.levels.adjust),
                low=("", d.levels.low), high=("", d.levels.high))


def _fingerprint(path):
    """Portable replacement check. Bound I/O even when the volume spans many GB."""
    size = Path(path).stat().st_size
    digest = hashlib.sha256()
    chunk = 65536
    with open(path, "rb") as stream:
        for pos in sorted({0, max(0, (size-chunk)//2), max(0, size-chunk)}):
            stream.seek(pos)
            digest.update(stream.read(chunk))
    return digest.hexdigest()


def _identity(stamp):
    # Keep the absolute source location out of portable .svfig files.
    return stamp.rsplit("|", 3)[-3:] if stamp else []


def reference(ds, folder=None):
    v = ds.vol
    item = dict(key=ds.key, name=v.name, alias=ds.alias, mode=ds.mode, pos=dict(ds.pos),
                shape=list(v.shape), scales=[v.dt, v.dx, v.ds],
                scale_sources=list(v.meta.get("scale_sources", ())))
    if v.meta.get("complex_component"):
        item["component"] = v.meta["complex_component"]
    if ds.path:
        try:
            item["path"] = os.path.relpath(ds.path, folder) if folder else str(Path(ds.path).absolute())
        except ValueError:  # separate drives
            item["path"] = str(Path(ds.path).absolute())
        item["roles"] = source_roles(ds)
        stamp = loaders.source_version(ds.path)
        expected = v.meta.get("file_version") or v.meta.get("header_version")
        require(stamp and (not expected or expected == stamp), "原始文件已变化或丢失，请重新载入后保存工程。")
        item["stamp"] = _identity(stamp)
        item["sample_digest"] = _fingerprint(ds.path)
        require(loaders.source_version(ds.path) == stamp, "保存时原始文件已变化，请重新导入。")
    else:
        item["demo"] = v.meta.get("demo_kind", v.meta.get("demo_gain"))
        require(item["demo"] in (1, 2, DELAYED), "请先将临时数据保存为文件，再创建工程。")
    return item


def capture(d, folder):
    h = d.parentWidget()
    sheet, links = d.sheet, d.sheet.links
    if d.content() == "slice_image":
        d.levels.manual_limits()
    cells = montage.validate(h, d) if sheet.active() else []
    canvas = d.studio.canvas
    canvas.sync()
    preview = d.studio.source_index if d.dataset_scope() == "all" else None
    others = {str(k): [asdict(m) for m in canvas.source_marks(k)]
              for k in d.studio.slots if k != preview and canvas.source_marks(k)} if preview is not None else {}
    single = sheet.single if not cells and d.content() == "slice_image" and d.dataset_scope() == "active" else None
    extended = single or (cells and (sheet.mode != "shot" or sheet.calculated() or sheet.screen_limits))
    return dict(format="SeisView", version=2 if extended else 1, active=h.active, display=display_state(h),
                direction=sheet.mode, subtract=[sheet.operands(i)[1] for i in range(len(cells))],
                screen_limits=sheet.screen_limits if cells or single else None, single=single,
                sources=[reference(ds, folder) for ds in h.datasets],
                content=d.content(), output=d.fmt(), scope=d.dataset_scope(),
                settings={k: value(w) for k, (_, w) in fields(d).items()},
                auto=[d.auto_frame.isChecked(), d.auto_font.isChecked(), d.studio.auto_line],
                layout=sheet.shapes.checkedId() if cells else 0,
                residual=sheet.residual(), enhance=sheet.enhanced(),
                axes=sheet.share_axes.isChecked(), cells=cells,
                shots=links.shots, ranges=links.ranges, clim=links.clim,
                windows=links.windows[:len(cells)], limits=links.limits[:len(cells)],
                preview=preview, other_marks=others, marks=[asdict(m) for m in canvas.marks])


def save(d, path):
    data = json.dumps(dict(capture(d, path.parent), app_version=__version__), ensure_ascii=False, allow_nan=False,
                      indent=2).encode("utf-8")
    require(len(data) <= MAX_BYTES, "工程过大，请减少标注后重试。")
    out = QtCore.QSaveFile(str(path))
    if not out.open(QtCore.QIODevice.WriteOnly) or out.write(data) != len(data) or not out.commit():
        raise OSError(out.errorString())


def directory(host, *, create=False):
    last = host._settings.value("projects/directory", "", type=str)
    if last and Path(last).is_dir():
        return Path(last)
    documents = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DocumentsLocation)
    base = Path(documents) if documents else Path.home()
    folder = base / "SeisView" / "绘图工程"
    if create:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return Path.home()
    return folder if folder.is_dir() else base


def recent(host):
    return host._settings.value("projects/recent", [], type=list) or []


def remember(host, path):
    path = path.absolute()
    settings = host._settings
    settings.sync()
    history = [p for p in recent(host) if Path(p) != path]
    settings.setValue("projects/directory", str(path.parent))
    settings.setValue("projects/recent", [str(path)] + history[:5])
    settings.sync()


def browse(host):
    file, _ = QtWidgets.QFileDialog.getOpenFileName(host, "打开绘图工程", str(directory(host)), FILTER)
    if file:
        host.open_path(file)


def save_dialog(d, new=False):
    if not d.is_image():
        return
    current = getattr(d, "project_path", None)
    path = current
    if new or not path:
        suggested = current or directory(d.parentWidget(), create=True) / (d._stem + ".svfig")
        name, _ = QtWidgets.QFileDialog.getSaveFileName(d, "保存绘图工程", str(suggested), FILTER)
        if not name:
            return
        path = Path(name)
        if path.suffix.lower() != ".svfig":
            path = Path(name + ".svfig")
            if path.exists():
                QtWidgets.QMessageBox.warning(d, "请另选文件名", f"{path.name} 已存在。")
                return
    try:
        save(d, path)
        remember(d.parentWidget(), path)
        d.project_path = path
        d.setWindowTitle(f"{path.name} · 绘图与导出")
        d.studio.note.setText(f"已保存工程　{path.name}　·　保留原数据文件以便再次编辑")
        d.studio.note.setToolTip(str(path))
    except Exception as exc:
        QtWidgets.QMessageBox.warning(d, "无法保存工程", str(exc))


def add_button(d, row):
    button = QtWidgets.QPushButton("保存工程")
    button.setObjectName("Ghost")
    button.setAutoDefault(False)
    button.setToolTip("保存工程  ·  Ctrl+S")
    button.clicked.connect(lambda: save_dialog(d))
    QtGui.QShortcut(QtGui.QKeySequence("Ctrl+S"), d, lambda: save_dialog(d))
    QtGui.QShortcut(QtGui.QKeySequence("Ctrl+Shift+S"), d, lambda: save_dialog(d, True))
    row.addWidget(button)
    return button


def parse(path, locate=None, changed=None):
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, "工程文件过大。")
    data = json.loads(raw)
    require(data["format"] == "SeisView" and data["version"] in (1, 2))
    sources = data["sources"]
    require(isinstance(sources, list) and 1 <= len(sources) <= MAX_DATASETS and type(data["active"]) is int
            and 0 <= data["active"] < len(sources) and isinstance(data["display"], dict))
    found = {}
    for src in sources:
        require(isinstance(src.get("alias", ""), str) and len(src.get("alias", "")) <= 48)
        require(src["mode"] in AXES and isinstance(src["key"], str) and isinstance(src["name"], str))
        require(len(src["shape"]) == len(src["scales"]) == 3 and set(src["pos"]) == set(AXES))
        for axis, n, scale in zip(AXES, src["shape"], src["scales"]):
            require(type(n) is int and n > 0 and type(src["pos"][axis]) is int
                    and 0 <= src["pos"][axis] < n and number(scale, 0, 1e12) and scale > 0)
        if "path" not in src:
            require(src["demo"] in (1, 2, DELAYED))
            continue
        roles = src["roles"]
        require(isinstance(roles, list) and "time" in roles and len(roles) == len(set(roles))
                and set(roles) <= set(AXES))
        file = Path(os.path.abspath(path.parent / src["path"]))
        require(file.suffix.lower() in loaders.SUPPORTED_SUFFIXES)
        if file not in found:
            target = file
            if str(file).startswith(("//", "\\\\")) or not file.is_file():
                if not locate:
                    raise FileNotFoundError(file)
                name = locate(file)
                if not name:
                    raise tasks.Cancelled()
                target = Path(name)
                require(target.suffix.lower() in loaders.SUPPORTED_SUFFIXES)
            stamp = loaders.source_version(target)
            require(stamp, f"无法读取 {target.name}")
            mismatch = ((src.get("stamp") and src["stamp"] != _identity(stamp)) or
                        (src.get("sample_digest") and _fingerprint(target) != src["sample_digest"]))
            if mismatch and target == file:
                if not changed:
                    raise ValueError(f"工程引用的源文件已变化：{file.name}")
                name = changed(file)
                if not name:
                    raise tasks.Cancelled()
                target = Path(name)
                require(target.suffix.lower() in loaders.SUPPORTED_SUFFIXES)
                if target != file:
                    stamp = loaders.source_version(target)
            require(stamp and stamp == loaders.source_version(target), "源文件在检查时发生变化，请重试。")
            found[file] = str(target), stamp, bool(mismatch)
        src["path"], src["stamp"], src["replaced"] = found[file]
        src.pop("sample_digest", None)
        if file.suffix.lower() == ".npy":
            src["key"] = Path(src["path"]).stem
    return data


def _read_source(src, ctx, clim):
    ctx.check()
    if "path" in src:
        version = loaders.source_version(src["path"])
        stamp = src.get("stamp")
        if ((stamp and stamp != version and stamp != _identity(version)) or
                (src.get("sample_digest") and _fingerprint(src["path"]) != src["sample_digest"])):
            raise ValueError(f"源文件已变化或被移动，请重新打开 {Path(src['path']).name}")
        if src.get("replaced"):
            loaders.clear_caches()  # A replaced file may even have the previous mtime.
        v, infos = read_checked(src["path"], src["key"], src["roles"], src["shape"],
                                src["scales"], ctx, clim=clim, component=src.get("component"),
                                sources=src.get("scale_sources", ()) if src.get("replaced") else ())
        require(v.meta.get("file_version") == version, "源文件在读取时发生变化，请重试。")
        if not src.get("replaced"):
            from . import calibration
            calibration.describe(v, saved=src.get("scale_sources"))
    else:
        from .sample import build_sample_volume, comparison_volume
        v, infos = build_sample_volume(), []
        if src["demo"] == 1:
            v.meta["demo_gain"] = 1
        else:
            v = comparison_volume(v, delayed=src["demo"] == DELAYED)
        v.dt, v.dx, v.ds = src["scales"]
        require(list(v.shape) == src["shape"], "示例数据版本已改变。")
    v.name = src["name"]
    return v, infos


def restore_group(h, data, title):
    """Share a single animated card and commit only after every source is ready."""
    from .loading import LoadCard
    sources = data["sources"]
    card = LoadCard(h, [src.get("path") or src["name"] for src in sources])
    clim = data["display"].get("clim_combo", "auto"), 1.
    ready = []
    try:
        for i, src in enumerate(sources):
            card.index = i
            ready.append(card.run(lambda ctx, item=src: _read_source(item, ctx, clim),
                                  "正在读取数据…", title=title))
        require(compare_plan([v for v, _ in ready]).ok, "工程的数据已无法对齐。")
        install(h, data, ready)
    finally:
        card.finish()


def install(h, data, ready):
    prepare_display_limits(h, data["display"])
    with h.dataset_service.grouped_install(display=data["display"]):
        for src, (v, infos) in zip(data["sources"], ready):
            path = src.get("path", "")
            if path:
                h.tools.remember_source(path, infos)
            if not h.datasets:
                h.dataset_service.install_primary(v, path, src["key"], show_3d=False)
            else:
                h._append_dataset(v, path, src["key"])
            ds = h.datasets[-1]
            ds.alias = src.get("alias", "").strip()
            ds.mode = src["mode"]
            ds.pos.update(src["pos"])
        h.active = data["active"]


def open_project(h, path):
    if h.datasets or h._restoring or h._import_busy:
        return h.new_window([str(path)])
    h._import_busy = True
    try:
        def locate(file):
            return QtWidgets.QFileDialog.getOpenFileName(
                h, f"请重新定位数据文件 · {file.name}", str(path.parent),
                "地震数据 (*.npy *.npz *.mat *.sgy *.segy *.su)")[0]

        def changed(file):
            box = QtWidgets.QMessageBox(h)
            box.setWindowTitle("核对绘图工程的数据")
            box.setTextFormat(QtCore.Qt.PlainText)
            box.setText(f"{file.name} 与保存工程时的文件不同")
            box.setInformativeText("使用新数据会重新读取振幅与文件标尺。请核对图中标注及色限。")
            box.setDetailedText(str(file))
            use = box.addButton("使用新数据", QtWidgets.QMessageBox.AcceptRole)
            relink = box.addButton("重新定位", QtWidgets.QMessageBox.ActionRole)
            cancel = box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() is use:
                return file
            if box.clickedButton() is relink:
                return locate(file)
            return None

        data = parse(path, locate, changed)
        restore_group(h, data, "正在打开绘图工程")
        h._remember_session()
        h.export_service.open_dialog(project=(path, data))
        return True
    except (tasks.Cancelled, loaders.LoadCancelled):
        h.status.setText("已取消打开工程。")
    except Exception as exc:
        h._error("无法打开绘图工程", str(exc))
    finally:
        h._import_busy = False
    return False


def restore_mark(item, count):
    for k in ("a", "b", "center"):
        require(len(item[k]) == 2 and all(number(x, 0, 1) for x in item[k]))
        item[k] = tuple(item[k])
    m = Mark(**item)
    require(m.kind in ("zoom", "arrow") and type(m.panel) is int and 0 <= m.panel < count
            and isinstance(m.color, str) and QtGui.QColor(m.color).isValid()
            and m.shape in ("rect", "circle", "ellipse") and type(m.leader) is bool
            and type(m.group) is int and 0 <= m.group and number(m.width, .3, 8)
            and number(m.head, 3, 48) and number(m.zoom, 1.1, 12), "工程标注无效。")
    return m


def apply(d, path, data):
    require(data["content"] in d.IMAGE_MODES and data["scope"] in ("active", "all"))
    d.content_ctl.set_value(data["content"])
    d._on_content()
    require(d.content() == data["content"])
    d.combo_scope.setCurrentIndex(d.combo_scope.findData(data["scope"]))
    require(isinstance(data["output"], str) and d.combo_fmt.findData(data["output"]) >= 0)
    d.combo_fmt.setCurrentIndex(d.combo_fmt.findData(data["output"]))
    sheet, studio = d.sheet, d.studio
    links = sheet.links
    for k in ("shots", "clim", "ranges", "residual", "enhance", "axes"):
        require(type(data[k]) is bool)
    layout = data["layout"]
    require(type(layout) is int and 0 <= layout <= 3)
    mode = data.get("direction", "shot")
    require(mode in AXES)
    sheet.direction.setCurrentIndex(sheet.direction.findData(mode))
    single = data.get("single")
    if single is not None:
        from .panel_links import valid_window
        from .volume import can_render_face
        k, axis, pos, window = single
        require(layout == 0 and axis == mode and type(k) is int and k in sheet.eligible)
        vol = d._entries[k]["vol"]
        require(can_render_face(vol, mode) and type(pos) is int and 0 <= pos < vol.slice_index_range(mode))
        require(window is None or valid_window(window, vol, mode))
        sheet.single = (k, mode, pos, tuple(window) if window else None)
    screen = data.get("screen_limits")
    if screen is not None:
        require(len(screen) == 2 and all(number(x, -3e38, 3e38) for x in screen)
                and screen[1] > screen[0])
        sheet.screen_limits = tuple(screen)
    sheet.shapes.button(layout).setChecked(True)
    sheet.delta.setChecked(data["residual"])
    sheet.enhance.setChecked(data["enhance"])
    sheet.share_axes.setChecked(data["axes"])
    n = len(sheet.cells()) if sheet.active() else 0
    require(len(data["cells"]) == len(data["windows"]) == len(data["limits"]) == n)
    operands = data.get("subtract", [None]*n)
    require(len(operands) == n)
    for i, (source, shot) in enumerate(data["cells"]):
        _, box, spin = sheet.fields[i]
        require(type(source) is int and source in sheet.eligible)
        other = operands[i]
        require(other is None or type(other) is int and other in sheet.eligible and other != source)
        sheet.set_operands(i, source, other)
        require(type(shot) is int and 0 <= shot <= spin.maximum())
        spin.setValue(shot)
        limits = data["limits"][i]
        if limits is not None:
            lo, hi = limits
            require(all(number(x, -3e38, 3e38) for x in limits) and 1e-37 <= hi-lo <= 3e38)
            links.limits[i] = (lo, hi)
        window = data["windows"][i]
        if window is not None:
            links.windows[i] = tuple(window)
    links.shots, links.ranges, links.clim = data["shots"], data["ranges"], data["clim"]
    sheet.sync()
    widgets, settings = fields(d), data["settings"]
    # Earlier projects had a fixed upper-right legend and always overlaid curves.
    if "overlay" not in settings:
        settings = {**{k: value(w) for k, (_, w) in line_fields(d).items()}, **settings}
    require(set(widgets) == set(settings))
    for k, (_, w) in widgets.items():
        val = settings[k]
        if isinstance(w, QtWidgets.QComboBox):
            valid = type(val) in (str, bool, int, float, type(None)) and w.findData(val) >= 0
        elif isinstance(w, QtWidgets.QCheckBox):
            valid = type(val) is bool
        elif isinstance(w, QtWidgets.QLineEdit):
            valid = isinstance(val, str) and len(val) <= w.maxLength()
        else:
            valid = number(val, w.minimum(), w.maximum())
        require(valid, f"工程参数无效或不可用 · {k}")
    frame, font, line = data["auto"]
    require(all(type(v) is bool for v in (frame, font, line)))
    d.auto_frame.setChecked(False)
    d.auto_font.setChecked(False)
    studio.auto_line = False
    apply_patch(widgets, settings)
    studio.auto_line = line
    d.auto_frame.setChecked(frame)
    d.auto_font.setChecked(font)
    if sheet.active():
        montage.validate(d.parentWidget(), d)
    preview = data.get("preview")
    if preview is not None:
        require(d.dataset_scope() == "all" and type(preview) is int and preview in studio.slots)
        studio.source.setCurrentIndex(studio.source.findData(preview))
    for key, items in data.get("other_marks", {}).items():
        k = int(key)
        require(preview is not None and k != preview and k in studio.slots)
        others = tuple(restore_mark(m, 1) for m in items)
        studio.canvas.history[studio.canvas.source_key(k)] = ([(), others], [])
    studio.sync()
    rows, cols = sheet.shape()
    marks = [restore_mark(m, rows*cols) for m in data["marks"]]
    require(not marks or studio.canvas.context is not None)
    studio.canvas.commit(marks)
    studio.schedule()
    remember(d.parentWidget(), path)
    d.path_edit.setText(str(path.with_suffix(d.SUFFIX[d.fmt()])))
    d.project_path = path
    d.setWindowTitle(f"{path.name} · 绘图与导出")
