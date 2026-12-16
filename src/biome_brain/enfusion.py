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

from . import rio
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
# grass/crop/water_edge. Unlisted biomes fall back by key words (surface_for),
# then by kind. California's summer-dry ground has classes of its own:
# dry_grass (golden annual grass), oak_floor (leaf litter and dry grass under
# open oaks), redwood_floor (dark duff and ferns), sage_scrub (coastal sage).
SURFACE_BY_BIOME = {
    "redwood": "redwood_floor", "closed_cone_pine_cypress": "pine_floor",
    "santa_lucia_mixed_conifer": "pine_floor", "ponderosa_pine": "pine_floor",
    "montane_hardwood": "forest_floor", "blue_oak_woodland": "oak_floor",
    "coastal_oak_woodland": "oak_floor", "valley_oak_woodland": "oak_floor",
    "valley_foothill_riparian": "forest_floor", "eucalyptus": "forest_floor",
    "montane_hardwood_conifer": "forest_floor",
    "deciduous_orchard": "crop", "vineyard": "crop",
    "mixed_chaparral": "chaparral", "chamise_redshank_chaparral": "chaparral",
    "coastal_scrub": "sage_scrub",
    "annual_grassland": "dry_grass", "perennial_grassland": "dry_grass",
    "valley_grassland": "dry_grass", "coastal_grassland": "dry_grass",
    "pasture": "grass", "wet_meadow": "grass",
    "saline_emergent_wetland": "water_edge",
}
SURFACE_BY_KIND = {"forest": "forest_floor", "scrub": "scrub",
                   "grass": "grass", "water_edge": "water_edge", "rock": "rock"}
# Grayscale value per surface class for the combined preview (generator values).
SURFACE_GRAY = {"asphalt": 128, "gravel": 160, "crop": 145, "dirt": 140,
                "grass": 100, "forest_floor": 80, "pine_floor": 70,
                "rock": 200, "sand": 220, "wet_sand": 215, "water_edge": 180,
                "scrub": 90, "dune": 210, "road_bed": 150, "riverbed": 170,
                "chaparral": 85, "dry_grass": 110, "oak_floor": 75, "rocky_grass": 120,
                "canyon_floor": 55, "canyon_wall": 190,
                "redwood_floor": 60, "sage_scrub": 95,
                "dry_grass_green": 105, "dry_grass_bare": 130,
                # late edge layers (groundedges.py)
                "verge": 115, "creek_fringe": 120, "cut_bank": 145}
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

# Dune fields mapped as grassland (profile output.dune_fields, hand-drawn
# polygons: Point Sur's old dunes west of Highway 1 are CALVEG annual grass).
# Inside a polygon, grass whose ground is rough (the DEM minus its Gaussian of
# DUNE_FIELD_WINDOW_M, its standard deviation over the same window, above the
# field's relief_m) is dune field, and so is the grass within
# DUNE_FIELD_REACH_M of it (the swales and sand sheets between the hummocks;
# holes filled). The field is painted by the satellite: bare sand under
# DUNE_SAND_NDVI_MAX (single cells left out), wet swale (DUNE_SWALE_SURFACE,
# the olive green grass) over DUNE_SWALE_NDVI_MIN, dune grass (BeachGrass)
# between. Point Sur
# lidar: hummocks 1-4 m high, 4-7 per ha; terrace pasture 0.15 m mounds stay
# under 0.30 m. Without NDVI the whole field is dune.
DUNE_FIELD_WINDOW_M = 20.0
DUNE_FIELD_REACH_M = 16.0
DUNE_SAND_NDVI_MAX = 0.03
DUNE_SWALE_NDVI_MIN = 0.22
# The split is not a hard NDVI contour (sand ovals with crisp rims, a
# camouflage pattern from above): the sand limit rises by DUNE_CREST_SAND_NDVI
# on crests (ground above its Gaussian of sigma DUNE_CREST_SIGMA_M), where the
# wind keeps the sand open, and is warped by DUNE_EDGE_NOISE of world-fixed
# noise (edge_noise; 12 m and 4 m), so sand frays into the dune grass. A swale
# is only a hollow (ground below that Gaussian).
DUNE_CREST_SIGMA_M = 8.0
DUNE_CREST_SAND_NDVI = 0.06
DUNE_EDGE_NOISE = 0.05
# Even frayed, a sand patch met the dune grass along one line: from 25 m the
# field read as camouflage paint (hard-edged blobs), where the real field is
# sand and dune mat interlocking at the metre scale. So every edge of the
# field is dithered (fray_edges): across a band DUNE_SAND_FRAY_M wide the
# ground is sand or dune grass at random (world-fixed, a share running from
# all sand to none), in clumps of about FRAY_CLUMP_M (clump_random): single
# cells vanish in the terrain paint's 3 m blur, and the edge came back as one
# crisp contour. Swales fray over DUNE_SWALE_FRAY_M, the field's own outer
# edge into the grass beside it over DUNE_FIELD_FRAY_M, and the scrub inside
# the polygon and the field into each other over DUNE_SCRUB_FRAY_M (paint
# only: the biomes and the bushes stay). Sand goes no farther than
# DUNE_SAND_FRAY_NDVI over its limit (not onto green dune mat).
FRAY_CLUMP_M = 7.0
DUNE_SAND_FRAY_M = 18.0
DUNE_SWALE_FRAY_M = 6.0
DUNE_FIELD_FRAY_M = 14.0
DUNE_SCRUB_FRAY_M = 16.0
DUNE_SAND_FRAY_NDVI = 0.08
# Dune grass this green is painted as a swale too, hollow or not (paint only):
# the pale beach grass blades take the photo's green and read as mint.
DUNE_GREEN_NDVI_MIN = 0.25
# The wet swales of a dune field are painted the olive green grass of the
# golden family (dry_grass_green), not the stock coastal grass (water_edge):
# that read as a mint-green spring lawn in a summer field.
DUNE_SWALE_SURFACE = "dry_grass_green"

# Golden grass mottling (needs NDVI): one golden material on 41.5% of Point
# Sur's land, in patches up to 165 ha, where the real terrace is 10-40 m
# patches of green, gold and bare brown (NAIP: green 24%, near-bare 16%).
# With the bundle's satellite map the photo's own colour decides green against
# gold (grasscolor.py: the material nearer the photo's colour), and the NDVI
# only tells bare soil from dry grass. Without a photo, the NDVI alone splits
# the dry_grass cells, smoothed (Gaussian sigma GRASS_SMOOTH_M) and cleaned by
# a 3 x 3 majority: dry_grass_green over GRASS_GREEN_NDVI_MIN, dry_grass_bare
# under GRASS_BARE_NDVI_MAX (bare soil, trails and cattle tracks), golden
# dry_grass between.
GRASS_SMOOTH_M = 3.0
GRASS_GREEN_NDVI_MIN = 0.25
GRASS_BARE_NDVI_MAX = 0.0
# The limits are warped by GRASS_EDGE_NOISE of world-fixed noise (edge_noise,
# 20 m and 7 m), so green and bare patches fray into the gold instead of
# meeting it along a smooth NDVI contour (round bare discs, a straight seam).
GRASS_EDGE_NOISE = 0.05
# Bare patches (dry_grass_bare) narrower than GRASS_BARE_MIN_WIDTH_M are left
# golden (the small pale discs of a smoothed NDVI dip), and the rest fray into
# the gold over GRASS_BARE_FRAY_M (fray_edges), so none has a round rim.
GRASS_BARE_MIN_WIDTH_M = 14.0
GRASS_BARE_FRAY_M = 10.0
# On a map that paints golden dry_grass, built land with no biome (a ranch, a
# light station) and pasture are split as the dry grass is, not painted the
# stock lawn (Grass_01): that read as a mint-green spring meadow. Without a
# photo they are green over LAWN_NDVI_MIN. A wet meadow keeps the stock grass.
LAWN_NDVI_MIN = 0.25
# grass-kind biomes that keep the stock green grass under the pasture rule:
# a key with one of these whole words (wet_meadow, salt_marsh, seep_meadow...)
WET_GRASS_WORDS = frozenset({"wet", "marsh", "seep", "wetland", "fen", "bog", "spring"})


def is_wet_grass(biome) -> bool:
    """A wet grass-kind biome (WET_GRASS_WORDS in its key): it stays green."""
    return bool(set(str(getattr(biome, "key", "")).split("_")) & WET_GRASS_WORDS)
GRASS_SURFACES = ("grass", "dry_grass", "dry_grass_green", "dry_grass_bare")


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


# Forest keys with a needle floor that name no conifer word of their own.
_PINE_FLOOR_WORDS = {"ponderosa", "subalpine"}


def surface_for(biome) -> str:
    """Surface class of a biome: the explicit map, else key words (whole words of
    the key, so any profile's `live_oak_woodland` or `redwood_canyon` gets the
    right floor without being listed), else the biome's kind."""
    if biome.key in SURFACE_BY_BIOME:
        return SURFACE_BY_BIOME[biome.key]
    words = set(biome.key.split("_"))
    if biome.kind == "scrub":
        if "chaparral" in biome.key:
            return "chaparral"       # chamise_chaparral, montane_chaparral, ...
        if words & {"sage", "sagebrush", "coastal"}:
            return "sage_scrub"      # coastal_sage_scrub, sagebrush_steppe, ...
    elif biome.kind == "forest":
        if "redwood" in words:
            return "redwood_floor"   # redwood_canyon, redwood_forest
        if "oak" in words and words & {"woodland", "savanna"}:
            return "oak_floor"       # open oak stands; an oak *forest* keeps forest_floor
        if words & (set(_CONIFER_TOKENS) | _PINE_FLOOR_WORDS):
            return "pine_floor"      # mixed_conifer_forest, pinyon_juniper, ...
    return SURFACE_BY_KIND.get(biome.kind, "grass")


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


def beach_band(reg):
    """The strip by the sea that is beach whatever grows there: BEACH_BAND_M of
    it, its inner edge frayed by the shore step (shoreline.apply_shore) so it is
    no copy of the coast line."""
    band = (reg.get("shore") or {}).get("band")
    return band if band is not None else reg["dist_coast_m"] <= BEACH_BAND_M


def dune_mask(biome_id, reg, ndvi=None, field=None, sand=None):
    """Vegetated dunes and coastal flats: land with no biome, past the beach band
    (BEACH_BAND_M), within DUNE_MAX_COAST_M of the sea and below DUNE_MAX_ELEV_M,
    and not built up (developed_mask: Point Sur's ranch and light station are a
    CALVEG URB polygon with no biome). With an NDVI grid, only cells at least
    DUNE_NDVI_MIN green (bare sand, rock and pavement stay as they are).
    `field` (dune_field_masks) adds the dune grass of the profile's dune fields;
    `sand` (beach.sand_mask, profile output.beach) is bright beach sand and
    never dune."""
    land = reg["land"]
    dc = reg.get("dist_coast_m")
    m = np.zeros(biome_id.shape, bool)
    if dc is not None:
        m = land & (biome_id == 0) & ~beach_band(reg) & (dc <= DUNE_MAX_COAST_M)
        m &= ~developed_mask(reg, biome_id.shape)
        elev = reg.get("elev", reg.get("dem"))
        if elev is not None:
            m &= np.nan_to_num(elev, nan=1e9) < DUNE_MAX_ELEV_M
        if ndvi is not None and ndvi.shape == biome_id.shape:
            m &= np.nan_to_num(ndvi, nan=-1.0) >= DUNE_NDVI_MIN
    if field:
        m |= field["dune"]
    if sand is not None and sand.shape == m.shape:
        m &= ~sand
    return m


def _land_filled(dem, land=None):
    """`dem` as float64 with the cells off `land` (and the non-finite ones)
    taken from the nearest land cell: a window build carries the sea floor's
    depths there, a tiled bundle 0 m, and a filter must see the same ground."""
    from scipy import ndimage
    z = np.asarray(dem, "float64")
    ok = np.isfinite(z)
    if land is not None and land.shape == z.shape:
        ok &= land
    if ok.all():
        return z
    if not ok.any():
        return np.where(np.isfinite(z), z, 0.0)
    idx = ndimage.distance_transform_edt(~ok, return_distances=False, return_indices=True)
    return z[tuple(idx)]


def _relief_std(dem, cell_m: float, window_m: float = DUNE_FIELD_WINDOW_M, land=None):
    """Standard deviation, over window_m, of the ground minus its Gaussian of
    sigma window_m: the hummocks and ridges, not the slope they sit on. Cells
    off `land` take the nearest land height first (_land_filled)."""
    from scipy import ndimage
    z = _land_filled(dem, land)
    n = max(window_m / cell_m, 1.0)
    rel = z - ndimage.gaussian_filter(z, n)
    size = max(int(round(n)), 1)
    var = ndimage.uniform_filter(rel * rel, size) - ndimage.uniform_filter(rel, size) ** 2
    return np.sqrt(np.maximum(var, 0.0))


def _lattice_hash(i, j, seed: int):
    """Values in [-1, 1] for integer lattice points (i, j): a 32-bit mix, so
    the same world point gives the same value on every map and window."""
    m = np.uint64(0xFFFFFFFF)
    h = (i.astype("uint64") * np.uint64(0x9E3779B1) + j.astype("uint64") * np.uint64(0x85EBCA77)
         + np.uint64((seed * 0xC2B2AE3D) & 0xFFFFFFFF)) & m
    h ^= h >> np.uint64(15)
    h = (h * np.uint64(0x2C1B3C6D)) & m
    h ^= h >> np.uint64(12)
    h = (h * np.uint64(0x297A2D39)) & m
    h ^= h >> np.uint64(15)
    return (h.astype("float64") / 4294967295.0 * 2.0 - 1.0).astype("float32")


def _value_noise(transform, rows: slice, cols: slice, scale_m: float, seed: int):
    """Smooth value noise in [-1, 1] on lattice points scale_m apart in world
    metres, for the cells rows x cols of a north-up grid with this transform."""
    def axis(sl, start, step):
        c = np.arange(sl.start, sl.stop, dtype="float64")
        t = (start + (c + 0.5) * step) / scale_m
        i = np.floor(t)
        f = t - i
        return i.astype("int64"), (f * f * (3 - 2 * f)).astype("float32")
    ix, sx = axis(cols, transform.c, transform.a)
    iy, sy = axis(rows, transform.f, transform.e)
    ux, uy = np.unique(np.concatenate([ix, ix + 1])), np.unique(np.concatenate([iy, iy + 1]))
    gy, gx = np.meshgrid(uy, ux, indexing="ij")
    lat = _lattice_hash(gx, gy, seed)                              # (lattice rows, lattice cols)
    px, py = np.searchsorted(ux, ix), np.searchsorted(uy, iy)
    along = lat[:, px] * (1 - sx) + lat[:, px + 1] * sx          # (lattice rows, cols)
    return along[py] * (1 - sy)[:, None] + along[py + 1] * sy[:, None]


def edge_noise(transform, rows: slice, cols: slice, scales_m=(20.0, 7.0), seed: int = 0):
    """Two octaves of world-fixed value noise (_value_noise), weights 0.65 and
    0.35, about -1..1: warps the limits that split a surface, so patch edges
    fray instead of following a smooth contour. The same at a point whatever
    window or tile it is built in."""
    out = 0.65 * _value_noise(transform, rows, cols, scales_m[0], seed)
    out += 0.35 * _value_noise(transform, rows, cols, scales_m[1], seed + 1)
    return out.astype("float32")


def cell_random(transform, rows: slice, cols: slice, seed: int = 0):
    """A world-fixed random value in [0, 1) per cell of a north-up grid (the
    hash of the cell's world position): the same cell gives the same value on
    every map, window and strip."""
    cell = abs(transform.a)
    x = np.floor((transform.c + (np.arange(cols.start, cols.stop) + 0.5) * transform.a) / cell)
    y = np.floor((transform.f + (np.arange(rows.start, rows.stop) + 0.5) * transform.e) / cell)
    gy, gx = np.meshgrid(y.astype("int64"), x.astype("int64"), indexing="ij")
    return (_lattice_hash(gx, gy, seed) + 1.0) * 0.5 * 0.999999


def clump_random(transform, rows: slice, cols: slice, seed: int = 0, clump_m: float = FRAY_CLUMP_M):
    """Like cell_random, but neighbouring cells go together in clumps of about
    clump_m: world-fixed value noise plus a little per-cell noise, brought to
    a near-even spread over 0..1 by the normal distribution."""
    from scipy.special import ndtr
    n = 0.8 * _value_noise(transform, rows, cols, clump_m, seed)
    n = n + 0.2 * (2.0 * cell_random(transform, rows, cols, seed + 100) - 1.0)
    return np.clip(ndtr(n / 0.36), 0.0, 0.999999)


def fray_edges(mask, cell_m: float, width_m: float, rnd, allowed=None):
    """`mask` with its edges dithered: a cell within width_m / 2 of the edge
    (either side) is in it when its random value `rnd` (clump_random) is under
    a share running from 1 inside to 0 outside, so the area stays about the
    same and the edge becomes a band of speckle that the paint blur softens.
    `allowed` limits where it may grow. Local: within the band only the
    distance to the nearest edge counts, so strips padded by the band give the
    same result."""
    from scipy import ndimage
    half = width_m / 2.0
    if half <= cell_m * 0.5 or not mask.any() or mask.all():
        return mask & (allowed if allowed is not None else True)
    d_in = ndimage.distance_transform_edt(mask) * cell_m
    d_out = ndimage.distance_transform_edt(~mask) * cell_m
    s = np.where(mask, d_in - 0.5 * cell_m, 0.5 * cell_m - d_out)
    share = np.clip(0.5 + s / (2.0 * half), 0.0, 1.0)
    out = rnd < share
    if allowed is not None:
        out &= allowed
        # an edge it cannot grow across (a polygon, another surface) stays
        # where it was: no inward speckle without the outward half
        grow = allowed & ~mask
        out |= mask & (ndimage.distance_transform_edt(~grow) * cell_m > half + cell_m)
    return out


def dune_field_masks(biome_id, reg, area: TerrainArea, biomes, fields, ndvi=None,
                     photo=None) -> dict:
    """The profile's dune fields (profile.dune_fields) on the grid: {} without
    any, else {"field", "sand", "swale", "dune"} (bool), and three for the paint
    alone: "green" (dune grass over DUNE_GREEN_NDVI_MIN, painted as swale),
    "scrub_out" (scrub cells at the field's edge painted dune grass) and
    "scrub_in" (field cells painted as that scrub). The field is the land
    of a grass biome (surface dry_grass or grass) inside a polygon, below its
    max_elev_m, whose ground is rougher than its relief_m (_relief_std) or
    lies within DUNE_FIELD_REACH_M of such ground (relief_m 0: all of it).
    With NDVI it splits into bare sand, wet swale and dune grass (constants
    above); without, all of it is dune grass. With `photo` (grasscolor.
    photo_grid) the photo's colour, not the NDVI, says where it is green."""
    if not fields:
        return {}
    import rasterio.features
    from rasterio.transform import Affine
    from scipy import ndimage
    from shapely.geometry import Polygon
    shape = biome_id.shape
    rows, cols = shape
    cell = float(area.cell_m)
    land = reg["land"]
    grassy = [s.code for s in biomes if surface_for(s) in ("dry_grass", "grass")]
    elev = reg.get("elev", reg.get("dem"))
    dem = reg.get("dem", elev)
    reach = max(int(round(DUNE_FIELD_REACH_M / cell)), 0)
    pad = int(np.ceil(4 * DUNE_FIELD_WINDOW_M / cell)) + reach + 2
    inv = ~area.transform
    field = np.zeros(shape, bool)
    cand = np.zeros(shape, bool)                  # where the field may fray out
    shrubby = [s.code for s in biomes if forest_type_for(s) == "scrub"]
    bushy = np.zeros(shape, bool)                 # the scrub inside the polygons
    for f in fields:
        cc, rr = zip(*(inv * p for p in f["polygon"]))
        r0, r1 = max(int(np.floor(min(rr))), 0), min(int(np.ceil(max(rr))) + 1, rows)
        c0, c1 = max(int(np.floor(min(cc))), 0), min(int(np.ceil(max(cc))) + 1, cols)
        if r0 >= r1 or c0 >= c1:
            continue                               # not on this map
        sub = (slice(r0, r1), slice(c0, c1))
        inside = rasterio.features.rasterize(
            [Polygon(f["polygon"])], out_shape=(r1 - r0, c1 - c0),
            transform=area.transform * Affine.translation(c0, r0)).astype(bool)
        m = inside & land[sub] & np.isin(biome_id[sub], grassy)
        if elev is not None:
            m &= np.nan_to_num(elev[sub], nan=1e9) < f["max_elev_m"]
        cand[sub] |= m
        bushy[sub] |= inside & land[sub] & np.isin(biome_id[sub], shrubby)
        if f["relief_m"] > 0:
            if dem is None:
                continue
            # the relief of a padded window, so the filters see past the edge
            pr0, pr1 = max(r0 - pad, 0), min(r1 + pad, rows)
            pc0, pc1 = max(c0 - pad, 0), min(c1 + pad, cols)
            rough = _relief_std(dem[pr0:pr1, pc0:pc1], cell,
                                land=land[pr0:pr1, pc0:pc1]) > f["relief_m"]
            if reach:
                rough = ndimage.binary_dilation(rough, iterations=reach)
            rough = rough[r0 - pr0:r1 - pr0, c0 - pc0:c1 - pc0]
            m = ndimage.binary_fill_holes(m & rough) & m
        field[sub] |= m
    if not field.any():
        return {}
    # the field's own edge frays into the grass beside it, in its box padded
    # by the band (a 20 km map is 10240 cells a side)
    rr, cc = np.nonzero(field)
    fp = int(np.ceil(DUNE_FIELD_FRAY_M / cell)) + 2
    b = (slice(max(rr.min() - fp, 0), min(rr.max() + 1 + fp, rows)),
         slice(max(cc.min() - fp, 0), min(cc.max() + 1 + fp, cols)))
    field[b] = fray_edges(field[b], cell, DUNE_FIELD_FRAY_M,
                          clump_random(area.transform, b[0], b[1], seed=21), allowed=cand[b])
    del cand
    if not field.any():
        return {}
    sand = np.zeros(shape, bool)
    swale = np.zeros(shape, bool)
    turf = None                                    # green in the photo
    if photo is not None:
        from . import grasscolor
        turf = grasscolor.photo_index(photo[b], field[b], cell,
                                      ndvi[b] if ndvi is not None else None) > grasscolor.GREEN_INDEX_MIN
    if ndvi is not None and ndvi.shape == shape:
        fb = field[b]
        nd = ndvi[b]
        limit = DUNE_SAND_NDVI_MAX + DUNE_EDGE_NOISE * edge_noise(
            area.transform, b[0], b[1], scales_m=(12.0, 4.0), seed=11)
        hollow = None
        if dem is not None:
            p = int(np.ceil(4 * DUNE_CREST_SIGMA_M / cell)) + 2
            pr0, pr1 = max(b[0].start - p, 0), min(b[0].stop + p, rows)
            pc0, pc1 = max(b[1].start - p, 0), min(b[1].stop + p, cols)
            z = _land_filled(dem[pr0:pr1, pc0:pc1], land[pr0:pr1, pc0:pc1])
            rel = z - ndimage.gaussian_filter(z, DUNE_CREST_SIGMA_M / cell)
            rel = rel[b[0].start - pr0:b[0].stop - pr0, b[1].start - pc0:b[1].stop - pc0]
            limit = limit + DUNE_CREST_SAND_NDVI * (rel > 0)
            hollow = rel < 0
        ndf = np.nan_to_num(nd, nan=1.0)
        sb = ndimage.binary_opening(fb & (ndf < limit)) & fb
        # interlocking edges: sand and dune grass dithered across a band
        sb = fray_edges(sb, cell, DUNE_SAND_FRAY_M, clump_random(area.transform, b[0], b[1], seed=22),
                        allowed=fb & (ndf < limit + DUNE_SAND_FRAY_NDVI))
        wet = np.nan_to_num(nd, nan=-1.0) > DUNE_SWALE_NDVI_MIN if turf is None else turf
        wb = fb & ~sb & wet
        if hollow is not None:
            wb &= hollow
        wb = fray_edges(wb, cell, DUNE_SWALE_FRAY_M, clump_random(area.transform, b[0], b[1], seed=23),
                        allowed=fb & ~sb)
        sand[b], swale[b] = sb, wb
    dune = field & ~sand & ~swale
    green = np.zeros(shape, bool)
    if turf is not None:
        green[b] = dune[b] & turf
    elif ndvi is not None and ndvi.shape == shape:
        green = dune & (np.nan_to_num(ndvi, nan=-1.0) > DUNE_GREEN_NDVI_MIN)
    # scrub and field interlock as well
    sp = int(np.ceil(DUNE_SCRUB_FRAY_M / cell)) + 2
    s = (slice(max(b[0].start - sp, 0), min(b[0].stop + sp, rows)),
         slice(max(b[1].start - sp, 0), min(b[1].stop + sp, cols)))
    was = bushy[s]
    now = fray_edges(was, cell, DUNE_SCRUB_FRAY_M,
                     clump_random(area.transform, s[0], s[1], seed=25), allowed=was | field[s])
    scrub_out, scrub_in = np.zeros(shape, bool), np.zeros(shape, bool)
    scrub_out[s], scrub_in[s] = was & ~now, now & ~was
    return {"field": field, "sand": sand, "swale": swale, "dune": dune, "green": green,
            "scrub_out": scrub_out, "scrub_in": scrub_in}


def _fray_dune_paint(masks: dict, field: dict, biome_id, surf_of_code: dict, add) -> None:
    """The paint-only parts of dune_field_masks on the surface masks: green
    dune grass as swale, and the field and its scrub into each other."""
    from scipy import ndimage
    if field["green"].any():
        masks["dune"][field["green"]] = 0
        add(DUNE_SWALE_SURFACE, field["green"])
    if field["scrub_in"].any():
        # the nearest scrub's own surface, in the field's box
        src = np.isin(biome_id, [c for c, n in surf_of_code.items()
                                 if n in ("scrub", "sage_scrub", "chaparral")])
        rr, cc = np.nonzero(field["scrub_in"])
        p = 24
        b = (slice(max(rr.min() - p, 0), rr.max() + 1 + p), slice(max(cc.min() - p, 0), cc.max() + 1 + p))
        if src[b].any():
            iy, ix = ndimage.distance_transform_edt(~src[b], return_distances=False, return_indices=True)
            near = biome_id[b][iy, ix]
            take = np.zeros(biome_id.shape, bool)
            for m in masks.values():
                m[field["scrub_in"]] = 0
            for code, name in surf_of_code.items():
                take[b] = field["scrub_in"][b] & (near == code)
                if take.any():
                    add(name, take)
    if field["scrub_out"].any():
        for m in masks.values():
            m[field["scrub_out"]] = 0
        add("dune", field["scrub_out"])


def grass_mottling(dry, ndvi, cell_m: float, *, strip: int = 2048, transform=None, photo=None):
    """(green, bare) bool grids splitting the golden-grass cells `dry` by the
    satellite. With `photo` (the satellite map on the grid, grasscolor.
    photo_grid) a cell is green where the photo's own colour is nearer the
    green material's than the golden one's (grasscolor.photo_index over
    GREEN_INDEX_MIN), and bare where it is not green and the NDVI, smoothed
    with a Gaussian of sigma GRASS_SMOOTH_M, is under GRASS_BARE_NDVI_MAX.
    Without a photo it is green where that NDVI is over GRASS_GREEN_NDVI_MIN.
    `ndvi` may be None with a photo: then nothing is bare. Cells nothing is
    known of stay golden. Then a 3 x 3 majority of the three, so patches are
    at least about 50 m2. With the grid's `transform` the limits are warped by
    world-fixed noise (edge_noise). Worked in strips of rows (a 20 km map is
    10240 cells a side)."""
    from scipy import ndimage
    from . import grasscolor
    rows = dry.shape[0]
    green = np.zeros(dry.shape, bool)
    bare = np.zeros(dry.shape, bool)
    sigma = GRASS_SMOOTH_M / cell_m
    pad = int(np.ceil(4 * sigma)) + 2
    if photo is not None:
        pad = max(pad, grasscolor.index_reach(cell_m))
    if transform is not None:                     # the bare patches' opening and fray
        pad += int(np.ceil((GRASS_BARE_MIN_WIDTH_M + GRASS_BARE_FRAY_M) / cell_m)) + 2
    for a in range(0, rows, strip):
        b = min(a + strip, rows)
        pa, pb = max(a - pad, 0), min(b + pad, rows)
        d = dry[pa:pb]
        if not d[a - pa:b - pa].any():
            continue
        noise = 0.0
        if transform is not None:
            noise = edge_noise(transform, slice(pa, pb), slice(0, dry.shape[1]), seed=7)
        sm = np.full(d.shape, np.nan, "float32")
        if ndvi is not None:
            nd = np.asarray(ndvi[pa:pb], "float32")
            ok = np.isfinite(nd)
            num = ndimage.gaussian_filter(np.where(ok, nd, 0).astype("float32"), sigma)
            den = ndimage.gaussian_filter(ok.astype("float32"), sigma)
            np.divide(num, den, out=sm, where=den > 0.05)
            del num, den, nd, ok
            sm -= GRASS_EDGE_NOISE * noise
        if photo is not None:
            idx = grasscolor.photo_index(photo[pa:pb], d, cell_m,
                                         None if ndvi is None else ndvi[pa:pb])
            is_green = idx - grasscolor.INDEX_EDGE_NOISE * noise > grasscolor.GREEN_INDEX_MIN
            is_bare = (sm < GRASS_BARE_NDVI_MAX) & ~is_green
            del idx
        else:
            is_green, is_bare = sm > GRASS_GREEN_NDVI_MIN, sm < GRASS_BARE_NDVI_MAX
        votes = [ndimage.uniform_filter((d & ~is_green & ~is_bare).astype("float32"), 3),
                 ndimage.uniform_filter((d & is_green).astype("float32"), 3),
                 ndimage.uniform_filter((d & is_bare).astype("float32"), 3)]
        del is_green, is_bare
        pick = np.argmax(np.stack(votes), axis=0)     # ties stay golden
        del votes, sm
        gr = d & (pick == 1)
        br = d & (pick == 2)
        if transform is not None:
            # no small pale discs, and no round rims on the rest
            rad = int(round(GRASS_BARE_MIN_WIDTH_M / 2.0 / cell_m))
            if rad >= 1:
                yy, xx = np.ogrid[-rad:rad + 1, -rad:rad + 1]
                # the map's own edge is no patch edge: pad by its edge cells
                bp = np.pad(br, rad, mode="edge")
                br = ndimage.binary_opening(bp, structure=yy * yy + xx * xx <= rad * rad)[
                    rad:-rad, rad:-rad] & br
            br = fray_edges(br, cell_m, GRASS_BARE_FRAY_M,
                            clump_random(transform, slice(pa, pb), slice(0, dry.shape[1]), seed=24),
                            allowed=d & ~gr)
        green[a:b] = gr[a - pa:b - pa]
        bare[a:b] = br[a - pa:b - pa]
    return green, bare


ROCK_NDVI_MAX = 0.2       # steep ground this green (NAIP NDVI) is plants, not rock


def build_surface_masks(biome_id, reg, area: TerrainArea, biomes,
                        *, rock_slope_deg=38.0, scrub_rock_slope_deg=55.0,
                        ndvi=None, dune_fields=None, headlands=None, info=None,
                        town=None, beach=None, rgb=None, photo=None):
    """Return {surface_class: uint8 mask (0/255)} for every class present.
    `info` (a dict) gets "dune_field": the cells the dune fields paint (the
    field and the scrub frayed into it), for the late edge layers.

    biome_id drives vegetation/ground classes; steep land adds `rock`; the
    coast fringe adds `sand` if dist_coast is in the registry. Scrub holds on
    far steeper ground than forest does (Big Sur's coastal sage covers 40-55
    degree slopes), so scrub cells turn to rock only from scrub_rock_slope_deg.
    So do dry-grass cells: golden grass is under ROCK_NDVI_MAX all summer, so
    the satellite cannot tell it from rock, and it covers slopes that steep.
    The dry grass, the pasture and the built land are green, gold or bare as
    the satellite map `photo` shows them (grass_mottling, grasscolor.py), or by
    the NDVI alone without one; `dune_fields`
    (profile.dune_fields) repaints the grass of hand-drawn dune fields as
    dune, sand and swale (dune_field_masks). `headlands` (profile
    output.headlands) and the bare-scrub and rocky-grass rules: headland.py;
    headland rock and rocky grass win over the grass split and the dune
    fields where they meet. `beach` (profile output.beach,
    beach.beach_settings) paints the bright bare coast sand, not dune
    (beach.sand_mask; `rgb`, the satellite colours on the grid, adds the
    brightness test). `town` (profile output.town_green:
    {"mask": the town, "ground": {surface: cells}}, from towngreen.town_ground)
    repaints the town's ground, the dunes, sand and swales excepted; steep
    town ground turns to rock only from towngreen.TOWN_ROCK_SLOPE_DEG (the
    bare-scrub rule too)."""
    from . import headland as hl
    land = reg["land"]
    masks = {}
    has_ndvi = ndvi is not None and ndvi.shape == biome_id.shape
    beach_sand = None
    if beach:
        from .beach import sand_mask
        beach_sand = sand_mask(biome_id, reg, ndvi if has_ndvi else None, beach, rgb)
    if photo is not None and photo.shape[:2] != biome_id.shape:
        photo = None

    def _add(name, m):
        if m.any():
            masks.setdefault(name, np.zeros(biome_id.shape, "uint8"))
            masks[name][m] = 255

    surf_of_code = {spec.code: surface_for(spec) for spec in biomes}
    for code, name in surf_of_code.items():
        _add(name, (biome_id == code) & land)
    field = dune_field_masks(biome_id, reg, area, biomes, dune_fields,
                             ndvi if has_ndvi else None, photo=photo)
    dune = dune_mask(biome_id, reg, ndvi, field, sand=beach_sand)
    built = developed_mask(reg, biome_id.shape)
    # built-up land with no biome (a ranch, a light station) is grass between the
    # buildings; unpainted it shows the terrain's bare base layer as a pale block.
    # On a map of dry grass it is that grass, as is the pasture: green, gold or
    # bare as the satellite shows it, never the stock lawn.
    built_ground = land & (biome_id == 0) & built
    if "dry_grass" in surf_of_code.values():
        if photo is not None:
            _add("dry_grass", built_ground)
            if "grass" in masks:
                # pasture only (grass-kind biomes): a wet meadow keeps its green
                past = (masks["grass"] > 0) & np.isin(biome_id, [
                    b.code for b in biomes if getattr(b, "kind", None) == "grass" and not is_wet_grass(b)])
                masks["grass"][past] = 0
                _add("dry_grass", past)
        elif has_ndvi:
            lawn = np.nan_to_num(ndvi, nan=-1.0) > LAWN_NDVI_MIN
            green_turf = built_ground & lawn
            _add("dry_grass", built_ground & ~lawn)
            if "grass" in masks:
                # pasture only (grass-kind biomes): a wet meadow keeps its green
                pasture = [b.code for b in biomes if getattr(b, "kind", None) == "grass"
                           and not is_wet_grass(b)]
                past = (masks["grass"] > 0) & np.isfinite(ndvi) & np.isin(biome_id, pasture)
                masks["grass"][past] = 0
                _add("dry_grass", past & ~lawn)
                green_turf |= past & lawn
        else:
            _add("dry_grass", built_ground)
    else:
        _add("grass", built_ground)
    if (has_ndvi or photo is not None) and "dry_grass" in masks:
        green, bare = grass_mottling(masks["dry_grass"] > 0, ndvi if has_ndvi else None,
                                     area.cell_m, transform=area.transform, photo=photo)
        masks["dry_grass"][green | bare] = 0
        _add("dry_grass_green", green)
        _add("dry_grass_bare", bare)
    if has_ndvi and photo is None and "dry_grass" in surf_of_code.values():
        _add("dry_grass_green", green_turf)       # olive, not the stock lawn
    if field:
        for name in GRASS_SURFACES:
            if name in masks:
                masks[name][field["field"]] = 0
        _add("sand", field["sand"])
        _add(DUNE_SWALE_SURFACE, field["swale"])
    _add("dune", dune)
    if field:
        _fray_dune_paint(masks, field, biome_id, surf_of_code, _add)
        if isinstance(info, dict):
            info["dune_field"] = field["field"] | field["scrub_in"] | field["scrub_out"]
    town_cells = None
    if town is not None and town.get("mask") is not None \
            and town["mask"].shape == biome_id.shape:
        # the town's own ground over the biome's (no golden grass in the
        # streets and gardens); dunes, sand and swales stay
        town_cells = town["mask"] & land
        for name in ("dune", "sand", "water_edge"):
            if name in masks:
                town_cells &= masks[name] == 0
        if beach_sand is not None:             # output.beach: the open sand stays sand
            town_cells &= ~beach_sand
        for m in masks.values():
            m[town_cells] = 0
        for name, m in (town.get("ground") or {}).items():
            _add(name, np.asarray(m, bool) & town_cells)
        if town.get("walks") is not None:
            walks = town["walks"] & town_cells         # paved ground under every sidewalk
            for m in masks.values():
                m[walks] = 0
            _add("asphalt", walks)
        if town.get("median") is not None:
            # the planted strip of a divided street, over its paved lots
            from .townstreets import MEDIAN_SURFACE
            median = town["median"] & town_cells
            if town.get("walks") is not None:
                median &= ~town["walks"]
            for m in masks.values():
                m[median] = 0
            _add(MEDIAN_SURFACE, median)

    # rock: steep land overrides whatever ground class sat there
    slope = reg.get("slope_deg")
    if slope is not None:
        scrub_codes = [b.code for b in biomes if forest_type_for(b) == "scrub"
                       or surf_of_code[b.code] == "dry_grass"]
        limit = np.where(np.isin(biome_id, scrub_codes), scrub_rock_slope_deg,
                         rock_slope_deg)
        if town_cells is not None:
            from .towngreen import TOWN_ROCK_SLOPE_DEG
            limit = np.where(town_cells, np.maximum(limit, TOWN_ROCK_SLOPE_DEG), limit)
        rock = land & (slope >= limit)
        # ...but only where the satellite shows no plants: Big Sur's steep
        # slopes are mostly green (sage, chaparral, redwood). Cells with no
        # NDVI keep the slope-only rule.
        if ndvi is not None and ndvi.shape == biome_id.shape:
            rock &= ~(np.isfinite(ndvi) & (ndvi >= ROCK_NDVI_MAX))
        # bare scrub from 38 degrees, and a headland's rock without the NDVI gate
        nd = ndvi if ndvi is not None and ndvi.shape == biome_id.shape else None
        is_scrub = np.isin(biome_id, [b.code for b in biomes if forest_type_for(b) == "scrub"])
        if town_cells is not None:
            is_scrub &= ~town_cells           # town ground: rock only past TOWN_ROCK_SLOPE_DEG
        bare_scrub = hl.scrub_bare_rock(slope, nd, is_scrub, land, rock=rock, cell_m=area.cell_m)
        if bare_scrub.any():
            # no stamped disc: its edge frays into the scrub (world-fixed clumps)
            bare_scrub = hl.fray_bare_scrub(bare_scrub & ~rock, area, slope,
                                            allowed=land & is_scrub & ~rock) | (bare_scrub & rock)
        rock |= bare_scrub
        zones = hl.headland_zones({"headlands": headlands})
        rock |= hl.headland_rock(area, zones, slope, reg.get("elev", reg.get("dem")), land)
        # the sea bluff: steep bare ground the photo shows grey is rock
        from .bluffcolor import grey_bluff
        rock |= grey_bluff(photo, slope, nd, land, reg.get("dist_coast_m"),
                           np.isin(biome_id, scrub_codes) & ~rock, area)
        for name, m in masks.items():
            m[rock] = 0                       # steep cells leave their ground class
        _add("rock", rock)
        # steep bare golden grass that is not rock: grass with stones
        stony = hl.rocky_grass(area, masks, slope, nd, exclude=rock)
        if stony.any():
            for m in masks.values():
                m[stony] = 0
            _add("rocky_grass", stony)

    # sand: a thin shoreline fringe (optional, needs dist_coast), and the bare
    # no-biome coast behind it (beach, sand spit, bare dune sand: the dune
    # zone's cells that are neither dune plants nor built up). Unpainted, a
    # beach showed the base layer's grass.
    dc = reg.get("dist_coast_m")
    if dc is not None:
        # (with the shore step, shoreline.paint_shore lays the fringe: sand
        # only where the shore is sand)
        sand = land & (dc <= max(area.cell_m, 2.0) * 3) if reg.get("shore") is None \
            else np.zeros(land.shape, bool)
        bare = land & (biome_id == 0) & (dc <= DUNE_MAX_COAST_M) & ~dune & ~built
        elev = reg.get("elev", reg.get("dem"))
        if elev is not None:
            bare &= np.nan_to_num(elev, nan=1e9) < DUNE_MAX_ELEV_M
        if ndvi is not None and ndvi.shape == biome_id.shape:
            # behind the beach band only where the satellite saw bare ground:
            # a cell with no NDVI is unknown, not sand
            bare &= beach_band(reg) | np.isfinite(ndvi)
        _add("sand", sand | bare)
    if beach_sand is not None:
        _add("sand", beach_sand)
    if reg.get("shore") is not None:
        from .shoreline import paint_shore
        paint_shore(masks, reg, area, rgb=rgb)

    # road beds: bare ground under every road and trail, over whatever ground
    # class sat there, so the terrain's grass clutter does not grow through
    # the road meshes
    bed = reg.get("road_bed")
    if bed is not None and bed.shape == biome_id.shape:
        bed = bed.astype(bool) & land
        if town_cells is not None and town.get("median") is not None:
            bed &= ~(town["median"] & town_cells)      # no bare soil rim on a planted one
        if town_cells is not None and "asphalt" in masks:
            # nor along the streets and sidewalks of paved town land, where no
            # grass grows that a bed would keep down
            bed &= ~((masks["asphalt"] > 0) & town_cells)
        for m in masks.values():
            m[bed] = 0
        _add("road_bed", bed)
    # the floor of a notch cut for a model (notches.py): the model's own ground
    for d in reg.get("notches") or ():
        if d["surface"]:
            r0, r1, c0, c1 = d["window"]
            floor = np.zeros(biome_id.shape, bool)
            floor[r0:r1, c0:c1] = [[v is not None for v in q] for q in d["floor"]]
            for m in masks.values():
                m[floor] = 0
            _add(d["surface"], floor)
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
SURFACE_PAINT_ORDER = ["grass", "dry_grass", "dry_grass_green", "dry_grass_bare", "rocky_grass",
                       "crop", "dirt",
                       "scrub", "sage_scrub", "chaparral", "forest_floor", "oak_floor", "pine_floor", "redwood_floor",
                       "verge", "creek_fringe",          # late edge layers (groundedges.py)
                       "dune", "water_edge", "gravel", "asphalt", "sand",
                       "wet_sand",                       # the swash and the shallows (shoreline.py)
                       "rock", "cut_bank",               # red soil over the rock paint (bluffcolor.py)
                       "canyon_floor", "canyon_wall",    # lush canyon floors (lushcanyon.py)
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
        # so that a change of season (season.py) finds the material of a grass
        # this map had none of before
        "grass_materials": {n: str(materials[n]) for n in GRASS_SURFACES if materials.get(n)},
        "layers": layers,
    }


VEG_OUTLINES = "vegetation_outlines.txt"

# Trees. How many a map holds follows from the ground: each forest area is
# planted at its density class (DENSITY_CLASS_SCALE) or, with a lidar canopy,
# at its real canopy cover, and every lone crown is a tree. There is no limit
# unless the profile sets one (limits.py: output.limits.trees for the map,
# trees_per_km2 for the land; both cover forests and lone trees together). Big
# Sur village at class density (205,000 trees on 261 ha) crashed Workbench out
# of GPU memory when it was imported in one piece.
# Planted trees per hectare at density scale 1, measured on the village's
# merged areas (254 ha): scale 0.06 planted 29/ha and scale 0.36 planted
# 180/ha, both ~500/ha per unit of scale. Small areas plant more per hectare
# (their outline rows are a bigger part of them); how much more has not been
# counted in Workbench, so every tree area, a small grove too, is counted by
# this one number: area x 500 x its written scale.
FOREST_TREES_PER_HA = 500.0
DENSITY_CLASS_SCALE = {0: 0.75, 1: 0.5, 2: 0.75, 3: 1.0}
# Under a tree limit: how much of it each forest type keeps, relative to the
# rest (maps without a lidar canopy). Redwood
# stands are closed canopy (scouting photos of the redwood creeks) and bank
# trees a dense band, so those are thinned least; the oak and pine woodland
# around them gives up the difference.
FOREST_TYPE_WEIGHT = {"redwood": 2.5, "riparian": 1.5}
FOREST_MIN_SCALE = 0.02
# Real tree density from lidar (lidar.py, the profile's sources.canopy). With a
# canopy-height raster, each forest area's density scale is its canopy cover:
# the share of its ground under crowns of CANOPY_MIN_HEIGHT_M or more. A
# generator at scale 1 is closed forest, so 62% cover plants 62% of that.
# CANOPY_SCALE_PER_COVER tunes a forest type whose stand-in crowns are much
# wider or narrower than the real ones.
CANOPY_MIN_HEIGHT_M = 2.0
CANOPY_SCALE_PER_COVER: dict = {}
# Few, large generator areas. Workbench's memory grows with every forest
# generator, whatever its size: Big Sur village's 514 tree areas (split by biome
# and density class, median 600 m2) ran it out of memory with only 12,500 trees
# planted. So areas of one forest type are merged (forestmerge.py, closing
# one-cell gaps), patches under VEG_MIN_AREA_M2 are dropped, and a merged area is
# cut into hole-free pieces at every clearing of VEG_MIN_CLEARING_M2 or more (a
# generator fills one outline, holes and all). Village: 793 -> ~95.
VEG_MIN_AREA_M2 = 1000.0
VEG_MIN_CLEARING_M2 = 500.0
# A patch of one tree type under this size that touches a larger patch of
# another tree type is planted by that neighbour's generator instead: a 1 ha
# coniferous sliver inside mixed forest becomes mixed. Village: 58 -> 38 tree
# areas, same cover. (At 5 ha most of the redwood folds away.) Scrub is never
# folded into trees, nor trees into scrub.
VEG_FOLD_M2 = 20_000.0
# Scattered trees: everything planted outside the biome-mapped forests, that is
# the lone trees of objects/trees.csv plus the groves below. Unlimited unless
# the profile sets output.scattered_trees (or a tree total: then they come out
# of it, not on top of it, and are this share of it when no number is set).
SCATTERED_SHARE = 0.10
# Groves. A lidar canopy shows tree cover the biome map calls scrub or open
# ground (Point Sur 20 km: 13% of it, 987 ha). Where crowns of
# GROVE_MIN_HEIGHT_M or more cover GROVE_MIN_M2 of ground outside the tree
# forests, that ground becomes forest area too (forestmerge._add_groves);
# smaller clumps get lone trees (bundle_trees.place_lidar_trees).
GROVE_MIN_HEIGHT_M = 5.0
GROVE_MIN_M2 = 1000.0
TREE_BUDGET_FILE = "tree_budget.json"


def tree_total(limits: dict | None, land_km2: float | None = None, bounds=None) -> float | None:
    """The most trees a map may hold, forests and lone trees together, or None
    for no limit: the smaller of the `trees` and `trees_per_km2` (per km2 of
    land; default: the whole map square of `bounds`) of `limits`."""
    limits = limits or {}
    out = []
    if limits.get("trees") is not None:
        out.append(float(limits["trees"]))
    if limits.get("trees_per_km2") is not None:
        if land_km2 is None and bounds is not None:
            left, bottom, right, top = bounds
            land_km2 = (right - left) * (top - bottom) / 1e6
        if land_km2 is not None:
            out.append(float(limits["trees_per_km2"]) * land_km2)
    return min(out) if out else None


def scattered_budget(total: float | None, setting: float | None = None) -> float | None:
    """How many trees may stand outside the biome-mapped forests, or None for
    no limit: the profile's output.scattered_trees (`setting`), at most the
    tree `total`; with a total and no setting SCATTERED_SHARE of it."""
    if setting is None:
        return None if total is None else SCATTERED_SHARE * total
    return max(0.0, float(setting) if total is None else min(float(total), float(setting)))


def scattered_setting(profile, bounds=None, notes: list | None = None) -> float | None:
    """output.scattered_trees of a profile (else output.limits.scattered_trees)
    for a build over `bounds`, or None (no limit of its own) when it is not set
    or does not fit this build. The number is a count for the profile's whole map with its lidar
    canopy, so it is left aside, with a line in `notes`, when
    - the profile names a canopy raster (sources.canopy) that is missing: the
      lone trees then come from the imagery, with other counts;
    - `bounds` cover only a part of the profile's map (its aoi.bounds_utm): a
      window's land is not known as a share of the whole map's."""
    from .limits import is_none_word, profile_limits
    out = getattr(profile, "output", None) or {}
    v = out.get("scattered_trees")
    if v is None:
        v = profile_limits(profile).get("scattered_trees")
    if v is None or is_none_word(v):
        return None
    why = None
    c = (getattr(profile, "sources", None) or {}).get("canopy") or {}
    named = c.get("path") if isinstance(c, dict) else c
    if named and not os.path.exists(named):
        why = f"its lidar canopy ({named}) is missing"
    aoi = ((getattr(profile, "raw", None) or {}).get("aoi") or {}).get("bounds_utm")
    if why is None and bounds is not None and aoi and len(aoi) == 4:
        part = ((bounds[2] - bounds[0]) * (bounds[3] - bounds[1])
                / max(1.0, (aoi[2] - aoi[0]) * (aoi[3] - aoi[1])))
        if part < 0.98:
            why = f"this build is a window, {100 * part:.2g}% of the map"
    if why is None:
        return float(v)
    if notes is not None:
        notes.append(f"output.scattered_trees ({float(v):,.0f}) is for the whole map with "
                     f"its lidar canopy; {why}: it is left aside here")
    return None


def lone_tree_cap(profile, land_km2: float | None, bounds=None) -> int | None:
    """The most trees the feature export may find for objects/trees.csv, for
    this profile, land area and build bounds, or None for no limit (mapped
    trees are never left out)."""
    from .limits import profile_limits
    n = scattered_budget(tree_total(profile_limits(profile), land_km2, bounds),
                         scattered_setting(profile, bounds))
    return None if n is None else int(n)


def _planted(trees, f: float) -> float:
    return sum(n * min(1.0, max(FOREST_MIN_SCALE, w * f)) for n, w in trees)


def _density_factor(trees, budget: float | None) -> float:
    """The factor f, at most 1, at which `trees` plant `budget`: `trees` is a
    list of (count at scale 1, share) and each plants count * min(1, share * f)
    (never under FOREST_MIN_SCALE). 1 when they fit as they are, or with no
    budget."""
    f = 1.0
    if budget and trees and _planted(trees, f) > budget:
        lo, hi = 0.0, f
        for _ in range(40):                          # _planted() rises with f
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if _planted(trees, mid) <= budget else (lo, mid)
        f = lo
    return f


def forest_density_scale(areas, budget: float | None = None,
                         weights: dict | None = None, down: bool = False) -> list[float]:
    """Generator density scale per area. `areas` is a list of (forest_type,
    density_class, area_m2); a float in place of the class is its share
    directly (a merged area's area-weighted DENSITY_CLASS_SCALE, or its canopy
    cover). Scrub areas keep 1.0 (they are single bushes or brushland, not
    trees). Without a `budget` (None or 0), or when they fit in it, the tree
    areas keep their share. Past it each gets its share times
    FOREST_TYPE_WEIGHT times one factor f, each at most 1, with f chosen so the
    expected planted count meets `budget`:
    sum(ha * TREES_PER_HA * min(1, class * weight * f)) = budget. `weights`
    replaces FOREST_TYPE_WEIGHT ({} for none). Scales are written to 3
    decimals: rounded, or with `down` cut off, so the sum cannot pass the
    budget by rounding."""
    weights = FOREST_TYPE_WEIGHT if weights is None else weights

    def share(dc):
        return float(dc) if isinstance(dc, float) else DENSITY_CLASS_SCALE.get(dc, 0.75)

    plain = [(a / 10_000.0 * FOREST_TREES_PER_HA, share(dc)) for ft, dc, a in areas if ft != "scrub"]
    if not budget or _planted(plain, 1.0) <= budget:
        weights, budget = {}, None
    f = _density_factor([(a / 10_000.0 * FOREST_TREES_PER_HA,
                          share(dc) * weights.get(ft, 1.0))
                         for ft, dc, a in areas if ft != "scrub"], budget)
    def written(v):                 # 3 decimals; `down` never rounds a scale up
        return np.floor(v * 1000 + 1e-9) / 1000 if down else round(v, 3)

    return [1.0 if ft == "scrub" else
            float(written(min(1.0, max(FOREST_MIN_SCALE,
                                       share(dc) * weights.get(ft, 1.0) * f))))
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


def canopy_mask(chm_path: str, bounds, cell_m: float = 2.0,
                min_height_m: float = GROVE_MIN_HEIGHT_M, strip_rows: int = 2048):
    """Real tree cover on the forest merge grid (forestmerge: `cell_m` cells
    from the SW corner of `bounds`, row 0 north): True where half or more of a
    cell is under crowns of min_height_m or more. The canopy raster
    (lidar.canopy_height, in the CRS of `bounds`) is read in strips, as uint8;
    unsurveyed cells are not tree cover."""
    import rasterio
    from rasterio.windows import Window
    from .lidar import CHM_NODATA, CHM_STEP_M
    left, bottom, right, top = bounds
    cols = int(np.ceil((right - left) / cell_m - 1e-6))
    rows = int(np.ceil((top - bottom) / cell_m - 1e-6))
    thr = int(np.ceil(min_height_m / CHM_STEP_M))
    out = np.zeros((rows, cols), bool)
    with rasterio.open(chm_path) as ds:
        res = abs(ds.transform.a)
        col0 = (left - ds.transform.c) / res
        row0 = (ds.transform.f - (bottom + rows * cell_m)) / res
        k = int(round(cell_m / res))
        # whole canopy cells per merge cell: count them; else take the nearest
        blocks = (k >= 1 and abs(k * res - cell_m) < 1e-6 and abs(col0 - round(col0)) < 1e-3
                  and abs(row0 - round(row0)) < 1e-3)
        for r0 in range(0, rows, strip_rows):
            n = min(strip_rows, rows - r0)
            if blocks:
                a = ds.read(1, window=Window(int(round(col0)), int(round(row0)) + r0 * k,
                                             cols * k, n * k),
                            boundless=True, fill_value=CHM_NODATA)
                tall = (a >= thr) & (a != CHM_NODATA)
                out[r0:r0 + n] = tall.reshape(n, k, cols, k).sum((1, 3), dtype="uint16") * 2 >= k * k
            else:
                step = cell_m / res
                a = ds.read(1, window=Window(col0, row0 + r0 * step, cols * step, n * step),
                            out_shape=(n, cols), boundless=True, fill_value=CHM_NODATA)
                out[r0:r0 + n] = (a >= thr) & (a != CHM_NODATA)
    return out


# with output.trees_per_crown, ground inside a forest where the lidar sees
# nothing this tall, at least this wide and this big, is left unplanted
GAP_MAX_HEIGHT_M = 5.0
GAP_MIN_WIDTH_M = 6.0
GAP_MIN_M2 = 100.0


def canopy_gaps(chm_path: str, bounds, cell_m: float = 2.0) -> list:
    """The clearings the lidar canopy shows, as polygons in map metres: no crown
    of GAP_MAX_HEIGHT_M, GAP_MIN_WIDTH_M wide and GAP_MIN_M2 or more. Ground the
    raster does not survey is none."""
    import shapely
    from affine import Affine
    from rasterio.features import shapes
    from scipy import ndimage
    from shapely.geometry import shape
    open_ = canopy_mask(chm_path, bounds, cell_m, min_height_m=0.0)          # surveyed
    open_ &= ~canopy_mask(chm_path, bounds, cell_m, min_height_m=GAP_MAX_HEIGHT_M)
    k = max(1, int(round(GAP_MIN_WIDTH_M / cell_m)))
    open_ = ndimage.binary_opening(open_, np.ones((k, k), bool))
    lab, n = ndimage.label(open_)
    small = np.bincount(lab.ravel(), minlength=n + 1) * cell_m ** 2 < GAP_MIN_M2
    open_[small[lab]] = False
    del lab
    grid = Affine(cell_m, 0.0, bounds[0], 0.0, -cell_m, bounds[1] + open_.shape[0] * cell_m)
    return [shapely.make_valid(shape(g).simplify(cell_m * 0.75)) for g, _ in
            shapes(open_.astype("uint8"), mask=open_, transform=grid)]


def expected_forest_trees(areas, scales) -> float:
    """Trees the forest generators are expected to plant at these scales."""
    return sum(a / 10_000.0 * FOREST_TREES_PER_HA * s
               for (ft, _, a), s in zip(areas, scales) if ft != "scrub")


def write_vegetation_outlines(veg, crs, bounds, out_path: str, *, simplify_m: float = 2.0,
                              fg_prefabs: dict | None = None,
                              limits: dict | None = None,
                              clear=None, riparian=None, canopy: str | None = None,
                              land_km2: float | None = None, roads=None,
                              groves=None, lone_trees: int = 0) -> int:
    """The vegetation polygons as plain outlines in map metres, for the Workbench
    plugin (it has no GeoJSON or projection support). One block per outer ring:

        AREA <forest_type> <density_class> <biome> <fg prefab or -> <density scale>
        <x> <z>          (local metres: SW corner = 0,0, X east, Z north)
        ...
        END

    Small tree patches are folded into the tree type around them
    (VEG_FOLD_M2), areas of one forest type are merged and cut into hole-free pieces at the
    clearings (see forestmerge.py), clipped to the map and simplified; the
    density class and biome written are the piece's largest. `fg_prefabs` maps forest_type -> prefab when
    the user filled them in enfusion_mapping.json; '-' lets the plugin choose.
    The density scale (forest_density_scale) multiplies the generator's tree
    densities. `clear` (a polygon in local metres, e.g. the river water from
    roadlayer.river_channels) is cut out of every area first. `riparian` (local
    metres, roadlayer.riparian_strip) becomes its own 'riparian' forest, cut out
    of every other area, so the bank trees replace what grew there rather than
    adding to it. With `canopy` (a lidar canopy-height GeoTIFF in `crs`) each
    tree area's density is its real canopy cover, else that of its density
    class. `limits` (tree_total: trees, trees_per_km2 of `land_km2`, default
    the whole map square) thins them all; without it none is. `roads` (local
    metres, roadlayer.road_corridors) is cut out after the merging, which would
    otherwise close over the gap a road leaves. `groves` (canopy_mask) adds the
    tree cover outside the mapped forests as forest. Under a limit the forests
    get it less `lone_trees`, the rows of objects/trees.csv. Returns the
    number of areas written.

    This is forest_blocks, forest_shares, forest_density_scale and
    write_outline_file in one call; write_bundle_vegetation_outlines runs them
    with the lone trees placed in between."""
    blocks = forest_blocks(veg, crs, bounds, simplify_m=simplify_m, fg_prefabs=fg_prefabs,
                           clear=clear, riparian=riparian, roads=roads, groves=groves)
    areas, weights = forest_shares(blocks, canopy)
    total = tree_total(limits, land_km2, bounds)
    write_outline_file(blocks, forest_density_scale(areas, forest_budget(total, lone_trees),
                                                    weights), out_path)
    return len(blocks)


def forest_budget(total: float | None, lone_trees: int = 0) -> float | None:
    """What is left of a map's tree `total` for the forest generators once
    `lone_trees` stand outside them. None (no limit) stays None."""
    return None if total is None else max(1.0, total - lone_trees)


def forest_blocks(veg, crs, bounds, *, simplify_m: float = 2.0, fg_prefabs: dict | None = None,
                  clear=None, riparian=None, roads=None, groves=None,
                  gaps: list | None = None) -> list[dict]:
    """The forest generator areas of a map, before any density is chosen: one
    dict per outline with `type`, `dc` (density class), `share` (class share),
    `biome`, `prefab`, `area` (m2), `pts` and `local` (the outline, local
    metres), `poly` (the same in map metres) and `grove` (the share of it that
    came from `groves`). Arguments as write_vegetation_outlines; `gaps`
    (canopy_gaps) is cut out of the tree areas, not of the scrub."""
    from shapely import affinity
    from .forestmerge import cut_out, merge_forests

    left, bottom, right, top = bounds

    def to_map(g):
        return None if g is None or g.is_empty else affinity.translate(g, xoff=left, yoff=bottom)

    if veg is not None and len(veg):
        veg = veg.to_crs(crs) if veg.crs is not None else veg.set_crs(4326).to_crs(crs)
    grove_share: list = []
    blocks, pieces = [], []
    for (ft, dc, share, biome, piece), grove in zip(merge_forests(
            veg, bounds, class_scale=DENSITY_CLASS_SCALE, tree_types=TREE_FOREST_TYPES,
            fold_m2=VEG_FOLD_M2, min_area_m2=VEG_MIN_AREA_M2,
            min_clearing_m2=VEG_MIN_CLEARING_M2, simplify_m=simplify_m,
            clear=to_map(clear), riparian=to_map(riparian), roads=to_map(roads),
            groves=groves, grove_min_m2=GROVE_MIN_M2, grove_share=grove_share), grove_share):
        pieces.append(((ft, dc, share, biome, grove), piece))
    if gaps:
        trees = [p for p in pieces if p[0][0] != "scrub"]
        pieces = [p for p in pieces if p[0][0] == "scrub"] \
            + cut_out(trees, gaps, VEG_MIN_AREA_M2)
    for (ft, dc, share, biome, grove), piece in pieces:
        # the outline is already simplified: this only drops the cuts' extra points
        # (snapped to the written precision in local metres, see _snapped_rings)
        for local in _snapped_rings(piece.exterior.simplify(0.5), left, bottom):
            blocks.append({"type": ft, "dc": dc, "share": share, "biome": biome,
                           "prefab": (fg_prefabs or {}).get(ft) or "-", "area": local.area,
                           "pts": list(local.exterior.coords)[:-1], "local": local,
                           "poly": affinity.translate(local, xoff=left, yoff=bottom),
                           "grove": grove})
    return blocks


def trees_per_crown(output) -> float | dict | None:
    """The profile's output.trees_per_crown, None when left out: with a lidar
    canopy a forest area then plants this many trees per crown top the lidar
    shows in it, not its canopy cover. A number, or a dict by forest type
    (TREE_FOREST_TYPES) with a `default` for the others; a type with neither
    keeps the cover rule. ValueError for anything but numbers over 0, at most 50."""
    v = output.get("trees_per_crown") if isinstance(output, dict) else None
    if v is None:
        return None

    def number(x, name):
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 < x <= 50:
            raise ValueError(f"{name} must be a number over 0, at most 50, not {x!r}")
        return float(x)

    if not isinstance(v, dict):
        return number(v, "output.trees_per_crown")
    known = {*TREE_FOREST_TYPES, "default"}
    if not v or not set(v) <= known:
        raise ValueError("output.trees_per_crown takes a number, or numbers by forest type "
                         f"({', '.join(sorted(known))}), not {v!r}")
    return {k: number(x, f"output.trees_per_crown.{k}") for k, x in v.items()}


def crown_shares(blocks: list, chm_path: str, per_crown: float | dict) -> list:
    """Each block's share of a closed forest (FOREST_TREES_PER_HA) that plants
    `per_crown` trees (a number, or by forest type: trees_per_crown) for every crown
    top (bundle_trees.lidar_tree_tops) in it; None for a type without a number."""
    import shapely
    from .bundle_trees import lidar_tree_tops
    box = shapely.unary_union([shapely.box(*b["poly"].bounds) for b in blocks]).bounds
    x, z, *_ = lidar_tree_tops(chm_path, box)
    tree = shapely.STRtree(shapely.points(np.asarray(x) + box[0], np.asarray(z) + box[1]))
    n = [len(tree.query(b["poly"], "contains")) for b in blocks]
    each = [per_crown.get(b["type"], per_crown.get("default")) if isinstance(per_crown, dict)
            else per_crown for b in blocks]
    return [None if e is None else min(1.0, k * e / (b["area"] / 10_000.0 * FOREST_TREES_PER_HA))
            for k, e, b in zip(n, each, blocks)]


def forest_shares(blocks: list, canopy: str | None = None,
                  per_crown: float | dict | None = None):
    """(areas, weights) for forest_density_scale: each block as (forest type,
    share of a closed forest, m2). With `canopy` (a lidar canopy-height
    raster that exists) the share is the block's real canopy cover and no
    forest type is favoured (with `per_crown`, trees_per_crown, its crown tops
    decide: crown_shares); else it is its density-class share and
    FOREST_TYPE_WEIGHT applies."""
    if canopy and os.path.exists(canopy) and blocks:
        covers = canopy_cover([b["poly"] for b in blocks], canopy)
        if per_crown:
            covers = [c if c is None or v is None else v for c, v in
                      zip(covers, crown_shares(blocks, canopy, per_crown))]
        return [(b["type"], b["share"] if c is None else
                 max(FOREST_MIN_SCALE, c * CANOPY_SCALE_PER_COVER.get(b["type"], 1.0)),
                 b["area"]) for b, c in zip(blocks, covers)], {}
    return [(b["type"], b["share"], b["area"]) for b in blocks], None


def write_outline_file(blocks: list, scales: list, out_path: str) -> None:
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w") as f:
        f.write("# Biome Brain vegetation outlines: local metres (SW corner = 0,0, "
                "X east, Z north). AREA <forest_type> <density_class> <biome> <prefab|-> "
                "<density_scale>\n")
        for b, s in zip(blocks, scales):
            f.write(f"AREA {b['type']} {b['dc']} {b['biome']} {b['prefab']} {s:g}\n")
            for x, y in b["pts"]:
                f.write(f"{x:.2f} {y:.2f}\n")
            f.write("END\n")


def read_outline_file(path: str) -> list:
    """The areas of a vegetation_outlines.txt as (forest_type, density scale,
    polygon in local metres)."""
    from shapely.geometry import Polygon
    out = []
    if not os.path.exists(path):
        return out
    with open(path) as f:
        for block in f.read().split("\nAREA ")[1:]:
            lines = block.strip().split("\n")
            head = lines[0].split()
            pts = [tuple(map(float, ln.split()[:2])) for ln in lines[1:] if ln and ln != "END"]
            if len(pts) >= 3:
                out.append((head[0], float(head[4]) if len(head) > 4 else 1.0, Polygon(pts)))
    return out


OUTLINE_GRID_M = 0.01     # outlines are written at 2 decimals of local metres


def _snapped_rings(ring, left: float, bottom: float) -> list:
    """The outline `ring` (map metres) as valid polygons in local metres, snapped
    to OUTLINE_GRID_M. Rounding to the written 2 decimals can pinch a ring
    that was valid before (2 of 6,075 on the 20 km map), so snap first: a
    pinched ring splits into its valid parts, a collapsed one is dropped."""
    import shapely
    from shapely import affinity
    from shapely.geometry import Polygon
    if ring is None or len(ring.coords) < 4:
        return []
    local = affinity.translate(Polygon(ring), xoff=-left, yoff=-bottom)
    snapped = shapely.set_precision(shapely.make_valid(local), OUTLINE_GRID_M)
    return [p for p in shapely.get_parts(snapped)
            if isinstance(p, Polygon) and not p.is_empty and p.area > 0
            and len(p.exterior.coords) >= 4]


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


FOREST_INPUTS = "forest_inputs.json"


def remove_old_trees(bundle_dir: str) -> list:
    """Delete the lone trees and bushes an earlier build left in bundle_dir. A
    build without the feature export calls this before the forest and tree
    step: the step would otherwise place lone trees again, count the old rows
    against the forests and rewrite the bushes, all from another build (maybe
    of another window). Returns the names removed."""
    gone = []
    for name in ("trees.csv", "trees_osm.csv", "scrub.csv", "scrub_all.csv"):
        path = os.path.join(bundle_dir, "objects", name)
        if os.path.exists(path):
            os.remove(path)
            gone.append(name)
    return gone


def remove_old_layers(bundle_dir: str) -> None:
    """Delete the roads and rivers an earlier build left in bundle_dir. A build
    calls this before writing: one without roads or features would otherwise cut
    its forests along the old lines, and Workbench would import them."""
    from .roadlayer import MARKINGS_FILE, RIVER_WATER_FILE
    for name in ("roads.layer", MARKINGS_FILE, "rivers.layer", RIVER_WATER_FILE):
        path = os.path.join(bundle_dir, name)
        if os.path.exists(path):
            os.remove(path)


def _record_forest_inputs(hoff: str, canopy: str | None, land_km2: float | None,
                          scattered: float | None = None,
                          sea_level_m: float | None = None, limits: dict | None = None,
                          town: dict | None = None,
                          per_crown: float | dict | None = None) -> None:
    """What the forest and tree step needs from the build, for a later rewrite
    of the bundle alone: the lidar canopy raster, the land area, the profile's
    scattered-tree number (None: no limit), the sea level, its tree limits
    (limits.TREE_LIMITS), its trees per lidar crown (trees_per_crown) and, for a profile with output.town_green, its settings
    (towngreen.town_settings; the files it names made absolute)."""
    d = {"canopy": os.path.abspath(canopy) if canopy else None,
         "land_km2": land_km2, "scattered": scattered, "sea_level_m": sea_level_m,
         "limits": limits or {}}
    if per_crown:
        d["trees_per_crown"] = per_crown
    if town:
        town = dict(town)
        for k in ("paved", "parcels"):
            if isinstance(town.get(k), dict):
                town[k] = {**town[k], "path": os.path.abspath(town[k]["path"])}
        d["town"] = town
    with open(os.path.join(hoff, FOREST_INPUTS), "w") as f:
        json.dump(d, f)


def _read_forest_inputs(hoff: str) -> dict:
    try:
        with open(os.path.join(hoff, FOREST_INPUTS)) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _forest_inputs(hoff: str) -> tuple[str | None, float | None]:
    d = _read_forest_inputs(hoff)
    return d.get("canopy"), d.get("land_km2")


def _scattered_setting(hoff: str) -> float | None:
    """The scattered-tree number the bundle was built with (None: the default)."""
    v = _read_forest_inputs(hoff).get("scattered")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _count_rows(csv_path: str) -> int:
    if not os.path.exists(csv_path):
        return 0
    with open(csv_path) as f:
        return sum(1 for line in f if line.startswith('"'))


def open_sand(bundle_dir: str, bounds):
    """The beach sand the ground paint shows (sand, wet sand) and SAND_CLEAR_M
    round it, in local metres; None without any. No tree stands there: the
    riparian strip (roadlayer.riparian_strip) follows a creek over the beach to
    the sea, and stood tall alders in the open sand at Bixby Creek's mouth."""
    import shapely
    from rasterio.features import shapes
    from rasterio.transform import from_origin
    from .groundedges import _png, _top_surface
    hoff = os.path.join(bundle_dir, "handoff")
    first = _png_shape(os.path.join(hoff, "surface_sand.png"))
    if first is None or not os.path.exists(os.path.join(hoff, "surface_layers.json")):
        return None
    top, names = _top_surface(hoff, first)
    m = np.isin(top, [i for i, n in enumerate(names) if n in ("sand", "wet_sand")])
    if not m.any():
        return None
    cell = (bounds[2] - bounds[0]) / first[1]
    t = from_origin(0.0, first[0] * cell, cell, cell)
    parts = [shapely.geometry.shape(g) for g, _v in shapes(m.astype("uint8"), mask=m, transform=t)]
    # a cell or two of sand in the hills is a paint crumb, no beach
    parts = [p for p in parts if p.area >= SAND_MIN_M2]
    return shapely.unary_union([p.buffer(SAND_CLEAR_M, quad_segs=2) for p in parts]) if parts else None


def _png_shape(path: str):
    if not os.path.exists(path):
        return None
    with rio.open_png(path) as im:
        return im.height, im.width


SAND_CLEAR_M = 8.0          # crowns hang over the sand's edge, trunks stand back from it
SAND_MIN_M2 = 400.0


def write_bundle_vegetation_outlines(bundle_dir: str, crs=None, bounds=None, *,
                                     canopy: str | None = None,
                                     land_km2: float | None = None,
                                     scattered: float | None = None,
                                     limits: dict | None = None) -> int | None:
    """The forest and tree step of a built bundle: handoff/vegetation_outlines.txt
    and, with a lidar canopy, the lone trees of objects/trees.csv. Every
    command that ends here (`run`, `bundle-full`, `enfusion --write`, `trees`)
    gives the same forests and trees from the same bundle. None when the
    bundle has no vegetation file.

    Reads the bundle only: its manifest (or `crs` and `bounds` when given),
    handoff/biome_forests.geojson, rivers.layer (water cut out, bank trees) and
    roads.layer (cut out). `canopy`, `land_km2`, `scattered` (the profile's
    output.scattered_trees; infinity: no limit) and `limits` (its tree limits,
    tree_total) are recorded in handoff/forest_inputs.json when given and read
    from it when not.

    With a lidar canopy: the groves it shows outside the mapped forests become
    forest areas (canopy_mask, forestmerge._add_groves), unless the scattered
    number is 0, and lone trees go on every lidar crown outside the final tree
    areas (bundle_trees.place_lidar_trees, when the feature export left
    objects/trees_osm.csv: a build without it has no lone trees). Without
    lidar the lone trees are the rows trees.csv already holds. Each forest
    area is planted at its canopy cover, or without lidar at its density class.

    Limits are off unless set. Under a scattered number the trees the groves
    are expected to plant (area x FOREST_TREES_PER_HA x scale, as any forest
    area) are taken from it first and the lone trees get the rest. Under a tree
    total the lone trees are also held to what the forest areas leave at
    FOREST_MIN_SCALE, and the forests are scaled to the total less the lone
    trees placed. handoff/tree_budget.json records the sums (`total` and
    `scattered_budget` null: no limit), and in `notes` whatever did not go as
    the numbers asked (a scattered number over the total, groves that alone
    pass it, lone trees held back, a map that ends over its total)."""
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
    # a later rewrite (`biome-brain enfusion <bundle> --write`) is given neither,
    # so reuse what the build used
    inputs = _read_forest_inputs(hoff)
    if any(v is not None for v in (canopy, land_km2, scattered, limits)):
        if canopy is not None or land_km2 is not None:
            inputs["canopy"] = os.path.abspath(canopy) if canopy else None
            inputs["land_km2"] = land_km2
        if scattered is not None:
            inputs["scattered"] = None if scattered == float("inf") else scattered
        if limits is not None:
            inputs["limits"] = limits
        _record_forest_inputs(hoff, inputs.get("canopy"), inputs.get("land_km2"),
                              inputs.get("scattered"), inputs.get("sea_level_m"),
                              limits=inputs.get("limits"), town=inputs.get("town"),
                              per_crown=inputs.get("trees_per_crown"))
    canopy, land_km2 = inputs.get("canopy"), inputs.get("land_km2")
    lidar = bool(canopy and os.path.exists(canopy))
    if lidar:
        print(f"  forest density: lidar canopy ({canopy})")
    else:
        print("  forest density: by density class (no lidar canopy"
              + (f": {canopy} is missing)" if canopy else ")"))
    notes: list = []
    from . import bundle_trees
    # output.town_green: the town is cut out of the forests (its trees are
    # lone trees, one per lidar crown) and holds no grove; with trees: all its
    # trees and its land are outside the map's tree total
    tset = inputs.get("town") if isinstance(inputs.get("town"), dict) else None
    area = town = None
    if tset or lidar:
        area = bundle_trees.step_area(bundle_dir, crs, bounds)
    if tset:
        from . import towngreen
        town = towngreen.read_town_png(hoff, area.shape)
        if town is not None and lidar and land_km2 and tset.get("trees") == "all":
            town_km2 = float(town.sum()) * area.cell_m ** 2 / 1e6
            land_km2 = max(0.0, float(land_km2) - town_km2)
    total = tree_total(inputs.get("limits"), land_km2, bounds)
    setting = _scattered_setting(hoff)
    budget = scattered_budget(total, setting)
    if setting is not None and total is not None and setting > total:
        notes.append(f"the scattered-tree number ({setting:,.0f}) is more than the map's "
                     f"tree total: using the total ({total:,.0f})")
    from .roadlayer import river_channels, riparian_strip, road_corridors
    from .forestmerge import CELL_M
    layer = os.path.join(bundle_dir, "rivers.layer")
    groves = ground = None
    clear = river_channels(layer)
    if tset:
        tshape = towngreen.town_shape(town, area)
        if tshape is not None:
            clear = tshape if clear is None or clear.is_empty else clear.union(tshape)
            print(f"  town   : {tshape.area / 1e4:,.0f} ha cut out of the forest areas")
        keep = towngreen.forest_keepout(bundle_dir, area, tset, bundle_trees.LONE_BUILDING_M)
        if keep is not None:
            clear = keep if clear is None or clear.is_empty else clear.union(keep)
    # the lush canyon floors (lushcanyon.py) plant themselves: no forest area,
    # grove or lone tree there
    from . import lushcanyon
    lush, lush_red = lushcanyon.read_zone(bundle_dir)
    if lush is not None:
        zone = lushcanyon.zone_shape(lush, (bounds[2] - bounds[0]) / lush.shape[1])
        if zone is not None:
            clear = zone if clear is None or clear.is_empty else clear.union(zone)
    beach = open_sand(bundle_dir, bounds)
    if beach is not None:
        clear = beach if clear is None or clear.is_empty else clear.union(beach)
    if lidar:
        # where no tree can stand: once, for the groves and the lone trees
        ground = bundle_trees.tree_ground(bundle_dir, area, inputs.get("sea_level_m"))
        if lush is not None and lush.shape == ground.shape:
            ground[lushcanyon.planted(lush)] = bundle_trees.LUSH
        if budget is None or budget > 0:  # 0 scattered trees: no groves either
            groves = canopy_mask(canopy, bounds, CELL_M)
            groves &= bundle_trees.grove_ground(ground, area, groves.shape, CELL_M)
            if town is not None:
                groves &= ~bundle_trees.on_merge_grid(town, area, groves.shape, CELL_M)
    blocks = forest_blocks(veg, crs, bounds, fg_prefabs=_fg_prefabs(mapping),
                           clear=clear,
                           riparian=riparian_strip(layer, veg.to_crs(crs), bounds),
                           roads=road_corridors(os.path.join(bundle_dir, "roads.layer")),
                           groves=groves,
                           gaps=canopy_gaps(canopy, bounds)
                           if lidar and inputs.get("trees_per_crown") else None)
    del veg, groves
    areas, weights = forest_shares(blocks, canopy if lidar else None,
                                   inputs.get("trees_per_crown"))
    trees_csv = os.path.join(bundle_dir, "objects", "trees.csv")
    osm_csv = os.path.join(bundle_dir, "objects", "trees_osm.csv")
    report = {"total": None if total is None else round(total),
              "scattered_budget": None if budget is None else round(budget),
              "source": "lidar" if lidar else "imagery"}
    if tset:
        report["tree_total_land_km2"] = round(land_km2, 3) if land_km2 is not None else None
    if lidar:
        # the groves' share of a scattered number, with the mapped forests thinned to
        # what the scattered trees leave them; the rest is for lone trees
        trees = [(a / 10_000.0 * FOREST_TREES_PER_HA, w, b["grove"])
                 for (ft, w, a), b in zip(areas, blocks) if ft != "scrub"]
        f = _density_factor([(n * (1.0 - g), w) for n, w, g in trees],
                            None if total is None else max(1.0, total - budget))
        in_groves = _planted([(n * g, w) for n, w, g in trees], f)
        report["grove_trees"] = round(in_groves)
        room = None if budget is None else budget - in_groves
        if budget is not None and in_groves > budget + 0.5:
            notes.append(f"the groves alone plant about {in_groves:,.0f} trees, more than "
                         f"the scattered-tree number ({budget:,.0f}): no lone trees are "
                         "placed (mapped ones stay) and the forests give up the difference")
        # a forest area is never thinned under FOREST_MIN_SCALE, so the lone
        # trees may not take what that floor needs
        floor = _planted([(n, w) for n, w, _ in trees], 0.0)
        if total is not None and room > total - floor:
            room = total - floor
            notes.append(f"lone trees are held to {max(0, int(room)):,}: the forest areas "
                         f"keep at least {floor:,.0f} trees (density scale "
                         f"{FOREST_MIN_SCALE:g})")
        if os.path.exists(osm_csv):
            report["lone"] = bundle_trees.place_lidar_trees(
                bundle_dir, area, blocks, canopy,
                None if room is None else max(_count_rows(osm_csv), int(max(0.0, room))),
                sea_level_m=inputs.get("sea_level_m"), ground=ground,
                town=town, town_cfg=tset)
    elif tset:
        notes.append("output.town_green needs a lidar canopy (sources.canopy) for the "
                     "town's trees: the town is cut out of the forests and gets none")
    del ground, town
    # the town's own trees (output.town_green trees: all) stand outside the total
    n_town = int((report.get("lone") or {}).get("town_trees", 0))
    n_lone = _count_rows(trees_csv) - n_town
    room = target = forest_budget(total, n_lone)
    scales = forest_density_scale(areas, target, weights)
    # scales are written to 3 decimals: never round a limited map over its total
    for _ in range(8 if room else 0):
        over = expected_forest_trees(areas, scales) - room
        if over <= 0 or target <= 1:
            break
        target = max(1.0, target - over - 1.0)
        scales = forest_density_scale(areas, target, weights)
    else:
        if room and expected_forest_trees(areas, scales) > room:
            scales = forest_density_scale(areas, room, weights, down=True)
    write_outline_file(blocks, scales, os.path.join(hoff, VEG_OUTLINES))
    from .bundle_trees import step_area
    canyons = lushcanyon.write_canyon_plants(
        bundle_dir, area or step_area(bundle_dir, crs, bounds), lush, lush_red,
        canopy if lidar else None)
    if canyons:
        report["canyons"] = canyons
    forest_trees = expected_forest_trees(areas, scales)
    if total and forest_trees + n_lone > total + 1:
        notes.append(f"the map holds {forest_trees + n_lone:,.0f} trees, more than its total "
                     f"of {total:,.0f}: " + (
                         f"{n_lone:,} lone trees and " if n_lone else "")
                     + f"the forest areas at their lowest density (scale {FOREST_MIN_SCALE:g}) "
                     "do not fit in it")
    report.update({
        "lone_trees": n_lone,
        **({"town_trees": n_town} if tset else {}),
        "forest_trees": round(forest_trees),
        "areas": len(blocks),
        "tree_areas": sum(b["type"] != "scrub" for b in blocks),
        "grove_areas": sum(b["grove"] >= 0.5 and b["type"] != "scrub" for b in blocks),
        "notes": notes})
    if lidar:      # the groves' trees at the scales written
        report["grove_trees"] = round(sum(
            a / 10_000.0 * FOREST_TREES_PER_HA * s * b["grove"]
            for (ft, _, a), s, b in zip(areas, scales, blocks) if ft != "scrub"))
    with open(os.path.join(hoff, TREE_BUDGET_FILE), "w") as f:
        json.dump(report, f, indent=2)
    for note in notes:
        print(f"  trees  : note: {note}")
    print(f"  trees  : {report['forest_trees']:,} in {report['tree_areas']:,} forest areas "
          f"+ {n_lone:,} lone = {report['forest_trees'] + n_lone:,}"
          + (" (no limit)" if total is None else f" of a total of {report['total']:,}")
          + (f"; + {n_town:,} town trees" if n_town else ""))
    return len(blocks)


def tree_budget_report(bundle_dir: str, report: dict | None = None) -> dict:
    """handoff/tree_budget.json of a bundle ({} when it has none). With a build
    `report`, its lone-tree counts are brought up to date: the lidar trees are
    placed after the feature export counted the mapped ones."""
    try:
        with open(os.path.join(bundle_dir, "handoff", TREE_BUDGET_FILE)) as f:
            budget = json.load(f)
    except (OSError, ValueError):
        return {}
    if report is not None:
        report["tree_budget"] = budget
        feat = report.get("features")
        if isinstance(feat, dict) and isinstance(budget.get("lone"), dict):
            counts = feat.setdefault("counts", {})
            counts["trees"] = budget["lone_trees"] + budget.get("town_trees", 0)
            # the bush counts are the export's; this is what scrub.csv holds
            # once the groves and lone trees have cleared their ground
            counts["bushes_left"] = _count_rows(os.path.join(bundle_dir, "objects", "scrub.csv"))
            feat.setdefault("tree_sources", {}).update(
                lidar_canopy=budget["lone"]["lidar"],
                lidar_canopy_found=budget["lone"]["candidates"])
    return budget


NDVI_PNG = "ndvi.png"
BUILDINGS_PNG = "buildings_mask.png"
DUNE_FIELD_PNG = "dune_field_mask.png"


def _write_mask_png(path: str, png) -> None:
    """An 8-bit grid of the build the lone-tree step needs again later, on the
    terrain grid. None removes the file, so a rebuild that lacks the grid does
    not keep the last one's."""
    if png is None:
        if os.path.exists(path):
            os.remove(path)
        return
    from PIL import Image
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    Image.fromarray(png.astype("uint8"), mode="L").save(path)


def write_ndvi_png(hoff: str, ndvi) -> None:
    """handoff/ndvi.png: the satellite NDVI as 8 bits (0 = unknown, else
    1 + (ndvi + 1) * 127). bundle_trees.tree_ground reads it."""
    if ndvi is not None:
        a = np.asarray(ndvi, "float32")
        ndvi = np.where(np.isfinite(a), 1 + np.rint((np.clip(a, -1, 1) + 1) * 127), 0)
    _write_mask_png(os.path.join(hoff, NDVI_PNG), ndvi)


def write_buildings_png(hoff: str, buildings) -> None:
    """handoff/buildings_mask.png: 255 on a building footprint of the build."""
    if buildings is not None:
        buildings = np.where(np.asarray(buildings) > 0, 255, 0)
    _write_mask_png(os.path.join(hoff, BUILDINGS_PNG), buildings)


def canopy_path(profile) -> str | None:
    """The profile's lidar canopy-height raster (sources.canopy.path), if it
    exists on disk."""
    c = (getattr(profile, "sources", None) or {}).get("canopy") or {}
    p = c.get("path") if isinstance(c, dict) else c
    return p if p and os.path.exists(p) else None


def export_enfusion(reg, biome_id, density_class, area: TerrainArea, profile,
                    out_dir: str, *, ndvi=None, veg=None, outlines: bool = True,
                    rgb=None, photo=None) -> dict:
    """Write the full Enfusion handoff into out_dir. Returns a small report.
    `veg`, the vegetation polygons when already traced (run-full stitches them
    tile by tile), saves tracing the whole map again. outlines=False leaves
    vegetation_outlines.txt to write_bundle_vegetation_outlines, for a caller
    that runs it once the rivers and roads are known. `photo`: the bundle's
    satellite map on the grid (grasscolor.photo_grid), which the grass follows."""
    os.makedirs(out_dir, exist_ok=True)
    if veg is None:
        veg = build_vegetation_features(biome_id, area, profile.biomes, density_class,
                                        min_area_m2=(profile.output or {}).get("splines", {})
                                        .get("min_area_m2", 200))
    veg_path = os.path.join(out_dir, "biome_forests.geojson")
    veg.to_file(veg_path, driver="GeoJSON")
    # recorded with the vegetation, not with the outlines: if the build stops in
    # between, a rewrite must not pick up the previous build's canopy and area
    canopy = canopy_path(profile)
    land_km2 = float(reg["land"].sum()) * area.cell_m ** 2 / 1e6
    from . import towngreen as town_mod
    from .beach import bundle_sea_level
    from .limits import TREE_LIMITS, profile_limits
    tset = town_mod.town_settings(profile.output)
    _record_forest_inputs(out_dir, canopy, land_km2,
                          scattered_setting(profile, list(area.bounds)),
                          bundle_sea_level(profile.raw),
                          limits={k: v for k, v in profile_limits(profile).items()
                                  if k in TREE_LIMITS},
                          town=tset, per_crown=trees_per_crown(profile.output))
    # what the lone-tree step may not plant on, for every command that reruns it
    write_ndvi_png(out_dir, ndvi)
    write_buildings_png(out_dir, reg.get("buildings"))
    # output.town_green: the town (its forests cut out, its trees one by one) and its ground
    town = None
    if tset:
        blds = reg.get("buildings")
        if blds is None or np.shape(blds) != biome_id.shape:
            blds = np.zeros(biome_id.shape, bool)
        tm = town_mod.town_mask(blds, reg["land"], area.cell_m, tset["reach_m"])
        lawn = town_mod.lawn_parks(tset["paved"], area, tm)
        if lawn is not None:                   # the whole park is town, its middle too
            tm = tm | (lawn & reg["land"])
        town_mod.write_town_png(out_dir, tm)
        if tset["ground"]:
            chm = town_mod.chm_on_grid(canopy, area)
            from .townstreets import planted_median
            median = planted_median(reg.get("medians") or [], area, ndvi, chm)
            paved = town_mod.paved_mask(tset["paved"], area)
            town = {"mask": tm, "median": median, "walks": reg.get("walks"), "ground": town_mod.town_ground(
                tm, buildings=blds, chm=chm, ndvi=ndvi,
                paved=paved, cell_m=area.cell_m, lawn=lawn,
                bright=town_mod.satellite_brightness(os.path.dirname(os.path.abspath(out_dir)),
                                                     biome_id.shape))}
            del chm
            if (median & tm).any():
                print(f"  town   : {(median & tm).sum() * area.cell_m ** 2:,.0f} m2 of planted "
                      "median in divided streets")
        print(f"  town   : {tm.sum() * area.cell_m ** 2 / 1e4:,.0f} ha within "
              f"{tset['reach_m']:g} m of a building"
              + ("; ground " + ", ".join(f"{k} {v.sum() * area.cell_m ** 2 / 1e4:,.0f} ha"
                                        for k, v in town["ground"].items()) if town else ""))
    else:
        town_mod.write_town_png(out_dir, None)

    from .profile import dune_fields
    from .beach import beach_settings
    info: dict = {}
    masks = build_surface_masks(biome_id, reg, area, profile.biomes, ndvi=ndvi,
                                dune_fields=dune_fields(profile.output),
                                headlands=(profile.output or {}).get("headlands"), info=info,
                                town=town, beach=beach_settings(profile.output), rgb=rgb,
                                photo=photo)
    del town
    # the dune fields, so the late edge layers (groundedges) keep off them
    df = info.get("dune_field")
    _write_mask_png(os.path.join(out_dir, DUNE_FIELD_PNG),
                    np.where(df, 255, 0) if df is not None and df.any() else None)
    # the pebble riverbed comes from the river export (roadlayer.
    # write_riverbed_surface); a handoff rewrite keeps it while the rivers stay
    bed = os.path.join(out_dir, "surface_riverbed.png")
    if os.path.exists(bed) and os.path.exists(os.path.join(os.path.dirname(
            os.path.abspath(out_dir)), "rivers.layer")):
        with rio.open_png(bed) as im:
            arr = np.array(im.convert("L"))
        if arr.shape == biome_id.shape and arr.any():
            masks["riverbed"] = arr
    written = write_surface_masks(masks, area, out_dir)

    mapping = build_mapping(profile.biomes)
    map_path = os.path.join(out_dir, "enfusion_mapping.json")
    _keep_user_prefabs(mapping, map_path)
    with open(map_path, "w") as f:
        json.dump(mapping, f, indent=2)
    n_outlines = None
    if outlines:
        # the same step as every other build, on the bundle this handoff is in
        n_outlines = write_bundle_vegetation_outlines(
            os.path.dirname(os.path.abspath(out_dir)), area.crs, list(area.bounds))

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
