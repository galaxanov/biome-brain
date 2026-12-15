"""Auto-download Geofabrik OpenStreetMap extracts for an AOI.

Geofabrik (https://download.geofabrik.de) publishes per-region OSM extracts. The
free *shapefile* zips (``<region>-latest-free.shp.zip``) ship pre-split thematic
layers — ``gis_osm_water_a_free_1.shp``, ``gis_osm_buildings_a_free_1.shp``,
``gis_osm_roads_free_1.shp`` and so on — which the engine already reads through
``osm.load_features_file`` / ``roads._load_file``.

This is the *bulk / offline* OSM path, complementary to live Overpass:
  - ``overpass``  : fetches only the AOI window, nothing to store. Best for one
                    small map. Throttled; slow for big or repeated builds.
  - ``geofabrik`` : downloads a whole region once (a US state is ~hundreds of MB),
                    caches it, then every build reads it offline and fast. The
                    download needs consent (downloads.py): norcal is 1.1 GB.

Region pick: the smallest Geofabrik region whose polygon covers the AOI *and*
offers a shapefile download, found from Geofabrik's public ``index-v1.json``.

A downloaded extract is UNTRUSTED data: it is only ever read by GDAL as data,
never executed. The archive is extracted with a zip-slip guard.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import shutil
import time
import urllib.request

from . import downloads, net
import zipfile

from .area import TerrainArea

INDEX_URL = "https://download.geofabrik.de/index-v1.json"
INDEX_BYTES = 3_500_000
_UA = {"User-Agent": "biome-brain"}            # never the user's identity

# Our layer name -> Geofabrik free-shapefile glob (thematic, pre-split).
LAYER_GLOB = {
    "water":    "gis_osm_water_a_*.shp",       # lake / reservoir / riverbank polys
    "waterway": "gis_osm_waterways_*.shp",     # river / stream centre-lines
    "building": "gis_osm_buildings_a_*.shp",
    "railway":  "gis_osm_railways_*.shp",
    "roads":    "gis_osm_roads_*.shp",
    "landuse":  "gis_osm_landuse_a_*.shp",
    "natural":  "gis_osm_natural_a_*.shp",
}


def _fresh(path: str, ttl_days: float) -> bool:
    if not os.path.exists(path):
        return False
    if ttl_days is None or ttl_days <= 0:
        return True
    return (time.time() - os.path.getmtime(path)) / 86400.0 <= ttl_days


def _download(url: str, dest: str, *, timeout: float = 300.0, debug: bool = False):
    """Stream a URL to dest (data, never executed). Bounded connect+read."""
    if debug:
        print(f"    geofabrik: downloading {url}")
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers=_UA)
    with net.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    os.replace(tmp, dest)


def load_index(cache_dir: str, *, ttl_days: float = 30.0, debug: bool = False) -> dict:
    """Return Geofabrik's region index (GeoJSON FeatureCollection), cached on disk."""
    base = os.path.join(cache_dir or "data", "geofabrik")
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, "index-v1.json")
    if not _fresh(path, ttl_days) and not (downloads.never() and os.path.exists(path)):
        downloads.ask("Geofabrik's list of regions", INDEX_URL, base, INDEX_BYTES, about=True)
        _download(INDEX_URL, path, debug=debug)
    with open(path, encoding="utf-8") as f:     # Windows would default to cp1252
        return json.load(f)


def _bbox_poly(bbox):
    from shapely.geometry import box
    w, s, e, n = bbox
    return box(w, s, e, n)


def resolve_region(bbox, index: dict, *, need: str = "shp"):
    """Pick the smallest region (by polygon area) that covers the AOI bbox and
    offers the `need` download. Returns (region_id, url). Falls back to a region
    that merely contains the AOI centre (with a warning) when none fully covers.

    `bbox` is (W, S, E, N) in WGS84.
    """
    from shapely.geometry import shape

    aoi = _bbox_poly(bbox)
    centre = aoi.centroid
    covering = []            # (area, id, url) fully covering the AOI
    centred = []             # (area, id, url) covering only the AOI centre
    for feat in index.get("features", []):
        props = feat.get("properties") or {}
        url = (props.get("urls") or {}).get(need)
        geom = feat.get("geometry")
        if not url or not geom:
            continue
        try:
            poly = shape(geom)
        except Exception:
            continue
        # Cheap reject: the region's bounds must at least reach the AOI.
        rb = poly.bounds
        if rb[0] > bbox[2] or rb[2] < bbox[0] or rb[1] > bbox[3] or rb[3] < bbox[1]:
            continue
        rid = props.get("id", "?")
        if poly.covers(aoi):
            covering.append((poly.area, rid, url))
        elif poly.covers(centre):
            centred.append((poly.area, rid, url))
    if covering:
        covering.sort()
        return covering[0][1], covering[0][2]
    if centred:
        centred.sort()
        print("  WARNING: no Geofabrik region fully covers the AOI; using the "
              f"smallest region at its centre ({centred[0][1]}). A map straddling "
              "a region border may miss features near the far edge.")
        return centred[0][1], centred[0][2]
    raise LookupError(
        "no Geofabrik region with a shapefile download covers this AOI; "
        "use osm.source=overpass or supply a file instead.")


def _safe_extract(zf: zipfile.ZipFile, dest: str):
    """Extract with a zip-slip guard — no member may escape `dest`."""
    dest_abs = os.path.abspath(dest)
    for member in zf.namelist():
        target = os.path.abspath(os.path.join(dest, member))
        if target != dest_abs and not target.startswith(dest_abs + os.sep):
            raise ValueError(f"unsafe path in zip: {member!r}")
    zf.extractall(dest)


def region_of(area: TerrainArea, cache_dir: str | None, *, ttl_days: float = 30.0,
              debug: bool = False) -> tuple[str, str, str]:
    """(region, url, folder) of the extract a map needs. Downloads nothing but
    the list of regions."""
    index = load_index(cache_dir, ttl_days=ttl_days, debug=debug)
    region_id, url = resolve_region(tuple(area.wgs84_bbox()), index, need="shp")
    return region_id, url, os.path.join(cache_dir or "data", "geofabrik", region_id)


def extracted(shp_dir: str) -> bool:
    """Whether an extract is on this PC, however old."""
    return os.path.exists(os.path.join(shp_dir, ".extracted")) \
        and bool(glob.glob(os.path.join(shp_dir, "gis_osm_*.shp")))


def ensure_extract(area: TerrainArea, *, cache_dir: str | None = None,
                   ttl_days: float = 30.0, debug: bool = False) -> str:
    """Resolve, download (once) and extract the Geofabrik shapefile zip covering
    `area`. Returns the directory holding the ``gis_osm_*.shp`` layers. Cached."""
    region_id, url, shp_dir = region_of(area, cache_dir, ttl_days=ttl_days, debug=debug)
    done = os.path.join(shp_dir, ".extracted")
    have = extracted(shp_dir)
    if have and _fresh(done, ttl_days):
        return shp_dir
    if have and not downloads.allowed():
        # what is on this PC never asks: an old extract is still a good map
        print(f"  NOTE   : the OpenStreetMap extract of {region_id} is over {ttl_days:g} days "
              "old and is used as it is (--allow-downloads fetches a new one)")
        return shp_dir
    downloads.ask_file(f"OpenStreetMap extract of {region_id}", url, shp_dir)
    os.makedirs(shp_dir, exist_ok=True)
    zpath = os.path.join(shp_dir, "extract.shp.zip")
    _download(url, zpath, debug=debug)
    with zipfile.ZipFile(zpath) as z:
        _safe_extract(z, shp_dir)
    try:
        os.remove(zpath)                       # the .shp files are what we keep
    except OSError:
        pass
    open(done, "w").close()
    if debug:
        print(f"    geofabrik: extracted {region_id} -> {shp_dir}")
    return shp_dir


CLIP_DEG = 0.5      # clip cache cells: one 0.5 degree square holds a 20 km map


def local_clip(path: str, bbox_wgs84) -> str:
    """A fast stand-in for a Geofabrik ``gis_osm_*`` shapefile: its features in
    the 0.5 degree cells around `bbox_wgs84` as a GeoPackage (which has a
    spatial index), made on first use beside the extract. A shapefile has none,
    so every windowed read scanned the whole region (Northern California
    roads: 15 s each). Any other path, or a failed clip, is returned as is."""
    import math
    base = os.path.basename(path)
    if not (base.startswith("gis_osm_") and base.lower().endswith(".shp")):
        return path
    w, s, e, n = bbox_wgs84
    cell = [math.floor(w / CLIP_DEG) * CLIP_DEG, math.floor(s / CLIP_DEG) * CLIP_DEG,
            math.ceil(e / CLIP_DEG) * CLIP_DEG, math.ceil(n / CLIP_DEG) * CLIP_DEG]
    out_dir = os.path.join(os.path.dirname(path), "_clips")
    out = os.path.join(out_dir, "{}_{:+.1f}_{:+.1f}_{:+.1f}_{:+.1f}.gpkg".format(
        base[:-4], *cell))
    if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(path):
        return out
    try:
        import pyogrio
        df = pyogrio.read_dataframe(path, bbox=tuple(cell))
        if not len(df):
            return path
        os.makedirs(out_dir, exist_ok=True)
        tmp = out[:-5] + ".tmp.gpkg"
        if os.path.exists(tmp):
            os.remove(tmp)
        pyogrio.write_dataframe(df, tmp, driver="GPKG", promote_to_multi=True)
        os.replace(tmp, out)                       # never a half-written clip
        return out
    except Exception:
        return path


def layer_path(shp_dir: str, kind: str) -> str | None:
    """Return the ``gis_osm_*.shp`` for a layer kind, or None if it is absent."""
    pat = LAYER_GLOB.get(kind)
    if not pat:
        return None
    hits = glob.glob(os.path.join(shp_dir, pat))
    return hits[0] if hits else None
