"""manifest.json records version, grid, Enfusion local origin + offset, sea
level, elevation/seabed stats, and per-layer counts with reasons. Offline."""

import json

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from affine import Affine                                  # noqa: E402

from biome_brain import __version__                        # noqa: E402
from biome_brain.area import TerrainArea                   # noqa: E402
from biome_brain.manifest import write_manifest            # noqa: E402


class _Prof:
    name = "worldwide"
    raw = {"terrain": {"ocean": {"sea_level_m": 0.5}}}


def _area():
    return TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610),
                       transform=Affine(2, 0, 601000, 0, -2, 4018348),
                       cell_m=2.0, rows=4, cols=4, nodata=-999999.0)


def _reg():
    dem = np.array([[10, 10, 10, 10],
                    [10, 5, 5, 10],
                    [-3, -3, 5, 10],
                    [-3, -3, 5, 10]], dtype="float32")
    ocean = dem < 0
    land = ~ocean
    return {"dem": dem, "ocean": ocean, "land": land}


def test_manifest_core(tmp_path):
    report = {"handoff": {"vegetation_polygons": 7,
                          "surface_masks": ["surface_grass.png"]},
              "objects": {"source": "overture", "buildings": 11, "fences": 0}}
    m = write_manifest(str(tmp_path), report, _Prof(), _area(), _reg(),
                       dem_source="3dep-1m+feature+srtm-bathy")
    # written to disk and returned identically
    on_disk = json.load(open(tmp_path / "manifest.json"))
    assert on_disk == m
    assert m["version"] == __version__
    assert m["crs"] == "EPSG:32610"
    assert m["dem_source"] == "3dep-1m+feature+srtm-bathy"
    assert m["sea_level_m"] == 0.0                         # output.shoreline puts the sea at 0 m


def test_manifest_local_origin_offset(tmp_path):
    m = write_manifest(str(tmp_path), {}, _Prof(), _area(), _reg())
    o = m["local_origin"]
    assert o["easting"] == 601000.0
    assert o["northing"] == 4018348 - 4 * 2.0      # SW corner (bottom edge)
    assert "easting - 601000" in o["convert"]


def _layer(m, name):
    return next(l for l in m["layers"] if l["layer"] == name)


def test_manifest_reads_nested_counts(tmp_path):
    # The real report nests counts under objects.counts / features.counts (the
    # shape objects.export_objects / features.export_features return). A bug read
    # the flat level and reported every count as 0. Pin the nested read here.
    report = {
        "objects": {"source": "overture",
                    "counts": {"buildings": 10, "fence": 0, "wall": 2,
                               "powerline": 1, "powertower": 3}},
        "features": {"counts": {"water_polygons": 4, "waterways": 1,
                                "locations": 0, "trees": 7}},
    }
    m = write_manifest(str(tmp_path), report, _Prof(), _area(), _reg())
    assert _layer(m, "buildings")["count"] == 10
    assert _layer(m, "walls")["count"] == 2
    assert _layer(m, "powerlines")["count"] == 1
    assert _layer(m, "powertowers")["count"] == 3
    assert _layer(m, "water")["count"] == 4
    assert _layer(m, "rivers")["count"] == 1
    assert _layer(m, "trees")["count"] == 7
    # object source carried onto each object layer row
    assert _layer(m, "buildings")["source"] == "overture"
    # empties still flagged with a reason
    assert "fences" in m["empty_or_skipped"]
    assert "locations" in m["empty_or_skipped"]


def test_manifest_satellite_map_layer(tmp_path):
    report = {"satellite_map": {"file": "satellite_map.png",
                                "px": [3413, 3413], "cell_m": 0.6}}
    m = write_manifest(str(tmp_path), report, _Prof(), _area(), _reg())
    assert _layer(m, "satellite_map")["count"] == 1


def test_manifest_seabed_and_empties(tmp_path):
    report = {"handoff": {"vegetation_polygons": 0, "surface_masks": []}}
    m = write_manifest(str(tmp_path), report, _Prof(), _area(), _reg())
    el = m["elevation"]
    assert el["ocean_cells"] == 4
    assert el["seabed_min_m"] == -3.0 and el["seabed_max_m"] == -3.0
    assert el["min_m"] == -3.0 and el["max_m"] == 10.0
    # zero vegetation and no objects/features run -> reasons recorded
    assert "vegetation" in m["empty_or_skipped"]
    assert "objects" in m["empty_or_skipped"]
    assert "features" in m["empty_or_skipped"]


def test_manifest_lists_sites_and_guard_rails(tmp_path):
    report = {
        "objects": {"source": "auto", "source_used": "osm",
                    "counts": {"buildings": 10, "fence": 4, "wall": 2, "powerline": 1,
                               "powertower": 0, "sites": 6}},
        "roads": {"counts": {"splines": 3, "roads": 2, "trails": 1},
                  "guardrails": {"pieces": 12, "length_m": 80.0}},
    }
    m = write_manifest(str(tmp_path), report, _Prof(), _area(), _reg())
    assert _layer(m, "sites")["count"] == 6 and _layer(m, "sites")["file"] == "objects/sites.csv"
    assert _layer(m, "guardrails")["count"] == 12
    # buildings name the source that answered; the other classes are always OSM
    assert _layer(m, "buildings")["source"] == "osm" and _layer(m, "fences")["source"] == "osm"
    # a report from before sites.csv and guard rails gets neither row
    old = write_manifest(str(tmp_path), {"objects": {"source": "osm", "counts": {"buildings": 1}},
                                         "roads": {"counts": {"splines": 3}}},
                         _Prof(), _area(), _reg())
    assert not [l for l in old["layers"] if l["layer"] in ("sites", "guardrails")]
