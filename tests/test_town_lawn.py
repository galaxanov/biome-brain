"""Mown lawn in the small parks of a town (towngreen.lawn_parks, town_ground)."""
import numpy as np
from shapely.geometry import box

from biome_brain import towngreen as tg


def test_a_small_park_is_lawn_under_its_trees_and_a_wood_is_not(monkeypatch):
    import geopandas as gpd
    from rasterio.transform import from_origin
    class area:
        shape, transform, crs, cell_m = (100, 100), from_origin(0, 200, 2, 2), "EPSG:26910", 2.0
    g = gpd.GeoDataFrame({"leisure": ["park", "park", "pitch"]},
                         geometry=[box(20, 20, 60, 60), box(70, 0, 200, 200), box(0, 100, 20, 120)],
                         crs="EPSG:26910")
    monkeypatch.setattr(tg, "_read_vectors", lambda *a, **k: [("leisure", g)])
    town = np.zeros((100, 100), bool)
    town[:, :40] = True
    lawn = tg.lawn_parks({"path": "x"}, area, town)
    assert lawn.sum() == 400                                     # the square, not the 26,000 m2 wood
    chm = np.zeros((100, 100), "float32")
    chm[75:85, 12:20] = 12.0                                     # a tree in the park
    paved = np.zeros((100, 100), bool)
    paved[72:74, 10:30] = True                                   # a shopping quarter drawn across it
    out = tg.town_ground(town, chm=chm, ndvi=np.zeros((100, 100), "float32"), paved=paved, lawn=lawn)
    green = out[tg.TOWN_SURFACES["green"]]
    assert (green & lawn).sum() == 400 and not (green & ~lawn).any()
    assert tg.lawn_parks(None, area, town) is None
