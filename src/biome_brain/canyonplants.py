"""Trees, thickets, dead wood and stones of the lush canyon floors
(objects/canyon.csv), placed one by one in the zone of lushcanyon.py.

The forest generators fill an outline with one mix at one density. A creek
floor is not like that: the crowns are where the lidar sees them, the alders
and willows lean over the water, the thicket stands in the light, and logs lie
where the ground is level. So each plant is a row:

  canopy   one tree on every lidar crown top of TREE_MIN_M or taller, as tall
           as the crown is, and more between them (INFILL_M apart) where the
           canopy is closed but shows no top of its own;
  thicket  young trees and willow brush, THICKET_M apart: thickest where the
           lidar canopy is low, thin under tall trees;
  shrubs   elder, hazel, bramble, raspberry, burdock and ivy, SHRUB_M apart,
           thickest beside the water;
  wood     fallen trunks, mossy trunks, root plates, stumps and branch piles,
           WOOD_M apart, laid along the level of the slope; some of the trunks
           bridge the creek from bank to bank;
  stones   mossy granite half buried along the water;
  walls    on rock walls (canyon_wall): rock ribs sunk in the face, hazel,
           bramble and ivy on the ledges;
  ivy      beside foot trails: mats over the banks, and a sleeve of two pieces
           round the foot of some thick trunks (the game's ivy for a house
           corner, as wide as the trunk).

No counts are capped: the spacings are the limit. The models are the game's
own (Arma Reforger 1.x), chosen by look: no alder of California, no bigleaf
maple, no bay ships with it. Pale, leaning, many-stemmed birch (3sw) and crack
willow stand in for white alder beside the water, dark alder behind them, lime
for maple, hornbeam for bay and tanoak, tall spruce for redwood. Ferns, nettles
and herbs are ground cover (the canyon_floor material), not entities.

Trunks stay off road and trail beds, the water, buildings and hand-placed
objects; crowns and fronds may hang over all but the buildings. Where a plant stands depends on its place in the
world, not on the window: random numbers are hashed from a 2 m lattice.

A row is `"prefab" X Y Z Yaw 0 0 Scale [dY]`: the 9th number is metres over the
ground (logs on a bridge, sunk stones), which the Workbench plugin keeps like a
hand-placed object's. `#block x0 z0 x1 z1` lines head the rows of each
BLOCK_M square, so a tiled import reads past the others quickly.
"""
from __future__ import annotations

import os

import numpy as np

CSV_FILE = "canyon.csv"
BLOCK_M = 256
LATTICE_M = 2.0

_T = "Prefabs/Vegetation/Tree/"
_B = "Prefabs/Vegetation/Bush/"
_P = "Prefabs/Vegetation/Plant/"
_R = "Prefabs/Rocks/Granite/"
# key: (resource, height m over the ground, half width m at the ground: a trunk
# or a stem cluster for a tree, the body for the rest). Sizes: the models'
# bounding boxes in the game's files.
MODELS = {
    "alder_2f": ("{34326A41A24A1B16}" + _T + "t_alnus_glutinosa/t_alnus_glutinosa_2f.et", 13.9, 0.3),
    "alder_2s": ("{87BE91E8E84DA493}" + _T + "t_alnus_glutinosa/t_alnus_glutinosa_2s.et", 13.0, 0.3),
    "alder_3s": ("{F0B4F9601CEF4BE3}" + _T + "t_alnus_glutinosa/t_alnus_glutinosa_3s.et", 19.5, 0.5),
    "willow_2s": ("{6C788B70DF94793B}" + _T + "t_salix_fragilis/t_salix_fragilis_2s.et", 10.2, 0.8),
    "willow_3s": ("{1B72E3F82B36964B}" + _T + "t_salix_fragilis/t_salix_fragilis_3s.et", 15.7, 1.0),
    "pale_3sw": ("{DA8942CAD83BA70C}" + _T + "t_betula_pendula/t_betula_pendula_3sw.et", 12.4, 0.9),
    "pale_2sw": ("{2E810552D5E6CF78}" + _T + "t_betula_pendula/t_betula_pendula_2sw.et", 6.6, 0.5),
    "bay_2s": ("{F89B942712FD22D6}" + _T + "t_carpinus_betulus/t_carpinus_betulus_2s.et", 18.7, 0.9),
    "bay_1f": ("{D209D617451DACC3}" + _T + "t_carpinus_betulus/t_carpinus_betulus_1f.et", 13.3, 0.3),
    "bay_0s": ("{168F4536FBB8FC36}" + _T + "t_carpinus_betulus/t_carpinus_betulus_0s.et", 2.0, 0.4),
    "maple_3s": ("{C46F2709EDF643D4}" + _T + "t_tilia_cordata/t_tilia_cordata_3s.et", 28.2, 0.7),
    "redwood_3s": ("{DE7FC095F656695C}" + _T + "t_picea_abies/t_picea_abies_3s.et", 30.5, 0.7),
    "redwood_3f": ("{6DF33B3CBC51D6D9}" + _T + "t_picea_abies/t_picea_abies_3f.et", 27.6, 0.6),
    "sallow_1": ("{BA785041AC632123}" + _B + "b_salix_cinerea_1.et", 3.8, 1.2),
    "sallow_1w": ("{23C0BE9D80929DBD}" + _B + "b_salix_cinerea_1w.et", 3.0, 1.6),
    "elder_1": ("{D6EC31A48403A52A}" + _B + "b_sambucus_nigra_1.et", 2.4, 0.9),
    "elder_2": ("{BAB8054438C72A04}" + _B + "b_sambucus_nigra_2.et", 4.2, 1.2),
    "hazel_1": ("{C98A6C1C2372354E}" + _B + "b_corylus_avellana_1.et", 3.4, 0.8),
    "hazel_1l": ("{AF4BFBE29028A9FD}" + _B + "b_corylus_avellana_1l.et", 4.0, 0.8),
    "hazel_2": ("{A5DE58FC9FB6BA60}" + _B + "b_corylus_avellana_2.et", 6.2, 1.0),
    "raspberry": ("{0CA0547EB03759E1}" + _B + "b_rubus_idaeus_1s.et", 1.2, 1.0),
    "bramble_0": ("{3867099666281480}" + _P + "Rubus_Gracilis/p_rubus_gracilis_0.et", 1.1, 1.3),
    "bramble_0l": ("{8666FE99459F8ABD}" + _P + "Rubus_Gracilis/p_rubus_gracilis_0l.et", 0.7, 1.4),
    "bramble_1": ("{DDFB456F6ACD83EB}" + _P + "Rubus_Gracilis/p_rubus_gracilis_1.et", 1.6, 0.9),
    "bramble_1l": ("{F16C9611B13D65CD}" + _P + "Rubus_Gracilis/p_rubus_gracilis_1l.et", 1.5, 1.0),
    "burdock": ("{F4558B5B50D63585}" + _P + "Arctium_Lappa/p_arctium_lappa_1s.et", 1.8, 1.3),
    "ivy": ("{BAD7D94DDCF22C21}" + _P + "Hedera_Helix/p_hedera_helix_0s.et", 0.2, 1.4),
    "ivy_sleeve": ("{DDE3E01CB952BF9E}" + _P + "Hedera_Helix/p_hedera_helix_corner_02.et", 3.2, 0.8),
    # dead wood: half width is half the length; all lie along the model's Z
    "log_1": ("{EAC4A761421804BD}" + _T + "Debris/T_trunk_debris_01.et", 0.8, 4.6),
    "log_2": ("{86909381FEDC8B93}" + _T + "Debris/T_trunk_debris_02.et", 0.7, 4.3),
    "log_3": ("{630CDF78F2391CF8}" + _T + "Debris/T_trunk_debris_03.et", 2.2, 4.9),
    "log_4": ("{5E38FA40875595CF}" + _T + "Debris/T_trunk_debris_04.et", 0.7, 3.1),
    "log_5": ("{BBA4B6B98BB002A4}" + _T + "Debris/T_trunk_debris_05.et", 0.8, 2.7),
    "log_moss": ("{8368AB77B4188CD0}" + _T + "t_picea_abies/t_picea_abies_3d_fallen_mossy.et", 1.7, 11.1),
    "root_plate": ("{64D5230774EE692C}" + _T + "Debris/T_stump_debris_01.et", 1.5, 2.1),
    "branches": ("{EC86208E5412E6D2}" + _T + "Debris/BranchTrash_dec_01.et", 1.5, 2.4),
    "stump_1": ("{E6F013CCFA632ED0}" + _T + "t_picea_abies/t_picea_abies_stump_01_forest.et", 0.6, 1.0),
    "stump_2": ("{CCD4346F0C8D48FF}" + _T + "t_picea_abies/t_picea_abies_stump_02_forest.et", 2.0, 1.0),
    "stump_3": ("{14987657398E876B}" + _T + "t_picea_abies/t_picea_abies_stump_03_forest.et", 1.2, 1.0),
    "stump_4": ("{3F1FC41C8F85A9C9}" + _T + "t_carpinus_betulus/t_carpinus_betulus_stump_01.et", 0.5, 1.0),
    "stone_1": ("{FF676E917668C455}" + _R + "Granite_ForestStone_01.et", 1.0, 1.7),
    "stone_2": ("{93335A71CAAC4B7B}" + _R + "Granite_ForestStone_02.et", 1.0, 1.7),
    "stone_3": ("{76AF1688C649DC10}" + _R + "Granite_ForestStone_03.et", 1.0, 1.0),
    "rib_1": ("{2BBA69F7F0BCD76E}" + _R + "GraniteRock_01_Forest.et", 7.2, 7.9),
    "rib_2": ("{019E4E540652B141}" + _R + "GraniteRock_02_Forest.et", 8.5, 8.4),
    "rib_3": ("{D9D20C6C33517ED5}" + _R + "GraniteRock_03_Forest.et", 6.8, 12.5),
}
PREFABS = {k: v[0] for k, v in MODELS.items()}

# (model, odds beside the water, odds away from it), by the height wanted
CANOPY = (
    (11.0, (("pale_3sw", 5, 2), ("willow_2s", 3, 1), ("alder_2s", 3, 3), ("bay_2s", 2, 2), ("bay_1f", 0, 2))),
    (16.5, (("pale_3sw", 5, 2), ("willow_3s", 4, 2), ("alder_2f", 2, 2), ("alder_2s", 3, 3),
            ("bay_2s", 1, 2), ("bay_1f", 0, 2))),
    (23.0, (("alder_3s", 6, 5), ("willow_3s", 3, 1), ("bay_2s", 2, 4))),
    (99.0, (("alder_3s", 3, 2), ("maple_3s", 2, 2), ("bay_2s", 1, 2))),
)
REDWOODS = (("redwood_3s", 2, 2), ("redwood_3f", 1, 1))
THICKET = (("sallow_1", 4, 2), ("sallow_1w", 3, 1), ("bay_2s", 2, 2),
           ("pale_2sw", 3, 1), ("hazel_2", 3, 5), ("elder_2", 2, 2), ("bay_1f", 0, 1), ("alder_2s", 2, 1))
THICKET_SCALE = {"bay_1f": (0.45, 0.65), "alder_2s": (0.4, 0.6), "bay_2s": (0.28, 0.5)}
SHRUBS = (("bramble_0", 3, 3), ("bramble_0l", 3, 3), ("bramble_1", 2, 2), ("bramble_1l", 2, 2),
          ("raspberry", 2, 2), ("elder_1", 2, 2), ("hazel_1", 1, 2), ("hazel_1l", 1, 1), ("bay_0s", 0, 2),
          ("burdock", 2, 1), ("ivy", 2, 3))
LOGS = (("log_1", 3), ("log_2", 2), ("log_4", 3), ("log_5", 3), ("log_3", 2), ("log_moss", 2))
OTHER_WOOD = (("root_plate", 1), ("branches", 2), ("stump_1", 2), ("stump_2", 2), ("stump_3", 2), ("stump_4", 2))
WOOD_SCALE = {"log_moss": (0.4, 0.75), "root_plate": (0.5, 0.8), "log_3": (0.5, 0.9)}
STONES = (("stone_1", 2), ("stone_2", 2), ("stone_3", 4))
RIBS = (("rib_1", 2), ("rib_2", 2), ("rib_3", 1))
LEDGES = (("bramble_0l", 3), ("bramble_1", 2), ("hazel_1", 2), ("ivy", 1), ("raspberry", 1), ("bay_0s", 1))

# spacings, metres between stems
TREE_MIN_M = 7.0
INFILL_M = 4.2
THICKET_M = 4.2
SHRUB_M = 3.0
WOOD_M = 10.0
BRIDGE_LOG_M = 70.0         # along the creek, between trunks that lie across it
STONE_M = 4.5
STONE_SINK_MOST = 0.8       # of its height: a stone that has to go deeper is left out
RIB_M = 9.0
LEDGE_M = 3.5
STEM_GAP_M = 1.6            # a thicket stem or shrub to a tree trunk
REDWOOD_MIN_M = 27.0        # crowns this tall are redwoods where the map has redwood...
REDWOOD_SURE_M = 34.0       # ...and anywhere: no alder, maple or bay gets there
BESIDE_M = 14.0             # "beside the water"
ROAD_CLEAR_M = 0.8          # trunk to the bed of a road or trail, plus its half width
WATER_CLEAR_M = 0.5
IVY_SHADE_M = 6.0           # ivy mats lie under a canopy this tall...
IVY_PATH_M = 4.0            # ...a single one this far from a road or trail
FLAT_PATCH_DEG = 14.0       # wide bramble mats lie flat: not on steeper ground
IVY_BANK_DEG = 35.0         # an ivy mat leans with its bank up to this (grounding.KINDS)
IVY_TRAIL_M = 8.0           # ivy banks this near a foot trail...
IVY_BANK_M = 2.6            # ...with the mats this far apart...
IVY_CLUMP_M = 8.0           # ...in half the squares of this size
IVY_TRUNK_M = 10.0          # trunks this near a foot trail may carry ivy...
IVY_TRUNK_SHARE = 0.25      # ...this share of them
# trunks thick and straight enough for a sleeve: radius at chest height, at scale 1
SLEEVED = {"bay_2s": 0.31, "alder_3s": 0.46}
HOUSE_CLEAR_M = 5.0
LOG_LEVEL_M = 0.5           # the ground along a log may rise and dip this much


def hash01(ix, iz, salt: int = 0) -> np.ndarray:
    """Random numbers 0..1 fixed to whole lattice places of the world."""
    with np.errstate(over="ignore"):
        h = np.asarray(ix, "uint64") * np.uint64(0x9E3779B97F4A7C15)
        h ^= np.asarray(iz, "uint64") * np.uint64(0xC2B2AE3D27D4EB4F)
        h ^= np.uint64(salt + 1) * np.uint64(0x165667B19E3779F9)
        h = (h ^ (h >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        h = (h ^ (h >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        h ^= h >> np.uint64(31)
        return (h >> np.uint64(11)).astype("float64") / float(1 << 53)


def spread(x, z, rank, gap: float, rounds: int = 4) -> np.ndarray:
    """Points no closer than `gap` to each other: in each round a point stays
    when no free point within `gap` has a lower rank, and frees nothing near it
    for the next. Depends on the points near a point only, so a window of a map
    keeps the same ones away from its edge."""
    from scipy.spatial import cKDTree
    n = len(x)
    keep = np.zeros(n, bool)
    if not n:
        return keep
    pairs = cKDTree(np.c_[x, z]).query_pairs(gap, output_type="ndarray")
    free = np.ones(n, bool)
    for _ in range(rounds):
        p = pairs[free[pairs[:, 0]] & free[pairs[:, 1]]]
        worse = np.where(rank[p[:, 0]] > rank[p[:, 1]], p[:, 0], p[:, 1])
        win = free.copy()
        win[worse] = False
        keep |= win
        free &= ~win
        hit = pairs[win[pairs[:, 0]] | win[pairs[:, 1]]]
        free[hit.ravel()] = False
        if not free.any():
            break
    return keep


def _pick(table, beside, u) -> np.ndarray:
    """An index into `table` per point: odds in its 2nd column beside the water,
    in its last away from it."""
    out = np.zeros(len(u), int)
    for col, where in ((1, beside), (-1, ~beside)):
        odds = np.cumsum([row[col] for row in table], dtype=float)
        out[where] = np.searchsorted(odds / odds[-1], u[where], side="right").clip(0, len(table) - 1)
    return out


class _Creek:
    """The channels as points every 2 m: distance to the water, its direction."""

    def __init__(self, bundle, area):
        import re
        from scipy.spatial import cKDTree
        from .roadlayer import _layer_splines
        xy, half, dirs, s = [], [], [], []
        for n, (head, pts) in enumerate(_layer_splines(os.path.join(bundle, "rivers.layer")) or ()):
            m = re.search(r"water: ([\d.]+)", head) or re.search(r"width: ([\d.]+)", head)
            p = np.asarray(pts, float)
            seg = np.hypot(*np.diff(p, axis=0).T)
            at = np.r_[0.0, np.cumsum(seg)]
            if at[-1] < 2.0:
                continue
            q = np.arange(0.0, at[-1], 2.0)
            c = np.c_[np.interp(q, at, p[:, 0]), np.interp(q, at, p[:, 1])]
            d = np.gradient(c, axis=0) if len(c) > 1 else np.array([[1.0, 0.0]])
            d /= np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]
            xy.append(c), dirs.append(d), s.append(q)
            half.append(np.full(len(c), (float(m.group(1)) if m else 4.0) / 2.0))
        self.xy = np.concatenate(xy) if xy else np.zeros((0, 2))
        self.half = np.concatenate(half) if xy else np.zeros(0)
        self.dir = np.concatenate(dirs) if xy else np.zeros((0, 2))
        self.s = np.concatenate(s) if xy else np.zeros(0)
        self.tree = cKDTree(self.xy) if len(self.xy) else None

    def water(self, x, z) -> np.ndarray:
        """Metres from the water's edge (negative: in the water)."""
        if self.tree is None or not len(x):
            return np.full(len(x), np.inf)
        d, i = self.tree.query(np.c_[x, z])
        return d - self.half[i]

    def ashore(self, x, z, gap: float) -> tuple:
        """The points, those nearer the water than `gap` moved straight off
        their channel to it."""
        if self.tree is None or not len(x):
            return x, z
        d, i = self.tree.query(np.c_[x, z])
        short = self.half[i] + gap - d
        out = np.c_[x, z] - self.xy[i]
        n = np.c_[-self.dir[i, 1], self.dir[i, 0]]
        side = np.where((out * n).sum(axis=1) >= 0, 1.0, -1.0)[:, None]
        p = np.where((short > 0)[:, None], self.xy[i] + side * n * (self.half[i] + gap + 0.05)[:, None],
                     np.c_[x, z])
        return p[:, 0], p[:, 1]


class _Off:
    """Metres to the nearest road or trail bed (0 on one)."""

    def __init__(self, bundle, area):
        import shapely
        from .objects import bundle_roads
        from .roadlayer import FOOT_TRAILS, drawn_half_width, road_stripes
        left, bottom, _r, _t = area.bounds
        geoms, table, foot = [], road_stripes(None), []
        for ln, hw in bundle_roads(bundle, area):
            if ln is None or ln.is_empty:
                continue
            half = drawn_half_width(hw, table)         # the width the game draws, not the OSM one
            for part in getattr(ln, "geoms", [ln]):
                c = shapely.get_coordinates(shapely.segmentize(part, 25.0)) - [left, bottom]
                # in short pieces: the nearest of a few small shapes is found fast
                more = [shapely.LineString(c[i:i + 3]).buffer(half, quad_segs=3)
                        for i in range(0, len(c) - 1, 2)]
                geoms += more
                foot += more if hw in FOOT_TRAILS else []
        self.tree = shapely.STRtree(geoms) if geoms else None
        self.foot = shapely.STRtree(foot) if foot else None

    def dist(self, x, z, reach: float = 12.0, *, foot: bool = False) -> np.ndarray:
        """`foot`: to the nearest foot trail only."""
        import shapely
        out = np.full(len(x), np.inf)
        tree = self.foot if foot else self.tree
        if tree is not None and len(x):
            (i, _g), d = tree.query_nearest(shapely.points(x, z), max_distance=reach,
                                                 return_distance=True, all_matches=False)
            out[i] = d
        return out


def _sampler(bundle, area):
    """height(x, z) at local metres, as the Workbench terrain holds it, of the
    heights the bundle ships (heightmap.asc: the river channels are cut into it)."""
    from .grounding import sampler
    from .objects import bundle_ground
    return sampler(bundle_ground(bundle, area), area)


def _tops(canopy, area, zone, size_m: float = 512.0):
    """lidar_tree_tops (x, z, height) of the squares that hold some of the zone:
    a big map is mostly not canyon. A square finds the tops the whole map finds."""
    from .bundle_trees import lidar_tree_tops
    left, _b, _r, top = area.bounds
    k, cell = max(1, int(round(size_m / area.cell_m))), area.cell_m
    high = area.rows * cell
    out = [(np.zeros(0),) * 3]
    for r in range(0, area.rows, k):
        for c in range(0, area.cols, k):
            if not zone[r:r + k, c:c + k].any():
                continue
            r1, c1 = min(area.rows, r + k), min(area.cols, c + k)
            x, z, _s, h, _c = lidar_tree_tops(canopy, (left + c * cell, top - r1 * cell, left + c1 * cell,
                                                       top - r * cell), crowns=True)
            out.append((x + c * cell, z + high - r1 * cell, h))
    return tuple(np.concatenate(v) for v in zip(*out))


def _candidates(codes, want, area):
    """One point per 2 m lattice place of the world whose cell has the code
    `want`, jittered within it: (x, z local, lattice ix, iz)."""
    left, _bottom, _r, top = area.bounds
    r, c = np.nonzero(codes == want)
    e, n = left + (c + 0.5) * area.cell_m, top - (r + 0.5) * area.cell_m
    ix, iz = np.floor(e / LATTICE_M).astype("int64"), np.floor(n / LATTICE_M).astype("int64")
    if area.cell_m < LATTICE_M:
        _u, first = np.unique(np.c_[ix, iz], axis=0, return_index=True)
        ix, iz = ix[first], iz[first]
    x = (ix + hash01(ix, iz, 1)) * LATTICE_M - left
    z = (iz + hash01(ix, iz, 2)) * LATTICE_M - area.bounds[1]
    size = area.cols * area.cell_m
    ok = (x > 1) & (z > 1) & (x < size - 1) & (z < size - 1)
    return x[ok], z[ok], ix[ok], iz[ok]


def _at(grid, area, x, z):
    """Cells of a terrain grid at local points."""
    r = np.clip(((area.rows * area.cell_m - z) / area.cell_m).astype(int), 0, area.rows - 1)
    c = np.clip((x / area.cell_m).astype(int), 0, area.cols - 1)
    return grid[r, c]


def place(bundle: str, area, codes: np.ndarray, *, canopy=None, redwood=None) -> tuple[list, dict]:
    """The rows of canyon.csv for the zone `codes` (lushcanyon.lush_mask), and
    the counts. `canopy` is the lidar canopy raster, `redwood` the cells the map
    calls redwood (bool grid)."""
    from .enfusion import BUILDINGS_PNG
    from .groundedges import _png
    from .handplaced import load_clearance
    from .lushcanyon import CANOPY_CAP_M, FLOOR, WALL_V, _cover
    from .grounding import too_steep
    from .seating import seat
    left, bottom, _r, _t = area.bounds
    ground = _sampler(bundle, area)
    creek, roads = _Creek(bundle, area), _Off(bundle, area)
    houses = _png(os.path.join(bundle, "handoff", BUILDINGS_PNG), area.shape)
    if houses is not None and (houses >= 128).any():
        from scipy import ndimage
        k = 2 * int(np.ceil(HOUSE_CLEAR_M / area.cell_m)) + 1
        houses = ndimage.maximum_filter(houses, size=k) >= 128
    else:
        houses = None
    hand = load_clearance(os.path.join(bundle, "objects"), area)

    def free(x, z, road_m, water_m, hand_m=1.0):
        """Which points keep off roads, water, buildings and hand-placed objects."""
        ok = (roads.dist(x, z) > road_m) & (creek.water(x, z) > water_m)
        if houses is not None:
            ok &= ~_at(houses, area, x, z)
        if hand:
            ok &= ~hand.mask(x, z, area, hand_m)
        return ok

    def slope(x, z, d=2.0):
        gx = (ground(x + d, z) - ground(x - d, z)) / (2 * d)
        gz = (ground(x, z + d) - ground(x, z - d)) / (2 * d)
        return np.degrees(np.arctan(np.hypot(gx, gz)))

    rows: list = []

    def add(kind, key, x, z, yaw, scale, dy=None):
        y = ground(x, z)
        dy = np.zeros(len(x)) if dy is None else np.asarray(dy, float)
        for i in range(len(x)):
            rows.append({"kind": kind, "model": key[i], "prefab": PREFABS[key[i]],
                         "x": float(x[i]), "y": float(y[i] + dy[i]), "z": float(z[i]),
                         "yaw": float(yaw[i]), "scale": round(float(scale[i]), 2), "dy": float(dy[i])})

    x, z, ix, iz = _candidates(codes, FLOOR, area)
    # the lidar canopy at each place (no lidar: a closed wood 12 m tall)
    tall = np.full(len(x), np.nan)
    share = np.full(len(x), np.nan)
    if canopy and len(x):
        r = np.clip(((area.rows * area.cell_m - z) / area.cell_m).astype(int), 0, area.rows - 1)
        c = np.clip((x / area.cell_m).astype(int), 0, area.cols - 1)
        for b in np.unique((r // 1024) * 100_000 + c // 1024):
            r0, c0 = (b // 100_000) * 1024, (b % 100_000) * 1024
            got = _cover(canopy, area, r0, min(area.rows, r0 + 1024), c0, min(area.cols, c0 + 1024))
            on = ((r // 1024) * 100_000 + c // 1024) == b
            if got is not None:
                share[on] = got[0][r[on] - r0, c[on] - c0]
                tall[on] = np.where(np.isfinite(share[on]), got[1][r[on] - r0, c[on] - c0], np.nan)
    blind = ~np.isfinite(tall)
    tall = np.where(blind, 9.0 + 7.0 * hash01(ix // 12, iz // 12, 3), tall)
    share = np.where(blind, 1.0, share)
    wet = creek.water(x, z)
    ok = free(x, z, ROAD_CLEAR_M, WATER_CLEAR_M)

    from scipy.spatial import cKDTree

    def away(px, pz, ox, oz, gap):
        if not len(ox) or not len(px):
            return np.ones(len(px), bool)
        return cKDTree(np.c_[ox, oz]).query(np.c_[px, pz], distance_upper_bound=gap)[0] >= gap
    # the mapped trees of trees.csv stand wherever OSM has them
    from .bundle_trees import _read_rows
    lone = _read_rows(os.path.join(bundle, "objects", "trees.csv"))
    mx, mz = np.array([t["x"] for t in lone], float), np.array([t["z"] for t in lone], float)
    ok &= away(x, z, mx, mz, 3.0)

    # --- canopy: the crowns the lidar sees, then closed canopy between them
    tx, tz, th = (np.zeros(0),) * 3
    if canopy:
        tx, tz, th = _tops(canopy, area, codes == FLOOR)
        on = (_at(codes, area, tx, tz) == FLOOR) & (th >= TREE_MIN_M) & (th < CANOPY_CAP_M)
        tx, tz, th = tx[on], tz[on], th[on]
        # a crown over the water belongs to a tree on the bank
        tx, tz = creek.ashore(tx, tz, WATER_CLEAR_M + 0.3)
        on = free(tx, tz, ROAD_CLEAR_M, WATER_CLEAR_M, 3.0)
        on &= away(tx, tz, mx, mz, 4.0)
        tx, tz, th = tx[on], tz[on], th[on]
    n_tops = len(tx)
    on = ok & (tall >= TREE_MIN_M) & (tall < CANOPY_CAP_M) & (share >= 0.5)
    on[on] = away(x[on], z[on], tx, tz, INFILL_M)
    f = np.nonzero(on)[0]
    f = f[spread(x[f], z[f], hash01(ix[f], iz[f], 4), INFILL_M)]
    # a stem between the tops is a lower tree than the crown over it
    fh = np.clip(tall[f] * (0.7 + 0.3 * hash01(ix[f], iz[f], 5)), 6.0, 22.0)
    X, Z, H = np.r_[tx, x[f]], np.r_[tz, z[f]], np.r_[th, fh]
    jx, jz = np.floor((X + left) * 4).astype("int64"), np.floor((Z + bottom) * 4).astype("int64")
    beside = creek.water(X, Z) <= BESIDE_M
    red = _at(redwood, area, X, Z) if redwood is not None else np.zeros(len(X), bool)
    red = ((H >= REDWOOD_MIN_M) & red) | (H >= REDWOOD_SURE_M)
    key = np.empty(len(X), dtype=object)
    u = hash01(jx, jz, 6)
    lo = 0.0
    for hi, table in CANOPY:
        on = (H >= lo) & (H < hi) & ~red
        key[on] = np.array([t[0] for t in table], dtype=object)[_pick(table, beside[on], u[on])]
        lo = hi
    key[red] = np.array([t[0] for t in REDWOODS], dtype=object)[_pick(REDWOODS, beside[red], u[red])]
    hm = np.array([MODELS[k][1] for k in key], float) if len(X) else np.zeros(0)
    wide = np.array([MODELS[k][2] for k in key], float) if len(X) else np.zeros(0)
    # stem clusters are wider than a trunk: one that would reach into a bed is a single trunk
    tight = (roads.dist(X, Z) < wide + 0.4) | (creek.water(X, Z) < wide)
    swap = tight & ~red & (wide > 0.5)
    key[swap] = "alder_2f"
    hm[swap] = MODELS["alder_2f"][1]
    tree_key, tree_scale = key, np.clip(H / np.maximum(hm, 1), np.where(key == "bay_2s", 0.4, 0.7), 1.3)
    add("canopy", key, X, Z, 360 * hash01(jx, jz, 7), tree_scale)

    # --- thicket
    on = ok & (wet > 1.0)
    on[on] = away(x[on], z[on], X, Z, STEM_GAP_M + 0.6)
    young = tall < TREE_MIN_M
    odds = np.where(young, 0.95, np.where(wet < BESIDE_M, 0.55, 0.35))
    on &= hash01(ix, iz, 8) < odds
    t = np.nonzero(on)[0]
    t = t[spread(x[t], z[t], hash01(ix[t], iz[t], 9), THICKET_M)]
    t = t[roads.dist(x[t], z[t]) > 1.8]
    pick = _pick(THICKET, wet[t] <= BESIDE_M, hash01(ix[t], iz[t], 10))
    key = np.array([r_[0] for r_ in THICKET], dtype=object)[pick]
    v = hash01(ix[t], iz[t], 11)
    rng = [THICKET_SCALE.get(k, (0.75, 1.25)) for k in key]
    add("thicket", key, x[t], z[t], 360 * hash01(ix[t], iz[t], 12),
        [a + (b - a) * q for (a, b), q in zip(rng, v)])

    # --- shrubs, mats and big herbs
    on = ok & (wet > 0.8)
    on[on] = away(x[on], z[on], np.r_[X, x[t]], np.r_[Z, z[t]], STEM_GAP_M)
    on &= hash01(ix, iz, 13) < np.where(wet < 6.0, 0.6, 0.3)
    q = np.nonzero(on)[0]
    q = q[spread(x[q], z[q], hash01(ix[q], iz[q], 14), SHRUB_M)]
    key = np.array([r_[0] for r_ in SHRUBS], dtype=object)[
        _pick(SHRUBS, wet[q] <= BESIDE_M, hash01(ix[q], iz[q], 15))]
    tilt = slope(x[q], z[q])
    key[(tilt > FLAT_PATCH_DEG) & np.isin(key, ("bramble_0l", "bramble_0"))] = "bramble_1"
    key[(tilt > IVY_BANK_DEG) & (key == "ivy")] = "bramble_1"
    # ivy is one round carpet: in the open, or at a path, it reads as a green disc
    bare = (tall[q] < IVY_SHADE_M) | (roads.dist(x[q], z[q]) < IVY_PATH_M)
    key[bare & (key == "ivy")] = "raspberry"
    body = np.array([MODELS[k][2] for k in key], float) if len(q) else np.zeros(0)
    far = roads.dist(x[q], z[q]) > 0.6 * body + 0.2
    q, key = q[far], key[far]
    add("shrub", key, x[q], z[q], 360 * hash01(ix[q], iz[q], 16), 0.8 + 0.45 * hash01(ix[q], iz[q], 17))

    # --- ivy beside the foot trails: mats on the banks, sleeves round trunks
    own = key == "ivy"
    by_trail = roads.dist(x, z, foot=True)
    on = ok & (wet > 0.8) & (by_trail < IVY_TRAIL_M) & (tall >= IVY_SHADE_M)
    k = int(round(IVY_CLUMP_M / LATTICE_M))
    on &= hash01(ix // k, iz // k, 41) < 0.5
    on[on] = away(x[on], z[on], X, Z, 0.9)
    on[on] = away(x[on], z[on], x[q][own], z[q][own], IVY_BANK_M)
    i = np.nonzero(on)[0]
    tilt = slope(x[i], z[i])
    i = i[(tilt > FLAT_PATCH_DEG) & (tilt <= IVY_BANK_DEG)]
    i = i[spread(x[i], z[i], hash01(ix[i], iz[i], 42), IVY_BANK_M)]
    sc = 0.8 + 0.4 * hash01(ix[i], iz[i], 43)
    far = roads.dist(x[i], z[i]) > 0.6 * MODELS["ivy"][2] * sc
    i, sc = i[far], sc[far]
    add("ivy", ["ivy"] * len(i), x[i], z[i], 360 * hash01(ix[i], iz[i], 44), sc)
    trunk = np.array([SLEEVED.get(k_, 0.0) for k_ in tree_key]) * tree_scale
    i = np.nonzero((trunk > 0.16) & (hash01(jx, jz, 45) < IVY_TRUNK_SHARE))[0]
    i = i[roads.dist(X[i], Z[i], foot=True) < IVY_TRUNK_M]
    for side in (0.0, 180.0):
        # the piece wraps the corner of a block on its -X, +Z side: the trunk stands there
        yaw = (360 * hash01(jx[i], jz[i], 46) + side) % 360
        r_, c_, s_ = 0.9 * trunk[i], np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
        add("ivy", ["ivy_sleeve"] * len(i), X[i] + r_ * (c_ - s_), Z[i] - r_ * (s_ + c_), yaw,
            np.clip(2.1 * trunk[i], 0.35, 1.2))

    # --- dead wood
    on = ok & (hash01(ix, iz, 18) < np.where(wet < 8.0, 0.5, 0.2))
    on[on] = away(x[on], z[on], X, Z, 1.0)
    w = np.nonzero(on)[0]
    w = w[spread(x[w], z[w], hash01(ix[w], iz[w], 19), WOOD_M)]
    is_log = hash01(ix[w], iz[w], 20) < 0.6
    s = w[~is_log]
    key = np.array([r_[0] for r_ in OTHER_WOOD], dtype=object)[
        _pick(OTHER_WOOD, np.ones(len(s), bool), hash01(ix[s], iz[s], 21))]
    good = roads.dist(x[s], z[s]) > np.array([MODELS[k][2] for k in key], float) * 0.8 + 0.4 \
        if len(s) else np.zeros(0, bool)
    s, key = s[good], key[good]
    sc = np.array([np.interp(q_, (0, 1), WOOD_SCALE.get(k, (0.7, 1.1)))
                   for k, q_ in zip(key, hash01(ix[s], iz[s], 22))]) if len(s) else np.zeros(0)
    # (pressed in a little; they lie on the slope they are on: grounding.py)
    add("wood", key, x[s], z[s], 360 * hash01(ix[s], iz[s], 23), sc, np.full(len(s), -0.08))
    g = w[is_log]
    key = np.array([r_[0] for r_ in LOGS], dtype=object)[
        _pick(LOGS, np.ones(len(g), bool), hash01(ix[g], iz[g], 21))]
    sc = np.array([np.interp(q_, (0, 1), WOOD_SCALE.get(k, (0.7, 1.15)))
                   for k, q_ in zip(key, hash01(ix[g], iz[g], 22))]) if len(g) else np.zeros(0)
    half = sc * np.array([MODELS[k][2] for k in key], float) if len(g) else np.zeros(0)
    yaw, _lift, fits = _lay(x[g], z[g], half, ground, hash01(ix[g], iz[g], 23))
    ax, az = np.sin(np.radians(yaw)) * half, np.cos(np.radians(yaw)) * half
    for e in (-1, -0.5, 0.5, 1):
        fits &= roads.dist(x[g] + e * ax, z[g] + e * az) > 0.8
        fits &= away(x[g] + e * ax, z[g] + e * az, X, Z, 0.7)
        if houses is not None:
            fits &= ~_at(houses, area, x[g] + e * ax, z[g] + e * az)
    add("wood", key[fits], x[g][fits], z[g][fits], yaw[fits], sc[fits],
        np.full(int(fits.sum()), -0.05))
    n_bridge = _logs_over_creek(add, creek, codes, area, ground, roads, houses, left, bottom, (X, Z), away)

    # --- stones at the water
    on = (wet > -0.8) & (wet < 2.5) & (hash01(ix, iz, 24) < 0.5) & (roads.dist(x, z) > 1.5)
    if hand:
        on[on] = ~hand.mask(x[on], z[on], area, 1.0)
    on[on] = away(x[on], z[on], X, Z, 1.0)
    p = np.nonzero(on)[0]
    p = p[spread(x[p], z[p], hash01(ix[p], iz[p], 25), STONE_M)]
    key = np.array([r_[0] for r_ in STONES], dtype=object)[
        _pick(STONES, np.ones(len(p), bool), hash01(ix[p], iz[p], 26))]
    sc = 0.25 + 0.55 * hash01(ix[p], iz[p], 27) ** 1.6
    if len(p):
        # into a bank until no side of it hangs in the air
        sink, fits = seat(ground, x[p], z[p], sc * np.array([MODELS[k][2] for k in key]),
                          sc * np.array([MODELS[k][1] for k in key]), least=0.35 * sc, most=STONE_SINK_MOST)
        p, key, sc, sink = p[fits], key[fits], sc[fits], sink[fits]
        add("stone", key, x[p], z[p], 360 * hash01(ix[p], iz[p], 28), sc, -sink)

    # --- rock walls: ribs sunk in the face, plants on the ledges
    wx, wz, wi, wj = _candidates(codes, WALL_V, area)
    on = free(wx, wz, 3.0, 0.5, 4.0)
    wx, wz, wi, wj = wx[on], wz[on], wi[on], wj[on]
    rib = spread(wx, wz, hash01(wi, wj, 30), RIB_M)
    k = np.nonzero(rib)[0]
    key = np.array([r_[0] for r_ in RIBS], dtype=object)[
        _pick(RIBS, np.ones(len(k), bool), hash01(wi[k], wj[k], 31))]
    sc = 0.2 + 0.16 * hash01(wi[k], wj[k], 32)
    if len(k):
        reach = sc * np.array([MODELS[m][2] for m in key]) * 0.7
        around = [ground(wx[k] + reach * np.sin(a), wz[k] + reach * np.cos(a))
                  for a in np.linspace(0, 2 * np.pi, 8, endpoint=False)]
        g0 = ground(wx[k], wz[k])
        # the downhill side of the rock reaches the ground, but a third shows
        sink = np.minimum(g0 - np.min(around, axis=0), 0.6 * sc * np.array([MODELS[m][1] for m in key]))
        road_ok = roads.dist(wx[k], wz[k]) > reach + 1.5
        add("wall", key[road_ok], wx[k][road_ok], wz[k][road_ok],
            (360 * hash01(wi[k], wj[k], 33))[road_ok], sc[road_ok], -np.maximum(sink, 0.1)[road_ok])
    on = (hash01(wi, wj, 34) < 0.45)
    on[on] = away(wx[on], wz[on], wx[k], wz[k], 1.5)
    m_ = np.nonzero(on)[0]
    m_ = m_[spread(wx[m_], wz[m_], hash01(wi[m_], wj[m_], 35), LEDGE_M)]
    key = np.array([r_[0] for r_ in LEDGES], dtype=object)[
        _pick(LEDGES, np.ones(len(m_), bool), hash01(wi[m_], wj[m_], 36))]
    key[np.isin(key, ("ivy", "bramble_0l")) & (slope(wx[m_], wz[m_]) > 35)] = "bramble_1"
    add("ledge", key, wx[m_], wz[m_], 360 * hash01(wi[m_], wj[m_], 37), 0.6 + 0.5 * hash01(wi[m_], wj[m_], 38),
        np.full(len(m_), -0.15))

    # ground too steep for a piece, so that it would hang in the air: none there
    steep_ = too_steep(rows, ground, file="canyon")
    rows = [r_ for r_, s_ in zip(rows, steep_) if not s_]
    floor_ha = float((codes == FLOOR).sum()) * area.cell_m ** 2 / 1e4
    kinds: dict = {}
    models: dict = {}
    for r_ in rows:
        kinds[r_["kind"]] = kinds.get(r_["kind"], 0) + 1
        models[r_["model"]] = models.get(r_["model"], 0) + 1
    rep = {"pieces": len(rows), "by_kind": kinds, "too_steep": int(steep_.sum()), "lidar_crowns": int(n_tops),
           "logs_over_water": n_bridge,
           "trees_per_ha": round(kinds.get("canopy", 0) / floor_ha) if floor_ha else 0,
           "pieces_per_ha": round(sum(n for k_, n in kinds.items() if k_ not in ("wall", "ledge"))
                                  / floor_ha) if floor_ha else 0,
           "densest_1024m": densest(rows), "models": dict(sorted(models.items()))}
    return rows, rep


def _lay(x, z, half, ground, u):
    """(yaw, metres over the ground at the middle, fits) that lays a log of half
    length `half` on the ground: the direction, of 12, along which the ground is
    most level (which of the two ends leads is `u`). A log that still has a hump
    or a dip of more than LOG_LEVEL_M under it does not fit."""
    best = np.full(len(x), np.inf)
    yaw, lift = np.zeros(len(x)), np.zeros(len(x))
    if not len(x):
        return yaw, lift, np.zeros(0, bool)
    g0 = ground(x, z)
    for a in np.arange(0, 180, 15.0):
        r = np.radians(a)
        h = np.array([ground(x + t * half * np.sin(r), z + t * half * np.cos(r)) for t in (-1, -.5, .5, 1)])
        hi, lo = np.maximum(h.max(axis=0), g0), np.minimum(h.min(axis=0), g0)
        on = hi - lo < best
        best[on], yaw[on] = (hi - lo)[on], a + 180 * (u[on] > 0.5)
        # rest on the higher ground, pressed into it a little
        lift[on] = (0.6 * hi + 0.4 * lo - g0)[on] - 0.08
    return yaw, lift, best <= LOG_LEVEL_M


def _logs_over_creek(add, creek, codes, area, ground, roads, houses, left, bottom, trees, away) -> int:
    """Trunks across the creek, resting on both banks: one every BRIDGE_LOG_M or
    so where the banks are level with each other and a trunk reaches."""
    from .lushcanyon import FLOOR
    if creek.tree is None:
        return 0
    i = np.nonzero(_at(codes, area, creek.xy[:, 0], creek.xy[:, 1]) == FLOOR)[0]
    if not len(i):
        return 0
    x, z = creek.xy[i].T
    jx, jz = np.floor((x + left) / 2).astype("int64"), np.floor((z + bottom) / 2).astype("int64")
    half = creek.half[i] + 1.6
    nx, nz = -creek.dir[i, 1], creek.dir[i, 0]
    a, b = ground(x + nx * half, z + nz * half), ground(x - nx * half, z - nz * half)
    g0 = ground(x, z)
    low = np.minimum(a, b) - g0
    ok = (np.abs(a - b) < 0.45) & (low > 0.3) & (low < 2.5) & (half * 1.15 < 11.1 * 0.75)
    ok &= roads.dist(x, z) > half + 2.0
    for e in (-1, 1):
        ok &= away(x + e * nx * half, z + e * nz * half, *trees, 0.8)
        if houses is not None:
            ok &= ~_at(houses, area, x + e * nx * half, z + e * nz * half)
    k = np.nonzero(ok)[0]
    k = k[spread(x[k], z[k], hash01(jx[k], jz[k], 40), BRIDGE_LOG_M)]
    if not len(k):
        return 0
    yaw = np.degrees(np.arctan2(nx[k], nz[k]))
    need = half[k] * 1.15
    key = np.where(need <= 4.6 * 1.1, "log_1", "log_moss").astype(object)
    size = np.array([MODELS[m][2] for m in key])
    add("wood", key, x[k], z[k], yaw, np.clip(need / size, 0.6, 1.1), (a + b)[k] / 2 - g0[k] - 0.05)
    return len(k)


def densest(rows, size: float = 1024.0) -> int:
    """The most rows in one square of the size the streaming works in."""
    if not rows:
        return 0
    k = [(int(r["x"] // size), int(r["z"] // size)) for r in rows]
    return int(max(np.unique(np.array(k), axis=0, return_counts=True)[1]))


def csv_text(rows: list) -> str:
    """The CSV, the rows of each BLOCK_M square under a `#block` line."""
    blocks: dict = {}
    for r in rows:
        blocks.setdefault((int(r["z"] // BLOCK_M), int(r["x"] // BLOCK_M)), []).append(r)
    out = []
    for bz, bx in sorted(blocks):
        out.append(f"#block {bx * BLOCK_M} {bz * BLOCK_M} {(bx + 1) * BLOCK_M} {(bz + 1) * BLOCK_M}\n")
        for r in blocks[(bz, bx)]:
            dy = f" {r['dy']:.2f}" if abs(r["dy"]) >= 0.005 else ""
            out.append(f'"{r["prefab"]}" {r["x"]:.2f} {r["y"]:.2f} {r["z"]:.2f} {r["yaw"]:.0f} 0 0 '
                       f'{r["scale"]:g}{dy}\n')
    return "".join(out)
