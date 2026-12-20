"""Optional, user-initiated style suggestions through a Chat Completions endpoint."""
from __future__ import annotations

import json
import math

from PySide6 import QtCore, QtNetwork, QtWidgets

AI_LABEL = "AI 微调（测试版）"


def endpoint(text):
    url = QtCore.QUrl(text.strip(), QtCore.QUrl.ParsingMode.StrictMode)
    local = url.host() in ("127.0.0.1", "::1", "localhost")
    if (not url.isValid() or not url.host() or url.userInfo() or url.hasQuery()
            or url.hasFragment() or (url.scheme() != "https" and not (local and url.scheme() == "http"))):
        raise ValueError("请填写完整的 HTTPS 接口地址，本机服务可用 HTTP。不要在地址中填写密钥。")
    return url


def controls(d):
    fields = {
        "width_mm": ("宽度", d.spin_w_mm), "height_mm": ("高度", d.spin_h_mm),
        "dpi": ("分辨率", d.spin_dpi), "font_pt": ("字号", d.spin_font_pt),
        "line_width_pt": ("线宽", d.spin_line_pt), "font_family": ("字体", d.combo_font),
        "language": ("图注语言", d.combo_lang), "transparent": ("透明背景", d.chk_transparent),
        "ticks_inside": ("向内刻度", d.combo_ticks),
        "x_tick_major": ("横轴间隔", d.spin_xtick), "y_tick_major": ("纵轴间隔", d.spin_ytick),
        "x_numbers_side": ("横轴数字", d.combo_xnums), "y_numbers_side": ("纵轴数字", d.combo_ynums),
        "xlabel_side": ("横轴标题位置", d.combo_xlabel_side),
        "ylabel_side": ("纵轴标题位置", d.combo_ylabel_side),
        "title": ("标题", d.title_edit), "xlabel": ("横轴标题", d.edit_xlabel),
        "ylabel": ("纵轴标题", d.edit_ylabel),
    }
    if d.content() == "slice_image":
        fields.update(cmap=("色带", d.combo_cmap), colorbar=("色标", d.chk_colorbar),
                      colorbar_pos=("色标位置", d.combo_cbar_pos),
                      colorbar_label=("色标文字", d.chk_cbar_label))
    else:
        if not d.sheet.active():
            fields["legend"] = ("图例", d.chk_legend)
        for k, (_, color, dash, _) in enumerate(d.line_style_editor._rows[:d.entry_count()], 1):
            fields[f"color_{k}"] = (f"数据 {k} 颜色", color)
            fields[f"dash_{k}"] = (f"数据 {k} 线型", dash)
    return fields


def value(widget):
    if isinstance(widget, QtWidgets.QComboBox):
        return widget.currentData()
    if isinstance(widget, QtWidgets.QCheckBox):
        return widget.isChecked()
    if isinstance(widget, QtWidgets.QLineEdit):
        return widget.text()
    return widget.value()


def options(widget):
    if isinstance(widget, QtWidgets.QComboBox):
        return [widget.itemData(i) for i in range(widget.count())]
    if isinstance(widget, QtWidgets.QCheckBox):
        return [True, False]
    if isinstance(widget, QtWidgets.QLineEdit):
        return "plain text, up to 100 characters, only if explicitly requested"
    return {"min": widget.minimum(), "max": widget.maximum(), "decimals": widget.decimals() if isinstance(widget, QtWidgets.QDoubleSpinBox) else 0}


def payload(d, model, instruction):
    fields = controls(d)
    context = {
        "request": instruction, "figure": d.content(),
        "layout": d.sheet.shape() if d.sheet.active() else (1, 1),
        "current": {k: value(w) for k, (_, w) in fields.items()
                    if not isinstance(w, QtWidgets.QLineEdit)},
        "allowed": {k: options(w) for k, (_, w) in fields.items()},
    }
    system = ("Suggest an incremental scientific figure style adjustment. Return only a flat "
              "JSON object containing changed keys and their new values, restricted to allowed. "
              "Keep other settings unchanged. No code, markdown, explanation or extra keys. "
              "Use 0 for automatic tick spacing. Never invent captions or scientific claims. "
              "If no change is possible, return {}.")
    return {"model": model, "messages": [{"role": "system", "content": system},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)}]}


def parse_response(data, fields):
    try:
        content = json.loads(data)["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[1].removesuffix("```")
        patch = json.loads(content)
    except (IndexError, AttributeError, KeyError, ValueError, TypeError) as exc:
        raise ValueError("返回格式不正确。请选择支持 Chat Completions 和 JSON 输出的模型。") from exc
    if not isinstance(patch, dict) or patch.keys() - fields.keys():
        raise ValueError("建议中有不支持的设置，当前图像未改动。")
    changes = {}
    for k, new in patch.items():
        label, w = fields[k]
        spec = options(w)
        if isinstance(spec, list):
            valid = any(type(item) is type(new) and item == new for item in spec)
        elif isinstance(spec, str):
            valid = (isinstance(new, str) and len(new) <= 100 and
                     all(ch.isprintable() and ch not in "<>" for ch in new))
        else:
            valid = (type(new) in (int, float) and spec["min"] <= new <= spec["max"]
                     and math.isfinite(new) and new == round(new, spec["decimals"]))
            if valid and not spec["decimals"]:
                new = int(new)
        if not valid:
            raise ValueError(f"「{label}」的建议超出了可用范围，当前图像未改动。")
        if new != value(w):
            changes[k] = new
    return changes


def apply_patch(fields, patch):
    for k, (_, w) in fields.items():
        if k not in patch:
            continue
        new = patch[k]
        if isinstance(w, QtWidgets.QComboBox):
            w.setCurrentIndex(w.findData(new))
        elif isinstance(w, QtWidgets.QCheckBox):
            w.setChecked(new)
        elif isinstance(w, QtWidgets.QLineEdit):
            w.setText(new)
        else:
            w.setValue(new)


def display(w, val):
    if isinstance(w, QtWidgets.QComboBox):
        return w.itemText(w.findData(val))
    if isinstance(val, bool):
        return "开启" if val else "关闭"
    return str(val) or "留空"


class AssistantDialog(QtWidgets.QDialog):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.editor = dialog
        self.setWindowTitle(AI_LABEL)
        self.setMinimumWidth(530)
        self.manager = QtNetwork.QNetworkAccessManager(self)
        self.reply = None
        self.pending = {}
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        head = QtWidgets.QLabel("想怎样调整这张图？")
        head.setObjectName("Title")
        layout.addWidget(head)
        self.request = QtWidgets.QPlainTextEdit()
        self.request.setPlaceholderText("例如：保留图幅，用英文标注，色标移到底部，线宽改为 0.8 pt。")
        self.request.setFixedHeight(82)
        layout.addWidget(self.request)
        group = QtWidgets.QGroupBox("Chat Completions 兼容接口")
        form = QtWidgets.QFormLayout(group)
        self.url = QtWidgets.QLineEdit()
        self.url.setPlaceholderText("https://…/v1/chat/completions")
        self.model = QtWidgets.QLineEdit()
        self.model.setPlaceholderText("服务商提供的模型名称")
        self.key = QtWidgets.QLineEdit()
        self.key.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("只在本次导出窗口内使用，本机服务可留空")
        for label, widget in (("完整地址", self.url), ("模型", self.model), ("API 密钥", self.key)):
            form.addRow(label, widget)
        self.url.textChanged.connect(self.key.clear)
        settings = getattr(dialog.parent(), "_settings", None)
        if settings is not None:
            self.url.setText(settings.value("figure/endpoint", "", type=str))
            self.model.setText(settings.value("figure/model", "", type=str))
        self.edit_server = QtWidgets.QPushButton("修改连接")
        self.edit_server.setObjectName("Link")
        self.edit_server.setCheckable(True)
        self.edit_server.toggled.connect(group.setVisible)
        layout.addWidget(self.edit_server, 0, QtCore.Qt.AlignLeft)
        layout.addWidget(group)
        if self.url.text() and self.model.text():
            form.labelForField(self.key).hide()
            form.removeWidget(self.key)
            layout.addWidget(self.key)
            self.key.setAccessibleName("API 密钥")
            self.key.setPlaceholderText("API 密钥（仅本次使用，本机服务可留空）")
            self.update_server()
            group.hide()
            for field in (self.url, self.model):
                field.textChanged.connect(self.update_server)
        else:
            self.edit_server.hide()
        hint = QtWidgets.QLabel("点击「获取建议」后向指定服务发送你的描述和绘图参数。不会自动发送地震数据、图片、路径或现有标题。调用可能产生费用。")
        hint.setWordWrap(True)
        hint.setObjectName("Hint")
        layout.addWidget(hint)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.report = QtWidgets.QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setFixedHeight(110)
        layout.addWidget(self.report)
        row = QtWidgets.QHBoxLayout()
        cancel = QtWidgets.QPushButton("关闭")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        row.addStretch()
        self.send = QtWidgets.QPushButton("获取建议")
        self.send.clicked.connect(self.submit)
        self.apply = QtWidgets.QPushButton("应用调整")
        self.apply.setObjectName("Primary")
        self.apply.clicked.connect(self.commit)
        row.addWidget(self.send)
        row.addWidget(self.apply)
        layout.addLayout(row)
        self.config = group
        for widget in (self.url, self.model, self.key, self.request):
            widget.textChanged.connect(self.invalidate)
        self.invalidate()

    def update_server(self):
        url = QtCore.QUrl(self.url.text())
        host = url.authority() if url.isValid() and not url.userInfo() else ""
        model = self.model.text().strip() or "模型"
        self.edit_server.setText(f"{host or '接口地址'}  ·  {model[:30]}  ·  修改连接")
        self.edit_server.setToolTip(self.url.text())

    def invalidate(self):
        self.pending = {}
        self.apply.setEnabled(False)
        self.report.hide()
        self.status.clear()

    def start(self):
        self.invalidate()
        self.fields = controls(self.editor)
        self.adjustSize()
        self.exec()

    def submit(self):
        self.invalidate()
        try:
            url = endpoint(self.url.text())
            model = self.model.text().strip()
            key = self.key.text().strip()
            instruction = self.request.toPlainText().strip()
            if not model or not instruction or len(instruction) > 3000:
                raise ValueError("请填写模型和调整描述，描述不超过 3000 字。")
            if key and (not key.isascii() or not key.isprintable()):
                raise ValueError("请检查密钥中是否包含无效字符。")
            req = QtNetwork.QNetworkRequest(url)
            req.setTransferTimeout(30000)
            req.setAttribute(QtNetwork.QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QtNetwork.QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
            req.setRawHeader(b"Content-Type", b"application/json")
            if key:
                req.setRawHeader(b"Authorization", b"Bearer " + key.encode("ascii"))
            body = json.dumps(payload(self.editor, model, instruction)).encode()
            reply = self.manager.post(req, body)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.reply = reply
        self.set_busy(True)
        self.status.setText("正在获取调整建议…")
        reply.readyRead.connect(lambda: reply.abort() if reply.bytesAvailable() > 131072 else None)
        reply.finished.connect(lambda: self.finished_request(reply))

    def set_busy(self, busy):
        for widget in (self.config, self.request, self.send, self.key, self.edit_server):
            widget.setEnabled(not busy)

    def finished_request(self, reply):
        reply.deleteLater()
        if self.reply is not reply:
            return
        self.reply = None
        self.set_busy(False)
        code = reply.attribute(QtNetwork.QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError or code != 200:
            self.status.setText(f"请求失败（{code or '连接中断'}），请检查服务地址、模型和密钥。")
            return
        try:
            self.pending = parse_response(bytes(reply.readAll()), self.fields)
        except (ValueError, RecursionError) as exc:
            self.status.setText(str(exc))
            return
        if not self.pending:
            self.status.setText("没有可应用的改动，试试更具体的描述。")
            return
        lines = []
        for k, new in self.pending.items():
            label, widget = self.fields[k]
            lines.append(f"{label}    {display(widget, value(widget))}  →  {display(widget, new)}")
        self.status.setText("请核对以下改动，应用后可撤回。")
        self.report.setPlainText("\n".join(lines))
        self.report.show()
        self.apply.setEnabled(True)
        self.adjustSize()

    def commit(self):
        if self.pending:
            self.editor.studio.commit_suggestion(self.fields, self.pending)
            self.accept()

    def done(self, result):
        if self.reply is not None:
            reply, self.reply = self.reply, None
            reply.abort()
            self.set_busy(False)
        super().done(result)
