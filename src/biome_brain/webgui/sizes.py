"""What a build from the web page will have to download, before it starts.

`needs(job)` looks at each source the job uses, leaves out what is in the cache
already, and gives the rest with its size: read from the server for whole
files, an estimate for the part of a remote raster under the map. It uses the
same numbers as the gate in the build itself (downloads.py), fetches nothing
big, and runs under the engine's Python (jobs.py sizes), as the GUI server is
standard library only.

A source whose size cannot be found out is listed with size None: the page
then asks for a yes as well.
"""

from __future__ import annotations

import glob
import os

OSM_DEFAULT = os.path.join("data", "osm_cache")
NAIP_DEFAULT = os.path.join("data", "naip_cache")


def needs(job: dict) -> list[dict]:
    from ..profile import load_profile
    from . import choices, jobs
    prof = load_profile(_profile_path(job))
    out: list[dict] = []
    if job.get("origin") == "fetch":
        f = job["fetch"]
        lat, lon = float(f["lat"]), float(f["lon"])
        size_m, cell = float(f["size_m"]), float(f["cell_m"])
        pieces = choices.in_pieces(round(size_m / cell))
        roads, osm = dict(f.get("roads") or {}), dict(f.get("osm") or {})
        for s in (roads, osm):
            if s.get("source") == "auto":
                s["source"] = choices.osm_source(pieces)
        jobs._apply_overrides(prof, {"roads": roads, "osm": osm})
        area = _square(lat, lon, size_m, cell)
        base = os.path.join(job["out_root"], "_fetch")
        _try(out, "ground heights", lambda: _heights(job, area, lat, lon, size_m, cell, base))
        _try(out, "land cover", lambda: _worldcover(lat, lon, size_m, base))
    elif job.get("origin") == "area":
        if job.get("osm_source"):
            prof.sources.setdefault("osm", {})["source"] = job["osm_source"]
        area, pieces, base = _aoi(prof), True, None
    else:
        jobs._apply_overrides(prof, job.get("sources") or {})
        area = _files_area(prof, job)
        pieces = choices.in_pieces(area.cols, area.rows)
        base = os.path.join(job["out_root"], "_gui_merge")
        topo = [t for t in job.get("topo") or [] if t]
        if not job.get("cell_m") and not job.get("bathy"):
            base = os.path.dirname(os.path.abspath(topo[0] if topo else prof.dem_path))
    jobs._apply_imagery(prof, job)

    def cache(key, sub, default):
        own = (prof.sources.get(key) or {}).get("cache_dir")
        return own or (default if pieces else os.path.join(base, sub))

    _try(out, "OpenStreetMap extract",
         lambda: _osm(prof, area, cache("osm", "osm_cache", OSM_DEFAULT)))
    img = prof.sources.get("imagery") or {}
    if img.get("enabled"):
        _try(out, "aerial photos (NAIP)",
             lambda: _naip(area, img, cache("imagery", "naip_cache", NAIP_DEFAULT), pieces))
    if job.get("objects") and job.get("objects_source", "auto") in ("auto", "overture"):
        _try(out, "DuckDB extensions", _duckdb)
    return out


def _try(out: list, what: str, fn) -> None:
    try:
        out += [x for x in fn() if x["bytes"] != 0]
    except (Exception, SystemExit):           # no connection, or downloads are refused
        out.append(_item(what, None))


def _item(what: str, n: int | None, about: bool = False) -> dict:
    return {"what": what, "bytes": None if n is None else int(n), "about": about}


def _profile_path(job: dict) -> str:
    if job.get("origin") == "fetch" and not (job.get("auto_path") and job.get("profile_path")):
        return os.path.join(job["profiles_dir"], "worldwide.yaml")
    return job["profile_path"]


# -------------------------------------------------------------------------
# The map square
# -------------------------------------------------------------------------
def _grid(crs, bounds, cell: float):
    from rasterio.crs import CRS
    from rasterio.transform import from_origin

    from ..area import TerrainArea
    e0, n0, e1, n1 = (float(v) for v in bounds)
    return TerrainArea(crs=CRS.from_user_input(crs), transform=from_origin(e0, n1, cell, cell),
                       cell_m=cell, rows=max(1, round((n1 - n0) / cell)),
                       cols=max(1, round((e1 - e0) / cell)))


def _square(lat, lon, size_m, cell):
    from .. import fetch_world as fw
    epsg = fw.utm_epsg(lon, lat)
    return _grid(epsg, fw._geographic_bbox(lon, lat, size_m, epsg)[0], cell)


def _aoi(prof):
    a = prof.raw["aoi"]
    return _grid(a.get("crs") or prof.raw.get("crs"), a["bounds_utm"], float(a["cell_m"]))


def _files_area(prof, job: dict):
    import rasterio
    topo = [t for t in job.get("topo") or [] if t] or [os.path.expanduser(prof.dem_path)]
    boxes = []
    for t in topo:
        with rasterio.open(t) as s:
            crs, native = s.crs, abs(s.transform.a)
            boxes.append(tuple(s.bounds))
    b = job.get("window") or (min(x[0] for x in boxes), min(x[1] for x in boxes),
                              max(x[2] for x in boxes), max(x[3] for x in boxes))
    return _grid(crs, b, float(job.get("cell_m") or native))


# -------------------------------------------------------------------------
# The sources
# -------------------------------------------------------------------------
def _heights(job, area, lat, lon, size_m, cell, base) -> list[dict]:
    from .. import fetch_world as fw
    from . import choices
    f = job["fetch"]
    cache = os.path.join(base, "cache")
    _, geo = fw._geographic_bbox(lon, lat, size_m, fw.utm_epsg(lon, lat))
    res = str(f.get("dem_res", "auto"))
    fine = (f.get("preserve_features", True) and res in ("1", "auto") and cell > 1.25
            and size_m <= choices.FINE_FETCH_MAX)
    order = [int(res)] if res in ("1", "10") else [] if res == "30" else [1, 10]
    out = []
    for r in ([1] if fine and 1 not in order else []) + order:
        urls = fw._tnm_dem_urls(geo, r, log=lambda *a: None)[:24]
        if urls:
            out.append(_item(f"ground heights (USGS lidar, {r} m)",
                             fw.dem_bytes(urls, area.bounds, r), True))
            break
    _, tiles = fw.terrain_tiles(geo)
    need = sum(not fw._have(os.path.join(cache, fw.terrain_name(*t))) for t in tiles)
    out.append(_item("terrain tiles (30 m heights)", need * fw.TERRAIN_TILE_BYTES, True))
    return out


def _worldcover(lat, lon, size_m, base) -> list[dict]:
    from .. import fetch_world as fw
    from ..fetch import head
    out = []
    for name in fw.worldcover_tiles(lat, lon, size_m):
        if fw._have(os.path.join(base, "cache", f"wc_{name}.tif")):
            continue
        status, n = head(fw.WORLDCOVER.format(tile=name))
        if status not in (404, 403):              # 404: an all-ocean tile
            out.append(_item(f"land cover tile {name} (ESA WorldCover)", n))
    return out


def _osm(prof, area, cache) -> list[dict]:
    from .. import geofabrik, roads
    from ..fetch import head
    out = []
    used = [(prof.sources.get(k) or {}).get("source") for k in ("osm", "roads")]
    if "geofabrik" in used:
        region, url, folder = geofabrik.region_of(area, cache)
        if not geofabrik.extracted(folder):
            out.append(_item(f"OpenStreetMap extract of {region} (Geofabrik)", head(url)[1]))
    if used[1] == "tiger":
        t = prof.sources["roads"].get("tiger") or {}
        for fips in t.get("counties") or []:
            fips, year = str(fips).zfill(5), int(t.get("year", 2024))
            if not glob.glob(os.path.join(cache, "tiger", f"{year}_{fips}", "*.shp")):
                out.append(_item(f"TIGER roads of county {fips}",
                                 head(roads.TIGER_URL.format(year=year, fips=fips))[1]))
    return out


def _naip(area, img, cache, pieces) -> list[dict]:
    from .. import imagery as im
    year = img.get("year")
    sat = im.satmap_grid(area, m_per_px=float(img.get("satmap_m_per_px", im.SATMAP_M_PER_PX)),
                         max_px=int(img.get("satmap_max_px", im.SATMAP_MAX_PX)))
    if img.get("satmap_file"):
        sat = area
    reads = (not os.path.exists(im._ndvi_cache_path(cache, area))) \
        + (not os.path.exists(im._sat_cache_path(cache, sat)))
    if not reads:
        return []
    if pieces and reads == 2:
        reads = 3                                  # each piece reads its own part first
    hrefs = im.stac_search_naip(area.wgs84_bbox(), limit=64 if pieces else 24, year=year)
    km2 = area.rows * area.cols * area.cell_m ** 2 / 1e6
    return [_item("aerial photos (NAIP)", reads * im.naip_bytes(km2, hrefs) if hrefs else 0, True)]


def _duckdb() -> list[dict]:
    try:
        import duckdb
    except ImportError:
        return []                                  # buildings come from OpenStreetMap then
    from .. import downloads
    need = downloads.duckdb_missing(duckdb.connect(), ("spatial", "httpfs"))
    return [_item("DuckDB extensions (read the Overture map)",
                  sum(downloads.DUCKDB_BYTES[n] for n in need), True)]
