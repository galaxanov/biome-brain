"""Bridges with a model of their own: the first is Bixby Creek Bridge.

A real bridge the stock pieces cannot show (an arch) gets a model built to its
own measures. This module holds what both sides need to know about it and no
more: where the real deck runs (read off the lidar, `assets/bixby/site_fit.py`),
how high, where the model is cut into sections and which prefab each one is.
`assets/bixby/build_bixby.py` builds the model on these numbers in Blender, and
bridges.py lays the same sections at the same places on the map.

Positions along the bridge are `s`: metres along the deck's centre line, 0 near
the middle of the arch, positive going north. `w` is metres to the left of it
(west, toward the sea), z metres up.

A site's model is used only when Workbench has imported it (`ready`): until the
.xob files are there the bridge gets the stock deck, so no map ever has a hole.
Settings: `output.bridges.models: {bixby: false}` turns one off.
"""
from __future__ import annotations

import math
import os
import re

import numpy as np

ADDON = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      "..", "..", "enfusion", "addon"))

BIXBY = {
    "key": "bixby",
    "name": "Bixby Creek Bridge",
    "crs": "EPSG:26910",
    # the deck's centre line: straight over the arch, an arc toward the sea at
    # each end. Fitted to the bridge's own returns in the 2018 lidar.
    "origin": (598497.04, 4025731.43), "bearing": -20.635,
    "south": (-75.0, 88.0), "north": (20.5, 146.0),   # where each arc begins, its radius
    "s0": -119.5, "s1": 98.1,                         # the deck's ends: 217.6 m, 713.9 ft
    "z": 83.13, "grade": 0.01947,                     # the road's height at s 0 (NAVD88), its rise
    "away": (-0.010, 0.022),                          # the road's rise going away from each end
    "width_m": 7.32,                                  # between the curbs
    # sections: cut at the inner faces of the two towers
    "cuts": (-77.4, 20.5),
    "prefabs": (
        "{B1B5B7A1C0DE0011}Prefabs/Structures/BiomeBrain/BixbyBridge_01/BB_BixbyBridge_01_South.et",
        "{B1B5B7A1C0DE0012}Prefabs/Structures/BiomeBrain/BixbyBridge_01/BB_BixbyBridge_01_Arch.et",
        "{B1B5B7A1C0DE0013}Prefabs/Structures/BiomeBrain/BixbyBridge_01/BB_BixbyBridge_01_North.et",
    ),
}
SITES = (BIXBY,)
NEAR_M = 30.0        # a mapped bridge way is this site's when each end is this near the model's
WARP_M = 45.0        # roads this near an end bend over to meet it


def axis(site: dict, s) -> np.ndarray:
    """Easting, northing of the deck's centre line at s (n x 2)."""
    s = np.atleast_1d(np.asarray(s, float))
    b = math.radians(site["bearing"])
    u = np.array([math.sin(b), math.cos(b)])
    left = np.array([-u[1], u[0]])
    along, off = s.copy(), np.zeros_like(s)
    for (at, r), sign in ((site["south"], -1.0), (site["north"], 1.0)):
        on = (s - at) * sign > 0
        th = np.abs(s[on] - at) / r
        along[on] = at + sign * r * np.sin(th)
        off[on] = r * (1 - np.cos(th))
    return np.array(site["origin"]) + along[:, None] * u + off[:, None] * left


def height(site: dict, s):
    """The road's height at s."""
    return site["z"] + site["grade"] * np.asarray(s, float)


def sections(site: dict) -> list[dict]:
    """The model's sections, south to north: prefab, s range, and the pivot (on
    the road, halfway): its s, easting, northing and height."""
    ends = (site["s0"], *site["cuts"], site["s1"])
    out = []
    for prefab, a, b in zip(site["prefabs"], ends, ends[1:]):
        p = (a + b) / 2
        e, n = axis(site, p)[0]
        out.append({"prefab": prefab, "a": a, "b": b, "s": p, "e": float(e), "n": float(n),
                    "y": float(height(site, p))})
    return out


def rows(site: dict, area) -> list[dict]:
    """The sections as bridges.csv rows: every one turned alike, the model's +X
    going north along the arch."""
    left, bottom, _r, _t = area.bounds
    return [{"prefab": q["prefab"], "x": q["e"] - left, "z": q["n"] - bottom, "y": q["y"],
             "yaw": (site["bearing"] + 270.0) % 360.0, "roll": 0.0, "kind": "model",
             "length_m": q["b"] - q["a"]} for q in sections(site)]


def ready(site: dict, addon: str | None = None) -> bool:
    """True when every section's prefab names a model file by its GUID and the
    file is there. Only Workbench makes them (docs/bixby-bridge.md)."""
    addon = addon or ADDON
    for prefab in site["prefabs"]:
        path = os.path.join(addon, prefab.split("}", 1)[1])
        if not os.path.exists(path):
            return False
        with open(path, encoding="utf-8") as f:
            m = re.search(r'Object "\{[0-9A-F]{16}\}([^"]+\.xob)"', f.read())
        if not m or not os.path.exists(os.path.join(addon, m.group(1))):
            return False
    return True


def active(cfg: dict | None, area) -> list[dict]:
    """The sites whose model this map uses: whole on the map, imported, and not
    turned off."""
    return [q for q in _on_map(cfg, area) if ready(q)]


def waiting(cfg: dict | None, area) -> list[str]:
    """The keys of the sites on this map that get the stock deck because their
    model has not been imported in Workbench yet."""
    return [q["key"] for q in _on_map(cfg, area) if not ready(q)]


def _on_map(cfg: dict | None, area) -> list[dict]:
    if not cfg:
        return []
    off = cfg.get("models")
    if off is False:
        return []
    off = off if isinstance(off, dict) else {}
    left, bottom, right, top = area.bounds
    out = []
    for site in SITES:
        if off.get(site["key"], True) is False or not _same_crs(area, site):
            continue
        p = axis(site, np.linspace(site["s0"], site["s1"], 9))
        if p.min(axis=0)[0] > left + 10 and p.min(axis=0)[1] > bottom + 10 \
                and p.max(axis=0)[0] < right - 10 and p.max(axis=0)[1] < top - 10:
            out.append(site)
    return out


def _same_crs(area, site) -> bool:
    crs = getattr(area, "crs", None)
    if crs is None:
        return False
    import pyproj
    return pyproj.CRS.from_user_input(crs).equals(pyproj.CRS.from_user_input(site["crs"]))


def match(cfg: dict | None, area, xy) -> dict | None:
    """The site whose bridge the line xy (map CRS) is, or None."""
    xy = np.asarray(xy, float)[:, :2]
    for site in active(cfg, area):
        a, b = axis(site, [site["s0"], site["s1"]])
        for p, q in ((xy[0], xy[-1]), (xy[-1], xy[0])):
            if np.hypot(*(p - a)) <= NEAR_M and np.hypot(*(q - b)) <= NEAR_M:
                return site
    return None


def fit_roads(roads, area, cfg: dict | None):
    """The road lines with each site's bridge way laid on the model's own line
    and the roads at its ends bent over to meet it (the map data draws Bixby's
    deck up to 8 m beside the real one). `roads` itself when nothing changes."""
    if roads is None or not len(roads) or "bridge" not in roads.columns or not active(cfg, area):
        return roads
    import shapely
    from shapely.geometry import LineString
    from .roadlayer import _is_bridge
    geoms, moves, done = list(roads.geometry), [], set()
    for i, g in enumerate(geoms):                     # Geofabrik: one line in a MultiLineString
        if g is not None and g.geom_type == "MultiLineString" and len(g.geoms) == 1:
            geoms[i] = g.geoms[0]
    for i, (g, tag) in enumerate(zip(geoms, roads["bridge"])):
        if g is None or g.geom_type != "LineString" or not _is_bridge(tag):
            continue
        xy = np.asarray(g.coords)[:, :2]
        site = match(cfg, area, xy)
        if site is None or site["key"] in done:
            continue
        done.add(site["key"])
        n = int((site["s1"] - site["s0"]) / 4) + 1
        line = axis(site, np.linspace(site["s0"], site["s1"], n))
        if np.hypot(*(xy[0] - line[0])) > np.hypot(*(xy[0] - line[-1])):
            line = line[::-1]
        geoms[i] = LineString(line)
        moves += [(xy[0], line[0] - xy[0]), (xy[-1], line[-1] - xy[-1])]
        done.add(i)
    if not moves:
        return roads

    def bend(c):
        c = np.array(c, float)
        for at, by in moves:
            t = np.clip(1 - np.hypot(*(c[:, :2] - at).T) / WARP_M, 0, 1)
            c[:, :2] = c[:, :2] + (t * t * (3 - 2 * t))[:, None] * by
        return c

    near = shapely.union_all([shapely.Point(at).buffer(WARP_M) for at, _by in moves])
    for i, g in enumerate(geoms):
        if i not in done and g is not None and not g.is_empty and g.intersects(near):
            geoms[i] = shapely.transform(shapely.segmentize(g, 5.0), bend)
    return roads.set_geometry(geoms, crs=roads.crs)
