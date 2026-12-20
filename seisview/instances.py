"""Local window discovery, file routing and independent process startup."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import sys
import uuid

from PySide6 import QtCore, QtNetwork, QtWidgets

from . import APP_NAME

log = logging.getLogger("seisview.windows")
MAX_REQUEST = 512 * 1024


def settings():
    ini = os.environ.get("SEISVIEW_SETTINGS")
    return (QtCore.QSettings(ini, QtCore.QSettings.IniFormat) if ini
            else QtCore.QSettings(APP_NAME, APP_NAME))


def _folder():
    profile = os.environ.get("SEISVIEW_SETTINGS")
    if profile:
        root = Path(profile).resolve()
        return root.parent / ("." + root.name + ".windows")
    base = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppLocalDataLocation)
    return Path(base) / "windows"


@contextmanager
def locked(directory, name):
    """Serialize short profile updates. Never hold a lock while showing a dialog."""
    directory.mkdir(parents=True, exist_ok=True)
    lock = QtCore.QLockFile(str(directory / name))
    lock.setStaleLockTime(0)
    if not lock.tryLock(2500):
        raise OSError(f"无法锁定 {name}")
    try:
        yield
    finally:
        lock.unlock()


def file_id(path):
    key = os.path.normcase(os.path.abspath(path))
    return hashlib.sha256(os.fsencode(key)).hexdigest()


def new_window(paths=(), selections=None):
    """Run a fresh process even if launched from a PyInstaller child."""
    launch = QtCore.QProcess()
    launch.setProgram(sys.executable)
    args = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve().parents[1] / "main.py")]
    args.append("--new-window")
    args.extend(os.path.abspath(p) for p in paths)
    launch.setArguments(args)
    env = QtCore.QProcessEnvironment.systemEnvironment()
    env.insert("PYINSTALLER_RESET_ENVIRONMENT", "1")
    if selections:
        env.insert("SEISVIEW_SELECTIONS", json.dumps(selections, ensure_ascii=False))
    launch.setProcessEnvironment(env)
    # PySide exposes the instance overload as bool on 6.6, or (ok, pid).
    result = launch.startDetached()
    return result[0] if isinstance(result, tuple) else result


def _activate(w):
    if w.isMinimized():
        w.setWindowState(w.windowState() & ~QtCore.Qt.WindowMinimized)
    target = QtWidgets.QApplication.activeModalWidget() or w
    target.raise_()
    target.activateWindow()


class WindowRouter(QtCore.QObject):
    """Each live process owns its endpoint. Closing the first needs no handover."""

    def __init__(self, folder=None):
        super().__init__()
        self.folder = Path(folder) if folder else _folder()
        self.token = uuid.uuid4().hex
        self.record = self.folder / (self.token + ".json")
        self.server = QtNetwork.QLocalServer(self)
        self.server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._receive)
        self.lease = None
        self.secondary = False
        self.window = None
        self.pending = deque()
        self.timer = QtCore.QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._dispatch)
        self.paths = []
        self.ready = False

    def _live(self):
        records = []
        for path in self.folder.glob("*.json"):
            if len(path.stem) != 32 or not all(c in "0123456789abcdef" for c in path.stem):
                continue
            lease = QtCore.QLockFile(str(path.with_suffix(".lock")))
            lease.setStaleLockTime(0)
            if lease.tryLock(0):
                # The owner crashed before it could remove its registration.
                path.unlink(missing_ok=True)
                lease.unlock()
                continue
            try:
                meta = json.loads(path.read_text("utf8"))
                if not (isinstance(meta, dict) and isinstance(meta.get("files"), list)
                        and isinstance(meta.get("pid"), int) and 0 < meta["pid"] < 2**32 - 1):
                    continue
                records.append((path.stat().st_mtime_ns, path.stem, meta))
            except (ValueError, OSError):
                continue
        return sorted(records, reverse=True)

    def start(self, paths, *, explicit=False, always_new=False):
        """Return False if the existing window accepted the request."""
        with locked(self.folder, "startup.lock"):
            live = self._live()
            self.secondary = explicit or bool(live)
            key = file_id(paths[0]) if len(paths) == 1 else None
            owner = next((r for r in live if key and key in r[2]["files"]), None)
            if live and not explicit and (owner or not always_new):
                if self._send(owner or live[0], paths):
                    return False
                raise OSError("已有窗口暂时无法响应，请稍后重试。")
            self.lease = QtCore.QLockFile(str(self.record.with_suffix(".lock")))
            self.lease.setStaleLockTime(0)
            if not self.lease.tryLock(0) or not self.server.listen("SeisView-" + self.token):
                reason = self.server.errorString()
                self.close()
                raise OSError(reason)
            self.publish(paths)
        return True

    def publish(self, paths):
        self.paths = [file_id(p) for p in paths if p]
        if self.lease is None:
            return
        record = QtCore.QSaveFile(str(self.record))
        data = json.dumps(dict(pid=os.getpid(), files=self.paths)).encode()
        if (not record.open(QtCore.QIODevice.WriteOnly) or
                record.write(data) != len(data) or not record.commit()):
            if not self.record.exists():
                raise OSError(record.errorString())
            log.warning("无法更新窗口记录：%s", record.errorString())

    @staticmethod
    def _send(target, paths):
        _, token, info = target
        sock = QtNetwork.QLocalSocket()
        sock.connectToServer("SeisView-" + token)
        if not sock.waitForConnected(900):
            return False
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(info["pid"])
        payload = json.dumps(paths, ensure_ascii=False).encode("utf8") + b"\n"
        if len(payload) > MAX_REQUEST or sock.write(payload) != len(payload):
            return False
        # On Windows a named pipe can finish the write before Qt posts its
        # bytesWritten notification. Wait for the peer, not that notification.
        loop = QtCore.QEventLoop()
        sock.readyRead.connect(loop.quit)
        sock.disconnected.connect(loop.quit)
        QtCore.QTimer.singleShot(2200, loop, loop.quit)
        if not sock.bytesAvailable():
            loop.exec()
        accepted = bytes(sock.readAll()).startswith(b"ok")
        sock.disconnectFromServer()
        return accepted

    def _receive(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            sock.setReadBufferSize(MAX_REQUEST + 1)
            sock.readyRead.connect(lambda s=sock: self._request(s))
            sock.disconnected.connect(sock.deleteLater)
            QtCore.QTimer.singleShot(4000, sock, sock.abort)
            self._request(sock)

    def _request(self, sock):
        if sock.bytesAvailable() > MAX_REQUEST:
            sock.abort()
            return
        if not sock.canReadLine():
            return
        try:
            paths = json.loads(bytes(sock.readLine()))
            if not isinstance(paths, list) or not all(
                    isinstance(p, str) and os.path.isabs(p) and "\x00" not in p for p in paths):
                raise ValueError
        except (TypeError, ValueError):
            sock.abort()
            return
        log.info("接收启动请求，文件数 %d", len(paths))
        self.pending.append(paths)
        sock.write(b"ok\n")
        sock.disconnectFromServer()
        if self.window and self.window.isVisible() and (
                not self.ready or self.window._import_busy or self.window._restoring
                or QtWidgets.QApplication.activeModalWidget()):
            _activate(self.window)
        if self.ready:
            self.timer.start(0)

    def attach(self, w):
        self.window = w
        w.router = self
        w.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.window and event.type() == QtCore.QEvent.WindowActivate:
            if self.record.exists():
                try:
                    os.utime(self.record)
                except OSError:
                    pass
            QtCore.QTimer.singleShot(0, self.window.refresh_shared_preferences)
        return False

    def resume(self):
        self.ready = True
        if self.pending:
            self.timer.start(0)

    def _dispatch(self):
        if not self.pending or not self.ready:
            return
        w = self.window
        if not w.isVisible():
            return
        if w._restoring or w._import_busy or QtWidgets.QApplication.activeModalWidget():
            # A plain launch just raises the current dialog. Only files must wait.
            while self.pending and not self.pending[0]:
                self.pending.popleft()
            if self.pending:
                self.timer.start(180)
            return
        self.ready = False
        try:
            paths = self.pending.popleft()
            _activate(w)
            log.info("激活窗口 pid=%d，文件数 %d", os.getpid(), len(paths))
            if paths:
                w.open_external(paths)
        finally:
            self.resume()

    def close(self):
        self.ready = False
        self.timer.stop()
        if self.lease is not None:
            try:
                self.record.unlink(missing_ok=True)
            except OSError:
                log.warning("无法删除窗口记录")
            self.lease.unlock()
            self.lease = None
        self.server.close()
