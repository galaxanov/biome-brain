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
    assert m["sea_level_m"] == 0.5


def test_manifest_local_origin_offset(tmp_path):
    m = write_manifest(str(tmp_path), {}, _Prof(), _area(), _reg())
    o = m["local_origin"]
    assert o["easting"] == 601000.0
    assert o["northing"] == 4018348 - 4 * 2.0      # SW corner (bottom edge)
    assert "easting - 601000" in o["convert"]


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
