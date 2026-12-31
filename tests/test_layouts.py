"""The ten layouts: nothing overlaps, nothing is cut off, and the user's changes do what they say."""
import csv
import json
import os
import re

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from conftest import SAMPLES
from mapcomposer import core, layouts
from mapcomposer.elements import Pen

LONG = ("Land use and land cover of the greater Kohima municipal area with ward boundaries, main roads, streams and "
        "public buildings, compared between the survey of 2016 and the drone survey of December 2026")
IDS = list(layouts.LAYOUTS)


@pytest.fixture(scope="session")
def stress(tmp_path_factory):
    """A 24-class raster with long class names, a 40-ward layer and a photo, all over one area."""
    d = tmp_path_factory.mktemp("stress")
    tr = from_origin(572000, 2843000, 20, 20)
    a = np.add.outer(np.arange(200) // 20, np.arange(300) // 20) % 24 + 1
    with rasterio.open(d / "lulc_2026.tif", "w", driver="GTiff", width=300, height=200, count=1, dtype="uint8",
                       crs="EPSG:32646", transform=tr, nodata=0) as f:
        f.write(a.astype("uint8"), 1)
    with open(d / "lulc_2026.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["value", "name"])
        for i in range(1, 25):
            w.writerow([i, f"Class {i:02d} mixed built-up, open forest and terraced farmland" if i % 3 else f"Forest {i}"])
    wards = [box(572000 + c * 750, 2843000 - (r + 1) * 800, 572000 + (c + 1) * 750, 2843000 - r * 800) for r in range(5) for c in range(8)]
    gpd.GeoDataFrame({"WARD_NAME": [f"Ward {i + 1} Upper and Lower Colony" for i in range(40)]}, geometry=wards,
                     crs="EPSG:32646").to_file(d / "wards.gpkg")
    return str(d)


@pytest.fixture(scope="session")
def ortho(tmp_path_factory):
    d = tmp_path_factory.mktemp("ortho")
    rng = np.random.default_rng(1)
    with rasterio.open(d / "ortho.tif", "w", driver="GTiff", width=400, height=300, count=3, dtype="uint8",
                       crs="EPSG:32646", transform=from_origin(572000, 2843000, 0.5, 0.5)) as f:
        f.write(rng.integers(40, 220, (3, 300, 400)).astype("uint8"))
    gpd.GeoDataFrame({"name": ["Plot 7"]}, geometry=[box(572060, 2842900, 572130, 2842960)], crs="EPSG:32646").to_file(d / "plot_boundary.gpkg")
    return str(d)


def draw(folder, out, monkeypatch=None, texts=None, **kw):
    """Compose a preview; with `texts`, also collect every piece of text each part drew, as page fractions."""
    if texts is not None:
        run = Pen.run

        def spy(self):
            fig = self.pg.fig
            before = len(fig.texts)
            run(self)
            r = fig.canvas.get_renderer()
            inv = fig.transFigure.inverted()
            for t in fig.texts[before:]:
                b = t.get_window_extent(r).transformed(inv)
                texts.append((self.el, t.get_text(), b.x0, 1 - b.y1, b.x1, 1 - b.y0))
            return self
        monkeypatch.setattr(Pen, "run", spy)
    sc = core.open_data(folder)
    kw.setdefault("theme", "")
    return core.make_map(sc, core.MapRequest(**kw), str(out), preview=True)


def check(r, texts):
    parts = {e["id"]: e["box"] for e in r["elements"] if e["shown"]}
    for el, (x, y, w, h) in parts.items():
        assert x >= -1e-6 and y >= -1e-6 and x + w <= 1.00001 and y + h <= 1.00001, f"{el} leaves the page"
    names = [n for n in parts if n != "map"]
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            A, B = parts[a], parts[b]
            ox = min(A[0] + A[2], B[0] + B[2]) - max(A[0], B[0])
            oy = min(A[1] + A[3], B[1] + B[3]) - max(A[1], B[1])
            assert ox < 0.002 or oy < 0.002, f"{a} and {b} overlap"
    for el, s, x0, y0, x1, y1 in texts:
        x, y, w, h = parts[el]
        assert x0 > x - 0.006 and x1 < x + w + 0.006 and y0 > y - 0.006 and y1 < y + h + 0.006, f"{el}: '{s}' leaves its box"


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
@pytest.mark.parametrize("lid", IDS)
def test_samples_fit(lid, orientation, tmp_path, monkeypatch):
    for sample, paper in (("northeast_states", "A4"), ("nagaland_network", "A3"), ("kohima_terrain", "A2")):
        texts = []
        with monkeypatch.context() as m:
            r = draw(os.path.join(SAMPLES, sample), tmp_path / sample, m, texts, layout=lid, paper=paper, orientation=orientation,
                     subtitle="Kohima district, Nagaland")
        check(r, texts)
        shown = {e["id"] for e in r["elements"] if e["shown"]}
        assert {"title", "map", "legend", "scale", "north", "credit"} <= shown       # what every map must carry
        assert not r["warnings"] or sample == "kohima_terrain"


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
@pytest.mark.parametrize("lid", IDS)
def test_long_title_and_long_legend_fit(lid, orientation, stress, tmp_path, monkeypatch):
    for paper in ("A4", "A1"):
        texts = []
        with monkeypatch.context() as m:
            r = draw(stress, tmp_path / paper, m, texts, layout=lid, paper=paper, orientation=orientation, template="thematic",
                     title=LONG, subtitle=LONG, source="Drone survey " * 8)
        check(r, texts)
        said = " ".join(t[1] for t in texts if t[0] == "title" and t[1] != "TITLE").lower()
        assert said.split()[0] == "land" and said.split()[-1] == "2026"              # the whole title is there
        n = sum(1 for t in texts if t[0] == "legend" and re.match(r"(Class|Forest) \d", t[1]))
        assert n == 24 or any("Legend" in w for w in r["warnings"])                   # every class, or a plain warning


@pytest.mark.parametrize("lid", IDS)
def test_photo_background(lid, ortho, tmp_path, monkeypatch):
    texts = []
    r = draw(ortho, tmp_path / "o", monkeypatch, texts, layout=lid, template="site_plan")
    check(r, texts)
    mx, my, mw, mh = r["elements"][0]["box"]
    for e in r["elements"][1:]:
        if e["shown"]:
            x, y, w, h = e["box"]
            if x < mx + mw - 0.002 and x + w > mx + 0.002 and y < my + mh - 0.002 and y + h > my + 0.002:
                assert e["bg"] != "none", f"{e['id']} has no background on the photo"


def _parts(r):
    return {e["id"]: e for e in r["elements"]}


def test_user_changes(tmp_path):
    d = os.path.join(SAMPLES, "northeast_states")
    base = _parts(draw(d, tmp_path / "a", layout="side_panel"))
    key = base["legend"]["items"][0]["key"]
    ed = {"legend": {"heading": "States", "labels": {key: "State border"}, "x": 0.1, "y": 0.7, "w": 0.2, "h": 0.1},
          "stats": {"hidden": True}, "title": {"text": "North East India, {paper}", "size": 1.5, "color": "#8b2e16", "bg": "none"},
          "north": {"variant": "rose"}, "map": {"grid": False}}
    r = _parts(draw(d, tmp_path / "b", layout="side_panel", edits=ed))
    assert r["legend"]["box"] == [0.1, 0.7, 0.2, 0.1] and r["legend"]["moved"]
    assert r["legend"]["heading"] == "States" and r["legend"]["items"][0]["label"] == "State border"
    assert not r["stats"]["shown"]
    assert r["title"]["text"] == "North East India, A3" and r["title"]["color"] == "#8b2e16" and r["title"]["bg"] == "none"
    assert r["north"]["variant"] == "rose" and r["map"]["grid"] is False
    assert r["map"]["box"] == base["map"]["box"]                                      # moving parts leaves the map alone
    assert _parts(draw(d, tmp_path / "c", layout="side_panel", edits={})) == base     # no edits = the original layout


def test_a_hidden_part_can_come_back(tmp_path):
    d = os.path.join(SAMPLES, "northeast_states")
    for lid in IDS:
        off = [e["id"] for e in draw(d, tmp_path / "x", layout=lid)["elements"] if not e["shown"] and not e.get("empty")]
        r = draw(d, tmp_path / "y", layout=lid, edits={i: {"hidden": False} for i in off})
        back = {e["id"] for e in r["elements"] if e["shown"]} | {e["id"] for e in r["elements"] if e.get("dropped")}
        assert set(off) <= back, lid


@pytest.mark.parametrize("lid", IDS)
def test_frame_and_grid_make_room(lid, tmp_path, monkeypatch):
    for ori, W, H in (("landscape", 420, 297), ("portrait", 297, 420)):
        texts = []
        with monkeypatch.context() as m:
            r = draw(os.path.join(SAMPLES, "northeast_states"), tmp_path / ori, m, texts, layout=lid, orientation=ori,
                     edits={"page": {"frame": "ornate"}, "map": {"grid": True}})
        check(r, texts)
        if layouts.LAYOUTS[lid]["id"] != "atlas_plate":                               # that one is drawn for this frame
            for e in r["elements"]:
                if e["shown"]:
                    x, y, w, h = e["box"]
                    assert min(x * W, y * H, (1 - x - w) * W, (1 - y - h) * H) > 12.4, e["id"]


def test_edits_are_cleaned():
    c = layouts.clean_edits({"title": {"x": 0.9, "y": -3, "w": 0.4, "h": 0.1, "size": 99, "color": "red;}", "font": "Comic"},
                             "legend": {"x": 0.1, "w": 0.2}, "wizard": {"x": 1}, "page": {"frame": "ornate", "bg": "#FFFFFF"},
                             "map": {"w": float("nan")}, "north": "up"})
    assert c == {"title": {"x": 0.6, "y": 0.0, "w": 0.4, "h": 0.1, "size": 4.0}, "page": {"frame": "ornate", "bg": "#ffffff"}}
    assert layouts.clean_edits(["no"]) == {}


def test_preview_and_export_match(tmp_path):
    """Same boxes and same line breaks, whatever the resolution."""
    from PIL import Image
    d = os.path.join(SAMPLES, "northeast_states")
    sc = core.open_data(d)
    req = core.MapRequest(layout="big_title", theme="", title=LONG[:90], png_dpi=180)
    a = core.make_map(sc, req, str(tmp_path / "p"), preview=True)
    b = core.make_map(sc, req, str(tmp_path / "e"), write_pdf=False)
    assert a["elements"] == b["elements"] and a["scale"] == b["scale"]
    A = Image.open(a["outputs"][0]).convert("L").resize((420, 297), Image.BOX)
    B = Image.open(b["outputs"][0]).convert("L").resize((420, 297), Image.BOX)
    diff = np.abs(np.asarray(A, float) - np.asarray(B, float))
    assert diff.mean() < 1.5 and (diff > 90).mean() < 0.001


def test_layouts_offered():
    o = core.options()
    fresh = json.loads(json.dumps(layouts.choices()))
    assert {k: o[k] for k in fresh} == fresh, "a layout changed: run python -m mapcomposer.layouts"
    assert len(o["layouts"]) == 10 and o["default_layout"] in IDS
    for l in o["layouts"]:
        assert {"map", "boxes"} <= set(l["thumbs"]["portrait"]) and l["name"] and l["about"]
    info = core.describe(core.open_data(os.path.join(SAMPLES, "kohima_terrain")))
    assert info["suggested_layouts"] and info["suggested_layouts"][0]["why"].startswith("Suits")
