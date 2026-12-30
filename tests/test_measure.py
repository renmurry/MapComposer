"""Areas, lengths and projections must be true, whatever coordinate system the data comes in."""
import geopandas as gpd
import numpy as np
import pytest
import rasterio
from pyproj import CRS, Geod
from rasterio.transform import from_origin
from shapely.geometry import box

from conftest import SAMPLES
from mapcomposer import core
from mapcomposer.compose import compose
from mapcomposer.projection import measures_true, pick_map_crs, stretch

KOHIMA = (94.1, 25.67)
PLOT = box(608000, 2840000, 608100, 2840100)          # exactly 100 m x 100 m in UTM 46N


def site_plan(tmp_path, gdf, name="plot"):
    f = tmp_path / f"{name}.gpkg"
    gdf.to_file(f)
    sc = core.open_data(files=[str(f)])
    core.set_layer(sc, "v0", role="Boundary")
    return sc, compose(core.make_job(sc, core.MapRequest(template="site_plan", paper="A4"), str(tmp_path / "out")), preview=True)


@pytest.mark.parametrize("epsg", [32646, 3857, 3395, 6933, 4326, 7755, 32647])
def test_plot_area_is_true_in_any_crs(tmp_path, epsg):
    g = gpd.GeoDataFrame({"name": ["A"]}, geometry=[PLOT], crs=32646).to_crs(epsg)
    sc, r = site_plan(tmp_path, g)
    assert r["plots"][0]["area"] == pytest.approx(10_000, rel=0.01)
    assert r["plots"][0]["perimeter"] == pytest.approx(400, rel=0.01)
    assert "Mercator" not in r["crs"] or "UTM" in r["crs"]


def test_web_mercator_is_explained(tmp_path):
    g = gpd.GeoDataFrame({"name": ["A"]}, geometry=[PLOT], crs=32646).to_crs(3857)
    sc, r = site_plan(tmp_path, g)
    assert "stretches lengths here by about 11%" in core.quality_text(sc)
    assert r["crs"] == "WGS 84 / UTM zone 46N"


def test_web_mercator_raster(tmp_path):
    """A Google-style ortho: map in UTM, and the pixel size printed is the real one on the ground."""
    x, y = gpd.GeoSeries([PLOT], crs=32646).to_crs(3857).iloc[0].bounds[::3]
    f = str(tmp_path / "ortho.tif")
    with rasterio.open(f, "w", driver="GTiff", width=300, height=300, count=3, dtype="uint8", crs="EPSG:3857",
                       transform=from_origin(x, y, 0.5, 0.5)) as d:
        d.write(np.random.default_rng(1).integers(0, 255, (3, 300, 300), dtype="uint8"))
    sc = core.open_data(files=[f])
    assert sc["rasters"][0]["layer"].res_m == pytest.approx(0.5 / 1.112, rel=0.01)
    crs, note = pick_map_crs(sc["rasters"], [])
    assert crs.to_epsg() == 32646 and "11%" in note


def test_good_projections_are_kept():
    for epsg in (32646, 32647, 24379):
        assert measures_true(CRS.from_epsg(epsg), KOHIMA), epsg
    for epsg in (3857, 3395, 6933, 4326, 2263):
        assert not measures_true(CRS.from_epsg(epsg), KOHIMA), epsg
    assert stretch(CRS.from_epsg(3857), *KOHIMA) == pytest.approx(0.115, abs=0.005)


def test_state_areas_match_the_globe():
    sc = core.open_data(f"{SAMPLES}/northeast_states")
    g = sc["vectors"][0]["layer"].gdf
    crs, _ = pick_map_crs([], sc["vectors"])
    geod = Geod(ellps="WGS84")
    for shape, area in zip(g.to_crs(4326).geometry, g.to_crs(crs).area):
        assert area == pytest.approx(abs(geod.geometry_area_perimeter(shape)[0]), rel=0.006)


def test_stray_point_does_not_move_the_zone(tmp_path):
    g = gpd.GeoDataFrame({"n": range(6)}, geometry=gpd.points_from_xy([94.1, 94.11, 94.12, 94.13, 94.1, 0], [25.6, 25.61, 25.62, 25.63, 25.65, 0]), crs=4326)
    g.to_file(tmp_path / "pts.gpkg")
    sc = core.open_data(files=[str(tmp_path / "pts.gpkg")])
    assert pick_map_crs([], sc["vectors"])[0].to_epsg() == 32646


def test_very_wide_map_says_so(tmp_path):
    g = gpd.GeoDataFrame({"n": [1, 2, 3]}, geometry=[box(68, 8, 70, 10), box(80, 20, 82, 22), box(95, 26, 97, 28)], crs=4326)
    g.to_file(tmp_path / "india.gpkg")
    sc = core.open_data(files=[str(tmp_path / "india.gpkg")])
    r = core.make_map(sc, core.MapRequest(template="admin_map", paper="A4"), str(tmp_path / "o"), preview=True)
    assert any("very wide area" in w for w in r["warnings"])


def test_utm_numbers_labelled_as_latlong(tmp_path):
    """UTM metres pretending to be lat/long: the check says it is wrong, and the map stops with a plain message."""
    gpd.GeoDataFrame({"n": [1]}, geometry=[PLOT], crs=4326).to_file(tmp_path / "wrong.gpkg")
    sc = core.open_data(files=[str(tmp_path / "wrong.gpkg")])
    assert sc["quality"]["counts"]["error"] >= 1
    assert "outside the range of lat/long" in core.quality_text(sc)
    with pytest.raises(ValueError, match="do not fit their coordinate system"):
        core.make_map(sc, core.MapRequest(), str(tmp_path / "o"), preview=True)
