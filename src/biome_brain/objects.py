"""Man-made object export: buildings, fences, walls, power poles and small
sites -> World Editor import CSVs.

Biome Brain does not place objects itself. It writes CSVs that the Biome Brain
Workbench plugin (or Arma Reforger's **Object Import Tool**) reads to drop one
prefab per row, plus GeoJSON of the mapped footprints and lines as durable data.

Sources. Buildings come from **Overture Maps** (OSM + Google + Microsoft + Esri,
merged; needs the optional `duckdb` package) or from OSM. Fences, walls, power
lines and poles, tanks, towers, camp and picnic sites come from OSM (Overpass;
the Geofabrik extract has no fences or power lines). A source that cannot be
reached never empties a class: the last download is used, however old, and
without one the class's CSV is left as it is.

Models. Every row names a real model that ships with the game
(stockmodels.py), chosen here, not at import:
  * a building takes one of its size bucket's models that fits the footprint
    (long side, short side, area, and ground that is level enough under it),
    picked by a hash of its position, so a re-run and a window give the same
    house;
  * fences, walls and guard rails are laid as pieces end to end along the
    line, long pieces on level ground and short ones on slopes;
  * power lines get a pole at each mapped pole and evenly between them.
`prefab_mapping.json` holds the model lists and stays editable: change it and
run `biome-brain objects <bundle>` to re-pick without a new export.

Coordinate handoff (read this before you import):
  * Object X/Z are Enfusion **world metres** from the map's south-west corner
    (``area.sw_origin``), with +X east and +Z north. Set your terrain origin to
    that same corner, or add the offset on import. The CSV carries no CRS, so
    this alignment is on you.
  * Y is sampled from the build DEM as a best effort. The plugin snaps every
    object to the terrain; with the Object Import Tool use terrain snapping.
  * Yaw is a compass bearing in degrees, clockwise from north (+Z): at yaw 0 a
    model's +Z points north and its +X east. A building's long side follows
    the footprint's longest wall. A row's X/Z is the model's pivot, which for
    some houses is not its middle (stockmodels.py holds the offsets).

Nothing here writes Enfusion `.ent` text. The one `.layer` it can write is
`powerlines.layer` (splines for the game's power line generator), and only
when a profile sets `output.objects.power_wires: true`. That route is a trial:
the build script does not import the file yet, so the lines then have no
poles until someone drags the generator onto each spline in the World Editor.
"""
from __future__ import annotations

import json
import math
import os
import zlib

from . import stockmodels

# Footprint-area buckets (m^2) -> a prefab key. Order matters: first match wins.
SIZE_BUCKETS = [
    (80.0, "shed"),      # outbuilding / garage
    (300.0, "small"),    # house
    (1000.0, "medium"),  # large house / small commercial
    (float("inf"), "large"),  # warehouse / industrial
]

# --- building fit ----------------------------------------------------------
MIN_FOOTPRINT_M2 = 4.0        # smaller outlines (a tank, a kiosk roof) are left out
FIT_GROW = 1.2                # a model may be this much longer or wider than
FIT_PAD_M = 1.0               # its footprint, plus this (roof overhang)
FIT_MIN_FILL = 0.45           # and must cover at least this share of its area
FIT_CHOICES = 5               # the hash picks among this many closest in area
# Ground under the model may rise this much end to end. The plugin seats a
# building halfway down its slope, so a long model on a hillside is buried
# uphill; past this a smaller model is taken.
RELIEF_MAX_M = 1.5
RELIEF_HARD_M = 3.0
# An untagged footprint of house size is a house for this share of positions;
# the rest become sheds, garages and barns (a furnished house is 70-350
# entities for every client, an outbuilding 1-40).
HOUSE_SHARE = 0.6
HOUSE_AREA_M2 = (45.0, 450.0)
HOUSE_TAGS = frozenset({"house", "residential", "cabin", "detached", "bungalow",
                        "hut", "farm", "semidetached_house", "static_caravan"})
OUTBUILDING_TAGS = frozenset({"garage", "garages", "shed", "barn", "farm_auxiliary",
                              "greenhouse", "roof", "service", "toilets", "carport",
                              "stable", "cowshed", "sty", "warehouse", "industrial",
                              "hangar", "storage_tank", "kiosk", "guardhouse"})
# Entities nested in all buildings together (doors, windows, furniture). Over
# it, the houses with the most give way to plainer models, then the smallest
# outbuildings are left out. `output.objects.building_entity_budget` changes it.
BUILDING_ENTITY_BUDGET = 60000

# --- pieces along a line -----------------------------------------------------
CORNER_DEG = 20.0             # a sharper turn starts a new straight run
MIN_RUN_M = 1.5               # shorter runs are left out
RUN_END_GAP_M = 0.3           # a longer gap at a run's end gets one more piece
FENCE_MAX = 6000              # pieces per map; the fences farthest from any
WALL_MAX = 1500               # building go first
POLE_MAX = 1500
POLE_ON_LINE_M = 2.0          # a mapped pole this close to a line belongs to it
SITE_MAX = 500
CAMP_SET_M2 = 600.0           # one table and fireplace per this much camp ground
CAMP_SET_MAX = 10

MAPPING_FILE = "prefab_mapping.json"
# The built-in mapping as it was when MAPPING_FILE was written. An entry of
# MAPPING_FILE that differs from it is the user's (or the profile's) and is
# kept; one that matches follows the built-in mapping when that changes.
MAPPING_DEFAULTS_FILE = "prefab_mapping.defaults.json"
# keys of older exports -> today's
MAPPING_ALIASES = {"powerline": "power_pole", "powertower": "power_tower"}

SITE_TAGS = {"man_made": ["storage_tank", "water_tower", "lighthouse", "tower", "mast"],
             "tourism": ["camp_site", "picnic_site"],
             "amenity": ["toilets"],
             "leisure": ["picnic_table"],
             "barrier": ["guard_rail"]}
# structures that stand in for the building outline mapped under them
SITE_STRUCTURES = frozenset({"lighthouse", "water_tower", "storage_tank", "mast"})
# Geofabrik points of interest (fclass) -> site kind, when Overpass is down
_GF_SITES = {"tower": "mast", "comms_tower": "mast", "water_tower": "water_tower",
             "lighthouse": "lighthouse", "camp_site": "camp_site",
             "picnic_site": "picnic_site", "toilet": "toilet"}


def default_mapping() -> dict:
    """The built-in prefab mapping: every class filled with models that ship
    with the game (stockmodels.py)."""
    def pieces(rows, tol, cap, **more):
        e = {"prefab": [p for p, _l in rows], "lengths_m": [l for _p, l in rows],
             "slope_tol_m": tol, "yaw_offset": 270.0, "scale": 1.0, "max": cap}
        e.update(more)
        return e

    m = {
        "_settings": {"power_wires": False,
                      "building_entity_budget": BUILDING_ENTITY_BUDGET},
        "_note": ("Models per class, all from the game. \"prefab\" is one resource "
                  "name ('{GUID}Prefabs/.../Name.et') or a list to choose from. "
                  "Buildings: the list of a size bucket (and of the smaller "
                  "buckets) is fitted to each footprint. Fences, walls, guard "
                  "rails: pieces laid end to end, \"lengths_m\" gives each "
                  "piece's length (or \"spacing_m\" for one piece), and a piece "
                  "longer than the shortest is used only where the ground rises "
                  "under \"slope_tol_m\" along it; \"max\" caps the pieces per "
                  "map (0 turns the class off). yaw_offset is added to the "
                  "bearing, in degrees. _settings: power_wires true is a trial: "
                  "it writes powerlines.layer (splines for the game's power line "
                  "generator, which sets poles and wires) instead of pole rows, "
                  "and the build script does not import that file yet; "
                  "building_entity_budget caps the doors, "
                  "windows and furniture inside all buildings together. After "
                  "editing, run: biome-brain objects <bundle>"),
    }
    # Buildings: models per footprint-area bucket.
    for _hi, key in SIZE_BUCKETS:
        m[key] = {"prefab": stockmodels.buildings_for(key, SIZE_BUCKETS),
                  "yaw_offset": 0.0, "scale": 1.0}
    m["fence"] = pieces(stockmodels.FENCE_PIECES, 0.3, FENCE_MAX)
    m["wall"] = pieces(stockmodels.WALL_PIECES, 0.3, WALL_MAX)
    # Guard rails (guardrails.py): where a main road has a drop of drop_m
    # beside it. Bohemia's own Everon barrier is stockmodels.GUARDRAIL_ALT.
    m["guardrail"] = pieces(stockmodels.GUARDRAIL_PIECES, 0.25, 3000, drop_m=3.0)
    # Power: a pole at each mapped pole and every spacing_m between them.
    for key, (pole, spacing, gen) in stockmodels.POWER.items():
        m[key] = {"prefab": pole, "spacing_m": spacing, "yaw_offset": 0.0,
                  "scale": 1.0, "wire_generator": gen}
    # Single structures and camp furniture (objects/sites.csv).
    for key, res in stockmodels.SITES.items():
        m[key] = {"prefab": res, "yaw_offset": 0.0, "scale": 1.0}
    # Scrub bushes (objects/scrub.csv): three looks, mixed by features.SCRUB_BUSHES.
    # Chaparral and coastal sage scrub: big mounded bushes (features.CHAPARRAL_BUSHES).
    # River boulders (objects/rocks.csv): roadlayer.RIVER_ROCKS. A PLACEHOLDER
    # here means "the plugin's own tested model" (BB_Features.c).
    for key in ("bush_a", "bush_b", "bush_c", "chaparral_a", "chaparral_b",
                "chaparral_c", "rock_a", "rock_b", "rock_c"):
        m[key] = {"prefab": f"PLACEHOLDER_{key.upper()}", "yaw_offset": 0.0, "scale": 1.0}
    return m


DEFAULT_MAPPING = default_mapping()

# Default Overture release. Update when a newer release ships; the loader prints
# a clear error (and falls back to OSM) if the path is gone.
OVERTURE_RELEASE = "2026-11-18.0"


def _bucket_for(area_m2: float) -> str:
    for threshold, key in SIZE_BUCKETS:
        if area_m2 <= threshold:
            return key
    return SIZE_BUCKETS[-1][1]


def _hash(easting: float, northing: float, salt: str = "") -> int:
    """A stable number for a place on the ground (grid metres), so a window and
    the full map make the same choice there."""
    return zlib.crc32(f"{round(easting)}:{round(northing)}{salt}".encode())


def _is_placeholder(prefab) -> bool:
    return isinstance(prefab, str) and prefab.startswith("PLACEHOLDER")


def _models(entry) -> list[str]:
    """The model names of a mapping entry: "prefab" may be a string or a list."""
    p = (entry or {}).get("prefab")
    if isinstance(p, str):
        return [p] if p else []
    return [str(v) for v in (p or []) if v]


def _footprint_dims(poly):
    """(long side m, short side m, bearing of the long side) of a footprint's
    minimum rotated rectangle. Bearing is degrees clockwise from north (+Z), 0-180;
    the rectangle tracks the dominant axis of L-shapes and noisy outlines."""
    try:
        mrr = poly.minimum_rotated_rectangle
        xs, ys = mrr.exterior.coords.xy
    except Exception:
        return 0.0, 0.0, 0.0
    edges = []
    # the rectangle has 5 coords (closed ring); walk its 4 edges
    for i in range(len(xs) - 1):
        dx = xs[i + 1] - xs[i]   # easting delta
        dy = ys[i + 1] - ys[i]   # northing delta
        # bearing clockwise from north (+Z=north, +X=east)
        edges.append((math.hypot(dx, dy), math.degrees(math.atan2(dx, dy))))
    if not edges:
        return 0.0, 0.0, 0.0
    long_m, ang = max(edges, key=lambda e: e[0])
    # a wall has no front end: 0-180, whichever way the outline was drawn
    return long_m, min(e[0] for e in edges), round(ang, 6) % 180.0


def _longest_wall_yaw(poly) -> float:
    """Bearing (deg, clockwise from north/+Z) of the footprint's longest edge."""
    return _footprint_dims(poly)[2]


def _dem_height(reg, area, easting: float, northing: float) -> float:
    """Best-effort DEM elevation at a projected point. 0.0 if out of range."""
    dem = reg.get("dem")
    if dem is None:
        return 0.0
    try:
        inv = ~area.transform
        col, row = inv * (easting, northing)
        r, c = int(row), int(col)
        if 0 <= r < dem.shape[0] and 0 <= c < dem.shape[1]:
            v = float(dem[r, c])
            if math.isfinite(v):
                return v
    except Exception:
        pass
    return 0.0


def _on_map(area, easting: float, northing: float) -> bool:
    """True if a point lies on the map. OSM features are fetched by a lat/lon
    box that is larger than the UTM map square, and an object past the edge has
    no terrain under it: Workbench drops it to a bogus height."""
    left, bottom, right, top = area.bounds
    return left <= easting <= right and bottom <= northing <= top


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------
def _read_json(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def resolve_mapping(out_dir, profile_mapping=None) -> dict:
    """The mapping for an export into out_dir: the built-in models, then the
    entries the user changed in out_dir's prefab_mapping.json, then the
    profile's `output.objects.mapping`.

    A file entry counts as changed when it differs from the built-in mapping
    the file was written with (MAPPING_DEFAULTS_FILE). A file from before that
    snapshot existed: an entry is changed when its prefab is filled in."""
    mapping = default_mapping()
    old = _read_json(os.path.join(out_dir, MAPPING_FILE))
    snap = _read_json(os.path.join(out_dir, MAPPING_DEFAULTS_FILE))
    for key, value in ((old or {}).get("_settings") or {}).items():
        if snap is None or value != (snap.get("_settings") or {}).get(key):
            mapping["_settings"][key] = value
    for key, entry in (old or {}).items():
        if key.startswith("_") or not isinstance(entry, dict):
            continue
        if snap is not None:
            changed = entry != snap.get(key)
        else:
            changed = bool(_models(entry)) and not _is_placeholder(_models(entry)[0])
        if changed:
            mapping[MAPPING_ALIASES.get(key, key)] = dict(entry)
    for key, entry in (profile_mapping or {}).items():
        if isinstance(entry, dict):
            mapping[MAPPING_ALIASES.get(key, key)] = dict(entry)
    return mapping


def write_mapping(mapping, path):
    """Write the editable prefab mapping, and beside it the built-in mapping of
    this version (see MAPPING_DEFAULTS_FILE)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(mapping, f, indent=2)
    with open(os.path.join(os.path.dirname(path) or ".", MAPPING_DEFAULTS_FILE), "w") as f:
        json.dump(default_mapping(), f, indent=2)
    return path


def ensure_mapping(out_dir) -> dict:
    """resolve_mapping(out_dir), written to out_dir when it has no mapping file
    yet (the Workbench plugin imports no CSV without one)."""
    mapping = resolve_mapping(out_dir)
    path = os.path.join(out_dir, MAPPING_FILE)
    if not os.path.exists(path):
        write_mapping(mapping, path)
    return mapping


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------
def _fetch_osm(area, tags, name, *, cache_dir=None, ttl_days=30.0, keep_geom=None,
               use_osm=True):
    """OSM features for a tag filter (grid CRS; may be empty), or None when
    they could not be had: Overpass failed and nothing was ever cached.

    An Overpass failure falls back to the last download, however old: an old
    fence is better than no fence. With use_osm off nothing is fetched or read."""
    from . import osm
    if not use_osm:
        return osm._postprocess(None, area, keep_geom)
    try:
        return osm.fetch_features(area, tags, name=name, cache_dir=cache_dir,
                                  ttl_days=ttl_days, keep_geom=keep_geom)
    except Exception as e:
        why = str(e)[:160]
    cache = osm._cache_path(cache_dir, name, area, tags) if cache_dir else None
    if cache and os.path.exists(cache):
        import geopandas as gpd
        print(f"  objects: could not download '{name}' from OpenStreetMap; "
              f"using the copy saved earlier ({os.path.basename(cache)})")
        return osm._postprocess(gpd.read_file(cache), area, keep_geom)
    if cache and os.path.exists(cache + ".none"):
        return osm._postprocess(None, area, keep_geom)
    print(f"  objects: could not download '{name}' from OpenStreetMap ({why})")
    return None


def _extract_shp(shp_dir, pattern):
    import glob
    hits = glob.glob(os.path.join(shp_dir, pattern)) if shp_dir else []
    return hits[0] if hits else None


def _osm_cache_fresh(area, tags, name, cache_dir, ttl_days) -> bool:
    from . import osm
    return bool(cache_dir) and osm._fresh(osm._cache_path(cache_dir, name, area, tags), ttl_days)


def _load_osm_buildings(area, *, cache_dir=None, ttl_days=30.0, shp_dir=None,
                        use_osm=True):
    """OSM building polygons in the grid CRS (may be empty; None = no source).

    As features._fetch does: a fresh Overpass cache first (a map built before
    keeps its input), then the Geofabrik extract when the profile uses one,
    else live Overpass."""
    from . import osm
    tags = {"building": True}
    shp = _extract_shp(shp_dir, "gis_osm_buildings_a_*.shp")
    if use_osm and shp and not _osm_cache_fresh(area, tags, "buildings", cache_dir, ttl_days):
        try:
            g = osm.load_features_file(area, shp, keep_geom="polygon")
            if "type" in g.columns:              # Geofabrik's building=* value
                g = g.assign(building=g["type"])
            return g
        except Exception as e:
            print(f"  objects: could not read buildings from the Geofabrik extract "
                  f"({type(e).__name__}); using Overpass")
    return _fetch_osm(area, tags, "buildings", cache_dir=cache_dir, ttl_days=ttl_days,
                      keep_geom="polygon", use_osm=use_osm)


def _col_eq(gdf, col, value):
    """Rows where an OSM column equals a value (robust to a missing column)."""
    if col in getattr(gdf, "columns", []):
        return gdf[gdf[col] == value]
    return gdf.iloc[0:0]


def _load_overture_buildings(area, *, release=OVERTURE_RELEASE, debug=False):
    """Overture building polygons in the grid CRS, or None if unavailable.

    Needs the optional `duckdb` package and network access. Returns None on any
    failure so the caller can fall back to OSM."""
    try:
        import duckdb  # noqa: F401
    except Exception:
        if debug:
            print("    overture: duckdb not installed -> falling back to OSM")
        return None
    try:
        import geopandas as gpd
        from shapely import wkb

        w, s, e, n = area.wgs84_bbox()
        con = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs;")
        con.execute("SET s3_region='us-west-2';")
        path = (f"s3://overturemaps-us-west-2/release/{release}/"
                "theme=buildings/type=building/*")
        # Overture buildings carry a bbox struct for cheap spatial pruning.
        rows = con.execute(
            "SELECT ST_AsWKB(geometry) AS g, \"class\" AS c "
            "FROM read_parquet(?, hive_partitioning=1) "
            "WHERE bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?",
            [path, e, w, n, s],
        ).fetchall()
        if not rows:
            return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326").to_crs(area.crs)
        geoms = [wkb.loads(bytes(r[0])) for r in rows]
        gdf = gpd.GeoDataFrame({"building": [r[1] for r in rows]}, geometry=geoms,
                               crs="EPSG:4326").to_crs(area.crs)
        # clip to the grid bounds
        left, bottom, right, top = area.bounds
        return gdf.cx[left:right, bottom:top]
    except Exception as exc:
        if debug:
            print(f"    overture: query failed ({exc}) -> falling back to OSM")
        return None


def load_building_footprints(area, *, source="auto", cache_dir=None,
                             ttl_days=30.0, debug=False, shp_dir=None,
                             use_osm=True, used=None):
    """Return building footprint polygons (grid CRS) from the chosen source,
    with the mapped building type in a `building` column where known.

    source: 'osm', 'overture' (Overture only, may be empty), or 'auto'
    (Overture if it works, else OSM). None when OSM was asked for and could
    not be read. `used` (a list) gets the source that answered."""
    import geopandas as gpd

    def note(name):
        if used is not None:
            used.append(name)

    if source != "osm":
        ov = _load_overture_buildings(area, debug=debug)
        if source == "overture":
            note("overture")
            return ov if ov is not None else gpd.GeoDataFrame(geometry=[], crs=area.crs)
        if ov is not None and len(ov):
            note("overture")
            return ov
    note("osm")
    return _load_osm_buildings(area, cache_dir=cache_dir, ttl_days=ttl_days,
                               shp_dir=shp_dir, use_osm=use_osm)


def _tag(row, col):
    """An OSM tag of a row as a clean string, or None (NaN, blank, no column)."""
    v = row.get(col) if hasattr(row, "get") else None
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    s = str(v).strip()
    return s or None


def _site_kind(row):
    """The site kind of an OSM row (see SITE_TAGS), or None for one we leave."""
    mm = _tag(row, "man_made")
    if mm in ("storage_tank", "water_tower", "lighthouse"):
        return mm
    if mm == "mast":
        return "mast"
    if mm == "tower":
        # a radio tower or an untyped one; lookouts, bell towers and the like
        # have no fitting model
        return "mast" if _tag(row, "tower:type") in (None, "communication") else None
    if _tag(row, "barrier") == "guard_rail":
        return "guard_rail"
    if _tag(row, "amenity") == "toilets":
        return "toilet"
    if _tag(row, "leisure") == "picnic_table":
        return "picnic_table"
    t = _tag(row, "tourism")
    return t if t in ("camp_site", "picnic_site") else None


def _kinds_frame(gdf, kinds, area):
    """geometry + `kind`, dropping rows whose kind is None."""
    import geopandas as gpd
    geoms = list(gdf.geometry) if gdf is not None else []
    rows = [(g, k) for g, k in zip(geoms, kinds) if k is not None and g is not None]
    return gpd.GeoDataFrame({"kind": [k for _g, k in rows]},
                            geometry=[g for g, _k in rows], crs=area.crs)


def _load_sites(area, *, cache_dir=None, ttl_days=30.0, shp_dir=None, use_osm=True):
    """Mapped single structures, camp and picnic sites and guard rails as
    geometry + `kind` (grid CRS), or None when no source answered.

    Overpass (only it has tanks, picnic tables and guard rails), else its last
    download, else the Geofabrik extract's points of interest."""
    from . import osm
    g = _fetch_osm(area, SITE_TAGS, "sites", cache_dir=cache_dir, ttl_days=ttl_days,
                   use_osm=use_osm)
    if g is not None:
        return _kinds_frame(g, [_site_kind(r) for _, r in g.iterrows()], area)
    parts = []
    for pattern in ("gis_osm_pois_free_*.shp", "gis_osm_pois_a_free_*.shp"):
        shp = _extract_shp(shp_dir, pattern)
        if not shp:
            continue
        try:
            p = osm.load_features_file(area, shp, keep_geom=None)
        except Exception:
            continue
        if "fclass" in p.columns:
            parts.append(_kinds_frame(p, [_GF_SITES.get(c) for c in p["fclass"]], area))
    if not parts:
        return None
    import geopandas as gpd
    import pandas as pd
    print("  objects: sites come from the Geofabrik extract instead (it has no "
          "tanks, picnic tables or mapped guard rails)")
    return gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=area.crs)


# ---------------------------------------------------------------------------
# Buildings
# ---------------------------------------------------------------------------
def _house_tag(tag):
    """True for a dwelling tag, False for an outbuilding tag, None if unknown."""
    t = (tag or "").strip().lower()
    if t in HOUSE_TAGS:
        return True
    if t in OUTBUILDING_TAGS:
        return False
    return None


def _candidates(mapping, bucket):
    """The models a footprint of `bucket` may take: its bucket's list and the
    smaller buckets' lists. Each is a dict: prefab, long, short, axis, ox, oz,
    nested, house (None = either), yaw_offset, scale. A model stockmodels.py
    does not know has no size: it fits everything."""
    out, seen = [], set()
    for _hi, key in SIZE_BUCKETS:
        entry = mapping.get(key) or {}
        for prefab in _models(entry) or [f"PLACEHOLDER_{key.upper()}"]:
            if prefab in seen:
                continue
            seen.add(prefab)
            info = stockmodels.BUILDING_MODELS.get(prefab)
            c = dict(info) if info else {"long": None, "short": None, "axis": None,
                                         "ox": 0.0, "oz": 0.0, "nested": 1, "house": None}
            c.update(prefab=prefab, yaw_offset=float(entry.get("yaw_offset", 0.0)),
                     scale=float(entry.get("scale", 1.0)))
            out.append(c)
        if key == bucket:
            break
    return out


def _relief(reg, area, easting, northing, bearing, long_m, short_m) -> float:
    """How much the ground rises under a long_m x short_m rectangle centred on
    a point, its long side on `bearing`: highest minus lowest of a 3 x 3 grid."""
    if reg.get("dem") is None:
        return 0.0
    b = math.radians(bearing)
    ux, uy = math.sin(b), math.cos(b)          # along the long side
    vx, vy = uy, -ux                           # across it
    hs = []
    for a in (-0.5, 0.0, 0.5):
        for c in (-0.5, 0.0, 0.5):
            hs.append(_dem_height(reg, area, easting + a * long_m * ux + c * short_m * vx,
                                  northing + a * long_m * uy + c * short_m * vy))
    return max(hs) - min(hs)


def pick_building(long_m, short_m, area_m2, cands, hv, want_house, relief=None,
                  lean=False):
    """Choose one of `cands` (see _candidates) for a footprint.

    A model fits when it is no more than FIT_GROW (+ FIT_PAD_M) longer or wider
    than the footprint and the ground under it rises no more than
    RELIEF_MAX_M (`relief(long, short)` gives the rise). Of those, the ones
    covering at least FIT_MIN_FILL of the footprint are kept, then houses or
    outbuildings as wanted, and the hash `hv` picks among the FIT_CHOICES
    closest in area. `lean` takes the fewest nested entities instead."""
    def size(c):
        return (c["long"] * c["short"]) if c["long"] else area_m2

    def dims(c):
        return (c["long"], c["short"]) if c["long"] else (long_m, short_m)

    ok = [c for c in cands if c["long"] is None
          or (c["long"] <= long_m * FIT_GROW + FIT_PAD_M
              and c["short"] <= short_m * FIT_GROW + FIT_PAD_M)]
    if not ok:
        ok = [min(cands, key=size)]
    rise = {}
    if relief is not None:
        rise = {id(c): relief(*dims(c)) for c in ok}
        # never a model on ground this steep under it, unless nothing else fits
        ok = ([c for c in ok if rise[id(c)] <= RELIEF_HARD_M]
              or [min(ok, key=lambda c: (rise[id(c)], size(c)))])
    good = [c for c in ok if size(c) >= FIT_MIN_FILL * area_m2]
    if not good:
        big = max(size(c) for c in ok)
        good = [c for c in ok if size(c) >= 0.8 * big]
    if lean:
        return min(good, key=lambda c: (c["nested"], rise.get(id(c), 0.0) > RELIEF_MAX_M,
                                        abs(math.log(size(c) / area_m2))))
    houses = [c for c in good if c["house"] is not False]
    others = [c for c in good if c["house"] is not True]
    pool = (houses or others) if want_house else (others or houses)
    if rise:
        # the ones that sit level; on a slope, the one with the least rise
        pool = ([c for c in pool if rise[id(c)] <= RELIEF_MAX_M]
                or [min(pool, key=lambda c: (rise[id(c)], -size(c)))])
    pool = sorted(pool, key=lambda c: abs(math.log(size(c) / area_m2)))[:FIT_CHOICES]
    return pool[(hv >> 8) % len(pool)]


def _building_row(fp, c, area, reg):
    """The CSV row of footprint `fp` (see building_instances) as model `c`."""
    left, bottom, _right, _top = area.bounds
    flip = 180.0 if (fp["hash"] >> 16) & 1 else 0.0
    if c["axis"] is None:
        # a model we know nothing about: its long side is taken to lie as the
        # mapping's yaw_offset says, pivot in the middle
        yaw = fp["bearing"] + c["yaw_offset"] * (not _is_placeholder(c["prefab"]))
    else:
        # at yaw 0 a model's +Z points north and +X east
        yaw = fp["bearing"] + (270.0 if c["axis"] == "x" else 0.0) + flip + c["yaw_offset"]
    yaw %= 360.0
    # shift the pivot so the model's middle lands on the footprint's
    r = math.radians(yaw)
    easting = fp["e"] - (c["ox"] * math.cos(r) + c["oz"] * math.sin(r))
    northing = fp["n"] - (-c["ox"] * math.sin(r) + c["oz"] * math.cos(r))
    return {
        "prefab": c["prefab"], "kind": "building",
        "x": easting - left,              # +X east from SW corner
        "z": northing - bottom,           # +Z north from SW corner
        "y": _dem_height(reg, area, easting, northing),
        "yaw": yaw, "scale": c["scale"],
        "area_m2": fp["area_m2"], "bucket": fp["bucket"],
        "model": stockmodels.short_name(c["prefab"]),
        "long_m": c["long"] or fp["long_m"], "short_m": c["short"] or fp["short_m"],
        "bearing": fp["bearing"], "centre": (fp["e"], fp["n"]),
        "nested": c["nested"], "house": c["house"], "poly": fp["poly"],
    }


def building_instances(gdf, area, reg, mapping=None, *, budget=None, exclude=None,
                       dropped=None):
    """Turn footprint polygons into placeable instances, one model each.

    Returns a list of dicts: prefab, x, y, z (Enfusion world metres; the model's
    pivot), yaw (deg), scale, area_m2, bucket, model, nested, poly (the
    footprint). Left out, and counted in `dropped` (a dict): footprints off the
    map, under MIN_FOOTPRINT_M2, or touching an `exclude` geometry (a structure
    placed from sites.csv), and outbuildings over the entity `budget`."""
    mapping = mapping or DEFAULT_MAPPING
    budget = BUILDING_ENTITY_BUDGET if budget is None else budget
    dropped = {} if dropped is None else dropped
    fps = []
    if gdf is None or len(gdf) == 0:
        return []
    tags = list(gdf["building"]) if "building" in gdf.columns else [None] * len(gdf)
    for geom, tag in zip(gdf.geometry, tags):
        if geom is None or geom.is_empty:
            continue
        # a MultiPolygon footprint -> use each part
        parts = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        for poly in parts:
            if poly.geom_type != "Polygon" or poly.area <= 0:
                continue
            c = poly.centroid
            if not _on_map(area, c.x, c.y):
                continue
            area_m2 = float(poly.area)   # grid CRS is metric
            if area_m2 < MIN_FOOTPRINT_M2:
                dropped["tiny"] = dropped.get("tiny", 0) + 1
                continue
            if exclude is not None and poly.intersects(exclude):
                dropped["under_a_site"] = dropped.get("under_a_site", 0) + 1
                continue
            long_m, short_m, bearing = _footprint_dims(poly)
            hv = _hash(c.x, c.y)
            house = _house_tag(tag if isinstance(tag, str) else None)
            if house is None:
                house = (hv % 100 < HOUSE_SHARE * 100
                         and HOUSE_AREA_M2[0] <= area_m2 <= HOUSE_AREA_M2[1])
            fps.append({"poly": poly, "e": c.x, "n": c.y, "area_m2": area_m2,
                        "bucket": _bucket_for(area_m2), "long_m": long_m,
                        "short_m": short_m, "bearing": bearing, "hash": hv,
                        "want_house": house})

    cands = {key: _candidates(mapping, key) for _hi, key in SIZE_BUCKETS}

    def choose(fp, lean=False):
        return pick_building(
            fp["long_m"], fp["short_m"], fp["area_m2"], cands[fp["bucket"]], fp["hash"],
            fp["want_house"], lean=lean,
            relief=lambda lg, sh: _relief(reg, area, fp["e"], fp["n"], fp["bearing"], lg, sh))

    picks = [choose(fp) for fp in fps]
    total = sum(c["nested"] for c in picks)
    if total > budget:
        # the models with the most inside them give way first
        for i in sorted(range(len(fps)), key=lambda i: (-picks[i]["nested"], fps[i]["hash"])):
            if total <= budget:
                break
            lean = choose(fps[i], lean=True)
            total += lean["nested"] - picks[i]["nested"]
            picks[i] = lean
    keep = [True] * len(fps)
    if total > budget:
        for i in sorted(range(len(fps)), key=lambda i: (fps[i]["area_m2"], fps[i]["hash"])):
            if total <= budget:
                break
            keep[i] = False
            total -= picks[i]["nested"]
            dropped["over_budget"] = dropped.get("over_budget", 0) + 1

    out = []
    for fp, c, k in zip(fps, picks, keep):
        if not k:
            continue
        row = _building_row(fp, c, area, reg)
        left, bottom, _r, _t = area.bounds
        if not _on_map(area, row["x"] + left, row["z"] + bottom):
            dropped["off_map"] = dropped.get("off_map", 0) + 1
            continue
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# Pieces along a line (fences, walls, guard rails)
# ---------------------------------------------------------------------------
def _bearing(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


def _runs(pts, corner_deg):
    """Split a polyline [(e, n, ...), ...] where it turns more than corner_deg."""
    pts = [p for i, p in enumerate(pts)
           if i == 0 or math.hypot(p[0] - pts[i - 1][0], p[1] - pts[i - 1][1]) > 1e-6]
    if len(pts) < 2:
        return []
    runs, cur = [], [pts[0], pts[1]]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        turn = abs((_bearing(c[0] - b[0], c[1] - b[1])
                    - _bearing(b[0] - a[0], b[1] - a[1]) + 180.0) % 360.0 - 180.0)
        if turn > corner_deg:
            runs.append(cur)
            cur = [b]
        cur.append(c)
    runs.append(cur)
    return runs


def walk_pieces(pts, lengths, *, height_at=None, tol=None, max_sag=None,
                corner_deg=CORNER_DEG, min_run=MIN_RUN_M):
    """Lay pieces of the given lengths end to end along a polyline.

    pts: [(easting, northing), ...] or, with a height per vertex, [(e, n, h), ...].
    Returns [(easting, northing, bearing, length)]: where each piece starts
    (its pivot), the bearing it runs on, and which length it is.

    The line is split into straight runs at turns over corner_deg. Along a
    run, each piece is the longest that still fits before the run's end, whose
    far end is within `tol` metres of its start in height (the importer cannot
    tilt a piece, so a long one would hang in the air or dig in on a slope)
    and that strays no more than `max_sag` from a bending line; otherwise the
    shortest. A gap left at the run's end is closed by one more shortest piece
    laid back from the end, so nothing pokes past a corner. A run shorter than
    the shortest piece gets one, centred; runs under min_run get none."""
    import numpy as np
    order = sorted({float(v) for v in lengths if v and v > 0}, reverse=True)
    if not order:
        return []
    shortest = order[-1]
    out = []
    for run in _runs(pts, corner_deg):
        xy = np.asarray([(p[0], p[1]) for p in run], float)
        seg = np.hypot(np.diff(xy[:, 0]), np.diff(xy[:, 1]))
        s = np.concatenate([[0.0], np.cumsum(seg)])
        total = float(s[-1])
        if total < min_run:
            continue
        hv = np.asarray([p[2] for p in run], float) if len(run[0]) > 2 else None

        def at(d):
            return float(np.interp(d, s, xy[:, 0])), float(np.interp(d, s, xy[:, 1]))

        def height(d):
            if hv is not None:
                return float(np.interp(d, s, hv))
            return height_at(*at(d)) if height_at else 0.0

        def fits(d, ln):
            if tol is not None and abs(height(d + ln) - height(d)) > tol:
                return False
            if max_sag is not None:
                (ax, ay), (bx, by) = at(d), at(d + ln)
                inside = (s > d) & (s < d + ln)
                if inside.any():
                    px, py = xy[inside, 0] - ax, xy[inside, 1] - ay
                    off = np.abs(px * (by - ay) - py * (bx - ax)) / max(ln, 1e-6)
                    if off.max() > max_sag:
                        return False
            return True

        def emit(d, ln):
            (ax, ay), (bx, by) = at(d), at(min(d + ln, total))
            out.append((ax, ay, _bearing(bx - ax, by - ay), ln))

        if total < shortest:
            (ax, ay), (bx, by) = at(0.0), at(total)
            brg = _bearing(bx - ax, by - ay)
            back = (shortest - total) / 2.0
            r = math.radians(brg)
            out.append((ax - back * math.sin(r), ay - back * math.cos(r), brg, shortest))
            continue
        d = 0.0
        while total - d >= shortest - 1e-6:
            for ln in order:
                if d + ln > total + 0.01:
                    continue
                if ln == shortest or fits(d, ln):
                    emit(d, ln)
                    d += ln
                    break
        if total - d > RUN_END_GAP_M:
            emit(total - shortest, shortest)
    return out


def _lines_of(geom):
    """The LineStrings of a geometry. A closed barrier that came as an area
    gives its outline."""
    from shapely.geometry import LineString
    if geom is None or geom.is_empty:
        return []
    t = geom.geom_type
    if t == "LineString":
        return [geom]
    if t == "Polygon":
        return [LineString(geom.exterior.coords)]
    if hasattr(geom, "geoms"):
        return [ln for g in geom.geoms for ln in _lines_of(g)]
    return []


def _entry_pieces(entry, default_len=3.0):
    """[(prefab, length m)] of a line class's mapping entry: "prefab" (one or a
    list) with "lengths_m" (one per prefab), or "spacing_m" for all of them."""
    models = _models(entry)
    lengths = (entry or {}).get("lengths_m")
    if not isinstance(lengths, (list, tuple)) or len(lengths) != len(models):
        lengths = [float((entry or {}).get("spacing_m", default_len) or default_len)] * len(models)
    return [(p, float(ln)) for p, ln in zip(models, lengths) if float(ln) > 0]


def piece_rows(pieces, entry, kind, area, reg, *, heights=False):
    """CSV rows for walk_pieces() output: the model of each piece's length
    (the hash picks among look-alikes), yaw = bearing + the entry's yaw_offset."""
    left, bottom, _r, _t = area.bounds
    by_len = {}
    for prefab, ln in _entry_pieces(entry):
        by_len.setdefault(ln, []).append(prefab)
    yaw_off = float((entry or {}).get("yaw_offset", 0.0))
    scale = float((entry or {}).get("scale", 1.0))
    rows = []
    for e, n, brg, ln in pieces:
        if not _on_map(area, e, n):
            continue
        opts = by_len[ln]
        prefab = opts[_hash(e, n) % len(opts)]
        rows.append({"prefab": prefab, "kind": kind, "x": e - left, "z": n - bottom,
                     "y": _dem_height(reg, area, e, n),
                     "yaw": (brg + yaw_off * (not _is_placeholder(prefab))) % 360.0,
                     "scale": scale, "length_m": ln})
    return rows


def _cap_lines(per_line, cap, near):
    """Keep whole lines up to `cap` pieces: those nearest a `near` point first
    (buildings: a fence by a house is seen, one on a far ridge is not), the
    longest first when there are no points."""
    if cap is None or sum(len(r) for _g, r in per_line) <= cap:
        return per_line
    if near:
        from shapely import STRtree
        from shapely.geometry import Point
        tree = STRtree([Point(p) for p in near])
        key = [float(tree.query_nearest(g, return_distance=True)[1][0]) for g, _r in per_line]
    else:
        key = [-g.length for g, _r in per_line]
    out, used = [], 0
    for i in sorted(range(len(per_line)), key=lambda i: key[i]):
        if used + len(per_line[i][1]) > cap:
            continue
        used += len(per_line[i][1])
        out.append(per_line[i])
    return out


def line_instances(gdf, area, reg, entry, *, kind, cap=None, near=None):
    """Fence or wall pieces along each line of gdf (see walk_pieces), clipped
    to the map and capped at `cap` (the entry's "max" when it has one)."""
    from shapely.geometry import box
    if gdf is None or len(gdf) == 0:
        return []
    pieces = _entry_pieces(entry)
    if not pieces:
        return []
    cap = (entry or {}).get("max", cap)
    if cap is not None and int(cap) <= 0:
        return []                                # "max": 0 turns the class off
    tol = (entry or {}).get("slope_tol_m")
    inside = box(*area.bounds)
    per_line = []
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        rows = []
        for ln in _lines_of(geom.intersection(inside)):
            got = walk_pieces(list(ln.coords), [l for _p, l in pieces], tol=tol,
                              height_at=lambda e, n: _dem_height(reg, area, e, n))
            rows += piece_rows(got, entry, kind, area, reg)
        if rows:
            per_line.append((geom, rows))
    return [r for _g, rows in _cap_lines(per_line, cap, near) for r in rows]


def _sample_line_points(line, spacing):
    """Walk a LineString, yielding (easting, northing, yaw_deg) every `spacing`
    metres. Yaw is the local segment bearing (clockwise from north)."""
    out = []
    length = line.length
    if length <= 0 or spacing <= 0:
        return out
    step = min(spacing, max(0.5, length))
    d = 0.0
    while d <= length + 1e-6:
        p = line.interpolate(d)
        ahead = line.interpolate(min(d + min(step, 1.0), length))
        dx, dy = ahead.x - p.x, ahead.y - p.y
        if dx == 0 and dy == 0:   # at the end: look backward instead
            back = line.interpolate(max(d - 1.0, 0.0))
            dx, dy = p.x - back.x, p.y - back.y
        yaw = math.degrees(math.atan2(dx, dy)) % 360.0
        out.append((p.x, p.y, yaw))
        d += spacing
    return out


def linear_instances(gdf, area, reg, *, kind, prefab, spacing,
                     yaw_offset=0.0, scale=1.0):
    """Stamp a prefab every `spacing` m along each line feature (features.py
    plants tree rows with it; fences and walls use line_instances)."""
    left, bottom, _r, _t = area.bounds
    out = []
    if gdf is None or len(gdf) == 0:
        return out
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        parts = list(geom.geoms) if geom.geom_type == "MultiLineString" else [geom]
        for ln in parts:
            for ex, ny, yaw in _sample_line_points(ln, spacing):
                if not _on_map(area, ex, ny):
                    continue
                out.append({
                    "prefab": prefab, "kind": kind,
                    "x": ex - left, "z": ny - bottom,
                    "y": _dem_height(reg, area, ex, ny),
                    "yaw": (yaw + yaw_offset) % 360.0, "scale": scale,
                })
    return out


def point_instances(gdf, area, reg, *, kind, prefab, yaw_offset=0.0, scale=1.0):
    """One prefab per point feature. Yaw = yaw_offset."""
    left, bottom, _r, _t = area.bounds
    out = []
    if gdf is None or len(gdf) == 0:
        return out
    for geom in gdf.geometry:
        if geom is None or geom.is_empty or geom.geom_type != "Point":
            continue
        if not _on_map(area, geom.x, geom.y):
            continue
        out.append({
            "prefab": prefab, "kind": kind,
            "x": geom.x - left, "z": geom.y - bottom,
            "y": _dem_height(reg, area, geom.x, geom.y),
            "yaw": yaw_offset % 360.0, "scale": scale,
        })
    return out


# ---------------------------------------------------------------------------
# Power lines
# ---------------------------------------------------------------------------
def pole_stations(line, anchors, spacing, corner_deg=CORNER_DEG):
    """Distances along `line` (a LineString) where its poles stand.

    `anchors` are the distances of the poles mapped on it: each keeps its
    place, and the gaps between them (and to the line's ends) are filled
    evenly, about `spacing` apart. A line with no mapped pole gets one at each
    end and at each corner over corner_deg, filled the same way."""
    total = line.length
    if total <= 0:
        return []
    marks = sorted(d for d in anchors if 0.0 <= d <= total)
    mapped = bool(marks)
    if not mapped:
        pts = list(line.coords)
        d = 0.0
        for a, b, c in zip(pts, pts[1:], pts[2:]):
            d += math.hypot(b[0] - a[0], b[1] - a[1])
            turn = abs((_bearing(c[0] - b[0], c[1] - b[1])
                        - _bearing(b[0] - a[0], b[1] - a[1]) + 180.0) % 360.0 - 180.0)
            if turn > corner_deg:
                marks.append(d)
    # the line's ends, unless a mapped pole is within half a span of them (a
    # line drawn a little past its last pole, or cut by the map edge)
    if not mapped or marks[0] > 0.5 * spacing:
        marks.insert(0, 0.0)
    if not mapped or total - marks[-1] > 0.5 * spacing:
        marks.append(total)
    out = [marks[0]]
    for a, b in zip(marks, marks[1:]):
        gap = b - a
        if gap < 1.0:
            continue
        k = max(1, round(gap / spacing))
        out += [a + gap * i / k for i in range(1, k + 1)]
    return out


def power_instances(lines, nodes, area, reg, mapping, *, cap=POLE_MAX):
    """Poles for mapped power lines and loose poles.

    lines: gdf of lines with `kind` (line | minor_line); nodes: gdf of points
    with `kind` (pole | tower). Returns (line poles, loose poles, splines):
    rows for powerlines.csv, rows for powertowers.csv (mapped poles that are on
    no line), and per line the spline for a wire generator
    {"key", "generator", "pts": [(easting, northing), ...]}.

    A line's poles use `power_pole`; a minor_line `power_pole_minor`; a line
    with a mapped tower on it `power_tower`."""
    from shapely import STRtree
    from shapely.geometry import box
    left, bottom, _r, _t = area.bounds
    inside = box(*area.bounds)
    parts = []                                   # (LineString, kind)
    if lines is not None and len(lines):
        kinds = list(lines["kind"]) if "kind" in lines.columns else ["line"] * len(lines)
        for geom, kind in zip(lines.geometry, kinds):
            if geom is None or geom.is_empty:
                continue
            for ln in _lines_of(geom.intersection(inside)):
                if ln.geom_type == "LineString" and ln.length > 1.0:
                    parts.append((ln, kind if isinstance(kind, str) else "line"))
    on = [[] for _ in parts]                     # per part: (distance along, node kind)
    loose = []
    if nodes is not None and len(nodes):
        tree = STRtree([p for p, _k in parts]) if parts else None
        kinds = list(nodes["kind"]) if "kind" in nodes.columns else ["pole"] * len(nodes)
        for geom, kind in zip(nodes.geometry, kinds):
            if geom is None or geom.is_empty or geom.geom_type != "Point":
                continue
            kind = kind if isinstance(kind, str) else "pole"
            best = None
            if tree is not None:
                for i in tree.query(geom.buffer(POLE_ON_LINE_M)):
                    d = parts[i][0].distance(geom)
                    if d <= POLE_ON_LINE_M and (best is None or d < best[0]):
                        best = (d, int(i))
            if best is None:
                loose.append((geom, kind))
            else:
                on[best[1]].append((parts[best[1]][0].project(geom), kind))

    def entry_for(key):
        e = mapping.get(key) or {}
        return e, (_models(e) or [f"PLACEHOLDER_{key.upper()}"])

    def row(e, n, yaw, key):
        entry, models = entry_for(key)
        prefab = models[_hash(e, n) % len(models)]
        return {"prefab": prefab, "kind": "powerline", "x": e - left, "z": n - bottom,
                "y": _dem_height(reg, area, e, n),
                "yaw": (yaw + float(entry.get("yaw_offset", 0.0))
                        * (not _is_placeholder(prefab))) % 360.0,
                "scale": float(entry.get("scale", 1.0))}

    def lay(widen):
        rows, splines = [], []
        for (ln, kind), marks in zip(parts, on):
            key = ("power_pole_minor" if kind == "minor_line"
                   else "power_tower" if any(k == "tower" for _d, k in marks)
                   else "power_pole")
            entry, _models_ = entry_for(key)
            spacing = float(entry.get("spacing_m", 50.0) or 50.0) * widen
            for d in pole_stations(ln, [d for d, _k in marks], spacing):
                p = ln.interpolate(d)
                a = ln.interpolate(max(d - 1.0, 0.0))
                b = ln.interpolate(min(d + 1.0, ln.length))
                if _on_map(area, p.x, p.y):
                    rows.append(row(p.x, p.y, _bearing(b.x - a.x, b.y - a.y), key))
            splines.append({"key": key, "generator": entry.get("wire_generator", ""),
                            "pts": [(float(x), float(y)) for x, y in ln.coords]})
        return rows, splines

    widen = 1.0
    rows, splines = lay(widen)
    while cap and len(rows) > cap and widen < 8.0:
        widen *= 1.25                            # too many: wider spans everywhere
        rows, splines = lay(widen)
    loose_rows = []
    for geom, kind in loose:
        if _on_map(area, geom.x, geom.y):
            r = row(geom.x, geom.y, 0.0, "power_tower" if kind == "tower" else "power_pole")
            r["kind"] = "powertower"
            loose_rows.append(r)
    return rows, loose_rows, splines


POWER_LAYER = "powerlines.layer"
_POWER_HEADER = (
    "// Power lines for the Arma Reforger World Editor: one spline per mapped\n"
    "// line, in local metres from the map SW corner (+X east, +Z north). The\n"
    "// power line generator named after `fq:`, dragged onto a spline as its\n"
    "// child, sets the poles and strings the wires. A trial: the build script\n"
    "// does not import this file yet. Written only with\n"
    "// output.objects.power_wires: true; the poles of these lines are then\n"
    "// not in objects/powerlines.csv.\n"
)
POWER_SPLINE_SEG_M = 25.0     # a spline bows between far points; this keeps it on the line


def write_power_layer(splines, area, reg, path) -> int:
    """Write powerlines.layer (see _POWER_HEADER) in roads.layer's format;
    removes a stale one when there is nothing to write. Returns the splines
    written. Splines whose class names no generator are left out."""
    import shapely
    from shapely.geometry import LineString
    left, bottom, _r, _t = area.bounds
    ents = []
    for sp in splines:
        if not sp.get("generator") or len(sp["pts"]) < 2:
            continue
        ln = shapely.segmentize(LineString(sp["pts"]), POWER_SPLINE_SEG_M)
        pts = [(e - left, _dem_height(reg, area, e, n), n - bottom) for e, n in ln.coords]
        o = pts[0]
        body = [f'SplineShapeEntity Road_Power_{len(ents) + 1} {{ // power line | '
                f'fq: {sp["generator"]}',
                f' coords {o[0]:.3f} {o[1]:.3f} {o[2]:.3f}', ' Points {']
        for j, p in enumerate(pts):
            body.append(f'  ShapePoint sp_{j} {{\n   Position {p[0] - o[0]:.3f} '
                        f'{p[1] - o[1]:.3f} {p[2] - o[2]:.3f}\n  }}')
        body += [' }', '}']
        ents.append("\n".join(body))
    if not ents:
        if os.path.exists(path):
            os.remove(path)
        return 0
    with open(path, "w") as f:
        f.write(_POWER_HEADER + "\n" + "\n".join(ents) + "\n")
    return len(ents)


# ---------------------------------------------------------------------------
# Sites: single structures and camp furniture
# ---------------------------------------------------------------------------
def _camp_spots(poly, n, hv):
    """Up to n points inside a camp ground, at least 10 m apart, the same on
    every run."""
    import numpy as np
    from shapely.geometry import Point
    rng = np.random.default_rng(hv)
    inner = poly.buffer(-3.0)
    if inner.is_empty:
        inner = poly
    x0, y0, x1, y1 = inner.bounds
    out = []
    for _ in range(200):
        if len(out) >= n:
            break
        p = (float(rng.uniform(x0, x1)), float(rng.uniform(y0, y1)))
        if inner.contains(Point(p)) and all(math.hypot(p[0] - q[0], p[1] - q[1]) >= 10.0
                                            for q in out):
            out.append(p)
    return out or [(poly.representative_point().x, poly.representative_point().y)]


def site_instances(sites, area, reg, mapping, *, buildings=None, cap=SITE_MAX):
    """Rows for objects/sites.csv from the mapped sites (geometry + `kind`).

    Returns (rows, structures): `structures` are the geometries of the placed
    lighthouse, water towers, tanks and masts, so the building outline mapped
    under one is not also given a house. `buildings` (footprint geometries):
    a toilet or picnic table mapped inside one is the building itself and is
    left out. Guard rails are not placed here (guardrails.py)."""
    import shapely
    from shapely.geometry import Point
    left, bottom, _r, _t = area.bounds
    rows, structures, seen = [], [], []
    if sites is None or len(sites) == 0:
        return rows, structures
    footprints = shapely.unary_union(list(buildings)) if buildings is not None and len(buildings) else None

    def put(key, e, n, yaw=None):
        entry = mapping.get(key) or {}
        models = _models(entry)
        if not models or not _on_map(area, e, n):
            return False
        prefab = models[_hash(e, n, key) % len(models)]
        if yaw is None:
            yaw = float(_hash(e, n, "yaw") % 360)
        rows.append({"prefab": prefab, "kind": "sites", "site": key,
                     "x": e - left, "z": n - bottom, "y": _dem_height(reg, area, e, n),
                     "yaw": (yaw + float(entry.get("yaw_offset", 0.0))) % 360.0,
                     "scale": float(entry.get("scale", 1.0))})
        return True

    def camp_set(e, n):
        put("picnic_table", e, n)
        r = math.radians(_hash(e, n, "fire") % 360)
        put("fireplace", e + 2.5 * math.sin(r), n + 2.5 * math.cos(r))

    # areas before points: a tank drawn as an outline and again as a point is one tank
    order = sorted(range(len(sites)), key=lambda i: sites.geometry.iloc[i].geom_type == "Point")
    kinds = list(sites["kind"])
    tables = [sites.geometry.iloc[i] for i in order if kinds[i] == "picnic_table"]
    for i in order:
        geom, kind = sites.geometry.iloc[i], kinds[i]
        if geom is None or geom.is_empty or kind == "guard_rail":
            continue
        c = geom.centroid
        if kind in SITE_STRUCTURES:
            # drawn twice: an outline and a point on it. Two outlines side by
            # side are two tanks, however close.
            point = geom.geom_type == "Point"
            if any(k == kind and (geom.distance(g) < 3.0 if point or g.geom_type == "Point"
                                  else geom.intersects(g)) for k, g in seen):
                continue
            key = kind
            if kind == "storage_tank":
                width = _footprint_dims(geom)[0] if geom.geom_type == "Polygon" else 0.0
                key = ("storage_tank_small" if width < 3.5 else
                       "storage_tank" if width <= 10.0 else "storage_tank_large")
            if put(key, c.x, c.y, yaw=0.0 if kind == "lighthouse" else None):
                seen.append((kind, geom))
                structures.append(geom if geom.geom_type != "Point" else geom.buffer(2.0))
        elif kind in ("toilet", "picnic_table"):
            if geom.geom_type != "Point":
                continue                 # an outline: buildings.csv has it
            if footprints is not None and footprints.contains(geom):
                continue
            put(kind, c.x, c.y)
        elif kind in ("camp_site", "picnic_site"):
            if geom.geom_type == "Point":
                camp_set(c.x, c.y)
                continue
            if any(geom.contains(t.centroid) for t in tables):
                continue                 # its tables are mapped one by one
            for poly in (geom.geoms if hasattr(geom, "geoms") else [geom]):
                if poly.geom_type != "Polygon":
                    continue
                n_sets = int(min(CAMP_SET_MAX, max(1, round(poly.area / CAMP_SET_M2))))
                pc = poly.centroid
                for e, n in _camp_spots(poly, n_sets, _hash(pc.x, pc.y)):
                    camp_set(e, n)
    if cap and len(rows) > cap:
        rows = rows[:cap]
    return rows, structures


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def write_object_csv(instances, path):
    """Write the Object Import Tool CSV (Euler layout, space-separated).

    Row: "prefab" PosX PosY PosZ Yaw Pitch Roll Scale  (Pitch=Roll=0)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        for it in instances:
            f.write(
                f'"{it["prefab"]}" '
                f'{it["x"]:.3f} {it["y"]:.3f} {it["z"]:.3f} '
                f'{it["yaw"]:.3f} 0 0 {it["scale"]:g}\n'
            )
    return path


def _csv_rows(path) -> int:
    """How many object rows a CSV holds (0 if it is missing)."""
    try:
        with open(path) as f:
            return sum(1 for line in f if line.startswith('"'))
    except OSError:
        return 0


def _footprints(gdf, area):
    """Every footprint polygon whose middle is on the map, MultiPolygons split,
    with its `building` tag: what buildings.geojson holds and a re-pick reads."""
    import geopandas as gpd
    polys, tags = [], []
    if gdf is not None and len(gdf):
        col = list(gdf["building"]) if "building" in gdf.columns else [None] * len(gdf)
        for geom, tag in zip(gdf.geometry, col):
            if geom is None or geom.is_empty:
                continue
            for poly in (geom.geoms if geom.geom_type == "MultiPolygon" else [geom]):
                if poly.geom_type != "Polygon" or poly.area <= 0:
                    continue
                c = poly.centroid
                if _on_map(area, c.x, c.y):
                    polys.append(poly)
                    tags.append(tag if isinstance(tag, str) else None)
    return gpd.GeoDataFrame({"building": tags}, geometry=polys, crs=area.crs)


def write_objects_geojson(footprints, instances, path):
    """Write the footprints as WGS84 GeoJSON. Each carries its own placement:
    the model chosen for it and where its pivot went, or placed = false."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if footprints is None or len(footprints) == 0:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return path
    by_poly = {it["poly"].wkb: it for it in instances if it.get("poly") is not None}
    g = footprints[["building", "geometry"]].copy()
    hit = [by_poly.get(p.wkb) for p in g.geometry]
    g["obj_class"] = "building"
    g["placed"] = [it is not None for it in hit]
    g["bucket"] = [it["bucket"] if it else None for it in hit]
    g["area_m2"] = [round(p.area, 1) for p in g.geometry]
    g["model"] = [it["model"] if it else None for it in hit]
    g["yaw"] = [round(it["yaw"], 2) if it else None for it in hit]
    g["world_x"] = [round(it["x"], 2) if it else None for it in hit]
    g["world_z"] = [round(it["z"], 2) if it else None for it in hit]
    g.to_crs("EPSG:4326").to_file(path, driver="GeoJSON")
    return path


def write_vectors_geojson(layers, path):
    """Write the source lines/points as one WGS84 GeoJSON, class-tagged.

    `layers` is a list of (obj_class, gdf); a gdf's `kind` column is kept.
    Empty or None gdfs are skipped."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    import geopandas as gpd
    import pandas as pd

    frames = []
    for obj_class, g in layers:
        if g is None or len(g) == 0:
            continue
        gg = g.to_crs("EPSG:4326")[["geometry"]].copy()
        gg["obj_class"] = obj_class
        gg["kind"] = list(g["kind"]) if "kind" in g.columns else None
        frames.append(gg)
    if not frames:
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return path
    out = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs="EPSG:4326")
    out.to_file(path, driver="GeoJSON")
    return path


# vectors.geojson obj_class -> the source it holds
_VECTOR_CLASSES = ("fence", "wall", "powerline", "powertower", "site", "guard_rail")


def read_sources(out_dir, area) -> dict:
    """The sources a previous export left in out_dir: `buildings` (footprints
    from buildings.geojson) and one frame per vectors.geojson class, in the
    grid CRS. A class is missing when its file is."""
    import geopandas as gpd
    out = {}
    path = os.path.join(out_dir, "buildings.geojson")
    if os.path.exists(path):
        try:
            g = gpd.read_file(path)
            if len(g):
                g = g.to_crs(area.crs)
            out["buildings"] = _footprints(g, area)
        except Exception:
            pass
    path = os.path.join(out_dir, "vectors.geojson")
    if os.path.exists(path):
        try:
            g = gpd.read_file(path)
            g = g.to_crs(area.crs) if len(g) else g
            for cls in _VECTOR_CLASSES:
                sub = g[g["obj_class"] == cls] if "obj_class" in g.columns else g.iloc[0:0]
                cols = ["geometry"] + (["kind"] if "kind" in sub.columns else [])
                out[cls] = gpd.GeoDataFrame(sub[cols].reset_index(drop=True), crs=area.crs)
        except Exception:
            pass
    return out


def place_objects(src, area, reg, mapping, out_dir, *, debug=False) -> dict:
    """Choose models for the sources in `src` and write the CSVs, GeoJSON and
    mapping into out_dir. Returns the report dict.

    src: `buildings` (footprints with a `building` tag column), `fence`,
    `wall`, `powerline` (lines, kind line | minor_line), `powertower` (points,
    kind pole | tower), `site` (geometry, kind), `guard_rail` (lines). A class
    that is None could not be read: its CSV is left as it is."""
    import shapely
    os.makedirs(out_dir, exist_ok=True)
    settings = mapping.get("_settings") or {}
    report = {"files": {}, "counts": {}, "kept": []}
    c = report["counts"]

    def path(name):
        return os.path.join(out_dir, name)

    def keep(cls, csv_name):
        """A class with no source: say so and count what is already there."""
        report["kept"].append(cls)
        n = _csv_rows(path(csv_name))
        print(f"  objects: no source for {csv_name} this time; "
              + (f"its {n} rows stay as they were" if n else "it stays empty"))
        return n

    footprints = None if src.get("buildings") is None else _footprints(src["buildings"], area)

    # --- sites first: a lighthouse or tank replaces the outline under it ---
    structures = []
    if src.get("site") is not None:
        rows, structures = site_instances(
            src["site"], area, reg, mapping,
            buildings=None if footprints is None else footprints.geometry)
        c["sites"] = len(rows)
        report["files"]["sites_csv"] = write_object_csv(rows, path("sites.csv"))
        all_inst = list(rows)
    else:
        c["sites"] = keep("site", "sites.csv")
        all_inst = []

    # --- buildings ---
    binst = []
    if footprints is not None:
        dropped = {}
        binst = building_instances(
            footprints, area, reg, mapping, dropped=dropped,
            budget=settings.get("building_entity_budget"),
            exclude=shapely.unary_union(structures) if structures else None)
        c["buildings"] = len(binst)
        report["files"]["buildings_csv"] = write_object_csv(binst, path("buildings.csv"))
        report["files"]["buildings_geojson"] = write_objects_geojson(
            footprints, binst, path("buildings.geojson"))
        models = {}
        for it in binst:
            models[it["model"]] = models.get(it["model"], 0) + 1
        report["models"] = dict(sorted(models.items(), key=lambda kv: -kv[1]))
        report["nested_entities"] = sum(it["nested"] for it in binst)
        report["dropped"] = dropped
        all_inst += binst
    else:
        c["buildings"] = keep("buildings", "buildings.csv")

    # --- fences + walls ---
    near = [it["centre"] for it in binst]
    for cls, csv_name in (("fence", "fences.csv"), ("wall", "walls.csv")):
        if src.get(cls) is None:
            c[cls] = keep(cls, csv_name)
            continue
        inst = line_instances(src[cls], area, reg, mapping.get(cls), kind=cls, near=near)
        c[cls] = len(inst)
        report["files"][csv_name] = write_object_csv(inst, path(csv_name))
        all_inst += inst

    # --- power: poles along the lines, and poles mapped on no line ---
    layer = os.path.join(os.path.dirname(os.path.abspath(out_dir)), POWER_LAYER)
    if src.get("powerline") is None or src.get("powertower") is None:
        c["powerline"] = keep("powerline", "powerlines.csv")
        c["powertower"] = keep("powertower", "powertowers.csv")
    else:
        pl_inst, pt_inst, splines = power_instances(src["powerline"], src["powertower"],
                                                    area, reg, mapping)
        report["wires"] = 0
        if settings.get("power_wires"):
            # the generator sets its own poles, so ours are left out
            wired = [s for s in splines if s.get("generator")]
            report["wires"] = write_power_layer(wired, area, reg, layer)
            if report["wires"]:
                report["files"]["powerlines_layer"] = layer
                pl_inst = [] if len(wired) == len(splines) else pl_inst
        elif os.path.exists(layer):
            os.remove(layer)
        c["powerline"] = len(pl_inst)
        report["files"]["powerlines_csv"] = write_object_csv(pl_inst, path("powerlines.csv"))
        c["powertower"] = len(pt_inst)
        report["files"]["powertowers_csv"] = write_object_csv(pt_inst, path("powertowers.csv"))
        all_inst += pl_inst + pt_inst

    site = src.get("site")
    rails = src.get("guard_rail")
    if site is not None and "kind" in site.columns:
        if rails is None or len(rails) == 0:
            rails = site[site["kind"] == "guard_rail"]
        site = site[site["kind"] != "guard_rail"]
    report["files"]["vectors_geojson"] = write_vectors_geojson(
        [("fence", src.get("fence")), ("wall", src.get("wall")),
         ("powerline", src.get("powerline")), ("powertower", src.get("powertower")),
         ("site", site), ("guard_rail", rails)], path("vectors.geojson"))
    report["files"]["mapping"] = write_mapping(mapping, path(MAPPING_FILE))
    report["placeholders"] = sum(
        1 for it in all_inst if str(it["prefab"]).startswith("PLACEHOLDER"))

    print(f"  objects: {c['buildings']} buildings"
          + (f" ({len(report['models'])} models, {report['nested_entities']} entities inside)"
             if "models" in report else "")
          + f", {c['fence']} fence + {c['wall']} wall pieces, "
          f"{c['powerline'] + c['powertower']} power poles"
          + (f" ({report['wires']} lines with wires)" if report.get("wires") else "")
          + f", {c['sites']} site objects -> {out_dir}")
    if report.get("wires"):
        print(f"           power_wires is on: {layer} holds the lines and their poles "
              "are not in powerlines.csv. The build script does not import that "
              "file yet (a trial for the World Editor).")
    if report["placeholders"]:
        print(f"           {report['placeholders']} rows name a PLACEHOLDER: "
              f"put real prefab names in {report['files']['mapping']}")
    return report


def _kind_col(gdf, col, default):
    """geometry + `kind` from an OSM tag column (None stays None)."""
    import geopandas as gpd
    if gdf is None:
        return None
    kinds = ([v if isinstance(v, str) else default for v in gdf[col]]
             if col in gdf.columns else [default] * len(gdf))
    return gpd.GeoDataFrame({"kind": kinds}, geometry=list(gdf.geometry), crs=gdf.crs)


def export_objects(reg, area, profile, out_dir, *, source="auto",
                   cache_dir=None, debug=False, use_osm=True):
    """Export buildings, fences, walls, power poles and sites for a World
    Editor import.

    Writes per-class CSVs (Object Import Tool format), buildings.geojson (the
    footprints), vectors.geojson (the mapped lines and points), and an editable
    prefab_mapping.json. Returns a report dict. Safe on an empty area; a source
    that cannot be reached leaves its class as the last export wrote it.
    use_osm off (--no-osm) reads no OSM at all: Overture buildings only."""
    os.makedirs(out_dir, exist_ok=True)
    # let a profile override the prefab mapping / source
    out_cfg = (profile.output or {}).get("objects", {}) if profile else {}
    if not isinstance(out_cfg, dict):
        out_cfg = {}
    source = out_cfg.get("source", source)
    mapping = resolve_mapping(out_dir, out_cfg.get("mapping"))
    for key in ("power_wires", "building_entity_budget"):
        if key in out_cfg:
            mapping["_settings"][key] = out_cfg[key]

    shp_dir = None
    if use_osm and profile is not None:
        from .features import _extract_dir
        shp_dir = _extract_dir(profile, area, cache_dir, debug)
    kw = {"cache_dir": cache_dir, "use_osm": use_osm}

    used = []
    src = {"buildings": load_building_footprints(area, source=source, debug=debug,
                                                 shp_dir=shp_dir, used=used, **kw)}
    # fences + walls (OSM barriers; Overture and the Geofabrik extract have none)
    barriers = _fetch_osm(area, {"barrier": ["fence", "wall"]}, "barriers",
                          keep_geom="line", **kw)
    for cls in ("fence", "wall"):
        src[cls] = None if barriers is None else _kind_col(
            _col_eq(barriers, "barrier", cls), "barrier", cls)
    src["powerline"] = _kind_col(
        _fetch_osm(area, {"power": ["line", "minor_line"]}, "powerlines",
                   keep_geom="line", **kw), "power", "line")
    nodes = _fetch_osm(area, {"power": ["tower", "pole"]}, "powertowers", **kw)
    src["powertower"] = _kind_col(
        None if nodes is None else nodes[nodes.geom_type == "Point"], "power", "pole")
    src["site"] = _load_sites(area, shp_dir=shp_dir, **kw)

    # a class no source answered: what the last export into out_dir read
    if any(v is None for v in src.values()):
        prev = read_sources(out_dir, area)
        for cls, v in src.items():
            if v is None and prev.get(cls) is not None and len(prev[cls]):
                print(f"  objects: using the {cls} data of the last export")
                src[cls] = prev[cls]

    report = place_objects(src, area, reg, mapping, out_dir, debug=debug)
    report["source"] = source
    report["source_used"] = used[-1] if used else source
    return report


def refresh_bundle_objects(bundle: str) -> dict:
    """Re-pick a built bundle's object models after prefab_mapping.json was
    edited, without a new export or any download.

    Reads the bundle's manifest.json (grid), heightmap.asc, the footprints and
    lines the export left in objects/ (buildings.geojson, vectors.geojson) and
    roads.layer, and rewrites the object CSVs and guardrails.csv."""
    from .bundle_trees import bundle_area, read_asc
    with open(os.path.join(bundle, "manifest.json")) as f:
        area = bundle_area(json.load(f))
    asc = os.path.join(bundle, "heightmap.asc")
    try:
        import rasterio
        with rasterio.open(asc) as ds:           # much faster than parsing the text
            dem = ds.read(1).astype("float32")
    except Exception:
        dem = read_asc(asc)
    if dem.shape != area.shape:
        raise ValueError(f"heightmap.asc is {dem.shape}, manifest grid {area.shape}")
    odir = os.path.join(bundle, "objects")
    mapping = resolve_mapping(odir)
    src = read_sources(odir, area)
    for cls in ("buildings",) + _VECTOR_CLASSES:
        src.setdefault(cls, None)
    if src["site"] is None and src["buildings"] is not None:
        import geopandas as gpd                  # a bundle from before sites.csv
        src["site"] = gpd.GeoDataFrame({"kind": []}, geometry=[], crs=area.crs)
    reg = {"dem": dem}
    report = place_objects(src, area, reg, mapping, odir)
    layer = os.path.join(bundle, "roads.layer")
    if os.path.exists(layer):
        from .guardrails import write_guardrails
        report["guardrails"] = write_guardrails(layer, dem, area, odir, mapping=mapping)
    return report
