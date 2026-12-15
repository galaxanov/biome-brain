<#
.SYNOPSIS
  The fast look loop in one command: after a change to the code, the profile,
  a material or the hand-placed sites, bring the look tiles up to date the
  cheapest safe way and show one before/after sheet of game pictures.

.DESCRIPTION
  For each look tile (look_tiles.json, 1,024 m squares of the test map):

  1. Bundle: built again only when something it is made from changed
     (python -m biome_brain.looktiles ensure; several tiles side by side).
     Needs no Workbench and no build lock.
  2. Preview: `biome-brain preview` of the new bundle against the bundle the
     tile's world was built from. A check that passed before and fails now
     stops the round here, before any game time is spent (exit 3); -Force
     goes on. A flag the world had before does not stop it.
  3. What changed in the world (FastLoop.ps1, Get-BBWorldChange):
       nothing                 -> nothing is written
       ground paint, satellite
       map, materials          -> Update-GroundPaint.ps1 (files only)
       objects                 -> a fresh build of the tile's small world;
                                  with -FastObjects Update-Objects.ps1
       heights, roads, road markings, rivers, forest areas, sky and weather,
       the import plugin, the build scripts, new resource files, a world that
       is missing, unfinished or of unknown make -> a fresh build
                                  (Build-LookTile.ps1 -Fresh)
     Afterwards the world is compared with the bundle again: if anything is
     still different, the round fails rather than show old ground as new.
  4. Pictures: the tile's viewpoints in the game (Measure-World.ps1 -Look).
     The before pictures are the last round's when the world has not changed
     since, else they are taken first.
  5. <scratch>/look/<time>_<label>/sheet.jpg (before | after | difference per
     view) and result.json (what was done, seconds per step).

  Steps 1 and 2 run whatever else the PC does. Steps 3 and 4 need it free: no
  ArmaReforger* process (Workbench or game, whoever started it) and no Biome
  Brain build. This script never closes one it did not start. A busy PC: exit
  75 with what is running; run the same command again later, finished steps are
  not repeated. -WaitFree waits instead.

  Exit codes: 0 done, 1 a step failed, 3 the preview found something new, 75
  the PC is busy.

.EXAMPLE
  ./Look.ps1 -Tile terrace -Label greener-swales
.EXAMPLE
  ./Look.ps1 -Tile all -WaitFree
.EXAMPLE
  ./Look.ps1 -Tile terrace -NoGame      # bundle and preview only: no Workbench, no game
#>
param(
    [string[]] $Tile = @('terrace'),       # names, or all
    [string] $Label = 'look',
    [string] $Bundle,                      # use this bundle (one tile) instead of building one
    [switch] $FreshBundle,                 # build the bundles whatever their record says
    [switch] $Rebuild,                     # build the worlds again whatever changed
    [switch] $FastObjects,                 # Update-Objects.ps1 for an objects change
    [switch] $Force,                       # go on when the preview finds something new
    [switch] $NoGame,                      # stop after the preview
    [switch] $NoShots,                     # change the world, take no pictures
    [switch] $DryRun,                      # say what would be done
    [switch] $WaitFree,
    [double] $PollMinutes = 1,
    [double] $MaxWaitHours = 8,
    [double] $SettleSeconds = 3,
    [string] $AddonsRoot = (Join-Path $env:USERPROFILE 'BiomeBrain\addons'),
    [string] $Python = (Join-Path $env:USERPROFILE 'BiomeBrain\venv\Scripts\python.exe'),
    [string] $MeasureWorld,                # default: look_tiles.json shots.measure_world
    # for the tests: the tile list, the folder of the scripts it runs, and the
    # processes that make the PC busy
    [string] $TilesFile = (Join-Path $PSScriptRoot 'look_tiles.json'),
    [string] $StepsDir = $PSScriptRoot,
    [string] $BusyProcess = 'ArmaReforger*'
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path (Split-Path $PSScriptRoot)
. (Join-Path $PSScriptRoot 'FastLoop.ps1')

function Step($msg) { Write-Host "`n== $msg" -ForegroundColor Cyan }
# ends the script: the code, after a last line that says why
function Stop-Look([int] $Code, [string] $Why) { Write-Host "`n!! $Why"; Save-Result $Code $Why; exit $Code }

$cfg = Get-Content -LiteralPath $TilesFile -Raw | ConvertFrom-Json
$names = @($Tile | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if ($names -contains 'all') { $names = @($cfg.tiles | ForEach-Object { $_.name }) }
foreach ($n in $names) { if (@($cfg.tiles | ForEach-Object { $_.name }) -notcontains $n) { throw "no look tile '$n' (have: $(($cfg.tiles | ForEach-Object { $_.name }) -join ', '), all)" } }
if (-not $names.Count) { throw 'no look tile named' }
if ($Label -notmatch '^[A-Za-z0-9_.-]+$') { throw "-Label may only hold letters, digits, '_', '-' and '.': $Label" }
if ($Bundle -and $names.Count -ne 1) { throw '-Bundle goes with one tile' }
if (-not $MeasureWorld -and $cfg.PSObject.Properties['shots']) { $MeasureWorld = $cfg.shots.measure_world }
$shoot = -not ($NoShots -or $NoGame)
if ($shoot -and -not $DryRun -and -not ($MeasureWorld -and (Test-Path -LiteralPath $MeasureWorld))) { throw "no Measure-World.ps1 at '$MeasureWorld' (-MeasureWorld, or -NoShots)" }

$scratch = $cfg.build.scratch
$runDir = Join-Path $scratch ("look/{0:yyyyMMdd-HHmmss}_{1}" -f (Get-Date), $Label)
$t0 = Get-Date
$results = [ordered]@{}                     # tile -> what was done
$seconds = [ordered]@{}
$sheet = $null
function Lap([string] $Name, [datetime] $Since) { $script:seconds[$Name] = [math]::Round(((Get-Date) - $Since).TotalSeconds, 1) }
function Save-Result([int] $Code, [string] $Why = '') {
    if ($DryRun -or -not (Test-Path -LiteralPath $runDir)) { return }
    $seconds['total'] = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
    [pscustomobject]@{ label = $Label; rc = $Code; why = $Why; tiles = @($results.Values); seconds = $seconds; sheet = $sheet } |
        ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $runDir 'result.json') -Encoding utf8
    Write-Host "seconds: $(($seconds.GetEnumerator() | ForEach-Object { "$($_.Key) $($_.Value)" }) -join ', ')"
    Write-Host "result: $(Join-Path $runDir 'result.json')"
}
# a script in its own PowerShell: it takes and gives back the build lock itself
function Invoke-Script([string] $Script, [object[]] $Arguments, [string] $Log) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File $Script @Arguments | Tee-Object -FilePath $Log | Out-Host
    $LASTEXITCODE
}

# ---- is the PC free
function Get-BusyReason {
    $p = @(Get-Process $BusyProcess -ErrorAction SilentlyContinue)
    if ($p.Count) { return "$(($p | ForEach-Object { "$($_.ProcessName) (pid $($_.Id))" }) -join ', ') is running" }
    $st = $null
    try { $st = & $Python -m biome_brain.cli status --json | Out-String | ConvertFrom-Json } catch { }
    if (-not $st) { return 'biome-brain status gave no answer' }
    if ($st.busy) { return "a Biome Brain build is running: $(if ($st.run) { $st.run.label } else { 'just starting' })" }
    $null
}
$deadline = (Get-Date).AddHours($MaxWaitHours)
# returns when the PC is free; ends the script (75) when it is not and -WaitFree is off
function Wait-Free([string] $For) {
    $said = $null
    while ($true) {
        $why = Get-BusyReason
        if (-not $why) { return }
        if (-not $WaitFree) { Stop-Look 75 "$For needs the PC free: $why. It was left alone. Run the same command again later (what is done stays done), or add -WaitFree." }
        if ((Get-Date) -ge $deadline) { Stop-Look 75 "still not free after $MaxWaitHours h: $why" }
        if ($why -ne $said) { Write-Host ("{0:HH:mm} waiting for {1}: {2}" -f (Get-Date), $For, $why); $said = $why }
        Start-Sleep -Seconds ([math]::Max(1, $PollMinutes * 60))
    }
}
# runs one Workbench or paint step; a lost race for the lock (75) waits again
function Invoke-LockedStep([string] $For, [string] $Script, [object[]] $Arguments, [string] $Log) {
    while ($true) {
        Wait-Free $For
        $rc = Invoke-Script $Script $Arguments $Log
        if ($rc -eq 75) {
            if ($WaitFree -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds ([math]::Max(1, $PollMinutes * 60)); continue }
            Stop-Look 75 "$For did not start: the PC got busy. Run the same command again later."
        }
        if ($rc -ne 0) { Stop-Look 1 "$For failed (exit $rc); log: $Log" }
        return
    }
}

# ---- pictures
function Get-StatePath([string] $Name) { Join-Path $scratch "$Name/look_state.json" }
function Read-State([string] $Name) {
    $s = [pscustomobject]@{ last = $null; before = $null }
    $p = Get-StatePath $Name
    if (Test-Path -LiteralPath $p) {
        try { $o = Get-Content -LiteralPath $p -Raw | ConvertFrom-Json } catch { $o = $null }
        if ($o) { $s.last = $o.last; $s.before = $o.before }
    }
    # pictures somebody deleted since are no pictures
    foreach ($k in 'last', 'before') { if ($s.$k -and -not (Test-Path -LiteralPath $s.$k.shots)) { $s.$k = $null } }
    $s
}
function Write-State([string] $Name, $State) {
    $p = Get-StatePath $Name
    New-Item -ItemType Directory -Force (Split-Path $p) | Out-Null
    [IO.File]::WriteAllText("$p.tmp", ($State | ConvertTo-Json -Depth 5))
    Move-Item -LiteralPath "$p.tmp" $p -Force
}
# what the pictures depend on beside the world: the views and the shot settings
function Get-ShotKey([string] $Viewpoints) { "$(Get-BBTextHash @($Viewpoints, $MeasureWorld)) settle=$SettleSeconds" }
function Invoke-Shots([string] $Name, [string] $When, [string] $Addon, [string] $World, [string] $Viewpoints) {
    Wait-Free "the $When pictures of $Name"
    $meta = Join-Path $Addon "$World.ent.meta"
    $m = [regex]::Match((Get-Content -LiteralPath $meta -Raw), '\{([0-9A-Fa-f]{16})\}' + [regex]::Escape($World) + '\.ent')
    if (-not $m.Success) { Stop-Look 1 "no resource GUID of $World.ent in $meta" }
    $hash = Get-BBWorldHash $Addon $World
    $lab = "${When}_$Name"
    $a = @('-World', "{$($m.Groups[1].Value)}$World.ent", '-AddonsDir', $AddonsRoot, '-Addons', (Get-BBAddonGuid $Addon),
        '-Viewpoints', $Viewpoints, '-Label', $lab, '-OutDir', $runDir, '-Look', '-LookSettleSeconds', $SettleSeconds)
    if ($cfg.PSObject.Properties['shots'] -and $cfg.shots.bench_addons) { $a += @('-BenchAddonsDir', $cfg.shots.bench_addons) }
    $rc = Invoke-Script $MeasureWorld $a (Join-Path $runDir "$lab.log")
    $dir = Join-Path $runDir "${lab}_shots"
    $want = @((Get-Content -LiteralPath $Viewpoints -Raw | ConvertFrom-Json).viewpoints).Count
    $got = @(Get-ChildItem -LiteralPath $dir -Filter *.png -ErrorAction SilentlyContinue).Count
    if ($rc -ne 0 -or $got -ne $want) { Stop-Look 1 "the $When pictures of ${Name}: exit $rc, $got of $want pictures; log: $(Join-Path $runDir "$lab.log")" }
    [pscustomobject]@{ shots = $dir; world_hash = $hash; key = (Get-ShotKey $Viewpoints) }
}

# ---------------------------------------------------------------------------
$oldPyPath = $env:PYTHONPATH
try {
$env:PYTHONPATH = Join-Path $repo 'src'
if (-not $DryRun) { New-Item -ItemType Directory -Force $runDir | Out-Null }
foreach ($n in $names) {
    $results[$n] = [pscustomobject]@{ tile = $n; bundle = $null; bundle_need = $null; new_flags = @(); change = $null; did = 'nothing'
        before = $null; after = $null; preview = $null }
}

Step "bundles: $($names -join ', ')"
$t = Get-Date
if ($Bundle) {
    $results[$names[0]].bundle = (Resolve-Path -LiteralPath $Bundle).Path
    $results[$names[0]].bundle_need = 'given'
    Write-Host "  $($names[0]): $Bundle"
} else {
    $ej = if ($DryRun) { Join-Path ([IO.Path]::GetTempPath()) "bb_look_$PID.json" } else { Join-Path $runDir 'bundles.json' }
    $a = @('-m', 'biome_brain.looktiles', '--tiles-file', $TilesFile, 'ensure') + $names + @('--json', $ej)
    if ($FreshBundle) { $a += '--fresh' }
    if ($DryRun) { $a += '--plan' }
    & $Python @a | Out-Host
    $rc = $LASTEXITCODE
    if (-not (Test-Path -LiteralPath $ej)) { Stop-Look 1 "the bundle step failed (exit $rc)" }
    $e = Get-Content -LiteralPath $ej -Raw | ConvertFrom-Json
    if ($DryRun) { Remove-Item -LiteralPath $ej -Force }
    foreach ($n in $names) {
        $r = $e.tiles.$n
        if ($r.rc -ne 0) { Stop-Look 1 "the bundle of $n failed (exit $($r.rc)); log: $($r.log). Nothing was changed in any world." }
        $results[$n].bundle = $r.bundle; $results[$n].bundle_need = $r.need
    }
    if ($rc -ne 0) { Stop-Look 1 "the bundle step failed (exit $rc)" }
}
Lap 'bundle' $t

if (-not $DryRun) {
    Step 'preview against the bundles the worlds were built from'
    $t = Get-Date
    $stop = @()
    foreach ($n in $names) {
        $r = $results[$n]; $addon = Join-Path $AddonsRoot "look $n"
        $vp = Join-Path $runDir "viewpoints_$n.json"
        & $Python -m biome_brain.looktiles --tiles-file $TilesFile viewpoints $n --frame tile --out $vp | Out-Null
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $vp)) { Stop-Look 1 "no viewpoints of $n" }
        $out = Join-Path $runDir "preview_$n"
        $a = @('-m', 'biome_brain.cli', 'preview', $r.bundle, '--out', $out, '--viewpoints', $vp)
        $src = if (Test-Path -LiteralPath $addon) { Get-BBSourceCopy $addon $r.bundle } else { $null }
        if ($src) { $a += @('--against', $src, '--against-addon', $addon) }
        & $Python @a | Out-Host
        if ($LASTEXITCODE -ne 0) { Stop-Look 1 "the preview of $n failed (exit $LASTEXITCODE)" }
        $r.preview = Join-Path $out 'preview.json'
        $pj = Get-Content -LiteralPath $r.preview -Raw | ConvertFrom-Json
        $r.new_flags = @($pj.zones | ForEach-Object { $_.new_flags } | Where-Object { $_ })
        foreach ($f in $r.new_flags) { $stop += "${n}: $($f.title): $($f.before) -> $($f.value) $($f.unit) (limit $($f.threshold))" }
    }
    Lap 'preview' $t
    if ($stop.Count) {
        Write-Host 'new or worse in the preview:'
        $stop | ForEach-Object { Write-Host "  $_" }
        if (-not $Force) { Stop-Look 3 "stopped before any Workbench or game time: look at $runDir (preview_<tile>/*_flags, *_before_after_changed), or run again with -Force. No world was changed." }
        Write-Host '  going on (-Force)'
    }
    if ($NoGame) { Save-Result 0; Step "done (no game): $runDir"; exit 0 }
}

foreach ($n in $names) {
    $r = $results[$n]; $addon = Join-Path $AddonsRoot "look $n"; $world = "look$n"
    Step "what changes in world $world"
    if ($DryRun -and $r.bundle_need -notin 'none', 'given') {
        Write-Host "  the bundle is built first ($($r.bundle_need)); what it changes is known after that"; continue
    }
    $c = Get-BBWorldChange $r.bundle $addon $world $repo
    $build = @($c.Build)
    if ($Rebuild) { $build += 'asked for (-Rebuild)' }
    if ($c.Objects.Count -and -not $FastObjects -and -not $build.Count) { $build += "objects ($($c.Objects -join ', '))" }
    $how = if ($build.Count) { 'build' } elseif ($c.Paint.Count -and $c.Objects.Count) { 'repaint+objects' } elseif ($c.Paint.Count) { 'repaint' } elseif ($c.Objects.Count) { 'objects' } else { 'nothing' }
    $r.change = [pscustomobject]@{ build = $build; paint = $c.Paint; objects = $c.Objects }
    foreach ($k in 'build', 'paint', 'objects') { foreach ($x in @($r.change.$k)) { if ($x) { Write-Host "  ${k}: $x" } } }
    Write-Host "  -> $(switch ($how) { 'build' { 'fresh build of the tile world' } 'repaint' { 'repaint (files only)' } 'objects' { 'object update' } 'repaint+objects' { 'repaint, then object update' } default { 'nothing to write' } })"
    if ($DryRun) { continue }

    $state = Read-State $n
    $vp = Join-Path $runDir "viewpoints_$n.json"
    $worldOk = -not (Get-BBWorldProblem $addon $world) -and -not (Test-Path -LiteralPath (Get-BBMarkerPath $addon $world))
    if ($shoot) {
        $key = Get-ShotKey $vp
        if ($state.before -and $state.before.key -ne $key) { $state.before = $null }      # other views than now
    }
    # the pictures of the world as it is now
    $current = $null
    if ($shoot -and $worldOk -and $state.last -and $state.last.key -eq $key -and $state.last.world_hash -eq (Get-BBWorldHash $addon $world)) { $current = $state.last }

    if ($how -ne 'nothing') {
        if ($shoot -and -not $state.before) {
            # an earlier round that changed the world but got no after pictures
            # left its before ones in the state: those stay the before
            if ($current) { $state.before = $current }
            elseif ($worldOk) {
                $t = Get-Date
                Step "before pictures of $n"
                $state.before = Invoke-Shots $n 'before' $addon $world $vp
                Lap "before_$n" $t
            } elseif ($state.last) { Write-Host '  before: the last pictures taken (that world is gone)'; $state.before = $state.last }
        }
        Write-State $n $state
        $t = Get-Date
        if ($how -eq 'build') {
            Step "building world $world"
            Invoke-LockedStep "the build of $world" (Join-Path $StepsDir 'Build-LookTile.ps1') @('-Tile', $n, '-Bundle', $r.bundle,
                '-AddonsRoot', $AddonsRoot, '-Python', $Python, '-Label', $Label, '-Fresh') (Join-Path $runDir "build_$n.log")
        } else {
            if ($how -like 'repaint*') {
                Step "repainting $world"
                Invoke-LockedStep "the repaint of $world" (Join-Path $StepsDir 'Update-GroundPaint.ps1') @('-Bundle', $r.bundle,
                    '-AddonDir', $addon, '-World', $world) (Join-Path $runDir "repaint_$n.log")
            }
            if ($how -like '*objects') {
                Step "updating the objects of $world"
                Invoke-LockedStep "the object update of $world" (Join-Path $StepsDir 'Update-Objects.ps1') @('-Bundle', $r.bundle,
                    '-AddonDir', $addon, '-World', $world) (Join-Path $runDir "objects_$n.log")
            }
        }
        Lap "world_$n" $t
        $r.did = $how
        $left = Get-BBWorldChange $r.bundle $addon $world $repo
        $still = @($left.Build) + @($left.Paint) + @($left.Objects)
        if ($still.Count) { Stop-Look 1 "$world still differs from its bundle after the $($how): $($still -join ', ')" }
        $current = $null
    }
    if (-not $shoot) { continue }
    if ($current) { Write-Host '  the last pictures still show this world: none taken' }
    else {
        $t = Get-Date
        Step "after pictures of $n"
        $current = Invoke-Shots $n 'after' $addon $world $vp
        Lap "after_$n" $t
    }
    if ($state.before) { $r.before = $state.before.shots }
    $r.after = $current.shots
    $state.last = $current; $state.before = $null
    Write-State $n $state
}
if ($DryRun) { Step 'dry run: nothing was written'; exit 0 }

if ($shoot) {
    Step 'one sheet'
    $t = Get-Date
    $sheet = Join-Path $runDir 'sheet.jpg'
    $a = @('-m', 'biome_brain.looksheet', $sheet, '--json', (Join-Path $runDir 'sheet.json'))
    foreach ($n in $names) { $a += @('--tile', $n, $(if ($results[$n].before) { $results[$n].before } else { '-' }), $results[$n].after) }
    & $Python @a | Out-Host
    if ($LASTEXITCODE -ne 0) { $sheet = $null; Stop-Look 1 'the sheet failed' }
    Lap 'sheet' $t
    Write-Host "sheet: $sheet"
}
Save-Result 0
Step ("done in {0:n0} s: {1}" -f $seconds['total'], (($results.Values | ForEach-Object { "$($_.tile) $($_.did)" }) -join ', '))
exit 0
} finally { $env:PYTHONPATH = $oldPyPath }
