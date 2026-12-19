from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QThread, QTime, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QTabWidget,
                               QTimeEdit, QVBoxLayout, QWidget, QMessageBox)

from ..detect import analyze
from ..utils import API_PORT, human_size, is_video_page_host, parse_url_lines, resource_path


class AnalyzeThread(QThread):
    result = Signal(dict, str)

    def __init__(self, url, settings, headers, cookie, hint, parent=None):
        super().__init__(parent)
        self.url, self.settings, self.headers, self.cookie, self.hint = url, settings, headers, cookie, hint

    def run(self):
        try:
            self.result.emit(analyze(self.url, self.settings, self.headers, self.cookie, self.hint), "")
        except Exception as e:  # readable message for the user
            self.result.emit({}, str(e))


class AddDialog(QDialog):
    def __init__(self, settings, parent=None, payload: dict | None = None):
        super().__init__(parent)
        self.settings = settings
        self.payload = payload or {}
        self.analysis: dict = {}
        self.start_now = True
        self._thread = None
        self.setWindowTitle("Add download")
        self.setMinimumWidth(620)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        t = QLabel("Paste link(s) - file, video page or stream (.m3u8 / .mpd)")
        t.setObjectName("title")
        lay.addWidget(t)
        self.urls = QPlainTextEdit()
        self.urls.setPlaceholderText("https://...\nTip: one link per line. Ranges work too: https://site.com/img[001-050].jpg")
        self.urls.setFixedHeight(84)
        lay.addWidget(self.urls)

        row = QHBoxLayout()
        self.btn_check = QPushButton("Check link")
        self.status = QLabel("")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        row.addWidget(self.btn_check)
        row.addWidget(self.status, 1)
        lay.addLayout(row)

        mode = QHBoxLayout()
        self.r_file = QRadioButton("File")
        self.r_video = QRadioButton("Video")
        self.r_file.setChecked(True)
        mode.addWidget(QLabel("Type:"))
        mode.addWidget(self.r_file)
        mode.addWidget(self.r_video)
        mode.addStretch(1)
        lay.addLayout(mode)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.name = QLineEdit()
        self.name.setPlaceholderText("(automatic)")
        self.quality = QComboBox()
        self.quality.addItem("Best quality (recommended)", "best")
        self.folder = QLineEdit(settings["download_dir"])
        b = QPushButton("Browse")
        b.clicked.connect(self._browse)
        fr = QHBoxLayout()
        fr.addWidget(self.folder, 1)
        fr.addWidget(b)
        self.conn = QSpinBox()
        self.conn.setRange(1, 32)
        self.conn.setValue(int(settings["connections"]))
        self.conn.setToolTip("More connections = faster, if the server allows it")
        form.addRow("File name", self.name)
        form.addRow("Video quality", self.quality)
        form.addRow("Save to", fr)
        form.addRow("Connections", self.conn)
        lay.addLayout(form)

        self.playlist_box = QCheckBox("")
        self.playlist_box.setVisible(False)
        lay.addWidget(self.playlist_box)

        self.adv_btn = QPushButton("Advanced options  v")
        self.adv_btn.setFlat(True)
        self.adv_btn.setStyleSheet("text-align:left; border:none; color:#8b94a7;")
        self.adv_btn.clicked.connect(self._toggle_adv)
        lay.addWidget(self.adv_btn)
        self.adv = QWidget()
        af = QFormLayout(self.adv)
        self.referer = QLineEdit()
        self.cookie = QLineEdit()
        self.ua = QLineEdit()
        self.user = QLineEdit()
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        af.addRow("Referer", self.referer)
        af.addRow("Cookie", self.cookie)
        af.addRow("User-Agent", self.ua)
        af.addRow("Username", self.user)
        af.addRow("Password", self.pw)
        self.adv.setVisible(False)
        lay.addWidget(self.adv)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.b_cancel = QPushButton("Cancel")
        self.b_later = QPushButton("Download later")
        self.b_now = QPushButton("Download now")
        self.b_now.setObjectName("primary")
        self.b_now.setDefault(True)
        for x in (self.b_cancel, self.b_later, self.b_now):
            btns.addWidget(x)
        lay.addLayout(btns)

        self.b_cancel.clicked.connect(self.reject)
        self.b_later.clicked.connect(lambda: self._accept(False))
        self.b_now.clicked.connect(lambda: self._accept(True))
        self.btn_check.clicked.connect(self.check)
        self.r_video.toggled.connect(self._mode_changed)
        self._mode_changed()

        p = self.payload
        if p.get("url"):
            self.urls.setPlainText(p["url"])
        self.name.setText(p.get("filename", "") or "")
        self.referer.setText(p.get("referer", "") or "")
        self.cookie.setText(p.get("cookie", "") or "")
        self.ua.setText(p.get("user_agent", "") or "")
        hint = p.get("kind", "auto")
        if hint == "video":
            self.r_video.setChecked(True)
        if p.get("url") and len(self._urls()) == 1:
            self.check()

    # ------------------------------------------------------------------
    def _toggle_adv(self):
        self.adv.setVisible(not self.adv.isVisible())
        self.adjustSize()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Save to", self.folder.text())
        if d:
            self.folder.setText(d)

    def _urls(self):
        return parse_url_lines(self.urls.toPlainText())

    def _mode_changed(self):
        video = self.r_video.isChecked()
        self.quality.setEnabled(video)
        self.conn.setEnabled(not video)

    def _headers(self):
        h = dict(self.payload.get("headers") or {})
        if self.user.text():
            import base64

            tok = base64.b64encode(f"{self.user.text()}:{self.pw.text()}".encode()).decode()
            h["Authorization"] = f"Basic {tok}"
        return h

    def check(self):
        urls = self._urls()
        if not urls:
            self.status.setText("Please paste a valid http(s) link.")
            return
        if len(urls) > 1:
            self.status.setText(f"{len(urls)} links - they will be added as separate downloads.")
            return
        self.btn_check.setEnabled(False)
        self.status.setText("Checking link...")
        hint = "video" if self.payload.get("kind") == "video" else ("http" if self.payload.get("kind") == "http" else "auto")
        self._thread = AnalyzeThread(urls[0], self.settings, self._headers(), self.cookie.text(), hint, self)
        self._thread.result.connect(self._on_result)
        self._thread.start()

    def _on_result(self, res: dict, err: str):
        self.btn_check.setEnabled(True)
        if err:
            self.status.setText("Could not analyze: " + err)
            return
        self.analysis = res
        kind = res.get("kind")
        if kind == "http":
            self.r_file.setChecked(True)
            if not self.name.text():
                self.name.setText(res.get("filename", ""))
            size = human_size(res["size"]) if res.get("size") else "unknown size"
            self.status.setText(f"File - {size} - {'resume supported' if res.get('resumable') else 'single connection (no resume)'}")
        elif kind == "video":
            self.r_video.setChecked(True)
            self.quality.clear()
            for label, key in res["options"]:
                self.quality.addItem(label, key)
            q = self.settings["video_quality"]
            i = self.quality.findData(q)
            self.quality.setCurrentIndex(max(0, i))
            dur = res.get("duration")
            d = f" - {int(dur // 60)}:{int(dur % 60):02d}" if dur else ""
            self.status.setText(f"Video: {res.get('title', '')}{d}")
        elif kind == "playlist":
            self.r_video.setChecked(True)
            n = len(res.get("entries", []))
            self.status.setText(f"Playlist: {res.get('title')} ({n} videos)")
            self.playlist_box.setText(f"Add all {n} videos of this playlist")
            self.playlist_box.setChecked(True)
            self.playlist_box.setVisible(True)

    # ------------------------------------------------------------------
    def _accept(self, now: bool):
        if not self._urls():
            self.status.setText("Please paste a valid http(s) link.")
            return
        self.start_now = now
        self.accept()

    def result_items(self) -> list[dict]:
        urls = self._urls()
        common = dict(
            folder=self.folder.text().strip() or self.settings["download_dir"],
            start=self.start_now,
            referer=self.referer.text().strip(),
            cookie=self.cookie.text().strip(),
            user_agent=self.ua.text().strip(),
            headers=self._headers(),
            page_url=self.payload.get("page_url", ""),
        )
        out = []
        if len(urls) == 1:
            u = urls[0]
            if self.analysis.get("kind") == "playlist" and self.playlist_box.isChecked():
                for e in self.analysis["entries"]:
                    out.append(dict(common, url=e["url"], kind="video", title=e["title"],
                                    quality=self.quality.currentData() or "best"))
                return out
            if self.r_video.isChecked():
                out.append(dict(common, url=u, kind="video", quality=self.quality.currentData() or "best",
                                title=self.analysis.get("title", "") if self.analysis.get("kind") == "video" else ""))
            else:
                out.append(dict(common, url=u, kind="http", filename=self.name.text().strip(),
                                connections=self.conn.value()))
            return out
        for u in urls:
            low = u.lower().split("?")[0]
            video = is_video_page_host(u) or low.endswith((".m3u8", ".mpd"))
            out.append(dict(common, url=u, kind="video" if video else "http", connections=self.conn.value(),
                            quality=self.settings["video_quality"]))
        return out


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self.setWindowTitle("Settings")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)

        # General
        g = QWidget()
        f = QFormLayout(g)
        self.dir = QLineEdit(settings["download_dir"])
        b = QPushButton("Browse")
        b.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.dir, 1)
        row.addWidget(b)
        f.addRow("Default folder", row)
        self.cat = QCheckBox("Sort files into Video / Music / Documents ... folders")
        self.cat.setChecked(bool(settings["category_folders"]))
        f.addRow("", self.cat)
        self.conn = QSpinBox()
        self.conn.setRange(1, 32)
        self.conn.setValue(int(settings["connections"]))
        f.addRow("Connections per file", self.conn)
        self.maxc = QSpinBox()
        self.maxc.setRange(1, 20)
        self.maxc.setValue(int(settings["max_concurrent"]))
        f.addRow("Simultaneous downloads", self.maxc)
        self.limit = QSpinBox()
        self.limit.setRange(0, 10_000_000)
        self.limit.setSuffix(" KB/s")
        self.limit.setSpecialValueText("Unlimited")
        self.limit.setValue(int(settings["speed_limit_kbps"]))
        f.addRow("Speed limit", self.limit)
        self.clip = QCheckBox("Watch the clipboard for download links")
        self.clip.setChecked(bool(settings["clipboard_monitor"]))
        f.addRow("", self.clip)
        self.tray = QCheckBox("Keep running in the system tray when the window is closed")
        self.tray.setChecked(bool(settings["minimize_to_tray"]))
        f.addRow("", self.tray)
        self.autostart = QCheckBox("Start with Windows")
        self.autostart.setChecked(bool(settings["start_with_windows"]))
        self.autostart.setEnabled(sys.platform == "win32")
        f.addRow("", self.autostart)
        tabs.addTab(g, "General")

        # Video
        v = QWidget()
        vf = QFormLayout(v)
        self.vq = QComboBox()
        for label, key in [("Best available", "best"), ("2160p (4K)", "h2160"), ("1440p", "h1440"), ("1080p", "h1080"),
                           ("720p", "h720"), ("480p", "h480"), ("360p", "h360"), ("Audio only (MP3)", "a_mp3")]:
            self.vq.addItem(label, key)
        self.vq.setCurrentIndex(max(0, self.vq.findData(settings["video_quality"])))
        vf.addRow("Default quality", self.vq)
        self.frag = QSpinBox()
        self.frag.setRange(1, 32)
        self.frag.setValue(int(settings["video_fragments"]))
        vf.addRow("Parallel fragments (HLS/DASH)", self.frag)
        self.cookies = QComboBox()
        for label, key in [("None", ""), ("Chrome", "chrome"), ("Edge", "edge"), ("Firefox", "firefox"), ("Brave", "brave")]:
            self.cookies.addItem(label, key)
        self.cookies.setCurrentIndex(max(0, self.cookies.findData(settings["cookies_from_browser"])))
        vf.addRow("Use login cookies from", self.cookies)
        hint = QLabel("Cookies let you download videos that need you to be logged in. The browser extension sends "
                      "cookies automatically, so you usually don't need this.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        vf.addRow("", hint)
        up = QPushButton("Update video engine (yt-dlp)")
        up.clicked.connect(self._update_ytdlp)
        vf.addRow("", up)
        tabs.addTab(v, "Video")

        # Network
        n = QWidget()
        nf = QFormLayout(n)
        self.proxy = QLineEdit(settings["proxy"])
        self.proxy.setPlaceholderText("http://127.0.0.1:8080  (empty = system settings)")
        nf.addRow("Proxy", self.proxy)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 120)
        self.timeout.setSuffix(" s")
        self.timeout.setValue(int(settings["timeout"]))
        nf.addRow("Timeout", self.timeout)
        tabs.addTab(n, "Network")

        # Browser
        br = QWidget()
        bl = QVBoxLayout(br)
        self.confirm = QCheckBox("Show the 'Add download' window for links sent from the browser")
        self.confirm.setChecked(bool(settings["confirm_dialog"]))
        bl.addWidget(self.confirm)
        ext = resource_path("extension")
        if getattr(sys, "frozen", False):
            beside = os.path.join(os.path.dirname(sys.executable), "extension")
            if os.path.isdir(beside):
                ext = beside
        info = QLabel(
            f"<b>Install the browser extension (Chrome / Edge / Brave):</b><br>"
            f"1. Open <i>chrome://extensions</i> (or <i>edge://extensions</i>)<br>"
            f"2. Turn on <b>Developer mode</b><br>"
            f"3. Click <b>Load unpacked</b> and choose this folder:<br><code>{ext}</code><br><br>"
            f"The app must be running (it listens on 127.0.0.1:{settings['api_port']})."
        )
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.setWordWrap(True)
        bl.addWidget(info)
        open_btn = QPushButton("Open extension folder")
        open_btn.clicked.connect(lambda: _open_path(str(ext)))
        bl.addWidget(open_btn, 0, Qt.AlignLeft)
        bl.addStretch(1)
        tabs.addTab(br, "Browser")

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Default folder", self.dir.text())
        if d:
            self.dir.setText(d)

    def _update_ytdlp(self):
        if getattr(sys, "frozen", False):
            QMessageBox.information(self, "Update", "This is the packaged app. Download the newest release "
                                    "(it is rebuilt with the latest yt-dlp) to update the video engine.")
            return
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "-U", "yt-dlp"], check=True, timeout=300)
            QMessageBox.information(self, "Update", "yt-dlp updated. Restart the app to use the new version.")
        except Exception as e:
            QMessageBox.warning(self, "Update failed", str(e))

    def _save(self):
        self.s.update({
            "download_dir": self.dir.text().strip() or self.s["download_dir"],
            "category_folders": self.cat.isChecked(),
            "connections": self.conn.value(),
            "max_concurrent": self.maxc.value(),
            "speed_limit_kbps": self.limit.value(),
            "clipboard_monitor": self.clip.isChecked(),
            "minimize_to_tray": self.tray.isChecked(),
            "start_with_windows": self.autostart.isChecked(),
            "video_quality": self.vq.currentData(),
            "video_fragments": self.frag.value(),
            "cookies_from_browser": self.cookies.currentData(),
            "proxy": self.proxy.text().strip(),
            "timeout": self.timeout.value(),
            "confirm_dialog": self.confirm.isChecked(),
        })
        self.accept()


class ScheduleDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.s = settings
        self.setWindowTitle("Scheduler")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        self.enable = QCheckBox("Start all waiting / paused downloads every day at:")
        self.enable.setChecked(bool(settings["schedule_enabled"]))
        lay.addWidget(self.enable)
        self.time = QTimeEdit(QTime.fromString(settings["schedule_time"], "HH:mm"))
        self.time.setDisplayFormat("HH:mm")
        lay.addWidget(self.time)
        lay.addSpacing(8)
        lay.addWidget(QLabel("When all downloads are finished:"))
        self.action = QComboBox()
        for label, key in [("Do nothing", "none"), ("Close Super Speed DM", "close"), ("Put the computer to sleep", "sleep"),
                           ("Shut down the computer (60 s to cancel)", "shutdown")]:
            self.action.addItem(label, key)
        self.action.setCurrentIndex(max(0, self.action.findData(settings["on_complete"])))
        lay.addWidget(self.action)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self):
        self.s.update({
            "schedule_enabled": self.enable.isChecked(),
            "schedule_time": self.time.time().toString("HH:mm"),
            "on_complete": self.action.currentData(),
        })
        self.accept()


def _open_path(path: str):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    QDesktopServices.openUrl(QUrl.fromLocalFile(path))
