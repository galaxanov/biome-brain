"""How every object is set on the ground: one rule for all kinds, the same in
the Workbench plugin (BB_Features.c, Seat) and here.

An object used to stand with its pivot on the ground under its pivot, whatever
its size. On a slope the downhill side of anything wide then hangs in the air,
and a house was sunk by half its fall though its foundation goes metres deep.

The rule works with the places where a model really touches the ground, its
feet (model_feet.py, read from the game's meshes: a foundation's edge, a
post's end, the roots), turned and scaled as the object is, on the ground as it
is at the end:

 1. lean: a piece of a fence, wall or rail pitches along its run so its two
    ends are on the ground and meet the next piece; a log lies along the
    slope; low plants, stumps and loose things lie on the plane of the ground,
    tall bushes lean a little; trees, poles and buildings stay upright (KINDS:
    lean, most). The heading never changes;
 2. level: the pivot on the ground under it. A building instead stands level
    with the high side of its ground (at most BURY_M under it, never under the
    mean): its foundation fills the low side, as a house on a hill is built.
    When no outside door can be used there, it goes down to where the first
    one can, with at most BURY_MOST_M of ground against its high side;
 3. down until no foot hangs: the lowest foot over the ground comes onto it,
    at most `sink` (a share of the object's height, or metres).

What is over after that is a gap: the ground is too steep for that object.
check_bundle measures it for every row of a bundle (report.json "grounding"),
the plugin does the same in the world at the end of every build.

A row that carries a height over the ground (the 9th number) keeps it: the
owner's, and logs over a creek. A sink (under 0) of a generated row is the
least: the rule may take that rock deeper. Outcrops (outcrops.py) and bridges
hold their own place. A hand-placed row without a height keeps its pivot on the
ground and only goes down.
"""
from __future__ import annotations

import json
import os
import re
from typing import NamedTuple

import numpy as np

from .bridge_models import ADDON

PLUGIN_TABLE = os.path.normpath(os.path.join(
    ADDON, "..", "scripts", "WorkbenchGame", "BiomeBrain", "BB_ModelFeet.c"))
TOLERANCE_M = 0.10       # a gap up to this is not seen
WARN_M = 0.25            # one over this is reported as floating
BRUSH_LEAN_DEG = 40.0    # closed brush (a bush whose row has a sink, brush.py) leans up to this
HOUSE_CLEAR_M = 1.0      # plants, dead wood and stones keep this far off a building's model
BURY_M = 0.3             # the ground stands this high against a building's high side...
BURIED_SHARE = 0.2       # less than this of its height showing: buried
BURY_MOST_M = 1.2        # ...and at most this high, where that makes a door usable
DOOR_UP_M = 0.45         # a door is used when the ground is at most this far under the model's
DOOR_IN_M = 0.25         # ... ground line, and at most this far over its sill


class Kind(NamedTuple):
    lean: str            # "", "x" (along the model's X), "z" (along its Z), "plane"
    most: float          # degrees it leans at most
    sink: float          # share of its height it goes down at most...
    sink_m: float        # ...and metres


KINDS = {
    "building": Kind("", 0.0, 1.0, 6.0),
    "piece": Kind("x", 40.0, 0.5, 0.6),
    "fence": Kind("x", 25.0, 0.5, 0.6),   # a piece made for a slope (wirefence.py): tilts by the rest
    "pole": Kind("", 0.0, 0.2, 1.0),
    "tree": Kind("", 0.0, 0.12, 1.2),
    "bush": Kind("plane", 20.0, 0.35, 1.0),
    "mat": Kind("plane", 35.0, 0.35, 0.5),
    "log": Kind("z", 35.0, 0.5, 0.6),
    "stump": Kind("plane", 25.0, 0.6, 0.8),
    "rock": Kind("", 0.0, 0.75, 3.0),
    "prop": Kind("plane", 15.0, 0.35, 0.5),
    "own": Kind("", 0.0, 0.0, 0.0),     # stands where it was put (stairs down a bluff)
}
# how far out of its middle a kind's feet are taken: a round stone and the
# drooping leaves of a bush do not reach the ground at their rim
FOOT_SHARE = {"rock": 0.75, "bush": 0.7, "mat": 0.8}


def kind_of(resource: str, bounds) -> str:
    """The kind of a model, from its place in the game's files and its box."""
    name = resource.rsplit("/", 1)[-1]
    size = np.asarray(bounds[3:], float) - np.asarray(bounds[:3], float)
    if "/BiomeBrain/ShoreRocks/" in resource:
        return "rock"
    if "/BiomeBrain/" in resource or "Stairs" in name:
        return "own"
    if "/Rocks/" in resource:
        return "rock"
    if "/Vegetation/" in resource:
        if re.search(r"stump|BranchTrash", name, re.I):
            return "stump"
        if re.search(r"debris|fallen", name, re.I):
            return "log"
        if "/Tree" in resource or re.search(r"hedera_helix_(?:corner|wall)", name):   # ivy on a trunk: upright
            return "tree"
        return "bush" if bounds[4] > 2.2 else "mat"
    if re.search(r"/Walls/|/Barriers/|DoorSet_\w*(?:Fence|Gate)|RetainingWall", resource):
        return "piece"
    if re.search(r"/Power/Powerlines/|/Powerlines/|Lamp|/Signs/|Tower|[Pp]ole(?:_|\b)|Flag", resource) \
            and max(size[0], size[2]) < 5:
        return "pole"
    if resource.split("}")[-1].startswith("Prefabs/Structures/") and bounds[1] < -0.8 \
            and max(size[0], size[2]) > 1.2:
        return "building"
    # what is set into the ground (a mailbox's post, a phone booth) stays upright
    return "pole" if bounds[1] < -0.2 else "prop"


def span_of(resource: str, kind: str, bounds) -> tuple:
    """(from, to) of a piece along its run: its nominal length from the pivot
    where the pivot is at its start (a piece overlaps the next a little), else
    its box."""
    if kind == "log":
        return float(bounds[2]), float(bounds[5])
    lo, hi = float(bounds[0]), float(bounds[3])
    if kind == "piece" and lo > -0.7:
        m = re.search(r"_(\d+)m(?:_|\.)", resource.rsplit("/", 1)[-1])
        n = float(m[1]) if m else hi
        return 0.0, n if abs(n - hi) < 1.0 else hi
    return lo, hi


def feet_table() -> dict:
    """{GUID: (kind, height, span, feet array, doors array)}."""
    global _TABLE
    if _TABLE is None:
        from .model_feet import FEET
        _TABLE = {r[1:17]: (v[0], v[1], v[2], np.array(v[3], float).reshape(-1, 3),
                            np.array(v[4], float).reshape(-1, 3)) for r, v in FEET.items()}
    return _TABLE


_TABLE = None


def model(resource: str):
    """The row of feet_table for a resource name, or None."""
    return feet_table().get(resource[1:17]) if resource.startswith("{") else None


class Seat(NamedTuple):
    y: np.ndarray        # height of the pivot
    up: np.ndarray       # (n, 2): the ground line's rise per metre along the model's X and Z
    gap: np.ndarray      # metres the worst foot hangs over the ground (under 0: all are in it)
    bury: np.ndarray     # metres the highest ground at the feet stands over the model's ground line
    ground: np.ndarray   # the ground under the pivot


def _axes(yaw, up):
    """The model's right, up and forward axes in the world, (n, 3) each. The
    forward axis rises in its own vertical plane, so the yaw stays what it was
    and seating again gives the same."""
    r = np.radians(yaw)
    s, c = np.sin(r), np.cos(r)
    zero = np.zeros_like(s)
    right0, fwd0 = np.stack([c, zero, -s], 1), np.stack([s, zero, c], 1)
    n = -up[:, :1] * right0 - up[:, 1:] * fwd0 + np.array([0.0, 1.0, 0.0])
    n /= np.linalg.norm(n, axis=1)[:, None]
    fwd = fwd0 + up[:, 1:] * np.array([0.0, 1.0, 0.0])
    fwd /= np.linalg.norm(fwd, axis=1)[:, None]
    return np.cross(n, fwd), n, fwd


def _points(axes, scale, pts):
    """Model points (m, 3: x, z, y) as offsets from the pivot, (n, m, 3)."""
    right, up, fwd = axes
    p = pts[None] * np.asarray(scale, float)[:, None, None]
    return p[..., :1] * right[:, None] + p[..., 2:] * up[:, None] + p[..., 1:2] * fwd[:, None]


def lean(kind, span, feet, ground, x, z, yaw, scale, most_deg=None):
    """(n, 2): how the ground rises along the model's X and Z, as far as the
    kind leans (or most_deg). A span with a third number is of a piece whose own
    line rises that much per metre: it turns only by the difference."""
    k = KINDS[kind]
    out = np.zeros((len(x), 2))
    if not k.lean:
        return out
    flat = _axes(yaw, out)

    def at(px, pz):
        o = _points(flat, scale, np.array([[px, pz, 0.0]]))[:, 0]
        return ground(x + o[:, 0], z + o[:, 2])
    if k.lean in "xz":
        a, b = span[:2]
        run = (b - a) * scale
        axis = 0 if k.lean == "x" else 1
        out[:, axis] = (at(b, 0.0) - at(a, 0.0) if axis == 0 else at(0.0, b) - at(0.0, a)) / run
        if len(span) > 2:
            out[:, axis] = (out[:, axis] - span[2]) / (1 + out[:, axis] * span[2])
    else:
        half = np.maximum(np.abs(feet[:, :2]).max(0), 0.2)
        for axis, h in enumerate(half):
            e = (h, 0.0) if axis == 0 else (0.0, h)
            out[:, axis] = (at(*e) - at(-e[0], -e[1])) / (2 * h * scale)
    most = np.tan(np.radians(k.most if most_deg is None else most_deg))
    much = np.hypot(out[:, 0], out[:, 1])
    return out * np.where(much > most, most / np.maximum(much, 1e-9), 1.0)[:, None]


def seat(kind, height, span, feet, doors, ground, x, z, yaw, scale, *, hand=False, sink=None) -> Seat:
    """Where the rule puts n objects of one model. ground(x, z) -> heights.
    sink: the least each goes down under the ground at its pivot (a rock's)."""
    x, z, yaw, scale = (np.asarray(v, float) for v in (x, z, yaw, scale))
    k = KINDS[kind]
    most_deg = None
    if sink is not None and kind in ("bush", "mat"):
        most_deg = np.where(np.asarray(sink, float) > 0, BRUSH_LEAN_DEG, k.most)
    up = lean(kind, span, feet, ground, x, z, yaw, scale, most_deg)
    p = _points(_axes(yaw, up), scale, feet)
    g = ground((x[:, None] + p[..., 0]).ravel(), (z[:, None] + p[..., 2]).ravel()).reshape(p.shape[:2])
    g0 = ground(x, z)
    need = (g - p[..., 1]).min(1)                    # with the pivot here no foot hangs
    level = g0
    if kind == "building" and not hand:
        level = np.maximum(g.mean(1), g.max(1) - BURY_M)
    elif k.lean and k.lean in "xz":                  # the line from end to end, at the pivot
        a = _points(_axes(yaw, up), scale, np.array([[span[0], 0.0, 0.0] if k.lean == "x"
                                                     else [0.0, span[0], 0.0]]))[:, 0]
        level = ground(x + a[:, 0], z + a[:, 2]) - a[:, 1]
    most = np.minimum(k.sink * height * scale, k.sink_m)
    if sink is not None:
        level = level - sink
        most = np.maximum(most - sink, 0)
    y = np.maximum(np.minimum(level, need), level - most)
    if kind == "building" and not hand and len(doors):
        g, sill = _before_doors(doors, ground, x, z, yaw, scale)
        at = np.minimum(g + DOOR_UP_M, y[:, None])
        open_ = (at >= g - sill - DOOR_IN_M) & (at >= y[:, None] - (BURY_MOST_M - BURY_M))
        y = np.where(open_.any(1), np.where(open_, at, -np.inf).max(1), y)
    return measure(feet, ground, x, z, yaw, scale, y, up, kind)


def measure(feet, ground, x, z, yaw, scale, y, up, kind="") -> Seat:
    """The gap and the bury of objects that stand at y, leaning `up`."""
    x, z, yaw, scale, y = (np.asarray(v, float) for v in (x, z, yaw, scale, y))
    p = _points(_axes(yaw, up), scale, feet)
    g = ground((x[:, None] + p[..., 0]).ravel(), (z[:, None] + p[..., 2]).ravel()).reshape(p.shape[:2])
    gap = (y[:, None] + p[..., 1] - g).max(1)
    line = p[..., 1] - _points(_axes(yaw, up), scale, feet * [1, 1, 0])[..., 1]
    return Seat(y, up, gap, (g - (y[:, None] + p[..., 1] - line)).max(1), ground(x, z))


def _before_doors(doors, ground, x, z, yaw, scale):
    """(ground before each door, its sill over the pivot), (n, doors) each."""
    p = _points(_axes(yaw, np.zeros((len(x), 2))), scale, doors)
    g = ground((x[:, None] + p[..., 0]).ravel(), (z[:, None] + p[..., 2]).ravel())
    return g.reshape(p.shape[:2]), p[..., 1]


def doors_open(doors, ground, x, z, yaw, scale, y) -> np.ndarray:
    """How many of a building's outside doors one can walk through: the ground
    before it neither stands over the sill nor lies a step under the model's own."""
    x, z, yaw, scale, y = (np.atleast_1d(np.asarray(v, float)) for v in (x, z, yaw, scale, y))
    if not len(doors):
        return np.zeros(len(x), int)
    g, sill = _before_doors(doors, ground, x, z, yaw, scale)
    return ((y[:, None] - g <= DOOR_UP_M + 1e-6) & (g - y[:, None] - sill <= DOOR_IN_M + 1e-6)).sum(1)


# ---------------------------------------------------------------------------
# The ground of a bundle
# ---------------------------------------------------------------------------
def corner_weights(u, v):
    """How much the south-west, south-east, north-west and north-east vertex of
    a terrain cell count at (u, v), its place in the cell from west and from
    south (0..1). Workbench draws a cell as two flat triangles that meet on the
    line from the south-east to the north-west vertex; the bilinear surface
    between the four is up to a quarter of the cell's twist beside it (0.3 m on
    a 2 m cell of a gully). Measured on the 60,000 objects of a built world:
    the split gives their heights to 2 cm, bilinear to 27 cm."""
    low = u + v <= 1
    return (np.where(low, 1 - u - v, 0.0), np.where(low, u, 1 - v),
            np.where(low, v, 1 - u), np.where(low, 0.0, u + v - 1))


def sampler(dem, area):
    """ground(x, z) at local metres as the Workbench terrain holds it: sample
    (column, row from the south) is the terrain's vertex at (column * cell,
    row * cell) (Write-TerrainHeights.ps1, handplaced.ground_at), not a cell's
    middle; between them corner_weights. Off the map: its edge."""
    dem = np.where(np.isfinite(dem) & (dem > -9000), dem, 0.0).astype("float32")
    (rows, cols), cell = dem.shape, float(area.cell_m)

    def at(x, z):
        x, z = np.asarray(x, float), np.asarray(z, float)
        if not x.size:
            return np.zeros(x.shape)
        fx, fz = np.clip(x / cell, 0, cols - 1), np.clip(z / cell, 0, rows - 1)
        c = np.minimum(fx.astype("int64"), max(cols - 2, 0))
        s = np.minimum(fz.astype("int64"), max(rows - 2, 0))
        e, n = np.minimum(c + 1, cols - 1), np.minimum(s + 1, rows - 1)
        sw, se, nw, ne = corner_weights(fx - c, fz - s)
        return (sw * dem[rows - 1 - s, c] + se * dem[rows - 1 - s, e]
                + nw * dem[rows - 1 - n, c] + ne * dem[rows - 1 - n, e])
    return at


def door_side(prefab, x, z, yaw, scale, ground) -> tuple:
    """How good a place is for a building, higher is better: (a door one can
    use, not buried, no gap)."""
    m = model(prefab)
    if m is None or m[0] != "building":
        return (True, True, True)
    kind, height, span, feet, doors = m
    s = seat(kind, height, span, feet, doors, ground, [x], [z], [yaw], [scale])
    n = doors_open(doors, ground, x, z, yaw, scale, s.y)[0] if len(doors) else 1
    return (bool(n), bool(s.bury[0] <= BURY_MOST_M + 0.05), bool(s.gap[0] <= TOLERANCE_M))


# ---------------------------------------------------------------------------
# The plugin's copy of the table
# ---------------------------------------------------------------------------
def plugin_table() -> str:
    """The text of BB_ModelFeet.c."""
    from .model_feet import FEET

    def num(v):
        s = f"{v:.2f}".rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    part = 80
    rows = [(r[1:17], v) for r, v in FEET.items()]
    out = ["// Biome Brain: where each model touches the ground. Made by scripts/measure_feet.py",
           "// from src/biome_brain/model_feet.py: do not edit by hand.",
           "//",
           "// GUID -> \"kind height from to feet x z y x z y ... x z sill ...\" (model metres;",
           "// feet: how many feet there are, the outside doors follow them; grounding.py)",
           "class BB_ModelFeet", "{",
           "\tstatic void Fill(notnull map<string, string> t)", "\t{"]
    out += [f"\t\tFill{i}(t);" for i in range(0, (len(rows) + part - 1) // part)]
    out += ["\t}"]
    for i in range(0, len(rows), part):
        out += ["", f"\tprotected static void Fill{i // part}(notnull map<string, string> t)", "\t{"]
        for guid, (kind, height, span, feet, doors) in rows[i:i + part]:
            vals = " ".join(num(v) for v in (height, *span, len(feet),
                                             *(c for f in tuple(feet) + tuple(doors) for c in f)))
            out.append(f'\t\tt.Set("{guid}", "{kind} {vals}");')
        out.append("\t}")
    return "\n".join(out + ["}", ""])


def write_plugin_table(path: str = PLUGIN_TABLE) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(plugin_table())


# ---------------------------------------------------------------------------
# The floating check of a bundle
# ---------------------------------------------------------------------------
# what the plugin places for a PLACEHOLDER_<KEY> nobody mapped (BB_Features.c
# DefaultObjectPrefab; a test compares them)
PLACEHOLDERS = {
    "TREE": "{C1F4CA4F9D788CE5}", "BUSH_A": "{124518D13290A687}", "BUSH_B": "{1F1980176A5052DC}",
    "BUSH_C": "{5D1A7A4A41161E8A}", "CHAPARRAL_A": "{23C0BE9D80929DBD}",
    "CHAPARRAL_B": "{A43BE7E364B5CD67}", "CHAPARRAL_C": "{C98A6C1C2372354E}",
    "BRUSH_MAT": "{A43BE7E364B5CD67}", "BRUSH_LOW": "{B9D966CCC7F6DF22}",
    "BRUSH_MOUND": "{23C0BE9D80929DBD}", "BRUSH_TALL": "{BA785041AC632123}",
    "ROCK_A": "{07FBB9A2F51332E4}", "ROCK_B": "{6BAF8D4249D7BDCA}", "ROCK_C": "{735E970ACBB1B473}"}
FILES = ("buildings", "fences", "roadside_fences", "walls", "trees", "scrub", "rocks", "canyon",
         "outcrops", "powerlines", "powertowers", "guardrails", "sites", "handplaced")
ROCK_SINK_M = 0.25       # rocks.csv placeholders without a sink (BB_Features.c)
_ROW = re.compile(r'"([^"]+)" (.+)')


def _mapped(odir) -> dict:
    """{placeholder: resource}, the bundle's prefab_mapping.json over the defaults."""
    out = {"PLACEHOLDER_" + k: g for k, g in PLACEHOLDERS.items()}
    try:
        with open(os.path.join(odir, "prefab_mapping.json"), encoding="utf-8") as f:
            for k, e in json.load(f).items():
                p = e.get("prefab") if isinstance(e, dict) else e
                p = p[0] if isinstance(p, list) and p else p
                if isinstance(p, str) and p.startswith("{"):
                    out["PLACEHOLDER_" + k.upper()] = p
    except (OSError, ValueError, AttributeError):
        pass
    return out


def seat_rows(prefabs, x, z, yaw, scale, ground, *, offset=None, file="", mapped=None) -> dict:
    """Seat rows of one CSV as the plugin will: {"gap", "buried", "held",
    "no_door", "known"}, arrays in row order (held and unknown rows: gap nan)."""
    n = len(prefabs)
    x, z, yaw, scale = (np.asarray(v, float) for v in (x, z, yaw, scale))
    has = np.zeros(n, bool) if offset is None else np.isfinite(offset)
    off = np.where(has, offset, 0.0) if offset is not None else np.zeros(n)
    mapped = mapped or {"PLACEHOLDER_" + k: g for k, g in PLACEHOLDERS.items()}
    out = {"gap": np.full(n, np.nan), "buried": np.zeros(n, bool), "held": np.zeros(n, bool),
           "no_door": np.zeros(n, bool), "known": np.zeros(n, bool)}
    names, which = np.unique(np.asarray(prefabs, dtype=object).astype(str), return_inverse=True)
    for i, name in enumerate(names):
        k = np.nonzero(which.ravel() == i)[0]
        m = model(mapped.get(name, name))
        if m is None:
            out["held"][k] = "/BiomeBrain/" in name or "Stairs" in name
            out["known"][k] = out["held"][k]
            continue
        out["known"][k] = True
        hold = (has[k] & (off[k] != 0)) if file == "handplaced" else off[k] > 0
        hold |= m[0] == "own"
        out["held"][k] = hold
        k = k[~hold]
        if not len(k):
            continue
        kind, height, _span, _feet, doors = m
        sink = np.maximum(-off[k], 0)
        if file == "rocks" and name.startswith("PLACEHOLDER_"):
            sink = np.where(has[k], sink, ROCK_SINK_M)
        s = seat(kind, height, _span, _feet, doors, ground, x[k], z[k], yaw[k], scale[k],
                 hand=file == "handplaced", sink=sink)
        out["gap"][k] = s.gap
        if kind == "building":
            out["buried"][k] = s.bury > BURY_MOST_M + 0.05
            if len(doors):
                out["no_door"][k] = doors_open(doors, ground, x[k], z[k], yaw[k], scale[k], s.y) == 0
        else:
            top = s.y + height * scale[k] * _axes(yaw[k], s.up)[1][:, 1]
            out["buried"][k] = top - s.ground < BURIED_SHARE * height * scale[k]
    return out


def too_steep(rows, ground, *, file="") -> np.ndarray:
    """Which generated plants and rocks (dicts of a CSV writer) would still hang
    over WARN_M when seated: the ground is too steep for them, nothing grows or
    lies there."""
    if not rows:
        return np.zeros(0, bool)
    off = np.array([r["dy"] if r.get("dy") is not None else np.nan for r in rows], float)
    got = seat_rows([r["prefab"] for r in rows], *([r.get(k, 1.0 if k == "scale" else 0.0) for r in rows]
                                                   for k in ("x", "z", "yaw", "scale")),
                    ground, offset=off, file=file)
    return np.nan_to_num(got["gap"], nan=-1.0) > WARN_M - 0.02      # (a CSV rounds to the cm)


def clear_buildings(bundle: str, *, margin=HOUSE_CLEAR_M, log=print) -> dict:
    """Take the plants, dead wood and stones out of the houses: rows of
    scrub.csv, canyon.csv and rocks.csv that stand within `margin` of a
    building's model as it was placed. (They kept off the mapped outline; a
    model may be a fifth larger than that, and stand a little beside it.) The
    wide brush mounds keep most of their crown off too. {csv name: rows gone}."""
    import shapely
    from .brush import PREFIX, crown_radius
    odir, polys = os.path.join(bundle, "objects"), []

    def rows(name):
        path = os.path.join(odir, name + ".csv")
        if not os.path.exists(path):
            return [], []
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
        hits = [_ROW.match(ln) for ln in lines]
        return lines, [(m[1], [float(t) for t in m[2].split()]) if m else None for m in hits]

    for row in rows("buildings")[1]:
        m = model(row[0]) if row else None
        if m is None:
            continue
        x, _y, z, yaw = row[1][:4]
        s = row[1][6] if len(row[1]) > 6 else 1.0
        fx, fz, t = m[3][:, 0] * s, m[3][:, 1] * s, np.radians(yaw)
        polys.append(shapely.MultiPoint(np.c_[x + fx * np.cos(t) + fz * np.sin(t),
                                              z - fx * np.sin(t) + fz * np.cos(t)]).convex_hull)
    out = {}
    if not polys:
        return out
    tree = shapely.STRtree(polys)
    for name in ("scrub", "canyon", "rocks"):
        lines, got = rows(name)
        at = [i for i, r in enumerate(got) if r]
        if not at:
            continue
        reach = np.array([margin + (0.7 * crown_radius(got[i][0], got[i][1][6])
                                    if got[i][0].startswith(PREFIX) else 0.0) for i in at])
        pts = shapely.points([got[i][1][0] for i in at], [got[i][1][2] for i in at])
        gone = {at[k] for k in tree.query(pts, predicate="dwithin", distance=reach)[0]}
        if gone:
            with open(os.path.join(odir, name + ".csv"), "w", encoding="utf-8", newline="\n") as f:
                f.writelines(ln for i, ln in enumerate(lines) if i not in gone)
            out[name] = len(gone)
    if out:
        log("  ground : taken out of the houses: " + ", ".join(f"{n} {k}" for k, n in out.items()))
    return out


def _standing(names, v, ground) -> dict:
    """outcrops.csv: rows that bring their own lean and sink (outcrops.seat),
    measured as they stand, in the form of seat_rows."""
    n = len(names)
    out = {"gap": np.full(n, np.nan), "buried": np.zeros(n, bool), "held": np.zeros(n, bool),
           "no_door": np.zeros(n, bool), "known": np.zeros(n, bool)}
    which = np.array(names, dtype=object)
    for name in set(names):
        k, m = np.nonzero(which == name)[0], model(name)
        if m is None:
            continue
        out["known"][k] = True
        x, z, scale = v[k, 0], v[k, 2], v[k, 6]
        s = measure(m[3], ground, x, z, v[k, 3], scale, v[k, 1],
                    np.tan(np.radians(v[k][:, [5, 4]])), m[0])
        out["gap"][k] = s.gap
        top = s.y + m[1] * scale * _axes(v[k, 3], s.up)[1][:, 1]
        out["buried"][k] = top - s.ground < BURIED_SHARE * m[1] * scale
    return out


def check_bundle(bundle: str, area, *, log=print) -> dict:
    """The floating check: every row of the bundle's object CSVs seated on its
    final heights as the plugin will do it. Per file the count, the worst gap,
    how many hang over TOLERANCE_M and WARN_M, how many are buried, hold a
    height of their own or (houses) have no door one can use, and the worst
    places. For report.json ("grounding"); a WARNING when anything floats."""
    from .objects import bundle_ground
    odir = os.path.join(bundle, "objects")
    paths = [(f, os.path.join(odir, f + ".csv")) for f in FILES]
    paths = [(f, p) for f, p in paths if os.path.exists(p)]
    if not paths or not os.path.exists(os.path.join(bundle, "heightmap.asc")):
        return {}
    ground, mapped = sampler(bundle_ground(bundle, area), area), _mapped(odir)
    rep, places, unknown = {}, [], {}
    for file, path in paths:
        names, vals = [], []
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = _ROW.match(line)
                if m:
                    v = [float(t) for t in m[2].split()]
                    names.append(m[1])
                    vals.append((v + [0.0] * 3)[:6] + [v[6] if len(v) > 6 else 1.0,
                                                      v[7] if len(v) > 7 else np.nan])
        if not names:
            continue
        v = np.array(vals, float)
        got = _standing(names, v, ground) if file == "outcrops" else \
            seat_rows(names, v[:, 0], v[:, 2], v[:, 3], v[:, 6], ground, offset=v[:, 7],
                      file=file, mapped=mapped)
        for i in np.nonzero(~got["known"])[0]:
            unknown[names[i]] = unknown.get(names[i], 0) + 1
        gap = np.nan_to_num(got["gap"], nan=-np.inf)
        rep[file] = {"count": len(names), "worst_gap_m": round(float(gap.max()), 2) if
                     np.isfinite(gap.max()) else None,
                     "over_10cm": int((gap > TOLERANCE_M).sum()), "floating": int((gap > WARN_M).sum()),
                     "buried": int(got["buried"].sum()), "held": int(got["held"].sum())}
        if file == "buildings":
            rep[file]["no_usable_door"] = int(got["no_door"].sum())
        for i in np.argsort(-gap)[:20]:
            if gap[i] > WARN_M:
                places.append({"file": file, "gap_m": round(float(gap[i]), 2), "x": v[i, 0],
                               "z": v[i, 2], "prefab": names[i].rsplit("/", 1)[-1]})
    places.sort(key=lambda p: -p["gap_m"])
    n = sum(r["floating"] for r in rep.values())
    total = sum(r["count"] for r in rep.values())
    out = {"floating": n, "objects": total, "by_file": rep, "worst": places[:20]}
    if unknown:
        out["models_not_measured"] = unknown
        log(f"  ground : note: {len(unknown)} models are not in model_feet.py and are seated by their "
            "box (scripts/measure_feet.py adds them)")
    if n:
        log(f"  ground : WARNING: {n} of {total} objects hang more than {WARN_M} m off the ground "
            f"(worst {places[0]['gap_m']} m, {places[0]['file']} at {places[0]['x']:.0f} "
            f"{places[0]['z']:.0f}); the places are in report.json (grounding)")
    else:
        log(f"  ground : {total} objects, none hangs over {WARN_M} m off the ground")
    return out
