"""Late ground paint along the edges of the open land: the strips that break
up a field of one golden grass, painted once the roads, fences and river
channels of a bundle are final (the way roadlayer.write_riverbed_surface adds
the pebble riverbed).

  verge         ungrazed tall grass, 0.5-0.9 m with dead stalks, in a strip
                VERGE_M beyond the bed of every road (not the foot trails)
                and VERGE_FENCE_M each side of every fence line (mapped and
                road-side fences): the grass a fence or a road keeps the
                cattle off. Material BB_Verge_01 (the golden grass, taller,
                a little greener, oat grass, thistle, dock and yarrow).
  cut_bank      raw orange-brown regolith without plants (BB_CutBank_01):
                steep bare ground beside creeks (the red-orange cut banks),
                on the sea bluff, in road cuts, and steep summer-bare grass
                anywhere (CUT_BANK_RULES). Steep grass the satellite shows
                bare is soil, not granite: the rock rule keeps it.
  creek_fringe  the green rush, nettle and dock strip along creeks through
                open grass (BB_CreekFringe_01): FRINGE_NEAR_M beyond the
                channel cut always, out to FRINGE_FAR_M where the imagery
                shows it greener than FRINGE_NDVI_MIN. Paint only.

Each is a profile key under `output` (`verge`, `cut_bank`, `creek_fringe`):
true, or a dict of settings (`enabled: false` turns it off; the other keys
override the constants, see DEFAULTS). All three are paint: no entity is
added. They go only onto grass-kind ground (a surface named `grass` or
`*_grass`), cut banks onto scrub as well where the imagery shows it bare;
forest floors, sand, dunes, rock, road beds and riverbeds keep their paint.
Where two of them meet, cut_bank wins over creek_fringe, and creek_fringe
over verge (EDGE_SURFACES). A terrain block holds 5 materials: in a crowded
block Write-SurfaceLayers.ps1 drops the verge first, then the creek fringe
(both hand their ground to the golden grass beside them), before any other.

Everything is read from the bundle (handoff/surface_*.png and
surface_layers.json, handoff/ndvi.png, heightmap.tif, rivers.layer,
roads.layer or objects/road_lines.geojson, objects/vectors.geojson,
objects/roadside_fences.geojson, the lidar canopy of forest_inputs.json), so
the step gives the same paint whenever it runs on the same bundle. Running it
again replaces its layers; a layer turned off or left empty is removed."""

from __future__ import annotations

import json
import os

import numpy as np

from .area import TerrainArea

VERGE, CUT_BANK, CREEK_FRINGE = "verge", "cut_bank", "creek_fringe"
# strongest first: where two meet, the first wins
EDGE_SURFACES = (CUT_BANK, CREEK_FRINGE, VERGE)

# --- verge ------------------------------------------------------------------
# Highway 1 and the ranch roads: a 1-4 m strip of ungrazed tall grass beyond
# the shoulder (Street View, the scouting photos). 4 m, not 3: the ground
# paint is blurred over 3 m, and a 2-cell strip at 2 m cells still shows.
VERGE_M = 4.0
VERGE_FENCE_M = 2.0               # each side of a fence line
# none within this far of a building: the streets of a ranch yard, a light
# station or a base are mown or trodden, not ungrazed verge
VERGE_BUILDING_M = 25.0
# foot trails run through the grass with no strip of their own
VERGE_NO_ROADS = frozenset({"path", "footway", "pedestrian", "bridleway", "cycleway",
                            "steps", "corridor"})

# --- cut banks --------------------------------------------------------------
# name: (min slope deg, within this many metres of the feature, max NDVI).
# creek: the cut banks of the terrace creeks (bank height median 3.8 m,
# vertical to 45 degrees); coast: the bluff faces over the beach; road: road
# cuts; grass: steep grass anywhere that the satellite shows bare in summer
# (golden grass is under NDVI 0.1 on half the grass, so only the steepest).
# The NDVI gate keeps the green banks (riparian plants, sage on the road
# cuts) green. Without imagery the creek, coast and road rules hold on
# grass-kind ground by slope alone and the grass rule is off.
CUT_BANK_RULES = {
    "creek": (30.0, 15.0, 0.20),
    "coast": (30.0, 40.0, 0.15),
    "road": (35.0, 12.0, 0.15),
    "grass": (38.0, None, 0.10),
}
# under lidar crowns this tall it is a forest floor. Not lower: on Point Sur's
# steep summer grass the canopy raster reads 1-4 m (median 2 m) where NAIP
# shows bare ground (lidar noise on steep slopes, tall dead grass), and a 2 m
# gate took two thirds of the bare slopes away.
CUT_BANK_CANOPY_M = 5.0
# patches smaller than this are left as they were: a cell or two of soil is
# a smudge under the 3 m paint blur, yet takes one of the five materials of
# its terrain block (Point Sur window: 1,388 blocks with cut bank at 4 m2,
# 905 at 40 m2, for 26.9 -> 22.3 ha)
CUT_BANK_MIN_M2 = 40.0
# a road cut stands above the road: the bank must rise this much over the
# nearest road-bed cell (a fill slope below the road is grassed over)
ROAD_CUT_UP_M = 1.0

# --- creek fringe -------------------------------------------------------------
# Rush, blackberry and nettle 2-6 m beside the terrace creeks, NDVI about
# 0.25 against 0.17 for the field (the only green lines in a summer field).
FRINGE_NEAR_M = 3.0               # beyond the channel cut: always
FRINGE_FAR_M = 6.0                # ...and this far where the imagery is green
FRINGE_NDVI_MIN = 0.18
FRINGE_KINDS = ("stream",)        # the rivers have their riparian forest band

DEFAULTS = {
    VERGE: {"width_m": VERGE_M, "fence_m": VERGE_FENCE_M, "fences": True,
            "building_m": VERGE_BUILDING_M},
    CUT_BANK: {"rules": CUT_BANK_RULES, "canopy_m": CUT_BANK_CANOPY_M,
               "min_m2": CUT_BANK_MIN_M2,
               "road_up_m": ROAD_CUT_UP_M},
    CREEK_FRINGE: {"near_m": FRINGE_NEAR_M, "far_m": FRINGE_FAR_M,
                   "ndvi_min": FRINGE_NDVI_MIN},
}

STRIP_ROWS = 1024


def edge_settings(output: dict | None) -> dict:
    """{surface: settings} of the edge layers a profile's `output` turns on.
    A key that is true takes DEFAULTS; a dict overrides them (a `rules` dict
    of the cut bank overrides single rules) unless it holds enabled: false."""
    output = output or {}
    out = {}
    for name in EDGE_SURFACES:
        v = output.get(name)
        if not v:
            continue
        if isinstance(v, dict):
            if v.get("enabled", True) is False:
                continue
            s = {**DEFAULTS[name], **{k: x for k, x in v.items() if k != "enabled"}}
            if name == CUT_BANK:
                s["rules"] = {**CUT_BANK_RULES, **(v.get("rules") or {})}
            out[name] = s
        else:
            out[name] = dict(DEFAULTS[name])
    return out


def is_grass(surface: str) -> bool:
    """A grass-kind ground: `grass`, or any `*_grass` surface (dry_grass and
    whatever splits it)."""
    return surface == "grass" or surface.endswith("_grass") or surface.startswith("grass_")


def is_scrub(surface: str) -> bool:
    return surface in ("scrub", "chaparral") or surface.endswith("_scrub")


def _png(path: str, shape) -> np.ndarray | None:
    if not os.path.exists(path):
        return None
    from . import rio
    with rio.open_png(path) as im:
        a = np.asarray(im.convert("L"))
    return a if a.shape == tuple(shape) else None


def _top_surface(hoff: str, shape) -> tuple[np.ndarray, list[str]]:
    """(index of the surface that shows on each cell, surface names): the
    last layer of surface_layers.json whose mask is set there, layer 0 (the
    base) where none is. The edge layers themselves are left out, so a
    second run sees the ground the first one saw."""
    with open(os.path.join(hoff, "surface_layers.json")) as f:
        layers = sorted(json.load(f).get("layers", []), key=lambda lyr: lyr.get("order", 0))
    layers = [lyr for lyr in layers if lyr.get("surface") not in EDGE_SURFACES]
    names = [str(lyr.get("surface")) for lyr in layers]
    top = np.zeros(shape, "uint8")
    for i, lyr in enumerate(layers[1:], start=1):
        m = _png(os.path.join(hoff, lyr["mask"]), shape)
        if m is not None:
            top[m >= 128] = i
    return top, names


def _lines_of(geom):
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if hasattr(geom, "geoms"):
        return [g for part in geom.geoms for g in _lines_of(part)]
    if geom.geom_type in ("Polygon",):
        return [geom.exterior]
    return []


def _fence_lines(odir: str, area: TerrainArea) -> list:
    """The fence lines of a bundle in the grid CRS: the mapped fences of
    objects/vectors.geojson and the road-side fences."""
    import geopandas as gpd
    from .roadfence import FILE as RF_FILE
    out = []
    for name, cls in (("vectors.geojson", "fence"), (RF_FILE, None)):
        path = os.path.join(odir, name)
        if not os.path.exists(path):
            continue
        try:
            g = gpd.read_file(path)
        except Exception:
            continue
        if not len(g):
            continue
        if cls is not None:
            if "obj_class" not in g.columns:
                continue
            g = g[g["obj_class"] == cls]
            if not len(g):
                continue
        g = g.to_crs(area.crs)
        out += [ln for geom in g.geometry for ln in _lines_of(geom)]
    return out


def _river_splines(bundle: str, area: TerrainArea) -> list:
    """[(LineString in the grid CRS, kind, ribbon width m)] of rivers.layer."""
    import re
    from shapely.geometry import LineString
    from .roadlayer import _layer_splines
    left, bottom, _r, _t = area.bounds
    out = []
    for head, pts in _layer_splines(os.path.join(bundle, "rivers.layer")) or ():
        k = re.search(r"// (\w+)", head)
        w = re.search(r"width: ([\d.]+)", head)
        out.append((LineString([(left + x, bottom + z) for x, z in pts]),
                    k.group(1) if k else "", float(w.group(1)) if w else 4.0))
    return out


def _sea_level(bundle: str) -> float:
    from .bundle_trees import _sea_level as manifest_sea_level
    from .enfusion import _read_forest_inputs
    s = _read_forest_inputs(os.path.join(bundle, "handoff")).get("sea_level_m")
    return float(s) if s is not None else manifest_sea_level(bundle, None)


def _canopy_strip(path, area: TerrainArea, r0: int, r1: int) -> np.ndarray | None:
    """Lidar canopy height (m) on grid rows r0:r1, the tallest within a cell."""
    if not path or not os.path.exists(path):
        return None
    import rasterio
    from rasterio.windows import from_bounds
    left, _b, right, top = area.bounds
    cell = area.cell_m
    try:
        with rasterio.open(path) as ds:
            # read at the raster's own resolution (k x k per cell), then the
            # tallest of each cell: a read cannot resample by the maximum
            k = max(1, int(round(cell / abs(ds.transform.a))))
            win = from_bounds(left, top - r1 * cell, right, top - r0 * cell, ds.transform)
            a = ds.read(1, window=win, out_shape=((r1 - r0) * k, area.cols * k), boundless=True,
                        fill_value=0).astype("float32")
            if ds.nodata is not None:
                a[a == ds.nodata] = 0
    except Exception:
        return None
    a[~np.isfinite(a)] = 0
    return a.reshape(r1 - r0, k, area.cols, k).max(axis=(1, 3))


def edge_masks(bundle: str, area: TerrainArea, settings: dict, *,
               report: dict | None = None) -> dict:
    """{surface: bool mask} of the edge layers `settings` turns on (see
    edge_settings), on the bundle's grid, before they are written. `report`
    (a dict) gets the hectares of each cut-bank rule."""
    import shapely
    from scipy import ndimage
    from . import rio
    from .objects import bundle_roads
    from .roadlayer import tag_for_highway
    shape = area.shape
    cell = float(area.cell_m)
    hoff = os.path.join(bundle, "handoff")
    top, names = _top_surface(hoff, shape)
    grass_ix = [i for i, n in enumerate(names) if is_grass(n)]
    scrub_ix = [i for i, n in enumerate(names) if is_scrub(n)]
    grass = np.isin(top, grass_ix)
    scrub = np.isin(top, scrub_ix)
    del top
    bed = _png(os.path.join(hoff, "surface_road_bed.png"), shape)
    bed = bed >= 128 if bed is not None else np.zeros(shape, bool)
    river_bed = _png(os.path.join(hoff, "surface_riverbed.png"), shape)
    river_bed = river_bed >= 128 if river_bed is not None else np.zeros(shape, bool)
    from .enfusion import NDVI_PNG
    ndvi8 = _png(os.path.join(hoff, NDVI_PNG), shape)          # 0 = unknown

    def ndvi_at(v: float) -> int:
        """ndvi.png value of NDVI v (1 + (v + 1) * 127)."""
        return int(1 + np.rint((np.clip(v, -1, 1) + 1) * 127))

    out = {}
    rivers = _river_splines(bundle, area) if (CUT_BANK in settings or CREEK_FRINGE in settings) else []
    # every channel: the pebble cells and the spline lines themselves
    channel = river_bed.copy()
    if rivers:
        channel |= rio.rasterize_mask([ln for ln, _k, _w in rivers], area)
    stream_channel = None
    if CREEK_FRINGE in settings:
        kinds = settings[CREEK_FRINGE].get("kinds", FRINGE_KINDS)
        streams = [(ln, w) for ln, k, w in rivers if k in kinds]
        stream_channel = np.zeros(shape, bool)
        if streams:
            # the cut of a creek: its pebble cells within its ribbon, and its line
            zone = np.zeros(shape, bool)
            for ln, w in streams:
                zone |= rio.rasterize_mask([ln], area, buffer_m=w / 2.0)
            stream_channel = (river_bed & zone) | rio.rasterize_mask([ln for ln, _w in streams], area)
            del zone

    verge_zone = None
    if VERGE in settings:
        s = settings[VERGE]
        geoms = []
        for ln, hw in bundle_roads(bundle, area):
            if (hw or "") in VERGE_NO_ROADS or ln is None or ln.is_empty:
                continue
            geoms.append(ln.buffer(float(tag_for_highway(hw)["width"]) / 2.0 + float(s["width_m"])))
        verge_zone = rio.rasterize_mask(geoms, area) if geoms else np.zeros(shape, bool)
        verge_zone &= ~bed
        if s.get("fences", True) and float(s.get("fence_m", 0)) > 0:
            fences = _fence_lines(os.path.join(bundle, "objects"), area)
            if fences:
                fences = [shapely.segmentize(f, 4.0) for f in fences]
                verge_zone |= rio.rasterize_mask(fences, area, buffer_m=float(s["fence_m"]))
        from .enfusion import BUILDINGS_PNG
        houses = _png(os.path.join(hoff, BUILDINGS_PNG), shape)
        if houses is not None and float(s.get("building_m", 0)) > 0 and (houses >= 128).any():
            houses = houses >= 128                   # cleared strip by strip below
        else:
            houses = None

    # cut banks and the creek fringe need the heights: strip by strip, each
    # strip read with a halo as wide as the farthest reach
    rules = settings.get(CUT_BANK, {}).get("rules", {})
    cut = np.zeros(shape, bool) if CUT_BANK in settings else None
    fringe = np.zeros(shape, bool) if CREEK_FRINGE in settings else None
    rule_cells = {k: 0 for k in rules}
    rules_ix = {k: i + 1 for i, k in enumerate(rules)}
    rule_of = np.zeros(shape, "uint8") if cut is not None else None   # the rule that took a cell
    sea_all = np.zeros(shape, bool)               # the sea, for every layer
    if settings:
        import rasterio
        house_m = float(settings[VERGE].get("building_m", 0)) \
            if verge_zone is not None and houses is not None else 0.0
        from rasterio.windows import Window
        reach_m = max([r[1] or 0.0 for r in rules.values()]
                      + [float(settings.get(CREEK_FRINGE, {}).get("far_m", 0.0)), house_m])
        halo = int(np.ceil(reach_m / cell)) + 2
        sea_level = _sea_level(bundle)
        canopy = None
        if cut is not None and settings[CUT_BANK].get("canopy_m"):
            from .enfusion import _forest_inputs
            canopy = _forest_inputs(hoff)[0]
        tif = os.path.join(bundle, "heightmap.tif")
        ds = rasterio.open(tif) if os.path.exists(tif) else None
        try:
            if ds is not None and (ds.height, ds.width) != shape:
                ds.close()
                ds = None
            for r0 in range(0, shape[0], STRIP_ROWS):
                r1 = min(shape[0], r0 + STRIP_ROWS)
                a0, a1 = max(0, r0 - halo), min(shape[0], r1 + halo)
                inner = slice(r0 - a0, r0 - a0 + (r1 - r0))
                if ds is not None:
                    g = ds.read(1, window=Window(0, a0, shape[1], a1 - a0)).astype("float32")
                    sea = ~np.isfinite(g) | (g <= sea_level + 0.5)
                    if ds.nodata is not None:
                        sea |= g == ds.nodata
                    g[sea] = sea_level
                    sea_all[r0:r1] = sea[inner]
                    gy, gx = np.gradient(g, cell)
                    slope = np.degrees(np.arctan(np.hypot(gx, gy)))[inner]
                    del gx, gy
                else:
                    sea = np.zeros((a1 - a0, shape[1]), bool)
                    slope = g = None
                if house_m > 0:
                    h = houses[a0:a1]
                    if h.any():
                        near = (ndimage.distance_transform_edt(~h) * cell)[inner] <= house_m
                        verge_zone[r0:r1] &= ~near
                if cut is None and fringe is None:
                    continue
                nd = ndvi8[a0:a1][inner] if ndvi8 is not None else None
                known = nd > 0 if nd is not None else np.zeros((r1 - r0, shape[1]), bool)
                gr, sc = grass[r0:r1], scrub[r0:r1]

                def dist(mask_halo):
                    """metres to the nearest set cell, within the halo"""
                    if not mask_halo.any():
                        return np.full((r1 - r0, shape[1]), np.inf, "float32")
                    return (ndimage.distance_transform_edt(~mask_halo) * cell)[inner].astype("float32")

                if cut is not None and slope is not None:
                    tall = _canopy_strip(canopy, area, r0, r1) if canopy else None
                    shaded = tall >= float(settings[CUT_BANK]["canopy_m"]) if tall is not None \
                        else np.zeros((r1 - r0, shape[1]), bool)
                    def road_cut():
                        """metres to the road bed, where the ground stands
                        road_up_m over the nearest road-bed cell (else inf)"""
                        b = bed[a0:a1]
                        if not b.any():
                            return np.full((r1 - r0, shape[1]), np.inf, "float32")
                        d, (ir, ic) = ndimage.distance_transform_edt(~b, return_indices=True)
                        up = (g - g[ir, ic])[inner]
                        d = (d * cell)[inner].astype("float32")
                        d[up < float(settings[CUT_BANK].get("road_up_m", 0.0))] = np.inf
                        return d

                    feature = {"creek": lambda: dist(channel[a0:a1]),
                               "coast": lambda: dist(sea),
                               "road": road_cut}
                    land = ~sea[inner] & ~bed[r0:r1] & ~river_bed[r0:r1] & ~shaded
                    for name, (deg, reach, ndvi_max) in rules.items():
                        hit = land & (slope >= float(deg))
                        if reach is not None:
                            if name not in feature:
                                continue
                            hit &= feature[name]() <= float(reach)
                        bare = known & (nd < ndvi_at(float(ndvi_max))) if nd is not None else known
                        if reach is None:
                            hit &= bare & gr              # needs the imagery
                        else:
                            # scrub only where the imagery shows it bare;
                            # grass where it does, or where there is none
                            hit &= (bare & (gr | sc)) | (~known & gr)
                        new = hit & ~cut[r0:r1]
                        rule_cells[name] += int(new.sum())
                        rule_of[r0:r1][new] = rules_ix[name]
                        cut[r0:r1] |= hit
                if fringe is not None and stream_channel is not None and stream_channel.any():
                    s = settings[CREEK_FRINGE]
                    d = dist(stream_channel[a0:a1])
                    green = known & (nd >= ndvi_at(float(s["ndvi_min"]))) if nd is not None else known
                    f = (d > 0) & ((d <= float(s["near_m"])) | ((d <= float(s["far_m"])) & green))
                    fringe[r0:r1] = f & gr & ~river_bed[r0:r1] & ~sea[inner]
                g = None
        finally:
            if ds is not None:
                ds.close()
    if cut is not None:
        min_cells = float(settings[CUT_BANK].get("min_m2", 0.0)) / (cell * cell)
        if min_cells > 1 and cut.any():
            lab, _n = ndimage.label(cut, structure=np.ones((3, 3), bool))
            size = np.bincount(lab.ravel())
            small = size < min_cells
            small[0] = False
            gone = small[lab]
            del lab
            for name in rule_cells:                  # what each rule keeps
                rule_cells[name] -= int((gone & (rule_of == rules_ix[name])).sum())
            cut &= ~gone
            del gone
        out[CUT_BANK] = cut
    if fringe is not None:
        out[CREEK_FRINGE] = fringe & ~(cut if cut is not None else False)
    if verge_zone is not None:
        v = verge_zone & grass & ~sea_all
        for other in (CUT_BANK, CREEK_FRINGE):
            if other in out:
                v &= ~out[other]
        out[VERGE] = v
    if report is not None and cut is not None:
        report["cut_bank_rules_ha"] = {k: round(n * cell * cell / 1e4, 2)
                                       for k, n in rule_cells.items()}
    return out


def _insert_at(layers: list, surface: str) -> int:
    """Where a late layer goes in the paint order: before the first layer
    painted after it (enfusion.SURFACE_PAINT_ORDER), else under the road beds."""
    from .enfusion import SURFACE_PAINT_ORDER
    order = SURFACE_PAINT_ORDER
    if surface in order:
        mine = order.index(surface)
        for i, lyr in enumerate(layers):
            s = lyr.get("surface")
            if s in order and order.index(s) > mine:
                return i
        return len(layers)
    return next((i for i, lyr in enumerate(layers) if lyr.get("surface") == "road_bed"),
                len(layers))


def write_edge_layers(hoff: str, masks: dict, materials: dict | None = None) -> list[str]:
    """Put the edge masks into a bundle's terrain paint: handoff/surface_<name>.png
    and a layer in surface_layers.json, each where the paint order puts it.
    Every edge layer not in `masks` (or empty) is taken out, png and all.
    Returns the surfaces written. Nothing without a surface_layers.json."""
    from PIL import Image
    from .enfusion import SURFACE_GRAY
    path = os.path.join(hoff, "surface_layers.json")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        doc = json.load(f)
    materials = materials or {}
    layers = [lyr for lyr in doc.get("layers", []) if lyr.get("surface") not in EDGE_SURFACES]
    written = []
    for name in EDGE_SURFACES:
        png = os.path.join(hoff, f"surface_{name}.png")
        m = masks.get(name)
        if m is None or not m.any():
            if os.path.exists(png):
                os.remove(png)
            continue
        Image.fromarray(np.where(m, 255, 0).astype("uint8"), mode="L").save(png)
        layers.insert(_insert_at(layers, name),
                      {"order": 0, "surface": name, "mask": f"surface_{name}.png",
                       "gray": SURFACE_GRAY.get(name, 120),
                       "material_prefab": str(materials.get(name) or "")})
        written.append(name)
    for i, lyr in enumerate(layers):
        lyr["order"] = i
    doc["layers"] = layers
    with open(path, "w") as f:
        json.dump(doc, f, indent=2)
    return written


def write_ground_edges(bundle: str, area: TerrainArea | None = None, output: dict | None = None,
                       *, debug: bool = False) -> dict:
    """The late edge layers of a bundle (see the module doc), from the
    profile's `output` (its `verge`, `cut_bank`, `creek_fringe` keys and
    `surface_materials`). Returns {surface: hectares, ...}; the layers that
    are off are taken out of an earlier build's paint."""
    if area is None:
        from .bundle_trees import bundle_area
        with open(os.path.join(bundle, "manifest.json")) as f:
            area = bundle_area(json.load(f))
    hoff = os.path.join(bundle, "handoff")
    settings = edge_settings(output)
    rep: dict = {}
    if not os.path.exists(os.path.join(hoff, "surface_layers.json")):
        return rep
    masks = edge_masks(bundle, area, settings, report=rep) if settings else {}
    written = write_edge_layers(hoff, masks, (output or {}).get("surface_materials"))
    ha = area.cell_m * area.cell_m / 1e4
    rep["layers_ha"] = {n: round(float(masks[n].sum()) * ha, 2) for n in written}
    if debug or written:
        print("  edges  : " + (", ".join(f"{n} {rep['layers_ha'][n]:g} ha" for n in written)
                               or "no edge layers"))
    return rep
