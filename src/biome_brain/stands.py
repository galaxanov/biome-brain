"""Bushes on the shrub stands a lidar canopy shows, for open ground.

Grass and dune ground used to get its bushes on an even jittered grid (one
every 16 m on grass): from a distance an even polka-dot pattern. The real
Point Sur terrace and hills carry low clumps, clustered 5-20 m apart with
wide empty ground between (5 km test window: 14,172 stands of 4 m2 or more,
0.5-5 m tall, in the grass biomes). With a lidar canopy-height raster
(sources.canopy, lidar.canopy_height) the bushes go on those stands instead:

  * a stand is a patch of canopy STAND_MIN_HEIGHT_M up to STAND_MAX_HEIGHT_M
    tall (8-connected, at the raster's own 1 m), inside the open ground, of
    STAND_MIN_M2 or more; taller canopy is trees (the lone-tree step), and
    STAND_TREE_CLEAR_M around it is the skirt of their crowns, not shrub;
  * every stand gets a bush at its top (the highest smoothed canopy), and a
    bigger one more at its other canopy maxima (no two within STAND_GAP_M):
    ceil(sqrt(area / STAND_M2_PER_BUSH)) in all, so a 25 m2 clump gets 1, a
    150 m2 stand 3, a 900 m2 one 6 and a 5 ha shrub mat on the rock 46;
  * its size and model follow the canopy height at the spot (stand_look);
  * under a bush budget the big stands keep their top first, then the other
    stands theirs, and only then a stand gets a second spot (stand_priority).

The raster is read in strips with a margin and the stands are joined across
the strip seams, so a 20 km map is never held at 1 m whole.
"""

from __future__ import annotations

import numpy as np

STAND_MIN_HEIGHT_M = 0.5       # lower is grass and tussock: clutter, not bushes
STAND_MAX_HEIGHT_M = 5.0       # this tall is a tree (bundle_trees.LONE_MIN_HEIGHT_M)
STAND_MIN_M2 = 4.0             # smaller patches are noise at 1 m
STAND_M2_PER_BUSH = 25.0       # bushes in a stand: ceil(sqrt(area / this))
STAND_GAP_M = 5.0              # canopy maxima of one stand at least this far apart
STAND_SMOOTH_M = 1.0           # the canopy is smoothed this much before the maxima
STAND_TREE_CLEAR_M = 2.0       # the skirt of a tree crown is not a shrub stand
STAND_STRIP_ROWS = 1024
# Size and model by the canopy height at the spot: low clumps (under
# STAND_LOW_M) take the small rose and raspberry, waist to head high the small
# willow, and from STAND_BIG_M the big mounded willow of the scrub hills. The
# scale runs over STAND_SCALE from STAND_MIN_HEIGHT_M to STAND_FULL_M
# (STAND_BIG_SCALE for the mound, which is several times wider at scale 1),
# times a random STAND_JITTER: the canopy comes in 0.5 m steps, and without it
# every low clump would be the same bush at the same size.
STAND_LOW_M = 1.0
STAND_BIG_M = 2.0
STAND_FULL_M = 2.5
STAND_SCALE = (0.85, 1.3)
STAND_BIG_SCALE = (0.5, 0.8)
STAND_JITTER = (0.85, 1.15)
STAND_LOW_LOOKS = (("PLACEHOLDER_BUSH_B", 0.6), ("PLACEHOLDER_BUSH_C", 0.4))
# Thinning under a bush budget (stand_priority): every stand of STAND_KEEP_M2
# or more keeps its top, then the other stands' tops, then the stands' other
# spots by rank; within each the bigger stands go first more often (weight the
# root of the area).
STAND_KEEP_M2 = 1000.0
_TIER = 1000.0                 # keys of one tier lie within (-_TIER, 0]


def _stand_scale(h):
    """Scale before the jitter, by the canopy height `h` (metres, array)."""
    t = np.clip((h - STAND_MIN_HEIGHT_M) / (STAND_FULL_M - STAND_MIN_HEIGHT_M), 0.0, 1.0)
    scale = STAND_SCALE[0] + t * (STAND_SCALE[1] - STAND_SCALE[0])
    tb = np.clip((h - STAND_BIG_M) / (STAND_MAX_HEIGHT_M - STAND_BIG_M), 0.0, 1.0)
    return np.where(h >= STAND_BIG_M,
                    STAND_BIG_SCALE[0] + tb * (STAND_BIG_SCALE[1] - STAND_BIG_SCALE[0]), scale)


def stand_look(height_m, rng):
    """(prefab keys, scales) for bushes on stands this tall (metres)."""
    h = np.asarray(height_m, "float64")
    keys = np.where(h >= STAND_BIG_M, "PLACEHOLDER_CHAPARRAL_A",
                    np.where(h >= STAND_LOW_M, "PLACEHOLDER_BUSH_A", ""))
    low = keys == ""
    if low.any():
        names = [k for k, _ in STAND_LOW_LOOKS]
        share = np.array([w for _, w in STAND_LOW_LOOKS], "float64")
        keys = keys.astype(object)
        keys[low] = np.array(names, object)[rng.choice(len(names), int(low.sum()),
                                                       p=share / share.sum())]
    scale = _stand_scale(h) * rng.uniform(*STAND_JITTER, len(h))
    return [str(k) for k in keys], np.round(scale, 2)


def _mark_cells(out, hit, tr, tc):
    """out[terrain cell] |= any(hit) over the raster pixels in it; `tr` (per
    pixel row) and `tc` (per pixel column) never decrease."""
    if not hit.any():
        return
    rs = np.r_[0, np.nonzero(np.diff(tr))[0] + 1]
    cs = np.r_[0, np.nonzero(np.diff(tc))[0] + 1]
    any_r = np.logical_or.reduceat(hit, rs, axis=0)
    any_rc = np.logical_or.reduceat(any_r, cs, axis=1)
    out[np.ix_(tr[rs], tc[cs])] |= any_rc


def stand_bushes(n_area):
    """Bushes a stand of `n_area` m2 takes (array in, array out)."""
    a = np.asarray(n_area, "float64")
    return np.maximum(1, np.ceil(np.sqrt(a / STAND_M2_PER_BUSH) - 1e-9)).astype(int)


def _empty_spots():
    return {k: np.zeros(0, d) for k, d in (("x", "f8"), ("z", "f8"), ("height", "f4"),
                                           ("stand", "i8"), ("rank", "i8"), ("stand_m2", "f4"))}


def shrub_stand_spots(chm_path: str, area, ground, *, strip_rows: int = STAND_STRIP_ROWS):
    """Bush spots on the shrub stands of a lidar canopy raster (lidar.canopy_height:
    uint8 half metres, 255 unsurveyed, in the CRS of `area`) inside `ground`
    (bool, on the terrain grid of `area`). Returns (spots, seen):

      spots: dict of arrays x, z (local metres from the SW corner), height (m,
             the canopy top at the spot), stand (stand number), rank (0 = the
             stand's top, then its other maxima, highest first), stand_m2;
      seen:  bool on the terrain grid, cells the raster surveys (the rest of
             `ground` has no lidar: the caller falls back to the grid there).
    """
    import rasterio
    from rasterio.windows import Window
    from scipy import ndimage, sparse
    from scipy.sparse.csgraph import connected_components
    from .lidar import CHM_NODATA, CHM_STEP_M

    left, top = area.transform.c, area.transform.f
    cell = float(area.cell_m)
    right, bottom = left + area.cols * cell, top - area.rows * cell
    seen_t = np.zeros(area.shape, bool)
    lo = int(np.ceil(STAND_MIN_HEIGHT_M / CHM_STEP_M - 1e-9))
    hi = int(np.ceil(STAND_MAX_HEIGHT_M / CHM_STEP_M - 1e-9))
    tops, cands, seams = [], [], []          # per strip
    areas = []                               # stand area (px) per global label
    n_lab = 0
    prev_last = None
    with rasterio.open(chm_path) as ds:
        if ds.crs is not None and area.crs is not None and ds.crs != area.crs:
            # lidar.canopy_height writes the map's own CRS; another one would put
            # the bushes in the wrong place, so the grid is used instead
            print(f"  note: canopy raster {chm_path} is in {ds.crs}, the map in "
                  f"{area.crs}: open-ground bushes stay on the grid")
            return _empty_spots(), seen_t
        t = ds.transform
        res = abs(t.a)
        col0 = int(np.floor((left - t.c) / res + 1e-6))
        col1 = int(np.ceil((right - t.c) / res - 1e-6))
        row0 = int(np.floor((t.f - top) / res + 1e-6))
        row1 = int(np.ceil((t.f - bottom) / res - 1e-6))
        rad = max(1, int(round(STAND_GAP_M / res)))
        side = 2 * rad + 1
        yy, xx = np.ogrid[-rad:rad + 1, -rad:rad + 1]
        disc = yy * yy + xx * xx <= rad * rad
        bits = int(np.ceil(np.log2(side)))
        m = 1 << bits
        tie = np.random.default_rng(0).permutation(m * m).astype("int64")
        cr = max(1, int(round(STAND_TREE_CLEAR_M / res)))
        yy, xx = np.ogrid[-cr:cr + 1, -cr:cr + 1]
        clear = yy * yy + xx * xx <= cr * cr
        halo = rad + cr + int(np.ceil(4 * STAND_SMOOTH_M / res)) + 1
        # terrain cell of each raster column (whole strip rows share it)
        xc = t.c + (np.arange(col0, col1) + 0.5) * res
        tc = np.floor((xc - left) / cell).astype(int)
        col_in = (tc >= 0) & (tc < area.cols)
        tc = tc.clip(0, area.cols - 1)
        min_px = STAND_MIN_M2 / (res * res)
        for r0 in range(row0, row1, strip_rows):
            r1 = min(r0 + strip_rows, row1)
            a0, a1 = r0 - halo, r1 + halo
            a = ds.read(1, window=Window(col0, a0, col1 - col0, a1 - a0),
                        boundless=True, fill_value=CHM_NODATA)
            yc = t.f - (np.arange(a0, a1) + 0.5) * res
            tr = np.floor((top - yc) / cell).astype(int)
            row_in = (tr >= 0) & (tr < area.rows)
            tr = tr.clip(0, area.rows - 1)
            seen = a != CHM_NODATA
            inside = row_in[:, None] & col_in[None, :]
            og = ground[tr[:, None], tc[None, :]] & inside
            core = slice(halo, halo + (r1 - r0))
            _mark_cells(seen_t, seen[core] & inside[core], tr[core], tc)
            shrub = seen & (a >= lo) & (a < hi) & og
            tall = seen & (a >= hi)
            if tall.any():
                shrub &= ~ndimage.binary_dilation(tall, clear)
            h = np.where(seen & (a < hi), a, 0).astype("float32") * CHM_STEP_M
            hs = ndimage.gaussian_filter(h, STAND_SMOOTH_M / res)
            key = (np.rint(hs * 64).astype("int64") << (2 * bits)) | tie[
                (np.arange(a0, a1) % m)[:, None] * m + (np.arange(col0, col1) % m)[None, :]]
            key = np.where(shrub, key, -1)
            peak = (key == ndimage.maximum_filter(key, footprint=disc)) & shrub
            top_h = ndimage.maximum_filter(h, size=3)
            # stands of this strip's core rows, numbered after the last strip's
            lab, n = ndimage.label(shrub[core], structure=np.ones((3, 3), bool))
            if n:
                lab = np.where(lab > 0, lab + n_lab, 0)
                areas.append(np.bincount(lab.ravel(), minlength=n_lab + n + 1)[n_lab + 1:])
                kc, hc = key[core], top_h[core]
                rr, cc = np.nonzero(lab)
                ll = lab[rr, cc]
                kk = kc[rr, cc]
                o = np.lexsort((-kk, ll))
                first = np.r_[True, ll[o][1:] != ll[o][:-1]]
                i = o[first]
                tops.append((ll[i], kk[i], rr[i] + r0, cc[i] + col0, hc[rr[i], cc[i]]))
                pr, pc = np.nonzero(peak[core])
                cands.append((lab[pr, pc], kc[pr, pc], pr + r0, pc + col0, hc[pr, pc]))
                if prev_last is not None:
                    first_row = lab[0]
                    for d in (-1, 0, 1):
                        p = prev_last[max(0, -d):len(prev_last) - max(0, d)]
                        q = first_row[max(0, d):len(first_row) - max(0, -d)]
                        both = (p > 0) & (q > 0)
                        if both.any():
                            seams.append(np.stack([p[both], q[both]]))
                prev_last = lab[-1].copy()
                n_lab += n
            else:
                prev_last = np.zeros(col1 - col0, "int64")
    if not n_lab:
        return _empty_spots(), seen_t
    # join the stands across strip seams
    if seams:
        e = np.concatenate(seams, axis=1) - 1
        g = sparse.coo_matrix((np.ones(e.shape[1]), (e[0], e[1])), shape=(n_lab, n_lab))
        _n, root = connected_components(g, directed=False)
    else:
        root = np.arange(n_lab)
    px = np.bincount(root, weights=np.concatenate(areas).astype("float64"))
    big = px >= min_px - 1e-9
    stand_m2 = px * res * res

    def cat(parts):
        return [np.concatenate(c) for c in zip(*parts)]

    tl, tk, trr, tcc, th = cat(tops)
    tl = root[tl - 1]
    o = np.lexsort((-tk, tl))
    first = np.r_[True, tl[o][1:] != tl[o][:-1]]
    i = o[first]                                     # each stand's top
    top_of = {"r": np.zeros(len(px), "int64"), "c": np.zeros(len(px), "int64")}
    top_of["r"][tl[i]], top_of["c"][tl[i]] = trr[i], tcc[i]
    cl, ck, crr, ccc, ch = cat(cands)
    cl = root[cl - 1]
    # extra maxima: not the top itself, STAND_GAP_M clear of it, highest first
    far = np.hypot(crr - top_of["r"][cl], ccc - top_of["c"][cl]) * res >= STAND_GAP_M - 1e-6
    keep = far & big[cl]
    cl, ck, crr, ccc, ch = cl[keep], ck[keep], crr[keep], ccc[keep], ch[keep]
    o = np.lexsort((-ck, cl))
    cl, crr, ccc, ch = cl[o], crr[o], ccc[o], ch[o]
    start = np.r_[0, np.nonzero(cl[1:] != cl[:-1])[0] + 1] if len(cl) else np.zeros(0, int)
    rank = np.arange(len(cl)) - np.repeat(start, np.diff(np.r_[start, len(cl)])) + 1
    extra = rank < stand_bushes(stand_m2[cl])
    sel = tl[i][big[tl[i]]]
    ti = i[big[tl[i]]]
    stand = np.r_[sel, cl[extra]]
    rows = np.r_[trr[ti], crr[extra]]
    cols = np.r_[tcc[ti], ccc[extra]]
    hgt = np.r_[th[ti], ch[extra]].astype("float32")
    rk = np.r_[np.zeros(len(sel), "int64"), rank[extra]]
    x = t.c + (cols + 0.5) * res - left
    z = t.f - (rows + 0.5) * res - bottom
    ok = (x >= 0) & (x < right - left) & (z >= 0) & (z < top - bottom)
    return ({"x": x[ok], "z": z[ok], "height": hgt[ok], "stand": stand[ok],
             "rank": rk[ok], "stand_m2": stand_m2[stand[ok]].astype("float32")}, seen_t)


def stand_priority(rank, stand_m2, rng, first=None):
    """A key per spot for thinning under a bush budget: keep the largest keys.
    In tiers, each wholly before the next: the spots in `first` (bool; the
    caller's must-keeps), the tops of the stands of STAND_KEEP_M2 or more, the
    other stands' tops, then the stands' other spots, rank 1 of every stand
    before rank 2. Within a tier a weighted random order (Efraimidis-Spirakis,
    the weight the root of the stand's area): when the budget is short of one
    bush per stand, every big shrub mass keeps its top, and the bigger clumps
    keep theirs more often than the 4 m2 specks."""
    rank = np.asarray(rank, "int64")
    m2 = np.maximum(np.asarray(stand_m2, "float64"), 1.0)
    tier = np.where(rank > 0, 2 + rank, np.where(m2 >= STAND_KEEP_M2, 1, 2))
    if first is not None:
        tier = np.where(first, 0, tier)
    u = np.maximum(rng.random(len(rank)), 1e-300)
    key = np.maximum(np.log(u) / np.sqrt(m2), -_TIER + 1.0)
    return key - _TIER * tier
