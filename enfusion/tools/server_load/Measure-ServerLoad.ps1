<#
.SYNOPSIS
What an Arma Reforger multiplayer server pays for one world: start-up time,
memory, server frame time idle, and the same with one local client joined.

.DESCRIPTION
Starts a server on one world and samples it once a second, then (with
-Client) starts one local client that joins it. Two runs on two worlds that
differ only in their object count give the cost per placed object (see
server_log.py compare).

Server, in this order of preference (-Mode Auto):
  Dedicated  ArmaReforgerServer.exe (-ServerExe). NOT installed on this PC:
             it is the free Steam tool "Arma Reforger Server" (app 1874900,
             SteamCMD anonymous login, no account or key). This script never
             downloads it.
  Listen     the installed game's diag exe started with -server <world>
             ("Starting local multiplayer server using command line args").
             It renders one small window as well, so its frame time and memory
             include a little rendering. That is the nearest thing to a
             dedicated server on this PC without a download.

The client is the same diag exe with -client <127.0.0.1:port> and
-username (a developer parameter of the diag exe that lets several local
clients join one server). No account, key or password is used. The server
gets -noBackend (no backend, no server browser entry) and binds to
127.0.0.1 unless -AllowBackend / -NoBind.

Safety: the script refuses to start while any ArmaReforger* process
(game or Workbench) runs, takes the Biome Brain build lock (exit code 75 when
another build runs), opens addons read only (the game reads them; nothing is
written into an addon folder: profiles go under -OutDir), and stops only the
processes it started. Crash reports are cancelled (-disableCrashReport).

-DryRun checks everything and prints the command lines without starting
anything.

.EXAMPLE
# dry check on the Point Sur test world
.\Measure-ServerLoad.ps1 -AddonDir "C:\Users\baile\BiomeBrain\addons\point sur test" -Label pst_idle -DryRun

.EXAMPLE
# idle server, then one client, on the test world
.\Measure-ServerLoad.ps1 -AddonDir "C:\Users\baile\BiomeBrain\addons\point sur test" -Label pst_a -Client

.EXAMPLE
# the game's own Everon as the yardstick (no addon)
.\Measure-ServerLoad.ps1 -World "worlds/Eden/Eden.ent" -Label everon -Client

.EXAMPLE
# fake connections (diag exe only): replication load without real clients
.\Measure-ServerLoad.ps1 -AddonDir "C:\Users\baile\BiomeBrain\addons\point sur test" -Label pst_vc16 -VirtualConnections 16
#>
[CmdletBinding()]
param(
    [string]$AddonDir = '',
    [string]$World = '',
    [string[]]$AddonsDir = @(),
    [string[]]$Addons = @(),
    [Parameter(Mandatory = $true)][string]$Label,
    [string]$OutDir = 'C:\Users\baile\BiomeBrain\bench\night\server\runs',
    [ValidateSet('Auto', 'Listen', 'Dedicated')][string]$Mode = 'Auto',
    [string]$GameExe = 'C:\Program Files (x86)\Steam\steamapps\common\Arma Reforger\ArmaReforgerSteamDiag.exe',
    [string]$ServerExe = 'C:\Program Files (x86)\Steam\steamapps\common\Arma Reforger Server\ArmaReforgerServer.exe',
    [string]$Python = 'C:\Users\baile\BiomeBrain\venv\Scripts\python.exe',
    [int]$Port = 2001,
    [int]$MaxFps = 60,
    [int]$SettleSeconds = 60,
    [int]$IdleSeconds = 180,
    [switch]$Client,
    [int]$ClientSeconds = 180,
    [int]$ClientJoinTimeoutSeconds = 600,
    [int]$ClientMaxFps = 30,
    [string]$ClientConnect = '',
    [string[]]$ClientArgs = @(),
    [int]$VirtualConnections = 0,
    [int]$Width = 640,
    [int]$Height = 360,
    [int]$LoadTimeoutSeconds = 900,
    [int]$TimeoutSeconds = 3600,
    [double]$MaxMemoryPercent = 80,
    [switch]$AllowBackend,
    [switch]$NoBind,
    [switch]$NoLock,
    [string[]]$ExtraArgs = @(),
    [switch]$DryRun
)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$logTool = Join-Path $here 'server_log.py'

function Quote-Arg([string]$a) {
    if ($a -eq '') { return '""' }
    if ($a -match '[\s"]') { return '"' + ($a -replace '"', '\"') + '"' }
    return $a
}
function Get-SystemMemory {
    $os = Get-CimInstance Win32_OperatingSystem
    $total = [double]$os.TotalVisibleMemorySize * 1KB
    $free = [double]$os.FreePhysicalMemory * 1KB
    [pscustomobject]@{ TotalGB = [math]::Round($total / 1GB, 2); UsedPercent = [math]::Round(100 * (1 - $free / $total), 1) }
}
function Find-ConsoleLog([string]$profileDir) {
    $f = Get-ChildItem -Path (Join-Path $profileDir 'logs') -Filter console.log -Recurse -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($f) { return $f.FullName }
    return $null
}
function Read-NewText([string]$path, [ref]$offset) {
    if (-not $path -or -not (Test-Path -LiteralPath $path)) { return '' }
    $fs = [System.IO.File]::Open($path, 'Open', 'Read', 'ReadWrite,Delete')
    try {
        if ($fs.Length -le $offset.Value) { return '' }
        [void]$fs.Seek($offset.Value, 'Begin')
        $buf = New-Object byte[] ($fs.Length - $offset.Value)
        $read = $fs.Read($buf, 0, $buf.Length)
        $offset.Value += $read
        return [System.Text.Encoding]::UTF8.GetString($buf, 0, $read)
    }
    finally { $fs.Dispose() }
}
function New-ScratchProfile([string]$dir) {
    if (Test-Path -LiteralPath $dir) {
        # only ever delete a folder this script made
        if (-not (Test-Path -LiteralPath (Join-Path $dir 'bbserverload.marker'))) { throw "Refusing to replace $dir : it was not made by Measure-ServerLoad.ps1" }
        Remove-Item -LiteralPath $dir -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Set-Content -LiteralPath (Join-Path $dir 'bbserverload.marker') -Value 'scratch profile made by Measure-ServerLoad.ps1' -Encoding ascii
}

# ---------------------------------------------------------------------------------------------
# inputs

if ($Label -notmatch '^[A-Za-z0-9_.-]+$') { throw "Label may only hold letters, digits, '_', '-' and '.': $Label" }
$problems = New-Object System.Collections.Generic.List[string]
$notes = New-Object System.Collections.Generic.List[string]

$addonDirs = @($AddonsDir | ForEach-Object { $_ -split ',' } | Where-Object { $_ } | ForEach-Object { [System.IO.Path]::GetFullPath($_) })
$addonIds = @($Addons | ForEach-Object { $_ -split ',' } | Where-Object { $_ })
if ($AddonDir) {
    $AddonDir = [System.IO.Path]::GetFullPath($AddonDir)
    $gproj = Join-Path $AddonDir 'addon.gproj'
    if (-not (Test-Path -LiteralPath $gproj)) { throw "no addon.gproj in $AddonDir" }
    $gtext = [System.IO.File]::ReadAllText($gproj)
    if ($gtext -notmatch '(?m)^\s*ID\s+"([^"]+)"') { throw "no ID in $gproj" }
    $addonIds += $Matches[1]
    $addonDirs += (Split-Path -Parent $AddonDir)
    if (-not $World) {
        $ents = @(Get-ChildItem -LiteralPath $AddonDir -Filter *.ent -File)
        if ($ents.Count -ne 1) { throw "give -World: $AddonDir holds $($ents.Count) .ent files" }
        $World = $ents[0].Name
        $meta = $ents[0].FullName + '.meta'
        if (Test-Path -LiteralPath $meta) {
            $mtext = [System.IO.File]::ReadAllText($meta)
            if ($mtext -match 'Name\s+"(\{[0-9A-F]{16}\}[^"]+\.ent)"') { $World = $Matches[1] }
        }
    }
    $layers = Join-Path $AddonDir (([System.IO.Path]::GetFileNameWithoutExtension(($World -replace '^\{[0-9A-F]{16}\}', ''))) + '_Layers')
    if (-not (Test-Path -LiteralPath $layers)) { $notes.Add("no layer folder $layers next to the world") }
}
$addonDirs = @($addonDirs | Select-Object -Unique)
$addonIds = @($addonIds | Select-Object -Unique)
if (-not $World) { throw 'give -World or -AddonDir' }

if ($Mode -eq 'Auto') { if (Test-Path -LiteralPath $ServerExe) { $Mode = 'Dedicated' } else { $Mode = 'Listen' } }
if ($Mode -eq 'Dedicated' -and -not (Test-Path -LiteralPath $ServerExe)) { $problems.Add("dedicated server exe not found: $ServerExe (Steam tool 'Arma Reforger Server', app 1874900; not installed here, and this script downloads nothing)") }
if (-not (Test-Path -LiteralPath $GameExe)) { $problems.Add("game exe not found: $GameExe") }
if (-not (Test-Path -LiteralPath $Python)) { $problems.Add("python not found: $Python") }
if (-not (Test-Path -LiteralPath $logTool)) { $problems.Add("server_log.py not found next to this script") }
foreach ($d in $addonDirs) { if (-not (Test-Path -LiteralPath $d)) { $problems.Add("addons dir not found: $d") } }
if ($VirtualConnections -gt 0 -and $Mode -eq 'Dedicated') { $notes.Add('-rpl-vcons is a developer parameter: the retail dedicated server may ignore it') }
if ($VirtualConnections -gt 200) { $problems.Add('-VirtualConnections: the engine takes 0..200') }
if (-not $ClientConnect) { $ClientConnect = "127.0.0.1:$Port" }

$OutDir = [System.IO.Path]::GetFullPath($OutDir)
$runDir = Join-Path $OutDir $Label
$serverProfile = Join-Path $runDir 'server_profile'
$clientProfile = Join-Path $runDir 'client_profile'
$samplesPath = Join-Path $runDir 'samples.csv'
$manifestPath = Join-Path $runDir 'manifest.json'
$resultPath = Join-Path $runDir 'result.json'

# --- command lines
$common = @('-logStats', 1000, '-disableCrashReport', '-noThrow', '-nosound')
$addonArgs = @()
if ($addonDirs.Count -gt 0) { $addonArgs += @('-addonsDir', ($addonDirs -join ',')) }
if ($addonIds.Count -gt 0) { $addonArgs += @('-addons', ($addonIds -join ',')) }
$netArgs = @()
if (-not $AllowBackend) { $netArgs += '-noBackend' }
if (-not $NoBind) { $netArgs += @('-bindIP', '127.0.0.1', '-bindPort', $Port) }

if ($Mode -eq 'Dedicated') { $serverExePath = $ServerExe; $serverArgs = @() }
else {
    $serverExePath = $GameExe
    $serverArgs = @('-window', '-screenWidth', $Width, '-screenHeight', $Height, '-posX', 0, '-posY', 0, '-forceUpdate', '-noFocus')
}
$serverArgs += $common + @('-profile', $serverProfile) + $addonArgs + $netArgs + @('-server', $World)
if ($MaxFps -gt 0) { $serverArgs += @('-maxFPS', $MaxFps) }
if ($VirtualConnections -gt 0) { $serverArgs += @('-rpl-vcons', $VirtualConnections) }
$serverArgs += $ExtraArgs
$serverArgString = ($serverArgs | ForEach-Object { Quote-Arg ([string]$_) }) -join ' '
$serverCommand = (Quote-Arg $serverExePath) + ' ' + $serverArgString

$cliArgList = @('-window', '-screenWidth', $Width, '-screenHeight', $Height, '-posX', ($Width + 20), '-posY', 0, '-forceUpdate', '-noFocus') +
    $common + @('-profile', $clientProfile) + $addonArgs + @('-noBackend', '-client', $ClientConnect, '-username', 'BBLoadPeer1')
if ($ClientMaxFps -gt 0) { $cliArgList += @('-maxFPS', $ClientMaxFps) }
$cliArgList += $ClientArgs
$clientArgString = ($cliArgList | ForEach-Object { Quote-Arg ([string]$_) }) -join ' '
$clientCommand = (Quote-Arg $GameExe) + ' ' + $clientArgString

# --- state of the PC
$arma = @(Get-Process -Name 'ArmaReforger*' -ErrorAction SilentlyContinue | ForEach-Object { "$($_.ProcessName) pid $($_.Id)" })
$mem = Get-SystemMemory
$portBusy = @()
try { $portBusy = @(Get-NetUDPEndpoint -LocalPort $Port -ErrorAction SilentlyContinue) } catch { }
. (Join-Path (Split-Path -Parent $here) 'RunLock.ps1')
$lockBusy = $false
try { $lockBusy = [bool](Test-BBBusy) } catch { $notes.Add("could not read the build lock: $($_.Exception.Message)") }

Write-Host "== Measure-ServerLoad $Label ($Mode)"
Write-Host "   world:   $World"
Write-Host "   addons:  $($addonIds -join ',')  from  $($addonDirs -join ',')"
Write-Host "   server:  $serverCommand"
if ($Client) { Write-Host "   client:  $clientCommand" }
Write-Host ("   phases:  load (<= {0} s), settle {1} s, idle {2} s{3}" -f $LoadTimeoutSeconds, $SettleSeconds, $IdleSeconds, $(if ($Client) { ", client join (<= $ClientJoinTimeoutSeconds s), settle $SettleSeconds s, client $ClientSeconds s" } else { '' }))
Write-Host ("   PC:      {0}% of {1} GB RAM in use (limit {2}%); Arma processes: {3}; build lock busy: {4}; UDP {5} in use: {6}" -f $mem.UsedPercent, $mem.TotalGB, $MaxMemoryPercent, $(if ($arma) { $arma -join ', ' } else { 'none' }), $lockBusy, $Port, [bool]$portBusy.Count)
foreach ($n in $notes) { Write-Host "   note: $n" }
foreach ($p in $problems) { Write-Host "   PROBLEM: $p" }

if ($DryRun) {
    $ready = ($problems.Count -eq 0)
    $why = @()
    if ($arma) { $why += 'an Arma Reforger process runs (game and Workbench are single): the real run would refuse now' }
    if ($lockBusy) { $why += 'another build holds the lock: the real run would exit 75 now' }
    if ($portBusy.Count) { $why += "UDP port $Port is in use: pass -Port" }
    if ($mem.UsedPercent -gt $MaxMemoryPercent - 15) { $why += "memory use $($mem.UsedPercent)% leaves less than 15% below the limit" }
    foreach ($w in $why) { Write-Host "   would wait: $w" }
    Write-Host ("== dry run: {0}" -f $(if ($ready) { 'inputs OK, nothing started' } else { 'inputs NOT OK, nothing started' }))
    if ($ready) { exit 0 } else { exit 2 }
}
if ($problems.Count -gt 0) { exit 2 }
if ($arma) { Write-Host "!! not starting: $($arma -join ', ') runs. The game and Workbench are single on this PC; wait and run again."; exit 75 }
if ($portBusy.Count) { Write-Host "!! not starting: UDP port $Port is in use; pass -Port"; exit 2 }
if ($mem.UsedPercent -gt $MaxMemoryPercent - 15) { Write-Host "!! not starting: $($mem.UsedPercent)% of RAM in use (limit $MaxMemoryPercent% while running)"; exit 75 }

# ---------------------------------------------------------------------------------------------
# run

$bbRun = $null; $bbRc = -1
$serverProc = $null; $clientProc = $null
$samples = New-Object System.Collections.Generic.List[object]
$abortReason = $null
$status = 'unknown'
$ph = [ordered]@{}
try {
    if (-not $NoLock) {
        $bbRun = Enter-BBRunLock -Kind 'server_load' -Label "Server load: $Label" -ScriptPath $PSCommandPath -Arguments $PSBoundParameters -Fields @{ out_dir = $runDir; addon = $AddonDir; world = $World }
        if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }
    }
    New-Item -ItemType Directory -Force -Path $runDir | Out-Null
    New-ScratchProfile $serverProfile
    if ($Client) { New-ScratchProfile $clientProfile }

    $cpuCount = [Environment]::ProcessorCount
    $serverProc = Start-Process -FilePath $serverExePath -ArgumentList $serverArgString -WorkingDirectory (Split-Path -Parent $serverExePath) -PassThru
    $t0 = $serverProc.StartTime
    Write-Host "   server pid $($serverProc.Id) started $($t0.ToString('HH:mm:ss.fff'))"
    $serverLog = $null; $serverOff = 0L; $clientLog = $null; $clientOff = 0L
    $lastCpu = @{}; $lastAt = $null; $lastTotalCpu = $null
    $phase = 'load'; $phaseAt = 0.0
    $lastPlayers = 0; $basePlayers = $null

    while ($true) {
        $loopStart = Get-Date
        $serverProc.Refresh()
        if ($serverProc.HasExited) { $abortReason = "server exited by itself (code $($serverProc.ExitCode)) in phase $phase"; break }
        $now = Get-Date
        $t = ($now - $t0).TotalSeconds
        $sys = Get-SystemMemory
        # CPU: this process, the client, and everything else
        $allCpu = 0.0
        foreach ($p in (Get-Process -ErrorAction SilentlyContinue)) { try { $allCpu += $p.TotalProcessorTime.TotalSeconds } catch { } }
        $srvCpu = $serverProc.TotalProcessorTime.TotalSeconds
        $cliCpu = 0.0
        if ($clientProc) { $clientProc.Refresh(); if (-not $clientProc.HasExited) { $cliCpu = $clientProc.TotalProcessorTime.TotalSeconds } }
        $row = [ordered]@{ t_s = [math]::Round($t, 1); phase = $phase
            server_private_mb = [math]::Round($serverProc.PrivateMemorySize64 / 1MB, 1); server_ws_mb = [math]::Round($serverProc.WorkingSet64 / 1MB, 1)
            server_threads = $serverProc.Threads.Count; server_cpu_pct = $null
            client_private_mb = $null; client_cpu_pct = $null; others_cpu_pct = $null; system_used_pct = $sys.UsedPercent }
        if ($clientProc -and -not $clientProc.HasExited) { $row.client_private_mb = [math]::Round($clientProc.PrivateMemorySize64 / 1MB, 1) }
        if ($lastAt) {
            $dt = ($now - $lastAt).TotalSeconds * $cpuCount
            $row.server_cpu_pct = [math]::Round(100 * ($srvCpu - $lastCpu.s) / $dt, 1)
            if ($clientProc) { $row.client_cpu_pct = [math]::Round(100 * ($cliCpu - $lastCpu.c) / $dt, 1) }
            $row.others_cpu_pct = [math]::Round([math]::Max(0, 100 * (($allCpu - $lastTotalCpu) - ($srvCpu - $lastCpu.s) - ($cliCpu - $lastCpu.c)) / $dt), 1)
        }
        $lastCpu = @{ s = $srvCpu; c = $cliCpu }; $lastAt = $now; $lastTotalCpu = $allCpu
        $samples.Add([pscustomobject]$row)

        # --- logs
        if (-not $serverLog) { $serverLog = Find-ConsoleLog $serverProfile }
        foreach ($line in ((Read-NewText $serverLog ([ref]$serverOff)) -split "`n")) {
            if ($line -match 'Game::LoadEntities took' -and -not $ph.Contains('loaded_s')) { $ph['loaded_s'] = [math]::Round($t, 1); Write-Host ("   {0,6:N0} s  world loaded" -f $t) }
            elseif ($line -match 'Starting RPL server, listening on address (\S+)') { Write-Host ("   {0,6:N0} s  RPL server listening on {1}" -f $t, $Matches[1]) }
            elseif ($line -match 'FPS: ([\d.]+), frame time \(avg: ([\d.]+) ms.*Mem: (\d+) kB, Player: (\d+)') {
                $lastPlayers = [int]$Matches[4]
                if ([int]$t % 30 -eq 0) { Write-Host ("   {0,6:N0} s  [{1}] server {2} fps, {3} ms, {4:N0} MB, players {5}" -f $t, $phase, $Matches[1], $Matches[2], ([double]$Matches[3] / 1024), $lastPlayers) }
            }
            elseif ($line -match 'JIP_ERROR|inconsistent item table|Unable to start replication') { Write-Host "   server: $($line.Trim())" }
        }
        if ($clientProc) {
            if (-not $clientLog) { $clientLog = Find-ConsoleLog $clientProfile }
            foreach ($line in ((Read-NewText $clientLog ([ref]$clientOff)) -split "`n")) {
                if ($phase -eq 'join' -and $line -match 'Entered online game state') { $ph['joined_s'] = [math]::Round($t, 1); $ph['joined_by'] = 'client log: Entered online game state' }
                elseif ($line -match 'JIP_ERROR|inconsistent item table|Unable to connect|Connection process did not finish|RplRuntimeEvent: (Error|Disconnect)') { Write-Host "   client: $($line.Trim())" }
            }
        }

        # --- phases
        switch ($phase) {
            'load' {
                if ($ph.Contains('loaded_s')) { $phase = 'settle'; $phaseAt = $t }
                elseif ($t -gt $LoadTimeoutSeconds) { $abortReason = "world not loaded within $LoadTimeoutSeconds s" }
            }
            'settle' { if ($t - $phaseAt -ge $SettleSeconds) { $phase = 'idle'; $phaseAt = $t; $ph['idle_from_s'] = [math]::Round($t, 1); $basePlayers = $lastPlayers; Write-Host ("   {0,6:N0} s  idle window starts" -f $t) } }
            'idle' {
                if ($t - $phaseAt -ge $IdleSeconds) {
                    $ph['idle_to_s'] = [math]::Round($t, 1)
                    if (-not $Client) { $phase = 'done' }
                    else {
                        $clientProc = Start-Process -FilePath $GameExe -ArgumentList $clientArgString -WorkingDirectory (Split-Path -Parent $GameExe) -PassThru
                        $ph['join_start_s'] = [math]::Round($t, 1)
                        Write-Host ("   {0,6:N0} s  client pid {1} started" -f $t, $clientProc.Id)
                        $phase = 'join'; $phaseAt = $t
                    }
                }
            }
            'join' {
                if (-not $ph.Contains('joined_s') -and $null -ne $basePlayers -and $lastPlayers -gt $basePlayers) { $ph['joined_s'] = [math]::Round($t, 1); $ph['joined_by'] = 'server -logStats Player count rose' }
                if ($ph.Contains('joined_s')) { Write-Host ("   {0,6:N0} s  client joined ({1})" -f $t, $ph['joined_by']); $phase = 'client_settle'; $phaseAt = $t }
                elseif ($clientProc.HasExited) { $abortReason = "client exited (code $($clientProc.ExitCode)) before it joined" }
                elseif ($t - $phaseAt -gt $ClientJoinTimeoutSeconds) { $abortReason = "client did not join within $ClientJoinTimeoutSeconds s" }
            }
            'client_settle' { if ($t - $phaseAt -ge $SettleSeconds) { $phase = 'client'; $phaseAt = $t; $ph['client_from_s'] = [math]::Round($t, 1) } }
            'client' {
                if ($clientProc.HasExited) { $ph['client_to_s'] = [math]::Round($t, 1); $abortReason = "client exited (code $($clientProc.ExitCode)) while measured" }
                elseif ($t - $phaseAt -ge $ClientSeconds) { $ph['client_to_s'] = [math]::Round($t, 1); $phase = 'done' }
            }
        }
        if ($phase -eq 'done' -or $abortReason) { break }
        if ($t -gt $TimeoutSeconds) { $abortReason = "timeout after $TimeoutSeconds s"; break }
        if ($sys.UsedPercent -gt $MaxMemoryPercent) { $abortReason = "system memory use $($sys.UsedPercent)% went over $MaxMemoryPercent%"; break }

        $spent = ((Get-Date) - $loopStart).TotalMilliseconds
        if ($spent -lt 1000) { Start-Sleep -Milliseconds ([int](1000 - $spent)) }
    }
    if ($abortReason) { $status = 'aborted'; Write-Host "   $abortReason" } else { $status = 'ok' }
    $bbRc = $(if ($status -eq 'ok') { 0 } else { 1 })
}
catch { $bbRc = 1; $status = 'failed'; $abortReason = "script error: $($_.Exception.Message)"; Write-Host "!! $abortReason" }
finally {
    # the processes started above are the only ones ever stopped here
    foreach ($p in @($clientProc, $serverProc)) {
        if ($p) {
            $p.Refresh()
            if (-not $p.HasExited) {
                Write-Host "   stopping pid $($p.Id)"
                try { Stop-Process -Id $p.Id -Force -ErrorAction Stop } catch { Write-Warning "could not stop pid $($p.Id): $_" }
                [void]$p.WaitForExit(15000)
            }
        }
    }
    Exit-BBRunLock $bbRun $bbRc
}

# ---------------------------------------------------------------------------------------------
# result

$samples | Export-Csv -LiteralPath $samplesPath -NoTypeInformation -Encoding UTF8
if (-not $serverLog) { $serverLog = Find-ConsoleLog $serverProfile }
if ($Client -and -not $clientLog) { $clientLog = Find-ConsoleLog $clientProfile }
$manifest = [ordered]@{
    label = $Label; status = $status; abort_reason = $abortReason; mode = $Mode; world = $World
    addons = $addonIds; addons_dir = $addonDirs; addon_dir = $AddonDir
    server_command = $serverCommand; client_command = $(if ($Client) { $clientCommand } else { $null })
    date = $(if ($serverProc) { $serverProc.StartTime.ToString('yyyy-MM-dd HH:mm:ss') } else { $null })
    server_start_clock = $(if ($serverProc) { $serverProc.StartTime.ToString('HH:mm:ss.fff') } else { $null })
    max_fps = $MaxFps; virtual_connections = $VirtualConnections
    server_log = $serverLog; client_log = $clientLog; samples_csv = $samplesPath
    phases = $ph
    machine = [ordered]@{ cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name.Trim(); ram_gb = $mem.TotalGB; logical_cpus = [Environment]::ProcessorCount }
    conditions = [ordered]@{ memory_used_pct_before = $mem.UsedPercent; settle_s = $SettleSeconds; idle_s = $IdleSeconds; client_s = $ClientSeconds; window = "${Width}x${Height}"; backend = [bool]$AllowBackend; bound_to_localhost = (-not $NoBind) }
    warnings = @($notes)
}
[System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding $false))
& $Python -I $logTool result $manifestPath --json $resultPath
Write-Host "== $status : $resultPath"
if ($status -ne 'ok') { exit 1 }
exit 0
