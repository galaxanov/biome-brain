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

# Forest-type per biome key: coniferous | deciduous | mixed | scrub, or None
# (grass/crop/wetland get no vegetation spline, only a surface mask).
FOREST_TYPE_BY_BIOME = {
    "redwood": "coniferous",
    "closed_cone_pine_cypress": "coniferous",
    "santa_lucia_mixed_conifer": "coniferous",
    "ponderosa_pine": "coniferous",
    "montane_hardwood": "deciduous",
    "blue_oak_woodland": "deciduous",
    "coastal_oak_woodland": "deciduous",
    "valley_oak_woodland": "deciduous",
    "valley_foothill_riparian": "deciduous",
    "eucalyptus": "deciduous",
    "deciduous_orchard": "deciduous",
    "montane_hardwood_conifer": "mixed",
    "mixed_chaparral": "scrub",
    "chamise_redshank_chaparral": "scrub",
    "coastal_scrub": "scrub",
}
# OSM-style keys the generator's forest_type_from_osm() consumes.
_LEAF_TYPE = {"coniferous": "needleleaved", "deciduous": "broadleaved", "mixed": "mixed"}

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
    "mixed_chaparral": "scrub", "chamise_redshank_chaparral": "scrub",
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
                "scrub": 90, "dune": 210, "road_bed": 150}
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
        if parts & set(_CONIFER_TOKENS):
            return "coniferous"
        if parts & set(_BROADLEAF_TOKENS):
            return "deciduous"
        return "mixed"
    return None


def surface_for(biome) -> str:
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
SURFACE_PAINT_ORDER = ["grass", "crop", "dirt", "scrub", "forest_floor", "pine_floor",
                       "dune", "water_edge", "gravel", "asphalt", "sand", "rock",
                       "road_bed"]


def build_surface_layers(masks: dict) -> dict:
    """An ordered, importable terrain-material layer stack for the masks present.

    One entry per surface class, bottom-to-top paint order. `material_prefab` is
    left EMPTY for the user to fill with a real Enfusion terrain-material path."""
    present = [n for n in SURFACE_PAINT_ORDER if n in masks]
    present += [n for n in masks if n not in SURFACE_PAINT_ORDER]  # any extras last
    layers = []
    for i, name in enumerate(present):
        layers.append({
            "order": i,                       # 0 = base, painted first
            "surface": name,
            "mask": f"surface_{name}.png",
            "gray": SURFACE_GRAY.get(name, 120),
            "material_prefab": "",            # fill from your Reforger install
        })
    return {
        "note": "Paint order is bottom-to-top: layer 0 is the base, each later "
                "layer paints over it where surface_<name>.png is white (255). "
                "Fill material_prefab with a terrain-material path from YOUR "
                "Reforger install. Masks must be N x N on the square terrain.",
        "layers": layers,
    }


VEG_OUTLINES = "vegetation_outlines.txt"


def write_vegetation_outlines(veg, crs, bounds, out_path: str, *, simplify_m: float = 2.0,
                              fg_prefabs: dict | None = None) -> int:
    """The vegetation polygons as plain outlines in map metres, for the Workbench
    plugin (it has no GeoJSON or projection support). One block per outer ring:

        AREA <forest_type> <density_class> <biome> <fg prefab or ->
        <x> <z>          (local metres: SW corner = 0,0, X east, Z north)
        ...
        END

    Rings are clipped to the map and simplified; holes are dropped (a forest
    generator fills one outline). `fg_prefabs` maps forest_type -> prefab when
    the user filled them in enfusion_mapping.json; '-' lets the plugin choose.
    Returns the number of areas written."""
    import shapely
    from shapely.geometry import box
    from .export import _polygon_parts

    left, bottom, right, top = bounds
    clip = box(left, bottom, right, top)
    if veg is not None and len(veg):
        veg = veg.to_crs(crs) if veg.crs is not None else veg.set_crs(4326).to_crs(crs)
    n = 0
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w") as f:
        f.write("# Biome Brain vegetation outlines: local metres (SW corner = 0,0, "
                "X east, Z north). AREA <forest_type> <density_class> <biome> <prefab|->\n")
        if veg is None or not len(veg):
            return 0
        for geom, (_, row) in zip(veg.geometry, veg.iterrows()):
            if geom is None:
                continue
            g = shapely.make_valid(geom).intersection(clip)
            ft = str(row.get("forest_type") or "")
            if not ft:
                continue
            prefab = (fg_prefabs or {}).get(ft) or "-"
            for part in _polygon_parts(g):
                ring = part.exterior.simplify(simplify_m)
                pts = list(ring.coords)[:-1]
                if len(pts) < 3 or part.area < 50:
                    continue
                f.write(f"AREA {ft} {int(row.get('density_class') or 0)} "
                        f"{row.get('biome') or '-'} {prefab}\n")
                for x, y in pts:
                    f.write(f"{x - left:.2f} {y - bottom:.2f}\n")
                f.write("END\n")
                n += 1
    return n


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


def write_bundle_vegetation_outlines(bundle_dir: str) -> int | None:
    """vegetation_outlines.txt for an already-built bundle (from its manifest and
    handoff/biome_forests.geojson). None when the bundle has no vegetation file."""
    import geopandas as gpd
    hoff = os.path.join(bundle_dir, "handoff")
    src = os.path.join(hoff, "biome_forests.geojson")
    if not os.path.exists(src):
        return None
    with open(os.path.join(bundle_dir, "manifest.json")) as f:
        manifest = json.load(f)
    mapping = {}
    mp = os.path.join(hoff, "enfusion_mapping.json")
    if os.path.exists(mp):
        with open(mp) as f:
            mapping = json.load(f)
    veg = gpd.read_file(src)
    return write_vegetation_outlines(veg, manifest["crs"], manifest["grid"]["bounds"],
                                     os.path.join(hoff, VEG_OUTLINES),
                                     fg_prefabs=_fg_prefabs(mapping))


def export_enfusion(reg, biome_id, density_class, area: TerrainArea, profile,
                    out_dir: str, *, ndvi=None) -> dict:
    """Write the full Enfusion handoff into out_dir. Returns a small report."""
    os.makedirs(out_dir, exist_ok=True)
    veg = build_vegetation_features(biome_id, area, profile.biomes, density_class,
                                    min_area_m2=(profile.output or {}).get("splines", {})
                                    .get("min_area_m2", 200))
    veg_path = os.path.join(out_dir, "biome_forests.geojson")
    veg.to_file(veg_path, driver="GeoJSON")

    masks = build_surface_masks(biome_id, reg, area, profile.biomes, ndvi=ndvi)
    written = write_surface_masks(masks, area, out_dir)

    mapping = build_mapping(profile.biomes)
    map_path = os.path.join(out_dir, "enfusion_mapping.json")
    _keep_user_prefabs(mapping, map_path)
    with open(map_path, "w") as f:
        json.dump(mapping, f, indent=2)
    n_outlines = write_vegetation_outlines(veg, area.crs, area.bounds,
                                           os.path.join(out_dir, VEG_OUTLINES),
                                           fg_prefabs=_fg_prefabs(mapping))

    # An ordered, importable layer stack over those masks.
    layers = build_surface_layers(masks)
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
