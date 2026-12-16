"""The bundle's satellite photo at some places only.

A 20 km map's photo is 20,480 pixels a side: whole, it takes 1.3 GB, and three
times that while a PNG reader unpacks it. A rule that looks along one road or at
some trees needs a few per cent of it. PhotoTiles reads the file once from top to
bottom in strips and keeps only the tiles that hold a place it was asked for.
"""
from __future__ import annotations

import os
import warnings

import numpy as np

TILE = 256


class PhotoTiles:
    """The tiles of an RGB image around pixel places (row, col), each with
    `margin` pixels round it. Places outside the kept tiles read as black."""

    def __init__(self, path: str, row, col, margin: int = 0):
        import rasterio
        from rasterio.windows import Window
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")              # a PNG has no map position
            ds = rasterio.open(path)
        with ds:
            self.shape = (ds.height, ds.width, 3)
            nr, nc = -(-ds.height // TILE), -(-ds.width // TILE)
            self.index = np.full((nr, nc), -1, "int32")
            want = np.zeros((nr, nc), bool)
            row, col = (np.asarray(v, "float64").ravel() for v in (row, col))
            for dr in (-margin, margin):
                for dc in (-margin, margin):
                    r, c = np.floor((row + dr) / TILE).astype(int), np.floor((col + dc) / TILE).astype(int)
                    ok = (r >= 0) & (r < nr) & (c >= 0) & (c < nc)
                    want[r[ok], c[ok]] = True
            self.index[want] = np.arange(int(want.sum()))
            self.tiles = np.zeros((int(want.sum()), TILE, TILE, 3), "uint8")
            bands = [1, 2, 3] if ds.count >= 3 else [1, 1, 1]
            for i in np.flatnonzero(want.any(1)):
                h = min(TILE, ds.height - i * TILE)
                a = np.moveaxis(ds.read(bands, window=Window(0, i * TILE, ds.width, h)), 0, -1)
                for j in np.flatnonzero(want[i]):
                    t = a[:, j * TILE:(j + 1) * TILE]
                    self.tiles[self.index[i, j], :t.shape[0], :t.shape[1]] = t

    def pixels(self, r, c) -> np.ndarray:
        """Whole pixels (..., 3) as uint8; past the image's edge its last pixel."""
        r = np.clip(r, 0, self.shape[0] - 1)
        c = np.clip(c, 0, self.shape[1] - 1)
        k = self.index[r // TILE, c // TILE]
        if not len(self.tiles):
            return np.zeros((*np.shape(k), 3), "uint8")
        out = self.tiles[np.maximum(k, 0), r % TILE, c % TILE]
        return np.where((k >= 0)[..., None], out, 0).astype("uint8")

    def sample(self, row, col) -> np.ndarray:
        """Colours (..., 3) between the pixels around each place, float32."""
        row = np.clip(row, 0, self.shape[0] - 1)
        col = np.clip(col, 0, self.shape[1] - 1)
        r, c = np.floor(row).astype(int), np.floor(col).astype(int)
        fr, fc = ((row - r)[..., None].astype("float32"), (col - c)[..., None].astype("float32"))
        top = self.pixels(r, c) * (1 - fc) + self.pixels(r, c + 1) * fc
        low = self.pixels(r + 1, c) * (1 - fc) + self.pixels(r + 1, c + 1) * fc
        return top * (1 - fr) + low * fr


def bundle_photo(bundle: str) -> str | None:
    """The bundle's photo: the one kept from before a season shift, else the map."""
    from .season import PHOTO
    for name in (PHOTO, "satellite_map.png"):
        path = os.path.join(bundle, name)
        if os.path.exists(path):
            return path
    return None


def to_pixels(shape, area):
    """to_px(x, y) -> (row, col), in pixel centres, of an image of the map."""
    left, bottom, right, top = area.bounds
    fx, fy = shape[1] / (right - left), shape[0] / (top - bottom)
    return lambda x, y: ((top - np.asarray(y)) * fy - 0.5, (np.asarray(x) - left) * fx - 0.5)


def photo_at(bundle: str, area, x, y, margin_m: float):
    """(PhotoTiles around the map places x, y, to_px), or (None, None) when the
    bundle has no photo."""
    from . import rio
    path = bundle_photo(bundle)
    if path is None:
        return None, None
    with rio.open_png(path) as im:
        shape = (im.height, im.width)
    to_px = to_pixels(shape, area)
    row, col = to_px(x, y)
    return PhotoTiles(path, row, col, int(np.ceil(margin_m * shape[1] / (area.cols * area.cell_m))) + 2), to_px
