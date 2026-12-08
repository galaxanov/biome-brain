"""Phase 5: Arma Reforger / Enfusion handoff.

Biome Brain does not write Enfusion `.ent`/`.layer` text itself. It feeds the
tubalainen map generator, which turns a forests GeoJSON into one closed
`SplineShapeEntity` per polygon and (when a prefab is cataloged) attaches a
Forest Generator. The generator's `forest_type_from_osm()` reads `leaf_type`
(needleleaved/broadleaved/mixed) and `type` (scrub/heath) to pick the forest
type, so we set those keys directly — no generator change is needed.

This module emits three things into the handoff directory:

  * ``biome_forests.geojson`` — WGS84 polygons, one per (woody biome, density
    class). Properties carry `leaf_type`/`type`/`forest_type` for the generator
    plus `biome`/`cwhr`/`density_class`/`density_factor` for us. The generator
    (or the user) passes this as its `forest_features` instead of OSM woodland.
  * ``surface_*.png`` — 8-bit grayscale surface masks (0 = absent, 255 = full)
    aligned to the biome grid, one per surface class present, matching the
    generator's surface-mask contract (face-resolution grayscale 'L').
  * ``enfusion_mapping.json`` — the biome→forest_type→FG_*.et and biome→surface
    tables, with FG_*/surface prefab paths left EMPTY for the user to fill from
    their own Reforger install (mirrors config/forests.py::KNOWN_FOREST_PREFABS).

The FG_*.et prefab paths are install-specific and MUST be confirmed by the user
in Workbench; until then the generator emits spline-only vegetation (still
valid). Surface masks for the real export must be N x N on the square terrain —
the per-window masks here are a format demo.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import json
import os

import numpy as np

from .area import TerrainArea

# Forest-type per biome key: coniferous | deciduous | mixed | redwood | riparian
# | scrub, or None (grass/crop/wetland get no vegetation spline, only a surface
# mask). The Workbench plugin picks a Reforger forest generator per type and
# swaps species Big Sur does not have (birch) for the closest it does
# (BB_Features.c DefaultForestPrefab / SwapSpecies): redwood grows tall spruce,
# oak woodland hornbeam, riparian alder and crack willow.
FOREST_TYPE_BY_BIOME = {
    "redwood": "redwood",
    "closed_cone_pine_cypress": "coniferous",
    "santa_lucia_mixed_conifer": "coniferous",
    "ponderosa_pine": "coniferous",
    "montane_hardwood": "deciduous",
    "blue_oak_woodland": "deciduous",
    "coastal_oak_woodland": "deciduous",
    "valley_oak_woodland": "deciduous",
    "valley_foothill_riparian": "riparian",
    "eucalyptus": "deciduous",
    "deciduous_orchard": "deciduous",
    "montane_hardwood_conifer": "mixed",
    "mixed_chaparral": "scrub",
    "chamise_redshank_chaparral": "scrub",
    "coastal_scrub": "scrub",
}
# OSM-style keys the generator's forest_type_from_osm() consumes.
_LEAF_TYPE = {"coniferous": "needleleaved", "deciduous": "broadleaved", "mixed": "mixed",
              "redwood": "needleleaved", "riparian": "broadleaved"}
# Forest types the generators fill with trees (scrub is bushes).
TREE_FOREST_TYPES = ("coniferous", "deciduous", "mixed", "redwood", "riparian")

# Surface class per biome key (generator surface vocabulary). Woody floors +
# grass/crop/water_edge. Unlisted biomes fall back by kind.
SURFACE_BY_BIOME = {
    "redwood": "pine_floor", "closed_cone_pine_cypress": "pine_floor",
    "santa_lucia_mixed_conifer": "pine_floor", "ponderosa_pine": "pine_floor",
    "montane_hardwood": "forest_floor", "blue_oak_woodland": "forest_floor",
    "coastal_oak_woodland": "forest_floor", "valley_oak_woodland": "forest_floor",
    "valley_foothill_riparian": "forest_floor", "eucalyptus": "forest_floor",
    "montane_hardwood_conifer": "forest_floor",
    "deciduous_orchard": "crop", "vineyard": "crop",
    "mixed_chaparral": "chaparral", "chamise_redshank_chaparral": "chaparral",
    "coastal_scrub": "scrub",
    "annual_grassland": "grass", "perennial_grassland": "grass",
    "pasture": "grass", "wet_meadow": "grass",
    "saline_emergent_wetland": "water_edge",
}
SURFACE_BY_KIND = {"forest": "forest_floor", "scrub": "scrub",
                   "grass": "grass", "water_edge": "water_edge", "rock": "rock"}
# Grayscale value per surface class for the combined preview (generator values).
SURFACE_GRAY = {"asphalt": 128, "gravel": 160, "crop": 145, "dirt": 140,
                "grass": 100, "forest_floor": 80, "pine_floor": 70,
                "rock": 200, "sand": 220, "water_edge": 180,
                "scrub": 90, "dune": 210, "road_bed": 150, "riverbed": 170,
                "chaparral": 85}
# No-biome land behind the beach (CALVEG barren/marine dunes) reads as dune
# grass, not bare sand, within this far of the sea and below this height. The
# beach band itself stays sand, and built-up land (DEVELOPED_CALVEG, OSM urban)
# is grass instead.
DEVELOPED_CALVEG = ("URB",)   # CWHR urban
DUNE_MAX_COAST_M = 600.0
DUNE_MAX_ELEV_M = 40.0
BEACH_BAND_M = 30.0
DUNE_NDVI_MIN = -0.07     # with satellite imagery: above bare sand (NAIP Big Sur: sand
                          # ~ -0.16, dry-season dune plants and scrub ~ -0.02)


# Leaf subtype inferred from the biome key for forest-kind biomes that are not
# in the explicit species map. Conifer tokens win over broadleaf so a mixed
# conifer reads coniferous; any woody biome left unclassified falls back to
# "mixed", which still emits trees.
_CONIFER_TOKENS = ("conifer", "pine", "fir", "redwood", "cypress", "juniper",
                   "pinyon", "sequoia", "cedar", "spruce")
_BROADLEAF_TOKENS = ("oak", "hardwood", "broadleaf", "aspen", "alder",
                     "eucalyptus", "savanna")
_NON_WOODY_KEYS = {"vineyard"}    # scrub-kind by surface, but grows no trees


def forest_type_for(biome) -> str | None:
    """coniferous | deciduous | mixed | scrub, or None (no vegetation spline).

    The explicit per-species map wins. Otherwise fall back to the profile's own
    `kind`, so every woody biome in every profile emits a vegetation spline, not
    only the Big Sur CALVEG species. Before this, the worldwide (Fetch) profile
    and the ca-* presets emitted zero forest polygons."""
    ft = FOREST_TYPE_BY_BIOME.get(biome.key)
    if ft is not None:
        return ft
    if biome.key in _NON_WOODY_KEYS:
        return None
    kind = getattr(biome, "kind", None)
    if kind == "scrub":
        return "scrub"
    if kind == "forest":
        parts = set(biome.key.split("_"))        # whole words, so "subalpine" != "pine"
        if parts & {"redwood", "sequoia"}:
            return "redwood"
        if "riparian" in parts:
            return "riparian"
        if parts & set(_CONIFER_TOKENS):
            return "coniferous"
        if parts & set(_BROADLEAF_TOKENS):
            return "deciduous"
        return "mixed"
    return None


def surface_for(biome) -> str:
    if biome.key not in SURFACE_BY_BIOME and biome.kind == "scrub" and "chaparral" in biome.key:
        return "chaparral"           # chamise_chaparral, montane_chaparral, ...
    return SURFACE_BY_BIOME.get(biome.key) or SURFACE_BY_KIND.get(biome.kind, "grass")


# --------------------------------------------------------------------------- #
# Vegetation GeoJSON (drop-in forest_features for the generator)
# --------------------------------------------------------------------------- #
def build_vegetation_features(biome_id, area: TerrainArea, biomes, density_class=None,
                              *, min_area_m2=200, min_hole_m2=25, simplify_m=1.5):
    """FeatureCollection (WGS84) of woody-biome patches, one feature per
    (biome, density class). Only biomes with a forest_type produce features."""
    import geopandas as gpd
    import rasterio.features
    import shapely
    from shapely.geometry import shape
    from .export import _polygon_parts, _drop_small_holes

    polys, props = [], []
    for spec in biomes:
        ft = forest_type_for(spec)
        if ft is None:
            continue
        base = (biome_id == spec.code)
        if not base.any():
            continue
        classes = [1, 2, 3] if density_class is not None else [0]
        for cls in classes:
            mask = base & (density_class == cls) if density_class is not None else base
            if not mask.any():
                continue
            for geom, _ in rasterio.features.shapes(mask.astype("uint8"), mask=mask,
                                                    transform=area.transform, connectivity=8):
                g = shapely.make_valid(shape(geom))
                for part in _polygon_parts(g):
                    if part.area < min_area_m2:
                        continue
                    part = _drop_small_holes(part, min_hole_m2)
                    part = shapely.make_valid(part.simplify(simplify_m, preserve_topology=True))
                    for p2 in _polygon_parts(part):
                        if p2.area < min_area_m2:
                            continue
                        polys.append(p2)
                        props.append({
                            "biome": spec.key, "cwhr": _cwhr_of(spec),
                            "forest_type": ft, "leaf_type": _LEAF_TYPE.get(ft, ""),
                            "type": "scrub" if ft == "scrub" else "forest",
                            "density_class": int(cls),
                            "area_m2": round(p2.area, 1),
                        })
    if polys:
        return gpd.GeoDataFrame(props, geometry=polys, crs=area.crs).to_crs(4326)
    # Empty result still honors the output contract: WGS84, full property schema.
    cols = ["biome", "cwhr", "forest_type", "leaf_type", "type", "density_class", "area_m2"]
    return gpd.GeoDataFrame({c: [] for c in cols}, geometry=[], crs="EPSG:4326")


def _cwhr_of(spec) -> str:
    codes = spec.claim_codes("calveg")
    return codes[0] if codes else ""


# --------------------------------------------------------------------------- #
# Surface masks (8-bit grayscale, one per class present)
# --------------------------------------------------------------------------- #
def developed_mask(reg, shape):
    """Built-up land: CALVEG's urban type (CWHR URB) or OSM's urban class."""
    from . import calveg, osm
    m = np.zeros(shape, bool)
    code, codes = reg.get("calveg_code"), reg.get("calveg_codes")
    if code is not None and codes and code.shape == shape:
        m |= calveg.mask_for_codes(code, codes, DEVELOPED_CALVEG)
    osm_code = reg.get("osm_code")
    if osm_code is not None and osm_code.shape == shape:
        m |= osm_code == osm.CLASS_CODE["urban"]
    return m


def dune_mask(biome_id, reg, ndvi=None):
    """Vegetated dunes and coastal flats: land with no biome, past the beach band
    (BEACH_BAND_M), within DUNE_MAX_COAST_M of the sea and below DUNE_MAX_ELEV_M,
    and not built up (developed_mask: Point Sur's ranch and light station are a
    CALVEG URB polygon with no biome). With an NDVI grid, only cells at least
    DUNE_NDVI_MIN green (bare sand, rock and pavement stay as they are)."""
    land = reg["land"]
    dc = reg.get("dist_coast_m")
    if dc is None:
        return np.zeros(biome_id.shape, bool)
    m = land & (biome_id == 0) & (dc > BEACH_BAND_M) & (dc <= DUNE_MAX_COAST_M)
    m &= ~developed_mask(reg, biome_id.shape)
    elev = reg.get("elev", reg.get("dem"))
    if elev is not None:
        m &= np.nan_to_num(elev, nan=1e9) < DUNE_MAX_ELEV_M
    if ndvi is not None and ndvi.shape == biome_id.shape:
        m &= np.nan_to_num(ndvi, nan=-1.0) >= DUNE_NDVI_MIN
    return m


def build_surface_masks(biome_id, reg, area: TerrainArea, biomes,
                        *, rock_slope_deg=38.0, scrub_rock_slope_deg=55.0,
                        ndvi=None):
    """Return {surface_class: uint8 mask (0/255)} for every class present.

    biome_id drives vegetation/ground classes; steep land adds `rock`; the
    coast fringe adds `sand` if dist_coast is in the registry. Scrub holds on
    far steeper ground than forest does (Big Sur's coastal sage covers 40-55
    degree slopes), so scrub cells turn to rock only from scrub_rock_slope_deg."""
    land = reg["land"]
    masks = {}

    def _add(name, m):
        if m.any():
            masks.setdefault(name, np.zeros(biome_id.shape, "uint8"))
            masks[name][m] = 255

    surf_of_code = {spec.code: surface_for(spec) for spec in biomes}
    for code, name in surf_of_code.items():
        _add(name, (biome_id == code) & land)
    _add("dune", dune_mask(biome_id, reg, ndvi))
    # built-up land with no biome (a ranch, a light station) is grass between the
    # buildings; unpainted it shows the terrain's bare base layer as a pale block
    _add("grass", land & (biome_id == 0) & developed_mask(reg, biome_id.shape))

    # rock: steep land overrides whatever ground class sat there
    slope = reg.get("slope_deg")
    if slope is not None:
        scrub_codes = [b.code for b in biomes if forest_type_for(b) == "scrub"]
        limit = np.where(np.isin(biome_id, scrub_codes), scrub_rock_slope_deg,
                         rock_slope_deg)
        rock = land & (slope >= limit)
        for name, m in masks.items():
            m[rock] = 0                       # steep cells leave their ground class
        _add("rock", rock)

    # sand: a thin shoreline fringe (optional, needs dist_coast)
    dc = reg.get("dist_coast_m")
    if dc is not None:
        sand = land & (dc <= max(area.cell_m, 2.0) * 3)
        _add("sand", sand)

    # road beds: bare ground under every road and trail, over whatever ground
    # class sat there, so the terrain's grass clutter does not grow through
    # the road meshes
    bed = reg.get("road_bed")
    if bed is not None and bed.shape == biome_id.shape:
        bed = bed.astype(bool) & land
        for m in masks.values():
            m[bed] = 0
        _add("road_bed", bed)
    # Drop any mask the rock override emptied, so we never write an all-zero PNG.
    return {k: v for k, v in masks.items() if v.any()}


def write_surface_masks(masks: dict, area: TerrainArea, out_dir: str) -> list[str]:
    from PIL import Image
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for name, arr in masks.items():
        p = os.path.join(out_dir, f"surface_{name}.png")
        Image.fromarray(arr, mode="L").save(p)
        written.append(p)
    # combined preview using the generator grayscale values
    preview = np.zeros(area.shape, "uint8")
    for name, arr in masks.items():
        preview[arr > 0] = SURFACE_GRAY.get(name, 120)
    Image.fromarray(preview, mode="L").save(os.path.join(out_dir, "surface_preview.png"))
    return written


# --------------------------------------------------------------------------- #
# Mapping manifest (user fills FG_*/surface prefab paths)
# --------------------------------------------------------------------------- #
def build_mapping(biomes) -> dict:
    forest = {}
    for spec in biomes:
        ft = forest_type_for(spec)
        if ft is None:
            continue
        forest.setdefault(ft, {"biomes": [], "fg_prefab": ""})
        forest[ft]["biomes"].append(spec.key)
    surfaces = {}
    for spec in biomes:
        s = surface_for(spec)
        surfaces.setdefault(s, {"gray": SURFACE_GRAY.get(s, 120), "biomes": []})
        surfaces[s]["biomes"].append(spec.key)
    return {
        "note": "Fill fg_prefab with confirmed FG_*.et paths from YOUR Reforger "
                "install (Resource Browser -> search 'FG_Forest'). Empty = "
                "spline-only vegetation (still valid). Mirrors "
                "config/forests.py::KNOWN_FOREST_PREFABS in the map generator.",
        "forest_types": forest,
        "surfaces": surfaces,
    }


# Paint order for the terrain material stack: bottom (base) first, each later
# layer painted over it where its mask is set. Ground before cover before hard
# surfaces, so rock/sand/asphalt read on top of grass/forest floor.
SURFACE_PAINT_ORDER = ["grass", "crop", "dirt", "scrub", "chaparral", "forest_floor", "pine_floor",
                       "dune", "water_edge", "gravel", "asphalt", "sand", "rock",
                       "riverbed", "road_bed"]


def build_surface_layers(masks: dict, materials: dict | None = None) -> dict:
    """An ordered, importable terrain-material layer stack for the masks present.

    One entry per surface class, bottom-to-top paint order. `material_prefab` is
    the profile's `output.surface_materials` entry for that surface, else EMPTY:
    Write-SurfaceLayers.ps1 then uses its default material for the surface."""
    materials = materials or {}
    present = [n for n in SURFACE_PAINT_ORDER if n in masks]
    present += [n for n in masks if n not in SURFACE_PAINT_ORDER]  # any extras last
    layers = []
    for i, name in enumerate(present):
        layers.append({
            "order": i,                       # 0 = base, painted first
            "surface": name,
            "mask": f"surface_{name}.png",
            "gray": SURFACE_GRAY.get(name, 120),
            "material_prefab": str(materials.get(name) or ""),
        })
    return {
        "note": "Paint order is bottom-to-top: layer 0 is the base, each later "
                "layer paints over it where surface_<name>.png is white (255). "
                "An empty material_prefab takes Write-SurfaceLayers.ps1's default "
                "for the surface; set one per surface in the profile's "
                "output.surface_materials. Masks must be N x N on the square terrain.",
        "layers": layers,
    }


VEG_OUTLINES = "vegetation_outlines.txt"

# Tree budget. Every tree is a static entity that every client loads on join,
# and Big Sur village at full density (205,000 trees on 261 ha) crashed
# Workbench out of GPU memory. So the generator densities are scaled down to
# keep a map near this many trees. Sparse ground gets a lower share.
FOREST_TREE_BUDGET = 60_000
# Planted trees per hectare at density scale 1, measured on the village's
# merged areas (254 ha): scale 0.06 planted 29/ha and scale 0.36 planted
# 180/ha, both ~500/ha per unit of scale. Small areas plant more per hectare
# (their outline rows are a bigger part of them).
FOREST_TREES_PER_HA = 500.0
DENSITY_CLASS_SCALE = {0: 0.75, 1: 0.5, 2: 0.75, 3: 1.0}
# How much of the budget each forest type keeps, relative to the rest. Redwood
# stands are closed canopy (scouting photos of the redwood creeks) and bank
# trees a dense band, so those are thinned least; the oak and pine woodland
# around them gives up the difference. The map total stays at the budget.
FOREST_TYPE_WEIGHT = {"redwood": 2.5, "riparian": 1.5}
FOREST_MIN_SCALE = 0.02
# Real tree density from lidar (lidar.py, the profile's sources.canopy). With a
# canopy-height raster, each forest area's density scale is its canopy cover:
# the share of its ground under crowns of CANOPY_MIN_HEIGHT_M or more. A
# generator at scale 1 is closed forest, so 62% cover plants 62% of that.
# CANOPY_SCALE_PER_COVER tunes a forest type whose stand-in crowns are much
# wider or narrower than the real ones. The per-map tree budget becomes a
# ceiling per km2 of land, FOREST_TREES_PER_KM2_MAX, so a big map is not
# thinned to a small map's total; it only bites where real forest is denser
# than a server can carry, and then thins every area by the same factor.
CANOPY_MIN_HEIGHT_M = 2.0
CANOPY_SCALE_PER_COVER: dict = {}
FOREST_TREES_PER_KM2_MAX = 15_000.0
# Few, large generator areas. Workbench's memory grows with every forest
# generator, whatever its size: Big Sur village's 514 tree areas (split by biome
# and density class, median 600 m2) ran it out of memory with only 12,500 trees
# planted. So areas of one forest type are merged (closing gaps under
# VEG_MERGE_GAP_M), patches under VEG_MIN_AREA_M2 are dropped, and a merged
# area is cut into hole-free pieces at every clearing of VEG_MIN_CLEARING_M2 or
# more (a generator fills one outline, holes and all). Village: 793 -> ~95.
VEG_MERGE_GAP_M = 1.5
VEG_MIN_AREA_M2 = 1000.0
VEG_MIN_CLEARING_M2 = 500.0
# A patch of one tree type under this size that touches a larger patch of
# another tree type is planted by that neighbour's generator instead: a 1 ha
# coniferous sliver inside mixed forest becomes mixed. Village: 58 -> 38 tree
# areas, same cover. (At 5 ha most of the redwood folds away.) Scrub is never
# folded into trees, nor trees into scrub.
VEG_FOLD_M2 = 20_000.0


def forest_density_scale(areas, budget: float = FOREST_TREE_BUDGET,
                         weights: dict | None = None) -> list[float]:
    """Generator density scale per area. `areas` is a list of (forest_type,
    density_class, area_m2); a float in place of the class is its share
    directly (a merged area's area-weighted DENSITY_CLASS_SCALE). Scrub areas
    keep 1.0 (they are single bushes or brushland, not trees); tree areas get
    DENSITY_CLASS_SCALE times FOREST_TYPE_WEIGHT times one factor f, each at
    most 1, with f chosen so the expected planted count meets `budget`:
    sum(ha * TREES_PER_HA * min(1, class * weight * f)) = budget. `weights`
    replaces FOREST_TYPE_WEIGHT ({} for none)."""
    weights = FOREST_TYPE_WEIGHT if weights is None else weights

    def share(dc):
        return float(dc) if isinstance(dc, float) else DENSITY_CLASS_SCALE.get(dc, 0.75)

    trees = [(a / 10_000.0 * FOREST_TREES_PER_HA, share(dc) * weights.get(ft, 1.0))
             for ft, dc, a in areas if ft != "scrub"]

    def planted(f):
        return sum(n * min(1.0, max(FOREST_MIN_SCALE, w * f)) for n, w in trees)

    f = 1.0
    if budget and trees and planted(f) > budget:
        lo, hi = 0.0, f
        for _ in range(40):                          # planted() rises with f
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if planted(mid) <= budget else (lo, mid)
        f = lo
    return [1.0 if ft == "scrub" else
            round(min(1.0, max(FOREST_MIN_SCALE,
                               share(dc) * weights.get(ft, 1.0) * f)), 3)
            for ft, dc, _ in areas]


def canopy_cover(polys, chm_path: str, min_height_m: float = CANOPY_MIN_HEIGHT_M) -> list:
    """Canopy cover (0..1) of each polygon (map CRS) from a lidar canopy-height
    raster (lidar.canopy_height: uint8 half metres, 255 = no land): the share
    of its land cells with crowns of min_height_m or more. None where the
    raster does not cover the polygon."""
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.windows import from_bounds
    from .lidar import CHM_NODATA, CHM_STEP_M
    thr = int(np.ceil(min_height_m / CHM_STEP_M))
    out = []
    with rasterio.open(chm_path) as ds:
        for poly in polys:
            w = from_bounds(*poly.bounds, transform=ds.transform).round_offsets().round_lengths()
            a = ds.read(1, window=w, boundless=True, fill_value=CHM_NODATA)
            if a.size == 0:
                out.append(None)
                continue
            inside = geometry_mask([poly], out_shape=a.shape, invert=True,
                                   transform=ds.window_transform(w))
            land = inside & (a != CHM_NODATA)
            n = int(land.sum())
            out.append(float(((a >= thr) & land).sum()) / n if n else None)
    return out


def _hole_free(poly, min_hole_m2: float, depth: int = 0) -> list:
    """Cut a polygon into pieces with no hole of min_hole_m2 or more, by
    splitting it across its biggest hole until none is left. Smaller holes are
    dropped (filled)."""
    from shapely.geometry import Polygon, box
    holes = [Polygon(h) for h in poly.interiors if Polygon(h).area >= min_hole_m2]
    if not holes or depth > 60:
        return [Polygon(poly.exterior)]
    c = max(holes, key=lambda h: h.area).centroid
    x0, y0, x1, y1 = poly.bounds
    if x1 - x0 >= y1 - y0:          # cut the short way across
        halves = (box(x0 - 1, y0 - 1, c.x, y1 + 1), box(c.x, y0 - 1, x1 + 1, y1 + 1))
    else:
        halves = (box(x0 - 1, y0 - 1, x1 + 1, c.y), box(x0 - 1, c.y, x1 + 1, y1 + 1))
    out = []
    for half in halves:
        g = poly.intersection(half)
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon" and p.area > 0:
                out += _hole_free(p, min_hole_m2, depth + 1)
    return out


def expected_forest_trees(areas, scales) -> float:
    """Trees the forest generators are expected to plant at these scales."""
    return sum(a / 10_000.0 * FOREST_TREES_PER_HA * s
               for (ft, _, a), s in zip(areas, scales) if ft != "scrub")


def _union(geoms):
    """unary_union, retried on a 1 cm grid when GEOS meets a topology it cannot
    resolve (a big map's thousands of buffered forest polygons can)."""
    import shapely
    from shapely.errors import GEOSException
    try:
        return shapely.unary_union(geoms)
    except GEOSException:
        return shapely.unary_union(shapely.set_precision(geoms, 0.01), grid_size=0.01)


def _close(geoms, gap: float):
    """Merge polygons less than 2 * gap apart: grow each by gap, union, shrink
    back. Square (mitre) corners: the polygons are traced from the raster, so
    their edges are a staircase, and round corners would put an arc on every
    step (11x the points and 8x the time on a 20 km map, for under 1% of
    area)."""
    grown = [g.buffer(gap, join_style="mitre") for g in geoms]
    return _union(grown).buffer(-gap, join_style="mitre")


def _fold_small_patches(veg, small_m2: float = VEG_FOLD_M2, gap: float = VEG_MERGE_GAP_M,
                        rounds: int = 4):
    """Relabel the forest_type of small tree patches to the larger tree type
    they share the most ground with (see VEG_FOLD_M2). `veg` is in a metric
    CRS; returns a copy."""
    import shapely
    from shapely.strtree import STRtree
    from .export import _polygon_parts
    if small_m2 <= 0 or veg is None or not len(veg) or "forest_type" not in veg.columns:
        return veg
    veg = veg.copy()
    ft_col = veg["forest_type"].fillna("").astype(str)
    is_tree = (ft_col != "") & (ft_col != "scrub")
    if not is_tree.any():
        return veg
    sindex = veg.sindex
    for _ in range(rounds):
        ft_col = veg["forest_type"].fillna("").astype(str)
        patches = []                       # (forest_type, polygon)
        for ft in sorted(set(ft_col[is_tree])):
            geoms = [g for g in veg.geometry[(ft_col == ft) & is_tree] if g is not None]
            merged = _close([shapely.make_valid(g) for g in geoms], gap)
            patches += [(ft, p) for p in _polygon_parts(merged)]
        if len(patches) < 2:
            break
        tree = STRtree([p for _, p in patches])
        relabel = {}                       # row position -> new forest type
        for ft, p in patches:
            if p.area >= small_m2:
                continue
            reach = p.buffer(gap + 0.5)
            best, shared = None, 0.0
            for j in tree.query(reach):
                ft2, p2 = patches[int(j)]
                if ft2 == ft or p2.area <= p.area:
                    continue
                a = reach.intersection(p2).area
                if a > shared:
                    best, shared = ft2, a
            if best is None:
                continue
            for i in sindex.query(p, predicate="intersects"):
                i = int(i)
                if is_tree.iloc[i] and ft_col.iloc[i] == ft and i not in relabel:
                    relabel[i] = best
        if not relabel:
            break
        col = veg.columns.get_loc("forest_type")
        for i, ft2 in relabel.items():
            veg.iat[i, col] = ft2
    return veg


def write_vegetation_outlines(veg, crs, bounds, out_path: str, *, simplify_m: float = 2.0,
                              fg_prefabs: dict | None = None,
                              tree_budget: float = FOREST_TREE_BUDGET,
                              clear=None, riparian=None, canopy: str | None = None,
                              land_km2: float | None = None) -> int:
    """The vegetation polygons as plain outlines in map metres, for the Workbench
    plugin (it has no GeoJSON or projection support). One block per outer ring:

        AREA <forest_type> <density_class> <biome> <fg prefab or -> <density scale>
        <x> <z>          (local metres: SW corner = 0,0, X east, Z north)
        ...
        END

    Small tree patches are folded into the tree type around them
    (VEG_FOLD_M2), areas of one forest type are merged and cut into hole-free pieces at the
    clearings (see VEG_MERGE_GAP_M), clipped to the map and simplified; the
    density class and biome written are the piece's largest. `fg_prefabs` maps forest_type -> prefab when
    the user filled them in enfusion_mapping.json; '-' lets the plugin choose.
    The density scale (forest_density_scale) multiplies the generator's tree
    densities. `clear` (a polygon in local metres, e.g. the river water from
    roadlayer.river_channels) is cut out of every area first. `riparian` (local
    metres, roadlayer.riparian_strip) becomes its own 'riparian' forest, cut out
    of every other area, so the bank trees replace what grew there rather than
    adding to it (the tree budget covers them). With `canopy` (a lidar
    canopy-height GeoTIFF in `crs`) each tree area's density is its real
    canopy cover, held under FOREST_TREES_PER_KM2_MAX per km2 of `land_km2`
    (default: the whole map square) instead of `tree_budget`. Returns the
    number of areas written."""
    import shapely
    from shapely.geometry import box
    from .export import _polygon_parts

    left, bottom, right, top = bounds
    clip = box(left, bottom, right, top)
    if veg is not None and len(veg):
        veg = veg.to_crs(crs) if veg.crs is not None else veg.set_crs(4326).to_crs(crs)
        veg = _fold_small_patches(veg.reset_index(drop=True))
        if clear is not None and not clear.is_empty:
            from shapely import affinity
            cut = affinity.translate(clear, xoff=left, yoff=bottom)
            veg = veg.copy()
            veg["geometry"] = [g.difference(cut) if g is not None and g.intersects(cut) else g
                               for g in veg.geometry]
            veg = veg[~veg.geometry.is_empty]
    if riparian is not None and not riparian.is_empty:
        import geopandas as gpd
        from shapely import affinity
        strip = affinity.translate(riparian, xoff=left, yoff=bottom).intersection(clip)
        if clear is not None and not clear.is_empty:
            strip = strip.difference(affinity.translate(clear, xoff=left, yoff=bottom))
        if not strip.is_empty:
            row = gpd.GeoDataFrame({"forest_type": ["riparian"], "density_class": [3],
                                    "biome": ["valley_foothill_riparian"]},
                                   geometry=[strip], crs=crs)
            if veg is not None and len(veg):
                veg = veg.copy()
                veg["geometry"] = [g.difference(strip) if g is not None and g.intersects(strip) else g
                                   for g in veg.geometry]
                veg = veg[~veg.geometry.is_empty]
                import pandas as pd
                veg = gpd.GeoDataFrame(pd.concat([veg, row], ignore_index=True), crs=crs)
            else:
                veg = row
    blocks = []          # (ft, density_class, class share, biome, prefab, area_m2, pts)
    if veg is not None and len(veg) and "forest_type" in veg.columns:
        from shapely.strtree import STRtree
        for ft, grp in veg.groupby(veg["forest_type"].fillna("").astype(str), sort=True):
            if not ft:
                continue
            prefab = (fg_prefabs or {}).get(ft) or "-"
            src = []                                  # (geometry, density class, biome)
            for geom, (_, row) in zip(grp.geometry, grp.iterrows()):
                if geom is None:
                    continue
                g = shapely.make_valid(geom).intersection(clip)
                if g.is_empty:
                    continue
                dc = row.get("density_class")
                dc = int(dc) if dc is not None and dc == dc else 0
                src.append((g, dc, row.get("biome") or "-"))
            if not src:
                continue
            tree = STRtree([g for g, _, _ in src])
            merged = _close([g for g, _, _ in src], VEG_MERGE_GAP_M).intersection(clip)
            for poly in _polygon_parts(merged):
                if poly.area < VEG_MIN_AREA_M2:
                    continue
                for piece in _hole_free(poly, VEG_MIN_CLEARING_M2):
                    if piece.area < VEG_MIN_CLEARING_M2:
                        continue
                    w = share = 0.0
                    by_class, by_biome = {}, {}
                    for i in tree.query(piece):
                        g, dc, biome = src[int(i)]
                        a = g.intersection(piece).area
                        if a <= 0:
                            continue
                        w += a
                        share += a * DENSITY_CLASS_SCALE.get(dc, 0.75)
                        by_class[dc] = by_class.get(dc, 0.0) + a
                        by_biome[biome] = by_biome.get(biome, 0.0) + a
                    if w <= 0:
                        continue
                    ring = piece.exterior.simplify(simplify_m)
                    pts = list(ring.coords)[:-1]
                    if len(pts) < 3:
                        continue
                    blocks.append((ft, max(by_class, key=by_class.get), share / w,
                                   max(by_biome, key=by_biome.get), prefab, piece.area, pts,
                                   piece))
    if canopy and os.path.exists(canopy) and blocks:
        covers = canopy_cover([b[7] for b in blocks], canopy)
        km2 = land_km2 if land_km2 is not None else (right - left) * (top - bottom) / 1e6
        scales = forest_density_scale(
            [(b[0], b[2] if c is None else max(FOREST_MIN_SCALE,
                                               c * CANOPY_SCALE_PER_COVER.get(b[0], 1.0)), b[5])
             for b, c in zip(blocks, covers)],
            FOREST_TREES_PER_KM2_MAX * km2, weights={})
    else:
        scales = forest_density_scale([(b[0], b[2], b[5]) for b in blocks], tree_budget)
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w") as f:
        f.write("# Biome Brain vegetation outlines: local metres (SW corner = 0,0, "
                "X east, Z north). AREA <forest_type> <density_class> <biome> <prefab|-> "
                "<density_scale>\n")
        for (ft, dc, _, biome, prefab, _, pts, _), s in zip(blocks, scales):
            f.write(f"AREA {ft} {dc} {biome} {prefab} {s:g}\n")
            for x, y in pts:
                f.write(f"{x - left:.2f} {y - bottom:.2f}\n")
            f.write("END\n")
    return len(blocks)


def _fg_prefabs(mapping: dict) -> dict:
    return {k: v.get("fg_prefab") for k, v in (mapping.get("forest_types") or {}).items()
            if isinstance(v, dict) and v.get("fg_prefab")}


def _keep_user_prefabs(mapping: dict, path: str) -> None:
    """Carry the fg_prefab values a user filled into an existing
    enfusion_mapping.json over to a freshly built mapping, so a re-run does not
    reset them (and the vegetation outlines use them)."""
    if not os.path.exists(path):
        return
    try:
        with open(path) as f:
            old = _fg_prefabs(json.load(f))
    except (OSError, ValueError, AttributeError):
        return
    for ft, spec in (mapping.get("forest_types") or {}).items():
        if old.get(ft) and not spec.get("fg_prefab"):
            spec["fg_prefab"] = old[ft]


def write_bundle_vegetation_outlines(bundle_dir: str, crs=None, bounds=None, *,
                                     canopy: str | None = None,
                                     land_km2: float | None = None) -> int | None:
    """vegetation_outlines.txt for an already-built bundle (from its manifest, or
    crs and bounds when given, and handoff/biome_forests.geojson), with the
    river water of its rivers.layer cut out. None when the bundle has no
    vegetation file."""
    import geopandas as gpd
    hoff = os.path.join(bundle_dir, "handoff")
    src = os.path.join(hoff, "biome_forests.geojson")
    if not os.path.exists(src):
        return None
    if crs is None or bounds is None:
        with open(os.path.join(bundle_dir, "manifest.json")) as f:
            manifest = json.load(f)
        crs, bounds = manifest["crs"], manifest["grid"]["bounds"]
    mapping = {}
    mp = os.path.join(hoff, "enfusion_mapping.json")
    if os.path.exists(mp):
        with open(mp) as f:
            mapping = json.load(f)
    veg = gpd.read_file(src)
    from .roadlayer import river_channels, riparian_strip
    layer = os.path.join(bundle_dir, "rivers.layer")
    return write_vegetation_outlines(veg, crs, bounds, os.path.join(hoff, VEG_OUTLINES),
                                     fg_prefabs=_fg_prefabs(mapping),
                                     clear=river_channels(layer),
                                     riparian=riparian_strip(layer, veg.to_crs(crs), bounds),
                                     canopy=canopy, land_km2=land_km2)


def canopy_path(profile) -> str | None:
    """The profile's lidar canopy-height raster (sources.canopy.path), if it
    exists on disk."""
    c = (profile.sources.get("canopy") or {}) if profile is not None else {}
    p = c.get("path") if isinstance(c, dict) else c
    return p if p and os.path.exists(p) else None


def export_enfusion(reg, biome_id, density_class, area: TerrainArea, profile,
                    out_dir: str, *, ndvi=None, veg=None, outlines: bool = True) -> dict:
    """Write the full Enfusion handoff into out_dir. Returns a small report.
    `veg`, the vegetation polygons when already traced (run-full stitches them
    tile by tile), saves tracing the whole map again. outlines=False leaves
    vegetation_outlines.txt to write_bundle_vegetation_outlines, for a caller
    that writes it once the rivers are known."""
    os.makedirs(out_dir, exist_ok=True)
    if veg is None:
        veg = build_vegetation_features(biome_id, area, profile.biomes, density_class,
                                        min_area_m2=(profile.output or {}).get("splines", {})
                                        .get("min_area_m2", 200))
    veg_path = os.path.join(out_dir, "biome_forests.geojson")
    veg.to_file(veg_path, driver="GeoJSON")

    masks = build_surface_masks(biome_id, reg, area, profile.biomes, ndvi=ndvi)
    # the pebble riverbed comes from the river export (roadlayer.
    # write_riverbed_surface); a handoff rewrite keeps it while the rivers stay
    bed = os.path.join(out_dir, "surface_riverbed.png")
    if os.path.exists(bed) and os.path.exists(os.path.join(os.path.dirname(
            os.path.abspath(out_dir)), "rivers.layer")):
        from PIL import Image
        with Image.open(bed) as im:
            arr = np.array(im.convert("L"))
        if arr.shape == biome_id.shape and arr.any():
            masks["riverbed"] = arr
    written = write_surface_masks(masks, area, out_dir)

    mapping = build_mapping(profile.biomes)
    map_path = os.path.join(out_dir, "enfusion_mapping.json")
    _keep_user_prefabs(mapping, map_path)
    with open(map_path, "w") as f:
        json.dump(mapping, f, indent=2)
    canopy = canopy_path(profile)
    land_km2 = float(reg["land"].sum()) * area.cell_m ** 2 / 1e6
    n_outlines = None
    if outlines:
        n_outlines = write_vegetation_outlines(veg, area.crs, area.bounds,
                                               os.path.join(out_dir, VEG_OUTLINES),
                                               fg_prefabs=_fg_prefabs(mapping),
                                               canopy=canopy, land_km2=land_km2)

    # An ordered, importable layer stack over those masks.
    layers = build_surface_layers(masks, (profile.output or {}).get("surface_materials"))
    with open(os.path.join(out_dir, "surface_layers.json"), "w") as f:
        json.dump(layers, f, indent=2)

    report = {
        "vegetation_polygons": int(len(veg)),
        "vegetation_outlines": n_outlines,
        "surface_masks": sorted(os.path.basename(p) for p in written),
        "surface_layers": [lyr["surface"] for lyr in layers["layers"]],
        "forest_types": sorted(mapping["forest_types"].keys()),
        "square_terrain_note": "surface_*.png must be N x N on the square export "
                               "terrain; window masks are a format demo.",
    }
    with open(os.path.join(out_dir, "handoff_report.json"), "w") as f:
        json.dump(report, f, indent=2)
    return report
