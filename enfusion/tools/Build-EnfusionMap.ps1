<#
.SYNOPSIS
  One command from a Biome Brain bundle to a finished Enfusion world: terrain,
  satellite map, normal maps, ground materials, roads, objects, sky, ocean, lighting, weather and
  the sun set for the map's real location.

.DESCRIPTION
  1. Creates the addon, world and empty terrain if <AddonDir>/addon.gproj does
     not exist yet (New-BiomeBrainAddon.ps1), sized from heightmap.asc.
  2. Copies the bundle into <AddonDir>/source/<bundle name> and the Biome Brain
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
  -NoAutoApprove to answer it yourself.

  -TileSize <metres> imports a big map one tile at a time: heights first, then
  each tile's roads, rivers, forests and objects, saving and reopening the
  world after every tile so Workbench's memory follows the tile, not the map.
  Workbench's memory after each tile is printed.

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
  the first Workbench binds the NET API port.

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
    [int] $TileSize = 0,
    [switch] $Resume,
    [switch] $Update
)
$ErrorActionPreference = 'Stop'
$tools = $PSScriptRoot
$repo = Split-Path (Split-Path $tools)
$wb = Join-Path $tools 'Invoke-Workbench.ps1'
$scratchWorld = '{B82E6DD9E16C665E}worlds/Tests/TestFramework/empty.ent'   # ships with the game
. (Join-Path $tools 'BuildProgress.ps1')

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Call($fn, $params = @{}, [int] $TimeoutMs = 600000) {
    $r = & $wb $fn $params -TimeoutMs $TimeoutMs
    if ($r.ErrorCode -ne 'Ok') { throw "$fn failed: $($r.ErrorCode) $($r.Response)" }
    $res = ($r.Response | ConvertFrom-Json).Result
    if ($res -match '^(ERROR|no World Editor)') { throw "$fn : $res" }
    $res
}
# the assert watcher (started before the heights step) stops with the build,
# also when it fails: a script's trap covers the whole script
$script:asserts = $null
function Stop-AssertWatch {
    if ($script:asserts) {
        Stop-Job $script:asserts
        Receive-Job $script:asserts | Where-Object { $_ -is [string] } | Write-Host
        Remove-Job $script:asserts -Force
        $script:asserts = $null
    }
}
trap { Stop-AssertWatch; break }
function NetApiUp { try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', 5775); $c.Close(); $true } catch { $false } }

$Bundle = (Resolve-Path $Bundle).Path
$asc = Join-Path $Bundle 'heightmap.asc'
if (-not (Test-Path $asc)) { throw "no heightmap.asc in $Bundle" }
$hdr = @{}; Get-Content $asc -TotalCount 6 | % { $k, $v = $_ -split '\s+', 2; $hdr[$k.ToLower()] = [double]$v }
$cells = [int]$hdr['ncols']
if (-not $Title) { $Title = Split-Path $AddonDir -Leaf }

# 1. addon, world, terrain
if (-not (Test-Path (Join-Path $AddonDir 'addon.gproj'))) {
    Step "creating addon '$Title' ($cells x $cells cells of $($hdr['cellsize']) m)"
    & (Join-Path $tools 'New-BiomeBrainAddon.ps1') -AddonDir $AddonDir -Title $Title -World $World -Cells $cells -CellSize $hdr['cellsize']
}
$AddonDir = (Resolve-Path $AddonDir).Path

# A world that already holds an import is not simply imported into again (see
# the description): -Update takes the old import out first, -Resume carries on
# its own build.
if ($Update -and $Resume) { throw '-Update and -Resume do not go together: -Resume finishes a build (an -Update one too) that stopped.' }
$imported = $null
if (-not $Resume) {
    $imported = Get-ChildItem (Join-Path $AddonDir "${World}_Layers") -Filter *.layer -ErrorAction SilentlyContinue |
        Where-Object { Select-String -Path $_.FullName -Pattern 'BB_(Road|River|Veg|Obj)_' -List -Quiet }
    if ($imported -and -not $Update) {
        throw ("$World in '$AddonDir' already holds a Biome Brain import. Run again with -Update to replace it " +
            "(your own entities stay), or -Resume to finish a build of this same bundle that stopped.")
    }
}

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

# 2. bundle and scripts into the addon
Step 'copying bundle and scripts'
$src = Join-Path $AddonDir ("source/" + (Split-Path $Bundle -Leaf))
if ($src -ne $Bundle) {
    New-Item -ItemType Directory -Force $src | Out-Null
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

# 3. Workbench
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
    finally { Stop-Job $watch; Receive-Job $watch | Out-Null; Remove-Job $watch -Force }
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
        $mapSize = [double]$cells * $hdr['cellsize']
        $n = [int][math]::Ceiling($mapSize / $TileSize)
        Write-Host "tiles: $n x $n of $TileSize m"
        for ($j = 0; $j -lt $n; $j++) {
            for ($i = 0; $i -lt $n; $i++) {
                $tag = "t${i}_${j}"
                $x0 = $i * $TileSize; $z0 = $j * $TileSize
                $x1 = [math]::Min($mapSize, $x0 + $TileSize); $z1 = [math]::Min($mapSize, $z0 + $TileSize)
                if (IsDone $tag) { Write-Host "tile $tag already saved (resume)"; continue }
                Step "tile $tag ($x0..$x1 m east, $z0..$z1 m north)"
                $t = Get-Date
                Call BB_Import @{ BundleDir = $src; Heights = $false; Roads = -not $NoRoads; Objects = -not $NoObjects; Vegetation = -not $NoVegetation; Tile = $tag; TileRect = "$x0 $z0 $x1 $z1" } -TimeoutMs 3600000 |
                    ForEach-Object { ($_ -split "`n") | Where-Object { $_ -match '^(OK: )?(tile|roads:|rivers:|vegetation:|objects:)' -and $_ -notmatch 'clipped to the map edge' } } | Write-Host
                $after = WorkbenchGB
                # Road generators reshape the ground on the GPU for a while after
                # they are made. Saving the terrain meanwhile ends in "GPU error!"
                # (Big Sur village, tile 2: 49 roads, saved 8 s after import). So
                # let the editor run, seat the objects on the final ground, then save.
                Start-Sleep -Seconds 15
                Call BB_Settle | Out-Null
                $sw = [Diagnostics.Stopwatch]::StartNew()
                Call BB_Save | Out-Null
                $saveS = $sw.Elapsed.TotalSeconds
                MarkDone $tag
                # reopening drops the import's undo history and generator caches
                $sw.Restart()
                Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null
                Call BB_OpenWorld @{ WorldPath = $worldRes } | Out-Null
                Write-Host ("memory: {0} GB after the import, {1} GB after save and reopen; save {2:n1} s, reopen {3:n1} s (tile {4:n0} s)" -f $after, (WorkbenchGB), $saveS, $sw.Elapsed.TotalSeconds, ((Get-Date) - $t).TotalSeconds)
            }
        }
    }
} finally {
    if ($approve) { Stop-Job $approve; Receive-Job $approve | Where-Object { $_ -is [string] } | Write-Host; Remove-Job $approve -Force }
}
Step 're-seating objects on the final ground'
Call BB_Settle | Write-Host
Call BB_Save | Write-Host

# 5. textures (world closed)
if (IsDone 'textures') { Step 'satellite, normal maps and ground materials already written (resume)' }
else {
    Step 'writing satellite, normal maps and ground materials'
    Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null
    $terrDir = Join-Path $AddonDir 'Terrain'
    $sat = Join-Path $src 'satellite_map.png'
    if (Test-Path $sat) { & (Join-Path $tools 'Write-SatelliteMap.ps1') -Png $sat -TerrainDir $terrDir }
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
Call BB_Settle | Write-Host
Call BB_Save | Write-Host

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
Call BB_Camera @{ X = $size * 0.95 + 0.01; Y = $size * 0.2 + 0.01; Z = $size * 0.05 + 0.01; TX = $size * 0.5 + 0.01; TY = 0.01; TZ = $size * 0.5 + 0.01 } | Out-Null
Stop-AssertWatch
Step "done: $worldRes in '$Title' is ready in the World Editor"
