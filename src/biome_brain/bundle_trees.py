"""Place a built bundle's lone trees, without re-running the pipeline (no CALVEG
or DEM sources needed).

With a lidar canopy-height raster (the profile's sources.canopy, recorded in
handoff/forest_inputs.json) the trees stand on the crown tops it shows outside
the forest areas: lidar_tree_tops and place_lidar_trees, run by
enfusion.write_bundle_vegetation_outlines so the forests and the lone trees
share one tree total. They read the bundle only (the final forest areas,
roads.layer, rivers.layer, the handoff masks, heightmap.tif).

Without one (refresh_bundle_trees) they come from satellite imagery: the
bundle's manifest.json (grid), heightmap.asc (ground and sea),
satellite_map.png (true colour) and handoff/biome_forests.geojson (forest
outlines), plus a NAIP NDVI grid: a GeoTIFF you pass, or fetched (and cached)
from Planetary Computer. Crowns come from features.find_tree_crowns.

objects/trees.csv becomes the OpenStreetMap trees (kept once in
objects/trees_osm.csv, so re-running never stacks found trees) plus one tree
per crown outside the outlines the forest generator fills with trees.
"""

from __future__ import annotations

import json
import os
import shutil

import numpy as np

from .area import TerrainArea
from .features import (DEFAULT_TREE_PREFAB, TREE_MIN_GAP_M, cap_lone_trees,
                       crown_instances, drop_near, find_tree_crowns)
from .objectrows import read_object_csv
from .objects import write_object_csv

from .enfusion import TREE_FOREST_TYPES

# Lone trees from a lidar canopy: one tree per crown top. A top is the highest
# point of the canopy, smoothed by LONE_SMOOTH_M, within LONE_TREE_GAP_M (on
# 219 single round crowns in the Big Sur valley, about 9 m wide, this found
# exactly one top on 98%; a 6 m gap lost real neighbours). It must be a crown:
LONE_MIN_HEIGHT_M = 5.0        # this tall at the top
LONE_TREE_GAP_M = 4.0
LONE_SMOOTH_M = 1.5
LONE_MIN_CROWN_M2 = 6.0        # this much of it within the gap, as the imagery finder asks
# The lidar keeps every return that is not ground, building or water, so a
# power line, a pole, a cliff edge, a dead snag and head-high brush are
# "canopy" too.
LONE_BODY_M = (2.5, 3.0)       # a crown is 3 m wide at 2.5 m up; a wire is not
# A bump in tall brush is not a tree: a top whose smoothed height is under
# LONE_FULL_CROWN_M must stand LONE_STANDS_OUT_M above the mean canopy of the
# LONE_AROUND_M square around it (a small oak in knee-high scrub does, by 4 m;
# the high spots of 4 m chaparral do not).
LONE_FULL_CROWN_M = 5.0
LONE_STANDS_OUT_M = 3.0
LONE_AROUND_M = 17.0
LONE_MAX_SLOPE_DEG = 55.0      # steeper is rock face
LONE_SHORE_M = 20.0            # the surf zone and the bluff edge
# With imagery: green now, within LONE_NDVI_REACH_M (a crown leans a few metres
# in an air photo). River gravel, burnt and dead stands and trees the river
# has taken since the lidar flight are not.
LONE_NDVI_MIN = 0.15
LONE_NDVI_REACH_M = 4.0
# The rock-face and bare-ground tests are for small, low tops. A big crown
# (LONE_SURE_HEIGHT_M at the top, LONE_SURE_CROWN_M2 of crown around it) is a
# tree: on bare ground it stays (in the Big Sur valley these were buckeyes and
# oaks, leafless grey in the summer air photo and green on the satellite map),
# and on steep ground it stays where the imagery shows green (a tree on a
# creek bank, not a rock face; village window: 122 of them, 10 to 34 m tall).
LONE_SURE_HEIGHT_M = 10.0
LONE_SURE_CROWN_M2 = 30.0
LONE_BUILDING_M = 2.5          # not against a wall
# Under a count limit every square of LONE_SPREAD_M takes its turn, so no district
# is emptied, and in each square trees out in the open go before those within
# LONE_FOREST_EDGE_M of a forest area (the forest reads as forest without
# them; the open hillside does not), the tallest, broadest crowns first.
LONE_SPREAD_M = 250.0
LONE_FOREST_EDGE_M = 16.0
LONE_TREE_HEIGHT_M = 9.0       # a crown top this high is scale 1 (the range stays 0.7..1.4)
LONE_BUSH_GAP_M = 2.5          # scrub bushes this close to a tree go (features.export_scrub)
STRIP_ROWS = 1024
# why a spot can hold no tree (tree_ground); STEEP is steep ground the imagery
# shows green, where only a big crown is taken for a tree
SEA, CLIFF, BARE, STEEP = 1, 2, 3, 4
LUSH = 5      # a lush canyon floor: canyon.csv plants it (lushcanyon.py)


def bundle_area(manifest: dict) -> TerrainArea:
    import rasterio.crs
    from rasterio.transform import from_origin
    g = manifest["grid"]
    left, bottom, right, top = g["bounds"]
    cell = float(g["cell_m"])
    return TerrainArea(crs=rasterio.crs.CRS.from_user_input(manifest["crs"]),
                       transform=from_origin(left, top, cell, cell),
                       cell_m=cell, rows=int(g["rows"]), cols=int(g["cols"]))


def read_asc(path: str) -> np.ndarray:
    """Esri ASCII grid -> float32 array, north row first, NODATA -> NaN."""
    head = {}
    with open(path) as f:
        for _ in range(6):
            k, v = f.readline().split()
            head[k.lower()] = float(v)
        a = np.loadtxt(f, dtype="float32")
    nd = head.get("nodata_value")
    if nd is not None:
        a[a == nd] = np.nan
    return a


def _ndvi_from_file(path: str, area: TerrainArea) -> np.ndarray:
    import rasterio
    from rasterio.warp import Resampling, reproject
    out = np.full(area.shape, np.nan, "float32")
    with rasterio.open(path) as src:
        reproject(source=rasterio.band(src, 1), destination=out,
                  src_transform=src.transform, src_crs=src.crs,
                  dst_transform=area.transform, dst_crs=area.crs,
                  resampling=Resampling.bilinear, src_nodata=src.nodata,
                  dst_nodata=np.nan)
    out[out <= -1.5] = np.nan              # -9 sentinel of the NDVI cache
    return out


def _tree_outlines(bundle: str, area: TerrainArea) -> np.ndarray | None:
    """Raster of the outlines the forest generator fills with trees."""
    path = os.path.join(bundle, "handoff", "biome_forests.geojson")
    if not os.path.exists(path):
        return None
    import geopandas as gpd
    import rasterio.features
    gdf = gpd.read_file(path)
    if gdf.empty or "forest_type" not in gdf:
        return None
    gdf = gdf[gdf["forest_type"].isin(TREE_FOREST_TYPES)]
    if gdf.empty:
        return None
    if gdf.crs is None:
        gdf = gdf.set_crs(4326)
    gdf = gdf.to_crs(area.crs)
    return rasterio.features.rasterize(((g, 1) for g in gdf.geometry if g is not None),
                                       out_shape=area.shape, transform=area.transform,
                                       dtype="uint8").astype(bool)


def _road_mask(bundle: str, area: TerrainArea) -> np.ndarray | None:
    """Cells no tree may stand on: the painted road bed
    (handoff/surface_road_bed.png) grown by one cell, as features.py's
    detect_canopy_trees does, plus every road and trail of roads.layer at its
    highway width (roadlayer.road_corridors), in case the paint is missing; in
    a town bundle, whose paved streets have no painted bed, at the width the
    game draws plus a metre."""
    from scipy import ndimage
    mask = None
    bed_png = os.path.join(bundle, "handoff", "surface_road_bed.png")
    bed = _png_mask(bed_png, area.shape)      # a big map's mask is past Pillow's size guard
    if bed is not None and bed.any():
        mask = ndimage.binary_dilation(bed > 0)
    layer = os.path.join(bundle, "roads.layer")
    if os.path.exists(layer):
        import rasterio.features
        from rasterio.transform import from_origin
        from .roadlayer import road_corridors
        roads = road_corridors(layer, margin_m=0.0)
        if os.path.exists(os.path.join(bundle, "handoff", "town_mask.png")):
            from .roadtrees import drawn_corridors
            roads = drawn_corridors(layer, margin_m=1.0)
        if roads is not None and not roads.is_empty:
            # roads.layer is in local metres: SW corner = 0,0, Z north
            local = from_origin(0.0, area.rows * area.cell_m, area.cell_m, area.cell_m)
            r = rasterio.features.rasterize([(roads, 1)], out_shape=area.shape,
                                            transform=local, dtype="uint8",
                                            all_touched=True).astype(bool)
            mask = r if mask is None else mask | r
    return mask


def step_area(bundle: str, crs, bounds) -> TerrainArea:
    """The terrain grid of a bundle for the forest and tree step: that of its
    heightmap.tif (the masks in handoff/ share it), else 2 m cells over
    `bounds`. The step runs before manifest.json exists, so it cannot ask it."""
    import rasterio
    from rasterio.transform import from_origin
    tif = os.path.join(bundle, "heightmap.tif")
    if os.path.exists(tif):
        with rasterio.open(tif) as ds:
            return TerrainArea(crs=crs, transform=ds.transform, cell_m=abs(ds.transform.a),
                               rows=ds.height, cols=ds.width)
    left, bottom, right, top = bounds
    cell = 2.0
    rows, cols = int(np.ceil((top - bottom) / cell - 1e-6)), int(np.ceil((right - left) / cell - 1e-6))
    return TerrainArea(crs=crs, transform=from_origin(left, bottom + rows * cell, cell, cell),
                       cell_m=cell, rows=rows, cols=cols)


def _sea_level(bundle: str, sea_level_m: float | None) -> float:
    if sea_level_m is not None:
        return float(sea_level_m)
    try:
        with open(os.path.join(bundle, "manifest.json")) as f:
            return float(json.load(f).get("sea_level_m", 0.0))
    except (OSError, ValueError, TypeError):
        return 0.0


def _png_mask(path: str, shape) -> np.ndarray | None:
    """A handoff PNG as uint8 on the terrain grid, or None (missing, other size)."""
    if not os.path.exists(path):
        return None
    from . import rio
    with rio.open_png(path) as im:
        a = np.asarray(im.convert("L"))
    return a if a.shape == tuple(shape) else None


def tree_ground(bundle: str, area: TerrainArea, sea_level_m: float | None = None) -> np.ndarray:
    """Where no tree can stand, on the terrain grid (uint8, 0 = fine): SEA (the
    sea and LONE_SHORE_M beside it), CLIFF (over LONE_MAX_SLOPE_DEG), BARE
    (the build's NDVI, handoff/ndvi.png, under LONE_NDVI_MIN all around) and
    STEEP (as steep as CLIFF, but green in the NDVI: only a big crown stands
    there, see LONE_SURE_HEIGHT_M). Heights come from heightmap.tif, read in
    strips; a bundle without one, or without NDVI, simply has no such ground."""
    import rasterio
    from rasterio.windows import Window
    from scipy import ndimage
    from .enfusion import NDVI_PNG
    out = np.zeros(area.shape, "uint8")
    tif = os.path.join(bundle, "heightmap.tif")
    if os.path.exists(tif):
        sea_level = _sea_level(bundle, sea_level_m)
        cell = area.cell_m
        reach = max(1, int(round(LONE_SHORE_M / cell)))
        halo = reach + 2
        steep = np.tan(np.radians(LONE_MAX_SLOPE_DEG))
        with rasterio.open(tif) as ds:
            if (ds.height, ds.width) == area.shape:
                for r0 in range(0, ds.height, STRIP_ROWS):
                    a0, a1 = max(0, r0 - halo), min(ds.height, r0 + STRIP_ROWS + halo)
                    g = ds.read(1, window=Window(0, a0, ds.width, a1 - a0)).astype("float32")
                    sea = ~np.isfinite(g) | (g <= sea_level + 0.5)
                    if ds.nodata is not None:
                        sea |= g == ds.nodata
                    g[sea] = sea_level
                    gy, gx = np.gradient(g, cell)
                    code = np.where(ndimage.maximum_filter(np.hypot(gx, gy), size=3) > steep,
                                    CLIFF, 0).astype("uint8")
                    code[ndimage.maximum_filter(sea.view("uint8"), size=2 * reach + 1) > 0] = SEA
                    n = min(STRIP_ROWS, ds.height - r0)
                    out[r0:r0 + n] = code[r0 - a0:r0 - a0 + n]
    ndvi = _png_mask(os.path.join(bundle, "handoff", NDVI_PNG), area.shape)
    if ndvi is not None:
        low = 1 + int(np.ceil((LONE_NDVI_MIN + 1) * 127 - 1e-9))     # the first green value
        reach = max(1, int(round(LONE_NDVI_REACH_M / area.cell_m)))
        green = ndimage.maximum_filter(ndvi, size=2 * reach + 1) >= low
        out[(ndvi > 0) & ~green & (out == 0)] = BARE
        out[(ndvi > 0) & green & (out == CLIFF)] = STEEP
    return out


def grove_ground(ground: np.ndarray, area: TerrainArea, shape, cell_m: float) -> np.ndarray:
    """Where a grove may stand, on the forest merge grid (`shape`, cell_m cells
    from the map's SW corner, row 0 north): everywhere `ground` (tree_ground,
    on the terrain grid of `area`) has no objection. Tall "canopy" on a rock
    face, in the surf or on bare ground is not a wood."""
    return on_merge_grid(ground == 0, area, shape, cell_m)


def on_merge_grid(mask: np.ndarray, area: TerrainArea, shape, cell_m: float) -> np.ndarray:
    """A grid of the terrain (`area`) on the forest merge grid (`shape`,
    cell_m cells from the map's SW corner, row 0 north), nearest cell."""
    ok = mask
    if ok.shape == tuple(shape) and abs(area.cell_m - cell_m) < 1e-6:
        return ok
    rows, cols = shape
    # merge rows count down from bottom + rows * cell_m, the terrain's from its top
    z = (rows - np.arange(rows) - 0.5) * cell_m
    r = np.clip(((area.rows * area.cell_m - z) / area.cell_m).astype(int), 0, area.rows - 1)
    c = np.clip(((np.arange(cols) + 0.5) * cell_m / area.cell_m).astype(int), 0, area.cols - 1)
    return ok[r[:, None], c[None, :]]


def lidar_tree_tops(chm_path: str, bounds, *, strip_rows: int = STRIP_ROWS,
                    crowns: bool = False):
    """Crown tops of a lidar canopy-height raster (lidar.canopy_height: uint8
    half metres, 255 = unsurveyed, in the CRS of `bounds`) inside `bounds`, as
    (x, z, score, height): local metres from the SW corner, the smoothed canopy
    height at the top (tall and broad scores high; a pole about 0.7) and the
    crown's top height in metres. See the LONE_* numbers above for what counts
    as a top. Read in strips with a margin, never whole. With `crowns` a fifth
    array is returned: the m2 of crown (LONE_MIN_HEIGHT_M or taller) in the
    square of the gap around each top.

    No two tops are within LONE_TREE_GAP_M: a top is the one cell with the
    highest key in a disc of that radius, and the key (the smoothed height in
    1/64 m, then a number unique within any disc and fixed by the cell's place
    in the raster) has no ties, on a flat-topped stand either. So strips, and a
    window of a bigger map, find the same tops."""
    import rasterio
    from rasterio.windows import Window
    from scipy import ndimage
    from .lidar import CHM_NODATA, CHM_STEP_M
    left, bottom, right, top = bounds
    xs, zs, scores, heights, sizes = [], [], [], [], []
    with rasterio.open(chm_path) as ds:
        t = ds.transform
        res = abs(t.a)
        col0, col1 = int(np.floor((left - t.c) / res + 1e-6)), int(np.ceil((right - t.c) / res - 1e-6))
        row0, row1 = int(np.floor((t.f - top) / res + 1e-6)), int(np.ceil((t.f - bottom) / res - 1e-6))
        rad = max(1, int(round(LONE_TREE_GAP_M / res)))
        side = 2 * rad + 1
        yy, xx = np.ogrid[-rad:rad + 1, -rad:rad + 1]
        disc = yy * yy + xx * xx <= rad * rad
        bits = int(np.ceil(np.log2(side)))
        m = 1 << bits                                  # the tie-break repeats every m cells
        tie = np.random.default_rng(0).permutation(m * m).astype("int32")
        halo = int(np.ceil(16.0 / res))                # the smoothing and the disc, twice over
        tall_min = int(np.ceil(LONE_MIN_HEIGHT_M / CHM_STEP_M))
        body_min = int(np.ceil(LONE_BODY_M[0] / CHM_STEP_M))
        body = np.ones((max(1, int(round(LONE_BODY_M[1] / res))),) * 2, bool)
        around = max(1, int(round(LONE_AROUND_M / res))) | 1
        for r0 in range(row0, row1, strip_rows):
            a0, a1 = r0 - halo, min(r0 + strip_rows, row1) + halo
            a = ds.read(1, window=Window(col0 - halo, a0, col1 - col0 + 2 * halo, a1 - a0),
                        boundless=True, fill_value=CHM_NODATA)
            seen = a != CHM_NODATA
            h = np.where(seen, a, 0).astype("float32") * CHM_STEP_M
            hs = ndimage.gaussian_filter(h, LONE_SMOOTH_M / res)
            key = (np.rint(hs * 64).astype("int32") << (2 * bits)) | tie[
                (np.arange(a0, a1) % m)[:, None] * m + (np.arange(col0 - halo, col1 + halo) % m)[None, :]]
            tall = seen & (a >= tall_min)
            peak = (key == ndimage.maximum_filter(key, footprint=disc)) & seen \
                & ndimage.maximum_filter(tall, size=3)
            peak[:halo] = peak[-halo:] = False
            peak[:, :halo] = peak[:, -halo:] = False
            r, c = np.nonzero(peak)
            if not len(r):
                continue
            crown_m2 = ndimage.uniform_filter(tall.astype("float32"), side)[r, c] * (side * res) ** 2
            wide = ndimage.maximum_filter(
                ndimage.binary_opening(seen & (a >= body_min), body), size=3)[r, c]
            top_m = ndimage.maximum_filter(h, size=5)[r, c]
            stands_out = top_m - ndimage.uniform_filter(h, around)[r, c] >= LONE_STANDS_OUT_M
            ok = (crown_m2 >= LONE_MIN_CROWN_M2 - 1e-3) & wide \
                & ((hs[r, c] >= LONE_FULL_CROWN_M) | stands_out)
            r, c = r[ok], c[ok]
            xs.append(t.c + (col0 - halo + c + 0.5) * res - left)
            zs.append(t.f - (a0 + r + 0.5) * res - bottom)
            scores.append(hs[r, c])
            heights.append(top_m[ok])
            sizes.append(crown_m2[ok])
    kinds = ("float64", "float64", "float32", "float32", "float32")[:5 if crowns else 4]
    if not xs:
        return tuple(np.zeros(0, d) for d in kinds)
    x, z = np.concatenate(xs), np.concatenate(zs)
    inside = (x >= 0) & (x < right - left) & (z >= 0) & (z < top - bottom)
    out = (x[inside], z[inside], np.concatenate(scores)[inside], np.concatenate(heights)[inside])
    return out + (np.concatenate(sizes)[inside],) if crowns else out


def _sample_heights(tif: str, frow, fcol) -> np.ndarray:
    """The ground of heightmap.tif at the given places: `frow` and `fcol` count
    cells from the centre of the top-left one and need not be whole (a lidar
    tree stands on a 1 m cell, half a metre off the centre of its 2 m terrain
    cell, which is up to 0.9 m of height on a slope). Bilinear between the
    four cells around, read in strips; cells without a height are left out.
    Zeros without the file."""
    out = np.zeros(len(frow), "float32")
    if not os.path.exists(tif) or not len(frow):
        return out
    import rasterio
    from rasterio.windows import Window
    with rasterio.open(tif) as ds:
        fr = np.clip(np.asarray(frow, "float64"), 0, ds.height - 1)
        fc = np.clip(np.asarray(fcol, "float64"), 0, ds.width - 1)
        r0 = np.minimum(np.floor(fr).astype(int), max(ds.height - 2, 0))
        c0 = np.minimum(np.floor(fc).astype(int), max(ds.width - 2, 0))
        r1, c1 = np.minimum(r0 + 1, ds.height - 1), np.minimum(c0 + 1, ds.width - 1)
        tr, tc = fr - r0, fc - c0
        for s0 in range(0, ds.height, STRIP_ROWS):
            sel = (r0 >= s0) & (r0 < s0 + STRIP_ROWS)
            if not sel.any():
                continue
            a = ds.read(1, window=Window(0, s0, ds.width, min(STRIP_ROWS + 1, ds.height - s0)))
            a = a.astype("float32")
            if ds.nodata is not None:
                a[a == ds.nodata] = np.nan
            total = np.zeros(int(sel.sum()), "float64")
            weight = np.zeros(int(sel.sum()), "float64")
            for rr, cc, w in ((r0, c0, (1 - tr) * (1 - tc)), (r0, c1, (1 - tr) * tc),
                              (r1, c0, tr * (1 - tc)), (r1, c1, tr * tc)):
                v = a[rr[sel] - s0, cc[sel]]
                known = np.isfinite(v)
                total += np.where(known, v, 0.0) * w[sel]
                weight += known * w[sel]
            out[sel] = np.where(weight > 1e-9, total / np.maximum(weight, 1e-9), 0.0)
    return out


def _water_shapes(bundle: str, area: TerrainArea) -> list:
    """River water, the channels of rivers.layer and the lakes of
    objects/water.geojson, in local metres."""
    from shapely import affinity
    from .roadlayer import river_channels, river_water
    layer = os.path.join(bundle, "rivers.layer")
    shapes = [g for g in (river_water(layer), river_channels(layer, margin_m=0.0))
              if g is not None and not g.is_empty]
    lakes = os.path.join(bundle, "objects", "water.geojson")
    if os.path.exists(lakes):
        import geopandas as gpd
        gdf = gpd.read_file(lakes)
        if len(gdf):
            left, bottom, _r, _t = area.bounds
            gdf = (gdf.set_crs(4326) if gdf.crs is None else gdf).to_crs(area.crs)
            shapes += [affinity.translate(g, xoff=-left, yoff=-bottom)
                       for g in gdf.geometry if g is not None and not g.is_empty]
    return shapes


def _water_grid(bundle: str, area: TerrainArea, grid) -> np.ndarray:
    """Cells of river and lake water and of the painted river bed."""
    from .forestmerge import _burn
    water = _burn([(g, 1) for g in _water_shapes(bundle, area)], grid, all_touched=True) > 0
    bed = _png_mask(os.path.join(bundle, "handoff", "surface_riverbed.png"), area.shape)
    if bed is not None:
        water |= bed > 0
    return water


def _building_mask(bundle: str, area: TerrainArea, grid, notes: list) -> np.ndarray | None:
    """Cells on or against a building: handoff/buildings_mask.png (the build's
    footprints) grown one cell, and objects/buildings.geojson (the object
    export's) grown LONE_BUILDING_M."""
    from scipy import ndimage
    from .enfusion import BUILDINGS_PNG
    from .forestmerge import _burn
    mask = _png_mask(os.path.join(bundle, "handoff", BUILDINGS_PNG), area.shape)
    if mask is not None:
        mask = ndimage.binary_dilation(mask > 0)
    path = os.path.join(bundle, "objects", "buildings.geojson")
    if os.path.exists(path):
        import geopandas as gpd
        from shapely import affinity
        gdf = gpd.read_file(path)
        if len(gdf):
            left, bottom, _r, _t = area.bounds
            gdf = (gdf.set_crs(4326) if gdf.crs is None else gdf).to_crs(area.crs)
            near = _burn([(affinity.translate(g, xoff=-left, yoff=-bottom).buffer(LONE_BUILDING_M), 1)
                          for g in gdf.geometry if g is not None and not g.is_empty],
                         grid, all_touched=True) > 0
            mask = near if mask is None else mask | near
    elif mask is None:
        notes.append("no building footprints recorded for this bundle (no "
                     "handoff/buildings_mask.png, no objects/buildings.geojson): "
                     "trees are not kept off buildings, if it has any")
    return mask


def place_lidar_trees(bundle: str, area: TerrainArea, blocks: list, chm_path: str,
                      max_count: int | None = None, *, sea_level_m: float | None = None,
                      ground: np.ndarray | None = None, town: np.ndarray | None = None,
                      town_cfg: dict | None = None) -> dict:
    """Write objects/trees.csv: the mapped trees of objects/trees_osm.csv plus
    one tree per lidar crown top (lidar_tree_tops), at most max_count in all
    (None: no limit, every crown that fits).

    `blocks` are the final forest areas (enfusion.forest_blocks): no tree goes
    inside a tree area, so the lone trees and the forest generators never
    plant the same ground. Nor on a road (the painted road bed and the
    corridors of roads.layer), in river or lake water or a creek bed, in the
    sea or on its edge, on a rock face, on ground the imagery shows bare (a
    big crown stays on bare or green steep ground, see LONE_SURE_HEIGHT_M), on
    or against a building, or within LONE_TREE_GAP_M of a mapped tree. `ground`
    is tree_ground when the caller has it already. The mapped trees
    themselves are written as they are, wherever they stand (the count of
    those inside a forest area is reported). Under a limit see LONE_SPREAD_M.
    Scrub bushes inside a tree area or within LONE_BUSH_GAP_M
    of a tree are taken out of objects/scrub.csv (from objects/scrub_all.csv,
    every bush the export placed, so a re-run starts from the same bushes).

    `town` and `town_cfg` (profile output.town_green, towngreen.town_settings;
    the town mask on the terrain grid): a crown in town needs only
    towngreen.TOWN_TRUNK_CLEAR_M off a building outline, and with trees: all
    every one stands, outside max_count (reported as `town_trees`); tall
    canopy far from any crown top gets more (towngreen.canopy_fill), each
    tree a stock model of its species (towngreen.species_for, tree_models),
    and the town's garden shrubs and hedges join scrub.csv
    (towngreen.garden_bushes). Returns the counts."""
    from rasterio.transform import from_origin
    from scipy import ndimage
    from scipy.spatial import cKDTree
    from .enfusion import NDVI_PNG
    from .forestmerge import _burn

    cell = area.cell_m
    height_m = area.rows * cell
    grid = (area.shape, from_origin(0.0, height_m, cell, cell))       # local metres
    hoff, obj = os.path.join(bundle, "handoff"), os.path.join(bundle, "objects")
    notes: list = []

    def cells(px, pz):
        return (np.clip(((height_m - pz) / cell).astype(int), 0, area.rows - 1),
                np.clip((px / cell).astype(int), 0, area.cols - 1))

    x, z, score, height, crown = lidar_tree_tops(chm_path, area.bounds, crowns=True)
    sure = (height >= LONE_SURE_HEIGHT_M) & (crown >= LONE_SURE_CROWN_M2)
    row, col = cells(x, z)
    tops_xz = np.c_[x, z]                  # where the lidar has them
    # in town a trunk stands at the edge of the drawn road, not off its painted
    # bed, and one under a crown over the road moves there (roadtrees.py)
    streets = moved = on_street = None
    if town_cfg is not None and town is not None and town.shape == area.shape:
        from .roadtrees import to_road_edge, town_roads
        streets = town_roads(bundle)
        by_street = town[row, col]
        x, z, moved, on_street = to_road_edge(streets, x, z, by_street)
        row, col = cells(x, z)
    keep = np.ones(len(x), bool)
    dropped: dict = {}

    def drop(why: str, hit) -> None:
        dropped[why] = int((hit & keep).sum())
        keep[hit] = False

    # every bush the scrub export placed, kept once so a re-run takes the same
    scrub_csv, all_csv = os.path.join(obj, "scrub.csv"), os.path.join(obj, "scrub_all.csv")
    if not os.path.exists(all_csv) and os.path.exists(scrub_csv):
        shutil.copyfile(scrub_csv, all_csv)
    bushes = read_object_csv(all_csv, "scrub")
    bush_xz = bushes.xz

    forest = _burn([(b["local"], 1) for b in blocks if b["type"] != "scrub"], grid,
                   all_touched=True) > 0
    drop("in a forest area", forest[row, col])
    reach = max(1, int(round(LONE_FOREST_EDGE_M / cell)))
    at_edge = ndimage.maximum_filter(forest.view("uint8"), size=2 * reach + 1)[row, col] > 0
    bush_gone = forest[cells(bush_xz[:, 0], bush_xz[:, 1])]
    mapped = _read_rows(os.path.join(obj, "trees_osm.csv"))
    mapped_xz = np.array([[t["x"], t["z"]] for t in mapped], "float64").reshape(-1, 2)
    mapped_in_forest = int(forest[cells(mapped_xz[:, 0], mapped_xz[:, 1])].sum())
    del forest
    roads = _road_mask(bundle, area)
    if roads is not None:
        hit = roads[row, col]
        if streets is not None:
            hit = np.where(by_street, on_street, hit)
        drop("on a road", hit)
    del roads
    water = _water_grid(bundle, area, grid)
    drop("in water", water[row, col])
    del water
    if ground is None:
        ground = tree_ground(bundle, area, sea_level_m)
    ground_full = ground
    ground = ground[row, col]
    drop("in the sea or on its edge", ground == SEA)
    drop("in a lush canyon (canyon.csv plants it)", ground == LUSH)
    drop("on a rock face", (ground == CLIFF) | ((ground == STEEP) & ~sure))
    drop("on bare ground", (ground == BARE) & ~sure)
    big_kept = keep & sure & ((ground == STEEP) | (ground == BARE))
    if not os.path.exists(os.path.join(hoff, NDVI_PNG)):
        notes.append("no NDVI in this bundle (handoff/ndvi.png): dead or burnt stands "
                     "and bare ground under tall lidar returns are not told from trees")
    in_town = np.zeros(len(x), bool)
    houses: list = []
    keep_out = {"models": [], "lines": [], "hedges": np.zeros((0, 2))}
    if town_cfg is not None and town is not None and town.shape == area.shape:
        from . import towngreen
        from .objects import read_town_keepout
        in_town = town[row, col]
        houses = towngreen.building_outlines_local(bundle, area)
        # the placed models (a model may reach past its outline), garden walls,
        # fences and hedges of the object export (objects/town_keepout.json)
        keep_out = read_town_keepout(obj)
        houses = houses + keep_out["models"]
    built = _building_mask(bundle, area, grid, notes)
    if built is not None:
        hit = built[row, col]
        if houses:
            hit &= ~in_town               # the town's trees: by the outlines, below
        drop("on or against a building", hit)
    del built
    house_m = np.full(len(x), np.inf)
    if houses:
        house_m = towngreen.distance_to(houses, x, z)
        drop("in or against a house in town", in_town & (house_m < towngreen.TOWN_TRUNK_CLEAR_M))
    pools: list = []
    if town_cfg is not None and town is not None and town.shape == area.shape:
        pools = towngreen.no_tree_shapes(town_cfg, area)
        if pools:
            drop("in a pool or on a sports pitch",
                 towngreen.distance_to(pools, x, z) < towngreen.TOWN_TRUNK_CLEAR_M)
    if len(keep_out["lines"]) or len(keep_out["hedges"]):
        wall_m, hedge_m = towngreen.keepout_distances(keep_out, x, z)
        drop("in a garden wall, fence or hedge in town",
             in_town & ((wall_m < towngreen.TREE_WALL_CLEAR_M)
                        | (hedge_m < towngreen.TREE_HEDGE_CLEAR_M)))

    # nor on an object placed by hand (handplaced.py): dropped before a limit,
    # so the room goes to other crowns and the counts are those written
    from .handplaced import TREE_CLEAR_M, load_clearance
    clear = load_clearance(obj, area)
    hand_mapped = 0
    if clear:
        drop("on an object placed by hand", clear.mask(x, z, area, TREE_CLEAR_M))
        on = clear.mask(mapped_xz[:, 0], mapped_xz[:, 1], area, TREE_CLEAR_M)
        hand_mapped = int(on.sum())
        if hand_mapped:
            mapped = [t for t, o in zip(mapped, on) if not o]
            mapped_xz = mapped_xz[~on]
    xz = np.c_[x, z]
    if mapped and len(xz):
        near, _ = cKDTree(mapped_xz).query(xz)
        drop("a mapped tree", near < LONE_TREE_GAP_M)
    # never two within the gap, whatever the raster: the lower of a pair goes
    idx = np.nonzero(keep)[0]
    idx = idx[np.argsort(-score[idx], kind="stable")]
    if len(idx) > 1:
        rank = np.empty(len(x), "int64")
        rank[idx] = np.arange(len(idx))
        pairs = cKDTree(xz[idx]).query_pairs(LONE_TREE_GAP_M - 1e-6, output_type="ndarray")
        close = np.zeros(len(x), bool)
        if len(pairs):
            a, b = idx[pairs[:, 0]], idx[pairs[:, 1]]
            hi, lo = np.where(rank[a] < rank[b], a, b), np.where(rank[a] < rank[b], b, a)
            for i in np.argsort(rank[hi], kind="stable"):
                if not close[hi[i]]:
                    close[lo[i]] = True
        drop("too close to a taller one", close)
        idx = idx[keep[idx]]

    # a limit: each square of the map takes its turn; within a square the
    # open-country trees go first, then the forest-edge ones, best first
    room = None if max_count is None else max(0, int(max_count) - len(mapped))
    # output.town_green trees: all: every crown in town stands, outside a limit
    free = in_town[idx] if town_cfg and town_cfg.get("trees") == "all" \
        else np.zeros(len(idx), bool)
    town_idx, idx_c = idx[free], idx[~free]
    square = (z[idx_c] // LONE_SPREAD_M).astype("int64") * 1_000_000 + (x[idx_c] // LONE_SPREAD_M)
    order = np.lexsort((-score[idx_c], at_edge[idx_c], square))
    s_sorted = square[order]
    first = np.r_[0, np.nonzero(s_sorted[1:] != s_sorted[:-1])[0] + 1] if len(order) else []
    turn = np.empty(len(idx_c), "int64")
    if len(order):
        turn[order] = np.arange(len(order)) - np.repeat(first, np.diff(np.r_[first, len(order)]))
    chosen = idx_c[np.lexsort((-score[idx_c], at_edge[idx_c], turn))[:room]]
    chosen = np.r_[chosen, town_idx].astype("int64")
    chosen = chosen[np.lexsort((x[chosen], -z[chosen]))]          # north to south, west to east

    prefab = mapped[0]["prefab"] if mapped else DEFAULT_TREE_PREFAB
    tx, tz, th = x[chosen], z[chosen], height[chosen]
    t_town = in_town[chosen]
    n_fill = 0
    town_rep: dict = {}
    if town_cfg is not None and town is not None and town.shape == area.shape:
        from . import towngreen
        # tall canopy farther than canopy_fill_m from every crown top: more trees
        if town_cfg.get("canopy_fill_m"):
            okg = town & ((ground_full == 0) | (ground_full == STEEP))
            for m in (_road_mask(bundle, area), _water_grid(bundle, area, grid)):
                if m is not None:
                    okg &= ~m
            bpng = _png_mask(os.path.join(hoff, "buildings_mask.png"), area.shape)
            if bpng is not None:
                okg &= ~(bpng > 0)
            fx, fz, fh = towngreen.canopy_fill(chm_path, area.bounds, okg, cell,
                                               # every crown top found (a dropped one
                                               # over a road or roof stays dropped)
                                               np.r_[tops_xz, mapped_xz].reshape(-1, 2),
                                               town_cfg["canopy_fill_m"])
            if len(fx) and houses:
                far = towngreen.distance_to(houses, fx, fz) >= towngreen.TOWN_TRUNK_CLEAR_M
                fx, fz, fh = fx[far], fz[far], fh[far]
            if len(fx) and (len(keep_out["lines"]) or len(keep_out["hedges"])):
                wall_m, hedge_m = towngreen.keepout_distances(keep_out, fx, fz)
                far = (wall_m >= towngreen.TREE_WALL_CLEAR_M) & (hedge_m >= towngreen.TREE_HEDGE_CLEAR_M)
                fx, fz, fh = fx[far], fz[far], fh[far]
            if len(fx) and pools:
                far = towngreen.distance_to(pools, fx, fz) >= towngreen.TOWN_TRUNK_CLEAR_M
                fx, fz, fh = fx[far], fz[far], fh[far]
            n_fill = len(fx)
            tx, tz, th = np.r_[tx, fx], np.r_[tz, fz], np.r_[th, fh]
            t_town = np.r_[t_town, np.ones(n_fill, bool)]
        town_rep = {"crown_tops_in_town": int(in_town.sum()), "trees_on_crowns": int(len(town_idx)),
                    "canopy_fill": n_fill}
        if moved is not None:
            town_rep["moved_to_road_edge"] = int(moved[chosen].sum())
    y = _sample_heights(os.path.join(bundle, "heightmap.tif"),
                        (height_m - tz) / cell - 0.5, tx / cell - 0.5)
    yaw = np.random.default_rng(0).uniform(0, 360, len(tx))
    if town_cfg is not None and town_cfg.get("tree_species") == "monterey" and len(tx):
        from . import towngreen
        tr, tc = cells(tx, tz)
        ftg = towngreen.forest_type_grid(bundle, area)
        ft = None if ftg is None else np.array(
            [None] + list(towngreen.TYPE_NAMES), dtype=object)[ftg[tr, tc]]
        coast = towngreen.coast_distance(bundle, area, _sea_level(bundle, sea_level_m))
        sp = towngreen.species_for(th, forest_type=ft,
                                   coast_m=None if coast is None else coast[tr, tc], x=tx, z=tz)
        bm = towngreen.distance_to(houses, tx, tz) if houses else None
        models = towngreen.tree_models(th, sp, building_m=bm, x=tx, z=tz)
        town_rep["species"] = {s: int((sp == s).sum()) for s in ("pine", "cypress", "oak", "small")}
        found = [{"prefab": p, "kind": "tree", "x": float(tx[k]), "z": float(tz[k]),
                  "y": float(y[k]), "yaw": float(yaw[k]), "scale": s}
                 for k, (p, s) in enumerate(models)]
    else:
        found = [{"prefab": prefab, "kind": "tree", "x": float(tx[k]), "z": float(tz[k]),
                  "y": float(y[k]), "yaw": float(yaw[k]),
                  "scale": round(float(np.clip(th[k] / LONE_TREE_HEIGHT_M, 0.7, 1.4)), 2)}
                 for k in range(len(tx))]
    # no tree and no bush where the ground is so steep that it would hang in the air
    from .canyonplants import _sampler
    from .grounding import too_steep
    ground_at = _sampler(bundle, area) if os.path.exists(os.path.join(bundle, "heightmap.asc")) else None
    steep = too_steep(found, ground_at) if ground_at else np.zeros(len(found), bool)
    if steep.any():
        dropped["too_steep"] = int(steep.sum())
        found = [t for t, s in zip(found, steep) if not s]
        tx, tz, th = tx[~steep], tz[~steep], th[~steep]
    os.makedirs(obj, exist_ok=True)
    trees_csv = os.path.join(obj, "trees.csv")
    write_object_csv(mapped + found, trees_csv)

    trees_xz = np.r_[mapped_xz, np.c_[tx, tz].reshape(-1, 2)]
    garden = []
    if town_cfg is not None and town_cfg.get("bushes") and town is not None \
            and town.shape == area.shape:
        from . import towngreen
        okb = town.copy()
        for m in (_road_mask(bundle, area), _water_grid(bundle, area, grid)):
            if m is not None:
                okb &= ~m
        okb &= ground_full != SEA
        gb = towngreen.garden_bushes(chm_path, area.bounds, area.crs, okb, cell,
                                     towngreen.ndvi_from_png(hoff, area.shape), trees_xz,
                                     parcels=town_cfg.get("parcels"),
                                     bush_spacing_m=town_cfg["bush_spacing_m"],
                                     hedge_spacing_m=town_cfg["hedge_spacing_m"])
        if gb and houses:
            d = towngreen.distance_to(houses, [b[0] for b in gb], [b[1] for b in gb])
            gb = [b for b, di in zip(gb, d) if di >= towngreen.BUSH_HOUSE_CLEAR_M]
        if gb and pools:
            d = towngreen.distance_to(pools, [b[0] for b in gb], [b[1] for b in gb])
            gb = [b for b, di in zip(gb, d) if di >= towngreen.BUSH_HOUSE_CLEAR_M]
        if gb and (len(keep_out["lines"]) or len(keep_out["hedges"])):
            wall_m, hedge_m = towngreen.keepout_distances(
                keep_out, [b[0] for b in gb], [b[1] for b in gb])
            ok = (wall_m >= towngreen.BUSH_WALL_CLEAR_M) & (hedge_m >= towngreen.BUSH_HEDGE_CLEAR_M)
            town_rep["bushes_off_garden_lines"] = int((~ok).sum())
            gb = [b for b, k in zip(gb, ok) if k]
        if len(keep_out["hedges"]):
            town_rep["hedge_ground_cells"] = towngreen.hedge_ground(
                hoff, area, keep_out["hedges"], town, keep_out["models"])
        if gb:
            gy = _sample_heights(os.path.join(bundle, "heightmap.tif"),
                                 np.array([(height_m - b[1]) / cell - 0.5 for b in gb]),
                                 np.array([b[0] / cell - 0.5 for b in gb]))
            garden = towngreen.bush_rows(gb, gy)
        town_rep["garden_bushes"] = sum(1 for b in gb if b[3] == "garden")
        town_rep["hedge_bushes"] = sum(1 for b in gb if b[3] == "hedge")
    if garden and ground_at:
        garden = [b for b, s in zip(garden, too_steep(garden, ground_at)) if not s]
    if len(bushes) or garden:
        if len(bushes) and ground_at:
            bush_gone |= too_steep(bushes, ground_at)
        if len(bushes) and len(trees_xz):
            near, _ = cKDTree(trees_xz).query(bush_xz)
            bush_gone |= near < LONE_BUSH_GAP_M
        write_object_csv(bushes.take(~bush_gone) + garden, scrub_csv)
    from .handplaced import prune_bundle_rows      # off the hand-placed objects
    hand = prune_bundle_rows(obj, area)
    from .brush import clear_cut_banks
    clear_cut_banks(bundle, area)
    rep = {"osm": len(mapped), "osm_in_forest": mapped_in_forest, "lidar": len(found),
           "crown_tops": int(len(x)),
           "candidates": int(len(idx)), "budget": None if max_count is None else int(max_count),
           "dropped": dropped,
           "open_country": int((~at_edge[chosen]).sum()),
           "big_crowns_on_bare_or_steep": int(big_kept[chosen].sum()),
           "bushes_removed": int(bush_gone.sum()) if len(bushes) else 0, "notes": notes}
    if town_rep:
        # the town's own trees stand outside the map's tree total (trees: all)
        rep["town_trees"] = int(len(town_idx) + n_fill) if town_cfg.get("trees") == "all" else 0
        rep["town"] = town_rep
    if hand_mapped:
        hand["trees_osm"] = hand_mapped
    if hand:
        rep["handplaced_cleared"] = hand
    for note in notes:
        print(f"  trees  : note: {note}")
    print(f"  trees  : {len(found):,} lone trees on lidar crowns ({len(idx):,} fit"
          + (")" if room is None else f", room for {room:,})")
          + f" + {len(mapped):,} mapped -> {trees_csv}")
    if town_rep:
        print(f"  town   : {town_rep['trees_on_crowns']:,} trees on the town's "
              f"{town_rep['crown_tops_in_town']:,} crown tops + {n_fill:,} on wide canopy"
              + (f" ({', '.join(f'{k} {v:,}' for k, v in town_rep['species'].items())})"
                 if town_rep.get("species") else "")
              + (f"; {town_rep.get('garden_bushes', 0):,} garden shrubs + "
                 f"{town_rep.get('hedge_bushes', 0):,} hedge bushes" if "garden_bushes" in town_rep else ""))
    return rep


def _read_rows(path: str) -> list[dict]:
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line.startswith('"'):
                continue
            q = line.index('"', 1)
            v = line[q + 1:].split()
            rows.append({"prefab": line[1:q], "x": float(v[0]), "y": float(v[1]),
                         "z": float(v[2]), "yaw": float(v[3]),
                         "scale": float(v[6]) if len(v) > 6 else 1.0})
            if len(v) > 7:                          # its height over the ground
                rows[-1]["dy"] = float(v[7])
    return rows


def _mapped_trees_csv(bundle: str, make_empty: bool = True) -> tuple[str, str]:
    """(trees.csv, trees_osm.csv) of a bundle, trees_osm.csv made if missing
    (from trees.csv; with neither, an empty one unless make_empty is False)."""
    obj = os.path.join(bundle, "objects")
    os.makedirs(obj, exist_ok=True)
    trees_csv = os.path.join(obj, "trees.csv")
    osm_csv = os.path.join(obj, "trees_osm.csv")
    if not os.path.exists(osm_csv):
        # Exports since this file was added always write it. An older bundle has
        # no trees_osm.csv; its trees.csv stands in for the mapped trees, once.
        if os.path.exists(trees_csv):
            shutil.copyfile(trees_csv, osm_csv)
        elif make_empty:
            open(osm_csv, "w").close()
    return trees_csv, osm_csv


def refresh_bundle_trees(bundle: str, *, ndvi_path: str | None = None,
                         cache_dir: str | None = None, year: int | None = None,
                         dark_max: float | None = None,
                         min_gap_m: float = TREE_MIN_GAP_M,
                         scattered: float | None = None) -> dict:
    """`biome-brain trees <bundle>`: place the bundle's lone trees again and
    rewrite its forest outlines to match (the forests get the map's tree total
    less the lone trees, when a total is set). A bundle built with a lidar canopy takes its trees
    from the lidar, as the build did (no imagery needed; `ndvi_path`, when
    given, becomes the bundle's handoff/ndvi.png first). Any other bundle
    finds them in the imagery. `scattered` replaces the bundle's recorded
    scattered-tree number."""
    from . import enfusion
    with open(os.path.join(bundle, "manifest.json")) as f:
        manifest = json.load(f)
    area = bundle_area(manifest)
    hoff = os.path.join(bundle, "handoff")
    canopy, _land = enfusion._forest_inputs(hoff)
    lidar = bool(canopy and os.path.exists(canopy))
    # a lidar bundle built without the feature export has no lone trees from
    # any command: trees_osm.csv is what the export leaves, so none is made up
    trees_csv, osm_csv = _mapped_trees_csv(bundle, make_empty=not lidar)
    if lidar:
        if ndvi_path:
            enfusion.write_ndvi_png(hoff, _ndvi_from_file(ndvi_path, area))
        areas = enfusion.write_bundle_vegetation_outlines(bundle, scattered=scattered)
        rep = enfusion.tree_budget_report(bundle)
        lone = rep.get("lone") or {}
        out = {"source": "lidar", "osm": lone.get("osm", 0), "found": lone.get("lidar", 0),
               "total": rep.get("lone_trees", 0), "trees_csv": trees_csv, "areas": areas,
               "forest_trees": rep.get("forest_trees"), "map_total": rep.get("total")}
        if not os.path.exists(osm_csv):
            out["note"] = ("this bundle was built without the feature export (no "
                           "objects/trees_osm.csv), so it has no lone trees: build it "
                           "with --features")
        return out

    ground = read_asc(os.path.join(bundle, "heightmap.asc"))
    if ground.shape != area.shape:
        raise ValueError(f"heightmap.asc is {ground.shape}, manifest grid {area.shape}")
    sea = float(manifest.get("sea_level_m", 0.0))
    land = np.isfinite(ground) & (ground > sea + 0.5)

    from PIL import Image
    from .season import photo_path              # the photo, also under another season
    sat_path = photo_path(bundle)
    if not os.path.exists(sat_path):
        raise FileNotFoundError("no satellite_map.png in the bundle (needs imagery)")
    rgb = np.asarray(Image.open(sat_path).convert("RGB").resize(
        (area.cols, area.rows), Image.BOX))

    if ndvi_path:
        ndvi = _ndvi_from_file(ndvi_path, area)
    else:
        from .imagery import ndvi_grid
        ndvi = ndvi_grid(area, cache_dir=cache_dir or os.path.join(bundle, ".naip_cache"),
                         year=year)
        if ndvi is None:
            raise RuntimeError("could not read NAIP NDVI for this area (network?)")

    exclude = _tree_outlines(bundle, area)
    roads = _road_mask(bundle, area)
    if roads is not None:
        exclude = roads if exclude is None else exclude | roads
    rows, cols, radius = find_tree_crowns(ndvi, rgb, land, area.cell_m,
                                          exclude=exclude, dark_max=dark_max)

    osm = _read_rows(osm_csv)
    prefab = osm[0]["prefab"] if osm else DEFAULT_TREE_PREFAB

    found = crown_instances(rows, cols, radius, area, np.nan_to_num(ground), prefab=prefab)
    found = drop_near(found, osm, min_gap_m)
    if scattered is None:
        scattered = enfusion._scattered_setting(hoff)
    elif scattered == float("inf"):
        scattered = None                   # --scattered none: no limit
    inputs = enfusion._read_forest_inputs(hoff)
    cap = enfusion.scattered_budget(enfusion.tree_total(
        inputs.get("limits"), inputs.get("land_km2"), list(area.bounds)), scattered)
    osm, found = cap_lone_trees(osm, found, None if cap is None else int(cap))
    for t in osm:
        t.setdefault("kind", "tree")
    write_object_csv(osm + found, trees_csv)
    from .handplaced import prune_bundle_rows      # off the hand-placed objects
    prune_bundle_rows(os.path.dirname(trees_csv), area)
    # under a tree total the forests get it less these
    areas = enfusion.write_bundle_vegetation_outlines(
        bundle, scattered=float("inf") if scattered is None else scattered)
    rep = enfusion.tree_budget_report(bundle) if areas is not None else {}
    return {"source": "imagery", "osm": len(osm), "found": len(found),
            "total": len(osm) + len(found), "trees_csv": trees_csv, "areas": areas,
            "forest_trees": rep.get("forest_trees"), "map_total": rep.get("total")}
