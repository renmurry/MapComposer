"""Drawing big things in small memory.

Images: matplotlib turns a whole picture into 32-bit floats (16 bytes per pixel, several copies) before it draws
it, so one A3 ortho needs over 600 MB. `show_rgba()` hands the picture over in thin strips instead: the result
is the same, the memory is that of one strip.

Polygons: one matplotlib object per building costs about 5 KB each and is slow. `fill_polygons()` and
`outline_polygons()` join thousands of shapes into one path.
"""
import numpy as np
import shapely
from matplotlib.patches import PathPatch
from matplotlib.path import Path
from matplotlib.transforms import Bbox, TransformedBbox

STRIP_PIXELS = 700_000        # pixels handled at a time; smaller pictures are drawn in one go
MANY_SHAPES = 400           # layers with more shapes than this are drawn as joined paths
SHAPES_PER_PATH = 1_500


# ------------------------------------------------------------------------------------------------ images
def show_rgba(ax, rgba, extent, interpolation="lanczos", zorder=0):
    """Draw a uint8 RGBA picture (row 0 at the top) on an axes; extent = (left, right, bottom, top)."""
    h, w = rgba.shape[:2]
    if h * w <= 2 * STRIP_PIXELS:
        return [ax.imshow(rgba, extent=extent, origin="upper", interpolation=interpolation, zorder=zorder)]
    left, right, bottom, top = extent
    row = (top - bottom) / h
    step = max(16, STRIP_PIXELS // w)
    edge = 6                                       # extra rows so the smoothing sees its neighbours
    out = []
    for r0 in range(0, h, step):
        r1 = min(h, r0 + step)
        a, b = max(0, r0 - edge), min(h, r1 + edge)
        im = ax.imshow(rgba[a:b], extent=(left, right, top - b * row, top - a * row), origin="upper",
                       interpolation=interpolation, zorder=zorder)
        # each strip shows its own rows plus one, so no hairline can appear between two strips
        lo, hi = top - min(h, r1 + 1) * row, top - r0 * row
        im.set_clip_path(None)
        im.set_clip_box(_Inside(Bbox.from_extents(left, lo, right, hi), ax))
        out.append(im)
    return out


class _Inside(TransformedBbox):
    """A box in map coordinates, kept inside the map frame."""

    def __init__(self, box, ax):
        super().__init__(box, ax.transData)
        self._ax = ax

    def get_points(self):
        a = Bbox(super().get_points())
        both = Bbox.intersection(a, self._ax.bbox)
        return (both or Bbox.from_bounds(a.x0, a.y0, 0, 0)).get_points()


def stretch_to_bytes(arr, mask):
    """Bands to 0-255 for display: 2-98% contrast stretch, except 8-bit RGB that is already bright enough."""
    out = np.zeros(arr.shape, dtype=np.uint8)
    any_valid = bool(mask.any())
    for i in range(arr.shape[0]):
        band = arr[i]
        v = band[mask] if any_valid else band.ravel()
        if v.size > 4_000_000:                     # an even sample gives the same stretch
            v = v[:: v.size // 2_000_000]
        if np.issubdtype(v.dtype, np.floating):
            v = v[np.isfinite(v)]
        if arr.dtype == np.uint8 and arr.shape[0] == 3 and v.size and np.percentile(v, 99) > 150:
            out[i] = band
            continue
        lo, hi = (np.percentile(v, [2, 98]) if v.size else (0, 1))
        k = 255.0 / max(float(hi) - float(lo), 1e-9)
        if arr.dtype == np.uint8:
            lut = np.clip((np.arange(256) - lo) * k, 0, 255).astype(np.uint8)
            out[i] = lut[band]
            continue
        for r in range(0, band.shape[0], 256):
            part = np.nan_to_num(band[r:r + 256].astype("float64"), nan=lo, posinf=hi, neginf=lo)
            out[i, r:r + 256] = np.clip((part - lo) * k, 0, 255).astype(np.uint8)
    return out


def with_alpha(rgb, mask):
    """(3, h, w) bytes + mask -> (h, w, 4) bytes."""
    out = np.empty(rgb.shape[1:] + (4,), dtype=np.uint8)
    for i in range(3):
        out[..., i] = rgb[i]
    out[..., 3] = np.where(mask, 255, 0)
    return out


def ramp_to_rgba(z, mask, cmap, lo, hi, alpha=1.0):
    """One band of numbers -> (h, w, 4) bytes through a colour ramp."""
    lut = (cmap(np.linspace(0, 1, 1024))[:, :3] * 255 + 0.5).astype(np.uint8)
    out = np.empty(z.shape + (4,), dtype=np.uint8)
    k = 1023.0 / max(float(hi) - float(lo), 1e-12)
    for r in range(0, z.shape[0], 256):
        part = np.nan_to_num(z[r:r + 256].astype("float64"), nan=lo, posinf=hi, neginf=lo)
        out[r:r + 256, :, :3] = lut[np.clip((part - lo) * k + 0.5, 0, 1023).astype(np.int32)]
    out[..., 3] = np.where(mask, int(round(alpha * 255)), 0)
    return out


# ------------------------------------------------------------------------------------------------ polygons
def _paths(geoms):
    """Matplotlib paths, SHAPES_PER_PATH polygons in each."""
    parts = shapely.get_parts(np.asarray(geoms, dtype=object))
    parts = parts[shapely.get_type_id(parts) == 3]
    parts = shapely.orient_polygons(parts)
    for i in range(0, len(parts), SHAPES_PER_PATH):
        rings, _ = shapely.get_rings(parts[i:i + SHAPES_PER_PATH], return_index=True)
        xy, ring_of = shapely.get_coordinates(rings, return_index=True)
        if not len(xy):
            continue
        codes = np.full(len(xy), Path.LINETO, dtype=Path.code_type)
        first = np.r_[True, ring_of[1:] != ring_of[:-1]]
        codes[first] = Path.MOVETO
        codes[np.r_[first[1:], True]] = Path.CLOSEPOLY
        yield Path(xy, codes)


def fill_polygons(ax, gdf, color, alpha, zorder):
    if len(gdf) <= MANY_SHAPES:
        gdf.plot(ax=ax, color=color, alpha=alpha, edgecolor="none", zorder=zorder)
        return
    for p in _paths(gdf.geometry.values):
        ax.add_artist(PathPatch(p, facecolor=color, alpha=alpha, edgecolor="none", linewidth=0, zorder=zorder))


def outline_polygons(ax, gdf, color, linewidth, zorder, alpha=None, path_effects=None):
    if len(gdf) <= MANY_SHAPES:
        gdf.boundary.plot(ax=ax, color=color, linewidth=linewidth, alpha=alpha, zorder=zorder, path_effects=path_effects)
        return
    for p in _paths(gdf.geometry.values):
        ax.add_artist(PathPatch(p, facecolor="none", edgecolor=color, linewidth=linewidth, alpha=alpha, zorder=zorder,
                                joinstyle="round", path_effects=path_effects))


# ------------------------------------------------------------------------------------------------ lines
def draw_lines(ax, gdf, color, linewidth, zorder, linestyle="-", path_effects=None):
    if len(gdf) <= MANY_SHAPES:
        gdf.plot(ax=ax, color=color, linewidth=linewidth, zorder=zorder, linestyle=linestyle, path_effects=path_effects)
        return
    parts = shapely.get_parts(gdf.geometry.values)
    parts = parts[shapely.get_type_id(parts) == 1]
    for i in range(0, len(parts), SHAPES_PER_PATH):
        xy, line_of = shapely.get_coordinates(parts[i:i + SHAPES_PER_PATH], return_index=True)
        if not len(xy):
            continue
        codes = np.full(len(xy), Path.LINETO, dtype=Path.code_type)
        codes[np.r_[True, line_of[1:] != line_of[:-1]]] = Path.MOVETO
        ax.add_artist(PathPatch(Path(xy, codes), facecolor="none", edgecolor=color, linewidth=linewidth, zorder=zorder,
                                linestyle=linestyle, joinstyle="round", path_effects=path_effects))


def point_xy(gdf):
    """x and y of every point in a layer (multi-points give several); other shapes are skipped."""
    parts = shapely.get_parts(gdf.geometry.values)
    c = shapely.get_coordinates(parts[shapely.get_type_id(parts) == 0])
    return c[:, 0], c[:, 1]


def draw_overview(ax, gdf, fill, edge, linewidth):
    """The small location map: shape and outline only."""
    if len(gdf) <= MANY_SHAPES:
        gdf.plot(ax=ax, color=fill, linewidth=linewidth, edgecolor=edge)
        return
    kinds = shapely.get_type_id(shapely.get_parts(gdf.geometry.values))
    if (kinds == 3).any():
        for p in _paths(gdf.geometry.values):
            ax.add_artist(PathPatch(p, facecolor=fill, edgecolor=edge, linewidth=linewidth))
    if (kinds == 1).any():
        draw_lines(ax, gdf, edge, linewidth, 1)
    if (kinds == 0).any():
        ax.scatter(*point_xy(gdf), s=1, c=edge)


# ------------------------------------------------------------------------------------------------ relief
def hillshade(z, cell, azimuth=315.0, altitude=45.0):
    """Light and shadow (0-1) of a height grid, row 0 at the north; worked out a band of rows at a time."""
    az, alt = np.radians(90.0 - azimuth), np.radians(altitude)
    lx, ly, lz = np.cos(az) * np.cos(alt), np.sin(az) * np.cos(alt), np.sin(alt)
    h = z.shape[0]
    out = np.full(z.shape, 0.5, dtype=np.float32)
    if min(z.shape) < 2:
        return out
    for r0 in range(0, h, 400):
        r1 = min(h, r0 + 400)
        a, b = max(0, r0 - 1), min(h, r1 + 1)
        if b - a < 2:
            a = max(0, b - 2)
        dy, dx = np.gradient(z[a:b].astype("float64"), -cell, cell)
        v = (-dx * lx - dy * ly + lz) / np.sqrt(dx * dx + dy * dy + 1.0)
        out[r0:r1] = v[r0 - a:r1 - a]
    lo, hi = float(out.min()), float(out.max())
    if hi - lo > 1e-6:
        out -= lo
        out /= (hi - lo)
    return np.clip(out, 0, 1, out=out)


def relief_rgba(z, gaps, cmap, lo, hi, cell, opacity=1.0, shaded=True):
    """Coloured heights with soft shading -> (h, w, 4) bytes. `gaps` are the cells without data."""
    out = ramp_to_rgba(z, ~gaps, cmap, lo, hi, opacity)
    if shaded:
        s = hillshade(z, cell)
        for r in range(0, z.shape[0], 256):
            c = out[r:r + 256, :, :3].astype(np.float32) / 255
            k = s[r:r + 256, :, None]
            out[r:r + 256, :, :3] = (np.clip(2 * k * c + (1 - 2 * k) * c * c, 0, 1) * 255 + 0.5).astype(np.uint8)
    return out
