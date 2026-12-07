"""Phase 5 Enfusion handoff tests — offline.

forest_type / surface mapping, the vegetation FeatureCollection schema (woody
biomes only, generator-readable keys), and the surface-mask raster encoding.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
gpd = pytest.importorskip("geopandas")
pytest.importorskip("PIL")
from rasterio.transform import from_origin                 # noqa: E402

from biome_brain import enfusion as E                      # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.profile import load_profile               # noqa: E402

_PROF = """\
profile: t
geometry: {sieve_m2: 4}
sources: {}
biomes:
  redwood:   {kind: forest, weight: 1.0, when: null, claims: {calveg: [RDW]}}
  coastal_scrub: {kind: scrub, weight: 0.9, when: null, claims: {calveg: [CSC]}}
  annual_grassland: {kind: grass, weight: 0.0, when: null, claims: {calveg: [AGS]}}
fallback: {biome: annual_grassland}
"""


def _prof(tmp_path):
    p = tmp_path / "p.yaml"; p.write_text(_PROF)
    return load_profile(str(p))


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(26910),
                       transform=from_origin(0, 100, 1.0, 1.0), cell_m=1.0,
                       rows=100, cols=100)


def test_forest_type_and_surface_maps(tmp_path):
    prof = _prof(tmp_path)
    by = {b.key: b for b in prof.biomes}
    assert E.forest_type_for(by["redwood"]) == "coniferous"
    assert E.forest_type_for(by["coastal_scrub"]) == "scrub"
    assert E.forest_type_for(by["annual_grassland"]) is None   # grass -> no veg spline
    assert E.surface_for(by["redwood"]) == "pine_floor"
    assert E.surface_for(by["annual_grassland"]) == "grass"


# Regression: non-Big-Sur profiles (the worldwide Fetch profile and the ca-*
# presets) emit vegetation splines too. Before the kind-based fallback, their
# biomes were unmapped and every Fetch map came out with zero forest polygons.
_PROF_GENERIC = """
species: {}
terrain: {}
geometry: {sieve_m2: 4}
sources: {}
biomes:
  conifer_forest:   {kind: forest, weight: 1.0, when: null}
  broadleaf_forest: {kind: forest, weight: 0.9, when: null}
  subalpine_forest: {kind: forest, weight: 0.8, when: null}
  shrubland:        {kind: scrub,  weight: 0.7, when: null}
  vineyard:         {kind: scrub,  weight: 0.6, when: null}
  grassland:        {kind: grass,  weight: 0.0, when: null}
fallback: {biome: grassland}
"""


def test_forest_type_fallback_by_kind(tmp_path):
    p = tmp_path / "g.yaml"; p.write_text(_PROF_GENERIC)
    by = {b.key: b for b in load_profile(str(p)).biomes}
    assert E.forest_type_for(by["conifer_forest"]) == "coniferous"
    assert E.forest_type_for(by["broadleaf_forest"]) == "deciduous"
    assert E.forest_type_for(by["subalpine_forest"]) == "mixed"   # woody, unclassified
    assert E.forest_type_for(by["shrubland"]) == "scrub"
    assert E.forest_type_for(by["vineyard"]) is None              # scrub-kind, no trees
    assert E.forest_type_for(by["grassland"]) is None


def test_vegetation_features_woody_only(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.zeros((100, 100), np.uint8)
    bid[:50, :] = 1        # redwood (forest)
    bid[50:, :50] = 2      # coastal_scrub
    bid[50:, 50:] = 3      # grassland -> excluded from veg features
    veg = E.build_vegetation_features(bid, area, prof.biomes, min_area_m2=10)
    assert veg.crs.to_epsg() == 4326               # generator wants WGS84
    biomes = set(veg["biome"])
    assert "redwood" in biomes and "coastal_scrub" in biomes
    assert "annual_grassland" not in biomes        # grass has no forest_type
    # generator-readable keys present
    row = veg[veg["biome"] == "redwood"].iloc[0]
    assert row["leaf_type"] == "needleleaved" and row["forest_type"] == "coniferous"


def test_surface_masks_encoding(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8)            # all redwood -> pine_floor
    bid[0, 0] = 3                                   # one grass cell
    reg = {"land": np.ones((100, 100), bool),
           "slope_deg": np.zeros((100, 100), "float32")}
    masks = E.build_surface_masks(bid, reg, area, prof.biomes)
    assert "pine_floor" in masks and "grass" in masks
    assert masks["pine_floor"].dtype == np.uint8
    assert set(np.unique(masks["pine_floor"])) <= {0, 255}
    assert masks["grass"][0, 0] == 255


def test_surface_rock_from_slope(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8)
    slope = np.zeros((100, 100), "float32"); slope[0, :] = 45.0   # a steep row
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope}
    masks = E.build_surface_masks(bid, reg, area, prof.biomes, rock_slope_deg=38.0)
    assert "rock" in masks and masks["rock"][0, 0] == 255
    assert masks["pine_floor"][0, 0] == 0          # steep cell ceded to rock


def test_empty_vegetation_is_wgs84_with_schema(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.full((100, 100), 3, np.uint8)         # all grass -> no woody biome
    veg = E.build_vegetation_features(bid, area, prof.biomes)
    assert len(veg) == 0
    assert veg.crs.to_epsg() == 4326               # empty result still WGS84
    assert "cwhr" in veg.columns and "forest_type" in veg.columns


def test_rock_fully_covers_drops_ground_mask(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8)            # all redwood -> pine_floor
    slope = np.full((100, 100), 45.0, "float32")   # everywhere steep -> all rock
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope}
    masks = E.build_surface_masks(bid, reg, area, prof.biomes, rock_slope_deg=38.0)
    assert "rock" in masks
    assert "pine_floor" not in masks               # fully ceded -> dropped, no all-zero PNG


def test_surface_layers_paint_order_and_empty_prefabs():
    masks = {"rock": 1, "grass": 1, "forest_floor": 1, "sand": 1}
    stack = E.build_surface_layers(masks)
    order = [lyr["surface"] for lyr in stack["layers"]]
    # ground first, hard surfaces (sand/rock) on top; base is order 0
    assert order == ["grass", "forest_floor", "sand", "rock"]
    assert stack["layers"][0]["order"] == 0
    assert all(lyr["material_prefab"] == "" for lyr in stack["layers"])
    assert all(lyr["mask"] == f"surface_{lyr['surface']}.png" for lyr in stack["layers"])


def test_export_enfusion_writes_surface_layers(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8); bid[50:, :] = 3    # pine_floor + grass
    dclass = np.full((100, 100), 2, np.uint8)
    reg = {"land": np.ones((100, 100), bool), "slope_deg": np.zeros((100, 100), "float32")}
    out = tmp_path / "handoff"
    E.export_enfusion(reg, bid, dclass, area, prof, str(out))
    assert (out / "surface_layers.json").exists()
    stack = json.loads((out / "surface_layers.json").read_text())
    assert [lyr["order"] for lyr in stack["layers"]] == list(range(len(stack["layers"])))


def test_export_enfusion_writes_all(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8); bid[50:, :] = 2
    dclass = np.full((100, 100), 2, np.uint8); dclass[bid == 0] = 0
    reg = {"land": np.ones((100, 100), bool), "slope_deg": np.zeros((100, 100), "float32")}
    out = tmp_path / "handoff"
    rep = E.export_enfusion(reg, bid, dclass, area, prof, str(out))
    assert (out / "biome_forests.geojson").exists()
    assert (out / "enfusion_mapping.json").exists()
    assert any(p.name.startswith("surface_") for p in out.iterdir())
    mapping = json.loads((out / "enfusion_mapping.json").read_text())
    assert "coniferous" in mapping["forest_types"]
    assert mapping["forest_types"]["coniferous"]["fg_prefab"] == ""   # user fills
    assert rep["vegetation_polygons"] >= 2


def test_export_enfusion_keeps_user_fg_prefab_and_writes_outlines(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8); bid[50:, :] = 2
    dclass = np.full((100, 100), 2, np.uint8)
    reg = {"land": np.ones((100, 100), bool), "slope_deg": np.zeros((100, 100), "float32")}
    out = tmp_path / "handoff"
    E.export_enfusion(reg, bid, dclass, area, prof, str(out))
    mp = out / "enfusion_mapping.json"
    mapping = json.loads(mp.read_text())
    mapping["forest_types"]["coniferous"]["fg_prefab"] = "{ABC}Prefabs/FG_Mine.et"
    mp.write_text(json.dumps(mapping))
    rep = E.export_enfusion(reg, bid, dclass, area, prof, str(out))   # re-run
    again = json.loads(mp.read_text())
    assert again["forest_types"]["coniferous"]["fg_prefab"] == "{ABC}Prefabs/FG_Mine.et"
    outlines = (out / E.VEG_OUTLINES).read_text()
    assert rep["vegetation_outlines"] >= 1
    assert "AREA coniferous" in outlines and "{ABC}Prefabs/FG_Mine.et" in outlines


def test_scrub_turns_to_rock_only_on_steeper_ground(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    scrub = next(b.code for b in prof.biomes if E.forest_type_for(b) == "scrub")
    bid = np.full((100, 100), scrub, np.uint8)
    slope = np.zeros((100, 100), "float32")
    slope[0, :] = 45.0                             # vegetated scrub slope
    slope[1, :] = 60.0                             # a real cliff
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope}
    masks = E.build_surface_masks(bid, reg, area, prof.biomes)
    assert masks["rock"][0, 0] == 0 and masks["rock"][1, 0] == 255


def test_dune_ground_behind_the_beach_where_green():
    bid = np.zeros((10, 10), np.uint8)               # no biome anywhere
    dc = np.tile(np.arange(10, dtype="float32") * 20.0, (10, 1))   # 0..180 m from the sea
    reg = {"land": np.ones((10, 10), bool), "dist_coast_m": dc,
           "elev": np.full((10, 10), 5.0, "float32")}
    m = E.dune_mask(bid, reg)
    assert not m[:, :2].any()                        # the beach band (<= 30 m) stays sand
    assert m[:, 2:].all()
    ndvi = np.full((10, 10), 0.0, "float32"); ndvi[:, 5:] = -0.2   # bare sand inland
    m = E.dune_mask(bid, reg, ndvi)
    assert m[:, 2:5].all() and not m[:, 5:].any()
    bid[:, 3] = 1                                    # a biome cell is never dune
    assert not E.dune_mask(bid, reg)[:, 3].any()


def test_built_up_land_is_never_dune():
    # Point Sur's ranch and light station are a CALVEG URB polygon with no biome:
    # painting it as dune grass gave a pale block around the buildings
    bid = np.zeros((10, 10), np.uint8)
    reg = {"land": np.ones((10, 10), bool), "dist_coast_m": np.full((10, 10), 100.0, "float32"),
           "elev": np.full((10, 10), 5.0, "float32"),
           "calveg_codes": [None, "AGS", "BAR", "URB"],
           "calveg_code": np.full((10, 10), 2, np.uint16),
           "osm_code": np.zeros((10, 10), np.uint8)}
    reg["calveg_code"][:, :3] = 3                    # URB
    reg["osm_code"][:, 8:] = 10                      # OSM urban
    m = E.dune_mask(bid, reg)
    assert not m[:, :3].any() and not m[:, 8:].any()
    assert m[:, 3:8].all()                           # barren sand behind the beach


def test_built_up_land_is_grass(tmp_path):
    # unpainted, a URB polygon shows the terrain's bare base layer
    prof = _prof(tmp_path)
    bid = np.zeros((100, 100), np.uint8)
    code = np.full((100, 100), 1, np.uint16); code[:, :40] = 2     # AGS | URB
    reg = {"land": np.ones((100, 100), bool), "slope_deg": np.zeros((100, 100), "float32"),
           "calveg_codes": [None, "AGS", "URB"], "calveg_code": code}
    masks = E.build_surface_masks(bid, reg, _area(), prof.biomes)
    assert (masks["grass"][:, :40] == 255).all()
    assert not masks["grass"][:, 40:].any()          # no biome, not built up: untouched


def test_road_beds_are_bare_ground_on_top(tmp_path):
    # terrain grass clutter grew through the road meshes: the road surface is
    # painted its own bare class, last, and taken out of every other class
    prof = _prof(tmp_path)
    bid = np.full((100, 100), 3, np.uint8)            # grass everywhere
    slope = np.zeros((100, 100), "float32"); slope[:, 50:] = 45.0   # rock east
    bed = np.zeros((100, 100), bool); bed[40:44, :] = True          # a road across
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope, "road_bed": bed}
    masks = E.build_surface_masks(bid, reg, _area(), prof.biomes)
    assert (masks["road_bed"][40:44, :] == 255).all()
    assert not masks["grass"][40:44, :].any() and not masks["rock"][40:44, :].any()
    order = [l["surface"] for l in E.build_surface_layers(masks)["layers"]]
    assert order[-1] == "road_bed"
