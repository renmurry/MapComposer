"""Uploaded files must never make the server open anything else: not its own files, not its network."""
import http.server
import io
import os
import sqlite3
import subprocess
import sys
import threading
import zipfile

import geopandas as gpd
import numpy as np
import pytest
import rasterio
import rasterio.transform
from shapely.geometry import Point

from conftest import ROOT, SAMPLES

DEM = os.path.join(SAMPLES, "kohima_terrain", "kohima_dem.tif")


def vrt(source, w=400, h=400):
    return f"""<VRTDataset rasterXSize="{w}" rasterYSize="{h}"><SRS>EPSG:32646</SRS><GeoTransform>572000,10,0,2866000,0,-10</GeoTransform>
<VRTRasterBand dataType="Int16" band="1"><SimpleSource><SourceFilename relativeToVRT="0">{source}</SourceFilename><SourceBand>1</SourceBand>
</SimpleSource></VRTRasterBand></VRTDataset>""".encode()


def ogr_vrt(source, layer):
    return f"""<OGRVRTDataSource><OGRVRTLayer name="peek"><SrcDataSource relativeToVRT="0">{source}</SrcDataSource><SrcLayer>{layer}</SrcLayer>
<GeometryType>wkbPoint</GeometryType><LayerSRS>EPSG:4326</LayerSRS><GeometryField encoding="PointFromColumns" x="x" y="y"/>
</OGRVRTLayer></OGRVRTDataSource>""".encode()


@pytest.fixture
def secret(tmp_path):
    f = tmp_path / "secret.csv"
    f.write_text("x,y,secret\n94.1,25.6,CANARY\n94.2,25.7,CANARY\n")
    return f


@pytest.fixture
def listener():
    """A little server on the private network that notes every visit."""
    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200); self.end_headers()
        do_HEAD = do_GET

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", hits
    s.shutdown()


def test_disguised_files_open_nothing(site, secret):
    j = site.ok(site.upload(
        ("a.vrt", vrt(DEM)), ("b.tif", vrt(DEM)), ("c.img", vrt(DEM)), ("d.gml", ogr_vrt(f"CSV:{secret}", "secret")),
        ("e.kml", ogr_vrt(f"CSV:{secret}", "secret")), ("f.geojson", ogr_vrt(f"CSV:{secret}", "secret"))))
    assert j["layers"] == []
    assert "a VRT only points at other files" in " ".join(j["warnings"])
    assert "CANARY" not in str(j)


def test_disguised_files_reach_no_address(site, listener):
    base, hits = listener
    wms = f"<GDAL_WMS><Service name='TMS'><ServerUrl>{base}/${{z}}/${{x}}/${{y}}.png</ServerUrl></Service><DataWindow/></GDAL_WMS>"
    wfs = f"<OGRWFSDataSource><URL>{base}/wfs</URL></OGRWFSDataSource>"
    gml = (f'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs" xmlns:gml="http://www.opengis.net/gml" '
           f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://x {base}/wfs?SERVICE=WFS&amp;VERSION=1.1.0'
           f'&amp;REQUEST=DescribeFeatureType&amp;TYPENAME=a"><gml:featureMember><a><g><gml:Point srsName="EPSG:4326"><gml:pos>25 94</gml:pos>'
           f'</gml:Point></g></a></gml:featureMember></wfs:FeatureCollection>')
    site.ok(site.upload(("a.tif", vrt(f"/vsicurl/{base}/x.tif")), ("b.tif", wms.encode()), ("c.gml", wfs.encode()), ("d.gml", gml.encode()),
                        ("e.gml", ogr_vrt(f"/vsicurl/{base}/x.tif", "x"))))
    assert hits == []


def test_disguised_files_after_a_reprojection(tmp_path):
    """GDAL switches the VRT driver back on by itself once a map was reprojected. The files must stay shut even then."""
    code = f"""
import os, sys
from webapp import jobs, lockdown
import rasterio
from rasterio.vrt import WarpedVRT
with rasterio.open({DEM!r}) as r, WarpedVRT(r, crs="EPSG:3857") as w:
    w.read(1)
assert "VRT" in lockdown.unexpected_drivers(), "GDAL no longer does this, so this test can go"
notes = jobs.screen_files(sys.argv[1], dict(max_mpx=200, max_features=1000))
print(len(notes), os.listdir(sys.argv[1]))
"""
    for name in ("b.tif", "c.img", "d.png", "e.tif.ovr"):
        (tmp_path / name).write_bytes(b"\n" + vrt(DEM))
    env = {k: v for k, v in os.environ.items() if k not in ("GDAL_SKIP", "OGR_SKIP")}
    r = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.stdout.strip() == "4 []", r.stdout + r.stderr


def small_tif(path, n, value):
    with rasterio.open(path, "w", driver="GTiff", width=n, height=n, count=1, dtype="uint8", crs="EPSG:32646",
                       transform=rasterio.transform.from_origin(5e5, 2.8e6, 1, 1)) as w:
        w.write(np.full((1, n, n), value, "uint8"))
    return path


def test_pictures_borrowed_from_another_file(site, tmp_path):
    """A TIFF may name another file as its small-scale copy: in a side file, inside itself, or in its overview file."""
    other = small_tif(tmp_path / "other.tif", 512, 200)
    side = f'<PAMDataset><Metadata domain="OVERVIEWS"><MDI key="OVERVIEW&#95;FILE">{other}</MDI></Metadata></PAMDataset>'.encode()
    a, b = small_tif(tmp_path / "a.tif", 1024, 10).read_bytes(), small_tif(tmp_path / "b.tif", 1024, 10)
    with rasterio.open(b, "r+") as r:
        r.update_tags(ns="OVERVIEWS", OVERVIEW_FILE=str(other))
    ovr = small_tif(tmp_path / "half.tif", 512, 11).read_bytes()
    for files in ([("a.tif", a), ("a.tif.aux.xml", side)], [("b.tif", b.read_bytes())]):
        j = site.ok(site.upload(*files))
        assert j["layers"] == [] and "takes part of its picture from another file" in " ".join(j["warnings"])
    j = site.ok(site.upload(("c.tif", a), ("c.tif.ovr", ovr), ("c.tif.ovr.aux.xml", side)))
    assert [x["name"] for x in j["layers"]] == ["c"] and "c.tif.ovr was left out" in " ".join(j["warnings"])


def test_mapinfo_table_that_points_at_others(site, tmp_path):
    gdf = gpd.GeoDataFrame({"Table": ["../other/private.tab"]}, geometry=[Point(94, 25)], crs=4326)
    gdf.to_file(tmp_path / "index.tab", driver="MapInfo File")
    files = {f"index{e}": (tmp_path / f"index{e}").read_bytes() for e in (".tab", ".dat", ".map", ".id")}
    assert len(site.ok(site.upload(*files.items()))["layers"]) == 1
    files["index.tab"] += b'begin_metadata\n"\\IsSeamless" = "TRUE"\nend_metadata\n'
    j = site.ok(site.upload(*files.items()))
    assert j["layers"] == [] and "points at other tables" in " ".join(j["warnings"])


def test_a_half_read_upload_is_never_opened(site):
    """If the first look at an upload is cut short, its files were not all checked, so nothing may use them."""
    sid = site.sample("northeast_states")
    os.remove(os.path.join(site.server.WORKDIR, sid, "notes.json"))
    site.server.engine._stop_worker()
    state, error = site.wait(site.draw(sid))
    assert state == "failed" and "not read to the end" in error


def test_geopackage_with_a_trapdoor(site, secret, tmp_path):
    """A virtual table inside a GeoPackage can read any text file on the server."""
    good = tmp_path / "good.gpkg"
    gpd.GeoDataFrame({"n": ["a"]}, geometry=[Point(94, 25)], crs=4326).to_file(good, layer="t")
    files = []
    for i, start in enumerate(("CREATE VIRTUAL TABLE v USING ", "CREATE /* x */ VIRTUAL -- y\n TABLE v USING ")):
        f = tmp_path / f"evil{i}.gpkg"
        f.write_bytes(good.read_bytes())
        c = sqlite3.connect(f)
        c.execute("PRAGMA writable_schema=ON")
        c.execute("INSERT INTO sqlite_master(type,name,tbl_name,rootpage,sql) VALUES('table','v','v',0,?)", (start + f"VirtualText('{secret}','UTF-8',1)",))
        c.execute("INSERT INTO gpkg_contents(table_name,data_type,identifier,srs_id) VALUES('v','attributes','v',4326)")
        c.commit(); c.close()
        files.append((f.name, f.read_bytes()))
    j = site.ok(site.upload(*files, ("good.gpkg", good.read_bytes()), ("renamed.geojson", files[0][1])))
    assert [x["name"] for x in j["layers"]] == ["good"]
    assert "CANARY" not in str(j) and str(j["warnings"]).count("reads other files") == 3


def test_ordinary_formats_still_work(site, tmp_path):
    g = gpd.GeoDataFrame({"name": ["a", "b"]}, geometry=[Point(94, 25), Point(94.1, 25.2)], crs=4326)
    files = []
    for ending, driver in (("gpkg", "GPKG"), ("geojson", "GeoJSON"), ("fgb", "FlatGeobuf"), ("kml", "KML"), ("gpx", None), ("shp", "ESRI Shapefile"),
                           ("tab", "MapInfo File"), ("dxf", None)):
        if driver:
            g.to_file(tmp_path / f"p_{ending}.{ending}", driver=driver)
    (tmp_path / "p_csv.csv").write_text("lat,lon,name\n25,94,a\n25.2,94.1,b\n")
    for f in sorted(os.listdir(tmp_path)):
        files.append((f, (tmp_path / f).read_bytes()))
    files.append(("dem.tif", open(DEM, "rb").read()))
    j = site.ok(site.upload(*files))
    assert {x["name"].split(":")[0] for x in j["layers"]} == {"p_gpkg", "p_geojson", "p_fgb", "p_kml", "p_shp", "p_tab", "p_csv", "dem"}, j["warnings"]


def test_only_known_drivers_are_active():
    """Fails when a new GDAL build brings a driver nobody has looked at yet."""
    code = "from webapp import lockdown; lockdown.apply(); print(lockdown.unexpected_drivers())"
    env = {k: v for k, v in os.environ.items() if k not in ("GDAL_SKIP", "OGR_SKIP")}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.stdout.strip() == "[]", r.stdout + r.stderr


def test_links_are_off_and_private_addresses_refused(site, monkeypatch):
    s = site.server
    sid = s._new_session("x")[0]
    assert s.ALLOW_LINKS is False
    assert "turned off" in site.c.post(f"/api/sessions/{sid}/link", json={"url": "https://example.com/a.tif"}).get_json()["error"]
    monkeypatch.setattr(s, "ALLOW_LINKS", True)
    for url in ("http://example.com/a.tif", "https://127.0.0.1/a.tif", "https://[::1]/a.tif", "https://10.0.0.1/a.tif", "https://169.254.169.254/a.tif",
                "https://example.com/a.shp", "https://user:pw@example.com/a.tif", "https://localhost:99999/a.tif", "file:///etc/passwd", "", None):
        assert site.c.post(f"/api/sessions/{sid}/link", json={"url": url}).status_code == 400, url


def test_zip_tricks(site):
    def make(items, **kw):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED, **kw) as z:
            for n, d in items:
                z.writestr(n, d)
        return b.getvalue()
    bomb = make([("a.tif", b"\0" * 90_000_000)])
    assert len(bomb) < 200_000
    r = site.upload(("bomb.zip", bomb))
    assert r.status_code == 400 and "unpacks to" in r.get_json()["error"]
    liar = bytearray(bomb)                             # the zip now claims to hold 1,000 bytes
    for i in range(len(liar) - 4):
        if liar[i:i + 4] == (90_000_000).to_bytes(4, "little"):
            liar[i:i + 4] = (1000).to_bytes(4, "little")
    assert site.upload(("liar.zip", bytes(liar))).status_code in (202, 400)
    r = site.upload(("many.zip", make([(f"{i}.txt", b"") for i in range(1500)])))
    assert r.status_code == 400 and "1,500 files" in r.get_json()["error"]
    before = set(os.listdir(site.server.WORKDIR))
    r = site.upload(("climb.zip", make([("../../../../tmp/evil.txt", b"x"), ("C:\\\\windows\\\\evil.txt", b"x"), ("/etc/evil.txt", b"x")])))
    assert r.status_code == 202 and site.wait(r)[0] == "done"
    new = set(os.listdir(site.server.WORKDIR)) - before
    assert len(new) == 1 and not os.path.exists("/etc/evil.txt") and not os.path.exists("/tmp/evil.txt")
