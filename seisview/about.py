"""Offline release history and an opt-in GitHub update check."""
from html import escape
import json
from pathlib import Path
import re

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

from . import APP_NAME, __version__, style
from .widgets import WheelSafeComboBox

ROOT = Path(__file__).resolve().parents[1]
REPO = "OoBlackFishoO/SeisView"
HOME = f"https://github.com/{REPO}"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"


def history():
    """Read the same release sections published in the repository."""
    try:
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return {}
    parts = re.split(r"^## (v\d+\.\d+\.\d+)[ \t]*$", text, flags=re.MULTILINE)
    return {tag: body.strip() for tag, body in zip(parts[1::2], parts[2::2])}


def stable_tag(payload):
    data = json.loads(payload)
    if isinstance(data, dict) and data.get("draft") is False and data.get("prerelease") is False:
        tag = data.get("tag_name")
        if isinstance(tag, str) and re.fullmatch(r"v[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", tag):
            return tag
    raise ValueError("Invalid release metadata")


def version_number(tag):
    base, _, preview = tag.removeprefix("v").partition(".dev")
    return (*map(int, base.split(".")), not preview, int(preview or 0))


def action(text, callback, name="Link"):
    button = QtWidgets.QPushButton(text)
    button.setObjectName(name)
    button.setAutoDefault(False)
    button.setCursor(QtCore.Qt.PointingHandCursor)
    button.clicked.connect(callback)
    return button


class AboutDialog(QtWidgets.QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("关于 SeisView")
        self.resize(650, 510)
        self.notes = history()
        self.manager = self.reply = None
        self.timeout = QtCore.QTimer(self, singleShot=True, interval=10000)
        self.timeout.timeout.connect(self._timeout)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 14)
        root.setSpacing(14)
        header = QtWidgets.QHBoxLayout()
        header.setSpacing(12)
        icon = QtWidgets.QLabel()
        icon.setPixmap(self.windowIcon().pixmap(52, 52))
        header.addWidget(icon)
        name = QtWidgets.QVBoxLayout()
        brand = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel(APP_NAME)
        title.setObjectName("Welcome")
        brand.addWidget(title)
        version = QtWidgets.QLabel("v" + __version__)
        version.setObjectName("Version")
        version.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        brand.addWidget(version, alignment=QtCore.Qt.AlignVCenter)
        brand.addStretch()
        name.addLayout(brand)
        self.status = QtWidgets.QLabel("地震数据浏览、分析与科研绘图")
        self.status.setObjectName("Hint")
        name.addWidget(self.status)
        header.addLayout(name, 1)
        self.check = action("检查更新", self.check_update, "Primary")
        self.check.setToolTip("仅在点击时访问 GitHub，检查最新正式版")
        self.download = action("前往下载", lambda: self.open_url(HOME + "/releases/latest"), "Primary")
        self.download.hide()
        header.addWidget(self.check)
        header.addWidget(self.download)
        root.addLayout(header)

        panel = QtWidgets.QFrame()
        panel.setObjectName("Panel")
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 10)
        line = QtWidgets.QHBoxLayout()
        heading = QtWidgets.QLabel("更新日志")
        heading.setObjectName("Title")
        line.addWidget(heading)
        self.previous = QtWidgets.QLabel()
        self.previous.setObjectName("Hint")
        line.addStretch()
        self.versions = WheelSafeComboBox()
        self.versions.setAccessibleName("查看正式版本更新")
        self.versions.addItems(list(self.notes))
        self.versions.setMinimumWidth(105)
        self.versions.setVisible(bool(self.notes))
        line.addWidget(self.versions)
        line.addSpacing(4)
        line.addWidget(self.previous)
        layout.addLayout(line)
        self.details = QtWidgets.QTextBrowser()
        self.details.setStyleSheet("QTextBrowser { background: transparent; border: none; }")
        self.details.setOpenExternalLinks(False)
        layout.addWidget(self.details)
        root.addWidget(panel, 1)
        self.versions.currentIndexChanged.connect(self._show_notes)
        self._show_notes(self.versions.currentIndex())
        footer = QtWidgets.QHBoxLayout()
        footer.addWidget(action("GitHub 主页 ↗", lambda: self.open_url(HOME)))
        footer.addWidget(action("反馈问题 ↗", lambda: self.open_url(HOME + "/issues/new")))
        footer.addWidget(action("MIT 许可", self.show_license))
        footer.addStretch()
        footer.addWidget(action("关闭", self.accept, "Ghost"))
        root.addLayout(footer)

    def _show_notes(self, index):
        if index < 0:
            self.details.setPlainText("未找到本地更新日志，可在 GitHub 主页查看。")
            return
        previous = self.versions.itemText(index + 1)
        self.previous.setText(f"相比 {previous}" if previous else "首个版本")
        rows = []
        for line in self.notes[self.versions.itemText(index)].splitlines():
            if line.startswith("- "):
                text = re.sub(r"\*\*(.*?)\*\*", rf'<b style="color:{style.ACCENT}">\1</b>　',
                              escape(line[2:]), count=1)
                rows.append(f'<p style="line-height:135%; margin: 4px 0 10px">{text}</p>')
        self.details.setHtml("".join(rows))
        self.details.verticalScrollBar().setValue(0)

    def open_url(self, url):
        if not QtGui.QDesktopServices.openUrl(QtCore.QUrl(url)):
            self.status.setText("无法打开浏览器，请检查系统默认浏览器。")

    def show_license(self):
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("SeisView · MIT 许可")
        dialog.resize(590, 430)
        layout = QtWidgets.QVBoxLayout(dialog)
        text = QtWidgets.QTextBrowser()
        try:
            text.setPlainText((ROOT / "LICENSE").read_text(encoding="utf-8"))
        except OSError:
            text.setPlainText("未找到本地许可文件，请在 GitHub 主页查看 LICENSE。")
        layout.addWidget(text)
        layout.addWidget(action("关闭", dialog.accept, "Ghost"), alignment=QtCore.Qt.AlignRight)
        dialog.exec()
        dialog.deleteLater()

    def check_update(self):
        if self.reply is not None:
            return
        if self.manager is None:
            self.manager = QtNetwork.QNetworkAccessManager(self)
        req = QtNetwork.QNetworkRequest(QtCore.QUrl(LATEST))
        req.setRawHeader(b"User-Agent", b"SeisView")
        req.setRawHeader(b"Accept", b"application/vnd.github+json")
        req.setAttribute(req.Attribute.RedirectPolicyAttribute, req.RedirectPolicy.ManualRedirectPolicy)
        self.check.setEnabled(False)
        self.status.setText("正在查询 GitHub 正式版…")
        self.reply = self.manager.get(req)
        self.reply.finished.connect(self._received)
        self.timeout.start()

    def _received(self):
        reply, self.reply = self.reply, None
        self.timeout.stop()
        self.check.setEnabled(True)
        reply.deleteLater()
        code = reply.attribute(QtNetwork.QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if code in (403, 429):
            self.status.setText("GitHub 暂时限制访问，请稍后重试。")
            return
        if code != 200 or reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
            self.status.setText("暂时无法检查更新，请检查网络或稍后重试。")
            return
        try:
            tag = stable_tag(bytes(reply.readAll()))
        except ValueError:
            self.status.setText("无法识别版本信息，请在 GitHub 主页查看。")
            return
        if version_number(tag) > version_number(__version__):
            self.status.setText(f"发现新版本 {tag}")
            self.check.hide()
            self.download.show()
        elif tag == "v" + __version__:
            self.status.setText("已是最新正式版")
        else:
            self.status.setText(f"当前版本高于 GitHub 正式版 {tag}")

    def _cancel(self):
        self.timeout.stop()
        if self.reply is not None:
            reply, self.reply = self.reply, None
            reply.finished.disconnect(self._received)
            reply.abort()
            reply.deleteLater()

    def _timeout(self):
        self._cancel()
        self.status.setText("检查超时，请稍后重试。")
        self.check.setEnabled(True)

    def done(self, result):
        self._cancel()
        super().done(result)


def show_about(parent):
    dialog = AboutDialog(parent)
    dialog.exec()
    dialog.deleteLater()
