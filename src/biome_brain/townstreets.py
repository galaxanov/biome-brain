"""The ground of a town's streets (profiles with output.town_green): the planted
strip of a divided street, and its sidewalks.

Median. A divided road is two one-way lines of one name in OpenStreetMap, and
nothing says what lies between them. median_areas closes the gap between the
two carriageways; what is left outside the drawn asphalt is the median. It is
painted as planted ground (MEDIAN_SURFACE, the litter the town's pines stand
on: mulch) unless the satellite and the lidar show no plant on it
(planted_median): a concrete divider stays paved. Before, a median on a
shopping street was asphalt and the street read as a parking lot.

Sidewalks. A foot way is paved where OpenStreetMap says so (a paved `surface`,
`footway=sidewalk` or `crossing`), or, when its tags say nothing, where it runs
through a shopping street (the commercial and retail land of
output.town_green.paved). It is drawn with the game's concrete slabs
(roadlayer.PAVED_WALK) and not as a dirt trail, and stops at the asphalt of
the street it crosses. No sidewalk is made up: a street without a mapped one
has none.
"""
from __future__ import annotations

import numpy as np

from .roadlayer import (FOOT_TRAILS, _grade_separated, _is_oneway, base_class, drawn_half_width,
                        road_stripes, road_word)

MEDIAN_MAX_M = 24.0           # carriageway centrelines at most this far apart
MEDIAN_MIN_M = 1.2            # a narrower strip is a painted line or a kerb
MEDIAN_MIN_LEN_M = 12.0
MEDIAN_BESIDE_M = 8.0         # it lies beside a one-way line (half a wide carriageway)
MEDIAN_UNDER_M = 1.5          # painted this far under the asphalt: the terrain's paint
                              # blurs over 3 m, and the road lies on top of it
MEDIAN_PLANTED = 0.2          # planted: this share of it green, or under leaves
MEDIAN_NDVI = 0.10
MEDIAN_PLANT_M = 0.5
MEDIAN_SURFACE = "pine_floor"
WALK_PAINT_M = 1.2            # paved ground each side of a sidewalk's middle (its slabs are 2.25 m)
CROSS_OVERLAP_M = 0.2         # a sidewalk ends this far inside the asphalt it meets
WALK_PIECE_M = 2.0            # shorter pieces of one between two crossings are left out
_WALK_TAGS = {"sidewalk", "crossing", "traffic_island"}
_NO_CUT = FOOT_TRAILS | {"cycleway", "track", "service"}     # a sidewalk runs on across a drive


def _text(v) -> str:
    return "" if v is None or v != v else str(v).strip()


def _drawn(roads, table, skip) -> list:
    """[(line, half the drawn asphalt)] of the roads on the ground but `skip` classes."""
    out = []
    for _, r in roads.iterrows():
        hw, g = _text(r.get("highway")), r.geometry
        if hw and base_class(hw) not in skip and g is not None and not g.is_empty \
                and not _grade_separated(r):
            out.append((g, drawn_half_width(hw, table)))
    return out


def median_areas(roads, stripes=None) -> list:
    """[(median, the same grown MEDIAN_UNDER_M under the asphalt)] polygons (grid
    CRS) between the carriageways of every divided road of `roads`."""
    import shapely
    if roads is None or not len(roads) or "oneway" not in roads.columns:
        return []
    table = road_stripes(stripes)
    names: dict = {}
    for _, r in roads.iterrows():
        hw, g = _text(r.get("highway")), r.geometry
        key = _text(r.get("name")) or _text(r.get("ref"))
        if key and base_class(hw) not in _NO_CUT and not base_class(hw).endswith("_link") \
                and g is not None and not g.is_empty:
            # (roadshape.py joins ways into one line: a carriageway that goes on
            # as a two-way street is two-way there, so one of the pair will do)
            names.setdefault(key, []).append((g, _is_oneway(r.get("oneway"))))
    ground = None
    out = []
    for key in sorted(names):
        lines = [g for g, _one in names[key]]
        one_way = [g for g, one in names[key] if one]
        if len(lines) < 2 or not one_way:
            continue
        one_way = shapely.union_all(one_way)
        both = shapely.union_all(lines)
        # closing: what lies between two lines up to MEDIAN_MAX_M apart
        gap = both.buffer(MEDIAN_MAX_M / 2).buffer(-MEDIAN_MAX_M / 2 + 0.01)
        if ground is None:
            ground = _drawn(roads, table, FOOT_TRAILS)
        tree = shapely.STRtree([g for g, _h in ground])
        near = [ground[int(i)] for i in tree.query(gap.buffer(10.0))]
        bare = gap.difference(shapely.union_all([g.buffer(h) for g, h in near]))
        under = gap.difference(shapely.union_all(
            [g.buffer(max(0.1, h - MEDIAN_UNDER_M)) for g, h in near]))
        for p in getattr(bare, "geoms", [bare]):
            if p.geom_type != "Polygon" or p.is_empty:
                continue
            core = p.buffer(-MEDIAN_MIN_M / 2)              # slivers along one line go
            if core.is_empty or core.length / 2 < MEDIAN_MIN_LEN_M:
                continue
            p = core.buffer(MEDIAN_MIN_M / 2 + 0.05).intersection(p)
            if p.distance(one_way) > MEDIAN_BESIDE_M:       # the inside of a street's bend
                continue
            out.append((p, p.buffer(MEDIAN_UNDER_M).intersection(under)))
    return out


def planted_median(areas: list, area, ndvi=None, chm=None) -> np.ndarray:
    """The cells of the medians to paint as planted ground. A median on which
    the satellite (`ndvi`) and the lidar (`chm`, m), both on the grid, show
    plants on less than MEDIAN_PLANTED of its cells is paved; without either
    it counts as planted."""
    from rasterio.features import rasterize
    out = np.zeros(area.shape, bool)
    plant = None
    if ndvi is not None:
        plant = np.nan_to_num(np.asarray(ndvi, "float32"), nan=-1.0) >= MEDIAN_NDVI
    if chm is not None:
        tall = np.nan_to_num(np.asarray(chm, "float32"), nan=0.0) >= MEDIAN_PLANT_M
        plant = tall if plant is None else plant | tall
    for p, wide in areas:
        def cells(g, touched):
            return rasterize([(g, 1)], out_shape=area.shape, transform=area.transform,
                             all_touched=touched, dtype="uint8").astype(bool)
        if plant is not None:
            c = cells(p, True)
            if not c.any() or plant[c].mean() < MEDIAN_PLANTED:
                continue
        if not wide.is_empty:
            out |= cells(wide, False)
    return out


def _shopping_land(spec, area):
    """The commercial and retail land of the town_green.paved file, one
    geometry; None without any."""
    import shapely
    from .towngreen import PAVED_LANDUSE, _read_vectors
    geoms = []
    for _n, g in _read_vectors(spec, area.crs, ["landuse"]) if spec else []:
        if "landuse" in g:
            geoms += [p for p in g.geometry[g["landuse"].isin(PAVED_LANDUSE).to_numpy()]
                      if p is not None and p.geom_type in ("Polygon", "MultiPolygon")]
    if not geoms:
        return None
    return shapely.union_all([shapely.make_valid(p) for p in geoms])


def pave_walks(roads, area, output: dict | None):
    """`roads` (roadsurface.resolve) with a town profile's paved foot ways
    marked `footway:paved` and cut where they cross a street's asphalt."""
    import shapely
    from .roadsurface import surface_group
    from .towngreen import town_settings
    cfg = town_settings(output or {})
    if cfg is None or not len(roads):
        return roads
    tags = [_text(v) for v in roads["surface_tag"]] if "surface_tag" in roads else [""] * len(roads)
    walk = [_text(v) for v in roads["walk_tag"]] if "walk_tag" in roads else [""] * len(roads)
    words = [_text(v) for v in roads["highway"]]
    foot = [w in FOOT_TRAILS and g is not None and not g.is_empty
            for w, g in zip(words, roads.geometry)]
    if not any(foot):
        return roads
    shops = _shopping_land(cfg.get("paved"), area)
    paved = []
    for i, f in enumerate(foot):
        if not f:
            continue
        s = surface_group({"surface": tags[i]})
        g = roads.geometry.iloc[i]
        if s == "paved" or (s is None and not tags[i] and (
                walk[i] in _WALK_TAGS or (shops is not None and g.length > 0
                                          and g.intersection(shops).length >= g.length / 2))):
            paved.append(i)
    if not paved:
        return roads
    streets = _drawn(roads, road_stripes((output or {}).get("road_stripes")), _NO_CUT)
    tree = shapely.STRtree([g for g, _h in streets])
    roads = roads.copy()
    geoms = list(roads.geometry)
    levels = [_grade_separated(r) for _, r in roads.iloc[paved].iterrows()]
    for i, high in zip(paved, levels):
        words[i] = road_word(words[i], "paved")
        g = geoms[i]
        near = [] if high else [streets[int(k)] for k in tree.query(g.buffer(12.0))]
        if near:
            g = g.difference(shapely.union_all(
                [s.buffer(max(0.1, h - CROSS_OVERLAP_M)) for s, h in near]))
        parts = [p for p in getattr(g, "geoms", [g])
                 if p.geom_type == "LineString" and p.length >= WALK_PIECE_M]
        geoms[i] = None if not parts else parts[0] if len(parts) == 1 \
            else shapely.MultiLineString(parts)
    roads["highway"] = words
    roads = roads.set_geometry(geoms, crs=roads.crs)
    keep = np.ones(len(roads), bool)
    keep[[i for i in paved if geoms[i] is None]] = False
    return roads[keep].explode(index_parts=False).reset_index(drop=True)


def walk_mask(roads, area) -> np.ndarray | None:
    """The cells under the paved foot ways of `roads`; None without any."""
    from . import rio
    if roads is None or not len(roads):
        return None
    geoms = [g for g, hw in zip(roads.geometry, roads["highway"])
             if is_paved_walk(hw) and g is not None and not g.is_empty]
    return rio.rasterize_mask(geoms, area, buffer_m=WALK_PAINT_M,
                              all_touched=False) if geoms else None


def is_paved_walk(highway) -> bool:
    w = _text(highway).split(":")
    return len(w) > 1 and w[0] in FOOT_TRAILS and w[1] == "paved"


def street_ground(reg: dict, roads, output: dict | None, area) -> None:
    """What the town's ground needs of the streets, into `reg`: `medians`
    (median_areas) and `walks` (walk_mask). Nothing without output.town_green."""
    from .towngreen import town_settings
    if town_settings(output or {}) is None or roads is None:
        return
    reg["medians"] = median_areas(roads, (output or {}).get("road_stripes"))
    reg["walks"] = walk_mask(roads, area)
