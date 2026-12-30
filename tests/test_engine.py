"""The queue and the worker: fair, bounded, and unbreakable by one bad job."""
import os
import signal
import sys
import threading
import time

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from webapp.engine import Busy, Engine

linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux servers only")


@pytest.fixture
def still():
    """An engine whose worker never starts, to look at the queue alone."""
    e = Engine(max_queue=5, max_per_visitor=3)
    e.start = lambda: None
    return e


def test_everyone_sees_their_place(still):
    jobs = [still.submit(f"s{i}", "/x", "preview", {}, who=f"v{i}") for i in range(4)]
    assert [still.status(j.id)["ahead"] for j in jobs] == [0, 1, 2, 3]
    still.running = still.queue.pop(0)
    assert still.status(jobs[1].id)["ahead"] == 1


def test_newer_preview_takes_the_place_of_the_old_one(still):
    a = still.submit("s1", "/x", "preview", {"n": 1}, who="me")
    still.submit("s2", "/x", "preview", {}, who="you")
    b = still.submit("s1", "/x", "preview", {"n": 2}, who="me")
    assert still.status(a.id)["state"] == "replaced" and still.status(b.id)["ahead"] == 0
    c = still.submit("s1", "/x", "check", {"layers": [1]}, who="me")
    assert still.submit("s1", "/x", "check", {"layers": [2]}, who="me") is c and c.body["layers"] == [1, 2]
    still.submit("s1", "/x", "preview", {"n": 3}, who="me")
    assert [q.kind for q in still.queue if q.sid == "s1"] == ["check", "preview"]   # the drawing waits for the choices


def test_limits(still):
    for i in range(3):
        still.submit(f"a{i}", "/x", "export", {}, who="greedy")
    with pytest.raises(Busy, match="already have 3"):
        still.submit("a9", "/x", "export", {}, who="greedy")
    still.submit("b", "/x", "export", {}, who="b")
    still.submit("c", "/x", "export", {}, who="c")
    with pytest.raises(Busy, match="Many people"):
        still.submit("d", "/x", "export", {}, who="d")


def ortho(path, px, bands=3):
    small = np.random.default_rng(1).integers(40, 220, (bands, px // 40, px // 40), dtype="uint8")
    with rasterio.open(path, "w", driver="GTiff", width=px, height=px, count=bands, dtype="uint8", crs="EPSG:32646", tiled=True,
                       transform=from_origin(572000, 2866000, 0.05, 0.05), compress="DEFLATE") as d:
        d.write(np.kron(small, np.ones((1, 40, 40), "uint8")))


def run(engine, folder, kind, body=None, seconds=100):
    j = engine.submit(os.path.basename(folder), str(folder), kind, body or {}, who="t")
    end = time.time() + seconds
    while time.time() < end:
        s = engine.status(j.id)
        if s["state"] in ("done", "failed"):
            return s
        time.sleep(0.05)
    raise AssertionError("no answer")


MAP = dict(map=dict(paper="A3", png_dpi=200))


def session(tmp_path, name):
    d = tmp_path / name
    (d / "data").mkdir(parents=True)
    (d / "out").mkdir()
    return d


@linux
def test_too_big_a_job_fails_alone(tmp_path):
    e = Engine(job_mb=60)
    try:
        d = session(tmp_path, "big")
        ortho(d / "data" / "ortho.tif", 6000)
        s = run(e, d, "open")
        s = run(e, d, "export", MAP) if s["state"] == "done" else s
        assert s["state"] == "failed" and "more memory than this site has" in s["error"]
        e.limits["job_mb"] = 300                       # the next job runs in a fresh worker
        assert run(e, d, "open")["state"] == "done"
        assert run(e, d, "export", MAP)["state"] == "done"
    finally:
        e.close()


@linux
def test_slow_and_killed_jobs_are_replaced(site, tmp_path):
    e = Engine(job_seconds=0.02)
    try:
        d = session(tmp_path, "s")
        ortho(d / "data" / "ortho.tif", 2000)
        s = run(e, d, "open")
        assert s["state"] == "failed" and "took longer" in s["error"]
        e.job_seconds = 60
        assert run(e, d, "open")["state"] == "done"
        t = threading.Timer(0.15, lambda: os.kill(e.proc.pid, signal.SIGKILL))   # what the system does when memory runs out
        t.start()
        s = run(e, d, "export", MAP)
        assert s["state"] == "failed" and "more memory" in s["error"]
        assert run(e, d, "preview", MAP)["state"] == "done"
    finally:
        e.close()


def test_limits_by_pixels_and_features(tmp_path):
    e = Engine(max_mpx=1, max_features=10)
    try:
        d = session(tmp_path, "s")
        ortho(d / "data" / "ortho.tif", 2000)
        gpd.GeoDataFrame({"n": range(20)}, geometry=gpd.points_from_xy(94 + np.arange(20) / 100, [25] * 20), crs=4326).to_file(d / "data" / "pts.gpkg")
        r = run(e, d, "open")["result"]
        assert r["layers"] == [] and "4 million pixels" in str(r["warnings"]) and "20 features" in str(r["warnings"])
    finally:
        e.close()


def test_class_values_stay_exact(tmp_path):
    """Smaller copies of a land-use raster must hold real class numbers, not averages of them."""
    from webapp.jobs import screen_files
    f = tmp_path / "lulc.tif"
    a = (np.indices((4000, 4000)).sum(0) % 2 * 9 + 1).astype("uint8")       # only classes 1 and 10
    with rasterio.open(f, "w", driver="GTiff", width=4000, height=4000, count=1, dtype="uint8", crs="EPSG:32646",
                       transform=from_origin(572000, 2866000, 1, 1), compress="DEFLATE", tiled=True) as d:
        d.write(a, 1)
    assert screen_files(str(tmp_path), dict(max_mpx=100, max_features=100)) == []
    with rasterio.open(f) as d:
        assert d.overviews(1)
        assert set(np.unique(d.read(1, out_shape=(500, 500)))) <= {1, 10}


def test_workers_do_not_pile_up(site):
    a, b = site.sample(), site.sample("kohima_terrain")
    pids = set()
    for sid in (a, b, a, b):
        site.ok(site.draw(sid, paper="A4"))
        pids.add(site.server.engine.proc.pid)
    if sys.platform.startswith("linux"):
        assert len(pids) == 4
        gone = [p for p in pids if p != site.server.engine.proc.pid]
        assert not any(os.path.exists(f"/proc/{p}") for p in gone)


def test_memory_errors_are_recognised():
    from webapp.jobs import _out_of_memory
    gdal = RuntimeError("Read failed. See previous exception for details.")
    gdal.__cause__ = RuntimeError("gdalrasterblock.cpp, 1064: cannot allocate 65536 bytes")
    for e in (MemoryError(), RuntimeError("std::bad_alloc"), gdal):
        assert _out_of_memory(e)
    assert not _out_of_memory(ValueError("Scale must be a number"))


def test_unchecked_gdal_reads_nothing(tmp_path, monkeypatch):
    """If a driver nobody has looked at is active, the worker refuses to work (fail closed)."""
    from webapp import jobs
    monkeypatch.setattr(jobs, "OPEN_DOORS", ["NEW"])
    d = session(tmp_path, "s")

    class Conn:
        sent = []
        asks = iter([("open", str(d), {})])

        def recv(self):
            try:
                return next(self.asks)
            except StopIteration:
                raise EOFError

        def send(self, x):
            self.sent.append(x)
    jobs.serve(Conn(), {})
    assert Conn.sent[0][0] == "broken" and "nobody has checked" in Conn.sent[0][1]
