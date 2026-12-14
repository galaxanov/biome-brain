<#
.SYNOPSIS
  Measure which way the open-sea swell runs in the world that is open in Workbench.

.DESCRIPTION
  Samples the wave heights of a square of open sea many times over the NET API
  (BB_OceanProbe), saves them as JSON and has biome_brain.ocean work out the
  direction. Nothing in the world is changed. Put the square in deep water, away
  from land: -X0/-Z0 is its south-west corner, its side is Step x Count (512 m,
  one patch of the simulation). -Angle is the OceanWindAngle the world has now;
  with it the answer also names the angle conventions that fit.

.EXAMPLE
  ./Measure-OceanDirection.ps1 -X0 0 -Z0 3000 -Angle 315 -Out C:/temp/a315.json -Python C:/venv/Scripts/python.exe
#>
param(
    [int] $X0 = 0,
    [int] $Z0 = 0,
    [int] $Step = 16,
    [int] $Count = 32,
    [int] $Frames = 60,
    [int] $IntervalMs = 300,
    [double] $Angle = [double]::NaN,
    [Parameter(Mandatory)] [string] $Out,
    [string] $Python = 'python'
)
$ErrorActionPreference = 'Stop'
$wb = Join-Path $PSScriptRoot 'Invoke-Workbench.ps1'

# one reply of BB_OceanProbe -> its two clocks and its rows (mm)
function Read-OceanFrame([string] $Text) {
    $lines = @($Text -split "`n" | Where-Object { $_.Trim() })
    $clock = $lines[0].Trim() -split '\s+'
    $inv = [Globalization.CultureInfo]::InvariantCulture
    [pscustomobject]@{
        Ticks = [double]::Parse($clock[0], $inv); World = [double]::Parse($clock[1], $inv)
        Rows = @($lines | Select-Object -Skip 1 | ForEach-Object { , @($_.Trim() -split '\s+' | ForEach-Object { [int]$_ }) })
    }
}

$all = @()
foreach ($i in 1..$Frames) {
    $r = & $wb BB_OceanProbe @{ Grid = "$X0 $Z0 $Step $Count" }
    if ($r.ErrorCode -ne 'Ok') { throw "BB_OceanProbe failed: $($r.ErrorCode) $($r.Response)" }
    $res = ($r.Response | ConvertFrom-Json).Result
    if ($res -match '^(ERROR|no World Editor)') { throw $res }
    $all += Read-OceanFrame $res
    Start-Sleep -Milliseconds $IntervalMs
}
# the world's own clock when it runs (edit mode may hold it), else the PC's
$world = $all[-1].World -gt $all[0].World
$t0 = if ($world) { $all[0].World } else { $all[0].Ticks }
$sb = New-Object Text.StringBuilder
$inv = [Globalization.CultureInfo]::InvariantCulture
$a = if ([double]::IsNaN($Angle)) { 'null' } else { $Angle.ToString($inv) }
$times = @($all | ForEach-Object { ((($(if ($world) { $_.World } else { $_.Ticks })) - $t0) / 1000).ToString($inv) }) -join ','
[void]$sb.Append("{`"step`":$Step,`"angle`":$a,`"clock`":`"$(if ($world) { 'world' } else { 'pc' })`",`"times`":[$times],`"heights`":[")
$frameText = foreach ($f in $all) { '[' + (@($f.Rows | ForEach-Object { '[' + (@($_ | ForEach-Object { ($_ / 1000).ToString($inv) }) -join ',') + ']' }) -join ',') + ']' }
[void]$sb.Append(($frameText -join ',') + ']}')
[IO.File]::WriteAllText($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out), $sb.ToString())
Write-Host "$Frames frames saved to $Out"
$env:PYTHONPATH = Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'src'
& $Python -m biome_brain.ocean $Out
