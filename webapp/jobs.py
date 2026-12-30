"""The heavy half of the website: reads data and draws maps, in a process of its own.

The web server never opens a GIS file itself. It sends small job messages to a process running `serve()`. If a file
is broken, too big or hostile, only this process stops; the site stays up and tells the person what happened.
The safety switches in lockdown.py are set here, before GDAL is loaded, so no caller can forget them. If a door is
still open (a GDAL version nobody has checked), `serve()` refuses to read anything.
"""
import glob
import json
import os
import re
import shutil
import sys
import time
import traceback

from . import lockdown

lockdown.apply(os.environ.get("MAPCOMPOSER_ALLOW_LINKS", "0") == "1")

import rasterio                                                         # noqa: E402

from mapcomposer import core                                            # noqa: E402
from mapcomposer.io_raster import find_rasters                          # noqa: E402
from mapcomposer.io_vector import find_vectors                          # noqa: E402
from mapcomposer.largefiles import add_overviews                        # noqa: E402
from mapcomposer.styles import load_fonts                               # noqa: E402

load_fonts()
OPEN_DOORS = lockdown.unexpected_drivers()

BIG_PIXELS = 12_000_000       # a GeoTIFF above this gets overviews once, so every later read is quick
LAYER_KEYS = ("role", "style_field", "label_field", "classify", "classes", "bands", "order")


# ------------------------------------------------------------------------------------------------ small helpers
def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f)
    os.replace(tmp, path)


def plain(message, folder):
    """An error text without the server's own folder names in it."""
    text = str(message)
    for p in {folder, os.path.abspath(folder), os.path.realpath(folder)}:
        text = text.replace(p + os.sep, "").replace(p, "")
    return re.sub(r"/vsi\w+/", "", text)[:600]


# ------------------------------------------------------------------------------------------------ data in
def screen_files(data, limits):
    """Remove what must not or cannot be opened. Returns plain notes for the person."""
    notes = []
    for root, _, files in os.walk(data):
        for f in sorted(files):
            p = os.path.join(root, f)
            if f.lower() in ("thumbs.db", "desktop.ini", ".ds_store"):
                os.remove(p)
                continue
            why = lockdown.refuse_file(p)
            if why:
                os.remove(p)
                notes.append(f"{f} was left out: {why}.")
    side = [os.path.join(root, f) for root, _, files in os.walk(data) for f in files if f.lower().endswith((".ovr", ".msk", ".rrd", ".aux"))]
    for p in find_rasters(data) + side:
        if lockdown.borrows_pixels(p):
            _drop(p)
            notes.append(f"{os.path.basename(p)} was left out: it takes part of its picture from another file. Save it again as GeoTIFF.")
    for p in find_rasters(data):
        try:
            with rasterio.open(p) as r:
                mpx, bands = r.width * r.height / 1e6, r.count
                tif = r.driver == "GTiff"
                plain_tif = tif and bands and not r.overviews(1) and r.width * r.height > BIG_PIXELS
                classes = bands < 3 and not r.dtypes[0].startswith("float") if bands else False
        except Exception:
            continue                                  # the scan reports unreadable files itself
        if mpx > limits["max_mpx"]:
            _drop(p)
            notes.append(f"{os.path.basename(p)} was left out: it has {mpx:,.0f} million pixels and this site takes up to "
                         f"{limits['max_mpx']:,.0f}. Cut it to your area or save it with bigger pixels, or use the Windows tool.")
        elif plain_tif:
            try:
                add_overviews(p, classified=classes)  # class and height values stay exact
            except Exception:
                pass
    import pyogrio
    for p in find_vectors(data):
        if p.lower().endswith(".csv"):
            continue
        try:
            n = sum(max(0, pyogrio.read_info(p, layer=name)["features"]) for name, _ in pyogrio.list_layers(p))
        except Exception:
            continue
        if n > limits["max_features"]:
            _drop(p)
            notes.append(f"{os.path.basename(p)} was left out: it has {n:,} features and this site takes up to "
                         f"{limits['max_features']:,}. Cut it to your area, or use the Windows tool.")
    return notes


def _drop(path):
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    else:
        os.remove(path)


# ------------------------------------------------------------------------------------------------ one session's data
class Session:
    def __init__(self, folder):
        self.dir, self.sc = folder, None
        self.meta = _load(os.path.join(folder, "session.json"), {})
        self.choices = _load(os.path.join(folder, "layers.json"), {})
        self.notes = _load(os.path.join(folder, "notes.json"), [])

    def screened(self):
        return os.path.isfile(os.path.join(self.dir, "notes.json"))

    def screen(self, limits):
        self.notes = screen_files(os.path.join(self.dir, "data"), limits)
        _save(os.path.join(self.dir, "notes.json"), self.notes)      # written last: proof that every file was looked at

    def data(self, check=False):
        if not self.screened():                       # the first reading was cut short, so nothing here is trusted
            raise ValueError("This upload was not read to the end. Please add the files again.")
        if self.sc is None:
            links = ["/vsicurl/" + u for u in self.meta.get("links", [])]
            sc = core.open_data(os.path.join(self.dir, "data"), links, check=False)
            if sc["name"] == "data":
                sc["name"] = self.meta.get("name") or "My map"
            for lid, ch in self.choices.items():
                try:
                    core.set_layer(sc, lid, **ch)
                except ValueError:
                    pass
            self.sc = sc
        if check:
            core.recheck(self.sc)
        return self.sc

    def apply(self, layers):
        sc = self.data()
        if not isinstance(layers, list):
            raise ValueError("The layer choices could not be understood. Reload the page and try again.")
        for L in layers:
            if not isinstance(L, dict) or not isinstance(L.get("id"), str):
                raise ValueError("The layer choices could not be understood. Reload the page and try again.")
            ch = {k: L[k] for k in LAYER_KEYS if L.get(k) is not None}
            core.set_layer(sc, L["id"], **ch)
            self.choices.setdefault(L["id"], {}).update(ch)
        if layers:
            _save(os.path.join(self.dir, "layers.json"), self.choices)

    def info(self):
        d = core.describe(self.data(check=True))
        d["warnings"] = self.notes + [plain(w, os.path.join(self.dir, "data")) for w in d["warnings"]]
        d["session"] = os.path.basename(self.dir)
        for f in d["quality"]["findings"]:
            f["message"] = plain(f["message"], os.path.join(self.dir, "data"))
        _save(os.path.join(self.dir, "info.json"), d)
        return d


# ------------------------------------------------------------------------------------------------ the jobs
def job_open(s, body, limits):
    s.screen(limits)
    return s.info()


def job_link(s, body, limits):
    if not s.screened():
        s.screen(limits)
    url = body["url"]
    links = s.meta.setdefault("links", [])
    if url not in links:
        try:
            with rasterio.open("/vsicurl/" + url) as r:
                if r.count == 0:
                    raise ValueError("it has no bands")
        except Exception:
            raise ValueError("Could not read a raster from that link. It must be a GeoTIFF that anyone can open.")
        links.append(url)
        _save(os.path.join(s.dir, "session.json"), s.meta)
        s.sc = None
    return s.info()


def job_check(s, body, limits):
    s.apply(body.get("layers") or [])
    return s.info()


def _tidy(out, pattern, keep):
    for p in sorted(glob.glob(os.path.join(out, pattern)), key=os.path.getmtime, reverse=True)[keep:]:
        try:
            os.remove(p)
        except OSError:
            pass


def _draw(s, body, preview):
    s.apply(body.get("layers") or [])
    sc = s.data()
    if not sc["rasters"] and not sc["vectors"]:
        raise ValueError("There are no map layers to draw yet. Add some GIS files first.")
    req = core.MapRequest(**body["map"])
    out = os.path.join(s.dir, "out")
    if preview:
        base = os.path.join(out, f"map_{time.time_ns() // 1_000_000}")
        r = core.make_map(sc, req, base, preview=True)
        _tidy(out, "*_preview.png", 2)
    else:
        t = core.pick_template(sc, req.template)
        name = f"{req.name or sc['name']}_{t['id']}_{req.paper or t['page']['paper']}_{int(time.time())}"
        name = re.sub(r"[^\w.\-()]+", "_", name).strip("._")[:120] or "map"
        r = core.make_map(sc, req, os.path.join(out, name), write_pdf=True, write_png=True)
        _tidy(out, "*.pdf", 3)
        _tidy(out, "*[0-9].png", 3)
    sid = os.path.basename(s.dir)
    r["files"] = [dict(name=os.path.basename(p), url=f"/api/sessions/{sid}/out/{os.path.basename(p)}",
                       kind=os.path.splitext(p)[1][1:].upper()) for p in r.pop("outputs")]
    r["warnings"] = [plain(w, s.dir) for w in r["warnings"]]
    return r


JOBS = {
    "open": job_open, "link": job_link, "check": job_check,
    "preview": lambda s, b, lim: _draw(s, b, True), "export": lambda s, b, lim: _draw(s, b, False),
}


# ------------------------------------------------------------------------------------------------ the process
def _limit_memory(mb):
    """Cap what this process may add on top of the program itself, so a huge job fails alone and politely."""
    if not mb or not sys.platform.startswith("linux"):
        return
    import resource
    with open("/proc/self/status") as f:
        now = next(int(line.split()[1]) * 1024 for line in f if line.startswith("VmData"))
    cap = now + int(mb * 1024 * 1024)
    resource.setrlimit(resource.RLIMIT_DATA, (cap, cap))
    try:                                              # if the whole server runs short, stop this process first
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def _out_of_memory(e):
    """GDAL and matplotlib report a lack of memory in their own words, sometimes as the cause of another error."""
    seen = 0
    while e is not None and seen < 10:
        if isinstance(e, MemoryError) or re.search(r"bad_alloc|out of memory|cannot allocate|not enough memory|OutOfMemory", f"{type(e).__name__} {e}", re.I):
            return True
        e, seen = e.__cause__ or e.__context__, seen + 1
    return False


def serve(conn, limits):
    """Answer jobs until the server hangs up. Messages: (kind, session folder, body) -> (state, value)."""
    _limit_memory(limits.get("job_mb"))
    current = None
    while True:
        try:
            kind, folder, body = conn.recv()
        except (EOFError, OSError):
            return
        try:
            if OPEN_DOORS:
                raise RuntimeError(f"GDAL drivers that nobody has checked are active: {OPEN_DOORS}. See webapp/lockdown.py")
            if not os.path.isdir(os.path.join(folder, "data")):
                current = None
                raise ValueError("This upload has already been deleted from the server. Add the files again.")
            if current is None or current.dir != folder:
                current = Session(folder)
            answer = ("done", JOBS[kind](current, body, limits))
        except MemoryError:
            current = None
            answer = ("too_big", None)
        except ValueError as e:
            if _out_of_memory(e):
                current, answer = None, ("too_big", None)
            else:
                answer = ("failed", plain(e, folder))
        except Exception as e:
            if _out_of_memory(e):
                current, answer = None, ("too_big", None)
            else:
                answer = ("broken", traceback.format_exc())
        try:
            conn.send(answer)
        except (BrokenPipeError, OSError):
            return

