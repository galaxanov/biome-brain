"""Closed shrub cover where a lidar canopy shows it (profile output.brush).

The hills of a dry coast are covered by waist-high scrub that all but closes,
with gaps of grass and rock. On the Bixby slopes the lidar sees shrub (0.5-5 m
tall) on 88 % of the mapped scrub; one bush every 9 m covered 12 % of it, and
a cap on the count made it thinner still on a bigger map. Three rules close
that gap, on any map with a lidar canopy raster (sources.canopy):

  1. ground (regrid_biomes). Mapped scrub where the lidar sees no shrub is a
     gap: it becomes the profile's grass, which the satellite photo then makes
     green, gold or bare. Grass that is really shrub head to head becomes the
     scrub beside it. Both over GROUND_MEAN_M, in patches, so no speckle.
  2. low shrub and all between the bushes is ground cover of the scrub
     material (BB_SageScrub_01): no entities, nothing for a server.
  3. shrub that stands `min_height_m` (0.75 m) tall or taller, on the mean
     under a crown, takes bushes, as few as cover it. Each crown goes where
     the most uncovered shrub lies under it. Mounds 7 m wide do it with about
     170 bushes per ha where 150 half-size ones gave a quarter of the cover.

No count is capped: the crown width sets the spacing. What a place gets does
not depend on the window (ties break on a lattice of the raster's own pixels).

Model and size follow the canopy height under the crown; which of the models
that fit follows the photo: greener shrub takes the willow mound, greyer and
browner shrub the juniper and dwarf birch mats. The mounds are 4-7 m wide, so
on a slope they must lean with it: the importer tilts every PLACEHOLDER_BRUSH
row to the live ground (BB_Features.c, BrushAngles). `dy` (the row's 9th
number, under the ground: negative) is the sink that brings the model down to
the height of the canopy.
"""

from __future__ import annotations

import math

import numpy as np

SHRUB_MIN_M = 0.5          # canopy from here is shrub (the canopy comes in 0.5 m steps)
MIN_HEIGHT_M = 0.75        # least mean canopy height under a bush (below: ground cover)
MAX_HEIGHT_M = 5.0         # taller canopy is trees
TREE_CLEAR_M = 2.0         # the skirt of a tree crown is not shrub
SMOOTH_M = 1.0

# Crown passes: radius (m), share of the crown's disc that must be shrub, and
# share of that shrub no earlier crown covers. Wide crowns three times over,
# each in the holes the last left. Smaller bushes in what is left are the dear
# ones: on the Bixby scrub 2.2 m crowns would add 2 % of cover for 10 % more
# entities, so that is left to the ground cover.
# The fourth pass (off) covers 10 % more of the shrub for 23 % more bushes.
PASSES = ((3.4, 0.70, 0.50), (3.4, 0.65, 0.45), (3.4, 0.60, 0.40), (3.4, 0.60, 0.35))
PASS_COUNT = 3
SPACING = 1.5              # crowns of one pass at least this many radii apart
COVER = 0.95               # share of the radius that counts as covered
CLEAR_SHARE = 1.0          # a crown's middle this many radii off roads, houses, water

# The models (Arma Reforger 1.x bushes: the darkest, densest and widest ones),
# the width their leaves close when seen from above, sunk as they are, and
# their height at scale 1. Measured on the meshes: the .xob boxes are up to
# 30 % wider (a few twigs), and bushes sized by them left a third of the
# ground under each crown open.
#   key -> (prefab, width m, height m, most of its height that may be sunk)
MODELS = {
    # spreading juniper: a grey-green mat with fine leaves, closed to the ground
    "brush_mat": ("{A43BE7E364B5CD67}Prefabs/Vegetation/Bush/b_juniperus_communis_2w.et",
                  3.70, 1.76, 0.45),
    # dwarf birch, dense: a flat brown-green mat
    "brush_low": ("{B9D966CCC7F6DF22}Prefabs/Vegetation/Bush/Betula_Nana/b_betula_nana_1d.et",
                  3.42, 0.95, 0.30),
    # wide grey willow: a dark green mound
    "brush_mound": ("{23C0BE9D80929DBD}Prefabs/Vegetation/Bush/b_salix_cinerea_1w.et",
                    5.20, 2.73, 0.50),
    # grey willow: a tall round bush for chaparral over head height
    "brush_tall": ("{BA785041AC632123}Prefabs/Vegetation/Bush/b_salix_cinerea_1.et",
                   4.40, 3.63, 0.35),
}
PREFIX = "PLACEHOLDER_BRUSH_"
KEYS = tuple(MODELS)
# Share of each model by the canopy height under the crown (m), interpolated,
# for shrub the photo shows grey-brown and for green shrub.
HEIGHTS = (0.8, 1.5, 2.2, 3.0, 4.0)
SHARES_GREY = {"brush_mat": (0.55, 0.60, 0.50, 0.30, 0.10), "brush_low": (0.40, 0.25, 0.10, 0.0, 0.0),
               "brush_mound": (0.05, 0.15, 0.40, 0.55, 0.30), "brush_tall": (0.0, 0.0, 0.0, 0.15, 0.60)}
SHARES_GREEN = {"brush_mat": (0.35, 0.25, 0.15, 0.05, 0.05), "brush_low": (0.05, 0.0, 0.0, 0.0, 0.0),
                "brush_mound": (0.60, 0.75, 0.85, 0.75, 0.30), "brush_tall": (0.0, 0.0, 0.0, 0.20, 0.65)}
# the photo's green over red, from grey-brown to green. The leaves of the birch
# have 0.94, the juniper 1.00, the willow 1.13; the shrub of the Bixby photo 1.14
GREEN_RATIO = (0.98, 1.14)
WIDTH_JITTER = (0.88, 1.14)
SCALE_LIMITS = (0.45, 2.0)
TOP_OVER_MEAN = 1.2        # a bush's top over the mean canopy height under it
SINK_MIN = 0.08            # every bush sits this share of its height in the ground

# Rule 1, the ground.
GROUND_MEAN_M = 10.0       # shrub shares are means over a square this wide
GAP_SHRUB_MAX = 0.35       # scrub with less shrub (0.5-5 m) than this is a gap
BRUSH_HEIGHT_M = 1.0       # grass with this share of shrub this tall or taller is brush
BRUSH_TALL_MIN = 0.50
TREE_SHARE_MAX = 0.10      # cells with more tree canopy than this are left alone
GAP_MIN_M2 = 150.0
BRUSH_MIN_M2 = 300.0

BLOCK_PX = 1024            # the canopy is worked in blocks this wide...
HALO_M = 56.0              # ...with a margin past every pass's reach
_LATTICE = 256


def brush_settings(output) -> dict | None:
    """output.brush: on by default (it needs a lidar canopy, the caller looks);
    false turns it off; a dict changes `min_height_m` (0.5-5), `passes` (how many
    of PASSES, 1-4: more bushes, more cover), `gaps` and `grass_brush` (rule 1's
    halves, true or false). ValueError for anything else."""
    raw = output.get("brush") if isinstance(output, dict) else None
    out = {"min_height_m": MIN_HEIGHT_M, "passes": PASS_COUNT, "gaps": True, "grass_brush": True}
    if raw is None or raw is True:
        return out
    if raw is False:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"true, false or a block of settings, not {raw!r}")
    unknown = set(raw) - set(out) - {"enabled"}
    if unknown:
        raise ValueError(f"unknown setting {sorted(unknown)[0]!r} (enabled, {', '.join(out)})")
    for key in ("enabled", "gaps", "grass_brush"):
        v = raw.get(key, True)
        if not isinstance(v, bool):
            raise ValueError(f"{key}: true or false, not {v!r}")
        if key != "enabled":
            out[key] = v
    p = raw.get("passes", PASS_COUNT)
    if isinstance(p, bool) or not isinstance(p, int) or not 1 <= p <= len(PASSES):
        raise ValueError(f"passes: a whole number, 1 to {len(PASSES)}, not {p!r}")
    out["passes"] = p
    h = raw.get("min_height_m", MIN_HEIGHT_M)
    if isinstance(h, bool) or not isinstance(h, (int, float)) or not 0.5 <= h < MAX_HEIGHT_M:
        raise ValueError(f"min_height_m: 0.5 to {MAX_HEIGHT_M:g} (m), not {h!r}")
    out["min_height_m"] = float(h)
    return out if raw.get("enabled", True) else None


def settings_for(profile) -> dict | None:
    """The brush settings of a profile with a lidar canopy on disk, else None."""
    from .enfusion import canopy_path
    if profile is None or canopy_path(profile) is None:
        return None
    return brush_settings(getattr(profile, "output", None))


# --------------------------------------------------------------------------- #
# 1. the ground
# --------------------------------------------------------------------------- #
def _patches(mask, min_cells):
    from scipy import ndimage
    lab, n = ndimage.label(mask, np.ones((3, 3), bool))
    if not n:
        return mask
    size = np.bincount(lab.ravel())
    size[0] = 0
    return size[lab] >= min_cells


def ground_shares(chm_path, area):
    """(shrub of 0.5-5 m, shrub of 1-5 m, trees) as shares of a
    GROUND_MEAN_M square round each cell; NaN where the lidar did not look."""
    from .imagery import _nan_mean, lidar_shrub_grid
    over = [lidar_shrub_grid(chm_path, area, shrub_min_m=h)[1]
            for h in (SHRUB_MIN_M, BRUSH_HEIGHT_M, MAX_HEIGHT_M)]
    k = max(1, int(round(GROUND_MEAN_M / area.cell_m)) | 1)
    any_, tall, tree = (_nan_mean(a, k) for a in over)
    return any_ - tree, tall - tree, tree


def regrid_biomes(biome_id, area, profile, *, shares=None):
    """Rule 1 on the biome grid: (new biome_id, {"gap_ha", "brush_ha"}). The
    grid comes back as it is without a lidar canopy or with output.brush off.
    Gaps become sources.imagery.open_scrub_to, or the map's most widespread
    dry grass biome; brush in the grass becomes the nearest scrub biome."""
    from .enfusion import forest_type_for, is_wet_grass
    cfg = settings_for(profile)
    if cfg is None or biome_id is None:
        return biome_id, {}
    specs = profile.biomes
    scrub = [b.code for b in specs if forest_type_for(b) == "scrub"]
    grass = [b for b in specs if getattr(b, "kind", None) == "grass" and not is_wet_grass(b)]
    on_scrub = np.isin(biome_id, scrub)
    if not scrub or not grass or not on_scrub.any():
        return biome_id, {}
    if shares is None:
        from .enfusion import canopy_path
        try:
            shares = ground_shares(canopy_path(profile), area)
        except Exception as e:                         # a broken raster: the map as it is
            print(f"  WARNING: lidar canopy unreadable for the brush rules ({type(e).__name__}: {e})")
            return biome_id, {}
    shrub, tall, tree = shares
    cell2 = float(area.cell_m) ** 2
    open_ = np.isfinite(shrub) & (np.nan_to_num(tree) < TREE_SHARE_MAX)
    out, rep = biome_id, {}
    gap = np.zeros(biome_id.shape, bool)
    if cfg["gaps"]:
        img = (getattr(profile, "sources", None) or {}).get("imagery") or {}
        to = next((b.code for b in specs if b.key == img.get("open_scrub_to")), None)
        if to is None:
            count = np.bincount(biome_id.ravel(), minlength=max(b.code for b in specs) + 1)
            to = max(grass, key=lambda b: count[b.code]).code
        with np.errstate(invalid="ignore"):
            gap = _patches(on_scrub & open_ & (shrub < GAP_SHRUB_MAX), GAP_MIN_M2 / cell2)
    brush = np.zeros(biome_id.shape, bool)
    if cfg["grass_brush"]:
        on_grass = np.isin(biome_id, [b.code for b in grass])
        # hand-drawn dune fields decide their own ground
        from .profile import dune_fields
        fields = dune_fields(getattr(profile, "output", None))
        if fields:
            from rasterio.features import rasterize
            on_grass &= rasterize([({"type": "Polygon", "coordinates": [f["polygon"] + f["polygon"][:1]]}, 1)
                                   for f in fields], out_shape=biome_id.shape,
                                  transform=area.transform) == 0
        with np.errstate(invalid="ignore"):
            brush = _patches(on_grass & open_ & (tall >= BRUSH_TALL_MIN), BRUSH_MIN_M2 / cell2)
    if gap.any() or brush.any():
        out = biome_id.copy()
        if brush.any():
            from scipy import ndimage
            idx = ndimage.distance_transform_edt(~on_scrub, return_distances=False,
                                                 return_indices=True)
            out[brush] = biome_id[idx[0][brush], idx[1][brush]]
        if gap.any():
            out[gap] = to
    rep = {"gap_ha": round(float(gap.sum()) * cell2 / 1e4, 2),
           "brush_ha": round(float(brush.sum()) * cell2 / 1e4, 2)}
    return out, rep


# --------------------------------------------------------------------------- #
# 3. the bushes
# --------------------------------------------------------------------------- #
def _disc(r_px):
    k = int(np.ceil(r_px))
    y, x = np.ogrid[-k:k + 1, -k:k + 1]
    return (x * x + y * y <= r_px * r_px).astype("float32")


def _count(mask, disc):
    """Pixels of `mask` under the disc at every pixel (whole numbers, so a
    block's edge cannot change a tie)."""
    from scipy.signal import fftconvolve
    return np.rint(fftconvolve(mask.astype("float32"), disc, mode="same")).astype("int32")


def _pick(score, spacing_px):
    """Pixels whose score no other within spacing_px beats (score <= 0: none)."""
    from scipy import ndimage
    from scipy.spatial import cKDTree
    peak = (score > 0) & (score == ndimage.maximum_filter(score, size=3))
    rr, cc = np.nonzero(peak)
    if not len(rr):
        return rr, cc
    s = score[rr, cc]
    tree = cKDTree(np.c_[rr, cc])
    pairs = tree.query_pairs(spacing_px, output_type="ndarray")
    lost = np.zeros(len(rr), bool)
    if len(pairs):
        a, b = pairs[:, 0], pairs[:, 1]
        lost[np.where(s[a] < s[b], a, b)] = True
    return rr[~lost], cc[~lost]


def crown_spots(chm_path, area, ground, *, clear_m=None, min_height_m=MIN_HEIGHT_M,
                passes=PASSES[:PASS_COUNT], block_px=BLOCK_PX):
    """Crowns over the shrub of a lidar canopy raster (lidar.canopy_height) on
    the cells of `ground` (bool, terrain grid). `clear_m`: metres from each cell
    to the nearest ground that stays clear (None: none near). Returns
    (spots, seen, stats): spots a dict of arrays x, z (local metres), radius,
    height (mean canopy under the crown, m); seen the terrain cells the raster
    surveys; stats {"shrub_m2": the lidar's shrub on the ground, "covered_m2":
    of it under a crown}."""
    import rasterio
    from rasterio.windows import Window
    from scipy import ndimage
    from .lidar import CHM_NODATA, CHM_STEP_M
    from .stands import _mark_cells

    left, top = area.transform.c, area.transform.f
    cell = float(area.cell_m)
    right, bottom = left + area.cols * cell, top - area.rows * cell
    seen_t = np.zeros(area.shape, bool)
    empty = {k: np.zeros(0) for k in ("x", "z", "radius", "height")}
    stats = {"shrub_m2": 0.0, "covered_m2": 0.0}
    out = []
    lo = int(math.ceil(SHRUB_MIN_M / CHM_STEP_M - 1e-9))
    hi = int(math.ceil(MAX_HEIGHT_M / CHM_STEP_M - 1e-9))
    with rasterio.open(chm_path) as ds:
        if ds.crs is not None and area.crs is not None and ds.crs != area.crs:
            print(f"  note: canopy raster {chm_path} is in {ds.crs}, the map in {area.crs}: "
                  "the scrub keeps its even grid")
            return empty, seen_t, stats
        t = ds.transform
        res = abs(t.a)
        col0, col1 = (int(np.floor((left - t.c) / res + 1e-6)), int(np.ceil((right - t.c) / res - 1e-6)))
        row0, row1 = (int(np.floor((t.f - top) / res + 1e-6)), int(np.ceil((t.f - bottom) / res - 1e-6)))
        halo = int(math.ceil(HALO_M / res))
        tie = np.random.default_rng(0).permutation(_LATTICE ** 2).reshape(_LATTICE, _LATTICE)
        tree_disc = _disc(TREE_CLEAR_M / res) > 0
        for r0 in range(row0, row1, block_px):
            for c0 in range(col0, col1, block_px):
                r1, c1 = min(r0 + block_px, row1), min(c0 + block_px, col1)
                a0, a1, b0, b1 = r0 - halo, r1 + halo, c0 - halo, c1 + halo
                rows, cols = np.arange(a0, a1), np.arange(b0, b1)
                tr = np.floor((top - (t.f - (rows + 0.5) * res)) / cell).astype(int)
                tc = np.floor((t.c + (cols + 0.5) * res - left) / cell).astype(int)
                inside = ((tr >= 0) & (tr < area.rows))[:, None] & ((tc >= 0) & (tc < area.cols))[None, :]
                tr, tc = tr.clip(0, area.rows - 1), tc.clip(0, area.cols - 1)
                core = (slice(halo, halo + r1 - r0), slice(halo, halo + c1 - c0))
                a = ds.read(1, window=Window(b0, a0, b1 - b0, a1 - a0), boundless=True,
                            fill_value=CHM_NODATA)
                seen = a != CHM_NODATA
                _mark_cells(seen_t, (seen & inside)[core], tr[core[0]], tc[core[1]])
                g = ground[tr[:, None], tc[None, :]] & inside
                if not g[core].any():
                    continue
                tall = seen & (a >= hi)
                ok = seen & g
                if tall.any():
                    ok &= ~ndimage.binary_dilation(tall, tree_disc)
                shrub = ok & (a >= lo) & (a < hi)
                if not shrub.any():
                    continue
                off = None if clear_m is None else clear_m[tr[:, None], tc[None, :]]
                noise = tie[(rows % _LATTICE)[:, None], (cols % _LATTICE)[None, :]] / _LATTICE ** 2
                h_sum = np.where(shrub, a, 0).astype("float32")
                covered = np.zeros(shrub.shape, bool)
                for radius, need, free in passes:
                    disc = _disc(radius / res)
                    area_px = float(disc.sum())
                    n = _count(shrub, disc)
                    left_ = _count(shrub & ~covered, disc)
                    good = ok & (n >= need * area_px) & (left_ >= free * n)
                    if off is not None:
                        good &= off >= CLEAR_SHARE * radius
                    if good.any():
                        mean_h = _count(h_sum, disc) / np.maximum(n, 1) * CHM_STEP_M
                        good &= mean_h >= min_height_m - 1e-6
                    if not good.any():
                        continue
                    score = np.where(good, left_ + 0.15 * area_px * np.minimum(mean_h, 3.0) / 3.0
                                     + 0.12 * area_px * noise, 0.0)
                    rr, cc = _pick(score, SPACING * radius / res)
                    peak = np.zeros(shrub.shape, bool)
                    peak[rr, cc] = True
                    covered |= ndimage.distance_transform_edt(~peak) * res <= COVER * radius \
                        if len(rr) else False
                    mine = (rr >= core[0].start) & (rr < core[0].stop) & \
                        (cc >= core[1].start) & (cc < core[1].stop)
                    rr, cc = rr[mine], cc[mine]
                    out.append((t.c + (cc + b0 + 0.5) * res - left, t.f - (rr + a0 + 0.5) * res - bottom,
                                np.full(len(rr), radius), mean_h[rr, cc]))
                stats["shrub_m2"] += float(shrub[core].sum()) * res * res
                stats["covered_m2"] += float((covered & shrub)[core].sum()) * res * res
    if not out:
        return empty, seen_t, stats
    x, z, radius, height = (np.concatenate(c) for c in zip(*out))
    ok = (x >= 0) & (x < right - left) & (z >= 0) & (z < top - bottom)
    order = np.lexsort((x[ok], z[ok]))
    return ({"x": x[ok][order], "z": z[ok][order], "radius": radius[ok][order],
             "height": height[ok][order]}, seen_t, stats)


def green_share(photo, x, z, area):
    """0 (grey-brown) to 1 (green) of the satellite photo at points (local m);
    0.5 without a photo."""
    if photo is None or not len(x):
        return np.full(len(x), 0.5)
    from scipy import ndimage
    k = max(1, int(round(6.0 / area.cell_m)) | 1)
    r, g = (ndimage.uniform_filter(photo[..., i].astype("float32"), k) for i in (0, 1))
    cell = float(area.cell_m)
    col = (x / cell).astype(int).clip(0, area.cols - 1)
    row = ((area.rows * cell - z) / cell).astype(int).clip(0, area.rows - 1)
    ratio = g[row, col] / np.maximum(r[row, col], 1.0)
    return np.clip((ratio - GREEN_RATIO[0]) / (GREEN_RATIO[1] - GREEN_RATIO[0]), 0.0, 1.0)


def _world_random(x, z, area, salt):
    """Uniform numbers fixed to the place on the ground, whatever the window."""
    e = np.rint((x + area.transform.c) * 2).astype("int64").astype("uint64")
    n = np.rint((z + area.transform.f - area.rows * float(area.cell_m)) * 2).astype("int64").astype("uint64")
    with np.errstate(over="ignore"):
        h = e * np.uint64(0x9E3779B97F4A7C15) ^ n * np.uint64(0xC2B2AE3D27D4EB4F) \
            ^ np.uint64(salt) * np.uint64(0x165667B19E3779F9)
        h = (h ^ (h >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        h = (h ^ (h >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        h ^= h >> np.uint64(31)
    return (h >> np.uint64(11)).astype("float64") / 2.0 ** 53


def looks(height, radius, green, u_model, u_width):
    """(model index into KEYS, scale, sink m) of crowns of `radius` over canopy
    of the mean `height`."""
    h = np.clip(np.asarray(height, "float64"), HEIGHTS[0], HEIGHTS[-1])
    share = np.stack([(1 - green) * np.interp(h, HEIGHTS, SHARES_GREY[k])
                      + green * np.interp(h, HEIGHTS, SHARES_GREEN[k]) for k in KEYS])
    cum = np.cumsum(share, 0) / share.sum(0)
    ix = (u_model[None] > cum).sum(0).clip(0, len(KEYS) - 1)
    width = np.array([MODELS[k][1] for k in KEYS])[ix]
    tall = np.array([MODELS[k][2] for k in KEYS])[ix]
    most = np.array([MODELS[k][3] for k in KEYS])[ix]
    lo, hi = WIDTH_JITTER
    scale = np.clip(2 * radius * (lo + u_width * (hi - lo)) / width, *SCALE_LIMITS)
    top = scale * tall
    want = np.maximum(height, 0.9) * TOP_OVER_MEAN
    sink = np.clip(top - want, SINK_MIN * top, most * top)
    return ix, np.round(scale, 2), sink


def place(chm_path, area, ground, reg, *, photo=None, min_height_m=MIN_HEIGHT_M, blocked=None,
          passes=PASSES[:PASS_COUNT]):
    """The bush rows (dicts, as features writes them) over the shrub of
    `ground`, the surveyed cells and a report. `blocked`: cells the crowns
    keep clear of (roads, buildings, water)."""
    from scipy import ndimage
    clear_m = None
    if blocked is not None and blocked.any():
        # from a cell's middle to the edge of the nearest blocked cell
        clear_m = (ndimage.distance_transform_edt(~blocked).astype("float32") - 0.5) * float(area.cell_m)
    s, seen, stats = crown_spots(chm_path, area, ground, clear_m=clear_m, min_height_m=min_height_m,
                                 passes=passes)
    x, z = s["x"], s["z"]
    green = green_share(photo, x, z, area)
    u = [_world_random(x, z, area, i + 1) for i in range(3)]
    ix, scale, sink = looks(s["height"], s["radius"], green, u[0], u[1])
    cell = float(area.cell_m)
    dem = reg.get("dem")
    y = np.zeros(len(x))
    if dem is not None and len(x):
        # between the cell centres, as the Workbench terrain is
        y = ndimage.map_coordinates(np.asarray(dem, "float32"),
                                    [(area.rows * cell - z) / cell - 0.5, x / cell - 0.5],
                                    order=1, mode="nearest")
    names = [PREFIX + k[len("brush_"):].upper() for k in KEYS]
    rows = [{"prefab": names[ix[i]], "kind": "scrub", "x": float(x[i]), "z": float(z[i]),
             "y": float(y[i] - sink[i]), "dy": -float(sink[i]), "yaw": round(float(u[2][i]) * 360.0, 3),
             "scale": float(scale[i])} for i in range(len(x))]
    n = np.bincount(ix, minlength=len(KEYS)) if len(x) else np.zeros(len(KEYS), int)
    rep = {"bushes": len(x), "models": {k: int(v) for k, v in zip(KEYS, n)},
           "shrub_ha": round(stats["shrub_m2"] / 1e4, 2),
           "shrub_covered": round(stats["covered_m2"] / max(stats["shrub_m2"], 1.0), 3)}
    return rows, seen, rep


def crown_radius(prefab: str, scale: float) -> float:
    """Half the crown width of a brush row; 0 for any other row."""
    if not prefab.startswith(PREFIX):
        return 0.0
    m = MODELS.get("brush_" + prefab[len(PREFIX):].lower())
    return m[1] * scale / 2 if m else 0.0


def clear_cut_banks(bundle: str, area) -> int:
    """Take the brush rows of objects/scrub.csv off the cut bank paint (raw
    soil, nothing grows there). The paint is written after the bushes, and the
    tree step writes scrub.csv again from scrub_all.csv, so both call this.
    Returns the rows removed."""
    import json
    import os
    from .groundedges import CUT_BANK, _png
    hoff, path = os.path.join(bundle, "handoff"), os.path.join(bundle, "objects", "scrub.csv")
    layers = os.path.join(hoff, "surface_layers.json")
    if not os.path.exists(path) or not os.path.exists(layers):
        return 0
    with open(layers, encoding="utf-8") as f:
        mask = next((la.get("mask") for la in json.load(f)["layers"] if la["surface"] == CUT_BANK), None)
    bank = _png(os.path.join(hoff, mask), area.shape) if mask else None
    if bank is None:
        return 0
    from .bundle_trees import _read_rows
    from .objects import write_object_csv
    rows = _read_rows(path)
    cell = float(area.cell_m)
    at = lambda r: bank[min(max(int((area.rows * cell - r["z"]) / cell), 0), area.rows - 1),
                        min(max(int(r["x"] / cell), 0), area.cols - 1)] >= 128
    kept = [r for r in rows if not (r["prefab"].startswith(PREFIX) and at(r))]
    if len(kept) < len(rows):
        write_object_csv(kept, path)
    return len(rows) - len(kept)
