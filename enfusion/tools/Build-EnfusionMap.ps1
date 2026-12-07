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

  Re-running is safe: imported roads and objects are replaced, environment
  entities already present are kept.

  If Workbench is already running on a different project, close it first: only
  the first Workbench binds the NET API port.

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
    [switch] $NoVegetation
)
$ErrorActionPreference = 'Stop'
$tools = $PSScriptRoot
$repo = Split-Path (Split-Path $tools)
$wb = Join-Path $tools 'Invoke-Workbench.ps1'
$scratchWorld = '{B82E6DD9E16C665E}worlds/Tests/TestFramework/empty.ent'   # ships with the game

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Call($fn, $params = @{}) {
    $r = & $wb $fn $params
    if ($r.ErrorCode -ne 'Ok') { throw "$fn failed: $($r.ErrorCode) $($r.Response)" }
    $res = ($r.Response | ConvertFrom-Json).Result
    if ($res -match '^(ERROR|no World Editor)') { throw "$fn : $res" }
    $res
}
function NetApiUp { try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', 5775); $c.Close(); $true } catch { $false } }

$Bundle = (Resolve-Path $Bundle).Path
$asc = Join-Path $Bundle 'heightmap.asc'
if (-not (Test-Path $asc)) { throw "no heightmap.asc in $Bundle" }
$hdr = @{}; Get-Content $asc -TotalCount 6 | % { $k, $v = $_ -split '\s+', 2; $hdr[$k.ToLower()] = [double]$v }
$cells = [int]$hdr['ncols']
if (-not $Title) { $Title = Split-Path $AddonDir -Leaf }

# 1. addon, world, terrain
if (-not (Test-Path (Join-Path $AddonDir 'addon.gproj'))) {
    Step "creating addon '$Title' ($cells x $cells m terrain)"
    & (Join-Path $tools 'New-BiomeBrainAddon.ps1') -AddonDir $AddonDir -Title $Title -World $World -Cells $cells
}
$AddonDir = (Resolve-Path $AddonDir).Path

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

# 4a. heights: Workbench refuses terrain writes from scripts, so they go onto the
# tile files directly while the world is closed (a small Bohemia test world is
# opened meanwhile). The import below then verifies them against heightmap.asc.
Step 'writing terrain heights'
Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Out-Null
& (Join-Path $tools 'Write-TerrainHeights.ps1') -Asc (Join-Path $src 'heightmap.asc') -TerrainDir (Join-Path $AddonDir 'Terrain')

# 4. import
$worldRes = "$World.ent"
Step "opening $worldRes"
Call BB_OpenWorld @{ WorldPath = $worldRes } | Write-Host
Step 'importing heights, roads, vegetation, objects, environment and location'
$outlines = Join-Path $src 'handoff/vegetation_outlines.txt'
if (-not $NoVegetation -and -not (Test-Path $outlines) -and (Test-Path (Join-Path $src 'handoff/biome_forests.geojson'))) {
    Write-Host "no handoff/vegetation_outlines.txt: run 'biome-brain enfusion <bundle> --write' to add forests and scrub (skipped)"
}
Call BB_Import @{ BundleDir = $src; Heights = $true; Roads = -not $NoRoads; Objects = -not $NoObjects; Vegetation = -not $NoVegetation } | Write-Host
Step 're-seating objects on the final ground'
Call BB_Settle | Write-Host
Call BB_Save | Write-Host

# 5. textures (world closed)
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
Call BB_OpenWorld @{ WorldPath = $worldRes; SaveFirst = $false } | Write-Host
# The road generators reshape the ground again when the world is reloaded, so a
# few objects near roads end up metres under it (Point Sur: 95 bushes, worst
# 9.6 m down). Once reloaded the ground holds still, so settle again and save.
Step 're-seating objects after the reload'
Call BB_Settle | Write-Host
Call BB_Save | Write-Host

# frame the map: from the south-east corner, looking at the middle
$size = [double]$cells * $hdr['cellsize']
Call BB_Camera @{ X = $size * 0.95 + 0.01; Y = $size * 0.2 + 0.01; Z = $size * 0.05 + 0.01; TX = $size * 0.5 + 0.01; TY = 0.01; TZ = $size * 0.5 + 0.01 } | Out-Null
Step "done: $worldRes in '$Title' is ready in the World Editor"
