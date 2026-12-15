"""The open-sea swell of a map: where it comes from, and the angle the game's
ocean simulation needs for it.

The game has two wave systems. The shore breakers (ShoreSimulation plus a shore
map, built in Workbench) run toward the land by themselves: their direction is
the distance to the shore. The open-sea swell (OceanSimulation, an FFT sea)
runs where its OceanWindAngle points, the same everywhere on the map, so that
angle has to fit the coast. This module picks the direction (the profile's
output.swell_from_deg, else the side of the map the sea is on), turns it into
OceanWindAngle for the manifest, and measures from sampled wave heights which
way a running sea really travels:

    python -m biome_brain.ocean samples.json        (Measure-OceanDirection.ps1)
"""

from __future__ import annotations

import json
import math
import sys

import numpy as np

# What OceanWindAngle means. The engine says only "wind direction (degrees) in
# FFT computation". For a swell that comes from compass bearing B, the angle is:
#   compass_from  B            clockwise from north, where the swell comes from
#   compass_to    B + 180      clockwise from north, where it goes
#   math_to       270 - B      from +X (east) toward +Z (north), where it goes
#   math_from     90 - B       the same axis, where it comes from
# Measured in the game on 14 December 2026 (ocean heights sampled by script on a
# 512 m square of open sea, 60 frames; docs/workbench-tests/waves.md): angle 90
# ran to compass 359 (north), 315 to 133.5 (south-east), 0 to 90 (east). Only
# math_to fits all three. For a northwest swell (315) it gives the same number
# as compass_from, which is why Point Sur was right by luck; other coasts are not.
# enfusion/tools/OceanAngle.ps1 holds the same word.
CONVENTIONS = ("compass_from", "compass_to", "math_to", "math_from")
ANGLE_CONVENTION = "math_to"

# mean seaward normal shorter than this: the sea is all round (an island, a
# strait), and no side is "the" sea side
_MIN_SIDE = 0.2


def wind_angle(swell_from_deg: float, convention: str = ANGLE_CONVENTION) -> float:
    """OceanWindAngle (0 to 360) for a swell from this compass bearing."""
    b = float(swell_from_deg)
    angle = {"compass_from": b, "compass_to": b + 180.0,
             "math_to": 270.0 - b, "math_from": 90.0 - b}[convention]
    return round(angle % 360.0, 1) % 360.0


def swell_setting(output: dict | None) -> float | None:
    """The profile's output.swell_from_deg: the compass bearing the swell comes
    from, 0 to 360, or None when it is left out. Raises ValueError otherwise."""
    v = (output or {}).get("swell_from_deg")
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 360:
        raise ValueError(f"output.swell_from_deg {v!r} is not a compass bearing from 0 to 360 "
                         "(where the swell comes from: 270 is west)")
    return float(v) % 360.0


def sea_bearing(ocean) -> float | None:
    """The compass bearing of the side the sea is on: the mean seaward normal of
    the shoreline in a north-up ocean mask. None without a shore, and when the
    sea is all round."""
    o = np.asarray(ocean, dtype=bool)
    if o.ndim != 2 or not o.any() or o.all():
        return None
    # count the shore edges one direction at a time, in booleans (one byte a
    # cell: a 10,240-cell map stays near 100 MB, not 3 GB in int arrays)
    sea_e = np.count_nonzero(o[:, 1:] & ~o[:, :-1])          # land, sea to its east
    sea_w = np.count_nonzero(~o[:, 1:] & o[:, :-1])
    sea_n = np.count_nonzero(o[:-1, :] & ~o[1:, :])          # row 0 is north
    sea_s = np.count_nonzero(~o[:-1, :] & o[1:, :])
    east, north = float(sea_e - sea_w), float(sea_n - sea_s)
    edges = float(sea_e + sea_w + sea_n + sea_s)
    if math.hypot(east, north) < _MIN_SIDE * edges:
        return None
    return round(math.degrees(math.atan2(east, north)) % 360.0, 1) % 360.0


def ocean_block(output: dict | None, ocean) -> dict:
    """The manifest's "ocean" entry, {} for a map without sea or (with no
    swell_from_deg) with the sea all round: such a map keeps the angle of
    BB_OceanSimSwell_01.emat. Build-EnfusionMap.ps1 writes wind_angle into the
    addon's copy of that file."""
    if ocean is None or not np.asarray(ocean).any():
        return {}
    swell, source = swell_setting(output), "profile"
    if swell is None:
        swell, source = sea_bearing(ocean), "coast"
    if swell is None:
        return {}
    return {"ocean": {"swell_from_deg": swell, "swell_source": source,
                      "wind_angle": wind_angle(swell)}}


# --------------------------------------------------------------------------- #
# measuring a running sea
# --------------------------------------------------------------------------- #
def measure_direction(heights, times, step_m: float, min_wave_m: float = 40.0) -> dict:
    """Which way a sampled sea travels.

    heights: (frames, n, n) wave heights, row = +Z (north), column = +X (east);
    times: seconds. Each wave of the n x n patch is fitted with one part that
    runs along its wave vector and one that runs against it (deep-water speed,
    times a factor that is fitted too), so the frames may be unevenly spaced.
    Returns travels_to_deg and comes_from_deg (compass), forward_share (the
    share of the wave energy within 90 degrees of that direction: 1 is a
    travelling swell, 0.5 a standing sea), time_factor, fit (0 to 1, the share
    of the motion explained) and height_std_m; or {"frozen": True}."""
    h = np.asarray(heights, dtype="float64")
    t = np.asarray(times, dtype="float64")
    if h.ndim != 3 or h.shape[1] != h.shape[2] or len(t) != len(h) or len(h) < 6:
        raise ValueError("need at least 6 frames of n x n heights with their times")
    std = float(h.std())
    moved = float((h - h.mean(axis=0)).std())
    if np.ptp(t) <= 0 or moved < 1e-4:
        return {"frozen": True, "height_std_m": round(std, 3)}
    n = h.shape[1]
    k1 = 2 * np.pi * np.fft.fftfreq(n, d=step_m)
    kz, kx = np.meshgrid(k1, k1, indexing="ij")
    k = np.hypot(kx, kz)
    # half of the plane (the other half is its mirror), long waves only
    use = (k > 0) & (k <= 2 * np.pi / min_wave_m) & ((kz > 0) | ((kz == 0) & (kx > 0)))
    f = np.fft.fft2(h - h.mean(axis=(1, 2), keepdims=True))[:, use]
    kx, kz, w0 = kx[use], kz[use], np.sqrt(9.81 * k[use])
    total = float((np.abs(f) ** 2).sum())

    def fit(s):
        a = np.exp(-1j * s * w0[None] * t[:, None])         # runs along k
        b = np.conj(a)                                      # runs against k
        ab = (np.conj(a) * b).sum(axis=0)
        fa, fb = (np.conj(a) * f).sum(axis=0), (np.conj(b) * f).sum(axis=0)
        det = np.maximum(len(t) ** 2 - np.abs(ab) ** 2, 1e-6 * len(t) ** 2)
        ca = (len(t) * fa - ab * fb) / det
        cb = (len(t) * fb - np.conj(ab) * fa) / det
        rest = float((np.abs(f - ca * a - cb * b) ** 2).sum())
        return rest, np.abs(ca) ** 2, np.abs(cb) ** 2

    factors = np.arange(0.2, 3.001, 0.02)
    best = min(factors, key=lambda s: fit(s)[0])
    rest, along, against = fit(best)
    ux, uz = np.r_[kx, -kx] / np.r_[k[use], k[use]], np.r_[kz, -kz] / np.r_[k[use], k[use]]
    e = np.r_[along, against]
    ex, ez = float((e * ux).sum()), float((e * uz).sum())
    to = math.degrees(math.atan2(ex, ez)) % 360.0
    ahead = ux * ex + uz * ez > 0
    return {"travels_to_deg": round(to, 1), "comes_from_deg": round((to + 180) % 360, 1),
            "forward_share": round(float(e[ahead].sum() / e.sum()), 3),
            "time_factor": round(float(best), 2),
            "fit": round(1 - rest / total, 3), "height_std_m": round(std, 3)}


def conventions_for(angle: float, comes_from_deg: float, tol_deg: float = 25.0) -> list[str]:
    """The conventions under which this OceanWindAngle gives a swell measured as
    coming from comes_from_deg. Measure at angle 0 and at 90."""
    out = []
    for c in CONVENTIONS:
        d = (wind_angle(comes_from_deg, c) - angle + 180) % 360 - 180
        if abs(d) <= tol_deg:
            out.append(c)
    return out


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print(__doc__)
        return 2
    with open(argv[0], encoding="utf-8-sig") as f:
        d = json.load(f)
    r = measure_direction(d["heights"], d["times"], float(d["step"]))
    if "angle" in d and d["angle"] is not None and not r.get("frozen"):
        r["wind_angle"] = float(d["angle"])
        r["conventions"] = conventions_for(float(d["angle"]), r["comes_from_deg"])
    print(json.dumps(r, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
