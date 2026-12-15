"""The season of a map's grass: `output.season`, `--season`, `biome-brain season`.

`satellite` (the default) leaves everything as the satellite photo shows it.
The other names move the GRASS, and only the grass, from the photo toward the
colour it has in those months, place by place. Trees, scrub, rock, sand and
roads keep the photo's colour. The satellite map is moved first and the ground
paint is then chosen from the moved map (grasscolor.py), so the two match.

Where the numbers come from: Sentinel-2 over 138 grass plots of the 20 km
Point Sur map, 2022 to 2025, its green index brought to the photo's scale
(photo = 0.028 + 0.354 x satellite, r 0.76), and a straight-line fit on the
place (docs/seasons.md). What the plots say:
  - from March to June the shady (north) side is greener, summer or winter;
  - the first kilometre or two from the sea is greener in every month;
  - higher ground is a little more golden, a weak effect;
  - hollows are greener by less than the plots can prove;
  - a creek nearby makes no difference one can measure, so it is not here.
"""
from __future__ import annotations

import json
import os
import shutil

import numpy as np

SATELLITE = "satellite"
PHOTO = "satellite_photo.png"              # the photo as it was, kept beside a shifted map
KEPT = "photo_grass"                       # handoff/<this>: the photo's own grass masks
SPLIT = ("dry_grass", "dry_grass_green", "dry_grass_bare")
GRASS = SPLIT + ("rocky_grass", "verge", "creek_fringe")

# green index of the grass, in the photo's scale, as
#   base + height x (metres / 100, at most 6) + north x (slope facing north,
#   -1..1) + sea x exp(-km to the sea) + rise x (metres over the ground
#   around / 10, -2..2)
SEASONS = {
    "spring": {"months": "February to April", "base": 0.052, "height": -0.0025, "north": 0.045,
               "sea": 0.057, "rise": 0.0, "weather": "ca-coast-shoulder"},
    "early-summer": {"months": "May and June", "base": 0.002, "height": -0.003, "north": 0.023,
                     "sea": 0.066, "rise": -0.0025, "weather": "ca-coast-shoulder"},
    "summer": {"months": "July and August", "base": -0.043, "height": -0.001, "north": 0.0,
               "sea": 0.059, "rise": -0.0015, "weather": "ca-coast-summer"},
    "indian-summer": {"months": "September and October", "base": -0.040, "height": 0.0, "north": 0.0,
                      "sea": 0.043, "rise": -0.002, "weather": "ca-coast-indian-summer"},
}
ALIASES = {"photo": SATELLITE, "autumn": "indian-summer", "fall": "indian-summer",
           "foggy-summer": "summer"}
NAMES = (SATELLITE, *SEASONS)

COARSE_M = 8.0           # the place and the shift are worked out on cells of about this size
LOCAL_M = 100.0          # the photo's own light and dark, green and gold within this stays
RISE_M = 100.0
MAX_SHIFT = 0.15
BRIGHT = (200.0, 235.0)  # mean RGB: no shift over the second (sand, rock, roofs)
CROWN = (0.45, 0.65)     # brightness against the grass around: no shift under the first (a tree)
# how far a season drives one pixel: from the first index on ever slower, never
# past the second. The second are the ends of the photo's own grass (2nd to
# 98th percentile); past the gold one straw turns pink
GOLD_END = (-0.035, -0.055)
GREEN_END = (0.10, 0.17)
STRIP_PX = 16 * 1024 * 1024


def season_settings(output: dict | None) -> dict:
    """{"name", "strength", "weather"} of a profile's `output.season`: a name,
    or {name, strength: 0..1, weather: false}. ValueError for anything else."""
    raw = (output or {}).get("season")
    d = dict(raw) if isinstance(raw, dict) else {"name": SATELLITE if raw is None else raw}
    unknown = set(d) - {"name", "strength", "weather"}
    if unknown:
        raise ValueError(f"output.season: unknown key {sorted(unknown)[0]!r}")
    name = str(d.get("name", SATELLITE)).strip().lower().replace("_", "-").replace(" ", "-")
    name = ALIASES.get(name, name)
    if name not in NAMES:
        raise ValueError(f"output.season {d.get('name')!r} is not one of {', '.join(NAMES)}")
    s, w = d.get("strength", 1.0), d.get("weather", True)
    if isinstance(s, bool) or not isinstance(s, (int, float)) or not 0.0 <= s <= 1.0:
        raise ValueError(f"output.season strength: a number from 0 to 1, not {s!r}")
    if not isinstance(w, bool):
        raise ValueError(f"output.season weather: true or false, not {w!r}")
    return {"name": name, "strength": float(s), "weather": w}


def from_old_grade(profile) -> str | None:
    """sources.imagery.satmap_grade, the old colour grade, is gone: its one
    season was summer. A profile that still has it and no `output.season` gets
    `output.season: summer` at the grade's strength, without the weather (the
    grade never touched it). Returns the line to print, or None."""
    from .imagery import satmap_grade_settings
    src = profile.sources if isinstance(profile.sources, dict) else {}
    cfg = satmap_grade_settings(src.get("imagery"))
    if cfg is None:
        return None
    if not isinstance(profile.output, dict):
        profile.output = {}
    if "season" in profile.output:
        return ("sources.imagery.satmap_grade is no longer used (output.season is set): "
                "take it out of the profile")
    profile.output["season"] = {"name": "summer", "strength": cfg["strength"], "weather": False}
    return (f"sources.imagery.satmap_grade is now output.season: read as season summer, strength "
            f"{cfg['strength']:g}. Take it out to keep the satellite photo's own colours")


# --------------------------------------------------------------------------- #
# the colour a place has in a season
# --------------------------------------------------------------------------- #
def season_index(name: str, dem, sea, cell_m: float):
    """The green index of grass in season `name` on every cell of a height
    grid (the formula over SEASONS). `sea`: bool, the sea cells."""
    from scipy import ndimage
    c = SEASONS[name]
    land = ~sea
    z = np.where(land & np.isfinite(dem), dem, 0.0).astype("float32")
    soft = ndimage.gaussian_filter(z, 10.0 / cell_m)
    gy, gx = np.gradient(soft, cell_m)             # rows run south
    # cos(aspect) x sin(slope): the way the ground faces, north +1
    north = gy / np.sqrt(1.0 + gx * gx + gy * gy)
    rise = z - ndimage.gaussian_filter(z, RISE_M / cell_m)
    out = c["base"] + c["height"] * np.clip(soft, 0, 600) / 100.0 + c["north"] * north
    out = out + c["rise"] * np.clip(rise / 10.0, -2, 2)
    if sea.any():
        out = out + c["sea"] * np.exp(-ndimage.distance_transform_edt(land) * cell_m / 1000.0)
    return out.astype("float32")


def _coarse(a, k: int):
    """Mean over k x k blocks (the last ones smaller)."""
    r = np.add.reduceat(np.add.reduceat(a.astype("float32"), np.arange(0, a.shape[0], k), 0),
                        np.arange(0, a.shape[1], k), 1)
    nr = np.diff(np.append(np.arange(0, a.shape[0], k), a.shape[0]))
    nc = np.diff(np.append(np.arange(0, a.shape[1], k), a.shape[1]))
    return r / (nr[:, None] * nc[None, :])


def season_shift(name: str, photo, grass, dem, sea, cell_m: float, strength: float = 1.0):
    """(shift, brightness) on coarse cells: what to add to the photo's green
    index, and the mean brightness of the grass there (0 with none near).
    `photo`: grasscolor.photo_grid, `grass`: bool."""
    from scipy import ndimage
    from .grasscolor import green_index
    k = max(1, int(round(COARSE_M / cell_m)))
    cm = k * cell_m
    n = _coarse(grass, k)
    def over_grass(a):
        return _coarse(np.where(grass, a, 0), k)
    sig = LOCAL_M / cm
    den = ndimage.gaussian_filter(n, sig)
    def mean(a):
        return np.divide(ndimage.gaussian_filter(over_grass(a), sig), den,
                         out=np.zeros(den.shape, "float32"), where=den > 1e-4)
    now, lum = mean(green_index(photo)), mean(np.asarray(photo, "float32").mean(-1))
    want = season_index(name, _coarse(np.where(sea | ~np.isfinite(dem), 0, dem), k),
                        _coarse(sea, k) > 0.5, cm)
    shift = np.clip((want - now) * strength, -MAX_SHIFT, MAX_SHIFT)
    return np.where(den > 1e-4, shift, 0).astype("float32"), lum


def shift_colour(rgb, shift, lum_around):
    """rgb with its green index moved by `shift`: red and green change places,
    their sum and the blue stay, so the brightness does. Bright pixels (sand,
    roofs) and dark ones (tree crowns, shade) are left, and no pixel is driven
    past the photo's own golds and greens (GOLD_END, GREEN_END)."""
    v = rgb.astype("float32")
    s = v[..., 0] + v[..., 1]
    m = (s + v[..., 2]) / 3.0
    w = np.clip((BRIGHT[1] - m) / (BRIGHT[1] - BRIGHT[0]), 0, 1)
    w *= np.clip((m / np.maximum(lum_around, 1) - CROWN[0]) / (CROWN[1] - CROWN[0]), 0, 1)
    now = (v[..., 1] - v[..., 0]) / np.maximum(s, 1)
    to = now + w * shift
    (a, b), (c, e) = GOLD_END, GREEN_END
    gold = np.where(to < a, a - (a - b) * np.tanh((a - to) / (a - b)), to)
    green = np.where(to > c, c + (e - c) * np.tanh((to - c) / (e - c)), to)
    # (a pixel the photo has past the end already stays where it is)
    to = np.where(shift < 0, np.minimum(gold, now), np.where(shift > 0, np.maximum(green, now), now))
    d = 0.5 * s * (to - now)
    out = v.copy()
    out[..., 0] -= d
    out[..., 1] += d
    return np.clip(np.rint(out), 0, 255).astype("uint8")


def _shift_png(src: str, dst: str, shift, lum, grass) -> int:
    """`src` with the season's colour on the grass, written to `dst`."""
    from PIL import Image
    from . import rio
    from .imagery import _lin_index
    with rio.open_png(src) as im:
        rgb = np.array(im.convert("RGB"))
    rows, cols = rgb.shape[:2]
    gh, gw = grass.shape
    y0, y1, fy = _lin_index(rows, shift.shape[0])
    x0, x1, fx = _lin_index(cols, shift.shape[1])
    yn = np.minimum((np.arange(rows) + 0.5) * gh / rows, gh - 1).astype(np.int64)
    xn = np.minimum((np.arange(cols) + 0.5) * gw / cols, gw - 1).astype(np.int64)
    changed = 0
    for r0 in range(0, rows, max(1, STRIP_PX // cols)):
        s = slice(r0, min(rows, r0 + max(1, STRIP_PX // cols)))
        on = grass[yn[s]][:, xn]
        if not on.any():
            continue
        def at(a):
            b = a[y0[s]] * (1 - fy[s, None]) + a[y1[s]] * fy[s, None]
            return b[:, x0] * (1 - fx) + b[:, x1] * fx
        new = shift_colour(rgb[s], at(shift) * on, at(lum))
        changed += int((new != rgb[s]).any(-1).sum())
        rgb[s] = new
    tmp = dst + ".tmp.png"
    Image.fromarray(rgb, "RGB").save(tmp)
    os.replace(tmp, dst)
    return changed


# --------------------------------------------------------------------------- #
# a bundle
# --------------------------------------------------------------------------- #
def forget(bundle: str) -> None:
    """Drop what an earlier season kept in `bundle`: a build that writes its
    satellite map and ground paint anew calls this first."""
    p = os.path.join(bundle, PHOTO)
    if os.path.exists(p):
        os.remove(p)
    shutil.rmtree(os.path.join(bundle, "handoff", KEPT), ignore_errors=True)


def photo_path(bundle: str) -> str:
    """The satellite photo of a bundle in its own colours."""
    p = os.path.join(bundle, PHOTO)
    return p if os.path.exists(p) else os.path.join(bundle, "satellite_map.png")


def _read_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: str, doc: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, default=str)
    os.replace(tmp, path)


def _mask(hoff: str, name: str, shape):
    from . import rio
    p = os.path.join(hoff, name)
    if not os.path.exists(p):
        return np.zeros(shape, bool)
    with rio.open_png(p) as im:
        a = np.asarray(im.convert("L")) > 127
    if a.shape != tuple(shape):
        raise ValueError(f"{p} is {a.shape}, the bundle's grid is {tuple(shape)}")
    return a


def _write_split(hoff: str, masks: dict) -> None:
    """The three grass masks and their layers in surface_layers.json."""
    from .enfusion import SURFACE_GRAY, SURFACE_PAINT_ORDER, _write_mask_png
    path = os.path.join(hoff, "surface_layers.json")
    doc = _read_json(path)
    was = {lyr["surface"]: lyr for lyr in doc["layers"]}
    mats = doc.get("grass_materials") or {}
    layers = [lyr for lyr in doc["layers"] if lyr["surface"] not in SPLIT]
    order = SURFACE_PAINT_ORDER.index
    for name in SPLIT:
        m = masks[name]
        _write_mask_png(os.path.join(hoff, f"surface_{name}.png"),
                        np.where(m, 255, 0).astype("uint8") if m.any() else None)
        if not m.any():
            continue
        new = was.get(name) or {"order": 0, "surface": name, "mask": f"surface_{name}.png",
                                "gray": SURFACE_GRAY.get(name, 120),
                                "material_prefab": str(mats.get(name) or "")}
        at = next((i for i, lyr in enumerate(layers) if lyr["surface"] in SURFACE_PAINT_ORDER
                   and order(lyr["surface"]) > order(name)), len(layers))
        layers.insert(at, new)
    for i, lyr in enumerate(layers):
        lyr["order"] = i
    doc["layers"] = layers
    _write_json(path, doc)


def apply_season(bundle: str, setting, *, log=print) -> dict:
    """Give a finished bundle a season: its satellite map, its grass paint and
    the weather in its manifest. `setting`: a name or the dict of
    `output.season`. Always worked out from the photo, so seasons do not add
    up; `satellite` puts the photo and its own grass paint back, byte for
    byte. The last step of a build is this same step."""
    from .bundle_trees import bundle_area
    from .enfusion import NDVI_PNG, DUNE_FIELD_PNG, grass_mottling
    from .grasscolor import photo_grid
    from .groundedges import sync_handoff_report
    from .manifest import WEATHER_MACHINES
    cfg = season_settings({"season": setting})
    name = cfg["name"]
    hoff, kept = os.path.join(bundle, "handoff"), os.path.join(bundle, "handoff", KEPT)
    mpath = os.path.join(bundle, "manifest.json")
    manifest = _read_json(mpath)
    old = manifest.get("season") or {}
    sat, photo = os.path.join(bundle, "satellite_map.png"), os.path.join(bundle, PHOTO)
    rep = {"name": name}
    area = bundle_area(manifest)
    ha = area.cell_m ** 2 / 1e4
    if name == SATELLITE:
        if os.path.isdir(kept):
            _write_split(hoff, {n: _mask(kept, f"surface_{n}.png", area.shape) for n in SPLIT})
            shutil.rmtree(kept)
        if os.path.exists(photo):
            os.replace(photo, sat)
    else:
        if not os.path.exists(os.path.join(hoff, "surface_layers.json")):
            raise ValueError(f"no ground paint in {bundle} (handoff/surface_layers.json)")
        if not os.path.exists(sat):
            raise ValueError("a season starts from the satellite map, and this bundle has none: "
                             "build it with sources.imagery on")
        src = kept if os.path.isdir(kept) else hoff
        split = {n: _mask(src, f"surface_{n}.png", area.shape) for n in SPLIT}
        dunes = _mask(hoff, DUNE_FIELD_PNG, area.shape)
        # what the season may recolour, and what it may repaint
        paint = (split["dry_grass"] | split["dry_grass_green"] | split["dry_grass_bare"]) & ~dunes
        grass = paint.copy()
        for n in GRASS[len(SPLIT):]:
            grass |= _mask(hoff, f"surface_{n}.png", area.shape) & ~dunes
        for n in _painted_over(hoff):
            grass &= ~_mask(hoff, f"surface_{n}.png", area.shape)
        if not grass.any():
            raise ValueError("this bundle has no dry grass to give a season")
        if not os.path.isdir(kept):
            os.makedirs(kept + ".tmp", exist_ok=True)
            for n in SPLIT:
                f = os.path.join(hoff, f"surface_{n}.png")
                if os.path.exists(f):
                    shutil.copyfile(f, os.path.join(kept + ".tmp", f"surface_{n}.png"))
            os.rename(kept + ".tmp", kept)
        if not os.path.exists(photo):
            shutil.copyfile(sat, photo + ".tmp")
            os.replace(photo + ".tmp", photo)
        dem, sea = _heights(bundle, area, float(manifest.get("sea_level_m", 0.0)))
        shift, lum = season_shift(name, photo_grid(bundle, area, PHOTO), grass, dem, sea,
                                  area.cell_m, cfg["strength"])
        del dem, sea
        rep["strength"] = cfg["strength"]
        rep["px_changed"] = _shift_png(photo, sat, shift, lum, grass)
        green, bare = grass_mottling(paint, _ndvi(hoff, NDVI_PNG, area.shape), area.cell_m,
                                     transform=area.transform, photo=photo_grid(bundle, area))
        new = {"dry_grass": (split["dry_grass"] & dunes) | (paint & ~green & ~bare),
               "dry_grass_green": (split["dry_grass_green"] & dunes) | green,
               "dry_grass_bare": (split["dry_grass_bare"] & dunes) | bare}
        _write_split(hoff, new)
        rep["paint_ha"] = {n: round(float(new[n].sum()) * ha, 1) for n in SPLIT}
        rep["photo_paint_ha"] = {n: round(float(split[n].sum()) * ha, 1) for n in SPLIT}
    # the weather: the season's, else what the profile asked for
    own = old["profile_weather"] if "profile_weather" in old else manifest.get("weather_machine")
    machine = own
    if name != SATELLITE and cfg["weather"] and not _is_custom(own):
        machine = WEATHER_MACHINES[SEASONS[name]["weather"]]
    manifest.pop("weather_machine", None)
    if machine:
        manifest["weather_machine"] = machine
    manifest["season"] = {**rep, **({"profile_weather": own} if own and name != SATELLITE else {})}
    _write_json(mpath, manifest)
    rep["weather"] = next((k for k, v in WEATHER_MACHINES.items() if v == machine), machine)
    rpath = os.path.join(bundle, "report.json")
    report = _read_json(rpath) if os.path.exists(rpath) else None
    if isinstance(report, dict):
        report["season"] = {k: v for k, v in rep.items()}
        sync_handoff_report(hoff, report.get("handoff"))
        _write_json(rpath, report)
    if name == SATELLITE:
        log("  season : satellite (the photo's own colours)")
    else:
        h = rep["paint_ha"]
        log(f"  season : {name} ({SEASONS[name]['months']}): grass {h['dry_grass_green']:g} ha green, "
            f"{h['dry_grass']:g} ha gold, {h['dry_grass_bare']:g} ha bare; weather "
            f"{rep['weather'] or 'as in the world'}")
    return rep


def finish_build(bundle: str, profile) -> None:
    """The last step of `run` and `bundle-full`: the profile's season."""
    raw = (profile.output or {}).get("season")
    cfg = season_settings(profile.output)
    try:
        apply_season(bundle, cfg if raw is not None else SATELLITE)
    except ValueError as e:
        print(f"  season : {cfg['name']} skipped: {e}")


def _is_custom(machine) -> bool:
    from .manifest import WEATHER_MACHINES
    return bool(machine) and machine not in WEATHER_MACHINES.values()


def _painted_over(hoff: str) -> list[str]:
    """The surfaces painted over the grass (they keep the photo's colour)."""
    path = os.path.join(hoff, "surface_layers.json")
    return [lyr["surface"] for lyr in _read_json(path)["layers"]
            if lyr["surface"] not in GRASS and lyr["surface"] != "grass"]


def _ndvi(hoff: str, name: str, shape):
    """handoff/ndvi.png back to NDVI (NaN: unknown), or None."""
    from . import rio
    p = os.path.join(hoff, name)
    if not os.path.exists(p):
        return None
    with rio.open_png(p) as im:
        a = np.asarray(im)
    if a.shape != tuple(shape):
        return None
    return np.where(a > 0, (a.astype("float32") - 1) / 127.0 - 1.0, np.nan).astype("float32")


def _heights(bundle: str, area, sea_level: float):
    """(heights, sea) of a bundle. A hollow inland under sea level is not sea."""
    from scipy import ndimage
    tif = os.path.join(bundle, "heightmap.tif")
    if os.path.exists(tif):
        import rasterio
        with rasterio.open(tif) as ds:
            dem = ds.read(1).astype("float32")
            if ds.nodata is not None:
                dem[dem == ds.nodata] = np.nan
    else:
        from .bundle_trees import read_asc
        dem = np.asarray(read_asc(os.path.join(bundle, "heightmap.asc")), "float32")
    if dem.shape != tuple(area.shape):
        raise ValueError(f"the heightmap is {dem.shape}, the bundle's grid is {area.shape}")
    low = ~(dem > sea_level)
    lab, n = ndimage.label(low)
    if n:
        big = np.bincount(lab.reshape(-1))
        big[0] = 0
        low = (big * area.cell_m ** 2 >= 20_000)[lab]      # 2 ha and up
    return dem, low
