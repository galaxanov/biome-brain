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
    assert E.forest_type_for(by["redwood"]) == "redwood"      # tall spruce in the plugin
    assert E.forest_type_for(by["coastal_scrub"]) == "scrub"
    assert E.forest_type_for(by["annual_grassland"]) is None   # grass -> no veg spline
    assert E.surface_for(by["redwood"]) == "redwood_floor"     # dark duff and ferns
    assert E.surface_for(by["coastal_scrub"]) == "sage_scrub"
    assert E.surface_for(by["annual_grassland"]) == "dry_grass"   # golden, not a lawn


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
    assert row["leaf_type"] == "needleleaved" and row["forest_type"] == "redwood"


def test_surface_masks_encoding(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8)            # all redwood -> redwood_floor
    bid[0, 0] = 3                                   # one grass cell
    reg = {"land": np.ones((100, 100), bool),
           "slope_deg": np.zeros((100, 100), "float32")}
    masks = E.build_surface_masks(bid, reg, area, prof.biomes)
    assert "redwood_floor" in masks and "dry_grass" in masks
    assert masks["redwood_floor"].dtype == np.uint8
    assert set(np.unique(masks["redwood_floor"])) <= {0, 255}
    assert masks["dry_grass"][0, 0] == 255


def test_surface_rock_from_slope(tmp_path):
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8)
    slope = np.zeros((100, 100), "float32"); slope[0, :] = 45.0   # a steep row
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope}
    masks = E.build_surface_masks(bid, reg, area, prof.biomes, rock_slope_deg=38.0)
    assert "rock" in masks and masks["rock"][0, 0] == 255
    assert masks["redwood_floor"][0, 0] == 0       # steep cell ceded to rock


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
    bid = np.ones((100, 100), np.uint8)            # all redwood -> redwood_floor
    slope = np.full((100, 100), 45.0, "float32")   # everywhere steep -> all rock
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope}
    masks = E.build_surface_masks(bid, reg, area, prof.biomes, rock_slope_deg=38.0)
    assert "rock" in masks
    assert "redwood_floor" not in masks            # fully ceded -> dropped, no all-zero PNG


def test_surface_layers_paint_order_and_empty_prefabs():
    masks = {"rock": 1, "grass": 1, "forest_floor": 1, "sand": 1}
    stack = E.build_surface_layers(masks)
    order = [lyr["surface"] for lyr in stack["layers"]]
    # ground first, hard surfaces (sand/rock) on top; base is order 0
    assert order == ["grass", "forest_floor", "sand", "rock"]
    assert stack["layers"][0]["order"] == 0
    assert all(lyr["material_prefab"] == "" for lyr in stack["layers"])
    assert all(lyr["mask"] == f"surface_{lyr['surface']}.png" for lyr in stack["layers"])


def test_profile_surface_materials_fill_their_layers_only():
    red = "{1247DCAE62103FB8}Terrains/BiomeBrain/BB_RedSoil_01.emat"
    stack = E.build_surface_layers({"grass": 1, "road_bed": 1}, {"road_bed": red, "sand": "x"})
    got = {lyr["surface"]: lyr["material_prefab"] for lyr in stack["layers"]}
    assert got == {"grass": "", "road_bed": red}      # no layer for an absent surface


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
    assert "redwood" in mapping["forest_types"]
    assert mapping["forest_types"]["redwood"]["fg_prefab"] == ""   # user fills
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
    mapping["forest_types"]["redwood"]["fg_prefab"] = "{ABC}Prefabs/FG_Mine.et"
    mp.write_text(json.dumps(mapping))
    rep = E.export_enfusion(reg, bid, dclass, area, prof, str(out))   # re-run
    again = json.loads(mp.read_text())
    assert again["forest_types"]["redwood"]["fg_prefab"] == "{ABC}Prefabs/FG_Mine.et"
    outlines = (out / E.VEG_OUTLINES).read_text()
    assert rep["vegetation_outlines"] >= 1
    assert "AREA redwood" in outlines and "{ABC}Prefabs/FG_Mine.et" in outlines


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
    # unpainted, a URB polygon shows the terrain's bare base layer. On a map of
    # golden dry grass it is that grass (the stock lawn clashed around Point
    # Sur's ranch and barn); a map with no dry grass keeps the lawn
    prof = _prof(tmp_path)
    bid = np.zeros((100, 100), np.uint8)
    code = np.full((100, 100), 1, np.uint16); code[:, :40] = 2     # AGS | URB
    reg = {"land": np.ones((100, 100), bool), "slope_deg": np.zeros((100, 100), "float32"),
           "calveg_codes": [None, "AGS", "URB"], "calveg_code": code}
    masks = E.build_surface_masks(bid, reg, _area(), prof.biomes)
    assert (masks["dry_grass"][:, :40] == 255).all() and "grass" not in masks
    assert not masks["dry_grass"][:, 40:].any()      # no biome, not built up: untouched
    green = [b for b in prof.biomes if b.key != "annual_grassland"]
    masks = E.build_surface_masks(bid, reg, _area(), green)
    assert (masks["grass"][:, :40] == 255).all() and "dry_grass" not in masks


def test_road_beds_are_bare_ground_on_top(tmp_path):
    # terrain grass clutter grew through the road meshes: the road surface is
    # painted its own bare class, last, and taken out of every other class
    prof = _prof(tmp_path)
    bid = np.full((100, 100), 3, np.uint8)            # grass everywhere
    slope = np.zeros((100, 100), "float32"); slope[:, 50:] = 60.0   # rock east
    bed = np.zeros((100, 100), bool); bed[40:44, :] = True          # a road across
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope, "road_bed": bed}
    masks = E.build_surface_masks(bid, reg, _area(), prof.biomes)
    assert (masks["road_bed"][40:44, :] == 255).all()
    assert not masks["dry_grass"][40:44, :].any() and not masks["rock"][40:44, :].any()
    order = [l["surface"] for l in E.build_surface_layers(masks)["layers"]]
    assert order[-1] == "road_bed"


def test_forest_density_is_scaled_to_the_tree_budget():
    # Big Sur village: 261 ha of forest at full density crashed Workbench
    from biome_brain.enfusion import forest_density_scale, expected_forest_trees
    areas = [("coniferous", 3, 1_500_000.0), ("deciduous", 1, 1_000_000.0),
             ("scrub", 3, 900_000.0)]
    s = forest_density_scale(areas, budget=60_000)
    assert s[2] == 1.0                                  # scrub is not trees
    # sparse ground stays sparser: half the trees per hectare, at each type's yield
    assert abs(s[1] * 450 / (s[0] * 700) - 0.5) < 0.02
    assert 59_000 < expected_forest_trees(areas, s) < 61_000
    # a budget below what the generators plant at any scale: the floor holds
    tiny = forest_density_scale(areas, budget=1_000)
    assert tiny[:2] == [0.02, 0.02]
    # a small forest is under budget: only the density-class share applies
    assert forest_density_scale([("coniferous", 3, 100_000.0),
                                 ("coniferous", 1, 100_000.0)]) == [0.714, 0.357]     # 500 and 250 per ha


def test_redwoods_keep_their_density_under_the_budget():
    # redwood stands are closed canopy: the oak and pine around them are
    # thinned more so the redwoods stay dense, and the total still meets it
    from biome_brain.enfusion import forest_density_scale, expected_forest_trees
    areas = [("redwood", 3, 240_000.0), ("deciduous", 2, 990_000.0),
             ("mixed", 2, 1_300_000.0), ("riparian", 3, 40_000.0)]
    s = forest_density_scale(areas, budget=60_000)
    assert s[0] == 1.0 and s[1] * 450 == pytest.approx(s[2] * 420, rel=0.01)
    assert s[2] < s[3] < s[0]
    assert 59_000 < expected_forest_trees(areas, s) < 61_000


def test_vegetation_outlines_carry_the_density_scale(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain.enfusion import write_vegetation_outlines
    veg = gpd.GeoDataFrame(
        {"forest_type": ["coniferous", "scrub"], "density_class": [3, 2],
         "biome": ["redwood", "coastal_scrub"]},
        geometry=[box(600000, 4019000, 601000, 4020000), box(601000, 4019000, 601500, 4019500)],
        crs="EPSG:32610")
    out = tmp_path / "v.txt"
    n = write_vegetation_outlines(veg, "EPSG:32610", (600000, 4018000, 602000, 4020000),
                                  str(out), tree_budget=40_000)
    assert n == 2
    lines = [l for l in out.read_text().splitlines() if l.startswith("AREA ")]
    # the pine generator plants 700 per ha at scale 1: 40,000 on 100 ha is 0.571
    assert lines[0] == "AREA coniferous 3 redwood - 0.571"
    assert lines[1] == "AREA scrub 2 coastal_scrub - 1"


def test_forest_areas_merge_by_type_and_keep_their_clearings(tmp_path):
    # Workbench's memory grows per generator: hundreds of small areas of one
    # forest type (split by biome and density class) become a few big ones,
    # cut so that no generator fills a clearing
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain.enfusion import write_vegetation_outlines
    L, B = 600000, 4018000
    tiles, dcs, biomes = [], [], []
    for i in range(10):                       # a 300 x 100 m band of 30 m tiles
        for j in range(3):
            x, y = L + 100 + i * 30, B + 100 + j * 33.4
            tiles.append(box(x, y, x + 30, y + 33.4))
            dcs.append(3 if i < 5 else 1)
            biomes.append("redwood" if i < 7 else "montane_hardwood")
    gdf = gpd.GeoDataFrame({"forest_type": "coniferous", "density_class": dcs,
                            "biome": biomes}, geometry=tiles, crs="EPSG:32610")
    clearing = box(L + 230, B + 130, L + 260, B + 170)       # 1200 m2 meadow
    gdf["geometry"] = gdf.geometry.difference(clearing)
    tiny = gpd.GeoDataFrame({"forest_type": ["coniferous"], "density_class": [3],
                             "biome": ["redwood"]},
                            geometry=[box(L + 900, B + 900, L + 920, B + 920)],
                            crs="EPSG:32610")                  # 400 m2: dropped
    out = tmp_path / "v.txt"
    n = write_vegetation_outlines(gpd.pd.concat([gdf, tiny]), "EPSG:32610",
                                  (L, B, L + 2000, B + 2000), str(out), tree_budget=0)
    assert 2 <= n <= 4                         # 30 tiles + 1 patch -> a few pieces
    text = out.read_text()
    assert text.count("AREA coniferous") == n and "redwood" in text
    from shapely.geometry import Polygon
    pieces, pts = [], None
    for line in text.splitlines():
        t = line.split()
        if t and t[0] == "AREA":
            pts = []
        elif t and t[0] == "END":
            pieces.append(Polygon(pts))
        elif t and not t[0].startswith("#"):
            pts.append((float(t[0]) + L, float(t[1]) + B))
    assert abs(sum(p.area for p in pieces) - (300 * 100.2 - 1200)) < 300
    assert all(p.intersection(clearing).area < 50 for p in pieces)   # meadow stays open


def _outlines(path, left, bottom):
    """(forest type, polygon in map metres) of each block of an outlines file."""
    from shapely.geometry import Polygon
    out = []
    for block in path.read_text().split("\nAREA ")[1:]:
        lines = block.splitlines()
        ring = [(float(a) + left, float(b) + bottom)
                for a, b in (ln.split() for ln in lines[1:] if ln != "END")]
        out.append((lines[0].split()[0], Polygon(ring)))
    return out


def test_small_tree_patches_fold_into_the_forest_around_them(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain.enfusion import write_vegetation_outlines
    x, y = 600000, 4019000
    patches = [box(x, y, x + 400, y + 400),                 # 16 ha of mixed
               box(x + 400, y + 100, x + 480, y + 200),     # 0.8 ha sliver touching it
               box(x + 1000, y, x + 1080, y + 100),         # 0.8 ha on its own
               box(x, y + 400, x + 300, y + 700),           # scrub touching the mixed
               box(x + 300, y + 700, x + 380, y + 780)]     # 0.64 ha oak touching only scrub
    veg = gpd.GeoDataFrame(
        {"forest_type": ["mixed", "coniferous", "coniferous", "scrub", "deciduous"],
         "density_class": [3, 3, 3, 2, 2],
         "biome": ["montane", "redwood", "redwood", "coastal_scrub", "oak"]},
        geometry=patches, crs="EPSG:32610")
    out = tmp_path / "v.txt"
    write_vegetation_outlines(veg, "EPSG:32610", (x, y, x + 2000, y + 2000), str(out))
    areas = _outlines(out, x, y)

    def type_at(patch):
        return [ft for ft, p in areas if p.contains(patch.centroid)]

    assert [type_at(p) for p in patches] == [["mixed"], ["mixed"], ["coniferous"],
                                             ["scrub"], ["deciduous"]]


def test_one_cell_gaps_close_and_small_clearings_fill(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain.enfusion import write_vegetation_outlines
    x, y = 600000, 4019000
    stand = box(x, y, x + 100, y + 100).difference(box(x + 40, y + 40, x + 60, y + 60))  # 400 m2
    veg = gpd.GeoDataFrame(
        {"forest_type": ["mixed"] * 3, "density_class": [3] * 3, "biome": ["montane"] * 3},
        geometry=[stand, box(x + 102, y, x + 200, y + 100),     # 2 m east: one area
                  box(x + 206, y, x + 300, y + 100)],           # 6 m further: its own
        crs="EPSG:32610")
    out = tmp_path / "v.txt"
    assert write_vegetation_outlines(veg, "EPSG:32610", (x, y, x + 400, y + 400), str(out)) == 2
    sizes = sorted(p.area for _, p in _outlines(out, x, y))
    assert sizes == pytest.approx([9400, 20000], abs=50)

def test_river_water_is_cut_out_of_the_forest_outlines(tmp_path):
    import geopandas as gpd
    from shapely.geometry import Point, box
    from biome_brain.enfusion import write_vegetation_outlines
    from biome_brain.roadlayer import river_channels
    layer = tmp_path / "rivers.layer"
    layer.write_text("SplineShapeEntity River_1 { // river | Big Sur River | width: 18\n"
                     " coords 0 50 200\n Points {\n"
                     "  ShapePoint sp_0 {\n   Position 0 0 0\n  }\n"
                     "  ShapePoint sp_1 {\n   Position 400 0 0\n  }\n }\n}\n")
    water = river_channels(str(layer))
    assert water.contains(Point(100, 200)) and water.contains(Point(100, 209.5))
    assert not water.contains(Point(100, 211))
    x, y = 600000, 4019000
    veg = gpd.GeoDataFrame({"forest_type": ["coniferous"], "density_class": [3], "biome": ["redwood"]},
                           geometry=[box(x, y, x + 400, y + 400)], crs="EPSG:32610")
    out = tmp_path / "veg.txt"
    n = write_vegetation_outlines(veg, "EPSG:32610", (x, y, x + 400, y + 400), str(out), clear=water)
    assert n == 2                                         # north and south banks
    for line in out.read_text().splitlines():
        if line[:1].isdigit():
            _, pz = (float(v) for v in line.split())
            assert not (190.5 < pz < 209.5)               # no outline in the water


def _chm(path, bounds, cover_of):
    """A canopy-height GeoTIFF (lidar format) where cover_of(x, y) says which
    cells carry crowns."""
    import rasterio
    from rasterio.transform import from_origin
    left, bottom, right, top = bounds
    cols, rows = int(right - left), int(top - bottom)
    y, x = np.mgrid[0:rows, 0:cols]
    a = np.where(cover_of(left + x + 0.5, top - y - 0.5), 30, 0).astype("uint8")   # 15 m crowns
    with rasterio.open(path, "w", driver="GTiff", width=cols, height=rows, count=1,
                       dtype="uint8", crs="EPSG:32610", nodata=255,
                       transform=from_origin(left, top, 1, 1)) as ds:
        ds.write(a, 1)


def test_lidar_canopy_sets_each_forest_density_and_the_km2_cap_thins_all(tmp_path, monkeypatch):
    # real tree density: each area's scale is its lidar canopy cover, not its
    # share of a per-map budget; the per-km2 ceiling thins every area alike
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain import enfusion
    from biome_brain.enfusion import write_vegetation_outlines
    bounds = (600000, 4018000, 602000, 4020000)
    chm = tmp_path / "chm.tif"
    # west half: crowns on every other 10 m column (50%); east half: 90% cover
    _chm(str(chm), bounds, lambda x, y: np.where(x < 601000, ((x - 600000) // 10) % 2 == 0,
                                                  (x % 10) < 9))
    veg = gpd.GeoDataFrame(
        {"forest_type": ["coniferous", "deciduous"], "density_class": [3, 1],
         "biome": ["ponderosa_pine", "coastal_oak_woodland"]},
        geometry=[box(600000, 4018000, 601000, 4019000), box(601000, 4018000, 602000, 4019000)],
        crs="EPSG:32610")
    out = tmp_path / "v.txt"
    monkeypatch.setattr(enfusion, "FOREST_TREES_PER_KM2_MAX", 1e9)       # no ceiling
    write_vegetation_outlines(veg, "EPSG:32610", bounds, str(out), canopy=str(chm))
    scales = {l.split()[1]: float(l.split()[-1]) for l in out.read_text().splitlines()
              if l.startswith("AREA ")}
    assert scales["coniferous"] * 700 == pytest.approx(0.5 * 500, abs=12)
    # deciduous: as many 55 m2 crowns as hide 90% of the ground, standing at random
    broad = -np.log(0.1) / 55 * 10_000
    assert scales["deciduous"] * 450 == pytest.approx(broad, abs=12)
    # a ceiling of 14,000 trees per km2 over the 4 km2 map: the full
    # (250 + 419) * 100 ha = 66,900 trees > 56,000 -> both thinned by 0.84
    thin = 56_000 / ((250 + broad) * 100)
    monkeypatch.setattr(enfusion, "FOREST_TREES_PER_KM2_MAX", 14_000.0)
    write_vegetation_outlines(veg, "EPSG:32610", bounds, str(out), canopy=str(chm))
    capped = {l.split()[1]: float(l.split()[-1]) for l in out.read_text().splitlines()
              if l.startswith("AREA ")}
    assert capped["coniferous"] / scales["coniferous"] == pytest.approx(thin, abs=0.02)
    assert capped["deciduous"] / scales["deciduous"] == pytest.approx(thin, abs=0.02)


def test_huge_polygons_are_split_for_the_rasterizer_without_losing_ground():
    import shapely
    from shapely.geometry import Point
    from biome_brain.forestmerge import _split
    big = Point(0, 0).buffer(500, quad_segs=2000).difference(Point(50, 0).buffer(100, quad_segs=500))
    parts = list(_split(big, limit=200))
    assert len(parts) > 10 and max(shapely.get_num_coordinates(p) for p in parts) <= 200
    assert sum(p.area for p in parts) == pytest.approx(big.area)


def test_a_short_road_inside_the_forest_is_not_filled_in(tmp_path):
    # its 300 m2 is under the clearing size, but trees must not grow on it
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain.enfusion import write_vegetation_outlines
    x, y = 600000, 4019000
    veg = gpd.GeoDataFrame({"forest_type": ["mixed"], "density_class": [3], "biome": ["montane"]},
                           geometry=[box(x, y, x + 200, y + 200)], crs="EPSG:32610")
    out = tmp_path / "v.txt"
    write_vegetation_outlines(veg, "EPSG:32610", (x, y, x + 200, y + 200), str(out),
                              roads=box(70, 100, 130, 105))
    pieces = [p for _, p in _outlines(out, x, y)]
    assert sum(p.intersection(box(x + 71, y + 101, x + 129, y + 104)).area for p in pieces) < 1
    assert sum(p.area for p in pieces) == pytest.approx(200 * 200 - 300, abs=20)


def test_a_short_stretch_of_water_inside_the_forest_is_not_filled_in(tmp_path):
    # its 300 m2 is under the clearing size, but trees must not grow in it
    import geopandas as gpd
    from shapely.geometry import box
    from biome_brain.enfusion import write_vegetation_outlines
    x, y = 600000, 4019000
    veg = gpd.GeoDataFrame({"forest_type": ["mixed"], "density_class": [3], "biome": ["montane"]},
                           geometry=[box(x, y, x + 200, y + 200)], crs="EPSG:32610")
    out = tmp_path / "v.txt"
    write_vegetation_outlines(veg, "EPSG:32610", (x, y, x + 200, y + 200), str(out),
                              clear=box(70, 100, 130, 105))
    pieces = [p for _, p in _outlines(out, x, y)]
    assert sum(p.intersection(box(x + 71, y + 101, x + 129, y + 104)).area for p in pieces) < 1
    assert sum(p.area for p in pieces) == pytest.approx(200 * 200 - 300, abs=60)


def test_a_build_removes_the_layers_of_the_build_before_it(tmp_path):
    # a build without roads or features must not cut its forests along the old ones
    from biome_brain.roadlayer import RIVER_WATER_FILE
    for name in ("roads.layer", "rivers.layer", RIVER_WATER_FILE, "heightmap.asc"):
        (tmp_path / name).write_text("old")
    E.remove_old_layers(str(tmp_path))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["heightmap.asc"]
    E.remove_old_layers(str(tmp_path))            # nothing left to remove: no error


def test_forest_inputs_are_recorded_even_when_the_outlines_come_later(tmp_path):
    # a build that writes the outlines after its rivers and roads may stop in
    # between; a later rewrite must then find this build's inputs, not older ones
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8)
    reg = {"land": np.ones((100, 100), bool), "slope_deg": np.zeros((100, 100), "float32")}
    out = tmp_path / "handoff"
    out.mkdir()
    (out / E.FOREST_INPUTS).write_text(json.dumps({"canopy": "old.tif", "land_km2": 99.0}))
    E.export_enfusion(reg, bid, np.full((100, 100), 2, np.uint8), area, prof, str(out),
                      outlines=False)
    assert E._forest_inputs(str(out)) == (None, pytest.approx(0.01))
    assert not (out / E.VEG_OUTLINES).exists()


def test_outline_rings_snapped_before_writing_never_pinch():
    # Two notches 0.006 m apart: valid as computed, but written at 2 decimals
    # they touch, and the plugin gets a pinched (invalid) ring. Snapping to
    # 0.01 m in local metres splits it into its valid halves instead.
    from shapely.geometry import LinearRing, Polygon
    left, bottom = 600000.0, 4000000.0
    ring = LinearRing([(left + x, bottom + y) for x, y in
                       [(0, 0), (5, 4.997), (10, 0), (10, 10), (5, 5.003), (0, 10)]])
    assert Polygon(ring).is_valid
    rounded = Polygon([(round(x - left, 2), round(y - bottom, 2)) for x, y in ring.coords])
    assert not rounded.is_valid                       # what used to be written
    parts = E._snapped_rings(ring, left, bottom)
    assert len(parts) == 2
    for p in parts:
        pts = [(round(x, 2), round(y, 2)) for x, y in p.exterior.coords]
        assert Polygon(pts).is_valid and max(x for x, _ in pts) <= 10.0
    # a sliver thinner than the grid collapses and is dropped
    sliver = LinearRing([(left, bottom), (left + 10, bottom), (left + 10, bottom + 0.001)])
    assert E._snapped_rings(sliver, left, bottom) == []


def test_rock_paint_only_where_steep_and_bare(tmp_path):
    # Big Sur's steep slopes are mostly plants: steep ground is painted rock
    # only where NAIP NDVI shows no greenery; with no NDVI the slope decides
    prof = _prof(tmp_path)
    area = _area()
    bid = np.ones((100, 100), np.uint8)
    slope = np.zeros((100, 100), "float32"); slope[:3, :] = 45.0   # three steep rows
    reg = {"land": np.ones((100, 100), bool), "slope_deg": slope}
    ndvi = np.full((100, 100), 0.5, "float32")
    ndvi[0, :] = 0.05                     # bare cliff
    ndvi[1, :] = 0.6                      # sage on a cliff
    ndvi[2, :] = np.nan                   # no imagery here
    ndvi[50, :] = 0.05                    # bare but flat
    masks = E.build_surface_masks(bid, reg, area, prof.biomes, rock_slope_deg=38.0,
                                  ndvi=ndvi)
    assert masks["rock"][0].all() and masks["redwood_floor"][0].max() == 0
    assert masks["rock"][1].max() == 0 and masks["redwood_floor"][1].all()
    assert masks["rock"][2].all()                 # missing NDVI: slope-only rule
    assert masks["rock"][50].max() == 0           # flat ground is never rock
    assert E.ROCK_NDVI_MAX == pytest.approx(0.2)


def test_export_enfusion_leaves_the_tree_step_its_inputs(tmp_path):
    # what the forest and tree step reads later, from the bundle alone: the
    # scattered-tree number, the NDVI (bare ground) and the building footprints
    from PIL import Image
    prof = _prof(tmp_path)
    prof.output["scattered_trees"] = 700
    area = _area()
    bid = np.ones((100, 100), np.uint8); bid[50:, :] = 2
    dclass = np.full((100, 100), 2, np.uint8)
    built = np.zeros((100, 100), bool); built[10:14, 20:26] = True
    reg = {"land": np.ones((100, 100), bool), "slope_deg": np.zeros((100, 100), "float32"),
           "buildings": built}
    ndvi = np.full((100, 100), 0.5, "float32"); ndvi[0, 0] = np.nan; ndvi[5, 5] = -1.0
    out = tmp_path / "handoff"
    E.export_enfusion(reg, bid, dclass, area, prof, str(out), ndvi=ndvi, outlines=False)
    assert not (out / E.VEG_OUTLINES).exists()            # the step writes those, later
    assert E._scattered_setting(str(out)) == 700
    assert E._forest_inputs(str(out)) == (None, pytest.approx(0.01))
    got = np.asarray(Image.open(out / E.NDVI_PNG))
    assert got.shape == (100, 100) and got[0, 0] == 0 and got[5, 5] == 1   # unknown, lowest
    assert got[50, 50] == 1 + round(1.5 * 127)
    mask = np.asarray(Image.open(out / E.BUILDINGS_PNG))
    assert ((mask > 0) == built).all()
    # a rebuild without imagery or buildings does not keep the last build's
    del reg["buildings"]
    del prof.output["scattered_trees"]
    E.export_enfusion(reg, bid, dclass, area, prof, str(out), outlines=False)
    assert not (out / E.NDVI_PNG).exists() and not (out / E.BUILDINGS_PNG).exists()
    assert E._scattered_setting(str(out)) is None
