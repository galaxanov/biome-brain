"""Town streets: garden walls, fences and hedges along the street side of
residential lots, and street furniture where a town really has it.

Profile switch `output.objects.streetscape` (off by default; on in carmel).
It needs the object export, a parcel file (`parcels`, any vector file of lot
polygons with a land use column) and, for the furniture, OSM (best: the
profile's frozen snapshot, sources.osm.snapshot).

Garden boundaries. A lot is residential by its land use code (`use_field`,
codes starting with one of `residential`). Its street side is the part of its
outline whose outside is no lot at all (the street's right of way) and that
runs along a road within FRONT_MAX_M, at most FRONT_ANGLE_DEG off the road's
direction. That line, moved INSET_M into the lot, gets one boundary per lot,
picked by a hash of the lot (`mix`): a low stone wall, one of two garden
fences, a hedge, a tall hedge, or nothing. The line keeps HOUSE_CLEAR_M off
every building outline, opens for a driveway (a mapped driveway that crosses
it, else one DRIVEWAY_M gap near one end of a front over DRIVEWAY_MIN_FRONT_M,
the end picked by the hash) and for a garden gate in front of the house
(GATE_M). Mapped barrier=hedge lines become hedges and mapped
barrier=retaining_wall lines low stone walls. Where a foot path or a road
crosses, the fence placement opens the line as for any fence
(objects.line_instances).

Street furniture. Downtown (pieces of DOWNTOWN_MIN_M2 or more) is where the commercial lots (codes starting with
one of `commercial`, not with one of `commercial_exclude`) lie, closed over the streets between them. Its main
street (`median_roads`) gets lamp posts on both sides every LAMP_SPACING_M,
its other streets every LAMP_SIDE_STREET_M (staggered), never on a divided
road's median, on the sidewalk: LAMP_KERB_BACK_M in front of the lot line
on a wide one, LAMP_LOT_BACK_M on a narrow one. Parking lots over PARKING_MIN_M2 (OSM amenity=parking
areas) get tall lamps on a PARKING_LAMP_M grid. Residential streets get no
lamp. The median of a divided road named in `median_roads` gets a bench every
MEDIAN_BENCH_M; a road named in `beach_roads` a bench every BEACH_BENCH_M on
its sea side, facing the sea. Mapped benches and waste baskets stand where
OSM has them; a bin stands beside every BIN_EVERY-th bench placed here and
every BIN_EVERY_LAMPS-th downtown lamp. Mapped highway=street_lamp points
get a lamp wherever they are. Bench fronts are taken to be the
model's +Z (not seen in Workbench).

The lines go to objects/garden_lines.geojson (`kind`) and the furniture to
objects/street_furniture.geojson (`kind`, `yaw`) when the sources are
gathered; the fence placement lays them (objects.place_objects): walls into
walls.csv, fences and hedges into fences.csv, furniture into sites.csv, with
the models of prefab_mapping.json (keys in MAPPING), no cap. Switching the
option off removes both files at the next build.
"""
from __future__ import annotations

import math
import os
import zlib

FILE_GARDEN = "garden_lines.geojson"
FILE_STREET = "street_furniture.geojson"

FRONT_MAX_M = 14.0          # a lot's street side is within this of a road's centreline
FRONT_ANGLE_DEG = 35.0      # ... and runs at most this far off the road's direction
FRONT_STEP_M = 2.0          # the lot outline is judged in pieces this long
INSET_M = 0.4               # the boundary stands this far inside the lot
HOUSE_CLEAR_M = 0.8         # ... and this far off any building outline
DRIVEWAY_M = 3.2            # a driveway gap
DRIVEWAY_MIN_FRONT_M = 9.0  # a front shorter than this gets no driveway gap
DRIVEWAY_END_M = 1.0        # the driveway gap starts this far from the front's end
GATE_M = 1.2                # a garden gate in front of the house
MIN_LINE_M = 1.5            # pieces of boundary shorter than this are left out
MODEL_CLEAR_M = 0.5         # garden lines keep this far off a placed building model
FURNITURE_MODEL_CLEAR_M = 0.3   # ... and lamps, benches and bins this far
DOWNTOWN_MIN_M2 = 15000.0   # a commercial cluster smaller than this gets no street lamps
LAMP_SPACING_M = 30.0       # lamp posts on each side of the main street (staggered)
LAMP_SIDE_STREET_M = 45.0   # ... and of downtown's other streets
LAMP_OFFSET_M = 1.3         # ... this far past the road's edge when no lot is near
LAMP_LOT_SEARCH_M = 25.0    # the lot line across the sidewalk: looked for this far out
LAMP_WIDE_WALK_M = 3.0      # a sidewalk this wide or wider (lot line less road edge) ...
LAMP_KERB_BACK_M = 2.2      # ... takes its lamp this far in front of the lot line;
LAMP_LOT_BACK_M = 0.6       # a narrower one this far (lamps stand on the sidewalk, not the road)
PARKING_LAMP_M = 32.0       # lamps in a parking lot, a grid this wide
PARKING_MIN_M2 = 800.0      # smaller lots get none
MEDIAN_BENCH_M = 40.0       # a bench on a divided road's median
MEDIAN_WIDTH_M = (5.0, 30.0)    # the two carriageways this far apart
BEACH_BENCH_M = 45.0        # a bench on the sea side of a beach road
BEACH_OFFSET_M = 2.5        # ... this far past its edge
BIN_EVERY = 3               # a bin beside every 3rd bench placed here
BIN_EVERY_LAMPS = 5         # ... and every 5th downtown lamp
NEAR_MAPPED_M = 10.0        # no bench of ours this close to a mapped one

# Boundary kinds -> prefab_mapping.json key, and the CSV they go into
KIND_KEY = {"stone_wall": "garden_wall", "picket": "garden_fence",
            "picket_b": "garden_fence_b", "hedge": "garden_hedge",
            "tall_hedge": "garden_hedge_tall"}
KIND_CSV = {"stone_wall": "wall", "picket": "fence", "picket_b": "fence",
            "hedge": "fence", "tall_hedge": "fence"}
HEDGES = frozenset({"hedge", "tall_hedge"})
DEFAULT_MIX = {"stone_wall": 0.28, "picket": 0.12, "picket_b": 0.10, "hedge": 0.20,
               "tall_hedge": 0.08, "open": 0.22}
FURNITURE = ("street_lamp", "parking_lamp", "bench", "waste_basket")

_W = "Prefabs/Structures/Walls/"
# Models (all ship with the game; sizes from the game files, the length runs
# along +X from the pivot like the tested pole fence). Not seen in Workbench.
MAPPING = {
    # dry stone garden wall, 1.2 m high, 0.5 m thick, 4 m pieces
    "garden_wall": {"prefab": ["{6B08AEEC99A1CFE8}" + _W + "Stone/StoneWall_02/StoneWall_02_4m_v1.et",
                               "{1BF9335AB2008B33}" + _W + "Stone/StoneWall_02/StoneWall_02_4m_v2.et",
                               "{FE657FA3BEE51C58}" + _W + "Stone/StoneWall_02/StoneWall_02_4m_v3.et"],
                    "lengths_m": [4.0, 4.0, 4.0], "slope_tol_m": 0.3, "yaw_offset": 270.0,
                    "scale": 1.0},
    # wooden garden fences, 1.2 m high, 8, 4 and 2 m pieces
    "garden_fence": {"prefab": ["{AB044B4917B05086}" + _W + "Wooden/WoodenFence_01/WoodenFence_01_8m.et",
                                "{4A9F6EFA33F8FBE0}" + _W + "Wooden/WoodenFence_01/WoodenFence_01_4m.et",
                                "{3A52FC23A1DCAE53}" + _W + "Wooden/WoodenFence_01/WoodenFence_01_2m.et"],
                     "lengths_m": [8.0, 4.0, 2.0], "slope_tol_m": 0.3, "yaw_offset": 270.0,
                     "scale": 1.0},
    "garden_fence_b": {"prefab": ["{666D8B9954F6E00D}" + _W + "Wooden/WoodenFence_03/WoodenFence_03_8m.et",
                                  "{87F6AE2A70BE4B6B}" + _W + "Wooden/WoodenFence_03/WoodenFence_03_4m.et",
                                  "{F73B3CF3E29A1ED8}" + _W + "Wooden/WoodenFence_03/WoodenFence_03_2m.et"],
                       "lengths_m": [7.9, 4.0, 2.0], "slope_tol_m": 0.3, "yaw_offset": 270.0,
                       "scale": 1.0},
    # hedges: a row of bushes (dog rose 1.8 m high, 2.2 m across; juniper
    # 4.5 m high, 3.2 m across), one every spacing_m, pivot in the middle
    "garden_hedge": {"prefab": "{AED5759B653DF6D0}Prefabs/Vegetation/Bush/b_rosa_canina_1s.et",
                     "spacing_m": 1.5, "yaw_offset": 0.0, "scale": 1.0},
    "garden_hedge_tall": {"prefab": "{6C454FA2B0FAFAEE}Prefabs/Vegetation/Bush/b_juniperus_communis_1s.et",
                          "spacing_m": 2.0, "yaw_offset": 0.0, "scale": 1.0},
    # street furniture
    "street_lamp": {"prefab": "{E021E2FFF02ADF0C}Prefabs/Structures/Infrastructure/Lamps/"
                              "LampStreet_E_01/LampStreet_E_01_4m.et",
                    "yaw_offset": 0.0, "scale": 1.0},
    "parking_lamp": {"prefab": "{B9003EF716A534D4}Prefabs/Structures/Infrastructure/Lamps/"
                               "LampStreet_E_02/LampStreet_E_02_single.et",
                     "yaw_offset": 0.0, "scale": 1.0},
    "bench": {"prefab": ["{5BAA975FE04E94EF}Prefabs/Props/Civilian/BenchStreet/StreetBench_01/"
                         "BenchStreet_01_green.et",
                         "{33C0565C5FE1ED74}Prefabs/Props/Civilian/BenchStreet/BenchStreet_02.et"],
              "yaw_offset": 0.0, "scale": 1.0},
    "waste_basket": {"prefab": ["{32CDE9FE3FB35D51}Prefabs/Props/Garbage/Bins/BinStreet_01.et",
                                "{5E99DD1E8377D27F}Prefabs/Props/Garbage/Bins/TrashBin_02.et"],
                     "yaw_offset": 0.0, "scale": 1.0},
}

# roads that make a street side (not paths, driveways or tracks)
_NOT_STREET = {"footway", "path", "steps", "pedestrian", "bridleway", "cycleway", "track",
               "service", "construction", "proposed", "corridor", "platform"}
_FOOT = {"footway", "path", "steps", "pedestrian", "bridleway", "cycleway"}


def settings(profile):
    """The profile's `output.objects.streetscape` with the defaults, or None
    when it is off (missing, false, or `enabled: false`)."""
    out = (getattr(profile, "output", None) or {}).get("objects")
    if not isinstance(out, dict):
        return None
    cfg = out.get("streetscape")
    if cfg is True:
        cfg = {}
    if not isinstance(cfg, dict) or cfg.get("enabled") is False:
        return None
    s = {"parcels": None, "parcels_layer": None, "use_field": "Land_Use_Code",
         "residential": ["1", "2"], "commercial": ["5"], "commercial_exclude": [],
         "mix": dict(DEFAULT_MIX),
         "median_roads": [], "beach_roads": [], "lamps": True, "furniture": True,
         "gardens": True}
    s.update({k: v for k, v in cfg.items() if k != "enabled"})
    return s


def _h(*parts) -> int:
    return zlib.crc32(":".join(str(p) for p in parts).encode())


def pick_kind(key, mix) -> str:
    """The boundary kind of a lot: its hash's share of `mix`."""
    total = sum(float(v) for v in mix.values() if float(v) > 0) or 1.0
    u = (_h("lot", key) % 100000) / 100000.0 * total
    acc = 0.0
    for kind, w in mix.items():
        w = float(w)
        if w <= 0:
            continue
        acc += w
        if u < acc:
            return kind
    return next(iter(mix))


def _code_ok(value, prefixes) -> bool:
    v = "" if value is None or (isinstance(value, float) and math.isnan(value)) else str(value).strip()
    return bool(v) and any(v.startswith(str(p)) for p in prefixes)


def _bearing(dx, dy) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


def _road_segments(roads):
    """[(LineString segment, highway, half width)] of the street lines."""
    from shapely.geometry import LineString
    from .roadlayer import base_class, tag_for_highway
    from .objects import _lines_of
    out = []
    for geom, hw in roads:
        if base_class(hw) in _NOT_STREET:
            continue
        half = float(tag_for_highway(hw or "")["width"]) / 2.0
        for ln in _lines_of(geom):
            c = list(ln.coords)
            for a, b in zip(c, c[1:]):
                if a != b:
                    out.append((LineString([a[:2], b[:2]]), hw, half))
    return out


def front_lines(parcels, roads, *, all_lots=None, buildings=None, driveways=None, mix=None,
                key_field=None, notes=None):
    """The garden boundary lines of lots: [(LineString, kind)].

    parcels: GeoDataFrame of the (residential) lot polygons that get lines
    (grid CRS); all_lots: every lot polygon of the map, residential or not
    (the street is what no lot covers; default: parcels). roads:
    [(geometry, highway)]. buildings: footprint geometries; driveways:
    driveway lines. key_field: the column whose value picks a lot's kind
    (default its row number). See the module notes."""
    import numpy as np
    import shapely
    from shapely import STRtree
    from shapely.geometry import LineString, Point
    from shapely.geometry.polygon import orient
    mix = mix or DEFAULT_MIX
    notes = {} if notes is None else notes
    segs = _road_segments(roads)
    if not segs or parcels is None or not len(parcels):
        return []
    seg_geoms = [s for s, _h_, _w in segs]
    seg_tree = STRtree(seg_geoms)
    lots = list(all_lots) if all_lots is not None else \
        [g for g in parcels.geometry if g is not None and not g.is_empty]
    lot_tree = STRtree(lots)
    blist = [b for b in (buildings if buildings is not None else []) if b is not None]
    btree = STRtree(blist) if blist else None
    dlist = [d for d in (driveways if driveways is not None else []) if d is not None]
    dtree = STRtree(dlist) if dlist else None
    keys = list(parcels[key_field]) if key_field and key_field in parcels.columns else \
        [None] * len(parcels)
    out = []
    for idx, (geom, key) in enumerate(zip(parcels.geometry, keys)):
        if geom is None or geom.is_empty:
            continue
        kind = pick_kind(key if key is not None else idx, mix)
        if kind == "open" or kind not in KIND_KEY:
            notes["open_lots"] = notes.get("open_lots", 0) + 1
            continue
        polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        for poly in polys:
            if poly.geom_type != "Polygon" or poly.area < 20:
                continue
            poly = orient(poly, 1.0)                      # interior on the left
            ring = shapely.segmentize(LineString(poly.exterior.coords), FRONT_STEP_M)
            c = np.asarray(ring.coords)[:, :2]
            mids = (c[:-1] + c[1:]) / 2.0
            d = c[1:] - c[:-1]
            ln = np.hypot(d[:, 0], d[:, 1])
            ok = ln > 1e-6
            t = np.zeros_like(d)
            t[ok] = d[ok] / ln[ok, None]
            left = np.stack([-t[:, 1], t[:, 0]], axis=1)   # into the lot
            front = np.zeros(len(mids), bool)
            for i in range(len(mids)):
                if not ok[i]:
                    continue
                m = Point(mids[i])
                j, dist = seg_tree.query_nearest(m, return_distance=True, max_distance=FRONT_MAX_M)
                if len(j) == 0:
                    continue
                s = seg_geoms[int(j[0])]
                (ax, ay), (bx, by) = s.coords
                rb = _bearing(bx - ax, by - ay)
                fb = _bearing(t[i, 0], t[i, 1])
                ang = abs((fb - rb + 90.0) % 180.0 - 90.0)
                if ang > FRONT_ANGLE_DEG:
                    continue
                # the road side of the piece is outside every lot (the street)
                out_pt = Point(mids[i] - left[i] * 1.0)
                if any(lots[int(k)].contains(out_pt) for k in lot_tree.query(out_pt)):
                    continue
                front[i] = True
            if not front.any():
                continue
            # consecutive front pieces into lines (the ring wraps around)
            n = len(front)
            if front.all():
                runs = [list(range(n))]
            else:
                start = int(np.argmin(front))            # a non-front piece
                runs, cur = [], []
                for k in range(1, n + 1):
                    i = (start + k) % n
                    if front[i]:
                        cur.append(i)
                    elif cur:
                        runs.append(cur)
                        cur = []
                if cur:
                    runs.append(cur)
            for run in runs:
                pts = [c[run[0]] + left[run[0]] * INSET_M]
                for a, b in zip(run, run[1:] + [None]):
                    nb = left[a] if b is None else (left[a] + left[b])
                    nn = np.hypot(*nb) or 1.0
                    pts.append(c[a + 1] + nb / nn * INSET_M)
                line = LineString([tuple(p) for p in pts])
                if line.length < MIN_LINE_M:
                    continue
                out += [(part, kind) for part in
                        _open_line(line, poly, kind, key if key is not None else idx,
                                   btree, blist, dtree, dlist, notes)]
    return out


def _open_line(line, lot, kind, key, btree, blist, dtree, dlist, notes):
    """A front line with its gaps: off the buildings, a driveway, a gate."""
    import shapely
    from shapely.geometry import Point
    from .objects import _cut_line, _lines_of
    spans = []
    total = line.length
    # a mapped driveway that crosses it
    driveway = False
    if dtree is not None:
        for i in dtree.query(line.buffer(1.0)):
            dl = dlist[int(i)]
            x = dl.intersection(line.buffer(1.0))
            if x.is_empty:
                continue
            at = line.project(x.centroid)
            spans.append((at - DRIVEWAY_M / 2, at + DRIVEWAY_M / 2))
            driveway = True
    if not driveway and total >= DRIVEWAY_MIN_FRONT_M:
        end = _h("drive", key) % 2
        a = DRIVEWAY_END_M if end == 0 else total - DRIVEWAY_END_M - DRIVEWAY_M
        spans.append((a, a + DRIVEWAY_M))
        notes["driveways_made"] = notes.get("driveways_made", 0) + 1
    # the house: its outline is kept clear, and a gate faces its middle
    near = []
    if btree is not None:
        near = [blist[int(i)] for i in btree.query(lot) if blist[int(i)].intersects(lot)]
    if near:
        house = max(near, key=lambda b: b.area)
        at = line.project(house.centroid)
        if GATE_M < at < total - GATE_M and all(not (a - 1.5 < at < b + 1.5) for a, b in spans):
            spans.append((at - GATE_M / 2, at + GATE_M / 2))
    spans = [(max(0.0, a), min(total, b)) for a, b in spans if b > 0 and a < total]
    parts = _cut_line(line, spans)
    if near:
        clear = shapely.unary_union([b.buffer(HOUSE_CLEAR_M) for b in near])
        parts = [q for p in parts for q in _lines_of(p.difference(clear))]
    return [p for p in parts if p.length >= MIN_LINE_M]


def _read_parcels(cfg, area):
    import geopandas as gpd
    path = cfg.get("parcels")
    if not path or not os.path.exists(path):
        return None
    kw = {"layer": cfg["parcels_layer"]} if cfg.get("parcels_layer") else {}
    g = gpd.read_file(path, **kw)
    if not len(g):
        return g.set_crs(area.crs, allow_override=True) if g.crs is None else g.to_crs(area.crs)
    g = g.to_crs(area.crs)
    left, bottom, right, top = area.bounds
    return g.cx[left - 50:right + 50, bottom - 50:top + 50]


def _roads_named(gdf):
    """[(LineString, highway, name, oneway)] of a road frame."""
    from .objects import _lines_of
    out = []
    if gdf is None or not len(gdf):
        return out
    hws = list(gdf["highway"]) if "highway" in gdf.columns else [""] * len(gdf)
    names = list(gdf["name"]) if "name" in gdf.columns else [None] * len(gdf)
    ones = list(gdf["oneway"]) if "oneway" in gdf.columns else [None] * len(gdf)
    for geom, hw, nm, ow in zip(gdf.geometry, hws, names, ones):
        nm = nm if isinstance(nm, str) else None
        for ln in _lines_of(geom):
            out.append((ln, hw if isinstance(hw, str) else "", nm, ow in ("yes", "1", True)))
    return out


def _sample(line, spacing, offset=0.0):
    """(point, unit tangent) every `spacing` along a line, from `offset`."""
    out = []
    d = offset
    while d <= line.length:
        p = line.interpolate(d)
        q = line.interpolate(min(line.length, d + 0.5))
        r = line.interpolate(max(0.0, d - 0.5))
        tx, ty = q.x - r.x, q.y - r.y
        n = math.hypot(tx, ty) or 1.0
        out.append(((p.x, p.y), (tx / n, ty / n)))
        d += spacing
    return out


def furniture(area, cfg, *, parcels, named_roads, roads_clear, buildings,
              parking=None, benches=None, bins=None, lamps_mapped=None, ocean=None, notes=None):
    """Street furniture points: [(x, y, kind, yaw)] in the grid CRS.

    parcels: every lot (with `use_field`); named_roads: _roads_named();
    roads_clear: an objects._Roads (keeps things off road surfaces);
    buildings: footprint geometries; parking: amenity=parking areas;
    benches, bins, lamps_mapped: mapped points (OSM amenity=bench,
    amenity=waste_basket, highway=street_lamp; a mapped lamp stands also
    outside downtown); ocean: bool grid on `area` (sea side)."""
    import shapely
    from shapely import STRtree
    from shapely.geometry import Point
    from .roadlayer import base_class, tag_for_highway
    notes = {} if notes is None else notes
    pts = []
    blist = [b for b in (buildings if buildings is not None else []) if b is not None]
    btree = STRtree(blist) if blist else None

    def free(x, y, gap=0.4):
        # off buildings and off the carriageways; a sidewalk (footway) is fine
        if not _on(area, x, y):
            return False
        p = Point(x, y)
        if btree is not None and any(blist[int(i)].distance(p) < gap
                                     for i in btree.query(p.buffer(gap))):
            return False
        return roads_clear is None or not len(roads_clear) or roads_clear.clear(x, y, 0.3, vehicles=True)

    # downtown: the commercial lots, closed over the streets between them
    downtown = None
    if parcels is not None and len(parcels) and cfg.get("use_field") in parcels.columns:
        com = [g for g, v in zip(parcels.geometry, parcels[cfg["use_field"]])
               if g is not None and _code_ok(v, cfg.get("commercial") or [])
               and not _code_ok(v, cfg.get("commercial_exclude") or [])]
        if com:
            downtown = shapely.unary_union([g.buffer(14.0) for g in com]).buffer(-6.0)
            # a lone shop, inn or church lot among the houses is no downtown
            parts = [q for q in getattr(downtown, "geoms", [downtown])
                     if q.area >= DOWNTOWN_MIN_M2]
            notes["downtown_ha"] = round(sum(q.area for q in parts) / 1e4, 1)
            downtown = shapely.unary_union(parts) if parts else None
    lot_list = [] if parcels is None else [g for g in parcels.geometry
                                           if g is not None and not g.is_empty]
    lot_tree = STRtree(lot_list) if lot_list else None
    lamps = 0
    mapped_lamps = [p for p in (lamps_mapped or []) if p is not None and p.geom_type == "Point"
                    and _on(area, p.x, p.y)]
    if cfg.get("lamps", True):
        for p in mapped_lamps:
            pts.append((p.x, p.y, "street_lamp", float(_h("ml", round(p.x), round(p.y)) % 360)))
    notes["mapped_lamps"] = len(mapped_lamps) if cfg.get("lamps", True) else 0
    if cfg.get("lamps", True) and downtown is not None and not downtown.is_empty:
        main = set(cfg.get("median_roads") or [])
        same = {}
        for ln, hw, nm, _ow in named_roads:
            if nm:
                same.setdefault(nm, []).append(ln)
        for ln, hw, nm, ow in named_roads:
            if base_class(hw) in _NOT_STREET or ln.distance(downtown) > 15.0:
                continue
            half = float(tag_for_highway(hw)["width"]) / 2.0
            others = [o for o in same.get(nm, []) if o is not ln] if nm else []
            step = LAMP_SPACING_M if nm in main else LAMP_SIDE_STREET_M
            for side in (1.0, -1.0):
                start = (_h("lamp", round(ln.length), nm) % 100) / 100.0 * step
                start = (start + (step / 2.0 if side < 0 else 0.0)) % step
                for (x, y), (tx, ty) in _sample(ln, step, start):
                    nx, ny = -ty * side, tx * side
                    off = _lamp_offset(x, y, nx, ny, half, lot_list, lot_tree)
                    lx, ly = x + nx * off, y + ny * off
                    # the lamp, not the centreline: a wide main street's
                    # carriageways can lie outside the closed lots
                    if not downtown.contains(Point(lx, ly)):
                        continue
                    # the median of a divided road: benches, not lamps
                    if any(o.distance(Point(lx, ly)) < MEDIAN_WIDTH_M[1] / 2.0 and
                           o.distance(Point(x, y)) < MEDIAN_WIDTH_M[1] and
                           o.distance(Point(lx, ly)) < o.distance(Point(x, y)) for o in others):
                        continue
                    if not free(lx, ly):
                        continue
                    if any(math.hypot(lx - p.x, ly - p.y) < step / 2.0 for p in mapped_lamps):
                        continue
                    pts.append((lx, ly, "street_lamp", _bearing(-ty * side, tx * side)))
                    lamps += 1
                    if lamps % BIN_EVERY_LAMPS == 0:
                        bx, by = lx + tx * 0.9, ly + ty * 0.9
                        if free(bx, by, 0.3):
                            pts.append((bx, by, "waste_basket", _bearing(-tx, -ty)))
    notes["street_lamps"] = lamps
    # parking lots: tall lamps on a grid
    plamps = 0
    if cfg.get("lamps", True) and parking is not None:
        for g in parking:
            for poly in (getattr(g, "geoms", None) or [g]):
                if poly.geom_type != "Polygon" or poly.area < PARKING_MIN_M2:
                    continue
                inner = poly.buffer(-2.5)
                if inner.is_empty:
                    continue
                x0, y0, x1, y1 = inner.bounds
                ox = (_h("park", round(x0), round(y0)) % 100) / 100.0 * PARKING_LAMP_M
                y = y0 + PARKING_LAMP_M / 2.0
                while y < y1:
                    x = x0 + (ox % PARKING_LAMP_M) / 2.0 + PARKING_LAMP_M / 4.0
                    while x < x1:
                        if inner.contains(Point(x, y)) and free(x, y, 0.8):
                            pts.append((x, y, "parking_lamp", float(_h("py", round(x), round(y)) % 4) * 90.0))
                            plamps += 1
                        x += PARKING_LAMP_M
                    y += PARKING_LAMP_M
    notes["parking_lamps"] = plamps
    if not cfg.get("furniture", True):
        return pts
    mapped = [(p.x, p.y) for p in (benches or []) if p is not None and p.geom_type == "Point"]
    for x, y in mapped:
        if _on(area, x, y):
            pts.append((x, y, "bench", _face_road(x, y, named_roads)))
    for p in (bins or []):
        if p is not None and p.geom_type == "Point" and _on(area, p.x, p.y):
            pts.append((p.x, p.y, "waste_basket", 0.0))
    notes["mapped_benches"] = len(mapped)
    notes["mapped_bins"] = sum(1 for p in (bins or []) if p is not None and p.geom_type == "Point")
    ours = []

    def bench(x, y, yaw, why):
        if not free(x, y, 0.5):
            return
        if any(math.hypot(x - a, y - b) < NEAR_MAPPED_M for a, b in mapped):
            return
        ours.append((x, y, yaw))
        pts.append((x, y, "bench", yaw))
        notes[why] = notes.get(why, 0) + 1
        if len(ours) % BIN_EVERY == 0:
            r = math.radians(yaw)
            bx, by = x + math.cos(r) * 1.4, y - math.sin(r) * 1.4     # beside it, along +X
            if free(bx, by, 0.3):
                pts.append((bx, by, "waste_basket", yaw))
                notes["bins_made"] = notes.get("bins_made", 0) + 1

    # the median of a divided road (two carriageways of the same name)
    med = set(cfg.get("median_roads") or [])
    for i_ln, (ln, hw, nm, ow) in enumerate(named_roads):
        if nm not in med:
            continue
        # (index, line): the index, not id(), decides which carriageway
        # places a bench, so every run gives the same rows
        others = [(j, o2) for j, (o2, _h2, n2, _o2) in enumerate(named_roads)
                  if n2 == nm and j != i_ln]
        for (x, y), (tx, ty) in _sample(ln, MEDIAN_BENCH_M, MEDIAN_BENCH_M / 2.0):
            p = Point(x, y)
            best = None
            for j, o in others:
                dd = o.distance(p)
                if MEDIAN_WIDTH_M[0] <= dd <= MEDIAN_WIDTH_M[1] and (best is None or dd < best[1]):
                    best = (o, dd, j)
            if best is None:
                continue
            q = best[0].interpolate(best[0].project(p))
            # the other carriageway runs alongside (not a side street)
            q2 = best[0].interpolate(min(best[0].length, best[0].project(p) + 2.0))
            q1 = best[0].interpolate(max(0.0, best[0].project(p) - 2.0))
            ox, oy = q2.x - q1.x, q2.y - q1.y
            on = math.hypot(ox, oy) or 1.0
            if abs(ox / on * tx + oy / on * ty) < math.cos(math.radians(20)):
                continue
            # one carriageway places them (the one the hash picks), not both
            if (_h("med", round((x + q.x) / 2 / 20), round((y + q.y) / 2 / 20)) % 2) and \
                    i_ln > best[2]:
                continue
            mx, my = (x + q.x) / 2.0, (y + q.y) / 2.0
            if any(math.hypot(mx - a, my - b) < MEDIAN_BENCH_M / 2.0 for a, b, _y in ours):
                continue
            side = 1.0 if (_h("face", round(mx), round(my)) % 2) else -1.0
            bench(mx, my, _bearing(-ty * side, tx * side), "median_benches")
    # the sea side of a beach road, facing the sea
    beach = set(cfg.get("beach_roads") or [])
    if beach and ocean is not None:
        for ln, hw, nm, ow in named_roads:
            if nm not in beach:
                continue
            half = float(tag_for_highway(hw)["width"]) / 2.0
            for (x, y), (tx, ty) in _sample(ln, BEACH_BENCH_M, BEACH_BENCH_M / 2.0):
                for side in (1.0, -1.0):
                    nx, ny = -ty * side, tx * side
                    if _is_sea(area, ocean, x + nx * 60.0, y + ny * 60.0):
                        bx, by = x + nx * (half + BEACH_OFFSET_M), y + ny * (half + BEACH_OFFSET_M)
                        bench(bx, by, _bearing(nx, ny), "beach_benches")
                        break
    return pts


def _lamp_offset(x, y, nx, ny, half, lots, tree):
    """How far from a street's centreline its lamp stands, along the unit
    normal (nx, ny): on the sidewalk in front of the first lot line (see
    LAMP_* above), else LAMP_OFFSET_M past the road's edge."""
    from shapely.geometry import LineString, Point
    default = half + LAMP_OFFSET_M
    if tree is None:
        return default
    ray = LineString([(x, y), (x + nx * LAMP_LOT_SEARCH_M, y + ny * LAMP_LOT_SEARCH_M)])
    best = None
    for i in tree.query(ray):
        hit = ray.intersection(lots[int(i)])
        if hit.is_empty:
            continue
        d = Point(x, y).distance(hit)
        if best is None or d < best:
            best = d
    if best is None or best <= half:
        return default
    walk = best - half
    back = LAMP_KERB_BACK_M if walk >= LAMP_WIDE_WALK_M else LAMP_LOT_BACK_M
    return max(half + 0.3, best - back)


def _on(area, x, y):
    left, bottom, right, top = area.bounds
    return left <= x <= right and bottom <= y <= top


def _is_sea(area, ocean, x, y):
    try:
        col, row = ~area.transform * (x, y)
        r, c = int(row), int(col)
        return 0 <= r < ocean.shape[0] and 0 <= c < ocean.shape[1] and bool(ocean[r, c])
    except Exception:
        return False


def _face_road(x, y, named_roads):
    """The yaw that turns a bench's front (+Z) toward the nearest road."""
    from shapely.geometry import Point
    p = Point(x, y)
    best = None
    for ln, _hw, _nm, _ow in named_roads:
        d = ln.distance(p)
        if best is None or d < best[0]:
            best = (d, ln)
    if best is None or best[0] > 40.0:
        return float(_h("by", round(x), round(y)) % 360)
    q = best[1].interpolate(best[1].project(p))
    return _bearing(q.x - x, q.y - y)


# ---------------------------------------------------------------------------
# The export step (sources) and the placement step (rows)
# ---------------------------------------------------------------------------
def export_streetscape(bundle, area, profile, *, roads=None, ocean=None, use_osm=True,
                       debug=False):
    """Write objects/garden_lines.geojson and objects/street_furniture.geojson
    for a profile with output.objects.streetscape (remove them when it is
    off). roads: the map's road lines (roads.load_roads). Returns a report
    dict, or None when the option is off."""
    import geopandas as gpd
    odir = os.path.join(bundle, "objects")
    cfg = settings(profile)
    paths = [os.path.join(odir, FILE_GARDEN), os.path.join(odir, FILE_STREET)]
    if cfg is None:
        for p in paths:
            if os.path.exists(p):
                os.remove(p)
        return None
    os.makedirs(odir, exist_ok=True)
    from . import osm
    from .objects import _fetch_osm, _roads_of, _lines_of
    snap = osm.snapshot_setting(profile, area)
    kw = {"cache_dir": None, "use_osm": use_osm, "snap": snap}
    rep = {"notes": {}}
    notes = rep["notes"]
    parcels = _read_parcels(cfg, area)
    if parcels is None:
        print(f"  streets: no parcel file ({cfg.get('parcels')}): no garden boundaries "
              "and no downtown")
    rlist = []
    if roads is not None and len(roads):
        hws = list(roads["highway"]) if "highway" in roads.columns else [""] * len(roads)
        rlist = [(g, h if isinstance(h, str) else "") for g, h in zip(roads.geometry, hws)
                 if g is not None]
    # buildings: the footprints this export gathered
    bpath = os.path.join(odir, "buildings.geojson")
    buildings = []
    if os.path.exists(bpath):
        bg = gpd.read_file(bpath)
        if len(bg):
            buildings = list(bg.to_crs(area.crs).geometry)
    # OSM: named roads, driveways, parking, benches, bins, mapped hedges and
    # retaining walls (the snapshot when the profile has one)
    osm_roads = _fetch_osm(area, {"highway": True}, "highway", keep_geom="line", **kw)
    named = _roads_named(osm_roads if osm_roads is not None and len(osm_roads)
                         else roads)
    driveways = []
    if osm_roads is not None and len(osm_roads) and "service" in osm_roads.columns:
        driveways = [g for g, s in zip(osm_roads.geometry, osm_roads["service"])
                     if s in ("driveway",)]
    garden = []
    if cfg.get("gardens", True) and parcels is not None and len(parcels):
        field = cfg.get("use_field")
        if field in parcels.columns:
            res = parcels[[_code_ok(v, cfg.get("residential") or []) for v in parcels[field]]]
        else:
            res = parcels
            notes["no_use_field"] = True
        key_field = next((k for k in ("APN", "Citybase_APN", "apn", "PARCEL_ID", "Parcel_ID")
                          if k in parcels.columns), None)
        # every lot decides where the street is (what no lot covers); the
        # residential ones get lines
        garden += front_lines(res, rlist, all_lots=[g for g in parcels.geometry
                                                     if g is not None and not g.is_empty],
                              buildings=buildings, driveways=driveways,
                              mix=cfg.get("mix") or DEFAULT_MIX, key_field=key_field,
                              notes=notes)
        notes["residential_lots"] = int(len(res))
    barriers = _fetch_osm(area, {"barrier": ["hedge", "retaining_wall"]}, "garden_barriers",
                          keep_geom=None, **kw)
    if barriers is not None and len(barriers) and "barrier" in barriers.columns:
        for g, b in zip(barriers.geometry, barriers["barrier"]):
            kind = "hedge" if b == "hedge" else "stone_wall" if b == "retaining_wall" else None
            if kind:
                garden += [(ln, kind) for ln in _lines_of(g)]
                notes[f"mapped_{b}"] = notes.get(f"mapped_{b}", 0) + 1
    gl = gpd.GeoDataFrame({"kind": [k for _l, k in garden]},
                          geometry=[l for l, _k in garden], crs=area.crs)
    _write(gl, paths[0])
    by_kind = {}
    for l, k in garden:
        by_kind[k] = round(by_kind.get(k, 0.0) + l.length, 1)
    rep["garden_m"] = by_kind
    # street furniture
    parking = None
    am = _fetch_osm(area, {"amenity": ["parking", "bench", "waste_basket"]}, "street_amenities",
                    keep_geom=None, **kw)
    benches = bins = None
    if am is not None and len(am) and "amenity" in am.columns:
        under = am["parking"] if "parking" in am.columns else [None] * len(am)
        parking = [g for g, a, u in zip(am.geometry, am["amenity"], under)
                   if a == "parking" and g is not None and g.geom_type in ("Polygon", "MultiPolygon")
                   and u not in ("underground", "multi-storey", "rooftop")]
        benches = [g for g, a in zip(am.geometry, am["amenity"]) if a == "bench"]
        bins = [g for g, a in zip(am.geometry, am["amenity"]) if a == "waste_basket"]
    lamp_pts = _fetch_osm(area, {"highway": ["street_lamp"]}, "street_lamps", keep_geom=None, **kw)
    lamps_mapped = [] if lamp_pts is None or not len(lamp_pts) else \
        [g for g in lamp_pts.geometry if g is not None and g.geom_type == "Point"]
    pts = furniture(area, cfg, parcels=parcels, named_roads=named,
                    roads_clear=_roads_of(rlist, area) if rlist else None,
                    buildings=buildings, parking=parking, benches=benches, bins=bins,
                    lamps_mapped=lamps_mapped,
                    ocean=ocean, notes=notes)
    from shapely.geometry import Point
    sf = gpd.GeoDataFrame({"kind": [k for _x, _y, k, _w in pts],
                           "yaw": [round(float(w), 2) for _x, _y, _k, w in pts]},
                          geometry=[Point(x, y) for x, y, _k, _w in pts], crs=area.crs)
    _write(sf, paths[1])
    rep["furniture"] = {k: sum(1 for p in pts if p[2] == k) for k in FURNITURE}
    print(f"  streets: garden boundaries "
          + ", ".join(f"{k} {v / 1000:.1f} km" for k, v in sorted(by_kind.items()))
          + f" on {notes.get('residential_lots', 0)} residential lots; "
          + ", ".join(f"{v} {k.replace('_', ' ')}s" for k, v in rep["furniture"].items())
          + (f" (OSM snapshot {os.path.basename(snap)})" if snap else ""))
    return rep


def _write(gdf, path):
    from .objects import _geojson_if_changed
    import json
    if not len(gdf):
        with open(path, "w") as f:
            json.dump({"type": "FeatureCollection", "features": []}, f)
        return
    _geojson_if_changed(gdf.to_crs("EPSG:4326"), path)


def read_sources(odir, area):
    """{"garden": lines with kind, "street": points with kind and yaw} of
    the files in odir; a missing file is no entry."""
    import geopandas as gpd
    out = {}
    for key, name in (("garden", FILE_GARDEN), ("street", FILE_STREET)):
        path = os.path.join(odir, name)
        if not os.path.exists(path):
            continue
        try:
            g = gpd.read_file(path)
        except Exception:
            continue
        g = g.to_crs(area.crs) if len(g) else gpd.GeoDataFrame(
            {"kind": [], "yaw": []}, geometry=[], crs=area.crs)
        out[key] = g
    return out


def _keep_out_of(g, models, notes):
    """The garden lines `g` with the placed building models cut out
    (MODEL_CLEAR_M around each model's footprint): a model may reach past
    its outline, and a wall laid off the outline would run through it."""
    import geopandas as gpd
    import shapely
    from shapely import STRtree
    from .objects import _lines_of
    polys = [m.buffer(MODEL_CLEAR_M, join_style=2) for m in models if m is not None]
    if not polys:
        return g
    tree = STRtree(polys)
    geoms, kinds, cut = [], [], 0.0
    for geom, kind in zip(g.geometry, g["kind"]):
        if geom is None or geom.is_empty:
            continue
        hit = tree.query(geom, predicate="intersects")
        if len(hit):
            rest = geom.difference(shapely.unary_union([polys[int(i)] for i in hit]))
            cut += geom.length - rest.length
            parts = [p for p in _lines_of(rest) if p.length >= MIN_LINE_M]
        else:
            parts = [geom]
        geoms += parts
        kinds += [kind] * len(parts)
    notes["cut_by_models_m"] = round(cut, 1)
    return gpd.GeoDataFrame({"kind": kinds}, geometry=geoms, crs=g.crs)


def place(src, area, reg, mapping, roads, notes, models=None):
    """CSV rows of the streetscape sources: (wall rows, fence rows, site
    rows). Garden lines are laid as fence pieces (objects.line_instances,
    no cap); hedge bushes stand in the middle of their piece, turned by the
    hash; furniture takes its key's model. models: the placed building
    models' footprints (grid CRS): the lines are cut around them and no
    furniture stands in one. Each row's "garden" names its kind."""
    from .objects import line_instances, _models, _hash, _dem_height, _on_map
    walls, fences, sites = [], [], []
    models = [m for m in (models or []) if m is not None]
    g = src.get("garden")
    if g is not None and len(g) and models:
        g = _keep_out_of(g, models, notes)
    if g is not None and len(g):
        for kind, key in KIND_KEY.items():
            sub = g[g["kind"] == kind]
            if not len(sub):
                continue
            entry = dict(mapping.get(key) or MAPPING[key])
            lnotes = {}
            rows = line_instances(sub, area, reg, entry, kind=KIND_CSV[kind], cap=None,
                                  roads=roads, notes=lnotes)
            if kind in HEDGES:
                for r in rows:
                    b = math.radians(r["yaw"] - float(entry.get("yaw_offset", 0.0)))
                    half = r.get("length_m", 0.0) / 2.0
                    r["x"] += math.sin(b) * half
                    r["z"] += math.cos(b) * half
                    left, bottom, _r, _t = area.bounds
                    r["y"] = _dem_height(reg, area, r["x"] + left, r["z"] + bottom)
                    r["yaw"] = float(_hash(r["x"], r["z"], "hedge") % 360)
            for r in rows:
                r["garden"] = kind
                if kind not in HEDGES:
                    # the piece as laid (pivot at its start, along the bearing)
                    b = math.radians(r["yaw"] - float(entry.get("yaw_offset", 0.0)))
                    ln = r.get("length_m", 0.0)
                    r["seg"] = (r["x"], r["z"], r["x"] + math.sin(b) * ln,
                                r["z"] + math.cos(b) * ln)
            notes[kind] = {"pieces": len(rows), **lnotes}
            (walls if KIND_CSV[kind] == "wall" else fences).extend(rows)
    s = src.get("street")
    if s is not None and len(s):
        left, bottom, _r, _t = area.bounds
        yaws = list(s["yaw"]) if "yaw" in s.columns else [0.0] * len(s)
        mtree = None
        if models:
            from shapely import STRtree
            mtree = STRtree([m.buffer(FURNITURE_MODEL_CLEAR_M, join_style=2) for m in models])
        in_model = 0
        for geom, kind, yaw in zip(s.geometry, s["kind"], yaws):
            if geom is None or geom.is_empty or not _on_map(area, geom.x, geom.y):
                continue
            if mtree is not None and len(mtree.query(geom, predicate="intersects")):
                in_model += 1
                continue
            entry = mapping.get(kind) or MAPPING.get(kind) or {}
            choices = _models(entry)
            if not choices:
                continue
            prefab = choices[_hash(geom.x, geom.y, kind) % len(choices)]
            yaw = 0.0 if yaw is None or (isinstance(yaw, float) and math.isnan(yaw)) else float(yaw)
            sites.append({"prefab": prefab, "kind": "sites", "site": kind,
                          "x": geom.x - left, "z": geom.y - bottom,
                          "y": _dem_height(reg, area, geom.x, geom.y),
                          "yaw": (yaw + float(entry.get("yaw_offset", 0.0))) % 360.0,
                          "scale": float(entry.get("scale", 1.0))})
        counts = {}
        for r in sites:
            counts[r["site"]] = counts.get(r["site"], 0) + 1
        notes["furniture"] = counts
        if in_model:
            notes["furniture_in_a_model"] = in_model
    return walls, fences, sites
