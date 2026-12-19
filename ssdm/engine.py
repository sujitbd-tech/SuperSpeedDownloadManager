"""High speed HTTP(S) download engine.

* Splits the file into segments and downloads them over many connections at once.
* Dynamic re-splitting: when a connection finishes early it "steals" half of the
  slowest remaining segment, so all connections stay busy until the very end.
* Resume after pause / crash / reboot (state is kept in a small .ssdm file).
* Adaptive: if a server rejects too many connections the engine quietly
  lowers the number of connections instead of failing.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass

import requests
from requests.adapters import HTTPAdapter

from .utils import filename_from_cd, filename_from_url

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)
CHUNK = 256 * 1024
MIN_INITIAL_SEG = 256 * 1024
MIN_STEAL = 512 * 1024
MAX_RETRIES = 8


class DownloadError(Exception):
    pass


class Cancelled(Exception):
    pass


class _Retry(Exception):
    pass


class _Fatal(Exception):
    pass


# --------------------------------------------------------------------------- speed limiter
class TokenBucket:
    """Global bandwidth limiter shared by every download."""

    def __init__(self):
        self.rate = 0.0
        self._tokens = 0.0
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def set_rate(self, bytes_per_sec: float):
        with self._lock:
            self.rate = float(max(0, bytes_per_sec))
            self._tokens = 0.0
            self._last = time.monotonic()

    def consume(self, n: int, cancel: threading.Event | None = None):
        rate = self.rate
        if rate <= 0:
            return
        with self._lock:
            now = time.monotonic()
            self._tokens = min(rate, self._tokens + (now - self._last) * rate)
            self._last = now
            self._tokens -= n
            deficit = -self._tokens
        if deficit > 0:
            wait = deficit / rate
            if cancel is not None:
                cancel.wait(wait)
            else:
                time.sleep(wait)


# --------------------------------------------------------------------------- http helpers
def make_session(headers: dict | None = None, proxy: str | None = None) -> requests.Session:
    s = requests.Session()
    adapter = HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0)
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    s.headers.update({"User-Agent": DEFAULT_UA, "Accept": "*/*", "Accept-Encoding": "identity"})
    for k, v in (headers or {}).items():
        if k.lower() in ("range", "accept-encoding", "content-length", "host"):
            continue
        if v:
            s.headers[k] = v
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    return s


@dataclass
class ProbeInfo:
    url: str = ""
    size: int = 0
    resumable: bool = False
    filename: str = ""
    content_type: str = ""
    etag: str = ""
    last_modified: str = ""


def probe(url: str, headers: dict | None = None, proxy: str | None = None, timeout: int = 20) -> ProbeInfo:
    """Ask the server about the file (size, range support, name) with a 1-byte ranged GET."""
    s = make_session(headers, proxy)
    try:
        r = s.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=timeout, allow_redirects=True)
    except requests.RequestException as e:
        s.close()
        raise DownloadError(f"Connection failed: {e}") from e
    try:
        code = r.status_code
        info = ProbeInfo(url=r.url)
        info.content_type = r.headers.get("Content-Type", "")
        info.etag = r.headers.get("ETag", "")
        info.last_modified = r.headers.get("Last-Modified", "")
        info.filename = filename_from_cd(r.headers.get("Content-Disposition", "")) or filename_from_url(r.url)
        if code == 206:
            m = re.search(r"/(\d+)\s*$", r.headers.get("Content-Range", ""))
            if m:
                info.size = int(m.group(1))
                info.resumable = info.size > 0
        elif code == 200:
            try:
                info.size = int(r.headers.get("Content-Length", "0"))
            except ValueError:
                info.size = 0
        elif code == 416:
            info.size = 0
        else:
            raise DownloadError(f"HTTP {code} {r.reason}")
        return info
    finally:
        r.close()
        s.close()


# --------------------------------------------------------------------------- segments
class Segment:
    __slots__ = ("start", "end", "pos", "done", "active")

    def __init__(self, start: int, end: int, done: int | None = None):
        self.start = start
        self.end = end
        self.done = start if done is None else done   # bytes really written up to here
        self.pos = self.done                           # bytes reserved up to here
        self.active = False


class SegmentedDownloader:
    def __init__(self, url: str, dest: str, headers: dict | None = None, connections: int = 16,
                 limiter: TokenBucket | None = None, proxy: str | None = None,
                 cancel: threading.Event | None = None, timeout: int = 30):
        self.url = url
        self.dest = dest
        self.part = dest + ".part"
        self.meta = dest + ".ssdm"
        self.headers = headers or {}
        self.connections = max(1, min(int(connections), 64))
        self.limiter = limiter
        self.proxy = proxy or None
        self.cancel = cancel or threading.Event()
        self.timeout = timeout

        self.lock = threading.Lock()
        self.segments: list[Segment] = []
        self.downloaded = 0
        self.total = 0
        self.alive = 0
        self.error: str | None = None
        self._last_error = ""
        self.info: ProbeInfo | None = None

    # ------------------------------------------------------------------ public
    def run(self, info: ProbeInfo | None = None) -> str:
        """Blocks until finished. Returns 'completed' or 'cancelled'; raises DownloadError."""
        if info is None:
            info = probe(self.url, self.headers, self.proxy, self.timeout)
        self.info = info
        self.total = info.size
        os.makedirs(os.path.dirname(os.path.abspath(self.dest)), exist_ok=True)
        if info.size > 0 and info.resumable:
            return self._run_segmented(info)
        return self._run_single(info)

    # ------------------------------------------------------------------ segmented mode
    def _run_segmented(self, info: ProbeInfo) -> str:
        segs = self._load_state(info)
        if segs is None:
            self._cleanup_files()
            with open(self.part, "wb") as f:
                f.truncate(info.size)
            n = int(max(1, min(self.connections, info.size // MIN_INITIAL_SEG)))
            step = info.size // n
            segs = [Segment(i * step, info.size if i == n - 1 else (i + 1) * step) for i in range(n)]
        self.segments = segs
        self.downloaded = sum(s.done - s.start for s in segs)

        rounds = 0
        while True:
            remaining = sum(s.end - s.done for s in self.segments)
            if remaining <= 0:
                break
            want = self.connections if rounds == 0 else 2
            nworkers = int(max(1, min(want, max(1, remaining // MIN_INITIAL_SEG))))
            self.alive = nworkers
            threads = [threading.Thread(target=self._worker, args=(i,), daemon=True) for i in range(nworkers)]
            for t in threads:
                t.start()
            last_save = time.time()
            while any(t.is_alive() for t in threads):
                time.sleep(0.2)
                if time.time() - last_save > 2:
                    self._save_state()
                    last_save = time.time()
            for t in threads:
                t.join()
            if self.error or self.cancel.is_set():
                break
            if all(s.done >= s.end for s in self.segments):
                break
            rounds += 1
            if rounds > 4:
                self.error = self.error or self._last_error or "Download stopped unexpectedly"
                break
            self.cancel.wait(2)

        complete = bool(self.segments) and all(s.done >= s.end for s in self.segments)
        if complete:
            if sum(s.end - s.start for s in self.segments) != info.size:
                raise DownloadError("Internal error: segment mismatch")
            self._finalize()
            return "completed"
        self._save_state()
        if self.error:
            raise DownloadError(self.error)
        return "cancelled"

    def _acquire(self) -> Segment | None:
        with self.lock:
            for s in self.segments:
                if not s.active and s.pos < s.end:
                    s.active = True
                    return s
            best, best_rem = None, 0
            for s in self.segments:
                if s.active:
                    rem = s.end - s.pos
                    if rem > best_rem:
                        best, best_rem = s, rem
            if best is not None and best_rem >= MIN_STEAL:
                mid = best.pos + best_rem // 2
                new = Segment(mid, best.end)
                new.active = True
                best.end = mid
                self.segments.append(new)
                return new
        return None

    def _worker(self, idx: int):
        session = None
        fh = None
        seg = None
        try:
            if idx:
                self.cancel.wait(min(idx * 0.04, 0.8))
            session = make_session(self.headers, self.proxy)
            fh = open(self.part, "r+b", buffering=0)
            fails = 0
            while not self.cancel.is_set() and self.error is None:
                if seg is None:
                    seg = self._acquire()
                    if seg is None:
                        return
                try:
                    self._fetch(session, fh, seg)
                    with self.lock:
                        seg.active = False
                    seg = None
                    fails = 0
                except Cancelled:
                    return
                except _Fatal as e:
                    self._fail(str(e))
                    return
                except Exception as e:  # network trouble: retry / lower concurrency
                    fails += 1
                    self._last_error = str(e)
                    with self.lock:
                        alive = self.alive
                    limit = MAX_RETRIES if alive <= 1 else 3
                    if fails >= limit:
                        if alive > 1:
                            return  # drop this connection, the others finish the job
                        self._fail(f"{e} (gave up after {fails} tries)")
                        return
                    self.cancel.wait(min(0.5 * 2 ** fails, 10))
        finally:
            if seg is not None:
                with self.lock:
                    seg.active = False
            if fh:
                fh.close()
            if session:
                session.close()
            with self.lock:
                self.alive -= 1

    def _fetch(self, session: requests.Session, fh, seg: Segment):
        with self.lock:
            start, end = seg.pos, seg.end
        if start >= end:
            return
        r = session.get(self.url, headers={"Range": f"bytes={start}-{end - 1}"}, stream=True,
                        timeout=(10, self.timeout))
        try:
            code = r.status_code
            if code != 206:
                if code in (401, 404, 410):
                    raise _Fatal(f"HTTP {code} {r.reason}")
                raise _Retry(f"HTTP {code} {r.reason}")
            m = re.match(r"bytes (\d+)-", r.headers.get("Content-Range", ""))
            if m and int(m.group(1)) != start:
                raise _Retry("Server returned the wrong byte range")
            for chunk in r.iter_content(CHUNK):
                if self.cancel.is_set():
                    raise Cancelled()
                if not chunk:
                    continue
                with self.lock:
                    room = seg.end - seg.pos
                    if room <= 0:
                        break  # another connection took the rest of this segment
                    n = min(len(chunk), room)
                    off = seg.pos
                    seg.pos += n
                if n < len(chunk):
                    chunk = chunk[:n]
                if self.limiter is not None:
                    self.limiter.consume(n, self.cancel)
                try:
                    fh.seek(off)
                    fh.write(chunk)
                except OSError as e:
                    raise _Fatal(f"Disk write error: {e}")
                with self.lock:
                    seg.done = off + n
                    self.downloaded += n
        finally:
            r.close()
        with self.lock:
            finished = seg.pos >= seg.end
        if not finished and not self.cancel.is_set():
            raise _Retry("Connection closed early")

    def _fail(self, msg: str):
        with self.lock:
            if self.error is None:
                self.error = msg

    # ------------------------------------------------------------------ resume state
    def _save_state(self):
        with self.lock:
            data = {
                "size": self.total,
                "etag": self.info.etag if self.info else "",
                "last_modified": self.info.last_modified if self.info else "",
                "segments": [[s.start, s.end, s.done] for s in self.segments],
            }
        tmp = self.meta + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.meta)
        except OSError:
            pass

    def _load_state(self, info: ProbeInfo):
        try:
            if not (os.path.exists(self.meta) and os.path.exists(self.part)):
                return None
            if os.path.getsize(self.part) != info.size:
                return None
            with open(self.meta) as f:
                data = json.load(f)
            if data.get("size") != info.size:
                return None
            if data.get("etag") and info.etag and data["etag"] != info.etag:
                return None
            if data.get("last_modified") and info.last_modified and data["last_modified"] != info.last_modified:
                return None
            raw = sorted(data["segments"])
            pos = 0
            segs = []
            for start, end, done in raw:
                if start != pos or not (start <= done <= end):
                    return None
                segs.append(Segment(start, end, done))
                pos = end
            if pos != info.size:
                return None
            return segs
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _cleanup_files(self):
        for p in (self.part, self.meta):
            try:
                os.remove(p)
            except OSError:
                pass

    def _finalize(self):
        os.replace(self.part, self.dest)
        try:
            os.remove(self.meta)
        except OSError:
            pass

    # ------------------------------------------------------------------ single connection mode
    def _run_single(self, info: ProbeInfo) -> str:
        """Fallback for servers without range support / unknown size (no resume possible)."""
        attempts = 0
        while True:
            self.downloaded = 0
            session = make_session(self.headers, self.proxy)
            try:
                r = session.get(self.url, stream=True, timeout=(10, self.timeout))
                try:
                    if r.status_code >= 400:
                        if r.status_code in (401, 403, 404, 410):
                            raise DownloadError(f"HTTP {r.status_code} {r.reason}")
                        raise _Retry(f"HTTP {r.status_code} {r.reason}")
                    try:
                        self.total = int(r.headers.get("Content-Length", "0")) or info.size
                    except ValueError:
                        self.total = info.size
                    with open(self.part, "wb") as f:
                        for chunk in r.iter_content(CHUNK):
                            if self.cancel.is_set():
                                raise Cancelled()
                            if not chunk:
                                continue
                            if self.limiter is not None:
                                self.limiter.consume(len(chunk), self.cancel)
                            f.write(chunk)
                            self.downloaded += len(chunk)
                    if self.total and self.downloaded < self.total:
                        raise _Retry("Connection closed early")
                finally:
                    r.close()
                self.total = self.downloaded
                os.replace(self.part, self.dest)
                return "completed"
            except Cancelled:
                self._cleanup_files()
                return "cancelled"
            except DownloadError:
                raise
            except OSError as e:
                if not isinstance(e, requests.RequestException):
                    raise DownloadError(f"Disk error: {e}")
                attempts += 1
                if attempts >= MAX_RETRIES:
                    raise DownloadError(f"{e} (gave up after {attempts} tries)")
                self.cancel.wait(min(2 ** attempts, 15))
            except _Retry as e:
                attempts += 1
                if attempts >= MAX_RETRIES:
                    raise DownloadError(f"{e} (gave up after {attempts} tries)")
                self.cancel.wait(min(2 ** attempts, 15))
            finally:
                session.close()
            if self.cancel.is_set():
                self._cleanup_files()
                return "cancelled"
