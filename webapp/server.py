"""MapComposer test site: a small web server on top of the shared core (mapcomposer.core).

Run it:  python -m webapp            then open http://127.0.0.1:8000
Settings (environment variables, all optional):
    MAPCOMPOSER_MAX_UPLOAD_MB   biggest upload accepted at once (default 100)
    MAPCOMPOSER_WORKDIR         where uploads and maps are kept (default: system temp folder)
    MAPCOMPOSER_KEEP_HOURS      uploads older than this are deleted (default 6)
    MAPCOMPOSER_ALLOW_LINKS     "0" turns off adding rasters by web link (default on)
    MAPCOMPOSER_PAPERS          paper sizes offered, e.g. "A4,A3" on a small free server (default: all)
    MAPCOMPOSER_MAX_DPI         highest PNG quality offered (default 300)
    MAPCOMPOSER_PDF_DPI         detail of images inside the PDF (default 300; 200 saves memory)
"""
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
import zipfile
from urllib.parse import urlparse

from flask import Flask, jsonify, request, send_from_directory, abort

from mapcomposer import core
from mapcomposer.largefiles import raster_layout, add_overviews, BIG_RASTER_MB

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(os.path.dirname(HERE), "samples")
MAX_MB = float(os.environ.get("MAPCOMPOSER_MAX_UPLOAD_MB", "100"))
WORKDIR = os.environ.get("MAPCOMPOSER_WORKDIR") or os.path.join(tempfile.gettempdir(), "mapcomposer_web")
KEEP_HOURS = float(os.environ.get("MAPCOMPOSER_KEEP_HOURS", "6"))
ALLOW_LINKS = os.environ.get("MAPCOMPOSER_ALLOW_LINKS", "1") != "0"
PAPERS = [p.strip() for p in os.environ.get("MAPCOMPOSER_PAPERS", "").split(",") if p.strip()]
MAX_DPI = int(os.environ.get("MAPCOMPOSER_MAX_DPI", "300"))
MAX_ZIP_MB = MAX_MB * 4          # a zip may unpack to more than it weighs, but not without limit
os.environ.setdefault("MAPCOMPOSER_HOME", os.path.join(WORKDIR, "_settings"))
# streaming rasters from a link: read only what is needed, never list remote folders
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.tiff")
os.environ.setdefault("GDAL_HTTP_TIMEOUT", "30")

BIG_FILE_TIP = ("Big files: convert rasters to Cloud Optimized GeoTIFF and paste a link to them, simplify heavy vector "
                "layers, or use the Windows tool, which has no size limit.")

app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = int(MAX_MB * 1024 * 1024)

_sessions = {}                    # id -> dict(dir, sc, touched)
_sessions_lock = threading.Lock()
_render_lock = threading.Lock()   # matplotlib draws one map at a time
_SID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


class UserError(Exception):
    """A problem the user can fix; shown as-is."""


# --------------------------------------------------------------------------------------------- helpers
def _clean_part(p):
    p = re.sub(r"[^\w.\- ()]+", "_", p).strip(" .")
    return p[:120] or "file"


def _safe_rel(rel):
    """'a/b/../c.shp' -> 'a/c.shp' style, with nothing that can climb out of the upload folder."""
    parts = [x for x in re.split(r"[\\/]+", rel or "") if x not in ("", ".", "..")]
    return os.path.join(*[_clean_part(x) for x in parts]) if parts else "file"


def _cleanup_old():
    cutoff = time.time() - KEEP_HOURS * 3600
    if not os.path.isdir(WORKDIR):
        return
    for n in os.listdir(WORKDIR):
        p = os.path.join(WORKDIR, n)
        if n.startswith("_") or not os.path.isdir(p):
            continue
        try:
            if os.path.getmtime(p) < cutoff:
                shutil.rmtree(p, ignore_errors=True)
                with _sessions_lock:
                    _sessions.pop(n, None)
        except OSError:
            pass


def _new_session():
    _cleanup_old()
    sid = secrets.token_urlsafe(18)
    d = os.path.join(WORKDIR, sid)
    os.makedirs(os.path.join(d, "data"))
    os.makedirs(os.path.join(d, "out"))
    with _sessions_lock:
        _sessions[sid] = dict(dir=d, sc=None, touched=time.time())
    return sid


def _session(sid):
    if not _SID.match(sid or ""):
        abort(404)
    with _sessions_lock:
        s = _sessions.get(sid)
    if s is None:                                   # server restarted: the files are still on disk
        d = os.path.join(WORKDIR, sid)
        if not os.path.isdir(d):
            abort(404)
        s = dict(dir=d, sc=None, touched=time.time())
        with _sessions_lock:
            _sessions[sid] = s
    s["touched"] = time.time()
    os.utime(s["dir"])
    return s


def _links(s):
    p = os.path.join(s["dir"], "links.json")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return []


def _read(s):
    """(Re)read everything in the session's data folder plus linked rasters."""
    data = os.path.join(s["dir"], "data")
    files = ["/vsicurl/" + u for u in _links(s)]
    sc = core.open_data(data, files)
    if sc["name"] == "data":
        sc["name"] = s.get("name") or "My map"
    s["sc"] = sc
    return sc


def _prepare_big_rasters(folder, notes):
    """Rasters that are big and not cloud optimised get overviews, so every later read is quick."""
    from mapcomposer.io_raster import find_rasters
    for p in find_rasters(folder):
        try:
            lay = raster_layout(p)
            if lay["size_mb"] > BIG_RASTER_MB and lay["overviews"] == 0 and p.lower().endswith((".tif", ".tiff")):
                add_overviews(p)
                notes.append(f"{os.path.basename(p)}: {lay['size_mb']:,.0f} MB, added overviews so it reads fast")
        except Exception:
            pass


def _unzip(zpath, dest):
    with zipfile.ZipFile(zpath) as z:
        total = sum(i.file_size for i in z.infolist())
        if total > MAX_ZIP_MB * 1e6:
            raise UserError(f"That zip unpacks to {total / 1e6:,.0f} MB; the test site takes up to {MAX_ZIP_MB:,.0f} MB. "
                            + BIG_FILE_TIP)
        for i in z.infolist():
            if i.is_dir() or i.filename.startswith("__MACOSX"):
                continue
            target = os.path.join(dest, _safe_rel(i.filename))
            if not os.path.abspath(target).startswith(os.path.abspath(dest) + os.sep):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(i) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _public_https(url):
    """Only https links to public internet hosts (never this server's own network)."""
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname:
        raise UserError("The link must start with https://")
    if not u.path.lower().endswith((".tif", ".tiff")):
        raise UserError("The link must point to a GeoTIFF (.tif) - ideally a Cloud Optimized GeoTIFF.")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or 443)
    except OSError:
        raise UserError("That web address could not be found.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise UserError("That link points to a private network address, which the site does not open.")
    return url


def _layers_payload(s):
    sc = s["sc"] or _read(s)
    info = core.describe(sc)
    info["session"] = os.path.basename(s["dir"])
    return info


def _apply(sc, body):
    for L in body.get("layers") or []:
        changes = {k: L.get(k) for k in ("role", "style_field", "label_field", "classify", "classes", "bands", "order")
                   if k in L}
        core.set_layer(sc, L["id"], **changes)


def _request(body):
    m = body.get("map") or {}
    def txt(k, n=200):
        v = m.get(k)
        return None if v is None else str(v)[:n]
    scale = str(m.get("scale") or "").replace(",", "").split(":")[-1].strip()
    try:
        scale = int(float(scale)) if scale and scale.lower() != "auto" else 0
    except ValueError:
        raise UserError("Scale must look like 1:5000, or be left on Auto")
    paper = txt("paper", 4) or ""
    if PAPERS and paper not in PAPERS:
        paper = PAPERS[-1] if not paper else None
        if paper is None:
            raise UserError(f"This site makes {' and '.join(PAPERS)} maps. Bigger sheets: use the Windows tool.")
    return core.MapRequest(
        template=txt("template", 60) or "", theme=txt("theme", 40) or "classic", title=txt("title") or "",
        subtitle=txt("subtitle"), name=txt("name") or "", prepared_by=txt("prepared_by") or "",
        source=txt("source") or "", date=txt("date", 40) or "", disclaimer=txt("disclaimer", 400) or "",
        paper=paper, orientation=txt("orientation", 10) or "", scale=scale,
        layer_order="table" if m.get("layer_order") == "table" else "role",
        png_dpi=max(72, min(MAX_DPI, int(m.get("png_dpi") or 200))))


def _out_name(req, sc):
    t = core.pick_template(sc, req.template)
    name = f"{req.name or sc['name']}_{t['id']}_{req.paper or t['page']['paper']}_{int(time.time())}"
    return _clean_part(re.sub(r"\s+", "_", name))


# --------------------------------------------------------------------------------------------- routes
@app.errorhandler(UserError)
def _user_error(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(ValueError)
def _value_error(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(413)
def _too_big(e):
    return jsonify(error=f"That upload is bigger than the test site's limit of {MAX_MB:,.0f} MB. " + BIG_FILE_TIP), 413


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/options")
def api_options():
    o = core.options()
    o["max_upload_mb"] = MAX_MB
    o["links_allowed"] = ALLOW_LINKS
    o["max_dpi"] = MAX_DPI
    if PAPERS:
        o["papers"] = [p for p in o["papers"] if p in PAPERS]
    o["samples"] = sorted(n for n in os.listdir(SAMPLES) if os.path.isdir(os.path.join(SAMPLES, n))) \
        if os.path.isdir(SAMPLES) else []
    return jsonify(o)


@app.post("/api/sessions")
def api_upload():
    """multipart: files (many) + optional paths (relative path of each file, for folder uploads)."""
    files = request.files.getlist("files")
    if not files:
        raise UserError("Choose some files or a folder first.")
    paths = request.form.getlist("paths")
    sid = _new_session()
    s = _session(sid)
    data = os.path.join(s["dir"], "data")
    notes = []
    for i, f in enumerate(files):
        rel = _safe_rel(paths[i] if i < len(paths) and paths[i] else f.filename)
        target = os.path.join(data, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        f.save(target)
        if target.lower().endswith(".zip"):
            _unzip(target, os.path.join(data, os.path.splitext(rel)[0]))
            os.remove(target)
    first = _safe_rel(paths[0]).split(os.sep)[0] if paths and paths[0] and len(_safe_rel(paths[0]).split(os.sep)) > 1 else ""
    s["name"] = first.replace("_", " ") or os.path.splitext(files[0].filename or "My map")[0].replace("_", " ")
    _prepare_big_rasters(data, notes)
    _read(s)
    out = _layers_payload(s)
    out["warnings"] = notes + out["warnings"]
    return jsonify(out)


@app.post("/api/sessions/sample/<name>")
def api_sample(name):
    src = os.path.join(SAMPLES, _clean_part(name))
    if not os.path.isdir(src):
        abort(404)
    sid = _new_session()
    s = _session(sid)
    shutil.copytree(src, os.path.join(s["dir"], "data", _clean_part(name)), dirs_exist_ok=True)
    s["name"] = name.replace("_", " ")
    _read(s)
    return jsonify(_layers_payload(s))


@app.post("/api/sessions/<sid>/link")
def api_link(sid):
    """Add a raster by https link (best: a Cloud Optimized GeoTIFF). Only the parts on the map are read."""
    if not ALLOW_LINKS:
        raise UserError("Adding rasters by link is turned off on this site.")
    s = _session(sid)
    url = _public_https(str((request.get_json(silent=True) or {}).get("url", "")).strip())
    links = _links(s)
    if url not in links:
        if len(links) >= 5:
            raise UserError("Up to 5 linked rasters per map.")
        try:
            from mapcomposer.io_raster import RLayer
            RLayer("/vsicurl/" + url)
        except Exception as e:
            raise UserError(f"Could not read a raster from that link: {e}")
        links.append(url)
        with open(os.path.join(s["dir"], "links.json"), "w", encoding="utf-8") as f:
            json.dump(links, f)
    _read(s)
    return jsonify(_layers_payload(s))


@app.post("/api/new")
def api_new():
    """An empty session, for starting from a link only."""
    sid = _new_session()
    s = _session(sid)
    s["name"] = "My map"
    return jsonify(session=sid)


@app.get("/api/sessions/<sid>")
def api_get(sid):
    return jsonify(_layers_payload(_session(sid)))


@app.post("/api/sessions/<sid>/check")
def api_check(sid):
    """Apply layer choices, run the quality check again."""
    s = _session(sid)
    sc = s["sc"] or _read(s)
    _apply(sc, request.get_json(silent=True) or {})
    core.recheck(sc)
    return jsonify(_layers_payload(s))


def _render(sid, preview):
    s = _session(sid)
    sc = s["sc"] or _read(s)
    body = request.get_json(silent=True) or {}
    _apply(sc, body)
    req = _request(body)
    out = os.path.join(s["dir"], "out", _out_name(req, sc))
    with _render_lock:
        if preview:
            r = core.make_map(sc, req, out, preview=True)
        else:
            r = core.make_map(sc, req, out, write_pdf=True, write_png=True)
    r["files"] = [dict(name=os.path.basename(p), url=f"/api/sessions/{sid}/out/{os.path.basename(p)}",
                       kind=os.path.splitext(p)[1][1:].upper()) for p in r.pop("outputs")]
    return jsonify(r)


@app.post("/api/sessions/<sid>/preview")
def api_preview(sid):
    return _render(sid, True)


@app.post("/api/sessions/<sid>/export")
def api_export(sid):
    return _render(sid, False)


@app.get("/api/sessions/<sid>/out/<path:name>")
def api_file(sid, name):
    s = _session(sid)
    return send_from_directory(os.path.join(s["dir"], "out"), _clean_part(name),
                               as_attachment=request.args.get("download") == "1")


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"MapComposer test site: http://{host}:{port}  (upload limit {MAX_MB:,.0f} MB)")
    app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    main()
