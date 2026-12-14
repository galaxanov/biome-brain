# Server load: what a multiplayer server pays per placed object

Tools to answer "what does a server pay per tree, bush, rock or house?" on
this PC. Nothing here downloads anything or writes into an addon or the game
folder.

| File | What it does | Starts the game? |
|---|---|---|
| `Measure-ServerLoad.ps1` | starts a server on one world, samples it each second, optionally joins one local client; writes `result.json` | yes (not with `-DryRun`) |
| `server_log.py` | parses a console.log (`parse`), builds the result (`result`), compares two results per entity (`compare`) | no |
| `count_layer_entities.py` | counts a world's placed entities by category, class, prefab; with `--rpl` estimates replicated nodes | no |
| `prefab_rpl.py` | reads the game's .pak files: which prefabs carry an RplComponent, how many replicated children (doors, windows) | no |

## Measure two worlds

```powershell
$t = 'C:\Users\baile\BiomeBrain\wt\serverload\enfusion\tools\server_load'
# 1. dry check (starts nothing)
& "$t\Measure-ServerLoad.ps1" -AddonDir "C:\Users\baile\BiomeBrain\addons\point sur test" -Label pst_a -Client -DryRun
# 2. the run: ~load + 60 s settle + 180 s idle + join + 60 s + 180 s client (about 10 min)
& "$t\Measure-ServerLoad.ps1" -AddonDir "C:\Users\baile\BiomeBrain\addons\point sur test" -Label pst_a -Client
# 3. the yardstick: the game's own Everon (no addon)
& "$t\Measure-ServerLoad.ps1" -World "worlds/Eden/Eden.ent" -Label everon -Client
# 4. second world (same map, other object count), then compare
& "$t\Measure-ServerLoad.ps1" -AddonDir "<addon B>" -Label pst_b -Client
C:\Users\baile\BiomeBrain\venv\Scripts\python.exe -I "$t\count_layer_entities.py" "<addon A>\<world>_Layers" --json a_ents.json
C:\Users\baile\BiomeBrain\venv\Scripts\python.exe -I "$t\count_layer_entities.py" "<addon B>\<world>_Layers" --json b_ents.json
C:\Users\baile\BiomeBrain\venv\Scripts\python.exe -I "$t\server_log.py" compare runs\pst_a\result.json runs\pst_b\result.json --entities-a a_ents.json --entities-b b_ents.json
```

Repeat each run three times; differences of a few bytes or microseconds per
entity are noise on a shared PC.

Exit codes: 0 done, 1 aborted (see `abort_reason`), 2 bad input, 75 another
build holds the Biome Brain lock or the game / Workbench is already running
(the script never stops a process it did not start).

## What a run records (`runs/<label>/result.json`)

- `load`: process start to world loaded, `Game::LoadEntities` ms, peak memory while loading.
- `server.world_statistics`: the engine's own count (Total / Static / Dynamic entities).
- `idle` (no player): server FPS and frame time (engine `-logStats`, once a second),
  engine memory, process private bytes and working set, CPU share, players,
  `Streaming(Static, Dynamic)`, CPU used by other programs (a disturbance check).
- `client` (one local client joined): the same, plus join time, client memory and the
  client's streamed static/dynamic replication nodes.
- `samples.csv`: one row per second for both processes.

## Limits on this PC

- No dedicated server is installed (Steam tool "Arma Reforger Server", app
  1874900, free via SteamCMD anonymous). Without it the server is the game's
  diag exe in listen mode (`-server <world>`), which also renders a 640x360
  window: its frame time and memory include some rendering. Memory and load
  differences between two worlds still compare; absolute numbers are not a
  dedicated server's. `-Mode Dedicated -ServerExe <path>` uses a real one.
- The client connect form `-client 127.0.0.1:2001` and the listen server
  honouring `-bindIP/-bindPort` are not verified yet (first run will show;
  `-ClientConnect`, `-NoBind`, `-ClientArgs` change them).
- One local client is not 64 players. `-VirtualConnections N` (`-rpl-vcons`,
  diag exe only) adds fake connections that load replication.
- The world needs no game mode for the server numbers; a client may join
  without a spawn point and sit in a menu, which still loads the world and its
  replicated nodes.
