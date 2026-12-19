"""Small helpers shared by the whole app (no Qt imports here)."""
from __future__ import annotations

import os
import re
import sys
import urllib.parse
from pathlib import Path

APP_NAME = "Super Speed Download Manager"
APP_VERSION = "1.0.0"
API_PORT = 51730


def app_dir() -> Path:
    """Per-user data folder (settings, download list, ffmpeg copy)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    p = Path(base) / "SuperSpeedDM"
    p.mkdir(parents=True, exist_ok=True)
    return p


def resource_path(rel: str) -> Path:
    """Path to a bundled resource, works from source and from a PyInstaller build."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return Path(__file__).resolve().parents[1] / rel


# --------------------------------------------------------------------------- formatting
def human_size(n) -> str:
    if n is None or n < 0:
        return "-"
    n = float(n)
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit in ("KB", "MB") else f"{n:.2f} {unit}"
    return "-"


def human_speed(bps) -> str:
    if not bps or bps < 1:
        return ""
    return human_size(bps) + "/s"


def human_eta(sec) -> str:
    if sec is None or sec <= 0 or sec > 60 * 60 * 24 * 30:
        return ""
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


# --------------------------------------------------------------------------- categories
CATEGORIES = {
    "Video": {"mp4", "mkv", "avi", "mov", "wmv", "flv", "webm", "m4v", "mpg", "mpeg", "3gp", "ts", "m3u8", "mpd"},
    "Music": {"mp3", "m4a", "aac", "flac", "wav", "ogg", "opus", "wma", "amr"},
    "Documents": {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "epub", "mobi", "csv", "rtf", "odt"},
    "Compressed": {"zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "img", "tgz"},
    "Programs": {"exe", "msi", "apk", "dmg", "deb", "rpm", "appx", "msix", "bat", "jar"},
    "Images": {"jpg", "jpeg", "png", "gif", "webp", "bmp", "svg", "tiff", "ico", "heic"},
}
CATEGORY_NAMES = list(CATEGORIES) + ["Other"]
ALL_FILE_EXTS = set().union(*CATEGORIES.values())


def category_for(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower().lstrip(".")
    for name, exts in CATEGORIES.items():
        if ext in exts:
            return name
    return "Other"


# --------------------------------------------------------------------------- file names
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def sanitize_filename(name: str, default: str = "download") -> str:
    name = urllib.parse.unquote(name or "")
    name = _INVALID.sub("_", name).strip(" .")
    if not name:
        name = default
    stem, ext = os.path.splitext(name)
    if stem.upper() in _RESERVED:
        stem = "_" + stem
    if len(stem) > 150:
        stem = stem[:150]
    return stem + ext


def filename_from_cd(cd: str) -> str:
    if not cd:
        return ""
    m = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", cd, re.I)
    if m:
        enc = m.group(1) or "utf-8"
        try:
            return urllib.parse.unquote(m.group(2).strip().strip('"'), encoding=enc)
        except Exception:
            pass
    m = re.search(r'filename\s*=\s*"([^"]+)"', cd, re.I) or re.search(r"filename\s*=\s*([^;]+)", cd, re.I)
    if m:
        name = m.group(1).strip()
        try:  # requests decodes headers as latin-1; most servers send UTF-8
            name = name.encode("latin-1").decode("utf-8")
        except Exception:
            pass
        return name
    return ""


def filename_from_url(url: str) -> str:
    path = urllib.parse.urlparse(url).path
    name = urllib.parse.unquote(os.path.basename(path.rstrip("/")))
    return name or "download"


def unique_path(path: str, reserved=()) -> str:
    reserved = set(reserved)

    def taken(p):
        return os.path.exists(p) or os.path.exists(p + ".part") or p in reserved

    if not taken(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 1
    while taken(f"{stem} ({i}){ext}"):
        i += 1
    return f"{stem} ({i}){ext}"


# --------------------------------------------------------------------------- URLs
_URL_RE = re.compile(r"^https?://[^\s]+$", re.I)
_VIDEO_HOST_RE = re.compile(
    r"(^|\.)(youtube\.com|youtu\.be|facebook\.com|fb\.watch|instagram\.com|tiktok\.com|twitter\.com|x\.com|"
    r"vimeo\.com|dailymotion\.com|twitch\.tv|reddit\.com|bilibili\.com|soundcloud\.com|streamable\.com|"
    r"ok\.ru|vk\.com|rumble\.com|pinterest\.com|likee\.video|odysee\.com|bitchute\.com)$",
    re.I,
)


def is_url(s: str) -> bool:
    return bool(_URL_RE.match((s or "").strip()))


def is_video_page_host(url: str) -> bool:
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except Exception:
        return False
    return bool(_VIDEO_HOST_RE.search(host))


def looks_downloadable(url: str) -> bool:
    """Used by the clipboard monitor: is this link worth offering to download?"""
    if not is_url(url):
        return False
    if is_video_page_host(url):
        return True
    path = urllib.parse.urlparse(url).path.lower()
    ext = os.path.splitext(path)[1].lstrip(".")
    return ext in ALL_FILE_EXTS


def expand_pattern(text: str, limit: int = 5000) -> list[str]:
    """Expand one [001-100] style range in a URL: img[01-03].jpg -> img01.jpg, img02.jpg, img03.jpg"""
    m = re.search(r"\[(\d+)-(\d+)\]", text)
    if not m:
        return [text]
    a, b = m.group(1), m.group(2)
    lo, hi = int(a), int(b)
    if hi < lo or hi - lo + 1 > limit:
        return [text]
    width = len(a) if a.startswith("0") else 0
    out = []
    for i in range(lo, hi + 1):
        out.append(text[: m.start()] + str(i).zfill(width) + text[m.end():])
    return out


def parse_url_lines(blob: str) -> list[str]:
    urls = []
    for line in (blob or "").splitlines():
        line = line.strip()
        if not line:
            continue
        for u in expand_pattern(line):
            if is_url(u):
                urls.append(u)
    return urls
