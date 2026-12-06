"""Enfusion import sheet: the terrain grid numbers come straight from the
heightmap.asc header, and the product checklist reflects what the bundle holds."""

import json

from biome_brain import enfusion_import as ei


def _write_asc(path, ncols, nrows, cell):
    with open(path, "w") as f:
        f.write(f"ncols        {ncols}\n")
        f.write(f"nrows        {nrows}\n")
        f.write("xllcorner    598000.0000\n")
        f.write("yllcorner    4017000.0000\n")
        f.write(f"cellsize     {cell:.6f}\n")
        f.write("NODATA_value -9999\n")
        for _ in range(nrows):
            f.write(" ".join(["1.0"] * ncols) + "\n")


def test_terrain_params_legal():
    p = ei.terrain_params(2048, 2048, 1.0)
    assert p["grid_points"] == [2048, 2048]
    assert p["cell_m"] == 1.0
    assert p["world_m"] == [2048.0, 2048.0]
    assert p["tile_legal"] and p["square"]
    assert p["tiles"] == [16, 16]              # 16 x 128 = 2048


def test_terrain_params_2m_cell():
    p = ei.terrain_params(1024, 1024, 2.0)
    assert p["world_m"] == [2048.0, 2048.0]    # same ground, coarser grid
    assert p["tiles"] == [8, 8]


def test_terrain_params_non_multiple_of_128_warns():
    p = ei.terrain_params(2000, 2000, 1.0)
    assert not p["tile_legal"]
    assert p["tiles"] is None
    assert p["nearest_legal"][0] == [1920, 2048]   # 15*128 and 16*128


def test_build_sheet_reads_header_and_lists_products(tmp_path):
    _write_asc(str(tmp_path / "heightmap.asc"), 512, 512, 1.0)
    (tmp_path / "satellite_map.png").write_bytes(b"x")
    (tmp_path / "roads.layer").write_text("x")
    (tmp_path / "objects").mkdir()
    (tmp_path / "objects" / "buildings.csv").write_text("x")
    (tmp_path / "report.json").write_text(json.dumps({
        "roads": {"counts": {"splines": 9}},
        "objects": {"counts": {"buildings": 4}},
    }))
    sheet = ei.build_sheet(str(tmp_path))
    assert "**512**" in sheet                      # grid points, from the header
    assert "**4 x 4** tiles of 128" in sheet       # 512 / 128 = 4
    assert "**Blocks per tile:** 4" in sheet
    assert "**Grid cell size:** 1 m" in sheet
    assert "**Height scale:** 0.03125" in sheet
    assert "Zero height to entity coord:** 10%" in sheet
    assert "Resampling heights OFF" in sheet       # .asc is absolute metres
    assert "[x] Satellite map" in sheet
    assert "roads.layer (9 splines)" in sheet
    assert "buildings.csv (4)" in sheet
    assert "[ ] Lone trees" in sheet              # not present -> unchecked


def test_write_sheet_no_heightmap_is_none(tmp_path):
    assert ei.write_sheet(str(tmp_path)) is None   # nothing to describe
