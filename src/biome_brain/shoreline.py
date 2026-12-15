"""The shore of every map: how the land goes into the sea, and its paint
(profile `output.shoreline`, on unless it is `false`).

What was wrong. The land/sea split calls every sea-connected lidar cell up to
sea_level_m (1.0 m at Big Sur; NAVD88, about mean sea level at Monterey) sea,
and the sea-floor step then gave all of them a floor of its own, about 1.1 m
deep at the first cell (its smoothing averaged the sea alone, so the shallow
edge was pulled down). The land beside them kept its 1.0-1.2 m. The terrain
fell 2.0-2.6 m over one 2 m cell along the whole coast of the 20 km map: a
wall, with the square outline of the grid. The lidar's own beach between its
water surface (0.61 m, 1.14 m in the northern tiles) and 1.0 m was thrown away.

The rules (shore_heights):
  * The game's sea is at 0 m. The level the sea was split at (sea_level_m, or
    just over the lidar's flat water where that stands higher) goes to 0 m:
    beside the sea the ground is lowered by it, less and less up to
    sea_level + LAND_TOP_OVER_M, and from SHIFT_FULL_M to SHIFT_END_M inland.
    The zero line is then a height contour of the lidar, between cell centres,
    not the outline of cells. Roads and buildings (PROTECT_FADE_M) keep their
    heights.
  * Under the zero line the lidar's own foreshore goes on as far as the survey
    reached, then a beach profile: as steep as the beach above it
    (STEEP_REACH_M), easing to FLOOR_SLOPE_FAR seaward, and into the sea floor
    of the build (CUDEM, GEBCO shelf, the DEM's own) by FLOOR_BLEND_M. Past
    that the sea floor is the one the build had.
  * A shore as steep as a cliff (STEEP_ROCK) is rocky: the floor goes down with
    the cliff's own slope, rough, never as one even step.
  * Near the water sand is smoothed over SMOOTH_M, so one noisy cell does not
    notch the waterline.

The paint (paint_shore): the swash and the shallow sea floor off sand are
`wet_sand`, off rock `rock`; the 6 m strip of sand along every shore is only
laid where the shore is sand. All of it world-fixed noise and height limits: no
line is an offset of a mask, a tile or a polygon.

Worked in windows along the coast only, each with a margin past every reach
here, so a window build, the tiled build and any tile size give the same.
"""
from __future__ import annotations

import math

import numpy as np

LAND_TOP_OVER_M = 6.0      # ground this far over the sea level keeps its height
SHIFT_FULL_M = 40.0        # the lowering is whole this near the sea...
SHIFT_END_M = 120.0        # ...and gone this far inland
PROTECT_FADE_M = 12.0      # roads and buildings keep their height; the ground beside blends over this
PROTECT_OVER_M = 1.5       # ...but a trail on the beach itself, under this over the sea, goes down with it
LAND_OVER_M = 0.05         # low land behind the shore stays this far over the game's sea
WATER_OVER_M = 0.05        # the zero line lies this far over the lidar's flat water
WATER_REACH_M = 12.0       # sigma over which the water's level carries along the shore
SEA_UNDER_M = 0.02         # sea cells stay at least this far under 0
STEEP_REACH_M = 12.0       # the shore's steepness is read off the land this near the sea
STEEP_SMOOTH_M = 8.0
STEEP_SAND, STEEP_ROCK = 0.22, 0.50      # rise over run: sand under the first, rock over the second
FLOOR_SLOPE = (0.05, 0.60)     # least and most slope of the floor at the water
FLOOR_SLOPE_FAR = (0.033, 0.06)    # ...and farther out: sand (1:30), rock
FLOOR_EASE_M = (14.0, 4.0)     # e-folding length from the first to the second: sand, rock
FLOOR_BLEND_M = 80.0           # into the build's own sea floor by here
FLOOR_ROUGH = 0.45             # noise on a rocky floor (share of its depth)
SMOOTH_M = 2.4                 # sigma of the sand's smoothing at the waterline
SMOOTH_BAND_M = 0.7            # heights this near 0 are smoothed
SMOOTH_REACH_M = 10.0
SHALLOW_M = (3.0, 5.5)         # the painted sea floor ends between these depths, at random
WET_UP_M = 0.8                 # the swash: wet sand up to this height...
WET_NOISE_M = 0.4              # ...more or less
ROCK_SHARE = 0.5               # shores over this share of rock are painted rock
SHORE_PAINT_M = 30.0           # rock or sand at the water is decided within this of the sea
TILE = 1024
PAD_M = 260.0

DEFAULTS = {
    "top_over_m": LAND_TOP_OVER_M,
    "floor_blend_m": FLOOR_BLEND_M,
    "wet_up_m": WET_UP_M,
}


def shoreline_settings(output) -> dict | None:
    """output.shoreline as settings: the defaults when it is left out or true,
    None when it is false or `enabled: false`. ValueError for anything else
    that is not a known key with a number over 0 (wet_up_m: 0 or more)."""
    raw = output.get("shoreline") if isinstance(output, dict) else None
    if raw is False:
        return None
    if raw is None or raw is True:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"true, false or a dict, not {raw!r}")
    en = raw.get("enabled", True)
    if not isinstance(en, bool):
        raise ValueError(f"enabled must be true or false, not {en!r}")
    out = dict(DEFAULTS)
    for k, v in raw.items():
        if k == "enabled":
            continue
        if k not in DEFAULTS:
            raise ValueError(f"unknown key {k!r} (keys: enabled, {', '.join(DEFAULTS)})")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                or v < 0 or (v == 0 and k != "wet_up_m"):
            raise ValueError(f"{k} must be a number over 0, not {v!r}")
        out[k] = float(v)
    if out["floor_blend_m"] > 200:
        raise ValueError(f"floor_blend_m must be 200 or less, not {out['floor_blend_m']:g}")
    return out if en else None


def _smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _windows(ocean, cell_m: float):
    """(core, padded) row/column slices of the TILE squares whose surroundings
    hold both land and sea."""
    rows, cols = ocean.shape
    pad = int(math.ceil(PAD_M / cell_m))
    for r in range(0, rows, TILE):
        for c in range(0, cols, TILE):
            core = (slice(r, min(r + TILE, rows)), slice(c, min(c + TILE, cols)))
            wide = (slice(max(r - pad, 0), min(r + TILE + pad, rows)),
                    slice(max(c - pad, 0), min(c + TILE + pad, cols)))
            o = ocean[wide]
            if o.any() and not o.all():
                yield core, wide


def _window_heights(z, base, ocean, void, protect, cell, sea, cfg, transform, rows, cols):
    """One window of shore_heights: (heights, rock share 0-1, shallow mask)."""
    from scipy import ndimage as nd
    from .enfusion import edge_noise
    g = lambda a, m: nd.gaussian_filter(a.astype("float32"), m / cell, mode="nearest")
    land = ~ocean
    raw = z.astype("float32")
    # the lidar's water: dead flat cells, whatever height the tile wrote it at
    known = ocean & ~void
    rng = nd.maximum_filter(np.where(known, raw, 1e6), 3) - nd.minimum_filter(np.where(known, raw, 1e6), 3)
    flat = known & (rng < 0.02)
    num = g(np.where(flat, np.maximum(raw + WATER_OVER_M, sea), 0.0), WATER_REACH_M)
    den = g(flat, WATER_REACH_M)
    level = ((num + 1e-3 * sea) / (den + 1e-3)).astype("float32")       # what goes to 0 m
    h_raw = raw - level

    d_out, idx = nd.distance_transform_edt(ocean, return_indices=True)
    d_out = (d_out * cell).astype("float32")                # sea cells: metres from land
    d_in = (nd.distance_transform_edt(land) * cell).astype("float32")

    # how steep the land rises from the water, carried out to sea
    band = land & (d_in <= STEEP_REACH_M)
    rise = np.clip(h_raw / np.maximum(d_in, cell), 0.0, 2.0)
    n, w = g(np.where(band, rise, 0.0), STEEP_SMOOTH_M), g(band, STEEP_SMOOTH_M)
    steep = np.where(w > 1e-4, n / np.maximum(w, 1e-4), 0.0).astype("float32")
    steep = np.where(ocean, steep[idx[0], idx[1]], steep)
    steep = np.where(ocean, g(steep, STEEP_SMOOTH_M * 0.75), steep)
    rock = _smoothstep((steep - STEEP_SAND) / (STEEP_ROCK - STEEP_SAND)).astype("float32")

    # --- the sea floor
    d = np.maximum(d_out - 0.5 * cell, 0.25 * cell)
    s0 = np.clip(0.9 * steep, *FLOOR_SLOPE)
    far = FLOOR_SLOPE_FAR[0] + (FLOOR_SLOPE_FAR[1] - FLOOR_SLOPE_FAR[0]) * rock
    ease = FLOOR_EASE_M[0] + (FLOOR_EASE_M[1] - FLOOR_EASE_M[0]) * rock
    prof = -(far * d + np.maximum(s0 - far, 0.0) * ease * -np.expm1(-d / ease))
    rough = edge_noise(transform, rows, cols, scales_m=(9.0, 4.0), seed=41)
    prof = prof * (1.0 + FLOOR_ROUGH * rock * rough)
    least = -(2.0 * s0 * d + 0.1)                           # no deeper than this near the land
    near = prof
    fore = known & ~flat
    near = np.where(flat, np.maximum(np.minimum(prof, h_raw), least), near)
    near = np.where(fore, np.minimum(np.maximum(h_raw, least), np.where(d_out <= 8.0, 0.0, prof)), near)
    t = _smoothstep(d / cfg["floor_blend_m"])
    floor = near * (1.0 - t) + base * t
    sm = g(np.where(ocean, floor, np.minimum(h_raw, 1.0)), 1.5)        # rounds the joints
    floor = np.where(ocean & (d_out > cell * 1.5), floor + (sm - floor) * (1 - t), floor)

    # --- the land beside it
    wz = np.clip((sea + cfg["top_over_m"] - raw) / cfg["top_over_m"], 0.0, 1.0)
    wd = 1.0 - _smoothstep((d_in - SHIFT_FULL_M) / (SHIFT_END_M - SHIFT_FULL_M))
    w = wz * wd
    free = np.ones(raw.shape, "float32")
    if protect is not None:
        protect = protect & (raw > sea + PROTECT_OVER_M)
    if protect is not None and protect.any():
        free = _smoothstep((nd.distance_transform_edt(~protect) * cell - 0.5 * cell) / PROTECT_FADE_M)
        w = w * free
    ground = raw - level * w
    low = land & (d_in > 3 * cell) & (ground < LAND_OVER_M)
    ground = np.where(low, np.minimum(np.maximum(ground, LAND_OVER_M), np.maximum(raw, ground)), ground)

    h = np.where(ocean, np.minimum(floor, -SEA_UNDER_M), ground).astype("float32")
    # sand at the waterline without its single-cell notches
    k = np.clip(1.0 - np.abs(h) / SMOOTH_BAND_M, 0.0, 1.0) * (1.0 - 0.8 * rock) * free
    k *= np.clip(1.0 - np.where(ocean, d_out, d_in) / SMOOTH_REACH_M, 0.0, 1.0)
    h = h + (g(h, SMOOTH_M) - h) * np.sqrt(k)
    limit = SHALLOW_M[0] + (SHALLOW_M[1] - SHALLOW_M[0]) * (0.5 + 0.5 * edge_noise(
        transform, rows, cols, scales_m=(16.0, 6.0), seed=43))
    return h.astype("float32"), rock, ocean & (h > -limit)


def shore_heights(dem, base, ocean, void, area, *, sea_level_m: float, cfg: dict,
                  protect=None, log=print):
    """The shore (see the module text). `dem` the land heights with the lidar's
    own values on the sea cells, `void` its no-data cells, `base` the heights
    with the build's sea floor (changed in place, and returned); `protect`
    cells that keep their heights. Returns (base, shore): shore = {"rock":
    uint8 0-255 (how rocky the nearest shore is), "shallow": bool (sea floor to
    paint), "report": {...}}, or (base, None) without a shore."""
    cell = float(area.cell_m)
    if not ocean.any() or ocean.all():
        return base, None
    rock = np.zeros(ocean.shape, "uint8")
    shallow = np.zeros(ocean.shape, bool)
    changed = raised = 0
    before = None
    out = {}
    for core, wide in _windows(ocean, cell):
        h, rk, sh = _window_heights(
            dem[wide], base[wide], ocean[wide], void[wide],
            protect[wide] if protect is not None else None,
            cell, float(sea_level_m), cfg, area.transform, *wide)
        inner = tuple(slice(c.start - w.start, c.stop - w.start) for c, w in zip(core, wide))
        # the windows read `base`: keep the results until no window needs it
        out[core[0].start, core[1].start] = (core, h[inner].copy(), rk[inner], sh[inner])
        before = None
    for core, h, rk, sh in out.values():
        o = ocean[core]
        diff = np.abs(h - np.where(o, base[core], dem[core]))
        changed += int((diff > 0.01).sum())
        raised += int((o & (h > base[core] + 0.01)).sum())
        base[core] = h
        rock[core] = np.round(rk * 255)
        shallow[core] = sh
    rep = {"sea_level_m": float(sea_level_m), "changed_cells": changed, "floor_raised_cells": raised}
    log(f"  shore  : the land runs into the sea at 0 m ({changed * cell * cell / 1e4:.0f} ha reshaped "
        f"beside the water)")
    return base, {"rock": rock, "shallow": shallow, "report": rep}


NO_FLOOR_M = 12.0       # the sea's depth offshore where the build has no sea floor...
STUB_FLOOR_M = 3.0      # ...or one that is nowhere deeper than this (GEBCO's 450 m cells on a small map)
BAND_NOISE_M = 16.0     # the beach strip ends this much nearer or farther from the sea (enfusion.beach_band)
REG_SEA_M = 0.5         # reg["dem"]'s sea cells: no deeper than this (rivers do not dive into the bay)


def apply_shore(reg, area, profile, *, void, sea_level_m: float, heightmap=None, log=print):
    """The shore step of a build (`run` and bundle-full): shore_heights on the
    final heights, for a profile that does not switch it off. `heightmap` is
    the copy with the build's sea floor, or None when the build made none (then
    the DEM's own sea floor is used where it has one). Returns (heights to
    ship, report), and sets reg["dem"] to the same heights (the sea no deeper
    than REG_SEA_M) and reg["shore"] for the paint. (heightmap, None) when it
    is off; (heightmap, {}) on a map without a shore."""
    cfg = shoreline_settings(getattr(profile, "output", None))
    reg.pop("shore", None)
    if cfg is None:
        return heightmap, None
    ocean, dem = reg["ocean"], reg["dem"]
    if not ocean.any():
        return heightmap, {}
    from .beach import sea_to_zero_m
    top = sea_to_zero_m(getattr(profile, "raw", None))
    if top:
        cfg = {**cfg, "top_over_m": top - sea_level_m}
    base = np.array(dem, "float32") if heightmap is None else heightmap
    bad = ocean & ~(base < -SEA_UNDER_M)
    if np.percentile(base[ocean], 1) > -STUB_FLOOR_M:
        bad = ocean                       # a small map: the sea floor found for it is 1 m deep all over
    if bad.any():                         # a sea cell the sea-floor step left dry, or no such step
        from scipy import ndimage as nd
        z = np.where(void | ~np.isfinite(dem), 1e6, dem).astype("float32")
        flat = (nd.maximum_filter(z, 3) - nd.minimum_filter(z, 3)) < 0.02
        surveyed = ~flat & ~void & (dem < sea_level_m - 1.0)          # the DEM's own sea floor
        shelf = (nd.distance_transform_edt(ocean) * area.cell_m).astype("float32")
        shelf = -NO_FLOOR_M * -np.expm1(-shelf * FLOOR_SLOPE_FAR[0] / NO_FLOOR_M)
        own = np.where(surveyed, dem - sea_level_m, shelf)
        base[bad] = own[bad]
        del z, flat, own, shelf
    protect = None
    for key in ("road_bed", "buildings"):
        m = reg.get(key)
        if m is not None and getattr(m, "shape", None) == ocean.shape:
            m = np.asarray(m).astype(bool)
            protect = m if protect is None else protect | m
    base, shore = shore_heights(dem, base, ocean, void, area, sea_level_m=sea_level_m, cfg=cfg,
                                protect=protect, log=log)
    if shore is None:
        return base, {}
    rep = shore.pop("report")
    np.copyto(dem, base)
    np.maximum(dem, -REG_SEA_M, out=dem, where=ocean)
    dc = reg.get("dist_coast_m")
    if dc is not None:
        from .enfusion import BEACH_BAND_M, edge_noise
        band = dc <= BEACH_BAND_M
        for core, _ in _windows(ocean, float(area.cell_m)):
            band[core] = dc[core] <= BEACH_BAND_M + BAND_NOISE_M * edge_noise(
                area.transform, *core, scales_m=(26.0, 8.0), seed=49)
        shore["band"] = band
    reg["shore"] = {**shore, "wet_up_m": cfg["wet_up_m"]}
    return base, rep


def _sand_look(rgb, cell_m: float):
    """What the photo says of the ground: +1 pale warm sand, -1 grey rock, 0
    neither or unknown (surf, water, plants), smoothed over 3 m."""
    from scipy import ndimage as nd
    v = rgb[..., :3].astype("float32")
    r, g, b = v[..., 0], v[..., 1], v[..., 2]
    mean, mn, mx = v.mean(-1), v.min(-1), v.max(-1)
    foam = (mn >= 185) & (mx - mn <= 25)
    sand = (mean >= 130) & (r - b >= 14) & (r - b <= 80) & (r >= g - 2) & (g > b) & ~foam
    rock = (mean >= 35) & (mean < 150) & (np.abs(r - b) < 14) & (np.abs(g - r) < 10) & ~foam
    return nd.gaussian_filter(sand.astype("float32") - rock.astype("float32"), 3.0 / cell_m)


def paint_shore(masks: dict, reg, area, *, rgb=None) -> dict:
    """The shore's ground paint, in place (see the module text): `sand` or
    `rock` at the water, `wet_sand` in the swash, and the shallow sea floor.
    `masks` are the uint8 surface masks of enfusion.build_surface_masks. With
    the satellite colours on the grid (`rgb`) pale sand and grey rock shift
    the choice. Returns the hectares painted."""
    from scipy import ndimage as nd
    from .enfusion import edge_noise
    shore = reg.get("shore")
    if not shore:
        return {}
    cell = float(area.cell_m)
    land, ocean, h = reg["land"], reg["ocean"], reg["dem"]
    has_rgb = rgb is not None and getattr(rgb, "shape", ())[:2] == land.shape
    cells = {"sand": 0, "wet_sand": 0, "rock": 0, "floor": 0}
    todo = {k: np.zeros(land.shape, bool) for k in ("sand", "wet_sand", "rock")}
    painted = np.zeros(land.shape, bool)
    for m in masks.values():
        painted |= m > 0
    is_sand = masks["sand"] > 0 if "sand" in masks else np.zeros(land.shape, bool)
    is_rock = masks["rock"] > 0 if "rock" in masks else np.zeros(land.shape, bool)
    for core, wide in _windows(ocean, cell):
        inner = tuple(slice(c.start - w.start, c.stop - w.start) for c, w in zip(core, wide))
        o, ln, z = ocean[wide], land[wide], h[wide]
        d_in = nd.distance_transform_edt(~o) * cell - 0.5 * cell
        n1 = edge_noise(area.transform, *wide, scales_m=(22.0, 7.0), seed=45)
        n2 = edge_noise(area.transform, *wide, scales_m=(13.0, 5.0), seed=47)
        share = shore["rock"][wide] / 255.0 + 0.22 * n1
        if has_rgb:
            look = _sand_look(rgb[wide], cell)       # (a buff cliff can look like sand: it weighs less)
            share = np.where(ln, share - np.where(look > 0, 0.35, 0.5) * look, share)
        rocky = share > ROCK_SHARE
        near = ln & (d_in <= SHORE_PAINT_M * (0.75 + 0.25 * n1))
        sand0 = is_sand[wide]
        bare = ~painted[wide]
        rock = near & rocky & (sand0 | bare | (d_in <= 3.0 + 1.5 * n2)) | (is_rock[wide] & ln)
        # the beach by the water, over whatever the land cover drew there:
        # its edge follows the height and the noise, not the mapped polygon
        strip = ln & ~rocky & (d_in <= 7.0 + 4.0 * n2) & (z < 1.5 + 0.6 * n1)
        sand = (sand0 | strip | (near & bare)) & ~rock
        wet = sand & (z <= shore.get("wet_up_m", WET_UP_M) + WET_NOISE_M * n2)
        sea = shore["shallow"][wide]
        for name, m in (("sand", sand & ~wet & ln), ("wet_sand", wet | (sea & ~rocky)),
                        ("rock", (rock & ln) | (sea & rocky))):
            todo[name][core] = m[inner]
        cells["floor"] += int(sea[inner].sum())
    any_new = todo["sand"] | todo["wet_sand"] | todo["rock"]
    for m in masks.values():
        m[any_new] = 0
    for name, m in todo.items():
        cells[name] = int(m.sum())
        if m.any():
            masks.setdefault(name, np.zeros(land.shape, "uint8"))
            masks[name][m] = 255
    return {k: round(v * cell * cell / 1e4, 2) for k, v in cells.items()}


MOUTH_REACH_M = 60.0    # a waterway that stops on the beach this near the sea is led into it
MOUTH_MAX_M = 6.0       # ...from ground no higher than this
MOUTH_PAST_M = 6.0      # and this far past the waterline
SEA_MIN_M2 = 20_000.0   # water under 0 m smaller than this is a lagoon, not the sea


def lines_to_sea(lines, area, dem):
    """The waterways with their mouths open: mapped lines stop where the mapper
    saw the sand begin, 5-30 m short of the sea, and so did the channel and its
    water. A line whose last point (its downstream end) lies on low ground
    (MOUTH_MAX_M) within MOUTH_REACH_M of the sea runs on to the nearest
    waterline and MOUTH_PAST_M past it, unless another line goes on from that
    point. `dem` the heights with the sea under 0 m; a copy is returned when
    anything changes."""
    if lines is None or not len(lines) or dem is None:
        return lines
    from scipy import ndimage as nd
    from shapely.geometry import LineString, MultiLineString
    cell = float(area.cell_m)
    sea = dem < 0
    if not sea.any():
        return lines
    lab, n = nd.label(sea)
    size = np.bincount(lab.ravel(), minlength=n + 1)
    size[0] = 0
    sea = (size * cell * cell >= SEA_MIN_M2)[lab]
    del lab
    if not sea.any():
        return lines
    out = lines.to_crs(area.crs) if lines.crs is not None and lines.crs != area.crs else lines.copy()
    parts = [list(getattr(g, "geoms", [g])) if g is not None else [] for g in out.geometry]
    starts = {(round(p.coords[0][0], 1), round(p.coords[0][1], 1))
              for ps in parts for p in ps if p.geom_type == "LineString"}
    inv = ~area.transform
    reach = int(math.ceil(MOUTH_REACH_M / cell))
    changed, geoms = 0, []
    for geom, ps in zip(out.geometry, parts):
        new = []
        for p in ps:
            if p.geom_type != "LineString":
                new.append(p)
                continue
            x, y = p.coords[-1][:2]
            c, r = (int(math.floor(v)) for v in inv * (x, y))
            ok = (0 <= r < sea.shape[0] and 0 <= c < sea.shape[1] and not sea[r, c]
                  and dem[r, c] <= MOUTH_MAX_M and (round(x, 1), round(y, 1)) not in starts)
            if ok:
                r0, c0 = max(r - reach, 0), max(c - reach, 0)
                rr, cc = np.nonzero(sea[r0:r + reach + 1, c0:c + reach + 1])
                if len(rr):
                    sx, sy = area.transform * (cc + c0 + 0.5, rr + r0 + 0.5)
                    d = np.hypot(sx - x, sy - y)
                    k = int(d.argmin())
                    if 0 < d[k] <= MOUTH_REACH_M:
                        f = (d[k] + MOUTH_PAST_M) / d[k]
                        end = (x + (float(sx[k]) - x) * f, y + (float(sy[k]) - y) * f)
                        p = LineString([q[:2] for q in p.coords] + [end])
                        changed += 1
            new.append(p)
        geoms.append(geom if not new else new[0] if len(new) == 1 else MultiLineString(new))
    if not changed:
        return lines
    out = out.set_geometry(geoms, crs=out.crs)
    return out.to_crs(lines.crs) if lines.crs is not None and lines.crs != area.crs else out
