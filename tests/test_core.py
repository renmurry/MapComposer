"""The shared core on the bundled public sample data (no window, no web server)."""
import os
import subprocess
import sys

import geopandas as gpd
import numpy as np
import rasterio
from shapely.geometry import box, Polygon

from conftest import SAMPLES, ROOT
from mapcomposer import core


def test_samples_compose(tmp_path):
    expected = {"northeast_states": "admin_map", "nagaland_network": "network", "kohima_terrain": "terrain"}
    for name, template in expected.items():
        sc = core.open_data(os.path.join(SAMPLES, name))
        info = core.describe(sc)
        assert info["suggested"][0] == template, name
        assert sc["quality"]["counts"]["error"] == 0, core.quality_text(sc)
        r = core.make_map(sc, core.MapRequest(png_dpi=72), str(tmp_path / name))
        assert [os.path.splitext(p)[1] for p in r["outputs"]] == [".pdf", ".png"]
        assert all(os.path.getsize(p) > 5000 for p in r["outputs"])


def test_user_choices(tmp_path):
    sc = core.open_data(os.path.join(SAMPLES, "northeast_states"))
    core.set_layer(sc, "v0", style_field="area_km2", classify="quantile", classes=4, label_field="state_name")
    r = core.make_map(sc, core.MapRequest(template="admin_map", theme="night", title="North East India",
                                          paper="A4", orientation="portrait", png_dpi=72),
                      str(tmp_path / "ne"), write_pdf=False)
    assert os.path.getsize(r["outputs"][0]) > 5000
    for bad in (dict(role="Wizard"), dict(style_field="nope")):
        try:
            core.set_layer(sc, "v0", **bad)
            assert False, bad
        except ValueError:
            pass


def test_quality_finds_problems(tmp_path):
    U = "EPSG:32646"; x0, y0 = 572000, 2866100
    geoms = [box(x0, y0 - 50, x0 + 45, y0), Polygon([(x0, y0), (x0 + 40, y0 - 40), (x0 + 40, y0), (x0, y0 - 40)])]
    geoms.append(geoms[0])
    gpd.GeoDataFrame({"WARD": ["A", "B", "C"], "note": [None, None, None]}, geometry=geoms, crs=U).to_file(tmp_path / "wards.shp")
    with rasterio.open(tmp_path / "nocrs.tif", "w", driver="GTiff", width=20, height=20, count=1, dtype="uint8") as d:
        d.write(np.ones((1, 20, 20), "uint8"))
    q = core.open_data(str(tmp_path))["quality"]
    msgs = " | ".join(f"{f['level']}:{f['message']}" for f in q["findings"])
    assert "error:No coordinate system" in msgs
    assert "repaired" in msgs and "exact copies" in msgs and "Completely empty field(s): note" in msgs


def test_core_needs_no_window():
    code = ("import sys; import mapcomposer.core, webapp.server; "
            "assert not any(m.startswith('PySide6') for m in sys.modules), 'Qt was imported'")
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)
