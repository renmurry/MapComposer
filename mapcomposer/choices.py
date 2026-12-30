"""Everything a user can choose from: roles, paper sizes, classification methods, positioning notes, map types, themes.

Kept free of heavy imports (no GDAL, pandas or matplotlib) so the website can answer "what are the options?"
without loading the map engine.
"""
import json

from . import __version__
from .paths import resource
from .styles import load_themes
from .templates import load_templates

CREDIT = "Nagaland GIS & Remote Sensing Centre, Kohima"
PAPERS = {"A3": (420.0, 297.0), "A4": (297.0, 210.0), "A2": (594.0, 420.0), "A1": (841.0, 594.0)}
ORIENTATIONS = ("landscape", "portrait")
CLASSIFY = ("auto", "categories", "jenks", "quantile", "equal")
VROLES = ["Boundary", "Admin", "Thematic", "Road", "Drainage", "Building", "Points", "Contour", "Other", "Ignore"]
RROLES = ["Basemap", "Classified", "Elevation", "Continuous", "Ignore"]
MAX_SCALE = 100_000_000       # 1:100 million shows half the world on A4

# how the positions were surveyed -> the sentence printed on a site plan
POSITIONING = {
    "gnss": "Positioning: drone GNSS only (no GCP / RTK). Absolute coordinates may be offset by a few metres",
    "rtk": "Positioning: RTK/PPK-corrected drone positions",
    "gcp": "Positioning: ground control points",
    "none": "",
}
POSITIONING_NAMES = (("none", "Not stated"), ("gnss", "Drone GNSS only (no GCP / RTK)"), ("rtk", "RTK / PPK"),
                     ("gcp", "Ground control points (GCP)"))


def layout_choices():
    """The ten layouts with their small pictures. Kept in a file, made by `python -m mapcomposer.layouts`."""
    with open(resource("layouts.json"), encoding="utf-8") as f:
        return json.load(f)


def options():
    """Map types, layouts, themes, paper sizes - as plain JSON-friendly values."""
    return dict(
        version=__version__,
        templates=[dict(id=t["id"], name=t["name"], description=t.get("description", ""),
                        paper=t["page"]["paper"], orientation=t["page"]["orientation"],
                        title=t["text"]["title"], subtitle=t["text"]["subtitle"],
                        positioning="positioning" in t["notes"]) for t in load_templates()],
        themes=[dict(id=k, name=v.get("name", k)) for k, v in load_themes().items()],
        papers=list(PAPERS), orientations=list(ORIENTATIONS), classify=list(CLASSIFY),
        positioning=[dict(id=k, name=n) for k, n in POSITIONING_NAMES],
        vector_roles=list(VROLES), raster_roles=list(RROLES), credit=CREDIT, **layout_choices())
