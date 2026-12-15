# Logic ported from GameRealisticMap (https://github.com/jetelain/ArmaRealMap),
# (c) Julien Etelain, MIT. Reimplemented in Python; see NOTICE.
"""OSM land-cover + infrastructure loader.

OSM is the *global* land-cover source: coarse, always `candidates` (never a
definite `claims`). CALVEG overrides it with species where it has coverage.
This module also fetches the line/area features the `exclude` masks need
(roads, railways, water, cutlines).

Fetches go through `osmnx.features_from_bbox` with a key filter and are cached to
a GeoPackage keyed by (bbox, tag set, TTL). A failed or errored fetch is **never**
cached (a GRM defect we fix): only a successful reply is written.

`osmnx` returns a GeoDataFrame indexed by (element_type, osmid); we keep only
(multi)polygons for land-cover and lines for roads/water.
"""

from __future__ import annotations

import hashlib
import json
import os
import time

import numpy as np

from .area import TerrainArea
from . import rio

# ---------------------------------------------------------------------------
# Land-cover class vocabulary (stable; profiles reference these as osm candidates)
# ---------------------------------------------------------------------------
LANDCOVER_CLASSES = [
    "forest", "scrub", "heath", "grassland", "wetland",
    "farmland", "orchard", "bare", "water", "urban",
]
CLASS_CODE = {name: i + 1 for i, name in enumerate(LANDCOVER_CLASSES)}  # 0 = none
CODE_CLASS = {v: k for k, v in CLASS_CODE.items()}

# Tags we request for land cover (key -> list of values, or True for any).
LANDCOVER_TAGS = {
    "natural": ["wood", "scrub", "heath", "grassland", "wetland", "bare_rock",
                "scree", "sand", "beach", "shingle", "water"],
    "landuse": ["forest", "meadow", "grass", "farmland", "farmyard", "orchard",
                "vineyard", "reservoir", "basin", "residential", "commercial",
                "industrial", "retail"],
    "wetland": True,
}


def classify_landcover(tags: dict) -> str | None:
    """Map an OSM feature's tags to one land-cover class, or None to drop it.

    First match wins, most-specific first. Vegetation beats agriculture beats
    water beats urban so a forest inside a residential polygon stays forest.
    """
    natural = tags.get("natural")
    landuse = tags.get("landuse")
    if natural in ("wood",) or landuse == "forest":
        return "forest"
    if natural == "scrub":
        return "scrub"
    if natural == "heath":
        return "heath"
    if natural == "grassland" or landuse in ("meadow", "grass"):
        return "grassland"
    if natural == "wetland" or "wetland" in tags:
        return "wetland"
    if landuse == "orchard" or landuse == "vineyard":
        return "orchard"
    if landuse in ("farmland", "farmyard"):
        return "farmland"
    if natural in ("bare_rock", "scree", "sand", "beach", "shingle"):
        return "bare"
    if natural == "water" or landuse in ("reservoir", "basin"):
        return "water"
    if landuse in ("residential", "commercial", "industrial", "retail"):
        return "urban"
    return None


# ---------------------------------------------------------------------------
# Cache + fetch
# ---------------------------------------------------------------------------
def _cache_path(cache_dir: str, name: str, area: TerrainArea, tags: dict) -> str:
    bbox = tuple(round(v, 4) for v in area.wgs84_bbox())
    key = json.dumps({"bbox": bbox, "tags": tags}, sort_keys=True)
    h = hashlib.sha1(key.encode()).hexdigest()[:12]
    return os.path.join(cache_dir, f"osm_{name}_{h}.gpkg")


def _fresh(path: str, ttl_days: float) -> bool:
    if not os.path.exists(path):
        return False
    if ttl_days is None or ttl_days <= 0:
        return True
    age_days = (time.time() - os.path.getmtime(path)) / 86400.0
    return age_days <= ttl_days


# Overpass mirrors tried in order on a transient server error (429/502/504/timeout).
# Each must hold the whole planet: a regional one (overpass.osm.ch is
# Switzerland only) answers "no features" everywhere else, which reads as a real
# empty result.
OVERPASS_MIRRORS = [
    "https://overpass-api.de/api",
    "https://overpass.kumi.systems/api",
]

# How osmnx words a good reply that holds nothing. Its other
# InsufficientResponseErrors are broken replies, such as an error page sent with
# status 200.
_NO_FEATURES = "No matching features"


# While an Overpass query runs, a line every this many seconds says it still
# waits (a build that asks a throttled server otherwise looks hung).
WAIT_NOTE_S = 30.0


class _WaitNote:
    """Prints "still waiting" every WAIT_NOTE_S while a query runs."""

    def __init__(self, name, mirror):
        import threading
        self.name, self.mirror, self.t0 = name, mirror, time.time()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self.stop.wait(WAIT_NOTE_S):
            print(f"  OSM: still waiting for Overpass ('{self.name}', {self.mirror}) "
                  f"after {time.time() - self.t0:.0f} s", flush=True)

    def __enter__(self):
        print(f"  OSM: asking Overpass for '{self.name}' ({self.mirror})", flush=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        return False


def _fetch_overpass(bbox, tags, *, retries: int | None = None, name: str = "features"):
    """Call osmnx with retry+backoff and mirror rotation. Raises on final failure.

    Returns an empty GeoDataFrame only for a good reply with no matching features,
    which is a valid result and gets cached. Everything else (no connection, an
    error page, a query the server gave up on) is retried, then raised.

    `retries` defaults to BIOME_OSM_RETRIES (env, default 3). Fetch mode lowers it
    so a slow/overloaded Overpass fails fast instead of blocking the build for
    minutes per query. Every attempt prints a line, and one more every
    WAIT_NOTE_S while it waits (`name` says what is asked for).
    """
    import socket
    import time as _time
    import geopandas as gpd
    import osmnx as ox
    if retries is None:
        retries = int(os.environ.get("BIOME_OSM_RETRIES", "3"))
    retries = max(1, retries)
    # Bound each request so a slow/overloaded mirror fails fast and rotates,
    # instead of blocking a multi-hour run on one hung query. Two layers:
    #   1) osmnx's own request timeout (read side);
    #   2) a GLOBAL socket default timeout, which is the only thing that bounds
    #      the TCP *connect* phase. Without it a mirror that drops our SYN leaves
    #      the socket wedged in SYN_SENT forever (osmnx's timeout does not cover
    #      connect, and osmnx 2.x has no `settings.timeout`). Learned the hard way.
    tmo = float(os.environ.get("BIOME_OSM_TIMEOUT", "60"))
    try:
        ox.settings.requests_timeout = int(tmo)
    except Exception:
        pass
    request = ox._overpass._overpass_request

    def checked_request(data):
        reply = request(data)
        # a query that ran out of time or memory still answers 200, with what it
        # had (often nothing) and a "remark" saying so
        remark = str(reply.get("remark", ""))
        if "runtime error" in remark:
            raise RuntimeError(f"Overpass {remark}")
        return reply

    prev_default = socket.getdefaulttimeout()
    socket.setdefaulttimeout(tmo)
    ox._overpass._overpass_request = checked_request
    try:
        last = None
        for attempt in range(retries):
            mirror = OVERPASS_MIRRORS[attempt % len(OVERPASS_MIRRORS)]
            ox.settings.overpass_url = mirror
            try:
                with _WaitNote(name, mirror):
                    return ox.features_from_bbox(bbox=bbox, tags=tags)
            except ox._errors.InsufficientResponseError as e:
                if str(e).startswith(_NO_FEATURES):
                    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
                last = e
            except Exception as e:                      # transient
                last = e
            if attempt < retries - 1:
                wait = 2.0 * (2 ** attempt)             # 2s, 4s, 8s backoff
                print(f"  OSM: Overpass gave no answer for '{name}' ({type(last).__name__}); "
                      f"trying again in {wait:.0f} s", flush=True)
                _time.sleep(wait)
        raise last
    finally:
        ox._overpass._overpass_request = request
        socket.setdefaulttimeout(prev_default)   # never leak the global timeout


def load_features_file(area: TerrainArea, path: str, *, layer: str | None = None,
                       keep_geom: str | None = None, bbox_filter: bool = True):
    """Load vector features from a LOCAL file (e.g. a Geofabrik OSM extract:
    a .gpkg layer or a .shp), reproject to the grid CRS, keep the requested geom
    type, clip to the AOI. A fast, throttle-free alternative to live Overpass for
    bulk layers (water, buildings).

    path:  a .gpkg/.shp/.geojson on disk. layer: layer name for multi-layer files
    (GeoPackage); ignored for single-layer shapefiles. keep_geom: None/'polygon'/'line'.

    Reads only the AOI window when the driver supports a spatial filter (bbox_filter),
    so a 1 GB statewide extract does not load into memory in full.
    """
    import geopandas as gpd
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"vector file not found: {path}")
    kw = {}
    if layer:
        kw["layer"] = layer
    if bbox_filter:
        from .geofabrik import local_clip
        path = local_clip(path, tuple(area.wgs84_bbox()))
        # Geofabrik extracts are stored in EPSG:4326; filter in that CRS.
        kw["bbox"] = tuple(area.wgs84_bbox())   # (W, S, E, N)
    try:
        gdf = gpd.read_file(path, **kw)
    except Exception:
        kw.pop("bbox", None)                    # driver without bbox support: full read
        gdf = gpd.read_file(path, **kw)
    return _postprocess(gdf, area, keep_geom)


# ---------------------------------------------------------------------------
# A frozen OSM snapshot (sources.osm.snapshot)
# ---------------------------------------------------------------------------
# A profile may name a local file of OSM features: every layer of a GeoPackage
# (or one .geojson/.shp), each feature a row with its OSM tags as columns
# (`addr:street` may be spelt `addr_street`). It answers the tag queries the
# object export and the lone trees make, instead of live Overpass: the same
# rows on every build, no network. Only these callers read it (objects
# barriers, power, sites; features lone trees); land cover, roads, water and
# buildings keep their own sources.
_SNAPSHOTS: dict = {}           # (path, mtime) -> the whole snapshot (EPSG:4326)


def snapshot_setting(profile, area=None):
    """The snapshot of a profile, `sources.osm.snapshot` (a path, or
    {path, bbox: [W, S, E, N]}), as (path, bbox) or None. With `area` and a
    bbox, a map that reaches more than SNAPSHOT_SLACK_DEG past it is not
    answered from the snapshot (a note says so): it holds no feature there."""
    src = ((getattr(profile, "sources", None) or {}).get("osm") or {})
    snap = src.get("snapshot") if isinstance(src, dict) else None
    if not snap:
        return None
    path, bbox = (snap.get("path"), snap.get("bbox")) if isinstance(snap, dict) else (snap, None)
    if not path:
        return None
    path = os.path.expanduser(str(path))
    if not os.path.exists(path):
        print(f"  OSM: the snapshot {path} is missing; using the usual OSM sources")
        return None
    if bbox is not None and area is not None:
        w, s, e, n = area.wgs84_bbox()
        if (w < bbox[0] - SNAPSHOT_SLACK_DEG or s < bbox[1] - SNAPSHOT_SLACK_DEG
                or e > bbox[2] + SNAPSHOT_SLACK_DEG or n > bbox[3] + SNAPSHOT_SLACK_DEG):
            print(f"  OSM: the map reaches past the snapshot {os.path.basename(path)}; "
                  "using the usual OSM sources")
            return None
    return path


# How far (degrees, about 200 m) a map may reach past a snapshot's bbox: the
# corners of a UTM square stick out of the lat/lon box it was fetched by.
SNAPSHOT_SLACK_DEG = 0.002


def _snapshot_frame(path):
    """The whole snapshot as one GeoDataFrame in EPSG:4326, every layer
    together, a feature in two layers once (by osm_type + osm_id)."""
    import geopandas as gpd
    import pandas as pd
    key = (os.path.abspath(path), os.path.getmtime(path))
    if key in _SNAPSHOTS:
        return _SNAPSHOTS[key]
    layers = [None]
    if path.lower().endswith(".gpkg"):
        import pyogrio
        layers = [name for name, _t in pyogrio.list_layers(path)]
    parts = []
    for layer in layers:
        g = gpd.read_file(path, layer=layer) if layer else gpd.read_file(path)
        if len(g):
            parts.append(g.to_crs("EPSG:4326") if g.crs is not None else g.set_crs("EPSG:4326"))
    if not parts:
        frame = gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    else:
        frame = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs="EPSG:4326")
        if {"osm_type", "osm_id"} <= set(frame.columns):
            frame = frame.drop_duplicates(subset=["osm_type", "osm_id"]).reset_index(drop=True)
    _SNAPSHOTS.clear()
    _SNAPSHOTS[key] = frame
    return frame


def _snapshot_col(frame, key):
    """The column of an OSM key (`tower:type` or its `tower_type` spelling)."""
    if key in frame.columns:
        return frame[key]
    alt = key.replace(":", "_")
    return frame[alt] if alt in frame.columns else None


def snapshot_features(path, area, tags: dict, *, keep_geom=None):
    """The features of a snapshot that match a tag filter (as Overpass would
    answer it: any key matching), in the grid CRS and clipped to the map, with
    `addr_street`-style columns also under their OSM names. None when the
    snapshot holds none of the keys at all: it cannot answer this query."""
    import pandas as pd
    frame = _snapshot_frame(path)
    hit = pd.Series(False, index=frame.index)
    known = False
    for key, want in tags.items():
        col = _snapshot_col(frame, key)
        if col is None:
            continue
        known = True
        if want is True:
            hit |= col.notna()
        else:
            values = want if isinstance(want, (list, tuple, set)) else [want]
            hit |= col.isin(list(values))
    if not known:
        return None
    g = frame[hit].copy()
    for c in list(g.columns):
        if "_" in c and c not in ("osm_type", "osm_id", "geometry"):
            alias = c.replace("_", ":")
            if alias not in g.columns:
                g[alias] = g[c]
    return _postprocess(g, area, keep_geom)


def fetch_features(area: TerrainArea, tags: dict, *, name: str,
                   cache_dir: str | None = None, ttl_days: float = 30,
                   keep_geom: str | None = None):
    """Fetch OSM features for the grid bbox with a tag filter. Cached to GeoPackage.

    keep_geom: None=all, 'polygon'=(Multi)Polygon only, 'line'=(Multi)LineString only.
    Returns a GeoDataFrame in the grid CRS (possibly empty). Never caches a failure.
    """
    import geopandas as gpd  # noqa: F401

    cache_file = None
    empty_marker = None
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        cache_file = _cache_path(cache_dir, name, area, tags)
        # ".none", not the older ".empty": those markers were also written for
        # failed downloads, so they are not trusted
        empty_marker = cache_file + ".none"
        if _fresh(cache_file, ttl_days):
            gdf = gpd.read_file(cache_file)
            return _postprocess(gdf, area, keep_geom)
        if _fresh(empty_marker, ttl_days):     # a cached genuinely-empty area
            return _postprocess(None, area, keep_geom)

    left, bottom, right, top = area.wgs84_bbox()   # (W,S,E,N) == osmnx bbox order
    try:
        raw = _fetch_overpass((left, bottom, right, top), tags, name=name)
    except Exception as e:
        raise RuntimeError(
            f"OSM download of '{name}' failed ({type(e).__name__}: {str(e)[:200]}). "
            "Nothing was saved for it; run again to retry.") from e
    # A failed fetch raises above; we only reach here on success -> safe to cache.

    if cache_file is not None:
        if len(raw):
            # Keep only columns GeoPackage can store; stringify list/dict cells.
            to_save = raw.reset_index()
            for c in to_save.columns:
                if c == "geometry":
                    continue
                if to_save[c].map(lambda v: isinstance(v, (list, dict))).any():
                    to_save[c] = to_save[c].map(lambda v: json.dumps(v) if isinstance(v, (list, dict)) else v)
            try:
                to_save.to_crs(area.crs).to_file(cache_file, driver="GPKG")
            except Exception:
                pass   # a cache write failure must never break the fetch
        else:
            # Genuinely-empty area (valid reply, no features): cache a marker so we
            # don't re-hit Overpass every run. GPKG can't store an empty layer.
            try:
                open(empty_marker, "w").close()
            except Exception:
                pass
    return _postprocess(raw, area, keep_geom)


def _postprocess(gdf, area: TerrainArea, keep_geom: str | None):
    from shapely import make_valid
    if gdf is None or len(gdf) == 0:
        import geopandas as gpd
        return gpd.GeoDataFrame(geometry=[], crs=area.crs)
    g = gdf.to_crs(area.crs) if gdf.crs is not None else gdf.set_crs(area.crs)
    if keep_geom == "polygon":
        g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])]
    elif keep_geom == "line":
        g = g[g.geom_type.isin(["LineString", "MultiLineString"])]
    g = g.copy()
    g["geometry"] = g.geometry.apply(lambda x: make_valid(x) if x is not None and not x.is_valid else x)
    g = g[~g.geometry.is_empty & g.geometry.notna()]
    # clip to grid bbox
    left, bottom, right, top = area.bounds
    g = g.cx[left:right, bottom:top]
    return g


# ---------------------------------------------------------------------------
# Land-cover grid
# ---------------------------------------------------------------------------
def _tag_dict(row) -> dict:
    """Reconstruct a plain tag dict from a GeoDataFrame row (osmnx columns)."""
    out = {}
    for k in ("natural", "landuse", "wetland", "leisure", "surface"):
        if k in row and row[k] is not None and row[k] == row[k]:   # not NaN
            out[k] = row[k]
    return out


def landcover_grid(area: TerrainArea, *, cache_dir: str | None = None,
                   ttl_days: float = 30, all_touched: bool = False,
                   gdf=None):
    """Return (code_grid uint8, classified GeoDataFrame).

    code_grid: 0 = no OSM land cover, else CLASS_CODE[name]. Classes are burned
    in LANDCOVER_CLASSES order so vegetation wins over agriculture/water/urban on
    overlap (rasterio burns later shapes over earlier ones).

    `gdf` (optional) is a pre-fetched landcover GeoDataFrame (already in the grid
    CRS); when given the network fetch is skipped and it is clipped to this grid.
    The tiled full-map run passes the AOI features per tile (see tiling.py).
    """
    if gdf is None:
        gdf = fetch_features(area, LANDCOVER_TAGS, name="landcover",
                             cache_dir=cache_dir, ttl_days=ttl_days, keep_geom="polygon")
    else:
        left, bottom, right, top = area.bounds
        gdf = gdf.cx[left:right, bottom:top]
    if len(gdf) == 0:
        return np.zeros(area.shape, "uint8"), gdf
    classes = [classify_landcover(_tag_dict(r)) for _, r in gdf.iterrows()]
    gdf = gdf.assign(lc_class=classes)
    gdf = gdf[gdf["lc_class"].notna()].copy()
    if len(gdf) == 0:
        return np.zeros(area.shape, "uint8"), gdf
    gdf["lc_code"] = gdf["lc_class"].map(CLASS_CODE).astype("uint16")
    # Burn in ascending class rank so higher-priority (lower index) classes win:
    # rasterize burns in row order and later wins, so sort so priority burns LAST.
    rank = {name: i for i, name in enumerate(LANDCOVER_CLASSES)}
    gdf_sorted = gdf.iloc[np.argsort([-rank[c] for c in gdf["lc_class"]])]
    grid = rio.rasterize_field(gdf_sorted, area, "lc_code", fill=0,
                               dtype="uint8", all_touched=all_touched)
    return grid.astype("uint8"), gdf
