"""JSON backed settings."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .utils import API_PORT, app_dir

DEFAULTS = {
    "download_dir": str(Path.home() / "Downloads" / "SSDM"),
    "category_folders": True,        # put files into Video / Music / ... sub folders
    "connections": 16,               # connections per file (1-32)
    "max_concurrent": 4,             # downloads running at the same time
    "speed_limit_kbps": 0,           # 0 = unlimited
    "proxy": "",                     # e.g. http://127.0.0.1:8080
    "timeout": 30,
    "clipboard_monitor": True,
    "minimize_to_tray": True,
    "start_with_windows": False,
    "confirm_dialog": True,          # show the "add download" window for links from the browser
    "on_complete": "none",           # none | close | sleep | shutdown
    "schedule_enabled": False,
    "schedule_time": "02:00",
    "video_quality": "best",
    "video_fragments": 16,           # parallel fragments for HLS/DASH videos
    "cookies_from_browser": "",      # "", chrome, edge, firefox, brave
    "api_port": API_PORT,
}


class Settings:
    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path) if path else app_dir() / "settings.json"
        self._lock = threading.Lock()
        self.data = dict(DEFAULTS)
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.data.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def __getitem__(self, key):
        return self.data.get(key, DEFAULTS.get(key))

    def __setitem__(self, key, value):
        self.data[key] = value

    def get(self, key, default=None):
        return self.data.get(key, default)

    def update(self, values: dict):
        self.data.update(values)
        self.save()

    def save(self):
        with self._lock:
            tmp = str(self.path) + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, indent=2, ensure_ascii=False)
                os.replace(tmp, self.path)
            except OSError:
                pass
