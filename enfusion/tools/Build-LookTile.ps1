<#
.SYNOPSIS
  Builds the small Workbench world of one look tile (look_tiles.json) from its
  bundle: Build-EnfusionMap.ps1 into the addon "look <tile>", world look<tile>.

.DESCRIPTION
  A look tile is a 1,024 m square of the test map with its own bundle
  (python -m biome_brain.looktiles bundle <tile>) and its own world: one
  Workbench tile instead of 25, a few minutes instead of 25. The script

  - reads the tile from look_tiles.json (beside this script);
  - takes the tile's bundle (default <scratch>/<tile>/out/<profile>, or
    <scratch>/<tile>/bundle_m<margin>/<profile> when built with a margin; -Bundle to
    name another);
  - with -WaitFree, waits until the PC is free (no ArmaReforger* process
    running and `biome-brain status --json` not busy), checking every
    -PollMinutes, for up to -MaxWaitHours; without it, a busy PC is refused
    (exit 75, like the one-build rule);
  - builds into <AddonsRoot>/look <tile> (-Fresh deletes that addon first,
    else an addon that holds a world gets -Update); only addons named
    "look *" are ever deleted;
  - closes the Workbench it started when done (-KeepWorkbench to leave it);
  - writes the build log and a timing summary (seconds per "== step" line,
    from the log's own clock) into <scratch>/<tile>/world_<label>.log/.json,
    and the tile's viewpoints for Measure-World.ps1 in both frames:
    viewpoints_look_<tile>.json (tile world) and
    viewpoints_look_<tile>_map.json (the test map's world).

.EXAMPLE
  ./Build-LookTile.ps1 -Tile terrace -Fresh -WaitFree
#>
param(
    [Parameter(Mandatory)] [string] $Tile,
    [string] $Bundle,
    [string] $AddonsRoot = (Join-Path $env:USERPROFILE 'BiomeBrain\addons'),
    [string] $Python = (Join-Path $env:USERPROFILE 'BiomeBrain\venv\Scripts\python.exe'),
    [string] $Label = 'build',
    [switch] $Fresh,
    [switch] $WaitFree,
    [double] $PollMinutes = 3,
    [double] $MaxWaitHours = 8,
    [switch] $KeepWorkbench,
    [int] $TileSize = 1024
)
$ErrorActionPreference = 'Stop'
$tools = $PSScriptRoot
$repo = Split-Path (Split-Path $tools)
$cfg = Get-Content (Join-Path $tools 'look_tiles.json') -Raw | ConvertFrom-Json
$t = $cfg.tiles | Where-Object { $_.name -eq $Tile }
if (-not $t) { throw "no look tile '$Tile' in look_tiles.json (have: $(($cfg.tiles | % name) -join ', '))" }
$scratch = Join-Path $cfg.build.scratch $Tile
New-Item -ItemType Directory -Force $scratch | Out-Null
if (-not $Bundle) {
    $sub = if ([double]$cfg.build.margin_m -gt 0) { "bundle_m$([int]$cfg.build.margin_m)" } else { 'out' }
    $Bundle = Join-Path $scratch "$sub/$($cfg.build.profile_name)"
}
if (-not (Test-Path (Join-Path $Bundle 'heightmap.asc'))) { throw "no tile bundle at $Bundle (python -m biome_brain.looktiles bundle $Tile)" }
$addon = Join-Path $AddonsRoot "look $Tile"
$world = "look$Tile"

# viewpoints in both frames
$env:PYTHONPATH = Join-Path $repo 'src'
& $Python -m biome_brain.looktiles viewpoints $Tile --frame tile --out (Join-Path $scratch "viewpoints_look_$Tile.json")
& $Python -m biome_brain.looktiles viewpoints $Tile --frame map --out (Join-Path $scratch "viewpoints_look_${Tile}_map.json")

function Test-PcFree {
    if (Get-Process ArmaReforger* -ErrorAction SilentlyContinue) { return 'an ArmaReforger process runs' }
    $st = & $Python -m biome_brain.cli status --json 2>$null | Out-String | ConvertFrom-Json
    if ($st.busy) { return "busy: $($st.run.label)" }
    $null
}
$why = Test-PcFree
if ($why) {
    if (-not $WaitFree) { Write-Host "PC not free ($why): not started"; exit 75 }
    $until = (Get-Date).AddHours($MaxWaitHours)
    while ($why) {
        if ((Get-Date) -ge $until) { Write-Host "PC still not free after $MaxWaitHours h ($why)"; exit 75 }
        Write-Host ("{0:HH:mm} waiting: {1}" -f (Get-Date), $why)
        Start-Sleep -Seconds ([int]($PollMinutes * 60))
        $why = Test-PcFree
    }
}

$upd = @()
if ($Fresh -and (Test-Path $addon)) {
    if ((Split-Path $addon -Leaf) -notlike 'look *') { throw "refusing to delete $addon" }
    Remove-Item $addon -Recurse -Force -Confirm:$false
} elseif (Test-Path (Join-Path $addon "${world}_Layers")) { $upd = @('-Update') }

$log = Join-Path $scratch "world_$Label.log"
$t0 = Get-Date
$bmArgs = @('-ExecutionPolicy', 'Bypass', '-File', (Join-Path $tools 'Build-EnfusionMap.ps1'), '-Bundle', $Bundle,
    '-AddonDir', $addon, '-World', $world, '-Title', "look $Tile", '-TileSize', $TileSize) + $upd
# each output line stamped with the time, for the step timings
# (with 'Stop' the first error line of a failed build would end this script
# here, with Workbench left open and no summary)
$ErrorActionPreference = 'Continue'
& powershell @bmArgs 2>&1 | ForEach-Object { '{0:HH:mm:ss.f} {1}' -f (Get-Date), $_ } | Tee-Object -FilePath $log | Out-Null
$rc = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
$wall = ((Get-Date) - $t0).TotalSeconds
if (-not $KeepWorkbench) {
    # only the Workbench of this tile's addon, started by this build: never another one
    $gproj = Join-Path $addon 'addon.gproj'
    $mine = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'ArmaReforgerWorkbench%'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains("`"$gproj`"") -and $_.CreationDate -ge $t0 })
    foreach ($m in $mine) {
        foreach ($n in 1..4) {
            $p = Get-Process -Id $m.ProcessId -ErrorAction SilentlyContinue
            if (-not $p) { break }
            [void]$p.CloseMainWindow(); [void]$p.WaitForExit(20000)
        }
    }
}
# step timings from the stamped log: each "== step" until the next
$steps = @(); $prev = $null
foreach ($line in Get-Content $log) {
    if ($line -match '^(\d\d:\d\d:\d\d\.\d) == (.*)$') {
        $ts = [datetime]::ParseExact($Matches[1], 'HH:mm:ss.f', $null)
        if ($prev) { $prev.seconds = [math]::Round(($ts - $prev.at).TotalSeconds, 1); $steps += $prev }
        $prev = [pscustomobject]@{ step = $Matches[2].Trim(); at = $ts; seconds = $null }
    }
}
if ($prev) {
    $end = [datetime]::ParseExact((Get-Content $log -Tail 1).Substring(0, 10), 'HH:mm:ss.f', $null)
    $prev.seconds = [math]::Round(($end - $prev.at).TotalSeconds, 1); $steps += $prev
}
$size = (Get-ChildItem $addon -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
$sum = [pscustomobject]@{ tile = $Tile; addon = $addon; world = $world; bundle = $Bundle; rc = $rc
    wall_s = [math]::Round($wall, 1); addon_mb = [math]::Round($size / 1MB, 1)
    steps = @($steps | ForEach-Object { [pscustomobject]@{ step = $_.step; seconds = $_.seconds } }) }
$sum | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $scratch "world_$Label.json")
Write-Host ("look {0}: rc {1}, {2:n0} s, addon {3:n0} MB; log {4}" -f $Tile, $rc, $wall, ($size / 1MB), $log)
$steps | ForEach-Object { Write-Host ("  {0,7:n1} s  {1}" -f $_.seconds, $_.step) }
exit $rc
