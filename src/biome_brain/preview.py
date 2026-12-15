"""biome-brain preview: a top-down picture of a bundle's ground paint and
objects, and checks for the look defects found in the game, in seconds and
without Workbench.

The ground is painted the way Enfusion/tools/Write-SurfaceLayers.ps1 paints
it, step for step: each surface_<name>.png resampled (bilinear) to the
terrain's layer grid (half a terrain cell: 1 m on a 2 m map), softened with
the same box blur, layered bottom to top with the same weights, the sea floor
below sea level, then cut to 5 materials per 64 m block the same way (the
weakest go, a like material takes their ground). So the dominant material of
every layer pixel and the count of blocks over 5 materials are those of the
real script. Its material table and families are read from the script itself.

The colour of a material is an estimate: the mean colour of its texture (from
the installed game, src/biome_brain/preview_palette.json) times its Color,
blended with the satellite map by its SatMapBlend; a material that grows
blades is half blade colour (blade texture x Color, blended by SatMapLerp).
Clutter (the plants of a ClutterConfig), lighting, the far textures, relief
and the 3D view are not drawn.

Reads only: it takes no build lock and writes only into --out.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
TOOLS = os.path.join(REPO, "enfusion", "tools")
ADDON = os.path.join(REPO, "enfusion", "addon")
WSL_SCRIPT = os.path.join(TOOLS, "Write-SurfaceLayers.ps1")
PALETTE = os.path.join(HERE, "preview_palette.json")
ZONES = os.path.join(HERE, "preview_zones.json")

SEABED = "{E9483C91F7CE3928}Terrains/Common/Surfaces/SeaBed_01.emat"
SEA_LEVEL = 0.0
BLADE_SHARE = 0.5            # top-down share of blades over a grass material's ground
SAT_BLUR_M = 8.0             # the satellite under the paint field (hard-edge check)
STRIP = 256                  # layer rows per strip (a multiple of the 64-px block)
THREADS = 8                  # strips painted at once (numpy lets go of the GIL)

# Thresholds. Tuned on the Point Sur test window (bench/fastloop/preview),
# where the first ground batch's judges found the defects in the game.
DEFAULTS = {
    "straight_run_m": 24.0,       # a straight patch border is one this long on one cell edge
    "straight_share": 0.12,       # ... and a surface fails when this share of its border is
    "stair_step_m": 8.0,          # a stair is runs this long, each with a neighbour as long
    "stair_share": 0.10,
    "edge_min_border_m": 400.0,   # surfaces with less border than this are not judged
    "patch_min_m2": 24.0,
    "patch_max_m2": 3000.0,
    "patch_isolation_m": 12.0,
    "disc_roundness": 0.62,       # area / circle on the longest axis
    "disc_solidity": 0.88,
    "rect_fill": 0.86,            # area / smallest enclosing rectangle
    "rect_min_side_m": 8.0,
    "small_patch_max": 40,        # isolated small patches per km2 before failing
    "disc_max": 2,                # discs/rectangles per km2 before failing
    "hard_edge_contrast": 60.0,   # RGB distance across a 7 m blend that reads as a hard edge
    "hard_edge_m_per_ha": 90.0,   # hard-edge metres per hectare in a 64 m block that flag it
    "hard_edge_blocks_max": 0.005, # share of land blocks that may be flagged
    "pale_contrast": 35.0,        # 0-255 brighter than the grass within 40 m: a pale spot
    "pale_min_m2": 40.0,
    "pale_share": 0.0012,         # share of the dry grass in pale spots
    "dune_max_elev_m": 40.0,      # enfusion.DUNE_MAX_ELEV_M
    "dune_max_sea_m": 600.0,      # enfusion.DUNE_MAX_COAST_M
    "rock_min_slope_deg": 15.0,
    "cut_bank_min_slope_deg": 20.0,   # groundedges rules: 30 degrees and up
    "rocky_grass_min_slope_deg": 18.0, # headland: 28 +- 3 degrees
    "verge_reach_m": 14.0,        # from the road's edge (the bed's shoulder + 4 m + the 2 m cells)
    "fence_reach_m": 8.0,         # ... or from a fence piece (output.verge.fences)
    "fringe_reach_m": 30.0,       # creek fringe this far from any creek line is misplaced
    "wrong_place_ha": 0.25,       # hectares of a misplaced surface before failing
    "road_core_share": 0.02,      # share of the road core painted with something else
    "green_hue": (50.0, 170.0),   # degrees: a patch that reads green (with the photo)
    "green_sat": 0.12,            # HSV saturation of a green patch (with the photo)
    "green_contrast": 18.0,       # a material this many hue degrees greener than the dry grass
    "green_min_m2": 400.0,
    "block_over5_share": 0.05,
    "block_over5_growth": 0.25,   # with --against: more over-5 blocks than this share up
}

# surfaces that are linear by nature: no edge or patch-shape checks on them
LINEAR_SURFACES = ("road_bed", "riverbed", "asphalt", "gravel", "dirt", "verge", "cut_bank",
                   "creek_fringe", "shoulder")
# materials whose own edge is expected to be sharp (roads, water, cliffs)
HARD_OK_SURFACES = ("road_bed", "riverbed", "rock", "asphalt", "gravel", "dirt", "water_edge")
ROAD_SIDE_SURFACES = ("verge", "cut_bank", "creek_fringe", "shoulder")
# under the trees: the forest floors' edges are hidden by the canopy
CANOPY_SURFACES = ("forest_floor", "pine_floor", "redwood_floor")
# grass-like ground that the green-patch check judges (with the script's grass family)
GREEN_CANDIDATES = ("grass", "dry_grass_green", "dune", "water_edge", "crop", "verge")
GREEN_MEANT = ("creek_fringe",)          # green on purpose, beside a creek: not a finding
SAND_SURFACES = ("sand", "dune")
PAVED_SURFACES = ("road_bed", "asphalt", "gravel", "dirt", "riverbed", "rock", "sand")
UNDERWATER_OK = ("riverbed", "water_edge", "sand", "rock", "dune")


# --------------------------------------------------------------------------
# Write-SurfaceLayers.ps1: its material defaults, families and constants
# --------------------------------------------------------------------------

def wsl_settings(script: str = WSL_SCRIPT) -> dict:
    """The material default per surface, the material families, the surfaces
    that are never dropped, the 5-per-block limit and the blur, read from the
    real script (so the preview follows it when it changes)."""
    out = {"defaults": {}, "families": [], "keep_first": ["road_bed", "riverbed"],
           "max_per_block": 5, "blur_px": 3, "drop_first": [], "crumb_share": 0.0}
    try:
        text = open(script, encoding="utf-8-sig").read()
    except OSError:
        return out
    var = dict(re.findall(r"(?m)^\$(\w+)\s*=\s*'(\{[0-9A-F]{16}\}[^']+)'", text))
    m = re.search(r"\$defaults\s*=\s*@\{(.*?)\n\}", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            line = line.split("#", 1)[0].strip()
            mm = re.match(r"(\w+)\s*=\s*(?:'([^']+)'|\$(\w+))", line)
            if mm:
                out["defaults"][mm.group(1)] = mm.group(2) or var.get(mm.group(3), "")
    m = re.search(r"Families\s*=\s*\{(.*?)\};", text, re.S)
    if m:
        out["families"] = [re.findall(r'"(\w+)"', g) for g in re.findall(r"new\[\]\s*\{([^}]*)\}", m.group(1))]
    m = re.search(r"KeepFirst\s*=\s*\{([^}]*)\}", text)
    if m:
        out["keep_first"] = re.findall(r'"(\w+)"', m.group(1))
    m = re.search(r"DropFirst\s*=\s*\{([^}]*)\}", text)          # none in older scripts
    if m:
        out["drop_first"] = re.findall(r'"(\w+)"', m.group(1))
    m = re.search(r"CrumbShare\s*=\s*([\d.]+)", text)
    if m:
        out["crumb_share"] = float(m.group(1))
    m = re.search(r"MaxPerBlock\s*=\s*(\d+)", text)
    if m:
        out["max_per_block"] = int(m.group(1))
    m = re.search(r"\[int\]\s*\$BlurPx\s*=\s*(\d+)", text)
    if m:
        out["blur_px"] = int(m.group(1))
    return out


# --------------------------------------------------------------------------
# material colours
# --------------------------------------------------------------------------

_PALETTE_CACHE: dict = {}


def _palette() -> dict:
    if not _PALETTE_CACHE:
        try:
            _PALETTE_CACHE.update(json.load(open(PALETTE, encoding="utf-8")))
        except OSError:
            _PALETTE_CACHE.update({"textures": {}, "materials": {}})
    return _PALETTE_CACHE


def _strip_guid(ref: str) -> str:
    return re.sub(r"^\{[0-9A-Fa-f]{16}\}", "", ref or "").strip()


def _emat_text(path: str, addon: str | None = None) -> str | None:
    """Text of a material: Biome Brain's own from enfusion/addon (or another
    addon folder), the game's from the palette."""
    own = os.path.join(addon or ADDON, *path.split("/"))
    if os.path.exists(own):
        return open(own, encoding="utf-8-sig", errors="replace").read()
    return _palette()["materials"].get(path)


def emat_fields(path: str, depth: int = 0, addon: str | None = None) -> dict:
    """The top-level fields of a material file, its parent's first."""
    text = _emat_text(path, addon)
    if text is None:
        return {"_missing": True}
    hm = re.match(r'\s*\w+\s*(?::\s*"([^"]*)")?\s*\{', text)
    out: dict = {}
    if hm and hm.group(1) and depth < 4:
        out.update({k: v for k, v in emat_fields(_strip_guid(hm.group(1)), depth + 1, addon).items()
                    if k != "_missing"})
    body = text[hm.end():] if hm else ""
    lvl = 0
    for line in body.splitlines():
        s = line.strip()
        if lvl == 0:
            mm = re.match(r"(\w+)\s+(.*)$", s)
            if mm and not s.endswith("{"):
                out[mm.group(1)] = mm.group(2).strip().strip('"')
        lvl += s.count("{") - s.count("}")
    return out


def _vec(text: str | None, default=(1.0, 1.0, 1.0)) -> np.ndarray:
    try:
        v = [float(x) for x in (text or "").split()[:3]]
        return np.array(v if len(v) == 3 else default, float)
    except ValueError:
        return np.array(default, float)


def _tex(ref: str | None) -> np.ndarray | None:
    t = _palette()["textures"].get(_strip_guid(ref or ""))
    return None if t is None else np.array(t, float)


# The game lights the textures: a sunlit top-down ground reads brighter and
# greyer than texture x Color. One factor and a desaturation, fitted on the
# pale sand of shot f16 (batch 1, BB_Sand_01, SatMapBlend 0): game RGB about
# (212, 194, 164) against texture x Color (133, 110, 74). The satellite part
# is not touched: it is a photo already.
EXPOSURE = 1.6
DESATURATE = 0.25


def _expose(c: np.ndarray) -> np.ndarray:
    m = float(np.mean(c))
    return np.clip(EXPOSURE * ((1 - DESATURATE) * c + DESATURATE * m), 0, 1)


def material_colour(emat: str, addon: str | None = None) -> dict:
    """Preview colour model of one terrain material: the colour of a pixel
    painted with it is c0 + s * satellite (both 0-1 sRGB)."""
    path = _strip_guid(emat)
    f = emat_fields(path, addon=addon)
    note = []
    tex = _tex(f.get("BCRMap"))
    if tex is None:
        tex = _vec(f.get("DebugColor"), (0.4, 0.4, 0.3)) * 0.6
        note.append("texture colour unknown: DebugColor used")
    albedo = np.clip(tex * _vec(f.get("Color")), 0, 1)
    sb = float(f.get("SatMapBlend", 0) or 0)
    blade = None
    plant = f.get("PlantMat")
    if plant:
        pf = emat_fields(_strip_guid(plant), addon=addon)
        btex = _tex(pf.get("BCRMap"))
        if btex is not None:
            blade = (np.clip(btex * _vec(pf.get("Color")), 0, 1), float(pf.get("SatMapLerp", 0) or 0))
        else:
            note.append("blade texture unknown")
    if blade is not None:
        b, sl = blade
        c0 = (1 - BLADE_SHARE) * albedo * (1 - sb) + BLADE_SHARE * b * (1 - sl)
        s = (1 - BLADE_SHARE) * sb + BLADE_SHARE * sl
    else:
        c0, s = albedo * (1 - sb), sb
    own = blade[0] if blade is not None else albedo        # what a material adds, without the photo
    c0 = _expose(c0)
    if path.endswith("SeaBed_01.emat"):
        c0, s = np.array([0.12, 0.22, 0.30]), 0.2       # seen through the sea
    return {"emat": emat, "name": os.path.basename(path).replace(".emat", ""),
            "c0": c0, "s": s, "albedo": albedo, "own": own, "sat_blend": sb, "blades": blade is not None,
            "grows": bool(plant), "note": "; ".join(note) or None,
            "missing": bool(f.get("_missing"))}


# --------------------------------------------------------------------------
# the bundle
# --------------------------------------------------------------------------

def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class Bundle:
    """What a preview reads from a bundle folder (or a bare handoff folder).
    Parts it lacks (satellite map, heights) come from `fill_from`, noted."""

    def __init__(self, path: str, fill_from: "Bundle | None" = None, wsl: dict | None = None,
                 addon: str | None = None):
        self.path = os.path.abspath(path)
        self.addon = os.path.abspath(addon) if addon else ADDON
        if addon and wsl is None:          # the paint script of that checkout, if it is there
            own = os.path.join(self.addon, "..", "tools", "Write-SurfaceLayers.ps1")
            if os.path.exists(own):
                wsl = wsl_settings(own)
        self.notes: list[str] = []
        h = os.path.join(self.path, "handoff")
        self.handoff = h if os.path.exists(os.path.join(h, "surface_layers.json")) else self.path
        lay_json = os.path.join(self.handoff, "surface_layers.json")
        js = _read_json(lay_json)
        if not js or not js.get("layers"):
            raise FileNotFoundError(f"no surface_layers.json in {self.path} or its handoff/")
        self.wsl = wsl or wsl_settings()
        self.layers = []
        for lay in sorted(js["layers"], key=lambda x: x["order"]):
            emat = (lay.get("material_prefab") or "").strip() or self.wsl["defaults"].get(lay["surface"], "")
            if not emat:
                emat = self.wsl["defaults"].get("grass", "")
                self.notes.append(f"surface {lay['surface']} has no material: grass used, as the script does")
            mp = os.path.join(self.handoff, lay["mask"])
            if not os.path.exists(mp):
                self.notes.append(f"missing mask {lay['mask']}: skipped, as the script does")
                continue
            self.layers.append({"surface": lay["surface"], "mask": mp, "emat": emat})
        self.fill = fill_from
        self.report = (_read_json(os.path.join(self.path, "report.json"))
                       or _read_json(os.path.join(self.handoff, "report.json")) or {})
        self._area()

    # ---- grid ----
    def _area(self):
        a = (self.report or {}).get("area") or {}
        asc = os.path.join(self.path, "heightmap.asc")
        if a.get("bounds") and os.path.exists(asc):
            # heightmap.asc is what a world is built from. A square cut out of a
            # bigger bundle (a look tile of an older version) keeps that one's report
            with open(asc) as f:
                hd = {k.lower(): float(v) for k, v in (f.readline().split()[:2] for _ in range(6))}
            if (int(hd["nrows"]), int(hd["ncols"])) != (int(a["rows"]), int(a["cols"])):
                self.notes.append("report.json is of another grid than heightmap.asc: the heightmap's is used")
                a = {}
        if a.get("bounds"):
            self.bounds = tuple(float(v) for v in a["bounds"])
            self.cell = float(a.get("cell_m", 2.0))
            self.rows, self.cols = int(a["rows"]), int(a["cols"])
            self.crs = self.report.get("crs")
            return
        if os.path.exists(asc):
            hd = {}
            with open(asc) as f:
                for _ in range(6):
                    k, v = f.readline().split()[:2]
                    hd[k.lower()] = float(v)
            self.cell = hd["cellsize"]
            self.rows, self.cols = int(hd["nrows"]), int(hd["ncols"])
            self.bounds = (hd["xllcorner"], hd["yllcorner"], hd["xllcorner"] + self.cols * self.cell,
                           hd["yllcorner"] + self.rows * self.cell)
            self.crs = (self.report or {}).get("crs")
            return
        if self.fill is not None:
            self.bounds, self.cell, self.rows, self.cols, self.crs = (
                self.fill.bounds, self.fill.cell, self.fill.rows, self.fill.cols, self.fill.crs)
            self.notes.append(f"map grid taken from {self.fill.path}")
            return
        from PIL import Image
        w, h = Image.open(self.layers[0]["mask"]).size
        self.rows, self.cols, self.cell = h, w, 2.0
        self.bounds = (0.0, 0.0, w * 2.0, h * 2.0)
        self.crs = None
        self.notes.append("no report.json or heightmap.asc: local metres, 2 m cells assumed")

    @property
    def name(self) -> str:
        p = self.path
        return os.path.basename(os.path.dirname(p)) if os.path.basename(p) == "handoff" else os.path.basename(p)

    @property
    def profile(self) -> str:
        return (self.report or {}).get("profile") or self.name

    def _find(self, *names) -> str | None:
        for n in names:
            p = os.path.join(self.path, n)
            if os.path.exists(p):
                return p
        return None

    def part(self, *names, what: str = "") -> str | None:
        p = self._find(*names)
        if p is None and self.fill is not None:
            p = self.fill._find(*names)
            if p is not None:
                note = f"{what or names[0]} taken from {self.fill.path}"
                if note not in self.notes:
                    self.notes.append(note)
        return p

    # ---- rasters ----
    def heights(self) -> np.ndarray | None:
        """Terrain heights per cell (north-up), as the terrain holds them."""
        if getattr(self, "_h", None) is not None:
            return self._h
        p = self.part("heightmap.asc", "heightmap.tif", what="heights")
        if p is None:
            self.notes.append("no heights: no sea floor, height and slope checks skipped")
            self._h = None
            return None
        import rasterio
        with rasterio.open(p) as ds:
            h = ds.read(1).astype(np.float32)
            nod = ds.nodata
        if nod is not None:
            h[h == nod] = np.nan
        if h.shape != (self.rows, self.cols):
            from scipy.ndimage import zoom
            h = zoom(np.nan_to_num(h, nan=0.0), (self.rows / h.shape[0], self.cols / h.shape[1]), order=1)
        self._h = h
        return h

    def masks(self) -> list:
        if getattr(self, "_masks", None) is None:
            self._masks = [_load_mask(l["mask"]) for l in self.layers]
        return self._masks

    def satellite_path(self) -> str | None:
        return self.part("satellite_map.png", what="satellite map")

    # ---- vectors ----
    def to_local(self, e, n):
        return np.asarray(e, float) - self.bounds[0], np.asarray(n, float) - self.bounds[1]

    def roads(self) -> list:
        """[(local xy array (k, 2), width m, highway, bridge)] of roads.layer."""
        if getattr(self, "_roads", None) is not None:
            return self._roads
        out = []
        p = self.part("roads.layer", what="roads")
        if p:
            from .guardrails import _splines
            from .roadlayer import tag_for_highway
            ref = {}
            rp = os.path.join(os.path.dirname(p), "objects", "roads_reference.csv")
            if os.path.exists(rp):
                with open(rp, newline="") as f:
                    for row in csv.DictReader(f):
                        try:
                            ref[int(row["road_index"])] = (float(row.get("width_m") or 0),
                                                           str(row.get("bridge", "0")).strip() not in ("", "0"))
                        except (KeyError, ValueError):
                            pass
            for head, pts in _splines(p) or ():
                m = re.match(r"SplineShapeEntity Road_(\d+)", head)
                hw = re.search(r"// ([^|]*?) \|", head)
                hw = hw.group(1).strip() if hw else ""
                idx = int(m.group(1)) if m else -1
                width, bridge = ref.get(idx, (0.0, False))
                if not width:
                    width = float(tag_for_highway(hw)["width"])
                out.append((pts[:, [0, 2]].copy(), width, hw, bridge))
        self._roads = out
        return out

    def rivers(self) -> list:
        """[(local xy (k, 2), water width m)] of rivers.layer."""
        out = []
        p = self.part("rivers.layer", what="rivers")
        if p:
            from .guardrails import _splines
            for head, pts in _splines(p) or ():
                w = re.search(r"water:\s*([\d.]+)", head) or re.search(r"width:\s*([\d.]+)", head)
                out.append((pts[:, [0, 2]].copy(), float(w.group(1)) if w else 3.0))
        return out

    def water_polygons(self) -> list:
        """Water areas (rivers' wet width and lakes) as shapely polygons in local metres."""
        import shapely
        from shapely.geometry import shape
        out = []
        p = self.part("rivers_water.geojson", what="river water")
        if p:
            js = _read_json(p) or {}
            out += [shape(ft["geometry"]) for ft in js.get("features", []) if ft.get("geometry")]
        p = self.part(os.path.join("objects", "water.geojson"), what="lakes")
        if p and self.crs:
            js = _read_json(p) or {}
            try:
                from pyproj import Transformer
                tr = Transformer.from_crs("OGC:CRS84", self.crs, always_xy=True)
                for ft in js.get("features", []):
                    g = ft.get("geometry")
                    if not g:
                        continue
                    geom = shape(g)
                    geom = shapely.transform(geom, lambda c: np.column_stack(
                        self.to_local(*tr.transform(c[:, 0], c[:, 1]))))
                    out.append(geom)
            except Exception as e:      # noqa: BLE001 - a bad lake file must not stop a preview
                self.notes.append(f"lakes not read: {e}")
        return [g for g in out if not g.is_empty]

    def building_outlines(self) -> list:
        p = self._find(os.path.join("objects", "buildings.geojson"))
        if not p or not self.crs:
            return []
        import shapely
        from shapely.geometry import shape
        try:
            from pyproj import Transformer
            tr = Transformer.from_crs("OGC:CRS84", self.crs, always_xy=True)
            js = _read_json(p) or {}
            out = []
            for ft in js.get("features", []):
                if not ft.get("geometry"):
                    continue
                g = shapely.transform(shape(ft["geometry"]), lambda c: np.column_stack(
                    self.to_local(*tr.transform(c[:, 0], c[:, 1]))))
                out.append(g)
            return out
        except Exception:               # noqa: BLE001
            return []

    def objects(self) -> dict:
        """{class: {"xz": (k, 2) local metres, "prefab": [..], "yaw": (k,)}} of objects/*.csv."""
        out = {}
        d = os.path.join(self.path, "objects")
        if not os.path.isdir(d):
            return out
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".csv") or fn in ("roads_reference.csv", "locations.csv", "scrub_all.csv",
                                                 "trees_osm.csv"):
                continue
            xs, prefabs, yaws = [], [], []
            with open(os.path.join(d, fn), encoding="utf-8", errors="replace") as f:
                for line in f:
                    m = re.match(r'\s*"([^"]*)"\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)', line)
                    if not m:
                        continue
                    try:
                        xs.append((float(m.group(2)), float(m.group(4))))
                        yaws.append(float(m.group(5)))
                    except ValueError:
                        continue
                    prefabs.append(m.group(1))
            out[fn[:-4]] = {"xz": np.array(xs, float).reshape(-1, 2), "prefab": prefabs,
                            "yaw": np.array(yaws, float)}
        return out


# --------------------------------------------------------------------------
# painting, as Write-SurfaceLayers.ps1 does
# --------------------------------------------------------------------------

def _load_mask(path: str) -> np.ndarray:
    from PIL import Image
    im = Image.open(path)
    if im.mode == "L":
        return np.asarray(im, np.uint8)
    a = np.asarray(im.convert("RGBA"), np.int64)
    return (((a[..., 0] + a[..., 1] + a[..., 2]) * a[..., 3] + 382) // 765).astype(np.uint8)


def _bilinear_rows_cols(src: np.ndarray, rows: np.ndarray, cols: np.ndarray, n: int) -> np.ndarray:
    """The script's resampling of a mask (h x w) to the n x n layer grid at the
    given layer rows (north-up) and columns, rounded to bytes (half to even,
    as Math.Round)."""
    h, w = src.shape
    if n == 2 * h == 2 * w:
        return _upsample2(src, rows, cols)
    v = (rows + 0.5) * h / n - 0.5
    y0 = np.clip(np.floor(v).astype(np.int64), 0, h - 2)
    fy = np.clip(v - y0, 0, 1)[:, None]
    u = (cols + 0.5) * w / n - 0.5
    x0 = np.clip(np.floor(u).astype(np.int64), 0, w - 2)
    fx = np.clip(u - x0, 0, 1)[None, :]
    s = src.astype(np.float64)
    a = s[y0][:, x0] * (1 - fx) + s[y0][:, x0 + 1] * fx
    b = s[y0 + 1][:, x0] * (1 - fx) + s[y0 + 1][:, x0 + 1] * fx
    return np.rint(a * (1 - fy) + b * fy).astype(np.int32)


def _taps2(idx: np.ndarray, size: int):
    """For a 2x upsample: the two source samples and their weights (of 4)
    of each layer index, as the script's bilinear lookup gives them."""
    v = (idx + 0.5) / 2 - 0.5
    i0 = np.clip(np.floor(v).astype(np.int64), 0, size - 2)
    f = np.clip(v - i0, 0, 1)
    w1 = np.rint(f * 4).astype(np.int32)          # 0, 1, 3 (exact quarters)
    return i0, 4 - w1, w1


def _upsample2(src: np.ndarray, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """Exact integer form of the bilinear 2x upsample (weights are quarters)."""
    h, w = src.shape
    y0, wy0, wy1 = _taps2(rows, h)
    x0, wx0, wx1 = _taps2(cols, w)
    lo, hi = int(y0.min()), int(y0.max()) + 2
    s = src[lo:hi].astype(np.int16)
    t = s[:, x0] * wx0[None, :].astype(np.int16) + s[:, x0 + 1] * wx1[None, :].astype(np.int16)   # x4
    acc = t[y0 - lo] * wy0[:, None].astype(np.int16) + t[y0 + 1 - lo] * wy1[:, None].astype(np.int16)
    q = acc >> 4                                   # x16 -> byte, half to even
    r = acc & 15
    q += ((r > 8) | ((r == 8) & ((q & 1) == 1))).astype(np.int16)
    return q


def _box(g: np.ndarray, r: int, axis: int) -> np.ndarray:
    """Box mean of radius r along an axis of an array that carries r extra
    (edge-clamped) samples on each side; integer rounding as the script's."""
    n = 2 * r + 1
    L = g.shape[axis] - 2 * r
    acc = None
    for k in range(n):
        sl = [slice(None)] * g.ndim
        sl[axis] = slice(k, k + L)
        acc = g[tuple(sl)].copy() if acc is None else acc + g[tuple(sl)]
    return (acc + n // 2) // n


class Paint:
    """The game's paint over a window of the layer grid (block aligned)."""


def paint(bundle: Bundle, window=None, *, colour=True, progress=None) -> Paint:
    """Paint `window` = (r0, r1, c0, c1) in layer pixels (north-up; default the
    whole map) the way Write-SurfaceLayers.ps1 does."""
    wsl = bundle.wsl
    masks = bundle.masks()
    mh, mw = masks[0].shape
    n = 2 * max(mh, mw)                       # layer grid: half a terrain cell
    px_m = bundle.cell * bundle.cols / n      # metres per layer pixel
    bpx = 64
    if window is None:
        window = (0, n, 0, n)
    r0, r1, c0, c1 = window
    r0, c0 = (r0 // bpx) * bpx, (c0 // bpx) * bpx
    r1, c1 = min(n, -(-r1 // bpx) * bpx), min(n, -(-c1 // bpx) * bpx)
    H, W = r1 - r0, c1 - c0
    blur = int(wsl.get("blur_px", 3))

    # material table: layer materials, then the sea floor
    mats, layer_mat = [], []
    for l in bundle.layers:
        if l["emat"] not in mats:
            mats.append(l["emat"])
        layer_mat.append(mats.index(l["emat"]))
    if SEABED not in mats:
        mats.append(SEABED)
    sea_mat = mats.index(SEABED)
    M = len(mats)
    surfaces_of = [[l["surface"] for l, k in zip(bundle.layers, layer_mat) if k == m] for m in range(M)]
    surfaces_of[sea_mat] = surfaces_of[sea_mat] or ["sea_floor"]
    keep = np.array([any(s in wsl["keep_first"] for s in surfaces_of[k]) for k in range(M)])
    family = np.full(M, -1)
    drop = np.zeros(M, int)                   # 0: not an edge strip; 1 is kept longer than 2
    for i, l in enumerate(bundle.layers):
        k = layer_mat[i]
        if l["surface"] in (wsl.get("drop_first") or []):
            drop[k] = wsl["drop_first"].index(l["surface"]) + 1
        for fi, fam in enumerate(wsl["families"]):
            if family[k] < 0 and l["surface"] in fam:
                family[k] = fi
    if family[sea_mat] < 0:
        family[sea_mat] = 3
    maxper = int(wsl.get("max_per_block", 5))
    crumb_px = float(wsl.get("crumb_share") or 0.0) * bpx * bpx

    # heights at the terrain vertices (the script reads them from the tiles)
    hts = bundle.heights()
    if hts is not None:
        rows_c, cols_c = hts.shape
        vi = np.minimum(np.arange(rows_c + 1), rows_c - 1)
        vj = np.minimum(np.arange(cols_c + 1), cols_c - 1)
        hv = np.nan_to_num(hts, nan=10.0)[::-1][vi][:, vj]          # [z from south, x]
        cells_per_px = rows_c / n

    cols_info = [material_colour(e, bundle.addon) for e in mats]
    c0s = np.array([c["c0"] for c in cols_info], np.float32)
    ss = np.array([c["s"] for c in cols_info], np.float32)

    sat = None
    if colour:
        sp = bundle.satellite_path()
        if sp:
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = None
            im = getattr(bundle, "_sat_img", None)
            if im is None or im.size != (n, n):
                im = Image.open(sp).convert("RGB")
                if im.size != (n, n):
                    im = im.resize((n, n), Image.BILINEAR)
                bundle._sat_img = im
            sat = np.asarray(im.crop((c0, r0, c1, r1)), np.uint8)
        else:
            bundle.notes.append("no satellite map: materials drawn without it")

    dom = np.zeros((H, W), np.uint8)
    rgb = np.zeros((H, W, 3), np.uint8) if colour else None
    field = np.zeros((H, W, 3), np.uint8) if colour else None
    satblur = None
    if colour and sat is not None:
        from PIL import Image
        k = max(1, int(round(SAT_BLUR_M / px_m)))
        small = Image.fromarray(sat).reduce(k) if k > 1 else Image.fromarray(sat)
        satblur = np.asarray(small.resize((W, H), Image.BILINEAR), np.float32)
    nbz, nbx = H // bpx, W // bpx
    used_all = np.zeros((M, nbz, nbx), bool)
    wanted = np.zeros((nbz, nbx), np.int16)
    count = np.zeros(M, np.int64)
    blends = over = maxin = maxwanted = 0
    moved = lost = 0.0
    over_list = []

    ext_c = np.clip(np.arange(c0 - blur, c1 + blur), 0, n - 1)
    # which layers paint anything near each strip (an empty mask region is skipped)
    mrows = [np.flatnonzero(m.any(axis=1)) for m in masks]

    def strip(rs):
        re_ = min(r1, rs + STRIP)
        S = re_ - rs
        ext_r = np.clip(np.arange(rs - blur, re_ + blur), 0, n - 1)
        src_lo = max(0, int((ext_r[0] + 0.5) * mh / n - 0.5) - 1)
        src_hi = min(mh - 1, int((ext_r[-1] + 0.5) * mh / n - 0.5) + 2)
        alphas = []
        for li in range(len(masks) - 1, 0, -1):     # top layer first
            mr = mrows[li]
            if not len(mr) or mr[-1] < src_lo or mr[0] > src_hi or \
                    not ((mr >= src_lo) & (mr <= src_hi)).any():
                continue
            g = _bilinear_rows_cols(masks[li], ext_r, ext_c, n)
            if blur > 0:
                g = _box(g, blur, 1)
                g = _box(g, blur, 0)
            if g.any():
                alphas.append((li, g))
        hh = None
        if hts is not None:
            zz = n - 1 - np.arange(rs, re_)                      # layer rows from the south
            v = zz * cells_per_px + cells_per_px / 2
            u = np.arange(c0, c1) * cells_per_px + cells_per_px / 2
            z0 = np.minimum(v.astype(np.int64), hv.shape[0] - 2)
            x0 = np.minimum(u.astype(np.int64), hv.shape[1] - 2)
            fz = (v - z0)[:, None]
            fx = (u - x0)[None, :]
            hh = ((hv[z0][:, x0] * (1 - fx) + hv[z0][:, x0 + 1] * fx) * (1 - fz)
                  + (hv[z0 + 1][:, x0] * (1 - fx) + hv[z0 + 1][:, x0 + 1] * fx) * fz)
        sea = None if hh is None else np.clip((SEA_LEVEL - hh) / 1.0 + 0.5, 0, 1).astype(np.float32)
        if sea is not None and not (sea > 0).any():
            sea = None
        # only the materials painted in this strip are carried
        act = sorted({layer_mat[li] for li, _g in alphas} | {layer_mat[0]}
                     | ({sea_mat} if sea is not None else set()))
        loc = {k: i for i, k in enumerate(act)}
        A = len(act)
        Wt = np.zeros((A, S, W), np.float32)
        P = np.ones((S, W), np.float32)             # product of (1 - a) of the layers above
        cover = np.zeros((S, W), np.float32)
        for li, g in alphas:
            a = g.astype(np.float32) / np.float32(255)
            Wt[loc[layer_mat[li]]] += a * P
            P *= (1 - a)
            cover += a
        del alphas
        rest = P
        open_ = np.maximum(np.float32(0), 1 - cover)
        fix = (rest > open_) & (rest < np.float32(0.9999))
        if fix.any():
            up = np.where(fix, (1 - open_) / np.where(fix, 1 - rest, 1), 1).astype(np.float32)
            Wt *= up[None]
            rest = np.where(fix, open_, rest)
        Wt[loc[layer_mat[0]]] += rest
        if sea is not None:
            Wt *= (1 - sea)[None]
            Wt[loc[sea_mat]] += sea

        # 5 materials per 64 m block, as the script cuts them
        bz0 = (rs - r0) // bpx
        sb = S // bpx
        Wb = Wt.reshape(A, sb, bpx, nbx, bpx)
        peak = Wb.max(axis=(2, 4))
        total = Wb.sum(axis=(2, 4), dtype=np.float64)
        used = peak > np.float32(0.02)
        none = ~used.any(axis=0)
        if none.any():
            used[loc[layer_mat[0]]][none] = True
        nused = used.sum(axis=0)
        st = {"over": 0, "moved": 0.0, "lost": 0.0, "over_list": []}
        for bz, bx in zip(*np.nonzero(nused > maxper)):
            u_ = np.flatnonzero(used[:, bz, bx])
            st["over"] += 1
            tot_b = total[:, bz, bx]
            order = sorted(u_, key=lambda i: (0 if keep[act[i]] else 1, drop[act[i]], -tot_b[i]))
            # a crumb with a stronger relative in the block goes before the edge strips
            crumbs = [i for i in order if not keep[act[i]] and not drop[act[i]] and family[act[i]] >= 0
                      and tot_b[i] < crumb_px
                      and any(j != i and not keep[act[j]] and not drop[act[j]]
                              and family[act[j]] == family[act[i]] and tot_b[j] > tot_b[i] for j in u_)]
            order = [i for i in order if i not in crumbs] + crumbs
            kept, gone = order[:maxper], order[maxper:]
            blk = Wb[:, bz, :, bx, :]
            for gi in gone:
                heir = -1
                for i in kept:
                    if family[act[gi]] >= 0 and family[act[i]] == family[act[gi]] and (
                            heir < 0 or total[i, bz, bx] > total[heir, bz, bx]):
                        heir = i
                if heir < 0:
                    st["lost"] += total[gi, bz, bx]
                else:
                    st["moved"] += total[gi, bz, bx]
                    blk[heir] += blk[gi]
                used[gi, bz, bx] = False
            st["over_list"].append({"bz": int(bz0 + bz), "bx": int(bx), "wanted": int(len(u_)),
                                    "kept": [int(act[i]) for i in kept], "gone": [int(act[i]) for i in gone]})
        cnt = used.sum(axis=0)
        st["maxwanted"] = int(nused.max())
        st["maxin"] = int(cnt.max())
        st["blends"] = int((cnt > 1).sum())
        used_all[act, bz0:bz0 + sb] = used
        wanted[bz0:bz0 + sb] = nused
        Wu = Wb * used[:, :, None, :, None]
        Wu = Wu.reshape(A, S, W)
        d = np.asarray(act, np.uint8)[np.argmax(Wu, axis=0)]
        dom[rs - r0:re_ - r0] = d
        st["count"] = np.bincount(d.ravel(), minlength=M)
        if colour:
            tot = Wu.sum(0)
            tot[tot <= 1e-6] = 1
            wc = np.tensordot(c0s[act], Wu, axes=([0], [0]))        # (3, S, W)
            ws = np.tensordot(ss[act], Wu, axes=([0], [0]))         # (S, W)
            if sat is not None:
                s_ = sat[rs - r0:re_ - r0].astype(np.float32) / 255
                img = (wc + ws[None] * np.moveaxis(s_, -1, 0)) / tot[None]
                sbl = satblur[rs - r0:re_ - r0] / 255
                fld = (wc + ws[None] * np.moveaxis(sbl, -1, 0)) / tot[None]
            else:
                img = fld = (wc + ws[None] * 0.35) / tot[None]
            rgb[rs - r0:re_ - r0] = np.clip(np.moveaxis(img, 0, -1) * 255 + 0.5, 0, 255).astype(np.uint8)
            field[rs - r0:re_ - r0] = np.clip(np.moveaxis(fld, 0, -1) * 255 + 0.5, 0, 255).astype(np.uint8)
        return st

    from concurrent.futures import ThreadPoolExecutor
    workers = max(1, min(THREADS, (os.cpu_count() or 2) - 1, -(-H // STRIP)))
    with ThreadPoolExecutor(workers) as ex:
        stats = list(ex.map(strip, range(r0, r1, STRIP)))
    for st in sorted(stats, key=lambda s: s["over_list"][0]["bz"] if s["over_list"] else 0):
        over += st["over"]
        moved += st["moved"]
        lost += st["lost"]
        over_list += st["over_list"]
        maxwanted = max(maxwanted, st["maxwanted"])
        maxin = max(maxin, st["maxin"])
        blends += st["blends"]
        count += st["count"]

    p = Paint()
    p.window = (r0, r1, c0, c1)
    p.n, p.px_m, p.bpx = n, px_m, bpx
    p.mats, p.surfaces_of, p.colours = mats, surfaces_of, cols_info
    p.sea_mat = sea_mat
    p.dom, p.rgb, p.field, p.sat = dom, rgb, field, sat
    p.used, p.wanted = used_all, wanted
    p.count = count
    p.blends, p.over, p.maxin, p.maxwanted = blends, over, maxin, maxwanted
    p.moved_px, p.lost_px = moved, lost
    p.over_list = over_list
    p.blocks = nbz * nbx
    return p


def paint_summary(p: Paint) -> str:
    """The script's summary line, for the same window."""
    allc = max(1, int(p.count.sum()))
    shares = ", ".join(f"{c['name']} {100.0 * p.count[k] / allc:.1f}%" for k, c in enumerate(p.colours))
    s = (f"surfaces: {p.blends} blocks with blends (max {p.maxin} materials in a block); {shares}")
    if p.over:
        npx = p.dom.size
        s += (f"; {p.over} of {p.blocks} blocks had more than 5 materials (up to {p.maxwanted}): "
              f"{100.0 * p.moved_px / npx:.3f}% of the map went to a like material, "
              f"{100.0 * p.lost_px / npx:.3f}% to its neighbours")
    return s


def top_surface(bundle: Bundle, window_cells=None) -> tuple[np.ndarray, list]:
    """Index of the top surface (layer with mask >= 128, else the base) per
    map cell, north-up, and the surface names."""
    names = [l["surface"] for l in bundle.layers]
    top = None
    for i, m in enumerate(bundle.masks()):
        if window_cells is not None:
            a0, a1, b0, b1 = window_cells
            m = m[a0:a1, b0:b1]
        if top is None:
            top = np.zeros(m.shape, np.int16)
        if i > 0:
            top[m >= 128] = i
    return top, names


# --------------------------------------------------------------------------
# zones
# --------------------------------------------------------------------------

def load_zones(bundle: Bundle, zones_file: str | None = None) -> dict:
    """Named zones {name: (e0, n0, e1, n1)} for this bundle's profile."""
    js = _read_json(zones_file or ZONES) or {}
    z = js.get(bundle.profile) or js.get(bundle.name) or {}
    if "zones" in js and isinstance(js["zones"], dict):   # a flat file
        z = js["zones"]
    out = {}
    for k, v in z.items():
        if isinstance(v, dict):
            v = v.get("bounds")
        if v and len(v) == 4:
            out[k] = tuple(float(x) for x in v)
    return out


def parse_zone(text: str, bundle: Bundle, zones: dict, viewpoints: dict | None = None):
    """(name, (e0, n0, e1, n1)) of a --zone value: a zone name, 'e0,n0,e1,n1'
    in map coordinates, or view:<name> (the ground a viewpoint looks at)."""
    if text in zones:
        return text, zones[text]
    if text.startswith("view:") and viewpoints:
        vp = viewpoints.get(text[5:])
        if vp is None:
            raise ValueError(f"no viewpoint {text[5:]!r}")
        poly = view_polygon(vp)
        x0, z0, x1, z1 = poly.bounds
        e0, n0 = bundle.bounds[0], bundle.bounds[1]
        return text[5:], (e0 + x0, n0 + z0, e0 + x1, n0 + z1)
    parts = text.split(",")
    if len(parts) == 4:
        try:
            v = tuple(float(x) for x in parts)
        except ValueError:
            v = None
        if v and v[2] > v[0] and v[3] > v[1]:
            return f"{int(v[0])}_{int(v[1])}", v
    raise ValueError(f"unknown zone {text!r}: a name ({', '.join(zones) or 'none defined'}), "
                     "'e0,n0,e1,n1' or view:<viewpoint>")


def load_viewpoints(path: str | None) -> dict:
    if not path:
        return {}
    js = _read_json(path) or {}
    out = {}
    for v in js.get("viewpoints", []):
        out[v["name"]] = v
        out[v["name"].split("_", 1)[0]] = v      # f16 for f16_over_dunes_to_rock
    return out


def view_polygon(vp: dict, depth: float | None = None, half_fov: float = 38.0):
    """The ground a viewpoint sees, roughly: a wedge from its position along its
    yaw (local metres). Deeper from higher up."""
    from shapely.geometry import Polygon
    h = float(vp.get("height", 1.7))
    if depth is None:
        depth = 350.0 if h < 5 else 700.0
    x, z, yaw = float(vp["x"]), float(vp["z"]), float(vp.get("yaw", 0))
    pts = [(x, z)]
    for a in np.linspace(yaw - half_fov, yaw + half_fov, 9):
        r = math.radians(a)
        pts.append((x + depth * math.sin(r), z + depth * math.cos(r)))
    return Polygon(pts)


# --------------------------------------------------------------------------
# checks
# --------------------------------------------------------------------------

def _place(bundle: Bundle, x: float, z: float, **kw) -> dict:
    return {"e": round(bundle.bounds[0] + x, 1), "n": round(bundle.bounds[1] + z, 1),
            "x": round(x, 1), "z": round(z, 1), **kw}


def _check(cid, title, value, threshold, unit, passed, places=(), **detail):
    return {"id": cid, "title": title, "value": value, "threshold": threshold, "unit": unit,
            "pass": bool(passed), "places": list(places), **detail}


class Ctx:
    """What the checks share for one zone."""


def _ctx(bundle: Bundle, p: Paint, opts: dict) -> Ctx:
    c = Ctx()
    c.b, c.p, c.o = bundle, p, opts
    r0, r1, c0, c1 = p.window
    f = bundle.rows / p.n                      # map cells per layer pixel
    c.cell_win = (int(r0 * f), int(math.ceil(r1 * f)), int(c0 * f), int(math.ceil(c1 * f)))
    c.top, c.names = top_surface(bundle, c.cell_win)
    a0, a1, b0, b1 = c.cell_win
    hts = bundle.heights()
    c.h = None if hts is None else hts[a0:a1, b0:b1]
    c.cell = bundle.cell
    # local metres of the window: x east from the map's west edge, z north from its south edge
    c.x0 = b0 * c.cell
    c.z1 = bundle.rows * c.cell - a0 * c.cell
    c.area_km2 = c.top.size * c.cell * c.cell / 1e6
    c.land = None if c.h is None else (c.h > SEA_LEVEL)
    return c


def _cell_xz(c: Ctx, r, col):
    return c.x0 + (np.asarray(col) + 0.5) * c.cell, c.z1 - (np.asarray(r) + 0.5) * c.cell


def _px_xz(c: Ctx, r, col):
    r0, _r1, c0, _c1 = c.p.window
    pm = c.p.px_m
    total_z = c.b.rows * c.b.cell
    return (np.asarray(col) + c0 + 0.5) * pm, total_z - (np.asarray(r) + r0 + 0.5) * pm


def _polygons(c: Ctx, mask: np.ndarray):
    """Shapely polygons (local metres) of the True areas of a cell mask."""
    from rasterio.features import shapes
    from affine import Affine
    from shapely.geometry import shape
    tr = Affine(c.cell, 0, c.x0, 0, -c.cell, c.z1)
    return [shape(g) for g, v in shapes(mask.astype(np.uint8), mask=mask, transform=tr) if v == 1]


def _ring_runs(coords: np.ndarray, frame=None):
    """Straight runs of a pixel-edge ring (closed): (lengths, start points).
    Segments on the window's frame (x0, z0, x1, z1) are not border: they end
    a run and do not count."""
    d = np.diff(coords, axis=0)
    seg = np.hypot(d[:, 0], d[:, 1])
    keep = seg > 1e-9
    d, seg, st = d[keep], seg[keep], coords[:-1][keep]
    if len(seg) == 0:
        return np.zeros(0), np.zeros((0, 2))
    ang = np.round(np.degrees(np.arctan2(d[:, 1], d[:, 0])) / 90.0).astype(int) % 4
    on_frame = np.zeros(len(seg), bool)
    if frame is not None:
        x0, z0, x1, z1 = frame
        en = st + d
        for col, v in ((0, x0), (0, x1), (1, z0), (1, z1)):
            on_frame |= (np.abs(st[:, col] - v) < 1e-6) & (np.abs(en[:, col] - v) < 1e-6)
    runs, starts = [], []
    cur, last, start = 0.0, None, None
    for a_, l_, p_, f_ in zip(ang, seg, st, on_frame):
        if f_:
            if last is not None:
                runs.append(cur)
                starts.append(start)
            cur, last, start = 0.0, None, None
            continue
        if a_ == last:
            cur += l_
        else:
            if last is not None:
                runs.append(cur)
                starts.append(start)
            cur, last, start = l_, a_, p_
    if last is not None:
        runs.append(cur)
        starts.append(start)
        if len(runs) > 1 and not on_frame[0] and not on_frame[-1] and ang[0] == ang[-1]:
            runs[0] += runs.pop()
            starts[0] = starts.pop()
    return np.array(runs), np.array(starts).reshape(-1, 2)


def _block_places(c: Ctx, values: np.ndarray, rows: np.ndarray, cols: np.ndarray, top_n=12,
                  block_m=64.0, min_value=0.0, what=""):
    """Sum values into block_m squares of the cell grid; the worst squares as places."""
    if len(values) == 0:
        return []
    k = max(1, int(round(block_m / c.cell)))
    br, bc = rows // k, cols // k
    key = br * 100000 + bc
    u, inv = np.unique(key, return_inverse=True)
    sums = np.bincount(inv, weights=values)
    order = np.argsort(-sums)[:top_n]
    out = []
    for i in order:
        if sums[i] <= min_value:
            break
        r, cc = divmod(int(u[i]), 100000)
        x, z = _cell_xz(c, r * k + k / 2 - 0.5, cc * k + k / 2 - 0.5)
        out.append(_place(c.b, float(x), float(z), value=round(float(sums[i]), 1), what=what))
    return out


def check_edges(c: Ctx) -> list:
    """Straight and stair-stepped patch borders per surface."""
    o = c.o
    res_straight, res_stair = [], []
    worst_s, worst_t = [], []
    per = {}
    frame = (c.x0, c.z1 - c.top.shape[0] * c.cell, c.x0 + c.top.shape[1] * c.cell, c.z1)
    for i, name in enumerate(c.names):
        if i == 0 or name in LINEAR_SURFACES:
            continue
        m = c.top == i
        if not m.any() or m.all():
            continue
        tot = straight = stair = 0.0
        pts_s, pts_t = [], []
        for poly in _polygons(c, m):
            for ring in [poly.exterior, *poly.interiors]:
                runs, starts = _ring_runs(np.asarray(ring.coords), frame)
                if len(runs) == 0:
                    continue
                tot += runs.sum()
                long_ = runs >= o["straight_run_m"]
                straight += runs[long_].sum()
                stp = runs >= o["stair_step_m"]
                nb = np.roll(stp, 1) & np.roll(stp, -1) & stp & ~long_
                stair += runs[nb].sum()
                pts_s += [(x, z, v) for (x, z), v in zip(starts[long_], runs[long_])]
                pts_t += [(x, z, v) for (x, z), v in zip(starts[nb], runs[nb])]
        if tot < o["edge_min_border_m"]:
            continue
        per[name] = {"border_m": round(tot), "straight_m": round(straight), "stair_m": round(stair),
                     "straight_share": round(straight / tot, 3), "stair_share": round(stair / tot, 3)}
        if straight / tot > o["straight_share"]:
            res_straight.append(name)
        if stair / tot > o["stair_share"]:
            res_stair.append(name)
        worst_s += [(x, z, v, name) for x, z, v in pts_s]
        worst_t += [(x, z, v, name) for x, z, v in pts_t]

    def places(pts):
        if not pts:
            return []
        a = np.array([(x, z, v) for x, z, v, _n in pts])
        nm = [n for *_x, n in pts]
        k = 64.0
        key = np.floor(a[:, 0] / k).astype(int) * 100000 + np.floor(a[:, 1] / k).astype(int)
        out = {}
        for (x, z, v), kk, n in zip(a, key, nm):
            e = out.setdefault(kk, [0.0, x, z, {}])
            e[0] += v
            e[3][n] = e[3].get(n, 0) + v
        best = sorted(out.values(), key=lambda e: -e[0])[:12]
        return [_place(c.b, (math.floor(x / k) + 0.5) * k, (math.floor(z / k) + 0.5) * k,
                       value=round(v, 1), what=max(s, key=s.get)) for v, x, z, s in best]

    share_s = max([v["straight_share"] for v in per.values()] or [0])
    share_t = max([v["stair_share"] for v in per.values()] or [0])
    return [
        _check("straight_edges", "Straight patch borders (along cell edges)", share_s,
               o["straight_share"], f"share of a surface's border in runs >= {o['straight_run_m']:g} m",
               not res_straight, places(worst_s), surfaces=per, failing=res_straight),
        _check("stair_edges", "Stair-stepped patch borders", share_t, o["stair_share"],
               f"share of a surface's border in stairs of >= {o['stair_step_m']:g} m steps",
               not res_stair, places(worst_t), failing=res_stair),
    ]


def check_patches(c: Ctx) -> list:
    """Isolated small patches, discs and rectangles of a surface."""
    from shapely import STRtree
    o = c.o
    small, discs, rects = [], [], []
    for i, name in enumerate(c.names):
        if i == 0 or name in LINEAR_SURFACES:
            continue
        m = c.top == i
        if not m.any():
            continue
        polys = _polygons(c, m)
        if not polys:
            continue
        tree = STRtree(polys)
        for j, pg in enumerate(polys):
            a = pg.area
            if a < o["patch_min_m2"] or a > o["patch_max_m2"]:
                continue
            near = [k for k in tree.query(pg.buffer(o["patch_isolation_m"])) if k != j]
            iso = all(polys[k].distance(pg) > o["patch_isolation_m"] for k in near)
            if not iso:
                continue
            hull = pg.convex_hull
            solidity = a / max(hull.area, 1e-9)
            hc = np.asarray(hull.exterior.coords)
            dmax = max(float(np.max(np.hypot(*(hc[:, None, :] - hc[None, :, :]).transpose(2, 0, 1)))), 1e-9)
            roundness = a / (math.pi * dmax * dmax / 4)
            mrr = pg.minimum_rotated_rectangle
            fill = a / max(mrr.area, 1e-9)
            mc = np.asarray(mrr.exterior.coords)
            sides = np.hypot(*np.diff(mc, axis=0).T)[:2]
            ctr = pg.representative_point()
            pl = _place(c.b, ctr.x, ctr.y, value=round(a), what=name,
                        roundness=round(roundness, 2), solidity=round(solidity, 2), rect_fill=round(fill, 2))
            small.append(pl)
            if roundness >= o["disc_roundness"] and solidity >= o["disc_solidity"]:
                discs.append(dict(pl, shape="disc"))
            elif fill >= o["rect_fill"] and min(sides) >= o["rect_min_side_m"]:
                rects.append(dict(pl, shape="rectangle"))
    km2 = max(c.area_km2, 1e-6)
    small.sort(key=lambda d: -d["value"])
    shapes_ = sorted(discs + rects, key=lambda d: -d["value"])
    return [
        _check("small_patches", "Isolated small patches", round(len(small) / km2, 1),
               o["small_patch_max"], f"patches of {o['patch_min_m2']:g}-{o['patch_max_m2']:g} m2 "
               f"over {o['patch_isolation_m']:g} m from their kind, per km2",
               len(small) / km2 <= o["small_patch_max"], small[:12], count=len(small)),
        _check("discs_rectangles", "Discs and rectangles (pasted-looking patches)",
               round(len(shapes_) / km2, 2), o["disc_max"], "isolated round or rectangular patches per km2",
               len(shapes_) / km2 <= o["disc_max"], shapes_[:20], discs=len(discs), rectangles=len(rects)),
    ]


def _road_mask(c: Ctx, shrink: float = 0.0, scale: float = 1.0) -> np.ndarray | None:
    roads = [r for r in c.b.roads() if not r[3]]
    if not roads:
        return None
    from rasterio.features import rasterize
    from affine import Affine
    from shapely.geometry import LineString
    tr = Affine(c.cell, 0, c.x0, 0, -c.cell, c.z1)
    geoms = []
    for xy, w, _hw, _br in roads:
        half = max(0.5, w / 2 * scale - shrink)
        if len(xy) >= 2:
            geoms.append((LineString(xy).buffer(half, cap_style="flat"), 1))
    if not geoms:
        return None
    return rasterize(geoms, out_shape=c.top.shape, transform=tr, fill=0, dtype="uint8").astype(bool)


def _near_mask(c: Ctx, geoms: list) -> np.ndarray:
    """Cells of the zone inside any of the (local metres) geometries."""
    if not geoms:
        return np.zeros(c.top.shape, bool)
    from affine import Affine
    from rasterio.features import rasterize
    tr = Affine(c.cell, 0, c.x0, 0, -c.cell, c.z1)
    return rasterize([(g, 1) for g in geoms], out_shape=c.top.shape, transform=tr, fill=0,
                     dtype="uint8").astype(bool)


def _check_strips(c: Ctx) -> list:
    """The verge off the roads (and fences), the creek fringe off the creeks."""
    from shapely.geometry import LineString, Point
    o, out = c.o, []
    a_cell = c.cell * c.cell / 1e4

    def check(name, cid, title, geoms, unit):
        bad = (c.top == c.names.index(name)) & ~_near_mask(c, geoms)
        ha = float(bad.sum() * a_cell)
        r, cc = np.nonzero(bad)
        out.append(_check(cid, title, round(ha, 2), o["wrong_place_ha"], unit, ha <= o["wrong_place_ha"],
                          _block_places(c, np.full(len(r), a_cell), r, cc, what=name)))
    if "verge" in c.names and c.b.roads():
        near = [LineString(xy).buffer(w / 2 + o["verge_reach_m"]) for xy, w, _h, _b in c.b.roads()
                if len(xy) >= 2]
        objs = c.b.objects()
        for cls in ("fences", "roadside_fences"):
            near += [Point(x, z).buffer(o["fence_reach_m"], 4) for x, z in (objs.get(cls) or {}).get("xz", [])]
        check("verge", "verge_off_road", "Verge away from any road or fence", near,
              f"ha over {o['verge_reach_m']:g} m from a road's edge")
    if "creek_fringe" in c.names and c.b.rivers():
        near = [LineString(xy).buffer(w / 2 + o["fringe_reach_m"]) for xy, w in c.b.rivers() if len(xy) >= 2]
        check("creek_fringe", "creek_fringe_off_creek", "Creek fringe away from any creek", near,
              f"ha over {o['fringe_reach_m']:g} m from a creek's edge")
    return out


def check_wrong_place(c: Ctx) -> list:
    o = c.o
    out = []
    a_cell = c.cell * c.cell / 1e4
    rows_cols = lambda m: np.nonzero(m)            # noqa: E731
    # 1. something else than the road bed painted on the road core; road-side
    #    surfaces on the road
    core = _road_mask(c, shrink=1.0)
    has_road_bed = "road_bed" in c.names
    if core is not None and core.any():
        bad = np.zeros_like(core)
        what = {}
        for i, name in enumerate(c.names):
            m = core & (c.top == i)
            if not m.any():
                continue
            if name in ROAD_SIDE_SURFACES or (has_road_bed and name not in PAVED_SURFACES):
                bad |= m
                what[name] = round(float(m.sum() * a_cell), 2)
        share = float(bad.sum()) / max(1, int(core.sum()))
        r, cc = rows_cols(bad)
        out.append(_check("road_bed", "Surfaces on the road bed (verge, cut bank, grass...)",
                          round(share, 4), o["road_core_share"], "share of the road core",
                          share <= o["road_core_share"],
                          _block_places(c, np.full(len(r), a_cell * 1e4), r, cc, what="on road"),
                          by_surface_ha=what))
    # 2. sand or dune high up or far from the sea
    if c.h is not None:
        from scipy.ndimage import distance_transform_edt
        idx = [i for i, n in enumerate(c.names) if n in SAND_SURFACES]
        sandm = np.isin(c.top, idx) if idx else np.zeros(c.top.shape, bool)
        hts_full = c.b.heights()
        sea_full = hts_full <= SEA_LEVEL
        if sea_full.any():
            dist_full = distance_transform_edt(~sea_full) * c.cell
            a0, a1, b0, b1 = c.cell_win
            dist = dist_full[a0:a1, b0:b1]
        else:
            dist = np.full(c.top.shape, np.inf)
        bad = sandm & ((c.h > o["dune_max_elev_m"]) | (dist > o["dune_max_sea_m"]))
        ha = float(bad.sum() * a_cell)
        r, cc = rows_cols(bad)
        out.append(_check("sand_out_of_place", "Sand or dune high up or far from the sea", round(ha, 2),
                          o["wrong_place_ha"], f"ha above {o['dune_max_elev_m']:g} m or over "
                          f"{o['dune_max_sea_m']:g} m from the sea", ha <= o["wrong_place_ha"],
                          _block_places(c, np.full(len(r), a_cell), r, cc, what="sand")))
        # 3. steep-ground paint on flat ground: rock, cut banks, stony grass
        slope = None
        for name, cid, title in (("rock", "rock_on_flat", "Rock paint on flat ground"),
                                 ("cut_bank", "cut_bank_on_flat", "Cut bank on flat ground"),
                                 ("rocky_grass", "rocky_grass_on_flat", "Stony grass on flat ground")):
            if name not in c.names:
                continue
            if slope is None:
                gy, gx = np.gradient(np.nan_to_num(c.h), c.cell)
                slope = np.degrees(np.arctan(np.hypot(gx, gy)))
            lim = o[f"{name}_min_slope_deg"]
            bad = (c.top == c.names.index(name)) & (slope < lim) & (c.h > SEA_LEVEL + 1)
            ha = float(bad.sum() * a_cell)
            r, cc = rows_cols(bad)
            out.append(_check(cid, title, round(ha, 2), o["wrong_place_ha"],
                              f"ha of {name} on slopes under {lim:g} deg", ha <= o["wrong_place_ha"],
                              _block_places(c, np.full(len(r), a_cell), r, cc, what=name)))
    # 3b. the edge strips away from what they edge
    out += _check_strips(c)
    # 4. land surfaces under river or lake water
    waters = c.b.water_polygons()
    if waters:
        from rasterio.features import rasterize
        from affine import Affine
        tr = Affine(c.cell, 0, c.x0, 0, -c.cell, c.z1)
        wm = rasterize([(g, 1) for g in waters], out_shape=c.top.shape, transform=tr, fill=0,
                       dtype="uint8").astype(bool)
        ok = [i for i, n in enumerate(c.names) if n in UNDERWATER_OK]
        bad = wm & ~np.isin(c.top, ok)
        if c.land is not None:
            bad &= c.land
        ha = float(bad.sum() * a_cell)
        what = {c.names[i]: round(float(((c.top == i) & bad).sum() * a_cell), 2)
                for i in np.unique(c.top[bad])} if bad.any() else {}
        r, cc = rows_cols(bad)
        out.append(_check("under_water", "Land surfaces under river or lake water", round(ha, 2),
                          o["wrong_place_ha"], "ha", ha <= o["wrong_place_ha"],
                          _block_places(c, np.full(len(r), a_cell), r, cc, what="under water"),
                          by_surface_ha=what))
    return out


def _hue_sat(rgb: np.ndarray):
    r, g, b = (rgb[..., i].astype(np.float64) / 255 for i in range(3))
    mx, mn = np.maximum(np.maximum(r, g), b), np.minimum(np.minimum(r, g), b)
    d = mx - mn
    hue = np.zeros_like(mx)
    nz = d > 1e-9
    rm = nz & (mx == r)
    gm = nz & (mx == g) & ~rm
    bm = nz & ~rm & ~gm
    hue[rm] = (60 * ((g - b)[rm] / d[rm])) % 360
    hue[gm] = 60 * ((b - r)[gm] / d[gm]) + 120
    hue[bm] = 60 * ((r - g)[bm] / d[bm]) + 240
    sat = np.where(mx > 1e-9, d / np.maximum(mx, 1e-9), 0)
    return hue, sat, mx


def _hue(rgb) -> float:
    import colorsys
    return colorsys.rgb_to_hsv(*[float(v) for v in rgb])[0] * 360.0


def check_green(c: Ctx, against: Paint | None = None) -> list:
    """A green grass material bordering dry grass in a dry-season map: a
    material whose own blades (or ground, without blades) are greener than the
    dry grass's by green_contrast degrees of hue, in a patch of green_min_m2
    or more that touches dry grass and reads green on the satellite too.
    With --against, a patch is `new` where the other bundle painted another
    material there."""
    o = c.o
    p = c.p
    if "dry_grass" not in c.names or p.rgb is None:
        return []
    from scipy.ndimage import binary_dilation, find_objects, label
    dry_k = [k for k, s in enumerate(p.surfaces_of) if "dry_grass" in s]
    if not dry_k:
        return []
    dry_hue = _hue(p.colours[dry_k[0]]["own"])
    grassy = (set(GREEN_CANDIDATES) | set((c.b.wsl.get("families") or [[]])[0])) - set(GREEN_MEANT)
    green_k = [k for k, col in enumerate(p.colours)
               if k not in dry_k and k != p.sea_mat and col["grows"]
               and any(sf in grassy for sf in p.surfaces_of[k])
               and _hue(col["own"]) - dry_hue >= o["green_contrast"]]
    if not green_k:
        return [_check("green_in_dry_grass", "Green grass material bordering dry grass", 0, 0,
                       "patches", True, [], green_materials=[])]
    dry = np.isin(p.dom, dry_k)
    lo, hi = o["green_hue"]
    found = []
    px_a = p.px_m * p.px_m
    reach = max(2, int(6 / p.px_m))
    H, W = p.dom.shape
    m = np.isin(p.dom, green_k)
    lab, nlab = label(m)
    sizes = np.bincount(lab.ravel())
    boxes = find_objects(lab)
    for j in np.flatnonzero(sizes * px_a >= o["green_min_m2"]):
        if j == 0:
            continue
        sl = boxes[j - 1]
        a0, a1 = max(0, sl[0].start - reach - 1), min(H, sl[0].stop + reach + 1)
        b0, b1 = max(0, sl[1].start - reach - 1), min(W, sl[1].stop + reach + 1)
        comp = lab[a0:a1, b0:b1] == j
        ring = binary_dilation(comp, iterations=reach) & ~comp & dry[a0:a1, b0:b1]
        if ring.sum() * px_a < 40:
            continue
        hue, sat, _v = _hue_sat(p.rgb[a0:a1, b0:b1])
        h_out = float(np.median(hue[ring]))
        dom = p.dom[a0:a1, b0:b1]
        # each material of the patch on its own: a green one is not hidden
        # behind a larger, duller neighbour
        for k in green_k:
            part = comp & (dom == k)
            if part.sum() * px_a < o["green_min_m2"]:
                continue
            h_in, s_in = float(np.median(hue[part])), float(np.median(sat[part]))
            if not (lo <= h_in <= hi and s_in >= o["green_sat"]):
                continue
            # the place: the middle of its largest piece, inside it
            pl_lab, _n = label(part)
            big = pl_lab == int(np.argmax(np.bincount(pl_lab.ravel())[1:])) + 1
            rr, cc = np.nonzero(big)
            i = int(np.argmin((rr - rr.mean()) ** 2 + (cc - cc.mean()) ** 2))
            x, z = _px_xz(c, float(rr[i] + a0), float(cc[i] + b0))
            pl = _place(c.b, float(x), float(z), value=round(float(part.sum() * px_a)),
                        what="/".join(p.surfaces_of[k]), material=p.colours[k]["name"],
                        hue=round(h_in), saturation=round(s_in, 2), dry_grass_hue=round(h_out),
                        colour=[int(v) for v in p.rgb[a0:a1, b0:b1][part].mean(0)])
            if against is not None:
                before = against.dom[a0:a1, b0:b1][part]
                same = np.array([m_ == p.mats[k] for m_ in against.mats])
                pl["new"] = bool(same[before].mean() < 0.5)
            found.append(pl)
    found.sort(key=lambda d: -d["value"])
    flagged = [f for f in found if f.get("new", True)]
    return [_check("green_in_dry_grass", "Green grass material bordering dry grass",
                   len(flagged), 0, f"patches >= {o['green_min_m2']:g} m2" + (" (new ones)" if against else ""),
                   not flagged, found[:12],
                   green_materials=[p.colours[k]["name"] for k in green_k],
                   dry_grass_hue=round(dry_hue), all_patches=len(found))]


def check_pale(c: Ctx) -> list:
    """Pale spots in dry grass: the satellite's bright spots, which show
    through the ground material as washed-out discs."""
    from scipy.ndimage import center_of_mass, label, uniform_filter
    p, o = c.p, c.o
    grass = ("dry_grass", "dry_grass_bare", "dry_grass_green")
    ks = [k for k, sf in enumerate(p.surfaces_of) if k != p.sea_mat and any(x in grass for x in sf)]
    if p.rgb is None or not ks:
        return []
    f = max(1, int(round(2 / p.px_m)))                     # judged at 2 m
    H, W = (v // f * f for v in p.dom.shape)
    lum = p.rgb[:H, :W].astype(np.float32).mean(-1).reshape(H // f, f, W // f, f).mean((1, 3))
    g = np.isin(p.dom[:H:f, :W:f], ks)
    if not g.any():
        return []
    cell = f * p.px_m
    win = int(round(40 / cell)) * 2 + 1
    share = uniform_filter(g.astype(np.float32), win)
    diff = (lum - uniform_filter(lum * g, win) / np.maximum(share, 0.05)) * g
    lab, _n = label(diff > o["pale_contrast"])
    area = np.bincount(lab.ravel()) * cell * cell
    ids = np.flatnonzero(area >= o["pale_min_m2"])
    ids = ids[ids > 0]
    places = []
    for i in ids[np.argsort(-area[ids])]:
        r, q = center_of_mass(lab == i) if len(places) < 12 else (0, 0)
        if len(places) >= 12:
            break
        x, z = _px_xz(c, (r + 0.5) * f, (q + 0.5) * f)
        places.append(_place(c.b, float(x), float(z), value=round(float(area[i])), what="pale spot",
                             contrast=round(float(diff[lab == i].max()))))
    val = float(area[ids].sum() / (g.sum() * cell * cell))
    return [_check("pale_spots", "Pale spots in dry grass", round(val, 4), o["pale_share"],
                   f"share of the dry grass over {o['pale_contrast']:g} (0-255) brighter than its "
                   f"surroundings, spots of {o['pale_min_m2']:g} m2 or more",
                   val <= o["pale_share"], places, count=len(ids))]


def check_hard_edges(c: Ctx) -> list:
    """Edges between strongly different materials that the 7 m blend leaves
    sharp: the paint (satellite smoothed) changes by more than the threshold
    across 7 m, away from roads, rivers, rock and the sea."""
    o = c.o
    p = c.p
    if p.field is None:
        return []
    from scipy.ndimage import binary_dilation, uniform_filter
    f = p.field.astype(np.float32)
    step = max(1, int(round(3.5 / p.px_m)))
    gx = np.zeros(f.shape[:2], np.float32)
    gy = np.zeros(f.shape[:2], np.float32)
    gx[:, step:-step] = np.sqrt(((f[:, 2 * step:] - f[:, :-2 * step]) ** 2).sum(-1))
    gy[step:-step] = np.sqrt(((f[2 * step:] - f[:-2 * step]) ** 2).sum(-1))
    g = np.maximum(gx, gy)                                 # colour change across 7 m
    ok_k = [k for k, s in enumerate(p.surfaces_of) if k == p.sea_mat
            or any(x in HARD_OK_SURFACES or x in CANOPY_SURFACES for x in s)]
    excl = binary_dilation(np.isin(p.dom, ok_k), iterations=step + 2)
    hard = (g > o["hard_edge_contrast"]) & ~excl
    # metres of edge: hard pixels / the width of the band one edge makes
    band = 2 * step + 1
    bpx = p.bpx
    H, W = hard.shape
    nb = hard[:H // bpx * bpx, :W // bpx * bpx].reshape(H // bpx, bpx, W // bpx, bpx).sum(axis=(1, 3))
    metres = nb * p.px_m / band
    land = ~np.isin(p.dom, [p.sea_mat])
    landb = land[:H // bpx * bpx, :W // bpx * bpx].reshape(H // bpx, bpx, W // bpx, bpx).mean(axis=(1, 3))
    block_ha = (bpx * p.px_m) ** 2 / 1e4
    per_ha = metres / block_ha
    flagged = (per_ha > o["hard_edge_m_per_ha"]) & (landb > 0.5)
    share = float(flagged.sum()) / max(1, int((landb > 0.5).sum()))
    # material pairs across the flagged edges
    pairs = {}
    rr, cc = np.nonzero(hard)
    if len(rr):
        sel = np.random.default_rng(0).choice(len(rr), min(len(rr), 20000), replace=False)
        rr, cc = rr[sel], cc[sel]
        horiz = gx[rr, cc] >= gy[rr, cc]
        ra = np.clip(np.where(horiz, rr, rr - step - 1), 0, H - 1)
        rb = np.clip(np.where(horiz, rr, rr + step + 1), 0, H - 1)
        ca = np.clip(np.where(horiz, cc - step - 1, cc), 0, W - 1)
        cb = np.clip(np.where(horiz, cc + step + 1, cc), 0, W - 1)
        da, db = p.dom[ra, ca], p.dom[rb, cb]
        for a, b in zip(da, db):
            if a == b:
                continue
            key = " | ".join(sorted((p.colours[a]["name"], p.colours[b]["name"])))
            pairs[key] = pairs.get(key, 0) + 1
        tot = sum(pairs.values()) or 1
        pairs = {k: round(v / tot, 3) for k, v in sorted(pairs.items(), key=lambda kv: -kv[1])[:8]}
    order = np.dstack(np.unravel_index(np.argsort(-per_ha, axis=None), per_ha.shape))[0]
    places = []
    for br, bc in order[:12]:
        if not flagged[br, bc]:
            break
        x, z = _px_xz(c, br * bpx + bpx / 2, bc * bpx + bpx / 2)
        places.append(_place(c.b, float(x), float(z), value=round(float(per_ha[br, bc]), 1),
                             what="hard edge m/ha"))
    c.hard = hard
    return [_check("hard_edges", "Hard, high-contrast patch edges", round(share, 4),
                   o["hard_edge_blocks_max"],
                   f"share of land blocks with over {o['hard_edge_m_per_ha']:g} m/ha of edges that change "
                   f"colour by over {o['hard_edge_contrast']:g} (RGB) across the 7 m blend",
                   share <= o["hard_edge_blocks_max"], places, edge_m=round(float(metres.sum())),
                   flagged_blocks=int(flagged.sum()), pairs=pairs,
                   blocks_at={str(t): int(((per_ha > t) & (landb > 0.5)).sum())
                              for t in (30, 60, 100, 150, 200, 300)})]


def check_blocks(c: Ctx, against: Paint | None = None) -> list:
    o = c.o
    p = c.p
    share = p.over / max(1, p.blocks)
    places = []
    for ob in sorted(p.over_list, key=lambda d: -d["wanted"])[:12]:
        x, z = _px_xz(c, ob["bz"] * p.bpx + p.bpx / 2, ob["bx"] * p.bpx + p.bpx / 2)
        places.append(_place(c.b, float(x), float(z), value=ob["wanted"], what="materials wanted",
                             dropped=[p.colours[k]["name"] for k in ob["gone"]]))
    ok = share <= o["block_over5_share"]
    extra = {"blocks": p.blocks, "over": p.over, "max_wanted": p.maxwanted, "blends": p.blends}
    if against is not None:
        extra["against_over"] = against.over
        if against.over and (p.over - against.over) / against.over > o["block_over5_growth"]:
            ok = False
    return [_check("blocks_over_5", "64 m blocks over 5 materials (as Write-SurfaceLayers counts)",
                   p.over, int(o["block_over5_share"] * p.blocks), "blocks", ok, places, **extra)]


def object_caps() -> dict:
    """Each object class's cap, from the code that places them (AGENTS.md)."""
    caps = {}
    try:
        from . import objects as ob
        caps.update({"fences": ob.FENCE_MAX, "walls": ob.WALL_MAX, "roadside_fences": ob.ROADSIDE_FENCE_MAX,
                     "power_poles": ob.POLE_MAX, "sites": ob.SITE_MAX})
    except Exception:                   # noqa: BLE001
        caps.update({"fences": 6000, "walls": 1500, "roadside_fences": 3000, "power_poles": 1500, "sites": 500})
    try:
        from .guardrails import RAIL_MAX
        caps["guardrails"] = RAIL_MAX
    except Exception:                   # noqa: BLE001
        caps["guardrails"] = 3000
    try:
        from .features import SCRUB_MAX_BUSHES
        caps["scrub"] = SCRUB_MAX_BUSHES
    except Exception:                   # noqa: BLE001
        caps["scrub"] = 40000
    try:
        from .roadlayer import RIVER_ROCK_MAX
        caps["rocks"] = RIVER_ROCK_MAX
    except Exception:                   # noqa: BLE001
        caps["rocks"] = 4000
    try:
        from . import handplaced, outcrops
        caps["handplaced"] = handplaced.HANDPLACED_MAX
        caps["outcrops"] = outcrops.OUTCROP_MAX
    except Exception:                   # noqa: BLE001
        caps.update(handplaced=3000, outcrops=1500)
    return caps


def check_objects(bundle: Bundle, c: Ctx | None = None) -> list:
    """Object totals against their caps (whole map), and objects on roads or
    in water (in the zone)."""
    objs = bundle.objects()
    out = []
    if not objs:
        return out
    if c is None:
        caps = object_caps()
        counts = {k: len(v["prefab"]) for k, v in objs.items()}
        counts["power_poles"] = counts.pop("powerlines", 0) + counts.pop("powertowers", 0)
        rows = {}
        over = []
        for k, n in sorted(counts.items()):
            cap = caps.get(k)
            rows[k] = {"count": n, "cap": cap}
            if cap is not None and n > cap:
                over.append(k)
        tb = _read_json(os.path.join(bundle.path, "handoff", "tree_budget.json")) or {}
        if tb.get("total"):
            planted = float(tb.get("forest_trees", 0) or 0) + float(tb.get("lone_trees", 0) or 0)
            rows["trees_total"] = {"count": int(round(planted)), "cap": int(round(float(tb["total"])))}
            if planted > float(tb["total"]) * 1.001:
                over.append("trees_total")
        rep = bundle.report.get("objects") or {}
        nested = rep.get("nested_entities")
        if isinstance(nested, dict):
            nested = nested.get("total")
        if isinstance(nested, (int, float)):
            try:
                from .objects import BUILDING_ENTITY_BUDGET as bud
            except Exception:           # noqa: BLE001
                bud = 60000
            rows["building_entities"] = {"count": int(nested), "cap": bud}
            if nested > bud:
                over.append("building_entities")
        out.append(_check("object_caps", "Object totals against their caps", len(over), 0, "classes over",
                          not over, [], classes=rows, over=over))
        return out
    # objects on roads or in water, in this zone
    import shapely
    from shapely.geometry import LineString
    x0, z1 = c.x0, c.z1
    x1 = x0 + c.top.shape[1] * c.cell
    z0 = z1 - c.top.shape[0] * c.cell
    roads = [r for r in bundle.roads() if not r[3]]
    road_geom = None
    if roads:
        road_geom = shapely.union_all([LineString(xy).buffer(max(0.3, w / 2 - 0.3), cap_style="flat")
                                       for xy, w, _h, _b in roads if len(xy) >= 2])
        shapely.prepare(road_geom)
    waters = bundle.water_polygons()
    water_geom = shapely.union_all(waters) if waters else None
    if water_geom is not None:
        shapely.prepare(water_geom)
    hts = bundle.heights()
    bad_places, counts = [], {}
    for cls, v in objs.items():
        if cls in ("guardrails",):
            continue
        xz = v["xz"]
        if not len(xz):
            continue
        sel = (xz[:, 0] >= x0) & (xz[:, 0] < x1) & (xz[:, 1] >= z0) & (xz[:, 1] < z1)
        pts = xz[sel]
        if not len(pts):
            continue
        on_road = np.zeros(len(pts), bool)
        in_water = np.zeros(len(pts), bool)
        if road_geom is not None:
            on_road = shapely.contains_xy(road_geom, pts[:, 0], pts[:, 1])
        if cls != "rocks":
            if water_geom is not None:
                in_water |= shapely.contains_xy(water_geom, pts[:, 0], pts[:, 1])
            if hts is not None:
                r = np.clip((bundle.rows * bundle.cell - pts[:, 1]) / bundle.cell, 0, bundle.rows - 1).astype(int)
                cc = np.clip(pts[:, 0] / bundle.cell, 0, bundle.cols - 1).astype(int)
                in_water |= hts[r, cc] < SEA_LEVEL - 0.5
        nr, nw = int(on_road.sum()), int(in_water.sum())
        if nr or nw:
            counts[cls] = {"on_road": nr, "in_water": nw}
            for (x, z), a, b in zip(pts, on_road, in_water):
                if a or b:
                    bad_places.append(_place(bundle, float(x), float(z), value=1,
                                             what=f"{cls} {'on road' if a else 'in water'}"))
    total = sum(v["on_road"] + v["in_water"] for v in counts.values())
    return [_check("objects_on_roads_water", "Objects on roads or in water", total, 0, "objects",
                   total == 0, bad_places[:20], by_class=counts)]


# --------------------------------------------------------------------------
# pictures
# --------------------------------------------------------------------------

def _draw_overlay(img, bundle: Bundle, p: Paint, objs: dict | None, *, scale=1.0):
    """Roads, rivers, fences, buildings, bushes, rocks and lone trees over a
    picture of the window (PIL image at `scale` pixels per layer pixel)."""
    from PIL import ImageDraw
    d = ImageDraw.Draw(img, "RGBA")
    r0, _r1, c0, _c1 = p.window
    pm = p.px_m
    total_z = bundle.rows * bundle.cell

    def to_px(x, z):
        return ((np.asarray(x) / pm - c0) * scale, ((total_z - np.asarray(z)) / pm - r0) * scale)

    for xy, w in bundle.rivers():
        u, v = to_px(xy[:, 0], xy[:, 1])
        d.line(list(zip(u.tolist(), v.tolist())), fill=(40, 110, 190, 220), width=max(1, int(w / pm * scale)))
    for xy, w, _hw, br in bundle.roads():
        u, v = to_px(xy[:, 0], xy[:, 1])
        pts = list(zip(u.tolist(), v.tolist()))
        d.line(pts, fill=(25, 25, 25, 200), width=max(1, int((w + 1) / pm * scale)))
        d.line(pts, fill=(120, 112, 100, 230) if not br else (200, 200, 220, 230),
               width=max(1, int(w / pm * scale)))
    for g in bundle.building_outlines():
        for poly in getattr(g, "geoms", [g]):
            if poly.geom_type != "Polygon":
                continue
            u, v = to_px(*np.asarray(poly.exterior.coords).T)
            d.polygon(list(zip(u.tolist(), v.tolist())), fill=(200, 60, 50, 140), outline=(120, 20, 20, 255))
    if not objs:
        return
    style = {"scrub": ((34, 62, 28, 230), 0.9), "trees": ((10, 50, 14, 255), 2.4),
             "rocks": ((150, 150, 150, 255), 1.0), "fences": ((235, 60, 220, 255), 0.8),
             "roadside_fences": ((255, 140, 0, 255), 0.8), "walls": ((90, 90, 255, 255), 1.0),
             "guardrails": ((240, 240, 240, 255), 0.8), "sites": ((255, 255, 0, 255), 2.0),
             "buildings": ((220, 30, 30, 255), 2.0), "powerlines": ((255, 255, 255, 255), 1.2),
             "powertowers": ((255, 255, 255, 255), 1.5), "outcrops": ((190, 170, 140, 255), 1.5),
             "handplaced": ((0, 230, 255, 255), 1.8)}
    for cls, (col, rad_m) in style.items():
        v = objs.get(cls)
        if not v or not len(v["xz"]):
            continue
        u, w = to_px(v["xz"][:, 0], v["xz"][:, 1])
        rr = max(0.6, rad_m / pm * scale)
        inside = (u >= -5) & (w >= -5) & (u < img.width + 5) & (w < img.height + 5)
        for a, b in zip(u[inside].tolist(), w[inside].tolist()):
            if rr < 1.2:
                d.point((a, b), fill=col)
            else:
                d.ellipse([a - rr, b - rr, a + rr, b + rr], fill=col)


def _save(img, path):
    if path.lower().endswith(".jpg"):
        img.save(path, quality=90)
    else:
        img.save(path, optimize=False, compress_level=3)
    return path


CHECK_COLOURS = {"hard_edges": (255, 40, 40), "discs_rectangles": (255, 0, 255),
                 "small_patches": (255, 160, 0), "green_in_dry_grass": (0, 255, 120),
                 "straight_edges": (0, 200, 255), "pale_spots": (255, 255, 255), "stair_edges": (0, 120, 255),
                 "blocks_over_5": (255, 255, 0), "road_bed": (255, 255, 255),
                 "sand_out_of_place": (255, 220, 150), "rock_on_flat": (160, 160, 160),
                 "cut_bank_on_flat": (230, 120, 40), "rocky_grass_on_flat": (190, 190, 120),
                 "verge_off_road": (200, 120, 255), "creek_fringe_off_creek": (120, 255, 200),
                 "under_water": (0, 0, 255), "objects_on_roads_water": (255, 100, 100)}


def flags_image(p: Paint, bundle: Bundle, render, checks: list, viewpoint: dict | None = None):
    """The render with every flagged place of the failing checks circled and
    numbered (colour per check), and the viewpoint's wedge if there is one."""
    from PIL import ImageDraw
    img = render.copy()
    d = ImageDraw.Draw(img, "RGBA")
    r0, _r1, c0, _c1 = p.window
    total_z = bundle.rows * bundle.cell

    def px(x, z):
        return x / p.px_m - c0, (total_z - z) / p.px_m - r0
    if viewpoint is not None:
        poly = view_polygon(viewpoint)
        pts = [px(x, z) for x, z in poly.exterior.coords]
        d.line(pts, fill=(255, 255, 255, 255), width=2)
        u, v = px(float(viewpoint["x"]), float(viewpoint["z"]))
        d.ellipse([u - 6, v - 6, u + 6, v + 6], fill=(255, 255, 255, 255))
    rad = max(8, int(24 / p.px_m))
    for ck in checks:
        if ck["pass"]:
            continue
        col = CHECK_COLOURS.get(ck["id"], (255, 255, 255))
        for i, pl in enumerate(ck["places"][:12]):
            if "x" not in pl:
                continue
            u, v = px(pl["x"], pl["z"])
            d.ellipse([u - rad, v - rad, u + rad, v + rad], outline=col + (255,), width=3)
            d.text((u + rad + 2, v - rad), f"{ck['id'][:5]}{i + 1}", fill=col + (255,))
    return img


def legend(p: Paint, path: str):
    from PIL import Image, ImageDraw
    allc = max(1, int(p.count.sum()))
    rows = [(k, c) for k, c in enumerate(p.colours) if p.count[k] > 0]
    img = Image.new("RGB", (520, 22 * len(rows) + 8), (245, 245, 240))
    d = ImageDraw.Draw(img)
    for i, (k, c) in enumerate(rows):
        col = tuple(int(v) for v in np.clip((c["c0"] + c["s"] * 0.35) * 255, 0, 255))
        d.rectangle([6, 6 + 22 * i, 26, 22 + 22 * i], fill=col, outline=(0, 0, 0))
        d.text((34, 8 + 22 * i), f"{c['name']}  ({', '.join(p.surfaces_of[k])})  "
               f"{100.0 * p.count[k] / allc:.1f}%", fill=(0, 0, 0))
    return _save(img, path)


def crop_image(p: Paint, bundle: Bundle, x: float, z: float, half_m: float, objs=None, mark=True,
               scale=2.0):
    """A crop of the render around (x, z) local metres, with a marker."""
    from PIL import Image, ImageDraw
    r0, r1, c0, c1 = p.window
    total_z = bundle.rows * bundle.cell
    cc = x / p.px_m - c0
    rr = (total_z - z) / p.px_m - r0
    h = half_m / p.px_m
    a0, a1 = int(max(0, rr - h)), int(min(r1 - r0, rr + h))
    b0, b1 = int(max(0, cc - h)), int(min(c1 - c0, cc + h))
    if a1 <= a0 or b1 <= b0:
        return None
    base = Image.fromarray(p.rgb[a0:a1, b0:b1])
    base = base.resize((int(base.width * scale), int(base.height * scale)), Image.NEAREST)
    sub = Paint()
    sub.__dict__.update(p.__dict__)
    sub.window = (r0 + a0, r0 + a1, c0 + b0, c0 + b1)
    _draw_overlay(base, bundle, sub, objs, scale=scale)
    if mark:
        d = ImageDraw.Draw(base)
        u, v = (cc - b0) * scale, (rr - a0) * scale
        d.ellipse([u - 14, v - 14, u + 14, v + 14], outline=(255, 0, 0), width=2)
    return base


# --------------------------------------------------------------------------
# the command
# --------------------------------------------------------------------------

def _zone_window(bundle: Bundle, bounds, n: int):
    e0, n0, e1, n1 = bounds
    L, B, R, T = bundle.bounds
    pm = (R - L) / n
    c0 = int(math.floor((max(e0, L) - L) / pm))
    c1 = int(math.ceil((min(e1, R) - L) / pm))
    r0 = int(math.floor((T - min(n1, T)) / pm))
    r1 = int(math.ceil((T - max(n0, B)) / pm))
    if c1 <= c0 or r1 <= r0:
        raise ValueError(f"zone {bounds} is outside the map {bundle.bounds}")
    return (r0, r1, c0, c1)


def _layer_n(bundle: Bundle) -> int:
    from PIL import Image
    w, h = Image.open(bundle.layers[0]["mask"]).size
    return 2 * max(w, h)


def _views_of(place: dict, viewpoints: dict) -> list:
    if not viewpoints:
        return []
    from shapely.geometry import Point
    pt = Point(place["x"], place["z"])
    seen, out = set(), []
    for v in viewpoints.values():
        if v["name"] in seen:
            continue
        seen.add(v["name"])
        if view_polygon(v).buffer(32).contains(pt):
            out.append(v["name"].split("_", 1)[0])
    return out


def run_preview(bundle_path: str, *, against: str | None = None, zones: list[str] | None = None,
                out_dir: str | None = None, zones_file: str | None = None,
                viewpoints_file: str | None = None, whole_map: bool | None = None,
                options: dict | None = None, crops: int = 3, fill_from: str | None = None,
                addon: str | None = None, against_addon: str | None = None, log=print) -> dict:
    t_start = time.perf_counter()
    opts = dict(DEFAULTS)
    opts.update(options or {})
    wsl = wsl_settings()
    other = Bundle(against, wsl=None if (against_addon or addon) else wsl,
                   addon=against_addon or addon) if against else None
    fill = Bundle(fill_from, wsl=wsl) if fill_from else other
    b = Bundle(bundle_path, fill_from=fill, wsl=None if addon else wsl, addon=addon)
    if other is not None and other.fill is None:
        other.fill = b
    vps = load_viewpoints(viewpoints_file)
    named = load_zones(b, zones_file)
    want = []
    if zones:
        for z in zones:
            want.append(parse_zone(z, b, named, vps))
    if whole_map is None:
        whole_map = not zones
    if whole_map:
        want.insert(0, ("map", b.bounds))
    out_dir = out_dir or os.path.join(os.getcwd(), f"preview_{b.name}")
    os.makedirs(out_dir, exist_ok=True)
    n = _layer_n(b)
    report = {"bundle": b.path, "against": other.path if other else None, "out": os.path.abspath(out_dir),
              "map_bounds": list(b.bounds), "crs": b.crs, "cell_m": b.cell, "layer_m": b.cell * b.cols / n,
              "thresholds": {k: (list(v) if isinstance(v, tuple) else v) for k, v in opts.items()},
              "zones": [], "notes": []}
    objs = b.objects()
    tim = {}
    t = time.perf_counter()
    report["objects"] = check_objects(b)
    for zname, zb in want:
        tz = time.perf_counter()
        win = _zone_window(b, zb, n)
        p = paint(b, win)
        t_paint = time.perf_counter() - tz
        c = _ctx(b, p, opts)
        po = paint(other, win) if other is not None else None
        checks = []
        checks += check_blocks(c, po)
        checks += check_edges(c)
        checks += check_patches(c)
        checks += check_hard_edges(c)
        checks += check_pale(c)
        checks += check_green(c, po)
        checks += check_wrong_place(c)
        checks += check_objects(b, c)
        zdir = out_dir
        pre = zname.replace(":", "_")
        from PIL import Image
        ext = ".jpg" if p.rgb.shape[0] * p.rgb.shape[1] > 9e6 else ".png"
        images = {}
        render = Image.fromarray(p.rgb)
        images["paint"] = _save(render.copy(), os.path.join(zdir, f"{pre}_paint{ext}"))
        _draw_overlay(render, b, p, objs)
        images["render"] = _save(render, os.path.join(zdir, f"{pre}_render{ext}"))
        if p.sat is not None:
            side = Image.new("RGB", (p.rgb.shape[1] * 2 + 8, p.rgb.shape[0]), (255, 255, 255))
            side.paste(Image.fromarray(p.sat), (0, 0))
            side.paste(render, (p.rgb.shape[1] + 8, 0))
            images["satellite_vs_render"] = _save(side, os.path.join(zdir, f"{pre}_satellite_vs_render{ext}"))
        images["legend"] = legend(p, os.path.join(zdir, f"{pre}_legend.png"))
        images["flags"] = _save(flags_image(p, b, render, checks, vps.get(zname) if vps else None),
                                os.path.join(zdir, f"{pre}_flags{ext}"))
        zrep = {"name": zname, "bounds": [round(v, 1) for v in zb], "window_px": list(p.window),
                "paint_summary": paint_summary(p), "images": images}
        if po is not None:
            same = np.array([[pa == pb for pb in po.mats] for pa in p.mats])
            changed = ~same[p.dom, po.dom]
            ch = np.zeros_like(p.rgb)
            g = (0.3 * p.rgb.mean(-1)).astype(np.uint8)
            ch[...] = g[..., None]
            ch[changed] = p.rgb[changed] // 2 + np.array([127, 0, 0], np.uint8)
            before_img = Image.fromarray(po.rgb)
            _draw_overlay(before_img, other, po, other.objects())
            panel = Image.new("RGB", (p.rgb.shape[1] * 3 + 16, p.rgb.shape[0]), (255, 255, 255))
            panel.paste(before_img, (0, 0))
            panel.paste(render, (p.rgb.shape[1] + 8, 0))
            panel.paste(Image.fromarray(ch), (2 * p.rgb.shape[1] + 16, 0))
            images["before_after_changed"] = _save(panel, os.path.join(zdir, f"{pre}_before_after_changed{ext}"))
            pairs = {}
            if changed.any():
                a_, b_ = po.dom[changed], p.dom[changed]
                key = a_.astype(np.int64) * 256 + b_
                u, cnt = np.unique(key, return_counts=True)
                for kk, nn in sorted(zip(u, cnt), key=lambda t: -t[1])[:12]:
                    pairs[f"{po.colours[kk // 256]['name']} -> {p.colours[kk % 256]['name']}"] = round(
                        float(nn) * p.px_m ** 2 / 1e4, 2)
            zrep["changed"] = {"ha": round(float(changed.sum()) * p.px_m ** 2 / 1e4, 2),
                               "share": round(float(changed.mean()), 4), "top_ha": pairs}
            co = _ctx(other, po, opts)
            ochecks = (check_blocks(co) + check_edges(co) + check_patches(co) + check_hard_edges(co) + check_pale(co)
                       + check_green(co) + check_wrong_place(co) + check_objects(other, co))
            zrep["against_checks"] = {k["id"]: {"value": k["value"], "pass": k["pass"],
                                                "places": len(k["places"])} for k in ochecks}
            zrep["new_flags"] = new_flags(checks, zrep["against_checks"])
        # crops of the worst places
        cdir = os.path.join(zdir, f"{pre}_crops")
        for ck in checks:
            for i, pl in enumerate(ck["places"]):
                if vps:
                    pl["views"] = _views_of(pl, vps)
                if i < crops and "x" in pl:
                    im = crop_image(p, b, pl["x"], pl["z"], 96.0, objs)
                    if im is not None:
                        os.makedirs(cdir, exist_ok=True)
                        pl["crop"] = _save(im, os.path.join(cdir, f"{ck['id']}_{i + 1}.png"))
        zrep["checks"] = checks
        zrep["seconds"] = {"paint": round(t_paint, 2), "total": round(time.perf_counter() - tz, 2)}
        report["zones"].append(zrep)
        bad = [k["id"] for k in checks if not k["pass"]]
        log(f"preview {zname}: {zrep['paint_summary'][:160]}...")
        log(f"  checks: {len(checks) - len(bad)} pass, {len(bad)} flag ({', '.join(bad) or 'none'}); "
            f"{zrep['seconds']['total']} s -> {images['render']}")
        if zrep.get("new_flags"):
            log("  new or worse than before: " + "; ".join(
                f"{f['id']} {f['before']} -> {f['value']} (limit {f['threshold']} {f['unit']})" for f in zrep["new_flags"]))
    tim["total"] = round(time.perf_counter() - t_start, 2)
    report["seconds"] = tim
    report["notes"] = b.notes + ([f"against: {x}" for x in other.notes] if other else [])
    jp = os.path.join(out_dir, "preview.json")
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, default=_json_default)
    report["json"] = jp
    return report


WORSE_BY = 1.5            # a check that failed before too: worse than this many times its old value


def _json_default(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def new_flags(checks: list, before: dict) -> list:
    """Flags the change brought: checks that pass on the --against bundle and
    fail now, or that failed there and are now worse by half. A flag the world
    had before is not the change's fault, so a look round does not stop on it."""
    out = []
    for k in checks:
        if k["pass"]:
            continue
        b = before.get(k["id"])
        why = None
        if b is None or b["pass"]:
            why = "new"
        elif k["id"] == "green_in_dry_grass":
            why, b = "new", {"value": 0}    # with --against it counts only new patches
        else:
            try:
                now, was = float(k["value"]), float(b["value"])
                if now > was * WORSE_BY and now > was:
                    why = "worse"
            except (TypeError, ValueError):
                pass
        if why:
            out.append({"id": k["id"], "title": k["title"], "why": why, "value": k["value"],
                        "before": b["value"] if b else None, "threshold": k["threshold"], "unit": k["unit"]})
    return out


def main_cli(args) -> int:
    zones = list(args.zone or [])
    try:
        rep = run_preview(args.bundle, against=args.against, zones=zones, out_dir=args.out,
                          zones_file=args.zones_file, viewpoints_file=args.viewpoints,
                          whole_map=True if args.map else None, crops=args.crops,
                          fill_from=args.fill_from, addon=args.addon,
                          against_addon=args.against_addon, log=(lambda *a: None) if args.json else print)
    except (FileNotFoundError, ValueError) as e:
        print(f"error: {e}")
        return 2
    if args.json:
        print(json.dumps(rep, indent=1, default=_json_default))
    else:
        for n in rep["notes"]:
            print(f"  note: {n}")
        print(f"  report: {rep['json']} ({rep['seconds']['total']} s)")
    return 0
