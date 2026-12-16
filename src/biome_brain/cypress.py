"""Rows and groves of Monterey cypress on the sea terraces of the Big Sur coast.

Ranchers and the first owners of the coast planted cypress as windbreaks: dark,
wide trees with branches down to the ground, on open terraces a few hundred
metres from the surf. The vegetation maps call that ground coastal scrub, oak or
nothing, so the rows came out as scattered broad-leaved trees over sage ground.

Where they stand (find): the crown tops the lidar sees (TREE_M or taller) within
SEA_M of the sea and under UP_M, on ground no steeper than MAX_SLOPE_DEG, whose
crown is dark in the satellite photo (DARK, and more so on a slope) and hardly
greener than it is red (GREEN): willow, alder, oak and bay are lighter or
greener, and a crown over TOP_M is a eucalyptus or a redwood. No top within
BRIDGE_M of a bridge counts: its deck is a "crown" over its own shadow. One dark
top proves nothing (a shadow, a wet rock), so the tops within VOTE_M of each
other vote: a top is a cypress when the share VOTE of them is dark, and a stand
has MIN_TREES or more, one of them of TALL_M. Mapped redwood is left alone.

A wind-shorn grove is one closed roof with few tops of its own, so the dark
canopy round the tops of a stand is cypress too (fill): FILL_M or taller, in one
piece with a top and within LINK_M of one. It gets trees as tall as the canopy
there, FILL_GAP of it apart. Where the vegetation map itself says pine or
cypress (PINE), the canopy within MAPPED_M of a top may be MAPPED_LIGHTER, not
as light as bare ground or a roof.

What the rule does there:
  * ground: the surface `cypress_floor` under the crowns: needle litter, hardly
    a plant;
  * trees: one per crown top, as tall as the lidar crown, GAP of its height from
    the next; rows of objects/trees.csv with the model named. The game ships no
    cypress: its Scots pines that keep their branches to the ground stand in (no
    spruce: a cypress has a broad crown, not a spire). At a road the taller ones
    are pines with a bare lower trunk, so that the boughs close over the road
    and not across it;
  * the forest generators, groves, other lone trees and bushes stay out.

No count is capped. Profile key `output.coast_cypress`: off unless true or a dict
of DEFAULTS. It needs a lidar canopy and the photo. The places found are kept in
handoff/cypress_trees.json, so the tree step gives the same rows every time.
"""
from __future__ import annotations

import json
import os

import numpy as np

SURFACE = "cypress_floor"
TREES_FILE = "cypress_trees.json"
MASK_PNG = f"surface_{SURFACE}.png"

SEA_M = 350.0
UP_M = 90.0
TREE_M = 6.0
TALL_M = 9.0
TOP_M = 30.0           # no cypress of this coast is taller: eucalyptus and redwood are
DARK = 72.0            # brightness of a crown in the photo (0-255)
GREEN = 18.0           # green less red
CROWN_M = 2.0          # the colour is the middle one of 5 x 5 places this far round the top
VOTE_M, VOTE = 20.0, 0.5
MIN_TREES = 3
LINK_M = 25.0
GAP, GAP_MIN_M = 0.3, 4.0
FILL_M = 3.0           # canopy round the tops of a stand, this tall and dark, belongs to it
FILL_LIGHTER = 12.0    # its sunny side may be this much lighter than a top
MAPPED_M, MAPPED_LIGHTER, PINE = 50.0, 30.0, "pine_floor"
FILL_STEP_M = 2.0
FILL_GAP = 0.55        # of its height between two of them: the crowns (0.8 of it wide) still close
BRIDGE_M = 20.0
MAX_SLOPE_DEG = 50.0   # a steeper dark "crown" is a wet sea cliff in its own shade
TERRACE_DEG = 30.0     # on steeper ground than this a crown has to be STEEP_DARKER
STEEP_DARKER = 10.0    # darker: scorched trees on a hillside are nearly as dark as DARK
SEA_UP_M = 1.5         # a lidar sea lies up to a metre over zero
SEA_MIN_M2 = 10_000.0  # less flat low ground than this is a pool, not the sea
BLOCK = 512

DEFAULTS = {"sea_m": SEA_M, "up_m": UP_M, "dark": DARK}

_T = "Prefabs/Vegetation/Tree/t_pinus_sylvestris/"
# resource, height m, half width m of the crown, height m of its lowest boughs
MODELS = {
    "broad": ("{A55D677BBD929F25}" + _T + "T_Pinus_sylvestris_02_2sw.et", 13.2, 5.4, 0.9),
    "slim": ("{CF028F294333CF03}" + _T + "T_Pinus_sylvestris_02_2swb.et", 13.1, 4.0, 1.0),
    "tall": ("{03B4D5AAD4B9D8AA}" + _T + "t_pinus_sylvestris_3s.et", 20.0, 7.5, 4.0),
}
MAX_SCALE = 1.6


def validate(output) -> None:
    """Raise ValueError for a wrong output.coast_cypress (at profile load)."""
    v = (output or {}).get("coast_cypress") if isinstance(output, dict) else None
    if v is None or isinstance(v, bool):
        return
    if not isinstance(v, dict):
        raise ValueError(f"output.coast_cypress must be true, false or a dict of settings, not {v!r}")
    for k, x in v.items():
        where = f"output.coast_cypress.{k}"
        if k == "enabled":
            if not isinstance(x, bool):
                raise ValueError(f"{where} must be true or false, not {x!r}")
        elif k not in DEFAULTS:
            raise ValueError(f"{where} is not a setting (known: {', '.join(sorted([*DEFAULTS, 'enabled']))})")
        elif isinstance(x, bool) or not isinstance(x, (int, float)) or not np.isfinite(x) or x <= 0:
            raise ValueError(f"{where} must be a number over 0, not {x!r}")


def settings(output) -> dict | None:
    """The numbers of output.coast_cypress over DEFAULTS; None when it is off."""
    validate(output)
    v = (output or {}).get("coast_cypress")
    if not v or (isinstance(v, dict) and v.get("enabled", True) is False):
        return None
    return {**DEFAULTS, **({k: x for k, x in v.items() if k != "enabled"} if isinstance(v, dict) else {})}


# --------------------------------------------------------------------------- #
# finding them
# --------------------------------------------------------------------------- #
def coast_tops(bundle: str, area, canopy: str, s: dict) -> tuple:
    """(x, z, height m, slope of the ground deg) of the crown tops on land near the sea, local metres.
    Read square by square (BLOCK cells): a big map never lies in memory."""
    import rasterio
    from rasterio.windows import Window
    from scipy import ndimage
    from .bundle_trees import lidar_tree_tops
    from .groundedges import _sea_level
    from .lushcanyon import CANOPY_CAP_M
    out = [(np.zeros(0),) * 4]
    tif = os.path.join(bundle, "heightmap.tif")
    if not os.path.exists(tif):
        return out[0]
    cell, (left, _b, _r, top) = area.cell_m, area.bounds
    high = area.rows * cell
    sea_z = _sea_level(bundle) + SEA_UP_M
    halo = int(np.ceil(s["sea_m"] / cell)) + 2
    with rasterio.open(tif) as ds:
        if (ds.height, ds.width) != area.shape:
            return out[0]
        for r0 in range(0, area.rows, BLOCK):
            for c0 in range(0, area.cols, BLOCK):
                r1, c1 = min(area.rows, r0 + BLOCK), min(area.cols, c0 + BLOCK)
                a0, b0 = max(0, r0 - halo), max(0, c0 - halo)
                g = ds.read(1, window=Window(b0, a0, min(area.cols, c1 + halo) - b0,
                                             min(area.rows, r1 + halo) - a0))
                low = ~(g > sea_z)                        # no height (NaN, nodata) is sea too
                if not low.any():
                    continue
                lab, _n = ndimage.label(low)
                small = np.bincount(lab.ravel()) * cell * cell < SEA_MIN_M2
                small[0] = True
                sea = ~small[lab]
                if not sea.any():
                    continue
                off = ndimage.distance_transform_edt(~sea) * cell
                near = (off > 0) & (off <= s["sea_m"]) & (g - sea_z <= s["up_m"])
                gy, gx = np.gradient(np.where(low, sea_z, g).astype("float32"), cell)
                slope = np.degrees(np.arctan(ndimage.uniform_filter(np.hypot(gx, gy), 3)))
                near &= slope <= MAX_SLOPE_DEG
                slope = slope[r0 - a0:r1 - a0, c0 - b0:c1 - b0]
                near = near[r0 - a0:r1 - a0, c0 - b0:c1 - b0]
                if not near.any():
                    continue
                x, z, _s, h = lidar_tree_tops(canopy, (left + c0 * cell, top - r1 * cell,
                                                       left + c1 * cell, top - r0 * cell))
                r = np.clip((((r1 - r0) * cell - z) / cell).astype(int), 0, r1 - r0 - 1)
                c = np.clip((x / cell).astype(int), 0, c1 - c0 - 1)
                ok = near[r, c] & (h >= TREE_M) & (h < CANOPY_CAP_M)
                out.append((x[ok] + c0 * cell, z[ok] + high - r1 * cell, h[ok], slope[r, c][ok]))
    return tuple(np.concatenate(v) for v in zip(*out))


def crown_colour(photo, to_px, e, n) -> np.ndarray:
    """The middle colour (k, 3) of each crown."""
    d = np.linspace(-CROWN_M, CROWN_M, 5)
    de, dn = (v.ravel() for v in np.meshgrid(d, d))
    row, col = to_px(np.asarray(e)[:, None] + de, np.asarray(n)[:, None] + dn)
    return np.median(photo.sample(row, col), axis=1)


def is_dark(rgb: np.ndarray, dark=DARK) -> np.ndarray:
    return (rgb.mean(-1) <= dark) & (rgb[..., 1] - rgb[..., 0] <= GREEN)


def stands(x, z, h, dark) -> np.ndarray:
    """Which tops are cypress: the vote of the tops around, then stands that are
    big enough."""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    n = len(x)
    ok = np.zeros(n, bool)
    if n < MIN_TREES:
        return ok
    xz = np.c_[x, z]

    def links(pts, reach):
        p = cKDTree(pts).query_pairs(reach, output_type="ndarray")
        m = sp.coo_matrix((np.ones(len(p)), (p[:, 0], p[:, 1])), shape=(len(pts),) * 2)
        return (m + m.T).tocsr()
    near = links(xz, VOTE_M) + sp.identity(n, format="csr")
    ok = (near @ dark.astype("float64")) / np.asarray(near.sum(1)).ravel() >= VOTE
    idx = np.flatnonzero(ok)
    if not len(idx):
        return ok
    k, lab = connected_components(links(xz[idx], LINK_M))
    big = np.bincount(lab, minlength=k) >= MIN_TREES
    tall = np.zeros(k)
    np.maximum.at(tall, lab, np.asarray(h)[idx])
    ok[idx] = (big & (tall >= TALL_M))[lab]
    return ok


def _by_bridge(bundle: str, x, z) -> np.ndarray:
    import shapely
    from .roadlayer import culvert_roads
    layer = os.path.join(bundle, "roads.layer")
    if not os.path.exists(layer):
        return np.zeros(len(x), bool)
    decks = [r["line"] for r in culvert_roads(layer, os.path.join(bundle, "objects")) if r["bridge"]]
    if not decks:
        return np.zeros(len(x), bool)
    return shapely.dwithin(shapely.union_all(decks), shapely.points(x, z), BRIDGE_M)


def find(bundle: str, area, canopy: str, s: dict) -> list:
    """[(x, z, height m)] of the cypresses of a bundle, local metres."""
    from .groundedges import _top_surface
    from .phototiles import photo_at
    x, z, h, slope = coast_tops(bundle, area, canopy, s)
    if len(x) < MIN_TREES:
        return []
    top, names = _top_surface(os.path.join(bundle, "handoff"), area.shape)
    red = np.array([n == "redwood_floor" for n in names] or [False])
    r = np.clip(((area.rows * area.cell_m - z) / area.cell_m).astype(int), 0, area.rows - 1)
    c = np.clip((x / area.cell_m).astype(int), 0, area.cols - 1)
    free = ~red[top[r, c]] & ~_by_bridge(bundle, x, z)
    x, z, h, slope = x[free], z[free], h[free], slope[free]
    left, bottom, _r, _t = area.bounds
    photo, to_px = photo_at(bundle, area, x + left, z + bottom, CROWN_M)
    if photo is None or not len(x):
        return []
    limit = s["dark"] - np.where(slope > TERRACE_DEG, STEEP_DARKER, 0.0)
    dark = is_dark(crown_colour(photo, to_px, x + left, z + bottom), limit) & (h <= TOP_M)
    ok = stands(x, z, h, dark) & (h <= TOP_M)
    tops = np.c_[x, z, h][ok]
    pine = np.array([n == PINE for n in names] or [False])
    trees = np.r_[tops, fill(bundle, area, canopy, s, tops, red[top], pine[top])]
    order = np.lexsort((trees[:, 0], -trees[:, 1]))
    return [(round(float(a), 2), round(float(b), 2), round(float(t), 1)) for a, b, t in trees[order]]


def fill(bundle: str, area, canopy: str, s: dict, tops: np.ndarray, red: np.ndarray,
         pine: np.ndarray) -> np.ndarray:
    """(x, z, height m) of the trees between the tops of the stands: the dark
    canopy in one piece with a top and within LINK_M of one. `red` and `pine` are
    the cells the map calls redwood and pine or cypress."""
    import rasterio
    import scipy.sparse as sp
    from rasterio.windows import Window
    from scipy import ndimage
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    from .canyonplants import _at, _sampler
    from .groundedges import _sea_level
    from .lidar import CHM_NODATA, CHM_STEP_M
    from .lushcanyon import CANOPY_CAP_M
    from .phototiles import photo_at
    none = np.zeros((0, 3))
    if not len(tops):
        return none
    left, bottom, _r, _t = area.bounds
    wide, tall = area.cols * area.cell_m, area.rows * area.cell_m
    ground, sea_z = _sampler(bundle, area), _sea_level(bundle) + SEA_UP_M
    # stands whose canopy could meet are read together
    p = cKDTree(tops[:, :2]).query_pairs(2 * MAPPED_M + 5.0, output_type="ndarray")
    n = len(tops)
    k, lab = connected_components(sp.coo_matrix((np.ones(len(p)), (p[:, 0], p[:, 1])), shape=(n, n)),
                                  directed=False)
    out = [none]
    with rasterio.open(canopy) as ds:
        m = abs(ds.transform.a)
        every = max(1, int(round(FILL_STEP_M / m)))
        for i in range(k):
            mine = tops[lab == i]
            x0, z0 = mine[:, :2].min(0) - MAPPED_M
            x1, z1 = mine[:, :2].max(0) + MAPPED_M
            c0, r0 = (int(v) for v in np.floor(~ds.transform * (left + x0, bottom + z1)))
            c1, r1 = (int(v) for v in np.ceil(~ds.transform * (left + x1, bottom + z0)))
            g = ds.read(1, window=Window(c0, r0, c1 - c0, r1 - r0), boundless=True,
                        fill_value=CHM_NODATA)
            g = np.where(g == CHM_NODATA, 0, g).astype("float32") * CHM_STEP_M
            g[g >= CANOPY_CAP_M] = 0.0
            g = ndimage.median_filter(g, 3)                     # no wires, no single returns
            roof, _n = ndimage.label(g >= FILL_M, np.ones((3, 3)))

            def cell(x, z):
                c, r = ~ds.transform * (np.asarray(x) + left, np.asarray(z) + bottom)
                return (np.clip(np.floor(r).astype(int) - r0, 0, g.shape[0] - 1),
                        np.clip(np.floor(c).astype(int) - c0, 0, g.shape[1] - 1))
            held = np.unique(roof[cell(mine[:, 0], mine[:, 1])])
            # places on a lattice of the raster itself: every window has the same
            rr, cc = np.nonzero(np.isin(roof, held[held > 0]) & (g <= TOP_M))
            on = ((rr + r0) % every == 0) & ((cc + c0) % every == 0)
            rr, cc = rr[on], cc[on]
            e, nn = ds.transform * (cc + c0 + 0.5, rr + r0 + 0.5)
            x, z, h = np.asarray(e) - left, np.asarray(nn) - bottom, g[rr, cc].astype("float64")
            ok = (x > 0) & (z > 0) & (x < wide) & (z < tall)
            x, z, h = x[ok], z[ok], h[ok]
            if not len(x):
                continue
            mapped = _at(pine, area, x, z)
            ok = cKDTree(mine[:, :2]).query(np.c_[x, z])[0] <= np.where(mapped, MAPPED_M, LINK_M)
            ok &= ~_at(red, area, x, z) & ~_by_bridge(bundle, x, z)
            y = ground(x, z)
            rise = np.hypot(ground(x + 2, z) - ground(x - 2, z), ground(x, z + 2) - ground(x, z - 2)) / 4
            slope = np.degrees(np.arctan(rise))
            ok &= (slope <= MAX_SLOPE_DEG) & (y > sea_z) & (y - sea_z <= s["up_m"])
            x, z, h, slope, mapped = x[ok], z[ok], h[ok], slope[ok], mapped[ok]
            photo, to_px = photo_at(bundle, area, x + left, z + bottom, CROWN_M)
            if photo is None or not len(x):
                continue
            limit = s["dark"] + np.where(mapped, MAPPED_LIGHTER, FILL_LIGHTER) - np.where(slope > TERRACE_DEG, STEEP_DARKER, 0.0)
            ok = is_dark(crown_colour(photo, to_px, x + left, z + bottom), limit)
            x, z, h = x[ok], z[ok], h[ok]
            # the tops stand where they are; the others keep their distance
            near = cKDTree(mine[:, :2])
            d, j = near.query(np.c_[x, z])
            ok = d >= np.maximum(GAP_MIN_M, FILL_GAP * h)
            x, z, h = x[ok], z[ok], h[ok]
            ok = thin(x, z, h, FILL_GAP)
            out.append(np.c_[x, z, h][ok])
    return np.concatenate(out)


# --------------------------------------------------------------------------- #
# the ground
# --------------------------------------------------------------------------- #
def crown_radius(h):
    """The half width of a cypress crown of height h (a windbreak tree is about
    as wide as 0.6 of its height)."""
    return np.clip(0.3 * np.asarray(h, "float64"), 3.0, 8.0)


def zone(trees: list, area) -> np.ndarray:
    """The cells under the crowns, with the small gaps between them."""
    import shapely
    from . import rio
    if not trees:
        return np.zeros(area.shape, bool)
    t = np.asarray(trees, "float64")
    left, bottom, _r, _t = area.bounds
    discs = shapely.buffer(shapely.points(t[:, 0] + left, t[:, 1] + bottom), crown_radius(t[:, 2]) + 1.5)
    g = shapely.union_all(discs).buffer(3.0).buffer(-3.0)
    return rio.rasterize_mask([g], area)


def write_cypress_ground(bundle: str, area, output: dict | None) -> dict:
    """Find the stands of a bundle, keep them (handoff/cypress_trees.json) and
    paint the ground under them. Switched off, or with none found, an earlier
    build's are taken out. Returns {trees, ha} ({} without any)."""
    from PIL import Image
    from .enfusion import SURFACE_GRAY, _forest_inputs
    from .groundedges import _insert_at
    from .lushcanyon import _save_layers
    hoff = os.path.join(bundle, "handoff")
    layers_json = os.path.join(hoff, "surface_layers.json")
    if not os.path.exists(layers_json):
        return {}
    s = settings(output)
    canopy, _land = _forest_inputs(hoff)
    trees = find(bundle, area, canopy, s) if s and canopy and os.path.exists(canopy) else []
    with open(layers_json) as f:
        doc = json.load(f)
    layers = [lyr for lyr in doc.get("layers", []) if lyr.get("surface") != SURFACE]
    path, png = os.path.join(hoff, TREES_FILE), os.path.join(hoff, MASK_PNG)
    if not trees:
        for p in (path, png):
            if os.path.exists(p):
                os.remove(p)
        if len(layers) != len(doc.get("layers", [])):
            _save_layers(layers_json, doc, layers)
        return {}
    mask = zone(trees, area)
    with open(path, "w") as f:
        json.dump({"trees": trees}, f)
    Image.fromarray(np.where(mask, 255, 0).astype("uint8"), mode="L").save(png)
    materials = (output or {}).get("surface_materials") or {}
    layers.insert(_insert_at(layers, SURFACE), {
        "order": 0, "surface": SURFACE, "mask": MASK_PNG, "gray": SURFACE_GRAY.get(SURFACE, 65),
        "material_prefab": str(materials.get(SURFACE) or "")})
    _save_layers(layers_json, doc, layers)
    rep = {"trees": len(trees), "ha": round(float(mask.sum()) * area.cell_m ** 2 / 1e4, 2)}
    print(f"  cypress: {rep['trees']:,} crowns in dark stands by the sea, "
          f"{rep['ha']:g} ha of ground under them")
    return rep


# --------------------------------------------------------------------------- #
# the trees
# --------------------------------------------------------------------------- #
def read_zone(bundle: str, shape) -> tuple:
    """(trees, mask) the ground step left in the bundle, or ([], None)."""
    from .groundedges import _png
    hoff = os.path.join(bundle, "handoff")
    try:
        with open(os.path.join(hoff, TREES_FILE)) as f:
            trees = [tuple(t) for t in json.load(f)["trees"]]
    except (OSError, ValueError, KeyError, TypeError):
        return [], None
    m = _png(os.path.join(hoff, MASK_PNG), shape)
    return (trees, m >= 128) if trees and m is not None else ([], None)


def zone_shape(mask: np.ndarray, cell_m: float):
    """The zone as one geometry in local metres."""
    import shapely
    from rasterio.features import shapes
    from rasterio.transform import from_origin
    from shapely.geometry import shape
    t = from_origin(0.0, mask.shape[0] * cell_m, cell_m, cell_m)
    return shapely.union_all([shape(g) for g, _v in shapes(mask.astype("uint8"), mask=mask, transform=t)])


def thin(x, z, h, gap: float = GAP, least: float = GAP_MIN_M) -> np.ndarray:
    """The tops that get a tree: the tallest first, `gap` of its height from any
    other (the model crowns are wider than the gap: the row stays closed)."""
    from scipy.spatial import cKDTree
    x, z, h = (np.asarray(v, "float64") for v in (x, z, h))
    keep = np.ones(len(x), bool)
    if len(x) < 2:
        return keep
    xz = np.c_[x, z]
    tree = cKDTree(xz)
    for i in np.lexsort((z, x, -h)):
        if keep[i]:
            for j in tree.query_ball_point(xz[i], max(least, gap * h[i]) - 1e-6):
                if j != i:
                    keep[j] = False
    return keep


def choose(h: float, to_road: float, u: float) -> tuple[str, float]:
    """(model, scale) for a crown of height h whose trunk stands `to_road`
    metres from a road; u is the tree's own random number 0..1."""
    key = "broad" if u < 0.65 else "slim"
    if h > MAX_SCALE * MODELS[key][1] or (h >= 11.0 and to_road < crown_radius(h) + 1.0):
        key = "tall"
    _p, high, half, _low = MODELS[key]
    scale = min(MAX_SCALE, max(0.4, h / high))
    if key != "tall" and half * scale > to_road + 1.0:      # a small one beside a road
        key = "slim"
        scale = max(0.4, min(scale, (to_road + 1.5) / MODELS[key][2]))
    return key, round(scale, 2)


def tree_rows(bundle: str, area, trees: list, *, ground=None) -> tuple[list, dict]:
    """The rows of trees.csv for the stands, and the counts. No trunk on a road
    or its gravel, in water, on or against a building or on an object placed by
    hand. `ground` is bundle_trees.tree_ground (no tree in the sea's reach)."""
    from scipy import ndimage
    from . import bundle_trees as bt
    from .canyonplants import _at, _sampler, hash01
    from .forestmerge import _burn
    from .grounding import too_steep
    from .handplaced import TREE_CLEAR_M, load_clearance
    from rasterio.transform import from_origin
    if not trees:
        return [], {}
    t = np.asarray(trees, "float64")
    x, z, h = t.T
    cell = area.cell_m
    grid = (area.shape, from_origin(0.0, area.rows * cell, cell, cell))
    keep, dropped = np.ones(len(x), bool), {}

    def drop(why, hit):
        n = int((hit & keep).sum())
        if n:
            dropped[why] = n
        keep[hit] = False
    roads = bt._road_mask(bundle, area)
    to_road = np.full(len(x), 1e3)
    if roads is not None and roads.any():
        drop("on a road", _at(roads, area, x, z))
        # the distance only round the trees: a whole map of distances is 0.8 GB
        r, c = np.nonzero(ndimage.binary_dilation(roads) & ~roads)
        if len(r):
            from scipy.spatial import cKDTree
            edge = np.c_[(c + 0.5) * cell, (area.rows - r - 0.5) * cell]
            to_road = np.maximum(cKDTree(edge).query(t[:, :2])[0], 0.0)
    del roads
    shapes = bt._water_shapes(bundle, area)
    if shapes:
        drop("in water", _at(_burn([(g, 1) for g in shapes], grid, all_touched=True) > 0, area, x, z))
    if ground is not None:
        drop("in the sea or on its edge", _at(ground, area, x, z) == bt.SEA)
    built = bt._building_mask(bundle, area, grid, [])
    if built is not None:
        drop("on or against a building", _at(built, area, x, z))
    clear = load_clearance(os.path.join(bundle, "objects"), area)
    if clear:
        drop("on an object placed by hand", clear.mask(x, z, area, TREE_CLEAR_M))
    idx = np.flatnonzero(keep)
    close = np.zeros(len(x), bool)
    close[idx[~thin(x[idx], z[idx], h[idx])]] = True
    drop("under a taller one", close)
    idx = np.flatnonzero(keep)
    left, bottom, _r, _t = area.bounds
    ix = np.floor((x + left) * 2).astype("int64")
    iz = np.floor((z + bottom) * 2).astype("int64")
    u, yaw = hash01(ix, iz, 41), hash01(ix, iz, 42) * 360.0
    height = _sampler(bundle, area)
    y = height(x[idx], z[idx]) if len(idx) else []
    rows, by = [], {}
    for k, i in enumerate(idx):
        key, scale = choose(float(h[i]), float(to_road[i]), float(u[i]))
        rows.append({"prefab": MODELS[key][0], "kind": "tree", "x": float(x[i]), "y": float(y[k]),
                     "z": float(z[i]), "yaw": float(yaw[i]), "scale": scale, "model": key})
    steep = too_steep(rows, height)
    if steep.any():
        dropped["too steep"] = int(steep.sum())
        rows = [r for r, s in zip(rows, steep) if not s]
    for r in rows:
        by[r["model"]] = by.get(r["model"], 0) + 1
    return rows, {"crowns": len(x), "trees": len(rows), "models": by, "dropped": dropped}


def write_cypress_trees(bundle: str, area, trees: list, mask, *, ground=None) -> dict:
    """Add the stands to objects/trees.csv (bundle_trees.place_lidar_trees has
    just written the rest of it) and take the bushes under them out of
    objects/scrub.csv. Returns the counts ({} without a stand)."""
    from . import bundle_trees as bt
    from .canyonplants import _at
    from .objects import write_object_csv
    if not trees:
        return {}
    rows, rep = tree_rows(bundle, area, trees, ground=ground)
    obj = os.path.join(bundle, "objects")
    path = os.path.join(obj, "trees.csv")
    write_object_csv(bt._read_rows(path) + rows, path)
    scrub = os.path.join(obj, "scrub.csv")
    bushes = bt._read_rows(scrub)
    if bushes:
        on = _at(mask, area, np.array([b["x"] for b in bushes]), np.array([b["z"] for b in bushes]))
        if on.any():
            write_object_csv([b for b, o in zip(bushes, on) if not o], scrub)
        rep["bushes_removed"] = int(on.sum())
    print(f"  cypress: {rep['trees']:,} trees on {rep['crowns']:,} crowns of the dark stands by the sea "
          "-> trees.csv")
    return rep
