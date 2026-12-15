# Logic ported from GameRealisticMap (https://github.com/jetelain/ArmaRealMap),
# (c) Julien Etelain, MIT. Reimplemented in Python; see NOTICE.
"""Exclusion masks: where canopy is removed.

Two boolean rasters on the grid:

- `hard_clear`     — cuts the canopy entirely. GRM `BasicBuilderBase.GetPriority`:
                     buildings, non-trail roads, railways, lakes. We add road
                     widths and cutlines (labelled "ours" in the profile).
- `understory_clear` — clears only the understory band (trails, building setbacks);
                     does NOT cut the tree canopy.

GRM taxonomy (verified, §D of the plan): `footway` is a 3 m clear that *does* cut
forest; `path` and `pedestrian` (unpaved) are trails that do not. Watercourses do
**not** cut forest in GRM — only lakes/reservoirs above a min area do.
"""

from __future__ import annotations

import numpy as np

from .area import TerrainArea
from . import osm, rio

# ---- defaults (GRM where noted; widths are "ours") -------------------------
DEFAULT_ROAD_M = {
    "motorway": 14, "trunk": 12, "primary": 12, "secondary": 10, "tertiary": 9,
    "residential": 8, "unclassified": 8, "service": 6, "track": 4,
    "footway": 3,            # GRM: footway cuts forest (3 m)
    "default": 8,
}
# highway values that are trails (understory only, never cut canopy)
TRAIL_HIGHWAYS = {"path", "pedestrian", "bridleway", "cycleway", "steps"}
DEFAULT_RAILWAY_M = 5                 # GRM
DEFAULT_MIN_WATER_AREA_M2 = 350       # GRM
DEFAULT_CUTLINE_M = {"default": 10, "firebreak": 10, "power_line": 10, "piste": 15}  # GRM
DEFAULT_UNDERSTORY = {"trail_extra_m": 1.0, "buildings_m": 2.5}

# Half-widths: a line buffered by half the road width gives the full corridor.
# We buffer by the full width/2 on each side; buffer(width/2) does exactly that.


def _road_halfwidth(highway: str, road_m: dict) -> float:
    return road_m.get(highway, road_m.get("default", 8)) / 2.0


def build_exclude(area: TerrainArea, cfg: dict | None = None, *,
                  cache_dir: str | None = None, ttl_days: float = 30,
                  report: bool = False,
                  features: dict | None = None,
                  collect: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Return (hard_clear, understory_clear) boolean grids.

    `cfg` is the profile `exclude` block; missing keys fall back to defaults.
    `features` (optional) supplies pre-fetched OSM GeoDataFrames keyed by layer
    name ("highway", "railway", "cutline", "water", "building"); when present the
    network fetch is skipped and the provided (already-CRS) features are clipped
    to this grid. The tiled full-map run fetches once at the AOI and passes them
    per tile (see tiling.py / docs/TILING.md).
    """
    cfg = cfg or {}

    def _feat(name, tags, keep_geom):
        if features is not None and name in features:
            gdf = features[name]
            if gdf is None or len(gdf) == 0:
                return gdf
            left, bottom, right, top = area.bounds
            return gdf.cx[left:right, bottom:top]
        return osm.fetch_features(area, tags, name=name, cache_dir=cache_dir,
                                  ttl_days=ttl_days, keep_geom=keep_geom)

    hc = (cfg.get("hard_clear") or {})
    uc = (cfg.get("understory_clear") or {})
    road_m = {**DEFAULT_ROAD_M, **(hc.get("road_m") or {})}
    railway_m = hc.get("railway_m", DEFAULT_RAILWAY_M)
    min_water = hc.get("min_water_area_m2", DEFAULT_MIN_WATER_AREA_M2)
    cutline_m = {**DEFAULT_CUTLINE_M, **(hc.get("cutline_m") or {})}
    trail_extra = uc.get("trail_extra_m", DEFAULT_UNDERSTORY["trail_extra_m"])
    buildings_m = uc.get("buildings_m", DEFAULT_UNDERSTORY["buildings_m"])

    hard = np.zeros(area.shape, bool)
    under = np.zeros(area.shape, bool)

    # --- roads (lines) ------------------------------------------------------
    roads = _feat("highway", {"highway": True}, "line")
    counts = {"road_hard": 0, "trail": 0, "railway": 0, "water": 0, "cutline": 0, "building": 0}
    # the road surface itself, at the width of the road prefab roads.layer gives
    # it: painted bare ground so terrain grass does not grow through the road mesh
    beds = {}
    from .roadlayer import base_class
    from .townstreets import is_paved_walk
    for _, r in roads.iterrows():
        hw = r.get("highway")
        if hw is None or hw != hw:
            continue
        g = r.geometry
        if collect is not None and g is not None and not g.is_empty \
                and not is_paved_walk(hw):           # (a sidewalk lies on paved ground)
            from .roadlayer import tag_for_highway
            beds.setdefault(tag_for_highway(str(hw))["width"] / 2.0, []).append(g)
        if base_class(hw) in TRAIL_HIGHWAYS:
            under |= rio.rasterize_mask([g], area, buffer_m=max(0.5, trail_extra))
            counts["trail"] += 1
        else:
            hard |= rio.rasterize_mask([g], area, buffer_m=_road_halfwidth(base_class(hw), road_m))
            counts["road_hard"] += 1
    if beds:
        bed = np.zeros(area.shape, bool)
        for half, geoms in beds.items():
            bed |= rio.rasterize_mask(geoms, area, buffer_m=half)
        collect["road_bed"] = bed

    # --- railways (lines) ---------------------------------------------------
    rails = _feat("railway", {"railway": ["rail", "light_rail", "tram", "narrow_gauge"]}, "line")
    if len(rails):
        hard |= rio.rasterize_mask(list(rails.geometry), area, buffer_m=railway_m / 2.0)
        counts["railway"] = len(rails)

    # --- cutlines / firebreaks / power lines / pistes (lines) --------------
    cuts = _feat("cutline", {"man_made": ["cutline"], "power": ["line"], "piste:type": True}, "line")
    for _, r in cuts.iterrows():
        g = r.geometry
        if r.get("power") == "line":
            w = cutline_m.get("power_line", cutline_m["default"])
        elif r.get("man_made") == "cutline":
            w = cutline_m.get("firebreak", cutline_m["default"])
        else:
            w = cutline_m.get("piste", cutline_m["default"])
        hard |= rio.rasterize_mask([g], area, buffer_m=w / 2.0)
        counts["cutline"] += 1

    # --- lakes / reservoirs (polygons, above min area) ----------------------
    water = _feat("water", {"natural": ["water"], "landuse": ["reservoir", "basin"]}, "polygon")
    if len(water):
        big = [g for g in water.geometry if g is not None and g.area >= min_water]
        if big:
            hard |= rio.rasterize_mask(big, area, buffer_m=0.0)
            counts["water"] = len(big)

    # --- buildings (polygons) -> understory setback -------------------------
    bld = _feat("building", {"building": True}, "polygon")
    if len(bld):
        foot = rio.rasterize_mask(list(bld.geometry), area, buffer_m=0.0)  # footprint itself
        under |= rio.rasterize_mask(list(bld.geometry), area, buffer_m=buildings_m)
        hard |= foot
        counts["building"] = len(bld)
        if collect is not None:
            collect["building"] = foot

    # trails also contribute their setback to understory only; hard stays canopy-cut.
    under |= hard    # anything hard-cleared is also understory-cleared, by definition

    if report:
        print(f"  exclude: hard_clear {hard.mean()*100:.2f}%  understory_clear {under.mean()*100:.2f}%  {counts}")
    return hard, under
