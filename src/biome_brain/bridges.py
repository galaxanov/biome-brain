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
  * hillside that would stand on a deck's first metres is cut down to it in the
    bundle's heightmap.

A bridge way only becomes a deck when the ground under it falls more than
`min_gap_m` (4 m) below the straight line between its ends, it is at least
`min_length_m` long and no steeper than `max_grade`; a low bridge or a culvert
stays a road on the ground, as before. The deck covers the gap only; where the
way runs on over solid ground its ends stay a road. The sizes were read from
the game's own files (.xob bounds and colliders, .et prefabs). No piece is
scaled.

What this cannot do with stock pieces: an arch. Bixby Creek's 100 m open
spandrel arch becomes a concrete viaduct on stacked pillars (the game has no
taller pier and no long span).
"""
from __future__ import annotations

import math
import os

import numpy as np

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
ROAD_PART_MIN_M = 8.0         # a shorter end of the way goes with the deck
BANK_M = 6.0                  # ground over the deck this near its line is cut ...
BANK_UNDER_M = 0.1            # ... to this far under the carriageway
PIER_MIN_M = 1.0              # a joint less than this over the ground rests on it
PIER_BURY_M = 1.0             # the lowest pillar reaches this far into the ground

DEFAULTS = {
    "enabled": False,
    "min_gap_m": 4.0,         # the ground this far under the deck line: a span
    "min_length_m": 12.0,
    "max_over_m": 1.0,        # ground this far OVER the deck line: no deck
    "max_grade": 0.10,        # a steeper deck (abutments read off a slope) stays a road
    "max_pieces": 200,        # deck pieces per map
    "max_pillars": 400,       # pillars per map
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


def span(pts: list[dict], dem, area) -> dict:
    """What the ground does under a bridge way (pts: dicts with local x, z, as
    roadlayer builds them, densified): its length, the ground at each end
    (y0, y1: the abutments), and the most the ground falls under (gap) and
    rises over (over) the straight deck line between them."""
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = _along(xz)
    st = np.arange(0.0, s[-1] + 1e-6, 2.0) if s[-1] > 2.0 else np.array([0.0, s[-1]])
    x, z = np.interp(st, s, xz[:, 0]), np.interp(st, s, xz[:, 1])
    g = _ground(dem, area, x, z)
    if not np.isfinite(g[0]) or not np.isfinite(g[-1]):
        return {"length_m": float(s[-1]), "ok": False}
    y0, y1 = float(g[0]), float(g[-1])
    deck = y0 + (y1 - y0) * st / max(s[-1], 1e-9)
    d = deck - g
    fin = np.isfinite(d)
    return {"length_m": float(s[-1]), "y0": y0, "y1": y1, "ok": True,
            "gap_m": float(np.max(d[fin])) if fin.any() else 0.0,
            "over_m": float(np.max(-d[fin])) if fin.any() else 0.0,
            "low_m": float(np.nanmin(g))}


def wants_deck(highway: str, sp: dict, cfg: dict) -> bool:
    """True when a bridge way of this class and span becomes a deck."""
    return bool(sp.get("ok") and highway in cfg["classes"]
                and sp["length_m"] >= float(cfg["min_length_m"])
                and sp["gap_m"] >= float(cfg["min_gap_m"])
                and sp["over_m"] <= float(cfg["max_over_m"]))


def deck_points(pts: list[dict], y0: float, y1: float) -> list[dict]:
    """pts with y on the straight deck line from y0 (first point) to y1."""
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = _along(xz)
    L = max(float(s[-1]), 1e-9)
    return [{**p, "y": float(y0 + (y1 - y0) * si / L)} for p, si in zip(pts, s)]


def _point_at(xz: np.ndarray, s: np.ndarray, sv: float) -> np.ndarray:
    """The point at distance sv along the polyline, the end segments extended
    straight past either end."""
    if sv <= 0:
        d = xz[1] - xz[0]
        return xz[0] + d / max(np.hypot(*d), 1e-9) * sv
    if sv >= s[-1]:
        d = xz[-1] - xz[-2]
        return xz[-1] + d / max(np.hypot(*d), 1e-9) * (sv - s[-1])
    return np.array([np.interp(sv, s, xz[:, 0]), np.interp(sv, s, xz[:, 1])])


def gap_range(pts: list[dict], sp: dict, dem, area) -> tuple[float, float]:
    """(from, to) along the way between which the ground lies more than
    GAP_EDGE_M under the straight line between its ends, with BEARING_M more on
    each side: what the deck must cover. The rest of the way is on the ground
    (OSM maps Bixby's bridge 30 m longer than the canyon) and stays a road."""
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = _along(xz)
    st = np.arange(0.0, s[-1] + 1e-6, 1.0)
    g = _ground(dem, area, np.interp(st, s, xz[:, 0]), np.interp(st, s, xz[:, 1]))
    line = sp["y0"] + (sp["y1"] - sp["y0"]) * st / max(s[-1], 1e-9)
    low = np.flatnonzero(line - g > GAP_EDGE_M)
    return max(0.0, st[low[0]] - BEARING_M), min(float(s[-1]), st[low[-1]] + BEARING_M)


def _walk(xz, s, start: float, to: float) -> list[dict]:
    """Deck pieces end to end from `start` until `to` is covered: 26 m where the
    way is straight, 13 m on a bend and at the end. At a bend a piece starts
    back inside the one before it, so no wedge opens at the outer edge."""
    out, sv, last = [], start, None

    def chord_end(sv, p, c):
        lo, hi = sv, sv + 2 * c
        for _ in range(40):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if np.hypot(*(_point_at(xz, s, m) - p)) < c else (lo, m)
        return (lo + hi) / 2

    while sv < to - DECK_SHORT_OK_M or not out:
        p = _point_at(xz, s, sv)
        for prefab, ln in DECK_PIECES:
            back = 0.0
            for _ in range(3):                     # the kink sets the overlap
                e = chord_end(sv, p, ln - back)
                d = _point_at(xz, s, e) - p
                u = d / max(np.hypot(*d), 1e-9)
                bearing = math.degrees(math.atan2(u[0], u[1])) % 360.0
                kink = 0.0 if last is None else abs((bearing - last + 180.0) % 360.0 - 180.0)
                back = min(2 * DECK_HALF_WIDTH_M * math.tan(math.radians(kink) / 2), BACK_MAX_M)
            if ln == DECK_UNIT_M:
                break
            mid = np.array([_point_at(xz, s, q) for q in np.linspace(sv, e, 14)]) - p
            if np.abs(mid[:, 0] * u[1] - mid[:, 1] * u[0]).max() <= BEND_M \
                    and to - sv > DECK_UNIT_M + DECK_SHORT_OK_M:
                break
        out.append({"prefab": prefab, "length_m": ln, "s0": sv, "s1": e, "p": p - u * back,
                    "back": back, "bearing": bearing, "chord": ln - back})
        sv, last = e, bearing
    return out


def layout(pts: list[dict], ga: float, gb: float) -> list[dict]:
    """The pieces that cover ga..gb, what they are longer than it shared between
    both ends and kept on the way where it is long enough."""
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = _along(xz)
    L = float(s[-1])
    pieces = _walk(xz, s, ga, gb)
    for _ in range(3):
        a, b = pieces[0]["s0"], pieces[-1]["s1"]
        over = b - gb
        start = ga - max(over, 0.0) / 2
        if b - a <= L:
            start = min(max(start, 0.0), L - (b - a))
        else:
            start = (L - (b - a)) / 2
        again = _walk(xz, s, start, gb)
        if again[-1]["s1"] < gb - DECK_SHORT_OK_M:
            break
        pieces = again
    return pieces


def lay_deck(pts: list[dict], deck: dict, dem, area) -> tuple[list, list]:
    """(deck rows, pillar rows) of a deck (fit), at y0 and y1 at its ends; a pier
    under each joint off the ground. Rows: prefab, x, y (absolute: the pivot),
    z, yaw (clockwise from north; the piece's +X along the road), roll (degrees,
    the deck's rise along +X), kind."""
    pieces, a, y0 = deck["pieces"], deck["a"], deck["y0"]
    grade = (deck["y1"] - y0) / max(deck["b"] - a, 1e-9)
    decks, pillars = [], []
    xz = np.array([(p["x"], p["z"]) for p in pts], float)
    s = _along(xz)
    for i, pc in enumerate(pieces):
        y = y0 + grade * (pc["s0"] - a)
        slope = grade * (pc["s1"] - pc["s0"]) / pc["chord"]
        yaw = (pc["bearing"] + 270.0) % 360.0
        decks.append({"prefab": pc["prefab"], "x": float(pc["p"][0]), "z": float(pc["p"][1]),
                      "y": y - slope * pc["back"] - DECK_TOP_M, "yaw": yaw,
                      "roll": math.degrees(math.atan(slope)), "kind": "deck",
                      "length_m": pc["length_m"]})
        if i == 0:
            continue
        c = _point_at(xz, s, pc["s0"])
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


def _cut(pts: list[dict], a: float, b: float) -> list[dict]:
    """The part of a way from a to b (metres along it), end points added."""
    s = _along(np.array([(p["x"], p["z"]) for p in pts], float))

    def at(v):
        return {**pts[0], **{k: float(np.interp(v, s, [p[k] for p in pts])) for k in "xyz"}}
    return [at(a)] + [p for p, v in zip(pts, s) if a + 0.5 < v < b - 0.5] + [at(b)]


def fit(pts: list[dict], highway: str, dem, area, cfg: dict) -> tuple[dict, dict | None]:
    """(span, deck) of a bridge way; deck None when it stays a road. deck: the
    layout, its ends a, b on the way and the ground heights y0, y1 there."""
    sp = span(pts, dem, area)
    if not wants_deck(highway, sp, cfg):
        return sp, None
    pieces = layout(pts, *gap_range(pts, sp, dem, area))
    L = sp["length_m"]
    a, b = max(0.0, pieces[0]["s0"]), min(L, pieces[-1]["s1"])
    a, b = (0.0 if a < ROAD_PART_MIN_M else a), (L if L - b < ROAD_PART_MIN_M else b)
    part = _cut(pts, a, b)
    g = _ground(dem, area, [part[0]["x"], part[-1]["x"]], [part[0]["z"], part[-1]["z"]])
    if not np.isfinite(g).all() or abs(g[1] - g[0]) > float(cfg["max_grade"]) * (b - a):
        return {**sp, "steep": True}, None
    return sp, {"pieces": pieces, "a": a, "b": b, "y0": float(g[0]), "y1": float(g[1])}


def clear_beds(bed, roads, dem, area, cfg: dict | None) -> None:
    """Take the road-bed paint (a boolean grid, changed in place) off the decks
    of `roads` (load_roads): the ground and the river show under them. The rest
    of every way keeps it, or grass grows through the road."""
    if not cfg or roads is None or not len(roads) or "bridge" not in roads.columns:
        return
    import shapely
    from shapely.geometry import LineString, box
    from . import rio
    from .roadlayer import _is_bridge, _iter_lines, tag_for_highway
    left, bottom, right, top = area.bounds
    strips = []
    for hw, br, geom in zip(roads["highway"], roads["bridge"], roads.geometry):
        if not _is_bridge(br) or geom is None or geom.is_empty:
            continue
        for co in _iter_lines(shapely.segmentize(geom.intersection(box(left, bottom, right, top)), 5.0)):
            pts = [{"x": c[0] - left, "y": 0.0, "z": c[1] - bottom} for c in co]
            deck = fit(pts, str(hw), dem, area, cfg)[1] if len(pts) > 1 else None
            if deck:
                ln = LineString([(p["x"] + left, p["z"] + bottom)
                                 for p in _cut(pts, deck["a"], deck["b"])])
                strips.append(ln.buffer(float(tag_for_highway(str(hw))["width"]) / 2 + area.cell_m,
                                        cap_style="flat"))
    if strips:
        bed &= ~rio.rasterize_mask(strips, area)


class Planner:
    """Collects the decks of one roads.layer, within the map's caps."""

    def __init__(self, cfg: dict, dem, area):
        self.cfg, self.dem, self.area = cfg, dem, area
        self.rows: list[dict] = []
        self.lines: list[list[dict]] = []      # each deck's points, y on the deck
        self.bridges: list[dict] = []
        self.skipped: list[dict] = []
        self.pieces = 0
        self.pillars = 0

    def split(self, pts: list[dict], highway: str):
        """A bridge way as [(points, is deck), ...]: the deck on its straight line
        and the ends that lie on the ground, the pieces recorded; the way itself,
        [(pts, None)], when all of it stays a road."""
        if len(pts) < 2:
            return [(pts, None)]
        sp, deck = fit(pts, highway, self.dem, self.area, self.cfg)
        mid = pts[len(pts) // 2]
        where = {"highway": highway, "x": round(mid["x"], 1), "z": round(mid["z"], 1),
                 "length_m": round(sp["length_m"], 1), "gap_m": round(sp.get("gap_m", 0.0), 1)}
        if deck is None:
            if sp.get("ok") and sp["gap_m"] >= float(self.cfg["min_gap_m"]):
                why = ("class" if highway not in self.cfg["classes"] else
                       "short" if sp["length_m"] < float(self.cfg["min_length_m"]) else
                       "ground over the deck line" if sp["over_m"] > float(self.cfg["max_over_m"])
                       else "steep")
                self.skipped.append({**where, "why": why})
            return [(pts, None)]
        a, b, y0, y1 = deck["a"], deck["b"], deck["y0"], deck["y1"]
        decks, pillars = lay_deck(pts, deck, self.dem, self.area)
        if (self.pieces + len(decks) > int(self.cfg["max_pieces"])
                or self.pillars + len(pillars) > int(self.cfg["max_pillars"])):
            self.skipped.append({**where, "why": "over the cap"})
            return [(pts, None)]
        self.pieces += len(decks)
        self.pillars += len(pillars)
        self.rows += decks + pillars
        self.bridges.append({**where, "y0": round(y0, 2), "y1": round(y1, 2),
                             "ground_min": round(sp["low_m"], 1), "deck_m": round(b - a, 1),
                             "pieces": len(decks), "pillars": len(pillars),
                             "piers": len({(p["x"], p["z"]) for p in pillars}),
                             "grade_pct": round(100 * (y1 - y0) / (b - a), 2)})
        out = [(_cut(pts, 0.0, a), False)] if a > 0 else []
        out.append((deck_points(_cut(pts, a, b), y0, y1), True))
        self.lines.append(out[-1][0])
        if b < sp["length_m"]:
            out.append((_cut(pts, b, sp["length_m"]), False))
        return out

    def report(self) -> dict:
        return {"bridges": self.bridges, "pieces": self.pieces, "pillars": self.pillars,
                "not_decked": self.skipped, "file": CSV_NAME}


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


def grade_banks(lines: list, area, tif: str) -> int:
    """Lower the ground that stands over a deck in the bundle's heightmap.tif and
    .asc, and return the cells changed. A road bench on a hillside is seldom
    level across at the mapped line: at Bixby Creek and Rocky Creek 2 m of bank
    stood on one lane of the deck's first 5-10 m. Only cells within BANK_M of
    the deck's line that are higher than it less BANK_UNDER_M move, down to that."""
    if not lines or not os.path.exists(tif):
        return 0
    import rasterio
    import shapely
    from rasterio.windows import Window
    from shapely.geometry import LineString
    from .rio import write_asc_from_tif
    left, bottom, _r, _t = area.bounds
    t, n = area.transform, 0
    with rasterio.open(tif, "r+") as ds:
        if (ds.height, ds.width) != tuple(area.shape):
            return 0
        for pts in lines:
            ln = LineString([(p["x"] + left, p["z"] + bottom) for p in pts])
            x0, y0, x1, y1 = ln.buffer(BANK_M + area.cell_m).bounds
            c0, c1 = max(0, int((x0 - t.c) / t.a)), min(ds.width, int((x1 - t.c) / t.a) + 1)
            r0, r1 = max(0, int((y1 - t.f) / t.e)), min(ds.height, int((y0 - t.f) / t.e) + 1)
            win = Window(c0, r0, c1 - c0, r1 - r0)
            g = ds.read(1, window=win)
            e, north = np.meshgrid(t.c + (np.arange(c0, c1) + .5) * t.a,
                                   t.f + (np.arange(r0, r1) + .5) * t.e)
            cells = shapely.points(e, north)
            s = shapely.line_locate_point(ln, cells) / max(ln.length, 1e-9)
            top = pts[0]["y"] + (pts[-1]["y"] - pts[0]["y"]) * s - BANK_UNDER_M
            high = (g > top) & shapely.contains(ln.buffer(BANK_M, cap_style="flat"), cells)
            if high.any():
                g[high] = top[high]
                ds.write(g, 1, window=win)
                n += int(high.sum())
    if n:
        write_asc_from_tif(tif, os.path.splitext(tif)[0] + ".asc")
    return n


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
    report["bridges"]["bank_cells"] = grade_banks(planner.lines, planner.area, tif)
    for b in planner.bridges:
        print(f"  bridge : {b['highway']} at x {b['x']:.0f} z {b['z']:.0f}: {b['deck_m']:.0f} m deck, "
              f"{b['gap_m']:.0f} m over the ground; {b['pieces']} deck pieces, {b['pillars']} pillars")
