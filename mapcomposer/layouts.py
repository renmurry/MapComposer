"""Ten ways to lay out a finished map, and the changes a user makes on top of them.

A layout is one small function further down. It says where the map goes, where every other part goes and how
the parts look. It works for landscape and portrait and for every paper size, because a sheet is always laid
out in millimetres of an A3 page and then scaled.

What the user changes is kept apart, as a plain dict per part ("edits"), so the original layout is always
one step away: leave the edits out and it is back.

    edits = {"title":  {"size": 1.3, "color": "#8b2e16", "x": 0.05, "y": 0.03, "w": 0.5, "h": 0.1},
             "legend": {"heading": "Wards", "labels": {"ward 1": "Ward 1 (Lerie)"}},
             "locator": {"hidden": True}}

x, y, w, h are fractions of the page, measured from its top left corner. A part without them stays where the
layout puts it, and moves along when the title gets longer or another part is hidden.
"""
import json
import math
import re

from rasterio.warp import transform_bounds
from shapely import STRtree
from shapely.geometry import box as sbox

from . import textfit as tf
from .elements import BASE, ELEMENTS, HEADED, TEXT_ELEMENTS, Content, Pen, content_width, contrast, head_h, legend_fit, mix, need, readable
from .labelling import LEAST_MM2, needs_key
from .paths import resource
from .styles import load_themes

# finer steps than the original panel uses, so a map never ends up half the size it could be
SCALES = [int(m * 10 ** e) for e in range(1, 8) for m in (10, 12.5, 15, 20, 25, 30, 40, 50, 60, 75)]
FRAMES = ("none", "single", "double", "zones", "ornate")
CLEAR = {"single": 8.0, "double": 8.5, "ornate": 12.5, "zones": 12.0}      # mm from the paper's edge that each frame needs
ALIGN = ("left", "center", "right")
FONTS = ("Work Sans", "Lora", "Outfit", "Instrument Sans", "IBM Plex Mono")
VARIANTS = {"scale": ("blocks", "double", "line"), "north": ("arrow", "compass", "rose", "slim")}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


# ------------------------------------------------------------------------------------------------ user changes
def clean_edits(raw):
    """Keep only known parts and settings, with values inside sensible limits. Anything else is ignored."""
    out = {}
    if not isinstance(raw, dict):
        return out

    def num(v, lo, hi):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return min(hi, max(lo, v)) if math.isfinite(v) else None

    for el, e in raw.items():
        if (el not in ELEMENTS and el != "page") or not isinstance(e, dict):
            continue
        c = {}
        for k in ("x", "y", "w", "h"):
            if (v := num(e.get(k), 0.0, 1.0)) is not None:
                c[k] = v
        if len([k for k in "xywh" if k in c]) != 4 or c["w"] < 0.01 or c["h"] < 0.008:
            for k in "xywh":
                c.pop(k, None)
        else:                                                   # always whole on the page
            c["x"] = min(c["x"], 1 - c["w"]); c["y"] = min(c["y"], 1 - c["h"])
        if (v := num(e.get("size"), 0.4, 4.0)) is not None:
            c["size"] = v
        for k in ("color", "bg", "border", "panel"):
            v = e.get(k)
            if isinstance(v, str) and (_HEX.match(v) or v == "none"):
                c[k] = v.lower()
        for k in ("hidden", "bold", "italic", "grid", "caption"):
            if isinstance(e.get(k), bool):
                c[k] = e[k]
        for k, n in (("text", 2000), ("heading", 120)):
            if isinstance(e.get(k), str):
                c[k] = e[k][:n]
        if e.get("align") in ALIGN:
            c["align"] = e["align"]
        if e.get("font") in FONTS:
            c["font"] = e["font"]
        if e.get("variant") in VARIANTS.get(el, ()):
            c["variant"] = e["variant"]
        if el == "page" and e.get("frame") in FRAMES:
            c["frame"] = e["frame"]
        if el == "legend":
            if isinstance(e.get("labels"), dict):
                c["labels"] = {str(k)[:300]: str(v)[:300] for k, v in list(e["labels"].items())[:200]}
            if isinstance(e.get("hide"), list):
                c["hide"] = [str(k)[:300] for k in e["hide"][:200]]
            if (v := num(e.get("cols"), 0, 6)):
                c["cols"] = int(v)
        if c:
            out[el] = c
    return out


# ------------------------------------------------------------------------------------------------ the plan
class Plan:
    """One sheet being laid out. Layout functions call map(), stack(), put() and look()."""

    def __init__(self, layout, W, H, S, th, C, edits=None):
        self.id, self.W, self.H, self.S, self.th, self.C = layout, W, H, S, th, C
        self.edits = edits or {}
        self.land = W > H
        self.floor = tf.MIN_PT / S                              # smallest text, in A3 points
        self.boxes, self.looks, self.deco, self.behind = {}, {}, [], {}
        self.floating, self.off, self.dropped = [], set(), []
        self.map_box = (10, 10, W - 20, H - 20)
        self.map_look = dict(grid=True, border="map_edge", bg="", line=1.2)
        self.margin = None
        self.frame, self.panel = "none", "title_bar"
        self._styles = {}
        LAYOUTS[layout]["fn"](self)
        if self.edits.get("map", {}).get("grid") and not self.map_look["grid"]:
            x, y, w, h = self.map_box                           # grid switched on: room for the coordinates around the map
            self.map_box = (x + 6, y + 6, w - 12, h - 12)
        kind = self.edits.get("page", {}).get("frame")
        if kind and kind not in ("none", self.frame):
            self._inside(CLEAR[kind])

    def _inside(self, c):
        """Draw the layout in towards the middle until everything stands c mm or more from the paper's edge."""
        g = 4 if self.map_opt("grid") else 0                    # coordinates stand just outside the map
        mx, my, mw, mh = self.map_box
        all_ = [b for el, b in self.boxes.items() if self.on(el)] + [(mx - g, my - g, mw + 2 * g, mh + 2 * g)]
        all_ += [(min(a, x), min(b, y), abs(x - a), abs(y - b)) if d["kind"] == "line" else d["box"]
                 for d in self.deco for a, b, x, y in [d["box"]]]
        lo_x, hi_x = min(b[0] for b in all_), max(b[0] + b[2] for b in all_)
        lo_y, hi_y = min(b[1] for b in all_), max(b[1] + b[3] for b in all_)
        ax, bx, ay, by = max(lo_x, c), min(hi_x, self.W - c), max(lo_y, c), min(hi_y, self.H - c)
        kx, ky = (bx - ax) / (hi_x - lo_x), (by - ay) / (hi_y - lo_y)
        px, py = lambda v: ax + (v - lo_x) * kx, lambda v: ay + (v - lo_y) * ky
        area = lambda b: (px(b[0]), py(b[1]), b[2] * kx, b[3] * ky)
        self.map_box = area(self.map_box)
        self.boxes = {el: list(area(b)) for el, b in self.boxes.items()}
        self.deco = [dict(d, box=(px(d["box"][0]), py(d["box"][1]), px(d["box"][2]), py(d["box"][3])) if d["kind"] == "line"
                          else area(d["box"])) for d in self.deco]

    # ---- what layout functions use
    def colour(self, c):
        if c == "panel":
            return self.edits.get("page", {}).get("panel") or self.th[self.panel]
        if c == "page_bg":
            v = self.edits.get("page", {}).get("bg")
            return v if v and v != "none" else self.th["page_bg"]
        return self.th.get(c, c)

    def look(self, els=None, **kw):
        for el in ([els] if isinstance(els, str) else els or BASE):
            self.looks.setdefault(el, {}).update(kw)
        self._styles.clear()

    def hide(self, *els):
        """Parts this layout leaves out unless the user switches them on."""
        self.off.update(els)

    def on(self, el):
        hidden = self.edits.get(el, {}).get("hidden")
        if el == "locator" and hidden is None and not self.C.context:
            return False                                        # it would only repeat the main map
        return self.C.has(el) and (el not in self.off if hidden is None else not hidden)

    def map(self, x, y, w, h, margin=None, **look):
        self.map_box = (x, y, w, h)
        self.margin = margin
        self.map_look.update(look)

    def rect(self, x, y, w, h, color="panel", **kw):
        self.deco.append(dict(kind="rect", box=(x, y, w, h), color=color, **kw))

    def rule(self, x0, y0, x1, y1, color="panel_edge", lw=0.7):
        self.deco.append(dict(kind="line", box=(x0, y0, x1, y1), color=color, lw=lw))

    def need(self, el, w, prefer_h=None):
        return need(el, self.C, self.style(el), w, self.floor, prefer_h)

    def legend_room(self, w, lo, hi):
        """The least height between lo and hi at which every legend entry fits a box of width w."""
        if not self.on("legend"):
            return lo
        st = self.style("legend")
        used = 2 * st["pad"] + head_h(st)
        h = lo
        while h < hi and legend_fit(self.C.legend, self.C.cbar, st, w - 2 * st["pad"], h - used, self.floor)["dropped"]:
            h += 4
        return min(h, hi)

    def put(self, el, x, y, w, h, over_map=False):
        self.boxes[el] = [x, y, w, h]
        if over_map:
            self.floating.append(el)

    def put_top(self, el, x, top, w, max_h=999, over_map=False):
        """Place a part with its top edge fixed; as tall as it needs. Returns its lower edge."""
        if not self.on(el):
            return top
        h = min(self.need(el, w)[1], max_h)
        self.put(el, x, top - h, w, h, over_map)
        return top - h

    def stack(self, items, x, y, w, h, gap=3.0, anchor="top", over_map=False, prefer_h=None):
        """Put parts under each other in a column. A tuple ((part, share), ...) goes side by side. "~" soaks up
        spare room. When there is too little room the location map gives way first, then table and legend.
        Returns (lowest, highest) edge used."""
        rows = []
        for it in items:
            if it == "~":
                rows.append("~"); continue
            cells = [(e, s) for e, s in (it if isinstance(it, tuple) else ((it, 1.0),)) if self.on(e)]
            if cells:
                tot = sum(s for _, s in cells)
                rows.append([(e, s / tot) for e, s in cells])
        real = [r for r in rows if r != "~"]

        def measure(row):
            n = [self.need(e, w * s - (gap if len(row) > 1 else 0) * 0.5, prefer_h) for e, s in row]
            return [max(v[i] for v in n) for i in range(3)]
        dims = {id(r): measure(r) for r in real}
        gaps = lambda: gap * max(0, len(real) - 1)
        hs = {id(r): dims[id(r)][1] for r in real}
        for victim in ("locator", "stats", "notes", "legend"):  # last resort: leave parts out
            if sum(dims[id(r)][0] for r in real) + gaps() <= h + 0.1:
                break
            for r in list(real):
                if len(r) == 1 and r[0][0] == victim and victim in ("locator", "stats"):
                    real.remove(r); rows.remove(r); self.dropped.append(victim)
        over = sum(hs[id(r)] for r in real) + gaps() - h
        for name in ("locator", "stats", "legend", "scale", "north", "notes", "subtitle", "title", "credit", "info"):
            for r in real:
                if over > 0 and any(e == name for e, _ in r):
                    give = min(over, hs[id(r)] - dims[id(r)][0])
                    if give > 0:
                        hs[id(r)] -= give; over -= give
        if over > 0.1 and real:                                  # nothing left to give: squeeze everything alike
            f = max(0.2, (h - gaps()) / max(1.0, sum(hs[id(r)] for r in real)))
            for r in real:
                hs[id(r)] *= f
        spare = max(0.0, h - gaps() - sum(hs[id(r)] for r in real))
        if anchor == "top" and ("~" not in rows or self.id == "side_panel"):
            for r in real:                                      # the location map may grow
                if spare > 0 and any(e == "locator" for e, _ in r):
                    add = min(spare, dims[id(r)][2] - hs[id(r)])
                    hs[id(r)] += add; spare -= add
        top = y + h if anchor == "top" else y + h - spare
        if anchor == "middle":
            top = y + h - spare / 2
        hi, first = top, True
        for r in rows:
            if r == "~":
                top -= spare; spare = 0; continue
            if not first:
                top -= gap
            first = False
            rh = hs[id(r)]
            g = gap if len(r) > 1 else 0
            cx, free = x, w - g * (len(r) - 1)
            for e, s in r:
                self.put(e, cx, top - rh, free * s, rh, over_map)
                cx += free * s + g
            top -= rh
        return top, hi

    def corner(self, el, x, y, w, h, at, over_map=True):
        """A floating part that hugs what it holds: at most w x h, tucked into one corner of that box
        (at = "tl", "tr", "bl", "br", "bc")."""
        if not self.on(el):
            return
        cw = content_width(el, self.C, self.style(el), w, self.floor)
        ch = min(h, self.need(el, cw)[1])
        cx = {"l": x, "r": x + w - cw, "c": x + (w - cw) / 2}[at[1]]
        self.put(el, cx, y if at[0] == "b" else y + h - ch, cw, ch, over_map)

    # ---- styles
    def style(self, el):
        if el in self._styles:
            return self._styles[el]
        st = dict(BASE.get(el, {}))
        st.update(self.looks.get(el, {}))
        e = self.edits.get(el, {})
        th = self.th
        st["font"] = e.get("font") or th.get("font", "DejaVu Sans")
        for k in ("bold", "italic", "align", "variant", "caption", "cols"):
            if k in e:
                st[k] = e[k]
        k = e.get("size", 1.0)
        st["size"] = max(self.floor, st.get("size", 8) * k)
        for c in ("bg", "border", "rule_color", "zebra"):
            if st.get(c):
                st[c] = self.colour(st[c])
        had_box = bool(st.get("bg") or st.get("border"))
        for c in ("bg", "border"):
            if c in e:
                st[c] = "" if e[c] == "none" else e[c]
        if (st.get("bg") or st.get("border")) and not had_box:
            st["pad"] = max(st.get("pad", 0), 2.0)
        back = st.get("bg") or self.colour(st.get("on") or self.behind.get(el) or "page_bg")
        big = st["size"] * self.S >= 14
        own = e.get("color") if e.get("color") not in (None, "none") else None
        st["color"] = own or readable(self.colour(st["color"]), back, 3.0 if big else 4.5)
        st["soft"] = mix(own, back, 0.2) if own else readable(self.colour("muted"), back)
        st["heading_color"] = own or readable(self.colour(st.get("heading_color") or "heading"), back)
        st["heading_size"] = max(self.floor, st.get("heading_size", 8.5) * k)
        st["back"] = back
        if el == "stats" and st.get("heading", None) == "":
            st["heading"] = self.C.stats_title
        if el in HEADED and "heading" in e:
            st["heading"] = e["heading"]
        st.setdefault("rule_color", self.colour("accent"))
        self._styles[el] = st
        return st

    # ---- after planning
    def final_boxes(self):
        """Boxes with the user's own positions on top, for the parts that are switched on."""
        out = {}
        for el, b in self.boxes.items():
            if self.on(el):
                out[el] = self._user_box(el) or tuple(b)
        for el in ELEMENTS:                                     # switched on, but the layout has no place for it
            if el != "map" and el not in out and self.on(el) and self.edits.get(el, {}).get("hidden") is False:
                b = self._user_box(el)
                if not b:
                    w = min(80.0, self.W * 0.3)
                    h = min(self.need(el, w)[1], self.H * 0.4)
                    b = ((self.W - w) / 2, (self.H - h) / 2, w, h)
                    self.looks.setdefault(el, {}).setdefault("bg", "panel_bg")
                    self.looks[el].setdefault("pad", 2)
                    self._styles.pop(el, None)
                out[el] = b
        return out

    def _user_box(self, el):
        e = self.edits.get(el, {})
        if "x" not in e:
            return None
        return (e["x"] * self.W, (1 - e["y"] - e["h"]) * self.H, e["w"] * self.W, e["h"] * self.H)

    def map_opt(self, k):
        v = self.edits.get("map", {}).get(k, self.map_look[k])
        return "" if v == "none" else v

    def map_theme(self):
        """The theme with this layout's (and the user's) map background and outline."""
        th = dict(self.th)
        if self.map_opt("bg"):
            th["map_bg_plain"] = th["map_bg_image"] = self.colour(self.map_opt("bg"))
        if self.map_opt("border"):
            th["map_edge"] = self.colour(self.map_opt("border"))
        return th

    def final_map(self):
        return self._user_box("map") or self.map_box

    def fraction(self, b):
        x, y, w, h = b
        return [round(x / self.W, 5), round(1 - (y + h) / self.H, 5), round(w / self.W, 5), round(h / self.H, 5)]


# ------------------------------------------------------------------------------------------------ fitting the map
def _scale_from(s):
    return next((v for v in SCALES if v >= s), int(math.ceil(s / 1e8) * 1e8))


def place_data(plan, bounds, geoms, margin, fixed_scale):
    """Scale and centre of the map so that the data shows as large as possible and stays clear of the parts that
    float over the map. Returns (scale, centre x, centre y, parts still on top of data)."""
    S = plan.S
    mx, my, mw, mh = plan.final_map()
    moved = "x" in plan.edits.get("map", {})
    margin = min(margin, mw * 0.12, mh * 0.12)
    minx, miny, maxx, maxy = bounds
    bw, bh = max(maxx - minx, 1.0), max(maxy - miny, 1.0)
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    need_ = max(bw / ((mw - 2 * margin) * S / 1000), bh / ((mh - 2 * margin) * S / 1000), 1)
    first = _scale_from(need_)
    obstacles = {} if moved else {el: plan.boxes[el] for el in plan.floating if el in plan.boxes and plan.on(el)}
    if not obstacles or not len(geoms):
        return fixed_scale or first, cx, cy, need_
    tree = STRtree(geoms)
    pad = 2.5

    def hits(denom, dx, dy):                                    # dx, dy: shift of the data on paper, in mm
        k = denom / 1000.0 * S
        ox, oy = cx - (mx + mw / 2 + dx) * k, cy - (my + mh / 2 + dy) * k
        bad = []
        for el, (x, y, w, h) in obstacles.items():
            q = sbox(ox + (x - pad) * k, oy + (y - pad) * k, ox + (x + w + pad) * k, oy + (y + h + pad) * k)
            if len(tree.query(q, predicate="intersects")):
                bad.append(el)
        return bad

    def shifts(denom):
        k = denom / 1000.0 * S
        sx, sy = max(0, (mw - 2 * margin - bw / k) / 2), max(0, (mh - 2 * margin - bh / k) / 2)
        g = [(a * sx / 4, b * sy / 4) for a in range(-4, 5) for b in range(-4, 5)]
        return sorted(set(g), key=lambda p: p[0] ** 2 + p[1] ** 2)

    denom, best = fixed_scale or first, None
    limit = need_ * 3.0
    while True:
        for dx, dy in shifts(denom):
            bad = hits(denom, dx, dy)
            if best is None or len(bad) < len(best[3]):
                k = denom / 1000.0 * S
                best = (denom, cx - dx * k, cy - dy * k, bad)
            if not bad:
                return (*best[:3], need_)
        if fixed_scale or denom > limit:
            break
        denom = _scale_from(denom + 1)
    if not fixed_scale:                                         # nowhere free: show it large, parts get a background
        best = (first, cx, cy)
    return (*best[:3], need_)


def covering(plan, ext, shapes, image):
    """Floating parts that ended up on top of the data (or on a photo)."""
    mx, my, mw, mh = plan.final_map()
    boxes = plan.final_boxes()
    on_map = [el for el, (x, y, w, h) in boxes.items() if x < mx + mw and x + w > mx and y < my + mh and y + h > my]
    added_grid = plan.edits.get("map", {}).get("grid") and not plan.map_look["grid"]
    if image or added_grid:                                     # keep grid lines and photos from running through words
        return on_map
    if not len(shapes):
        return []
    tree, out = STRtree(shapes), []
    fx, fy = (ext[1] - ext[0]) / mw, (ext[3] - ext[2]) / mh
    for el in on_map:
        x, y, w, h = boxes[el]
        q = sbox(ext[0] + (x - mx) * fx, ext[2] + (y - my) * fy, ext[0] + (x + w - mx) * fx, ext[2] + (y + h - my) * fy)
        if len(tree.query(q, predicate="intersects")):
            out.append(el)
    return out


def extent_shapes(ex, vectors, gdfs, rasters, raster_bounds, aoi, bounds):
    """The shapes that parts must keep clear of: what the map is about, simplified (it is only for avoiding)."""
    tol = max(bounds[2] - bounds[0], bounds[3] - bounds[1]) / 400
    roles = ex.get("roles", [])
    if aoi is not None and "Boundary" in roles:
        return [aoi.simplify(tol)]
    got = []
    for i, v in enumerate(vectors):
        if v["role"] in roles or not roles or not any(x["role"] in roles for x in vectors):
            got += [g for g in gdfs[i].geometry.values[:20000] if g is not None and not g.is_empty]
    if got:
        return [g.simplify(tol) if g.geom_type != "Point" else g for g in got]
    return [sbox(*raster_bounds(r)) for r in rasters if r["role"] != "Basemap"]


# ------------------------------------------------------------------------------------------------ content
def _fill(s, vals):
    return re.sub(r"\{(\w+)\}", lambda m: str(vals.get(m.group(1), m.group(0))), s)


def _content(job, title, subtitle, vals, notes, legend, cbar, stats_title, rows, edits, page):
    """Put together what the parts show, with the user's own words on top."""
    paper, scale, day = page
    vals = dict(vals, paper=paper, scale=f"{scale:,}" if scale else "", date=job.map_date)
    said = lambda el, default: _fill(edits[el]["text"], vals) if "text" in edits.get(el, {}) else default
    by = job.texts.get("prepared_by", "")
    le = edits.get("legend", {})
    names, gone = le.get("labels", {}), set(le.get("hide", []))
    C = Content(title=said("title", title), subtitle=said("subtitle", subtitle),
                credit=said("credit", f"Prepared by: {by}" if by else ""), info=said("info", f"{paper}  ·  {day}"),
                caption=said("scale", f"Scale 1:{scale:,} ({paper} print)"), notes=said("notes", "\n".join(notes)).split("\n"),
                stats_title=stats_title or "", rows=rows)
    for it in legend + ([dict(cbar, key=cbar["label"], cbar=True)] if cbar else []):
        new = names.get(it["key"], it["label"])
        C.all_items.append(dict(key=it["key"], label=new, hidden=it["key"] in gone, header=bool(it.get("header"))))
        if it["key"] in gone:
            continue
        if it.get("cbar"):
            C.cbar = dict(cbar, label=new)
        else:
            C.legend.append(dict(it, label=new))
    return C


def _uniq(layer, field_, cap=61):
    return [str(x) for x in layer.gdf[field_].astype(str).unique()[:cap]]


def _guess(job, pg, plots, vectors, gdfs, rasters, crs, bounds):
    """Legend entries and table rows expected on this map, before anything is drawn. Only has to be close: it
    decides how much room the map leaves; the final boxes use the real entries."""
    from .compose import _graduated
    from .styles import pretty
    T = job.template
    labels, cbar, rows = [], None, []
    if plots:
        labels.append("Plot boundary")
        labels += ["Boundary corner"] if T["boundary"].get("corners") else []
        labels += ["Side length (m)"] if T["boundary"].get("side_lengths") else []
    basemap = T.get("basemap", True) and any(r["role"] == "Basemap" for r in rasters)
    for r in rasters:
        if r["role"] in ("Elevation", "Continuous") and (not basemap or T["id"] == "terrain"):
            cbar = dict(label="Elevation (m)" if r["role"] == "Elevation" else pretty(r["layer"].name))
        if r["role"] == "Classified":
            try:
                arr, mask, _ = r["layer"].read(crs, (bounds[0], bounds[2], bounds[1], bounds[3]), 300)
                vals = sorted({int(v) for v in arr[0][mask].ravel()}) if arr is not None else []
            except Exception:
                vals = list(r["layer"].classes or {})
            names = [(r["layer"].classes or {}).get(v, {}).get("name") or f"Class {v}" for v in vals[:60]]
            labels += names
            rows += names
    if any(r["role"] == "Elevation" for r in rasters) and (T["contours"]["default"] if job.contours is None else job.contours):
        labels.append("Contour (100 m)")
    for i, v in enumerate(vectors):
        if v["role"] == "Boundary":
            continue
        lyr, sf = v["layer"], v["style_field"]
        edges = _graduated(v, lyr.gdf)
        if edges:
            labels += ["*" + pretty(lyr.name) + ": " + pretty(sf)] + ["10,000 - 20,000"] * (len(edges) - 1)
            got = []
        else:
            got = [pretty(u) for u in _uniq(lyr, sf)] if sf and sf in lyr.gdf.columns else [pretty(lyr.name)]
            labels += got
            f = v["label_field"]
            if v["role"] == "Admin" and not sf and f and f in lyr.gdf.columns and not basemap:       # see compose._draw_admin
                side = max((bounds[2] - bounds[0]) / (pg.W * pg.S * 0.65), (bounds[3] - bounds[1]) / (pg.H * pg.S * 0.7))
                fits = gdfs[i].geometry.area.values / side ** 2 >= LEAST_MM2
                if needs_key(lyr.gdf[f].tolist(), fits, 15):
                    labels += _uniq(lyr, f)
        if T["stats"] == "admin_areas" and v["role"] == "Admin":
            rows += [""] * len(lyr)
        elif (T["stats"] == "class_areas" and v["role"] == "Thematic") or (T["stats"] == "network_lengths" and v["role"] in ("Road", "Drainage")):
            rows += got
    if T["stats"] == "class_areas" and not rows or T["stats"] in ("none", None):
        rows = []
    elif T["stats"] == "plot_details":
        rows = [""] * ((5 if len(plots) == 1 else len(plots)) if plots else 0)
    elif T["stats"] == "elevation":
        rows = [""] * (4 if cbar else 0)
    elif T["stats"] == "admin_areas" and not any(v["role"] == "Admin" for v in vectors):
        rows = []
    rows = [(n or "Row name", "10,000.000 km²") for n in rows]
    rows += [("Total", "10,000.000 km²")] if rows and T["stats"] != "elevation" else []
    legend = [dict(key=n.lstrip("*"), label=n.lstrip("*"), header=n.startswith("*")) for n in dict.fromkeys(labels)]
    return legend, cbar, rows


def _wider(vectors, gdfs, rasters, crs, bounds):
    """Does any layer reach well beyond the mapped area? Only then does a location map tell the reader something."""
    area = max(bounds[2] - bounds[0], 1.0) * max(bounds[3] - bounds[1], 1.0)
    bs = [g.total_bounds for g in gdfs.values()]
    for r in rasters:
        rl = r["layer"]
        bs.append(transform_bounds(rl.crs.to_wkt(), crs.to_wkt(), *rl.bounds) if rl.crs is not None else rl.bounds)
    return any((b[2] - b[0]) * (b[3] - b[1]) > 4 * area for b in bs)


def start(job, th, pg, title, subtitle, vals, plots, vectors, gdfs, rasters, crs, bounds):
    """Plan the sheet before the map is drawn."""
    if job.layout not in LAYOUTS:
        raise ValueError(f"Unknown layout '{job.layout}'")
    edits = clean_edits(job.edits)
    legend, cbar, rows = _guess(job, pg, plots, vectors, gdfs, rasters, crs, bounds)
    notes = ["Coordinate system: WGS 84 / UTM zone 46N (EPSG:32646) - chosen automatically"] * min(3, len(job.template["notes"]))
    notes += [f"North arrow shows grid north  |  Map date: {job.map_date}"]
    C = _content(job, title, subtitle, vals, notes, legend, cbar, "AREAS" if rows else "", rows, edits, (pg.paper, job.scale or 50000, job.map_date))
    C.context = bool(job.place_index) or _wider(vectors, gdfs, rasters, crs, bounds)
    p = Plan(job.layout, pg.W, pg.H, pg.S, th, C, edits)
    p.vals, p.job = vals, job
    return p


def finish(ctx, plan, handles, shapes):
    """The map is drawn: place the other parts with their real content and draw them."""
    hs, cbar = handles
    legend = []
    for h in hs:
        header = hasattr(h, "get_marker") and h.get_linestyle() in ("None", "none", "") and h.get_marker() in ("None", None, "none", "")
        legend.append(dict(key=str(h.get_label()), label=str(h.get_label()), header=header, handle=h))
    from .compose import _locator_possible
    C = _content(plan.job, ctx["title"], ctx["subtitle"], plan.vals, ctx["notes"], legend, cbar, ctx["stats_title"], ctx["rows"],
                 plan.edits, (ctx["paper"], ctx["denom"], ctx["date"]))
    C.locator, C.context = _locator_possible(ctx), plan.C.context
    exact = Plan(plan.id, plan.W, plan.H, plan.S, plan.th, C, plan.edits)
    if all(abs(a - b) < 0.05 for a, b in zip(exact.map_box, plan.map_box)):
        plan = exact
    else:                                                       # the map is already drawn: keep its place, swap the words
        plan.C = C
        plan._styles.clear()
    ctx["plan"] = plan
    return draw_parts(ctx, plan, covering(plan, ctx["ext"], shapes, ctx["imagery"] is not None))


# ------------------------------------------------------------------------------------------------ drawing the page
def draw_page(pg, plan):
    th, S, W, H = plan.th, plan.S, plan.W, plan.H
    e = plan.edits.get("page", {})
    pg.fig.set_facecolor(plan.colour("page_bg"))
    for d in plan.deco:
        col = plan.colour(d["color"])
        if d["kind"] == "rect":
            x, y, w, h = d["box"]
            if d.get("outline"):
                pg.rect(x, y, w, h, ec=col, lw=d.get("lw", 1.0) * S, zorder=0.5)
            else:
                pg.rect(x, y, w, h, fill=True, fc=col, ec="none", lw=0, zorder=-2)
        else:
            pg.line(*d["box"], color=col, lw=d["lw"] * S, zorder=1.5)
    kind = e.get("frame", plan.frame)
    col = th["frame"] if contrast(th["frame"], plan.colour("page_bg")) > 1.15 else th["text"]
    if kind == "single":
        pg.rect(6, 6, W - 12, H - 12, lw=0.9 * S, ec=col, zorder=5)
    elif kind == "double":
        pg.rect(5, 5, W - 10, H - 10, lw=1.6 * S, ec=col, zorder=5)
        pg.rect(6.5, 6.5, W - 13, H - 13, lw=0.5 * S, ec=col, zorder=5)
    elif kind == "ornate":
        pg.rect(6, 6, W - 12, H - 12, lw=2.4 * S, ec=col, zorder=5)
        pg.rect(8.4, 8.4, W - 16.8, H - 16.8, lw=0.6 * S, ec=col, zorder=5)
        for cx in (8.4, W - 8.4):
            for cy in (8.4, H - 8.4):
                pg.rect(cx - 2.6, cy - 2.6, 5.2, 5.2, fill=True, fc=plan.colour("page_bg"), ec=col, lw=0.9 * S, zorder=5.1)
                pg.rect(cx - 1.1, cy - 1.1, 2.2, 2.2, fill=True, fc=col, ec=col, lw=0, zorder=5.2)
    elif kind == "zones":                                       # drawing-sheet border: letters down, numbers across
        pg.rect(5, 5, W - 10, H - 10, lw=0.6 * S, ec=col, zorder=5)
        pg.rect(10, 10, W - 20, H - 20, lw=1.6 * S, ec=col, zorder=5)
        nx, ny = (8, 6) if plan.land else (6, 8)
        size = max(plan.floor, 6)
        for i in range(nx):
            x0 = 10 + (W - 20) * i / nx
            for yb, yt in ((5, 10), (H - 10, H - 5)):
                if i:
                    pg.line(x0, yb, x0, yt, lw=0.6 * S, color=col, zorder=5)
                pg.text(x0 + (W - 20) / nx / 2, (yb + yt) / 2, str(i + 1), size, ha="center", va="center", color=col, zorder=5)
        for i in range(ny):
            y0 = 10 + (H - 20) * i / ny
            for xb, xt in ((5, 10), (W - 10, W - 5)):
                if i:
                    pg.line(xb, y0, xt, y0, lw=0.6 * S, color=col, zorder=5)
                pg.text((xb + xt) / 2, y0 + (H - 20) / ny / 2, chr(65 + ny - 1 - i), size, ha="center", va="center", color=col, zorder=5)


def draw_parts(ctx, plan, covering=()):
    """Draw every part in its box. Returns (list for the editor, warnings)."""
    for el in covering:                                         # sits on top of data: give it something to stand on
        if not plan.style(el).get("bg") and "bg" not in plan.edits.get(el, {}):
            plan.look(el, bg="page_bg", pad=max(2.0, plan.style(el)["pad"]))
    out, warn = [], []
    boxes = plan.final_boxes()
    for z, el in enumerate(e for e in ELEMENTS if e in boxes):
        b = boxes[el]
        pen = Pen(ctx, el, b, plan.style(el), plan.C, 10 + 2 * z, plan.floor).run()
        if pen.warn:
            warn.append(pen.warn)
        out.append(_for_editor(plan, el, b, pen))
    e = plan.edits.get("map", {})
    out.insert(0, dict(id="map", name=ELEMENTS["map"], box=plan.fraction(plan.final_map()), shown=True, moved="x" in e,
                       grid=e.get("grid", plan.map_look["grid"]), bg=_hex_or_none(e.get("bg", plan.map_look["bg"]), plan),
                       border=_hex_or_none(e.get("border", plan.map_look["border"]), plan)))
    for el in ELEMENTS:                                         # switched off, or nothing to show: listed so it can come back
        if el != "map" and el not in boxes:
            out.append(dict(id=el, name=ELEMENTS[el], shown=False, empty=not plan.C.has(el), dropped=el in plan.dropped))
    warn += [f"{ELEMENTS[el]} left out: not enough room in this layout" for el in plan.dropped if el not in boxes]
    return out, warn


def _hex_or_none(c, plan):
    return "none" if not c or c == "none" else plan.colour(c)


def _for_editor(plan, el, b, pen):
    st, e = plan.style(el), plan.edits.get(el, {})
    d = dict(id=el, name=ELEMENTS[el], box=plan.fraction(b), shown=True, moved="x" in e, pt=round(pen.pt * plan.S, 1),
             size=e.get("size", 1.0), color=st["color"], bg=st.get("bg") or "none", border=st.get("border") or "none",
             align=st.get("align", "left"), font=st["font"], bold=bool(st.get("bold")), italic=bool(st.get("italic")))
    if el in TEXT_ELEMENTS:
        d["text"] = getattr(plan.C, el)
    if el == "notes":
        d["text"] = "\n".join(plan.C.notes)
    if el in HEADED:
        d["heading"] = st.get("heading", "")
    if el in VARIANTS:
        d["variant"] = st["variant"]
    if el == "scale":
        d["caption"] = bool(st.get("caption")); d["text"] = plan.C.caption
    if el == "legend":
        d["cols"] = e.get("cols", 0)
        d["items"] = plan.C.all_items
    return d


# ------------------------------------------------------------------------------------------------ the ten layouts
LAYOUTS = {}


def layout(id_, name, theme, about, best=()):
    def reg(fn):
        LAYOUTS[id_] = dict(id=id_, name=name, theme=theme, about=about, best=set(best), fn=fn)
        return fn
    return reg


@layout("side_panel", "Side panel", "classic", "Map on the left, boxed panel on the right. The everyday office sheet.",
        ("areas", "table"))
def _side_panel(p):
    W, H = p.W, p.H
    p.frame = "double"
    p.look(bg="panel_bg", border="panel_edge", pad=3)
    p.look("title", bg="title_bar", color="title_text", pad=3)
    p.look("credit", bg="", border="", pad=1)
    p.look("subtitle", pad=2)
    p.look("info", pad=1.5, align="center")
    p.look("north", pad=1.5); p.look("scale", pad=2)
    p.hide("info")
    if p.land:
        p.map(20, 17, W - 141, H - 31)
        p.stack(["title", "subtitle", "locator", "legend", "stats", "~", (("north", 0.2), ("scale", 0.8)), "notes", "credit"],
                W - 114, 8, 104, H - 22)
    else:
        p.look("title", size=20)
        y = p.put_top("title", 10, H - 10, W - 20)
        y = p.put_top("subtitle", 10, y - (2 if p.on("title") else 0), W - 20)
        cw = (W - 26) / 3
        band = p.legend_room(cw, 94, 160)
        p.map(17, band + 18, W - 27, y - band - 24)
        p.stack(["legend"], 10, 10, cw, band)
        p.stack(["stats", "locator"], 13 + cw, 10, cw, band)
        p.stack([(("north", 0.2), ("scale", 0.8)), "notes", "credit"], 16 + 2 * cw, 10, cw, band)


@layout("big_title", "Big title", "classic", "Large bold title, no frame, the shape of the area does the talking.",
        ("shape", "terrain", "classes"))
def _big_title(p):
    W, H = p.W, p.H
    p.look("title", size=40 if p.land else 32)
    p.look("subtitle", size=13, color="muted")
    p.look("legend", size=11 if p.land else 10, heading="", heading_size=11, pad=0)
    p.look("scale", size=11 if p.land else 10, caption=False)
    p.look("north", size=13, variant="compass")
    p.look("notes", size=6, join=True); p.look("credit", size=6.5, align="right")
    p.look(("locator", "stats"), heading_size=9)
    p.hide("locator", "stats", "info")
    y = p.put_top("title", 30, H - 13, W - 60)
    y = p.put_top("subtitle", 40, y - 1, W - 80)
    two = p.on("credit")
    if p.on("notes"):
        p.put("notes", 14, 5, (W - 28) * (0.66 if two else 1), 6.5)
    if two:
        p.put("credit", 14 + (W - 28) * 0.68, 5, (W - 28) * 0.32, 6.5)
    p.map(10, 14, W - 20, y - 17, margin=8, grid=False, border="", bg="page_bg")
    low = 17
    if p.on("scale"):
        p.put("scale", W * 0.115 if p.land else 14, low, 125 if p.land else 105, 14, True)
    if p.on("north"):
        p.put("north", W * 0.615 if p.land else W * 0.45, low, 20, 25, True)
    p.corner("legend", W * 0.7 if p.land else W * 0.58, low, W * 0.3 - 22 if p.land else W * 0.42 - 14, (y - 17) * 0.62, "br")
    p.stack(["stats", "locator"], 16, 60, 78, y - 66, over_map=True)


@layout("full_page", "Full page", "classic", "The map fills the sheet; title and legend sit on small cards on top of it.",
        ("image", "terrain"))
def _full_page(p):
    W, H = p.W, p.H
    p.look(bg="panel_bg", pad=3)
    p.look("title", size=20, align="left", pad=4)
    p.look("subtitle", size=10, align="left", pad=4, color="muted")
    p.look("credit", pad=2.5); p.look("notes", pad=2.5, size=6)
    p.look("scale", pad=2); p.look("north", pad=2, variant="slim")
    p.hide("stats", "info")
    m = 9
    p.map(m, m, W - 2 * m, H - 2 * m, margin=10)
    x, top = m + 5, H - m - 6
    maxw = W * 0.42 if p.land else W * 0.55
    w = max([content_width(e, p.C, p.style(e), maxw, p.floor) for e in ("title", "subtitle") if p.on(e)] or [0])
    y = p.put_top("title", x, top, w, over_map=True)
    y = p.put_top("subtitle", x, y, w, over_map=True)
    p.corner("legend", x, m + 5, W * 0.27 if p.land else W * 0.36, y - m - 12, "bl")
    rw = W * 0.26 if p.land else W * 0.38
    rx = W - m - 5 - rw
    lo, hi = p.stack([(("north", 0.18), ("scale", 0.82)), "notes", "credit"], rx, m + 5, rw, 70, gap=0, anchor="bottom", over_map=True)
    sw = min(rw, 72)
    p.stack(["locator", "stats"], W - m - 5 - sw, hi + 8, sw, min(top - hi - 8, 150 if p.on("stats") else 48), gap=0, over_map=True)


@layout("bottom_strip", "Bottom strip", "classic", "Wide map above, everything else in one strip along the bottom.",
        ("wide", "lines"))
def _bottom_strip(p):
    W, H = p.W, p.H
    p.frame = "single"
    p.look("title", size=21, align="left", lines=3); p.look("subtitle", align="left", color="muted")
    p.look(("scale", "north"), pad=0); p.look(heading_color="accent")
    p.hide("info")
    groups = [(1.25, ["title", "subtitle", "~", "credit"]), (1.35, ["legend"]), (1.25, ["stats"]), (0.8, ["locator"]),
              (1.2, [(("north", 0.2), ("scale", 0.8)), "notes"])]
    groups = [(s, [i for i in g if i == "~" or isinstance(i, tuple) or p.on(i)]) for s, g in groups]
    groups = [(s, g) for s, g in groups if any(i != "~" and (not isinstance(i, tuple) or any(p.on(e) for e, _ in i)) for i in g)]
    lines = [groups] if p.land else [[g for g in groups if g[1][0] in ("title", "subtitle", "~") or isinstance(g[1][0], tuple)],
                                     [g for g in groups if g[1][0] in ("legend", "stats", "locator")]]
    lines = [ln for ln in lines if ln]
    rows = []
    for ln in lines:
        share = next((s for s, g in ln if g[0] == "legend"), 0) / sum(s for s, _ in ln)
        rowh = 62 if p.land else 54
        rows.append(p.legend_room((W - 12) * share - 10, rowh - 9, 105) + 9 if share else rowh)
    top = 6 + sum(rows)
    p.map(13, top + 6, W - 24, H - top - 18, margin=8)
    for r, (ln, rowh) in enumerate(zip(lines, rows)):
        y = top - sum(rows[:r + 1])
        p.rule(6, y + rowh, W - 6, y + rowh, color="accent" if r == 0 else "panel_edge", lw=2.2 if r == 0 else 0.6)
        tot, x = sum(s for s, _ in ln), 6.0
        for i, (s, g) in enumerate(ln):
            cw = (W - 12) * s / tot
            if i:
                p.rule(x, y + 4, x, y + rowh - 4, color="panel_edge", lw=0.6)
            p.stack(g, x + 5, y + 4, cw - 10, rowh - 9, gap=2.5, prefer_h=rowh - 18)
            x += cw


@layout("topo_sheet", "Topo sheet", "classic", "Like a survey sheet: title in the top margin, scale centred below, lines all round.",
        ("terrain", "lines", "areas"))
def _topo_sheet(p):
    W, H = p.W, p.H
    p.look("title", size=20); p.look("subtitle", size=9.5, color="muted")
    p.look("info", align="left", size=8, lines=3, color="text"); p.look("credit", align="right", size=7.5, color="text", lines=3)
    p.look("scale", variant="double", size=8.5); p.look("notes", align="center")
    p.look("north", variant="slim")
    p.hide("stats")
    sw = W * 0.2
    x0, x1, mid = 13, W - 13, W * 0.5
    y = p.put_top("title", x0 + sw, H - 8, W - 26 - 2 * sw)
    y = p.put_top("subtitle", x0 + sw, y, W - 26 - 2 * sw)
    y = min(y, H - 22)
    if p.on("info"):
        p.put("info", x0, y + 1, sw - 4, H - 8 - y - 1)
    if p.on("credit"):
        p.put("credit", x1 - sw + 4, y + 1, sw - 4, H - 8 - y - 1)
    lw = (x1 - x0) * 0.32 if p.land else (x1 - x0 - 12) / 2
    base = p.legend_room(lw, 43 if p.land else 69, 110) + 13
    p.rect(x0, base, x1 - x0, y - 2 - base, color="map_edge", outline=True, lw=2.0)
    p.map(x0 + 6, base + 6, x1 - x0 - 12, y - 2 - base - 12, margin=8, line=0.8)
    if p.land:
        cw, h = lw, base - 13
        p.stack(["legend"], x0, 8, cw, h, prefer_h=h - 9)
        p.stack(["scale", "notes"], mid - (x1 - x0) * 0.16, 8, (x1 - x0) * 0.32, h, gap=2)
        rx, rw = x1 - (x1 - x0) * 0.3, (x1 - x0) * 0.3
        if p.on("stats"):
            p.stack(["stats"], rx, 8, rw, h)
        elif p.on("locator"):
            p.stack([(("north", 0.25), ("locator", 0.75))], rx, 8, rw, h)
        if p.on("stats") or not p.on("locator"):
            p.off.add("north") if p.on("stats") and "north" not in p.edits else p.stack(["north"], rx, 8, rw, h)
    else:
        cw = lw
        p.stack(["legend"], x0, 8, cw, base - 13, prefer_h=base - 22)
        p.stack([(("north", 0.16), ("scale", 0.84)), "notes", "stats", "locator"], x0 + cw + 12, 8, cw, base - 13)


@layout("colour_sidebar", "Colour sidebar", "atlas", "A solid colour column with a tall title beside a map that runs to the edge.",
        ("tall", "classes"))
def _colour_sidebar(p):
    W, H = p.W, p.H
    p.look(on="panel", color="title_text", heading_color="title_text")
    p.look("title", size=27, align="left", lines=4); p.look("subtitle", size=11, align="left", lines=3)
    p.look("legend", size=8.5, bg="map_bg_plain", pad=4, color="text", heading_color="heading")   # symbols read as on the map
    p.look("scale", align="left"); p.look("north", variant="slim", align="right")
    p.look("credit", color="title_text", rule="over", rule_color="title_text", rule_lw=0.6)
    p.hide("locator", "info")
    if p.land:
        sw = 118
        p.rect(0, 0, sw, H)
        p.map(sw, 0, W - sw, H, margin=16, grid=False, border="")
        p.stack(["title", "subtitle", "locator", "legend", "stats", "~", (("scale", 0.8), ("north", 0.2)), "notes", "credit"],
                13, 11, sw - 26, H - 26, gap=6)
    else:
        sh = 142
        p.rect(0, 0, W, sh)
        p.map(0, sh, W, H - sh, margin=16, grid=False, border="")
        cw = (W - 38) / 2
        p.stack(["title", "subtitle", "~", (("scale", 0.8), ("north", 0.2)), "notes", "credit"], 13, 11, cw, sh - 24, gap=5)
        p.stack(["legend", "stats", "locator"], 25 + cw, 11, cw, sh - 24, gap=5)


@layout("engineering", "Engineering sheet", "blueprint", "Drawing-sheet border and a title block in the bottom right corner.",
        ("plot", "image"))
def _engineering(p):
    W, H = p.W, p.H
    p.frame = "zones"
    p.look(bg="panel_bg", border="panel_edge", pad=2)
    p.look("title", size=14, align="left", upper=True, tag="TITLE")
    p.look("subtitle", size=8.5, align="left", tag="SUBJECT")
    p.look("info", tag="SHEET / DATE", color="text", size=8); p.look("credit", tag="PREPARED BY", color="text")
    p.look("notes", tag="NOTES", size=6.2)
    p.look("scale", size=7); p.look("north", variant="slim", pad=1.5)
    p.hide("locator")
    p.map(15, 13, W - 28, H - 29, margin=14)
    bw = 118
    x = W - 13 - bw
    items = ["locator", "stats", "legend", "notes", (("north", 0.18), ("scale", 0.82)), "title", "subtitle", (("info", 0.4), ("credit", 0.6))]
    p.stack(items, x, 13, bw, (H - 34) * (1.0 if p.land else 0.62), gap=0, anchor="bottom", over_map=True)


@layout("atlas_plate", "Atlas plate", "atlas", "Ornate frame, title in a plaque on the map edge, legend centred below.",
        ("areas", "shape"))
def _atlas_plate(p):
    W, H = p.W, p.H
    p.frame = "ornate"
    p.look("title", size=21 if p.land else 18, bg="page_bg", border="frame", line=1.4, pad=4)
    p.look("subtitle", size=10, italic=True, color="muted")
    p.look("legend", align="center", heading="", heading_align="center", valign="middle")
    p.look("scale", size=7.5, max_w=120); p.look("north", variant="rose", size=13)
    p.look("notes", italic=True, align="left"); p.look("locator", heading="")
    p.look("credit", align="left", italic=True, bold=False, color="muted")
    p.hide("stats", "info")
    sidew = 66 if p.land else 74
    if p.land:                                                  # room for subtitle (6), scale (16) and gaps beside the legend
        base = p.legend_room(W - 38 - 2 * (sidew + 8), 17, 70) + 45
    else:
        base = p.legend_room(W - 38, 26, 90) + 62
    maxw = W * 0.6 if p.land else W * 0.74
    tw = content_width("title", p.C, p.style("title"), maxw, p.floor) if p.on("title") else 0
    th = p.need("title", tw)[1] if p.on("title") else 0
    top = H - 17 - th / 2
    p.map(19, base, W - 38, top - base, margin=8, line=1.8)
    if p.on("title"):
        p.put("title", (W - tw) / 2, top - th / 2, tw, th, True)
    if p.on("north"):
        p.put("north", W - 48, top - 36 - max(0, th / 2 - 5), 24, 30, True)
    y0, h = 14, base - 21
    cx, cw = 19 + sidew + 8, W - 38 - 2 * (sidew + 8)
    if p.land:
        p.stack(["subtitle", "legend", "scale"], cx, y0, cw, h, gap=2, prefer_h=h - 24, anchor="middle")
        p.stack(["locator"], 19, y0, sidew, h)
        p.stack(["stats"] if p.on("stats") else ["notes", "credit"], W - 19 - sidew, y0, sidew, h, gap=2)
    else:
        p.stack(["subtitle", "legend"], 19, y0 + 32, W - 38, h - 32, gap=2, prefer_h=h - 42, anchor="middle")
        bw = (W - 38 - 12) / 3
        p.stack(["locator"], 19, y0, bw, 29)
        p.stack(["scale"], 19 + bw + 6, y0, bw, 29, anchor="middle")
        p.stack(["stats"] if p.on("stats") else ["notes", "credit"], 19 + 2 * (bw + 6), y0, bw, 29, gap=1)


@layout("poster", "Poster", "night", "Map on top, very large name underneath. For walls, covers and presentations.",
        ("terrain", "shape", "lines"))
def _poster(p):
    W, H = p.W, p.H
    p.look("title", size=46 if p.land else 40, upper=True, lines=1 if p.land else 2)
    p.look("subtitle", size=14, color="accent", rule="over", rule_w=46, rule_lw=1.6, rule_color="accent", pad=2.5)
    p.look("legend", size=9, align="center", heading="", valign="middle", color="muted")
    p.look("scale", variant="line", caption=False, size=8, align="left", color="muted")
    p.look("north", variant="slim", align="right", color="muted")
    p.look("notes", size=6, join=True, align="center"); p.look("credit", size=7.5, align="center", color="muted", bold=False)
    p.hide("locator", "stats", "info")
    m = 18
    y = 9
    for el in ("notes", "credit"):
        if p.on(el):
            h = min(12, p.need(el, W - 2 * m)[1])
            p.put(el, m, y, W - 2 * m, h)
            y += h + 1.5
    y += 2
    band = 0
    side = 70 if p.land else 52
    if p.on("legend"):
        lw = W - 2 * m - 2 * side - 10
        band = min(p.need("legend", lw, prefer_h=16)[1], p.legend_room(lw, 34 if p.land else 48, 90))
    band = max(band, 16 if p.on("scale") or p.on("north") else 0)
    if p.on("legend"):
        p.put("legend", m + side + 5, y, W - 2 * m - 2 * side - 10, band)
    if p.on("scale"):
        p.put("scale", m, y + (band - 12) / 2, side, 12)
    if p.on("north"):
        p.put("north", W - m - 22, y + (band - 18) / 2, 22, 18)
    y += band + 3
    if p.on("subtitle"):
        h = p.need("subtitle", W - 2 * m)[1]
        p.put("subtitle", m, y, W - 2 * m, h)
        y += h + 1
    if p.on("title"):
        h = min(p.need("title", W - 2 * m)[1], H * 0.24)
        p.put("title", m, y, W - 2 * m, h)
        y += h + 2
    p.map(m, y, W - 2 * m, H - y - m, margin=6, grid=False, border="", bg="page_bg")
    p.stack(["stats", "locator"], m + 4, H - m - 104, 74, 100, over_map=True)


@layout("map_table", "Map and table", "minimal", "Half map, half facts: the table gets as much room as the map.",
        ("table",))
def _map_table(p):
    W, H = p.W, p.H
    p.look("title", size=26, align="left", rule="over", rule_w=22, rule_lw=5, rule_color="accent", pad=2.5)
    p.look("subtitle", size=11, align="left", color="muted", pad=2.5)
    p.look("stats", size=9.5, zebra="map_bg_plain", heading_size=10); p.look("legend", heading_size=10)
    p.look("north", variant="slim"); p.look("scale", variant="line", align="left")
    p.look("info", align="right")
    if p.C.rows:
        p.hide("locator")
    m = 14
    y = p.put_top("title", m - 2.5, H - m, W - 2 * m - (62 if p.on("info") else 0) + 2.5)
    if p.on("info"):
        p.put("info", W - m - 58, H - m - 10, 58, 8)
    y = p.put_top("subtitle", m - 2.5, y, W - 2 * m + 2.5)
    y -= 4
    if p.land:
        mw = (W - 2 * m) * 0.54
        p.map(m + 5, m, mw - 5, y - m - 3, margin=9)
        p.stack(["stats", "locator", "legend", "~", (("scale", 0.82), ("north", 0.18)), "notes", "credit"],
                m + mw + 12, m, W - 2 * m - mw - 12, y - m, gap=6)
    else:
        mh = (y - m) * 0.52
        p.map(m + 5, y - mh, W - 2 * m - 5, mh - 3, margin=9)
        cw = (W - 2 * m - 12) / 2
        p.stack(["stats"] if p.on("stats") else ["locator"], m, m, cw, y - mh - m - 8, gap=6)
        rest = ["locator"] if p.on("stats") else []
        p.stack(["legend", *rest, "~", (("scale", 0.82), ("north", 0.18)), "notes", "credit"], m + cw + 12, m, cw, y - mh - m - 8, gap=6)


# ------------------------------------------------------------------------------------------------ choosing
DEFAULT = "side_panel"


def default_theme(layout_id):
    return LAYOUTS[layout_id]["theme"] if layout_id in LAYOUTS else "classic"


def choices():
    """What a menu needs: the ten layouts, each with a small plan of its boxes (page fractions) for the picture."""
    from .styles import load_fonts
    load_fonts()
    themes = load_themes()
    C = Content(title="Title of the map", subtitle="Place and district", credit="Prepared by: name", info="A3 · date",
                caption="Scale 1:50,000", notes=["Coordinate system: WGS 84 / UTM zone 46N", "Map date"],
                legend=[dict(key=str(i), label=f"Entry number {i}", header=False) for i in range(6)],
                rows=[(f"Row {i}", "1.0 km²") for i in range(6)], stats_title="AREAS")
    out = []
    for lid, d in LAYOUTS.items():
        th = themes.get(d["theme"]) or themes["classic"]
        thumbs = {}
        for name, (w, h) in (("landscape", (420.0, 297.0)), ("portrait", (297.0, 420.0))):
            p = Plan(lid, w, h, 1.0, th, C)
            fills = [p.fraction(x["box"]) for x in p.deco if x["kind"] == "rect" and not x.get("outline")]
            thumbs[name] = dict(map=p.fraction(p.map_box), fills=fills, frame=p.frame != "none",
                                boxes={k: p.fraction(v) for k, v in p.boxes.items() if p.on(k)})
        out.append(dict(id=lid, name=d["name"], about=d["about"], theme=d["theme"], thumbs=thumbs,
                        colors=dict(page=th["page_bg"], map=mix(th["map_bg_plain"], th["accent"], 0.22), panel=th["title_bar"],
                                    ink=th["text"], accent=th["accent"], line=th["frame"])))
    return dict(layouts=out, default_layout=DEFAULT, fonts=list(FONTS), frames=list(FRAMES), variants={k: list(v) for k, v in VARIANTS.items()})


WHY = {"areas": "named areas", "table": "many rows of figures", "shape": "one clear shape", "terrain": "terrain",
       "classes": "classes with a legend", "image": "a photo background", "wide": "a wide area", "tall": "a tall area",
       "lines": "roads and rivers", "plot": "plot boundaries"}


def traits(sc):
    """What the loaded data is like, in the words the layouts use."""
    t = set()
    rv = {v["role"] for v in sc["vectors"]}
    rr = {r["role"] for r in sc["rasters"]}
    n = sum(len(v["layer"]) for v in sc["vectors"] if v["role"] in ("Admin", "Boundary"))
    if "Admin" in rv: t.add("areas")
    if "Admin" in rv and n >= 6: t.add("table")
    if ("Admin" in rv or "Boundary" in rv) and "Basemap" not in rr: t.add("shape")
    if "Elevation" in rr: t.add("terrain")
    if "Classified" in rr or "Thematic" in rv: t.add("classes")
    if "Basemap" in rr: t.add("image")
    if "Boundary" in rv and "Basemap" in rr: t.add("plot")
    if rv & {"Road", "Drainage"}: t.add("lines")
    bs = []
    for x in sc["vectors"] + sc["rasters"]:
        if x["role"] == "Ignore":
            continue
        try:
            lyr = x["layer"]
            b = lyr.gdf.total_bounds if hasattr(lyr, "gdf") else lyr.bounds
            geo = lyr.crs is not None and getattr(lyr.crs, "is_geographic", False)
            k = math.cos(math.radians((b[1] + b[3]) / 2)) if geo else 1.0
            bs.append(((b[2] - b[0]) * k, b[3] - b[1]))
        except Exception:
            pass
    if bs:
        w, h = max(bs, key=lambda b: b[0] * b[1])
        if w > 1.7 * h: t.add("wide")
        if h > 1.25 * w: t.add("tall")
    return t


def suggest(sc):
    """[dict(id, why)] best first, for the layouts that suit the loaded data."""
    t = traits(sc)
    scored = [(len(d["best"] & t) / len(d["best"]) + len(d["best"] & t) * 0.1, i, lid, sorted(d["best"] & t))
              for i, (lid, d) in enumerate(LAYOUTS.items())]
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [dict(id=lid, why="Suits " + " and ".join(WHY[w] for w in hit)) for s, _, lid, hit in scored if s >= 0.6]


if __name__ == "__main__":                                      # after changing a layout: refresh the menu file
    with open(resource("layouts.json"), "w", encoding="utf-8") as f:
        json.dump(choices(), f, ensure_ascii=False, separators=(",", ":"))
