"""doctor/inventory tests — offline, pure config + path checks."""

from __future__ import annotations

import os

import pytest

from biome_brain.profile import load_profile
from biome_brain.doctor import inventory


_PROF = """\
profile: t
area: {{crs: EPSG:26910, cell_m: 1.0}}
aoi:
  crs: EPSG:26910
  bounds_utm: [{e0}, {n0}, {e1}, {n1}]
  cell_m: 1.0
  dem_tiles: '{tiles}'
sources:
  dem: {{path: '{dem}', nodata: -999999}}
  calveg: {{path: '{calveg}', type_field: CWHR_TYPE}}
  osm: {{fetch: overpass, cache_dir: data/osm}}
  imagery: {{enabled: false}}
geometry: {{sieve_m2: 4}}
biomes:
  redwood: {{kind: forest, weight: 1.0, when: null, claims: {{calveg: [RDW]}}}}
fallback: {{biome: redwood}}
"""


def _write_profile(tmp_path, **kw):
    p = tmp_path / "t.yaml"
    p.write_text(_PROF.format(**kw))
    return load_profile(str(p))


def test_inventory_flags_missing_and_present(tmp_path):
    dem = tmp_path / "dem.tif"; dem.write_text("x")          # exists (content irrelevant)
    tiles = tmp_path / "tiles"; tiles.mkdir()
    (tiles / "a.tif").write_text("x"); (tiles / "b.tif").write_text("x")
    prof = _write_profile(tmp_path, e0=0, n0=0, e1=4096, n1=4096,
                          tiles=str(tiles / "*.tif"), dem=str(dem),
                          calveg=str(tmp_path / "missing.gdb"))
    rep = inventory(prof, out_root=str(tmp_path / "out"))
    assert rep["checks"]["dem_window"]["present"] is True
    assert rep["checks"]["dem_tiles"]["count"] == 2
    assert rep["checks"]["calveg"]["present"] is False       # path set but missing
    assert any("CALVEG" in w for w in rep["warnings"])
    assert rep["checks"]["output_full"]["present"] is False


def test_inventory_aoi_enfusion_legality(tmp_path):
    # 4096 and 4096 are multiples of 256 -> legal; 4000 is not.
    legal = _write_profile(tmp_path, e0=0, n0=0, e1=4096, n1=4096,
                           tiles=str(tmp_path / "none" / "*.tif"),
                           dem=str(tmp_path / "none.tif"), calveg=str(tmp_path / "none.gdb"))
    rep = inventory(legal, out_root=str(tmp_path / "o"))
    assert rep["checks"]["aoi"]["enfusion_legal"] is True
    assert rep["checks"]["aoi"]["faces"] == [2048, 2048]

    illegal = _write_profile(tmp_path, e0=0, n0=0, e1=4000, n1=4096,
                             tiles=str(tmp_path / "none" / "*.tif"),
                             dem=str(tmp_path / "none.tif"), calveg=str(tmp_path / "none.gdb"))
    rep2 = inventory(illegal, out_root=str(tmp_path / "o"))
    assert rep2["checks"]["aoi"]["enfusion_legal"] is False
    assert any("256 m" in w for w in rep2["warnings"])


def test_inventory_next_command_points_to_full_run(tmp_path):
    tiles = tmp_path / "t"; tiles.mkdir(); (tiles / "a.tif").write_text("x")
    prof = _write_profile(tmp_path, e0=0, n0=0, e1=4096, n1=4096,
                          tiles=str(tiles / "*.tif"), dem=str(tmp_path / "none.tif"),
                          calveg=str(tmp_path / "none.gdb"))
    rep = inventory(prof, out_root=str(tmp_path / "out"))      # no outputs yet
    assert "run-full" in rep["next_command"]
