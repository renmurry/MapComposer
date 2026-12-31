"""The page itself in a real browser: load data, change things, export, download.
Runs where Playwright and its Chromium are installed (the Linux job on GitHub); skipped elsewhere."""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import geopandas as gpd
import pytest
from shapely.geometry import box

from conftest import ROOT, SAMPLES

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
SHOTS = os.environ.get("SCREENSHOT_DIR", "")
WAIT = 90_000


@pytest.fixture(scope="module")
def base():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, PORT=str(port), MAPCOMPOSER_WORKDIR=tempfile.mkdtemp(prefix="mc_page_"), MAPCOMPOSER_JOB_MB="300",
               MAPCOMPOSER_PAPERS="A4,A3", MAPCOMPOSER_MAX_DPI="200", MAPCOMPOSER_MAX_UPLOAD_MB="50")
    p = subprocess.Popen([sys.executable, "-m", "webapp"], cwd=ROOT, env=env)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/healthz", timeout=2)
            break
        except OSError:
            time.sleep(0.2)
    yield url
    p.terminate()
    p.wait(20)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"no browser: {e}")
        yield b
        b.close()


@pytest.fixture
def page(browser, base):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
    p = ctx.new_page()
    p.problems = []
    p.on("pageerror", lambda e: p.problems.append(str(e)))
    p.on("console", lambda m: p.problems.append(m.text) if m.type == "error" and "status of 4" not in m.text else None)
    p.goto(base)
    yield p
    assert p.problems == []
    ctx.close()


def drawn(p):
    """Wait until a map is on the sheet and nothing is being worked on."""
    expect(p.locator("#preview")).to_be_visible(timeout=WAIT)
    calm, end = 0, time.time() + WAIT / 1000
    while calm < 3 and time.time() < end:              # the preview starts a moment after a change, so look three times
        ok = p.locator("#busy").is_hidden() and p.locator("#preview").evaluate("i => i.complete && i.naturalWidth > 500")
        calm = calm + 1 if ok else 0
        p.wait_for_timeout(300)
    assert calm == 3, "no map was drawn: " + p.locator("#error").inner_text()


def shot(p, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        p.screenshot(path=os.path.join(SHOTS, name + ".png"))


def test_sample_to_download(page, tmp_path):
    expect(page.locator("#tool-link")).to_be_hidden()
    assert page.locator("#prepared_by").input_value() == ""
    shot(page, "1_start")
    page.click("#tool-sample")
    page.select_option("#sample", "northeast_states")
    page.click("#load-sample")
    drawn(page)
    expect(page.locator("#layers .layer")).to_have_count(1)
    expect(page.locator("#pos-row")).to_be_hidden()
    first = page.locator("#preview").get_attribute("src")
    page.fill("#title", "North East India $5")
    page.press("#title", "Tab")
    expect(page.locator("#preview")).not_to_have_attribute("src", first, timeout=WAIT)
    drawn(page)
    page.locator("#layers .layer .nm").click()
    page.select_option("[data-k=style_field]", "area_km2")
    page.wait_for_timeout(300)
    drawn(page)
    shot(page, "2_sample")
    page.click("#tool-export")
    links = page.locator("#downloads a")
    expect(links).to_have_count(2, timeout=WAIT)
    for i, start in enumerate((b"%PDF", b"\x89PNG")):
        with page.expect_download() as d:
            links.nth(i).click()
        f = tmp_path / f"map{i}"
        d.value.save_as(f)
        assert f.read_bytes()[:4] == start and f.stat().st_size > 20_000
    shot(page, "3_exported")


def test_own_folder_and_site_plan(page, tmp_path):
    d = tmp_path / "Plot A"
    (d / "old").mkdir(parents=True)
    gpd.GeoDataFrame({"name": ["A"]}, geometry=[box(608000, 2840000, 608100, 2840100)], crs=32646).to_crs(3857).to_file(d / "Boundary.shp")
    (d / "old" / "scan.vrt").write_text("<VRTDataset/>")
    (d / "readme.txt").write_text("hello")
    page.set_input_files("#pick-folder", str(d))
    expect(page.locator("#tree-add")).to_have_text(re.compile("Add 1 ticked file"))
    shot(page, "4_folder")
    page.click("#tree-add")
    drawn(page)
    expect(page.locator("#findings")).to_contain_text("stretches lengths here by about 11%")
    page.select_option("#template", "site_plan")
    expect(page.locator("#pos-row")).to_be_visible()
    expect(page.locator("#rmse-row")).to_be_hidden()
    page.select_option("#positioning", "gcp")
    expect(page.locator("#rmse-row")).to_be_visible()
    page.fill("#rmse", "0.04 m")
    page.press("#rmse", "Tab")
    page.wait_for_timeout(700)
    drawn(page)
    expect(page.locator("#st-crs")).to_contain_text("UTM zone 46N")
    shot(page, "5_site_plan")


def test_mistakes_are_explained(page, tmp_path):
    bad = tmp_path / "photo.tif"
    bad.write_bytes(b"not a tiff")
    page.set_input_files("#pick-files", str(bad))
    expect(page.locator("#findings")).to_contain_text("Could not read raster photo.tif", timeout=WAIT)
    good = tmp_path / "towns.geojson"
    shutil.copy(os.path.join(SAMPLES, "nagaland_network", "roads.geojson"), good)
    page.set_input_files("#pick-files", str(good))
    drawn(page)
    page.fill("#scale", "big please")
    page.press("#scale", "Tab")
    expect(page.locator("#error")).to_contain_text("Scale must look like 1:5000", timeout=WAIT)
    shot(page, "6_mistake")
    page.fill("#scale", "1:2,000,000")
    page.press("#scale", "Tab")
    expect(page.locator("#error")).to_be_hidden(timeout=WAIT)
    drawn(page)
    expect(page.locator("#st-scale")).to_contain_text("2,000,000")


def test_place_in_the_line_is_shown(page):
    """The page tells how many jobs are ahead, then how long the drawing takes."""
    answers = iter([dict(state="queued", ahead=2), dict(state="queued", ahead=1), dict(state="failed", error="Stop here.")])
    page.route("**/api/sessions/sample/*", lambda r: r.fulfill(status=202, json=dict(job="x", session="y")))
    page.route("**/api/jobs/x", lambda r: r.fulfill(json=next(answers)))
    page.click("#tool-sample")
    page.click("#load-sample")
    expect(page.locator("#busy-text")).to_have_text("In line: 2 jobs ahead of yours", timeout=5000)
    expect(page.locator("#busy-text")).to_have_text("In line: 1 job ahead of yours", timeout=5000)
    expect(page.locator("#error")).to_have_text("Stop here.", timeout=5000)


@pytest.mark.parametrize("width,height", [(1920, 1080), (1366, 768), (1024, 768), (390, 844)])
def test_layout_fits(page, width, height):
    """From a big monitor to a phone: nothing runs off the side, the map keeps its size, no button hides under another."""
    page.set_viewport_size({"width": width, "height": height})
    page.click("#tool-sample")
    page.click("#load-sample")
    drawn(page)
    shot(page, f"7_layout_{width}")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "the page scrolls sideways"
    m = page.locator("#preview").bounding_box()
    assert m["width"] >= min(330, width * 0.8) and m["x"] >= 0 and m["x"] + m["width"] <= width + 1, m
    for b in ("#tool-sample", "#tool-check", "#tool-preview", "#tool-export"):
        page.locator(b).scroll_into_view_if_needed()
        page.locator(b).click(trial=True, timeout=5000)      # fails when something lies on top of it


def redrawn(p, do):
    """Do something that changes the map and wait for the new drawing."""
    old = p.locator("#preview").get_attribute("src")
    do()
    expect(p.locator("#preview")).not_to_have_attribute("src", old, timeout=WAIT)
    drawn(p)


def test_layouts_and_editing(page):
    page.click("#tool-sample")
    page.select_option("#sample", "northeast_states")
    page.click("#load-sample")
    drawn(page)
    expect(page.locator("#layouts .lay")).to_have_count(10)
    redrawn(page, lambda: page.click("[data-lay=big_title]"))
    shot(page, "7_layouts")
    legend = page.locator("[data-part=legend]")
    a, sheet = legend.bounding_box(), page.locator("#sheet").bounding_box()

    def drag():
        page.mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 2)
        page.mouse.down()
        page.mouse.move(a["x"] - 60, a["y"] - 50, steps=6)
        shot(page, "8_dragging")
        page.mouse.up()
    redrawn(page, drag)
    b = legend.bounding_box()
    assert a["x"] - b["x"] > 50 and a["y"] - b["y"] > 30
    expect(page.locator("#part-title")).to_have_text("Legend")

    def corner():
        h = legend.locator(".h-se").bounding_box()
        page.mouse.move(h["x"] + 5, h["y"] + 5)
        page.mouse.down()
        page.mouse.move(h["x"] + 45, h["y"] + 35, steps=5)
        page.mouse.up()
    redrawn(page, corner)
    assert legend.bounding_box()["width"] - b["width"] > 30
    entry = page.locator("#part-form [data-label='0']")
    entry.fill("State border")
    redrawn(page, lambda: entry.press("Tab"))
    redrawn(page, lambda: page.locator("[data-part=title]").click(force=True) or page.click("#part-form [data-size='1.1111']"))
    words = page.locator("#part-form textarea")
    words.fill("North East India\nState Map")
    redrawn(page, lambda: words.press("Tab"))
    page.locator("[data-part=title]").focus()
    redrawn(page, lambda: page.keyboard.press("Shift+ArrowDown"))
    page.locator("[data-part=legend]").click()
    shot(page, "9_editing")
    redrawn(page, lambda: page.click("[data-lay=atlas_plate]"))
    page.click("[data-pick=legend]")
    expect(page.locator("#part-form [data-label='0']")).to_have_value("State border")
    redrawn(page, lambda: page.click("#lay-undo"))
    redrawn(page, lambda: page.click("#lay-reset"))
    c = legend.bounding_box()                             # back in its corner; its new words are shorter, so compare the right edge
    assert abs(c["x"] + c["width"] - a["x"] - a["width"]) < 3 and abs(c["y"] - a["y"]) < 3
    assert page.locator("#lay-reset").is_disabled()
    redrawn(page, lambda: page.check("input[name=orientation][value=portrait]"))
    shot(page, "10_portrait")
    assert sheet["width"] > sheet["height"]
