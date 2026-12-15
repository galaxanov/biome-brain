"""`biome-brain fetch <profile>` — resolve and download source data for an AOI.

Map-agnostic. The profile gives the AOI (center+size or bounds) in its CRS and
names the source datasets. `fetch` computes which tiles cover the AOI, HEAD-checks
each (so ocean / out-of-coverage tiles drop out automatically), and downloads the
ones that exist to `--dest`. Re-running resumes partial files and skips complete
ones.

Two source families:

* **DEM — fully automated.** USGS 3DEP 1 m lidar is a regular 10 km tile grid on a
  public S3 bucket. Given UTM bounds we compute the tile indices, build the URLs,
  and pull them. This is the reusable 80 %.

* **Bathymetry — mixed.** NCEI CUDEM ninth-arc-second topobathy *is* a 0.25-degree
  tile grid, so we auto-resolve it like the DEM. CRM and CSMP are heterogeneous
  (NetCDF subsets, per-block ArcGIS zips) and change rarely, so they live as
  documented recipes in `BATHY_RECIPES` rather than a brittle auto-fetcher.
"""

from __future__ import annotations

import math
import os
import sys
import urllib.error
import urllib.request

from . import downloads, net
from dataclasses import dataclass


USGS_1M_BASE = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects"
CUDEM9_BASE = "https://chs.coast.noaa.gov/htdata/raster2/elevation/NCEI_ninth_Topobathy_2014_8483"
# Try newest vintage first; the first that HEADs 200 wins per tile.
CUDEM9_VERSIONS = ["2023v1", "2022v1", "2021v1", "2019v1", "2018v1"]

UA = {"User-Agent": "biome-brain-fetch/0.1 (public-domain elevation data)"}


# --------------------------------------------------------------------------- AOI


@dataclass
class AOI:
    crs: str
    e0: float
    n0: float
    e1: float
    n1: float

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return (self.e0, self.n0, self.e1, self.n1)

    def wgs84_bbox(self) -> tuple[float, float, float, float]:
        """Return (lon_min, lat_min, lon_max, lat_max) for the AOI corners."""
        from pyproj import Transformer

        t = Transformer.from_crs(self.crs, "EPSG:4326", always_xy=True)
        corners = [(self.e0, self.n0), (self.e1, self.n0), (self.e0, self.n1), (self.e1, self.n1)]
        lons, lats = zip(*(t.transform(e, n) for e, n in corners))
        return (min(lons), min(lats), max(lons), max(lats))


def aoi_from_profile(prof: dict) -> AOI:
    crs = prof.get("crs")
    if not crs:
        raise ValueError("profile has no 'crs'")
    a = prof.get("aoi") or {}
    if a.get("bounds_utm"):
        e0, n0, e1, n1 = a["bounds_utm"]
    elif a.get("center_utm") and a.get("size_m"):
        cx, cy = a["center_utm"]
        half = a["size_m"] / 2.0
        e0, n0, e1, n1 = cx - half, cy - half, cx + half, cy + half
    else:
        raise ValueError("profile 'aoi' needs either bounds_utm or center_utm+size_m")
    return AOI(crs, float(e0), float(n0), float(e1), float(n1))


# ------------------------------------------------------------------- HTTP helpers


def head(url: str, timeout: int = 25) -> tuple[int, int | None]:
    """Return (status, content_length|None). status 0 on network error."""
    req = urllib.request.Request(url, method="HEAD", headers=UA)
    try:
        with net.urlopen(req, timeout=timeout) as r:
            cl = r.headers.get("Content-Length")
            return r.status, (int(cl) if cl else None)
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return 0, None


def download(url: str, dest_path: str, timeout: int = 120) -> bool:
    """Stream url -> dest_path with resume. Return True on success."""
    tmp = dest_path + ".part"
    have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
    req = urllib.request.Request(url, headers=dict(UA))
    if have:
        req.add_header("Range", f"bytes={have}-")
    try:
        with net.urlopen(req, timeout=timeout) as r:
            mode = "ab" if (have and r.status == 206) else "wb"
            if mode == "wb":
                have = 0
            with open(tmp, mode) as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
        os.replace(tmp, dest_path)
        return True
    except Exception as e:
        print(f"    ! {e}")
        return False


def _mb(n: int | None) -> str:
    return f"{n / 1048576:.0f} MB" if n else "?"


# ------------------------------------------------------------------- DEM: USGS 1m


def usgs_1m_tiles(e0: float, n0: float, e1: float, n1: float) -> list[tuple[int, int]]:
    """10 km tile indices covering the UTM box. x=floor(E_west/1e4), y=ceil(N_north/1e4)."""
    xs = range(math.floor(e0 / 10000), math.floor(e1 / 10000) + 1)
    ys = range(math.ceil(n0 / 10000), math.ceil(n1 / 10000) + 1)
    return [(x, y) for x in xs for y in ys]


def usgs_1m_url(project: str, x: int, y: int) -> tuple[str, str]:
    fname = f"USGS_1M_10_x{x}y{y}_{project}.tif"
    return fname, f"{USGS_1M_BASE}/{project}/TIFF/{fname}"


# --------------------------------------------------------- Bathymetry: CUDEM ninth


def cudem9_tiles(lon_min: float, lat_min: float, lon_max: float, lat_max: float):
    """0.25-degree NW-corner tiles intersecting the bbox: yield (north_edge, west_edge)."""
    lat = math.ceil(lat_min * 4) / 4  # first north-edge >= bottom
    while lat - 0.25 < lat_max:        # tile covers [lat-0.25, lat]
        lon = math.floor(lon_min * 4) / 4  # first west-edge <= left
        while lon < lon_max:                # tile covers [lon, lon+0.25]
            yield (lat, lon)
            lon += 0.25
        lat += 0.25


def cudem9_name(north_edge: float, west_edge: float, version: str) -> str:
    nd = round(north_edge * 100)      # 36.75 -> 3675
    wd = round(abs(west_edge) * 100)  # -122.0 -> 12200
    return f"ncei19_n{nd // 100}x{nd % 100:02d}_w{wd // 100}x{wd % 100:02d}_{version}.tif"


# Heterogeneous bathy sources — documented, not auto-tiled. Printed by `fetch`.
# NOTE: for Big Sur (lat ~36.3) the right CRM is Vol.6 (covers 32-37 N). Vol.7
# "Central Pacific" actually starts at 37 N (Northern CA) — do not use it here.
BATHY_RECIPES = {
    "crm_vol6": {
        "what": "NOAA Coastal Relief Model Vol.6, 3 arc-sec (~90 m). Covers lat 32-37 N.",
        "use": "Seamless deep-water fill where CUDEM ninth has no tile (most of Big Sur).",
        "get": (
            "NCSS clip (proven; var z, EPSG:4326, metres, negative = sea floor):\n"
            "    https://www.ngdc.noaa.gov/thredds/ncss/grid/crm/crm_vol6.nc?var=z"
            "&north=36.60&south=36.00&east=-121.55&west=-122.25&horizStride=1&accept=netcdf\n"
            "    GDAL mis-sets the geotransform from this NetCDF. Rebuild it from the\n"
            "    NC_GLOBAL geospatial_lon_min / lat_max / lat_resolution attributes."
        ),
    },
    "csmp_2m": {
        "what": "California Seafloor Mapping Program, 2 m multibeam (CA state, within 3 nm).",
        "use": "High-res nearshore sea floor at the visible waterline.",
        "get": (
            "Blocks 'Offshore of Point Sur' + 'Point Lobos to Pt Sur (2004 Big Sur)':\n"
            "    USGS catalog  https://pubs.usgs.gov/ds/781\n"
            "    CSUMB library http://seafloor.otterlabs.org/csmp/csmp_products.html"
        ),
    },
}


# ------------------------------------------------------------------------- driver


def _pull(items, dest: str, dry: bool, label: str) -> tuple[int, int]:
    """items: list of (name, url). Returns (downloaded, skipped_existing).
    Over 20 MB in all it needs consent (downloads.py), asked once, before the
    first file."""
    os.makedirs(dest, exist_ok=True)
    got = skip = 0
    total = 0
    todo = []
    for name, url in items:
        out = os.path.join(dest, name)
        if os.path.exists(out):
            print(f"  have  {name}")
            skip += 1
            continue
        status, size = head(url)
        if status != 200:
            continue  # ocean / out-of-coverage tile — silently dropped
        total += size or 0
        todo.append((name, url, size))
        if dry:
            print(f"  would {name:<52} {_mb(size)}")
            got += 1
    if todo and not dry:
        known = all(size for _, _, size in todo)
        downloads.ask(f"{len(todo)} {label} tiles ({todo[0][0]}{', ...' if len(todo) > 1 else ''})",
                      todo[0][1].rsplit("/", 1)[0], dest, total if known else None)
        for name, url, size in todo:
            print(f"  get   {name:<52} {_mb(size)}")
            if download(url, os.path.join(dest, name)):
                got += 1
    verb = "would fetch" if dry else "fetched"
    print(f"  --- {label}: {verb} {got}, already had {skip}"
          + (f", ~{_mb(total)}" if dry else "") + " ---")
    return got, skip


def fetch(prof: dict, dest_root: str, what: str = "all", dry: bool = False) -> None:
    aoi = aoi_from_profile(prof)
    print(f"AOI ({aoi.crs}): E {aoi.e0:.0f}..{aoi.e1:.0f}  N {aoi.n0:.0f}..{aoi.n1:.0f}")
    lon0, lat0, lon1, lat1 = aoi.wgs84_bbox()
    print(f"    wgs84: lon {lon0:.3f}..{lon1:.3f}  lat {lat0:.3f}..{lat1:.3f}\n")

    if what in ("all", "dem"):
        dem = prof.get("dem") or {}
        project = dem.get("project")
        if project and dem.get("source", "usgs_1m") == "usgs_1m":
            print(f"DEM: USGS 1 m, project {project}")
            items = [usgs_1m_url(project, x, y) for x, y in usgs_1m_tiles(*aoi.bounds)]
            _pull(items, os.path.join(dest_root, "usgs_1m"), dry, "DEM")
        else:
            print("DEM: no usgs_1m project in profile; skipping.")
        print()

    if what in ("all", "bathy"):
        print("Bathymetry: CUDEM ninth-arc-second (auto-tiled)")
        items = []
        for ne, we in cudem9_tiles(lon0, lat0, lon1, lat1):
            # resolve the vintage per tile
            for v in CUDEM9_VERSIONS:
                name = cudem9_name(ne, we, v)
                st, _ = head(f"{CUDEM9_BASE}/{prof.get('bathy', {}).get('cudem_region', 'CA')}/{name}")
                if st == 200:
                    region = prof.get("bathy", {}).get("cudem_region", "CA")
                    items.append((name, f"{CUDEM9_BASE}/{region}/{name}"))
                    break
        _pull(items, os.path.join(dest_root, "bathy"), dry, "CUDEM")
        print("\n  CUDEM ninth has gaps on the open Big Sur coast. Seamless fill via recipe:")
        for key, r in BATHY_RECIPES.items():
            print(f"\n  [{key}] {r['what']}\n    use: {r['use']}\n    get: {r['get']}")
        print()
