"""The test site's API, through Flask's test client."""
import io
import os
import zipfile

from conftest import SAMPLES
from webapp.server import app


def client():
    app.config["TESTING"] = True
    return app.test_client()


def test_sample_to_pdf():
    c = client()
    assert c.get("/").status_code == 200
    o = c.get("/api/options").get_json()
    assert "kohima_terrain" in o["samples"] and o["credit"].startswith("Nagaland")
    j = c.post("/api/sessions/sample/kohima_terrain").get_json()
    sid = j["session"]
    assert j["layers"][0]["kind"] == "elevation"
    r = c.post(f"/api/sessions/{sid}/preview", json={"map": {"png_dpi": 72}}).get_json()
    assert r["files"][0]["kind"] == "PNG"
    r = c.post(f"/api/sessions/{sid}/export", json={"map": {"title": "Kohima hills", "paper": "A4", "png_dpi": 72}}).get_json()
    kinds = sorted(f["kind"] for f in r["files"])
    assert kinds == ["PDF", "PNG"]
    pdf = next(f for f in r["files"] if f["kind"] == "PDF")
    got = c.get(pdf["url"] + "?download=1")
    assert got.status_code == 200 and got.data[:4] == b"%PDF"


def test_zip_upload_and_layer_choices():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        folder = os.path.join(SAMPLES, "nagaland_network")
        for f in os.listdir(folder):
            z.write(os.path.join(folder, f), "nagaland/" + f)
        z.writestr("../../escape.txt", "no")
    buf.seek(0)
    c = client()
    j = c.post("/api/sessions", data={"files": (buf, "nagaland.zip")}, content_type="multipart/form-data").get_json()
    assert {l["name"] for l in j["layers"]} >= {"roads", "rivers", "towns", "nagaland_boundary"}
    sid = j["session"]
    roads = next(l for l in j["layers"] if l["name"] == "roads")
    j = c.post(f"/api/sessions/{sid}/check", json={"layers": [{"id": roads["id"], "role": "Other"}]}).get_json()
    assert next(l for l in j["layers"] if l["id"] == roads["id"])["role"] == "Other"
    r = c.post(f"/api/sessions/{sid}/check", json={"layers": [{"id": roads["id"], "role": "Wizard"}]})
    assert r.status_code == 400 and "role must be" in r.get_json()["error"]


def test_limits_and_safety():
    c = client()
    app.config["MAX_CONTENT_LENGTH"] = 1000
    try:
        r = c.post("/api/sessions", data={"files": (io.BytesIO(b"x" * 5000), "big.tif")}, content_type="multipart/form-data")
        assert r.status_code == 413 and "Windows tool" in r.get_json()["error"]
    finally:
        app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024
    sid = c.post("/api/new").get_json()["session"]
    for url in ("http://example.com/a.tif", "https://127.0.0.1/a.tif", "https://example.com/a.shp"):
        assert c.post(f"/api/sessions/{sid}/link", json={"url": url}).status_code == 400
    assert c.get("/api/sessions/not-a-session-id-at-all").status_code == 404
