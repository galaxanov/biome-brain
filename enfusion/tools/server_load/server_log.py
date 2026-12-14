"""Read what an Arma Reforger process wrote to its console.log, and compare runs.

  python -I server_log.py parse console.log [--start HH:MM:SS] [--json OUT]
  python -I server_log.py compare RESULT_A.json RESULT_B.json [--entities-a E.json --entities-b E.json]

parse: the load milestones ("Entities load", "Game::LoadEntities took", the
"World statistics" block), the engine's own -logStats lines (FPS, frame time,
Mem, Player, Streaming(Dynam, Static, ...)), join/online milestones and every
distinct error. Works on a dedicated server, a listen server (game exe started
with -server), a client (-client) and an offline game (-world): the lines are
the same engine's.

compare: the difference between two Measure-ServerLoad.ps1 results (for
example the same map with and without its scrub bushes), divided by the
difference in placed entities when count_layer_entities.py JSONs are given:
bytes of server memory, milliseconds of load and of frame time per entity.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys

TIME = r"^(\d\d:\d\d:\d\d\.\d+)"
STATS_RE = re.compile(TIME + r".*?FPS: ([\d.]+), frame time \(avg: ([\d.]+) ms, min: ([\d.]+) ms, max: ([\d.]+) ms"
                      r"(?:, mean: ([\d.]+) ms)?(?:, median: ([\d.]+) ms)?\).*?Mem: (\d+) kB"
                      r"(?:, Player: (\d+))?(?:, AI: (\d+))?.*?"
                      r"(?:Streaming\(Dynam: (\d+), Static: (\d+), Disabled: (\d+) \| New: (\d+), Del: (\d+)(?:, Bump: (\d+))?\))?\s*$")
MILESTONES = {
    "log_start": r"Initializing engine",
    "world_load_begin": r"Entities load '",
    "world_statistics": r"WORLD\s+: World statistics:",
    "load_entities_done": r"Game::LoadEntities took",
    "offline_game": r"Entered offline game state",
    "online_game": r"Entered online game state",
    "local_server_start": r"Starting local multiplayer server",
    "dedicated_server_start": r"Starting dedicated server",
    "client_start": r"Starting multiplayer client",
    "rpl_listen": r"RPL listen address",
    "rpl_server_start": r"Starting RPL server, listening on address",
    "rpl_client_start": r"Starting RPL client",
    "rpl_connect_event": r"RplSession::RplRuntimeEvent: Connect",
    "rpl_disconnect_event": r"RplSession::RplRuntimeEvent: (Disconnect|Error)",
    "backend_unavailable": r"Backend services are not available",
    "server_ready": r"(?i)server (is )?ready|ServerReady",
    "player_connected": r"(?i)player .*(connected|joined)|OnPlayerConnected|### Connecting player",
    "replication_error": r"(?i)JIP_ERROR|inconsistent item table|Unable to start replication|Connection process did not finish",
}


def to_s(hms: str) -> float:
    h, m, s = hms.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse(path, start=None):
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    t0 = to_s(start) if start else None
    first_time = None
    ms = {}
    stats = []
    world = {}
    in_stats = False
    load_ms = None
    errors = {}
    version = None
    loaded_addons = []
    listen = None
    day = 0.0
    last = None
    for ln in lines:
        m = re.match(TIME, ln)
        t = None
        if m:
            t = to_s(m.group(1)) + day
            if last is not None and t < last - 3600:
                day += 86400
                t += 86400
            last = t
            if first_time is None:
                first_time = t
        if version is None:
            mv = re.search(r"Creating game instance\([^)]*\), version (.+?)\s*\.?\s*$", ln)
            if mv:
                version = mv.group(1).rstrip(".")
        ma = re.search(r"gproj: '([^']+)' guid: '([0-9A-Fa-f]+)'", ln)
        if ma:
            loaded_addons.append({"gproj": ma.group(1), "guid": ma.group(2)})
        for k, pat in MILESTONES.items():
            if k not in ms and t is not None and re.search(pat, ln):
                ms[k] = t
        mrs = re.search(r"Starting RPL server, listening on address ([\d.]+:\d+)", ln)
        if mrs:
            listen = mrs.group(1)
        mlo = re.search(r"Game::LoadEntities took: ([\d.]+) ms", ln)
        if mlo and load_ms is None:
            load_ms = float(mlo.group(1))
        if re.search(r"WORLD\s+: World statistics:", ln):
            in_stats = True
            continue
        if in_stats:
            mw = re.search(r"WORLD\s+: ([A-Za-z/ ]+?) (\d+)(.*)$", ln)
            if mw:
                world[mw.group(1).strip()] = int(mw.group(2))
                continue
            in_stats = False
        s = STATS_RE.match(ln)
        if s:
            g = s.groups()
            stats.append({
                "t": to_s(g[0]) + day, "fps": float(g[1]), "frame_avg_ms": float(g[2]), "frame_min_ms": float(g[3]),
                "frame_max_ms": float(g[4]), "frame_median_ms": float(g[6]) if g[6] else None,
                "mem_kb": int(g[7]), "players": int(g[8]) if g[8] else None, "ai": int(g[9]) if g[9] else None,
                "stream_dynamic": int(g[10]) if g[10] else None, "stream_static": int(g[11]) if g[11] else None,
                "stream_disabled": int(g[12]) if g[12] else None,
            })
        me = re.search(r"\((E|F)\): (.*)$", ln)
        if me:
            key = re.sub(r"\d+(\.\d+)?", "#", me.group(2).strip())[:160]
            e = errors.setdefault(key, {"count": 0, "first": me.group(2).strip()[:300]})
            e["count"] += 1
    base = t0 if t0 is not None else first_time
    rel = (lambda t: None if t is None or base is None else round(t - base, 2))
    return {
        "log": path,
        "game_version": version,
        "loaded_addons": loaded_addons,
        "milestones_s": {k: rel(v) for k, v in sorted(ms.items(), key=lambda kv: kv[1])},
        "milestones_clock": {k: v for k, v in ms.items()},
        "load_entities_ms": load_ms,
        "rpl_listen_address": listen,
        "world_statistics": world,
        "stats": [{**s, "t_s": rel(s["t"])} for s in stats],
        "errors": sorted(errors.values(), key=lambda e: -e["count"])[:40],
        "time_base": "process start (--start)" if t0 is not None else "first log line",
    }


def summarize(stats, t_from=None, t_to=None):
    """Median/percentiles of the -logStats lines whose t_s lies in [t_from, t_to]."""
    sel = [s for s in stats if s.get("t_s") is not None
           and (t_from is None or s["t_s"] >= t_from) and (t_to is None or s["t_s"] <= t_to)]
    if not sel:
        return None

    def med(k):
        v = [s[k] for s in sel if s.get(k) is not None]
        return round(statistics.median(v), 3) if v else None

    def pct(k, q):
        v = sorted(s[k] for s in sel if s.get(k) is not None)
        if not v:
            return None
        return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]
    return {
        "lines": len(sel),
        "fps_median": med("fps"),
        "frame_avg_ms_median": med("frame_avg_ms"),
        "frame_avg_ms_p95": pct("frame_avg_ms", 0.95),
        "frame_max_ms_p95": pct("frame_max_ms", 0.95),
        "frame_max_ms_max": max(s["frame_max_ms"] for s in sel),
        "engine_mem_mb_median": round(med("mem_kb") / 1024, 1) if med("mem_kb") else None,
        "players_max": max((s["players"] or 0) for s in sel),
        "stream_static_median": med("stream_static"),
        "stream_dynamic_median": med("stream_dynamic"),
    }


def compare(a_path, b_path, ea=None, eb=None):
    with open(a_path, encoding="utf-8") as f:
        a = json.load(f)
    with open(b_path, encoding="utf-8") as f:
        b = json.load(f)
    out = {"a": a_path, "b": b_path, "phases": {}}
    n_a = n_b = None
    if ea and eb:
        with open(ea, encoding="utf-8") as f:
            n_a = json.load(f)["entities_with_coords"]
        with open(eb, encoding="utf-8") as f:
            n_b = json.load(f)["entities_with_coords"]
    else:
        n_a = (a.get("server", {}).get("world_statistics") or {}).get("Total entities")
        n_b = (b.get("server", {}).get("world_statistics") or {}).get("Total entities")
    dn = (n_b - n_a) if (n_a is not None and n_b is not None) else None
    out["entities"] = {"a": n_a, "b": n_b, "delta": dn,
                       "source": "count_layer_entities.py" if ea and eb else "engine World statistics 'Total entities'"}

    def per(dv, scale=1.0):
        if dv is None or not dn:
            return None
        return round(dv * scale / dn, 6)
    for key in ("load", "idle", "client", "vcons"):
        pa, pb = a.get(key) or {}, b.get(key) or {}
        row = {}
        for k in sorted(set(pa) | set(pb)):
            va, vb = pa.get(k), pb.get(k)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and not isinstance(va, bool):
                row[k] = {"a": va, "b": vb, "delta": round(vb - va, 4)}
        if row:
            out["phases"][key] = row
    per_entity = {}
    idle_a, idle_b = a.get("idle") or {}, b.get("idle") or {}
    for k, scale, name in (("process_private_mb_median", 1024 * 1024, "server_private_bytes_per_entity"),
                           ("engine_mem_mb_median", 1024 * 1024, "server_engine_mem_bytes_per_entity"),
                           ("frame_avg_ms_median", 1000.0, "server_frame_us_per_entity")):
        if isinstance(idle_a.get(k), (int, float)) and isinstance(idle_b.get(k), (int, float)):
            per_entity[name] = per(idle_b[k] - idle_a[k], scale)
    la, lb = a.get("load") or {}, b.get("load") or {}
    if isinstance(la.get("load_entities_ms"), (int, float)) and isinstance(lb.get("load_entities_ms"), (int, float)):
        per_entity["server_load_us_per_entity"] = per(lb["load_entities_ms"] - la["load_entities_ms"], 1000.0)
    ca, cb = a.get("client") or {}, b.get("client") or {}
    for k, scale, name in (("server_private_mb_median", 1024 * 1024, "server_private_bytes_per_entity_with_client"),
                           ("join_s", 1e6, "join_us_per_entity")):
        if isinstance(ca.get(k), (int, float)) and isinstance(cb.get(k), (int, float)):
            per_entity[name] = per(cb[k] - ca[k], scale)
    out["per_entity"] = per_entity
    out["note"] = ("Deltas between two runs on a shared PC carry noise: repeat each run (3x) and compare medians "
                   "before trusting a per-entity figure under a few bytes or microseconds.")
    return out


def read_samples(path):
    import csv
    rows = []
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                row = {}
                for k, v in r.items():
                    try:
                        row[k] = float(v) if v not in ("", None) else None
                    except ValueError:
                        row[k] = v
                rows.append(row)
    except FileNotFoundError:
        pass
    return rows


def window_median(rows, key, t_from, t_to):
    v = [r[key] for r in rows if isinstance(r.get(key), float) and r.get("t_s") is not None
         and (t_from is None or r["t_s"] >= t_from) and (t_to is None or r["t_s"] <= t_to)]
    return round(statistics.median(v), 2) if v else None


def window_max(rows, key, t_from=None, t_to=None):
    v = [r[key] for r in rows if isinstance(r.get(key), float) and r.get("t_s") is not None
         and (t_from is None or r["t_s"] >= t_from) and (t_to is None or r["t_s"] <= t_to)]
    return round(max(v), 2) if v else None


def run_result(manifest_path):
    """Measure-ServerLoad.ps1 writes a manifest; this turns it into the result."""
    with open(manifest_path, encoding="utf-8-sig") as f:
        m = json.load(f)
    ph = m.get("phases") or {}
    srv = parse(m["server_log"], m.get("server_start_clock")) if m.get("server_log") else None
    cli = parse(m["client_log"], m.get("server_start_clock")) if m.get("client_log") else None
    rows = read_samples(m.get("samples_csv") or "")
    warnings = list(m.get("warnings") or [])
    res = {k: m.get(k) for k in ("label", "status", "abort_reason", "mode", "world", "addons", "addons_dir",
                                 "server_command", "client_command", "date", "machine", "conditions")}
    ms = (srv or {}).get("milestones_s") or {}
    res["load"] = {
        "process_start_to_world_load_begin_s": ms.get("world_load_begin"),
        "process_start_to_world_loaded_s": ms.get("load_entities_done"),
        "process_start_to_rpl_server_s": ms.get("rpl_server_start"),
        "load_entities_ms": (srv or {}).get("load_entities_ms"),
        "peak_process_private_mb_during_load": window_max(rows, "server_private_mb", None, ph.get("loaded_s")),
    }
    res["server"] = {k: (srv or {}).get(k) for k in ("game_version", "milestones_s", "rpl_listen_address",
                                                      "world_statistics", "loaded_addons", "errors", "log")}

    def phase(t_from, t_to, client=False):
        if t_from is None or t_to is None:
            return None
        s = summarize((srv or {}).get("stats") or [], t_from, t_to) or {}
        out = {"from_s": t_from, "to_s": t_to, **s}
        out["process_private_mb_median"] = window_median(rows, "server_private_mb", t_from, t_to)
        out["process_working_set_mb_median"] = window_median(rows, "server_ws_mb", t_from, t_to)
        out["process_cpu_pct_of_all_cores_median"] = window_median(rows, "server_cpu_pct", t_from, t_to)
        out["other_processes_cpu_pct_median"] = window_median(rows, "others_cpu_pct", t_from, t_to)
        out["system_used_pct_max"] = window_max(rows, "system_used_pct", t_from, t_to)
        if client:
            out["server_private_mb_median"] = out["process_private_mb_median"]
            out["client_private_mb_median"] = window_median(rows, "client_private_mb", t_from, t_to)
            cs = summarize((cli or {}).get("stats") or [], t_from, t_to)
            out["client_engine"] = cs
        return out
    res["idle"] = phase(ph.get("idle_from_s"), ph.get("idle_to_s"))
    res["client"] = phase(ph.get("client_from_s"), ph.get("client_to_s"), client=True)
    if res["client"] is not None:
        res["client"]["join_s"] = (round(ph["joined_s"] - ph["join_start_s"], 2)
                                   if ph.get("joined_s") is not None and ph.get("join_start_s") is not None else None)
        res["client"]["joined_by"] = ph.get("joined_by")
    if cli:
        res["client_log"] = {k: cli.get(k) for k in ("milestones_s", "world_statistics", "errors", "log")}
    res["phases"] = ph
    res["peak"] = {
        "server_private_mb": window_max(rows, "server_private_mb"),
        "server_working_set_mb": window_max(rows, "server_ws_mb"),
        "client_private_mb": window_max(rows, "client_private_mb"),
        "system_used_pct": window_max(rows, "system_used_pct"),
    }
    idle = res["idle"] or {}
    if (idle.get("other_processes_cpu_pct_median") or 0) >= 15:
        warnings.append(f"other programs used {idle['other_processes_cpu_pct_median']}% of all cores during the idle "
                        "window: frame times are not trustworthy")
    if idle.get("fps_median") and m.get("max_fps") and abs(idle["fps_median"] - m["max_fps"]) / m["max_fps"] < 0.03:
        warnings.append(f"idle FPS sits at the -maxFPS cap ({m['max_fps']}): compare frame_avg_ms only as "
                        "'headroom below the cap', or rerun with -MaxFps 0")
    if m.get("mode") == "Listen":
        warnings.append("listen server (game exe with -server): its frame time includes rendering one small "
                        "window; memory and load figures include render resources. A dedicated server "
                        "(ArmaReforgerServer.exe) is not installed on this PC.")
    if srv and "replication_error" in (srv.get("milestones_s") or {}):
        warnings.append("the server log holds a replication error (JIP_ERROR / inconsistent item table / "
                        "replication did not start): see server.errors")
    res["warnings"] = warnings
    res["files"] = {"manifest": manifest_path, "samples_csv": m.get("samples_csv"),
                    "server_log": m.get("server_log"), "client_log": m.get("client_log")}
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    rr = sub.add_parser("result")
    rr.add_argument("manifest")
    rr.add_argument("--json", required=True)
    p = sub.add_parser("parse")
    p.add_argument("log")
    p.add_argument("--start", help="process start time HH:MM:SS(.fff); times are then seconds since it")
    p.add_argument("--json")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--entities-a")
    c.add_argument("--entities-b")
    c.add_argument("--json")
    a = ap.parse_args(argv)
    if a.cmd == "result":
        r = run_result(a.manifest)
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(r, f, indent=1)
        idle, cl = r.get("idle") or {}, r.get("client") or {}
        print(f"load: world loaded {r['load']['process_start_to_world_loaded_s']} s after start "
              f"(LoadEntities {r['load']['load_entities_ms']} ms); "
              f"entities {(r['server'].get('world_statistics') or {}).get('Total entities')}")
        print(f"idle: fps {idle.get('fps_median')}, frame {idle.get('frame_avg_ms_median')} ms, "
              f"engine mem {idle.get('engine_mem_mb_median')} MB, private {idle.get('process_private_mb_median')} MB, "
              f"cpu {idle.get('process_cpu_pct_of_all_cores_median')}%")
        if cl:
            print(f"client: join {cl.get('join_s')} s, fps {cl.get('fps_median')}, frame {cl.get('frame_avg_ms_median')} ms, "
                  f"server private {cl.get('server_private_mb_median')} MB, streamed static {cl.get('stream_static_median')}")
        for w in r["warnings"]:
            print("warning:", w)
        return 0
    if a.cmd == "parse":
        r = parse(a.log, a.start)
        r["summary_all"] = summarize(r["stats"])
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(r, f, indent=1)
        print(json.dumps({k: r[k] for k in ("game_version", "milestones_s", "load_entities_ms", "world_statistics",
                                            "summary_all")}, indent=1))
    else:
        r = compare(a.a, a.b, a.entities_a, a.entities_b)
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(r, f, indent=1)
        print(json.dumps(r, indent=1))


if __name__ == "__main__":
    sys.exit(main())
