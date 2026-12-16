"""Nothing loose hangs in the air or stands in the open sand: boulders are
seated on the slope under them (seating.py), tree areas keep off the beach
(enfusion.open_sand)."""
import json
import os

import numpy as np
import pytest

pytest.importorskip("rasterio")
pytest.importorskip("shapely")

from biome_brain import enfusion, seating                           # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def _slope(deg):
    return lambda x, z: np.tan(np.radians(deg)) * np.asarray(x, float)


def test_a_rock_goes_down_to_the_low_side_of_its_ground():
    sink, fits = seating.seat(_slope(0), [5.0], [5.0], [2.0], [1.8])
    assert sink[0] == seating.MIN_SINK_M and fits[0]
    sink, fits = seating.seat(_slope(30), [5.0], [5.0], [1.0], [1.0])
    assert sink[0] == pytest.approx(0.75 * np.tan(np.radians(30)), abs=0.02) and fits[0]
    # a cliff: the rock would be buried to its top, so there is none
    assert not seating.seat(_slope(60), [5.0], [5.0], [1.0], [1.0])[1][0]


def test_the_seated_boulders_keep_their_sink_in_the_csv(tmp_path):
    import types
    from biome_brain.handplaced import _read_csv
    area = types.SimpleNamespace(rows=50, cols=50, cell_m=2.0, shape=(50, 50),
                                 bounds=(0.0, 0.0, 100.0, 100.0))
    (tmp_path / "objects").mkdir()
    (tmp_path / "objects" / "rocks.csv").write_text(
        '"PLACEHOLDER_ROCK_A" 20 0 50 10 0 0 0.5\n'
        '"{X}Prefabs/a_stair.et" 30 12 50 10 0 0 1\n'
        '"PLACEHOLDER_ROCK_C" 80 0 50 10 0 0 0.8\n')
    x = np.arange(50) * 2.0 + 1
    z = np.where(x < 40, 10.0 + 0.4 * x, np.where(x > 60, 10.0 + 2.5 * x, 10.0))
    with open(tmp_path / "heightmap.asc", "w") as f:
        f.write("ncols 50\nnrows 50\nxllcorner 0\nyllcorner 0\ncellsize 2\nNODATA_value -9999\n")
        for _ in range(50):
            f.write(" ".join(f"{v:.2f}" for v in z) + "\n")
    assert seating.seat_rocks(str(tmp_path), area) == {"rocks": 1, "too_steep": 1}
    rows = _read_csv(tmp_path / "objects" / "rocks.csv")
    assert [r["prefab"] for r in rows] == ["PLACEHOLDER_ROCK_A", "{X}Prefabs/a_stair.et"]
    assert rows[0]["dy"] == pytest.approx(-0.3, abs=0.02) and rows[1]["dy"] == 0
    assert rows[0]["y"] == pytest.approx(18.4 + rows[0]["dy"], abs=0.02)     # the terrain vertex at x = 20


def test_no_tree_area_on_the_open_beach_sand(tmp_path):
    from PIL import Image
    hoff = tmp_path / "handoff"
    hoff.mkdir()
    m = np.zeros((100, 100), "uint8")
    m[40:60, 0:40] = 255
    m[5, 5] = 255                                  # a crumb in the hills
    Image.fromarray(m).save(hoff / "surface_sand.png")
    Image.fromarray(255 - m).save(hoff / "surface_grass.png")
    (hoff / "surface_layers.json").write_text(json.dumps({"layers": [
        {"order": 0, "surface": "grass", "mask": "surface_grass.png"},
        {"order": 1, "surface": "sand", "mask": "surface_sand.png"}]}))
    got = enfusion.open_sand(str(tmp_path), (0, 0, 200, 200))
    import shapely
    assert got.contains(shapely.Point(40, 100))
    assert got.contains(shapely.Point(80 + enfusion.SAND_CLEAR_M - 0.5, 100))
    assert not got.contains(shapely.Point(80 + enfusion.SAND_CLEAR_M + 0.5, 100))
    assert not got.contains(shapely.Point(11, 189))
    assert enfusion.open_sand(str(tmp_path / "none"), (0, 0, 200, 200)) is None


def test_the_steep_grounds_stones_lie_flat_on_it():
    """The stock debris tilts up to 10 degrees off the slope: one rim of a 1.4 m
    patch of stones stood clear of a canyon side."""
    d = os.path.join(HERE, "..", "enfusion", "addon", "Configs", "Clutter", "BiomeBrain")
    for n in ("BB_c_rock_debris_01", "BB_c_stones_flat_01", "BB_c_stones_sharp_01"):
        t = open(os.path.join(d, n + ".conf"), encoding="utf-8").read()
        assert " ZenithAngle 0\n" in t.replace("\r", "") and " UseTerrainNormal 1" in t
