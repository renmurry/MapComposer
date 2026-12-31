"""Drawing: nothing left in memory after a failure, big data in small memory, honest notes."""
import gc
import os
import subprocess
import sys

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import MultiPoint, Point, box

from conftest import ROOT, SAMPLES
from mapcomposer import compose as comp
from mapcomposer import core


@pytest.fixture(scope="module")
def states():
    return core.open_data(os.path.join(SAMPLES, "northeast_states"))


def test_failed_map_leaves_nothing_open(states, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("half-way")
    monkeypatch.setattr(comp, "_draw_panel", boom)
    before = len(plt.get_fignums())
    for _ in range(5):
        with pytest.raises(RuntimeError):
            core.make_map(states, core.MapRequest(), str(tmp_path / "x"), preview=True)
    assert len(plt.get_fignums()) == before


@pytest.mark.parametrize("title", [r"$\frac{1$", "Cost $5 and $6", "a_b^c $x$"])
def test_dollar_signs_are_just_text(states, tmp_path, title):
    r = core.make_map(states, core.MapRequest(title=title, paper="A4"), str(tmp_path / "x"), preview=True)
    assert os.path.getsize(r["outputs"][0]) > 5000


def notes(monkeypatch, sc, out, **kw):
    seen = {}
    real = comp._draw_panel
    monkeypatch.setattr(comp, "_draw_panel", lambda ctx, c, p: (seen.update(notes=ctx["notes"]), real(ctx, c, p)))
    core.make_map(sc, core.MapRequest(template="site_plan", paper="A4", **kw), out, preview=True)
    return " | ".join(seen["notes"])


def test_positioning_note_follows_the_choice(tmp_path, monkeypatch):
    gpd.GeoDataFrame({"n": ["A"]}, geometry=[box(608000, 2840000, 608050, 2840040)], crs=32646).to_file(tmp_path / "plot.gpkg")
    sc = core.open_data(files=[str(tmp_path / "plot.gpkg")])
    out = str(tmp_path / "o")
    assert "Positioning" not in notes(monkeypatch, sc, out)
    assert "RTK/PPK" in notes(monkeypatch, sc, out, positioning="rtk")
    assert "drone GNSS only" in notes(monkeypatch, sc, out, positioning="gnss")
    assert "ground control points, RMSE 0.04 m" in notes(monkeypatch, sc, out, positioning="gcp", rmse="0.04 m")
    with pytest.raises(ValueError, match="Positioning"):
        notes(monkeypatch, sc, out, positioning="magic")


def many_buildings(n):
    rng = np.random.default_rng(3)
    x, y = 600000 + rng.random(n) * 30000, 2830000 + rng.random(n) * 30000
    return gpd.GeoDataFrame({"kind": rng.integers(0, 5, n).astype(str), "h": rng.random(n)},
                            geometry=[box(a, b, a + 9, b + 12) for a, b in zip(x, y)], crs=32646)


def test_joined_shapes_look_like_single_shapes(tmp_path, monkeypatch):
    """Big layers are drawn as joined paths; the picture must match shape-by-shape drawing."""
    from matplotlib.image import imread
    from mapcomposer import drawing
    many_buildings(900).to_file(tmp_path / "building.gpkg")
    sc = core.open_data(files=[str(tmp_path / "building.gpkg")])
    pics = []
    for limit in (10, 10_000):
        monkeypatch.setattr(drawing, "MANY_SHAPES", limit)
        monkeypatch.setattr(comp, "MANY_SHAPES", limit)
        pics.append(imread(core.make_map(sc, core.MapRequest(paper="A4"), str(tmp_path / str(limit)), preview=True)["outputs"][0]))
    assert np.abs(pics[0] - pics[1]).mean() < 0.01


def test_strips_match_one_picture(tmp_path, monkeypatch):
    """Images are drawn in strips to save memory: no seams, no shifts."""
    from matplotlib.image import imread
    from mapcomposer import drawing
    rng = np.random.default_rng(5)
    small = rng.integers(60, 230, (3, 40, 40), dtype="uint8")
    yy, xx = np.mgrid[0:1600, 0:1600]
    a = (np.kron(small, np.ones((1, 40, 40))) * 0.5 + (xx + yy) / 3200 * 100).astype("uint8")
    f = str(tmp_path / "ortho.tif")
    with rasterio.open(f, "w", driver="GTiff", width=1600, height=1600, count=3, dtype="uint8", crs="EPSG:32646",
                       transform=from_origin(608000, 2840000, 0.1, 0.1)) as d:
        d.write(a)
    sc = core.open_data(files=[f])
    pics = []
    for size in (60_000, 10**9):
        monkeypatch.setattr(drawing, "STRIP_PIXELS", size)
        out = core.make_map(sc, core.MapRequest(paper="A4", png_dpi=200), str(tmp_path / str(size)), write_pdf=False)["outputs"][0]
        pics.append(imread(out))
    d = np.abs(pics[0] - pics[1])
    assert d.mean() < 0.001 and d.max() < 0.12


def test_odd_layers_draw(tmp_path):
    """Multi-points, too many categories, crowded labels."""
    gpd.GeoDataFrame({"n": ["a", "b"]}, geometry=[MultiPoint([(94, 25.5), (94.1, 25.6)]), MultiPoint([(94.2, 25.7)])], crs=4326).to_file(tmp_path / "multi.gpkg")
    sc = core.open_data(files=[str(tmp_path / "multi.gpkg")])
    core.make_map(sc, core.MapRequest(paper="A4"), str(tmp_path / "m"), preview=True)

    rng = np.random.default_rng(1)
    n = 3000
    g = gpd.GeoDataFrame({"name": [f"P{i}" for i in range(n)]}, geometry=[Point(*p) for p in rng.random((n, 2)) * 0.2 + (94, 25.5)], crs=4326)
    g.to_file(tmp_path / "points.gpkg")
    sc = core.open_data(files=[str(tmp_path / "points.gpkg")])
    core.set_layer(sc, "v0", role="Points", label_field="name", style_field="")
    r = core.make_map(sc, core.MapRequest(paper="A4"), str(tmp_path / "p"), preview=True)
    assert any("left off" in w for w in r["warnings"])
    core.set_layer(sc, "v0", style_field="name", classify="categories")
    with pytest.raises(ValueError, match="too many to colour"):
        core.make_map(sc, core.MapRequest(paper="A4"), str(tmp_path / "p"), preview=True)


PEAK = """
import sys, os
sys.path.insert(0, {root!r})
from mapcomposer import core
hwm = lambda k: int([l for l in open('/proc/self/status') if l.startswith(k)][0].split()[1]) / 1024
import mapcomposer.styles as st; st.load_fonts()
sc = core.open_data(files=[{path!r}])
start = hwm('VmRSS')
core.make_map(sc, core.MapRequest(paper='A3', png_dpi=200), {out!r})
print(hwm('VmHWM') - start)
"""


def peak_mb(path, out):
    env = dict(os.environ, MAPCOMPOSER_PDF_DPI="200", GDAL_CACHEMAX="32")
    r = subprocess.run([sys.executable, "-c", PEAK.format(root=ROOT, path=str(path), out=str(out))], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return float(r.stdout.split()[-1])


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a3_ortho_needs_little_memory(tmp_path):
    """The first version needed over 600 MB on top of the program for this sheet and crashed a 512 MB server."""
    f = tmp_path / "ortho.tif"
    small = np.random.default_rng(1).integers(40, 220, (3, 150, 150), dtype="uint8")
    with rasterio.open(f, "w", driver="GTiff", width=6000, height=6000, count=3, dtype="uint8", crs="EPSG:32646", tiled=True,
                       transform=from_origin(572000, 2866000, 0.05, 0.05), compress="DEFLATE", photometric="RGB") as d:
        d.write(np.kron(small, np.ones((1, 40, 40), "uint8")))
    assert peak_mb(f, tmp_path / "o") < 260


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_sixty_thousand_buildings_need_little_memory(tmp_path):
    many_buildings(60_000).to_file(tmp_path / "building.gpkg")
    assert peak_mb(tmp_path / "building.gpkg", tmp_path / "o") < 260


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_memory_stays_flat_over_many_maps(states, tmp_path):
    def rss():
        return int([x for x in open("/proc/self/status") if x.startswith("VmRSS")][0].split()[1]) / 1024
    for _ in range(4):
        core.make_map(states, core.MapRequest(paper="A4"), str(tmp_path / "x"), preview=True)
    start = rss()
    for _ in range(15):
        core.make_map(states, core.MapRequest(paper="A4"), str(tmp_path / "x"), preview=True)
    assert rss() - start < 40
