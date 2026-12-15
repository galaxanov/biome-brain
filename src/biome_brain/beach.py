"""Bright sand beaches (profile `output.beach`) and the game's sea level
(profile `terrain.ocean.sea_to_zero_m`). Both are off unless a profile sets
them; Carmel does.

Carmel Beach is white, fine sand: NAIP shows it at RGB 235-245 and NDVI
about -0.02. The coast rule of enfusion.dune_mask calls every no-biome cell
over DUNE_NDVI_MIN (-0.07) dune grass, which is right for Point Sur's grey
dune sand (NDVI about -0.16) and wrong here: 6.3 of Carmel's 7.5 ha of
"dune" was the open upper beach. With `output.beach`, the no-biome coast that
the satellite shows bare (NDVI under sand_ndvi_max) and bright (mean RGB at
least sand_bright_min, when the colours are at hand) is sand (sand_mask):
no dune grass, no dune bushes. The vegetated dunes (ice plant, cypress) stay
dune.

The same block fixes the shore of the satellite map (imagery.clean_satellite):
white sand is as bright and grey as surf, so the shore clean-up took the
beach for foam and smeared the nearest other colour over it (Carmel: brown
lobes, and a pink one from a beach towel at the foot of Ocean Avenue). With
`foam_blue_min` a bright pixel is foam only when it is bluish (B - R at least
that: Carmel foam median 16, dry sand -2); `wet_green_tol` also takes the
turquoise swash (G over B) for water; `shallow_blend_m` lets the sea floor
next to a sand shore start at the shore's own colour and reach the depth
colour at that depth, so the shallows do not meet the beach along a line.

The terrain at the waterline (shore_heights): the lidar ends at its
hydro-flattened water edge (1.14 m) and the CoNED sea floor next to it lies
near 0 m, a step of up to 1.2 m along the beach. Sea cells next to a sand
shore are raised onto a ramp falling `seam_slope` from the shore cell's
height (never by more than seam_max_raise_m, never past seam_reach_m), so the
beach runs on into the sea.

The game's ocean is at 0 m; the bundle's heights are the DEM's own (NAVD88 at
Carmel), and the land/sea split is at sea_level_m (1.0, about mean sea level
at Monterey). Without a seabed step the DEM's own sea floor between 0 and
1 m stayed above the water in the game: 13 ha of unpainted ground at
Carmel. `terrain.ocean.sea_to_zero_m: <top>` lowers the heightmap so the
sea_level_m line is at 0 m: sea cells drop by sea_level_m (and stay at
least SEA_UNDER_M under 0), land from sea_level_m to <top> drops less and
less (the beach gets a little steeper), ground over <top> keeps its height.
The bundle then records sea level 0 m (bundle_sea_level), so the satellite
clean-up and the tree step read the new heights right.
"""
from __future__ import annotations

import math

import numpy as np

BEACH_DEFAULTS = {
    "sand_ndvi_max": 0.05,      # coast cells barer than this are sand
    "sand_bright_min": 170.0,   # ...and this bright (mean RGB), when the colours are known
    "foam_blue_min": 5.0,       # satellite: a bright pixel is foam when B - R >= this
    "wet_green_tol": 15.0,      # satellite: water when B > R + 18 and B >= G - this
    "shallow_blend_m": 1.5,     # satellite: shallows start at the beach colour
    "seam_slope": 0.06,         # waterline ramp (m per m)
    "seam_max_raise_m": 1.5,    # never raise the sea floor more than this
    "seam_reach_m": 30.0,       # ...nor farther than this from the sand
    "toe_slope": 0.1,           # sand by the sea held under this slope from the water
}
SEAM_SMOOTH_M = 3.0             # the waterline ramp's raise is smoothed over this
TOE_REACH_M = 10.0              # the toe reaches this far up the sand...
TOE_MAX_LOWER_M = 0.6           # ...and lowers it by at most this
SEA_UNDER_M = 0.05              # sea cells stay at least this far under the game's ocean
LAND_OVER_M = 0.05              # an inland hollow under sea_level_m stays this far over it


def beach_settings(output) -> dict | None:
    """output.beach as settings (BEACH_DEFAULTS filled in), or None when unset
    or `enabled: false`. ValueError for a value that is not a finite number,
    or an unknown key."""
    raw = output.get("beach") if isinstance(output, dict) else None
    if raw is None or raw is False:
        return None
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"true or a dict, not {raw!r}")
    if raw.get("enabled", True) is False:
        return None
    out = dict(BEACH_DEFAULTS)
    for k, v in raw.items():
        if k == "enabled":
            continue
        if k == "props":
            out["props"] = v
            continue
        if k not in BEACH_DEFAULTS:
            raise ValueError(f"unknown key {k!r} (keys: {', '.join(BEACH_DEFAULTS)}, props)")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{k} must be a number, not {v!r}")
        if k != "sand_ndvi_max" and v < 0:
            raise ValueError(f"{k} must be 0 or more, not {v!r}")
        out[k] = float(v)
    return out


def sea_to_zero_m(profile_raw) -> float:
    """terrain.ocean.sea_to_zero_m (0 = off). ValueError for a bad value."""
    ocean = ((profile_raw or {}).get("terrain") or {}).get("ocean") or {}
    v = ocean.get("sea_to_zero_m", 0) or 0
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        raise ValueError(f"terrain.ocean.sea_to_zero_m must be a number of 0 or more, not {v!r}")
    sea = float(ocean.get("sea_level_m", 0.0))
    if v and v <= sea:
        raise ValueError(f"terrain.ocean.sea_to_zero_m ({v}) must be over sea_level_m ({sea})")
    return float(v)


def bundle_sea_level(profile_raw) -> float:
    """The sea level of the bundle's own heights: 0 when the shore step
    (shoreline.py, on by default) or sea_to_zero_m moves the sea_level_m line
    to the game's ocean, else sea_level_m."""
    from .shoreline import shoreline_settings
    if shoreline_settings((profile_raw or {}).get("output")) is not None:
        return 0.0
    if sea_to_zero_m(profile_raw):
        return 0.0
    ocean = ((profile_raw or {}).get("terrain") or {}).get("ocean") or {}
    return float(ocean.get("sea_level_m", 0.0))


def _brightness(rgb, shape):
    if rgb is None:
        return None
    a = np.asarray(rgb)
    if a.ndim != 3 or a.shape[:2] != tuple(shape):
        return None
    return a[..., :3].astype("float32").mean(-1)


def sand_mask(biome_id, reg, ndvi, cfg, rgb=None, coast_m=None, max_elev_m=None):
    """Bright bare coast (see the module text): land with no biome, not built
    up, within coast_m of the sea and under max_elev_m (enfusion's dune zone),
    NDVI under sand_ndvi_max and, with the satellite colours on the grid
    (`rgb`, HxWx3), mean RGB at least sand_bright_min. Single cells left out.
    All False without cfg or NDVI."""
    from scipy import ndimage
    from . import enfusion
    shape = biome_id.shape
    out = np.zeros(shape, bool)
    if not cfg or ndvi is None or getattr(ndvi, "shape", None) != shape:
        return out
    dc = reg.get("dist_coast_m")
    if dc is None:
        return out
    coast_m = enfusion.DUNE_MAX_COAST_M if coast_m is None else coast_m
    max_elev_m = enfusion.DUNE_MAX_ELEV_M if max_elev_m is None else max_elev_m
    m = reg["land"] & (biome_id == 0) & (dc <= coast_m)
    m &= ~enfusion.developed_mask(reg, shape)
    elev = reg.get("elev", reg.get("dem"))
    if elev is not None:
        m &= np.nan_to_num(elev, nan=1e9) < max_elev_m
    m &= np.nan_to_num(ndvi, nan=1.0) < cfg["sand_ndvi_max"]
    br = _brightness(rgb, shape)
    if br is not None:
        m &= br >= cfg["sand_bright_min"]
    return ndimage.binary_opening(m) & m if m.sum() > 1 else m


def shore_cells(land, ocean, sand):
    """Sand cells of `land` that touch the sea (8 neighbours)."""
    from scipy import ndimage
    return land & sand & ndimage.binary_dilation(ocean, structure=np.ones((3, 3), bool))


def seam_ramp(z, land, ocean, sand, cell_m, cfg, ceiling=None):
    """Sea cells next to a sand shore raised toward a ramp falling
    cfg['seam_slope'] from the nearest shore cell's height (see the module
    text): by at most seam_max_raise_m, fading out toward seam_reach_m, and
    smoothed over SEAM_SMOOTH_M, so the raised sea floor has no edge of its
    own (where the nearest land turns from sand to rock, or the raise hits
    its cap). Returns (z with the ramp, cells raised)."""
    from scipy import ndimage
    shore = shore_cells(land, ocean, sand)
    if not shore.any():
        return z, np.zeros(z.shape, bool)
    # the nearest land cell must be a shore sand cell (not a rock across a cove)
    d, idx = ndimage.distance_transform_edt(~land, return_indices=True)
    d = d * cell_m
    near_shore = shore[idx[0], idx[1]]
    edge = z[idx[0], idx[1]]
    reach = cfg["seam_reach_m"]
    ramp = edge - cfg["seam_slope"] * d
    if ceiling is not None:                   # the sea stays sea
        ramp = np.minimum(ramp, ceiling)
    want = np.clip(ramp - z, 0.0, cfg["seam_max_raise_m"])
    t = np.clip(d / max(reach, 1e-6), 0.0, 1.0)
    fade = 1.0 - t * t * (3.0 - 2.0 * t)
    r = np.where(ocean & near_shore, want * fade, 0.0).astype("float32")
    sig = SEAM_SMOOTH_M / cell_m
    oc = ocean.astype("float32")
    num = ndimage.gaussian_filter(r, sig)
    den = ndimage.gaussian_filter(oc, sig)
    rs = np.where(ocean & (den > 1e-3), num / np.maximum(den, 1e-3), 0.0)
    # the smoothing would pull the ramp down at the waterline itself (a step
    # again); keep the full ramp there, the smoothed one only spills sideways
    rs = np.maximum(rs, r)
    rs = np.minimum(rs, np.maximum(edge - z, 0.0))        # never over the shore
    up = ocean & (rs > 0.005)
    out = z.copy()
    out[up] = (z + rs)[up]
    return out, up


def to_zero(z, ocean, sea_level_m, top_m):
    """Heights with the sea_level_m line at 0 m (sea_to_zero_m): sea cells
    z - sea_level_m and at least SEA_UNDER_M under 0, land from sea_level_m
    to top_m pulled down less and less, ground over top_m kept, inland
    hollows under sea_level_m kept LAND_OVER_M over 0."""
    z = np.asarray(z, "float32")
    s, t = float(sea_level_m), float(top_m)
    w = np.clip((t - z) / (t - s), 0.0, None)
    out = np.where(z < t, z - s * np.minimum(w, 1.0), z)
    out = np.where(z < s, z - s, out)
    out = np.where(ocean, np.minimum(np.minimum(z, s) - s, -SEA_UNDER_M), out)
    out = np.where(~ocean & (out < LAND_OVER_M) & (z < s), LAND_OVER_M, out)
    return out.astype("float32")


def shore_heights(dem, land, ocean, cell_m, profile, *, biome_id=None, reg=None,
                  ndvi=None, rgb=None, log=print):
    """The heightmap's heights for a profile with output.beach and/or
    terrain.ocean.sea_to_zero_m: the move of the sea_level_m line to 0 m, then
    the waterline ramp on sand shores, held SEA_UNDER_M under the sea level. Returns (heights, report); the input
    unchanged (and an empty report) when the profile sets neither."""
    cfg = beach_settings(getattr(profile, "output", None))
    top = sea_to_zero_m(profile.raw)
    rep = {}
    z = np.asarray(dem, "float32")
    sea = 0.0
    if top:
        ocean_cfg = (profile.raw.get("terrain") or {}).get("ocean") or {}
        sea = float(ocean_cfg.get("sea_level_m", 0.0))
        z = to_zero(z, ocean, sea, top)
        rep["sea_to_zero"] = {"sea_level_m": sea, "top_m": top}
        log(f"  beach  : heights moved so {sea} m is the game's sea level (0 m), "
            f"blended up to {top} m")
        sea = 0.0
    if cfg and biome_id is not None and reg is not None:
        # the ramp in the heights the game gets, held under its sea level
        sand = sand_mask(biome_id, reg, ndvi, cfg, rgb)
        if not top:
            sea = float(((profile.raw.get("terrain") or {}).get("ocean") or {})
                        .get("sea_level_m", 0.0))
        z2, up = seam_ramp(z, land, ocean, sand, cell_m, cfg, ceiling=sea - SEA_UNDER_M)
        if up.any():
            rep["seam_cells"] = int(up.sum())
            rep["seam_mean_raise_m"] = round(float((z2 - z)[up].mean()), 3)
            log(f"  beach  : waterline ramp on {int(up.sum())} sea cells by sand "
                f"(mean raise {rep['seam_mean_raise_m']} m)")
        z = z2
        # the sand's own toe: the lidar's edge stands 0.2-0.5 m over the sea
        # (its water surface on the survey day); sand within reach of the sea
        # is held under a toe_slope line from the sea's edge, so the beach
        # runs into the water instead of ending on a small step
        if cfg.get("toe_slope", 0) > 0:
            from scipy import ndimage
            d = ndimage.distance_transform_edt(~ocean) * cell_m - 0.5 * cell_m
            toe = sea + np.maximum(cfg["toe_slope"] * d, LAND_OVER_M)
            low = land & sand & (z > toe) & (d < TOE_REACH_M)
            if low.any():
                # fully at the water, not at all TOE_REACH_M up the beach, and
                # never more than TOE_MAX_LOWER_M: a bluff by the water stays
                w = np.clip(1.0 - d / TOE_REACH_M, 0.0, 1.0)
                cut = np.minimum(z - toe, TOE_MAX_LOWER_M) * w
                rep["toe_cells"] = int(low.sum())
                rep["toe_mean_lower_m"] = round(float(cut[low].mean()), 3)
                z = np.where(low, z - cut, z).astype("float32")
    return z, rep


# --------------------------------------------------------------------------- #
# Beach props (output.beach.props): real things only, into objects/rocks.csv
# --------------------------------------------------------------------------- #
# rocks.csv is the one object file no later step rewrites (the objects step
# rewrites the others, the tree step trees.csv and scrub.csv), and the
# Workbench plugin places a named model there as it is (a PLACEHOLDER_ROCK_*
# boulder sinks ROCK_SINK_M into the ground). Sizes: bounding boxes read from
# the game's model files (bench/carmel2/streets/bbox.py); not yet looked at
# in Workbench.
#
# Stairs: the mapped beach steps (OSM highway=steps) run 13-28 m down a 5-8 m
# sand bluff, 25-30 degrees. The game's stairs are steeper: WoodenStairs_01
# drops 2.81 m over 2.96 m (from its pivot at the top, along +Z, 2.07 m wide),
# ConcreteStairs_04 6.02 m over 9.5 m. A flight goes where the ground under it
# stays within STAIR_ABOVE_M over and STAIR_BELOW_M under its line, as many
# along a mapped stair as fit; the rest of the way is the trail roads.layer
# already draws. Its yaw is the downhill bearing (+Z downhill).
STAIR_MODELS = (
    # (resource, drop m, run m)
    ("{E5B343A1918DB525}Prefabs/Structures/BuildingParts/Entry/WoodenStairs_01.et", 2.81, 2.96),
)
STAIR_ABOVE_M = 0.45      # the ground may rise this far over a step (it hides the step)
STAIR_BELOW_M = 0.7       # ...and fall this far under it (a gap under the flight)
STAIR_SEARCH_M = 0.5
STAIR_COAST_M = 120.0     # mapped steps this near the sea are beach stairs
# Driftwood: dry fallen trunks (6.3 m and 5.4 m, 0.7-0.8 m high) on the upper
# beach, lying along the shore, DRIFTWOOD_PER_KM per km of sand shore.
DRIFTWOOD = ("{E5D0C2F362F9C2DA}Prefabs/Vegetation/Tree/Debris/T_trunk_debris_04_dry.et",
             "{8B9DFCAA57982C52}Prefabs/Vegetation/Tree/Debris/T_trunk_debris_05_dry.et")
DRIFTWOOD_PER_KM = 5.0
DRIFTWOOD_BAND_M = (0.8, 2.6)     # bundle heights (over the game's sea) of the upper beach
DRIFTWOOD_CLEAR_M = 6.0           # off roads, trails and stairs
# Boulders: rough bare ground (granite, not sand) by the sea within
# BOULDER_NEAR_SAND_M of the beach: Carmel Point's rocks at the south end and
# the low outcrops at the north end. PLACEHOLDER_ROCK_A/B/C (granite beach
# stones and a boulder, prefab_mapping rock_a/b/c).
BOULDER_SPACING_M = 5.0
BOULDER_KEEP = 0.6
BOULDER_NEAR_SAND_M = 80.0
BOULDER_SEA_M = 40.0
BOULDER_RELIEF_M = 0.3
BOULDER_NDVI_MAX = 0.1
BOULDER_BRIGHT_MAX = 200.0


def _hash01(*vals) -> float:
    """A value in [0, 1) from the given numbers: the same on every run."""
    h = 2166136261
    for v in vals:
        for b in str(round(float(v), 2)).encode():
            h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    return h / 4294967296.0


def _cell(area, e, n):
    c = int((e - area.bounds[0]) / area.cell_m)
    r = int((area.bounds[3] - n) / area.cell_m)
    return r, c


def _local(area, e, n):
    return e - area.bounds[0], n - area.bounds[1]


def _sample(z, area, e, n):
    r, c = _cell(area, e, n)
    if 0 <= r < z.shape[0] and 0 <= c < z.shape[1]:
        return float(z[r, c])
    return float("nan")


def stair_rows(steps, z, area, ocean, *, models=STAIR_MODELS):
    """Stair flights along the mapped beach steps (`steps`: LineStrings in the
    grid CRS), on the ground `z` (bundle heights). Returns (rows, notes)."""
    from scipy import ndimage
    from shapely.geometry import LineString
    rows, notes = [], {"steps_lines": 0, "flights": 0, "no_fit": 0}
    if steps is None or not len(steps):
        return rows, notes
    dsea = ndimage.distance_transform_edt(~ocean) * area.cell_m
    for g in steps:
        lines = list(g.geoms) if g.geom_type == "MultiLineString" else [g]
        for ln in lines:
            if ln.length < 3.0:
                continue
            a, b = ln.coords[0], ln.coords[-1]
            if min(_sample(dsea, area, *a[:2]), _sample(dsea, area, *b[:2])) > STAIR_COAST_M:
                continue
            notes["steps_lines"] += 1
            if _sample(z, area, *a[:2]) < _sample(z, area, *b[:2]):
                ln = LineString(list(ln.coords)[::-1])
            L = ln.length
            s = np.arange(0.0, L + 1e-6, STAIR_SEARCH_M)
            pts = [ln.interpolate(v) for v in s]
            zs = np.array([_sample(z, area, p.x, p.y) for p in pts])
            if not np.isfinite(zs).all():
                continue
            placed = 0
            pos = 0.0
            while pos < L:
                best = None
                for res, drop, run in models:
                    for s0 in np.arange(pos, L - run + 1e-6, STAIR_SEARCH_M):
                        ss = np.arange(0.0, run + 1e-6, STAIR_SEARCH_M)
                        zz = np.interp(s0 + ss, s, zs)
                        dev = zz - (zz[0] - drop * ss / run)
                        if dev.max() > STAIR_ABOVE_M or dev.min() < -STAIR_BELOW_M:
                            continue
                        score = dev.max() - 0.5 * dev.min()
                        if best is None or score < best[0]:
                            best = (score, s0, res, run, float(dev.max()), float(dev.min()))
                if best is None:
                    break
                _, s0, res, run, up, down = best
                p0 = ln.interpolate(s0)
                p1 = ln.interpolate(min(s0 + 1.0, L))
                yaw = math.degrees(math.atan2(p1.x - p0.x, p1.y - p0.y)) % 360.0
                x, zl = _local(area, p0.x, p0.y)
                rows.append({"prefab": res, "kind": "beach_stairs", "x": x, "z": zl,
                             "y": _sample(z, area, p0.x, p0.y), "yaw": yaw, "scale": 1,
                             "ground_over_m": round(up, 2), "gap_under_m": round(-down, 2)})
                placed += 1
                pos = s0 + run + 0.5
            notes["flights"] += placed
            notes["no_fit"] += placed == 0
    return rows, notes


def _clear_of_lines(lines, area, shape, clear_m):
    """Cells within clear_m of `lines` (grid CRS), or None without lines."""
    if lines is None or not len(lines):
        return None
    import rasterio.features
    geoms = [g.buffer(clear_m) for g in lines if g is not None and not g.is_empty]
    if not geoms:
        return None
    return rasterio.features.rasterize(geoms, out_shape=shape, transform=area.transform,
                                       fill=0, default_value=1).astype(bool)


def driftwood_rows(sand, z, ocean, area, *, per_km=DRIFTWOOD_PER_KM, avoid=None):
    """A few drift logs on the upper beach (heights DRIFTWOOD_BAND_M over the
    game's sea, on sand, off `avoid`), one per 1/per_km km of sand shore, at
    a hashed spot of each stretch, lying along the shore."""
    from scipy import ndimage
    rows = []
    if per_km <= 0 or not sand.any():
        return rows
    lo, hi = DRIFTWOOD_BAND_M
    band = sand & (z >= lo) & (z <= hi)
    if avoid is not None:
        band &= ~avoid
    if not band.any():
        return rows
    # stretches along the shore: label the sand shore cells by position along
    # the beach (northing for a beach running north-south)
    shore = sand & ndimage.binary_dilation(ocean, iterations=3)
    rr, cc = np.nonzero(shore)
    if not len(rr):
        return rows
    # the beach runs about north-south here: its length is its rows
    length_km = len(np.unique(rr)) * area.cell_m / 1000.0
    n = max(1, int(round(length_km * per_km)))
    br, bc = np.nonzero(band)
    order = np.argsort(br, kind="stable")
    br, bc = br[order], bc[order]
    edges = np.linspace(0, len(br), n + 1).astype(int)
    gy, gx = np.gradient(z.astype("float64"))
    for i in range(n):
        a, b = edges[i], edges[i + 1]
        if b <= a:
            continue
        k = a + int(_hash01(i, br[a], bc[a]) * (b - a))
        r, c = int(br[k]), int(bc[k])
        # along the contour: perpendicular to the slope
        dzdx, dzdn = gx[r, c], -gy[r, c]
        yaw = (math.degrees(math.atan2(dzdx, dzdn)) + 90.0) % 360.0
        yaw = (yaw + (_hash01(r, c, 7) - 0.5) * 50.0) % 360.0
        e = area.bounds[0] + (c + 0.5) * area.cell_m
        nn = area.bounds[3] - (r + 0.5) * area.cell_m
        x, zl = _local(area, e, nn)
        rows.append({"prefab": DRIFTWOOD[int(_hash01(r, c, 3) * len(DRIFTWOOD))],
                     "kind": "driftwood", "x": x, "z": zl, "y": float(z[r, c]),
                     "yaw": yaw, "scale": 1})
    return rows


def boulder_rows(rock, z, area):
    """Granite beach stones on the `rock` cells: a jittered grid
    BOULDER_SPACING_M apart, BOULDER_KEEP of the spots, hashed (the same every
    run). Mostly beach stones (rock_a, rock_b), a boulder now and then."""
    rows = []
    if not rock.any():
        return rows
    cell = area.cell_m
    step = max(1, int(round(BOULDER_SPACING_M / cell)))
    rr, cc = np.nonzero(rock)
    for r, c in zip(rr, cc):
        if r % step or c % step:
            continue
        if _hash01(r, c, 1) >= BOULDER_KEEP:
            continue
        jr = r + int((_hash01(r, c, 2) - 0.5) * step)
        jc = c + int((_hash01(r, c, 4) - 0.5) * step)
        if not (0 <= jr < rock.shape[0] and 0 <= jc < rock.shape[1]) or not rock[jr, jc]:
            jr, jc = r, c
        e = area.bounds[0] + (jc + 0.5) * cell
        n = area.bounds[3] - (jr + 0.5) * cell
        x, zl = _local(area, e, n)
        u = _hash01(jr, jc, 5)
        key = "PLACEHOLDER_ROCK_A" if u < 0.45 else "PLACEHOLDER_ROCK_B" if u < 0.9 else "PLACEHOLDER_ROCK_C"
        rows.append({"prefab": key, "kind": "beach_rock", "x": x, "z": zl, "y": float(z[jr, jc]),
                     "yaw": _hash01(jr, jc, 6) * 360.0,
                     "scale": round(0.5 + 0.5 * _hash01(jr, jc, 8), 2)})
    return rows


def rock_cells(sand, z, ocean, land, area, ndvi=None, rgb=None, avoid=None):
    """Rough bare ground by the sea near the beach (see BOULDER_*): not sand,
    within BOULDER_SEA_M of the sea and BOULDER_NEAR_SAND_M of the sand,
    standing out of its surroundings (z less its 4 m Gaussian over
    BOULDER_RELIEF_M), NDVI under BOULDER_NDVI_MAX and not bright."""
    from scipy import ndimage
    if not sand.any():
        return np.zeros(z.shape, bool)
    cell = area.cell_m
    dsea = ndimage.distance_transform_edt(~ocean) * cell
    dsand = ndimage.distance_transform_edt(~sand) * cell
    zf = np.where(ocean, np.minimum(z, 0.0), z).astype("float64")
    rel = zf - ndimage.gaussian_filter(zf, 4.0 / cell)
    m = land & ~sand & (dsea <= BOULDER_SEA_M) & (dsand <= BOULDER_NEAR_SAND_M)
    m &= rel > BOULDER_RELIEF_M
    if ndvi is not None and ndvi.shape == z.shape:
        m &= np.nan_to_num(ndvi, nan=1.0) < BOULDER_NDVI_MAX
    br = _brightness(rgb, z.shape)
    if br is not None:
        m &= br < BOULDER_BRIGHT_MAX
    if avoid is not None:
        m &= ~avoid
    return m


def write_beach_props(bundle, area, profile, *, biome_id, reg, ndvi=None, rgb=None,
                      roads=None, log=print) -> dict | None:
    """The beach props of a profile with output.beach (props not false):
    stair flights on the mapped beach steps, driftwood on the upper beach,
    granite stones on the rocks by the beach, all into objects/rocks.csv; the
    river boulders of rocks.csv that lie on the open sand go. Heights from the
    bundle's heightmap.asc (river channels cut). Returns the report entry, or
    None when the profile has no beach."""
    import csv
    import os
    cfg = beach_settings(getattr(profile, "output", None))
    if not cfg:
        return None
    props = cfg.get("props", True)
    if props is False:
        props = {}
    elif not isinstance(props, dict):
        props = {"stairs": True, "driftwood_per_km": DRIFTWOOD_PER_KM, "boulders": True}
    from .objects import bundle_ground, write_object_csv
    z = bundle_ground(bundle, area)
    sand = sand_mask(biome_id, reg, ndvi, cfg, rgb)
    # all the sand the ground paint shows (the beach band and the bare coast
    # of enfusion's own rules too), so nothing stands on any painted sand
    png = os.path.join(bundle, "handoff", "surface_sand.png")
    if os.path.exists(png):
        from PIL import Image
        painted = np.asarray(Image.open(png)) > 0
        if painted.shape == sand.shape:
            sand = sand | (painted & reg["land"])
    bed = reg.get("road_bed")
    open_sand = sand & ~(bed.astype(bool) if bed is not None and bed.shape == sand.shape else False)
    odir = os.path.join(bundle, "objects")
    path = os.path.join(odir, "rocks.csv")
    old = []
    if os.path.exists(path):
        with open(path, newline="") as f:
            for row in csv.reader(f, delimiter=" ", skipinitialspace=True):
                if len(row) >= 8 and row[0]:
                    old.append({"prefab": row[0], "x": float(row[1]), "y": float(row[2]),
                                "z": float(row[3]), "yaw": float(row[4]),
                                "scale": float(row[7])})
    keep, on_sand = [], 0
    h_m = area.rows * area.cell_m
    for it in old:
        r = int((h_m - it["z"]) / area.cell_m)
        c = int(it["x"] / area.cell_m)
        if 0 <= r < sand.shape[0] and 0 <= c < sand.shape[1] and open_sand[r, c] \
                and it["prefab"].startswith("PLACEHOLDER_ROCK"):
            on_sand += 1
            continue
        keep.append(it)
    rep = {"river_rocks_off_sand": on_sand, "sand_ha": round(float(sand.sum()) * area.cell_m ** 2 / 1e4, 2)}
    new = []
    steps = None
    lines = None
    if roads is not None and len(roads):
        hw = roads["highway"].astype(str) if "highway" in roads.columns else None
        if hw is not None:
            steps = roads.geometry[hw == "steps"].tolist()
        lines = roads.geometry.tolist()
    if props.get("stairs", True):
        st, notes = stair_rows(steps, z, area, reg["ocean"])
        new += st
        rep["stairs"] = {**notes, "rows": [
            {k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()
             if k in ("x", "z", "yaw", "ground_over_m", "gap_under_m")} for s in st]}
    avoid = _clear_of_lines(lines, area, sand.shape, DRIFTWOOD_CLEAR_M)
    per_km = float(props.get("driftwood_per_km", DRIFTWOOD_PER_KM))
    dw = driftwood_rows(open_sand, z, reg["ocean"], area, per_km=per_km, avoid=avoid)
    new += dw
    rep["driftwood"] = len(dw)
    if props.get("boulders", True):
        rock = rock_cells(sand, z, reg["ocean"], reg["land"], area, ndvi, rgb,
                          avoid=_clear_of_lines(lines, area, sand.shape, 3.0))
        bo = boulder_rows(rock, z, area)
        new += bo
        rep["boulders"] = len(bo)
        rep["rock_cells"] = int(rock.sum())
    os.makedirs(odir, exist_ok=True)
    write_object_csv(keep + [{k: v for k, v in r.items()} for r in new], path)
    log(f"  beach  : {rep['sand_ha']} ha of open sand; {len([r for r in new if r['kind'] == 'beach_stairs'])} "
        f"stair flights, {rep['driftwood']} drift logs, {rep.get('boulders', 0)} granite stones; "
        f"{on_sand} river rocks taken off the sand")
    return rep
