"""Town buildings: each outline gets the stock model that fits it best for
what it is (a house, a shop, a church...). Used by a profile that sets
`output.objects.town` (Carmel); every other profile keeps the size-bucket pick
of objects.building_instances.

Two steps, like the rest of the object export:

  * gather (`load_buildings`, from `sources.buildings` of the profile): the
    footprints from a local file (an Overture or OSM GeoPackage), the OSM tags
    of each (joined by the Overture record id, or by where it stands), the
    land use of the parcel it stands on, and its height. Each gets a `role`:
    house, outbuilding, shop, hotel, church, chapel, civic, school or fire.
    buildings.geojson keeps `role` and `height_m`, so `biome-brain objects
    <bundle>` picks again from the same roles without the files.
  * pick (`town_instances`): per outline, every model of its role's kinds
    (prefab_mapping.json `town_<kind>`, default stockmodels.TOWN_ROWS), along
    the outline and turned 90 degrees, on its middle and on its centroid,
    scored by how well the model's box matches the outline (area shared over
    area of both), then by height and by the ground under it; the hash of the
    outline's place picks among the near-best, so the colour variants mix. A
    second model fills what a long or L-shaped outline leaves uncovered. No
    model shares more than OVERLAP_MAX_M2 with another model or a neighbour's
    outline, or reaches farther onto a road than its outline does: then the
    role's later kinds are tried, then every model of the role and the
    outbuildings set off the middle (SHIFT_M); one still crowding by more than
    CROWD_KEEP_M2 is left out (`crowded_left_out`).

Ground. This pick seats every placement on the bundle's heights as the
Workbench plugin will (grounding.seat) and keeps the model's foundation in the
ground all round (no floating corner) and the uphill side at most BURY_MAX_M
over the floor; past that it takes the best it has and counts it. A building
with no front on the street turns round where only that leaves a door one can
use.
"""
from __future__ import annotations

import math
import os

import numpy as np

from . import stockmodels

# --- roles ------------------------------------------------------------------
ROLES = ("house", "outbuilding", "shop", "hotel", "church", "chapel", "civic",
         "school", "fire")
# role -> the kinds of model it may take, in order of preference: a later kind
# is used when no model of the earlier ones fits
ROLE_KINDS = {
    "house": (("house", "house2"),),
    "outbuilding": (("outbuilding",), ("house",)),
    "shop": (("shop", "house2"), ("house",)),
    "hotel": (("house2", "house", "hotel"),),
    "church": (("church", "chapel"), ("civic", "house2", "house")),
    "chapel": (("chapel", "church"), ("house",)),
    "civic": (("civic", "shop", "house2"), ("house",)),
    "school": (("school", "civic", "house2"), ("house",)),
    "fire": (("fire",), ("civic", "house2", "house")),
}
# the kinds a second model on a long or L-shaped outline may be
SECOND_KINDS = {
    "house": ("house", "outbuilding"),
    "outbuilding": ("outbuilding",),
    "shop": ("shop", "house2", "house"),
    "hotel": ("house2", "house"),
    "church": ("civic", "house"),
    "chapel": ("house",),
    "civic": ("civic", "house2", "house"),
    "school": ("school", "house2", "house"),
    "fire": ("civic", "house"),
}

OSM_HOUSE = {"house", "detached", "bungalow", "residential", "cabin", "apartments",
             "semidetached_house", "terrace", "dormitory", "farm", "hut",
             "static_caravan"}
OSM_OUT = {"garage", "garages", "shed", "roof", "carport", "greenhouse", "toilets",
           "service", "barn", "farm_auxiliary", "storage_tank", "hut_shelter"}
OSM_SHOP_BUILDING = {"retail", "commercial", "office", "kiosk", "supermarket"}
OSM_SHOP_AMENITY = {"cafe", "restaurant", "bank", "bar", "pub", "fuel", "fast_food",
                    "ice_cream", "pharmacy"}
OSM_CIVIC_AMENITY = {"townhall", "post_office", "library", "arts_centre", "community_centre",
                     "police", "courthouse", "theatre", "cinema", "clinic"}
OSM_CHURCH_BUILDING = {"church", "chapel", "basilica", "cathedral", "religious", "shrine"}
OVERTURE_SUBTYPE = {"commercial": "shop", "religious": "church", "civic": "civic",
                    "education": "school", "outbuilding": "outbuilding",
                    "residential": "house", "entertainment": "civic", "service": "civic",
                    "agricultural": "outbuilding", "medical": "civic", "transportation": "civic"}

OUT_MAX_M2 = 30.0         # an untagged or "house" outline under this is a garage or shed
SECOND_OUT_M2 = 60.0      # a lot's smaller buildings under this (and under half its
                          # largest) are its garage, studio or shed
TWO_STOREY_M = 7.0        # a building this tall (Overture height) has two storeys
ONE_STOREY_M = 6.0        # ... and one this low has one
# a building's parcel land-use code (Monterey County assessor) -> role, for an
# outline no tag tells about: 5N hotels and inns, 5x other commerce, 7D
# churches, 7E schools, 7x other public land
PARCEL_ROLES = (("5N", "hotel"), ("5W", "outbuilding"), ("5", "shop"), ("7D", "church"),
                ("7E", "school"), ("7", "civic"))

# --- fit --------------------------------------------------------------------
FIT_GROW = 1.2            # a model may be this much longer or wider than its outline,
FIT_PAD_M = 1.0           # plus this (as objects.FIT_GROW / FIT_PAD_M)
NEAR_BEST = 0.05          # placements within this of the best score are equal
OVERLAP_MAX_M2 = 1.0      # (as objects.OVERLAP_MAX_M2)
BURY_MAX_M = 1.2          # the ground at an uphill corner may stand this far over the floor
FLOAT_MAX_M = 0.1         # ... and a corner's ground this far under the foundation
SETTLE_RADIUS_M = 4.0     # for a model without measured feet
DOOR_COST = 0.05          # a placement with no door one can use scores this much less
SECOND_MIN_M2 = 30.0      # a part an outline's model leaves uncovered gets a second
SECOND_MIN_SHARE = 0.2    # model when it is this big and this share of the outline
SECOND_GAIN = 0.12        # ... and the second model covers this share of the outline more
SHIFT_M = 1.5             # a crowded model is tried again this far (and twice it) off the middle
CROWD_KEEP_M2 = 4.0       # a model still crowding its neighbours or the road by more than
                          # this is left out (the outline stays empty)
MERGE_ROLES = ("shop",)   # two side-by-side outlines of these roles ...
MERGE_NARROW_M = 9.0      # ... one narrower than this, are one building when together
MERGE_MAX_M2 = 700.0      # they are no bigger than this
MERGE_MIN_RECT = 0.72     # and fill this share of their rotated rectangle
FRONT_ROLES = ("shop",)   # a model of these roles stands at its outline's street side
FRONT_MAX_M = 6.0         # (the outline side within this of a vehicle road)


def _parcel_role(code):
    code = (code or "").strip().upper()
    if not code:
        return None
    for prefix, role in PARCEL_ROLES:
        if code.startswith(prefix):
            return role
    return None


def role_of(tags, *, area_m2, parcel=None, subtype=None):
    """The role of one outline from its OSM tags (a dict), its Overture
    subtype and the land-use code of its parcel. None: nothing tells (the
    caller makes it a house or an outbuilding by size)."""
    t = {k: (str(v).strip().lower() if v is not None and v == v else "")
         for k, v in (tags or {}).items()}
    b, am = t.get("building", ""), t.get("amenity", "")
    if am == "place_of_worship" or b in OSM_CHURCH_BUILDING:
        return "chapel" if (b == "chapel" or area_m2 < 60.0) else "church"
    if am == "fire_station" or b == "fire_station":
        return "fire"
    if am in ("school", "college", "kindergarten") or b in ("school", "college", "kindergarten"):
        return "school"
    if am in OSM_CIVIC_AMENITY or b in ("public", "civic", "museum", "government", "townhall") \
            or t.get("tourism") in ("museum", "gallery"):
        return "civic"
    if t.get("tourism") in ("hotel", "motel", "guest_house", "hostel") or b == "hotel":
        return "hotel"
    if t.get("shop") or am in OSM_SHOP_AMENITY or b in OSM_SHOP_BUILDING or t.get("office"):
        return "shop"
    if b in OSM_OUT:
        return "outbuilding"
    if b in OSM_HOUSE:
        return "house"
    if b == "monastery":
        return "civic"
    st = (subtype or "").strip().lower()
    if st in OVERTURE_SUBTYPE and st != "residential":
        return OVERTURE_SUBTYPE[st]
    pr = _parcel_role(parcel)
    if pr:
        return pr
    if st == "residential":
        return "house"
    return None


def _read(spec, area):
    """A GeoDataFrame of a {path, layer} (or a path) spec, in the grid CRS,
    cut to the map with a little margin."""
    import geopandas as gpd
    if isinstance(spec, str):
        spec = {"path": spec}
    left, bottom, right, top = area.bounds
    g = gpd.read_file(spec["path"], layer=spec.get("layer"))
    if g.crs is not None and str(g.crs) != str(area.crs):
        g = g.to_crs(area.crs)
    return g.cx[left - 50:right + 50, bottom - 50:top + 50]


def _osm_key(record_id):
    """('way', 123) of an Overture OSM record id 'w123@4' (None otherwise)."""
    s = str(record_id or "")
    if len(s) < 2 or s[0] not in "wrn" or not s[1].isdigit():
        return None
    num = s[1:].split("@", 1)[0]
    return ({"w": "way", "r": "relation", "n": "node"}[s[0]], int(num)) if num.isdigit() else None


TAG_COLUMNS = ("building", "amenity", "shop", "tourism", "office", "religion", "name")


def _zones(spec, area):
    """[(polygon in the grid CRS, role)] of a `downtown` setting: one
    {polygon: [[e, n], ...], role: shop} or a list of them, coordinates in
    the profile's grid CRS. A bad entry stops the load (ValueError)."""
    from shapely.geometry import Polygon
    if not spec:
        return []
    out = []
    for z in (spec if isinstance(spec, list) else [spec]):
        if not isinstance(z, dict) or not isinstance(z.get("polygon"), list) or len(z["polygon"]) < 3:
            raise ValueError(f"sources.buildings.downtown: {{polygon: [[e, n], ...], role: ...}} "
                             f"expected, got {z!r}")
        role = z.get("role", "shop")
        if role not in ROLES:
            raise ValueError(f"sources.buildings.downtown role {role!r}: one of {', '.join(ROLES)}")
        poly = Polygon([(float(e), float(nn)) for e, nn in z["polygon"]])
        if not poly.is_valid or poly.area <= 0:
            raise ValueError(f"sources.buildings.downtown polygon is not a valid area: {z['polygon']}")
        out.append((poly, role))
    return out


def load_buildings(area, cfg, *, debug=False):
    """The footprints of `sources.buildings` with `building` (the tag),
    `role` and `height_m` columns, grid CRS. cfg: {file: {path, layer},
    osm_tags: {path, layer} (optional), parcels: {path, layer, field}
    (optional), downtown: {polygon, role} or a list (optional: inside it an
    outline that would be a house takes `role`, default shop)}."""
    import geopandas as gpd
    g = _read(cfg["file"], area).reset_index(drop=True)
    n = len(g)
    tags = [dict() for _ in range(n)]
    if "building" in g.columns:
        for i, v in enumerate(g["building"]):
            if isinstance(v, str) and v:
                tags[i]["building"] = v
    for col in ("amenity", "shop", "tourism", "office", "name"):
        if col in g.columns:
            for i, v in enumerate(g[col]):
                if isinstance(v, str) and v:
                    tags[i][col] = v
    joined = 0
    if cfg.get("osm_tags"):
        o = _read(cfg["osm_tags"], area).reset_index(drop=True)
        by_id = {}
        if {"osm_type", "osm_id"} <= set(o.columns):
            for i, (ty, oid) in enumerate(zip(o["osm_type"], o["osm_id"])):
                try:
                    by_id[(str(ty), int(oid))] = i
                except (TypeError, ValueError):
                    pass
        rec = list(g["record_id"]) if "record_id" in g.columns else [None] * n
        hit = [by_id.get(_osm_key(r)) if _osm_key(r) else None for r in rec]
        # rows the id does not find: the OSM outline its middle stands in
        miss = [i for i, h in enumerate(hit) if h is None]
        if miss and len(o):
            pts = gpd.GeoSeries([g.geometry[i].representative_point() for i in miss], crs=g.crs)
            a, b = o.sindex.query(pts, predicate="within")
            for ia, ib in zip(a, b):
                if hit[miss[ia]] is None:
                    hit[miss[ia]] = int(ib)
        for i, h in enumerate(hit):
            if h is None:
                continue
            joined += 1
            for col in TAG_COLUMNS:
                if col in o.columns:
                    v = o[col].iloc[h]
                    if isinstance(v, str) and v:
                        tags[i][col] = v
    parcel = [None] * n
    parcel_id = [None] * n
    if cfg.get("parcels"):
        spec = cfg["parcels"]
        p = _read(spec, area).reset_index(drop=True)
        field = spec.get("field", "Land_Use_Code") if isinstance(spec, dict) else "Land_Use_Code"
        pts = gpd.GeoSeries([geom.representative_point() for geom in g.geometry], crs=g.crs)
        a, b = p.sindex.query(pts, predicate="within")
        codes = list(p[field]) if field in p.columns else [None] * len(p)
        for ia, ib in zip(a, b):
            if parcel_id[ia] is None:
                parcel_id[ia] = int(ib)
                c = codes[ib]
                parcel[ia] = str(c).strip() if isinstance(c, str) else None
    sub = list(g["subtype"]) if "subtype" in g.columns else [None] * n
    hcol = next((c for c in ("height", "height_m") if c in g.columns), None)
    heights = []
    for i in range(n):
        v = g[hcol].iloc[i] if hcol else None
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = None
        heights.append(round(v, 2) if v is not None and math.isfinite(v) and v > 0 else None)
    areas = [float(geom.area) for geom in g.geometry]
    roles = [role_of(tags[i], area_m2=areas[i], parcel=parcel[i],
                     subtype=sub[i] if isinstance(sub[i], str) else None) for i in range(n)]
    # a lot's smaller buildings are its garage, studio or shed; a lone tiny
    # outline is one too; the rest nothing tells about is a house
    lots = {}
    for i, pid in enumerate(parcel_id):
        if pid is not None:
            lots.setdefault(pid, []).append(i)
    for i in range(n):
        r = roles[i]
        if r in (None, "house") and areas[i] < OUT_MAX_M2:
            roles[i] = "outbuilding"
        elif r is None:
            roles[i] = "house"
    # the downtown (cfg `downtown`): what would be a house there is a shop,
    # the small courtyard ones too
    downtown = 0
    for zone in _zones(cfg.get("downtown"), area):
        poly, role = zone
        pts = gpd.GeoSeries([geom.representative_point() for geom in g.geometry], crs=g.crs)
        inside = pts.within(poly)
        for i in range(n):
            if inside.iloc[i] and roles[i] == "house":
                roles[i] = role
                downtown += 1
    for members in lots.values():
        if len(members) < 2:
            continue
        big = max(members, key=lambda i: areas[i])
        for i in members:
            if i != big and roles[i] == "house" and areas[i] < SECOND_OUT_M2 \
                    and areas[i] < 0.5 * areas[big]:
                roles[i] = "outbuilding"
        # a church lot: its largest building is the church, the rest its halls
        if roles[big] in ("church", "school") or _parcel_role(parcel[big]) == "church":
            for i in members:
                if i != big and roles[i] == "church":
                    roles[i] = "civic"
    out = gpd.GeoDataFrame({"building": [t.get("building") for t in tags],
                            "role": roles, "height_m": heights},
                           geometry=list(g.geometry), crs=g.crs)
    from collections import Counter
    if n:
        print(f"  objects: {n} buildings from {cfg['file'] if isinstance(cfg['file'], str) else cfg['file'].get('path')}"
              f" ({joined} with OSM tags, {sum(1 for p_ in parcel if p_)} on a parcel, "
              f"{downtown} made shops downtown; "
              + ", ".join(f"{k} {v}" for k, v in Counter(roles).most_common()) + ")")
    return out


# --------------------------------------------------------------------------- #
# pick
# --------------------------------------------------------------------------- #
def catalogue(mapping):
    """kind -> [model dict] of the town catalogue: prefab_mapping.json's
    `town_<kind>` lists (default stockmodels.TOWN_ROWS). A model of no known
    size is left out (it could not be fitted)."""
    out = {}
    known = dict(stockmodels.BUILDING_MODELS)
    known.update(stockmodels.TOWN_MODELS)
    for kind in stockmodels.TOWN_KINDS:
        entry = (mapping or {}).get("town_" + kind) or {}
        p = entry.get("prefab")
        names = [p] if isinstance(p, str) else list(p or stockmodels.town_models_of(kind))
        models = []
        for name in names:
            info = known.get(name)
            if not info:
                continue
            c = dict(info)
            c.setdefault("top", 10.0)
            c.setdefault("base", -1.5)
            c.update(prefab=name, kind=kind, yaw_offset=float(entry.get("yaw_offset", 0.0)),
                     scale=float(entry.get("scale", 1.0)))
            models.append(c)
        out[kind] = models
    return out


def town_defaults() -> dict:
    """The prefab_mapping.json entries of a town profile: one list per kind."""
    return {"town_" + k: {"prefab": stockmodels.town_models_of(k), "yaw_offset": 0.0,
                          "scale": 1.0} for k in stockmodels.TOWN_KINDS}


def _rects(cx, cy, brg, long_m, short_m):
    """Corner arrays (k, 4, 2) of rectangles centred on (cx, cy), long side
    on bearing brg (deg)."""
    b = np.radians(brg)
    ux, uy = np.sin(b), np.cos(b)
    vx, vy = uy, -ux
    hl, hs = long_m / 2.0, short_m / 2.0
    out = np.empty((len(long_m), 4, 2))
    for k, (a, s) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
        out[:, k, 0] = cx + a * hl * ux + s * hs * vx
        out[:, k, 1] = cy + a * hl * uy + s * hs * vy
    return out


class _Ground:
    """The bundle's heights, nearest cell (as objects._dem_height)."""

    def __init__(self, reg, area):
        self.dem = reg.get("dem")
        self.local = None
        if self.dem is not None:
            if hasattr(area, "cell_m"):
                from .grounding import sampler
                self.local = sampler(self.dem, area)
                self.left, self.bottom = area.bounds[:2]
            inv = ~area.transform
            self.a, self.b, self.c, self.d, self.e, self.f = inv.a, inv.b, inv.c, inv.d, inv.e, inv.f

    def __call__(self, x, y):
        x = np.asarray(x, dtype="float64")
        y = np.asarray(y, dtype="float64")
        if self.dem is None:
            return np.zeros_like(x)
        col = np.floor(self.a * x + self.b * y + self.c).astype(int)
        row = np.floor(self.d * x + self.e * y + self.f).astype(int)
        ok = (row >= 0) & (row < self.dem.shape[0]) & (col >= 0) & (col < self.dem.shape[1])
        out = np.zeros(x.shape, dtype="float64")
        out[ok] = self.dem[row[ok], col[ok]]
        return np.where(np.isfinite(out), out, 0.0)


def _seat(ground, px, py, corners, base):
    """(float, bury) per placement: how far the lowest corner's ground lies
    under the foundation (positive: the corner floats) and how far the highest
    corner's ground stands over the floor, for a model whose feet are not
    measured (grounding.py seats the others): the pivot halfway between the
    ground under it and the lowest 4 m around. corners: (k, m, 2) points under
    the model."""
    g0 = ground(px, py)
    ang = np.arange(8) * math.pi / 4
    rx = px[:, None] + np.cos(ang)[None, :] * SETTLE_RADIUS_M
    ry = py[:, None] + np.sin(ang)[None, :] * SETTLE_RADIUS_M
    low = np.minimum(g0, ground(rx, ry).min(axis=1))
    seat = 0.5 * (g0 + low)
    gc = ground(corners[..., 0], corners[..., 1])
    flt = (seat + base) - gc.min(axis=1)
    bury = gc.max(axis=1) - seat
    return flt, bury


def _seat_rule(ground, prefabs, px, py, yaws, flt, bury):
    """(float, bury, a door one can use) per placement by the plugin's own rule
    (grounding.seat); flt and bury stay for a model that is not measured."""
    from . import grounding
    flt, bury, door = np.array(flt, float), np.array(bury, float), np.ones(len(px), bool)
    if ground.local is None:
        return flt, bury, door
    names = np.array(prefabs)
    for name in set(prefabs):
        m = grounding.model(name)
        if m is None or m[0] != "building":
            continue
        k = np.nonzero(names == name)[0]
        x, z, yaw, one = px[k] - ground.left, py[k] - ground.bottom, np.asarray(yaws)[k], np.ones(len(k))
        s = grounding.seat(*m, ground.local, x, z, yaw, one)
        flt[k], bury[k] = s.gap, s.bury
        if len(m[4]):
            door[k] = grounding.doors_open(m[4], ground.local, x, z, yaw, one, s.y) > 0
    return flt, bury, door


def _yaw_pivot(cx, cy, brg, c, flip):
    """(yaw, pivot e, pivot n) of model c with its middle on (cx, cy) and its
    long side on bearing brg (as objects._building_row)."""
    yaw = (brg + (270.0 if c["axis"] == "x" else 0.0) + flip + c["yaw_offset"]) % 360.0
    r = np.radians(yaw)
    pe = cx - (c["ox"] * np.cos(r) + c["oz"] * np.sin(r))
    pn = cy - (-c["ox"] * np.sin(r) + c["oz"] * np.cos(r))
    return yaw, pe, pn


def _placements(poly, dims, models, *, grow, pad, height=None, extra_centres=(), front=None):
    """Every fitting placement of `models` on `poly`: list of dicts (model,
    cx, cy, brg, rect corners, front) and the score arrays. dims: (long,
    short, bearing) of the polygon's rotated rectangle. front: (unit vector,
    along the long side: bool) toward the street; each model is also tried
    with its side on the outline's street side (`front` True)."""
    import shapely
    L, S, brg0 = dims
    mrr = poly.minimum_rotated_rectangle
    cents = [(poly.centroid.x, poly.centroid.y)]
    m = mrr.centroid
    if math.hypot(m.x - cents[0][0], m.y - cents[0][1]) > 0.5:
        cents.append((m.x, m.y))
    cents += list(extra_centres)
    rows = []
    for c in models:
        for turn in (0.0, 90.0):
            a, b = (L, S) if turn == 0.0 else (S, L)
            if c["long"] > a * grow + pad or c["short"] > b * grow + pad:
                continue
            for cx, cy in cents:
                rows.append((c, cx, cy, (brg0 + turn) % 360.0, False))
            if front is not None:
                (dx, dy), along = front
                # the model's and the outline's half size toward the street
                mh = (c["long"] if (turn == 0.0) == along else c["short"]) / 2.0
                oh = (L if along else S) / 2.0
                d = oh - mh
                if d > 0.25:
                    rows.append((c, m.x + d * dx, m.y + d * dy, (brg0 + turn) % 360.0, True))
    if not rows:
        return [], None
    cx = np.array([r[1] for r in rows])
    cy = np.array([r[2] for r in rows])
    br = np.array([r[3] for r in rows])
    lg = np.array([r[0]["long"] for r in rows])
    sh = np.array([r[0]["short"] for r in rows])
    corners = _rects(cx, cy, br, lg, sh)
    rects = shapely.polygons(np.concatenate([corners, corners[:, :1]], axis=1))
    inter = shapely.area(shapely.intersection(rects, poly))
    union = lg * sh + poly.area - inter
    iou = inter / np.maximum(union, 1e-9)
    pen = np.zeros(len(rows))
    if height is not None:
        for k, r in enumerate(rows):
            kind = r[0]["kind"]
            if height < ONE_STOREY_M and kind in ("house2",):
                pen[k] += 0.08
            if height >= TWO_STOREY_M and kind == "house":
                pen[k] += 0.05
            if height < ONE_STOREY_M and r[0]["top"] > 11.5:
                pen[k] += 0.03
    return [{"model": r[0], "cx": r[1], "cy": r[2], "brg": r[3], "rect": rects[k],
             "corners": corners[k], "inter": float(inter[k]), "front": r[4]}
            for k, r in enumerate(rows)], \
        {"iou": iou, "pen": pen, "inter": inter}


def _street_side(poly, dims, corridor):
    """(unit vector, along the long side) from the outline's middle toward
    its side nearest a vehicle road, when that side is within FRONT_MAX_M of
    one; else None."""
    if corridor is None or corridor.is_empty:
        return None
    from shapely.geometry import Point
    L, S, brg = dims
    b = math.radians(brg)
    ux, uy = math.sin(b), math.cos(b)
    vx, vy = uy, -ux
    m = poly.minimum_rotated_rectangle.centroid
    best = None
    for (dx, dy), half, along in (((ux, uy), L / 2, True), ((-ux, -uy), L / 2, True),
                                  ((vx, vy), S / 2, False), ((-vx, -vy), S / 2, False)):
        d = corridor.distance(Point(m.x + half * dx, m.y + half * dy))
        if best is None or d < best[0]:
            best = (d, (dx, dy), along)
    if best[0] > FRONT_MAX_M:
        return None
    return best[1], best[2]


def _merge_narrow(fps, counts):
    """Two side-by-side outlines of MERGE_ROLES, one narrower than
    MERGE_NARROW_M (a row of narrow shops), as one footprint: no stock shop
    is as narrow as one, two together take one. The merged footprint keeps
    the outlines in `members`."""
    import shapely
    from shapely import STRtree
    from .objects import _footprint_dims, _bucket_for
    idx = [i for i, f in enumerate(fps) if f.get("role") in MERGE_ROLES]
    if len(idx) < 2:
        return fps
    tree = STRtree([fps[i]["poly"] for i in idx])
    used, merged = set(), []
    for i in sorted(idx, key=lambda i: (fps[i]["short_m"], fps[i]["hash"])):
        f = fps[i]
        if i in used or f["short_m"] >= MERGE_NARROW_M:
            continue
        best = None
        for k in tree.query(f["poly"].buffer(0.6, join_style=2)):
            j = idx[int(k)]
            if j == i or j in used:
                continue
            g = fps[j]
            u = shapely.unary_union([f["poly"].buffer(0.6, join_style=2),
                                     g["poly"].buffer(0.6, join_style=2)]).buffer(-0.6, join_style=2)
            if u.geom_type != "Polygon" or u.area > MERGE_MAX_M2:
                continue
            L, S, brg = _footprint_dims(u)
            fill = u.area / max(L * S, 1e-9)
            if fill < MERGE_MIN_RECT or S < MERGE_NARROW_M:
                continue
            if best is None or fill > best[0]:
                best = (fill, j, u, (L, S, brg))
        if best is None:
            continue
        _fill, j, u, (L, S, brg) = best
        g = fps[j]
        c = u.centroid
        hs = [h for h in (f.get("height_m"), g.get("height_m")) if h]
        merged.append(dict(f, poly=u, e=c.x, n=c.y, area_m2=float(u.area),
                           bucket=_bucket_for(float(u.area)), long_m=L, short_m=S, bearing=brg,
                           height_m=max(hs) if hs else None,
                           members=list(f.get("members") or [f["poly"]])
                           + list(g.get("members") or [g["poly"]])))
        used.update((i, j))
    counts["merged"] += len(merged)
    return [f for i, f in enumerate(fps) if i not in used] + merged


def town_instances(fps, area, reg, mapping, *, roads=None, notes=None, make_row=None):
    """Models for town footprints. fps: the footprint dicts of
    objects.building_instances, each with `role` and `height_m`. Returns
    [(fp, model, cx, cy, brg, yaw, part)] in placing order; part 2 is a
    second model on an outline. notes gets the counts."""
    import shapely
    from shapely import STRtree
    notes = {} if notes is None else notes
    cat = catalogue(mapping)
    ground = _Ground(reg, area)
    placed_rects = []                    # accepted rectangles (for overlaps)
    grid = {}                            # 32 m cell -> indexes of placed_rects
    CELL = 32.0

    def cells(geom):
        x0, y0, x1, y1 = geom.bounds
        for i in range(int(math.floor(x0 / CELL)), int(math.floor(x1 / CELL)) + 1):
            for j in range(int(math.floor(y0 / CELL)), int(math.floor(y1 / CELL)) + 1):
                yield (i, j)

    def overlap(geom):
        seen, worst = set(), 0.0
        for k in cells(geom):
            for idx in grid.get(k, ()):
                if idx in seen:
                    continue
                seen.add(idx)
                a = geom.intersection(placed_rects[idx]).area
                worst = max(worst, a)
        return worst

    def accept(geom):
        placed_rects.append(geom)
        for k in cells(geom):
            grid.setdefault(k, []).append(len(placed_rects) - 1)

    counts = {"float": 0, "bury": 0, "overlap": 0, "on_road": 0, "second": 0,
              "fallback_kind": 0, "shifted": 0, "crowded_left_out": 0, "merged": 0,
              "front": 0}
    fps = _merge_narrow(fps, counts)

    def ground_note(p):
        if p["float_m"] > FLOAT_MAX_M:
            counts["float"] += 1
        elif p["bury_m"] > BURY_MAX_M:
            counts["bury"] += 1
    out = []
    outlines = [fp["poly"] for fp in fps]
    otree = STRtree(outlines) if outlines else None
    order = sorted(range(len(fps)), key=lambda i: (-fps[i]["area_m2"], fps[i]["hash"]))
    for i in order:
        fp = fps[i]
        poly = fp["poly"]
        role = fp.get("role") or "house"
        dims = (fp["long_m"], fp["short_m"], fp["bearing"])
        corridor = roads.corridor(poly.buffer(25.0), vehicles=True) if roads is not None else None
        own_road = poly.intersection(corridor).area if corridor is not None else 0.0
        # the other outlines near it: a model keeps out of the house next door
        near = [int(j) for j in otree.query(poly.buffer(25.0)) if int(j) != i]
        others = shapely.unary_union([outlines[j] for j in near]) if near else None
        if others is not None:
            others = others.difference(poly) if others.intersects(poly) else others
        fp = dict(fp, _others=others)
        flip = 180.0 if (fp["hash"] >> 16) & 1 else 0.0
        front = _street_side(poly, dims, corridor) if role in FRONT_ROLES else None
        chosen = None
        tiers = ROLE_KINDS.get(role, ROLE_KINDS["house"])
        for tier, kinds in enumerate(tiers):
            models = [c for k in kinds for c in cat.get(k, [])]
            got = _choose(poly, dims, models, fp, ground, corridor, own_road, overlap,
                          flip, counts, grow=FIT_GROW, pad=FIT_PAD_M, front=front)
            if got is None:
                continue
            if got.get("crowded"):
                # every model of these kinds crowds a neighbour or the road: a
                # later kind (smaller, as a rule) may not; keep the least crowding
                if chosen is None or got["crowded"] < chosen["crowded"]:
                    chosen = got
                continue
            chosen = got
            if tier:
                counts["fallback_kind"] += 1
            break
        if chosen is None:
            # nothing of its kinds fits: the smallest model that does, of any kind
            models = [c for k in stockmodels.TOWN_KINDS for c in cat.get(k, [])]
            chosen = _choose(poly, dims, models, fp, ground, corridor, own_road, overlap,
                             flip, counts, grow=FIT_GROW, pad=FIT_PAD_M, any_size=True)
            counts["fallback_kind"] += 1
        if chosen is not None and chosen.get("crowded"):
            # still crowded: every model of the role and every outbuilding, set
            # off the middle by up to SHIFT_M along and across the outline
            kinds = {k for t in tiers for k in t} | {"outbuilding"}
            models = [c for k in stockmodels.TOWN_KINDS if k in kinds for c in cat.get(k, [])]
            again = _choose(poly, dims, models, fp, ground, corridor, own_road, overlap,
                            flip, counts, grow=FIT_GROW, pad=FIT_PAD_M,
                            extra_centres=_shifted_centres(poly, dims))
            if again is not None and not again.get("crowded"):
                chosen = again
                counts["shifted"] += 1
            elif chosen["crowded"] > CROWD_KEEP_M2:
                # it would stand in its neighbour's model or out on the road:
                # the outline stays empty (its neighbour's model covers part of it)
                counts["crowded_left_out"] += 1
                continue
            if chosen.get("crowded"):
                counts["overlap" if chosen["crowded_by"] == "model" else "on_road"] += 1
        if chosen is None:
            continue
        accept(chosen["rect"])
        ground_note(chosen)
        counts["front"] += bool(chosen.get("front"))
        out.append((fps[i], chosen, 1))
        # --- a second model where a long or L-shaped outline is left bare
        rest = poly.difference(chosen["rect"].buffer(0.5, join_style=2))
        parts = [p for p in getattr(rest, "geoms", [rest]) if p.geom_type == "Polygon"]
        if not parts:
            continue
        part = max(parts, key=lambda p: p.area)
        if part.area < SECOND_MIN_M2 or part.area < SECOND_MIN_SHARE * fp["area_m2"]:
            continue
        from .objects import _footprint_dims
        pd = _footprint_dims(part)
        if pd[1] < 3.0:
            continue
        models = [c for k in SECOND_KINDS.get(role, ("house",)) for c in cat.get(k, [])]
        sec = _choose(part, pd, models, fp, ground, corridor, own_road, overlap, flip,
                      counts, grow=1.1, pad=0.5, outline=poly, second=True)
        if sec is None:
            continue
        gain = sec["rect"].intersection(part).area
        spill = sec["rect"].difference(poly).area
        if gain < SECOND_GAIN * fp["area_m2"] or spill > 0.4 * sec["rect"].area:
            continue
        accept(sec["rect"])
        ground_note(sec)
        out.append((fps[i], sec, 2))
        counts["second"] += 1
    notes.update({k: v for k, v in counts.items() if v})
    return out


def _shifted_centres(poly, dims):
    """Centres SHIFT_M and 2 x SHIFT_M off the outline's middle, along and
    across it (kept inside the outline): where a model crowds a neighbour on
    one side, it may fit set off toward the other."""
    from shapely.geometry import Point
    L, S, brg = dims
    b = math.radians(brg)
    ux, uy = math.sin(b), math.cos(b)
    vx, vy = uy, -ux
    c = poly.centroid
    out = []
    for d in (SHIFT_M, 2.0 * SHIFT_M):
        for sx, sy in ((ux, uy), (-ux, -uy), (vx, vy), (-vx, -vy)):
            x, y = c.x + d * sx, c.y + d * sy
            if poly.contains(Point(x, y)):
                out.append((x, y))
    return out


def _choose(poly, dims, models, fp, ground, corridor, own_road, overlap, flip, counts, *,
            grow, pad, any_size=False, outline=None, second=False, extra_centres=(),
            front=None):
    """The best placement of `models` on `poly` that keeps off placed models
    and roads; None when no model fits the outline's size. When every
    placement crowds a model or the road, the least crowding one with
    `crowded` (m2 over the limit) and `crowded_by` ("model" or "road"); a
    second model is then None."""
    if not models:
        return None
    if any_size:
        smallest = min(models, key=lambda c: c["long"] * c["short"])
        models = [smallest]
        grow, pad = 100.0, 100.0
    pl, sc = _placements(poly, dims, models, grow=grow, pad=pad, height=fp.get("height_m"),
                         extra_centres=extra_centres, front=front)
    if not pl:
        return None
    # the Workbench seat of each placement
    def stand(turn):
        yaws, px, py = zip(*(_yaw_pivot(p["cx"], p["cy"], p["brg"], p["model"], turn) for p in pl))
        return np.array(px), np.array(py), np.array(yaws, float)
    px, py, yaws = stand(flip)
    corners = np.stack([p["corners"] for p in pl])
    mids = 0.5 * (corners + np.roll(corners, -1, axis=1))
    centre = corners.mean(axis=1, keepdims=True)
    pts = np.concatenate([corners, mids, centre], axis=1)
    base = np.array([p["model"]["base"] for p in pl])
    prefabs = [p["model"]["prefab"] for p in pl]
    flt, bury, door = _seat_rule(ground, prefabs, px, py, yaws, *_seat(ground, px, py, pts, base))
    if front is None and not door.all():            # the other way round may leave a door free
        qx, qy, qyaws = stand(flip + 180.0)
        f2, b2, d2 = _seat_rule(ground, prefabs, qx, qy, qyaws, *_seat(ground, qx, qy, pts, base))
        turn = d2 & ~door & (f2 <= np.maximum(flt, FLOAT_MAX_M))
        px, py, yaws, flt, bury, door = (np.where(turn, b, a) for a, b in zip(
            (px, py, yaws, flt, bury, door), (qx, qy, qyaws, f2, b2, d2)))
    score = sc["iou"] - sc["pen"] - 0.3 * np.maximum(0.0, bury - 0.6) \
        - 2.0 * np.maximum(0.0, flt - FLOAT_MAX_M) - DOOR_COST * ~door
    if second and outline is not None:
        score = score - 0.5 * np.array([p["rect"].difference(outline).area / p["rect"].area
                                        for p in pl])
    ok_ground = (flt <= FLOAT_MAX_M) & (bury <= BURY_MAX_M)
    best = float(score.max())
    idx = np.argsort(-score, kind="stable")
    near = [int(k) for k in idx if score[k] >= best - NEAR_BEST]
    rest = [int(k) for k in idx if score[k] < best - NEAR_BEST]
    if near:
        s = (fp["hash"] >> 8) % len(near)
        near = near[s:] + near[:s]
        # a shop's front on the street: of the near-best, those first
        near.sort(key=lambda k: not pl[k]["front"])
    # ground first: a placement that floats or buries its doors only when
    # nothing else fits
    seq = [k for k in near + rest if ok_ground[k]] + [k for k in near + rest if not ok_ground[k]]
    fallback = None
    others = fp.get("_others")

    def take(k):
        p = pl[k]
        p.update(yaw=float(yaws[k]), pe=float(px[k]), pn=float(py[k]), float_m=float(flt[k]),
                 bury_m=float(bury[k]), iou=float(sc["iou"][k]))
        return p

    for k in seq:
        p = pl[k]
        ov = overlap(p["rect"])
        if others is not None:
            ov = max(ov, p["rect"].intersection(others).area)
        road = p["rect"].intersection(corridor).area if corridor is not None else 0.0
        if ov <= OVERLAP_MAX_M2 and road <= own_road + OVERLAP_MAX_M2:
            return take(k)
        bad = ov + max(0.0, road - own_road)
        if fallback is None or bad < fallback[0]:
            fallback = (bad, k, ov > OVERLAP_MAX_M2)
    if second:
        return None
    # every placement crowds a neighbour or the road: the least crowding one
    bad, k, was_ov = fallback
    p = take(k)
    p.update(crowded=float(bad), crowded_by="model" if was_ov else "road")
    return p
