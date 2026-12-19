"""Video downloading on top of yt-dlp (1000+ sites, HLS/DASH streams, direct media links)."""
from __future__ import annotations

import os
import re
import shutil
import sys
import threading

from .utils import app_dir, category_for, sanitize_filename


class VideoError(Exception):
    pass


def ensure_ffmpeg() -> str | None:
    """Return a folder that contains ffmpeg (system one, or the copy bundled via imageio-ffmpeg)."""
    exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    found = shutil.which("ffmpeg")
    if found:
        return os.path.dirname(found)
    target_dir = app_dir() / "bin"
    target = target_dir / exe
    if target.exists():
        return str(target_dir)
    try:
        import imageio_ffmpeg

        src = imageio_ffmpeg.get_ffmpeg_exe()
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        os.chmod(target, 0o755)
        return str(target_dir)
    except Exception:
        return None


DENO_URL = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"


def _find_exe(name: str) -> str | None:
    exe = name + (".exe" if sys.platform == "win32" else "")
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), exe))
    candidates.append(str(app_dir() / "bin" / exe))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return shutil.which(name)


def ensure_js_runtime() -> str | None:
    """YouTube needs a JavaScript runtime (Deno) to unlock video formats. Download it once if missing."""
    found = _find_exe("deno")
    if found or sys.platform != "win32":
        return found
    try:
        import io
        import urllib.request
        import zipfile

        target_dir = app_dir() / "bin"
        target_dir.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(DENO_URL, timeout=120) as r:
            data = r.read()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            with z.open("deno.exe") as src, open(target_dir / "deno.exe", "wb") as dst:
                shutil.copyfileobj(src, dst)
        return str(target_dir / "deno.exe")
    except Exception:
        return None


def js_runtimes() -> dict:
    out = {}
    for name in ("deno", "node", "bun"):
        path = _find_exe(name)
        if path:
            out[name] = {"path": path}
    return out


def format_selector(quality: str) -> str:
    q = quality or "best"
    if re.fullmatch(r"h\d+", q):
        h = q[1:]
        return f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
    if q in ("a_mp3", "a_m4a"):
        return "ba/b"
    return "bv*+ba/b"


def _clean(msg: str) -> str:
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(msg))
    msg = msg.replace("ERROR: ", "").strip()
    low = msg.lower()
    if "drm" in low:
        return ("This video is DRM-protected (paid streaming services such as Netflix / Disney+ / Prime). "
                "DRM-encrypted streams cannot be downloaded by this app.")
    if "requested format is not available" in low or "n challenge" in low or "signature" in low:
        return ("YouTube did not give any video formats. The JavaScript helper (Deno) is probably missing or the "
                "video engine is outdated. Restart the app (it downloads Deno on first start) or update yt-dlp. "
                "Details: " + msg[:200])
    if "sign in to confirm" in low:
        return ("YouTube wants you to sign in (bot check). In Settings -> Video choose the browser you are logged "
                "in with under 'Use login cookies from', then try again.")
    if "unsupported url" in low:
        return ("No downloadable video was found on this page. Play the video in your browser and use the "
                "Super Speed DM extension button to capture the stream.")
    return msg[:400]


def base_opts(settings, headers: dict | None = None, cookie: str = "") -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "windowsfilenames": True,
        "color": "never",
    }
    proxy = settings["proxy"]
    if proxy:
        opts["proxy"] = proxy
    h = {k: v for k, v in (headers or {}).items() if v}
    if cookie:
        h["Cookie"] = cookie
    if h:
        opts["http_headers"] = h
    browser = settings["cookies_from_browser"]
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    ff = ensure_ffmpeg()
    if ff:
        opts["ffmpeg_location"] = ff
    rt = js_runtimes()
    if rt:
        opts["js_runtimes"] = rt
    return opts


def _fsize(f: dict, duration) -> float:
    s = f.get("filesize") or f.get("filesize_approx") or 0
    if not s and f.get("tbr") and duration:
        s = f["tbr"] * 1000 / 8 * duration
    return s or 0


def summarize(info: dict, url: str) -> dict:
    if info.get("_type") == "playlist":
        entries = []
        for e in info.get("entries") or []:
            if not e:
                continue
            u = e.get("webpage_url") or e.get("url")
            if u:
                entries.append({"url": u, "title": e.get("title") or u})
        return {"kind": "playlist", "title": info.get("title") or "Playlist", "entries": entries}
    duration = info.get("duration")
    formats = info.get("formats") or []
    vids = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("height")]
    auds = [f for f in formats if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")]
    best_audio = max((_fsize(f, duration) for f in auds), default=0)
    options = [("Best quality (recommended)", "best")]
    for h in sorted({f["height"] for f in vids}, reverse=True):
        size = max((_fsize(f, duration) for f in vids if f["height"] == h), default=0)
        has_audio = any(f.get("acodec") not in (None, "none") for f in vids if f["height"] == h)
        total = size + (0 if has_audio else best_audio)
        label = f"{h}p"
        if total:
            from .utils import human_size
            label += f"  (~{human_size(total)})"
        options.append((label, f"h{h}"))
    options += [("Audio only - MP3", "a_mp3"), ("Audio only - M4A", "a_m4a")]
    return {
        "kind": "video",
        "title": info.get("title") or url,
        "thumbnail": info.get("thumbnail"),
        "duration": duration,
        "uploader": info.get("uploader"),
        "options": options,
        "is_live": bool(info.get("is_live")),
    }


def fetch_info(url: str, settings, headers: dict | None = None, cookie: str = "", allow_playlist: bool = True) -> dict:
    from yt_dlp import YoutubeDL

    opts = base_opts(settings, headers, cookie)
    opts.update({"skip_download": True, "noplaylist": not allow_playlist})
    if allow_playlist:
        opts["extract_flat"] = "in_playlist"
    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # yt-dlp raises many types
        raise VideoError(_clean(e)) from e
    if not info:
        raise VideoError("No video found")
    return summarize(info, url)


def _paused_exc():
    from yt_dlp.utils import DownloadCancelled

    class Paused(DownloadCancelled):
        pass

    return Paused


def run_video(item, settings, cancel: threading.Event, limiter=None) -> str:
    """Download one video. Updates item.* live. Returns 'completed' or 'cancelled'."""
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadCancelled

    Paused = _paused_exc()
    quality = item.quality or settings["video_quality"] or "best"
    audio_only = quality in ("a_mp3", "a_m4a")
    folder = item.folder
    if settings["category_folders"]:
        folder = os.path.join(folder, "Music" if audio_only else "Video")
    os.makedirs(folder, exist_ok=True)

    headers = dict(item.headers or {})
    if item.referer:
        headers["Referer"] = item.referer
    if item.user_agent:
        headers["User-Agent"] = item.user_agent
    opts = base_opts(settings, headers, item.cookie)

    lock = threading.Lock()
    state = {"streams": {}, "expected": 0, "nstreams": 1}

    def refresh():
        streams = state["streams"]
        done = sum(s["done"] for s in streams.values())
        item.downloaded = int(done)
        if state["expected"] > 0:
            item.size = int(state["expected"])
            item.progress = min(99.9, 100.0 * done / state["expected"])
        else:
            item.size = 0
            fr = sum(s["frac"] for s in streams.values())
            item.progress = min(99.9, 100.0 * fr / max(1, state["nstreams"]))

    def hook(d):
        if cancel.is_set():
            raise Paused("paused")
        key = (d.get("info_dict") or {}).get("format_id") or d.get("filename") or "x"
        with lock:
            s = state["streams"].setdefault(key, {"done": 0, "total": 0, "frac": 0.0})
            st = d.get("status")
            if st == "downloading":
                s["done"] = d.get("downloaded_bytes") or 0
                s["total"] = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                fc, fi = d.get("fragment_count"), d.get("fragment_index")
                if fc:
                    s["frac"] = min(1.0, (fi or 0) / fc)
                elif s["total"]:
                    s["frac"] = min(1.0, s["done"] / s["total"])
            elif st == "finished":
                s["frac"] = 1.0
                s["done"] = d.get("total_bytes") or d.get("downloaded_bytes") or s["done"]
            refresh()

    def pp_hook(d):
        if d.get("status") == "started":
            item.status = "merging"

    def tmpl_title():
        return "%(title).150B"

    opts.update({
        "outtmpl": {"default": os.path.join(folder, tmpl_title() + ".%(ext)s")},
        "format": format_selector(quality),
        "format_sort": ["res", "vcodec:h264", "acodec:m4a"],
        "merge_output_format": "mp4",
        "concurrent_fragment_downloads": max(1, int(settings["video_fragments"])),
        "http_chunk_size": 10 * 1024 * 1024,
        "continuedl": True,
        "overwrites": False,
        "progress_hooks": [hook],
        "postprocessor_hooks": [pp_hook],
    })
    if audio_only:
        codec = "mp3" if quality == "a_mp3" else "m4a"
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": codec, "preferredquality": "192"}]
    limit = int(settings["speed_limit_kbps"] or 0) * 1024
    if limit:
        opts["ratelimit"] = limit

    try:
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(item.url, download=False)
            if info is None:
                raise VideoError("No video found")
            if info.get("_type") == "playlist":
                entries = [e for e in (info.get("entries") or []) if e]
                if not entries:
                    raise VideoError("Empty playlist")
                info = entries[0]
            if info.get("is_live"):
                raise VideoError("Live streams are not supported yet")
            title = info.get("title") or item.filename or "video"
            item.title = title
            item.filename = sanitize_filename(title)
            req = info.get("requested_formats") or [info]
            sizes = [_fsize(f, info.get("duration")) for f in req]
            state["nstreams"] = len(req)
            state["expected"] = sum(sizes) if all(sizes) else 0
            if any("m3u8" in str(f.get("protocol")) or "dash" in str(f.get("protocol")) for f in req) and limit:
                ydl.params["ratelimit"] = max(1, limit // max(1, int(settings["video_fragments"])))
            result = ydl.process_ie_result(info, download=True)
    except (Paused, DownloadCancelled):
        return "cancelled"
    except VideoError:
        raise
    except Exception as e:
        if cancel.is_set():
            return "cancelled"
        raise VideoError(_clean(e)) from e

    path = ""
    try:
        reqd = (result or {}).get("requested_downloads") or []
        if reqd:
            path = reqd[0].get("filepath") or ""
        if not path or not os.path.exists(path):
            path = ydl.prepare_filename(result)
    except Exception:
        pass
    if path and os.path.exists(path):
        item.path = path
        item.filename = os.path.basename(path)
        item.size = os.path.getsize(path)
        item.downloaded = item.size
        item.category = category_for(path)
    item.progress = 100.0
    return "completed"
