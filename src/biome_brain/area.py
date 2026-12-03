"""`TerrainArea` — the one canonical grid every raster and vector aligns to.

Design model adapted from GameRealisticMap (Julien Etelain), MIT. The CRS,
transform, shape, and nodata are authoritative from the DEM — never the profile.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TerrainArea:
    crs: "object"              # rasterio.crs.CRS
    transform: "object"        # affine.Affine
    cell_m: float
    rows: int
    cols: int
    nodata: float = -999999.0

    @property
    def shape(self) -> tuple[int, int]:
        return (self.rows, self.cols)

    @property
    def cell(self) -> float:
        return self.cell_m

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        import rasterio.transform
        return rasterio.transform.array_bounds(self.rows, self.cols, self.transform)

    @property
    def origin(self) -> tuple[float, float]:
        # top-left (north-west) corner
        return (self.transform.c, self.transform.f)

    @property
    def sw_origin(self) -> tuple[float, float]:
        left, bottom, _right, _top = self.bounds
        return (left, bottom)

    def wgs84_bbox(self) -> tuple[float, float, float, float]:
        """(lon_min, lat_min, lon_max, lat_max) of the grid corners."""
        from pyproj import Transformer
        left, bottom, right, top = self.bounds
        t = Transformer.from_crs(self.crs, "EPSG:4326", always_xy=True)
        corners = [(left, bottom), (right, bottom), (left, top), (right, top)]
        lons, lats = zip(*(t.transform(x, y) for x, y in corners))
        return (min(lons), min(lats), max(lons), max(lats))

    def __repr__(self) -> str:  # concise
        epsg = None
        try:
            epsg = self.crs.to_epsg()
        except Exception:
            pass
        return (f"TerrainArea(EPSG:{epsg}, {self.cols}x{self.rows} @ {self.cell_m} m, "
                f"bounds={tuple(round(b) for b in self.bounds)})")
