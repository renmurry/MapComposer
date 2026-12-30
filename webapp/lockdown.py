"""Safety settings for files that strangers upload.

Some "GIS files" are really short notes that say "the data is over there": a VRT, a WMS or WFS description, a tile
index. Opening one makes the server fetch whatever it names: another file on the server, or an address on its
private network. File names do not help, because GDAL looks inside a file and not at its ending. A GeoPackage can do
the same trick from the inside, with a "virtual table" that reads any text file, so those are checked too.

So the map engine of the website only keeps the formats that carry their own data (ALLOWED). Everything else is
switched off before GDAL starts, and GDAL's own network access points at a dead end unless links are turned on.
The Windows tool is not affected: there, the files are your own.
"""
import os
import re

ALLOWED = {
    # rasters
    "GTiff", "COG", "HFA", "JP2OpenJPEG", "PNG", "JPEG", "AAIGrid", "AIG", "EHdr", "ENVI", "SRTMHGT", "USGSDEM", "MBTiles",
    "GSAG", "GSBG", "GS7BG", "SAGA", "RST",
    # vectors
    "ESRI Shapefile", "GPKG", "GeoJSON", "GeoJSONSeq", "TopoJSON", "ESRIJSON", "KML", "LIBKML", "GPX", "DXF", "MapInfo File",
    "GML", "FlatGeobuf", "OpenFileGDB",
    # GDAL's own scratch space, never opened from a file
    "MEM",
}

# every other driver in the pinned rasterio and pyogrio builds; tests/test_lockdown.py fails if a new version adds one
SWITCHED_OFF = """
ACE2 ADBC ADRG AIVector AVCBin AVCE00 AirSAR AmigoCloud BAG BIGGIF BMP BSB BT BYN CALS CEOS COASP COSAR CPG CSV CSW CTG Carto
DAAS DERIVED DGN DIMAP DOQ1 DOQ2 DTED ECRGTOC EDIGEO EEDA EEDAI EIR ERS ESAT ESRIC Elasticsearch FAST GDALG GFF GIF
GNMDatabase GNMFile GPSBabel GRASSASCIIGrid GRIB GSC GTFS GTI GTX GXF GenBin GeoRSS HDF4 HDF4Image HDF5 HDF5Image HF2 HTTP
ILWIS IRIS ISCE ISG ISIS2 ISIS3 Idrisi JAXAPALSAR JDEM JML JSONFG KMLSUPEROVERLAY KRO L1B LAN LCP LIBERTIFF LOSLAS LVBAG
Leveller MAP MFF MFF2 MRF MSGN MVT MapML MiraMonRaster MiraMonVector MongoDBv3 MySQL NDF NGSGEOID NGW NITF NOAA_B NSIDCbin
NTv2 NWT_GRC NWT_GRD OAPIF ODBC ODS OGCAPI OGR_GMT OGR_PDS OGR_VRT OSM PAux PCIDSK PCRaster PDF PDS PDS4 PGDUMP PLMOSAIC
PLSCENES PMTiles PNM PRF PostGISRaster PostgreSQL Parquet RCM RIK RMF ROI_PAC RPFTOC RRASTER RS2 S102 S104 S111 S57 SAFE
SAR_CEOS SENTINEL2 SIGDEM SNAP_TIFF SNODAS SQLite SRP STACIT STACTA SXF Selafin TGA TIL TSX Terragen VDV VFK VICAR VRT WAsP
WCS WEBP WFS WMS WMTS XLSX XYZ ZMap Zarr netCDF
""".split() + ["MSSQLSpatial", "Interlis 1", "Interlis 2"]

# upload endings that can never work here -> what to tell the person
REFUSED_ENDINGS = {
    ".vrt": "a VRT only points at other files. Upload the real raster (GeoTIFF is best)",
    ".ers": "ER Mapper headers point at another file. Save it as GeoTIFF first",
    ".nc": "NetCDF is not read online. Save the variable you need as GeoTIFF, or use the Windows tool",
    ".h5": "HDF5 is not read online. Save the variable you need as GeoTIFF, or use the Windows tool",
    ".hdf5": "HDF5 is not read online. Save the variable you need as GeoTIFF, or use the Windows tool",
    ".sqlite": "SQLite files are not read online. Save it as GeoPackage (.gpkg)",
    ".db": "database files are not read online. Save it as GeoPackage (.gpkg)",
}


def apply(allow_links=False, env=os.environ):
    """Set the switches. Must run before rasterio or pyogrio is imported (they read them once, at start)."""
    env["GDAL_SKIP"] = ",".join(SWITCHED_OFF)              # covers raster and vector drivers
    env["CPL_LOG"] = os.devnull                            # GDAL prints a line for each name a build does not have
    env["GDAL_VRT_ENABLE_PYTHON"] = "NO"
    env["GML_SKIP_RESOLVE_ELEMS"] = "ALL"
    env["PROJ_NETWORK"] = "OFF"
    env["GDAL_DISABLE_READDIR_ON_OPEN"] = "FALSE"           # local sidecar files (.ovr, .aux.xml, .tfw) are wanted
    env["CPL_VSIL_CURL_ALLOWED_EXTENSIONS"] = ".tif,.tiff"
    env["GDAL_HTTP_TIMEOUT"] = "30"
    env["GDAL_HTTP_CONNECTTIMEOUT"] = "10"
    if not allow_links:
        for k in ("GDAL_HTTP_PROXY", "GDAL_HTTPS_PROXY"):
            env[k] = "http://127.0.0.1:9"                   # nothing listens there: every request fails at once
        for k in ("NO_PROXY", "no_proxy"):
            env.pop(k, None)


_COMMENTS = re.compile(r"/\*.*?\*/|--[^\n]*", re.S)
_VIRTUAL = re.compile(r"\bcreate\s+virtual\s+table\b", re.I)
_RTREE = re.compile(r"""^\s*create\s+virtual\s+table\s+(if\s+not\s+exists\s+)?("[^"]+"|\[[^\]]+\]|`[^`]+`|\w+)\s+using\s+"?rtree"?\s*\(""", re.I)


# GDAL switches its VRT driver back on by itself once a map has been reprojected, so these are also known by their text
_POINTERS = re.compile(rb"<\s*(VRTDataset|OGRVRTDataSource|GDALTileIndexDataset)", re.I)
_TAB_LINKS = re.compile(rb"isseamless|create\s+view|open\s+table", re.I)


def borrows_pixels(path):
    """True when a raster (or its .ovr/.msk side file) names another file to take its small-scale pictures from.
    The name can sit in a side file, inside the TIFF or in either in disguise, so GDAL itself is asked."""
    import rasterio
    try:
        with rasterio.open(path) as r:
            return bool(r.tags(ns="OVERVIEWS").get("OVERVIEW_FILE"))
    except Exception:
        return False                                        # not readable, so nothing can be taken from it either


def refuse_file(path):
    """Why a file must not be opened on the website, or None when it may. Looks inside databases."""
    name = os.path.basename(path).lower()
    ending = os.path.splitext(name)[1]
    if ending in REFUSED_ENDINGS:
        return REFUSED_ENDINGS[ending]
    if name.endswith(("-wal", "-shm", "-journal")):
        return "it is a leftover of an open database. Close QGIS, then upload the .gpkg again"
    try:
        with open(path, "rb") as f:
            start = f.read(2_000_000 if ending == ".tab" else 65_536)
            is_db = start[:16] == b"SQLite format 3\0"
    except OSError:
        return "it could not be read"
    if _POINTERS.search(start):
        return "it only points at other files. Upload the real data (GeoTIFF or GeoPackage is best)"
    if ending == ".tab" and _TAB_LINKS.search(start):
        return "it is a MapInfo table that only points at other tables. Upload those tables themselves"
    if not is_db:
        return None
    import sqlite3
    from urllib.request import pathname2url
    try:
        con = sqlite3.connect(f"file:{pathname2url(os.path.abspath(path))}?mode=ro&immutable=1", uri=True, timeout=5)
        try:
            con.execute("PRAGMA writable_schema=ON")        # list odd entries instead of stopping at them
            rows = con.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return "the GeoPackage is damaged. Export it again from QGIS"
    for (sql,) in rows:
        text = _COMMENTS.sub(" ", str(sql))
        if _VIRTUAL.search(text) and not _RTREE.match(text):
            return "it holds a table that reads other files. Export the layer again as a plain GeoPackage"
    return None


def unexpected_drivers():
    """Drivers that are active although they are not on the ALLOWED list."""
    import pyogrio
    import rasterio
    with rasterio.Env() as e:
        active = set(e.drivers()) | set(pyogrio.list_drivers())
    return sorted(active - ALLOWED)
