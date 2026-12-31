"""Where to write the name of an area, and what its legend has to say.

A name belongs inside its own area, clear of the border. The best spot is looked for in this order: near the
middle of the widest part, on one line or broken into two or three, then a little smaller. A name that nearly fits may
touch the border; one that would lie mostly over its neighbours is left off.
"""
import math

import numpy as np
import shapely

from . import textfit as tf

LEAST_MM2 = 40.0              # an area smaller than this on the paper gets no name on the map
PAD_MM = 0.7                  # clear space between a name and the border
MOSTLY = 0.75                 # a name that does not fit is kept if this share of it stands in its own area
MANY = 400                    # above this many areas, look at fewer spots for each


def _broken(text, font):
    """The ways to write a name: on one line, or in two or three lines of about the same length."""
    words = text.split()
    out = [[text]]
    for n in (2, 3):
        if len(words) >= n:
            total = tf.width(text, 10, font)
            lines = tf.wrap(text, 10, max(max(tf.width(w, 10, font) for w in words), total / n * 1.15), font)
            if 1 < len(lines) <= n + 1 and lines not in out:
                out.append(lines)
    return out if tf.width(text, 10, font) <= 45 else (out[1:] or out)


def _spots(area, many):
    """Points inside the area to try, the middle of its widest part first."""
    minx, miny, maxx, maxy = area.bounds
    circle = shapely.maximum_inscribed_circle(area, tolerance=max(maxx - minx, maxy - miny) / 100)
    mid = shapely.get_coordinates(circle)[0]
    pts = [mid, shapely.get_coordinates(area.representative_point())[0], shapely.get_coordinates(area.centroid)[0]]
    n = 7 if many else 21
    gx, gy = np.meshgrid(np.linspace(minx, maxx, n + 2)[1:-1], np.linspace(miny, maxy, n + 2)[1:-1])
    grid = np.c_[gx.ravel(), gy.ravel()]
    grid = grid[np.argsort(np.hypot(grid[:, 0] - mid[0], grid[:, 1] - mid[1]))]
    pts = np.vstack([pts, grid])
    return pts[shapely.contains_xy(area, pts[:, 0], pts[:, 1])]


def place_names(names, geoms, frame, mpp, S, family):
    """One entry per area: dict(text, x, y, size, inside) or None when it is too small to carry a name.
    mpp: ground metres per millimetre of paper. S: paper scale (A3 = 1). size is in A3 points."""
    font = (family, True, False)
    least = 5.0 / S if S <= 1 else max(3.5, 5.0 / S)             # never under 5 points on the real paper
    many = len(geoms) > MANY
    out = []
    for name, geom in zip(names, geoms):
        text = " ".join(str(name).split()) if name is not None else ""
        if text in ("", "nan", "None") or geom is None or geom.is_empty or geom.area / mpp ** 2 < LEAST_MM2:
            out.append(None); continue
        seen = geom if frame.contains(geom) else geom.intersection(frame)      # only the part that is on the map
        parts = [p for p in shapely.get_parts(seen) if p.geom_type == "Polygon"]
        if not parts:
            out.append(None); continue
        area = max(parts, key=lambda p: p.area)
        slim = area.simplify(0.15 * mpp)
        area = slim if slim.is_valid and not slim.is_empty and slim.geom_type == "Polygon" else area
        pts = _spots(area, many)
        if not len(pts):
            out.append(None); continue
        shapely.prepare(area)
        full = min(10.0, max(least, math.sqrt(geom.area) / mpp / S / 4.0))
        found = fallback = None
        for size in dict.fromkeys(max(least, full * k) for k in (1.0, 0.85, 0.72, 0.6, 0.0)):
            tries = []
            for lines in _broken(text, font):
                w = (max(tf.width(x, size, font) for x in lines) + 2 * PAD_MM) * S * mpp / 2
                h = (len(lines) * tf.line_h(size) + 2 * PAD_MM) * S * mpp / 2
                boxes = shapely.box(pts[:, 0] - w, pts[:, 1] - h, pts[:, 0] + w, pts[:, 1] + h)
                ok = np.flatnonzero(shapely.contains_properly(area, boxes))
                if len(ok):
                    tries.append((ok[0], len(lines), lines))      # points are sorted: the first one is nearest the middle
                fallback = (size, lines, boxes)
            if tries:
                i, _, lines = min(tries, key=lambda t: (t[0], t[1]))
                found = dict(text="\n".join(lines), x=pts[i][0], y=pts[i][1], size=size, inside=True)
                break
        if found is None:                                        # no room anywhere: as much of it inside as possible
            size, lines, boxes = fallback
            share = shapely.area(shapely.intersection(boxes[:60], area)) / shapely.area(boxes[0])
            i = int(np.argmax(share))
            if share[i] < MOSTLY:
                out.append(None); continue
            found = dict(text="\n".join(lines), x=pts[i][0], y=pts[i][1], size=size, inside=False)
        out.append(found)
    return out


def needs_key(names, named, colours):
    """Must the legend list the areas one by one? Yes when the map itself does not name them all and there are
    enough different colours to tell them apart."""
    known = [str(n) for n in names if str(n) not in ("", "nan", "None")]
    return bool(known) and not all(named) and len(known) == len(named) and len(set(known)) <= colours
