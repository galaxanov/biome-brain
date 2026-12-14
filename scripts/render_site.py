"""Draw a hand-placement site file over the bundle's satellite map.

    python render_site.py placements/point-sur-20k/<site>.csv [more.csv ...]
        [--bundle <bundle dir>] [--out <png>] [--margin 30] [--ppm 3]
        [--budget N] [--src <checkout>/src]
    python render_site.py --centre 601133,4018113 --size 300 --out yard.png
        [--list-outlines]   (no rows: a scouting view of any square of the map)
    python render_site.py --pivot "<prefab>" 601133.0,4018113.0 35
        (the pivot easting,northing that puts the model's middle on a point)

Each row is drawn as the ground its model covers (handplaced.footprint, the
same polygon the build uses to make room): red = structure (stands in for a
building), orange = fence/wall piece or gate (anything under /Walls/ or a
DoorSet_: these may touch each other), yellow = prop, magenta = a model Biome
Brain has no size for (stockmodels.py or prefab_sizes.py): drawn at the size
measure_prefabs.py reads from the game's .pak files when they are on this PC,
else as a guessed circle. A white tick from the
pivot shows the model's +Z (its "front" axis at yaw 0 = north; that is not
necessarily the door side). Labels are the CSV line numbers.
Under it: roads and trails from roads.layer at their width (grey), mapped
building outlines (cyan), mapped fences/walls (green lines), water (blue).
Grid lines every 10 m, labelled every 50 m in EPSG:26910 metres.

It also prints checks: rows on a road, in water, on a slope the model cannot
sit on, closer than 1 m to another row, structures off any mapped outline,
rows over the budget, unknown prefabs. Read-only on the bundle; it writes the
PNG and a satellite tile cache (JPEG tiles of 256 px in %TEMP%/biome_brain_satcache,
or the folder BB_SATCACHE names), made the first time an area is drawn: that
call decodes the whole satellite_map.png (20480 px on the 20 km map: about
10 s and 1.3 GB of memory).

Pixel <-> coordinates (printed for every image):
    E = crop_e0 + x_px / ppm        N = crop_n1 - y_px / ppm
and on the bundle's satellite_map.png itself (bounds from manifest.json grid):
    E = left + x_px * m_per_px      N = top - y_px * m_per_px
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BUNDLE = os.path.join("out", "point-sur-20k")          # from the working directory
DEFAULT_SRC = os.path.join(os.path.dirname(HERE), "src")         # this checkout's src
CACHE_ROOT = os.environ.get("BB_SATCACHE") or os.path.join(
    __import__("tempfile").gettempdir(), "biome_brain_satcache")
TILE = 256
SLOPE_RISE_STRUCT_M = 1.5     # ground rise under a building's footprint it can hide
SLOPE_PROP_DEG = 25.0         # a prop on steeper ground floats or sinks
CLEAR_M = 1.0


# ---------------------------------------------------------------------------
# bundle data
# ---------------------------------------------------------------------------
class Bundle:
    def __init__(self, path):
        self.path = path
        with open(os.path.join(path, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        self.crs = m.get("crs", "EPSG:26910")
        g = m["grid"]
        self.left, self.bottom, self.right, self.top = g["bounds"]
        self.cell = g["cell_m"]
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        self.sat_path = os.path.join(path, "satellite_map.png")
        with Image.open(self.sat_path) as im:
            self.sat_w, self.sat_h = im.size
        self.mpp = (self.right - self.left) / self.sat_w
        st = os.stat(self.sat_path)
        tag = f"{os.path.basename(os.path.normpath(path))}_{int(st.st_mtime)}_{self.sat_w}"
        self.cache = os.path.join(CACHE_ROOT, tag)

    # satellite ---------------------------------------------------------
    def sat_crop(self, e0, n0, e1, n1):
        """RGB image of the square e0..e1, n0..n1 at the satellite's own
        resolution, and the exact bounds it covers."""
        from PIL import Image
        x0 = max(int(math.floor((e0 - self.left) / self.mpp)), 0)
        x1 = min(int(math.ceil((e1 - self.left) / self.mpp)), self.sat_w)
        y0 = max(int(math.floor((self.top - n1) / self.mpp)), 0)
        y1 = min(int(math.ceil((self.top - n0) / self.mpp)), self.sat_h)
        tiles = [(i, j) for j in range(y0 // TILE, (y1 - 1) // TILE + 1)
                 for i in range(x0 // TILE, (x1 - 1) // TILE + 1)]
        missing = [t for t in tiles if not os.path.exists(self._tile(*t))]
        if missing:
            self._make_tiles(missing)
        out = Image.new("RGB", (x1 - x0, y1 - y0))
        for i, j in tiles:
            with Image.open(self._tile(i, j)) as t:
                out.paste(t.convert("RGB"), (i * TILE - x0, j * TILE - y0))
        bounds = (self.left + x0 * self.mpp, self.top - y1 * self.mpp,
                  self.left + x1 * self.mpp, self.top - y0 * self.mpp)
        return out, bounds

    def _tile(self, i, j):
        return os.path.join(self.cache, f"t_{i}_{j}.jpg")

    def _make_tiles(self, tiles):
        from PIL import Image
        os.makedirs(self.cache, exist_ok=True)
        print(f"  (decoding {os.path.basename(self.sat_path)} once for {len(tiles)} new tiles ...)",
              flush=True)
        # grow the request a little so neighbouring views are cached too
        need = set(tiles)
        for i, j in list(tiles):
            for di in (-2, -1, 0, 1, 2):
                for dj in (-2, -1, 0, 1, 2):
                    a, b = i + di, j + dj
                    if 0 <= a * TILE < self.sat_w and 0 <= b * TILE < self.sat_h:
                        need.add((a, b))
        need = [t for t in need if not os.path.exists(self._tile(*t))]
        with Image.open(self.sat_path) as im:
            im.load()
            for i, j in need:
                box = (i * TILE, j * TILE, min((i + 1) * TILE, self.sat_w),
                       min((j + 1) * TILE, self.sat_h))
                im.crop(box).save(self._tile(i, j), quality=88)

    # vectors -----------------------------------------------------------
    def roads(self, box):
        """[(LineString in grid CRS, width m, highway)] near box."""
        from shapely.geometry import LineString, box as sbox
        widths = {}
        ref = os.path.join(self.path, "objects", "roads_reference.csv")
        if os.path.exists(ref):
            with open(ref, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    try:
                        widths[int(r["road_index"])] = float(r["width_m"])
                    except (ValueError, KeyError):
                        pass
        path = os.path.join(self.path, "roads.layer")
        out = []
        if not os.path.exists(path):
            return out
        area = sbox(*box)
        # Road_<n> or Road_<n>_part<k> (a road cut in parts)
        head = re.compile(r"^SplineShapeEntity\s+Road_(\d+)\w*\s*\{\s*//\s*([^|]+)")
        cur = None
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = head.match(line)
                if m:
                    if cur and len(cur["pts"]) > 1:
                        out.append(cur)
                    cur = {"id": int(m.group(1)), "hw": m.group(2).strip(), "pts": [], "o": None}
                    continue
                if cur is None:
                    continue
                t = line.strip()
                if t.startswith("coords") and cur["o"] is None:
                    x, _y, z = map(float, t.split()[1:4])
                    cur["o"] = (x, z)
                elif t.startswith("Position") and cur["o"] is not None:
                    x, _y, z = map(float, t.split()[1:4])
                    cur["pts"].append((self.left + cur["o"][0] + x, self.bottom + cur["o"][1] + z))
        if cur and len(cur["pts"]) > 1:
            out.append(cur)
        res = []
        for r in out:
            ls = LineString(r["pts"])
            if ls.intersects(area):
                res.append((ls, widths.get(r["id"], 4.0), r["hw"]))
        return res

    def _gj(self, name, box):
        p = os.path.join(self.path, "objects", name)
        if not os.path.exists(p):
            p = os.path.join(self.path, name)
            if not os.path.exists(p):
                return None
        import geopandas as gpd
        g = gpd.read_file(p)
        if g.empty:
            return g
        g = (g.set_crs(4326) if g.crs is None else g).to_crs(self.crs)
        return g.cx[box[0]:box[2], box[1]:box[3]]

    def outlines(self, box):
        g = self._gj("buildings.geojson", box)
        return [] if g is None else list(g.geometry)

    def lines(self, box):
        g = self._gj("vectors.geojson", box)
        if g is None:
            return []
        return [(geom, str(c)) for geom, c in zip(g.geometry, g.get("obj_class", [""] * len(g)))]

    def water(self, box):
        out = []
        for name in ("water.geojson", "rivers_water.geojson"):
            g = self._gj(name, box)
            if g is not None:
                out += [x for x in g.geometry if x is not None and not x.is_empty]
        return out

    def ground(self, box):
        """(array, transform) of heightmap.tif over box, or (None, None)."""
        p = os.path.join(self.path, "heightmap.tif")
        if not os.path.exists(p):
            return None, None
        import rasterio
        from rasterio.windows import from_bounds
        with rasterio.open(p) as ds:
            w = from_bounds(*box, ds.transform).round_offsets().round_lengths()
            a = ds.read(1, window=w, boundless=True, fill_value=float("nan")).astype("float64")
            return a, ds.window_transform(w)


# ---------------------------------------------------------------------------
# rows
# ---------------------------------------------------------------------------
def _pak_rect(r):
    """The footprint of a prefab measured from the game's .pak files
    (measure_prefabs.py), or None."""
    try:
        sys.path.insert(0, HERE)                # scripts/ (measure_prefabs, pakread)
        import measure_prefabs
        m = measure_prefabs.measure(r["prefab"])
    except Exception:
        return None
    if m.get("status") != "measured":
        return None
    from shapely.geometry import Polygon
    a = math.radians(r["yaw"])
    ux, uy, vx, vy = math.cos(a), -math.sin(a), math.sin(a), math.cos(a)
    s = r["scale"]
    hx, hz = max(m["size_x"], 0.2) / 2 * s, max(m["size_z"], 0.2) / 2 * s
    cx, cz = m["ox"] * s, m["oz"] * s
    return Polygon([(r["e"] + (cx + i * hx) * ux + (cz + j * hz) * vx,
                     r["n"] + (cx + i * hx) * uy + (cz + j * hz) * vy)
                    for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def load_rows(paths, hp):
    rows, problems = [], []
    for p in paths:
        with open(p, encoding="utf-8-sig") as f:
            got, probs = hp.parse_site(f.read(), os.path.basename(p)[:-4])
        has_size = getattr(hp, "has_size", hp.is_known)
        for r in got:
            r["poly"] = hp.footprint(r["prefab"], r["e"], r["n"], r["yaw"], r["scale"])
            kind = hp.KNOWN.get(r["prefab"], (None, None))[0]
            low = r["prefab"].lower()
            linear = kind == "piece" or "/walls/" in low or "/doorset_" in low
            r["kind"] = ("piece" if linear else "structure" if hp.is_structure(r["prefab"])
                         else "prop")
            r["known"] = has_size(r["prefab"])
            r["pak"] = None
            if not r["known"] and not r["prefab"].startswith("PLACEHOLDER_"):
                r["pak"] = _pak_rect(r)          # its real size, if the game files are here
                if r["pak"] is not None:
                    r["poly"] = r["pak"]
        rows += got
        problems += probs
    return rows, problems


def checks(rows, bundle, roads, water, outlines, budget, hp):
    from shapely.geometry import Point
    import numpy as np
    out = []
    road_polys = [(ls.buffer(w / 2.0, cap_style=2), hw) for ls, w, hw in roads]
    gbox = None
    if rows:
        xs = [c for r in rows for c in r["poly"].bounds[0::2]]
        ys = [c for r in rows for c in r["poly"].bounds[1::2]]
        gbox = (min(xs) - 5, min(ys) - 5, max(xs) + 5, max(ys) + 5)
    dem, tr = bundle.ground(gbox) if gbox else (None, None)

    def ground_stats(poly):
        if dem is None:
            return None
        import rasterio.features
        mask = rasterio.features.geometry_mask([poly], dem.shape, tr, invert=True, all_touched=True)
        v = dem[mask]
        v = v[np.isfinite(v)]
        return (float(v.min()), float(v.max())) if len(v) else None

    for r in rows:
        tag = f"line {r['line']:>3} ({r['site']}) {hp.stockmodels.short_name(r['prefab'])}"
        if not r["known"] and not r["prefab"].startswith("PLACEHOLDER_"):
            circle = '3 m' if r['kind'] == 'structure' else '1 m'
            if r.get("pak") is not None:
                out.append(f"{tag}: not in prefab_sizes.py: drawn at its measured size, but the "
                           f"build makes room for a {circle} circle only (add it to "
                           "prefab_sizes.py with measure_prefabs.py)")
            else:
                out.append(f"{tag}: size unknown (drawn as a {circle} circle; not in the paks)")
        for rp, hw in road_polys:
            a = r["poly"].intersection(rp).area
            if a > 0.05:
                out.append(f"{tag}: on the road ({hw}, {a:.1f} m2 of its footprint)")
                break
        for w in water:
            if r["poly"].intersects(w):
                out.append(f"{tag}: in mapped water")
                break
        gs = ground_stats(r["poly"])
        if gs:
            rise = gs[1] - gs[0]
            r["rise"] = rise
            if r["kind"] == "structure" and rise > SLOPE_RISE_STRUCT_M:
                out.append(f"{tag}: ground rises {rise:.1f} m under it (over "
                           f"{SLOPE_RISE_STRUCT_M} m: part of it hangs or is buried)")
            if r["kind"] == "prop":
                # the cells the footprint touches span about its width + 2 cells
                d = 2.0 * max(math.sqrt(r["poly"].area / math.pi), 1.0) + 2.0 * bundle.cell
                deg = math.degrees(math.atan2(rise, d))
                if deg > SLOPE_PROP_DEG:
                    out.append(f"{tag}: on a {deg:.0f} degree slope")
        if r["kind"] == "structure" and outlines:
            share = max((r["poly"].intersection(o).area for o in outlines), default=0.0)
            if share < 0.3 * r["poly"].area:
                near = min(o.distance(Point(r["e"], r["n"])) for o in outlines)
                if near > 5.0:
                    out.append(f"{tag}: a structure on no mapped outline (nearest {near:.0f} m): "
                               "check it stands where the satellite shows a roof")
    # spacing (pieces of one line may touch each other)
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if a["kind"] == "piece" and b["kind"] == "piece":
                continue
            d = a["poly"].distance(b["poly"])
            if d < CLEAR_M:
                what = "overlap" if a["poly"].intersects(b["poly"]) else f"{d:.1f} m apart"
                out.append(f"line {a['line']} and line {b['line']} ({a['site']}): {what} "
                           f"(keep {CLEAR_M:g} m clear unless one stands on the other on purpose)")
    if budget is not None and len(rows) > budget:
        out.append(f"{len(rows)} rows: over the budget of {budget}")
    return out


# ---------------------------------------------------------------------------
# drawing
# ---------------------------------------------------------------------------
COLOURS = {"structure": (255, 60, 60), "piece": (255, 150, 30), "prop": (255, 235, 40),
           "unknown": (255, 60, 255)}


def render(bundle, box, rows, out_png, ppm, title, hp, notes):
    from PIL import Image, ImageDraw, ImageFont
    sat, (e0, n0, e1, n1) = bundle.sat_crop(*box)
    W, H = int(round((e1 - e0) * ppm)), int(round((n1 - n0) * ppm))
    img = sat.resize((W, H), Image.LANCZOS).convert("RGBA")
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    try:
        font = ImageFont.truetype("arial.ttf", 13)
        fsmall = ImageFont.truetype("arial.ttf", 11)
    except OSError:
        font = fsmall = ImageFont.load_default()

    def px(e, n):
        return ((e - e0) * ppm, (n1 - n) * ppm)

    def poly_xy(geom):
        return [px(x, y) for x, y in geom.exterior.coords]

    bb = (e0, n0, e1, n1)
    # grid
    step = 10
    for e in range(int(math.ceil(e0 / step)) * step, int(e1) + 1, step):
        strong = e % 50 == 0
        d.line([px(e, n0), px(e, n1)], fill=(255, 255, 255, 70 if strong else 28), width=1)
        if strong:
            d.text((px(e, n1)[0] + 2, 2), f"E{e}", fill=(255, 255, 255, 220), font=fsmall)
    for n in range(int(math.ceil(n0 / step)) * step, int(n1) + 1, step):
        strong = n % 50 == 0
        d.line([px(e0, n), px(e1, n)], fill=(255, 255, 255, 70 if strong else 28), width=1)
        if strong:
            d.text((2, px(e0, n)[1] + 1), f"N{n}", fill=(255, 255, 255, 220), font=fsmall)
    # water
    for w in bundle.water(bb):
        geoms = getattr(w, "geoms", [w])
        for g in geoms:
            if g.geom_type == "Polygon":
                d.polygon(poly_xy(g), outline=(60, 140, 255, 230), fill=(60, 140, 255, 50))
    # roads
    for ls, w, hw in bundle.roads(bb):
        pts = [px(x, y) for x, y in ls.coords]
        d.line(pts, fill=(200, 200, 200, 120), width=max(int(w * ppm), 1), joint="curve")
        d.line(pts, fill=(255, 255, 255, 200), width=1)
    # mapped outlines and lines
    for o in bundle.outlines(bb):
        for g in getattr(o, "geoms", [o]):
            d.polygon(poly_xy(g), outline=(0, 230, 255, 255))
    for geom, cls in bundle.lines(bb):
        for g in getattr(geom, "geoms", [geom]):
            if g.geom_type == "LineString":
                d.line([px(x, y) for x, y in g.coords], fill=(60, 230, 90, 220), width=2)
    # rows
    for r in rows:
        key = r["kind"] if (r["known"] or r["prefab"].startswith("PLACEHOLDER_")) else "unknown"
        c = COLOURS[key]
        d.polygon(poly_xy(r["poly"]), outline=c + (255,), fill=c + (70,))
        x, y = px(r["e"], r["n"])
        rad = math.radians(r["yaw"])
        tick = max(2.0, 0.35 * math.sqrt(r["poly"].area)) * ppm
        d.line([(x, y), (x + math.sin(rad) * tick, y - math.cos(rad) * tick)],
               fill=(255, 255, 255, 255), width=2)
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(0, 0, 0, 255))
        if r["kind"] != "piece" or r.get("label_pieces"):
            d.text((x + 3, y + 2), str(r["line"]), fill=(255, 255, 255, 255), font=fsmall,
                   stroke_width=2, stroke_fill=(0, 0, 0, 255))
    # title, scale bar, north
    d.rectangle([0, H - 40, W, H], fill=(0, 0, 0, 150))
    d.text((6, H - 36), title, fill=(255, 255, 255, 255), font=font)
    d.text((6, H - 19), f"crop E {e0:.0f}-{e1:.0f}, N {n0:.0f}-{n1:.0f}; {ppm:g} px/m; "
           f"E = {e0:.0f} + x/{ppm:g}, N = {n1:.0f} - y/{ppm:g}", fill=(220, 220, 220, 255),
           font=fsmall)
    bar = 20 if (e1 - e0) < 200 else 50 if (e1 - e0) < 600 else 100
    bx = W - bar * ppm - 12
    d.rectangle([bx, H - 30, bx + bar * ppm, H - 24], fill=(255, 255, 255, 255))
    d.text((bx, H - 20), f"{bar} m", fill=(255, 255, 255, 255), font=fsmall)
    d.polygon([(W - 18, 8), (W - 24, 24), (W - 12, 24)], fill=(255, 255, 255, 230))
    d.text((W - 22, 26), "N", fill=(255, 255, 255, 255), font=fsmall)
    img = Image.alpha_composite(img, over).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    img.save(out_png)
    return (e0, n0, e1, n1)


def list_outlines(bundle, box):
    """Print the mapped building outlines inside box (labelled O1, O2 ... in
    the order printed; the image does not number them)."""
    outs = [o for o in bundle.outlines(box) if o is not None and not o.is_empty]
    outs.sort(key=lambda o: (-o.centroid.y, o.centroid.x))
    print(f"{len(outs)} mapped outlines (middle E, N; long x short m; bearing of the long side; "
          "yaw for a model whose long side is on its X / its Z axis):")
    for i, o in enumerate(outs, 1):
        rect = o.minimum_rotated_rectangle
        c = list(rect.exterior.coords)[:4]
        sides = [(math.dist(c[k], c[(k + 1) % 4]), c[k], c[(k + 1) % 4]) for k in range(2)]
        sides.sort(key=lambda t: -t[0])
        (ln, p, q), (sh, _p2, _q2) = sides
        brg = math.degrees(math.atan2(q[0] - p[0], q[1] - p[1])) % 180.0
        print(f"  O{i}: {o.centroid.x:.1f}, {o.centroid.y:.1f}; {ln:.1f} x {sh:.1f}; "
              f"bearing {brg:.0f}; yaw X-long {(brg - 90) % 180:.0f} (or +180), "
              f"Z-long {brg:.0f} (or +180); area {o.area:.0f} m2")


def pivot_for(prefab, centre_e, centre_n, yaw, hp, scale=1.0):
    """The pivot (easting, northing) that puts a model's middle on a point:
    pivot = middle - R(yaw) (ox, oz)."""
    kind, val = hp.KNOWN.get(prefab, (None, None))
    ox = oz = 0.0
    if kind == "building":
        ox, oz = val["ox"], val["oz"]
    else:
        try:
            from biome_brain import prefab_sizes
            if prefab in prefab_sizes.MEASURED:
                ox, oz = prefab_sizes.MEASURED[prefab][2:4]
        except ImportError:
            pass
    r = math.radians(yaw)
    de = (ox * math.cos(r) + oz * math.sin(r)) * scale
    dn = (-ox * math.sin(r) + oz * math.cos(r)) * scale
    return centre_e - de, centre_n - dn


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="site CSV files")
    ap.add_argument("--bundle", default=DEFAULT_BUNDLE,
                    help="bundle folder (default out/point-sur-20k in the working directory)")
    ap.add_argument("--src", default=DEFAULT_SRC, help="a Biome Brain checkout's src folder")
    ap.add_argument("--out", help="PNG to write (default: <first file>.png in the cwd)")
    ap.add_argument("--margin", type=float, default=30.0, help="metres around the rows")
    ap.add_argument("--ppm", type=float, default=0.0, help="pixels per metre (default: fit 1600 px)")
    ap.add_argument("--centre", help="E,N: draw this square instead of the rows' box")
    ap.add_argument("--size", type=float, default=300.0, help="side of the --centre square (m)")
    ap.add_argument("--budget", type=int, help="rows allowed for these files")
    ap.add_argument("--no-checks", action="store_true")
    ap.add_argument("--list-outlines", action="store_true",
                    help="print the mapped outlines in the view: middle, long x short side, "
                         "bearing of the long side, and the yaw that lays a model along it")
    ap.add_argument("--pivot", nargs=3, metavar=("PREFAB", "E,N", "YAW"),
                    help="print the pivot that puts PREFAB's middle on E,N at YAW, and exit")
    a = ap.parse_args(argv)
    sys.path.insert(0, a.src)
    from biome_brain import handplaced as hp
    if a.pivot:
        pre, en, yaw = a.pivot
        ce, cn = (float(v) for v in en.split(","))
        pe, pn = pivot_for(pre, ce, cn, float(yaw), hp)
        print(f"{pe:.2f},{pn:.2f}")
        return 0
    if not a.files and not a.centre:
        ap.error("give site files or --centre")
    bundle = Bundle(a.bundle)
    rows, problems = load_rows(a.files, hp) if a.files else ([], [])
    for p in problems:
        print(f"  {p['site']}.csv line {p['line']}: {p['level']}: {p['msg']}")
    if a.centre:
        ce, cn = (float(v) for v in a.centre.split(","))
        h = a.size / 2.0
        box = (ce - h, cn - h, ce + h, cn + h)
    elif rows:
        from shapely.ops import unary_union
        b = unary_union([r["poly"] for r in rows]).bounds
        box = (b[0] - a.margin, b[1] - a.margin, b[2] + a.margin, b[3] + a.margin)
    else:
        print("no rows to draw")
        return 1
    side = max(box[2] - box[0], box[3] - box[1])
    ppm = a.ppm or max(min(1600.0 / side, 8.0), 0.5)
    out = a.out or (os.path.splitext(os.path.basename(a.files[0]))[0] + ".png" if a.files
                    else f"view_{int(box[0])}_{int(box[1])}.png")
    names = ", ".join(os.path.basename(f) for f in a.files) or "scouting view"
    title = f"{names}: {len(rows)} rows" + (f" / budget {a.budget}" if a.budget else "")
    crop = render(bundle, box, rows, out, ppm, title, hp, [])
    print(f"wrote {out}  ({len(rows)} rows; crop E {crop[0]:.1f}-{crop[2]:.1f} "
          f"N {crop[1]:.1f}-{crop[3]:.1f}; {ppm:g} px/m: E = {crop[0]:.1f} + x/{ppm:g}, "
          f"N = {crop[3]:.1f} - y/{ppm:g})")
    if a.list_outlines:
        list_outlines(bundle, crop)
    if rows and not a.no_checks:
        bb = crop
        issues = checks(rows, bundle, bundle.roads(bb), bundle.water(bb), bundle.outlines(bb),
                        a.budget, hp)
        kinds = {}
        for r in rows:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        nested = sum(hp.nested(r["prefab"]) for r in rows)
        print(f"rows by kind: {kinds}; nested entities of the stock buildings: {nested}")
        if issues:
            print(f"{len(issues)} checks to look at:")
            for s in issues:
                print("  - " + s)
        else:
            print("checks: nothing found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
