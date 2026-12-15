"""Carmel integration: the town's houses, garden lines, trees and shrubs keep
out of each other (objects.write_town_keepout, streetscape._keep_out_of,
towngreen.keepout_distances, towngreen.hedge_ground), and a map with no town
pick and no streetscape writes no keep-out file."""
import json
import os
from types import SimpleNamespace

import numpy as np
import geopandas as gpd
from PIL import Image
from shapely.geometry import LineString, box

from biome_brain import objects, streetscape, towngreen


def _area(n=8, cell=2.0, left=1000.0, bottom=2000.0):
    return SimpleNamespace(shape=(n, n), cell_m=cell,
                           bounds=(left, bottom, left + n * cell, bottom + n * cell))


def test_no_town_and_no_streetscape_writes_no_keepout(tmp_path):
    p = tmp_path / objects.TOWN_KEEPOUT_FILE
    p.write_text("{}")
    rows = [{"poly": box(0, 0, 10, 10), "x": 5.0, "z": 5.0}]   # an ordinary pick: no "rect"
    assert objects.write_town_keepout(rows, [], _area(), str(p)) is None
    assert not p.exists()
    assert objects.read_town_keepout(str(tmp_path))["models"] == []


def test_keepout_round_trip_in_local_metres(tmp_path):
    a = _area()
    rect = box(1002.0, 2002.0, 1006.0, 2004.0)
    garden = [{"garden": "stone_wall", "x": 1.0, "z": 1.0, "seg": (1.0, 1.0, 5.0, 1.0)},
              {"garden": "hedge", "x": 3.0, "z": 7.0}]
    p = objects.write_town_keepout([{"rect": rect}], garden, a,
                                   str(tmp_path / objects.TOWN_KEEPOUT_FILE))
    assert p
    k = objects.read_town_keepout(str(tmp_path))
    assert k["models"][0].bounds == (2.0, 2.0, 6.0, 4.0)
    assert k["lines"][0].length == 4.0
    assert k["hedges"].tolist() == [[3.0, 7.0]]
    wall, hedge = towngreen.keepout_distances(k, [3.0, 3.0], [1.5, 7.5])
    assert abs(wall[0] - 0.5) < 1e-9 and abs(hedge[1] - 0.5) < 1e-9


def test_garden_lines_cut_around_a_placed_model():
    g = gpd.GeoDataFrame({"kind": ["stone_wall", "hedge"]},
                         geometry=[LineString([(0, 0), (20, 0)]), LineString([(0, 5), (20, 5)])])
    model = box(8, -1, 12, 1)                       # reaches over the wall, not the hedge
    notes = {}
    out = streetscape._keep_out_of(g, [model], notes)
    walls = out[out["kind"] == "stone_wall"]
    assert len(walls) == 2
    assert all(not geom.intersects(model.buffer(streetscape.MODEL_CLEAR_M - 1e-6))
               for geom in walls.geometry)
    assert abs(notes["cut_by_models_m"] - (4 + 2 * streetscape.MODEL_CLEAR_M)) < 1e-6
    assert out[out["kind"] == "hedge"].geometry.iloc[0].length == 20


def _png(path, arr):
    Image.fromarray(np.asarray(arr, "uint8"), mode="L").save(path)


def test_hedge_ground_turns_bare_soil_to_lawn(tmp_path):
    a = _area()
    hoff = str(tmp_path)
    dirt = np.full(a.shape, 255)
    gravel = np.zeros(a.shape)
    gravel[:, 6:] = 255
    dirt[:, 6:] = 0
    grass = np.zeros(a.shape)
    grass[0, 0] = 255
    _png(os.path.join(hoff, "surface_dirt.png"), dirt)
    _png(os.path.join(hoff, "surface_gravel.png"), gravel)
    _png(os.path.join(hoff, "surface_grass.png"), grass)
    town = np.ones(a.shape, bool)
    town[:, 3] = False
    # local (x, z): (1, 1) -> row 7 col 0 (dirt); (13, 15) -> row 0 col 6 (gravel);
    # (7, 9) -> col 3, outside the town; (9, 9) under a model
    hedges = np.array([[1.0, 1.0], [13.0, 15.0], [7.0, 9.0], [9.0, 9.0]])
    n = towngreen.hedge_ground(hoff, a, hedges, town, [box(8, 8, 10, 10)])
    assert n == 2
    g = np.asarray(Image.open(os.path.join(hoff, "surface_grass.png")))
    d = np.asarray(Image.open(os.path.join(hoff, "surface_dirt.png")))
    gr = np.asarray(Image.open(os.path.join(hoff, "surface_gravel.png")))
    assert g[7, 0] == 255 and d[7, 0] == 0
    assert g[0, 6] == 255 and gr[0, 6] == 0
    assert d[3, 3] == 255 and g[3, 3] == 0          # outside the town: untouched
    assert d[3, 4] == 255 and g[3, 4] == 0          # under the model: untouched
    # a second run (`trees <bundle>` again) reports the same cells
    assert towngreen.hedge_ground(hoff, a, hedges, town, [box(8, 8, 10, 10)]) == 2


def test_hedge_ground_needs_a_lawn_layer(tmp_path):
    a = _area()
    _png(os.path.join(str(tmp_path), "surface_dirt.png"), np.full(a.shape, 255))
    assert towngreen.hedge_ground(str(tmp_path), a, np.array([[1.0, 1.0]]),
                                  np.ones(a.shape, bool)) == 0


def test_only_carmel_has_the_town_keys():
    import glob
    import yaml
    for p in glob.glob(os.path.join(os.path.dirname(__file__), "..", "profiles", "*.yaml")):
        d = yaml.safe_load(open(p, encoding="utf-8")) or {}
        out = d.get("output") or {}
        obj = out.get("objects") if isinstance(out.get("objects"), dict) else {}
        town = bool(out.get("town_green") or obj.get("town") or obj.get("streetscape"))
        assert town == (os.path.basename(p) == "carmel.yaml"), p
