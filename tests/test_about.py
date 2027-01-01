"""Release history, opt-in update checks and About entry points."""
import json
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

from golden_utils import ensure_app, make_window
from seisview.about import AboutDialog, HOME, LATEST, ROOT, history, stable_tag, version_number
from seisview.preferences import PreferencesDialog


class Reply(QtCore.QObject):
    finished = QtCore.Signal()

    def __init__(self, tag="v0.7.8", code=200):
        super().__init__()
        self.code = code
        self.tag = tag
        self.aborted = False

    def attribute(self, key):
        return self.code

    def error(self):
        return QtNetwork.QNetworkReply.NetworkError.NoError

    def readAll(self):
        return json.dumps(dict(tag_name=self.tag, draft=False, prerelease=False)).encode()

    def abort(self):
        self.aborted = True
        self.finished.emit()


class AboutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    def setUp(self):
        self.dialog = AboutDialog(None)
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.close)

    def test_local_history(self):
        d = self.dialog
        self.assertIsNone(d.manager)
        self.assertEqual(list(history())[:5], ["v0.10.0", "v0.9.13", "v0.8.11", "v0.7.8", "v0.6.10"])
        for feature in ("共用道号", "扩展文本头", "单速度试算", "鼠标位置联动"):
            self.assertIn(feature, d.details.toPlainText())
        for i, (previous, feature) in enumerate((
            ("v0.9.13", "频谱对比"), ("v0.8.11", "质量分析"), ("v0.7.8", "四图对比"),
            ("v0.6.10", "f-k"), ("v0.5.0", "Ctrl+N"),
        )):
            d.versions.setCurrentIndex(i)
            self.assertIn(previous, d.previous.text())
            self.assertIn(feature, d.details.toPlainText())
        self.assertIsNone(d.manager)
        self.assertIn("MIT License", (ROOT / "LICENSE").read_text(encoding="utf8"))

    def test_stable_only(self):
        self.assertGreater(version_number("v0.8.0"), version_number("0.8.0.dev1"))
        self.assertGreater(version_number("v0.7.10"), version_number("v0.7.8"))
        for tag, draft, pre in [("v0.8.0rc1", False, False), ("v1.0.0", True, False),
                                ("v0.8.0", False, True), ("bad", False, False)]:
            with self.assertRaises(ValueError):
                stable_tag(json.dumps(dict(tag_name=tag, draft=draft, prerelease=pre)))

    def test_check_and_download(self):
        d = self.dialog
        for tag, code, text in [("v1.0.0", 429, "限制"), ("v2.0.0", 503, "网络"),
                                ("invalid", 200, "无法识别"), ("v0.5.0", 200, "高于"),
                                ("v0.7.8", 200, "最新"), ("v99.0.0", 200, "发现")]:
            reply = Reply(tag, code)
            with patch.object(QtNetwork.QNetworkAccessManager, "get", return_value=reply) as get:
                d.check.click()
                d.check_update()
                get.assert_called_once()
                self.assertEqual(get.call_args.args[0].url().toString(), LATEST)
                self.assertFalse(d.check.isEnabled())
                with patch("seisview.about.__version__", "0.7.8"):
                    reply.finished.emit()
                self.assertIn(text, d.status.text())
                self.assertFalse(d.timeout.isActive())
        self.assertFalse(d.download.isHidden())
        with patch.object(QtGui.QDesktopServices, "openUrl", return_value=True) as visit:
            d.download.click()
            visit.assert_called_once_with(QtCore.QUrl(HOME + "/releases/latest"))

    def test_cancel_and_timeout(self):
        d = self.dialog
        for finish in (d._timeout, d.reject):
            reply = Reply()
            with patch.object(QtNetwork.QNetworkAccessManager, "get", return_value=reply):
                d.check.click()
                finish()
                self.assertTrue(reply.aborted)
                self.assertIsNone(d.reply)
                self.assertFalse(d.timeout.isActive())
                if finish == d._timeout:
                    self.assertIn("超时", d.status.text())
                    self.assertTrue(d.check.isEnabled())

    def test_both_entry_points(self):
        w = make_window()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        with patch.object(AboutDialog, "exec", return_value=0) as opened:
            w.version_label.click()
            prefs = PreferencesDialog(w.GROUP_ORDER, w.GROUP_TITLES, w._rail_keys, parent=w)
            next(b for b in prefs.findChildren(QtWidgets.QPushButton) if b.text() == "关于 SeisView").click()
            self.assertEqual(opened.call_count, 2)
            prefs.reject()
