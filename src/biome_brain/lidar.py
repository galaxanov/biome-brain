"""Canopy height from USGS 3DEP lidar point clouds.

USGS publishes every 3DEP lidar project as Entwine Point Tiles (EPT) in the
public `usgs-lidar-public` bucket on AWS: an octree of small LAZ files, each
level twice as dense as the one above. Reading the octree down to one depth
gives an even, thinned sample of the whole survey, and only the nodes that
touch the map are fetched. Depth 10 of the 2018 California FEMA surveys is
about 1.4 m point spacing (a few points per m2): enough for a 1 m canopy
height model.

`canopy_height` streams the nodes, keeps each cell's highest vegetation
return, and subtracts the bare-earth DEM. Nothing raw is kept on disk. The
point heights and the DEM can sit on different vertical datums (ellipsoid
vs NAVD88), so the offset between them is measured from the survey's own
ground returns and taken out first.

Needs `laspy[lazrs]` (`pip install -e '.[lidar]'`).
"""

from __future__ import annotations

import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

from . import downloads

EPT_ROOT = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public/"
GROUND = 2
# Not canopy: ground, low noise, building, water, bridge deck, high noise.
NOT_CANOPY = (2, 6, 7, 9, 17, 18)
CHM_STEP_M = 0.5          # canopy height stored in half metres (uint8)
CHM_NODATA = 255
GROUND_SAMPLES = 64       # ground returns kept per node to measure the datum offset
COVERAGE_BLOCK_M = 8.0    # land with no return of any kind in a block this size is unsurveyed


RETRIES = 6               # a long run meets the odd reset connection or throttle


LAZ_BYTES_PER_POINT = 6


def _get(url: str) -> bytes:
    import time
    import urllib.error
    req = urllib.request.Request(url, headers={"User-Agent": "biome-brain"})
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == RETRIES - 1:
                raise
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            if attempt == RETRIES - 1:
                raise
        time.sleep(min(60.0, 2.0 ** attempt))
    raise RuntimeError("unreachable")


def _get_json(url: str):
    return json.loads(_get(url))


def ept_nodes(project: str, bounds_3857, max_depth: int, *, fetch=_get_json):
    """The (key, points) of every node of an EPT `project` down to `max_depth`
    whose cube touches `bounds_3857` (x0, y0, x1, y1). Returns (nodes, info)
    with info the project's ept.json."""
    base = EPT_ROOT + project + "/"
    info = fetch(base + "ept.json")
    b = info["bounds"]
    size = b[3] - b[0]
    hier = dict(fetch(base + "ept-hierarchy/0-0-0-0.json"))
    out, todo = [], ["0-0-0-0"]
    while todo:
        key = todo.pop()
        d, x, y, z = map(int, key.split("-"))
        c = size / 2 ** d
        x0, y0 = b[0] + x * c, b[1] + y * c
        if (x0 > bounds_3857[2] or x0 + c < bounds_3857[0]
                or y0 > bounds_3857[3] or y0 + c < bounds_3857[1]):
            continue
        n = hier.get(key)
        if n == -1:                       # its subtree lives in another file
            hier.update(fetch(base + f"ept-hierarchy/{key}.json"))
            n = hier.get(key)
        if not n or n < 0:
            continue
        out.append((key, int(n)))
        if d >= max_depth:
            continue
        for dx in (0, 1):
            for dy in (0, 1):
                for dz in (0, 1):
                    ck = f"{d + 1}-{2 * x + dx}-{2 * y + dy}-{2 * z + dz}"
                    if ck in hier:
                        todo.append(ck)
    return out, info


def _read_node(project: str, key: str, to_grid, e0: float, n1: float,
               cols: int, rows: int, seed: int, fetch=_get, cell_m: float = 1.0):
    """One node's points on the map grid: (cell, max z) of the canopy returns,
    a sample of ground returns (cell, z) for the datum offset, and the
    COVERAGE_BLOCK_M blocks that hold any return at all."""
    import io
    import laspy
    las = laspy.read(io.BytesIO(fetch(EPT_ROOT + f"{project}/ept-data/{key}.laz")))
    cls = np.asarray(las.classification)
    x, y = to_grid(np.asarray(las.x), np.asarray(las.y))
    z = np.asarray(las.z, dtype=np.float64)
    c = np.floor((x - e0) / cell_m).astype(np.int64)
    r = np.floor((n1 - y) / cell_m).astype(np.int64)
    inside = (c >= 0) & (c < cols) & (r >= 0) & (r < rows)
    cell = r * cols + c
    k = max(1, int(round(COVERAGE_BLOCK_M / cell_m)))
    bcols = -(-cols // k)
    blocks = np.unique((r[inside] // k) * bcols + c[inside] // k)
    veg = inside & ~np.isin(cls, NOT_CANOPY)
    vc, vz = cell[veg], z[veg]
    if len(vc):
        order = np.argsort(vz)
        vc, vz = vc[order][::-1], vz[order][::-1]           # highest first
        vc, first = np.unique(vc, return_index=True)
        vz = vz[first]
    gnd = np.flatnonzero(inside & (cls == GROUND))
    if len(gnd) > GROUND_SAMPLES:
        gnd = np.random.default_rng(seed).choice(gnd, GROUND_SAMPLES, replace=False)
    return vc, vz, cell[gnd], z[gnd], blocks


def canopy_height(dem: np.ndarray, area, projects, *, max_depth: int = 10,
                  workers: int = 16, dem_nodata=None, fetch_node=_get,
                  fetch_json=_get_json, progress=print) -> tuple[np.ndarray, dict]:
    """Canopy height (m above the DEM) on `area`'s grid from the EPT
    `projects`, as uint8 half metres (CHM_STEP_M) with CHM_NODATA where the
    DEM has no land. `dem` is the bare-earth DEM on the same grid. Returns
    (chm, report)."""
    from pyproj import Transformer
    e0, s0, e1, n1 = area.bounds
    rows, cols = area.rows, area.cols
    to_3857 = Transformer.from_crs(area.crs, 3857, always_xy=True)
    to_grid = Transformer.from_crs(3857, area.crs, always_xy=True).transform
    xs, ys = to_3857.transform([e0, e1, e0, e1], [s0, s0, n1, n1])
    q = (min(xs), min(ys), max(xs), max(ys))

    top = np.full(rows * cols, np.nan, np.float32)
    kb = max(1, int(round(COVERAGE_BLOCK_M / float(area.cell_m))))
    seen = np.zeros((-(-rows // kb)) * (-(-cols // kb)), bool)   # blocks with any return
    g_cell, g_z = [], []
    report = {"projects": {}, "points_nodes": 0}
    jobs = []
    for p in projects:
        nodes, _info = ept_nodes(p, q, max_depth, fetch=fetch_json)
        report["projects"][p] = {"nodes": len(nodes), "points": sum(n for _, n in nodes)}
        jobs += [(p, k) for k, _ in nodes]
    progress(f"  lidar  : {len(jobs)} nodes, "
             f"{sum(v['points'] for v in report['projects'].values()) / 1e6:.0f}M points")
    if fetch_node is _get:
        downloads.ask(f"lidar points of {', '.join(report['projects'])}", EPT_ROOT, None,
                      sum(v["points"] for v in report["projects"].values()) * LAZ_BYTES_PER_POINT,
                      about=True)
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_read_node, p, k, to_grid, e0, n1, cols, rows, i, fetch_node,
                            float(area.cell_m))
                for i, (p, k) in enumerate(jobs)]
        for f in as_completed(futs):
            vc, vz, gc, gz, bl = f.result()
            seen[bl] = True
            if len(vc):
                cur = top[vc]
                top[vc] = np.where(np.isnan(cur) | (vz > cur), vz, cur)
            g_cell.append(gc)
            g_z.append(gz)
            done += 1
            if done % 2000 == 0 or done == len(jobs):
                progress(f"    {done}/{len(jobs)} nodes")

    demf = dem.reshape(-1)
    land = np.isfinite(demf) if dem_nodata is None else (demf != dem_nodata) & np.isfinite(demf)
    gc = np.concatenate(g_cell) if g_cell else np.zeros(0, np.int64)
    gz = np.concatenate(g_z) if g_z else np.zeros(0)
    ok = land[gc]
    offset = float(np.median(gz[ok] - demf[gc[ok]])) if ok.any() else 0.0
    report["datum_offset_m"] = round(offset, 2)
    report["ground_samples"] = int(ok.sum())

    h = top - offset - demf
    h = np.where(np.isnan(h), 0.0, np.clip(h, 0.0, None))
    q8 = np.clip(np.round(h / CHM_STEP_M), 0, CHM_NODATA - 1).astype(np.uint8)
    q8[~land] = CHM_NODATA
    chm = q8.reshape(rows, cols)
    # land no survey covered (no return of any kind in its block) is unknown,
    # not open ground: canopy_cover then leaves it out instead of reading 0 %
    bcols = -(-cols // kb)
    unseen = ~np.repeat(np.repeat(seen.reshape(-1, bcols), kb, 0), kb, 1)[:rows, :cols]
    report["unsurveyed_land_cells"] = int((unseen & land.reshape(rows, cols)).sum())
    # a crown cell the thinned cloud missed: fill one-cell pits from their neighbours
    from scipy import ndimage
    closed = ndimage.grey_closing(np.where(chm == CHM_NODATA, 0, chm), size=3)
    chm = np.where((chm == 0) & (closed > 0), closed, chm).astype(np.uint8)
    chm[~land.reshape(rows, cols) | unseen] = CHM_NODATA
    canopy = (chm != CHM_NODATA) & (chm >= int(2 / CHM_STEP_M))
    report["canopy_2m_pct_of_land"] = round(100.0 * canopy.sum() / max(1, land.sum()), 1)
    return chm, report


def chm_metres(chm: np.ndarray) -> np.ndarray:
    """uint8 half-metre canopy height to float metres (NaN off land)."""
    out = chm.astype(np.float32) * CHM_STEP_M
    out[chm == CHM_NODATA] = np.nan
    return out
