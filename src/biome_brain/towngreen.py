"""Town mode (profile output.town_green): a town of houses under trees, ground,
trees and garden shrubs read from the lidar, the satellite and the footprints.

Off unless a profile sets output.town_green (Carmel-by-the-Sea does). Then:

* The town is the land within `reach_m` of a building footprint, gaps of up
  to twice that closed (town_mask, on the terrain grid; written as
  handoff/town_mask.png for the forest and tree step).
* Ground (town_ground, in enfusion.build_surface_masks): the town's cells
  leave the biome's ground (golden grass, forest floors) for what the lidar
  and the satellite show: litter under the crowns (`pine_floor`), a green
  lawn where the ground is green or garden shrubs grow (`grass`), bare soil
  on the rest and under the houses (`dirt`, no grass through a floor), and
  in parking lots and the shopping streets (output.town_green.paved: OpenStreetMap
  amenity=parking and landuse=commercial/retail) asphalt. The beach, dunes,
  rock and road beds are left as they are.
* Forests (enfusion.write_bundle_vegetation_outlines): the town is cut out
  of every forest generator area (CALVEG maps pine and oak forest over whole
  blocks of houses, and a generator plants through roofs and streets), and no
  grove is drawn in it. Its trees are lone trees instead, one per lidar crown
  (bundle_trees.place_lidar_trees) and, where the canopy reaches farther than
  `canopy_fill_m` from any crown top, more on the canopy (canopy_fill): with
  `trees: all` they do not count against a tree total, when one is set
  (output.limits; the forests outside the town keep it).
* Species (tree_models): each lone tree takes a stock Reforger tree for the
  species `tree_species` names, chosen by its lidar height, the forest type
  mapped under it and its distance to the sea, sized to the lidar height and
  kept narrow beside a house.
* Garden shrubs (garden_bushes): every green lidar shrub (0.5 to 3 m, not a
  tree, not a house or a road) gets a stock bush, hedges along the parcel
  lines (output.town_green.parcels) closer and upright. No cap.
"""

from __future__ import annotations

import math
import os

import numpy as np

TOWN_PNG = "town_mask.png"

# output.town_green defaults
TOWN_REACH_M = 20.0
TOWN_CANOPY_FILL_M = 9.0
TOWN_BUSH_SPACING_M = 2.6
TOWN_HEDGE_SPACING_M = 1.6

# Ground in town. A cell is under a crown at CANOPY_M of lidar height or more
# (the litter there), green at GREEN_NDVI (NAIP, a lawn or a garden), and a
# garden bed under SHRUB_M of lidar shrub that the satellite shows green.
TOWN_CANOPY_M = 3.0
TOWN_GREEN_NDVI = 0.15
TOWN_SHRUB_NDVI = 0.10
TOWN_SHRUB_M = (0.5, 3.0)
# Ground that is not green: pale in the satellite (mean RGB TOWN_PALE_RGB or
# more, 3 x 3 cells) is a driveway, a patio or a path (gravel); within
# TOWN_LITTER_M of a crown it is the yard under the trees, needles and leaves
# (Carmel's yards: 63% of the open town ground is under NDVI 0.15, its
# median brightness 155, the driveways and patios over 170); the rest dirt.
TOWN_PALE_RGB = 170.0
TOWN_LITTER_M = 6.0
# steep town ground (garden terraces, retaining walls) turns to rock only this steep
TOWN_ROCK_SLOPE_DEG = 55.0
# what a town cell becomes
TOWN_SURFACES = {"canopy": "pine_floor", "green": "grass", "bare": "dirt",
                 "building": "dirt", "paved": "asphalt", "pale": "gravel",
                 "litter": "pine_floor"}
# OpenStreetMap paved ground (output.town_green.paved): parking lots and the shopping streets
PAVED_AMENITY = ("parking", "parking_space", "fuel", "marketplace")
PAVED_LANDUSE = ("commercial", "retail")
NO_TREE_LEISURE = ("swimming_pool", "pitch")     # same file: no tree or bush in these

# Canopy fill: tall canopy (CANOPY_FILL_MIN_M, smoothed) that the satellite
# shows green, off houses, roads and water.
CANOPY_FILL_MIN_M = 5.0
# Garden shrubs: green lidar shrub off the houses; none within BUSH_TREE_GAP_M
# of a tree trunk. A shrub within HEDGE_REACH_M of a parcel line is hedge.
BUSH_TREE_GAP_M = 1.5
HEDGE_REACH_M = 1.0
BUSH_NDVI_MIN = 0.15
BUSH_MIN_CELLS = 2             # 1 m lidar cells of shrub in a garden bush's square
# A town tree's trunk stands at least TOWN_TRUNK_CLEAR_M off a building
# outline (the crown may reach over the roof: tree_models keeps it narrow);
# outside the town bundle_trees.LONE_BUILDING_M holds. A garden shrub's
# middle stays BUSH_HOUSE_CLEAR_M off a wall.
TOWN_TRUNK_CLEAR_M = 1.0
BUSH_HOUSE_CLEAR_M = 0.5
# With the object export's objects/town_keepout.json (objects.write_town_keepout):
# the placed building models count as houses too (a model may reach past its
# outline), a trunk stands TREE_WALL_CLEAR_M off a garden wall or fence and
# TREE_HEDGE_CLEAR_M off a hedge bush, a garden shrub BUSH_WALL_CLEAR_M off a
# wall or fence, and none stands within BUSH_HEDGE_CLEAR_M of a hedge bush
# (the hedge is there already). The ground under a hedge bush is garden: bare
# soil or gravel there becomes lawn (hedge_ground).
TREE_WALL_CLEAR_M = 0.7
TREE_HEDGE_CLEAR_M = 1.0
BUSH_WALL_CLEAR_M = 0.6
BUSH_HEDGE_CLEAR_M = 1.2


def keepout_distances(keep: dict, x, z) -> tuple:
    """(m to the nearest garden wall/fence piece, m to the nearest hedge
    bush) for points (local x, z); inf where there is none near."""
    x = np.asarray(x, "float64")
    z = np.asarray(z, "float64")
    wall = distance_to(keep.get("lines") or [], x, z, max_m=10.0)
    hedge = np.full(len(x), np.inf)
    h = keep.get("hedges")
    if h is not None and len(h) and len(x):
        from scipy.spatial import cKDTree
        hedge, _ = cKDTree(h).query(np.c_[x, z], distance_upper_bound=10.0)
    return wall, hedge


def hedge_ground(hoff: str, area, hedges, town, models=None) -> int:
    """Paint the ground under the hedge bushes garden: a town cell holding a
    hedge bush whose ground is bare soil or gravel (surface_dirt.png,
    surface_gravel.png) becomes lawn (surface_grass.png), unless a building
    model or a road bed covers it. Needs a grass mask already (the layer list
    stays as it is). Returns the hedge cells that are lawn afterwards (made
    lawn now or by an earlier run), so running it again reports the same."""
    from .bundle_trees import _png_mask
    from .enfusion import _write_mask_png
    if hedges is None or not len(hedges) or town is None:
        return 0
    grass_p = os.path.join(hoff, "surface_grass.png")
    grass = _png_mask(grass_p, area.shape)
    if grass is None:
        return 0
    cell = area.cell_m
    h = np.asarray(hedges, "float64")
    rows = np.clip((area.shape[0] * cell - h[:, 1]) // cell, 0, area.shape[0] - 1).astype(int)
    cols = np.clip(h[:, 0] // cell, 0, area.shape[1] - 1).astype(int)
    under = np.zeros(area.shape, bool)
    under[rows, cols] = True
    under &= town
    bed = _png_mask(os.path.join(hoff, "surface_road_bed.png"), area.shape)
    if bed is not None:
        under &= ~(bed > 0)
    bmask = _png_mask(os.path.join(hoff, "buildings_mask.png"), area.shape)
    if bmask is not None:
        under &= ~(bmask > 0)
    if models:
        from rasterio import features as rfeat
        from affine import Affine
        tr = Affine(cell, 0, 0, 0, -cell, area.shape[0] * cell)
        under &= ~rfeat.rasterize([(m, 1) for m in models], out_shape=area.shape,
                                  transform=tr, all_touched=False).astype(bool)
    bare = np.zeros(area.shape, bool)
    masks = {}
    for name in ("dirt", "gravel"):
        p = os.path.join(hoff, f"surface_{name}.png")
        m = _png_mask(p, area.shape)
        if m is not None:
            masks[name] = (p, m)
            bare |= m > 0
    change = under & bare
    n = int((under & (bare | (grass > 0))).sum())
    if not change.any():
        return n
    for _name, (p, m) in masks.items():
        m = np.where(change, 0, m)
        _write_mask_png(p, m)
    _write_mask_png(grass_p, np.where(change, 255, grass))
    return n

# --------------------------------------------------------------------------- #
# Stock Reforger trees and bushes (Prefabs/Vegetation, GUIDs from the game's
# prefab catalogue), with the model's height and crown width in metres (the
# bounding box of its .xob, read from the game files on 2026-12-14).
# The game has no oak, cypress or Monterey pine:
#   Monterey pine (Pinus radiata: tall bare trunk, a broad irregular dome) is
#   the open-grown Scots pine (t_pinus_sylvestris_2s/3s/3w/3x), the stock
#   tree of the same build: a pine with its crown high above the roofs.
#   Monterey cypress (flat-topped, wind-shaped, dark, as wide as tall on the
#   coast) is the weathered Scots pine (T_Pinus_sylvestris_02_2sw/2swb/2fw,
#   Hero_3s for the biggest): the only stock evergreens with a flat,
#   wind-swept crown; the spruces are steeples.
#   Coast live oak (a dense, dark, rounded evergreen crown about as wide as
#   tall, often low and spreading) is small-leaved lime (t_tilia_cordata_3s,
#   rounded and dense) and hornbeam (t_carpinus_betulus_2s/3s, the plugin's
#   oak stand-in in the forests) when tall, plum (t_prunus_domestica_2s, a
#   dense round crown) when low. No rowan: its red berries are the first thing
#   seen in a street, and Carmel has none. No white-barked birch either.
#   Small garden trees (blackwood acacia, Victorian box, bay, fruit trees):
#   plum and apple (t_prunus_domestica_2s, t_malus_domestica_2s).
# --------------------------------------------------------------------------- #
_T = "Prefabs/Vegetation/Tree/"
TREE_MODELS = {
    "pine": [
        ("{74BEBD22201B37DA}" + _T + "t_pinus_sylvestris/t_pinus_sylvestris_2s.et", 11.7, 6.8),
        ("{03B4D5AAD4B9D8AA}" + _T + "t_pinus_sylvestris/t_pinus_sylvestris_3s.et", 22.8, 14.9),
        ("{FC9A12CDC5288469}" + _T + "t_pinus_sylvestris/t_pinus_sylvestris_3w.et", 27.4, 19.5),
        ("{CD20C2FBFB2D5BB6}" + _T + "t_pinus_sylvestris/t_pinus_sylvestris_3x.et", 23.2, 12.4),
    ],
    "cypress": [
        ("{CF028F294333CF03}" + _T + "t_pinus_sylvestris/T_Pinus_sylvestris_02_2swb.et", 14.1, 7.9),
        ("{A55D677BBD929F25}" + _T + "t_pinus_sylvestris/T_Pinus_sylvestris_02_2sw.et", 14.4, 11.0),
        ("{B20A80CD8C03BB6C}" + _T + "t_pinus_sylvestris/T_Pinus_sylvestris_02_2fw.et", 16.3, 12.5),
        ("{B170D4F4057DFD3F}" + _T + "t_pinus_sylvestris/T_Pinus_sylvestris_02_Hero_3s.et", 23.3, 24.0),
    ],
    "oak": [
        ("{CEFEBF266E7040A9}" + _T + "t_prunus_domestica/t_prunus_domestica_2s.et", 9.6, 9.0),
        ("{F89B942712FD22D6}" + _T + "t_carpinus_betulus/t_carpinus_betulus_2s.et", 19.7, 12.5),
        ("{8F91FCAFE65FCDA6}" + _T + "t_carpinus_betulus/t_carpinus_betulus_3s.et", 28.2, 20.8),
        ("{C46F2709EDF643D4}" + _T + "t_tilia_cordata/t_tilia_cordata_3s.et", 31.5, 22.3),
    ],
    "small": [
        ("{CEFEBF266E7040A9}" + _T + "t_prunus_domestica/t_prunus_domestica_2s.et", 9.6, 9.0),
        ("{1C6F9AD2669C17F9}" + _T + "t_malus_domestica/t_malus_domestica_2s.et", 7.3, 6.5),
    ],
}
# The biggest cypress model (24 m wide) only for crowns this tall, and rarely.
CYPRESS_HERO_MIN_M = 16.0
CYPRESS_HERO_SHARE = 0.15
# The scale a model may take (lidar height / model height).
TREE_SCALE = (0.45, 1.35)
# A crown beside a house: broadleaves and cypress (low crowns) no wider than
# twice the distance to the wall plus CROWN_OVERHANG_M; pines (crown high
# above the roof) plus PINE_OVERHANG_M.
CROWN_OVERHANG_M = 1.5
PINE_OVERHANG_M = 4.0
# Species shares by lidar height (top height, m): Carmel's 2023 street-tree
# inventory (coast live oak 40%, Monterey pine 18%, Monterey cypress 9%, the
# rest small ornamentals) weighted to what is tall: the tall tops are pines.
SPECIES_BY_HEIGHT = (            # (up to height, {species: share})
    (8.0, {"oak": 0.55, "small": 0.30, "pine": 0.10, "cypress": 0.05}),
    (14.0, {"oak": 0.55, "pine": 0.25, "cypress": 0.12, "small": 0.08}),
    (20.0, {"pine": 0.55, "oak": 0.30, "cypress": 0.15}),
    (1e9, {"pine": 0.85, "cypress": 0.10, "oak": 0.05}),
)
# The forest type mapped under a tree (CALVEG) favours its trees, and the
# coast favours cypress (Scenic Road, Pescadero Point).
FOREST_TYPE_BOOST = {"coniferous": {"pine": 2.0}, "deciduous": {"oak": 2.0},
                     "mixed": {"pine": 1.3, "oak": 1.3}, "redwood": {"pine": 1.5},
                     "riparian": {"oak": 1.5, "small": 1.5}}
COAST_CYPRESS = ((250.0, 4.0), (600.0, 1.5))       # (within m of the sea, cypress x)

_B = "Prefabs/Vegetation/Bush/"
BUSH_MODELS = {
    # knee-high: dog rose, raspberry, dwarf birch, grey willow, juniper
    "low": [
        ("{D9DF1D13919F19A0}" + _B + "b_rosa_canina_0s.et", 1.1, 1.8),
        ("{7BAA3CF64495B691}" + _B + "b_rubus_idaeus_0s.et", 1.0, 1.5),
        ("{905290F53779597F}" + _B + "Betula_Nana/b_betula_nana_1.et", 1.1, 3.5),
        ("{124518D13290A687}" + _B + "b_salix_cinerea_0.et", 1.6, 2.0),
    ],
    # head-high garden shrubs
    "mid": [
        ("{AED5759B653DF6D0}" + _B + "b_rosa_canina_1s.et", 2.2, 2.3),
        ("{81EE8FAE7539DAA1}" + _B + "b_juniperus_communis_0.et", 1.6, 2.3),
        ("{B9D966CCC7F6DF22}" + _B + "Betula_Nana/b_betula_nana_1d.et", 1.4, 3.8),
        ("{0CA0547EB03759E1}" + _B + "b_rubus_idaeus_1s.et", 1.4, 2.5),
    ],
    # big shrubs: hazel, elder, grey willow
    "tall": [
        ("{C98A6C1C2372354E}" + _B + "b_corylus_avellana_1.et", 3.8, 3.8),
        ("{D6EC31A48403A52A}" + _B + "b_sambucus_nigra_1.et", 3.4, 4.0),
        ("{BA785041AC632123}" + _B + "b_salix_cinerea_1.et", 4.4, 5.1),
    ],
    # hedges (pittosporum, privet, cypress): upright juniper and hazel
    "hedge": [
        ("{6C454FA2B0FAFAEE}" + _B + "b_juniperus_communis_1s.et", 4.9, 3.4),
        ("{6C454FA2B0FAFAEE}" + _B + "b_juniperus_communis_1s.et", 4.9, 3.4),
        ("{C98A6C1C2372354E}" + _B + "b_corylus_avellana_1.et", 3.8, 3.8),
    ],
}
BUSH_SCALE = (0.35, 1.5)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def town_settings(output) -> dict | None:
    """output.town_green of a profile, checked, with defaults; None when it is not
    set or says enabled: false. ValueError says what is wrong.

        town_green:
          reach_m: 20            # town = land this near a building (gaps closed)
          ground: true           # repaint the town's ground
          paved: {path: <vector file>}   # parking + commercial/retail -> asphalt
          trees: all             # every lidar crown in town a lone tree,
                                 # outside any limit (`capped`: under
                                 # output.limits and scattered_trees)
          tree_species: monterey # stock trees per species (tree_models)
          canopy_fill_m: 6       # 0 = no trees but the crown tops
          bushes: true           # garden shrubs from the lidar
          parcels: {path: <vector file>}  # shrubs along parcel lines = hedges
          bush_spacing_m: 2.6
          hedge_spacing_m: 1.6
    """
    raw = output.get("town_green") if isinstance(output, dict) else None
    if raw is None or raw is False:
        return None
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("must be a mapping (or true)")
    if raw.get("enabled", True) is False:
        return None
    known = {"enabled", "reach_m", "ground", "paved", "trees", "tree_species", "canopy_fill_m",
             "bushes", "parcels", "bush_spacing_m", "hedge_spacing_m"}
    extra = sorted(set(raw) - known)
    if extra:
        raise ValueError(f"unknown key(s) {extra} (known: {sorted(known)})")
    out = {"reach_m": TOWN_REACH_M, "ground": True, "paved": None, "trees": "all",
           "tree_species": "monterey", "canopy_fill_m": TOWN_CANOPY_FILL_M, "bushes": True,
           "parcels": None, "bush_spacing_m": TOWN_BUSH_SPACING_M,
           "hedge_spacing_m": TOWN_HEDGE_SPACING_M}
    for k in ("reach_m", "canopy_fill_m", "bush_spacing_m", "hedge_spacing_m"):
        if k in raw:
            v = raw[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                    or v < 0 or (k != "canopy_fill_m" and v == 0):
                raise ValueError(f"{k} must be a positive number (got {v!r})")
            out[k] = float(v)
    for k in ("ground", "bushes"):
        if k in raw:
            if not isinstance(raw[k], bool):
                raise ValueError(f"{k} must be true or false (got {raw[k]!r})")
            out[k] = raw[k]
    if "trees" in raw:
        if raw["trees"] not in ("all", "capped"):
            raise ValueError(f"trees must be 'all' or 'capped' (got {raw['trees']!r})")
        out["trees"] = raw["trees"]
    if "tree_species" in raw:
        if raw["tree_species"] not in ("monterey", "none"):
            raise ValueError(f"tree_species must be 'monterey' or 'none' (got {raw['tree_species']!r})")
        out["tree_species"] = raw["tree_species"]
    for k in ("paved", "parcels"):
        v = raw.get(k)
        if v is None:
            continue
        if isinstance(v, str):
            v = {"path": v}
        if not isinstance(v, dict) or not isinstance(v.get("path"), str):
            raise ValueError(f"{k} must be {{path: <vector file>}} (got {v!r})")
        out[k] = {"path": v["path"], **({"layer": str(v["layer"])} if v.get("layer") else {})}
    return out


# --------------------------------------------------------------------------- #
# Masks on the terrain grid
# --------------------------------------------------------------------------- #
def town_mask(buildings, land, cell_m: float, reach_m: float = TOWN_REACH_M) -> np.ndarray:
    """The town: land within reach_m of a building footprint, with the gaps
    between (up to twice reach_m across) closed. bool, terrain grid."""
    from scipy import ndimage
    b = np.asarray(buildings) > 0
    if not b.any():
        return np.zeros(b.shape, bool)
    near = ndimage.distance_transform_edt(~b, sampling=cell_m) <= reach_m
    grown = ndimage.distance_transform_edt(~near, sampling=cell_m) <= reach_m
    closed = ~(ndimage.distance_transform_edt(grown, sampling=cell_m) <= reach_m)
    out = (near | closed) & grown
    if land is not None:
        out &= np.asarray(land, bool)
    return out


def write_town_png(hoff: str, town) -> None:
    from .enfusion import _write_mask_png
    _write_mask_png(os.path.join(hoff, TOWN_PNG),
                    None if town is None else np.where(town, 255, 0))


def read_town_png(hoff: str, shape) -> np.ndarray | None:
    from .bundle_trees import _png_mask
    m = _png_mask(os.path.join(hoff, TOWN_PNG), shape)
    return None if m is None else m > 0


def town_shape(town, area, simplify_m: float = 1.0):
    """The town mask (terrain grid, row 0 north) as one shapely geometry in
    local metres (SW corner = 0,0, Z north), for the forest cut; None if empty."""
    if town is None or not np.any(town):
        return None
    import rasterio.features
    from rasterio.transform import from_origin
    from shapely.geometry import shape
    from shapely.ops import unary_union
    local = from_origin(0.0, area.rows * area.cell_m, area.cell_m, area.cell_m)
    polys = [shape(g) for g, v in rasterio.features.shapes(
        np.asarray(town, "uint8"), mask=np.asarray(town, bool), transform=local) if v]
    g = unary_union(polys)
    return g.simplify(simplify_m) if simplify_m else g


def ndvi_from_png(hoff: str, shape) -> np.ndarray | None:
    """handoff/ndvi.png (enfusion.write_ndvi_png) back to NDVI; NaN = unknown."""
    from .bundle_trees import _png_mask
    from .enfusion import NDVI_PNG
    v = _png_mask(os.path.join(hoff, NDVI_PNG), shape)
    if v is None:
        return None
    v = v.astype("float32")
    return np.where(v > 0, (v - 1) / 127.0 - 1.0, np.nan).astype("float32")


def building_outlines_local(bundle: str, area) -> list:
    """The building footprints of a bundle in local metres: the object
    export's objects/buildings.geojson (every outline, placed or not)."""
    path = os.path.join(bundle, "objects", "buildings.geojson")
    if not os.path.exists(path):
        return []
    import geopandas as gpd
    from shapely import affinity
    gdf = gpd.read_file(path)
    if not len(gdf):
        return []
    left, bottom, _r, _t = area.bounds
    gdf = (gdf.set_crs(4326) if gdf.crs is None else gdf).to_crs(area.crs)
    return [affinity.translate(g, xoff=-left, yoff=-bottom)
            for g in gdf.geometry if g is not None and not g.is_empty]


def distance_to(geoms: list, x, z, max_m: float = 50.0) -> np.ndarray:
    """Metres from each point (local x, z) to the nearest of `geoms` (0 inside
    one); inf when none is within max_m."""
    x = np.asarray(x, "float64")
    out = np.full(len(x), np.inf)
    if not geoms or not len(x):
        return out
    import shapely
    tree = shapely.STRtree(geoms)
    pts = shapely.points(x, np.asarray(z, "float64"))
    (ip, _ig), d = tree.query_nearest(pts, max_distance=max_m, return_distance=True,
                                      all_matches=False)
    out[ip] = np.minimum(out[ip], d)
    return out


def chm_on_grid(chm_path: str, area, resampling: str = "max") -> np.ndarray | None:
    """The lidar canopy height (m) on the terrain grid of `area`, each cell
    the max (or mean) of the canopy cells in it; NaN where unsurveyed."""
    if not chm_path or not os.path.exists(chm_path):
        return None
    import rasterio
    from rasterio.warp import Resampling, reproject
    from .lidar import CHM_NODATA, CHM_STEP_M
    out = np.full(area.shape, 255, "uint8")
    with rasterio.open(chm_path) as src:
        reproject(source=rasterio.band(src, 1), destination=out,
                  src_transform=src.transform, src_crs=src.crs,
                  dst_transform=area.transform, dst_crs=area.crs,
                  resampling=getattr(Resampling, resampling), src_nodata=CHM_NODATA,
                  dst_nodata=CHM_NODATA)
    h = out.astype("float32") * CHM_STEP_M
    h[out == CHM_NODATA] = np.nan
    return h


def _read_vectors(spec: dict, crs, layers=None):
    import geopandas as gpd
    import pyogrio
    path = spec["path"]
    if not os.path.exists(path):
        return []
    names = [spec["layer"]] if spec.get("layer") else (
        layers or [n for n, _ in pyogrio.list_layers(path)])
    out = []
    have = {n for n, _ in pyogrio.list_layers(path)}
    for n in names:
        if n not in have:
            continue
        g = gpd.read_file(path, layer=n)
        if len(g):
            out.append((n, (g.set_crs(4326) if g.crs is None else g).to_crs(crs)))
    return out


def paved_mask(spec: dict | None, area) -> np.ndarray | None:
    """Parking lots and the shopping streets (OpenStreetMap amenity=parking
    and landuse=commercial/retail polygons of the file `spec` names) on the
    terrain grid. None without a file."""
    if not spec:
        return None
    import rasterio.features
    shapes = []
    for _name, g in _read_vectors(spec, area.crs, ["amenity", "landuse"]):
        keep = np.zeros(len(g), bool)
        if "amenity" in g:
            keep |= g["amenity"].isin(PAVED_AMENITY).to_numpy()
        if "landuse" in g:
            keep |= g["landuse"].isin(PAVED_LANDUSE).to_numpy()
        poly = g.geometry.geom_type.isin(["Polygon", "MultiPolygon"]).to_numpy()
        shapes += [(geom, 1) for geom in g.geometry[keep & poly] if geom is not None]
    if not shapes:
        return np.zeros(area.shape, bool)
    return rasterio.features.rasterize(shapes, out_shape=area.shape, transform=area.transform,
                                       dtype="uint8").astype(bool)


LAWN_PARK_MAX_M2 = 10_000.0    # a town square or a pocket park; bigger ones are woods and beach
LAWN_RING_M = 25.0             # town round it: this much of a ring this wide is town
LAWN_IN_TOWN = 0.5             # (the middle of a square is farther from a house than TOWN_REACH_M)


def lawn_parks(spec: dict | None, area, town) -> np.ndarray | None:
    """The small parks of the town (OpenStreetMap leisure=park, at most
    LAWN_PARK_MAX_M2) on the terrain grid: mown lawn, whatever wild grass the
    land cover says. None without a file or a park."""
    if not spec:
        return None
    import rasterio.features
    from scipy import ndimage
    out = None
    for _name, g in _read_vectors(spec, area.crs, ["leisure"]):
        if "leisure" not in g:
            continue
        for geom in g.geometry[(g["leisure"] == "park").to_numpy()]:
            if geom is None or geom.geom_type not in ("Polygon", "MultiPolygon") \
                    or geom.area > LAWN_PARK_MAX_M2:
                continue
            m = rasterio.features.rasterize([(geom, 1)], out_shape=area.shape,
                                            transform=area.transform, dtype="uint8").astype(bool)
            if not m.any():
                continue
            ring = (ndimage.distance_transform_edt(~m, sampling=area.cell_m) <= LAWN_RING_M) & ~m
            if town[ring].mean() >= LAWN_IN_TOWN:
                out = m if out is None else out | m
    return out


def no_tree_shapes(cfg: dict | None, area) -> list:
    """Swimming pools and sports pitches (OpenStreetMap leisure=swimming_pool
    and pitch polygons of the town_green.paved file) in local metres: no tree,
    garden shrub or forest area stands in one. [] without a file."""
    spec = (cfg or {}).get("paved")
    if not spec:
        return []
    from shapely import affinity
    left, bottom, _r, _t = area.bounds
    out = []
    for _name, g in _read_vectors(spec, area.crs, ["leisure"]):
        if "leisure" not in g:
            continue
        for geom in g.geometry[g["leisure"].isin(NO_TREE_LEISURE).to_numpy()]:
            if geom is not None and geom.geom_type in ("Polygon", "MultiPolygon"):
                out.append(affinity.translate(geom, xoff=-left, yoff=-bottom))
    return out


def forest_keepout(bundle: str, area, cfg: dict | None, margin_m: float):
    """What the forest areas of a town profile are cut by beside the town
    itself: every building outline and placed model grown margin_m (the town
    mask is drawn from the land cover's buildings; the object export's source
    may hold a few more) and the pools and pitches. One geometry or None."""
    import shapely
    from .objects import read_town_keepout
    houses = building_outlines_local(bundle, area) \
        + read_town_keepout(os.path.join(bundle, "objects"))["models"]
    parts = [g.buffer(margin_m) for g in houses] + no_tree_shapes(cfg, area)
    return shapely.union_all([g if g.is_valid else shapely.make_valid(g) for g in parts]) \
        if parts else None


def satellite_brightness(bundle: str, shape) -> np.ndarray | None:
    """The bundle's satellite_map.png as mean RGB on the terrain grid (box
    mean; `shape` rows x cols), None without one or of another aspect."""
    path = os.path.join(bundle, "satellite_map.png")
    if not os.path.exists(path):
        return None
    from . import rio
    from PIL import Image
    with rio.open_png(path) as im:
        w, h = im.size
        if abs(w / shape[1] - h / shape[0]) > 1e-6:
            return None
        g = np.asarray(im.convert("L").resize((shape[1], shape[0]), Image.BOX), "float32")
    return g


def town_ground(town, *, buildings=None, chm=None, ndvi=None, paved=None,
                bright=None, cell_m: float = 2.0, lawn=None) -> dict:
    """The town's ground as {surface name: bool grid} (TOWN_SURFACES), for
    the cells of `town`; each town cell is in exactly one. `chm` is the lidar
    height on the grid (max per cell), `ndvi` the satellite's, `bright` the
    satellite map's brightness (satellite_brightness), `lawn` the mown parks
    (lawn_parks): lawn also under their trees and where a shopping quarter's
    polygon lies over them."""
    from scipy import ndimage
    shape = town.shape
    nd = np.full(shape, np.nan, "float32") if ndvi is None else np.asarray(ndvi, "float32")
    h = np.zeros(shape, "float32") if chm is None else np.nan_to_num(chm, nan=0.0)
    green = np.nan_to_num(nd, nan=-1.0) >= TOWN_GREEN_NDVI
    canopy = h >= TOWN_CANOPY_M
    shrub = (h >= TOWN_SHRUB_M[0]) & (h < TOWN_SHRUB_M[1]) \
        & (np.nan_to_num(nd, nan=-1.0) >= TOWN_SHRUB_NDVI)
    bld = np.zeros(shape, bool) if buildings is None else np.asarray(buildings) > 0
    pav = np.zeros(shape, bool) if paved is None else np.asarray(paved, bool)
    left = town.copy()
    out = {}

    def take(name, m):
        m = m & left
        left[m] = False
        out[name] = out.get(name, np.zeros(shape, bool)) | m

    take(TOWN_SURFACES["building"], bld)
    if lawn is not None:
        take(TOWN_SURFACES["green"], lawn)
    # paved: all of it but the planted beds and lawns open to the sky
    take(TOWN_SURFACES["paved"], pav & ~shrub & ~(green & ~canopy))
    take(TOWN_SURFACES["canopy"], canopy)
    take(TOWN_SURFACES["green"], green | shrub)
    if bright is not None and np.shape(bright) == shape:
        pale = ndimage.uniform_filter(np.nan_to_num(np.asarray(bright, "float32")), 3) \
            >= TOWN_PALE_RGB
        take(TOWN_SURFACES["pale"], pale)
    if TOWN_LITTER_M > 0 and canopy.any():
        near = ndimage.distance_transform_edt(~canopy, sampling=cell_m) <= TOWN_LITTER_M
        take(TOWN_SURFACES["litter"], near)
    take(TOWN_SURFACES["bare"], left.copy())
    return {k: v for k, v in out.items() if v.any()}


# --------------------------------------------------------------------------- #
# Trees
# --------------------------------------------------------------------------- #
def _hash01(x, z, salt: int) -> np.ndarray:
    """A number in [0, 1) fixed by a place (decimetres) and a salt: the same
    tree takes the same model on every run and in every window."""
    xi = np.rint(np.asarray(x, "float64") * 10).astype("int64")
    zi = np.rint(np.asarray(z, "float64") * 10).astype("int64")
    h = (xi * 73856093) ^ (zi * 19349663) ^ (salt * 83492791)
    h = (h ^ (h >> 13)) * 1274126177
    h = h ^ (h >> 16)
    return (h & 0xFFFFFF).astype("float64") / float(0x1000000)


def species_for(height, *, forest_type=None, coast_m=None, x=None, z=None) -> np.ndarray:
    """One species name per tree (SPECIES_BY_HEIGHT, FOREST_TYPE_BOOST,
    COAST_CYPRESS), drawn by a hash of its place."""
    height = np.asarray(height, "float64")
    n = len(height)
    names = ["pine", "cypress", "oak", "small"]
    w = np.zeros((n, len(names)))
    lo = -np.inf
    for top, shares in SPECIES_BY_HEIGHT:
        sel = (height > lo) & (height <= top) if np.isfinite(lo) else height <= top
        for j, s in enumerate(names):
            w[sel, j] = shares.get(s, 0.0)
        lo = top
    if forest_type is not None:
        ft = np.asarray(forest_type, dtype=object)
        for t, boost in FOREST_TYPE_BOOST.items():
            sel = ft == t
            for s, f in boost.items():
                w[sel, names.index(s)] *= f
    if coast_m is not None:
        cm = np.asarray(coast_m, "float64")
        done = np.zeros(n, bool)
        for reach, f in COAST_CYPRESS:
            sel = (cm <= reach) & ~done
            w[sel, names.index("cypress")] *= f
            done |= sel
    w /= np.maximum(w.sum(1, keepdims=True), 1e-12)
    u = _hash01(x if x is not None else np.arange(n), z if z is not None else np.zeros(n), 1)
    pick = (np.cumsum(w, 1) < u[:, None]).sum(1)
    return np.array(names, dtype=object)[np.minimum(pick, len(names) - 1)]


def tree_models(height, species, *, building_m=None, x=None, z=None) -> list:
    """(prefab, scale) per tree: a model of its species (TREE_MODELS) that
    the lidar height scales to within TREE_SCALE, picked by a hash of its
    place; beside a house (building_m, the distance to the nearest wall) one
    whose crown fits (CROWN_OVERHANG_M), shrunk if none does."""
    height = np.asarray(height, "float64")
    n = len(height)
    u = _hash01(x if x is not None else np.arange(n), z if z is not None else np.zeros(n), 2)
    u2 = _hash01(x if x is not None else np.arange(n), z if z is not None else np.zeros(n), 3)
    out = []
    lo_s, hi_s = TREE_SCALE
    for i in range(n):
        sp = species[i]
        models = TREE_MODELS[sp]
        h = max(float(height[i]), 2.0)
        if sp == "cypress":
            hero = h >= CYPRESS_HERO_MIN_M and u2[i] < CYPRESS_HERO_SHARE
            models = [m for m in models if ("Hero" in m[0]) == hero]
        fit = [m for m in models if lo_s <= h / m[1] <= hi_s] or \
            [min(models, key=lambda m: abs(math.log(h / m[1])))]
        if building_m is not None and np.isfinite(building_m[i]):
            room = 2.0 * (float(building_m[i]) + (PINE_OVERHANG_M if sp == "pine" else CROWN_OVERHANG_M))
            narrow = [m for m in fit if m[2] * min(hi_s, max(lo_s, h / m[1])) <= room]
            if narrow:
                fit = narrow
            else:
                fit = [min(fit, key=lambda m: m[2] / m[1])]
        prefab, mh, mw = fit[int(u[i] * len(fit)) % len(fit)]
        s = min(hi_s, max(lo_s, h / mh))
        if building_m is not None and np.isfinite(building_m[i]):
            room = 2.0 * (float(building_m[i]) + (PINE_OVERHANG_M if sp == "pine" else CROWN_OVERHANG_M))
            if mw * s > room:
                s = max(lo_s, room / mw)
        out.append((prefab, round(s, 2)))
    return out


def canopy_fill(chm_path: str, bounds, ok, cell_m: float, trees_xz, spacing_m: float):
    """More lone trees on tall canopy (CANOPY_FILL_MIN_M, smoothed) that is
    farther than `spacing_m` from every tree in `trees_xz` (local metres) and
    from every tree this adds: a jittered grid of spacing_m / 2, taken in a
    fixed order. `ok` (terrain grid, row 0 north) is where a tree may stand.
    Returns (x, z, height) in local metres."""
    import rasterio
    from rasterio.windows import from_bounds
    from scipy import ndimage
    from scipy.spatial import cKDTree
    from .lidar import CHM_NODATA, CHM_STEP_M
    if not spacing_m or not chm_path or not os.path.exists(chm_path):
        return np.zeros(0), np.zeros(0), np.zeros(0)
    left, bottom, right, top = bounds
    with rasterio.open(chm_path) as ds:
        res = abs(ds.transform.a)
        w = from_bounds(left, bottom, right, top, ds.transform).round_offsets().round_lengths()
        a = ds.read(1, window=w, boundless=True, fill_value=CHM_NODATA)
        t = ds.window_transform(w)
    h = np.where(a == CHM_NODATA, 0, a).astype("float32") * CHM_STEP_M
    hs = ndimage.gaussian_filter(h, 1.0 / res)
    tall = hs >= CANOPY_FILL_MIN_M
    hmax = ndimage.maximum_filter(h, size=max(1, int(round(3.0 / res))) | 1)
    rows, cols = ok.shape
    step = spacing_m / 2.0
    gx = np.arange(0.0, right - left, step)
    gz = np.arange(0.0, top - bottom, step)
    X, Z = np.meshgrid(gx, gz)
    X, Z = X.ravel(), Z.ravel()
    X, Z = X + step * _hash01(X, Z, 5), Z + step * _hash01(X, Z, 6)
    # on the canopy raster
    cr = ((t.f - (bottom + Z)) / res).astype(int)
    cc = ((left + X - t.c) / res).astype(int)
    inside = (cr >= 0) & (cr < h.shape[0]) & (cc >= 0) & (cc < h.shape[1])
    X, Z, cr, cc = X[inside], Z[inside], cr[inside], cc[inside]
    rr = np.clip(((top - bottom - Z) / cell_m).astype(int), 0, rows - 1)
    tc = np.clip((X / cell_m).astype(int), 0, cols - 1)
    keep = tall[cr, cc] & ok[rr, tc]
    X, Z, H = X[keep], Z[keep], hmax[cr[keep], cc[keep]]
    if not len(X):
        return np.zeros(0), np.zeros(0), np.zeros(0)
    if len(trees_xz):
        d, _ = cKDTree(np.asarray(trees_xz)).query(np.c_[X, Z])
        far = d >= spacing_m
        X, Z, H = X[far], Z[far], H[far]
    # never two new ones within the spacing: taken tallest first, in buckets
    order = np.lexsort((_hash01(X, Z, 7), -H))
    X, Z, H = X[order], Z[order], H[order]
    taken = np.zeros(len(X), bool)
    grid: dict = {}
    s2 = spacing_m * spacing_m
    for i in range(len(X)):
        kx, kz = int(X[i] // spacing_m), int(Z[i] // spacing_m)
        clash = False
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for j in grid.get((kx + dx, kz + dz), ()):
                    if (X[j] - X[i]) ** 2 + (Z[j] - Z[i]) ** 2 < s2:
                        clash = True
                        break
                if clash:
                    break
            if clash:
                break
        if not clash:
            taken[i] = True
            grid.setdefault((kx, kz), []).append(i)
    return X[taken], Z[taken], H[taken]


def coast_distance(bundle: str, area, sea_level_m: float) -> np.ndarray | None:
    """Metres to the sea (heightmap.tif at or under sea level + 0.5), terrain grid."""
    import rasterio
    from scipy import ndimage
    tif = os.path.join(bundle, "heightmap.tif")
    if not os.path.exists(tif):
        return None
    with rasterio.open(tif) as ds:
        g = ds.read(1).astype("float32")
        nd = ds.nodata
    sea = ~np.isfinite(g) | (g <= sea_level_m + 0.5)
    if nd is not None:
        sea |= g == nd
    if not sea.any():
        return np.full(g.shape, np.inf, "float32")
    return ndimage.distance_transform_edt(~sea, sampling=area.cell_m).astype("float32")


def forest_type_grid(bundle: str, area) -> np.ndarray | None:
    """The forest type mapped (handoff/biome_forests.geojson, before any cut)
    on the terrain grid: 0 none, else 1 + the index in TYPE_NAMES."""
    path = os.path.join(bundle, "handoff", "biome_forests.geojson")
    if not os.path.exists(path):
        return None
    import geopandas as gpd
    import rasterio.features
    gdf = gpd.read_file(path)
    if gdf.empty or "forest_type" not in gdf:
        return None
    gdf = (gdf.set_crs(4326) if gdf.crs is None else gdf).to_crs(area.crs)
    shapes = [(g, TYPE_NAMES.index(t) + 1) for g, t in zip(gdf.geometry, gdf["forest_type"])
              if g is not None and t in TYPE_NAMES]
    if not shapes:
        return None
    return rasterio.features.rasterize(shapes, out_shape=area.shape, transform=area.transform,
                                       dtype="uint8")


TYPE_NAMES = ("coniferous", "deciduous", "mixed", "redwood", "riparian", "scrub")


# --------------------------------------------------------------------------- #
# Garden shrubs
# --------------------------------------------------------------------------- #
def parcel_lines_mask(spec: dict | None, chm_transform, shape, crs) -> np.ndarray | None:
    """Parcel boundaries (output.town_green.parcels) burnt on the 1 m canopy grid,
    grown to HEDGE_REACH_M."""
    if not spec:
        return None
    import rasterio.features
    from scipy import ndimage
    lines = []
    for _n, g in _read_vectors(spec, crs):
        lines += [geom.boundary for geom in g.geometry
                  if geom is not None and not geom.is_empty and geom.geom_type in ("Polygon", "MultiPolygon")]
    if not lines:
        return None
    m = rasterio.features.rasterize([(ln, 1) for ln in lines], out_shape=shape,
                                    transform=chm_transform, all_touched=True, dtype="uint8") > 0
    res = abs(chm_transform.a)
    k = int(round(HEDGE_REACH_M / res))
    return ndimage.binary_dilation(m, iterations=k) if k > 0 else m


def garden_bushes(chm_path: str, bounds, crs, ok, cell_m: float, ndvi, trees_xz, *,
                  parcels: dict | None = None, bush_spacing_m: float = TOWN_BUSH_SPACING_M,
                  hedge_spacing_m: float = TOWN_HEDGE_SPACING_M):
    """Garden shrubs and hedges from the lidar: one bush per square of
    bush_spacing_m (hedge_spacing_m along parcel lines) that holds green shrub
    (TOWN_SHRUB_M high, NDVI BUSH_NDVI_MIN or more), where `ok` (terrain grid)
    allows and not within BUSH_TREE_GAP_M of a tree. Returns a list of
    (x, z, height, kind) with kind 'hedge' or 'garden', local metres."""
    import rasterio
    from rasterio.windows import from_bounds
    from scipy.spatial import cKDTree
    from .lidar import CHM_NODATA, CHM_STEP_M
    if not chm_path or not os.path.exists(chm_path):
        return []
    left, bottom, right, top = bounds
    with rasterio.open(chm_path) as ds:
        res = abs(ds.transform.a)
        w = from_bounds(left, bottom, right, top, ds.transform).round_offsets().round_lengths()
        a = ds.read(1, window=w, boundless=True, fill_value=CHM_NODATA)
        t = ds.window_transform(w)
    h = np.where(a == CHM_NODATA, 0, a).astype("float32") * CHM_STEP_M
    rows, cols = ok.shape
    r1, c1 = np.indices(h.shape, sparse=True)
    X = t.c + (c1 + 0.5) * res - left                  # local metres of each 1 m cell
    Z = t.f - (r1 + 0.5) * res - bottom
    tr = np.clip(((top - bottom - Z) / cell_m).astype(int), 0, rows - 1)
    tc = np.clip((X / cell_m).astype(int), 0, cols - 1)
    nd = np.nan_to_num(np.asarray(ndvi, "float32"), nan=-1.0) if ndvi is not None else None
    shrub = (h >= TOWN_SHRUB_M[0]) & (h < TOWN_SHRUB_M[1]) & ok[tr, tc]
    if nd is not None:
        shrub &= nd[tr, tc] >= BUSH_NDVI_MIN
    inside = (X >= 0) & (X < right - left) & (Z >= 0) & (Z < top - bottom)
    shrub &= inside
    hedge_zone = parcel_lines_mask(parcels, t, h.shape, crs)
    out = []
    for kind, spacing, zone in (("hedge", hedge_spacing_m, hedge_zone),
                                ("garden", bush_spacing_m, None)):
        if kind == "hedge":
            if hedge_zone is None:
                continue
            cells = shrub & hedge_zone
        else:
            cells = shrub & (~hedge_zone if hedge_zone is not None else True)
        r, c = np.nonzero(cells)
        if not len(r):
            continue
        x = (t.c + (c + 0.5) * res - left).astype("float64")
        z = (t.f - (r + 0.5) * res - bottom).astype("float64")
        key = (z // spacing).astype("int64") * 1_000_000 + (x // spacing).astype("int64")
        pri = _hash01(x, z, 11 if kind == "hedge" else 12)
        order = np.lexsort((pri, key))
        ks = key[order]
        first = np.r_[True, ks[1:] != ks[:-1]]
        # a square needs BUSH_MIN_CELLS of shrub (one lidar cell is a car
        # mirror, a gate post, a bin), the hedge band one
        starts = np.nonzero(first)[0]
        n_in = np.diff(np.r_[starts, len(ks)])
        pick = order[starts[n_in >= (1 if kind == "hedge" else BUSH_MIN_CELLS)]]
        out += [(float(x[i]), float(z[i]), float(h[r[i], c[i]]), kind) for i in pick]
    if out and len(trees_xz):
        xz = np.array([[o[0], o[1]] for o in out])
        d, _ = cKDTree(np.asarray(trees_xz)).query(xz)
        out = [o for o, di in zip(out, d) if di >= BUSH_TREE_GAP_M]
    return out


def bush_rows(bushes, ground_y) -> list:
    """CSV rows (objects.write_object_csv) for garden_bushes(): a stock bush
    of the right height class, scaled to the lidar height."""
    if not bushes:
        return []
    x = np.array([b[0] for b in bushes])
    z = np.array([b[1] for b in bushes])
    u = _hash01(x, z, 21)
    yaw = _hash01(x, z, 22) * 360.0
    rows = []
    lo_s, hi_s = BUSH_SCALE
    for i, (bx, bz, h, kind) in enumerate(bushes):
        cls = "hedge" if kind == "hedge" else ("low" if h < 1.2 else "mid" if h < 2.2 else "tall")
        models = BUSH_MODELS[cls]
        prefab, mh, _mw = models[int(u[i] * len(models)) % len(models)]
        s = min(hi_s, max(lo_s, max(h, 0.5) / mh))
        rows.append({"prefab": prefab, "kind": "bush", "x": bx, "z": bz, "y": float(ground_y[i]),
                     "yaw": float(yaw[i]), "scale": round(s, 2)})
    return rows
