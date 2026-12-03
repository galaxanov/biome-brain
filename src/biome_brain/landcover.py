"""Biome arbitration — the one `biome_id` owner.

Phase 1 (terrain-only): every land cell is a residual; its biome is the
highest-weight biome whose `when:` is true (ties by declaration order), else the
fallback.

Phase 2 (land-cover): CALVEG `claims` are definite and are never renamed by
`when:`. Everything else is arbitrated — the candidate set is the biomes whose
`candidates` hold the cell's CALVEG code or OSM class (a cell with no vegetation
source is a residual = all biomes), resolved by declaration order + a true
`when:`, else the fallback. Only arbitration-decided cells are sieved; definite
CALVEG cells are never touched. `lc_source` records who decided each cell
(1 calveg-claim, 2 osm, 4 arbitration, 5 fallback); `disagree` flags claimed
cells the terrain/OSM arbitration would have called something else.

Config model adapted from GameRealisticMap (Julien Etelain), MIT.
"""

from __future__ import annotations

import numpy as np

from .conditions import eval_when
from . import calveg as _calveg
from .osm import CLASS_CODE as _OSM_CLASS_CODE

# lc_source codes
SRC_CALVEG = 1
SRC_OSM = 2
SRC_ARBITRATION = 4
SRC_FALLBACK = 5


def resolve_biome_id(land, biomes, fallback_code, when_masks):
    """biome_id (uint8), arbitrated (bool). Weight-primary, declaration-order tie-break."""
    shape = land.shape
    biome_id = np.zeros(shape, np.uint8)
    best_w = np.full(shape, -np.inf, np.float32)
    for spec in biomes:                       # ascending declaration order
        elig = land & when_masks[spec.code]
        take = elig & (spec.weight > best_w)  # strict '>' keeps the earlier biome on a tie
        biome_id[take] = spec.code
        best_w[take] = spec.weight
    residual = land & (biome_id == 0)
    biome_id[residual] = fallback_code
    return biome_id, land.copy()


def sieve_biome_id(biome_id, arbitrated, sieve_m2, cell_m, connectivity=8):
    import rasterio.features
    size_px = max(1, int(round(sieve_m2 / (cell_m ** 2))))
    try:
        out = rasterio.features.sieve(biome_id, size=size_px, mask=arbitrated,
                                      connectivity=connectivity)
    except TypeError:
        # Older rasterio without the mask kw: sentinel the non-sieved cells, sieve,
        # then RESTORE their original biome_id (not 0). Non-arbitrated cells include
        # definite CALVEG claims and exclusions in Phase 2 — zeroing them would wipe
        # the claim layer. Restoring biome_id[~arbitrated] keeps ocean/excl at 0
        # (already 0 there) and preserves claims, matching the masked path exactly.
        sent = biome_id.copy()
        sent[~arbitrated] = 255
        out = rasterio.features.sieve(sent, size=size_px, connectivity=connectivity)
        out[~arbitrated] = biome_id[~arbitrated]
        # A tiny arbitrated cluster whose largest neighbour was the 255 sentinel can
        # be rewritten to 255; restore those to their original biome.
        leaked = (out == 255) & arbitrated
        out[leaked] = biome_id[leaked]
    return out.astype(np.uint8)


def build_biome_id(reg, profile, cell_m):
    """Evaluate every biome when: over the raster registry, arbitrate, sieve."""
    land = reg["land"]
    when_masks = {}
    for spec in profile.biomes:
        if spec.when_compiled is None:
            when_masks[spec.code] = np.ones(land.shape, bool)
        else:
            when_masks[spec.code] = eval_when(spec.when_compiled, reg) & land
    biome_id, arbitrated = resolve_biome_id(land, profile.biomes,
                                            profile.fallback_code, when_masks)
    sieve_m2 = (profile.geometry or {}).get("sieve_m2", 100)
    biome_id = sieve_biome_id(biome_id, arbitrated, sieve_m2, cell_m)
    return biome_id


# --------------------------------------------------------------------------- #
# Phase 2: CALVEG/OSM precedence + arbitration
# --------------------------------------------------------------------------- #
def _when_masks(profile, reg, land):
    out = {}
    for b in profile.biomes:
        if b.when_compiled is None:
            out[b.code] = np.ones(land.shape, bool)
        else:
            out[b.code] = eval_when(b.when_compiled, reg) & land
    return out


def _source_masks(profile, reg):
    """Per-biome boolean masks for CALVEG claims/candidates and OSM candidates."""
    calveg_code = reg.get("calveg_code")
    calveg_codes = reg.get("calveg_codes") or [None]
    osm_code = reg.get("osm_code")
    shape = reg["land"].shape
    claim_cal, cand_cal, cand_osm = {}, {}, {}
    for b in profile.biomes:
        if calveg_code is not None:
            claim_cal[b.code] = _calveg.mask_for_codes(calveg_code, calveg_codes, b.claim_codes("calveg"))
            cand_cal[b.code] = _calveg.mask_for_codes(calveg_code, calveg_codes, b.candidate_codes("calveg"))
        else:
            claim_cal[b.code] = np.zeros(shape, bool)
            cand_cal[b.code] = np.zeros(shape, bool)
        if osm_code is not None and b.candidate_codes("osm"):
            ids = [_OSM_CLASS_CODE[name] for name in b.candidate_codes("osm") if name in _OSM_CLASS_CODE]
            cand_osm[b.code] = np.isin(osm_code, ids) if ids else np.zeros(shape, bool)
        else:
            cand_osm[b.code] = np.zeros(shape, bool)
    return claim_cal, cand_cal, cand_osm


def _arbitrate(region, profile, when_masks, cand_cal, cand_osm, residual):
    """Resolve non-claimed cells. Returns (biome_id, lc_source), fallback NOT applied.

    Declaration order encodes weight precedence: the first biome (in order) whose
    `when:` is true and that lists the cell as a candidate (or the cell is a
    residual) wins. `lc_source` = 2 (osm) when only an OSM candidate made it
    eligible, else 4 (arbitration: CALVEG candidate or terrain residual).
    """
    biome_id = np.zeros(region.shape, np.uint8)
    lc_source = np.zeros(region.shape, np.uint8)
    no_residual = np.zeros(region.shape, bool)
    for b in profile.biomes:
        # A claim-only biome (when: null) never grabs residual (gap) cells — it
        # appears only where its CALVEG code is claimed. Only an explicit `when:`
        # opts a biome into residual/candidate arbitration.
        res = residual if b.when_compiled is not None else no_residual
        elig = region & (biome_id == 0) & when_masks[b.code] & (
            cand_cal[b.code] | cand_osm[b.code] | res)
        biome_id[elig] = b.code
        osm_only = cand_osm[b.code] & ~cand_cal[b.code]
        lc_source[elig] = np.where(osm_only[elig], SRC_OSM, SRC_ARBITRATION)
    return biome_id, lc_source


def build_landcover(reg, profile, cell_m):
    """Phase-2 biome_id with CALVEG>OSM precedence. Writes `lc_source`,
    `disagree` into `reg` and returns biome_id (uint8)."""
    land = reg["land"]
    calveg_code = reg.get("calveg_code")
    calveg_codes = reg.get("calveg_codes") or [None]
    osm_code = reg.get("osm_code")
    when_masks = _when_masks(profile, reg, land)
    claim_cal, cand_cal, cand_osm = _source_masks(profile, reg)

    # CALVEG exclusion codes (urban/water/barren/ag): no vegetation biome here.
    excl_codes = (profile.sources.get("calveg") or {}).get("exclude", []) or []
    if calveg_code is not None:
        excl = _calveg.mask_for_codes(calveg_code, calveg_codes, excl_codes) & land
    else:
        excl = np.zeros(land.shape, bool)

    # residual = a cell with NO usable vegetation candidate (claim/candidate/osm).
    # Such a cell (incl. an unlisted CALVEG code) falls through to terrain `when:`.
    any_cand = np.zeros(land.shape, bool)
    for b in profile.biomes:
        any_cand |= cand_cal[b.code] | cand_osm[b.code]
    residual = land & ~excl & ~any_cand

    # 1) Arbitration over ALL land (ignoring claims) — this is what terrain/OSM
    #    alone would say; used both for non-claimed cells and the disagree flag.
    arb_id, arb_src = _arbitrate(land, profile, when_masks, cand_cal, cand_osm, residual)
    fb = land & (arb_id == 0)
    arb_id[fb] = profile.fallback_code
    arb_src[fb] = SRC_FALLBACK

    # 2) Claims (definite), declaration order; first claim wins on any overlap.
    claim_id = np.zeros(land.shape, np.uint8)
    for b in profile.biomes:
        m = land & (claim_id == 0) & claim_cal[b.code]
        claim_id[m] = b.code
    claimed = claim_id > 0

    biome_id = arb_id.copy()
    lc_source = arb_src.copy()
    biome_id[claimed] = claim_id[claimed]
    lc_source[claimed] = SRC_CALVEG

    # 3) disagree: a claimed cell the arbitration would have called a *different*
    #    real biome (not merely the fallback). Signals stale CALVEG / burn scar.
    reg["disagree"] = claimed & (arb_id != claim_id) & (arb_src != SRC_FALLBACK)

    # 4) exclusion: CALVEG urban/water/barren/ag -> no biome (not fallback).
    biome_id[excl] = 0
    lc_source[excl] = 0

    # 5) sieve only arbitration-decided cells; never a claim or an exclusion.
    arbitrated = land & ~claimed & ~excl
    sieve_m2 = (profile.geometry or {}).get("sieve_m2", 100)
    biome_id = sieve_biome_id(biome_id, arbitrated, sieve_m2, cell_m)

    reg["lc_source"] = lc_source
    reg["calveg_exclude"] = excl
    return biome_id


def confusion_table(reg, profile) -> dict:
    """CALVEG-code x OSM-class cell counts + CALVEG-biome vs arbitration summary,
    for report.json. Small and honest about disagreement."""
    out = {"lc_source_pct": {}, "calveg_x_osm": {}, "disagree_cells": 0}
    land = reg["land"]
    nland = int(land.sum()) or 1
    src = reg.get("lc_source")
    if src is not None:
        names = {SRC_CALVEG: "calveg", SRC_OSM: "osm", SRC_ARBITRATION: "arbitration",
                 SRC_FALLBACK: "fallback"}
        for code, name in names.items():
            out["lc_source_pct"][name] = round(100 * float(((src == code) & land).sum()) / nland, 2)
    dis = reg.get("disagree")
    if dis is not None:
        out["disagree_cells"] = int(dis.sum())
    calveg_code = reg.get("calveg_code")
    calveg_codes = reg.get("calveg_codes") or [None]
    osm_code = reg.get("osm_code")
    if calveg_code is not None and osm_code is not None:
        from .osm import CODE_CLASS
        tab = {}
        both = land & (calveg_code > 0) & (osm_code > 0)
        cids = np.unique(calveg_code[both])
        for cid in cids:
            cstr = calveg_codes[int(cid)] if int(cid) < len(calveg_codes) else str(int(cid))
            row = {}
            sel = both & (calveg_code == cid)
            for oid in np.unique(osm_code[sel]):
                row[CODE_CLASS.get(int(oid), str(int(oid)))] = int((sel & (osm_code == oid)).sum())
            tab[str(cstr)] = row
        out["calveg_x_osm"] = tab
    return out
