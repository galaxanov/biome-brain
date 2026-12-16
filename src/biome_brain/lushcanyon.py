"""Lush canyon floors: where a creek canyon is green and closed over in the
lidar and the imagery, the ground, the trees and the bushes are made so.

The land cover maps draw a canyon with coarse polygons (redwood, oak, coastal
scrub), the forests get one thinned generator per polygon, and the creek gets a
12 m band of pebbles with 6 m of alder beside it. Bixby Creek's floor (lidar:
71% under crowns 5 m or taller, NDVI 0.33) came out with 10-100 trees per
hectare over oak litter, sage ground and gravel. This step reads the canyon
itself instead.

The zone (lush_mask, handoff/lush_mask.png). A cell is canyon floor when, seen
from the nearest creek or river channel of rivers.layer, it is within reach and
low over the water (REACHES: 80 m away and 8 m up, or 40 m away and 15 m up:
the toe of the wall). It is lush when the plants say so:
  * lidar and imagery: canopy of CANOPY_M or taller on COVER_MIN of the ground
    around it (ROUND_M), and not brown in the imagery (NDVI_MIN);
  * beside the water (BANK_M) half that cover, or NDVI_GREEN, is enough; and a
    stretch of bank under BANK_UP_M over the water and within BANK_LINK_M of lush
    ground joins it, unless the imagery shows bare gravel (BARE_NDVI): the
    green line along a creek does not break where one crown is missing. Within
    SHADE_M of the channel a closed canopy counts whatever the NDVI: a canyon
    wall's or a bridge's shadow reads as bare ground in the imagery;
  * no lidar: NDVI_GREEN over a mapped forest, scrub or creek-bank paint;
  * neither: mapped tree forest only, within BLIND_M of the channel.
A step creek, falling over STEP_GRADE, has the narrower STEP_REACH. One that
falls faster than GULLY_GRADE is a hillside gully, not a canyon floor: there the zone is GULLY_REACH wide and only the ground changes (a fern
gully in the forest that stands there already).
Under mapped redwood the zone ends REDWOOD_M from the channel: the redwood
forest and its own fern floor go on from there. Never in the sea or on the
beach beside it, in a dune field, on a building, or on a patch under
MIN_PATCH_M2; gaps under HOLE_M2 inside it are closed.

What it does there:
  * ground: the surface `canyon_floor` (BB_CanyonFloor_01: dark moist litter
    under ferns, nettles, broad-leaved herbs and seedlings, all ground cover,
    no entities) over every other paint but road beds. The pebble riverbed
    inside the zone is drawn in to the water and PEBBLE_M beside it: the green
    comes to the water's edge;
  * rock walls: ground steeper than WALL_DEG within WALL_M of the water is the
    surface `canyon_wall` (BB_CanyonWall_01: grey rock with ferns, dry grass
    tufts and bramble growing out of it), neither bare rock nor soil;
  * plants and dead wood: objects/canyon.csv (canyonplants.py). The forest
    generators, the lone trees and the scrub bushes stay out of the zone.

Profile key `output.lush_canyons`: on unless it is false (or {enabled: false});
a dict overrides the numbers of DEFAULTS. It needs rivers.layer, so nothing
happens without the feature export. Everything is read from the bundle; the
same bundle gives the same zone.
"""
from __future__ import annotations

import json
import os

import numpy as np

from .area import TerrainArea

SURFACE, WALL = "canyon_floor", "canyon_wall"
SURFACES = (SURFACE, WALL)
MASK_PNG = "lush_mask.png"          # 0 none, FLOOR, GULLY, WALL_V
FLOOR, GULLY, WALL_V = 240, 160, 80       # + 1 in the file: mapped redwood
SETTINGS_FILE = "lush_canyons.json"

# (metres from the channel, metres above it)
REACHES = ((80.0, 8.0), (40.0, 15.0))
STEP_GRADE, STEP_REACH = 0.09, (30.0, 7.0)
GULLY_GRADE = 0.18
GULLY_SPAN_M = 60.0        # the fall is measured over this length of channel
GULLY_REACH = (14.0, 5.0)
WALL_DEG = 46.0
WALL_M = 30.0
WALL_UP_M = 25.0
WALL_MIN_M2 = 40.0
CANOPY_M = 2.0
CANOPY_CAP_M = 60.0        # taller "canopy" is a bridge deck or a wire: not surveyed
COVER_MIN = 0.45
ROUND_M = 7.0
NDVI_MIN = 0.12            # the imagery's brown line: dry grass and dead brush are under it
NDVI_GREEN = 0.22
BANK_M = 8.0
BANK_UP_M, BANK_LINK_M = 5.0, 25.0
BARE_NDVI = 0.02
SHADE_M = 16.0
BLIND_M = 15.0
REDWOOD_M = 25.0
SHORE_UP_M = 2.0           # ground lower than this over the sea is beach
SHORE_M = 25.0
MIN_PATCH_M2 = 400.0
HOLE_M2 = 600.0
PEBBLE_M = 0.5             # pebbles beside the water of a creek
BUILDING_M = 4.0

DEFAULTS = {"cover_min": COVER_MIN, "ndvi_min": NDVI_MIN, "ndvi_green": NDVI_GREEN,
            "redwood_m": REDWOOD_M, "plants": True}
TREE_FLOORS = frozenset({"forest_floor", "oak_floor", "pine_floor", "redwood_floor"})
PLANT_FLOORS = TREE_FLOORS | {"scrub", "sage_scrub", "chaparral", "creek_fringe", "water_edge", SURFACE}
# ground that is not a canyon's: the sea shore, fields, and hard surfaces
NEVER = frozenset({"crop", "asphalt", "gravel"})
BLOCK = 1024


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
def validate(output) -> None:
    """Raise ValueError for a wrong output.lush_canyons (profile load, not the
    end of a long build)."""
    v = (output or {}).get("lush_canyons") if isinstance(output, dict) else None
    if v is None or isinstance(v, bool):
        return
    if not isinstance(v, dict):
        raise ValueError(f"output.lush_canyons must be true, false or a dict of settings, not {v!r}")
    for k, x in v.items():
        where = f"output.lush_canyons.{k}"
        if k in ("enabled", "plants"):
            if not isinstance(x, bool):
                raise ValueError(f"{where} must be true or false, not {x!r}")
        elif k not in DEFAULTS:
            raise ValueError(f"{where} is not a setting (known: "
                             f"{', '.join(sorted([*DEFAULTS, 'enabled']))})")
        elif isinstance(x, bool) or not isinstance(x, (int, float)) or not np.isfinite(x) \
                or x < 0 or (k != "redwood_m" and x > 1):
            raise ValueError(f"{where} must be a number "
                             + ("of 0 or more" if k == "redwood_m" else "from 0 to 1") + f", not {x!r}")


def settings(output) -> dict | None:
    """The numbers of output.lush_canyons over DEFAULTS; None when it is off."""
    validate(output)
    v = (output or {}).get("lush_canyons", True)
    if v is None or v is True:
        return dict(DEFAULTS)
    if v is False or v.get("enabled", True) is False:
        return None
    return {**DEFAULTS, **{k: x for k, x in v.items() if k != "enabled"}}


# --------------------------------------------------------------------------- #
# the zone
# --------------------------------------------------------------------------- #
def _cover(canopy: str, area: TerrainArea, r0: int, r1: int, c0: int, c1: int):
    """(share of the surveyed raster cells at CANOPY_M or taller, tallest m) per
    terrain cell of the window; NaN and 0 where the lidar saw nothing. None
    when the raster cannot be read."""
    import rasterio
    from rasterio.windows import from_bounds
    from .lidar import CHM_NODATA, CHM_STEP_M
    left, _b, _r, top = area.bounds
    cell = area.cell_m
    try:
        with rasterio.open(canopy) as ds:
            k = max(1, int(round(cell / abs(ds.transform.a))))
            win = from_bounds(left + c0 * cell, top - r1 * cell, left + c1 * cell,
                              top - r0 * cell, ds.transform)
            a = ds.read(1, window=win, out_shape=((r1 - r0) * k, (c1 - c0) * k), boundless=True,
                        fill_value=CHM_NODATA)
            unseen = a == CHM_NODATA
            if ds.nodata is not None:
                unseen |= a == ds.nodata
    except Exception:
        return None
    h = a.astype("float32") * CHM_STEP_M
    unseen |= h >= CANOPY_CAP_M
    h[unseen] = 0.0
    shape = (r1 - r0, k, c1 - c0, k)
    seen = (~unseen).reshape(shape).sum(axis=(1, 3)).astype("float32")
    tall = ((h >= CANOPY_M) & ~unseen).reshape(shape).sum(axis=(1, 3))
    with np.errstate(invalid="ignore", divide="ignore"):
        share = np.where(seen > 0, tall / seen, np.nan).astype("float32")
    return share, h.reshape(shape).max(axis=(1, 3))


def _mean(a, ok, size):
    """Mean of `a` over the cells `ok` in a size x size window; NaN without any."""
    from scipy import ndimage
    n = ndimage.uniform_filter(ok.astype("float32"), size, mode="nearest")
    s = ndimage.uniform_filter(np.where(ok, a, 0).astype("float32"), size, mode="nearest")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 1e-4, s / n, np.nan)


def _drop_small(mask: np.ndarray, cells: float) -> np.ndarray:
    from scipy import ndimage
    if cells <= 1 or not mask.any():
        return mask
    lab, _n = ndimage.label(mask)
    small = np.bincount(lab.ravel()) < cells
    small[0] = False
    return mask & ~small[lab]


def lush_mask(bundle: str, area: TerrainArea, s: dict) -> np.ndarray:
    """The lush zone of a bundle on its terrain grid, uint8: FLOOR, GULLY (ground
    only), WALL_V (a rock wall beside it) or 0 (see the module doc)."""
    import rasterio
    from rasterio.windows import Window
    from scipy import ndimage
    from . import rio
    from .enfusion import BUILDINGS_PNG, DUNE_FIELD_PNG, NDVI_PNG, _forest_inputs
    from .groundedges import _png, _river_splines, _sea_level, _top_surface
    shape, cell = area.shape, float(area.cell_m)
    out, walls, steep, shut = (np.zeros(shape, bool) for _ in range(4))
    hoff = os.path.join(bundle, "handoff")
    tif = os.path.join(bundle, "heightmap.tif")
    rivers = _river_splines(bundle, area)
    if not rivers or not os.path.exists(tif):
        return out
    channel = rio.rasterize_mask([ln for ln, _k, _w in rivers], area)
    fall = np.zeros(shape, "uint8")          # of a channel cell: 1 step creek, 2 gully
    top, names = _top_surface(hoff, shape)

    def of(wanted):
        lut = np.array([n in wanted for n in names] or [False])
        return lut
    tree_l, plant_l, red_l, never_l = (of(TREE_FLOORS), of(PLANT_FLOORS), of({"redwood_floor"}), of(NEVER))
    ndvi = _png(os.path.join(hoff, NDVI_PNG), shape)
    dune = _png(os.path.join(hoff, DUNE_FIELD_PNG), shape)
    houses = _png(os.path.join(hoff, BUILDINGS_PNG), shape)
    canopy, _land = _forest_inputs(hoff)
    if canopy and not os.path.exists(canopy):
        canopy = None
    sea_level = _sea_level(bundle)
    size = 2 * max(1, int(round(ROUND_M / cell))) + 1
    reach = max(d for d, _u in REACHES)
    halo = int(np.ceil((reach + 2 * ROUND_M + SHORE_M) / cell)) + 2
    with rasterio.open(tif) as ds:
        if (ds.height, ds.width) != shape:
            return out
        for code, parts in _falls(rivers, ds).items():
            if parts:
                fall[rio.rasterize_mask(parts, area)] = code
        for r0 in range(0, shape[0], BLOCK):
            for c0 in range(0, shape[1], BLOCK):
                r1, c1 = min(shape[0], r0 + BLOCK), min(shape[1], c0 + BLOCK)
                a0, a1 = max(0, r0 - halo), min(shape[0], r1 + halo)
                b0, b1 = max(0, c0 - halo), min(shape[1], c1 + halo)
                ch = channel[a0:a1, b0:b1]
                if not ch.any():
                    continue
                w = (slice(a0, a1), slice(b0, b1))
                g = ds.read(1, window=Window(b0, a0, b1 - b0, a1 - a0)).astype("float32")
                sea = ~np.isfinite(g) | (g <= sea_level + 0.5)
                if ds.nodata is not None:
                    sea |= g == ds.nodata
                g[sea] = sea_level
                dist, (ir, ic) = ndimage.distance_transform_edt(~ch, return_indices=True)
                dist = (dist * cell).astype("float32")
                bed = ndimage.minimum_filter(g, 3)[ir, ic]
                up = g - bed
                floor = np.zeros(g.shape, bool)
                for d, u in REACHES:
                    floor |= (dist <= d) & (up <= u)
                cls = fall[a0:a1, b0:b1][ir, ic]
                in_gully = cls == 2
                for code, (d, u) in ((1, STEP_REACH), (2, GULLY_REACH)):
                    floor &= (cls != code) | ((dist <= d) & (up <= u))
                near = dist <= BANK_M
                t = top[w]
                cov = _cover(canopy, area, a0, a1, b0, b1) if canopy else None
                open_ground = np.ones(g.shape, bool)
                nd = ndvi[w] if ndvi is not None else np.zeros(g.shape, "uint8")
                known = nd > 0
                nv = _mean((nd.astype("float32") - 1.0) / 127.0 - 1.0, known, size)
                not_brown = ~np.isfinite(nv) | (nv >= s["ndvi_min"])
                green = np.isfinite(nv) & (nv >= s["ndvi_green"])
                # what the maps alone say (no lidar there)
                blind = np.where(np.isfinite(nv), green & plant_l[t] & (dist <= 2 * BLIND_M),
                                 tree_l[t] & (dist <= BLIND_M))
                if cov is not None:
                    seen = np.isfinite(cov[0])
                    share = _mean(np.nan_to_num(cov[0]), seen, size)
                    surveyed = np.isfinite(share)
                    share = np.nan_to_num(share)
                    closed = share >= s["cover_min"]
                    open_ground = surveyed & (share < 0.5 * s["cover_min"]) | ~surveyed
                    lush = closed & (not_brown | (dist <= SHADE_M))
                    lush |= near & ((share >= 0.5 * s["cover_min"]) & not_brown | green & (share > 0.05))
                    lush = np.where(surveyed, lush, blind)
                else:
                    lush = blind
                lush &= floor & ~sea & ~never_l[t]
                if lush.any():
                    lush |= near & floor & (up <= BANK_UP_M) & ~in_gully \
                        & ~(np.isfinite(nv) & (nv < BARE_NDVI) & open_ground) \
                        & (ndimage.distance_transform_edt(~lush) * cell <= BANK_LINK_M)
                lush &= ~(red_l[t] & (dist > s["redwood_m"]))
                low = sea | (g <= sea_level + SHORE_UP_M)
                if sea.any():
                    lush &= ndimage.distance_transform_edt(~sea) * cell > SHORE_M
                never = low | never_l[t]
                if dune is not None:
                    never |= dune[w] >= 128
                lush &= ~never
                if houses is not None and (houses[w] >= 128).any():
                    lush &= ndimage.distance_transform_edt(houses[w] < 128) * cell > BUILDING_M
                i = (slice(r0 - a0, r1 - a0), slice(c0 - b0, c1 - b0))
                out[r0:r1, c0:c1] = lush[i]
                shut[r0:r1, c0:c1] = never[i]
                # the rock walls beside a wet stretch: steep ground near a channel
                # with lush ground around it
                gy, gx = np.gradient(g, cell)
                wall = (np.hypot(gx, gy) >= np.tan(np.radians(WALL_DEG))) & (dist <= WALL_M) \
                    & (up <= WALL_UP_M) & ~never & ~in_gully
                if wall.any() and lush.any():
                    wall &= ndimage.distance_transform_edt(~lush) * cell <= ROUND_M
                    walls[r0:r1, c0:c1] = wall[i]
                steep[r0:r1, c0:c1] = in_gully[i]
    # close the small gaps (a fallen crown, a pool), drop the crumbs
    per_m2 = 1.0 / (cell * cell)
    out |= ndimage.binary_closing(out, np.ones((3, 3), bool))
    holes = ~out
    filled = out | (holes & ~_drop_small(holes, HOLE_M2 * per_m2))
    if houses is not None:
        filled &= out | (houses < 128)
    filled &= ~shut
    out = _drop_small(filled, MIN_PATCH_M2 * per_m2)
    codes = np.where(out, np.where(steep, GULLY, FLOOR), 0).astype("uint8")
    codes[_drop_small(walls, WALL_MIN_M2 * per_m2)] = WALL_V
    return codes


def _falls(rivers: list, ds) -> dict:
    """{1: the stretches of the creeks that fall over STEP_GRADE, 2: over
    GULLY_GRADE}, as lines, the fall taken over GULLY_SPAN_M; `ds` is the open
    heightmap. Rivers are never either."""
    import shapely
    from shapely.geometry import LineString
    out = {1: [], 2: []}
    inv = ~ds.transform
    for line, kind, _w in rivers:
        if kind != "stream" or line.length < 1.0:
            continue
        n = max(2, int(line.length // 10.0) + 1)
        at = np.linspace(0.0, line.length, n)
        xy = shapely.get_coordinates(shapely.line_interpolate_point(line, at))
        z = _heights(ds, inv, xy)
        half = GULLY_SPAN_M / 2
        lo, hi = np.maximum(at - half, 0.0), np.minimum(at + half, line.length)
        fall = np.abs(np.interp(hi, at, z) - np.interp(lo, at, z)) / np.maximum(hi - lo, 1e-6)
        code = (fall > STEP_GRADE).astype(int) + (fall > GULLY_GRADE)
        for j in np.nonzero(np.minimum(code[:-1], code[1:]))[0]:
            out[int(min(code[j], code[j + 1]))].append(LineString([xy[j], xy[j + 1]]))
    return out


def _heights(ds, inv, xy: np.ndarray) -> np.ndarray:
    """The raster's heights at map points, nearest cell, read as one window."""
    from rasterio.windows import Window
    c, r = inv * (xy[:, 0], xy[:, 1])
    c = np.clip(np.asarray(c).astype(int), 0, ds.width - 1)
    r = np.clip(np.asarray(r).astype(int), 0, ds.height - 1)
    a = ds.read(1, window=Window(int(c.min()), int(r.min()), int(np.ptp(c)) + 1, int(np.ptp(r)) + 1))
    z = a[r - r.min(), c - c.min()].astype("float64")
    ok = np.isfinite(z)
    return np.where(ok, z, z[ok].min() if ok.any() else 0.0)


# --------------------------------------------------------------------------- #
# the ground: handoff/lush_mask.png and the paint
# --------------------------------------------------------------------------- #
def write_lush_ground(bundle: str, area: TerrainArea, output: dict | None) -> dict:
    """Find the zone of a bundle and paint it: handoff/lush_mask.png,
    lush_canyons.json (what the plant step needs again), the canyon_floor and
    canyon_wall layers, and the pebble riverbed drawn in to the water. The last
    paint step of a build, after the edge layers. Switched off, or with no zone,
    an earlier build's is taken out. Returns the hectares ({} without a zone)."""
    from PIL import Image
    from .enfusion import SURFACE_GRAY
    from .groundedges import _insert_at, _png, _top_surface
    hoff = os.path.join(bundle, "handoff")
    layers_json = os.path.join(hoff, "surface_layers.json")
    s = settings(output)
    if not os.path.exists(layers_json):
        return {}
    codes = lush_mask(bundle, area, s) if s is not None else np.zeros(area.shape, "uint8")
    from .cypress import read_zone as cypress_zone
    rows, under = cypress_zone(bundle, area.shape)
    if rows:                       # a cypress row stays one down to the creek
        codes[under] = 0
    with open(layers_json) as f:
        doc = json.load(f)
    layers = [lyr for lyr in doc.get("layers", []) if lyr.get("surface") not in SURFACES]
    if not codes.any():
        for name in (MASK_PNG, SETTINGS_FILE, *(f"surface_{n}.png" for n in SURFACES)):
            if os.path.exists(os.path.join(hoff, name)):
                os.remove(os.path.join(hoff, name))
        if len(layers) != len(doc.get("layers", [])):
            _save_layers(layers_json, doc, layers)
        return {}
    top, names = _top_surface(hoff, area.shape)
    red = np.array([n == "redwood_floor" for n in names])[top]
    coded = np.where(red & (codes > 0), codes + 1, codes).astype("uint8")     # +1: mapped redwood
    Image.fromarray(coded, mode="L").save(os.path.join(hoff, MASK_PNG))
    with open(os.path.join(hoff, SETTINGS_FILE), "w") as f:
        json.dump(s, f, indent=2)
    materials = (output or {}).get("surface_materials") or {}
    for name, mask in ((SURFACE, (codes == FLOOR) | (codes == GULLY)), (WALL, codes == WALL_V)):
        if not mask.any():
            if os.path.exists(os.path.join(hoff, f"surface_{name}.png")):
                os.remove(os.path.join(hoff, f"surface_{name}.png"))
            continue
        Image.fromarray(np.where(mask, 255, 0).astype("uint8"), mode="L").save(
            os.path.join(hoff, f"surface_{name}.png"))
        layers.insert(_insert_at(layers, name), {
            "order": 0, "surface": name, "mask": f"surface_{name}.png",
            "gray": SURFACE_GRAY.get(name, 120), "material_prefab": str(materials.get(name) or "")})
    # the pebbles: only the water's own bed and PEBBLE_M beside it
    bed_png = os.path.join(hoff, "surface_riverbed.png")
    bed = _png(bed_png, area.shape)
    gone = 0
    if bed is not None:
        from .canyonplants import _Creek
        r, c = np.nonzero((bed >= 128) & (codes > 0))
        if len(r):
            x = (c + 0.5) * area.cell_m
            z = (area.rows - r - 0.5) * area.cell_m
            off = _Creek(bundle, area).water(x, z) > PEBBLE_M
            gone = int(off.sum())
            if gone:
                bed = bed.copy()
                bed[r[off], c[off]] = 0
                Image.fromarray(bed, mode="L").save(bed_png)
    _save_layers(layers_json, doc, layers)
    ha = area.cell_m ** 2 / 1e4
    rep = {"floor_ha": round(float((codes == FLOOR).sum()) * ha, 2),
           "gully_ha": round(float((codes == GULLY).sum()) * ha, 2),
           "wall_ha": round(float((codes == WALL_V).sum()) * ha, 2),
           "riverbed_to_green_ha": round(gone * ha, 2)}
    print(f"  canyons: {rep['floor_ha']:g} ha of lush canyon floor, {rep['gully_ha']:g} ha of fern "
          f"gullies, {rep['wall_ha']:g} ha of rock walls")
    return rep


def _save_layers(path: str, doc: dict, layers: list) -> None:
    for i, lyr in enumerate(layers):
        lyr["order"] = i
    doc["layers"] = layers
    with open(path, "w") as f:
        json.dump(doc, f, indent=2)


# --------------------------------------------------------------------------- #
# the plants: objects/canyon.csv
# --------------------------------------------------------------------------- #
def read_zone(bundle: str) -> tuple:
    """(codes, mapped-redwood cells) of handoff/lush_mask.png as the build left
    it, or (None, None); also when the profile asked for paint only."""
    hoff = os.path.join(bundle, "handoff")
    path = os.path.join(hoff, MASK_PNG)
    if not os.path.exists(path):
        return None, None
    try:
        with open(os.path.join(hoff, SETTINGS_FILE)) as f:
            if json.load(f).get("plants") is False:
                return None, None
    except (OSError, ValueError):
        pass
    from . import rio
    with rio.open_png(path) as im:
        a = np.asarray(im.convert("L"))
    red = (a == FLOOR + 1) | (a == GULLY + 1) | (a == WALL_V + 1)
    return np.where(red, a - 1, a).astype("uint8"), red


def planted(codes: np.ndarray) -> np.ndarray:
    """The cells canyon.csv plants: no forest generator, lone tree or bush goes
    there."""
    return (codes == FLOOR) | (codes == WALL_V)


def zone_shape(codes: np.ndarray, cell_m: float):
    """planted() as one polygon in local metres; None when it is empty."""
    import shapely
    from rasterio.features import shapes
    from rasterio.transform import from_origin
    from shapely.geometry import shape
    m = planted(codes)
    if not m.any():
        return None
    t = from_origin(0.0, codes.shape[0] * cell_m, cell_m, cell_m)
    return shapely.unary_union([shape(g) for g, _v in shapes(m.astype("uint8"), mask=m, transform=t)])


def write_canyon_plants(bundle: str, area: TerrainArea, codes=None, redwood=None,
                        canopy: str | None = None) -> dict:
    """objects/canyon.csv for the bundle's zone (canyonplants.place), and the
    bushes of scrub.csv inside it taken out. No zone: an earlier build's file is
    removed. Returns the counts ({} without a zone)."""
    from . import canyonplants as cp
    odir = os.path.join(bundle, "objects")
    path = os.path.join(odir, cp.CSV_FILE)
    if codes is None:
        codes, redwood = read_zone(bundle)
    if codes is None or not planted(codes).any() or codes.shape != area.shape:
        if os.path.exists(path):
            os.remove(path)
        return {}
    rows, rep = cp.place(bundle, area, codes, canopy=canopy, redwood=redwood)
    from .bundle_trees import _read_rows
    from .objects import _write_if_changed, write_object_csv
    os.makedirs(odir, exist_ok=True)
    _write_if_changed(path, cp.csv_text(rows))
    scrub = os.path.join(odir, "scrub.csv")
    if os.path.exists(scrub):
        bushes = _read_rows(scrub)
        on = cp._at(planted(codes), area, np.array([b["x"] for b in bushes], float),
                    np.array([b["z"] for b in bushes], float)) if bushes else np.zeros(0, bool)
        if on.any():
            write_object_csv([b for b, o in zip(bushes, on) if not o], scrub)
            rep["bushes_removed"] = int(on.sum())
    k = rep["by_kind"]
    print(f"  canyons: {rep['pieces']:,} plants, logs and rocks in canyon.csv "
          f"({k.get('canopy', 0):,} trees, {rep['trees_per_ha']:g} per ha)")
    return rep
