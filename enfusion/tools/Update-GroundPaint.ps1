<#
.SYNOPSIS
  Repaint a world Biome Brain built: ground materials, satellite map and (on
  request) normal maps from a new bundle, without building the world again.

.DESCRIPTION
  For a change that only touches the ground paint (handoff/surface_*.png,
  handoff/surface_layers.json), the satellite map (satellite_map.png) or Biome
  Brain's own materials and ground cover (enfusion/addon: Terrains/BiomeBrain
  .emat, Configs/Clutter/BiomeBrain .conf). Terrain heights, roads, rivers,
  forest areas, objects and the environment are left as they are.

  Every step here is a file write with the world closed, the same writers
  Build-EnfusionMap.ps1 runs in its "writing satellite, normal maps and ground
  materials" step (Write-SatelliteMap.ps1, Write-NormalMaps.ps1,
  Write-SurfaceLayers.ps1). No Workbench is needed: the game reads these files
  at its next start. If a Workbench is open on this addon, it is parked on an
  empty test world first (it would write its own copy of the terrain over the
  new paint at its next save) and the world is opened again at the end.

  1. Takes the build lock like any build (one at a time; busy: exit 75).
  2. Refuses an addon whose world holds no Biome Brain import, a bundle whose
     heights differ from the ones the world was built from (heights need a
     build: Build-EnfusionMap.ps1 -Update, or a fresh look tile), a grid that
     does not match the terrain, and a game that has the addon loaded.
  3. Works out what changed against the bundle copy in <AddonDir>/source and
     the addon's copies of Biome Brain's resources, and rewrites only that:
     the satellite tiles when satellite_map.png changed, the ground-paint
     layers when a mask, surface_layers.json or a material changed. -Force
     rewrites both. Nothing changed: nothing is written (exit 0).
     A paint or satellite writer (Write-SurfaceLayers.ps1,
     Write-SatelliteMap.ps1) that changed since it last wrote this world
     (<World>.tools.json) counts as a change too.
  4. Backs up the terrain folder and every file it replaces (under
     -BackupRoot), writes, and removes the backup when everything went well.
     A failure or Ctrl+C puts every file back from the backup and keeps it.
     A run that was killed leaves <World>.update_in_progress.json in the
     addon: the next run puts the old files back first, then starts over.

  Not for: heights, roads, rivers, forests, objects (Update-Objects.ps1 for the
  object lists). A new material file (a GUID the addon never had) is copied,
  and registered when a Workbench on this addon is open; otherwise it prints a
  WARNING (open the addon in Workbench once).

.EXAMPLE
  ./Update-GroundPaint.ps1 -Bundle C:/.../bundle/point-sur-20k -AddonDir "C:/Users/me/BiomeBrain/addons/look terrace" -World lookterrace
#>
param(
    [Parameter(Mandatory)] [string] $Bundle,
    [Parameter(Mandatory)] [string] $AddonDir,
    [Parameter(Mandatory)] [string] $World,
    [switch] $SatelliteUncompressed,
    [switch] $NormalMaps,
    [switch] $Force,
    [switch] $IgnoreHeights,
    [string] $BackupRoot = (Join-Path $env:LOCALAPPDATA 'BiomeBrain\paint_backup'),
    [switch] $KeepBackup,
    [string] $SummaryJson
)
$ErrorActionPreference = 'Stop'
$tools = $PSScriptRoot
$repo = Split-Path (Split-Path $tools)
$wb = Join-Path $tools 'Invoke-Workbench.ps1'
$scratchWorld = '{B82E6DD9E16C665E}worlds/Tests/TestFramework/empty.ent'   # ships with the game
. (Join-Path $tools 'RunLock.ps1')
. (Join-Path $tools 'FastLoop.ps1')

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
function Call($fn, $params = @{}, [int] $TimeoutMs = 600000) {
    $r = & $wb $fn $params -TimeoutMs $TimeoutMs
    if ($r.ErrorCode -ne 'Ok') { throw "$fn failed: $($r.ErrorCode) $($r.Response)" }
    $res = ($r.Response | ConvertFrom-Json).Result
    if ($res -match '^(ERROR|no World Editor)') { throw "$fn : $res" }
    $res
}
function NetApiUp { try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', 5775); $c.Close(); $true } catch { $false } }

$t0 = Get-Date
$timings = [ordered]@{}
function Lap([string] $name, [datetime] $since) { $timings[$name] = [math]::Round(((Get-Date) - $since).TotalSeconds, 2) }

$Bundle = (Resolve-Path -LiteralPath $Bundle).Path
$AddonDir = [IO.Path]::GetFullPath($AddonDir)
foreach ($need in 'heightmap.asc', 'handoff/surface_layers.json') {
    if (-not (Test-Path -LiteralPath (Join-Path $Bundle $need))) { throw "no $need in $Bundle" }
}

$bbRun = $null; $bbRc = -1
$backup = $null; $restore = @(); $terrCopy = $null; $parked = $false; $marked = $false
try {
$bbRun = Enter-BBRunLock -Kind 'ground_paint' -Label "Ground paint: $World" -ScriptPath $PSCommandPath -Arguments $PSBoundParameters -Fields @{
    out_dir = $AddonDir; bundle = (Split-Path $Bundle -Leaf); addon = (Split-Path $AddonDir -Leaf); world = $World }
if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }

Step "checking $World in '$AddonDir'"
$why = Get-BBWorldProblem $AddonDir $World
if ($why) { throw "refused: $why" }
$src = Get-BBSourceCopy $AddonDir $Bundle
if (-not $src) { throw "refused: no bundle copy under '$AddonDir/source' (the build leaves one): build the world with Build-EnfusionMap.ps1 first" }
$terrDir = Join-Path $AddonDir 'Terrain'
$grid = Get-BBTerrainGrid $terrDir
$asc = Get-BBAscGrid (Join-Path $Bundle 'heightmap.asc')
if ($grid.Verts -ne $asc.Cols + 1 -or [math]::Abs($grid.Cell - $asc.Cell) -gt 1e-4) {
    throw "refused: the bundle's grid ($($asc.Cols) cells of $($asc.Cell) m) is not this terrain's ($($grid.Verts - 1) cells of $($grid.Cell) m)"
}
if (-not $IgnoreHeights -and (Get-BBHash (Join-Path $Bundle 'heightmap.asc')) -ne (Get-BBHash (Join-Path $src 'heightmap.asc'))) {
    throw ("refused: the bundle's heights (heightmap.asc) differ from the ones $World was built from. Heights need a build " +
        "(Build-EnfusionMap.ps1 -Update, or Build-LookTile.ps1 -Fresh). -IgnoreHeights repaints anyway on the old heights.")
}
$games = Get-BBAddonGame $AddonDir
if ($games.Count) { throw "refused: the game has this addon loaded (pid $(($games | % ProcessId) -join ', ')); close it first" }
$wbs = @(Get-BBAddonWorkbench $AddonDir)
$unknown = @(Get-BBUnknownWorkbench)
if ($unknown.Count) { throw "refused: a Workbench is running whose project is not known (pid $(($unknown | % ProcessId) -join ', ')): if it has this addon open it would write the old ground back; close it first" }
if ($wbs.Count -and -not (NetApiUp)) { throw "refused: Workbench is open on this addon (pid $(($wbs | % ProcessId) -join ', ')) but its NET API does not answer; close it first" }

# an earlier update that was killed half way: its backup goes back first
if (Test-Path -LiteralPath (Get-BBMarkerPath $AddonDir $World)) {
    if ($wbs.Count) { throw 'refused: an earlier update of this world was cut off and Workbench is open on the addon; close it first, then run this again' }
    Step 'an earlier update was cut off: putting the old files back first'
    [void](Restore-BBMarker $AddonDir $World)
}

# what changed
$res = Join-Path $repo 'enfusion/addon'
$resChanged = @(Get-BBChangedFiles $res $AddonDir -NewMetaOnly)
$resNew = @($resChanged | Where-Object { -not (Test-Path -LiteralPath (Join-Path $AddonDir $_)) -and $_ -notlike '*.meta' })
$layersJson = Get-Content -LiteralPath (Join-Path $Bundle 'handoff/surface_layers.json') -Raw | ConvertFrom-Json
$paintFiles = @('handoff/surface_layers.json') + @($layersJson.layers | ForEach-Object { 'handoff/' + $_.mask })
$paintChanged = @($paintFiles | Where-Object { (Get-BBHash (Join-Path $Bundle $_)) -ne (Get-BBHash (Join-Path $src $_)) })
$satChanged = (Test-Path -LiteralPath (Join-Path $Bundle 'satellite_map.png')) -and
    ((Get-BBHash (Join-Path $Bundle 'satellite_map.png')) -ne (Get-BBHash (Join-Path $src 'satellite_map.png')))
$matChanged = @($resChanged | Where-Object { $_ -like 'Terrains/*' -or $_ -like 'Configs/*' })
$tNow = Get-BBToolHashes $tools ([bool]$SatelliteUncompressed)
$tRec = Get-BBToolRecord $AddonDir $World
$paintTool = $tRec.paint -ne $tNow.paint
$satTool = $tRec.satellite -ne $tNow.satellite
if ($paintTool) { Write-Host 'the paint writer is not known to be the one that wrote this ground: painting again' }
if ($satTool) { Write-Host 'the satellite writer (or its format) is not known to be the one that wrote this map: writing it again' }
$doSat = [bool]($Force -or $satChanged -or $satTool) -and (Test-Path -LiteralPath (Join-Path $Bundle 'satellite_map.png'))
$doPaint = [bool]($Force -or $paintChanged.Count -or $matChanged.Count -or $paintTool)
# what a repaint leaves as it is: say so rather than let the pictures mislead
$left = @($script:BBBuildFiles + @($script:BBObjectFiles | ForEach-Object { "objects/$_" }) | Where-Object {
    $_ -ne 'heightmap.asc' -and (Get-BBHash (Join-Path $Bundle $_)) -ne (Get-BBHash (Join-Path $src $_)) })
if ($left.Count) { Write-Host "WARNING: the bundle also changes $($left -join ', '): a repaint does not put that into the world" }
Write-Host ("changed: {0} ground-paint file(s), satellite map {1}, {2} resource file(s) ({3} new); will write: satellite {4}, ground paint {5}, normal maps {6}" -f
    $paintChanged.Count, $(if ($satChanged) { 'yes' } else { 'no' }), $resChanged.Count, $resNew.Count, $doSat, $doPaint, [bool]$NormalMaps)
foreach ($p in $paintChanged) { Write-Host "  paint: $p" }
foreach ($p in $resChanged) { Write-Host "  resource: $p" }
if (-not ($doSat -or $doPaint -or $NormalMaps -or $resChanged.Count)) {
    Step 'nothing changed: nothing written'
    $bbRc = 0
    return
}

# a Workbench open on this addon would save its own copy of the terrain over
# the new files: park it on the empty test world (it saves the world first)
if ($wbs.Count) {
    Step 'parking the Workbench open on this addon on an empty test world'
    Call BB_OpenWorld @{ WorldPath = $scratchWorld } | Write-Host
    $parked = $true
}

Step 'backing up what will be replaced'
$t = Get-Date
$backup = Join-Path $BackupRoot ("{0}-{1:yyyyMMdd-HHmmss}" -f ((Split-Path $AddonDir -Leaf) -replace '[^A-Za-z0-9_.-]', '_'), (Get-Date))
New-Item -ItemType Directory -Force $backup | Out-Null
if ($doSat -or $doPaint -or $NormalMaps) { $terrCopy = Backup-BBFolder $terrDir (Join-Path $backup 'terrain') }
Lap 'backup' $t
Write-Host ("backup: {0} ({1} MB)" -f $backup, (Get-BBFolderMB $backup))

$t = Get-Date
$srcFiles = @($paintChanged)
if ($satChanged) { $srcFiles += 'satellite_map.png' }
$restore = @(Backup-BBFiles $src $srcFiles (Join-Path $backup 'source')) + @(Backup-BBFiles $AddonDir $resChanged (Join-Path $backup 'addon')) +
    @(Backup-BBFiles $AddonDir @("$World.tools.json") (Join-Path $backup 'tools'))
$folders = @{}
if ($terrCopy) { $folders[$terrDir] = $terrCopy }
Set-BBMarker $AddonDir $World 'ground paint' $backup $folders $restore
$marked = $true
Step 'copying the bundle''s paint and Biome Brain''s resources into the addon'
Copy-BBFiles $Bundle $src $srcFiles
Copy-BBFiles $res $AddonDir $resChanged
Lap 'copy' $t

if ($doSat) {
    Step 'writing the satellite map'
    $t = Get-Date
    & (Join-Path $tools 'Write-SatelliteMap.ps1') -Png (Join-Path $src 'satellite_map.png') -TerrainDir $terrDir -Compress:(-not $SatelliteUncompressed)
    Lap 'satellite' $t
}
if ($NormalMaps) {
    Step 'writing the normal maps from the terrain''s heights'
    $t = Get-Date
    & (Join-Path $tools 'Write-NormalMaps.ps1') -TerrainDir $terrDir
    Lap 'normal_maps' $t
}
if ($doPaint) {
    Step 'writing the ground materials'
    $t = Get-Date
    & (Join-Path $tools 'Write-SurfaceLayers.ps1') -TerrainDir $terrDir -Handoff (Join-Path $src 'handoff')
    Lap 'ground_paint' $t
}

$wrote = @()
if ($doPaint) { $wrote += 'paint' }
if ($doSat) { $wrote += 'satellite' }
if ($wrote.Count) { Set-BBToolRecord $AddonDir $World $tools $wrote ([bool]$SatelliteUncompressed) }
Clear-BBMarker $AddonDir $World
$marked = $false

if ($parked) {
    Step "opening $World.ent again"
    foreach ($r in $resNew) {
        try { & $wb BB_RegisterResource @{ AbsPath = (Join-Path $AddonDir $r) } | Out-Null } catch { }
    }
    Call BB_OpenWorld @{ WorldPath = "$World.ent"; SaveFirst = $false } | Write-Host
    $parked = $false
} elseif ($resNew.Count) {
    Write-Host ("WARNING: {0} new resource file(s) ({1}) are not in the addon's resource database yet. If the game " +
        "does not find them, open the addon in Workbench once (Start-Workbench.ps1) and close it." -f $resNew.Count, ($resNew -join ', '))
}

if ($KeepBackup) { Write-Host "backup kept: $backup" }
else { Remove-Item -LiteralPath $backup -Recurse -Force; $backup = $null }
Lap 'total' $t0
Step ("done: {0} repainted in {1:n1} s" -f $World, $timings['total'])
if ($SummaryJson) {
    [pscustomobject]@{ world = $World; addon = $AddonDir; bundle = $Bundle; seconds = $timings
        satellite = $doSat; ground_paint = $doPaint; normal_maps = [bool]$NormalMaps
        paint_changed = $paintChanged; resources_changed = $resChanged } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $SummaryJson -Encoding utf8
}
$bbRc = 0
} catch {
    $bbRc = 1
    Write-Host "!! $($_.Exception.Message)"
    throw
} finally {
    # here and not in the catch: Ctrl+C runs only the finally
    try {
        if ($marked) {
            try {
                [void](Restore-BBMarker $AddonDir $World)
                Write-Host "!! everything this run replaced was put back from $backup (kept)"
            } catch { Write-Host "!! putting the files back failed ($($_.Exception.Message)); the old files are in $backup, and the next run tries again" }
        }
        if ($parked) { try { Call BB_OpenWorld @{ WorldPath = "$World.ent"; SaveFirst = $false } | Out-Null } catch { } }
    } finally { Exit-BBRunLock $bbRun $bbRc }
}
