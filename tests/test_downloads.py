"""Big downloads need a yes (downloads.py): the gate, every source behind it,
the command line and the web page. Nothing is downloaded here."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import zipfile

import pytest
from test_webgui import call, gui, wait_done  # noqa: F401
from test_webgui_build import PLACE, build, job_of, place, plan

from biome_brain import downloads as D

MB = 1_000_000


@pytest.fixture
def asking(monkeypatch):
    """The normal state of a person's PC: no variable, no consent yet."""
    monkeypatch.delenv(D.ENV)
    D.begin(False, "To allow it: --allow-downloads")


@pytest.fixture
def area():
    from rasterio.crs import CRS
    from rasterio.transform import from_origin

    from biome_brain.area import TerrainArea
    return TerrainArea(crs=CRS.from_epsg(26910), transform=from_origin(590000, 4050000, 10, 10),
                       cell_m=10, rows=500, cols=500)


# -------------------------------------------------------------------------
# The gate
# -------------------------------------------------------------------------
def test_small_downloads_add_up_to_the_limit(asking):
    for _ in range(4):
        D.ask("tile", "https://x", "cache", 5 * MB)
    with pytest.raises(D.DownloadRefused) as e:
        D.ask("one more", "https://x/y", "cache", 1 * MB)
    assert e.value.code == 77 and "20 MB already fetched" in e.value.text


def test_the_message_names_file_source_size_folder_and_the_way(asking, capsys, tmp_path):
    with pytest.raises(D.DownloadRefused):
        D.ask("OpenStreetMap extract of norcal", "https://geo/norcal.zip", str(tmp_path / "gf"),
              1_132_279_145)
    err = capsys.readouterr().err
    for s in ("OpenStreetMap extract of norcal", "https://geo/norcal.zip", "1.1 GB",
              str(tmp_path / "gf"), "--allow-downloads"):
        assert s in err


def test_an_unknown_size_counts_as_big(asking):
    with pytest.raises(D.DownloadRefused, match="not known"):
        D.ask("x", "https://x", "c", None)


def test_consent_lets_it_through_and_the_variable_still_refuses(asking, monkeypatch):
    D.allow()
    D.ask("x", "https://x", "c", 900 * MB)
    monkeypatch.setenv(D.ENV, "1")
    with pytest.raises(D.DownloadRefused, match=D.ENV):
        D.ask("x", "https://x", "c", 1)                  # no file at all
    D.ask("photos under the map", "https://x", "c", 3 * MB, window=True)     # a small query


def test_a_refusal_is_not_swallowed_by_the_fallbacks(asking):
    """The engine goes on without a source that fails; not without one it was
    not allowed to fetch."""
    with pytest.raises(SystemExit):
        try:
            D.ask("x", "https://x", "c", None)
        except Exception:
            pass


# -------------------------------------------------------------------------
# The sources
# -------------------------------------------------------------------------
@pytest.fixture
def region(monkeypatch, tmp_path):
    from shapely.geometry import box, mapping

    from biome_brain import fetch, geofabrik as G
    cache = tmp_path / "osm"
    (cache / "geofabrik").mkdir(parents=True)
    (cache / "geofabrik" / "index-v1.json").write_text(json.dumps({"features": [
        {"geometry": mapping(box(-130, 30, -110, 45)),
         "properties": {"id": "norcal", "urls": {"shp": "https://x/norcal.zip"}}}]}))
    got = []

    def download(url, dest, **kw):
        got.append(url)
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("gis_osm_roads_free_1.shp", "x")
    monkeypatch.setattr(G, "_download", download)
    monkeypatch.setattr(fetch, "head", lambda url, timeout=25: (200, 1132 * MB))
    return str(cache), got


def test_a_region_extract_waits_for_the_yes(asking, region, area):
    from biome_brain import geofabrik as G
    cache, got = region
    with pytest.raises(D.DownloadRefused, match="norcal"):
        G.ensure_extract(area, cache_dir=cache)
    assert not got and not os.path.exists(os.path.join(cache, "geofabrik", "norcal"))
    D.allow()
    folder = G.ensure_extract(area, cache_dir=cache)
    assert got == ["https://x/norcal.zip"]
    D.allow(False)
    assert G.ensure_extract(area, cache_dir=cache) == folder        # cached: never asks


def test_an_old_extract_is_used_without_asking(asking, region, area, capsys, monkeypatch):
    from biome_brain import geofabrik as G
    cache, got = region
    D.allow()
    folder = G.ensure_extract(area, cache_dir=cache)
    old = time.time() - 90 * 86400
    os.utime(os.path.join(folder, ".extracted"), (old, old))
    os.utime(os.path.join(cache, "geofabrik", "index-v1.json"), (old, old))
    monkeypatch.setenv(D.ENV, "1")
    assert G.ensure_extract(area, cache_dir=cache) == folder and len(got) == 1
    assert "used as it is" in capsys.readouterr().out


def test_no_connection_stays_an_ordinary_error(asking, region, area, monkeypatch):
    from biome_brain import fetch, geofabrik as G
    monkeypatch.setattr(fetch, "head", lambda url, timeout=25: (0, None))
    with pytest.raises(urllib.error.URLError):
        G.ensure_extract(area, cache_dir=region[0])


def test_county_roads_land_cover_and_terrain(asking, monkeypatch, tmp_path):
    from biome_brain import fetch, fetch_world as W, roads
    sizes = {"tl_2024": 21 * MB, "WorldCover": 88 * MB}
    monkeypatch.setattr(fetch, "head", lambda url, timeout=25: (
        200, next(v for k, v in sizes.items() if k in url)))
    monkeypatch.setattr(W, "_download", lambda *a, **k: pytest.fail("downloaded"))
    with pytest.raises(D.DownloadRefused, match="06037"):
        roads._tiger_fetch(str(tmp_path), 2024, "06037", False)
    with pytest.raises(D.DownloadRefused, match="N36W123"):
        W.fetch_worldcover(36.3, -121.9, 2000, str(tmp_path / "wc.tif"), cache_dir=str(tmp_path))
    monkeypatch.setenv(D.ENV, "1")
    with pytest.raises(D.DownloadRefused, match="terrain tiles"):
        W.fetch_dem(36.3, -121.9, 2000, 30, str(tmp_path / "d.tif"), cache_dir=str(tmp_path))


def test_3dep_estimate_counts_only_the_tile_parts_under_the_map():
    from biome_brain.fetch_world import DEM_BYTES_KM2, dem_bytes
    u = "https://x/USGS_1M_10_x59y405_CA_A.tif"                   # 590-600 km E, 4040-4050 N
    assert dem_bytes([u], (595000, 4045000, 605000, 4055000), 1) == 25 * DEM_BYTES_KM2[1]
    assert dem_bytes([u, u], (595000, 4045000, 596000, 4046000), 1) == 2 * DEM_BYTES_KM2[1]


def test_photos_count_every_flight(asking, monkeypatch, area, tmp_path):
    from biome_brain import imagery as I
    hrefs = [f"https://x/ca/{y}/ca_060cm/m_1.tif" for y in (2024, 2022, 2020)]
    monkeypatch.setattr(I, "stac_search_naip", lambda *a, **k: hrefs)
    monkeypatch.setattr(I, "sign_href", lambda *a, **k: pytest.fail("read"))
    assert I.naip_bytes(25, hrefs) == 3 * 25 * I.NAIP_BYTES_KM2
    for read in (I.ndvi_grid, I.satellite_rgb):
        with pytest.raises(D.DownloadRefused, match="600 MB"):
            read(area, cache_dir=str(tmp_path))


def test_pieces_ask_together_and_only_for_what_is_missing(asking, monkeypatch, area, tmp_path):
    from biome_brain import imagery as I
    from biome_brain.tiling import _sub_area
    small = [_sub_area(area, r, 0, r + 100, 100) for r in range(0, 500, 100)]     # 1 km2 each
    monkeypatch.setattr(I, "stac_search_naip", lambda *a, **k: ["https://x/ca/2024/m.tif"])
    with pytest.raises(D.DownloadRefused, match="5 map pieces"):
        I.ask_naip_pieces(small, str(tmp_path))
    I.ask_naip_pieces(small, str(tmp_path), wanted=lambda a: False)               # open sea
    for a in small[:3]:
        open(I._ndvi_cache_path(str(tmp_path), a), "w").close()
    I.ask_naip_pieces(small, str(tmp_path))                                       # 16 MB left
    D.ask("the pieces themselves", "x", None, 16 * MB, window=True)               # not counted twice


def test_fetch_asks_once_for_all_tiles(asking, monkeypatch, tmp_path):
    from biome_brain import fetch
    got = []
    monkeypatch.setattr(fetch, "head", lambda url, timeout=25: (200, 15 * MB))
    monkeypatch.setattr(fetch, "download", lambda url, out, **k: got.append(url) or True)
    items = [("a.tif", "https://x/a.tif"), ("b.tif", "https://x/b.tif")]
    fetch._pull(items, str(tmp_path), True, "DEM")                                # --dry-run
    with pytest.raises(D.DownloadRefused, match="30 MB"):
        fetch._pull(items, str(tmp_path), False, "DEM")
    assert not got
    D.allow()
    assert fetch._pull(items, str(tmp_path), False, "DEM") == (2, 0)


def test_lidar_points_need_a_yes(asking, monkeypatch, area):
    import numpy as np

    from biome_brain import lidar
    monkeypatch.setattr(lidar, "ept_nodes", lambda *a, **k: ([("0-0-0-0", 100 * MB)], {}))
    with pytest.raises(D.DownloadRefused, match="CA_Big"):
        lidar.canopy_height(np.zeros(area.shape, "float32"), area, ["CA_Big"], progress=lambda s: 0)


def test_duckdb_extensions(asking):
    class Con:
        def __init__(self, have):
            self.have = have

        def execute(self, sql):
            return self

        def fetchall(self):
            return [(h,) for h in self.have]
    D.ask_duckdb(Con(["spatial", "httpfs"]), ("spatial", "httpfs"))
    with pytest.raises(D.DownloadRefused, match="spatial and httpfs"):
        D.ask_duckdb(Con([]), ("spatial", "httpfs"))


# -------------------------------------------------------------------------
# The command line
# -------------------------------------------------------------------------
def test_command_line_stops_with_77_and_the_exact_command(asking, monkeypatch, tmp_path, capsys):
    from biome_brain import cli, fetch
    p = tmp_path / "p.yaml"
    p.write_text("profile: p\ncrs: EPSG:26910\naoi: {bounds_utm: [590000, 4040000, 595000, "
                 "4045000]}\ndem: {project: CA_X}\n")
    got = []
    monkeypatch.setattr(fetch, "head", lambda url, timeout=25: (200, 300 * MB))
    monkeypatch.setattr(fetch, "download", lambda url, out, **k: got.append(url) or True)
    args = ["fetch", str(p), "--dest", str(tmp_path / "d"), "--what", "dem"]
    assert cli.main(args + ["--dry-run"]) == 0
    assert cli.main(args) == D.EXIT_CODE and not got
    err = capsys.readouterr().err
    assert "biome-brain fetch" in err and "--what dem --allow-downloads" in err
    assert cli.main(args + ["--allow-downloads"]) == 0 and got
    got.clear()
    monkeypatch.setenv(D.ENV, "1")
    assert cli.main(args + ["--allow-downloads"]) == D.EXIT_CODE and not got


# -------------------------------------------------------------------------
# The web page
# -------------------------------------------------------------------------
BIG = [{"what": "OpenStreetMap extract of norcal (Geofabrik)", "bytes": 1132 * MB, "about": False},
       {"what": "terrain tiles (30 m heights)", "bytes": 2 * MB, "about": True}]


def test_the_plan_line_and_the_question_show_the_size(gui, monkeypatch):      # noqa: F811
    monkeypatch.delenv(D.ENV)
    gui.app.sizes_of = lambda job: BIG
    p = plan(gui, place(gui))
    assert "It downloads about 1.1 GB first." in p["says"]
    assert any("norcal (Geofabrik): 1.1 GB" in c for c in p["confirm"])
    code, r = build(gui, place(gui))
    assert code == 428 and "1.1 GB" in r["error"]
    code, r = build(gui, place(gui, confirmed=True))
    assert code == 200, r
    assert job_of(gui, r["run_id"])["allow_downloads"] is True
    wait_done(gui.app, r["run_id"])


def test_small_or_cached_data_asks_nothing(gui, monkeypatch):                 # noqa: F811
    monkeypatch.delenv(D.ENV)
    gui.app.sizes_of = lambda job: [BIG[1]]
    p = plan(gui, place(gui))
    assert not p["confirm"] and "downloads" not in p["says"]
    code, r = build(gui, place(gui))
    assert code == 200 and "allow_downloads" not in job_of(gui, r["run_id"])
    wait_done(gui.app, r["run_id"])


def test_sizes_that_cannot_be_checked_ask_too(gui, monkeypatch):              # noqa: F811
    monkeypatch.delenv(D.ENV)

    def broken(job):
        raise OSError("offline")
    gui.app.sizes_of = broken
    assert "could not be checked" in plan(gui, place(gui))["confirm"][0]


def test_the_plan_does_not_wait_for_slow_servers(gui, monkeypatch):           # noqa: F811
    monkeypatch.delenv(D.ENV)
    gui.app.sizes_of = lambda job: time.sleep(1.5) or BIG
    p = plan(gui, place(gui))
    assert p["download"]["checking"] and "Checking" in p["says"] and not p["confirm"]
    p = plan(gui, place(gui, wait=True))
    assert not p["download"]["checking"] and p["confirm"]


def test_the_variable_stops_the_button(gui):                                  # noqa: F811
    gui.app.sizes_of = lambda job: BIG
    p = plan(gui, place(gui))
    assert D.ENV in " ".join(p["problems"])
    assert build(gui, place(gui, confirmed=True))[0] == 400


def test_the_yes_does_not_change_which_request_it_is(gui):                    # noqa: F811
    from biome_brain.webgui import buildplan
    job = {"origin": "fetch", "profile_path": gui.profile, "fetch": PLACE}
    assert buildplan._keys(job) == buildplan._keys({**job, "allow_downloads": True})


def test_a_step_without_a_plan_can_be_started_again_with_a_yes(gui):          # noqa: F811
    from test_webgui import make_bundle
    make_bundle(gui.out, "m")
    for yes in (False, True):
        code, r = call(gui.base, "POST", "/api/task",
                       {"kind": "trees", "bundle": "m", "allow_downloads": yes})
        assert code == 200, r
        assert ("--allow-downloads" in gui.app.runs[r["run_id"]].cmd) is yes
        wait_done(gui.app, r["run_id"])


def test_sizes_of_a_place(asking, monkeypatch, tmp_path):
    """The engine's side: each source of a job, cached ones left out."""
    from biome_brain import fetch, fetch_world as W, geofabrik as G, imagery as I
    from biome_brain.webgui import sizes
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    monkeypatch.setattr(fetch, "head", lambda url, timeout=25: (200, 88 * MB))
    monkeypatch.setattr(W, "_tnm_dem_urls", lambda geo, r, **k: ["https://x/a.tif"])
    folder = tmp_path / "norcal"
    monkeypatch.setattr(G, "region_of", lambda area, c, **k: ("norcal", "https://x", str(folder)))
    monkeypatch.setattr(I, "stac_search_naip", lambda *a, **k: ["https://x/ca/2024/m.tif"])
    job = {"origin": "fetch", "auto_path": True, "out_root": str(tmp_path), "imagery": True,
           "profiles_dir": os.path.join(root, "profiles"),
           "profile_path": os.path.join(root, "profiles", "worldwide.yaml"),
           "fetch": {**PLACE, "roads": {"source": "geofabrik"}, "osm": {"source": "geofabrik"}}}
    got = {x["what"]: x["bytes"] for x in sizes.needs(job)}
    km2 = 4.096 ** 2
    assert got["ground heights (USGS lidar, 1 m)"] == pytest.approx(km2 * 3.5 * MB, rel=.01)
    assert got["land cover tile N36W123 (ESA WorldCover)"] == 88 * MB
    assert got["OpenStreetMap extract of norcal (Geofabrik)"] == 88 * MB
    assert got["aerial photos (NAIP)"] == pytest.approx(2 * km2 * 8 * MB, rel=.01)
    folder.mkdir()
    (folder / ".extracted").write_text("")
    (folder / "gis_osm_roads_free_1.shp").write_text("")
    cache = tmp_path / "_fetch" / "cache"
    cache.mkdir(parents=True)
    (cache / "wc_N36W123.tif").write_text("x")
    left = " ".join(x["what"] for x in sizes.needs(job))
    assert "norcal" not in left and "WorldCover" not in left
