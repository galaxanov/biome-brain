"""Town trees beside roads: how near a trunk may stand to a street.

The streets of an old village are narrow and its trees stand at the very edge
of the asphalt. The painted road bed (2 m cells, grown by one) is up to 3 m
wider than the asphalt on each side, so testing trees against it left the
streets bare (Carmel: 3,485 of 34,751 crowns; downtown 226 of 306). In town a
trunk is tested against the road as the game draws it instead: TRUNK_CLEAR_M
off the asphalt. A crown top the lidar shows over the road belongs to a tree
at its side that leans or spreads over it: its trunk moves to the nearer edge
it fits on, at most TRUNK_MOVE_M, else the tree is left out.

Through roads keep more room (RAIL_CLEAR_M): a guard rail stands 0.75 m off
the asphalt, and nothing may stand in it or between it and the cars.
Outside the town nothing changes: there the painted bed keeps the trees off.
"""
from __future__ import annotations

import os
import re

import numpy as np

from .roadlayer import (ASPHALT_SHARE, DECK_CLEAR_M, DECK_HALF_M, DECK_MARK, FOOT_TRAILS,
                        STOCK_ROAD_WIDTH_M, UNPAVED_WIDTH_M, _layer_splines, base_class,
                        tag_for_highway)

TRUNK_CLEAR_M = 0.5           # trunk to asphalt edge (or the edge of a gravel lane)
RAIL_CLEAR_M = 1.75           # ... on a through road, or beside a guard rail
RAIL_NEAR_M = 14.0            # a rail piece (12 m at most) this close to the trunk
FOOT_CLEAR_M = 0.6            # trunk to the middle of a footway: one walks past it
TRUNK_MOVE_M = 3.5            # a crown leans over a lane, not over a highway
THROUGH_ROADS = frozenset({"motorway", "motorway_link", "trunk", "trunk_link",
                           "primary", "primary_link"})
RAILED = THROUGH_ROADS | {"secondary", "secondary_link"}


def drawn_half(head: str) -> float:
    """Half the road surface one sees in the game of a roads.layer line."""
    m = re.search(r"// (\S+) \| prefab", head)
    tag = tag_for_highway(m.group(1) if m else "")
    pm = re.search(r"\| prefab: (\S+)", head)
    wm = re.search(r"\| width: ([\d.]+)", head)
    prefab = pm.group(1) if pm else tag["prefab"]
    if prefab in STOCK_ROAD_WIDTH_M:
        half = float(wm.group(1) if wm else STOCK_ROAD_WIDTH_M[prefab]) * ASPHALT_SHARE / 2
    else:
        half = float(wm.group(1) if wm else UNPAVED_WIDTH_M.get(prefab, tag["width"])) / 2
        half = max(half, float(tag["width"]) / 2)
    return max(half, DECK_HALF_M + DECK_CLEAR_M) if DECK_MARK in head else half


def drawn_corridors(layer_path: str, margin_m: float = 0.0):
    """The roads of a roads.layer as drawn, grown by margin_m, as one polygon in
    local metres. None without roads."""
    import shapely
    from shapely.geometry import LineString
    parts = [LineString(pts).buffer(drawn_half(head) + margin_m)
             for head, pts in _layer_splines(layer_path)]
    return shapely.union_all(parts) if parts else None


def town_roads(bundle: str) -> dict | None:
    """The roads of a bundle's roads.layer for to_road_edge: their lines (local
    metres), and the room a trunk keeps from each centreline, plain and beside
    a guard rail. None without roads."""
    from shapely.geometry import LineString
    lines, need, railed = [], [], []
    for head, pts in _layer_splines(os.path.join(bundle, "roads.layer")):
        m = re.search(r"// (\S+) \| prefab", head)
        cls = base_class(m.group(1) if m else "")
        half = drawn_half(head)
        lines.append(LineString(pts))
        if cls in FOOT_TRAILS:
            need.append(FOOT_CLEAR_M)
            railed.append(FOOT_CLEAR_M)
        else:
            need.append(half + (RAIL_CLEAR_M if cls in THROUGH_ROADS else TRUNK_CLEAR_M))
            railed.append(half + (RAIL_CLEAR_M if cls in RAILED else TRUNK_CLEAR_M))
    if not lines:
        return None
    from .objectrows import read_object_csv
    rails = read_object_csv(os.path.join(bundle, "objects", "guardrails.csv"), "guardrail")
    return {"lines": lines, "need": np.array(need), "railed": np.array(railed),
            "rails": rails.xz if len(rails) else np.zeros((0, 2))}


def to_road_edge(roads: dict | None, x, z, where=None) -> tuple:
    """(x, z, moved, on_road) for trunks at local x, z (only those of `where`
    are looked at): a trunk nearer a road than it may stand is moved to the
    nearer road edge where it stands clear of every road, at most TRUNK_MOVE_M;
    one that finds no such place stays put and is marked on_road."""
    import shapely
    x, z = np.array(x, "float64"), np.array(z, "float64")
    moved, on = np.zeros(len(x), bool), np.zeros(len(x), bool)
    idx = np.arange(len(x)) if where is None else np.nonzero(where)[0]
    if not roads or not len(idx):
        return x, z, moved, on
    lines, need = np.asarray(roads["lines"], object), roads["need"]
    beside_rail = np.zeros(len(x), bool)
    if len(roads["rails"]):
        from scipy.spatial import cKDTree
        d, _ = cKDTree(roads["rails"]).query(np.c_[x[idx], z[idx]],
                                             distance_upper_bound=RAIL_NEAR_M)
        beside_rail[idx] = np.isfinite(d)
    tree = shapely.STRtree(lines)
    far = float(roads["railed"].max()) + 2 * TRUNK_MOVE_M
    ip, il = tree.query(shapely.points(x[idx], z[idx]), predicate="dwithin", distance=far)
    order = np.argsort(ip, kind="stable")
    ip, il = ip[order], il[order]
    for s in np.split(np.arange(len(ip)), np.nonzero(np.diff(ip))[0] + 1):
        if not len(s):
            continue
        i, near = idx[ip[s[0]]], np.sort(il[s])
        room = (roads["railed"] if beside_rail[i] else need)[near]
        ln = lines[near]

        def short(px, pz):
            return room - shapely.distance(ln, shapely.Point(px, pz))
        if (short(x[i], z[i]) <= 0).all():
            continue
        best = None
        todo, seen = [(x[i], z[i])], 0
        while todo and seen < 12:             # off one road may be onto the next: go on from there
            px, pz = todo.pop(0)
            seen += 1
            k = int(np.argmax(short(px, pz)))
            at = ln[k].project(shapely.Point(px, pz))
            q = ln[k].interpolate(at)
            a = ln[k].interpolate(max(0.0, at - 0.5))
            b = ln[k].interpolate(min(ln[k].length, at + 0.5))
            t = np.array([b.x - a.x, b.y - a.y])
            t /= max(float(np.hypot(*t)), 1e-9)
            for side in (1.0, -1.0):
                cx, cz = (q.x - side * t[1] * (room[k] + 0.01),
                          q.y + side * t[0] * (room[k] + 0.01))
                step = float(np.hypot(cx - x[i], cz - z[i]))
                if step > TRUNK_MOVE_M or (best and step >= best[0]):
                    continue
                if (short(cx, cz) <= 0).all():
                    best = (step, cx, cz)
                else:
                    todo.append((cx, cz))
        if best:
            x[i], z[i], moved[i] = best[1], best[2], True
        else:
            on[i] = True
    return x, z, moved, on
