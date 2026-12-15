<#
.SYNOPSIS
  Re-import only the object lists (objects/*.csv) of a world Biome Brain
  built, without building the world again.

.DESCRIPTION
  For a change that only touches the placed objects: buildings, fences, walls,
  road-side fences, power poles, sites, guard rails, lone trees, bushes and
  boulders (the bundle's objects/*.csv and objects/prefab_mapping.json).
  Terrain heights, ground paint, satellite map, roads, rivers, forest areas
  and the environment stay as they are.

  Objects live in the world's layer files, so this needs Workbench:
  1. Takes the build lock like any build (one at a time; busy: exit 75).
  2. Refuses an addon whose world holds no Biome Brain import, a game that has
     the addon loaded, a Workbench open on another project (it holds the NET
     API), and a bundle in which more than the objects changed (heights,
     roads.layer, rivers.layer, the forest outlines): those need a build
     (-Force re-imports the objects anyway, on the old roads and forests).
  3. Backs up the world's layer folder and the addon's copy of the objects.
  4. Copies the bundle's objects into the addon's bundle copy (stale CSVs that
     the bundle no longer has are removed, or the plugin would place them),
     starts Workbench on the addon (or uses the one open on it), opens the
     world, waits -GeneratorWaitSeconds for the road generators that the open
     sets reshaping the ground, then BB_ImportObjects: every BB_Obj_ entity is
     deleted, the CSVs are placed again and settled on the ground. Then
     BB_Settle and a save, as the end of a build does (open, settle, save).
  5. Checks that the roads, rivers and forest areas are still all there,
     closes the Workbench it started, and removes the backup. A failure (also
     a Workbench that died) puts the layer files back and keeps the backup.

  Why not Build-EnfusionMap.ps1 -Update: that rewrites the heights and
  re-imports everything; and importing into a world that already holds an
  import, without taking the old one out first, crashed Workbench at the
  first terrain save (GPU error, 2026-12-08, four of four). Here the roads
  are not imported again: the world is opened, settled and saved exactly as
  the last step of every build opens, settles and saves it.

.EXAMPLE
  ./Update-Objects.ps1 -Bundle C:/.../bundle/point-sur-20k -AddonDir "C:/Users/me/BiomeBrain/addons/look terrace" -World lookterrace
#>
param(
    [Parameter(Mandatory)] [string] $Bundle,
    [Parameter(Mandatory)] [string] $AddonDir,
    [Parameter(Mandatory)] [string] $World,
    [switch] $Force,
    [switch] $NoAutoApprove,
    [switch] $KeepWorkbench,
    [int] $GeneratorWaitSeconds = 15,
    [string] $BackupRoot = (Join-Path $env:LOCALAPPDATA 'BiomeBrain\objects_backup'),
    [switch] $KeepBackup,
    [string] $SummaryJson
)
$ErrorActionPreference = 'Stop'
$tools = $PSScriptRoot
$repo = Split-Path (Split-Path $tools)
$wb = Join-Path $tools 'Invoke-Workbench.ps1'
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
# "roads=18 rivers=1 veg=6 obj=1400 other=12" -> hashtable
function Read-Counts([string] $s) {
    $h = @{}
    foreach ($m in [regex]::Matches($s, '(\w+)=(\d+)')) { $h[$m.Groups[1].Value] = [int]$m.Groups[2].Value }
    $h
}

$t0 = Get-Date
$timings = [ordered]@{}
function Lap([string] $name, [datetime] $since) { $timings[$name] = [math]::Round(((Get-Date) - $since).TotalSeconds, 2) }

$Bundle = (Resolve-Path -LiteralPath $Bundle).Path
$AddonDir = [IO.Path]::GetFullPath($AddonDir)
if (-not (Test-Path -LiteralPath (Join-Path $Bundle 'objects/prefab_mapping.json'))) { throw "no objects/prefab_mapping.json in $Bundle" }

$bbRun = $null; $bbRc = -1
$backup = $null; $layersCopy = $null; $objCopy = $null; $wbProc = $null; $started = $false; $marked = $false
$asserts = $null; $approve = $null
$layersDir = Join-Path $AddonDir "${World}_Layers"
try {
$bbRun = Enter-BBRunLock -Kind 'objects_update' -Label "Objects: $World" -ScriptPath $PSCommandPath -Arguments $PSBoundParameters -Fields @{
    out_dir = $AddonDir; bundle = (Split-Path $Bundle -Leaf); addon = (Split-Path $AddonDir -Leaf); world = $World }
if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }

Step "checking $World in '$AddonDir'"
$why = Get-BBWorldProblem $AddonDir $World
if ($why) { throw "refused: $why" }
$src = Get-BBSourceCopy $AddonDir $Bundle
if (-not $src) { throw "refused: no bundle copy under '$AddonDir/source' (the build leaves one): build the world with Build-EnfusionMap.ps1 first" }
$other = @($script:BBBuildFiles | Where-Object {
    (Get-BBHash (Join-Path $Bundle $_)) -ne (Get-BBHash (Join-Path $src $_)) })
if ($other.Count) {
    $msg = "more than the objects changed in the bundle: $($other -join ', ')"
    if (-not $Force) { throw "refused: $msg. Those need a build (Build-EnfusionMap.ps1 -Update, or Build-LookTile.ps1 -Fresh); -Force re-imports the objects anyway." }
    Write-Host "WARNING: $msg (re-importing the objects anyway: -Force)"
}
if ((Test-BBHasRows (Join-Path $Bundle 'objects/scrub.csv')) -ne (Test-BBHasRows (Join-Path $src 'objects/scrub.csv')) -and -not $Force) {
    throw 'refused: objects/scrub.csv came or went, and the scrub areas depend on it. That needs a build; -Force re-imports the objects anyway.'
}
$cutOff = Test-Path -LiteralPath (Get-BBMarkerPath $AddonDir $World)
if ($cutOff) {
    # an earlier update was killed half way: its backup goes back first
    if (@(Get-BBAddonWorkbench $AddonDir).Count -or @(Get-BBUnknownWorkbench).Count) { throw 'refused: an earlier update of this world was cut off and a Workbench is open; close it first, then run this again' }
    Step 'an earlier update was cut off: putting the old files back first'
    [void](Restore-BBMarker $AddonDir $World)
}
$objChanged = @(Get-BBChangedFiles (Join-Path $Bundle 'objects') (Join-Path $src 'objects'))
$srcObj = Join-Path $src 'objects'
$stale = @(Get-ChildItem -LiteralPath $srcObj -Filter *.csv -File -ErrorAction SilentlyContinue |
    Where-Object { -not (Test-Path -LiteralPath (Join-Path (Join-Path $Bundle 'objects') $_.Name)) } | ForEach-Object Name)
Write-Host ("changed: {0} object file(s), {1} stale CSV(s) to remove" -f $objChanged.Count, $stale.Count)
foreach ($f in $objChanged) { Write-Host "  $f" }
foreach ($f in $stale) { Write-Host "  stale: $f" }
if (-not ($objChanged.Count -or $stale.Count -or $Force)) {
    Step 'nothing changed: nothing imported'
    $bbRc = 0
    return
}
$games = Get-BBAddonGame $AddonDir
if ($games.Count) { throw "refused: the game has this addon loaded (pid $(($games | % ProcessId) -join ', ')); close it first" }
$mine = @(Get-BBAddonWorkbench $AddonDir)
$any = @(Get-Process ArmaReforgerWorkbench* -ErrorAction SilentlyContinue)
$others = @($any | Where-Object { @($mine | % ProcessId) -notcontains $_.Id })
if ($others.Count) { throw "refused: a Workbench on another project is running (pid $(($others | % Id) -join ', ')): it may hold the NET API. Close it first." }
if ($mine.Count -and -not (NetApiUp)) { throw "refused: Workbench is open on this addon (pid $(($mine | % ProcessId) -join ', ')) but its NET API does not answer; close it first" }

Step 'backing up the world''s layers and the addon''s objects'
$t = Get-Date
$backup = Join-Path $BackupRoot ("{0}-{1:yyyyMMdd-HHmmss}" -f ((Split-Path $AddonDir -Leaf) -replace '[^A-Za-z0-9_.-]', '_'), (Get-Date))
$layersCopy = Backup-BBFolder $layersDir (Join-Path $backup 'layers')
if (Test-Path -LiteralPath $srcObj) { $objCopy = Backup-BBFolder $srcObj (Join-Path $backup 'objects') }
# a save also writes the terrain tiles the road generators reshaped
$terrCopy = Backup-BBFolder (Join-Path $AddonDir 'Terrain') (Join-Path $backup 'terrain')
Lap 'backup' $t
Write-Host ("backup: {0} ({1} MB)" -f $backup, (Get-BBFolderMB $backup))

Step 'copying the bundle''s objects and the Biome Brain scripts into the addon'
$t = Get-Date
$folders = @{ $layersDir = $layersCopy; (Join-Path $AddonDir 'Terrain') = $terrCopy }
if ($objCopy) { $folders[$srcObj] = $objCopy }
Set-BBMarker $AddonDir $World 'objects' $backup $folders
$marked = $true
New-Item -ItemType Directory -Force $srcObj | Out-Null
foreach ($f in $stale) { Remove-Item -LiteralPath (Join-Path $srcObj $f) -Force }
Copy-Item (Join-Path (Join-Path $Bundle 'objects') '*') $srcObj -Recurse -Force
$scriptDst = Join-Path $AddonDir 'Scripts/WorkbenchGame/BiomeBrain'
New-Item -ItemType Directory -Force $scriptDst | Out-Null
$scriptsChanged = @(Get-BBChangedFiles (Join-Path $repo 'enfusion/scripts/WorkbenchGame/BiomeBrain') $scriptDst '*.c').Count -gt 0
Copy-Item (Join-Path $repo 'enfusion/scripts/WorkbenchGame/BiomeBrain/*.c') $scriptDst -Force
Lap 'copy' $t

# The diag build's assert boxes and the script authorization box (see
# Build-EnfusionMap.ps1): the same watchers, for this run only.
$asserts = Start-Job -FilePath (Join-Path $tools 'Close-LeakAssert.ps1') -ArgumentList 86400, 0.5, @('Assertion failed', 'Resources are leaking')
if (-not $NoAutoApprove) { $approve = Start-Job -FilePath (Join-Path $tools 'Approve-BiomeBrainScripts.ps1') -ArgumentList 86400 }

$t = Get-Date
if ($mine.Count) {
    $wbProc = Get-Process -Id $mine[0].ProcessId
    if ($scriptsChanged) {
        Step 'reloading Biome Brain scripts'
        try { & $wb BB_OpenWorld @{ WorldPath = '{B82E6DD9E16C665E}worlds/Tests/TestFramework/empty.ent' } | Out-Null } catch { }
        & $wb ReloadScripts | Out-Null
    }
} else {
    $l = Get-NetTCPConnection -LocalPort 5775 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($l -and -not (Get-Process -Id $l.OwningProcess -ErrorAction SilentlyContinue)) {
        throw 'refused: the NET API port (127.0.0.1:5775) is held by a program that has ended (a crashed Workbench''s Crash Reporter window?). Close that window first.'
    }
    Step 'starting Workbench'
    $started = $true
    $wbProc = & (Join-Path $tools 'Start-Workbench.ps1') -Gproj (Join-Path $AddonDir 'addon.gproj') -Wait
    $wbProc = @($wbProc | Where-Object { $_ -is [Diagnostics.Process] })[0]
}
if ((& $wb BB_Status).ErrorCode -ne 'Ok') { throw 'Workbench has no Biome Brain API (scripts failed to compile? look for BiomeBrain errors in its console.log)' }
Lap 'workbench_start' $t

function Assert-Alive { if ($wbProc -and $wbProc.HasExited) { throw "Workbench (pid $($wbProc.Id)) ended during the update (crash?)" } }

Step "opening $World.ent"
$t = Get-Date
Call BB_OpenWorld @{ WorldPath = "$World.ent" } | Write-Host
$before = Read-Counts (Call BB_CountImport)
Write-Host ("before: {0}" -f (($before.GetEnumerator() | Sort-Object Name | % { "$($_.Name)=$($_.Value)" }) -join ' '))
Lap 'open' $t
# opening the world sets its road generators reshaping the ground for a while
Start-Sleep -Seconds $GeneratorWaitSeconds
Assert-Alive

Step 'importing the objects'
$t = Get-Date
$report = Call BB_ImportObjects @{ BundleDir = $src } -TimeoutMs 3600000
$report -split "`n" | Where-Object { $_ -match '^(OK: )?objects' } | Write-Host
Assert-Alive
Call BB_Settle | Write-Host
Lap 'import' $t
$t = Get-Date
Call BB_Save | Write-Host
Assert-Alive
Lap 'save' $t
$after = Read-Counts (Call BB_CountImport)
Write-Host ("after:  {0}" -f (($after.GetEnumerator() | Sort-Object Name | % { "$($_.Name)=$($_.Value)" }) -join ' '))
$rows = 0
foreach ($f in $script:BBObjectFiles) {
    $p = Join-Path $srcObj $f
    if ($f -like '*.csv' -and (Test-Path -LiteralPath $p)) { $rows += @(Select-String -LiteralPath $p -Pattern '^\s*"').Count }
}
Write-Host "rows in the CSVs: $rows; objects in the world: $($after['obj'])"
if ($rows -and $after['obj'] -lt 0.5 * $rows) { throw "only $($after['obj']) of $rows object rows are in the world" }
if ($after['obj'] -lt 0.98 * $rows) { Write-Host "WARNING: $($rows - $after['obj']) object rows are not in the world (no prefab mapped, or it could not be created)" }
foreach ($k in 'roads', 'rivers', 'veg', 'other') {
    if ($before[$k] -ne $after[$k]) { throw "the update changed more than the objects: $k $($before[$k]) -> $($after[$k])" }
}

Clear-BBMarker $AddonDir $World
$marked = $false
if ($started -and -not $KeepWorkbench) {
    Step 'closing the Workbench this run started'
    $t = Get-Date
    if (-not (Close-BBWorkbench $wbProc)) { Write-Host "WARNING: Workbench (pid $($wbProc.Id)) did not close; it is left open" }
    Lap 'close' $t
}
if ($KeepBackup) { Write-Host "backup kept: $backup" }
else { Remove-Item -LiteralPath $backup -Recurse -Force; $backup = $null }
Lap 'total' $t0
Step ("done: objects of {0} re-imported in {1:n1} s ({2} -> {3} objects)" -f $World, $timings['total'], $before['obj'], $after['obj'])
if ($SummaryJson) {
    [pscustomobject]@{ world = $World; addon = $AddonDir; bundle = $Bundle; seconds = $timings; before = $before; after = $after
        changed = $objChanged; stale = $stale; workbench_started = $started } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $SummaryJson -Encoding utf8
}
$bbRc = 0
} catch {
    $bbRc = 1
    Write-Host "!! $($_.Exception.Message)"
    throw
} finally {
    # here and not in the catch: Ctrl+C runs only the finally
    try {
        foreach ($j in $asserts, $approve) {
            if ($j) { Stop-Job $j; Receive-Job $j -ErrorAction SilentlyContinue | Where-Object { $_ -is [string] } | Write-Host; Remove-Job $j -Force }
        }
        if ($marked) {
            # the layers go back only with the world closed: the Workbench this
            # run started is ended first (the only process this script ends)
            if ($started) {
                if (-not $wbProc) {        # cut off while it started: the one on this addon, none was open before
                    $p = @(Get-BBAddonWorkbench $AddonDir | Where-Object { $_.CreationDate -ge $t0 })[0]
                    if ($p) { $wbProc = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue }
                }
                if ($wbProc -and -not $wbProc.HasExited) {
                    try { Stop-Process -Id $wbProc.Id -Force; [void]$wbProc.WaitForExit(30000) } catch { }
                }
            }
            if (-not $wbProc -or $wbProc.HasExited) {
                try {
                    [void](Restore-BBMarker $AddonDir $World)
                    Write-Host "!! the world's layers, terrain and objects were put back from $backup (kept)"
                } catch { Write-Host "!! putting the world back failed ($($_.Exception.Message)); the old files are in $backup, and the next run tries again" }
            } else {
                Write-Host "!! Workbench (not started by this run) is still open on the world: close it WITHOUT saving, then run this script again: it puts the old files back first"
            }
        }
    } finally { Exit-BBRunLock $bbRun $bbRc }
}
