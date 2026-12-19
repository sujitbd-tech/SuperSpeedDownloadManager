"""Download queue / scheduler. UI independent (the UI just polls `manager.items`)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import traceback
import uuid
from collections import deque
from dataclasses import dataclass, field, fields

from .engine import DownloadError, SegmentedDownloader, TokenBucket, probe
from .utils import app_dir, category_for, filename_from_url, sanitize_filename, unique_path

ACTIVE = ("downloading", "merging", "pausing")


@dataclass
class Item:
    url: str
    kind: str = "http"                 # http | video
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    filename: str = ""
    folder: str = ""
    path: str = ""
    status: str = "queued"             # queued downloading merging pausing paused completed error
    size: int = 0
    downloaded: int = 0
    progress: float = 0.0
    speed: float = 0.0
    eta: float = 0.0
    error: str = ""
    added: float = field(default_factory=time.time)
    completed: float = 0.0
    connections: int = 16
    active_connections: int = 0
    headers: dict = field(default_factory=dict)
    referer: str = ""
    cookie: str = ""
    user_agent: str = ""
    page_url: str = ""
    quality: str = ""
    title: str = ""
    category: str = ""
    # runtime only (never saved)
    _cancel: object = field(default=None, repr=False)
    _thread: object = field(default=None, repr=False)
    _dl: object = field(default=None, repr=False)
    _sp: object = field(default=None, repr=False)

    def to_dict(self):
        return {f.name: getattr(self, f.name) for f in fields(self) if not f.name.startswith("_")}

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls) if not f.name.startswith("_")}
        return cls(**{k: v for k, v in d.items() if k in names})

    @property
    def display_name(self):
        return self.filename or self.title or self.url


class DownloadManager:
    def __init__(self, settings, state_file=None, run_thread: bool = True):
        self.settings = settings
        self.state_file = state_file or str(app_dir() / "downloads.json")
        self.items: list[Item] = []
        self.lock = threading.RLock()
        self.limiter = TokenBucket()
        self.listeners = []
        self.total_speed = 0.0
        self.speed_history = deque([0.0] * 60, maxlen=60)
        self._dirty = False
        self._stop = threading.Event()
        self._sched_date = None
        self._was_busy = False
        self._finished_since_idle = 0
        self.apply_settings()
        self._load()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="ssdm-manager")
        if run_thread:
            self._thread.start()

    # ------------------------------------------------------------------ misc
    def apply_settings(self):
        self.limiter.set_rate(int(self.settings["speed_limit_kbps"] or 0) * 1024)

    def subscribe(self, fn):
        self.listeners.append(fn)

    def _emit(self, event, item=None):
        for fn in list(self.listeners):
            try:
                fn(event, item)
            except Exception:
                traceback.print_exc()

    def get(self, item_id):
        with self.lock:
            return next((i for i in self.items if i.id == item_id), None)

    # ------------------------------------------------------------------ persistence
    def _load(self):
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                for d in json.load(f):
                    it = Item.from_dict(d)
                    if it.status in ACTIVE or it.status == "queued":
                        it.status = "paused"
                    it.speed = 0
                    self.items.append(it)
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        with self.lock:
            data = [i.to_dict() for i in self.items]
        tmp = self.state_file + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self.state_file)
        except OSError:
            pass
        self._dirty = False

    # ------------------------------------------------------------------ public API
    def add(self, url: str, kind: str = "http", filename: str = "", folder: str | None = None,
            start: bool = True, **opts) -> Item:
        it = Item(url=url, kind=kind, filename=sanitize_filename(filename) if filename else "",
                  folder=folder or self.settings["download_dir"],
                  connections=int(opts.pop("connections", 0) or self.settings["connections"]))
        for k, v in opts.items():
            if hasattr(it, k) and v is not None:
                setattr(it, k, v)
        if it.filename:
            it.category = category_for(it.filename)
        it.status = "queued" if start else "paused"
        with self.lock:
            self.items.append(it)
        self._dirty = True
        return it

    def start(self, ids):
        with self.lock:
            for it in self.items:
                if it.id in ids and it.status in ("paused", "error"):
                    it.status = "queued"
                    it.error = ""
        self._dirty = True

    def start_all(self):
        with self.lock:
            self.start([i.id for i in self.items])

    def pause(self, ids):
        with self.lock:
            for it in self.items:
                if it.id not in ids:
                    continue
                if it.status == "queued":
                    it.status = "paused"
                elif it.status in ("downloading", "merging") and it._cancel is not None:
                    it.status = "pausing"
                    it._cancel.set()
        self._dirty = True

    def pause_all(self):
        with self.lock:
            self.pause([i.id for i in self.items])

    def remove(self, ids, delete_files: bool = False):
        victims = []
        with self.lock:
            for it in list(self.items):
                if it.id in ids:
                    victims.append(it)
                    self.items.remove(it)
        for it in victims:
            if it._cancel is not None:
                it._cancel.set()
        for it in victims:
            t = it._thread
            if t is not None and t.is_alive():
                t.join(timeout=5)
            if it.path:
                paths = [it.path + ".part", it.path + ".ssdm"]
                if delete_files or it.status != "completed":
                    paths.append(it.path)
                for p in paths:
                    try:
                        if os.path.exists(p) and (it.status != "completed" or delete_files or p != it.path):
                            os.remove(p)
                    except OSError:
                        pass
        self._dirty = True

    def redownload(self, item_id):
        it = self.get(item_id)
        if not it:
            return
        self.pause([it.id])
        t = it._thread
        if t is not None and t.is_alive():
            t.join(timeout=5)
        if it.path:
            for p in (it.path, it.path + ".part", it.path + ".ssdm"):
                try:
                    os.remove(p)
                except OSError:
                    pass
        it.path = ""
        it.downloaded = 0
        it.progress = 0
        it.error = ""
        it.status = "queued"
        self._dirty = True

    def stats(self):
        with self.lock:
            items = list(self.items)
        return {
            "speed": self.total_speed,
            "active": sum(1 for i in items if i.status in ACTIVE),
            "queued": sum(1 for i in items if i.status == "queued"),
            "completed": sum(1 for i in items if i.status == "completed"),
        }

    def shutdown(self):
        self.pause_all()
        for it in list(self.items):
            t = it._thread
            if t is not None and t.is_alive():
                t.join(timeout=4)
        self._stop.set()
        self.save()

    # ------------------------------------------------------------------ main loop
    def _loop(self):
        last_save = 0.0
        while not self._stop.is_set():
            try:
                self._tick()
                now = time.time()
                if self._dirty and now - last_save > 2:
                    self.save()
                    last_save = now
            except Exception:
                traceback.print_exc()
            self._stop.wait(0.4)

    def _tick(self):
        now = time.time()
        with self.lock:
            items = list(self.items)
        total = 0.0
        for it in items:
            if it.status in ("downloading", "merging", "pausing"):
                dl = it._dl
                if it.kind == "http" and dl is not None:
                    it.downloaded = dl.downloaded
                    if dl.total:
                        it.size = dl.total
                        it.progress = min(100.0, 100.0 * dl.downloaded / dl.total)
                    it.active_connections = max(0, dl.alive)
                self._update_speed(it, now)
                total += it.speed
            else:
                it.speed = 0.0
                it.eta = 0.0
                it.active_connections = 0
        self.total_speed = total
        self.speed_history.append(total)

        active = sum(1 for i in items if i.status in ACTIVE)
        limit = max(1, int(self.settings["max_concurrent"] or 1))
        for it in items:
            if active >= limit:
                break
            if it.status == "queued" and not (it._thread and it._thread.is_alive()):
                self._launch(it)
                active += 1

        self._schedule_tick()
        busy = any(i.status in ACTIVE or i.status == "queued" for i in items)
        if self._was_busy and not busy:
            self._queue_finished()
        self._was_busy = busy

    def _update_speed(self, it: Item, now: float):
        prev = it._sp
        if prev is None:
            it._sp = (it.downloaded, now)
            return
        pb, pt = prev
        dt = now - pt
        if dt < 0.3:
            return
        inst = max(0.0, (it.downloaded - pb) / dt)
        it.speed = inst if it.speed <= 0 else 0.7 * it.speed + 0.3 * inst
        it._sp = (it.downloaded, now)
        if it.size and it.speed > 1 and it.downloaded <= it.size:
            it.eta = (it.size - it.downloaded) / it.speed
        else:
            it.eta = 0.0

    def _launch(self, it: Item):
        it._cancel = threading.Event()
        it._sp = None
        it.status = "downloading"
        it.error = ""
        t = threading.Thread(target=self._run_item, args=(it,), daemon=True, name=f"dl-{it.id}")
        it._thread = t
        t.start()

    # ------------------------------------------------------------------ workers
    def _run_item(self, it: Item):
        try:
            if it.kind == "video":
                from .video import run_video

                result = run_video(it, self.settings, it._cancel, self.limiter)
            else:
                result = self._run_http(it)
            if result == "completed":
                it.status = "completed"
                it.progress = 100.0
                it.completed = time.time()
                if it.size:
                    it.downloaded = it.size
                self._finished_since_idle += 1
                self._emit("completed", it)
            else:
                it.status = "paused"
        except (DownloadError, Exception) as e:  # noqa: B014
            if not isinstance(e, DownloadError) and type(e).__name__ != "VideoError":
                traceback.print_exc()
            it.status = "error"
            it.error = str(e)
            self._emit("error", it)
        finally:
            it.speed = 0.0
            it._dl = None
            self._dirty = True

    def _headers_for(self, it: Item) -> dict:
        h = dict(it.headers or {})
        if it.referer:
            h["Referer"] = it.referer
        if it.cookie:
            h["Cookie"] = it.cookie
        if it.user_agent:
            h["User-Agent"] = it.user_agent
        return h

    def _reserved_paths(self, me: Item):
        with self.lock:
            return {i.path for i in self.items if i is not me and i.path}

    def _run_http(self, it: Item) -> str:
        proxy = self.settings["proxy"] or None
        headers = self._headers_for(it)
        timeout = int(self.settings["timeout"] or 30)
        info = probe(it.url, headers, proxy, timeout)
        it.size = info.size
        if not it.path:
            name = sanitize_filename(it.filename or info.filename or filename_from_url(info.url))
            folder = it.folder or self.settings["download_dir"]
            it.category = category_for(name)
            if self.settings["category_folders"]:
                folder = os.path.join(folder, it.category)
            it.path = unique_path(os.path.join(folder, name), self._reserved_paths(it))
            it.filename = os.path.basename(it.path)
            self._dirty = True
        dl = SegmentedDownloader(it.url, it.path, headers, it.connections, self.limiter, proxy, it._cancel, timeout)
        it._dl = dl
        return dl.run(info)

    # ------------------------------------------------------------------ schedule / actions
    def _schedule_tick(self):
        if not self.settings["schedule_enabled"]:
            return
        now = time.localtime()
        key = (now.tm_year, now.tm_yday)
        if time.strftime("%H:%M", now) == self.settings["schedule_time"] and self._sched_date != key:
            self._sched_date = key
            self.start_all()

    def _queue_finished(self):
        n, self._finished_since_idle = self._finished_since_idle, 0
        if n <= 0:
            return
        self._emit("queue_finished", None)
        action = self.settings["on_complete"]
        if action == "close":
            self._emit("quit", None)
        elif action in ("sleep", "shutdown"):
            self.save()
            self._emit("power_action", action)
            run_power_action(action)


def run_power_action(action: str):
    try:
        if sys.platform == "win32":
            if action == "shutdown":
                subprocess.Popen(["shutdown", "/s", "/t", "60", "/c", "Super Speed DM: downloads finished"])
            elif action == "sleep":
                subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
    except OSError:
        pass
