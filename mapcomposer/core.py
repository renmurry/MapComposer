"""The shared core: one small, plain-Python way in to MapComposer.

The Windows app, the batch mode and the web site all stand on the same modules (reading, context
detection, quality check, layout). This file wraps them into a handful of calls that need no window,
no Qt and no web framework:

    from mapcomposer import core
    data = core.open_data("D:/survey/ward_7")          # read a folder (or core.open_data(files=[...]))
    print(core.quality_text(data))                     # check it before composing
    info = core.describe(data)                         # JSON-friendly list of layers, fields, suggestions
    core.set_layer(data, "v0", role="Admin", label_field="WARD_NAME")
    result = core.make_map(data, core.MapRequest(template="admin_map", title="Ward 7"), "D:/out/ward7")

Nothing in here imports PySide6, so the core runs on a server as well as on a desktop.
"""
import math
import os
from dataclasses import dataclass, field

from .detect import scan, context
from .choices import (options, CREDIT, ORIENTATIONS, CLASSIFY, PAPERS, POSITIONING, MAX_SCALE,   # noqa: F401
                      VROLES, RROLES)
from .templates import load_templates, suggest
from .compose import compose, Job
from .styles import load_themes
from . import layouts as lay
from .quality import check_scan, report_text
from .largefiles import file_size_mb

# ------------------------------------------------------------------------------------------- reading
def open_data(folder=None, files=(), check=True):
    """Read a folder (with sub-folders) and/or a list of files. Returns the scan dict with stable layer ids
    ("r0", "r1"... for rasters, "v0", "v1"... for vectors) and a quality report under "quality".
    check=False leaves the report out (it is made when first asked for)."""
    sc = scan(folder, list(files))
    for i, r in enumerate(sc["rasters"]):
        r["id"] = f"r{i}"
    for i, v in enumerate(sc["vectors"]):
        v["id"] = f"v{i}"
        v.setdefault("classify", "auto")
        v.setdefault("classes", 5)
        v["order"] = i
    sc["quality"] = check_scan(sc) if check else None
    return sc


def recheck(sc):
    """Run the quality check again (after roles or fields changed)."""
    sc["quality"] = check_scan(sc)
    return sc["quality"]


def quality_text(sc):
    return report_text(sc.get("quality") or recheck(sc))


def _layer(sc, layer_id):
    for x in sc["rasters"] + sc["vectors"]:
        if x.get("id") == layer_id:
            return x
    raise ValueError("That layer is not part of this data any more. Load the data again.")


def _whole(v, what):
    """A whole number from user input, or a plain message."""
    try:
        f = float(v)
        if math.isfinite(f) and f == int(f) and not isinstance(v, bool):
            return int(f)
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError(f"{what} must be a whole number")


def set_layer(sc, layer_id, **changes):
    """Change how one layer is used. Vectors: role, style_field, label_field, classify, classes, order.
    Rasters: role, bands. Unknown roles or fields raise ValueError with a plain message."""
    x = _layer(sc, layer_id)
    lyr = x["layer"]
    is_vec = x["id"].startswith("v")
    for k, val in changes.items():
        if val is None:
            continue
        if k == "role":
            allowed = VROLES if is_vec else RROLES
            if val not in allowed:
                raise ValueError(f"{lyr.name}: role must be one of {', '.join(allowed)}")
            x["role"] = val
        elif k in ("style_field", "label_field") and is_vec:
            if val and val not in lyr.fields:
                raise ValueError(f"{lyr.name}: there is no field called '{val}'")
            x[k] = val or ""
        elif k == "classify" and is_vec:
            if val not in CLASSIFY:
                raise ValueError(f"classify must be one of {', '.join(CLASSIFY)}")
            x["classify"] = val
        elif k == "classes" and is_vec:
            x["classes"] = max(3, min(9, _whole(val, f"{lyr.name}: number of classes")))
        elif k == "order":
            x["order"] = _whole(val, f"{lyr.name}: layer order")
        elif k == "bands" and not is_vec:
            b = [_whole(n, f"{lyr.name}: bands") for n in (val if isinstance(val, (list, tuple)) else [val])]
            if len(b) == 1:
                b = b * 3
            if len(b) != 3:
                raise ValueError(f"{lyr.name}: choose three bands (red, green, blue), for example 3,2,1")
            if any(n < 1 or n > lyr.count for n in b):
                raise ValueError(f"{lyr.name}: bands must be between 1 and {lyr.count}")
            x["bands"] = b
        else:
            raise ValueError(f"Unknown setting '{k}' for {lyr.name}")
    return x


# ------------------------------------------------------------------------------------------- describing
def _crs_label(c):
    if c is None:
        return "none"
    try:
        from pyproj import CRS
        return CRS(c).name
    except Exception:
        return str(c)


def describe(sc):
    """Everything a user interface needs to show, as plain JSON-friendly values."""
    q = sc.get("quality") or recheck(sc)
    layers = []
    for r in sc["rasters"]:
        rl = r["layer"]
        layers.append(dict(
            id=r["id"], name=rl.name, type="raster", kind=rl.kind, role=r["role"], roles=list(RROLES),
            crs=_crs_label(rl.crs), bands=r["bands"], band_count=rl.count,
            size=f"{rl.width:,} x {rl.height:,} px", resolution_m=round(rl.res_m, 4),
            file_mb=round(file_size_mb(rl.path), 2), quality=q["layers"].get(rl.name, "ok")))
    for v in sc["vectors"]:
        lyr = v["layer"]
        layers.append(dict(
            id=v["id"], name=lyr.name, type="vector", kind=lyr.kind, role=v["role"], roles=list(VROLES),
            crs=_crs_label(lyr.crs), features=len(lyr), fields=list(lyr.fields),
            style_fields=lyr.string_fields() + [f for f in lyr.numeric_fields() if f not in lyr.string_fields()],
            numeric_fields=lyr.numeric_fields(), style_field=v["style_field"], label_field=v["label_field"],
            classify=v.get("classify", "auto"), classes=v.get("classes", 5),
            quality=q["layers"].get(lyr.name, "ok")))
    ranked = suggest(load_templates(), context(sc))
    return dict(name=sc["name"], layers=layers, warnings=list(sc["warnings"]), quality=q,
                suggested=[t["id"] for s, t in ranked if s > 0], suggested_layouts=lay.suggest(sc))


# ------------------------------------------------------------------------------------------- composing
@dataclass
class MapRequest:
    """What the user decides. Empty strings / zero mean "use the map type's default"."""
    template: str = ""            # map type id, e.g. "admin_map"; empty = best suggestion
    theme: str = "classic"        # empty = the colours that belong to the layout
    layout: str = ""              # one of the ten in layouts.py, e.g. "big_title"; empty = the original fixed panel
    edits: dict = field(default_factory=dict)   # what the user moved, resized, hid, reworded or restyled (see layouts.py)
    title: str = ""               # may use {name}, {district}, {ward}... (see the templates)
    subtitle: str = None          # None = template default, "" = no subtitle
    name: str = ""                # fills {name}; defaults to the folder name
    prepared_by: str = CREDIT
    source: str = ""
    date: str = ""
    disclaimer: str = ""
    positioning: str = "none"     # none | gnss | rtk | gcp: how positions were surveyed (site plans print it)
    rmse: str = ""                # with "gcp": the error found at the control points, e.g. "0.04 m"
    paper: str = ""               # A4 / A3 / A2 / A1
    orientation: str = ""         # landscape / portrait
    scale: int = 0                # 0 = automatic
    layer_order: str = "role"     # role | table
    contours: bool = None
    contour_interval: float = 0
    png_dpi: int = 200
    extra: dict = field(default_factory=dict)


def pick_template(sc, template_id=""):
    T = load_templates()
    if template_id:
        t = next((t for t in T if t["id"] == template_id), None)
        if t is None:
            raise ValueError(f"Unknown map type '{template_id}'")
        return t
    ranked = suggest(T, context(sc))
    return ranked[0][1]


def make_job(sc, req: MapRequest, out_base, write_pdf=True, write_png=True, place_index=None):
    if req.paper and req.paper not in PAPERS:
        raise ValueError(f"Paper must be one of {', '.join(PAPERS)}")
    if req.orientation and req.orientation not in ORIENTATIONS:
        raise ValueError("Orientation must be landscape or portrait")
    if req.layout and req.layout not in lay.LAYOUTS:
        raise ValueError(f"Unknown layout '{req.layout}'")
    theme = req.theme or lay.default_theme(req.layout)
    if theme not in load_themes():
        raise ValueError(f"Unknown theme '{theme}'")
    if (req.positioning or "none") not in POSITIONING:
        raise ValueError(f"Positioning must be one of {', '.join(POSITIONING)}")
    if not 0 <= int(req.scale or 0) <= MAX_SCALE:
        raise ValueError(f"Scale must be between 1:1 and 1:{MAX_SCALE:,}, or Auto")
    t = pick_template(sc, req.template)
    texts = dict(name=req.name or sc["name"], title=req.title, subtitle=req.subtitle, prepared_by=req.prepared_by,
                 source=req.source, disclaimer=req.disclaimer, positioning=req.positioning or "none", rmse=req.rmse,
                 **req.extra)
    if req.date:
        texts["date"] = req.date
    vectors = sorted(sc["vectors"], key=lambda v: v.get("order", 0))
    kw = dict(template=t, rasters=sc["rasters"], vectors=vectors, out_base=out_base, texts=texts, theme=theme,
              layout=req.layout, edits=req.edits or {},
              paper=req.paper, orientation=req.orientation, scale=int(req.scale or 0), layer_order=req.layer_order,
              contours=req.contours, contour_interval=req.contour_interval or 0, png_dpi=int(req.png_dpi),
              write_pdf=write_pdf, write_png=write_png, place_index=place_index)
    return Job(**kw)


def make_map(sc, req: MapRequest, out_base, write_pdf=True, write_png=True, preview=False, log=lambda m: None,
             place_index=None):
    """Compose one map. Returns dict(outputs=[paths], warnings=[...], scale, crs, theme, template)."""
    os.makedirs(os.path.dirname(os.path.abspath(out_base)), exist_ok=True)
    job = make_job(sc, req, out_base, write_pdf, write_png, place_index)
    r = compose(job, preview=preview, log=log)
    return dict(outputs=r["outputs"], warnings=list(r["warnings"]), scale=r.get("scale"), crs=r.get("crs"),
                theme=r.get("theme"), template=job.template["id"], layout=req.layout, elements=r.get("elements", []))
