"""One before/after sheet of game pictures (Look.ps1, the fast look loop).

    python -m biome_brain.looksheet <out.jpg> --tile terrace <before> <after> [--tile ...] [--json out.json]

<before> and <after> are Measure-World.ps1 shot folders (<index>_<view>.png);
"-" for no before. One row per view: before | after | difference x4. Views are
matched by name. The numbers: the mean absolute difference over all RGB values
(0-255; two launches of the same world differ by about 0.6, so under NOISE_MAD
a view is called unchanged) and the share of pixels that differ by more than
16 in a channel.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

import numpy as np

NOISE_MAD = 1.0        # 0..255; a repainted against a freshly built world: 0.65 mean, 0.97 worst view
TOL = 16
CELL_W = 800           # width of one picture on the sheet


def shots(folder: str) -> dict:
    """{view name: file} of a Measure-World.ps1 shot folder, in shot order."""
    out = {}
    if folder and folder != "-" and os.path.isdir(folder):
        found = [(int(m.group(1)), m.group(2), f) for f in os.listdir(folder)
                 if (m := re.match(r"^(\d+)_(.*)\.png$", f))]
        for _, name, f in sorted(found):
            out[name] = os.path.join(folder, f)
    return out


def _cell(a, size):
    from PIL import Image
    if a is None:
        return Image.new("RGB", size, (40, 40, 40))
    return Image.fromarray(a).resize(size, Image.LANCZOS)


def make_sheet(tiles: list, out: str) -> dict:
    """tiles: [(tile, before folder or "-", after folder)]. Writes `out`,
    returns the numbers per view."""
    from PIL import Image, ImageDraw
    rows, strips = [], []
    for tile, before, after in tiles:
        A, B = shots(before), shots(after)
        for name in list(B) + [n for n in A if n not in B]:
            a = np.asarray(Image.open(A[name]).convert("RGB")) if name in A else None
            b = np.asarray(Image.open(B[name]).convert("RGB")) if name in B else None
            row = {"tile": tile, "view": name, "before": A.get(name), "after": B.get(name)}
            diff = None
            if a is not None and b is not None and a.shape == b.shape:
                d = np.abs(a.astype(np.int16) - b.astype(np.int16))
                row["mad"] = round(float(d.mean()), 3)
                row["share_over_16"] = round(float((d.max(axis=2) > TOL).mean()), 5)
                row["verdict"] = "unchanged (noise)" if row["mad"] < NOISE_MAD else "changed"
                diff = np.repeat(np.clip(d.max(axis=2) * 4, 0, 255).astype(np.uint8)[..., None], 3, axis=2)
            else:
                row["verdict"] = ("no picture after" if b is None else "no picture before" if a is None
                                  else f"sizes differ {a.shape[1]}x{a.shape[0]} {b.shape[1]}x{b.shape[0]}")
            rows.append(row)
            ref = b if b is not None else a
            size = (CELL_W, max(1, round(CELL_W * ref.shape[0] / ref.shape[1])))
            strip = Image.new("RGB", (CELL_W * 3 + 16, size[1] + 18), (255, 255, 255))
            for i, im in enumerate((a, b, diff)):
                strip.paste(_cell(im, size), (i * (CELL_W + 8), 18))
            text = f"{tile} / {name}: before | after | difference x4    {row['verdict']}"
            if "mad" in row:
                text += f", mean difference {row['mad']:.2f} of 255, {row['share_over_16']:.1%} of pixels"
            ImageDraw.Draw(strip).text((4, 3), text, fill=(0, 0, 0))
            strips.append(strip)
    if not strips:
        raise ValueError("no pictures in: " + ", ".join(str(t[2]) for t in tiles))
    # a JPEG holds 65,500 rows; 45 pictures fit, more are scaled down
    h = sum(s.height for s in strips)
    sheet = Image.new("RGB", (strips[0].width, h), (255, 255, 255))
    y = 0
    for s in strips:
        sheet.paste(s, (0, y))
        y += s.height
    if h > 60000:
        sheet = sheet.resize((max(1, sheet.width * 60000 // h), 60000), Image.LANCZOS)
    sheet.save(out, quality=88)
    return {"sheet": os.path.abspath(out), "views": rows,
            "changed": sum(r["verdict"] == "changed" for r in rows),
            "unchanged": sum(r["verdict"].startswith("unchanged") for r in rows)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="looksheet")
    ap.add_argument("out")
    ap.add_argument("--tile", nargs=3, action="append", required=True, metavar=("NAME", "BEFORE", "AFTER"))
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    try:
        res = make_sheet(a.tile, a.out)
    except (OSError, ValueError) as e:
        print(f"error: {e}")
        return 1
    for r in res["views"]:
        print(f"  {r['tile']}/{r['view']}: {r['verdict']}" + (f" ({r['mad']:.2f})" if "mad" in r else ""))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
