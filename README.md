# MapComposer

Data in, a print-ready map out (PDF / PNG), from rasters and vector layers.

MapComposer comes in two editions that share one engine:

- **The Windows tool**: installable, offline, no size limits, batch mode. Everything below *Map types* is about it.
- **The test website**: open it in a browser, drop your data, get a map. See [The test website](#the-test-website).

Both stand on **the shared core** (`mapcomposer/core.py` and friends): reading data, the quality check,
and the map layout. Fix a bug once, both editions get the fix.

## Map types (templates)

| Template | For | Panel statistics |
|---|---|---|
| Site plan | Plot boundary on a drone ortho | Area (m², sq ft), perimeter, centroid; side lengths on the map |
| Admin / ward map | Wards, villages, districts | Area per unit, labels on the map |
| Thematic | LULC polygons or a classified raster | Area by class (ha, %) |
| Network | Roads and/or drainage | Length by class / stream order |
| Terrain | DSM / DEM | Min / max / mean elevation, hillshade, contours |

Templates are YAML files. **Edit templates / styles…** opens your editable copies
(`%APPDATA%\MapComposer`). Copy a template, change its `id` and `name`, and it appears as a new map type.
`styles.yaml` holds colours and the class names that are recognised automatically (road types, LULC classes,
stream order fields).

## Themes

Every map can be drawn in five themes: **Classic** (navy title bar), **Atlas** (cream paper, serif),
**Night** (dark, teal accents), **Minimal** (open white layout, one accent colour) and **Blueprint**
(engineering title block, monospace). **Compare themes** renders the current map in all of them side by side;
**Also export every theme** writes one file per theme. Fonts are bundled (SIL Open Font License, see
`mapcomposer/resources/fonts`) so output looks the same on every PC. Themes live in `themes.yaml`; copy a
block to make your own.

## Ten layouts

A layout decides where the title, legend, scale bar and the other parts stand and how they look. Pick any of the ten;
each comes with its own colours, and any theme can be used with any layout.

| Layout | What it is | Good for |
|---|---|---|
| **Side panel** | Map on the left, boxed panel on the right | Everyday office sheets, wards with an area table |
| **Big title** | Large bold title, no frame, white page | One clear shape: a state, a district, a watershed |
| **Full page** | Map fills the sheet, title and legend on small cards | Orthos and satellite images |
| **Bottom strip** | Wide map, everything else in a strip below | Wide areas, roads and rivers |
| **Topo sheet** | Title in the top margin, lines all round, scale centred below | Terrain and survey-type sheets |
| **Colour sidebar** | Solid colour column beside a map that runs to the edge | Tall areas, land use maps |
| **Engineering sheet** | Drawing border with zones, title block bottom right | Plots and site plans |
| **Atlas plate** | Ornate frame, title in a plaque, legend centred below | Presentation maps |
| **Poster** | Map on top, very large name underneath | Walls, covers, slides |
| **Map and table** | Half map, half facts | Many wards or classes with figures |

What every layout takes care of:

- Works in landscape and portrait, on A4 to A1. No text around the map, and no area name on it, is printed smaller
  than 5 points.
- Long titles break into balanced lines and shrink a little; the map makes room. Long legends go into columns and get more
  space. If something still cannot fit, the map notes say so.
- Parts that stand on the map keep clear of the data: the map moves aside or takes the next smaller scale. On a photo they
  get a solid background.
- Text always contrasts with what is behind it, and the location map only shows when it tells more than the main map.

**On the website** every part can be changed on the sheet: click it, then drag it, pull a corner, or use the arrow keys
(1 mm, with Shift 5 mm). The panel on the right changes its words, size, font, colours, outline and alignment, the kind of
scale bar or north arrow, and each legend entry. *Parts on the sheet* shows and hides parts. *Undo* and *Redo* go step by
step, *Back to original layout* puts everything back and keeps your words. Words follow you to another layout; places stay
with the layout they were made in. The sheet on screen is drawn by the same code as the PDF and PNG, so they match.

**In the Windows tool** choose one under *Layout*, or press *Compare layouts* to see your map in all ten. Moving and
restyling single parts is only on the website for now. *Original panel* draws maps as before.

**From Python** changes are a plain dict (see the top of `mapcomposer/layouts.py`):

```python
core.make_map(data, core.MapRequest(layout="big_title", theme="", title="Kohima",
                                    edits={"legend": {"heading": "Wards"}, "north": {"hidden": True}}), "D:/out/kohima")
```

A layout is one short function in `layouts.py`. After changing one, run `python -m mapcomposer.layouts` to refresh its
small picture in the menu.

## Styling

- **Style by** a text field gives categories; a numeric field (marked #) gives **graduated colours**
  (natural breaks, quantile or equal interval, 3-9 classes) for polygons, lines and points.
- **Label** writes a field on the map: inside polygons, beside points, and **along lines** for road and
  stream names (repeated on long lines, not crowded).
- **Areas such as wards or states**: names stand inside their own area, clear of the border, and shrink a little if they must.
  When every area is named, the colours only tell neighbours apart, so the legend shows just the border line. When some areas
  are too small to name, the legend lists each area with its colour (up to 15). Coloured by a field, the legend lists its values.
- **Layer order**: move rows with ▲▼; tick *Draw layers in table order* (top row is drawn on top).
- Several ortho tiles in one folder are joined into one seamless image.

## Context awareness

- **Scan** reads the folder (and sub-folders): rasters are classed as RGB ortho, multiband satellite,
  classified, elevation or continuous; vector layers get a role (Boundary, Admin, Thematic, Road, Drainage,
  Building, Points, Contour, Other) from their name, geometry and fields.
- The map type is suggested from what was found (★ in the list). Every role and the map type can be changed.
- Recognised fields are styled automatically: road type (NH, SH, AH, district, village…), LULC class names,
  stream order.
- Data in lat/long (KML, GeoJSON, CSV) is placed in the correct UTM zone automatically.
- **Areas and lengths are true.** A layer's own projection is used only when it measures true at that place (within 1%).
  Web Mercator, the projection of Google-style web maps, stretches lengths around Kohima by 11% and areas by 24%, so data
  in it is measured and drawn in UTM instead. The data check says so. A map of a very wide area warns about its edges.
- **Place awareness**: point *Place awareness* at a folder of reference boundaries named by level
  (`state…`, `district…`, `block…`, `circle…`, `village…`, `ward…`). The map centre is looked up to fill
  `{district}`, `{village}`, `{ward}`, `{place_line}` in titles, and the locator shows the district map.

## Inputs

- Rasters: GeoTIFF, ERDAS IMG, JPEG2000, VRT, ASCII grid (.asc), BIL/BIP/BSQ, SRTM .hgt, USGS .dem, ER Mapper,
  NetCDF / HDF5 (each variable listed separately), SAGA, IDRISI, MBTiles, ESRI grid folders, and PNG/JPG with a
  world file. Any CRS, reprojected on the fly; choose display bands for multiband imagery.
- Vectors: Shapefile, File geodatabase (.gdb), GeoPackage, KML/KMZ, GeoJSON, DXF, GPX, MapInfo TAB/MIF, GML,
  FlatGeobuf, SpatiaLite, CSV points (lat/long or E/N columns).
- Not supported (proprietary, not in open GDAL builds): DWG, ECW, MrSID.
A classified raster can carry a colour table, or a sidecar CSV with the same name (`value,name[,#colour]`).

## Using it

1. Download `MapComposer-windows.zip` from the latest Actions run (Artifacts) or Releases, unzip, run `MapComposer.exe`.
2. **Single map**: Browse to a data folder → check roles → fill text on the right → **Preview** → **Generate map**.
3. **Batch**: choose a parent folder → **Check folders** → **Run batch**. Each sub-folder gets a map with
   its suggested (or a fixed) map type, saved inside that sub-folder.

Text, options and the reference folder are remembered between sessions.

## Building

Each push to `main` builds on GitHub Actions (Windows), runs `MapComposer.exe --selftest` (renders every
template on synthetic data) and uploads the zip. A tag like `v1.0.0` also attaches it to a release.

```
pip install -r requirements.txt
python MapComposer.py
python MapComposer.py --selftest report.txt
```


---

## The shared core

Plain Python, no window, no web framework. It is what the Windows tool, batch mode and the website all call.

| Part | File | Job |
|---|---|---|
| Reading | `io_vector.py`, `io_raster.py`, `detect.py` | Open almost any GIS file, guess what each layer is |
| Quality check | `quality.py` | Look at every layer before composing and say what is fine, odd or broken |
| Projection | `projection.py` | Pick a map projection that measures true, and tell how much others stretch |
| Big files | `largefiles.py`, `drawing.py` | Read big rasters a bit at a time, draw images in strips and big layers as joined shapes |
| Choices | `choices.py` | Roles, paper sizes, positioning notes, map types: what a user can pick |
| Layouts | `layouts.py`, `elements.py`, `textfit.py` | The ten layouts, the parts around the map, fitting text, the user's changes |
| Drawing | `compose.py`, `templates.py`, `styles.py` | Title, legend, north arrow, scale bar, grid, locator, credits, symbology, paper size |
| One way in | `core.py` | A few simple calls that wrap all of the above |

Using it from Python takes five lines:

```python
from mapcomposer import core

data = core.open_data("D:/survey/ward_7")                  # a folder, or core.open_data(files=[...])
print(core.quality_text(data))                             # check before composing
core.set_layer(data, "v0", role="Admin", label_field="WARD_NAME")
core.make_map(data, core.MapRequest(template="admin_map", title="Ward 7", paper="A3"), "D:/out/ward7")
```

`core.describe(data)` lists every layer with its fields and the suggested map types, ready for any screen
to show. Maps are credited to **Nagaland GIS & Remote Sensing Centre, Kohima** unless you change *Prepared by*.

## Quality check

Runs on its own after every scan (in the Windows tool the result goes to the log; on the website it is step 2).
Nothing is changed in your files; it only tells you.

| Level | Means | Examples |
|---|---|---|
| 🔴 error | This layer cannot be placed or drawn | No coordinate system on a raster; "lat/long" numbers that are really UTM metres |
| 🟠 warning | The map may look wrong | Empty or half-empty attribute fields, duplicate features, slivers, a layer that sits nowhere near the others, a flat raster, a big raster that is not cloud optimised |
| 🔵 info | Worth knowing, the map will still be right | Lat/long data that will be put in its UTM zone, shapes that were repaired, nodata not set, classes without names |
| 🟢 ok | All good | Coordinate system, feature count, raster size and pixel size |

## The test website

A small web server on top of the shared core, laid out like a desktop GIS (the *Atlas Pro* look): menu bar
and toolbar on top, **Layers** and **Browser** on the left, the map sheet in the middle, **Properties** and the
**Data check** on the right, and a status bar with the map's coordinate system, scale and check result.
All of its look lives in one file, `webapp/static/style.css`.

**What you can do on it**

1. **Bring your data**: *Add files* (or drop them on the sheet), *Add folder*, or *Sample* to try it in two clicks.
2. **Pick from a folder**: *Add folder* / *Choose folder* shows the folder as a tree you can open and close, with each
   file's size and last-modified date. Map files are ticked for you; untick what you don't want and press
   *Add ticked files*. Nothing is uploaded before that. The pieces that travel together go along by themselves
   (a shapefile's .shx/.dbf/.prj, a GeoTIFF's world file, a raster's class-name CSV, a whole .gdb folder).
   Use *Raster* / *Vector* to filter the tree and the layers. Folder picking works in Chrome and Edge. Browsers
   only tell a web page a file's size and last-modified date, not when it was first copied to the PC.
3. **Check it**: the data check runs by itself; problems show as badges on the layers and in the Data check panel.
4. **Compose**: click a layer to set its role, colour field (categories or graduated classes), labels and band
   combination; change the drawing order with ▲▼. Map types that **fit your data** come first in the list (a DEM brings
   *Terrain*, wards bring *Admin / ward map*, roads and rivers bring *Network*, a classified raster brings
   *Thematic*), and the others stay one click away. Pick one of the ten layouts and change its parts on the sheet
   (see *Ten layouts*). Set title, style, page size, orientation and scale; the
   preview redraws itself. On a *Site plan*, say how positions were surveyed (not stated, drone GNSS, RTK/PPK, ground
   control points) and it is printed in the notes. "Prepared by" is empty until you fill it in.
5. **Export**: a print-ready PDF and PNG to download.

If others are making maps at the same moment, the page shows your place in the line.

**How it stays up.** The web server itself never opens a GIS file. It keeps a line of jobs and hands them, one at a time,
to a worker process with a memory cap and a time limit:

```
browser  ->  web server (uploads, line, downloads)  ->  worker (reads data, checks it, draws the map)
             webapp/server.py, engine.py                webapp/jobs.py
```

A map that is too big, too slow or broken stops only the worker. The visitor gets a plain message, and the next job gets a
fresh worker. When the site moves to a different visitor's data, the worker is replaced as well, so memory never piles up.

**What strangers can and cannot do**

- Only file formats that carry their own data are read (`webapp/lockdown.py`). VRT, web-service descriptions and similar
  files that point somewhere else are refused, also when they are renamed, and so is a GeoPackage with a trapdoor table.
  NetCDF, HDF5 and SpatiaLite files are for the Windows tool.
- The file reader's network access points at a dead end. *Add link* is off; turn it on
  (`MAPCOMPOSER_ALLOW_LINKS=1`) only on a private network with people you trust.
- Uploads have a size, file, pixel and feature limit, and so do zips when unpacked. Everything is deleted after a few hours.
- Each upload has a long random address. There are no accounts and no passwords on the server. Do not put secrets in its
  settings, and do not upload data that is not allowed to leave the office.

**Run it on your own PC** (Windows, in a terminal opened in the repo folder):

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-web.txt
python -m webapp
```

Then open <http://127.0.0.1:8000>. Press Ctrl+C in the terminal to stop it.
To let colleagues on the office network use it, start it with `set HOST=0.0.0.0` first and share
`http://<your PC's IP address>:8000`.

**Settings** (environment variables, all optional)

| Setting | Default | What it does |
|---|---|---|
| `MAPCOMPOSER_MAX_UPLOAD_MB` | 100 | Biggest upload accepted at once |
| `MAPCOMPOSER_MAX_FILES` | 1000 | Most files in one upload or zip |
| `MAPCOMPOSER_MAX_MPX` | 400 | Biggest raster, in million pixels |
| `MAPCOMPOSER_MAX_FEATURES` | 300000 | Most features in one vector file |
| `MAPCOMPOSER_KEEP_HOURS` | 6 | Uploads and maps older than this are deleted |
| `MAPCOMPOSER_DISK_MB` | 4000 | Disk space for all uploads together; the oldest idle ones go first |
| `MAPCOMPOSER_JOB_MB` | no cap | Memory one map may use on top of the program itself (Linux) |
| `MAPCOMPOSER_JOB_SECONDS` | 300 | Longest time for one job |
| `MAPCOMPOSER_MAX_QUEUE` | 12 | Jobs waiting in line before new ones are turned away |
| `MAPCOMPOSER_MAX_PER_VISITOR` | 4 | Jobs one visitor can have in the line |
| `MAPCOMPOSER_UPLOADS_PER_10_MIN` | 30 | Uploads per visitor in 10 minutes |
| `MAPCOMPOSER_CLIENT_IP_HEADER` | none | Header in which the host passes the visitor's address (Render: `CF-Connecting-IP`) |
| `MAPCOMPOSER_CREDIT` | empty | Text to fill in at "Prepared by" |
| `MAPCOMPOSER_PAPERS` | all | Paper sizes offered, e.g. `A4,A3` on a small server |
| `MAPCOMPOSER_MAX_DPI` | 300 | Highest PNG quality offered |
| `MAPCOMPOSER_PDF_DPI` | 300 | Detail of images inside the PDF; 200 saves memory |
| `MAPCOMPOSER_ALLOW_LINKS` | off | `1` turns on adding rasters by link (private networks only) |
| `MAPCOMPOSER_WORKDIR` | temp folder | Where uploads and maps are kept |

The `Dockerfile` packs the site for any host that runs Docker, already set for a small free server
(512 MB memory: A4/A3 only, 200 dpi, 50 MB uploads). Nothing is published until you choose a host and deploy it.

## Big files

A browser chokes on big files, and so does a small server. So the rule is simple: **never load the whole
thing, read only what the map needs.**

**Big rasters (orthos, satellite scenes, DEMs)**

- MapComposer reads only the part of the image inside the map frame, at the detail the paper needs, never more.
- This is fastest with a **Cloud Optimized GeoTIFF (COG)**: a GeoTIFF cut into tiles that carries smaller copies of
  itself (overviews). Reading one corner at low detail then touches a tiny part of the file.
- The quality check flags rasters over 50 MB that are not cloud optimised.
- The website adds overviews to uploaded GeoTIFFs over 12 million pixels by itself, once, so every later preview is quick.
- Make a COG yourself, either way:
  ```
  gdal_translate -of COG -co COMPRESS=DEFLATE ortho.tif ortho_cog.tif
  python -c "from mapcomposer.largefiles import make_cog; make_cog('ortho.tif')"
  ```
  For a classified raster use `make_cog('lulc.tif', classified=True)` so class values stay exact.

**Drawing.** Images are drawn in thin strips and layers with many shapes as joined paths. An A3 sheet with an ortho needs
about 180 MB on top of the program instead of 630 MB, and 20,000 buildings take about a second instead of fifteen.

**Big vectors (thousands of buildings, detailed boundaries)**

- A printed line cannot show detail finer than about a tenth of a millimetre. Layers with more than
  100,000 vertices are trimmed to the map frame and **simplified to that size for drawing only**.
  Areas, lengths and statistics always use the full shapes.
- Before uploading very heavy layers, simplify them (QGIS: *Vector > Geometry Tools > Simplify*) or save them as
  GeoPackage, which is smaller and faster than Shapefile.
- **Planned**: vector tiles for really huge layers, so a future interactive map only pulls the tiles in view.

**The size cap.** The website takes up to 100 MB per upload (50 MB in the Docker setup) and says so plainly if a
file is too big. The really heavy work, like a 5 GB ortho or a whole-district building layer, goes to the
**Windows tool**, which has no limit because it runs on your own PC.

## Sample data

`samples/` holds three small public datasets (North East states, a Nagaland road and river network, Kohima
terrain). Sources and licences: [samples/SOURCES.md](samples/SOURCES.md).

## Tests

```
pip install -r requirements-web.txt -r requirements-test.txt
python -m pytest tests
python MapComposer.py --selftest report.txt
```

| File | What it proves |
|---|---|
| `test_measure.py` | A 100 x 100 m plot is 10,000 m² in seven coordinate systems; state areas match the globe; UTM numbers pretending to be lat/long are caught |
| `test_drawing.py` | Failed maps leave nothing in memory; big sheets stay small; strips and joined shapes look like the originals |
| `test_core.py` | Every sample composes; broken data (a bow-tie polygon, a raster with no coordinate system) is found |
| `test_lockdown.py` | Disguised files, trapdoor GeoPackages, zip tricks and private addresses get nowhere |
| `test_engine.py` | The line is fair; a job that is too big, too slow or killed fails alone |
| `test_web.py` | Uploads, limits, wrong input, clean-up |
| `test_page.py` | The page in a real browser, from upload to PDF (needs Playwright) |
| `test_app.py` | The Windows tool clicked through: scan, preview, generate, batch (needs PySide6) |

`.github/workflows/tests.yml` runs all of them on every push, on Linux and Windows, and also starts the site in a box with
512 MB of memory and makes two big sheets at once (`tests/small_server.py`).

## Putting it online (Render, free plan)

`render.yaml` in this branch tells Render how to run the site on its **free plan**, in the same box (`Dockerfile`) that the
tests on GitHub start with 512 MB. The free plan costs nothing,
with limits worth knowing:

- 512 MB memory and 0.1 CPU, so maps draw more slowly than on your PC.
- It sleeps after 15 minutes without visitors; the next visitor waits about a minute while it wakes.
- Uploads and made maps are wiped whenever it restarts (fine for a test site).
- That is why the online settings are smaller: A4/A3 only, 200 dpi, 50 MB uploads. Bigger jobs: Windows tool.

Steps (the account and the clicks are yours):

1. Go to render.com and sign up (signing in with GitHub is easiest).
2. In the Render dashboard, click **New**, then **Blueprint**.
3. Give Render access to GitHub if it asks, and pick the **MapComposer** repository.
4. Choose the branch **web-core-preview**, and type a Blueprint name such as *mapcomposer*.
5. Render lists what it will create: one web service called *mapcomposer*. If it asks for a plan, choose **Free**.
6. Click **Deploy Blueprint** and wait until Render says the service is live.
7. Open the `onrender.com` link Render shows. That is the live test site.

After that, a push to `web-core-preview` updates the site by itself, but only when all tests on GitHub have passed
(`autoDeployTrigger: checksPass`). A failed test leaves the old version running.

Render only bills for extra bandwidth when a payment method is saved. Without one it pauses the site until the next month,
so to be sure nothing is ever charged, do not add a card.

## Advanced options (planned, not built yet)

Kept out of the way so the everyday map stays simple. Each will appear only when the data it needs is loaded:

- **3D views**: terrain in 3D from a DEM/DSM, with an ortho or land-use layer draped over it, and buildings raised
  from a height field.
- **Tables and documents**: Excel/CSV tables joined to a layer by a shared field (e.g. ward population onto wards),
  XML files (metadata, survey exports) read into attributes, and facts pulled from PDF or Word reports.
- **Visualisation**: charts beside the map (class areas, population by ward), heat maps for points, and
  side-by-side before/after maps.
- **Analytics**: accuracy assessment for classified rasters (confusion matrix, kappa), change between two dates,
  slope and aspect from a DEM.

## Coming next

- Editable legend titles and per-class colours
- Vector tiles for huge layers
- The Advanced options above, one at a time
- The Windows tool rebuilt on top of this same core, with the same look
