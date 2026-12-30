"""The parts that sit around a map: title, legend, scale bar, north arrow, location map, table, notes.

Every part does two things: say how much room it needs (`need`) and draw itself inside a box (`draw`). A part
always stays inside its box: text wraps, then shrinks, and only then is shortened, with a warning. Where the
boxes go is decided in layouts.py; colours and fonts come from the theme.

Units are the same as in compose.Page: millimetres on an A3 sheet, scaled to the real paper.
"""
import math
from dataclasses import dataclass, field

import numpy as np
from matplotlib.colors import to_rgb, to_hex
from matplotlib.lines import Line2D
from matplotlib.patches import Polygon as MPoly

from . import textfit as tf

ELEMENTS = {                       # id -> name shown to people
    "title": "Title", "subtitle": "Subtitle", "map": "Map", "legend": "Legend", "scale": "Scale bar",
    "north": "North arrow", "locator": "Location map", "stats": "Table", "notes": "Notes",
    "credit": "Prepared by", "info": "Sheet and date",
}
TEXT_ELEMENTS = ("title", "subtitle", "credit", "info")
HEADED = ("legend", "locator", "stats")

# size = points on an A3 sheet; colours are theme colour names or #rrggbb
BASE = {
    "title": dict(size=15, bold=True, color="text", align="center", lines=2, pad=0),
    "subtitle": dict(size=9.5, color="text", align="center", lines=2, pad=0),
    "credit": dict(size=7, bold=True, color="accent", align="left", lines=2, pad=0),
    "info": dict(size=7, color="muted", align="left", lines=2, pad=0),
    "notes": dict(size=6.6, color="muted", align="left", pad=0),
    "legend": dict(size=8, color="text", align="left", heading="LEGEND", pad=0),
    "stats": dict(size=7.6, color="text", align="left", heading="", pad=0),
    "locator": dict(size=7, color="text", heading="LOCATION", pad=0),
    "scale": dict(size=7, color="text", align="center", variant="blocks", caption=True, pad=0),
    "north": dict(size=11, color="north", variant="arrow", align="center", pad=0),
}


@dataclass
class Content:
    """What there is to show. Before the map is drawn this is an estimate; afterwards it is exact."""
    title: str = ""
    subtitle: str = ""
    credit: str = ""
    info: str = ""
    caption: str = ""
    notes: list = field(default_factory=list)
    legend: list = field(default_factory=list)       # dict(key, label, header, handle)
    cbar: dict = None                                # dict(label, cmap, vmin, vmax)
    stats_title: str = ""
    rows: list = field(default_factory=list)         # (label, value)
    locator: bool = True
    context: bool = True                             # the location map shows more than the main map does
    all_items: list = field(default_factory=list)    # every legend entry, hidden ones too, for the editor

    def has(self, el):
        if el in ("title", "subtitle", "credit", "info"):
            return bool(getattr(self, el).strip())
        return {"notes": any(n.strip() for n in self.notes), "legend": bool(self.legend or self.cbar), "stats": bool(self.rows),
                "locator": self.locator}.get(el, True)


# ------------------------------------------------------------------------------------------------ colour
def _lum(c):
    v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in to_rgb(c)]
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


def contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable(color, back, need=4.5):
    """The colour itself if it can be read on `back`, otherwise near-black or white."""
    if contrast(color, back) >= need:
        return color
    return max(("#111111", "#ffffff"), key=lambda c: contrast(c, back))


def mix(a, b, t):
    return to_hex([x * (1 - t) + y * t for x, y in zip(to_rgb(a), to_rgb(b))])


# ------------------------------------------------------------------------------------------------ measuring
def font_of(st):
    return (st["font"], bool(st.get("bold")), bool(st.get("italic")))


def _shown(s, st):
    return s.upper() if st.get("upper") else s


def head_h(st):
    if not st.get("heading"):
        return 0.0
    return st["heading_size"] * tf.PT * 2.0


def tag_h(st):
    return 3.4 if st.get("tag") else 0.0


def _columns(heights, n, limit):
    """Fill up to n columns top to bottom, none taller than limit. None if it does not fit."""
    cols, used = [[]], 0.0
    for i, h in enumerate(heights):
        if used + h > limit + 0.05 and cols[-1]:
            if len(cols) == n:
                return None
            cols.append([]); used = 0.0
        if h > limit + 0.05:
            return None
        cols[-1].append(i); used += h
    return cols


def _balanced(heights, n):
    lo, hi = max(heights), sum(heights) + 0.1
    for _ in range(16):
        mid = (lo + hi) / 2
        if _columns(heights, n, mid) is None:
            lo = mid
        else:
            hi = mid
    return _columns(heights, n, hi), hi


CBAR_H = 14.5


def _legend_rows(items, st, pt, colw):
    k = pt / 8.0
    sw = 9.0 * k + 2.0
    out = []
    for it in items:
        f = (st["font"], bool(it.get("header")) or bool(st.get("bold")), bool(st.get("italic")))
        lines = tf.wrap(it["label"], pt, colw - (0 if it.get("header") else sw), f)
        out.append((max(len(lines) * tf.line_h(pt), 4.0 * k) + 1.3 * k, lines))
    return out


def legend_fit(items, cbar, st, w, h=None, floor=0.0, prefer_h=None):
    """Arrange legend entries in columns. h None: natural size. Otherwise the largest text that fits w x h.
    Returns dict(pt, n, colw, rows, cols, h, dropped)."""
    cb = CBAR_H if cbar else 0.0
    if not items:
        return dict(pt=st["size"], n=1, colw=w, rows=[], cols=[], h=cb, dropped=0, items=[])
    gap = 5.0

    def arrange(its, pt, n):
        colw = (w - gap * (n - 1)) / n
        rows = _legend_rows(its, st, pt, colw)
        cols, hh = _balanced([r[0] for r in rows], n)
        used = max(sum(rows[i][0] for i in c) for c in cols)
        return dict(pt=pt, n=n, colw=colw, rows=rows, cols=cols, h=used + cb, dropped=0, items=its)

    maxn = max(1, min(len(items), int((w + gap) // (34 + gap)), 6))
    if h is None:
        n = st.get("cols") or (1 if len(items) <= 9 else 2)
        a = arrange(items, st["size"], min(n, maxn))
        while prefer_h and a["h"] > prefer_h and a["n"] < maxn:
            a = arrange(items, st["size"], a["n"] + 1)
        return a
    pt = st["size"]
    start = min(st.get("cols") or 1, maxn)
    while True:
        for n in range(start, maxn + 1):
            a = arrange(items, pt, n)
            if a["h"] <= h + 0.05:
                return a
        if pt <= floor:
            break
        pt = max(floor, pt * 0.93)
    lo, hi, best = 0, len(items) - 1, None        # still too long: show as many as fit and say how many are left
    while lo <= hi:
        k = (lo + hi) // 2
        a = arrange(items[:k] + [dict(key="", label=f"+ {len(items) - k} more", header=True)], floor, maxn)
        if a["h"] <= h + 0.05:
            best, lo = a, k + 1
            a["dropped"] = len(items) - k
        else:
            hi = k - 1
    return best or dict(pt=floor, n=1, colw=w, rows=[], cols=[], h=0, dropped=len(items), items=[])


def _row_h(pt):
    return pt * 0.71


def stats_fit(rows, st, w, h=None, floor=0.0):
    gap = 6.0
    maxn = max(1, int((w + gap) // (58 + gap)))

    def height(pt, n, k=len(rows)):
        return math.ceil(k / n) * _row_h(pt)
    if h is None:
        n = min(st.get("cols") or 1, maxn)
        return dict(pt=st["size"], n=n, rows=rows, h=height(st["size"], n), dropped=0)
    pt = st["size"]
    while True:
        for n in range(1, maxn + 1):
            if height(pt, n) <= h + 0.05:
                return dict(pt=pt, n=n, rows=rows, h=height(pt, n), dropped=0)
        if pt <= floor:
            break
        pt = max(floor, pt * 0.93)
    room = int((h + 0.05) // _row_h(pt)) * maxn
    if room < 3:
        return dict(pt=pt, n=1, rows=[], h=0, dropped=len(rows))
    keep = room - 2
    cut = rows[:keep] + [(f"+ {len(rows) - keep - 1} more", "")] + [rows[-1]]
    return dict(pt=pt, n=maxn, rows=cut, h=height(pt, maxn, len(cut)), dropped=len(rows) - keep - 1)


def notes_lines(C, st, w, pt):
    f = font_of(st)
    if st.get("join"):
        return tf.wrap("   ·   ".join(n.replace("\n", " ") for n in C.notes if n.strip()), pt, w, f)
    out = []
    for n in C.notes:
        out += tf.wrap(n, pt, w, f)
    return out


def need(el, C, st, w, floor, prefer_h=None):
    """(smallest, wanted, largest useful) height for a part in a box of width w."""
    pad, extra = 2 * st["pad"], 2 * st["pad"] + head_h(st) + tag_h(st)
    iw = max(5.0, w - pad)
    if el in TEXT_ELEMENTS:
        s = _shown(getattr(C, el), st)
        f = font_of(st)
        big = el == "title"
        want, _ = tf.natural(s, iw, st["size"], f, st.get("lines", 2), 0.5 if big else 0.7, floor, big)
        low = min(want, tf.line_h(max(floor, st["size"] * (0.5 if big else 0.7))) * max(
            1, len(tf.wrap(s, max(floor, st["size"] * (0.5 if big else 0.7)), iw, f))))
        return low + extra, want + extra, want + extra
    if el == "notes":
        want = len(notes_lines(C, st, iw, st["size"])) * tf.line_h(st["size"])
        lo = max(floor, st["size"] * 0.76)
        return min(want, len(notes_lines(C, st, iw, lo)) * tf.line_h(lo)) + extra, want + extra, want + extra
    if el == "legend":
        want = legend_fit(C.legend, C.cbar, st, iw, prefer_h=prefer_h)["h"]
        low = min(want, max(12.0, legend_fit(C.legend, C.cbar, dict(st, size=max(floor, st["size"] * 0.7), cols=6), iw)["h"]))
        return low + extra, want + extra, 400.0
    if el == "stats":
        want = stats_fit(C.rows, st, iw)["h"]
        return min(want, 4 * _row_h(max(floor, st["size"] * 0.8))) + extra, want + extra, want + extra
    if el == "scale":
        k = st["size"] / 7.0
        body = 7.2 * k + (4.2 * k if st.get("caption") else 0)
        return body * 0.8 + extra, body + 1.5 + extra, body + 6 + extra
    if el == "north":
        body = 20.0 * st["size"] / 11.0
        return body * 0.6 + extra, body + extra, body * 1.2 + extra
    if el == "locator":
        return 26.0, min(48.0, max(34.0, w * 0.6)), max(60.0, w * 0.95)
    return 5.0, 10.0, 400.0


def content_width(el, C, st, w, floor=0.0):
    """Width a part really uses, up to w. Lets floating parts hug what they hold."""
    pad = 2 * st["pad"]
    iw = w - pad
    head = tf.width(st["heading"], st["heading_size"], (st["font"], True, False)) if st.get("heading") else 0
    if el in TEXT_ELEMENTS:
        s = _shown(getattr(C, el), st)
        h, pt = tf.natural(s, iw, st["size"], font_of(st), st.get("lines", 2), 0.5 if el == "title" else 0.7, floor, el == "title")
        used = max(tf.width(x, pt, font_of(st)) for x in (tf.balance if el == "title" else tf.wrap)(s, pt, iw, font_of(st)))
        return min(w, used + 1.0 + pad)
    if el == "legend":
        if not C.legend:
            return min(w, 80 + pad)
        k = st["size"] / 8.0
        one = max(tf.width(i["label"], st["size"], (st["font"], bool(i.get("header")), False)) + (0 if i.get("header") else 9 * k + 2)
                  for i in C.legend) + 1.0
        n = legend_fit(C.legend, C.cbar, st, iw)["n"]
        return min(w, max(one * n + 5.0 * (n - 1), head, 60 if C.cbar else 0) + pad)
    return w


# ------------------------------------------------------------------------------------------------ drawing
class Pen:
    """Draws one part. Collects warnings and the sizes used, for the editor."""

    def __init__(self, ctx, el, box, st, C, z, floor):
        self.ctx, self.el, self.st, self.C, self.z, self.floor = ctx, el, st, C, z, floor
        self.pg, self.S = ctx["pg"], ctx["pg"].S
        self.x, self.y, self.w, self.h = box
        self.pt = st["size"]
        self.warn = None

    def run(self):
        st, S = self.st, self.S
        if st.get("bg"):
            self.pg.rect(self.x, self.y, self.w, self.h, fill=True, fc=st["bg"], ec="none", lw=0, zorder=self.z)
        if st.get("border"):
            self.pg.rect(self.x, self.y, self.w, self.h, ec=st["border"], lw=st.get("line", 0.7) * S, zorder=self.z + 0.4)
        if st.get("rule"):
            yy = self.y + self.h if st["rule"] == "over" else self.y
            x0, x1 = self.x, self.x + self.w
            if st.get("rule_w"):
                mid = {"left": x0 + st["rule_w"] / 2, "right": x1 - st["rule_w"] / 2}.get(st.get("align"), (x0 + x1) / 2)
                x0, x1 = mid - st["rule_w"] / 2, mid + st["rule_w"] / 2
            self.pg.line(x0, yy, x1, yy, lw=st.get("rule_lw", 1.0) * S, color=st["rule_color"], zorder=self.z + 0.4,
                         solid_capstyle="butt")
        x, y, w, h = self.x + st["pad"], self.y + st["pad"], self.w - 2 * st["pad"], self.h - 2 * st["pad"]
        if st.get("tag"):
            self.text(self.x + 1.6, self.y + self.h - 2.4, st["tag"], max(self.floor, 5.2), color=st["soft"])
            h -= tag_h(st)
        if st.get("heading"):
            hs = st["heading_size"]
            f = (st["font"], True, False)
            hs = max(self.floor, min(hs, hs * w / max(0.1, tf.width(st["heading"], hs, f))))
            hx = {"center": x + w / 2, "right": x + w}.get(st.get("heading_align"), x)
            self.text(hx, y + h - hs * tf.PT * 0.8, tf.cut(st["heading"], hs, w, f), hs, fontweight="bold",
                      color=st["heading_color"], ha=st.get("heading_align", "left"))
            h -= head_h(st)
        if w > 1 and h > 1:
            getattr(self, "_" + self.el)(x, y, w, h)
        return self

    def text(self, x, y, s, size, **kw):
        kw.setdefault("va", "center")
        kw.setdefault("color", self.st["color"])
        kw.setdefault("zorder", self.z + 0.5)
        fam = self.st["font"]
        return self.pg.text(x, y, s, size, fontfamily=[fam, "DejaVu Sans"], parse_math=False, **kw)

    def _block(self, lines, size, x, y, w, h, valign="middle"):
        st = self.st
        lh, total = tf.line_h(size), len(lines) * tf.line_h(size)
        top = y + h if valign == "top" else (y + total if valign == "bottom" else y + (h + total) / 2)
        al = st.get("align", "left")
        px = {"left": x, "center": x + w / 2, "right": x + w}[al]
        for i, ln in enumerate(lines):
            base = top - lh * (i + 0.5) - 0.36 * size * tf.PT
            self.text(px, base, ln, size, ha=al, va="baseline", fontweight="bold" if st.get("bold") else "normal",
                      style="italic" if st.get("italic") else "normal")

    def _words(self, s, x, y, w, h):
        s = _shown(s, self.st)
        size, lines, cut = tf.fit(s, w, h, self.st["size"], font_of(self.st), self.floor, self.el == "title")
        self.pt = size
        if cut:
            self.warn = f"{ELEMENTS[self.el]}: too long for its box, the end is left off"
        self._block(lines, size, x, y, w, h, self.st.get("valign", "middle"))

    def _title(self, *b): self._words(self.C.title, *b)
    def _subtitle(self, *b): self._words(self.C.subtitle, *b)
    def _credit(self, *b): self._words(self.C.credit, *b)
    def _info(self, *b): self._words(self.C.info, *b)

    def _notes(self, x, y, w, h):
        size = self.st["size"]
        while True:
            lines = notes_lines(self.C, self.st, w, size)
            if len(lines) * tf.line_h(size) <= h + 0.05 or size <= self.floor:
                break
            size = max(self.floor, size * 0.95)
        n = int((h + 0.05) // tf.line_h(size))
        if len(lines) > n:
            self.warn = "Notes: not all lines fit in the box"
            lines = lines[:n]
        self.pt = size
        self._block(lines, size, x, y, w, h, self.st.get("valign", "top"))

    # ---- legend
    def _legend(self, x, y, w, h):
        st, S, pg = self.st, self.S, self.pg
        a = legend_fit(self.C.legend, self.C.cbar, st, w, h, self.floor)
        self.pt = pt = a["pt"]
        if a["dropped"]:
            self.warn = f"Legend: {a['dropped']} entries do not fit; make the legend bigger or hide some"
        k = pt / 8.0
        real = [tf.width(ln, pt, font_of(st)) + (0 if a["items"][i].get("header") else 9 * k + 2)
                for i, r in enumerate(a["rows"]) for ln in r[1]]
        used = a["colw"] * (a["n"] - 1) + 5.0 * (a["n"] - 1) + (max(real) if real else 0)
        if st.get("align") in ("center", "right") and real:
            x0 = x + max(0, (w - used)) * (0.5 if st["align"] == "center" else 1.0)
        else:
            x0 = x
        top = y + h
        if st.get("valign") == "middle":
            top -= (h - a["h"]) / 2
        for ci, col in enumerate(a["cols"]):
            cx, yy = x0 + ci * (a["colw"] + 5.0), top
            for i in col:
                rh, lines = a["rows"][i]
                it = a["items"][i]
                mid = yy - rh / 2
                tx = cx
                if not it.get("header"):
                    self._swatch(it.get("handle"), cx, mid, k)
                    tx = cx + 9 * k + 2
                lh = tf.line_h(pt)
                for j, ln in enumerate(lines):
                    self.text(tx, mid + lh * ((len(lines) - 1) / 2 - j) - 0.36 * pt * tf.PT, ln, pt, va="baseline",
                              fontweight="bold" if it.get("header") or st.get("bold") else "normal",
                              style="italic" if st.get("italic") else "normal",
                              color=st["heading_color"] if it.get("header") else st["color"])
                yy -= rh
        cb = self.C.cbar
        if cb:
            bw = min(w - 6, 95)
            bx = x + (w - bw) / 2 if st.get("align") == "center" else x + 3
            by = y + (h - CBAR_H if not self.C.legend else max(0, top - a["h"] - y))
            cax = pg.axes(bx, by + 5.2, bw, 3.2); cax.set_zorder(self.z + 0.5)
            cax.imshow(np.linspace(0, 1, 256)[None, :], aspect="auto", cmap=cb["cmap"], extent=(cb["vmin"], cb["vmax"], 0, 1))
            cax.set_yticks([])
            ticks = np.linspace(cb["vmin"], cb["vmax"], 4)
            dec = 0 if cb["vmax"] - cb["vmin"] >= 6 else (1 if cb["vmax"] - cb["vmin"] >= 0.6 else 2)
            cax.set_xticks(ticks)
            cax.set_xticklabels([f"{v:,.{dec}f}" for v in ticks])
            cax.tick_params(labelsize=pg.fs(max(self.floor, 6.5 * k)), length=2 * S, width=0.5 * S, pad=1 * S, colors=st["color"])
            for sp in cax.spines.values():
                sp.set_linewidth(0.5 * S); sp.set_edgecolor(st["color"])
            self.text(bx + bw / 2, by + 11.2, cb["label"], max(self.floor, 7.2 * k), ha="center")

    def _swatch(self, hd, x, yc, k):
        """The small symbol in front of a legend entry, copied from the map's own symbol."""
        if hd is None:
            return
        pg, z = self.pg, self.z + 0.5
        if isinstance(hd, Line2D):
            ls = hd.get_linestyle()
            has_line = ls not in ("None", "none", "", " ")
            xs = [pg.x(x), pg.x(x + 9 * k)] if has_line else [pg.x(x + 4.5 * k)]
            pg.fig.add_artist(Line2D(xs, [pg.y(yc)] * len(xs), transform=pg.fig.transFigure, zorder=z,
                                     color=hd.get_color(), lw=hd.get_linewidth(), ls=ls if has_line else "none",
                                     marker=hd.get_marker(), ms=min(hd.get_markersize(), 3.6 * k * self.S / tf.PT), mfc=hd.get_markerfacecolor(),
                                     mec=hd.get_markeredgecolor(), mew=hd.get_markeredgewidth(),
                                     path_effects=hd.get_path_effects() or None))
        else:
            pg.rect(x, yc - 1.75 * k, 9 * k, 3.5 * k, fill=True, fc=hd.get_facecolor(), ec=hd.get_edgecolor(),
                    lw=hd.get_linewidth(), zorder=z, path_effects=hd.get_path_effects() or None)

    # ---- table
    def _stats(self, x, y, w, h):
        st = self.st
        a = stats_fit(self.C.rows, st, w, h, self.floor)
        self.pt = pt = a["pt"]
        if a["dropped"]:
            self.warn = f"Table: {a['dropped']} rows do not fit; make the table bigger"
        if not a["rows"]:
            return
        n, rh = a["n"], _row_h(pt)
        per = math.ceil(len(a["rows"]) / n)
        cw = (w - 6.0 * (n - 1)) / n
        nf, bf = (st["font"], False, False), (st["font"], True, False)
        for i, (lab, val) in enumerate(a["rows"]):
            c, r = divmod(i, per)
            cx, cy = x + c * (cw + 6.0), y + h - (r + 0.5) * rh
            total = lab == "Total"
            if st.get("zebra") and r % 2 == 0:
                self.pg.rect(cx - 1, cy - rh / 2, cw + 2, rh, fill=True, fc=st["zebra"], ec="none", lw=0, zorder=self.z + 0.2)
            vs = pt
            if tf.width(val, vs, bf) > cw * 0.78:
                vs = max(self.floor, vs * cw * 0.78 / tf.width(val, vs, bf))
            vw = tf.width(val, vs, bf)
            self.text(cx, cy, tf.cut(str(lab), pt, max(4, cw - vw - 2), bf if total else nf), pt,
                      fontweight="bold" if total else "normal", color=st["color"] if total else st["soft"])
            self.text(cx + cw, cy, tf.cut(val, vs, cw, bf), vs, ha="right", fontweight="bold")

    # ---- scale bar
    def _scale(self, x, y, w, h):
        st, S, pg, mpp = self.st, self.S, self.pg, self.ctx["mpp"]
        k = min(st["size"] / 7.0, h / (7.2 + (4.2 if st.get("caption") else 0)))
        pt = self.pt = max(self.floor, 7.0 * k)
        f = font_of(st)
        steps = [m * 10 ** e for e in range(-1, 8) for m in (1, 2, 2.5, 5)]
        L = steps[0]
        side = tf.width("1000 km", pt, f) + 1.0
        for s in steps:
            if s / mpp / S <= max(8.0, min(w - side, st.get("max_w", 140))):
                L = s
        mm = L / mpp / S
        km = L >= 1000
        lead = str(L).replace(".", "").lstrip("0")[:2]
        segs = 1
        for n in ((5, 2) if lead.startswith("5") or lead == "25" else (4, 2)):
            if mm / n >= tf.width(f"{L / (1000 if km else 1):g}", pt, f) + 2.5:
                segs = n
                break
        al = st.get("align", "center")
        left = tf.width("0", pt, f) / 2
        full = left + mm + side / 2
        x0 = left + {"left": x, "right": x + w - full, "center": x + (w - mm) / 2 - left}[al]
        col, back = st["color"], st["back"]
        body = 7.2 * k + (4.2 * k if st.get("caption") else 0)
        top = y + (h + body) / 2
        by, bh = top - 7.0 * k, 2.3 * k
        z = self.z + 0.5
        if st["variant"] == "line":
            pg.line(x0, by, x0 + mm, by, lw=1.1 * S, color=col, zorder=z)
            for i in range(segs + 1):
                pg.line(x0 + i * mm / segs, by, x0 + i * mm / segs, by + bh * (0.9 if i in (0, segs) else 0.6), lw=0.9 * S, color=col, zorder=z)
        else:
            n = segs
            tiers = 2 if st["variant"] == "double" else 1
            for i in range(n):
                for t in range(tiers):
                    pg.rect(x0 + i * mm / n, by + t * bh / tiers, mm / n, bh / tiers, fill=True,
                            fc=col if (i + t) % 2 == 0 else back, ec=col, lw=0.7 * S, zorder=z)
        for i in range(segs + 1):
            v = f"{i * L / segs / (1000 if km else 1):g}"
            tx = x0 + i * mm / segs
            if i == segs:                                      # last number carries the unit, centred on the number itself
                self.text(tx - tf.width(v, pt, f) / 2, by + bh + 1.3 * k, f"{v} {'km' if km else 'm'}", pt, va="baseline", ha="left",
                          fontweight="bold" if st.get("bold") else "normal")
            else:
                self.text(tx, by + bh + 1.3 * k, v, pt, va="baseline", ha="center", fontweight="bold" if st.get("bold") else "normal")
        if st.get("caption"):
            cs = max(self.floor, min(pt, pt * w / max(1.0, tf.width(self.C.caption, pt, f))))
            cx = min(max(x0 + mm / 2, x + tf.width(self.C.caption, cs, f) / 2), x + w - tf.width(self.C.caption, cs, f) / 2)
            self.text(cx, by - 2.6 * k, tf.cut(self.C.caption, cs, w, f), cs, ha="center", color=st["soft"])

    # ---- north arrow
    def _north(self, x, y, w, h):
        st, pg, S = self.st, self.pg, self.S
        H = min(h, w * 1.35)
        cx = {"left": x + H * 0.37, "right": x + w - H * 0.37}.get(st.get("align"), x + w / 2)
        y0 = y + (h - H) / 2
        col, back, z = st["color"], st["back"], self.z + 0.5
        self.pt = H * 0.2 / tf.PT

        def poly(pts, fc, lw=0.8):
            pg.fig.add_artist(MPoly([[pg.x(cx + a * H), pg.y(y0 + b * H)] for a, b in pts], closed=True,
                                    transform=pg.fig.transFigure, fc=fc, ec=col, lw=lw * S, zorder=z + 0.1, joinstyle="miter"))
        letter = 0.89
        if st["variant"] == "compass":                          # needle over a ring
            t = np.linspace(0, 2 * np.pi, 73)
            for r in (0.27, 0.235):
                pg.fig.add_artist(Line2D([pg.x(cx + r * H * math.cos(a)) for a in t], [pg.y(y0 + (0.3 + r * math.sin(a)) * H) for a in t],
                                         transform=pg.fig.transFigure, color=col, lw=0.8 * S, zorder=z))
            poly([(0, 0.8), (-0.2, 0.06), (0, 0.24)], mix(col, back, 0.55))
            poly([(0, 0.8), (0.2, 0.06), (0, 0.24)], back)
        elif st["variant"] == "rose":                           # four-pointed star
            for q in range(4):
                a = math.pi / 2 - q * math.pi / 2
                d = 0.40 if q == 0 else 0.27
                tip = (d * math.cos(a), 0.37 + d * math.sin(a))
                for sgn, fc in ((1, col), (-1, back)):
                    b = a + sgn * math.pi / 4
                    poly([(0, 0.37), tip, (0.09 * math.cos(b), 0.37 + 0.09 * math.sin(b))], fc, 0.5)
            letter = 0.90
        elif st["variant"] == "slim":                           # one thin line with a small head
            pg.line(cx, y0 + 0.05 * H, cx, y0 + 0.72 * H, lw=1.1 * S, color=col, zorder=z)
            poly([(0, 0.8), (-0.075, 0.56), (0.075, 0.56)], col)
        else:
            poly([(0, 0.78), (-0.2, 0.06), (0, 0.24)], col)
            poly([(0, 0.78), (0.2, 0.06), (0, 0.24)], back)
        size = H * 0.19 / tf.PT
        self.text(cx, y0 + letter * H - 0.36 * size * tf.PT, "N", size, ha="center", va="baseline", fontweight="bold")

    # ---- location map
    def _locator(self, x, y, w, h):
        from .compose import _locator_into
        iax = self.pg.axes(x, y, w, h)
        iax.set_zorder(self.z + 0.5)
        _locator_into(self.ctx, iax)
