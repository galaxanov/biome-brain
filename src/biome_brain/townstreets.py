"""The ground of a town's streets (profiles with output.town_green): the planted
strip of a divided street.

Median. A divided road is two one-way lines of one name in OpenStreetMap, and
nothing says what lies between them. median_areas closes the gap between the
two carriageways; what is left outside the drawn asphalt is the median. It is
painted as planted ground (MEDIAN_SURFACE, the litter the town's pines stand
on: mulch) unless the satellite and the lidar show no plant on it
(planted_median): a concrete divider stays paved. Before, a median on a
shopping street was asphalt and the street read as a parking lot.
"""
from __future__ import annotations

import numpy as np

from .roadlayer import (FOOT_TRAILS, _grade_separated, _is_oneway, base_class, drawn_half_width,
                        road_stripes)

MEDIAN_MAX_M = 24.0           # carriageway centrelines at most this far apart
MEDIAN_MIN_M = 1.2            # a narrower strip is a painted line or a kerb
MEDIAN_MIN_LEN_M = 12.0
MEDIAN_BESIDE_M = 8.0         # it lies beside a one-way line (half a wide carriageway)
MEDIAN_UNDER_M = 1.5          # painted this far under the asphalt: the terrain's paint
                              # blurs over 3 m, and the road lies on top of it
MEDIAN_PLANTED = 0.2          # planted: this share of it green, or under leaves
MEDIAN_NDVI = 0.10
MEDIAN_PLANT_M = 0.5
MEDIAN_SURFACE = "pine_floor"
_NO_CUT = FOOT_TRAILS | {"cycleway", "track", "service"}


def _text(v) -> str:
    return "" if v is None or v != v else str(v).strip()


def _drawn(roads, table, skip) -> list:
    """[(line, half the drawn asphalt)] of the roads on the ground but `skip` classes."""
    out = []
    for _, r in roads.iterrows():
        hw, g = _text(r.get("highway")), r.geometry
        if hw and base_class(hw) not in skip and g is not None and not g.is_empty \
                and not _grade_separated(r):
            out.append((g, drawn_half_width(hw, table)))
    return out


def median_areas(roads, stripes=None) -> list:
    """[(median, the same grown MEDIAN_UNDER_M under the asphalt)] polygons (grid
    CRS) between the carriageways of every divided road of `roads`."""
    import shapely
    if roads is None or not len(roads) or "oneway" not in roads.columns:
        return []
    table = road_stripes(stripes)
    names: dict = {}
    for _, r in roads.iterrows():
        hw, g = _text(r.get("highway")), r.geometry
        key = _text(r.get("name")) or _text(r.get("ref"))
        if key and base_class(hw) not in _NO_CUT and not base_class(hw).endswith("_link") \
                and g is not None and not g.is_empty:
            # (roadshape.py joins ways into one line: a carriageway that goes on
            # as a two-way street is two-way there, so one of the pair will do)
            names.setdefault(key, []).append((g, _is_oneway(r.get("oneway"))))
    ground = None
    out = []
    for key in sorted(names):
        lines = [g for g, _one in names[key]]
        one_way = [g for g, one in names[key] if one]
        if len(lines) < 2 or not one_way:
            continue
        one_way = shapely.union_all(one_way)
        both = shapely.union_all(lines)
        # closing: what lies between two lines up to MEDIAN_MAX_M apart
        gap = both.buffer(MEDIAN_MAX_M / 2).buffer(-MEDIAN_MAX_M / 2 + 0.01)
        if ground is None:
            ground = _drawn(roads, table, FOOT_TRAILS)
        tree = shapely.STRtree([g for g, _h in ground])
        near = [ground[int(i)] for i in tree.query(gap.buffer(10.0))]
        bare = gap.difference(shapely.union_all([g.buffer(h) for g, h in near]))
        under = gap.difference(shapely.union_all(
            [g.buffer(max(0.1, h - MEDIAN_UNDER_M)) for g, h in near]))
        for p in getattr(bare, "geoms", [bare]):
            if p.geom_type != "Polygon" or p.is_empty:
                continue
            core = p.buffer(-MEDIAN_MIN_M / 2)              # slivers along one line go
            if core.is_empty or core.length / 2 < MEDIAN_MIN_LEN_M:
                continue
            p = core.buffer(MEDIAN_MIN_M / 2 + 0.05).intersection(p)
            if p.distance(one_way) > MEDIAN_BESIDE_M:       # the inside of a street's bend
                continue
            out.append((p, p.buffer(MEDIAN_UNDER_M).intersection(under)))
    return out


def planted_median(areas: list, area, ndvi=None, chm=None) -> np.ndarray:
    """The cells of the medians to paint as planted ground. A median on which
    the satellite (`ndvi`) and the lidar (`chm`, m), both on the grid, show
    plants on less than MEDIAN_PLANTED of its cells is paved; without either
    it counts as planted."""
    from rasterio.features import rasterize
    out = np.zeros(area.shape, bool)
    plant = None
    if ndvi is not None:
        plant = np.nan_to_num(np.asarray(ndvi, "float32"), nan=-1.0) >= MEDIAN_NDVI
    if chm is not None:
        tall = np.nan_to_num(np.asarray(chm, "float32"), nan=0.0) >= MEDIAN_PLANT_M
        plant = tall if plant is None else plant | tall
    for p, wide in areas:
        def cells(g, touched):
            return rasterize([(g, 1)], out_shape=area.shape, transform=area.transform,
                             all_touched=touched, dtype="uint8").astype(bool)
        if plant is not None:
            c = cells(p, True)
            if not c.any() or plant[c].mean() < MEDIAN_PLANTED:
                continue
        if not wide.is_empty:
            out |= cells(wide, False)
    return out


def street_ground(reg: dict, roads, output: dict | None, area) -> None:
    """What the town's ground needs of the streets, into `reg`: `medians`
    (median_areas). Nothing without output.town_green."""
    from .towngreen import town_settings
    if town_settings(output or {}) is None or roads is None:
        return
    reg["medians"] = median_areas(roads, (output or {}).get("road_stripes"))
