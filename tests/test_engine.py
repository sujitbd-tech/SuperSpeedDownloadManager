import hashlib
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rangeserver import serve  # noqa: E402
from ssdm.engine import SegmentedDownloader, TokenBucket, probe  # noqa: E402


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    root = tempfile.mkdtemp()
    src = os.path.join(root, "src")
    os.makedirs(src)
    big = os.path.join(src, "big.bin")
    with open(big, "wb") as f:
        f.write(os.urandom(64 * 1024 * 1024 + 12345))
    small = os.path.join(src, "small.bin")
    with open(small, "wb") as f:
        f.write(os.urandom(1000))
    srv, port = serve(src)
    base = f"http://127.0.0.1:{port}"

    # 1. segmented download
    out = os.path.join(root, "out")
    t = time.time()
    d = SegmentedDownloader(f"{base}/big.bin", os.path.join(out, "big.bin"), connections=16)
    assert d.run() == "completed"
    print("segmented ok %.1fs" % (time.time() - t), sha(big) == sha(os.path.join(out, "big.bin")))
    assert sha(big) == sha(os.path.join(out, "big.bin"))
    assert not os.path.exists(os.path.join(out, "big.bin.part"))

    # 2. small file
    d = SegmentedDownloader(f"{base}/small.bin", os.path.join(out, "small.bin"))
    assert d.run() == "completed" and sha(small) == sha(os.path.join(out, "small.bin"))
    print("small ok")

    # 3. pause + resume
    limiter = TokenBucket()
    limiter.set_rate(20 * 1024 * 1024)
    cancel = threading.Event()
    dest = os.path.join(out, "resume.bin")
    d = SegmentedDownloader(f"{base}/big.bin", dest, connections=8, limiter=limiter, cancel=cancel)
    threading.Timer(1.0, cancel.set).start()
    r = d.run()
    print("first run:", r, d.downloaded // 1024 // 1024, "MB")
    assert r == "cancelled" and os.path.exists(dest + ".ssdm")
    cancel2 = threading.Event()
    d2 = SegmentedDownloader(f"{base}/big.bin", dest, connections=8, cancel=cancel2)
    assert d2.run() == "completed"
    assert sha(big) == sha(dest)
    print("resume ok")

    # 4. speed limit
    limiter.set_rate(8 * 1024 * 1024)
    t = time.time()
    d = SegmentedDownloader(f"{base}/big.bin", os.path.join(out, "lim.bin"), connections=4, limiter=limiter)
    # cancel after 4 seconds, measure rate
    c = threading.Event()
    d.cancel = c
    threading.Timer(4, c.set).start()
    d.run()
    rate = d.downloaded / (time.time() - t) / 1024 / 1024
    print("limited rate %.1f MB/s (target 8)" % rate)
    assert 4 < rate < 12

    # 5. no range server -> single connection
    srv2, port2 = serve(src, no_range=True)
    info = probe(f"http://127.0.0.1:{port2}/big.bin")
    assert not info.resumable
    d = SegmentedDownloader(f"http://127.0.0.1:{port2}/big.bin", os.path.join(out, "single.bin"))
    assert d.run() == "completed" and sha(big) == sha(os.path.join(out, "single.bin"))
    print("single-connection fallback ok")

    # 6. 404
    try:
        SegmentedDownloader(f"{base}/nope.bin", os.path.join(out, "nope.bin")).run()
        raise SystemExit("expected error")
    except Exception as e:
        print("404 ->", e)
    print("ALL ENGINE TESTS PASSED")


if __name__ == "__main__":
    main()
