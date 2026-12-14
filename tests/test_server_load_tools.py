"""The server-load tools in enfusion/tools/server_load (log parser, layer counter)."""
import importlib.util
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "..", "enfusion", "tools", "server_load")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LOG = """\
10:00:01.000 ENGINE       : Initializing engine, version 1.9
10:00:02.000 INIT         : Creating game instance(ArmaReforgerScripted), version 1.9.0.42 built X.
10:00:03.000 DEFAULT      : Starting local multiplayer server using command line args.
10:00:04.000  WORLD        : WORLD        : Entities load '$PointSurtest:pointsurtest.ent'
10:00:05.000    WORLD        : World statistics:
10:00:05.000    WORLD        : Leafs 1448
10:00:05.000    WORLD        : Total entities 164670
10:00:05.000    WORLD        : Static entities 163684
10:00:05.100   PROFILING    : CreateEntities took: 900.0 ms
10:00:05.200 PROFILING    : Game::LoadEntities took: 972.3774 ms
10:00:05.300 NETWORK      : Starting RPL server, listening on address 127.0.0.1:2001, fastValidation=true
10:00:06.000   DEFAULT      : FPS: 60.0, frame time (avg: 16.6 ms, min: 3.5 ms, max: 20.0 ms, mean: 16.6 ms, median: 16.5 ms), Mem: 843909 kB, Player: 0, AI: 0, AIChar: 0, Veh: 0 (0), Proj (S: 0, M: 0, G: 0 | 0), Streaming(Dynam: 28, Static: 822, Disabled: 6 | New: 6, Del: 0, Bump: 16)
10:00:07.000   DEFAULT      : FPS: 59.0, frame time (avg: 16.9 ms, min: 3.5 ms, max: 30.0 ms, mean: 16.6 ms, median: 16.5 ms), Mem: 845000 kB, Player: 1, AI: 0, AIChar: 0, Veh: 0 (0), Proj (S: 0, M: 0, G: 0 | 0), Streaming(Dynam: 30, Static: 900, Disabled: 6 | New: 6, Del: 0, Bump: 16)
10:00:08.000 RESOURCES (E): Wrong GUID/name for resource 12
10:00:09.000 RESOURCES (E): Wrong GUID/name for resource 13
"""


def test_parse_log(tmp_path):
    sl = _load("server_log")
    p = tmp_path / "console.log"
    p.write_text(LOG, encoding="utf-8")
    r = sl.parse(str(p), "10:00:00.000")
    assert r["load_entities_ms"] == 972.3774
    assert r["world_statistics"]["Total entities"] == 164670
    assert r["milestones_s"]["load_entities_done"] == 5.2
    assert r["milestones_s"]["local_server_start"] == 3.0
    assert r["rpl_listen_address"] == "127.0.0.1:2001"
    assert len(r["stats"]) == 2 and r["stats"][1]["players"] == 1 and r["stats"][1]["stream_static"] == 900
    assert r["errors"][0]["count"] == 2
    s = sl.summarize(r["stats"], 6.0, 7.0)
    assert s["lines"] == 2 and s["players_max"] == 1 and s["fps_median"] == 59.5


def test_compare_per_entity(tmp_path):
    sl = _load("server_log")
    a = {"idle": {"process_private_mb_median": 1000.0, "frame_avg_ms_median": 10.0}, "load": {"load_entities_ms": 1000.0}}
    b = {"idle": {"process_private_mb_median": 1100.0, "frame_avg_ms_median": 10.5}, "load": {"load_entities_ms": 3000.0}}
    ea = {"entities_with_coords": 100000}
    eb = {"entities_with_coords": 200000}
    paths = []
    for i, d in enumerate((a, b, ea, eb)):
        f = tmp_path / f"{i}.json"
        f.write_text(json.dumps(d))
        paths.append(str(f))
    r = sl.compare(paths[0], paths[1], paths[2], paths[3])
    assert r["entities"]["delta"] == 100000
    assert abs(r["per_entity"]["server_private_bytes_per_entity"] - 1048.576) < 1e-6
    assert abs(r["per_entity"]["server_frame_us_per_entity"] - 0.005) < 1e-9
    assert abs(r["per_entity"]["server_load_us_per_entity"] - 20.0) < 1e-9


LAYER = """\
GenericWorldEntity world {
 coords 0 0 0
}
$grp Tree : "{124518D13290A687}Prefabs/Vegetation/Bush/b_salix_cinerea_0.et" {
 "BB_Obj_scrub_1@t2_0" {
  coords 1 0 1
 }
 "BB_Obj_scrub_2@t2_0" {
  coords 2 0 2
  scale 0.5
 }
}
$grp PolylineShapeEntity {
 "BB_Veg_1@t2_0" {
  coords 5 0 5
  Points {
   ShapePoint "{6B1D41951193A1D5}" {
    Position 0 0 0
   }
  }
  {
   ForestGeneratorEntity : "{C2879E679F39F08B}Prefabs/WEGenerators/Forest/FG_Forest_PinusWeathered_1.et" {
    coords 0 0 0
    m_aLevels {
     ForestGeneratorTopLevel TopLevel {
      m_fDensity 680
     }
    }
    {
     $grp Tree : "{0365B13E5D16CF10}Prefabs/Vegetation/Tree/t_pinus_sylvestris/T_Pinus_sylvestris_02_2f.et" {
      {
       coords 10 0 10
      }
      {
       coords 11 0 11
      }
     }
    }
   }
  }
 }
}
SCR_DestructibleBuildingEntity House1 : "{C212C8AC6001F002}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01.et" {
 coords 3 0 3
}
"""


def test_count_layer(tmp_path):
    cl = _load("count_layer_entities")
    p = tmp_path / "default.layer"
    p.write_text(LAYER, encoding="utf-8")
    by_prefab, by_class, _ = cl.count(str(p))
    assert by_prefab["Prefabs/Vegetation/Bush/b_salix_cinerea_0.et"] == 2
    assert by_prefab["Prefabs/Vegetation/Tree/t_pinus_sylvestris/T_Pinus_sylvestris_02_2f.et"] == 2
    assert by_prefab["Prefabs/WEGenerators/Forest/FG_Forest_PinusWeathered_1.et"] == 1
    assert by_prefab["Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01.et"] == 1
    assert by_class["Tree"] == 4
    assert by_class["PolylineShapeEntity"] == 1
    assert sum(by_prefab.values()) == 8     # world, 2 bushes, polyline, generator, 2 trees, house
