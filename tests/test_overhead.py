"""Overhead power lines found in the lidar canopy (overhead.py)."""
import math
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from shapely.geometry import LineString, Point

from biome_brain import overhead

CRS = "EPSG:26910"
E0, N0, SIZE = 600000.0, 4020000.0, 800


def _area():
    return SimpleNamespace(bounds=(E0, N0, E0 + SIZE, N0 + SIZE), crs=CRS)


def _raster(tmp_path, cells, trees=(), crs=CRS):
    """A canopy raster with single wire cells and round trees of 6 m radius."""
    a = np.zeros((SIZE, SIZE), "uint8")
    r, c = np.mgrid[0:SIZE, 0:SIZE]
    for x, y in trees:
        d = np.hypot(c - x, SIZE - 1 - r - y)
        a = np.maximum(a, np.where(d < 6, 24 - 2 * d, 0).astype("uint8"))
    for x, y, h in cells:
        a[SIZE - 1 - int(y), int(x)] = int(2 * h)
    path = str(tmp_path / "chm.tif")
    with rasterio.open(path, "w", driver="GTiff", width=SIZE, height=SIZE, count=1,
                       dtype="uint8", nodata=255, crs=crs,
                       transform=rasterio.transform.from_origin(E0, N0 + SIZE, 1, 1)) as ds:
        ds.write(a, 1)
    return path


def _wire(p, q, step=13.0, h=10.0, seed=1):
    rng = np.random.default_rng(seed)
    n = int(math.dist(p, q) / step)
    return [(p[0] + (q[0] - p[0]) * k / n + rng.uniform(-.8, .8),
             p[1] + (q[1] - p[1]) * k / n + rng.uniform(-.8, .8), h + rng.uniform(-1, 1))
            for k in range(n + 1)]


def _profile(path, **objects):
    return SimpleNamespace(sources={"canopy": {"path": path}}, output={"objects": objects})


def _src(lines=(), kinds=(), poles=()):
    return {"powerline": gpd.GeoDataFrame({"kind": list(kinds)}, geometry=list(lines), crs=CRS),
            "powertower": gpd.GeoDataFrame({"kind": ["pole"] * len(poles)},
                                           geometry=list(poles), crs=CRS)}


def test_a_wire_is_found_and_scattered_posts_and_trees_are_not(tmp_path):
    rng = np.random.default_rng(3)
    posts = [(x, y, 10) for x, y in rng.uniform(20, 780, (60, 2))]
    trees = rng.uniform(20, 780, (60, 2))
    assert overhead.lidar_power_lines(_raster(tmp_path, posts, trees), _area()) == []
    got = overhead.lidar_power_lines(
        _raster(tmp_path, _wire((100, 100), (500, 300)), [(600, 600)]), _area())
    assert len(got) == 1
    assert got[0].length == pytest.approx(math.dist((100, 100), (500, 300)), abs=15)
    true = LineString([(E0 + 100, N0 + 100), (E0 + 500, N0 + 300)])
    assert got[0].hausdorff_distance(true) < 5


def test_strings_on_both_sides_of_a_thicket_are_one_line(tmp_path):
    two = _wire((100, 100), (300, 100)) + _wire((400, 104), (620, 104), seed=2)
    got = overhead.lidar_power_lines(_raster(tmp_path, two), _area())
    assert len(got) == 1 and got[0].length > 500
    side = _wire((100, 100), (300, 100)) + _wire((400, 200), (620, 200), seed=2)
    assert len(overhead.lidar_power_lines(_raster(tmp_path, side), _area())) == 2


def test_a_weak_string_counts_only_as_a_continuation(tmp_path):
    strong = _wire((100, 100), (300, 100))
    weak = _wire((360, 102), (460, 102), step=32.0, seed=2)
    assert overhead.lidar_power_lines(_raster(tmp_path, weak), _area()) == []
    got = overhead.lidar_power_lines(_raster(tmp_path, strong + weak), _area())
    assert len(got) == 1 and got[0].length > 340
    far = [(x, y + 200, h) for x, y, h in weak]
    got = overhead.lidar_power_lines(_raster(tmp_path, strong + far), _area())
    assert len(got) == 1 and got[0].length < 220


def test_overlapping_ends_join_without_a_step_back():
    a = LineString([(0, 0), (200, 0)])
    b = LineString([(194, 2), (400, 2)])
    got = overhead.joined([a, b])
    assert len(got) == 1
    xs = [p[0] for p in got[0].coords]
    assert xs == sorted(xs) or xs == sorted(xs, reverse=True)


def test_mapped_lines_win_and_mapped_poles_stand_on_the_line(tmp_path):
    path = _raster(tmp_path, _wire((100, 100), (500, 100)))
    mapped = LineString([(E0 + 80, N0 + 103), (E0 + 520, N0 + 103)])
    src = _src([mapped], ["line"])
    assert overhead.add_lidar_lines(src, _area(), _profile(path)) == 0
    assert list(src["powerline"]["kind"]) == ["line"]
    # a pole 3 m off the wire and one 15 m past its end
    poles = [Point(E0 + 250, N0 + 103), Point(E0 + 515, N0 + 101), Point(E0 + 300, N0 + 160)]
    src = _src(poles=poles)
    assert overhead.add_lidar_lines(src, _area(), _profile(path)) > 380
    line = src["powerline"].geometry.iloc[0]
    assert [line.distance(p) < 0.01 for p in poles] == [True, True, False]
    # a second export finds the line anew, it does not add it twice
    again = overhead.add_lidar_lines(src, _area(), _profile(path))
    assert again > 380 and list(src["powerline"]["kind"]) == [overhead.KIND]


def test_the_poles_are_laid_like_those_of_a_mapped_line(tmp_path, monkeypatch):
    from biome_brain import objects
    monkeypatch.setattr(objects, "_dem_height", lambda *a: 0.0)
    monkeypatch.setattr(objects, "_on_map", lambda *a: True)
    src = _src(poles=[Point(E0 + 250, N0 + 101)])
    overhead.add_lidar_lines(src, _area(), _profile(_raster(tmp_path, _wire((100, 100), (500, 100)))))
    mapping = objects.resolve_mapping(str(tmp_path), {})
    on, loose, _s = objects.power_instances(src["powerline"], src["powertower"], _area(),
                                            None, mapping)
    assert loose == [] and 8 <= len(on) <= 10
    assert any(abs(r["x"] - 250) < 0.01 and abs(r["z"] - 101) < 0.01 for r in on)
    gaps = np.diff(sorted(r["x"] for r in on))
    assert gaps.min() > 30 and gaps.max() < 70


def test_switch_missing_canopy_and_other_crs(tmp_path, capsys):
    path = _raster(tmp_path, _wire((100, 100), (500, 100)))
    for prof in (None, _profile(path, lidar_power_lines=False), _profile(str(tmp_path / "no.tif"))):
        src = _src()
        assert overhead.add_lidar_lines(src, _area(), prof) == 0 and len(src["powerline"]) == 0
    with pytest.raises(ValueError, match="lidar_power_lines"):
        overhead.enabled(_profile(path, lidar_power_lines="no"))
    # no source answered: the files of the last export stay
    src = {"powerline": None, "powertower": None}
    assert overhead.add_lidar_lines(src, _area(), _profile(path)) == 0
    assert src["powerline"] is None
    other = _raster(tmp_path, _wire((100, 100), (500, 100)), crs="EPSG:26911")
    assert overhead.lidar_power_lines(other, _area()) == []
    assert "another CRS" in capsys.readouterr().out
