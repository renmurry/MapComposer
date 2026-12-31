"""Not a pytest file: drives a running website the way a visitor does, with sheets that used to crash a 512 MB server.

    python tests/small_server.py http://127.0.0.1:8000
"""
import io
import json
import sys
import threading
import time

import numpy as np
import rasterio
import requests
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

BASE = sys.argv[1].rstrip("/")


def ortho(px=6000):
    small = np.random.default_rng(1).integers(40, 220, (3, px // 40, px // 40), dtype="uint8")
    with MemoryFile() as m:
        with m.open(driver="GTiff", width=px, height=px, count=3, dtype="uint8", crs="EPSG:32646", tiled=True, compress="DEFLATE",
                    photometric="RGB", transform=from_origin(572000, 2866000, 0.05, 0.05)) as d:
            d.write(np.kron(small, np.ones((1, 40, 40), "uint8")))
        return bytes(m.read())


def buildings(n=60_000):
    rng = np.random.default_rng(2)
    feats = []
    for i, (x, y) in enumerate(zip(94 + rng.random(n) * 0.3, 25.5 + rng.random(n) * 0.3)):
        ring = [[x, y], [x + 1e-4, y], [x + 1e-4, y + 1e-4], [x, y + 1e-4], [x, y]]
        feats.append(dict(type="Feature", properties=dict(name=f"b{i}", kind=i % 7), geometry=dict(type="Polygon", coordinates=[ring])))
    return json.dumps(dict(type="FeatureCollection", features=feats)).encode()


def wait(r, what, limit=300):
    assert r.status_code == 202, (what, r.status_code, r.text[:300])
    t = time.time()
    while time.time() - t < limit:
        s = requests.get(f"{BASE}/api/jobs/{r.json()['job']}", timeout=20).json()
        if s["state"] == "done":
            print(f"{what}: {time.time() - t:.1f} s", flush=True)
            return s["result"]
        assert s["state"] in ("queued", "running"), (what, s)
        time.sleep(0.3)
    raise AssertionError(f"{what}: no answer")


def visit(name, data):
    j = wait(requests.post(f"{BASE}/api/sessions", files=[("files", (name, io.BytesIO(data)))], timeout=60), f"{name} open")
    sid = j["session"]
    assert j["layers"], j["warnings"]
    wait(requests.post(f"{BASE}/api/sessions/{sid}/preview", json=dict(map=dict(paper="A3", layout="side_panel")), timeout=20), f"{name} preview")
    r = wait(requests.post(f"{BASE}/api/sessions/{sid}/export", json=dict(map=dict(paper="A3", layout="engineering")), timeout=20), f"{name} export A3")
    for f in r["files"]:
        got = requests.get(BASE + f["url"], timeout=60)
        assert got.status_code == 200 and got.content[:4] in (b"%PDF", b"\x89PNG"), f
        print(f"   {f['kind']}: {len(got.content) // 1024} KB", flush=True)


def main():
    print("rasterio", rasterio.__version__)
    for _ in range(120):
        try:
            if requests.get(f"{BASE}/healthz", timeout=5).ok:
                break
        except requests.RequestException:
            time.sleep(1)
    jobs = [("ortho.tif", ortho()), ("building.geojson", buildings())]
    problems, slow, stop = [], [0.0], threading.Event()

    def health():
        while not stop.wait(0.5):
            t = time.time()
            requests.get(f"{BASE}/healthz", timeout=30)
            slow[0] = max(slow[0], time.time() - t)

    def one(job):
        try:
            visit(*job)
        except Exception as e:
            problems.append(f"{job[0]}: {e!r}")
    threading.Thread(target=health, daemon=True).start()
    people = [threading.Thread(target=one, args=(j,)) for j in jobs]       # two visitors at the same time
    [p.start() for p in people]
    [p.join() for p in people]
    stop.set()
    print(f"slowest health check: {slow[0]:.2f} s")
    assert slow[0] < 5, "the host restarts a site whose health check takes longer than 5 s"
    assert not problems, problems
    print("OK")


if __name__ == "__main__":
    main()
