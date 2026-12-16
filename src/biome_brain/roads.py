"""Road centrelines for vegetation carving, from a pluggable, map-agnostic source.

Roads are NOT tied to one country. Pick a source in the profile:

    sources:
      roads:
        source: tiger                 # tiger | file | overpass
        tiger: {year: 2024, counties: ["06053"]}       # US Census, per county FIPS
        # file: {path: "roads.shp", class_field: fclass, class_map: {...}}
        # (overpass needs nothing; it reuses the live OSM highway fetch)

Every backend is normalised to line features tagged with an OSM-style ``highway``
value, so the exclude/carve width logic (``DEFAULT_ROAD_M`` / ``TRAIL_HIGHWAYS``
in exclude.py) applies unchanged for all sources.

Why not OSM everywhere? Overpass rate-limits bulk queries hard (minutes/query).
  - ``tiger``: US Census TIGER/Line — a free per-county .zip, no API, nationwide.
  - ``file``:  any shapefile/GeoJSON the user supplies — a Geofabrik OSM extract
     (free bulk download for ANY country), national mapping-agency data, etc.
     This is the worldwide path for non-US maps.
  - ``overpass``: live OSM query (works anywhere, but throttled — a last resort).
"""

from __future__ import annotations

import glob
import math
import os
import socket
import zipfile

from . import downloads, net
from .area import TerrainArea

TIGER_URL = ("https://www2.census.gov/geo/tiger/TIGER{year}/ROADS/"
             "tl_{year}_{fips}_roads.zip")

# TIGER MTFCC -> OSM-style highway value. Targets exclude.DEFAULT_ROAD_M /
# TRAIL_HIGHWAYS; anything unmapped falls back to "residential".
MTFCC_HIGHWAY = {
    "S1100": "motorway",     # primary road (interstate / major US highway)
    "S1200": "secondary",    # secondary road (US/state highway, e.g. CA-1 Big Sur)
    "S1400": "residential",  # local neighbourhood / rural road
    "S1500": "track",        # vehicular trail (4WD, unpaved)
    "S1630": "service",      # ramp
    "S1640": "service",      # service drive
    "S1710": "path",         # walkway/pedestrian trail (understory only)
    "S1720": "steps",        # stairway (understory only)
    "S1730": "service",      # alley
    "S1740": "service",      # private/service road
    "S1750": "service",      # private road
    "S1780": "service",      # parking lot road
    "S1820": "cycleway",     # bike path (understory only)
    "S1830": "bridleway",    # bridle path (understory only)
}


def load_roads(profile, area: TerrainArea, *, cache_dir: str | None = None,
               ttl_days: float = 30, use_osm: bool = True, debug: bool = False):
    """Return road LINES (grid CRS, clipped to `area`) with a `highway` column.

    `use_osm` only gates the ``overpass`` backend (tiger/file are local/bulk and
    always load). Returns an empty GeoDataFrame when no roads source is set, the
    AOI has no roads, or the only source is overpass and use_osm is False.
    """
    import geopandas as gpd
    cfg = (profile.sources.get("roads") or {})
    src = cfg.get("source")
    if not src:
        return _empty(area)
    if src == "tiger":
        gdf = _load_tiger(area, cfg.get("tiger") or {}, cache_dir, debug)
    elif src == "file":
        gdf = _load_file(area, cfg.get("file") or {})
    elif src == "geofabrik":
        from . import geofabrik
        shp_dir = geofabrik.ensure_extract(area, cache_dir=cache_dir,
                                           ttl_days=ttl_days, debug=debug)
        shp = geofabrik.layer_path(shp_dir, "roads")
        if not shp:
            return _empty(area)
        gdf = _load_file(area, {"path": shp})         # Geofabrik fclass == OSM vocab
    elif src == "overpass":
        if not use_osm:
            return _empty(area)
        from . import osm
        gdf = osm.fetch_features(area, {"highway": True}, name="highway",
                                 cache_dir=cache_dir, ttl_days=ttl_days,
                                 keep_geom="line")
    else:
        raise ValueError(f"unknown roads.source {src!r} (use tiger|file|geofabrik|overpass)")
    # a bridge with a model of its own lies where the real one does
    from . import bridge_models, bridges, roadsurface
    from .roadlayer import _is_bridge
    drawn = drawn_roads(cfg)
    gdf = without(_finish(gdf, area), drawn)
    gdf = bridge_models.fit_roads(gdf, area, bridges.settings(getattr(profile, "output", None)))
    if bridges.settings(getattr(profile, "output", None)) and "bridge" in gdf.columns \
            and any(_is_bridge(b) for b in gdf["bridge"]):
        # a bridge over a river gets its deck however low it is
        gdf = bridges.mark_water(gdf, bridges.load_water(profile, area, cache_dir=cache_dir,
                                                         ttl_days=ttl_days, use_osm=use_osm))
    # asphalt, gravel or dirt: OSM's surface tag before the rule by class
    gdf = roadsurface.resolve(gdf, area, cfg, cache_dir=cache_dir, ttl_days=ttl_days,
                              use_osm=use_osm, own_tags=src == "overpass")
    from .townstreets import pave_walks           # town profiles: sidewalks
    gdf = pave_walks(gdf, area, getattr(profile, "output", None))
    return with_drawn(gdf, drawn, area)


# --------------------------------------------------------------------------- #
# Roads drawn by hand (sources.roads.drawn)
# --------------------------------------------------------------------------- #
def drawn_roads(cfg) -> list[dict]:
    """sources.roads.drawn, checked: [{highway, line, instead_of, name}]. A road
    OSM has wrong or as an area (a parking strip is mapped by its outline) is
    drawn by its middle line; instead_of names the OSM ways it replaces. highway
    is a class with its surface and width, `service:paved:7`. ValueError says
    what is wrong."""
    from .roadlayer import OSM_ROAD_TAGS, _surface_word, base_class
    out = []
    drawn = (cfg or {}).get("drawn") or []
    if not isinstance(drawn, list):
        raise ValueError("sources.roads.drawn must be a list of roads")
    for i, d in enumerate(drawn):
        at = f"sources.roads.drawn[{i}]"
        if not isinstance(d, dict) or set(d) - {"highway", "line", "instead_of", "name"}:
            raise ValueError(f"{at}: the keys are highway, line, instead_of, name")
        hw = d.get("highway")
        word = hw.split(":") if isinstance(hw, str) else []
        try:
            wide = float(word[2]) if len(word) > 2 else 5.0
        except ValueError:
            wide = 0.0
        if not word or base_class(hw) not in OSM_ROAD_TAGS or len(word) > 3 \
                or (len(word) > 1 and _surface_word(hw)[0] is None) or not 2 <= wide <= 20:
            raise ValueError(f"{at}.highway must be a road class with a surface and a width of 2 to 20 m, "
                             f"as service:paved:7, not {hw!r}")
        line = d.get("line")
        try:
            pts = [(float(e), float(n)) for e, n in line]
        except (TypeError, ValueError):
            pts = []
        if len(pts) < 2 or min(min(p) for p in pts) < 1000 or not all(map(math.isfinite, sum(pts, ()))):
            raise ValueError(f"{at}.line must be two or more [easting, northing] in the map's CRS")
        ids = d.get("instead_of") or []
        if not isinstance(ids, list) or not all(str(v).isdigit() for v in ids):
            raise ValueError(f"{at}.instead_of must be a list of OSM way ids")
        out.append({"highway": hw, "line": pts, "instead_of": {str(v) for v in ids}, "name": d.get("name") or ""})
    return out


def without(gdf, drawn: list[dict]):
    """gdf less the OSM ways that drawn roads replace."""
    gone = set().union(*(d["instead_of"] for d in drawn)) if drawn else set()
    if not gone or "osm_id" not in gdf.columns:
        return gdf
    return gdf[~gdf["osm_id"].astype(str).str.replace(r"\.0$", "", regex=True).isin(gone)].copy()


def with_drawn(gdf, drawn: list[dict], area):
    """gdf with the drawn roads that touch the map."""
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import LineString, box
    here = box(*area.bounds)
    rows = [d for d in drawn if LineString(d["line"]).intersects(here)]
    if not rows:
        return gdf
    new = {"highway": [d["highway"] for d in rows]}
    for k, v in (("bridge", "F"), ("tunnel", "F"), ("oneway", "B"), ("layer", 0), ("osm_id", ""),
                 ("surface_tag", "drawn"), ("surface_from", "drawn")):
        if k in gdf.columns:
            new[k] = [v] * len(rows)
    if "name" in gdf.columns:
        new["name"] = [d["name"] for d in rows]
    add = gpd.GeoDataFrame(new, geometry=[LineString(d["line"]) for d in rows], crs=area.crs)
    return gpd.GeoDataFrame(pd.concat([gdf, add], ignore_index=True), crs=gdf.crs) if len(gdf) else add


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #
def _load_tiger(area, cfg, cache_dir, debug):
    import geopandas as gpd
    import pandas as pd
    year = int(cfg.get("year", 2024))
    counties = cfg.get("counties") or []
    if not counties:
        raise ValueError("roads.tiger needs counties: [FIPS, ...]  e.g. '06053' (Monterey)")
    base = os.path.join(cache_dir or "data", "tiger")
    parts = []
    for fips in counties:
        fips = str(fips).zfill(5)
        shp = _tiger_fetch(base, year, fips, debug)
        g = gpd.read_file(shp)
        keep = [c for c in ("MTFCC", "FULLNAME") if c in g.columns] + ["geometry"]
        g = g[keep].copy()
        g["highway"] = g.get("MTFCC").map(MTFCC_HIGHWAY).fillna("residential") \
            if "MTFCC" in g.columns else "residential"
        parts.append(g)
    return gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=parts[0].crs)


def _tiger_fetch(base, year, fips, debug):
    """Download+extract one county's TIGER roads to its own dir; cached. Returns
    the .shp path. The download is data (read by GDAL), not code."""
    import shutil
    import urllib.request
    d = os.path.join(base, f"{year}_{fips}")
    os.makedirs(d, exist_ok=True)
    found = glob.glob(os.path.join(d, "*.shp"))
    if found:
        return found[0]
    url = TIGER_URL.format(year=year, fips=fips)
    downloads.ask_file(f"TIGER roads of county {fips}", url, d)
    zpath = os.path.join(d, "roads.zip")
    if debug:
        print(f"    tiger: downloading {url}")
    # bound the fetch (connect+read) so a stalled mirror cannot hang a run
    req = urllib.request.Request(url, headers={"User-Agent": "biome-brain"})
    with net.urlopen(req, timeout=120) as r, open(zpath, "wb") as f:
        shutil.copyfileobj(r, f)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(d)
    found = glob.glob(os.path.join(d, "*.shp"))
    if not found:
        raise FileNotFoundError(f"TIGER zip for {fips} had no .shp: {url}")
    return found[0]


def _load_file(area, cfg):
    """Any user shapefile/GeoJSON (Geofabrik OSM extract, national data...).

    class_field (default 'fclass', the Geofabrik road-class column) is copied to
    `highway`. Geofabrik fclass values already match the OSM highway vocabulary;
    for other data pass an explicit class_map {source_value: osm_highway}.
    """
    import geopandas as gpd  # noqa: F401
    path = cfg.get("path")
    if not path:
        raise ValueError("roads.file needs a path")
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"roads.file.path not found: {path}")
    # A multi-layer GeoPackage (e.g. a Geofabrik extract) needs the layer named,
    # or read_file returns the first layer (often points), never the roads.
    layer = cfg.get("layer")
    from shapely.geometry import box
    from .geofabrik import local_clip
    bbox = tuple(area.wgs84_bbox())
    path = local_clip(path, bbox)
    # only the map's window (a regional extract holds a whole state's roads);
    # a GeoSeries carries its CRS, so any file CRS works
    win = gpd.GeoSeries([box(*bbox)], crs="EPSG:4326")
    kw = {"layer": layer} if layer else {}
    try:
        g = gpd.read_file(path, bbox=win, **kw)
    except Exception:                           # a driver without a spatial filter
        g = gpd.read_file(path, **kw)
    cf = cfg.get("class_field", "fclass")
    cmap = cfg.get("class_map")
    if cf in g.columns:
        if cmap:
            g["highway"] = g[cf].map(cmap).fillna("residential")
        else:
            g["highway"] = g[cf].astype(str)   # Geofabrik fclass == OSM vocab
    else:
        g["highway"] = "residential"
    # bridge (Geofabrik: T/F) rides along: guard rails stop at a bridge;
    # oneway (F/T/B): a one-way carriageway gets no centre line (roadlayer)
    # osm_id, name and tag columns: what the road is made of (roadsurface)
    from .roadsurface import TAG_KEYS
    keep = ["highway"] + [c for c in ("bridge", "oneway", "osm_id", "name", *TAG_KEYS)
                          if c in g.columns] + ["geometry"]
    return g[keep].copy()


# --------------------------------------------------------------------------- #
def _empty(area):
    import geopandas as gpd
    return gpd.GeoDataFrame({"geometry": [], "highway": []},
                            geometry="geometry", crs=area.crs)


def _finish(gdf, area):
    """Reproject to the grid CRS, keep only lines, clip to the AOI bbox."""
    import geopandas as gpd
    if gdf is None or len(gdf) == 0:
        return _empty(area)
    g = gdf.to_crs(area.crs) if gdf.crs is not None else gdf.set_crs(area.crs)
    g = g[g.geom_type.isin(["LineString", "MultiLineString"])].copy()
    if "highway" not in g.columns:
        g["highway"] = "residential"
    left, bottom, right, top = area.bounds
    return g.cx[left:right, bottom:top]
