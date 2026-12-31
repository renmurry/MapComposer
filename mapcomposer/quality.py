"""Data quality check: looks at every layer before a map is composed and says what is fine, what is odd
and what will break the map. Nothing here changes the data.

Each finding is a dict(layer, level, check, message):
    level "ok"      all good
          "info"    worth knowing, the map will still be right (e.g. lat/long data will be reprojected)
          "warning" the map may look wrong or misleading (e.g. half the attribute values are empty)
          "error"   this layer cannot be placed or drawn (e.g. no coordinate system and no way to guess)
"""
import math

import numpy as np
import pandas as pd
from pyproj import CRS
from rasterio.warp import transform_bounds

from .projection import stretch, layer_lonlat, MAX_STRETCH
from .largefiles import raster_layout, BIG_RASTER_MB, vertex_count, HEAVY_VERTICES

LEVELS = ("ok", "info", "warning", "error")
_SKIP_FIELDS = {"fid", "objectid", "id", "shape_leng", "shape_area", "shape_length"}


def _f(layer, level, check, message):
    return dict(layer=layer, level=level, check=check, message=message)


def _crs_name(c):
    try:
        return CRS(c).name
    except Exception:
        return str(c)


def _bounds_ll(crs, b):
    """Bounds (minx, miny, maxx, maxy) in lon/lat, or None when the CRS is unknown."""
    if crs is None:
        return None
    try:
        return transform_bounds(CRS(crs).to_wkt(), "EPSG:4326", *b)
    except Exception:
        return None


def _crs_finding(name, lyr):
    """What a projected coordinate system does to measurements at this place."""
    c, ll = CRS(lyr.crs), layer_lonlat(lyr)
    if ll is None:
        return _f(name, "error", "crs", f"The coordinates do not fit the coordinate system {c.name} - it is probably wrong.")
    s = stretch(c, *ll)
    if s is not None and s > MAX_STRETCH:
        return _f(name, "info", "crs", f"{c.name} stretches lengths here by about {s:.0%}. The map and its areas and "
                                       "lengths are worked out in the right UTM zone instead, so they are true.")
    return _f(name, "ok", "crs", f"Coordinate system: {c.name}")


def _overlaps(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


# ----------------------------------------------------------------------------------------------- vectors
def check_vector(v):
    lyr = v["layer"]
    name, g = lyr.name, lyr.gdf
    out = []
    if lyr.crs is None:
        out.append(_f(name, "warning", "crs", "No coordinate system. It will be assumed to match the map "
                                              "(fine for DXF/CSV in the same UTM zone, wrong otherwise)."))
    else:
        c = CRS(lyr.crs)
        if c.is_geographic:
            out.append(_f(name, "info", "crs", f"In lat/long ({c.name}); it will be placed in the right UTM zone."))
        else:
            out.append(_crs_finding(name, lyr) if len(g) else _f(name, "ok", "crs", f"Coordinate system: {c.name}"))
    if len(g) == 0:
        out.append(_f(name, "error", "empty", "No features with a shape - nothing to draw."))
        return out
    out.append(_f(name, "ok", "count", f"{len(g):,} feature(s), {lyr.kind}"))
    if getattr(lyr, "dropped_empty", 0):
        out.append(_f(name, "warning", "geometry", f"{lyr.dropped_empty:,} feature(s) had no shape and were left out."))
    if getattr(lyr, "fixed_invalid", 0):
        out.append(_f(name, "info", "geometry", f"{lyr.fixed_invalid:,} broken shape(s) (self-crossing etc.) "
                                                "were repaired automatically."))
    if lyr.kind == "Mixed":
        out.append(_f(name, "warning", "geometry", "Mixes points, lines and polygons; styling may look odd."))
    if lyr.kind == "Polygon":
        try:
            a = g.to_crs(g.estimate_utm_crs()).area if g.crs is not None and CRS(g.crs).is_geographic else g.area
            tiny = int((a < 0.01).sum())
            if tiny:
                out.append(_f(name, "warning", "geometry", f"{tiny:,} polygon(s) are smaller than 0.01 m² (slivers?)."))
        except Exception:
            pass
    try:
        dup = int(g.geometry.normalize().to_wkb().duplicated().sum()) if len(g) <= 200_000 else 0
        if dup:
            out.append(_f(name, "warning", "duplicates", f"{dup:,} feature(s) are exact copies of another feature."))
    except Exception:
        pass
    # attributes
    empty_cols, sparse_cols = [], []
    for col in lyr.fields:
        if col.lower() in _SKIP_FIELDS:
            continue
        s = g[col]
        blank = s.isna()
        if s.dtype == object or pd.api.types.is_string_dtype(s):
            blank |= s.astype(str).str.strip().isin(["", "nan", "None", "NULL", "null"])
        share = float(blank.mean())
        if share == 1.0:
            empty_cols.append(col)
        elif share >= 0.2:
            sparse_cols.append(f"{col} ({share:.0%} empty)")
    if not lyr.fields:
        out.append(_f(name, "info", "attributes", "No attribute fields - it can be drawn but not labelled or styled by value."))
    if empty_cols:
        out.append(_f(name, "warning", "attributes", "Completely empty field(s): " + ", ".join(empty_cols)))
    if sparse_cols:
        out.append(_f(name, "warning", "attributes", "Fields with many empty values: " + ", ".join(sparse_cols)))
    for key in ("style_field", "label_field"):
        f = v.get(key)
        if f and f in g.columns:
            miss = int(g[f].isna().sum())
            if miss:
                what = "Style" if key == "style_field" else "Label"
                out.append(_f(name, "warning", "attributes", f"{what} field '{f}' is empty for {miss:,} feature(s)."))
    # extent sanity
    b = g.total_bounds
    if lyr.crs is not None and CRS(lyr.crs).is_geographic:
        if b[0] < -180 or b[2] > 180 or b[1] < -90 or b[3] > 90:
            out.append(_f(name, "error", "extent", "Coordinates are outside the range of lat/long - the coordinate "
                                                   "system is probably wrong (projected numbers labelled as lat/long?)."))
        elif abs(b[0]) < 1e-6 and abs(b[1]) < 1e-6:
            out.append(_f(name, "warning", "extent", "Some features sit at 0,0 (null island) - missing coordinates?"))
    nv = vertex_count(g)
    if nv > HEAVY_VERTICES:
        out.append(_f(name, "info", "size", f"Heavy layer ({nv:,} vertices); it will be simplified for drawing only - "
                                            "areas and lengths use the full shapes."))
    return out


# ----------------------------------------------------------------------------------------------- rasters
def check_raster(r, sample_px=512):
    rl = r["layer"]
    name = rl.name
    out = []
    if rl.crs is None:
        out.append(_f(name, "error", "crs", "No coordinate system - the raster cannot be placed on the map."))
    elif rl.crs.is_projected:
        out.append(_crs_finding(name, rl))
    else:
        out.append(_f(name, "ok", "crs", f"Coordinate system: {rl.crs.name}"))
    res = f"{rl.res_m * 100:.1f} cm" if rl.res_m < 1 else f"{rl.res_m:,.1f} m"
    out.append(_f(name, "ok", "size", f"{rl.width:,} x {rl.height:,} px, {rl.count} band(s), {res} pixels, "
                                      f"looks like: {rl.kind}"))
    if rl.nodata is None and not rl.has_alpha and rl.kind != "rgb":
        out.append(_f(name, "info", "nodata", "No 'nodata' value set - empty edges may show as a solid colour."))
    # sample the data at low resolution
    try:
        import rasterio
        from rasterio.enums import Resampling
        with rasterio.open(rl.path) as ds:
            f = max(1, int(max(ds.width, ds.height) / sample_px))
            a = ds.read(1, out_shape=(max(1, ds.height // f), max(1, ds.width // f)),
                        resampling=Resampling.nearest, masked=True)
        valid = a.compressed()
        empty = 1 - valid.size / max(1, a.size)
        if valid.size == 0:
            out.append(_f(name, "error", "values", "Every pixel is nodata - nothing to draw."))
        else:
            if empty > 0.5:
                out.append(_f(name, "info", "values", f"About {empty:.0%} of the image is nodata (normal for "
                                                      "drone orthos, odd for a full scene)."))
            if np.nanmin(valid) == np.nanmax(valid):
                out.append(_f(name, "warning", "values", f"Every pixel has the same value ({valid[0]}) - flat image?"))
            if rl.kind == "elevation":
                lo, hi = float(np.nanmin(valid)), float(np.nanmax(valid))
                if lo < -500 or hi > 9000:
                    out.append(_f(name, "warning", "values", f"Heights run from {lo:,.0f} to {hi:,.0f} - check the "
                                                             "units and nodata value."))
    except Exception as e:
        out.append(_f(name, "warning", "values", f"Could not sample the pixels: {e}"))
    if rl.kind == "classified":
        named = [c for c in (rl.classes or {}).values() if not str(c.get("name", "")).startswith("Class ")]
        if not named:
            out.append(_f(name, "info", "classes", "Classes have no names. Add a CSV with the same name "
                                                   "(value,name,#colour) to get a proper legend."))
    # large-file readiness
    try:
        lay = raster_layout(rl.path)
        if lay["size_mb"] > BIG_RASTER_MB and not (lay["tiled"] and lay["overviews"]):
            out.append(_f(name, "warning", "size", f"{lay['size_mb']:,.0f} MB and not cloud optimised (no tiles/overviews): "
                                                   "slow to read. Convert it to a COG."))
    except Exception:
        pass
    return out


# ----------------------------------------------------------------------------------------------- all layers
def check_scan(sc):
    """Quality report for a scan() result: dict(findings=[...], layers={name: worst level}, summary=str)."""
    findings = []
    for r in sc["rasters"]:
        findings += check_raster(r)
    for v in sc["vectors"]:
        findings += check_vector(v)
    # layers that lie far from all the others: usually a wrong coordinate system
    boxes = []
    for r in sc["rasters"]:
        if r["role"] != "Ignore":
            boxes.append((r["layer"].name, _bounds_ll(r["layer"].crs, r["layer"].bounds)))
    for v in sc["vectors"]:
        if v["role"] != "Ignore" and len(v["layer"]):
            boxes.append((v["layer"].name, _bounds_ll(v["layer"].crs, tuple(v["layer"].gdf.total_bounds))))
    known = [(n, b) for n, b in boxes if b is not None and all(map(math.isfinite, b))]
    if len(known) >= 2:
        for n, b in known:
            others = [o for m, o in known if m != n]
            if not any(_overlaps(b, o) for o in others):
                findings.append(_f(n, "warning", "extent", "Does not overlap any other layer - wrong coordinate "
                                                           "system, or a different place?"))
    crss = {_crs_name(r["layer"].crs) for r in sc["rasters"] if r["layer"].crs is not None}
    crss |= {_crs_name(v["layer"].crs) for v in sc["vectors"] if v["layer"].crs is not None}
    if len(crss) > 1:
        findings.append(_f("All layers", "info", "crs", f"{len(crss)} different coordinate systems "
                                                        f"({', '.join(sorted(crss))}); all are reprojected to one map projection."))
    worst = {}
    for x in findings:
        if LEVELS.index(x["level"]) > LEVELS.index(worst.get(x["layer"], "ok")):
            worst[x["layer"]] = x["level"]
        worst.setdefault(x["layer"], "ok")
    n = {lv: sum(1 for x in findings if x["level"] == lv) for lv in LEVELS}
    if not sc["rasters"] and not sc["vectors"]:
        summary = "No map layers found. Check the files are GIS data (a shapefile needs its .shp, .shx, .dbf and .prj)."
    elif n["error"]:
        summary = f"{n['error']} problem(s) to fix before composing, {n['warning']} warning(s)."
    elif n["warning"]:
        summary = f"Ready to compose, with {n['warning']} warning(s) worth a look."
    else:
        summary = "All layers look good."
    return dict(findings=findings, layers=worst, counts=n, summary=summary)


def report_text(q):
    """Plain-text version of a report (for the desktop log and the command line)."""
    lines = ["Quality check: " + q["summary"]]
    for x in q["findings"]:
        if x["level"] != "ok":
            lines.append(f"  [{x['level']}] {x['layer']}: {x['message']}")
    return "\n".join(lines)
