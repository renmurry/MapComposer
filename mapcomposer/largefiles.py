"""Big files without the pain.

Rasters: a Cloud Optimized GeoTIFF (COG) is cut into tiles and carries smaller copies of itself
(overviews), so a map only reads the tiles it shows, at the detail the page needs. `is_cog_like()`
checks a raster, `make_cog()` converts one.

Vectors: a printed line cannot show detail finer than about a tenth of a millimetre, so heavy layers
are trimmed to the map frame and simplified to that size before drawing (`for_display`). Areas,
lengths and statistics always use the full, untouched geometry.
"""
import os

import rasterio
from rasterio.enums import Resampling

BIG_RASTER_MB = 50            # above this, a raster without tiles + overviews is slow to read
HEAVY_VERTICES = 100_000      # above this, a vector layer is simplified for drawing


def file_size_mb(path):
    """Size of a file, or of a folder such as a .gdb or an ESRI grid, in MB."""
    if os.path.isdir(path):
        total = 0
        for root, _, files in os.walk(path):
            total += sum(os.path.getsize(os.path.join(root, f)) for f in files)
        return total / 1e6
    if os.path.exists(path):
        return os.path.getsize(path) / 1e6
    return 0.0


def raster_layout(path):
    """dict(tiled, overviews, size_mb) for one raster."""
    with rasterio.open(path) as r:
        bs = r.block_shapes[0] if r.count else (0, 0)
        tiled = bool(r.profile.get("tiled")) or (bs[0] > 1 and bs[0] < r.height and bs[1] < r.width)
        overviews = r.overviews(1) if r.count else []
    return dict(tiled=tiled, overviews=len(overviews), size_mb=file_size_mb(path))


def is_cog_like(path):
    """True when reading a small part (or a small copy) of the raster is cheap: tiled and has overviews."""
    try:
        lay = raster_layout(path)
    except Exception:
        return False
    return lay["tiled"] and (lay["overviews"] > 0 or lay["size_mb"] < 10)


def make_cog(src_path, dst_path=None, classified=False):
    """Write a Cloud Optimized GeoTIFF copy. Classified rasters keep exact class values (nearest)."""
    dst_path = dst_path or os.path.splitext(src_path)[0] + "_cog.tif"
    rs = "NEAREST" if classified else "AVERAGE"
    with rasterio.open(src_path) as src:
        prof = src.profile.copy()
        for k in ("blockxsize", "blockysize", "tiled", "interleave", "photometric"):
            prof.pop(k, None)
        prof.update(driver="COG", compress="DEFLATE", overview_resampling=rs, BIGTIFF="IF_SAFER")
        if src.colorinterp and len(src.colorinterp) >= 3 and src.dtypes[0] == "uint8":
            prof.update(compress="DEFLATE")
        with rasterio.open(dst_path, "w", **prof) as dst:
            for i in range(1, src.count + 1):
                dst.write(src.read(i), i)
            try:
                dst.write_colormap(1, src.colormap(1))
            except Exception:
                pass
            dst.update_tags(**src.tags())
    return dst_path


def add_overviews(path, classified=False):
    """Cheaper than a full COG: build overviews inside a GeoTIFF in place."""
    with rasterio.open(path, "r+") as r:
        f = [2, 4, 8, 16, 32, 64]
        f = [x for x in f if min(r.width, r.height) / x >= 64] or [2]
        r.build_overviews(f, Resampling.nearest if classified else Resampling.average)
        r.update_tags(ns="rio_overview", resampling="nearest" if classified else "average")


def vertex_count(gdf):
    try:
        from shapely import get_num_coordinates
        return int(get_num_coordinates(gdf.geometry.values).sum())
    except Exception:
        return 0


def for_display(gdf, frame, tol):
    """Copy of a heavy layer for drawing only: features outside the frame dropped, shapes simplified to
    `tol` ground metres (about 0.1 mm on paper). Light layers come back unchanged."""
    if len(gdf) == 0 or vertex_count(gdf) <= HEAVY_VERTICES:
        return gdf
    minx, miny, maxx, maxy = frame.bounds
    pad = max(maxx - minx, maxy - miny) * 0.05
    g = gdf.cx[minx - pad:maxx + pad, miny - pad:maxy + pad]
    if len(g) and vertex_count(g) > HEAVY_VERTICES:
        g = g.copy()
        g["geometry"] = g.geometry.simplify(tol, preserve_topology=True)
        g = g[~g.geometry.is_empty]
    return g
