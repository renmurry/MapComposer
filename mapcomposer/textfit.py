"""Measuring and fitting text on the sheet.

Widths come from the font outlines themselves, not from the screen or printer resolution, so a line breaks
at the same word in the preview, the PNG and the PDF.
"""
from functools import lru_cache

from matplotlib.font_manager import FontProperties
from matplotlib.textpath import text_to_path

PT = 0.3528           # one point in millimetres
MIN_PT = 5.0          # smallest text put on paper (points, real size)
LEADING = 1.24        # line height / text size


@lru_cache(maxsize=20000)
def _em(s, family, bold, italic):
    if not s:
        return 0.0
    fp = FontProperties(family=[family, "DejaVu Sans"], weight="bold" if bold else "normal",
                        style="italic" if italic else "normal", size=100)
    return text_to_path.get_text_width_height_descent(s, fp, ismath=False)[0] / 100.0


def width(s, pt, font):
    """Width in millimetres of one line. font = (family, bold, italic)."""
    return _em(s, *font) * pt * PT


def line_h(pt):
    return pt * PT * LEADING


def _break_word(word, pt, w, font):
    out, cur = [], ""
    for ch in word:
        if cur and width(cur + ch, pt, font) > w:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    return out + [cur]


def wrap(s, pt, w, font):
    """Break text into lines no wider than w millimetres. Line breaks typed by the user are kept."""
    lines = []
    for para in str(s).replace("\r", "").split("\n"):
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}" if cur else word
            if width(trial, pt, font) <= w:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            if width(word, pt, font) <= w:
                cur = word
            else:
                *full, cur = _break_word(word, pt, w, font)
                lines += full
        lines.append(cur)
    return lines


def balance(s, pt, w, font):
    """Like wrap, but the lines of a short heading come out about equally long (no single word left over)."""
    lines = wrap(s, pt, w, font)
    if len(lines) < 2 or len(lines) > 4 or "\n" in str(s):
        return lines
    lo, hi = w * 0.45, w
    for _ in range(8):
        mid = (lo + hi) / 2
        if len(wrap(s, pt, mid, font)) <= len(lines):
            hi = mid
        else:
            lo = mid
    return wrap(s, pt, hi, font)


def cut(line, pt, w, font):
    """Shorten one line with an ellipsis so it fits."""
    if width(line, pt, font) <= w:
        return line
    while line and width(line.rstrip() + "…", pt, font) > w:
        line = line[:-1]
    return line.rstrip() + "…"


def fit(s, w, h, pt, font, floor, heading=False):
    """Largest size up to pt at which the text fits the box. Returns (pt, lines, was_cut)."""
    breaker = balance if heading else wrap
    size = pt
    while True:
        lines = breaker(s, size, w, font)
        if len(lines) * line_h(size) <= h + 0.05:
            return size, lines, False
        if size <= floor:
            break
        size = max(floor, size * 0.94)
    n = max(1, int((h + 0.05) / line_h(size)))
    kept = lines[:n]
    if len(lines) > n:
        kept[-1] = cut(kept[-1] + " …", size, w, font) if width(kept[-1] + " …", size, font) > w else kept[-1] + " …"
    return size, kept, len(lines) > n


def natural(s, w, pt, font, max_lines=2, shrink=0.6, floor=0.0, heading=False):
    """Height wanted by a text in a column of width w: full size if it takes max_lines or fewer, smaller if not.
    Returns (height_mm, size_pt)."""
    breaker = balance if heading else wrap
    size = pt
    low = max(floor, pt * shrink)
    while size > low and len(breaker(s, size, w, font)) > max_lines:
        size = max(low, size * 0.95)
    return len(breaker(s, size, w, font)) * line_h(size), size
