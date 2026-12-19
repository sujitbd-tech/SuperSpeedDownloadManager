import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rangeserver import serve  # noqa: E402
from ssdm.manager import DownloadManager  # noqa: E402
from ssdm.server import ApiServer  # noqa: E402
from ssdm.settings import Settings  # noqa: E402
from ssdm.video import ensure_ffmpeg  # noqa: E402


def wait(pred, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        if pred():
            return True
        time.sleep(0.3)
    return False


def main():
    root = tempfile.mkdtemp()
    src = os.path.join(root, "src")
    os.makedirs(src)
    with open(os.path.join(src, "file.zip"), "wb") as f:
        f.write(os.urandom(20 * 1024 * 1024))

    # make an HLS stream with ffmpeg
    ff = os.path.join(ensure_ffmpeg(), "ffmpeg")
    hls = os.path.join(src, "hls")
    os.makedirs(hls)
    subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-c:v", "libx264", "-c:a", "aac",
                    "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod",
                    os.path.join(hls, "index.m3u8")], check=True)
    srv, port = serve(src)
    base = f"http://127.0.0.1:{port}"

    s = Settings(os.path.join(root, "settings.json"))
    s["download_dir"] = os.path.join(root, "dl")
    m = DownloadManager(s, os.path.join(root, "downloads.json"))
    events = []
    m.subscribe(lambda e, i: events.append(e))

    a = m.add(f"{base}/file.zip")
    assert wait(lambda: a.status == "completed"), (a.status, a.error)
    assert a.path.endswith(os.path.join("Compressed", "file.zip")) and os.path.getsize(a.path) == 20 * 1024 * 1024
    print("http item ok ->", a.path)

    v = m.add(f"{base}/hls/index.m3u8", kind="video")
    ok = wait(lambda: v.status in ("completed", "error"), 120)
    print("video:", v.status, v.error, v.path, v.size)
    assert v.status == "completed" and os.path.getsize(v.path) > 1000
    out = subprocess.run([ff, "-v", "error", "-i", v.path, "-f", "null", "-"], capture_output=True, text=True)
    assert out.returncode == 0 and not out.stderr.strip(), out.stderr
    print("video file decodes fine")

    # persistence
    m.save()
    m2 = DownloadManager(s, os.path.join(root, "downloads.json"), run_thread=False)
    assert len(m2.items) == 2 and m2.items[0].status == "completed"
    print("persistence ok")

    # API server
    got = []
    api = ApiServer(51799, got.append, lambda: got.append("show"))
    assert api.start()

    def req(path, data=None, headers=None, method=None):
        r = urllib.request.Request(f"http://127.0.0.1:51799{path}", data=json.dumps(data).encode() if data else None,
                                   headers=headers or {}, method=method)
        try:
            return urllib.request.urlopen(r, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    assert req("/ping") == 200
    assert req("/add", {"url": "http://x/y.zip"}, {"X-SSDM": "1", "Content-Type": "application/json"}) == 200
    assert req("/add", {"url": "http://x/y.zip"}, {"Content-Type": "application/json"}) == 403
    assert req("/add", {"url": "http://x/y.zip"}, {"X-SSDM": "1", "Origin": "http://evil.com"}) == 403
    assert req("/add", {"url": "http://x/y.zip"}, {"X-SSDM": "1", "Origin": "chrome-extension://abc"}) == 200
    assert req("/add", {"url": "file:///etc/passwd"}, {"X-SSDM": "1"}) == 400
    assert len(got) == 2
    print("api security ok")
    m.shutdown()
    print("ALL MANAGER TESTS PASSED")


if __name__ == "__main__":
    main()
