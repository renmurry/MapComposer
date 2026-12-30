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

## Styling

- **Style by** a text field gives categories; a numeric field (marked #) gives **graduated colours**
  (natural breaks, quantile or equal interval, 3-9 classes) for polygons, lines and points.
- **Label** writes a field on the map: inside polygons, beside points, and **along lines** for road and
  stream names (repeated on long lines, not crowded).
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
| Big files | `largefiles.py` | Read big rasters a bit at a time, lighten heavy vector layers for drawing |
| Layout | `compose.py`, `templates.py`, `styles.py` | Title, legend, north arrow, scale bar, grid, locator, credits, symbology, paper size |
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

1. **Bring your data**: *Add files* (or drop them on the sheet), *Add folder*, *Add link* for a Cloud Optimized
   GeoTIFF, or *Sample* to try it in two clicks.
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
   *Thematic*), and the others stay one click away. Set title, style, page size, orientation and scale; the
   preview redraws itself.
5. **Export**: a print-ready PDF and PNG to download.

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
| `MAPCOMPOSER_KEEP_HOURS` | 6 | Uploads and maps older than this are deleted |
| `MAPCOMPOSER_PAPERS` | all | Paper sizes offered, e.g. `A4,A3` on a small server |
| `MAPCOMPOSER_MAX_DPI` | 300 | Highest PNG quality offered |
| `MAPCOMPOSER_PDF_DPI` | 300 | Detail of images inside the PDF; 200 saves a lot of memory |
| `MAPCOMPOSER_ALLOW_LINKS` | on | `0` turns off adding rasters by link |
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
- The website adds overviews to big uploaded GeoTIFFs by itself, once, so every later preview is quick.
- Make a COG yourself, either way:
  ```
  gdal_translate -of COG -co COMPRESS=DEFLATE ortho.tif ortho_cog.tif
  python -c "from mapcomposer.largefiles import make_cog; make_cog('ortho.tif')"
  ```
  For a classified raster use `make_cog('lulc.tif', classified=True)` so class values stay exact.

**Getting past the upload limit, for free: paste a link.** Put a COG anywhere that serves files over https
(your own web space, a public bucket, an open-data portal) and paste its link in step 1. The site streams in
only the bit on your map. Try it with a public Copernicus 90 m DEM tile:
`https://copernicus-dem-90m.s3.amazonaws.com/Copernicus_DSM_COG_30_N25_00_E094_00_DEM/Copernicus_DSM_COG_30_N25_00_E094_00_DEM.tif`
(the Kohima area: a couple of seconds to add on a good connection, and the file is never downloaded whole).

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
pip install -r requirements-web.txt pytest
python -m pytest tests
python MapComposer.py --selftest report.txt
```

The tests compose every sample, feed the quality check broken data on purpose (a bow-tie polygon, a raster
with no coordinate system, UTM numbers pretending to be lat/long), and poke the website: uploads, zips with
sneaky paths, the size cap, and links to private addresses, which it refuses.

## Putting it online (Render, free plan)

`render.yaml` in this branch tells Render how to run the site on its **free plan**. The free plan costs nothing,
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

After that, every push to `web-core-preview` updates the site by itself.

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
