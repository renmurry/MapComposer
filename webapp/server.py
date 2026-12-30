"""MapComposer website: a small web server on top of the shared core.

Run it:  python -m webapp            then open http://127.0.0.1:8000
Settings (environment variables, all optional) are listed in the README, section "The test website".

This half only takes uploads, keeps the queue and hands out finished maps. Reading GIS files and drawing happens in
a separate, memory-capped process (engine.py, jobs.py), which can fail without taking the site down.
"""
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
import uuid
import zipfile
from urllib.parse import urlparse

from . import lockdown

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SAMPLES = os.path.join(ROOT, "samples")
ENV = os.environ
MAX_MB = float(ENV.get("MAPCOMPOSER_MAX_UPLOAD_MB", "100"))
MAX_FILES = int(ENV.get("MAPCOMPOSER_MAX_FILES", "1000"))
WORKDIR = os.path.abspath(ENV.get("MAPCOMPOSER_WORKDIR") or os.path.join(tempfile.gettempdir(), "mapcomposer_web"))
KEEP_HOURS = float(ENV.get("MAPCOMPOSER_KEEP_HOURS", "6"))
DISK_MB = float(ENV.get("MAPCOMPOSER_DISK_MB", "4000"))
ALLOW_LINKS = ENV.get("MAPCOMPOSER_ALLOW_LINKS", "0") == "1"
PAPERS = [p.strip() for p in ENV.get("MAPCOMPOSER_PAPERS", "").split(",") if p.strip()]
MAX_DPI = int(ENV.get("MAPCOMPOSER_MAX_DPI", "300"))
CREDIT = ENV.get("MAPCOMPOSER_CREDIT", "")
IP_HEADER = ENV.get("MAPCOMPOSER_CLIENT_IP_HEADER", "")
UPLOADS_PER_10_MIN = int(ENV.get("MAPCOMPOSER_UPLOADS_PER_10_MIN", "30"))
MAX_ZIP_MB = MAX_MB * 4          # a zip may unpack to more than it weighs, but not without limit
SLOW_UPLOAD_SECONDS = 30         # an upload that sends nothing for this long is dropped

ENV.setdefault("MAPCOMPOSER_HOME", os.path.join(WORKDIR, "_settings"))
# one map at a time on a small server: extra threads only cost memory
for _k, _v in dict(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", GDAL_NUM_THREADS="1", GDAL_CACHEMAX="32",
                   MALLOC_ARENA_MAX="2").items():
    ENV.setdefault(_k, _v)
ENV["PYTHONPATH"] = os.pathsep.join([ROOT] + [p for p in ENV.get("PYTHONPATH", "").split(os.pathsep) if p and p != ROOT])
lockdown.apply(ALLOW_LINKS)

from flask import Flask, jsonify, request, send_from_directory          # noqa: E402
from werkzeug.exceptions import HTTPException                           # noqa: E402

from mapcomposer import choices                                         # noqa: E402
from .engine import Busy, Engine, limits_from_env                       # noqa: E402

log = logging.getLogger("mapcomposer.web")
BIG_FILE_TIP = "Big files: cut them to your area, simplify heavy layers, or use the Windows tool, which has no size limit."

app = Flask(__name__, static_folder=os.path.join(HERE, "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = int(MAX_MB * 1024 * 1024)
app.config["MAX_FORM_PARTS"] = 2 * MAX_FILES + 20
app.config["MAX_FORM_MEMORY_SIZE"] = 2_000_000
engine = Engine(**limits_from_env())

_SID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_uploading = threading.BoundedSemaphore(6)     # uploads at the same time; other requests keep their own threads
_recent, _recent_lock = {}, threading.Lock()   # visitor -> times of their latest uploads
_sending = {}                                  # visitor -> uploads under way
_cleaner_started = threading.Event()


class UserError(Exception):
    """A problem the user can fix; shown as-is."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------------------------- helpers
def _clean_part(p):
    p = re.sub(r"[^\w.\- ()]+", "_", p).strip(" .")
    if len(p) > 120:                                  # shorten the name, keep the ending (.shp and .shx must still match)
        stem, dot, ending = p.rpartition(".")
        p = stem[:100] + dot + ending[-15:] if dot else p[:120]
    return p or "file"


def _safe_rel(rel):
    """'a/b/../c.shp' -> 'a/b/c.shp' style, with nothing that can climb out of the upload folder."""
    parts = [x for x in re.split(r"[\\/]+", rel or "") if x not in ("", ".", "..")]
    return os.path.join(*[_clean_part(x) for x in parts[-12:]]) if parts else "file"


def _visitor():
    """Who is asking, for fair limits. Behind a host such as Render the address comes in a header it sets itself."""
    return (request.headers.get(IP_HEADER) if IP_HEADER else None) or request.remote_addr or "?"


def _sessions():
    """[(age in seconds, id, folder)], oldest first."""
    out = []
    if os.path.isdir(WORKDIR):
        for n in os.listdir(WORKDIR):
            p = os.path.join(WORKDIR, n)
            if _SID.match(n) and not n.startswith("_"):
                try:
                    out.append((time.time() - os.path.getmtime(p), n, p))
                except OSError:
                    pass
    return sorted(out, reverse=True)


def _folder_mb(folder):
    total = 0
    for root, _, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / 1e6


def cleanup(need_mb=0):
    """Delete uploads past their time, and the oldest idle ones when the disk allowance runs out."""
    for age, sid, p in _sessions():
        if age > KEEP_HOURS * 3600 and not engine.in_use(sid):
            shutil.rmtree(p, ignore_errors=True)
    if need_mb:
        used = _folder_mb(WORKDIR)
        for age, sid, p in _sessions():
            if used + need_mb <= DISK_MB:
                return
            if age > 900 and not engine.in_use(sid):
                used -= _folder_mb(p)
                shutil.rmtree(p, ignore_errors=True)
        if used + need_mb > DISK_MB:
            raise UserError("The site's storage is full right now. Please try again in a while.", 503)


def _cleaner():
    while True:
        try:
            cleanup()
        except Exception:
            log.exception("cleanup")
        time.sleep(600)


def start_background():
    """Start the queue and the cleaner (once per server process)."""
    if not _cleaner_started.is_set():
        _cleaner_started.set()
        threading.Thread(target=_cleaner, name="cleaner", daemon=True).start()
        engine.start()


def _fair_use():
    now, who = time.time(), _visitor()
    with _recent_lock:
        for k in [k for k, v in _recent.items() if v[-1] < now - 600]:
            del _recent[k]
        times = [t for t in _recent.get(who, []) if t > now - 600]
        if len(times) >= UPLOADS_PER_10_MIN:
            raise UserError("That is a lot of uploads in a short time. Please wait a few minutes and try again.", 429)
        _recent[who] = times + [now]


def _done_sending(who):
    with _recent_lock:
        _sending[who] = _sending.get(who, 1) - 1
        if _sending[who] <= 0:
            del _sending[who]


def _new_session(name):
    sid = "m" + secrets.token_urlsafe(18)             # starts with a letter: names starting with "_" are the site's own
    d = os.path.join(WORKDIR, sid)
    os.makedirs(os.path.join(d, "data"))
    os.makedirs(os.path.join(d, "out"))
    with open(os.path.join(d, "session.json"), "w", encoding="utf-8") as f:
        json.dump(dict(name=name[:120] or "My map", links=[]), f)
    return sid, d


def _session(sid):
    d = os.path.join(WORKDIR, sid)
    if not _SID.match(sid or "") or sid.startswith("_") or not os.path.isdir(d):
        raise UserError(f"This upload is no longer on the server (files are kept for about {KEEP_HOURS:g} hours). "
                        "Please add them again.", 404)
    os.utime(d)
    return d


def _json_body():
    if (request.content_length or 0) > 1_000_000:
        raise UserError("That request is too big.", 413)
    body = request.get_json(silent=True)
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise UserError("The request could not be understood. Reload the page and try again.")
    return body


def _submit(sid, folder, kind, body):
    try:
        j = engine.submit(sid, folder, kind, body, _visitor())
    except Busy as e:
        raise UserError(str(e), 503)
    return jsonify(job=j.id, session=sid), 202


def _unzip(zpath, dest):
    try:
        z = zipfile.ZipFile(zpath)
    except (zipfile.BadZipFile, OSError):
        raise UserError(f"{os.path.basename(zpath)} is not a working zip file. Make the zip again and retry.")
    with z:
        items = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX")]
        total = sum(i.file_size for i in items)
        if total > MAX_ZIP_MB * 1e6:
            raise UserError(f"That zip unpacks to {total / 1e6:,.0f} MB; this site takes up to {MAX_ZIP_MB:,.0f} MB. " + BIG_FILE_TIP)
        if len(items) > MAX_FILES:
            raise UserError(f"That zip holds {len(items):,} files; this site takes up to {MAX_FILES:,}.")
        left = int(MAX_ZIP_MB * 1e6)                   # counted while unpacking too: a zip can lie about its sizes
        for i in items:
            target = os.path.join(dest, _safe_rel(i.filename))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            try:
                with z.open(i) as src, open(target, "wb") as out:
                    while chunk := src.read(1 << 20):
                        left -= len(chunk)
                        if left < 0:
                            raise UserError("That zip unpacks to far more than it says. It was not opened.")
                        out.write(chunk)
            except (RuntimeError, NotImplementedError):   # password, or an unusual kind of zip
                raise UserError(f"{os.path.basename(zpath)} has a password or an unusual format. Make a plain zip and retry.")
            except (zipfile.BadZipFile, EOFError, OSError, zipfile.zlib.error):
                raise UserError(f"{os.path.basename(zpath)} is damaged. Make the zip again and retry.")


def _public_https(url):
    """Only https links to public internet hosts (never this server's own network)."""
    try:
        u = urlparse(url)
        port = u.port or 443
    except ValueError:
        raise UserError("That link could not be understood.")
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        raise UserError("The link must start with https://")
    if not u.path.lower().endswith((".tif", ".tiff")):
        raise UserError("The link must point to a GeoTIFF (.tif) - ideally a Cloud Optimized GeoTIFF.")
    try:
        infos = socket.getaddrinfo(u.hostname, port)
    except (OSError, UnicodeError):
        raise UserError("That web address could not be found.")
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise UserError("That link points to a private network address, which the site does not open.")
    return url


def _number(value, what, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise UserError(f"{what} must be a number.")
    if not math.isfinite(v) or not lo <= v <= hi:
        raise UserError(f"{what} must be between {lo:,} and {hi:,}.")
    return int(v)


def _map_settings(body):
    """The form on the right-hand side -> checked settings for core.MapRequest."""
    m = body.get("map")
    if m is None:
        m = {}
    if not isinstance(m, dict):
        raise UserError("The map settings could not be understood. Reload the page and try again.")

    def txt(k, n=200):
        v = m.get(k)
        if v is None:
            return None
        if isinstance(v, (dict, list)):
            raise UserError(f"'{k}' must be text.")
        return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v))[:n]

    raw = str(m.get("scale") or "").replace(",", "").replace(" ", "")
    scale = 0
    if raw and raw.lower() != "auto":
        raw = raw[2:] if raw.startswith("1:") else raw
        if not re.fullmatch(r"\d{1,12}(\.\d+)?", raw):
            raise UserError("Scale must look like 1:5000, or be left on Auto.")
        scale = _number(raw, "Scale", 1, choices.MAX_SCALE)
    paper = txt("paper", 4) or ""
    layout, edits = txt("layout", 40) or "", m.get("edits") or {}
    if not isinstance(edits, dict):
        raise UserError("The changes to the layout could not be understood. Reload the page and try again.")
    if PAPERS and paper not in PAPERS:
        if paper:
            raise UserError(f"This site makes {' and '.join(PAPERS)} maps. Bigger sheets: use the Windows tool.")
        paper = PAPERS[-1]
    positioning = txt("positioning", 10) or "none"
    if positioning not in choices.POSITIONING:
        raise UserError("Choose how the positions were surveyed from the list.")
    return dict(
        template=txt("template", 60) or "", layout=layout, edits=edits,
        theme=txt("theme", 40) or ("" if layout else "classic"), title=txt("title") or "",
        subtitle=txt("subtitle"), name=txt("name") or "", prepared_by=txt("prepared_by") or "",
        source=txt("source") or "", date=txt("date", 40) or "", disclaimer=txt("disclaimer", 400) or "",
        positioning=positioning, rmse=txt("rmse", 40) or "",
        paper=paper, orientation=txt("orientation", 10) or "", scale=scale,
        layer_order="table" if m.get("layer_order") == "table" else "role",
        png_dpi=_number(m.get("png_dpi") or min(200, MAX_DPI), "Export resolution", 50, MAX_DPI))


# --------------------------------------------------------------------------------------------- errors and headers
@app.errorhandler(UserError)
def _user_error(e):
    return jsonify(error=str(e)), e.status


@app.errorhandler(413)
def _too_big(e):
    if (request.content_length or 0) <= app.config["MAX_CONTENT_LENGTH"]:
        return jsonify(error=f"Too many files at once. This site takes up to {MAX_FILES:,} files; zip them or pick fewer."), 413
    return jsonify(error=f"That upload is bigger than this site's limit of {MAX_MB:,.0f} MB. " + BIG_FILE_TIP), 413


@app.errorhandler(HTTPException)
def _http_error(e):
    words = {404: "That page or file does not exist.", 405: "That is not something this address can do."}
    return jsonify(error=words.get(e.code, "The request could not be understood. Reload the page and try again.")), e.code


@app.errorhandler(Exception)
def _any_error(e):
    code = uuid.uuid4().hex[:8]
    log.exception("request failed, code %s", code)
    return jsonify(error=f"Something went wrong on the server. Please try again. (Code {code})"), 500


@app.after_request
def _headers(r):
    r.headers.setdefault("X-Content-Type-Options", "nosniff")
    r.headers.setdefault("Referrer-Policy", "no-referrer")
    r.headers.setdefault("X-Frame-Options", "DENY")
    r.headers.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    if request.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store"
    return r


# --------------------------------------------------------------------------------------------- routes
@app.get("/")
def index():
    start_background()
    return send_from_directory(app.static_folder, "index.html")


@app.get("/healthz")
def healthz():
    """For the host: is the web server answering? Never waits for a map."""
    start_background()
    return jsonify(ok=True)


@app.get("/api/options")
def api_options():
    o = choices.options()
    o.update(max_upload_mb=MAX_MB, max_files=MAX_FILES, links_allowed=ALLOW_LINKS, max_dpi=MAX_DPI, credit=CREDIT,
             keep_hours=KEEP_HOURS, refused=sorted(lockdown.REFUSED_ENDINGS))
    if PAPERS:
        o["papers"] = [p for p in o["papers"] if p in PAPERS]
    o["samples"] = sorted(n for n in os.listdir(SAMPLES) if os.path.isdir(os.path.join(SAMPLES, n))) \
        if os.path.isdir(SAMPLES) else []
    return jsonify(o)


@app.get("/api/jobs/<job_id>")
def api_job(job_id):
    s = engine.status(job_id)
    if s is None:
        raise UserError("The server restarted and lost track of this. Please try again.", 404)
    return jsonify(s)


@app.post("/api/sessions")
def api_upload():
    """multipart: files (many) + optional paths (relative path of each file, for folder uploads)."""
    _fair_use()
    size = request.content_length
    if size is None:
        raise UserError("The upload did not say how big it is. Please use the page to send files.", 411)
    if size > app.config["MAX_CONTENT_LENGTH"]:
        return _too_big(None)
    cleanup(need_mb=size / 1e6 * 2 + 20)
    who = _visitor()
    with _recent_lock:
        if _sending.get(who, 0) >= 3:
            raise UserError("You are already sending files. Let that finish first.", 429)
        _sending[who] = _sending.get(who, 0) + 1
    if not _uploading.acquire(timeout=5):
        _done_sending(who)
        raise UserError("Several people are uploading right now. Please try again in a minute.", 503)
    sock, d = request.environ.get("gunicorn.socket"), None
    try:
        if sock is not None:
            sock.settimeout(SLOW_UPLOAD_SECONDS)
        try:
            files = [f for f in request.files.getlist("files") if f.filename]
            paths = request.form.getlist("paths")
        except HTTPException:
            raise
        except OSError:
            raise UserError("The upload stopped half-way. Check your connection and try again.", 408)
        if not files:
            raise UserError("Choose some files or a folder first.")
        if len(files) > MAX_FILES:
            return _too_big(None)
        rels = [_safe_rel(paths[i] if i < len(paths) and paths[i] else f.filename) for i, f in enumerate(files)]
        top = rels[0].split(os.sep)
        name = (top[0] if len(top) > 1 else os.path.splitext(top[-1])[0]).replace("_", " ")
        sid, d = _new_session(name)
        data = os.path.join(d, "data")
        for f, rel in zip(files, rels):
            target = os.path.join(data, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            f.save(target)
            if target.lower().endswith(".zip"):
                inside = os.path.splitext(target)[0]
                _unzip(target, inside if not os.path.exists(inside) else inside + "_zip")
                os.remove(target)
        answer = _submit(sid, d, "open", {})
        d = None
        return answer
    finally:
        if d:                                          # something failed: leave nothing behind
            shutil.rmtree(d, ignore_errors=True)
        if sock is not None:
            sock.settimeout(None)
        _uploading.release()
        _done_sending(who)


@app.post("/api/sessions/sample/<name>")
def api_sample(name):
    _fair_use()
    src = os.path.join(SAMPLES, _clean_part(name))
    if not os.path.isdir(src) or _clean_part(name) not in os.listdir(SAMPLES):
        raise UserError("There is no sample with that name.", 404)
    cleanup(need_mb=5)
    sid, d = _new_session(name.replace("_", " "))
    shutil.copytree(src, os.path.join(d, "data", _clean_part(name)), dirs_exist_ok=True)
    return _submit(sid, d, "open", {})


@app.post("/api/sessions/<sid>/link")
def api_link(sid):
    """Add a raster by https link (best: a Cloud Optimized GeoTIFF). Off unless MAPCOMPOSER_ALLOW_LINKS=1."""
    if not ALLOW_LINKS:
        raise UserError("Adding rasters by link is turned off on this site.")
    d = _session(sid)
    url = _public_https(str(_json_body().get("url", "")).strip())
    with open(os.path.join(d, "session.json"), encoding="utf-8") as f:
        if len(json.load(f).get("links", [])) >= 5:
            raise UserError("Up to 5 linked rasters per map.")
    return _submit(sid, d, "link", dict(url=url))


@app.post("/api/new")
def api_new():
    """An empty session, for starting from a link only."""
    if not ALLOW_LINKS:
        raise UserError("Adding rasters by link is turned off on this site.")
    _fair_use()
    return jsonify(session=_new_session("My map")[0])


@app.get("/api/sessions/<sid>")
def api_get(sid):
    """What is known about an upload (after its first check)."""
    try:
        with open(os.path.join(_session(sid), "info.json"), encoding="utf-8") as f:
            return jsonify(json.load(f))
    except OSError:
        raise UserError("This upload has not been read yet.", 404)


@app.post("/api/sessions/<sid>/check")
def api_check(sid):
    """Apply layer choices, run the quality check again."""
    d = _session(sid)
    return _submit(sid, d, "check", dict(layers=_layer_choices(_json_body())))


def _layer_choices(body):
    layers = body.get("layers") or []
    if not isinstance(layers, list) or len(layers) > 2000 or not all(isinstance(x, dict) and isinstance(x.get("id"), str) for x in layers):
        raise UserError("The layer choices could not be understood. Reload the page and try again.")
    return layers


def _draw(sid, kind):
    d, body = _session(sid), _json_body()
    return _submit(sid, d, kind, dict(layers=_layer_choices(body), map=_map_settings(body)))


@app.post("/api/sessions/<sid>/preview")
def api_preview(sid):
    return _draw(sid, "preview")


@app.post("/api/sessions/<sid>/export")
def api_export(sid):
    return _draw(sid, "export")


@app.get("/api/sessions/<sid>/out/<path:name>")
def api_file(sid, name):
    return send_from_directory(os.path.join(_session(sid), "out"), _clean_part(name),
                               as_attachment=request.args.get("download") == "1")


def main():
    host = ENV.get("HOST", "127.0.0.1")
    port = int(ENV.get("PORT", "8000"))
    print(f"MapComposer website: http://{host}:{port}  (upload limit {MAX_MB:,.0f} MB)")
    start_background()
    app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    main()
