"""The website's API, through Flask's test client."""
import io
import os
import shutil
import subprocess
import zipfile

import pytest

from conftest import SAMPLES


def test_sample_to_pdf(site):
    c = site.c
    assert c.get("/").status_code == 200
    assert c.get("/healthz").get_json() == {"ok": True}
    o = c.get("/api/options").get_json()
    assert "kohima_terrain" in o["samples"]
    j = site.ok(c.post("/api/sessions/sample/kohima_terrain"))
    sid = j["session"]
    assert j["layers"][0]["kind"] == "elevation"
    assert site.ok(site.draw(sid))["files"][0]["kind"] == "PNG"
    r = site.ok(site.draw(sid, "export", title="Kohima hills", paper="A4", png_dpi=72))
    assert sorted(f["kind"] for f in r["files"]) == ["PDF", "PNG"]
    pdf = next(f for f in r["files"] if f["kind"] == "PDF")
    got = c.get(pdf["url"] + "?download=1")
    assert got.status_code == 200 and got.data[:4] == b"%PDF" and "attachment" in got.headers["Content-Disposition"]


def test_zip_upload_and_layer_choices(site):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        folder = os.path.join(SAMPLES, "nagaland_network")
        for f in os.listdir(folder):
            z.write(os.path.join(folder, f), "nagaland/" + f)
        z.writestr("../../escape.txt", "no")
    j = site.ok(site.upload(("nagaland.zip", buf.getvalue())))
    assert {x["name"] for x in j["layers"]} >= {"roads", "rivers", "towns", "nagaland_boundary"}
    assert not os.path.exists(os.path.join(site.server.WORKDIR, "escape.txt"))
    sid, roads = j["session"], next(x for x in j["layers"] if x["name"] == "roads")
    j = site.ok(site.c.post(f"/api/sessions/{sid}/check", json={"layers": [{"id": roads["id"], "role": "Other"}]}))
    assert next(x for x in j["layers"] if x["id"] == roads["id"])["role"] == "Other"
    state, why = site.wait(site.c.post(f"/api/sessions/{sid}/check", json={"layers": [{"id": roads["id"], "role": "Wizard"}]}))
    assert state == "failed" and "role must be" in why


def test_choices_survive_a_new_worker(site):
    """The worker process is replaced often (another visitor, a crash). Layer choices must not get lost."""
    a = site.sample()
    site.ok(site.c.post(f"/api/sessions/{a}/check", json={"layers": [{"id": "v0", "label_field": "state_name", "role": "Admin"}]}))
    site.sample("nagaland_network")                    # somebody else's turn
    site.server.engine._stop_worker()
    v = site.ok(site.c.post(f"/api/sessions/{a}/check", json={"layers": []}))["layers"][0]
    assert v["label_field"] == "state_name" and v["role"] == "Admin"
    assert site.c.get(f"/api/sessions/{a}").get_json()["layers"][0]["label_field"] == "state_name"


def test_size_and_count_limits(site, monkeypatch):
    monkeypatch.setitem(site.server.app.config, "MAX_CONTENT_LENGTH", 1000)
    r = site.upload(("big.tif", b"x" * 5000))
    assert r.status_code == 413 and "Windows tool" in r.get_json()["error"]
    monkeypatch.undo()
    monkeypatch.setattr(site.server, "MAX_FILES", 3)
    r = site.upload(*[(f"{i}.txt", b"x") for i in range(5)])
    assert r.status_code == 413 and "Too many files" in r.get_json()["error"]


def test_a_map_is_not_signed_by_the_office(site):
    """Strangers use the site: their maps must not carry the Centre's name unless they type it."""
    assert site.c.get("/api/options").get_json()["credit"] == ""
    sid = site.sample()
    seen = {}
    real = site.server.engine.submit

    def spy(sid, folder, kind, body, who=""):
        seen.update(body.get("map") or {})
        return real(sid, folder, kind, body, who)
    site.server.engine.submit = spy
    try:
        r = site.ok(site.draw(sid, "export", paper="A4", png_dpi=72))
    finally:
        site.server.engine.submit = real
    assert seen["prepared_by"] == "" and seen["positioning"] == "none"
    pdf = site.c.get(next(f["url"] for f in r["files"] if f["kind"] == "PDF")).data
    assert b"Nagaland GIS" not in pdf and b"/Author" not in pdf


@pytest.mark.parametrize("m, words", [
    ({"scale": "1e999"}, "Scale must look like"), ({"scale": "-5000"}, "Scale must look like"), ({"scale": "abc"}, "Scale must look like"),
    ({"scale": "1:0"}, "between"), ({"scale": "999999999999"}, "between"), ({"scale": "nan"}, "Scale must look like"),
    ({"png_dpi": "abc"}, "must be a number"), ({"png_dpi": 1e308}, "between"), ({"png_dpi": float("inf")}, "between"),
    ({"positioning": "magic"}, "from the list"), ({"title": {"a": 1}}, "must be text"),
])
def test_wrong_map_settings_get_a_plain_answer(site, m, words):
    sid = site.server._new_session("x")[0]
    r = site.draw(sid, **m)
    assert r.status_code == 400 and words in r.get_json()["error"]


@pytest.mark.parametrize("m, words", [
    ({"template": "nope"}, "Unknown map type"), ({"theme": "nope"}, "Unknown theme"), ({"paper": "A9"}, "Paper must be"),
    ({"orientation": "sideways"}, "Orientation"),
])
def test_wrong_names_get_a_plain_answer(site, m, words):
    state, why = site.wait(site.draw(site.sample(), **m))
    assert state == "failed" and words in why


@pytest.mark.parametrize("layers, words", [
    ([{"id": "v99", "role": "Other"}], "not part of this data"), ([{"id": "v0", "classes": "many"}], "whole number"),
    ([{"id": "v0", "order": 1e400}], "whole number"), ([{"id": "v0", "style_field": "nope"}], "no field called"),
])
def test_wrong_layer_choices_get_a_plain_answer(site, layers, words):
    state, why = site.wait(site.draw(site.sample(), layers=layers))
    assert state == "failed" and words in why


def test_broken_requests_are_never_a_blank_500(site):
    c, sid = site.c, site.server._new_session("x")[0]
    for r in (
        c.post(f"/api/sessions/{sid}/preview", json=[1]), c.post(f"/api/sessions/{sid}/preview", json={"layers": [{}]}),
        c.post(f"/api/sessions/{sid}/preview", json={"layers": "x"}), c.post(f"/api/sessions/{sid}/preview", json={"map": [1]}),
        c.post(f"/api/sessions/{sid}/preview", data=b"\xff\xfe{", content_type="application/json"),
        c.post("/api/sessions"), c.post("/api/sessions", data={"files": ""}), c.get("/api/sessions/not-a-session-id-at-all"),
        c.get("/api/sessions/_settings_settings_settings"), c.get(f"/api/sessions/{sid}/out/../session.json"), c.get("/nowhere"),
        c.get("/api/jobs/nope"), c.delete("/api/options"), c.post("/api/sessions/sample/..%2f..%2fwebapp"), c.post("/api/new"),
    ):
        if r.status_code == 202:                       # an odd but harmless body counts as "no choices": the job then explains
            state, why = site.wait(r)
            assert state == "failed" and why
            continue
        assert 400 <= r.status_code < 500, (r.request.path, r.status_code)
        assert len(r.get_json()["error"]) > 10


def test_unexpected_error_hides_details(site, monkeypatch):
    monkeypatch.setattr(site.server.choices, "options", lambda: 1 / 0)
    r = site.c.get("/api/options")
    assert r.status_code == 500 and "Code" in r.get_json()["error"] and "division" not in r.get_data(as_text=True)


def test_broken_files_are_explained(site):
    j = site.ok(site.upload(("photo.tif", b"not a tiff at all"), ("roads.geojson", b"{broken"), ("notes.docx", b"PK")))
    assert j["layers"] == [] and "Could not read raster photo.tif" in " ".join(j["warnings"])
    assert site.server.WORKDIR not in str(j)           # no server folders in messages
    state, why = site.wait(site.draw(j["session"]))
    assert state == "failed" and "no map layers" in why
    for name, data in (("a.zip", b"PK-not-really"), ("b.zip", b"")):
        r = site.upload((name, data))
        assert r.status_code == 400 and "not a working zip" in r.get_json()["error"]


def test_only_a_few_outputs_are_kept(site):
    sid = site.sample()
    for _ in range(4):
        site.ok(site.draw(sid, paper="A4"))
    out = os.listdir(os.path.join(site.server.WORKDIR, sid, "out"))
    assert len(out) == 2


def test_old_uploads_are_deleted(site, monkeypatch):
    s = site.server
    old, new = s._new_session("old")[1], s._new_session("new")[1]
    os.utime(old, (1, 1))
    s.cleanup()
    assert not os.path.exists(old) and os.path.exists(new)
    monkeypatch.setattr(s, "DISK_MB", 0.001)
    r = site.upload(("a.txt", b"x"))
    assert r.status_code == 503 and "storage is full" in r.get_json()["error"]


def test_headers(site):
    h = site.c.get("/").headers
    assert h["X-Content-Type-Options"] == "nosniff" and "default-src 'self'" in h["Content-Security-Policy"]


def test_every_session_name_works(site, monkeypatch):
    """Random names can start with "_" or "-"; those sessions must work like any other."""
    for start in ("_", "-", "A"):
        monkeypatch.setattr(site.server.secrets, "token_urlsafe", lambda n, c=start: c + "x" * 23)
        sid, d = site.server._new_session("x")
        assert site.server._session(sid) == d and sid in [s for _, s, _ in site.server._sessions()]


def test_layouts_and_edits_through_the_site(site):
    o = site.c.get("/api/options").get_json()
    assert len(o["layouts"]) == 10 and o["default_layout"] == "side_panel"
    j = site.ok(site.c.post("/api/sessions/sample/northeast_states"))
    assert j["suggested_layouts"][0]["id"] in {x["id"] for x in o["layouts"]}
    m = dict(layout="atlas_plate", theme="", paper="A4", png_dpi=72,
             edits={"legend": {"heading": "Key", "x": 0.7, "y": 0.6, "w": 0.2, "h": 0.2}, "north": {"hidden": True}, "junk": 4})
    p = site.ok(site.draw(j["session"], **m))
    e = site.ok(site.draw(j["session"], "export", **m))
    assert p["elements"] == e["elements"] and p["theme"] == "atlas"
    parts = {x["id"]: x for x in p["elements"]}
    assert parts["legend"]["box"] == [0.7, 0.6, 0.2, 0.2] and parts["legend"]["heading"] == "Key" and not parts["north"]["shown"]
    state, why = site.wait(site.draw(j["session"], layout="wizard"))
    assert state == "failed" and "Unknown layout" in why
    r = site.draw(j["session"], layout="poster", edits=[1])
    assert r.status_code == 400 and "changes to the layout" in r.get_json()["error"]


def test_editor_arithmetic():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    subprocess.run([node, os.path.join(os.path.dirname(__file__), "test_editor.js")], check=True)
