<#
.SYNOPSIS
  Start Arma Reforger Workbench on an addon, the way the Workbench launcher does.

.DESCRIPTION
  Workbench needs the game's addon folder on its search path, or it cannot find
  the Arma Reforger dependency ("Game addon '58D0FB3206B6F859' not found",
  "Missing Addon"). The launcher passes it; a bare -gproj launch does not.

  Only one Workbench should run at a time: the NET API (127.0.0.1:5775) belongs
  to whichever instance started first.

.EXAMPLE
  ./Start-Workbench.ps1 -Gproj ".../addons/point sur/addon.gproj"
#>
param(
    [Parameter(Mandatory)] [string] $Gproj,
    [string] $SteamCommon = 'C:\Program Files (x86)\Steam\steamapps\common',
    [string] $Module = 'WorldEditor',
    [switch] $Wait
)
$ErrorActionPreference = 'Stop'
$Gproj = (Resolve-Path $Gproj).Path
$game = Join-Path $SteamCommon 'Arma Reforger\addons'
$wbDir = Join-Path $SteamCommon 'Arma Reforger Tools\Workbench'
$exe = Get-ChildItem $wbDir -Filter 'ArmaReforgerWorkbench*.exe' | Sort-Object { $_.Name -notmatch 'Diag' } | Select-Object -First 1
if (-not $exe) { throw "No ArmaReforgerWorkbench*.exe in $wbDir" }
if (-not (Test-Path (Join-Path $game 'data\ArmaReforger.gproj'))) { throw "Arma Reforger game data not found under $game" }

$running = Get-Process | Where-Object { $_.ProcessName -like 'ArmaReforgerWorkbench*' }
if ($running) { Write-Warning "Workbench is already running (pid $($running.Id -join ', ')); its NET API will stay with that instance." }

$dirs = @((Split-Path $Gproj -Parent), $game, (Join-Path $wbDir 'addons'), (Split-Path (Split-Path $Gproj -Parent) -Parent)) -join ','
$args = @('-gproj', "`"$Gproj`"", '-addonsDir', "`"$dirs`"", "-wbModule=$Module")
Write-Host "$($exe.FullName) $($args -join ' ')"
$p = Start-Process $exe.FullName -ArgumentList $args -WorkingDirectory $wbDir -PassThru
if ($Wait) {
    # wait until the NET API answers
    $deadline = (Get-Date).AddMinutes(5)
    while ((Get-Date) -lt $deadline -and -not $p.HasExited) {
        try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', 5775); $c.Close(); Write-Host 'NET API is up'; break } catch { Start-Sleep -Seconds 2 }
    }
    if ($p.HasExited) { throw "Workbench exited (code $($p.ExitCode)); see its log under My Games/ArmaReforgerWorkbench/logs" }
}
$p
