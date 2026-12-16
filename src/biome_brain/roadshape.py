"""The shape of the roads: on their real bench, in smooth curves, on level ground.

OSM draws a road as straight sticks between nodes, a few metres beside the real
one. The game drapes the asphalt on the ground as it is shipped: its road
generators level the terrain in the editor only, a tiled build saves none of it
(the finished 20 km map's tiles equal heightmap.asc in every cell). So each of
these rules runs here, before anything else reads the road lines or the heights:

  snap     the line moves sideways (Kind.snap_m at most) onto the flat strip the
           lidar shows; with no clear strip it stays where it is;
  curve    sticks and kinks become one smooth line: curvature changes gradually,
           no bend under the class's least radius, within a tolerance of the
           snapped line (a bend too tight for its class wins over the tolerance);
  profile  the road's height along that line: limited change of grade, within a
           cut/fill limit of the ground, at a deck's height at a bridge
           (bridges.py) and at the main road's height where it joins one;
  bed      the heightmap is set to that height across the asphalt and a shoulder
           (main roads lean a little into their bends) and blended into the
           hillside beside it. Foot trails get no bed;
  joins    a side road ends at the asphalt edge of the road it meets
           (roadlayer.trim_joins, when roads.layer is written).

Ways that go on as one road are shaped as one line (a chain), so nothing kinks
where OSM starts a new way; the rows stay separate and share their end points.
The shaped lines replace what roads.load_roads returned, so the carve masks, the
road-bed paint, the painted lines, guard rails, fences, objects and bridges all
follow the same curve.

Heights are read the way the game's terrain holds them: heightmap sample i is
the ground at i x cell metres from the map's south-west corner
(Write-TerrainHeights.ps1), not at the raster cell's middle.
"""

from __future__ import annotations

import math
import warnings
from typing import NamedTuple

import numpy as np

from .area import TerrainArea

PARTS = ("snap", "curve", "profile", "bed", "joins")

STEP_M = 2.0                  # stations along a road
OFFSET_STEP_M = 0.5           # candidate positions beside it
POINT_MIN_M = 2.5             # spline points no nearer than this
BEND_POINTS = 0.6             # in a bend, at most this x its radius apart


class Kind(NamedTuple):
    """The rules of one kind of road."""
    snap_m: float             # the farthest the line moves onto the bench
    radius_m: float           # least radius of a bend
    tol_m: float              # the curve stays this near the snapped line
    wave_m: float             # bends shorter than this are noise
    v_wave_m: float           # humps shorter than this are noise
    grade_step: float         # most change of grade per metre
    fill_m: float             # the road's height stays this near the ground
    shoulder_m: float         # level ground past the asphalt
    blend_m: float            # the farthest the bed's blend reaches past it
    cap_m: float              # no cell is cut or filled more
    bank: float               # most sideways lean in a bend
    point_m: float            # spacing of the spline's points


KINDS = {
    "main":  Kind(5.0, 25.0, 1.2, 70.0, 80.0, 0.0015, 2.5, 1.0, 9.0, 4.0, 0.04, 8.0),
    "minor": Kind(4.0, 10.0, 1.2, 36.0, 44.0, 0.004, 2.0, 0.6, 7.0, 3.0, 0.02, 6.0),
    "lane":  Kind(3.0, 6.0, 1.2, 24.0, 30.0, 0.008, 1.5, 0.4, 5.0, 2.0, 0.0, 5.0),
    "track": Kind(3.0, 4.0, 1.2, 18.0, 24.0, 0.012, 1.0, 0.2, 4.0, 1.5, 0.0, 5.0),
    "trail": Kind(0.0, 2.5, 1.2, 14.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 5.0),
}
_KIND_OF = {
    "motorway": "main", "trunk": "main", "primary": "main", "secondary": "main",
    "tertiary": "minor", "unclassified": "minor", "residential": "minor",
    "living_street": "minor", "motorway_link": "minor", "trunk_link": "minor",
    "primary_link": "minor", "secondary_link": "minor", "tertiary_link": "minor",
    "service": "lane", "cycleway": "lane", "track": "track",
}
_RANK = ("motorway", "trunk", "primary", "secondary", "motorway_link", "trunk_link",
         "primary_link", "secondary_link", "tertiary", "tertiary_link", "unclassified",
         "residential", "living_street", "service", "cycleway", "track")

# curve: a hairpin no line of the class's radius fits in is still opened to this
# x half the road's width (under 1.0 the mesh's inner edge folds: bad_segments)
HAIRPIN_HALVES, HAIRPIN_MIN_M = 1.35, 2.0

MAIN_RANK = _RANK.index("secondary")

# snap: what a metre of unevenness across the asphalt is worth against moving
SNAP_FAR = 0.004              # cost of standing off the mapped line, per metre squared
SNAP_TURN = 0.35              # cost of moving sideways, per (metre per metre) squared x STEP_M
SNAP_ALONG_M = 10.0           # the ground is averaged this far along the road
SNAP_MAX_TILT = 0.06          # a bench may lean this much and still be flat
# in a town the flat strip beside a street is yards and drives, and the mapped
# line is good: no snap where this many street corners lie this near
TOWN_CORNERS, TOWN_NEAR_M = 3, 200.0
# and a town street keeps the lidar's own height: it dips flat at each crossing,
# and gates, steps and houses stand at its side (v_wave_m, grade_step, fill_m)
TOWN_PROFILE = (16.0, 0.02, 0.4)
# a closed way this round (perimeter squared over 4 pi x area; a circle is 1) is
# a turning circle: its bends may be as tight as RING_RADIUS of its own radius
RING_ROUND, RING_RADIUS = 1.35, 0.85
# chains: ways that go on as one road
JOIN_M = 0.5                  # way ends this near each other are one node
GO_ON_DEG = 45.0
GO_ON_SAME_DEG = 110.0        # two ways of one class alone at a node: one road with a corner
BEND_IN_M = 20.0              # a side road follows the shift of the road it ends on over this
# ways of a chain alike in these are written as one
ONE_WAY_IF = ("highway", "bridge", "tunnel", "layer", "oneway")
# bed
CUT_RUN = 2.0                 # blend length per metre of height: cut ...
FILL_RUN = 2.5                # ... and fill (the hillside's own slope comes on top)
FOOT_OVER_M = 0.5             # a footprint cell this far past the asphalt is not moved
SEA_CLEAR_M = 0.3             # ground lower than this over the sea is left alone
BANK_PER_CURVE = 3.0          # lean per (1 / radius in metres): 0.04 at 75 m
DECK_CAP_M = 6.0              # a side road that starts at a bridge's end is filled this far to reach it
# the dead end of a lane drawn over an edge (a turnout's loop past the cliff) is cut off
EDGE_GRADE = 0.45             # no lane climbs this: there its line is off the ground it runs on
EDGE_TAIL_M, EDGE_DROP_M, EDGE_SHARE, EDGE_LOOP_M = 60.0, 4.0, 0.6, 40.0
JOIN_RAMP = 0.15             # steepest change of height a side road needs no more room for


def kind_of(highway: str) -> str:
    from .roadlayer import FOOT_TRAILS, base_class, is_unpaved_road
    hw = base_class(highway)
    if hw.startswith("track"):
        return "lane" if hw != (highway or "").strip() else "track"
    if hw in FOOT_TRAILS:
        return "trail"
    kind = _KIND_OF.get(hw, "lane")
    if is_unpaved_road(highway):             # a dirt road follows the ground closer
        return "minor" if kind == "main" else "lane"
    return kind


def rank_of(highway: str) -> float:
    """0 for the biggest road; a foot trail last. A dirt road comes after every
    paved street: it ends at their asphalt, whatever its class."""
    from .roadlayer import base_class, is_unpaved_road
    hw = base_class(highway)
    if hw.startswith("track"):
        hw = "track"
    if is_unpaved_road(highway):
        i = _RANK.index(hw) if hw in _RANK else len(_RANK)
        return max(i, _RANK.index("living_street") + i / 100)
    if hw in _RANK:
        return _RANK.index(hw)
    return len(_RANK) + (1 if kind_of(hw) == "trail" else 0)


def settings(output) -> dict | None:
    """The profile's `output.road_shape` as {part: bool}, or None when off.
    Missing or true: every part on. ValueError on anything else than true,
    false or a dict of PARTS (and `enabled`) with true/false."""
    raw = output.get("road_shape", True) if isinstance(output, dict) else True
    if raw is None or raw is True:
        raw = {}
    if raw is False:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"output.road_shape: true, false or a dict, not {raw!r}")
    for k, v in raw.items():
        if k != "enabled" and k not in PARTS:
            raise ValueError(f"output.road_shape: unknown key {k!r} (one of "
                             f"{', '.join(('enabled', *PARTS))})")
        if not isinstance(v, bool):
            raise ValueError(f"output.road_shape.{k}: true or false, not {v!r}")
    if raw.get("enabled") is False:
        return None
    cfg = {p: raw.get(p, True) for p in PARTS}
    return cfg if any(cfg.values()) else None


# --------------------------------------------------------------------------- #
# The ground
# --------------------------------------------------------------------------- #
class Ground:
    """Heights at local metres (x east, z north of the map's SW corner), as the
    game's terrain holds them: bilinear between samples i x cell. NaN off the map
    and on nodata."""

    def __init__(self, area: TerrainArea, dem):
        self.area, self.dem = area, dem

    def _cells(self, r, c):
        return self.dem[r, c]

    def __call__(self, x, z) -> np.ndarray:
        x, z = np.broadcast_arrays(np.asarray(x, float), np.asarray(z, float))
        a = self.area
        u, v = x / a.cell_m, (a.rows - 1) - z / a.cell_m
        on = (u >= 0) & (v >= -1) & (u <= a.cols) & (v <= a.rows - 1)
        u, v = np.clip(u, 0, a.cols - 1), np.clip(v, 0, a.rows - 1)
        c = np.clip(u.astype(int), 0, max(a.cols - 2, 0))
        r = np.clip(v.astype(int), 0, max(a.rows - 2, 0))
        fu, fv = u - c, v - r
        h = [np.asarray(self._cells(np.minimum(r + i, a.rows - 1), np.minimum(c + j, a.cols - 1)),
                        float) for i in (0, 1) for j in (0, 1)]
        nd = a.nodata
        if nd is not None:
            h = [np.where(np.isfinite(g) & (g != nd), g, np.nan) for g in h]
        out = (h[0] * (1 - fu) + h[1] * fu) * (1 - fv) + (h[2] * (1 - fu) + h[3] * fu) * fv
        return np.where(on, out, np.nan)


class TiledGround(Ground):
    """The same heights read block by block (read(r0, c0, r1, c1) -> heights):
    for a map too big to hold, only the blocks roads pass are loaded."""

    BLOCK = 512

    def __init__(self, area: TerrainArea, read):
        super().__init__(area, None)
        self.read, self.blocks = read, {}

    def _cells(self, r, c):
        out = np.full(r.shape, np.nan)
        br, bc = r // self.BLOCK, c // self.BLOCK
        wide = self.area.cols // self.BLOCK + 1
        key = br * wide + bc
        for k in np.unique(key):
            m = key == k
            r0, c0 = int(k // wide) * self.BLOCK, int(k % wide) * self.BLOCK
            if k not in self.blocks:
                self.blocks[k] = self.read(r0, c0, min(r0 + self.BLOCK, self.area.rows),
                                           min(c0 + self.BLOCK, self.area.cols))
            out[m] = self.blocks[k][r[m] - r0, c[m] - c0]
        return out


# --------------------------------------------------------------------------- #
# Lines
# --------------------------------------------------------------------------- #
def _along(p: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])


def _clean(p) -> np.ndarray:
    p = np.asarray(p, float)[:, :2]
    return p[np.r_[True, np.hypot(*np.diff(p, axis=0).T) > 1e-6]]


def even(p: np.ndarray, step: float) -> np.ndarray:
    """Points `step` apart (to the nearest whole number of steps) along p, n x k:
    the first two columns are the plan."""
    p = np.asarray(p, float)
    s = _along(p[:, :2])
    n = max(1, int(round(s[-1] / step)))
    t = np.linspace(0.0, s[-1], n + 1)
    return np.column_stack([np.interp(t, s, p[:, k]) for k in range(p.shape[1])])


def spaced(p: np.ndarray, step: float) -> np.ndarray:
    """Spline points along a smooth line (n x k, plan first): `step` apart, closer
    in a bend too tight for that (BEND_POINTS of its radius, POINT_MIN_M at
    least), the spacing running from one to the other gradually: the game's curve
    through unevenly spaced points swings out beside the short gap."""
    p = np.asarray(p, float)
    if _along(p[:, :2])[-1] < 2 * POINT_MIN_M:
        return p[[0, -1]]
    p = catmull(p, 0.5)                     # on the curve, not on its chords
    s = _along(p[:, :2])
    f = even(p, 1.0)
    from scipy.ndimage import uniform_filter1d
    t = np.linspace(0.0, s[-1], len(f))
    k = np.abs(curvature(even(p[:, :2], 2.0)))
    k = np.interp(t, np.linspace(0.0, s[-1], len(k)), k)
    gap = np.clip(BEND_POINTS / np.maximum(uniform_filter1d(k, 3), 1e-6), POINT_MIN_M, step)
    d = t[1] - t[0]
    ramp = 0.2 * d * np.arange(len(gap))               # no step much over the next
    gap = np.minimum.accumulate(gap - ramp) + ramp
    gap = np.minimum.accumulate(gap[::-1] - ramp)[::-1] + ramp[::-1]
    n = np.concatenate([[0.0], np.cumsum(d * (1 / gap[1:] + 1 / gap[:-1]) / 2)])
    at = np.interp(np.linspace(0.0, n[-1], max(1, int(round(n[-1]))) + 1), n, t)
    return np.column_stack([np.interp(at, s, p[:, c]) for c in range(p.shape[1])])


def normals(p: np.ndarray) -> np.ndarray:
    """Unit vectors to the left of travel (x east, z north) at each point."""
    d = np.gradient(p[:, :2], axis=0)
    d = d / np.maximum(np.hypot(*d.T), 1e-9)[:, None]
    return np.column_stack([-d[:, 1], d[:, 0]])


def curvature(p: np.ndarray) -> np.ndarray:
    """Signed 1 / radius at each point (positive: a bend to the left)."""
    if len(p) < 3:
        return np.zeros(len(p))
    a, b = p[1:-1] - p[:-2], p[2:] - p[1:-1]
    la, lb = np.hypot(*a.T), np.hypot(*b.T)
    turn = np.arctan2(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0], (a * b).sum(axis=1))
    k = turn / np.maximum((la + lb) / 2, 1e-9)
    return np.r_[k[0], k, k[-1]]


def catmull(p: np.ndarray, step: float = 1.0) -> np.ndarray:
    """The curve the game draws through a spline's points (uniform Catmull-Rom,
    n x 2 or n x 3), sampled about every `step` metres."""
    p = np.asarray(p, float)
    if len(p) < 3:
        n = max(1, int(math.ceil(np.linalg.norm(p[-1] - p[0]) / step)))
        return p[0] + (p[-1] - p[0]) * np.linspace(0, 1, n + 1)[:, None]
    q = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    n = np.maximum(2, np.ceil(np.linalg.norm(np.diff(p, axis=0), axis=1) / step)).astype(int)
    i = np.repeat(np.arange(len(n)), n)
    t = ((np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)) / n[i])[:, None]
    a, b, c, d = q[i], q[i + 1], q[i + 2], q[i + 3]
    return np.vstack([0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t ** 2
                             + (3 * b - a - 3 * c + d) * t ** 3), p[-1:]])


BAD_STEP_M = 0.3


def bad_segments(xz, width_m: float) -> int:
    """How many invalid segments the game will log for a road of this RoadWidth
    through these spline points: steps of BAD_STEP_M along its curve where the
    bend is tighter than half the road, so the mesh's inner edge folds. Fitted to
    the game's own log ("There are N invalid segments on the road of ..."): 602
    against 568 on the 20 km map, r 0.98 over its 690 splines. On 12 m wide roads
    it counts about 1.4 times the game's number."""
    xz = _clean(xz)
    if len(xz) < 3:
        return 0
    k = curvature(catmull(xz, BAD_STEP_M))[1:-1]
    return int((np.abs(k) * width_m / 2 > 1.0).sum())


def _banded(w, lam2, lam3):
    """Upper banded form of diag(w) + D2' lam2 D2 + D3' lam3 D3."""
    n = len(w)
    ab = np.zeros((4, n))
    ab[3] += w
    for coef, lam in (((1.0, -2.0, 1.0), lam2), ((-1.0, 3.0, -3.0, 1.0), lam3)):
        m = n - len(coef) + 1
        if m < 1:
            continue
        lam = np.asarray(lam)[:m]
        for i, ci in enumerate(coef):
            for j in range(i, len(coef)):
                ab[3 - (j - i), j:j + m] += ci * coef[j] * lam
    return ab


def _spread(mask: np.ndarray, n: int) -> np.ndarray:
    from scipy.ndimage import binary_dilation
    return binary_dilation(mask, iterations=n) if n > 0 else mask


PIN_W, STIFF_MAX = 1e10, 1e5     # a given place outweighs any stiffness


def fit(p: np.ndarray, *, wave, tol, bend, pins=None, weight=None, hard_tol: bool = False,
        rounds: int = 60) -> np.ndarray:
    """The smooth line nearest to p (n x k, points STEP_M apart).

    Least squares against p plus a price on the change of the second derivative
    (so curvature runs in and out gradually); `wave` (metres, per point or one)
    is the wavelength it starts to follow. Then, round by round: where the line
    is over `tol` from p it is held tighter, where its second derivative is over
    `bend` it is stiffened. At a sharp corner the two contradict each other:
    there the bend limit wins, or the tolerance with `hard_tol`. pins: {index:
    value} the line must pass through."""
    from scipy.linalg import solveh_banded
    p = np.asarray(p, float)
    n = len(p)
    if n < 5:
        return p.copy()
    w = np.ones(n) if weight is None else np.maximum(np.asarray(weight, float), 1e-4)
    tgt, fixed = p.copy(), np.zeros(n, bool)
    for i, v in (pins or {}).items():
        tgt[i], fixed[i] = v, True
    lam3 = (np.broadcast_to(np.asarray(wave, float), (n,)) / (2 * np.pi * STEP_M)) ** 6
    lam3 = lam3[1:-1]
    lam2 = np.full(n, 1e-3)
    tol = np.broadcast_to(np.asarray(tol, float), (n,))
    bend = np.broadcast_to(np.asarray(bend, float), (n,))
    boost = np.ones(n)
    best, best_bad = None, None
    for _ in range(rounds):
        ww = np.where(fixed, PIN_W, w * np.minimum(boost, STIFF_MAX))
        q = solveh_banded(_banded(ww, lam2, lam3), tgt * ww[:, None])
        d2 = np.zeros(n)
        d2[1:-1] = np.linalg.norm(q[2:] - 2 * q[1:-1] + q[:-2], axis=1) / STEP_M ** 2
        off = np.linalg.norm(q - tgt, axis=1)
        tight, far = d2 > bend, (off > tol) & ~fixed
        a, b = float((d2 / bend - 1)[tight].sum()), float((off / tol - 1)[far].sum())
        bad = (b, a) if hard_tol else (a, b)
        if best is None or bad < best_bad:
            best, best_bad = q, bad
        if not far.any() and not tight.any():
            break
        if hard_tol:
            grip, stiff = far, tight & ~_spread(far, 3)
        else:
            grip, stiff = far & ~_spread(tight, 6), tight
        boost[_spread(grip, 1)] *= 1.7
        st = _spread(stiff, 2)
        # lam2[i] prices the bend at point i + 1
        lam2[:-1][st[1:]] = np.clip(lam2[:-1][st[1:]] * 2.2, 0.3, STIFF_MAX)
        if not hard_tol:                      # let go of the corner's tip
            boost[st] = np.maximum(boost[st] * 0.75, 0.02)
    return best


def unfold(q: np.ndarray, radius, pins=None, rounds: int = 300) -> np.ndarray:
    """q (n x 2, about STEP_M apart) with every bend tighter than `radius`
    opened. Smoothing alone turns a hairpin drawn as a spike into a cusp; here
    the road keeps its length while its bend is limited, so the spike swells
    into the loop a real switchback has. pins and the line's ends stay."""
    n = len(q)
    radius = np.broadcast_to(np.asarray(radius, float), (n,))
    tight = np.abs(curvature(q)) * radius > 1.0
    if n < 5 or not tight.any():
        return q
    reach = int(math.ceil(3.0 * float(radius.max()) / STEP_M)) + 6
    live = _spread(tight, reach)
    live[[0, n - 1]] = False
    e = np.flatnonzero(np.diff(np.r_[False, live, False].astype(int)))
    p = q.copy()
    held = np.array(sorted(pins or {}), int)
    for a, b in zip(e[::2], e[1::2]):
        a = max(a - 1, 0)                              # p[a] and p[b] stay
        stay = np.unique(np.r_[0, held[(held > a) & (held < b)] - a, b - a])
        p[a:b + 1] = _open_bends(q[a:b + 1], radius[a:b + 1], stay, rounds)
    return p


def _open_bends(q, radius, stay, rounds):
    n, s = len(q), _along(q)
    p, rest = q.copy(), np.empty(n - 1)
    for a, b in zip(stay, stay[1:]):                   # even steps between the fixed points
        t = np.linspace(s[a], s[b], b - a + 1)
        p[a:b + 1] = np.column_stack([np.interp(t, s, q[:, k]) for k in (0, 1)])
        rest[a:b] = max((s[b] - s[a]) / (b - a), 0.9 * STEP_M)
    m = np.ones(n)
    m[stay] = 0.0
    home, at = p.copy(), np.r_[0.0, np.cumsum(rest)]

    def pull(i, j, want, at_least):
        d = p[j] - p[i]
        ln = np.maximum(np.hypot(*d.T), 1e-6)
        err = np.minimum(ln - want, 0.0) if at_least else ln - want
        by = d * (err / ln / np.maximum(m[i] + m[j], 1e-9))[:, None]
        p[i] += by * m[i][:, None]
        p[j] -= by * m[j][:, None]

    # points k steps apart are no nearer than on a circle of the radius
    apart = []
    for k in (2, 4, 7):
        i = np.arange(n - k)
        r, arc = 1.1 * radius[i + k // 2], at[i + k] - at[i]
        ok = arc < math.pi * r
        i, want = i[ok], (2 * r * np.sin(np.minimum(arc / (2 * r), math.pi / 2)))[ok]
        for c in range(2 * k):
            g = i % (2 * k) == c
            if g.any():
                apart.append((i[g], i[g] + k, want[g]))
    one = np.arange(n - 1)
    for r in range(rounds):
        if r < rounds * 0.6:
            p += (home - p) * (0.02 * m)[:, None]
        # the bend changes gradually along the road
        d4 = p[4:] - 4 * p[3:-1] + 6 * p[2:-2] - 4 * p[1:-3] + p[:-4]
        p[2:-2] -= d4 * (0.05 * m[2:-2])[:, None]
        for i, j, want in apart:
            pull(i, j, want, True)
        for c in (0, 1):
            pull(one[c::2], one[c::2] + 1, rest[c::2], False)
    return p


# --------------------------------------------------------------------------- #
# Snap: the bench beside the mapped line
# --------------------------------------------------------------------------- #
def bench_shift(p: np.ndarray, half, reach, ground, free=None) -> np.ndarray:
    """How far to the left (negative: right) of each point of p (STEP_M apart) the
    middle of the road's flat strip lies, at most `reach`. The strip is where the
    ground across the asphalt (`half` to each side) departs least from a plane
    leaning SNAP_MAX_TILT or less; one path is chosen for the whole road that
    trades that against standing off the mapped line and against moving sideways,
    so flat or evenly sloping land, with no strip, keeps the line. free: points
    with no say (a bridge, the sea)."""
    from scipy.ndimage import convolve1d
    n = len(p)
    half = np.broadcast_to(np.asarray(half, float), (n,))
    reach = np.broadcast_to(np.asarray(reach, float), (n,))
    top = float(reach.max())
    if n < 5 or top <= 0:
        return np.zeros(n)
    half = np.maximum(np.round(half / OFFSET_STEP_M), 2) * OFFSET_STEP_M
    top = math.ceil(top / OFFSET_STEP_M) * OFFSET_STEP_M
    side = int(round(top / OFFSET_STEP_M))
    cand = np.arange(-side, side + 1) * OFFSET_STEP_M
    wide = side + int(round(float(half.max()) / OFFSET_STEP_M))
    off = np.arange(-wide, wide + 1) * OFFSET_STEP_M
    nn = normals(p)
    h = ground(p[:, :1] + nn[:, :1] * off, p[:, 1:] + nn[:, 1:] * off)
    seen = np.isfinite(h)
    # along the road: the mean over SNAP_ALONG_M, less the road's own rise
    mid = np.where(seen[:, wide:wide + 1], h[:, wide:wide + 1], 0.0)
    h = np.where(seen, h - mid, 0.0)
    k = np.ones(max(1, int(SNAP_ALONG_M / STEP_M) | 1))
    num = convolve1d(h, k, axis=0, mode="nearest")
    cnt = convolve1d(seen.astype(float), k, axis=0, mode="nearest")
    h = num / np.maximum(cnt, 1)
    cost = np.zeros((n, len(cand)))
    for hw in np.unique(half):
        rows = half == hw
        m = int(round(hw / OFFSET_STEP_M))
        win = np.arange(-m, m + 1) * OFFSET_STEP_M
        for j in range(len(cand)):
            i0 = wide - side + j - m
            g = h[rows, i0:i0 + len(win)]
            g = g - g.mean(axis=1, keepdims=True)
            tilt = (g * win).sum(axis=1) / (win ** 2).sum()
            g = g - np.clip(tilt, -SNAP_MAX_TILT, SNAP_MAX_TILT)[:, None] * win
            cost[rows, j] = np.abs(g).mean(axis=1)
    cost = np.minimum(cost, 1.0)
    blind = ~seen.all(axis=1)
    if free is not None:
        blind = blind | np.asarray(free, bool)
    cost[blind] = 0.0
    cost += SNAP_FAR * cand ** 2
    cost[np.abs(cand)[None] > reach[:, None] + 1e-6] = 10.0
    # the cheapest path, up to two candidates sideways per station
    move = np.array([0, -1, 1, -2, 2])
    price = SNAP_TURN * (move * OFFSET_STEP_M / STEP_M) ** 2 * STEP_M
    acc, back = cost[0].copy(), np.zeros((n, len(cand)), np.int8)
    for i in range(1, n):
        opt = np.full((len(move), len(cand)), np.inf)
        for q, d in enumerate(move):
            a, b = max(0, -d), len(cand) - max(0, d)
            opt[q, a:b] = acc[a + d:b + d] + price[q]
        pick = opt.argmin(axis=0)
        acc = opt[pick, np.arange(len(cand))] + cost[i]
        back[i] = move[pick]
    out = np.zeros(n)
    j = int(acc.argmin())
    for i in range(n - 1, -1, -1):
        out[i] = cand[j]
        j += int(back[i, j])
    return out


# --------------------------------------------------------------------------- #
# Chains
# --------------------------------------------------------------------------- #
class Chain:
    """Ways that go on as one road. `ways`: [(way number, reversed)]."""

    def __init__(self, ways):
        self.ways = ways
        self.raw = None              # n x 2 stations on the mapped line, STEP_M apart
        self.line = None             # the same stations on the shaped line
        self.cuts = []               # station where each way starts, and the last end
        self.of = None               # index into self.ways of each station
        self.rank = 0
        self.town = None             # per station: among street corners
        self.y = None                # the road's height per station (Shaped.profiles)


def chain_ways(lines: list, classes: list) -> list:
    """Chains over the ways (n x 2 arrays): at a node where two ways end alone,
    they are one road (of one class: up to GO_ON_SAME_DEG of corner; else up to
    GO_ON_DEG); where more meet, the two of one class that go on straightest. A
    foot trail never goes on as a road."""
    from scipy.spatial import cKDTree

    from .roadlayer import base_class
    n = len(lines)
    if not n:
        return []
    ends = np.array([ln[k] for ln in lines for k in (0, -1)])
    node = np.arange(2 * n)

    def root(i):
        while node[i] != i:
            node[i] = node[node[i]]
            i = node[i]
        return i

    for a, b in cKDTree(ends).query_pairs(JOIN_M):
        a, b = root(a), root(b)
        node[max(a, b)] = min(a, b)
    at: dict = {}
    for e in range(2 * n):
        at.setdefault(int(root(e)), []).append(e)
    inner = [ln[1:-1] for ln in lines if len(ln) > 2]        # other ways passing a node
    through = cKDTree(np.vstack(inner)) if inner else None

    def out_dir(e):                          # out of the way through this end
        ln = lines[e // 2]
        ln = ln if e % 2 == 0 else ln[::-1]
        s = _along(ln)
        t = min(8.0, s[-1])
        d = ln[0] - np.array([np.interp(t, s, ln[:, 0]), np.interp(t, s, ln[:, 1])])
        return d / max(np.hypot(*d), 1e-9)

    link: dict = {}
    classes = [base_class(c) for c in classes]   # dirt and asphalt of one road go on
    for es in at.values():
        if len(es) < 2:
            continue
        alone = len(es) == 2 and not (through and through.query_ball_point(ends[es[0]], JOIN_M))
        pairs = []
        for i, a in enumerate(es):
            for b in es[i + 1:]:
                if a // 2 == b // 2:
                    continue
                ca, cb = classes[a // 2], classes[b // 2]
                if (kind_of(ca) == "trail") != (kind_of(cb) == "trail") or not (ca == cb or alone):
                    continue
                turn = math.degrees(math.acos(float(np.clip(-(out_dir(a) @ out_dir(b)), -1, 1))))
                if turn <= (GO_ON_SAME_DEG if alone and ca == cb else GO_ON_DEG):
                    pairs.append((ca != cb, turn, a, b))
        for _s, _t, a, b in sorted(pairs):
            if a not in link and b not in link:
                link[a], link[b] = b, a
    seen, out = set(), []
    for loops in (False, True):              # open chains first, then closed loops
        for w in range(n):
            if w in seen:
                continue
            e = 2 * w if 2 * w not in link else 2 * w + 1 if 2 * w + 1 not in link else None
            if e is None:
                if not loops:
                    continue
                e = 2 * w
            ways = []
            while e is not None and e // 2 not in seen:
                seen.add(e // 2)
                ways.append((e // 2, bool(e % 2)))
                e = link.get(e ^ 1)
            out.append(Chain(ways))
    return out


def _stations(ch: Chain, lines) -> None:
    """ch.raw: every way at STEP_M (to the nearest whole number of steps), with
    the way ends on stations of their own."""
    pts, cuts, of = [], [0], []
    for k, (w, rev) in enumerate(ch.ways):
        q = even(lines[w][::-1] if rev else lines[w], STEP_M)
        cuts.append(cuts[-1] + len(q) - 1)
        q = q[1:] if k else q
        pts.append(q)
        of += [k] * len(q)
    ch.raw, ch.cuts, ch.of = np.vstack(pts), cuts, np.array(of)


def off_the_edge(p: np.ndarray, ground, dead=(True, True)) -> list:
    """[(first, last + 1)] of the parts of a lane's line (p, STEP_M apart) that
    lie on ground a lane can run on. Cut off: a tail of at most EDGE_TAIL_M that
    is mostly steeper than EDGE_GRADE and goes over a drop of EDGE_DROP_M, at an
    end that meets no other way (dead), and the outer bend of a turnout (a way
    that comes back to within EDGE_LOOP_M of where it left) where it hangs over
    such a drop. Elsewhere a lane stays whole: it leads somewhere."""
    n = len(p)
    h = ground(p[:, 0], p[:, 1])
    if n < 6 or not np.isfinite(h).all():
        return [(0, n)]
    steep = np.abs(np.gradient(h)) / STEP_M > EDGE_GRADE
    most = int(EDGE_TAIL_M / STEP_M)

    def tail(steep, h):                      # points to drop from the front
        for k in range(min(n - 3, most), 2, -1):
            if steep[k - 1] and not steep[k] and steep[:k].mean() >= EDGE_SHARE and np.ptp(h[:k]) >= EDGE_DROP_M:
                return k
        return 0
    if not any(dead):
        at = np.flatnonzero(steep)
        if len(at) and np.hypot(*(p[0] - p[-1])) <= EDGE_LOOP_M:
            a, b = int(at[0]), int(at[-1]) + 1
            if a > 2 and n - b > 2 and b - a <= most and np.ptp(h[a:b]) >= EDGE_DROP_M:
                return [(0, a), (b, n)]
        return [(0, n)]
    a = tail(steep, h) if dead[0] else 0
    b = tail(steep[::-1], h[::-1]) if dead[1] else 0
    return [(a, n - b)] if n - a - b >= 3 else [(0, n)]


def _on_line(q, p, k) -> bool:
    """Is q within JOIN_M of the line p beside its point k?"""
    for a, b in ((k - 1, k), (k, k + 1)):
        if a < 0 or b >= len(p):
            continue
        u = p[b] - p[a]
        t = float(np.clip((q - p[a]) @ u / max(u @ u, 1e-12), 0, 1))
        if np.hypot(*(p[a] + t * u - q)) <= JOIN_M:
            return True
    return False


def street_corners(lines: list, classes: list) -> np.ndarray:
    """The places (n x 2) where streets meet: a point three or more arms of main
    and minor roads come to (a way that passes has two, one that ends has one)"""
    from scipy.spatial import cKDTree
    pts, arms = [], []
    for ln, hw in zip(lines, classes):
        if kind_of(hw) in ("main", "minor"):
            pts.append(ln)
            arms.append(np.r_[1, np.full(len(ln) - 2, 2), 1])
    if not pts:
        return np.zeros((0, 2))
    pts, arms = np.vstack(pts), np.concatenate(arms)
    near = cKDTree(pts).query_ball_point(pts, JOIN_M)
    first = [i for i, js in enumerate(near) if min(js) == i and arms[js].sum() > 2]
    return pts[first]


def _ring_radius(p: np.ndarray) -> float | None:
    """The radius of a closed line that is nearly a circle, else None."""
    if len(p) < 6 or np.hypot(*(p[0] - p[-1])) > JOIN_M:
        return None
    x, z = p[:-1].T - p[0][:, None]
    area = abs(float((x * np.roll(z, -1) - z * np.roll(x, -1)).sum())) / 2
    around = float(_along(p)[-1])
    if around ** 2 > RING_ROUND * 4 * math.pi * max(area, 1e-9):
        return None
    return around / (2 * math.pi)


def _fit_ring(p: np.ndarray, radius: float, *, wave, tol, pins) -> np.ndarray:
    """fit() for a turning circle: three times round, the middle one counts, so
    the place where the way starts is no corner."""
    n = len(p) - 1
    q = np.vstack([p[:-1]] * 3 + [p[-1:]])
    again = {k + n * i: v for k, v in pins.items() for i in range(3) if k < n}
    out = fit(q, wave=min(wave, 1.5 * radius), tol=tol, bend=1.0 / (RING_RADIUS * radius),
              pins=again)[n:2 * n + 1]
    out[-1] = out[0]
    return out


class Shaped:
    """What shape_roads made: `roads` (the rows with their shaped lines, one
    LineString each, and the column bb_order: the road a row is part of, and the
    order roads give way in, smallest first), `report`, and level()."""

    def __init__(self, roads, cfg: dict, area: TerrainArea):
        self.roads, self.cfg, self.area = roads, cfg, area
        self.chains: list[Chain] = []
        self.classes: list[str] = []         # per row
        self.bridge: list[bool] = []         # per row: mapped as a bridge
        self.halves: list[float] = []        # per row: half the surface the game draws
        self.report: dict = {"parts": [p for p in PARTS if cfg[p]], "chains": 0, "ways": 0}

    def _per_station(self, ch, field):
        return np.array([getattr(KINDS[kind_of(self.classes[w])], field) for w, _r in ch.ways],
                        float)[ch.of]

    # the road's height --------------------------------------------------------
    def profiles(self, dem: np.ndarray, bridges: dict | None = None) -> None:
        """Every road's height along its line (Chain.y) on `dem`, the main roads
        first: the others take their height where they meet. bridges:
        bridges.settings of the profile, or None."""
        ground = Ground(self.area, dem)
        decks = self._decks(dem, bridges) if bridges else []
        done: list[Chain] = []
        for ch in self.chains:
            ch.y = None
            if kind_of(self.classes[ch.ways[0][0]]) != "trail" and len(ch.line) >= 5:
                self._profile(ch, ground, decks, done)
                if ch.y is not None:
                    done.append(ch)

    def _decks(self, dem, bridges) -> list:
        """[(points on the deck, height at its start, at its end, how far each
        end is lifted over the road: bridges._over_water)]."""
        from . import bridges as bm
        out = []
        found = [deck for _w, _sp, deck, _nb in bm.fits(
            bm.road_lines(self.roads, self.area), dem, self.area, bridges).values()]
        bm.keep_decks(self.roads, found, self.area.bounds[:2])
        for deck in found:
            if deck:
                way = deck["way"]
                t = np.linspace(deck["a"], deck["b"], max(2, int((deck["b"] - deck["a"]) / 2)))
                out.append((way.many(t), deck["y0"], deck["y1"], deck.get("lift", (0.0, 0.0))))
        return out

    def _profile(self, ch, ground, decks, done) -> None:
        p = ch.line
        half, tree, nn = ch.half, ch.tree, normals(p)
        w = np.minimum(half * 0.75, 3.0)[:, None] * np.linspace(-1, 1, 7)
        h = ground(p[:, :1] + nn[:, :1] * w, p[:, 1:] + nn[:, 1:] * w)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")               # a station with no ground
            g = np.nanmedian(h, axis=1)
        ok = np.isfinite(g)
        if ok.sum() < 5:
            return
        i = np.arange(len(p), dtype=float)
        g = np.interp(i, i[ok], g[ok])
        pins, deck_at = {}, np.zeros(len(p), bool)
        flat = half + np.maximum(self._per_station(ch, "shoulder_m"), 0.75 * self.area.cell_m)
        lifts = {}                            # per end of a deck: how far the road climbs to it
        for line, y0, y1, (up0, up1) in decks:
            d, at = tree.query(line[[0, -1]])
            if d.max() > STEP_M * 1.5:
                continue
            a, b = int(at[0]), int(at[1])
            if a > b:
                a, b, y0, y1, up0, up1 = b, a, y1, y0, up1, up0
            lifts.update({a: abs(up0), b: abs(up1)})
            for k in range(a, b + 1):
                g[k] = pins[k] = y0 + (y1 - y0) * (k - a) / max(b - a, 1)
            deck_at[a:b + 1] = True
        # a mapped bridge without a deck lies on the ground as it is: a bed
        # there would dam the water under it
        low = np.array([self.bridge[w] and not deck_at[ch.of == k].any()
                        for k, (w, _r) in enumerate(ch.ways)])[ch.of]
        pins.update({int(k): float(g[k]) for k in np.flatnonzero(low)})
        at_deck = np.zeros(len(p), bool)
        for o in done:                        # the roads it meets that go first
            by = float(o.flat.max() + flat.max())
            lo, hi = o.line.min(axis=0) - by, o.line.max(axis=0) + by
            # (not past the map's edge: both heights there are made up)
            near = np.flatnonzero(((p > lo) & (p < hi)).all(axis=1) & ~deck_at & ok)
            if not len(near):
                continue
            d, j = o.tree.query(p[near])
            hit = d <= o.flat[j] + flat[near]     # as long as the two beds overlap
            for k, jj in zip(near[hit], j[hit]):
                if int(k) not in pins and (not o.deck[jj] or self._at_deck_end(ch, int(k), o, int(jj))):
                    at_deck[k] |= o.deck[jj]
                    side = float(np.clip((p[k] - o.line[jj]) @ o.nn[jj],
                                         -o.flat[jj], o.flat[jj]))
                    pins[int(k)] = float(o.y[jj] + o.bank[jj] * side)
        own = {k: [v] for k, v in pins.items()}
        # past a join the road may leave the ground by as much as a ramp needs
        ch.extra = np.zeros(len(p))
        for k, v in pins.items():
            if not deck_at[k]:
                ch.extra[k] = abs(v - g[k])
        for k, up in lifts.items():
            ch.extra[k] = up
        for k in range(1, len(p)):
            ch.extra[k] = max(ch.extra[k], ch.extra[k - 1] - JOIN_RAMP * STEP_M)
        for k in range(len(p) - 2, -1, -1):
            ch.extra[k] = max(ch.extra[k], ch.extra[k + 1] - JOIN_RAMP * STEP_M)
        ch.at_deck = at_deck
        seen = np.where(ok, 1.0, 0.01)
        if self.cfg["profile"]:
            wave, step, off = (np.where(ch.town, t, self._per_station(ch, f)) for f, t in
                               zip(("v_wave_m", "grade_step", "fill_m"), TOWN_PROFILE))
            y = fit(g[:, None], wave=wave, tol=off + ch.extra, bend=step, pins=own, weight=seen, hard_tol=True)
        else:
            y = fit(g[:, None], wave=12.0, tol=0.5, bend=1.0, pins=own, weight=seen, hard_tol=True)
        bend = fit(curvature(p)[:, None], wave=40.0, tol=9.0, bend=9.0)[:, 0]
        top = self._per_station(ch, "bank")
        # in a bend to the left the left side is the inner, lower one
        ch.bank = -np.clip(BANK_PER_CURVE * bend, -top, top)
        ch.flat = flat
        ch.y, ch.nn, ch.deck, ch.ok = y[:, 0], nn, deck_at, ok & ~low

    @staticmethod
    def _at_deck_end(ch, k, o, j) -> bool:
        """Does ch start (or end) at the end of o's bridge, its station k beside o's
        station j on the deck? It then meets the deck's height there. A road that
        passes under a bridge does not."""
        for e in (0, len(ch.line) - 1):
            d, at = o.tree.query(ch.line[e])
            reach = o.flat[at] + ch.half[e]
            if d > STEP_M or abs(k - e) * STEP_M > 2 * reach:
                continue
            road = np.flatnonzero(~o.deck)
            if len(road) and np.abs(road - at).min() * STEP_M <= reach and abs(j - at) * STEP_M <= 2 * reach:
                return True
        return False

    # the bed --------------------------------------------------------------------
    def level(self, dem: np.ndarray, *, ocean=None, buildings=None,
              sea_level_m: float = 0.0) -> np.ndarray:
        """`dem` (changed in place) with the beds set into it, the small roads
        first and the main roads last, so theirs are whole. After profiles()."""
        if not self.cfg["bed"]:
            return dem
        touched, beds = np.zeros(dem.shape, bool), np.zeros(dem.shape, bool)
        cells, old, capped = [], [], 0
        for ch in reversed(self.chains):
            if ch.y is None:
                continue
            r, c, move, over = self._bed(ch, dem, ocean, buildings, sea_level_m, beds)
            capped += over
            new = ~touched[r, c]
            cells.append(r[new] * dem.shape[1] + c[new])
            old.append(dem[r[new], c[new]].astype(float))
            touched[r, c] = True
            dem[r, c] = (dem[r, c] + move).astype(dem.dtype)
        if cells:
            d = dem.ravel()[np.concatenate(cells)].astype(float) - np.concatenate(old)
            d = d[np.abs(d) > 0.01]
            m2 = self.area.cell_m ** 2
            self.report["bed"] = {
                "cells": len(d), "ha": round(len(d) * m2 / 1e4, 2),
                "cut_m3": round(float(-d[d < 0].sum()) * m2),
                "fill_m3": round(float(d[d > 0].sum()) * m2),
                "deepest_cut_m": round(float(-d.min(initial=0.0)), 2),
                "highest_fill_m": round(float(d.max(initial=0.0)), 2), "cells_at_cap": capped}
        return dem

    def _bed(self, ch, dem, ocean, buildings, sea, beds):
        """(rows, columns, change, cells at the cap) of one road's bed. beds: the
        cells roads lie on so far, this one's added; beside its own bed a road
        leaves them alone (a side road keeps its ramp up to the main road)."""
        from scipy.ndimage import uniform_filter1d
        from scipy.spatial import cKDTree
        a = self.area
        cell = float(a.cell_m)
        # 1 m along the road: the nearest point gives a cell's place on it
        m = len(ch.line)
        t, i = np.linspace(0, m - 1, (m - 1) * 2 + 1), np.arange(m, dtype=float)

        def ip(v):
            return np.interp(t, i, v)

        p = np.column_stack([ip(ch.line[:, 0]), ip(ch.line[:, 1])])
        nn, y, bank = normals(p), ip(ch.y), ip(ch.bank)
        flat, half = ip(ch.flat), ip(ch.half)
        blend, cap = ip(self._per_station(ch, "blend_m")), self._per_station(ch, "cap_m")
        cap = ip(np.maximum(cap, np.minimum(cap + ch.extra, KINDS["main"].cap_m)))
        by_deck = ip(ch.at_deck.astype(float)) > 0.01
        cap = np.where(by_deck, np.maximum(cap, DECK_CAP_M), cap)
        dead = ip((ch.deck | ~ch.ok).astype(float)) > 0.01
        reach = float((flat + np.maximum(blend, 2 * cell)).max()) + cell
        # the cells within reach of the line
        k = int(math.ceil(reach / cell)) + 1
        dr, dc = (v.ravel() for v in np.mgrid[-k:k + 1, -k:k + 1])
        near = dr ** 2 + dc ** 2 <= k ** 2
        at = np.unique(np.column_stack([np.rint((a.rows - 1) - p[:, 1] / cell),
                                        np.rint(p[:, 0] / cell)]).astype(np.int64), axis=0)
        wide = a.cols + 4 * k + 4
        rc = np.unique(((at[:, :1] + dr[near]) * wide + at[:, 1:] + dc[near] + 2 * k).ravel())
        r, c = rc // wide, rc % wide - 2 * k
        inside = (r >= 0) & (r < a.rows) & (c >= 0) & (c < a.cols)
        r, c = r[inside], c[inside]
        xy = np.column_stack([c * cell, (a.rows - 1 - r) * cell])
        d, j = cKDTree(p).query(xy, distance_upper_bound=reach)
        hit = np.isfinite(d)
        r, c, xy, j = r[hit], c[hit], xy[hit], j[hit]
        v, g = xy - p[j], dem[r, c].astype(float)
        o = (v * nn[j]).sum(axis=1)                                     # to the left of the line
        past = np.abs(v[:, 0] * nn[j, 1] - v[:, 1] * nn[j, 0])         # beyond the road's end
        ok = np.isfinite(g) & ~dead[j] & (past <= cell) & (g > sea + SEA_CLEAR_M)
        if a.nodata is not None:
            ok &= g != a.nodata
        if ocean is not None:
            ok &= ~ocean[r, c]
        r, c, o, j, g = r[ok], c[ok], o[ok], j[ok], g[ok]
        new = y[j] + bank[j] * o
        # beside the bed the hillside keeps its shape, moved by what its edge
        # lacks to the bed; that fades out over CUT_RUN or FILL_RUN times it
        src = Ground(a, dem)
        for side in (1.0, -1.0):
            e = p + nn * (side * flat)[:, None]
            gap = y + bank * side * flat - src(e[:, 0], e[:, 1])
            gap = uniform_filter1d(np.where(np.isfinite(gap), gap, 0.0), 5, mode="nearest")
            run = np.clip(np.where(gap < 0, CUT_RUN, FILL_RUN) * np.abs(gap),
                          2 * cell, np.maximum(blend, 2 * cell))
            q = (np.abs(o) > flat[j]) & (np.sign(o) == side)
            f = np.clip((np.abs(o[q]) - flat[j[q]]) / run[j[q]], 0, 1)
            f = (1 - f * f * (3 - 2 * f)) * ~beds[r[q], c[q]]
            if buildings is not None:
                f = f * ~buildings[r[q], c[q]]
            new[q] = g[q] + gap[j[q]] * f
        on = np.abs(o) <= flat[j]
        beds[r[on], c[on]] = True
        if buildings is not None:
            # a house in the bed's shoulder keeps its ground; under asphalt it has none
            kept = on & (np.abs(o) > half[j] + FOOT_OVER_M) & buildings[r, c]
            new[kept] = g[kept]
        move, lim = new - g, cap[j]
        over = int((np.abs(move) > lim).sum())
        move = np.clip(move, -lim, lim)
        ok = np.abs(move) > 0.002
        return r[ok], c[ok], move[ok], over


def _own_ends(p, raw):
    """p with each end that lay on its own line (a turning loop) back on it."""
    n, run = len(p), 10
    for end, way in ((0, 1), (n - 1, -1)):
        if n < 4 * run:
            break
        d = np.hypot(*(raw - raw[end]).T)
        d[np.abs(np.arange(n) - end) < 2 * run] = np.inf
        k = int(d.argmin())
        if d[k] <= JOIN_M + STEP_M / 2 and _on_line(raw[end], raw, k):
            f = 1 - np.arange(run) / run
            i = end + way * np.arange(run)
            p = p.copy()
            p[i] += (p[k] - p[end]) * (f * f * (3 - 2 * f))[:, None]
    return p


def for_map(profile, roads, area: TerrainArea, ground) -> Shaped | None:
    """shape_roads with the profile's settings; None when output.road_shape is
    off (the lines stay as they were loaded)."""
    output = getattr(profile, "output", None) or {}
    cfg = settings(output)
    if cfg is None or roads is None:
        return None
    return shape_roads(roads, area, ground, cfg, stripes=output.get("road_stripes"),
                       given=_modelled(output, area))


def _modelled(output: dict, area: TerrainArea):
    """A test for the bridge ways that lie on the line of a bridge with a model
    of its own (bridge_models.fit_roads): the model is placed by its own site
    data, so the road comes to it. None without such models."""
    try:
        from . import bridge_models as bm
    except ImportError:
        return None
    from .bridges import settings as bridge_settings
    cfg = bridge_settings(output)

    def on_model(xy) -> bool:
        site = bm.match(cfg, area, xy)
        return site is not None and abs(_along(xy)[-1] - (site["s1"] - site["s0"])) < 1.0
    return on_model


def lay(shaped: Shaped | None, dem: np.ndarray, profile, *, ocean=None, buildings=None,
        sea_level_m: float = 0.0) -> np.ndarray:
    """The map's heights with the roads' beds in them (a copy), or `dem` itself
    when there is nothing to lay. Call it on the ground the biomes were made on,
    before the heightmap is written."""
    if shaped is None or not shaped.chains or not shaped.cfg["bed"]:
        return dem
    from .bridges import settings as bridge_settings
    shaped.profiles(dem, bridge_settings(getattr(profile, "output", None)))
    out = shaped.level(dem.copy(), ocean=ocean, buildings=buildings, sea_level_m=sea_level_m)
    bed = shaped.report.get("bed")
    if bed:
        print(f"  road beds: {bed['ha']:g} ha levelled (deepest cut {bed['deepest_cut_m']:g} m, "
              f"highest fill {bed['highest_fill_m']:g} m)")
    return out


def _plain(v) -> str:
    v = "" if v is None or v != v else str(v).strip().lower()
    return "" if v in ("no", "f", "false", "0", "b") else v


def _cut_lanes(roads, rows, lines, ground, report):
    """rows and lines with what hangs over an edge cut off the service lanes."""
    from scipy.spatial import cKDTree

    from .roadlayer import _is_bridge, base_class
    if not lines:
        return rows, lines
    way = np.repeat(np.arange(len(lines)), [len(ln) for ln in lines])
    tree = cKDTree(np.vstack(lines))
    hw = list(roads["highway"])
    bridge = list(roads["bridge"]) if "bridge" in roads.columns else [False] * len(roads)
    new_rows, new_lines, cut = [], [], 0.0
    for w, (i, ln) in enumerate(zip(rows, lines)):
        parts = [ln]
        if base_class(hw[i]) == "service" and not _is_bridge(bridge[i]):
            q = even(ln, STEP_M)
            dead = [all(way[k] == w for k in tree.query_ball_point(e, JOIN_M)) for e in (ln[0], ln[-1])]
            keep = off_the_edge(q, ground, dead)
            if keep != [(0, len(q))]:
                parts = [q[a:b] for a, b in keep]
                cut += (len(q) - sum(b - a for a, b in keep)) * STEP_M
                report["lanes_cut_at_edge"] = report.get("lanes_cut_at_edge", 0) + 1
        new_rows += [i] * len(parts)
        new_lines += parts
    if cut:
        report["cut_at_edge_m"] = round(cut, 1)
    return new_rows, new_lines


def shape_roads(roads, area: TerrainArea, ground, cfg: dict, *, stripes=None,
                given=None) -> Shaped:
    """The shaped lines of `roads` (roads.load_roads: lines in the grid CRS with
    `highway`). ground: the map's heights (an array, or a Ground). stripes: the
    profile's output.road_stripes (a striped road is drawn wider). given: says of
    a bridge way's line (n x 2, map CRS) that it must stay exactly where it is."""
    from scipy.spatial import cKDTree
    from shapely.geometry import LineString

    from .roadlayer import _is_bridge, _iter_lines, road_stripes, surface_half
    sh = Shaped(roads, cfg, area)
    if roads is None or not len(roads):
        return sh
    if not isinstance(ground, Ground):
        ground = Ground(area, ground)
    table = road_stripes(stripes)
    left, bottom, _r, _t = area.bounds
    rows, lines = [], []                     # one row per line
    for i, g in enumerate(roads.geometry):
        if g is None or g.is_empty:
            continue
        for co in _iter_lines(g):
            p = _clean(np.array([c[:2] for c in co], float) - (left, bottom))
            if len(p) > 1:
                rows.append(i)
                lines.append(p)
    if cfg["profile"]:
        rows, lines = _cut_lanes(roads, rows, lines, ground, sh.report)
    out = roads.iloc[rows].copy().reset_index(drop=True)
    sh.roads = out
    if not rows:
        return sh
    sh.classes = [str(h) if isinstance(h, str) else "" for h in out["highway"]]
    sh.halves = [surface_half(h, table) for h in sh.classes]
    bridge = sh.bridge = ([_is_bridge(v) for v in out["bridge"]] if "bridge" in out.columns
                          else [False] * len(out))
    fixed = np.array([bool(b and given is not None and given(ln + (left, bottom)))
                      for b, ln in zip(bridge, lines)])
    chains = chain_ways(lines, sh.classes)
    for ch in chains:
        _stations(ch, lines)
        ch.rank = min(rank_of(sh.classes[w]) for w, _r in ch.ways)
    chains.sort(key=lambda ch: (ch.rank, -len(ch.raw), ch.ways[0][0]))
    sh.chains = chains
    trees = [cKDTree(ch.raw) for ch in chains]
    boxes = np.array([(*ch.raw.min(axis=0), *ch.raw.max(axis=0)) for ch in chains])
    tips = np.array([ch.raw[e] for ch in chains for e in (0, -1)])
    corners = street_corners(lines, sh.classes)
    corners = cKDTree(corners) if len(corners) >= TOWN_CORNERS else None
    moved = []
    for n, ch in enumerate(chains):
        m, last = len(ch.raw), len(ch.raw) - 1
        pins: dict = {}
        # an end on a road that is shaped already goes where that road went ...
        for k in (0, last):
            q, r = ch.raw[k], JOIN_M + STEP_M / 2
            b = boxes[:n]
            for i in np.flatnonzero((q[0] >= b[:, 0] - r) & (q[0] <= b[:, 2] + r)
                                    & (q[1] >= b[:, 1] - r) & (q[1] <= b[:, 3] + r)):
                d, at = trees[i].query(q)
                if d <= r and _on_line(q, chains[i].raw, at):
                    pins[k] = chains[i].line[at]
                    break
        # ... and a road comes to the ends of those that end on it
        b = boxes[n]
        for e in np.flatnonzero(((tips[:2 * n] >= b[:2] - JOIN_M)
                                 & (tips[:2 * n] <= b[2:] + JOIN_M)).all(axis=1)):
            d, k = trees[n].query(tips[e])
            if d <= STEP_M / 2 + JOIN_M and int(k) not in pins and _on_line(tips[e], ch.raw, k):
                pins[int(k)] = chains[e // 2].line[-1 if e % 2 else 0]
        # a bridge with a model of its own: the road comes to it, it never moves
        for j, (w, _r) in enumerate(ch.ways):
            if fixed[w]:
                pins.update({k: ch.raw[k] for k in range(ch.cuts[j], ch.cuts[j + 1] + 1)})
        p, s = ch.raw.copy(), _along(ch.raw)
        for k, v in pins.items():
            by = np.asarray(v) - ch.raw[k]
            f = np.clip(1 - np.abs(s - s[k]) / max(BEND_IN_M, 6 * float(np.hypot(*by))), 0, 1)
            p += by * (f * f * (3 - 2 * f))[:, None]
        ring = _ring_radius(ch.raw)
        reach = sh._per_station(ch, "snap_m")
        if ring is not None:
            reach[:] = 0.0
        ch.town = np.zeros(m, bool)
        if corners is not None:
            ch.town = corners.query_ball_point(ch.raw, TOWN_NEAR_M,
                                               return_length=True) >= TOWN_CORNERS
            reach = np.where(ch.town, 0.0, reach)
        if cfg["snap"] and reach.max() > 0 and m >= 5:
            half = np.array([sh.halves[w] for w, _r in ch.ways])[ch.of]
            free = _spread(np.array([bridge[w] for w, _r in ch.ways])[ch.of], 2)
            if ch.rank > MAIN_RANK:
                # beside a road of its rank or bigger the flat strip is that road's
                far = half.max() + max(sh.halves) + 1.0
                for i in np.flatnonzero((boxes[:n, 0] <= b[2] + far) & (boxes[:n, 2] >= b[0] - far)
                                        & (boxes[:n, 1] <= b[3] + far) & (boxes[:n, 3] >= b[1] - far)):
                    d, at = chains[i].tree.query(p, distance_upper_bound=far)
                    hit = np.isfinite(d)
                    free[hit] |= d[hit] < half[hit] + chains[i].half[at[hit]] + 1.0
            c = bench_shift(p, half, reach, ground, free)
            for k in pins:                          # these places are given
                c = c * np.clip(np.abs(s - s[k]) / BEND_IN_M, 0, 1)
            # the steps of the search, smoothed; a bridge lies straight between
            c = fit(c[:, None], wave=24.0, tol=99.0, bend=99.0,
                    weight=np.where(free, 0.001, 1.0))[:, 0]
            moved.append((ch.rank, np.abs(c)))
            p = p + normals(p) * c[:, None]
        for k, v in pins.items():
            p[k] = v
        if cfg["curve"] and ring is not None:
            # its first and last point are one
            if last in pins:
                pins.setdefault(0, pins[last])
            p = _fit_ring(p, ring, wave=float(sh._per_station(ch, "wave_m")[0]),
                          tol=float(sh._per_station(ch, "tol_m")[0]), pins=pins)
        elif cfg["curve"] and m >= 5:
            pins.setdefault(0, p[0])
            pins.setdefault(last, p[last])
            p = fit(p, wave=sh._per_station(ch, "wave_m"), tol=sh._per_station(ch, "tol_m"),
                    bend=1.0 / sh._per_station(ch, "radius_m"), pins=pins)
            half = np.array([sh.halves[w] for w, _r in ch.ways])[ch.of]
            p = unfold(p, np.maximum(HAIRPIN_HALVES * half, HAIRPIN_MIN_M), pins)
        ch.line = _own_ends(p, ch.raw)
        ch.tree = cKDTree(ch.line)
        ch.half = np.array([sh.halves[w] for w, _r in ch.ways])[ch.of]
    # each way's part of its road; ways that differ in nothing the map shows are one
    def same(a, b):
        one = "oneway" in out.columns and _plain(out.at[a[0], "oneway"])
        return (not one or a[1] == b[1]) and all(_plain(out.at[a[0], c]) == _plain(out.at[b[0], c])
                                                for c in ONE_WAY_IF if c in out.columns)

    first, geoms, order, water = [], [], [], []
    for n, ch in enumerate(chains):
        k = 0
        while k < len(ch.ways):
            j = k + 1
            while j < len(ch.ways) and same(ch.ways[k], ch.ways[j]):
                j += 1
            q = ch.line[ch.cuts[k]:ch.cuts[j] + 1]
            w, rev = ch.ways[k]
            first.append(w)
            if "over_water" in out.columns:            # the crossings of all its ways
                over = (out.at[ch.ways[i][0], "over_water"] for i in range(k, j))
                water.append(";".join(v for v in over if v and isinstance(v, str)))
            geoms.append(LineString((q[::-1] if rev else q) + (left, bottom)))
            order.append(n)
            k = j
    out = out.iloc[first].reset_index(drop=True).set_geometry(geoms, crs=roads.crs)
    out["bb_order"] = order
    if water:
        out["over_water"] = water
    sh.roads = out
    sh.report.update(chains=len(chains), ways=len(rows))
    for name, part in (("main", [c for r, c in moved if r <= MAIN_RANK]),
                       ("all", [c for _r, c in moved])):
        if part:
            c = np.concatenate(part)
            sh.report[f"snap_{name}"] = {"median_m": round(float(np.median(c)), 2),
                                         "p90_m": round(float(np.percentile(c, 90)), 2),
                                         "most_m": round(float(c.max()), 2)}
    return sh
