<#
.SYNOPSIS
  One command from a Biome Brain bundle to a finished Enfusion world: terrain,
  satellite map, normal maps, ground materials, roads, objects, sky, ocean, lighting, weather and
  the sun set for the map's real location.

.DESCRIPTION
  1. Creates the addon, world and empty terrain if <AddonDir>/addon.gproj does
     not exist yet (New-BiomeBrainAddon.ps1), sized from heightmap.asc.
  2. Copies the bundle into <AddonDir>/source/<bundle name> (an older copy loses
     the import files this bundle no longer has) and the Biome Brain
     Workbench scripts into <AddonDir>/Scripts/WorkbenchGame/BiomeBrain.
  3. Starts Workbench on the addon if its NET API is not up (Start-Workbench.ps1).
  4. Writes the heights onto the terrain tiles (Write-TerrainHeights.ps1; the
     editor refuses terrain writes from scripts), opens the world and runs the Biome Brain import over the NET API: heights,
     roads, objects, environment (sky, ocean, lighting, post-process, fog,
     managers) and location (sun and clock). Then re-seats objects once the road
     generators have flattened the ground, and saves.
  5. Switches the editor to a small Bohemia test world so the terrain files are
     free, writes the satellite tiles (Write-SatelliteMap.ps1), the normal
     maps from the final heights (Write-NormalMaps.ps1) and the ground materials
     from handoff/surface_layers.json (Write-SurfaceLayers.ps1), reopens the
     world, re-seats objects once more (the reload reshapes the ground under
     roads again), saves, and puts the camera on the map.

  Workbench asks "Script Authorization Required" the first time the import
  plugin reads the bundle's files in a Workbench session. While the import
  runs, Approve-BiomeBrainScripts.ps1 answers Yes to All on that box, and only
  when it asks about Biome Brain's own scripts using FileIO. Pass
  -NoAutoApprove to answer it yourself. The satellite tiles are written BC1
  (-SatelliteUncompressed for raw BGRA8, 8x the size).

  -TileSize <metres> imports a big map one tile at a time: heights first, then
  each tile's roads, rivers, forests and objects. A tile with nothing in it
  (open sea) is passed over: no wait, no save. A tile that made roads or
  rivers waits 15 s for their generators to finish reshaping the ground before
  it is saved; other tiles save at once. The world is reopened (which frees the
  import's undo history and generator caches) only once Workbench's memory has
  grown by -ReopenGrowthGB (6) since the last reopen, the PC's memory is
  -ReopenAtUsedPct (80) percent full, or after -ReopenEveryTiles (40) tiles.
  Workbench's memory after each tile is printed. (Until 2026-12-11 the
  defaults were 2 GB and 10 tiles: on the 20 km map Workbench peaked at 10 GB
  of 32 and reopening took a third of the tile time.)
  On the 20 km Point Sur map the old way (wait, save and reopen after every
  tile) took 3.5 h, of which about 30 min was importing.

  Memory guard: before each tile, Workbench's memory and the PC's free memory
  are checked. Past the limit (Workbench over -MaxWorkbenchGB, default 60% of
  the PC's memory, or under -MinFreeGB free, default 3 GB) the world is saved
  and reopened, which frees Workbench's memory. If it is still past the limit
  the build pauses, checking every 30 s for up to -MemoryPauseMinutes (15),
  in case something else on the PC is holding memory. If it never recovers the
  build stops cleanly with everything saved: close other programs and run it
  again with -Resume. (A tile's import is one Workbench call, so the check runs
  between tiles; a smaller -TileSize lowers the peak inside one.)

  -Update rebuilds a world that already holds a Biome Brain import, as often as
  you like: change the profile or the data, make a new bundle, run with
  -Update. It first parks Workbench on an empty test world (saving the open
  world), then takes the old import out of the world's .layer files with the
  world closed (Remove-BiomeBrainImport.ps1, which backs the layers up), and
  builds as if the world were new. Your own entities, layers and environment
  edits stay; edits made TO imported entities (a moved road point, a reshaped
  forest) and hand-sculpted terrain or hand-painted ground do not, since the
  heights and ground materials are rewritten from the bundle.

  Without -Update, a world that already holds an import is refused. Simply
  importing again crashed Workbench ("Assertion failed: GPU error!", then
  device removed) at the first tile's save four times out of four (Point Sur,
  2026-12-08): opening the world set the old road generators reshaping the
  ground on the GPU while the save ran. -Update never opens the world with the
  old roads in it. -Resume is still allowed: it finishes a build of the same
  bundle (also one that -Update started).

  -Resume carries on a build that stopped (a Workbench crash, a closed window,
  a reboot). Each step is recorded in <AddonDir>/<World>.build_progress.json
  once it is saved in the world: the terrain heights, the heights and
  environment import, each tile, and the textures. A resumed run skips those
  and redoes the step that was cut off (a tile's import first deletes what that
  tile already had, so a half-done tile is never doubled). The file also holds
  a signature of the bundle and the options; if either changed, -Resume stops
  and says so rather than mix two builds. Without -Resume a build starts over:
  into a world with no import yet, or with -Update into one that has one.

  If Workbench is already running on a different project, close it first: only
  the first Workbench binds the NET API port. The build reads which project a
  running Workbench has open and stops before it has changed anything when it
  is another one (it would otherwise save and close the world open there).

  A tile's import may take -TileTimeoutMinutes (20; the slowest of the 20 km
  Point Sur map took 3.5). Past that Workbench is taken to hang: the build
  stops, and a new run with -Resume redoes that tile once Workbench is closed.

  One build at a time on this PC: while this script runs, `biome-brain run`,
  the other writing commands and a second copy of this script are refused, and
  this script is refused while one of them runs. A refused start prints what
  is running and exits with code 75; nothing was changed. `biome-brain status`
  says what is running. The build shows in the GUI (`biome-brain gui`) with its
  log, which is also kept in ~/BiomeBrain/state/logs (RunLock.ps1).

.EXAMPLE
  ./Build-EnfusionMap.ps1 -Bundle ./out/point-sur-20k -AddonDir "C:/Users/me/BiomeBrain/addons/point sur" -World pointsur -TileSize 1024 -Update
  Rebuilds an imported world from a new bundle, keeping your own entities.

.EXAMPLE
  ./Build-EnfusionMap.ps1 -Bundle C:/Users/me/Downloads/map-coastal-full `
      -AddonDir "C:/Users/me/Documents/My Games/ArmaReforgerWorkbench/addons/point sur" -World pointsur
#>
param(
    [Parameter(Mandatory)] [string] $Bundle,
    [Parameter(Mandatory)] [string] $AddonDir,
    [string] $Title,
    [string] $World = 'world',
    [switch] $NoRoads,
    [switch] $NoObjects,
    [switch] $NoVegetation,
    [switch] $NoAutoApprove,
    # leave out the shore map: no breakers at the beach, the rest is the same
    [switch] $NoShoreMap,
    # Store the satellite tiles the game loads uncompressed (BGRA8, 8x the
    # size) instead of BC1. BC1 is what a packed addon should ship.
    [switch] $SatelliteUncompressed,
    [int] $TileSize = 0,
    [switch] $Resume,
    [switch] $Update,
    # a tiled build reopens the world (dropping undo history and generator
    # caches) once Workbench has grown this much since the last reopen, or
    # after this many tiles, whichever comes first
    [double] $ReopenGrowthGB = 6,
    [int] $ReopenEveryTiles = 40,
    [double] $ReopenAtUsedPct = 80,
    # memory guard between tiles: Workbench may use at most this much (0 =
    # 60% of the PC's memory) and the PC must keep this much free
    [double] $MaxWorkbenchGB = 0,
    [double] $MinFreeGB = 3,
    [int] $MemoryPauseMinutes = 15,
    # a tile import that takes longer than this has hung
    [int] $TileTimeoutMinutes = 20
)
$ErrorActionPreference = 'Stop'
$tools = $PSScriptRoot
$repo = Split-Path (Split-Path $tools)
$wb = Join-Path $tools 'Invoke-Workbench.ps1'
$scratchWorld = '{B82E6DD9E16C665E}worlds/Tests/TestFramework/empty.ent'   # ships with the game
. (Join-Path $tools 'BuildProgress.ps1')
. (Join-Path $tools 'RunLock.ps1')
. (Join-Path $tools 'OceanAngle.ps1')
. (Join-Path $tools 'OwnModels.ps1')

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Call($fn, $params = @{}, [int] $TimeoutMs = 600000) {
    $r = & $wb $fn $params -TimeoutMs $TimeoutMs
    if ($r.ErrorCode -ne 'Ok') { throw "$fn failed: $($r.ErrorCode) $($r.Response)" }
    $res = ($r.Response | ConvertFrom-Json).Result
    if ($res -match '^(ERROR|no World Editor)') { throw "$fn : $res" }
    $res
}
# Seat the objects until nothing moves: the road and river generators reshape the
# ground for a while after they are made, and again after every reload, and an
# object seated before they are done hangs in the air or stands in the ground.
# Two quiet rounds in a row, $WaitS apart, are the end of it.
# Objects that still move by more than $RestM after $Rounds rounds fail the build (at its
# very end: everything is saved by then, and each object keeps its last better height).
$script:restless = ''
function Settle-Objects([int] $WaitS = 10, [int] $Rounds = 8, [double] $RestM = 0.25) {
    $quiet = 0; $script:restless = ''
    for ($k = 1; $k -le $Rounds; $k++) {
        $res = Call BB_Settle -TimeoutMs 3600000
        $moved = 0
        foreach ($m in [regex]::Matches("$res", 'settled (\d+) of|, (\d+) of \d+ pieces moved back')) {
            $moved += [int]($m.Groups[1].Value + $m.Groups[2].Value)
        }
        ("$res" -split "`n") | Where-Object { $_ -match '^(OK: )?objects:' } | Write-Host
        if ($moved -eq 0) { $quiet++ } else { $quiet = 0 }
        if ($quiet -ge 2) { return }
        Start-Sleep -Seconds $WaitS
    }
    $worst = 0.0
    foreach ($m in [regex]::Matches("$res", 'largest correction (-?[\d.]+)')) { $worst = [math]::Max($worst, [math]::Abs([double]$m.Groups[1].Value)) }
    $said = "the objects did not come to rest in $Rounds rounds of seating: $moved still moved, by up to $worst m"
    if ($worst -gt $RestM) { $script:restless = $said; Write-Host "!! $said" -ForegroundColor Red }
    else { Write-Host "WARNING: $said" }
}
# the assert watcher (started before the heights step) stops with the build,
# also when it fails: a script's trap covers the whole script
$script:asserts = $null
function Stop-AssertWatch {
    if ($script:asserts) {
        Stop-Job $script:asserts
        Receive-Job $script:asserts -ErrorAction SilentlyContinue | Where-Object { $_ -is [string] } | Write-Host
        Remove-Job $script:asserts -Force
        $script:asserts = $null
    }
}
trap { Stop-AssertWatch; break }
function NetApiUp { try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', 5775); $c.Close(); $true } catch { $false } }

$Bundle = (Resolve-Path $Bundle).Path
$asc = Join-Path $Bundle 'heightmap.asc'
if (-not (Test-Path $asc)) { throw "no heightmap.asc in $Bundle" }
# Buildings, fences, walls, poles, sites and guard rails carry their model
# names in the CSVs; the plugin reads prefab_mapping.json only for bushes,
# rocks and trees. objects/prefab_mapping.used holds the SHA-256 of the
# mapping the CSVs were made with: a mapping edited since is not in them.
$mapFile = Join-Path $Bundle 'objects/prefab_mapping.json'
$mapUsed = Join-Path $Bundle 'objects/prefab_mapping.used'
if (-not $NoObjects -and (Test-Path $mapFile) -and (Test-Path $mapUsed) -and
    (Get-FileHash $mapFile -Algorithm SHA256).Hash -ne (Get-Content $mapUsed -TotalCount 1).Trim()) {
    Write-Host ("WARNING: objects/prefab_mapping.json was edited after the object CSVs were made. " +
        "Edits to buildings, fences, walls, power poles, sites or guard rails are not in this build: " +
        "stop it, run 'biome-brain objects $Bundle', then build again. (Bush, rock and tree entries " +
        "need nothing: the plugin reads them at import.)")
}
$hdr = @{}; Get-Content $asc -TotalCount 6 | % { $k, $v = $_ -split '\s+', 2; $hdr[$k.ToLower()] = [double]$v }
$cells = [int]$hdr['ncols']
if (-not $Title) { $Title = Split-Path $AddonDir -Leaf }
if ($Update -and $Resume) { throw '-Update and -Resume do not go together: -Resume finishes a build (an -Update one too) that stopped.' }

# One build at a time on this PC (RunLock.ps1). Everything from here to the
# end of the file runs inside this try, so the lock is given back however the
# build ends. The body keeps its indentation: the tests pull functions out of
# it by their first column.
$bbRun = $null; $bbRc = -1                 # -1: cut short (Ctrl+C), recorded as stopped
try {
$bbLabel = "Workbench: $World"
if ($Resume) { $bbLabel += ' (resume)' } elseif ($Update) { $bbLabel += ' (update)' }
$bbRun = Enter-BBRunLock -Kind 'workbench_build' -Label $bbLabel -ScriptPath $PSCommandPath -Arguments $PSBoundParameters -Fields @{
    out_dir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($AddonDir)
    bundle = (Split-Path $Bundle -Leaf); addon = (Split-Path $AddonDir -Leaf); world = $World }
if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }

# 1. addon, world, terrain
if (-not (Test-Path (Join-Path $AddonDir 'addon.gproj'))) {
    Step "creating addon '$Title' ($cells x $cells cells of $($hdr['cellsize']) m)"
    & (Join-Path $tools 'New-BiomeBrainAddon.ps1') -AddonDir $AddonDir -Title $Title -World $World -Cells $cells -CellSize $hdr['cellsize']
}
$AddonDir = (Resolve-Path $AddonDir).Path

# A world that already holds an import is not simply imported into again (see
# the description): -Update takes the old import out first, -Resume carries on
# its own build.
$imported = $null
if (-not $Resume) {
    $imported = Get-ChildItem (Join-Path $AddonDir "${World}_Layers") -Filter *.layer -ErrorAction SilentlyContinue |
        Where-Object { Select-String -Path $_.FullName -Pattern 'BB_(Road|River|Veg|Obj)_' -List -Quiet }
    if ($imported -and -not $Update) {
        throw ("$World in '$AddonDir' already holds a Biome Brain import. Run again with -Update to replace it " +
            "(your own entities stay), or -Resume to finish a build of this same bundle that stopped.")
    }
}

# A Workbench open on another project is somebody's work: the NET API calls
# below would save and close its world and reload its scripts, and only then
# fail. Returns the project file of the first such Workbench, from the command
# lines (-gproj "<file>"); one whose command line names no project is let
# through, as before.
function Find-OtherProject([string[]] $CommandLines, [string] $Gproj) {
    $want = [IO.Path]::GetFullPath($Gproj)
    foreach ($c in $CommandLines) {
        if ("$c" -notmatch '(?i)-gproj\s+(?:"([^"]+)"|(\S+))') { continue }
        $has = if ($Matches[1]) { $Matches[1] } else { $Matches[2] }
        try { $has = [IO.Path]::GetFullPath($has) } catch { continue }
        if ($has -ne $want) { return $has }        # -ne ignores case, as Windows does
    }
}
$open = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'ArmaReforgerWorkbench%'" -ErrorAction SilentlyContinue | % { $_.CommandLine })
$other = Find-OtherProject $open (Join-Path $AddonDir 'addon.gproj')
if ($other) { throw "Workbench is open on another project ($other). Nothing was changed. Close that Workbench, then run this again." }

# progress: the steps already saved in the world (see -Resume)
$progressPath = Join-Path $AddonDir "$World.build_progress.json"
$signature = Get-BundleSignature $Bundle @{ World = $World; TileSize = $TileSize; Cells = $cells
    NoRoads = [bool]$NoRoads; NoObjects = [bool]$NoObjects; NoVegetation = [bool]$NoVegetation }
$script:done = @()
if ($Resume) {
    $script:done = @(Read-BuildProgress $progressPath $signature)
    if ($script:done.Count) { Write-Host "resuming: already saved: $($script:done -join ', ')" }
    else { Write-Host 'resuming: no saved progress for this bundle, starting from the beginning' }
} elseif (Test-Path $progressPath) {
    Remove-Item $progressPath -Force
}
function IsDone($step) { $script:done -contains $step }
function MarkDone($step) { Add-BuildProgress $progressPath $signature $step; $script:done += $step }

# Copying a bundle over an older copy of it leaves the files the new one no
# longer has, and the import would place them again. Takes those away: only the
# files the import reads, by name (the plugin's lists in BB_Features.c
# ImportObjects and BB_ImportBundlePlugin.c), nothing else that lies there.
function Remove-GoneImports([string] $Bundle, [string] $Copy) {
    $objects = 'buildings', 'fences', 'roadside_fences', 'walls', 'trees', 'scrub', 'rocks', 'canyon', 'outcrops',
        'powerlines', 'powertowers', 'guardrails', 'sites', 'handplaced', 'bridges'
    $names = @($objects | % { "objects/$_.csv" }) + 'objects/prefab_mapping.json', 'roads.layer', 'road_markings.layer',
        'rivers.layer', 'satellite_map.png', 'handoff/vegetation_outlines.txt', 'handoff/biome_forests.geojson'
    foreach ($n in $names) {
        $old = Join-Path $Copy $n
        if ((Test-Path -LiteralPath $old -PathType Leaf) -and -not (Test-Path -LiteralPath (Join-Path $Bundle $n))) {
            Remove-Item -LiteralPath $old -Force
            "not in this bundle any more, taken out of the addon's copy: $n"
        }
    }
}

# 2. bundle and scripts into the addon
Step 'copying bundle and scripts'
$src = Join-Path $AddonDir ("source/" + (Split-Path $Bundle -Leaf))
if ($src -ne $Bundle) {
    New-Item -ItemType Directory -Force $src | Out-Null
    Remove-GoneImports $Bundle $src | Write-Host
    Copy-Item (Join-Path $Bundle '*') $src -Recurse -Force
}
$scriptDst = Join-Path $AddonDir 'Scripts/WorkbenchGame/BiomeBrain'
New-Item -ItemType Directory -Force $scriptDst | Out-Null
$before = Get-ChildItem $scriptDst -Filter *.c -ErrorAction SilentlyContinue | % { (Get-FileHash $_.FullName).Hash }
Copy-Item (Join-Path $repo 'enfusion/scripts/WorkbenchGame/BiomeBrain/*.c') $scriptDst -Force
$after = Get-ChildItem $scriptDst -Filter *.c | % { (Get-FileHash $_.FullName).Hash }
$scriptsChanged = [bool](Compare-Object @($before) @($after))
# Biome Brain's own resources (tinted ground, clear river water), with their
# .meta so their GUIDs hold
$ownRes = Join-Path $repo 'enfusion/addon'
Copy-Item (Join-Path $ownRes '*') $AddonDir -Recurse -Force

# The swell runs where this map's coast needs it: the bundle's manifest.json has
# the angle (biome_brain/ocean.py), the simulation file holds it. A bundle from
# before that, or without a sea, keeps the file as shipped.
function Set-OceanWindAngle([string] $Emat, [string] $Manifest) {
    if (-not (Test-Path $Emat)) { return }
    $r = Resolve-BBOceanAngle $Manifest          # OceanAngle.ps1: from swell_from_deg, not the stored angle
    if ($r.Angle) {
        $old = [IO.File]::ReadAllText($Emat)
        $new = [regex]::Replace($old, '(?m)^([ \t]*OceanWindAngle[ \t]+)[^\s]+', ('${1}' + $r.Angle))
        if ($new -ne $old) { [IO.File]::WriteAllText($Emat, $new) }
    }
    if ($r.Note) { $r.Note }
}
Set-OceanWindAngle (Join-Path $AddonDir 'Terrains/BiomeBrain/BB_OceanSimSwell_01.emat') (Join-Path $src 'manifest.json') | Write-Host

# 3. Workbench
# A Workbench that crashed (say on "GPU error!") leaves Bohemia's Crash Reporter
# window open, and that window keeps the dead Workbench's NET API port: the
# port looks open, nothing answers on it, and a Workbench started now gets no
# NET API at all. Closing the window (nothing is sent) frees the port.
function Clear-StaleNetApi {
    $l = Get-NetTCPConnection -LocalPort 5775 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $l) { return }
    if (Get-Process -Id $l.OwningProcess -ErrorAction SilentlyContinue) { return }      # a live program owns it
    $reporters = @(Get-Process CrashReporter -ErrorAction SilentlyContinue)
    if (-not $reporters.Count) {
        throw "The NET API port (127.0.0.1:5775) is held by a program that has ended (pid $($l.OwningProcess)), so Workbench cannot use it. Sign out of Windows and in again, then run this again."
    }
    Write-Host 'Workbench crashed earlier: closing its Crash Reporter window (nothing is sent), which still holds the NET API port'
    foreach ($r in $reporters) { try { [void]$r.CloseMainWindow(); [void]$r.WaitForExit(15000) } catch { } }
    foreach ($n in 1..20) {
        if (-not (Get-NetTCPConnection -LocalPort 5775 -State Listen -ErrorAction SilentlyContinue)) { return }
        Start-Sleep -Seconds 1
    }
    throw 'The Crash Reporter window of a crashed Workbench still holds the NET API port (127.0.0.1:5775). Close that window, then run this again.'
}
Clear-StaleNetApi
if (-not (NetApiUp)) {
    Step 'starting Workbench'
    & (Join-Path $tools 'Start-Workbench.ps1') -Gproj (Join-Path $AddonDir 'addon.gproj') -Wait
} elseif ($scriptsChanged) {
    Step 'reloading Biome Brain scripts'
    # A reload makes Workbench stop on a "Resources are leaking!" box (Bohemia's
    # own tools leak on reload). A watcher answers Ignore so the build never waits.
    # With unsaved edits open, a reload stops on "Reload world – save changes?",
    # so save the world and park the editor on the empty test world first.
    try { & $wb BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null } catch { }
    $watch = Start-Job -FilePath (Join-Path $tools 'Close-LeakAssert.ps1') -ArgumentList 180
    try { & $wb ReloadScripts | Out-Null }
    finally { Stop-Job $watch; Receive-Job $watch -ErrorAction SilentlyContinue | Out-Null; Remove-Job $watch -Force }
}
# any answer but "Undefined API func" means the Biome Brain scripts are loaded
# (with no world open yet it answers "open a world", which is fine here)
if ((& $wb BB_Status).ErrorCode -ne 'Ok') {
    throw "Workbench is running but has no Biome Brain API. Either it is open on another project (close it and run this again), or the scripts failed to compile (look for 'BiomeBrain' errors in Workbench's console.log)."
}
# a Workbench already running has not seen those resource files yet
Get-ChildItem $ownRes -Recurse -File | Where-Object { $_.Extension -ne '.meta' } | ForEach-Object {
    $abs = Join-Path $AddonDir $_.FullName.Substring($ownRes.Length + 1)
    try { & $wb BB_RegisterResource @{ AbsPath = $abs } | Out-Null } catch { }
}
$ownModels = Join-Path $repo 'enfusion/models'
if (Test-Path -LiteralPath $ownModels) {
    Step "making Biome Brain's own models"
    Import-BBOwnModels $ownModels $AddonDir { param($fn, $p) Call $fn $p } | Write-Host
}

# -Update: with the world closed (Workbench on the empty test world, the open
# world saved first), take the old import out of its layer files, so the old
# road generators never wake up. From here on it is a build into a new world.
if ($imported) {
    Step 'taking the old import out of the world (-Update)'
    Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Write-Host
    & (Join-Path $tools 'Remove-BiomeBrainImport.ps1') -AddonDir $AddonDir -World $World | Out-Host
}

# The diag build stops on a modal "Enfusion engine / Assertion failed" box
# (Abort / Retry / Ignore) for engine asserts such as "GPU error!", and the box
# can open with its buttons off screen. For the rest of the build a watcher
# presses Ignore on any such box and the build log says which. It never
# touches "Script Authorization Required" (a different window).
$script:asserts = Start-Job -FilePath (Join-Path $tools 'Close-LeakAssert.ps1') -ArgumentList 86400, 0.5, @('Assertion failed', 'Resources are leaking')

# 4a. heights: Workbench refuses terrain writes from scripts, so they go onto the
# tile files directly while the world is closed (a small Bohemia test world is
# opened meanwhile). The import below then verifies them against heightmap.asc.
if (IsDone 'heights') { Step 'terrain heights already written (resume)' }
else {
    Step 'writing terrain heights'
    Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null
    & (Join-Path $tools 'Write-TerrainHeights.ps1') -Asc (Join-Path $src 'heightmap.asc') -TerrainDir (Join-Path $AddonDir 'Terrain')
    MarkDone 'heights'
}

# 4. import
$worldRes = "$World.ent"
Step "opening $worldRes"
Call BB_OpenWorld @{ WorldPath = $worldRes } | Write-Host
Step 'importing heights, roads, vegetation, objects, environment and location'
$outlines = Join-Path $src 'handoff/vegetation_outlines.txt'
if (-not $NoVegetation -and -not (Test-Path $outlines) -and (Test-Path (Join-Path $src 'handoff/biome_forests.geojson'))) {
    Write-Host "no handoff/vegetation_outlines.txt: run 'biome-brain enfusion <bundle> --write' to add forests and scrub (skipped)"
}
# A forested map places a few hundred thousand trees (Big Sur village: 205,000
# plus 40,000 bushes, about 15 minutes), so the import gets an hour, not ten minutes.
# The import's first file read stops on "Script Authorization Required" (once
# per Workbench session). A watcher answers it for Biome Brain's own scripts.
$approve = $null
if (-not $NoAutoApprove) { $approve = Start-Job -FilePath (Join-Path $tools 'Approve-BiomeBrainScripts.ps1') -ArgumentList 86400 }
# Memory: Workbench's private memory and the PC's free physical memory, in GB.
function Get-MemoryState {
    $os = Get-CimInstance Win32_OperatingSystem
    @{ Workbench = WorkbenchGB
       Free = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
       Total = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1) }
}
function Test-MemorySafe($m, [double] $MaxWb, [double] $MinFree) {
    ($m.Workbench -le $MaxWb) -and ($m.Free -ge $MinFree)
}

# What a tile import changed, from its report lines: things made or placed,
# things removed (a resumed tile), and how many of them reshape the ground.
function Get-TileChanges([string[]] $Lines) {
    $c = @{ Total = 0; Shapers = 0 }
    foreach ($l in $Lines) {
        foreach ($m in [regex]::Matches($l, '(?:(\d+) splines created|(\d+) areas with forest generators|-> (\d+) placed|removed (\d+))')) {
            $n = 0
            foreach ($g in 1..4) { if ($m.Groups[$g].Success) { $n = [int]$m.Groups[$g].Value } }
            $c.Total += $n
            if ($l -match '^(roads|rivers):') { $c.Shapers += $n }
        }
    }
    $c
}
function WorkbenchGB {
    $p = Get-Process ArmaReforgerWorkbench* -ErrorAction SilentlyContinue | Sort-Object PrivateMemorySize64 -Descending | Select-Object -First 1
    if ($p) { [math]::Round($p.PrivateMemorySize64 / 1GB, 1) } else { 0 }
}
try {
    if ($TileSize -le 0) {
        if (IsDone 'import') { Write-Host 'import already saved (resume)' }
        else {
            Call BB_Import @{ BundleDir = $src; Heights = $true; Roads = -not $NoRoads; Objects = -not $NoObjects; Vegetation = -not $NoVegetation } -TimeoutMs 3600000 | Write-Host
            Start-Sleep -Seconds 15          # let the road generators finish (see the tiles)
            Call BB_Settle | Out-Null
            Call BB_Save | Out-Null
            MarkDone 'import'
        }
    } else {
        # heights, environment and location once; then the features tile by tile
        if (IsDone 'base') { Write-Host 'heights, environment and location already saved (resume)' }
        else {
            Call BB_Import @{ BundleDir = $src; Heights = $true; Roads = $false; Objects = $false; Vegetation = $false } -TimeoutMs 3600000 | Write-Host
            Call BB_Save | Out-Null
            MarkDone 'base'
        }
        $mem0 = Get-MemoryState
        $maxWb = if ($MaxWorkbenchGB -gt 0) { $MaxWorkbenchGB } else { [math]::Round(0.6 * $mem0.Total, 1) }
        Write-Host ("memory guard: Workbench at most {0} GB, at least {1} GB free (PC has {2} GB)" -f $maxWb, $MinFreeGB, $mem0.Total)
        # Before a tile: past the limit, save and reopen the world (that frees
        # Workbench's memory); still past it, pause; never recovering, stop with
        # everything saved so -Resume can finish.
        function Wait-MemorySafe {
            $m = Get-MemoryState
            if (Test-MemorySafe $m $maxWb $MinFreeGB) { return }
            Step ("pausing: memory high (Workbench {0} GB, {1} GB free); saving and reopening the world to free it" -f $m.Workbench, $m.Free)
            Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null      # saves the world first
            Call BB_OpenWorld @{ WorldPath = $worldRes } | Out-Null
            $script:memBase = WorkbenchGB; $script:sinceReopen = 0
            $until = (Get-Date).AddMinutes($MemoryPauseMinutes); $said = Get-Date
            while ($true) {
                $m = Get-MemoryState
                if (Test-MemorySafe $m $maxWb $MinFreeGB) {
                    Write-Host ("paused: memory back to safe (Workbench {0} GB, {1} GB free); carrying on" -f $m.Workbench, $m.Free)
                    return
                }
                if ((Get-Date) -ge $until) {
                    throw ("Stopped to protect the PC: Workbench uses {0} GB and only {1} GB is free after {2} min. Everything so far is saved. Close other programs and run again with -Resume (or a smaller -TileSize)." -f $m.Workbench, $m.Free, $MemoryPauseMinutes)
                }
                if (((Get-Date) - $said).TotalSeconds -ge 120) {
                    Write-Host ("paused: still waiting for memory (Workbench {0} GB, {1} GB free)" -f $m.Workbench, $m.Free); $said = Get-Date
                }
                Start-Sleep -Seconds 30
            }
        }
        $mapSize = [double]$cells * $hdr['cellsize']
        $n = [int][math]::Ceiling($mapSize / $TileSize)
        Write-Host "tiles: $n x $n of $TileSize m"
        $script:memBase = WorkbenchGB; $script:sinceReopen = 0
        for ($j = 0; $j -lt $n; $j++) {
            for ($i = 0; $i -lt $n; $i++) {
                $tag = "t${i}_${j}"
                $x0 = $i * $TileSize; $z0 = $j * $TileSize
                $x1 = [math]::Min($mapSize, $x0 + $TileSize); $z1 = [math]::Min($mapSize, $z0 + $TileSize)
                if (IsDone $tag) { Write-Host "tile $tag already saved (resume)"; continue }
                Wait-MemorySafe
                Step "tile $tag ($x0..$x1 m east, $z0..$z1 m north)"
                $t = Get-Date
                $report = @((Call BB_Import @{ BundleDir = $src; Heights = $false; Roads = -not $NoRoads; Objects = -not $NoObjects; Vegetation = -not $NoVegetation; Tile = $tag; TileRect = "$x0 $z0 $x1 $z1" } -TimeoutMs ($TileTimeoutMinutes * 60000)) -split "`n")
                $report | Where-Object { $_ -match '^(OK: )?(tile|roads:|road lines:|rivers:|vegetation:|objects:)' -and $_ -notmatch 'clipped to the map edge' } | Write-Host
                $made = Get-TileChanges $report
                if ($made.Total -eq 0) {
                    # open sea or an empty corner: nothing was made or removed,
                    # so there is nothing to wait for, settle or save
                    MarkDone $tag
                    Write-Host ("empty: nothing to place here, no save needed (tile {0:n0} s)" -f ((Get-Date) - $t).TotalSeconds)
                    continue
                }
                $after = WorkbenchGB
                # Road (and river) generators reshape the ground on the GPU for a
                # while after they are made. Saving the terrain meanwhile ends in
                # "GPU error!" (Big Sur village, tile 2: 49 roads, saved 8 s after
                # import). So after those, let the editor run before the save.
                if ($made.Shapers -gt 0) { Start-Sleep -Seconds 15 }
                Call BB_Settle | Out-Null
                $sw = [Diagnostics.Stopwatch]::StartNew()
                Call BB_Save | Out-Null
                $saveS = $sw.Elapsed.TotalSeconds
                MarkDone $tag
                # reopening drops the import's undo history and generator caches;
                # only worth its 10-30 s once memory has grown or a while has passed
                $script:sinceReopen++
                $pc = Get-MemoryState
                $pcFull = $pc.Total -gt 0 -and (100 * (1 - $pc.Free / $pc.Total)) -ge $ReopenAtUsedPct
                if (($after - $script:memBase) -ge $ReopenGrowthGB -or $script:sinceReopen -ge $ReopenEveryTiles -or $pcFull) {
                    $sw.Restart()
                    Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null
                    Call BB_OpenWorld @{ WorldPath = $worldRes } | Out-Null
                    $script:memBase = WorkbenchGB; $script:sinceReopen = 0
                    Write-Host ("memory: {0} GB after the import, {1} GB after save and reopen; save {2:n1} s, reopen {3:n1} s (tile {4:n0} s)" -f $after, $script:memBase, $saveS, $sw.Elapsed.TotalSeconds, ((Get-Date) - $t).TotalSeconds)
                } else {
                    Write-Host ("memory: {0} GB after the import, kept open; save {1:n1} s (tile {2:n0} s)" -f $after, $saveS, ((Get-Date) - $t).TotalSeconds)
                }
            }
        }
    }
} finally {
    if ($approve) { Stop-Job $approve; Receive-Job $approve -ErrorAction SilentlyContinue | Where-Object { $_ -is [string] } | Write-Host; Remove-Job $approve -Force }
}
Step 're-seating objects on the final ground'
Settle-Objects
Call BB_Save | Write-Host

# 5. textures (world closed)
if (IsDone 'textures') { Step 'satellite, normal maps and ground materials already written (resume)' }
else {
    Step 'writing satellite, normal maps and ground materials'
    Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null
    $terrDir = Join-Path $AddonDir 'Terrain'
    $sat = Join-Path $src 'satellite_map.png'
    if (Test-Path $sat) { & (Join-Path $tools 'Write-SatelliteMap.ps1') -Png $sat -TerrainDir $terrDir -Compress:(-not $SatelliteUncompressed) }
    else { Write-Host 'no satellite_map.png in the bundle (skipped)' }
    & (Join-Path $tools 'Write-NormalMaps.ps1') -TerrainDir $terrDir
    $handoff = Join-Path $src 'handoff'
    if (Test-Path (Join-Path $handoff 'surface_layers.json')) { & (Join-Path $tools 'Write-SurfaceLayers.ps1') -TerrainDir $terrDir -Handoff $handoff }
    else { Write-Host 'no handoff/surface_layers.json in the bundle (surface materials skipped)' }
    MarkDone 'textures'
    Call BB_OpenWorld @{ WorldPath = $worldRes; SaveFirst = $false } | Write-Host
}
# The road generators reshape the ground again when the world is reloaded, so a
# few objects near roads end up metres under it (Point Sur: 95 bushes, worst
# 9.6 m down). Once reloaded the ground holds still, so settle again and save.
Step 're-seating objects after the reload'
Settle-Objects
Call BB_Save | Write-Host
$floating = ''
if (-not $NoObjects) {
    # does anything hang in the air? Per kind, and the worst places with their
    # coordinates in <World>.floating.txt beside the world
    Step 're-seating check: nothing floats'
    $floating = "$(Call BB_GroundCheck -TimeoutMs 3600000)"
    Write-Host $floating
}

# The shore map (distance to the shore) that the breakers run along. Workbench
# makes it from the saved world, beside the .ent. A build without it is still a
# whole map, so a failure here is a warning.
function Test-ShoreMap([string] $Dir, [string] $Name, [datetime] $Since) {
    $smd = Get-Item -LiteralPath (Join-Path $Dir "$Name.smd") -ErrorAction SilentlyContinue
    [bool]($smd -and $smd.LastWriteTime -ge $Since)
}
$manifestFile = Join-Path $src 'manifest.json'
$hasSea = $true
if (Test-Path $manifestFile) {
    $elevation = (Get-Content $manifestFile -Raw | ConvertFrom-Json).elevation
    if ($elevation -and $null -ne $elevation.ocean_cells) { $hasSea = $elevation.ocean_cells -gt 0 }
}
if ($hasSea -and -not $NoShoreMap) {
    Step 'building the shore map (breakers at the beach)'
    $t0 = (Get-Date).AddSeconds(-2)
    try {
        Call BB_BuildShoreMap -TimeoutMs 900000 | Write-Host
        Call BB_Save | Out-Null
        if (Test-ShoreMap $AddonDir $World $t0) { Write-Host "shore map: $World.smd written" }
        else { Write-Host "WARNING: Workbench wrote no $World.smd, so the beach has no breakers. In the World Editor run Build shore map, then save." }
    } catch {
        Write-Host ("WARNING: no shore map ($($_.Exception.Message)), so the beach has no breakers. " +
            "The world is saved: if Workbench went away, run this build again with -Resume -NoShoreMap to finish it.")
    }
}

# A forest generator sits on its outline's origin. A non-zero coords inside one
# is an offset from the outline, and its trees grow that far off the ground
# (a detached-and-reattached generator once kept the outline's world position:
# Big Sur village's forests floated 60-600 m up).
$offsets = 0
foreach ($layer in Get-ChildItem (Join-Path $AddonDir "${World}_Layers") -Filter *.layer -ErrorAction SilentlyContinue) {
    $inGen = $false
    foreach ($line in [IO.File]::ReadLines($layer.FullName)) {
        if ($line -match '^\s*ForestGeneratorEntity\b') { $inGen = $true; continue }
        if (-not $inGen) { continue }
        if ($line -match '^\s*coords\s+(\S+)\s+(\S+)\s+(\S+)') {
            if ([math]::Abs([double]$Matches[1]) + [math]::Abs([double]$Matches[2]) + [math]::Abs([double]$Matches[3]) -gt 0.01) { $offsets++ }
            $inGen = $false
        } elseif ($line -notmatch '^\s*Flags\b') { $inGen = $false }
    }
}
if ($offsets) { Write-Warning "$offsets forest generator(s) are offset from their outline; their trees are off the ground. Re-import the vegetation." }
else { Write-Host 'forest generators: all on their outlines' }

# frame the map: from the south-east corner, looking at the middle
$size = [double]$cells * $hdr['cellsize']
# (only a view: a Workbench that went away at the shore map must not fail a saved build)
try { Call BB_Camera @{ X = $size * 0.95 + 0.01; Y = $size * 0.2 + 0.01; Z = $size * 0.05 + 0.01; TX = $size * 0.5 + 0.01; TY = 0.01; TZ = $size * 0.5 + 0.01 } | Out-Null }
catch { Write-Host "note: could not frame the map in the World Editor ($($_.Exception.Message))" }
if ($floating -match '^FLOATING') {
    Write-Host ''
    Write-Host '!! WARNING: OBJECTS HANG IN THE AIR. The worst places are in the file named below.' -ForegroundColor Red
    Write-Host $floating -ForegroundColor Red
}
Stop-AssertWatch
if ($script:restless) { throw "$worldRes is built and saved, but $($script:restless). See the 'objects: settled' lines and $World.floating.txt." }
Step "done: $worldRes in '$Title' is ready in the World Editor"
$bbRc = 0
} catch {
    # the log has no other copy of the error (the transcript stops before PowerShell prints it)
    $bbRc = 1
    Write-Host "!! $($_.Exception.Message)"
    throw
} finally {
    try { Stop-AssertWatch } finally { Exit-BBRunLock $bbRun $bbRc }
}
