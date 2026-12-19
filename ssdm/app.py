from __future__ import annotations

import json
import sys
import urllib.request

from PySide6.QtWidgets import QApplication

from .manager import DownloadManager
from .server import ApiServer
from .settings import Settings
from .ui.main_window import MainWindow
from .ui.theme import QSS, make_app_icon
from .utils import APP_NAME


def _ping_existing(port: int) -> bool:
    """Another copy is already running: ask it to show its window."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/show", data=b"{}",
                                     headers={"X-SSDM": "1", "Content-Type": "application/json"}, method="POST")
        return urllib.request.urlopen(req, timeout=3).status == 200
    except Exception:
        return False


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SuperSpeedDM.App")
        except Exception:
            pass
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(QSS)
    app.setWindowIcon(make_app_icon())

    settings = Settings()
    holder = {}
    server = ApiServer(
        int(settings["api_port"]),
        lambda p: holder["win"].add_requested.emit(p) if "win" in holder else None,
        lambda: holder["win"].show_requested.emit() if "win" in holder else None,
    )
    if not server.start():
        if _ping_existing(int(settings["api_port"])):
            return 0  # existing instance was brought to front

    import threading

    from .video import ensure_ffmpeg, ensure_js_runtime

    threading.Thread(target=lambda: (ensure_js_runtime(), ensure_ffmpeg()), daemon=True).start()
    manager = DownloadManager(settings)
    win = MainWindow(settings, manager, start_hidden="--minimized" in argv)
    holder["win"] = win
    code = app.exec()
    server.stop()
    return code
