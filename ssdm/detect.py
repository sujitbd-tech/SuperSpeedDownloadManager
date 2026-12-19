"""Decide whether a link is a normal file or a video page / stream, and collect details."""
from __future__ import annotations

from .engine import DownloadError, probe
from .utils import filename_from_url, is_video_page_host


def analyze(url: str, settings, headers: dict | None = None, cookie: str = "", hint: str = "auto") -> dict:
    """Returns {'kind': 'http'|'video'|'playlist', ...}. Raises Exception with a readable message."""
    h = dict(headers or {})
    if cookie:
        h["Cookie"] = cookie
    low = url.lower().split("?")[0]
    if hint == "video" or low.endswith((".m3u8", ".mpd")) or (hint == "auto" and is_video_page_host(url)):
        return _video(url, settings, headers, cookie)
    proxy = settings["proxy"] or None
    try:
        info = probe(url, h, proxy, 20)
    except DownloadError as e:
        if hint == "http":
            raise
        try:
            return _video(url, settings, headers, cookie)
        except Exception:
            raise e
    ct = info.content_type.lower()
    if hint != "http" and ("text/html" in ct or "xhtml" in ct or "mpegurl" in ct or "dash+xml" in ct):
        return _video(url, settings, headers, cookie)
    return {
        "kind": "http",
        "filename": info.filename or filename_from_url(info.url),
        "size": info.size,
        "resumable": info.resumable,
        "content_type": info.content_type,
    }


def _video(url, settings, headers, cookie):
    from .video import fetch_info

    return fetch_info(url, settings, headers, cookie)
