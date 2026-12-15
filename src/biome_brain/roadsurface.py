"""What the roads are made of: asphalt, gravel or dirt, with lines or without.

A road's OSM class says how important it is, not what it is made of: the Old
Coast Road is `unclassified` like many a two-lane blacktop, and is a dirt road.
OSM holds the answer in other tags (surface, tracktype, smoothness, width, lanes,
lane_markings), which a Geofabrik shapefile leaves out. roads.load_roads calls
resolve() last. Where a road's tags come from, best first:

  source     the road source's own columns (Overpass, a file that has them);
  tags_file  sources.roads.tags_file {path, layer}: a local file with osm_id and
             the tag columns (a frozen snapshot);
  lookup     the ways' tags by osm_id, kept in <cache>/osm_road_tags.json:
             Overpass (one request for the map), else the OSM API (API_BATCH ways a
             request, API_REQUESTS at most: it is there for editing, not for bulk);
  overture   Overture Maps' road segments, for the ways the lookup did not reach (a
             city): OSM's surface in a coarse copy with the OSM way ids, one query
             however many roads there are; needs the optional duckdb.

Then, for a road no source knows:

  neighbour  pieces of one name that join: they take the surface their tagged
             neighbours agree on. Unpaved only from a piece of their own class
             group (_class_group) or a higher one: a gravel service lane at the
             end of a street does not make the street gravel;
  class      the rule by road class (roadlayer.OSM_ROAD_TAGS).

The answer travels in the `highway` value itself, as everything that reads roads
(the splines, their painted lines, the paint under them, fences, rails, the
forest's clearings) goes by that one word, also from roads.layer later: where a
road is not what its class says, the value is `class:surface[:width]`
(`unclassified:dirt:5.5`; roadlayer.road_word). Foot trails keep their class.
Tag values are data from outside: only the words and numbers known here are used.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import downloads, net

TAG_KEYS = ("surface", "tracktype", "smoothness", "width", "est_width", "lanes", "lane_markings")
WALK_KEY = "footway"          # sidewalk, crossing: read from files, never asked for
CACHE_FILE = "osm_road_tags.json"
_UA = {"User-Agent": "biome-brain"}            # never the user's identity

OSM_API = "https://api.openstreetmap.org/api/0.6/ways.json"
API_BATCH = 200               # ways per request (a URL of about 2 kB)
API_REQUESTS = 10             # per map at most: 2,000 ways
API_PAUSE_S = 1.0
OVERPASS_TIMEOUT_S = 60
API_TIMEOUT_S = 30
OVERTURE_TIMEOUT_S = 180

PAVED = {"paved", "asphalt", "concrete", "chipseal", "tarmac", "bitumen", "paving_stones",
         "sett", "cobblestone", "unhewn_cobblestone", "bricks", "brick"}
DIRT = {"unpaved", "dirt", "earth", "ground", "mud", "soil", "clay", "sand", "woodchips"}
GRAVEL = {"gravel", "fine_gravel", "compacted", "pebblestone", "shells", "rock", "stone"}
GRASS = {"grass"}
ROUGH = {"very_bad", "horrible", "very_horrible", "impassable"}     # no asphalt is this bad
GRADES = {"grade2": "gravel", "grade3": "dirt", "grade4": "dirt", "grade5": "grass"}

# the classes whose lines are the road's own (Highway 1): a lane_markings or lanes
# tag does not take them away
ALWAYS_LINED = {"motorway", "trunk", "primary"}
JOIN_M = 0.5                  # way ends this near a way of the same name go on as it


def _word(v) -> str:
    return "" if v is None or v != v else str(v).strip().lower()


def surface_group(tags: dict) -> str | None:
    """paved, gravel, dirt or grass by a way's tags; None when they do not say."""
    s = re.split(r"[;|]", _word(tags.get("surface")))[0].strip().split(":")[0]
    for name, words in (("paved", PAVED), ("gravel", GRAVEL), ("dirt", DIRT), ("grass", GRASS)):
        if s in words:
            return name
    g = GRADES.get(_word(tags.get("tracktype")))
    if g:
        return g
    return "dirt" if _word(tags.get("smoothness")) in ROUGH else None


def width_m(tags: dict) -> float | None:
    """The tagged width in metres (`5`, `5.5 m`, `16'`, `16 ft`), 2 to 20; else None."""
    for key in ("width", "est_width"):
        m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(m|metres|meters|ft|feet|')?", _word(tags.get(key)))
        if m:
            w = float(m.group(1).replace(",", ".")) * (0.3048 if m.group(2) in ("ft", "feet", "'") else 1)
            if 2.0 <= w <= 20.0:
                return w
    return None


def lanes_of(tags: dict) -> int | None:
    v = _word(tags.get("lanes"))
    return int(v) if v.isdigit() and 0 < int(v) < 20 else None


# --------------------------------------------------------------------------- #
# Where the tags come from
# --------------------------------------------------------------------------- #
def _id(v) -> str:
    """An OSM way id as digits; "" when v is none."""
    v = _word(v)
    v = v[:-2] if v.endswith(".0") else v
    return v if v.isdigit() and len(v) < 16 else ""


def _tags_in(row) -> dict:
    return {k: _word(row[k]) for k in TAG_KEYS + (WALK_KEY,) if k in row and _word(row[k])}


def _fetch_json(url: str, *, data: bytes | None = None, timeout: float) -> dict:
    with net.urlopen(urllib.request.Request(url, data=data, headers=_UA), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _way_tags(reply: dict) -> dict:
    """{id: the tags used here} of the ways in an Overpass or OSM API reply."""
    out = {}
    for el in reply.get("elements") or []:
        if isinstance(el, dict) and el.get("type") == "way" and _id(el.get("id")):
            out[_id(el["id"])] = _tags_in(el.get("tags") or {})
    return out


def from_overpass(ids: list, bbox) -> dict:
    """The tags of the ways `ids` in bbox (W, S, E, N), by one request: only the
    ways that have any of TAG_KEYS are sent. Raises when no mirror answers."""
    from .osm import OVERPASS_MIRRORS
    w, s, e, n = (f"{v:.6f}" for v in bbox)
    roads = 'way["highway"]["highway"!~"^(footway|path|steps|pedestrian|bridleway)$"]'
    query = (f"[out:json][timeout:{OVERPASS_TIMEOUT_S}][bbox:{s},{w},{n},{e}];("
             + "".join(f'{roads}["{k}"];' for k in TAG_KEYS) + ");out tags;")
    last = None
    for mirror in OVERPASS_MIRRORS:
        try:
            reply = _fetch_json(mirror + "/interpreter", timeout=OVERPASS_TIMEOUT_S,
                                data=urllib.parse.urlencode({"data": query}).encode())
            if "runtime error" in str(reply.get("remark", "")) or "elements" not in reply:
                raise RuntimeError("Overpass gave up on the query")
            found = _way_tags(reply)
            return {i: found.get(i, {}) for i in ids}
        except Exception as e:
            last = e
    raise last


def from_osm_api(ids: list) -> dict:
    """The tags of the ways `ids` (the first API_BATCH x API_REQUESTS of them)
    from the OSM API. What was read before a failure is returned."""
    out: dict = {}
    todo = [ids[i:i + API_BATCH] for i in range(0, len(ids), API_BATCH)]
    for n in range(API_REQUESTS):
        if not todo:
            break
        part = todo.pop(0)
        if n:
            time.sleep(API_PAUSE_S)
        try:
            found = _way_tags(_fetch_json(OSM_API + "?ways=" + ",".join(part), timeout=API_TIMEOUT_S))
        except urllib.error.HTTPError as e:
            if e.code == 404 and len(part) > 1:          # one of them is unknown there
                half = len(part) // 2
                todo += [part[:half], part[half:]]
                continue
            if e.code in (404, 410):
                out[part[0]] = {}
                continue
            if not out:
                raise
            break
        except Exception:
            if not out:
                raise
            break
        out.update({i: found.get(i, {}) for i in part})
    return out


def _overture_rows(bbox) -> list:
    """[(road_surface, sources)] of Overture's road segments in bbox (W, S, E, N)."""
    import threading

    import duckdb

    from .objects import OVERTURE_RELEASE
    w, s, e, n = bbox
    con = duckdb.connect()
    stop = threading.Timer(OVERTURE_TIMEOUT_S, con.interrupt)
    stop.daemon = True
    stop.start()
    try:
        downloads.ask_duckdb(con, ("httpfs",))
        con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
        return con.execute(
            "SELECT road_surface, sources FROM read_parquet(?, hive_partitioning=1) "
            "WHERE subtype = 'road' AND road_surface IS NOT NULL "
            "AND bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ?",
            [f"s3://overturemaps-us-west-2/release/{OVERTURE_RELEASE}/"
             "theme=transportation/type=segment/*", e, w, n, s]).fetchall()
    finally:
        stop.cancel()
        con.close()


def from_overture(ids: list, bbox) -> dict:
    """{id: {"surface": ...}} of the ways `ids` by Overture Maps: the value its
    segments give most of the way. Raises when it cannot be read."""
    want, share = set(ids), {}
    for surfaces, sources in _overture_rows(bbox):
        for src in sources or []:
            m = re.fullmatch(r"w(\d{1,15})(@\d+)?", str(src.get("record_id") or ""))
            if src.get("dataset") != "OpenStreetMap" or not m or m.group(1) not in want:
                continue
            a0, a1 = src.get("between") or (0.0, 1.0)          # the way's part of the segment
            for v in surfaces or []:
                b0, b1 = v.get("between") or (0.0, 1.0)
                part = min(a1, b1) - max(a0, b0)
                if part > 0 and surface_group({"surface": v.get("value")}):
                    d = share.setdefault(m.group(1), {})
                    d[_word(v["value"])] = d.get(_word(v["value"]), 0.0) + part
    return {i: {"surface": max(sorted(d), key=d.get), "by": "overture"} if d else {}
            for i, d in ((i, share.get(i, {})) for i in ids)}


def _read_cache(path: str) -> dict:
    """{id: [time read, tags]}; {} for a file that is missing or broken."""
    try:
        with open(path, encoding="utf-8") as f:
            ways = json.load(f)["ways"]
        return {i: v for i, v in ways.items()
                if isinstance(v, list) and len(v) == 2 and isinstance(v[1], dict)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _write_cache(path: str, ways: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump({"source": "OpenStreetMap (ODbL)", "ways": ways}, f, separators=(",", ":"))
        os.replace(path + ".part", path)
    except OSError:
        pass                                  # the map does not need the cache


def lookup(ids: list, bbox, *, cache_dir: str | None, ttl_days: float = 30,
           online: bool = True) -> tuple[dict, str | None]:
    """({id: tags}, a note or None) of the ways `ids`, the ones that matter most
    first. Ways read less than ttl_days ago come from the cache; the rest are asked
    for (`online`), and when nobody answers the cache serves however old it is."""
    if not cache_dir or not ids:
        return {}, None
    path = os.path.join(cache_dir, CACHE_FILE)
    ways = _read_cache(path)
    now = time.time()
    old = [i for i in ids if i not in ways or (ttl_days and ttl_days > 0
                                               and now - float(ways[i][0] or 0) > ttl_days * 86400)]
    note = None
    if old and online:
        got, why = {}, ""
        for ask in (lambda: from_overpass(old, bbox), lambda: from_osm_api(old)):
            try:
                got = ask()
                break
            except Exception as e:
                why = type(e).__name__
        rest = [i for i in old if i not in got and i not in ways]
        if rest:
            try:
                got = {**got, **from_overture(rest, bbox)}
            except Exception:
                pass                          # no duckdb, or no answer: drawn by class
        if got:
            ways.update({i: [round(now), t] for i, t in got.items()})
            _write_cache(path, ways)
            why = ""
        elif any(i in ways for i in old):
            note = f"OpenStreetMap did not answer ({why}): the surfaces read before are used"
        else:
            note = f"OpenStreetMap did not answer ({why})"
    out = {i: ways[i][1] for i in ids if i in ways}
    missing = len(ids) - len(out)
    if missing:
        note = (f"{note or 'their surface was not looked up'}; {missing} of {len(ids)} roads "
                "are drawn by their class")
    return out, note


def _from_file(cfg: dict, area) -> dict:
    """{id: tags} of sources.roads.tags_file {path, layer}, the map's window."""
    import geopandas as gpd
    from shapely.geometry import box
    cfg = {"path": cfg} if isinstance(cfg, str) else cfg
    path = os.path.expanduser(str(cfg.get("path") or ""))
    if not os.path.exists(path):
        print(f"  road surface: the tags file {path} is missing")
        return {}
    win = gpd.GeoSeries([box(*area.wgs84_bbox())], crs="EPSG:4326")
    g = gpd.read_file(path, bbox=win, **({"layer": cfg["layer"]} if cfg.get("layer") else {}))
    if "osm_id" not in g.columns:
        print(f"  road surface: {path} has no osm_id column")
        return {}
    return {_id(r["osm_id"]): _tags_in(r) for r in g.drop(columns="geometry").to_dict("records")}


# --------------------------------------------------------------------------- #
# What each road becomes
# --------------------------------------------------------------------------- #
def _class_group(hw: str) -> int:
    """0: through roads, 1: local roads and streets, 2: service lanes and tracks."""
    if hw in ("unclassified", "residential", "living_street"):
        return 1
    return 0 if hw.removesuffix("_link") in ("motorway", "trunk", "primary", "secondary",
                                             "tertiary") else 2


def _groups_of_name(roads, names) -> list:
    """[[row, ...]] of the roads of one name that join: an end of one lies within
    JOIN_M of the other."""
    by: dict = {}
    for i, n in enumerate(names):
        if n:
            by.setdefault(n, []).append(i)
    out = []
    geoms = list(roads.geometry)
    for rows in by.values():
        left = set(rows)
        while left:
            part, todo = [], [min(left)]
            left.discard(todo[0])
            while todo:
                i = todo.pop()
                part.append(i)
                for j in [j for j in left if _joined(geoms[i], geoms[j])]:
                    left.discard(j)
                    todo.append(j)
            out.append(sorted(part))
    return out


def _ends(g):
    import shapely
    parts = [p for p in getattr(g, "geoms", [g]) if not p.is_empty]
    return shapely.MultiPoint([q for p in parts for q in (p.coords[0], p.coords[-1])])


def _joined(a, b) -> bool:
    return _goes_on(a, b) or _goes_on(b, a)


def _goes_on(a, b) -> bool:
    """Does an end of `a` lie on `b`?"""
    return a.dwithin(b, JOIN_M) and _ends(a).dwithin(b, JOIN_M)


def _agreed(part: list, said: list, geoms, heard=None) -> dict:
    """{row: the row it takes its surface from} for the rows of one road (`part`:
    rows that join) of which `said` (per row a word, True or False) is None: each run
    of them between rows that know takes what these agree on; where they differ it
    stays unknown. A drive of the same name that ends beside it has no say, nor
    has, for row i, a row j where heard(i, j) is False."""
    blank = {i for i in part if said[i] is None}
    out = {}
    while blank:
        run, todo, sides = [], [min(blank)], set()
        blank.discard(todo[0])
        while todo:
            i = todo.pop()
            run.append(i)
            for j in part:
                if j == i or not _joined(geoms[i], geoms[j]):
                    continue
                if said[j] is not None:
                    if _goes_on(geoms[i], geoms[j]):
                        sides.add(j)
                elif j in blank:
                    blank.discard(j)
                    todo.append(j)
        for i in run:
            say = [j for j in sides if heard is None or heard(i, j)]
            if say and len({said[j] for j in say}) == 1:
                out[i] = max(say, key=lambda j: (geoms[j].length, -j))
    return out


def resolve(roads, area, cfg: dict | None = None, *, cache_dir: str | None = None,
            ttl_days: float = 30, use_osm: bool = True, own_tags: bool = False):
    """`roads` (load_roads: highway, perhaps osm_id, name and tag columns) with
    each road's surface in its `highway` value, and the columns `surface_tag` (the
    OSM words), `surface_from` (source, tags_file, lookup, overture, neighbour or class).
    own_tags: the source holds every tag OSM has (Overpass): nothing is looked up."""
    from .roadlayer import FOOT_TRAILS, UNPAVED_ROAD_M, class_paved, road_word
    n = len(roads)
    if not n:
        return roads
    cfg = cfg or {}
    roads = roads.copy()
    classes = [h if isinstance(h, str) else "" for h in roads["highway"]]
    geoms = list(roads.geometry)
    drive = [bool(h) and h not in FOOT_TRAILS and h != "cycleway" and g is not None and not g.is_empty
             for h, g in zip(classes, geoms)]
    cols = [c for c in TAG_KEYS + (WALK_KEY,) if c in roads.columns]
    recs = roads[cols].to_dict("records") if cols else [{}] * n
    tags = [_tags_in(r) for r in recs]
    origin = ["source" if t else "class" for t in tags]
    ids = [_id(v) for v in roads["osm_id"]] if "osm_id" in roads.columns else [""] * n
    if cfg.get("tags_file"):
        more = _from_file(cfg["tags_file"], area)
        for i in range(n):
            if not tags[i] and ids[i] in more:
                tags[i], origin[i] = more[ids[i]], "tags_file" if more[ids[i]] else "class"
                ids[i] = ""                  # its tags are known, also when it has none
    if not own_tags and cfg.get("surface_lookup", True):
        # the longest first: they are the country roads, and most of what one sees
        ask = sorted((i for i in range(n) if drive[i] and ids[i] and not tags[i]),
                     key=lambda i: (-geoms[i].length, ids[i]))
        found, note = lookup(list(dict.fromkeys(ids[i] for i in ask)), area.wgs84_bbox(),
                             cache_dir=cache_dir, ttl_days=ttl_days, online=use_osm)
        for i in ask:
            if found.get(ids[i]):
                tags[i], origin[i] = found[ids[i]], found[ids[i]].get("by", "lookup")
        if note:
            print(f"  road surface: {note}")
    group = [surface_group(t) if d else None for t, d in zip(tags, drive)]
    origin = [o if g else "class" for o, g in zip(origin, group)]
    # (a lanes tag says how wide a road is, not how wide a farm track is)
    wide = [(width_m(t) or ({1: 4.0, 2: 6.0}.get(lanes_of(t)) if class_paved(h) else None))
            if d else None for t, d, h in zip(tags, drive, classes)]

    vague = [g is not None and _word(t.get("surface")) in ("", "unpaved") for g, t in zip(group, tags)]
    # a road of one lane, or that says so, has no painted lines
    plain = [None if not d else
             True if t.get("lane_markings") == "no" or lanes_of(t) == 1 else
             False if t.get("lane_markings") == "yes" or lanes_of(t) else None
             for d, t in zip(drive, tags)]
    names = [_word(v) if d else "" for v, d in zip(roads["name"], drive)] \
        if "name" in roads.columns else [""] * n
    shown: dict = {}
    level = [_class_group(c) for c in classes]

    def heard(i, j):                 # a lane or track does not make a street unpaved
        return group[j] == "paved" or level[j] <= level[i]

    for part in _groups_of_name(roads, names):
        shown.update(_agreed(part, [g and g == "paved" for g in group], geoms, heard))
        for i in part:
            if i in shown:
                group[i], origin[i], vague[i] = group[shown[i]], "neighbour", True
        for i, j in _agreed([i for i in part if group[i] in (None, "paved")], plain, geoms).items():
            plain[i] = plain[j]
        # one road of one name has one width, and a piece mapped as a track is that road too
        loose = [i for i in part if group[i] not in (None, "paved")]
        main = [i for i in loose if class_paved(classes[i])]
        if main:
            # ... and one look, where the tag only says that it is unpaved
            km: dict = {}
            for i in loose:
                km[group[i]] = km.get(group[i], 0.0) + geoms[i].length * (0.01 if vague[i] else 1)
            look = max(sorted(km), key=km.get)
            for i in loose:
                group[i] = look if vague[i] else group[i]
            w = max((UNPAVED_ROAD_M.get(classes[i], 5.0) for i in main))
            for i in loose:
                if wide[i] is None:
                    wide[i] = wide[shown[i]] if i in shown and wide[shown[i]] else w
    for i in range(n):
        if not drive[i]:
            continue
        hw, g, t = classes[i], group[i], tags[i]
        if g not in (None, "paved"):
            if class_paved(hw) or wide[i]:
                w = min(max(wide[i] or UNPAVED_ROAD_M.get(hw, 5.0), 3.0), 8.0)
                classes[i] = road_word(hw, g, w)
        elif not class_paved(hw):
            if g == "paved":
                classes[i] = road_word(hw, "paved", min(max(wide[i] or 4.0, 3.0), 8.0))
        elif hw in ("residential", "unclassified"):                  # bare by their class
            if t.get("lane_markings") == "yes":
                classes[i] = road_word(hw, "lined")
        elif hw not in ALWAYS_LINED and not hw.endswith("_link") and plain[i]:
            classes[i] = road_word(hw, "paved", width_m(t))          # no painted lines
    roads["highway"] = classes
    roads["surface_tag"] = [t.get("surface") or t.get("tracktype") or "" for t in tags]
    roads["surface_from"] = origin
    if any(WALK_KEY in t for t in tags):
        roads["walk_tag"] = [t.get(WALK_KEY, "") for t in tags]
    return roads
