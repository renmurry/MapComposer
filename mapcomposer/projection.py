"""Choosing a map projection that measures true.

Areas, lengths and the scale bar are only right when one metre on the map is one metre on the ground.
Many "metre" projections are not like that: Web Mercator (Google / web map exports) stretches everything
around Kohima by about 11%, so a 10,000 m² plot would read 12,369 m². `stretch()` measures the real stretch
on the ground, and `pick_map_crs()` only accepts a projection when it is below MAX_STRETCH; otherwise the
map is drawn in the UTM zone of the data.
"""
import math

from pyproj import CRS, Geod, Transformer
from pyproj.aoi import AreaOfInterest
from pyproj.database import query_utm_crs_info

MAX_STRETCH = 0.01            # 1%: UTM stays below 0.1% inside its zone and about 0.5% one zone away
_GEOD = Geod(ellps="WGS84")


def unit_metres(crs):
    """How many metres one unit of a projected CRS is (1.0 for metres, 0.3048 for feet)."""
    try:
        return float(CRS(crs).axis_info[0].unit_conversion_factor) or 1.0
    except Exception:
        return 1.0


def ground_factors(crs, lon, lat):
    """(east, north): map metres per real metre at a place. (1, 1) is perfect. None when it cannot be worked out."""
    try:
        crs = CRS(crs)
        if not crs.is_projected:
            return None
        t = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        u, d, out = unit_metres(crs), 200.0, []
        for az in (90.0, 0.0):
            lo1, la1, _ = _GEOD.fwd(lon, lat, az + 180, d)
            lo2, la2, _ = _GEOD.fwd(lon, lat, az, d)
            (x1, x2), (y1, y2) = t.transform([lo1, lo2], [la1, la2])
            out.append(math.hypot(x2 - x1, y2 - y1) * u / (2 * d))
        return tuple(out) if all(math.isfinite(v) and v > 0 for v in out) else None
    except Exception:
        return None


def stretch(crs, lon, lat):
    """Largest error of lengths at a place, as a share (0.11 = 11% too long or too short). None if unknown."""
    f = ground_factors(crs, lon, lat)
    return None if f is None else max(abs(v - 1.0) for v in f)


def to_lonlat(crs, x, y):
    """(lon, lat) of a point, or None when it has no sensible place on Earth."""
    try:
        lon, lat = Transformer.from_crs(CRS(crs), "EPSG:4326", always_xy=True).transform(x, y)
    except Exception:
        return None
    if not (math.isfinite(lon) and math.isfinite(lat)) or abs(lat) > 90 or abs(lon) > 180:
        return None
    return lon, lat


def vector_centre(gdf):
    """A typical place in a layer. The median ignores a few stray features (such as points at 0,0)."""
    import numpy as np
    b = gdf.geometry.bounds.to_numpy()
    b = b[np.isfinite(b).all(axis=1)]
    if not len(b):
        return None
    return float(np.median((b[:, 0] + b[:, 2]) / 2)), float(np.median((b[:, 1] + b[:, 3]) / 2))


def layer_lonlat(layer):
    """(lon, lat) of the middle of an RLayer or VLayer, or None."""
    if layer.crs is None:
        return None
    if hasattr(layer, "gdf"):
        c = vector_centre(layer.gdf)
    else:
        b = layer.bounds
        c = ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
    return None if c is None else to_lonlat(layer.crs, *c)


def measures_true(crs, lonlat):
    """True when a CRS is projected, in metres, and close to true size at this place."""
    try:
        crs = CRS(crs)
        if not crs.is_projected or crs.axis_info[0].unit_name not in ("metre", "meter"):
            return False
    except Exception:
        return False
    if lonlat is None:
        return False
    s = stretch(crs, *lonlat)
    return s is not None and s <= MAX_STRETCH


def utm_for(lon, lat):
    info = query_utm_crs_info(datum_name="WGS 84", area_of_interest=AreaOfInterest(lon, lat, lon, lat))
    if not info:
        raise ValueError("The data lies outside the area UTM covers (near a pole?) - check its coordinate system.")
    return CRS.from_epsg(info[0].code)


def pick_map_crs(rasters, vectors):
    """Projection for a map: the data's own one when it measures true, else the UTM zone of the data.
    Returns (crs, note); note is "" when a layer's own CRS is used, else why UTM was chosen."""
    ordered = [r["layer"] for role in ("Basemap", "Classified", "Elevation", "Continuous") for r in rasters if r["role"] == role]
    ordered += [v["layer"] for v in vectors]
    place, stretched = None, None
    for lyr in ordered:
        if lyr.crs is None:
            continue
        ll = layer_lonlat(lyr)
        if measures_true(lyr.crs, ll):
            return CRS(lyr.crs), ""
        if ll and place is None:
            place = ll
        c = CRS(lyr.crs)
        if ll and c.is_projected and stretched is None:
            s = stretch(c, *ll)
            if s and s > MAX_STRETCH:
                stretched = (c.name, s)
    if place is None:
        if any(lyr.crs is not None for lyr in ordered):
            raise ValueError("The layers' coordinates do not fit their coordinate system, so the map cannot be placed. "
                             "Check the coordinate system of the data.")
        raise ValueError("No layer has a coordinate system - cannot place the map.")
    if stretched:
        return utm_for(*place), f"{stretched[0]} stretches lengths here by {stretched[1]:.0%}, so UTM is used to measure true"
    return utm_for(*place), "chosen automatically from the data location"
