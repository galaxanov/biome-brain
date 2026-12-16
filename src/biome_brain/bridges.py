"""Road bridges over canyons and rivers: stock concrete decks on stock piers.

Without this, a road the map tags `bridge=yes` is a road like any other: the
spline follows the bare-earth lidar (which has no bridge in it) into the
canyon, held to 25% grade, and the road generator drags the ground up to it:
at Bixby Creek the road dives 80 m or a causeway fills the canyon.

With `output.bridges: {enabled: true}` a bridge way that spans a real gap
becomes a deck:

  * its spline in roads.layer is held on a straight line between the ground
    heights at its two ends (the abutments) and marked `| bridge: deck`; the
    Workbench plugin then builds no road generator on it (no terrain adjust
    on the span) and the deck carries the asphalt;
  * objects/bridges.csv lays the deck: Arma Reforger's own concrete road bridge
    (ConcreteBridge_01, Narrow: 10 m wide, its own asphalt, railings built in,
    and a RoadNetworkBridgeComponent so AI drives across), 26 m and 13 m pieces
    end to end along the way, tilted with the deck, and under every joint that
    is off the ground a pier of the bridge's own pillars (ConcreteBridge_01_
    Pillar_narrow, 11.35 m each, stacked for a deep canyon);
  * the road-bed paint (bare soil under a road) is left off the deck, so the
    river, its riverbed paint and the ground pass under it. Trees are still
    kept off the line (the forest outlines are cut by the spline as before), so
    no crown grows through the deck;
  * a deck's ends take their height from the road behind them (the middle of the
    carriageway 4-14 m back on solid ground, carried on to the deck: the lidar
    cell at the deck's end can be the canyon's falling rim), and the bundle's
    heightmap is graded to it: the road bench level across over the last 8 m,
    the hillside beside a deck's first metres cut down to it.

A way mapped as a bridge over a mapped river (or canal: mark_water) always
becomes a deck, whatever the drop: without one the road lies across the river as
a ford. Its underside keeps WATER_AIR_M over the water; where the road is lower
the deck is lifted (`lift`) and the road beds climb to it (roadshape.py; without
beds only the 20 m behind its ends are graded). Foot trails get none (the stock
deck is 10 m wide). A bridge over a creek gets a deck too, unless it would lift the road
over CREEK_LIFT_M: then, and under a road that is not mapped as a bridge, the
creek keeps its culvert (roadlayer.CULVERT_MARGIN_M).

Any other bridge way only becomes a deck when the ground under it falls more than
`min_gap_m` (4 m) below the straight line between its ends, it is at least
`min_length_m` long and no steeper than `max_grade`; a low bridge or a culvert
stays a road on the ground, as before. The deck covers the gap only; where the
way runs on over solid ground its ends stay a road (an end under 8 m goes on the
road that continues there, which starts where the last piece ends). The sizes were read from
the game's own files (.xob bounds and colliders, .et prefabs). No piece is
scaled.

What this cannot do with stock pieces: an arch. A bridge with a model of its own
(bridge_models.py: Bixby Creek) is laid with that model's sections instead, on
the model's own line and height, once Workbench has imported it; until then it
too is a concrete viaduct on stacked pillars.
"""
from __future__ import annotations

import math
import os

import numpy as np

from . import bridge_models
from .roadlayer import base_class

# --- the stock pieces (Arma Reforger 1.x, read from addons/data) ----------- #
# ConcreteBridge_01_Narrow_long.xob: X -0.01..26.01 (along), Y -1.33..0.13,
# Z -5.01..4.97 (across); Narrow.xob the same 13 m long. Pivot at the deck's
# start. The collider has walkways at +0.12 outside |Z| 3.9, so the carriageway
# is 7.8 m wide and lower: at 0, where the prefab's RoadNetworkBridgeComponent
# has its points (0 0 0 to 26 0 0). The _PillarSmall prefabs carry the railings as children
# (22 / 12 pole + rail pairs) and are the ones Everon, Arland and Cain use.
DECK_PIECES = (
    ("{D97095FEEDBD5613}Prefabs/Structures/Infrastructure/Bridges/ConcreteBridge_01/"
     "ConcreteBridge_01_Narrow_Long_PillarSmall.et", 26.0),
    ("{9B69E8736502C4B2}Prefabs/Structures/Infrastructure/Bridges/ConcreteBridge_01/"
     "ConcreteBridge_01_Narrow_PillarSmall.et", 13.0),
)
DECK_UNIT_M = 13.0
DECK_SHORT_OK_M = 0.3         # a deck may end this much short of the way (no 13 m for 0.03 m)
DECK_TOP_M = 0.0              # carriageway over the pivot
DECK_BOTTOM_M = -1.33         # deck soffit under the pivot
DECK_HALF_WIDTH_M = 5.0
# ConcreteBridge_01_Pillar_narrow.xob: X -3.82..1.86, Y -4.30..7.05,
# Z -4.79..4.84. The collider is one solid shaft (X -3.65..1.68, 9.2 m across)
# from -4.30 to 6.32 with a cap 0.2 m wider up to 7.05, which carries the deck's
# soffit; stacked, it reads as a wall pier with a collar every 11.35 m.
PILLAR = ("{93575223CBE0E68D}Prefabs/Structures/Infrastructure/Bridges/ConcreteBridge_01/"
          "ConcreteBridge_01_Pillar_narrow.et")
PILLAR_TOP_M = 7.05
PILLAR_BOTTOM_M = -4.30
PILLAR_H_M = PILLAR_TOP_M - PILLAR_BOTTOM_M       # 11.35
PILLAR_CENTRE_X_M = -0.98     # the middle of its X extent: set under the joint
PILLAR_HALF_ACROSS_M = 4.8
PILLAR_HALF_ALONG_M = 2.8
GAP_EDGE_M = 1.0              # the deck begins where the ground is this far under its line ...
BEARING_M = 2.0               # ... and this much before
BEND_M = 0.4                  # a 26 m piece may cut this far across a bend; else 13 m
BACK_MAX_M = 3.0              # the most a piece starts inside the one before, at a bend
ROAD_PART_MIN_M = 8.0         # a shorter end of the way joins the road that continues it ...
ROAD_PART_ALONE_M = 4.0       # ... or, with none, is a road of its own from this length up
JOINT_M = 0.5                 # way ends this near each other are joined
SEAT_M = (4.0, 14.0)          # the road this far behind a deck's end gives its height ...
SEAT_HALF_M = 3.0             # ... the middle of the ground this far to each side
SEAT_MAX_GRADE = 0.15         # ... carried on to the deck; a steeper one is a slope, not a road: no deck
APPROACH_FLAT_M, APPROACH_M = 8.0, 20.0     # graded whole / faded out, behind a deck
APPROACH_HALF_M, APPROACH_FADE_M = 6.0, 3.0 # ... and to each side
DECK_LAP_M = 0.25             # the asphalt goes on this far under the deck's edge (lap)
MEET_M = 15.0                 # a road's end comes to the deck's height over this length
BEND_DROP_M = 0.01            # every second piece on a bend: no two decks in one plane
BANK_M = 8.0                  # ground over the deck this near its line is cut ...
UNDER_CLEAR_M = 2.0           # road-bed paint stays under a deck where the ground is nearer than this
BANK_UNDER_M = 0.1            # ... to this far under the carriageway
PIER_MIN_M = 1.0              # a joint less than this over the ground rests on it
PIER_BURY_M = 1.0             # the lowest pillar reaches this far into the ground

# over water: the surface is at most 0.14 m over the uncut channel (roadlayer.
# RIVER_LEVEL_UP); this much air, and the deck's 1.33 m on it
WATER_AIR_M = {"river": 0.6, "canal": 0.6, "stream": 0.2}
CREEK_LIFT_M = 1.0            # a creek that would lift the road more than this goes through its culvert
WATER_REACH_M = 15.0          # the channel lies at most this far from where OSM draws it
WATER_PAST_M = 10.0           # a deck over water goes on past the mapped way by at most this
# least and most half width of the channel (roadlayer.RIVER_CHANNEL_M), read off the ground between
WATER_HALF_M = {"river": (3.0, 8.0), "canal": (2.0, 4.0), "stream": (1.0, 2.5)}
WATER_SPAN_UP_M = 0.3         # ... as far as it stays this low over the bed

DEFAULTS = {
    "enabled": False,
    "min_gap_m": 4.0,         # the ground this far under the deck line: a span
    "min_length_m": 12.0,
    "max_over_m": 1.0,        # ground this far OVER the deck line: no deck
    "max_grade": 0.10,        # a steeper deck (abutments read off a slope) stays a road
    "max_pieces": 200,        # deck pieces per map
    "max_pillars": 400,       # pillars per map
    "models": True,           # bridges with a model of their own; {bixby: false} turns one off
    "classes": ["motorway", "motorway_link", "trunk", "trunk_link", "primary",
                "primary_link", "secondary", "secondary_link", "tertiary",
                "tertiary_link", "unclassified", "residential", "living_street",
                "service"],
}
CSV_NAME = "bridges.csv"
MARK = "bridge: deck"


def settings(output) -> dict | None:
    """The profile's `output.bridges` merged over DEFAULTS, or None when off
    (missing, false, or without `enabled: true`). `true` alone turns it on."""
    raw = output.get("bridges") if isinstance(output, dict) else None
    if raw is True:
        raw = {"enabled": True}
    if not isinstance(raw, dict) or raw.get("enabled") is not True:
        return None
    cfg = {**DEFAULTS, **raw}
    cfg["classes"] = list(cfg.get("classes") or [])
    return cfg


def _ground(dem, area, x, z):
    """DEM height at local metres (arrays, nearest cell); NaN off the grid or
    on nodata."""
    left, bottom, _r, _t = area.bounds
    t = area.transform
    x = np.atleast_1d(np.asarray(x, float))
    z = np.atleast_1d(np.asarray(z, float))
    col = np.floor((x + left - t.c) / t.a).astype(int)
    row = np.floor((z + bottom - t.f) / t.e).astype(int)
    ok = (row >= 0) & (row < dem.shape[0]) & (col >= 0) & (col < dem.shape[1])
    out = np.full(col.shape, np.nan)
    out[ok] = dem[row[ok], col[ok]]
    nod = getattr(area, "nodata", None)
    if nod is not None:
        out[out == nod] = np.nan
    return out


def _along(xz: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])


class Way:
    """A road way in local metres with what continues it at either end: positions
    along it run 0..L on the way itself, under 0 and over L on those roads (and
    straight on past them)."""

    def __init__(self, xz, before=None, after=None):
        """xz: the way's points. before, after: the points of the roads that go on
        from its start and its end, each from the joint outward."""
        xz = np.asarray(xz, float)[:, :2]
        keep = np.r_[True, np.hypot(*np.diff(xz, axis=0).T) > 1e-6]
        own = xz[keep] if keep.sum() > 1 else xz
        lead = np.asarray(before, float)[1:, :2][::-1] if before is not None else own[:0]
        tail = np.asarray(after, float)[1:, :2] if after is not None else own[:0]
        self.xz = np.vstack([lead, own, tail])
        s = _along(self.xz)
        self.s = s - s[len(lead)]
        self.L = float(self.s[len(lead) + len(own) - 1])

    def at(self, sv: float) -> np.ndarray:
        xz, s = self.xz, self.s
        if sv <= s[0] or sv >= s[-1]:
            i, d = (0, xz[1] - xz[0]) if sv <= s[0] else (-1, xz[-1] - xz[-2])
            return xz[i] + d / max(np.hypot(*d), 1e-9) * (sv - s[i])
        return np.array([np.interp(sv, s, xz[:, 0]), np.interp(sv, s, xz[:, 1])])

    def many(self, sv) -> np.ndarray:
        return np.array([self.at(v) for v in np.atleast_1d(sv)])

    def cut(self, a: float, b: float) -> list[dict]:
        """The part from a to b as points (y 0), end points added."""
        inner = self.xz[(self.s > a + 0.5) & (self.s < b - 0.5)]
        return [{"x": float(p[0]), "y": 0.0, "z": float(p[1])}
                for p in (self.at(a), *inner, self.at(b))]


def _way(pts) -> Way:
    return pts if isinstance(pts, Way) else Way([(p["x"], p["z"]) for p in pts])


def seat(way: Way, sv: float, out: int, dem, area) -> tuple[float, float]:
    """(height, rise per metre going away) of the road at position sv, read from
    the road behind it: out -1 toward the way's start, 1 toward its end. One
    lidar cell is not enough: at Rocky Creek the cell at the deck's south end
    lies on the canyon's rim, 1.5 m under the road."""
    d = np.arange(SEAT_M[0], SEAT_M[1] + 0.1, 1.0)
    p = way.many(sv + out * d)
    u = way.many(sv + out * (d + 0.5)) - way.many(sv + out * (d - 0.5))
    u /= np.maximum(np.hypot(*u.T), 1e-9)[:, None]
    w = np.arange(-SEAT_HALF_M, SEAT_HALF_M + 0.1, 1.0)
    g = _ground(dem, area, (p[:, :1] + u[:, 1:] * w).ravel(),
                (p[:, 1:] - u[:, :1] * w).ravel()).reshape(len(d), len(w))
    ok = np.isfinite(g).all(axis=1)
    if ok.sum() < 3:                                  # the map's edge
        return float(_ground(dem, area, *way.at(sv))[0]), 0.0
    d, h = d[ok], np.median(g[ok], axis=1)
    i, j = np.triu_indices(len(d), 1)
    rise = float(np.median((h[j] - h[i]) / (d[j] - d[i])))
    use = min(max(rise, -SEAT_MAX_GRADE), SEAT_MAX_GRADE)
    y = float(np.clip(np.median(h - use * d), h.min() - 0.3, h.max() + 0.3))
    return y, rise


def span(pts, dem, area) -> dict:
    """What the ground does under a bridge way (a Way, or dicts with local x, z):
    its length, the road's height at each end (y0, y1: the abutments), and the
    most the ground falls under (gap) and rises over (over) the straight deck
    line between them."""
    way = _way(pts)
    L = way.L
    st = np.arange(0.0, L + 1e-6, 2.0) if L > 2.0 else np.array([0.0, L])
    g = _ground(dem, area, *way.many(st).T)
    y0, y1 = seat(way, 0.0, -1, dem, area)[0], seat(way, L, 1, dem, area)[0]
    if not np.isfinite([g[0], g[-1], y0, y1]).all():
        return {"length_m": L, "ok": False}
    d = y0 + (y1 - y0) * st / max(L, 1e-9) - g
    fin = np.isfinite(d)
    return {"length_m": L, "y0": y0, "y1": y1, "ok": True,
            "gap_m": float(np.max(d[fin])) if fin.any() else 0.0,
            "over_m": float(np.max(-d[fin])) if fin.any() else 0.0,
            "low_m": float(np.nanmin(g))}


def wants_deck(highway: str, sp: dict, cfg: dict) -> bool:
    """True when a bridge way of this class and span becomes a deck."""
    return bool(sp.get("ok") and base_class(highway) in cfg["classes"]
                and sp["length_m"] >= float(cfg["min_length_m"])
                and sp["gap_m"] >= float(cfg["min_gap_m"])
                and sp["over_m"] <= float(cfg["max_over_m"]))


def mark_water(roads, waters):
    """`roads` with a column `over_water`: for each bridge way the mapped water
    that crosses it, "kind e n;kind e n". waters: lines with `waterway`, same CRS."""
    if waters is None or not len(waters) or not len(roads) or "bridge" not in roads.columns:
        return roads
    import shapely
    from .roadlayer import _is_bridge
    col = [""] * len(roads)
    kinds = list(waters["waterway"])
    under = list(waters["tunnel"]) if "tunnel" in waters.columns else [None] * len(waters)
    keep = [i for i, (k, t, g) in enumerate(zip(kinds, under, waters.geometry))
            if k in WATER_HALF_M and g is not None and not _is_bridge(t)]     # (a tunnel is tagged alike)
    lines = [waters.geometry.iloc[i] for i in keep]
    tree = shapely.STRtree(lines)
    for r, (b, g) in enumerate(zip(roads["bridge"], roads.geometry)):
        if not _is_bridge(b) or g is None or g.is_empty:
            continue
        hits = []
        for i in sorted(tree.query(g, predicate="intersects")):
            for c in shapely.get_coordinates(shapely.centroid(shapely.get_parts(g.intersection(lines[i])))):
                hits.append(f"{kinds[keep[i]]} {c[0]:.1f} {c[1]:.1f}")
        col[r] = ";".join(hits)
    return roads.assign(over_water=col) if any(col) else roads


def load_water(profile, area, *, cache_dir=None, ttl_days=30.0, use_osm=True):
    """The waterway lines the features export draws, or None (with a note)."""
    from . import features, osm
    try:
        shp = features._extract_dir(profile, area, cache_dir)
        if shp or use_osm:
            g = features._fetch(area, features.WATERWAY_TAGS, "waterways", cache_dir=cache_dir,
                                ttl_days=ttl_days, keep_geom="line", shp_dir=shp)
        else:
            import geopandas as gpd
            path = osm._cache_path(cache_dir, "waterways", area, features.WATERWAY_TAGS) if cache_dir else ""
            if not os.path.exists(path):
                raise FileNotFoundError("no copy on this PC")
            g = osm._postprocess(gpd.read_file(path), area, "line")
        return None if g is None or not len(g) else g.to_crs(area.crs)
    except Exception as e:
        print(f"  bridges: NOTE: the waterways could not be loaded ({type(e).__name__}: {e}); "
              "a low bridge over a river stays a road on the ground")
        return None


def keep_decks(roads, decks, origin) -> None:
    """Write the decks over water (fit) into the `over_water` of their rows, as
    "deck e0 n0 y0 e1 n1 y1": with the road beds in the ground the same deck comes
    out again, not one fitted to the bed that was made for it."""
    import shapely
    decks = [d for d in decks if d and d.get("water")]
    if not decks or "over_water" not in roads.columns:
        return
    col = roads.columns.get_loc("over_water")
    for d in decks:
        mid = shapely.Point(*(d["way"].at(d["way"].L / 2) + origin))
        ends = " ".join(f"{v:.3f}" for s, y in ((d["a"], d["y0"]), (d["b"], d["y1"]))
                        for v in (*(d["way"].at(s) + origin), y))
        for i in np.flatnonzero(roads.geometry.distance(mid) < 0.1):
            if roads.iat[i, col]:
                roads.iat[i, col] += f";deck {ends}"


def _crossings(text, xy, origin) -> tuple:
    """((kind, x, z), ...) of an `over_water` value beside the line xy (local
    metres), and ("deck", (x0, z0, y0), (x1, z1, y1)) of a deck kept on it."""
    out = []
    for part in str(text or "").split(";"):
        w = part.split()
        if len(w) == 7 and w[0] == "deck":
            v = np.array([float(q) for q in w[1:]]).reshape(2, 3) - (*origin, 0.0)
            if np.hypot(*(xy - v[:, :2].mean(axis=0)).T).min() <= np.hypot(*(v[1] - v[0])[:2]):
                out.append(("deck", *v))
            continue
        if len(w) != 3 or w[0] not in WATER_HALF_M:
            continue
        p = np.array([float(w[1]), float(w[2])]) - origin
        a, u = xy[:-1], np.diff(xy, axis=0)
        t = np.clip(((p - a) * u).sum(axis=1) / np.maximum((u * u).sum(axis=1), 1e-9), 0, 1)
        if np.hypot(*(a + t[:, None] * u - p).T).min() <= WATER_REACH_M:    # (the road was moved a little)
            out.append((w[0], float(p[0]), float(p[1])))
    return tuple(out)


def _takes_water(highway) -> bool:
    """A road cars use: it gets a deck over a river."""
    c = base_class(highway)
    return c in DEFAULTS["classes"] or c.startswith("track")


def _channels(way: Way, water, dem, area) -> list[tuple[float, float, float, str]]:
    """[(from, to, least height of a deck over it, kind)] along the way of each
    channel that crosses it."""
    out = []
    st = np.arange(0.0, way.L + 1e-6, 1.0)
    p = way.many(st)
    g = _ground(dem, area, *p.T)
    for kind, x, z in water:
        d = np.abs(st - st[int(np.hypot(p[:, 0] - x, p[:, 1] - z).argmin())])
        near = np.isfinite(g) & (d <= WATER_REACH_M)
        if not near.any():
            continue
        # the channel: the lowest ground near the crossing, the nearer first
        # (under the line between the ground either side: the road may climb)
        n = np.flatnonzero(near)
        fall = np.interp(st, st[n[[0, -1]]], g[n[[0, -1]]])
        k = int(np.where(near, g - fall + 0.02 * d, np.inf).argmin())
        bed = float(np.min(g[near & (np.abs(st - st[k]) <= 2.0)]))
        half, (least, most) = [], WATER_HALF_M[kind]
        for side in (-1, 1):
            m = k
            while 0 <= m + side < len(st) and g[m + side] <= bed + WATER_SPAN_UP_M:
                m += side
            half.append(min(max(abs(st[m] - st[k]), least), most))
        out.append((st[k] - half[0], st[k] + half[1], bed + 0.14 + WATER_AIR_M[kind] - DECK_BOTTOM_M, kind))
    return out


def deck_points(pts: list[dict], y0: float, y1: float) -> list[dict]:
    """pts with y on the straight deck line from y0 (first point) to y1."""
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = _along(xz)
    L = max(float(s[-1]), 1e-9)
    return [{**p, "y": float(y0 + (y1 - y0) * si / L)} for p, si in zip(pts, s)]


def gap_range(way: Way, sp: dict, dem, area) -> tuple[float, float]:
    """(from, to) along the way between which the ground lies more than
    GAP_EDGE_M under the straight line between its ends, with BEARING_M more on
    each side: what the deck must cover. The rest of the way is on the ground
    (OSM maps Bixby's bridge 30 m longer than the canyon) and stays a road."""
    st = np.arange(0.0, way.L + 1e-6, 1.0)
    g = _ground(dem, area, *way.many(st).T)
    line = sp["y0"] + (sp["y1"] - sp["y0"]) * st / max(way.L, 1e-9)
    low = np.flatnonzero(line - g > GAP_EDGE_M)
    return max(0.0, st[low[0]] - BEARING_M), min(way.L, st[low[-1]] + BEARING_M)


def _walk(way: Way, start: float, to: float) -> list[dict]:
    """Deck pieces end to end from `start` until `to` is covered: 26 m where the
    way is straight, 13 m on a bend and at the end. At a bend a piece starts
    back inside the one before it, so no wedge opens at the outer edge."""
    out, sv, last = [], start, None

    def chord_end(sv, p, c):
        lo, hi = sv, sv + 2 * c
        for _ in range(40):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if np.hypot(*(way.at(m) - p)) < c else (lo, m)
        return (lo + hi) / 2

    while sv < to - DECK_SHORT_OK_M or not out:
        p = way.at(sv)
        for prefab, ln in DECK_PIECES:
            back = 0.0
            for _ in range(3):                     # the kink sets the overlap
                e = chord_end(sv, p, ln - back)
                d = way.at(e) - p
                u = d / max(np.hypot(*d), 1e-9)
                bearing = math.degrees(math.atan2(u[0], u[1])) % 360.0
                kink = 0.0 if last is None else abs((bearing - last + 180.0) % 360.0 - 180.0)
                back = min(2 * DECK_HALF_WIDTH_M * math.tan(math.radians(kink) / 2), BACK_MAX_M)
            if ln == DECK_UNIT_M:
                break
            mid = np.array([way.at(q) for q in np.linspace(sv, e, 14)]) - p
            if np.abs(mid[:, 0] * u[1] - mid[:, 1] * u[0]).max() <= BEND_M \
                    and to - sv > DECK_UNIT_M + DECK_SHORT_OK_M:
                break
        out.append({"prefab": prefab, "length_m": ln, "s0": sv, "s1": e, "p": p - u * back,
                    "back": back, "bearing": bearing, "chord": ln - back})
        sv, last = e, bearing
    return out


def layout(way: Way, ga: float, gb: float) -> list[dict]:
    """The pieces that cover ga..gb, what they are longer than it shared between
    both ends and kept on the way where it is long enough (or on ga..gb, where
    that reaches past the way's ends: a river's far bank)."""
    first, L = min(ga, 0.0), max(gb, way.L)
    pieces = _walk(way, ga, gb)
    for _ in range(3):
        a, b = pieces[0]["s0"], pieces[-1]["s1"]
        over = b - gb
        start = ga - max(over, 0.0) / 2
        if b - a <= L - first:
            start = min(max(start, first), L - (b - a))
        else:
            start = (first + L - (b - a)) / 2
        again = _walk(way, start, gb)
        if again[-1]["s1"] < gb - DECK_SHORT_OK_M:
            break
        pieces = again
    return pieces


def lay_deck(deck: dict, dem, area) -> tuple[list, list]:
    """(deck rows, pillar rows) of a deck (fit), at y0 and y1 at its ends; a pier
    under each joint off the ground. Rows: prefab, x, y (absolute: the pivot),
    z, yaw (clockwise from north; the piece's +X along the road), roll (degrees,
    the deck's rise along +X), kind. A bridge with its own model: its sections."""
    if deck.get("model"):
        return bridge_models.rows(deck["model"], area), []
    way, pieces, a, y0 = deck["way"], deck["pieces"], deck["a"], deck["y0"]
    grade = (deck["y1"] - y0) / max(deck["b"] - a, 1e-9)
    decks, pillars, low = [], [], False
    for i, pc in enumerate(pieces):
        y = y0 + grade * (pc["s0"] - a)
        # two pieces that overlap on a bend: not in one plane (the asphalt would flicker)
        low = pc["back"] > 0.05 and not low
        slope = grade * (pc["s1"] - pc["s0"]) / pc["chord"]
        yaw = (pc["bearing"] + 270.0) % 360.0
        decks.append({"prefab": pc["prefab"], "x": float(pc["p"][0]), "z": float(pc["p"][1]),
                      "y": y - slope * pc["back"] - DECK_TOP_M - BEND_DROP_M * low, "yaw": yaw,
                      "roll": math.degrees(math.atan(slope)), "kind": "deck",
                      "length_m": pc["length_m"]})
        if i == 0:
            continue
        c = way.at(pc["s0"])
        r = math.radians(pc["bearing"])
        ux, uz = math.sin(r), math.cos(r)              # along the road
        foot = [(da, dc) for da in (-PILLAR_HALF_ALONG_M, 0, PILLAR_HALF_ALONG_M)
                for dc in (-PILLAR_HALF_ACROSS_M, 0, PILLAR_HALF_ACROSS_M)]
        g = _ground(dem, area, [c[0] + ux * da + uz * dc for da, dc in foot],
                    [c[1] + uz * da - ux * dc for da, dc in foot])
        if not np.isfinite(g).any():
            continue
        ground = float(np.nanmin(g))
        soffit = y - DECK_TOP_M + DECK_BOTTOM_M
        if soffit - ground < PIER_MIN_M:
            continue
        n = math.ceil((soffit - ground + PIER_BURY_M) / PILLAR_H_M - 1e-6)
        # the pillar's body (not its pivot) under the joint
        px, pz = c[0] - ux * PILLAR_CENTRE_X_M, c[1] - uz * PILLAR_CENTRE_X_M
        for k in range(n):
            pillars.append({"prefab": PILLAR, "x": float(px), "z": float(pz),
                            "y": soffit - PILLAR_TOP_M - k * PILLAR_H_M,
                            "yaw": yaw, "roll": 0.0, "kind": "pillar"})
    return decks, pillars


def _kept_deck(way: Way, kept, dem, area) -> dict:
    """The deck keep_decks wrote down, on the way again."""
    st = np.arange(-WATER_PAST_M - DECK_UNIT_M, way.L + WATER_PAST_M + DECK_UNIT_M, 0.1)
    p = way.many(st)
    ends = sorted((float(st[np.hypot(*(p - k[:2]).T).argmin()]), float(k[2])) for k in kept)
    pieces = layout(way, ends[0][0], ends[1][0])
    a, b = pieces[0]["s0"], pieces[-1]["s1"]
    g = SEAT_MAX_GRADE
    rise = [min(max(seat(way, s, o, dem, area)[1], -g), g) for s, o in ((a, -1), (b, 1))]
    return {"way": way, "pieces": pieces, "a": a, "b": b, "y0": ends[0][1], "y1": ends[1][1],
            "rise0": rise[0], "rise1": rise[1], "lift": (0.0, 0.0), "water": True}


def _over_water(way: Way, sp: dict, channels: list, dem, area, cfg: dict) -> dict | None:
    """The deck of a bridge way over water (see fit): it covers the channels and
    what else lies low, stands clear of the water and is no steeper than
    max_grade; `lift` is how far each end stands over the road. None for creeks
    alone that would lift the road over CREEK_LIFT_M."""
    # (a river reaches past the end of a bridge drawn too short: so does the deck)
    lo = max(-WATER_PAST_M, way.s[0], min(c[0] for c in channels) - BEARING_M)
    hi = min(way.L + WATER_PAST_M, way.s[-1], max(c[1] for c in channels) + BEARING_M)
    if sp["gap_m"] > GAP_EDGE_M + 0.05:
        a, b = gap_range(way, sp, dem, area)
        lo, hi = min(lo, a), max(hi, b)
    pieces = layout(way, lo, hi)
    a, b = pieces[0]["s0"], pieces[-1]["s1"]
    (r0, rise0), (r1, rise1) = seat(way, a, -1, dem, area), seat(way, b, 1, dem, area)
    if not np.isfinite([r0, r1]).all():
        r0, r1 = sp["y0"], sp["y1"]
    most = float(cfg["max_grade"]) * (b - a)
    y0, y1 = max(r0, r1 - most), max(r1, r0 - most)
    up = 0.0
    for c0, c1, least, _kind in channels:
        for s in (max(c0, a), min(c1, b)):
            up = max(up, least - (y0 + (y1 - y0) * (s - a) / (b - a)))
    y0, y1 = y0 + up, y1 + up
    if max(y0 - r0, y1 - r1) > CREEK_LIFT_M and all(c[3] == "stream" for c in channels):
        return None
    g = SEAT_MAX_GRADE
    return {"way": way, "pieces": pieces, "a": a, "b": b, "y0": y0, "y1": y1,
            "rise0": min(max(rise0, -g), g), "rise1": min(max(rise1, -g), g),
            "lift": (y0 - r0, y1 - r1), "water": True}


def fit(pts, highway: str, dem, area, cfg: dict, water=()) -> tuple[dict, dict | None]:
    """(span, deck) of a bridge way (a Way, or its points); deck None when it stays
    a road. deck: the way, the pieces, where the first begins and the last ends
    along the way (a, b: a little past the way's own ends where the pieces are
    longer than it), the heights there (y0, y1) and the road's rise per metre
    away from each (rise0, rise1). water: the crossings of mapped water under the
    way (road_lines): with one, it is a deck whatever the drop (_over_water)."""
    way = _way(pts)
    sp = span(way, dem, area)
    site = bridge_models.match(cfg, area, way.many([0.0, way.L]) + area.bounds[:2]) \
        if base_class(highway) in cfg["classes"] else None
    # only a way laid on the model's line (bridge_models.fit_roads, in load_roads)
    if site and sp["ok"] and abs(way.L - (site["s1"] - site["s0"])) < 1.0:
        ends = [(float(bridge_models.height(site, site[k])), r)
                for k, r in zip(("s0", "s1"), site["away"])]
        if np.hypot(*(way.at(0.0) + area.bounds[:2] - bridge_models.axis(site, site["s0"])[0])) \
                > bridge_models.NEAR_M:
            ends.reverse()                             # drawn from north to south
        (y0, rise0), (y1, rise1) = ends
        return sp, {"way": way, "pieces": [], "a": 0.0, "b": way.L, "y0": y0, "y1": y1,
                    "rise0": rise0, "rise1": rise1, "model": site}
    if water and sp["ok"] and _takes_water(highway):
        kept = [w[1:] for w in water if w[0] == "deck"]
        if kept:
            return sp, _kept_deck(way, kept[0], dem, area)
        channels = _channels(way, water, dem, area)
        deck = _over_water(way, sp, channels, dem, area, cfg) if channels else None
        if deck:
            return sp, deck
    if not wants_deck(highway, sp, cfg):
        return sp, None
    pieces = layout(way, *gap_range(way, sp, dem, area))
    a, b = pieces[0]["s0"], pieces[-1]["s1"]
    (y0, rise0), (y1, rise1) = seat(way, a, -1, dem, area), seat(way, b, 1, dem, area)
    if (not np.isfinite([y0, y1]).all() or abs(y1 - y0) > float(cfg["max_grade"]) * (b - a)
            or max(abs(rise0), abs(rise1)) > SEAT_MAX_GRADE):
        return {**sp, "steep": True}, None
    return sp, {"way": way, "pieces": pieces, "a": a, "b": b, "y0": y0, "y1": y1,
                "rise0": rise0, "rise1": rise1}


def _neighbour(lines: list, i: int, k: int):
    """(line number, which end) of the road that goes on where line i ends (k 0:
    its start, -1: its end): the same class first, then the straightest."""
    from .roadlayer import FOOT_TRAILS
    hw, _, xy = lines[i]
    out = xy[0] - xy[1] if k == 0 else xy[-1] - xy[-2]
    best = None
    for j, (other, _b, q) in enumerate(lines):
        if j == i or other in FOOT_TRAILS:
            continue
        for e in (0, -1):
            if np.hypot(*(q[e] - xy[k])) > JOINT_M:
                continue
            d = q[1] - q[0] if e == 0 else q[-2] - q[-1]
            turn = float(d @ out) / max(np.hypot(*d) * np.hypot(*out), 1e-9)
            if turn > 0.3 and (best is None or (other == hw, turn) > best[0]):
                best = ((other == hw, turn), (j, e))
    return best[1] if best else None


def road_lines(roads, area, geoms=None) -> list:
    """[(highway, is a bridge, points in local metres)] of every road line (a
    gdf with `highway`, `bridge`, `over_water`), clipped to the map; a bridge over
    mapped water has its crossings in place of True. geoms: the rows' lines
    already clipped (and trimmed) as roads.layer draws them, one per row."""
    import shapely
    from shapely.geometry import box
    from .roadlayer import DENSIFY_M, _is_bridge, _iter_lines
    left, bottom, right, top = area.bounds
    inside, out = box(left, bottom, right, top), []
    tagged = roads["bridge"] if "bridge" in roads.columns else [None] * len(roads)
    wet = roads["over_water"] if "over_water" in roads.columns else [""] * len(roads)
    clipped = geoms is not None
    for hw, br, over, geom in zip(roads["highway"], tagged, wet, geoms if clipped else roads.geometry):
        if geom is None or geom.is_empty:
            continue
        for co in _iter_lines(shapely.segmentize(geom if clipped else geom.intersection(inside),
                                                 DENSIFY_M)):
            if len(co) > 1:
                xy = np.array([c[:2] for c in co], float) - (left, bottom)
                out.append((str(hw or ""), _is_bridge(br) and (_crossings(over, xy, (left, bottom)) or True), xy))
    return out


def fits(lines: list, dem, area, cfg: dict) -> dict:
    """{line number: (way, span, deck or None, neighbours at its start and end)} of
    every bridge way of `lines` (road_lines)."""
    out = {}
    for i, (hw, bridge, xy) in enumerate(lines):
        if not bridge:
            continue
        nb = [_neighbour(lines, i, k) for k in (0, -1)]
        go = [None if n is None else lines[n[0]][2][::1 if n[1] == 0 else -1] for n in nb]
        way = Way(xy, *go)
        out[i] = (way, *fit(way, hw, dem, area, cfg, () if bridge is True else bridge), nb)
    return out


def _open_under(way: Way, deck: dict, half: float, dem, area) -> tuple[float, float]:
    """(from, to) along the way between which the deck stands UNDER_CLEAR_M or more
    over the ground across its whole width. Nearer its ends plants, stones and
    ground cover would come up through it."""
    st = np.arange(deck["a"], deck["b"] + 1e-6, 1.0)
    p = way.many(st)
    u = np.gradient(p, axis=0)
    u /= np.maximum(np.hypot(*u.T), 1e-9)[:, None]
    top = deck["y0"] + (deck["y1"] - deck["y0"]) * (st - deck["a"]) / max(deck["b"] - deck["a"], 1e-9)
    g = np.array([_ground(dem, area, p[:, 0] - w * u[:, 1], p[:, 1] + w * u[:, 0])
                  for w in (-half, 0.0, half)])
    clear = np.flatnonzero((top - np.where(np.isfinite(g), g, -1e9).max(axis=0)) > UNDER_CLEAR_M)
    if not len(clear):
        return deck["b"], deck["b"]
    return st[clear[0]], st[clear[-1]]


def clear_beds(bed, roads, dem, area, cfg: dict | None) -> None:
    """Take the road-bed paint (a boolean grid, changed in place) off the decks
    of `roads` (load_roads): the ground and the river show under them. The rest
    of every way keeps it, or grass grows through the road, and so does the
    ground under a deck's ends where it lies close under it (_open_under)."""
    if not cfg or roads is None or not len(roads) or "bridge" not in roads.columns:
        return
    from shapely.geometry import LineString
    from . import rio
    from .roadlayer import tag_for_highway
    left, bottom, _r, _t = area.bounds
    lines = road_lines(roads, area)
    strips = []
    for i, (way, _sp, deck, _nb) in fits(lines, dem, area, cfg).items():
        if deck:
            half = float(tag_for_highway(lines[i][0])["width"]) / 2 + area.cell_m
            a, b = _open_under(way, deck, half, dem, area)
            if b - a < 1.0:
                continue
            ln = LineString([(p["x"] + left, p["z"] + bottom) for p in way.cut(a, b)])
            strips.append(ln.buffer(half, cap_style="flat"))
    if strips:
        bed &= ~rio.rasterize_mask(strips, area)


class Planner:
    """Collects the decks of one roads.layer, within the map's caps."""

    def __init__(self, cfg: dict, dem, area):
        self.cfg, self.dem, self.area = cfg, dem, area
        self.rows: list[dict] = []
        self.decks: list[dict] = []            # fit's decks, with their line (y on the deck)
        self.open_ends: list[dict] = []        # an end too short for a road, with none to join
        self.bridges: list[dict] = []
        self.skipped: list[dict] = []
        self.pieces = 0
        self.pillars = 0

    def split(self, pts, highway: str, fitted=None):
        """A bridge way as [(points, is deck), ...]: the deck on its straight line
        and the ends that lie on the ground, the pieces recorded; the way itself,
        [(pts, None)], when all of it stays a road."""
        if not isinstance(pts, Way) and len(pts) < 2:
            return [(pts, None)]
        way = _way(pts)
        whole = [(way.cut(0.0, way.L) if pts is way else pts, None)]
        sp, deck = fitted or fit(way, highway, self.dem, self.area, self.cfg)
        mid = way.at(way.L / 2)
        where = {"highway": highway, "x": round(float(mid[0]), 1), "z": round(float(mid[1]), 1),
                 "length_m": round(sp["length_m"], 1), "gap_m": round(sp.get("gap_m", 0.0), 1)}
        if deck is None:
            if sp.get("ok") and sp["gap_m"] >= float(self.cfg["min_gap_m"]):
                why = ("class" if base_class(highway) not in self.cfg["classes"] else
                       "short" if sp["length_m"] < float(self.cfg["min_length_m"]) else
                       "ground over the deck line" if sp["over_m"] > float(self.cfg["max_over_m"])
                       else "steep")
                self.skipped.append({**where, "why": why})
            return whole
        a, b, y0, y1 = deck["a"], deck["b"], deck["y0"], deck["y1"]
        decks, pillars = lay_deck(deck, self.dem, self.area)
        if (self.pieces + len(decks) > int(self.cfg["max_pieces"])
                or self.pillars + len(pillars) > int(self.cfg["max_pillars"])):
            self.skipped.append({**where, "why": "over the cap"})
            return whole
        self.pieces += len(decks)
        self.pillars += len(pillars)
        self.rows += decks + pillars
        self.bridges.append({**where, "y0": round(y0, 2), "y1": round(y1, 2),
                             "ground_min": round(sp["low_m"], 1), "deck_m": round(b - a, 1),
                             **({"model": deck["model"]["key"]} if deck.get("model") else {}),
                             **({"over_water": True} if deck.get("water") else {}),
                             **({"lift_m": round(max(deck["lift"]), 2)} if max(deck.get("lift", (0,))) > 0.05 else {}),
                             "pieces": len(decks), "pillars": len(pillars),
                             "piers": len({(p["x"], p["z"]) for p in pillars}),
                             "grade_pct": round(100 * (y1 - y0) / (b - a), 2),
                             # the road's rise going away from each end of the deck
                             "approach_pct": [round(100 * deck["rise0"], 1), round(100 * deck["rise1"], 1)]})
        self.decks.append({**deck, "line": deck_points(way.cut(a, b), y0, y1)})
        out = [(way.cut(0.0, a), False)] if a > 0.05 else []
        out.append((self.decks[-1]["line"], True))
        if way.L - b > 0.05:
            out.append((way.cut(b, way.L), False))
        return out

    def plan(self, lines: list) -> list:
        """What becomes of every line of road_lines: [(points with y 0, deck), ...]
        each, deck None for a whole way, False for a bridge way's end that stays
        a road, True for a deck. Every road meets the deck where its last piece
        ends: an end under ROAD_PART_MIN_M goes on the road that continues there,
        and that road is cut back where the pieces reach past the way's end."""
        found = fits(lines, self.dem, self.area, self.cfg)
        runs, ends = {}, {}
        decked = {i for i, f in found.items() if f[2]}
        for i, (way, sp, deck, nb) in found.items():
            runs[i] = self.split(way, lines[i][0], (sp, deck))
            if len(runs[i]) == 1 and runs[i][0][1] is None:
                decked.discard(i)
                continue
            for k, over in ((0, -deck["a"]), (-1, deck["b"] - way.L)):
                road = nb[k] if nb[k] is not None and nb[k][0] not in decked else None
                if over > 0.05 and road:
                    ends[road] = over
                part, is_deck = runs[i][k]
                if is_deck or -over >= ROAD_PART_MIN_M:
                    continue
                if road:
                    xz = [(p["x"], p["z"]) for p in part]
                    ends[road] = xz[:-1] if k == -1 else xz[::-1][:-1]   # from the deck to the joint
                elif -over >= ROAD_PART_ALONE_M:
                    continue
                else:
                    self.open_ends.append({"x": round(part[k]["x"], 1), "z": round(part[k]["z"], 1),
                                           "length_m": round(-over, 2)})
                runs[i].pop(k)
        out = []
        for i, (_hw, _b, xy) in enumerate(lines):
            if i in decked:
                out.append(runs[i])
                continue
            way, e0, e1 = Way(xy), ends.get((i, 0), 0.0), ends.get((i, -1), 0.0)
            room = max(way.L - ROAD_PART_ALONE_M, 0.0)
            a = min(e0, room) if isinstance(e0, float) else 0.0
            b = way.L - (min(e1, room - a) if isinstance(e1, float) else 0.0)
            pts = [{"x": float(p[0]), "y": 0.0, "z": float(p[1])} for p in xy] \
                if a == 0.0 and b == way.L else way.cut(a, b)
            add = [[{"x": x, "y": 0.0, "z": z} for x, z in e] if isinstance(e, list) else []
                   for e in (e0, e1)]
            out.append([(add[0] + pts + add[1][::-1], None)])
        return out

    def meet(self, pts: list[dict]) -> list[dict]:
        """A road's points with the end that meets a deck at the deck's height,
        eased in over MEET_M: the smoothing of a road that rises behind the deck
        lifts its end (18 cm at Bixby's north end: a kerb across the road)."""
        for deck in self.decks:
            for e in (deck["line"][0], deck["line"][-1]):
                for k in (0, -1):
                    if math.hypot(pts[k]["x"] - e["x"], pts[k]["z"] - e["z"]) > 0.2:
                        continue
                    by = e["y"] - pts[k]["y"]
                    s = _along(np.array([(p["x"], p["z"]) for p in pts]))
                    d = s if k == 0 else s[-1] - s
                    pts = [{**p, "y": p["y"] + by * max(0.0, 1 - float(di) / MEET_M)}
                           for p, di in zip(pts, d)]
        return pts

    def ends(self, pts: list[dict]) -> str:
        """Which ends of a road meet a deck: "", "start", "end" or "both". The
        plugin gives those no end piece: the game's asphalt fades out over its
        last 4 m, which left dirt between the road and the deck."""
        at = [any(math.hypot(pts[k]["x"] - e["x"], pts[k]["z"] - e["z"]) <= 0.2
                  for deck in self.decks for e in (deck["line"][0], deck["line"][-1]))
              for k in (0, -1)]
        return "both" if all(at) else "start" if at[0] else "end" if at[1] else ""

    @staticmethod
    def lap(pts: list[dict], k: int) -> list[dict]:
        """A road's points with the end k (0 or -1) moved on by DECK_LAP_M, under
        the deck it meets. Ending edge to edge, the last piece of road and the
        deck lie a degree or so apart: a wedge of dirt up to 8 cm wide showed as
        a dark line across the road. The ground falls under the deck
        (BANK_UNDER_M), so the lap lies below its surface."""
        q, p = pts[k], pts[1 if k == 0 else -2]
        d = math.hypot(q["x"] - p["x"], q["z"] - p["z"])
        if d < 1e-6:
            return pts
        f = DECK_LAP_M / d
        end = {**q, "x": q["x"] + (q["x"] - p["x"]) * f, "z": q["z"] + (q["z"] - p["z"]) * f}
        return [end] + pts[1:] if k == 0 else pts[:-1] + [end]

    def report(self) -> dict:
        wait = bridge_models.waiting(self.cfg, self.area)
        return {"bridges": self.bridges, "pieces": self.pieces, "pillars": self.pillars,
                **({"models_not_imported": wait} if wait else {}),
                "not_decked": self.skipped, "open_ends": self.open_ends, "file": CSV_NAME}


def csv_text(rows: list[dict]) -> str:
    """bridges.csv: `"prefab" X Y Z Yaw Pitch Roll Scale` like the object CSVs,
    but Y is the pivot's ABSOLUTE height (not snapped to the ground) and Roll
    the deck's tilt along its +X."""
    return "".join(f'"{r["prefab"]}" {r["x"]:.3f} {r["y"]:.3f} {r["z"]:.3f} '
                   f'{r["yaw"]:.3f} 0 {r["roll"]:.4f} 1\n' for r in rows)


def write_csv(rows: list[dict], objects_dir: str) -> str:
    """Write objects/bridges.csv (left untouched when its text is the same)."""
    from .objects import _write_if_changed
    os.makedirs(objects_dir, exist_ok=True)
    path = os.path.join(objects_dir, CSV_NAME)
    _write_if_changed(path, csv_text(rows))
    return path


def clear_csv(objects_dir: str) -> None:
    """Bridges off: empty a bridges.csv a build before left (not delete it: the
    build script copies the bundle over the addon's copy without deleting, so a
    removed file would leave the old decks to be placed again)."""
    path = os.path.join(objects_dir, CSV_NAME)
    if os.path.exists(path):
        from .objects import _write_if_changed
        _write_if_changed(path, "")


def _graded(g: np.ndarray, r0: int, c0: int, deck: dict, area) -> np.ndarray:
    """The heights g (a window of the map's grid from row r0, column c0) graded to
    a deck. Behind each end the road bench is set to the deck's height, carried
    on at the road's own rise: level across the carriageway over the last
    APPROACH_FLAT_M (and one cell under the deck, falling to BANK_UNDER_M lower:
    lower at once, the 2 m grid left a 7 cm dip at the joint), faded into
    the ground by APPROACH_M and to the sides. Beside the deck, ground within
    BANK_M of its line that stands over it is cut to BANK_UNDER_M under it (at
    Bixby and Rocky Creek 2 m of bank stood on one lane of the first 5-10 m)."""
    import shapely
    from shapely.geometry import LineString
    left, bottom, _r, _t = area.bounds
    t, cell = area.transform, float(area.cell_m)
    e, n = np.meshgrid(t.c + (np.arange(c0, c0 + g.shape[1]) + .5) * t.a - left,
                       t.f + (np.arange(r0, r0 + g.shape[0]) + .5) * t.e - bottom)
    cells = shapely.points(e, n)
    solid = np.isfinite(g) & (g != getattr(area, "nodata", None))
    way, new = deck["way"], g.astype(float)
    length = max(deck["b"] - deck["a"], 1e-9)
    grade = (deck["y1"] - deck["y0"]) / length
    for sv, out, y, rise, inward in ((deck["a"], -1, deck["y0"], deck["rise0"], grade),
                                     (deck["b"], 1, deck["y1"], deck["rise1"], -grade)):
        lead = 2 * cell
        ln = LineString(way.many(sv + out * np.arange(-lead, APPROACH_M + 2.1, 1.0)))
        d = shapely.line_locate_point(ln, cells) - lead         # metres behind the deck's end
        to = np.where(d >= 0, y + rise * d, y - inward * d - BANK_UNDER_M * np.clip(-d / cell, 0, 1))
        w = np.clip((APPROACH_M - d) / (APPROACH_M - APPROACH_FLAT_M), 0, 1) * (d >= -cell)
        w = w * np.clip((APPROACH_HALF_M + APPROACH_FADE_M - shapely.distance(ln, cells))
                        / APPROACH_FADE_M, 0, 1)
        new = np.where(solid, new + (to - new) * w, new)
    ln = LineString([(p["x"], p["z"]) for p in deck["line"]])
    along = shapely.line_locate_point(ln, cells)
    top = deck["y0"] + grade * length * along / max(ln.length, 1e-9) \
        - BANK_UNDER_M * np.clip(np.minimum(along, ln.length - along) / cell, 0, 1)
    high = solid & (new > top) & shapely.contains(ln.buffer(BANK_M, cap_style="flat"), cells)
    new[high] = top[high]
    return np.where(np.abs(new - g) > 1e-3, new, g).astype(g.dtype)


def _window(deck: dict, area, shape) -> tuple[int, int, int, int]:
    """(first row, last row + 1, first column, last column + 1) that _graded needs."""
    left, bottom, _r, _t = area.bounds
    t = area.transform
    p = deck["way"].many(np.arange(deck["a"] - APPROACH_M, deck["b"] + APPROACH_M + 1.0, 2.0)) \
        + (left, bottom)
    r = APPROACH_HALF_M + APPROACH_FADE_M + 2 * area.cell_m
    (x0, y0), (x1, y1) = p.min(axis=0) - r, p.max(axis=0) + r
    return (max(0, int((y1 - t.f) / t.e)), min(shape[0], int((y0 - t.f) / t.e) + 1),
            max(0, int((x0 - t.c) / t.a)), min(shape[1], int((x1 - t.c) / t.a) + 1))


def grade_dem(decks: list, area, dem: np.ndarray) -> np.ndarray:
    """dem graded to the decks (a copy; dem itself when there are none)."""
    if not decks:
        return dem
    out = dem.copy()
    for deck in decks:
        r0, r1, c0, c1 = _window(deck, area, out.shape)
        if r1 > r0 and c1 > c0:
            out[r0:r1, c0:c1] = _graded(out[r0:r1, c0:c1], r0, c0, deck, area)
    return out


def grade_bundle(decks: list, area, tif: str) -> tuple[int, float]:
    """Grade the bundle's heightmap.tif and .asc to the decks; (cells changed, the
    largest change in metres)."""
    if not decks or not os.path.exists(tif):
        return 0, 0.0
    import rasterio
    from rasterio.windows import Window
    from .rio import write_asc_from_tif
    n, most = 0, 0.0
    with rasterio.open(tif, "r+") as ds:
        if (ds.height, ds.width) != tuple(area.shape):
            return 0, 0.0
        for deck in decks:
            r0, r1, c0, c1 = _window(deck, area, ds.shape)
            if r1 <= r0 or c1 <= c0:
                continue
            win = Window(c0, r0, c1 - c0, r1 - r0)
            g = ds.read(1, window=win)
            new = _graded(g, r0, c0, deck, area)
            moved = new != g
            if moved.any():
                ds.write(new, 1, window=win)
                n += int(moved.sum())
                most = max(most, float(np.abs(new - g)[moved].max()))
    if n:
        write_asc_from_tif(tif, os.path.splitext(tif)[0] + ".asc")
    return n, most


def finish(planner, report: dict, out_path: str, ref_csv_path: str | None) -> None:
    """Write objects/bridges.csv for a roads.layer just written (beside its
    roads_reference.csv) and add the bridges to the report; planner None = off."""
    odir = (os.path.dirname(os.path.abspath(ref_csv_path)) if ref_csv_path else
            os.path.join(os.path.dirname(os.path.abspath(out_path)), "objects"))
    if planner is None:
        clear_csv(odir)
        return
    write_csv(planner.rows, odir)
    report["bridges"] = planner.report()
    tif = os.path.join(os.path.dirname(os.path.abspath(out_path)), "heightmap.tif")
    n, most = grade_bundle(planner.decks, planner.area, tif)
    report["bridges"].update(bank_cells=n, bank_max_m=round(most, 2))
    for b in planner.bridges:
        print(f"  bridge : {b['highway']} at x {b['x']:.0f} z {b['z']:.0f}: {b['deck_m']:.0f} m deck, "
              f"{b['gap_m']:.0f} m over the ground; {b['pieces']} deck pieces, {b['pillars']} pillars")
