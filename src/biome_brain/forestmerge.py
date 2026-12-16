"""Merge the vegetation polygons into the forest generator areas on a raster.

Doing this with polygon buffers and unions took hours on a 20 km map (one
forest of one type is a single huge polygon, intersected again and again). On a
grid each step is one pass over the cells: close the narrow gaps, fold small
tree patches into the forest around them, fill small clearings, add the groves
the lidar sees outside the mapped forest, cut out water, trace the outlines.
Only the roads are cut from the outlines themselves, so trees reach the verge
without a cell of slack."""

from __future__ import annotations

import numpy as np

# The vegetation polygons are traced from a 1 or 2 m raster and the outlines are
# simplified by 2 m, so a 2 m grid loses nothing.
CELL_M = 2.0
FOLD_ROUNDS = 4          # a sliver of a sliver reaches the big forest in a few


def merge_forests(veg, bounds, *, class_scale: dict, tree_types, fold_m2: float,
                  min_area_m2: float, min_clearing_m2: float, simplify_m: float = 2.0,
                  clear=None, riparian=None, roads=None,
                  riparian_biome: str = "valley_foothill_riparian",
                  cell_m: float = CELL_M, groves=None, grove_min_m2: float = 1000.0,
                  grove_share: list | None = None, low=None, low_types=(),
                  low_type: str = "low_oak", low_min_m2: float = 4000.0) -> list:
    """Forest generator areas as (forest_type, density_class, class share, biome,
    polygon), polygons without holes, sorted by forest type.

    `veg` has forest_type, density_class and biome columns; it, `clear` (water),
    `riparian` (bank trees, replacing what grew there) and `roads` are all in
    the metric CRS of `bounds`. Tree patches under fold_m2 take the type of the
    bigger tree patch they touch, clearings under min_clearing_m2 are filled,
    patches under min_area_m2 are dropped. class_share is the piece's mean
    class_scale over the ground it came from.

    `groves` is real tree cover (a bool grid on the merge grid, row 0 north:
    enfusion.canopy_mask). Where it lies outside the tree forests, on scrub or
    open ground, in patches of grove_min_m2 or more, it becomes forest too
    (_add_groves); smaller patches are left to the lone trees. `grove_share`,
    a list, gets the share of each returned piece that came from groves.

    `low` (a bool grid like `groves`, enfusion.low_canopy) is ground without tall
    crowns: there the forests of `low_types` (the conifers) become `low_type`.
    Where the two meet, a patch of either under low_min_m2 goes to the other."""
    from rasterio.transform import from_origin

    left, bottom, right, top = bounds
    cols = int(np.ceil((right - left) / cell_m - 1e-6))
    rows = int(np.ceil((top - bottom) / cell_m - 1e-6))
    grid = ((rows, cols), from_origin(left, bottom + rows * cell_m, cell_m, cell_m))
    cell_m2 = cell_m * cell_m

    src = _source_rows(veg)                       # (forest_type, dc, biome, geometry)
    names = sorted({r[0] for r in src} | ({"riparian"} if _some(riparian) else set()))
    if groves is not None and (groves.shape != (rows, cols) or not groves.any()):
        groves = None
    if not names and groves is None:
        return []
    biomes = sorted({r[2] for r in src} | {riparian_biome})
    code = {n: i + 1 for i, n in enumerate(names)}
    biome_code = {b: i + 1 for i, b in enumerate(biomes)}
    src.sort(key=lambda r: code[r[0]])
    # three grids: forest type, and the source's density class + 1 and biome
    types = _burn([(r[3], code[r[0]]) for r in src], grid)
    dcs = _burn([(r[3], r[1] + 1) for r in src], grid)
    bio = _burn([(r[3], biome_code[r[2]]) for r in src], grid)

    for c in code.values():                       # one-cell gaps within a type
        types[_close_one_cell(types == c) & (types == 0)] = c
    _fold_small(types, [code[n] for n in names if n in tree_types and n != "riparian"],
                fold_m2 / cell_m2)
    _fill_clearings(types, min_clearing_m2 / cell_m2)
    grove = None
    if groves is not None:
        grove = _add_groves(types, dcs, bio, groves, src, code, biomes, biome_code,
                            tree_types, grove_min_m2 / cell_m2)
        names = sorted(code, key=code.get)
        if grove.any():                           # a grove one cell from its forest joins it
            for c in code.values():
                types[_close_one_cell(types == c) & (types == 0)] = c
            _fill_clearings(types, min_clearing_m2 / cell_m2)
        else:
            grove = None

    if low is not None and low.shape == (rows, cols):
        if _split_low(types, low, [code[n] for n in low_types if n in code],
                      max(code.values()) + 1, low_min_m2 / cell_m2):
            code[low_type] = max(code.values()) + 1
            names = sorted(code, key=code.get)

    water = _burn([(clear, 1)], grid, all_touched=True) > 0 if _some(clear) else None
    if water is not None:
        types[water] = 0
    if _some(riparian):
        strip = _burn([(riparian, 1)], grid) > 0
        if water is not None:
            strip &= ~water
        types[strip] = code["riparian"]
        dcs[strip] = 3 + 1
        bio[strip] = biome_code[riparian_biome]
        if grove is not None:
            grove &= ~strip                       # bank trees, as along any creek
    del water

    pieces = []                                   # (forest_type, polygon)
    for name in names:
        for poly in _trace(types == code[name], grid, min_area_m2 / cell_m2, simplify_m):
            pieces += [(name, p) for p in _hole_free(poly, min_clearing_m2)
                       if p.area >= min_clearing_m2]
    del types
    if not pieces:
        return []
    if cols * cell_m > right - left + 1e-6 or rows * cell_m > top - bottom + 1e-6:
        pieces = _clip(pieces, bounds)
    cuts = [g for g in (clear, roads) if _some(g)]
    if cuts:
        # last, or closing the gaps and simplifying would put trees on the road,
        # and filling small clearings would plant a short stretch of water
        pieces = _cut_out(pieces, cuts, min_clearing_m2)

    # each piece's density class and biome, from the source cells inside it
    ids = _burn([(p, i + 1) for i, (_, p) in enumerate(pieces)], grid, dtype="int32")
    has = (ids > 0) & (dcs > 0)
    key = ids[has].astype("int64") * 256
    n = (len(pieces) + 1) * 256
    by_dc = np.bincount(key + dcs[has], minlength=n).reshape(-1, 256)
    by_bio = np.bincount(key + bio[has], minlength=n).reshape(-1, 256)
    scale = np.array([0.0] + [class_scale.get(v - 1, 0.75) for v in range(1, 256)])
    from_grove = (np.bincount(ids[grove & has], minlength=len(pieces) + 1)
                  if grove is not None else np.zeros(len(pieces) + 1))
    out = []
    for i, (name, p) in enumerate(pieces, start=1):
        w = by_dc[i].sum()
        if w == 0:
            continue
        out.append((name, int(by_dc[i].argmax()) - 1, float(by_dc[i] @ scale / w),
                    biomes[int(by_bio[i].argmax()) - 1], p))
        if grove_share is not None:
            grove_share.append(float(from_grove[i]) / float(w))
    return out


def _add_groves(types, dcs, bio, groves, src, code, biomes, biome_code, tree_types,
                min_cells: float) -> np.ndarray:
    """Turn real tree cover outside the tree forests into forest. Each patch of
    `groves` cells of min_cells or more that is not tree forest already (scrub
    and open ground: tree cover wins over scrub) takes the forest type and
    biome of the tree forest it shares the most edge with, touching or one cell
    apart, so the two trace as one area. The type is the one that forest's
    biome has in the vegetation map, not the one a small patch was folded into
    (_fold_small): a grove beside an oak patch that is planted with the
    redwoods around it is an oak grove, not more redwood. A patch that touches
    none becomes the map's most widespread broadleaf (deciduous) biome, or its
    most widespread tree type when it has no broadleaf. Changes types, dcs and bio in place,
    adds what is new to code, biomes and biome_code, and returns the grove
    cells."""
    from scipy import ndimage
    tree_codes = [c for n, c in code.items() if n in tree_types]
    lab, n = ndimage.label(groves & ~np.isin(types, tree_codes))
    if n:
        keep = np.bincount(lab.ravel(), minlength=n + 1) >= min_cells
        keep[0] = False
        # number the groves 1..n: the tables below are sized by them, not by
        # every clump of tree cover (100,000 on a 20 km map)
        lab = (np.cumsum(keep) * keep).astype("int32")[lab]
        n = int(keep.sum())
    grove = lab > 0
    if not grove.any():
        return grove

    # the stand-alone grove: the biggest biome of the broadleaf type
    cells = np.bincount(bio.ravel(), minlength=len(biomes) + 1)
    of_type = {}
    for ft, _, b, _ in src:
        if ft in tree_types:
            of_type[ft] = max(of_type.get(ft, b), b, key=lambda k: cells[biome_code[k]])
    if "deciduous" in of_type:
        alone = "deciduous"
    elif of_type:
        alone = max(of_type, key=lambda t: cells[biome_code[of_type[t]]])
    else:
        alone = "deciduous"                       # a map of scrub and grass only
    alone_biome = of_type.get(alone, "-")
    if alone not in code:
        code[alone] = max(code.values(), default=0) + 1
    if alone_biome not in biome_code:
        biomes.append(alone_biome)
        biome_code[alone_biome] = len(biomes)

    # the forest type each biome has in the vegetation map (0: not a tree biome)
    own = np.zeros(256, "int64")
    for ft, _, b, _ in src:
        if ft in tree_types:
            own[biome_code[b]] = code[ft]
    # (grove, forest type, biome) of every edge shared with a tree forest
    rows, cols = types.shape
    keys = []
    for dr, dc in ((0, 1), (1, 0), (0, 2), (2, 0)):
        for a, b in ((np.s_[:rows - dr, :cols - dc], np.s_[dr:, dc:]),
                     (np.s_[dr:, dc:], np.s_[:rows - dr, :cols - dc])):
            sel = (lab[a] > 0) & (lab[b] == 0) & np.isin(types[b], tree_codes)
            there = types[b][sel].astype("int64")
            kind = own[bio[b][sel]]
            keys.append(lab[a][sel].astype("int64") * 65536
                        + np.where(kind > 0, kind, there) * 256 + bio[b][sel])
    key, shared = np.unique(np.concatenate(keys), return_counts=True)
    new_type = np.full(n + 1, code[alone], "uint8")
    new_bio = np.full(n + 1, biome_code[alone_biome], "uint8")
    if len(key):
        g, t, b = key // 65536, (key // 256) % 256, key % 256
        by_type = np.zeros((n + 1, 256), "int64")
        np.add.at(by_type, (g, t), shared)
        best = by_type.argmax(1)
        touching = by_type.max(1) > 0
        new_type[touching] = best[touching]
        mine = (t == best[g]) & (b > 0)            # its biome: the longest edge of that type
        order = np.lexsort((-shared[mine], g[mine]))
        first = np.unique(g[mine][order], return_index=True)[1]
        new_bio[g[mine][order][first]] = b[mine][order][first]
    types[grove] = new_type[lab[grove]]
    bio[grove] = new_bio[lab[grove]]
    dcs[grove] = 3 + 1
    return grove


def _split_low(types, low, tall_codes, low_code: int, min_cells: float) -> bool:
    """Give the `tall_codes` forests the code low_code where `low`, in patches of
    min_cells or more: a smaller low patch inside tall forest stays tall, and a
    smaller tall patch left beside low forest becomes low. A forest that is low
    (or tall) as a whole stays so, however small. Changes `types` in place; True
    when any of it became low."""
    from scipy import ndimage
    near = np.ones((3, 3), bool)
    for of_low in (True, False):
        for c in tall_codes:
            mine = (types == c) & low if of_low else types == c
            rest = (types == c) & ~low if of_low else types == low_code
            lab, n = ndimage.label(mine)
            if not n:
                continue
            small = np.bincount(lab.ravel(), minlength=n + 1) < min_cells
            touches = np.zeros(n + 1, bool)
            touches[np.unique(lab[ndimage.binary_dilation(rest, near)])] = True
            swap = small & touches
            swap[0] = False
            if of_low:
                swap = ~swap                      # every low patch but the small ones
                swap[0] = False
            types[swap[lab]] = low_code
    return bool((types == low_code).any())


def _some(geom) -> bool:
    return geom is not None and not geom.is_empty


def _source_rows(veg) -> list:
    if veg is None or not len(veg) or "forest_type" not in veg.columns:
        return []
    out = []
    n = len(veg)
    for geom, ft, dc, biome in zip(
            veg.geometry, veg["forest_type"].fillna(""),
            veg["density_class"] if "density_class" in veg.columns else [0] * n,
            veg["biome"].fillna("-") if "biome" in veg.columns else ["-"] * n):
        if geom is None or geom.is_empty or not str(ft):
            continue
        out.append((str(ft), int(dc) if dc is not None and dc == dc else 0, str(biome), geom))
    return out


def _split(geom, limit: int = 2000):
    """A geometry as polygons of at most `limit` points each: the rasterizer
    checks every edge on every row, so one huge polygon is very slow."""
    import shapely
    from shapely.geometry import box
    from .export import _polygon_parts
    todo = [geom if geom.is_valid else shapely.make_valid(geom)]
    while todo:
        g = todo.pop()
        x0, y0, x1, y1 = g.bounds
        if shapely.get_num_coordinates(g) <= limit or max(x1 - x0, y1 - y0) < 8:
            yield from _polygon_parts(g)
            continue
        if x1 - x0 >= y1 - y0:
            mx = (x0 + x1) / 2
            halves = ((x0, y0, mx, y1), (mx, y0, x1, y1))
        else:
            my = (y0 + y1) / 2
            halves = ((x0, y0, x1, my), (x0, my, x1, y1))
        for half in halves:
            part = g.intersection(box(*half))     # clip_by_rect can raise here
            if not part.is_empty:
                todo.append(part)


def _burn(shapes_values, grid, *, all_touched: bool = False, dtype: str = "uint8"):
    """Rasterize (geometry, value) pairs; later ones win."""
    from rasterio.features import rasterize
    shape, transform = grid
    pairs = [(p, v) for g, v in shapes_values for p in _split(g)]
    if not pairs:
        return np.zeros(shape, dtype)
    return rasterize(pairs, out_shape=shape, transform=transform, fill=0,
                     all_touched=all_touched, dtype=dtype)


def _close_one_cell(mask):
    """Binary closing with a 2x2 square: fills gaps one cell wide."""
    d = np.pad(mask, 1)
    d[1:] |= d[:-1]
    d[:, 1:] |= d[:, :-1]
    d[:-1] &= d[1:]
    d[:, :-1] &= d[:, 1:]
    return d[1:-1, 1:-1]


def _fold_small(types, tree_codes, small_cells: float) -> None:
    """Give each tree patch under small_cells the type of the bigger tree patch
    (of another type) it shares the most edge with, touching or one cell apart.
    Changes `types` in place."""
    from scipy import ndimage
    if small_cells <= 0 or len(tree_codes) < 2:
        return
    rows, cols = types.shape
    for _ in range(FOLD_ROUNDS):
        comp = np.zeros(types.shape, "int32")     # one id per patch, all types
        kind = [np.zeros(1, "uint8")]
        count = 0
        for c in tree_codes:
            lab, n = ndimage.label(types == c)
            comp[lab > 0] = lab[lab > 0] + count
            kind.append(np.full(n, c, "uint8"))
            count += n
        del lab
        if count < 2:
            return
        kind = np.concatenate(kind)
        size = np.bincount(comp.ravel(), minlength=count + 1)
        keys = []
        for dr, dc in ((0, 1), (1, 0), (0, 2), (2, 0)):
            a, b = comp[:rows - dr, :cols - dc], comp[dr:, dc:]
            sel = (a != b) & (a > 0) & (b > 0)
            x, y = a[sel].astype("int64"), b[sel].astype("int64")
            keys += [x * (count + 1) + y, y * (count + 1) + x]
        pair, shared = np.unique(np.concatenate(keys), return_counts=True)
        a, b = pair // (count + 1), pair % (count + 1)
        ok = (kind[a] != kind[b]) & (size[a] < small_cells) & (size[b] > size[a])
        a, b, shared = a[ok], b[ok], shared[ok]
        if not len(a):
            return
        order = np.lexsort((-shared, a))          # per patch, the longest edge first
        first = np.unique(a[order], return_index=True)[1]
        new = kind.copy()
        new[a[order][first]] = kind[b[order][first]]
        types[comp > 0] = new[comp[comp > 0]]


def _fill_clearings(types, max_cells: float) -> None:
    """Give empty patches under max_cells the type around them (a generator
    fills one outline, so a small hole is not worth cutting around)."""
    from scipy import ndimage
    lab, n = ndimage.label(types == 0)
    if not n:
        return
    small = np.bincount(lab.ravel(), minlength=n + 1) < max_cells
    small[0] = False
    r, c = np.nonzero(small[lab])
    del lab
    rows, cols = types.shape
    while len(r):                                 # grow in from the edges
        new = np.zeros(len(r), types.dtype)
        for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            near = types[np.clip(r + dr, 0, rows - 1), np.clip(c + dc, 0, cols - 1)]
            new = np.where(new == 0, near, new)
        done = new > 0
        if not done.any():
            return                                # a map with no vegetation beside it
        types[r[done], c[done]] = new[done]
        r, c = r[~done], c[~done]


def _trace(mask, grid, min_cells: float, simplify_m: float):
    """Outlines (with holes) of the patches of at least min_cells, simplified."""
    from rasterio.features import shapes
    from scipy import ndimage
    from shapely.geometry import shape
    from .export import _polygon_parts
    lab, n = ndimage.label(mask)
    if not n:
        return
    keep = np.bincount(lab.ravel(), minlength=n + 1) >= min_cells
    keep[0] = False
    lab[~keep[lab]] = 0
    for geom, _ in shapes(lab, mask=lab > 0, transform=grid[1]):
        yield from _polygon_parts(shape(geom).simplify(simplify_m))


def _hole_free(poly, min_hole_m2: float, depth: int = 0) -> list:
    """Cut a polygon into pieces with no hole of min_hole_m2 or more, by
    splitting it across its biggest hole until none is left. Smaller holes are
    dropped (filled)."""
    from shapely.geometry import Polygon, box
    holes = [h for h in map(Polygon, poly.interiors) if h.area >= min_hole_m2]
    if not holes or depth > 60:
        return [Polygon(poly.exterior)]
    c = max(holes, key=lambda h: h.area).centroid
    x0, y0, x1, y1 = poly.bounds
    if x1 - x0 >= y1 - y0:          # cut the short way across
        halves = (box(x0 - 1, y0 - 1, c.x, y1 + 1), box(c.x, y0 - 1, x1 + 1, y1 + 1))
    else:
        halves = (box(x0 - 1, y0 - 1, x1 + 1, c.y), box(x0 - 1, c.y, x1 + 1, y1 + 1))
    out = []
    for half in halves:
        g = poly.intersection(half)
        for p in getattr(g, "geoms", [g]):
            if p.geom_type == "Polygon" and p.area > 0:
                out += _hole_free(p, min_hole_m2, depth + 1)
    return out


def _cut_out(pieces, cuts, min_area_m2: float) -> list:
    """Cut water and road corridors out of the outlines. Every hole this leaves
    is cut open, however small: a generator would plant a filled hole, road and
    all."""
    import shapely
    from shapely.strtree import STRtree
    from .export import _polygon_parts
    parts = [part for g in cuts for part in _split(g, limit=200)]
    tree = STRtree(parts)
    out = []
    for name, p in pieces:
        near = tree.query(p, predicate="intersects")
        if not len(near):
            out.append((name, p))
            continue
        rest = p.difference(shapely.union_all([parts[i] for i in near]))
        out += [(name, h) for q in _polygon_parts(rest) for h in _hole_free(q, 1.0)
                if h.area >= min_area_m2]
    return out


def _clip(pieces, bounds) -> list:
    from shapely.geometry import box
    from .export import _polygon_parts
    clip = box(*bounds)
    return [(n, q) for n, p in pieces for q in _polygon_parts(p.intersection(clip))]
