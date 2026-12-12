# One Biome Brain build at a time on this PC, for the Workbench scripts
# (Build-EnfusionMap.ps1, Remove-BiomeBrainImport.ps1). Dot-source it. It is
# the PowerShell half of src/biome_brain/runlock.py: the same files, the same
# lock, the same records, so a build started here blocks `biome-brain run`
# (and the other way round) and shows in the GUI with its log.
#
# State folder: $env:BIOME_BRAIN_STATE_DIR, else ~/BiomeBrain/state. A value
# that is not a full path is taken from the home folder, never from the folder
# a command happens to run in (one PC, one lock).
#   build.lock          never written, never deleted. A lock on its byte 0
#                       (FileStream.Lock(0, 1)) means "a build is running".
#                       Windows drops it when the holder dies: it cannot go stale.
#   build.json          the holder's record, for display and Stop only
#   runs/<run_id>.json  the record plus ended, rc (null: not known), cancelled
#   logs/<run_id>.log   the run's output (here: a PowerShell transcript)
#   gui.lock, gui.json  the GUI server's own lock and address
# JSON is UTF-8 without a BOM; this file writes it in plain ASCII (\uXXXX).
#
# In a script:
#   $bbRun = $null; $bbRc = -1                # -1: cut short (Ctrl+C)
#   try {
#       $bbRun = Enter-BBRunLock -Kind ... -Label ... -ScriptPath $PSCommandPath -Arguments $PSBoundParameters
#       if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }
#       ...the work...
#       $bbRc = 0
#   } catch { $bbRc = 1; Write-Host "!! $($_.Exception.Message)"; throw }
#   finally { Exit-BBRunLock $bbRun $bbRc }
# Enter-BBRunLock gives $null when a calling script already holds the lock
# (Build-EnfusionMap.ps1 -Update runs Remove-BiomeBrainImport.ps1).
#
# Keep this file plain ASCII: PowerShell 5.1 reads a script with no BOM as ANSI.

function Get-BBStateDir {
    $userHome = $env:USERPROFILE
    if (-not $userHome) { $userHome = [Environment]::GetFolderPath('UserProfile') }
    $d = "$env:BIOME_BRAIN_STATE_DIR".Trim()
    if ($d) {
        # Not a full path: from the home folder, as runlock.py does, so every
        # command means the same folder whatever folder it runs in.
        if ($d -eq '~') { $d = $userHome }
        elseif ($d -match '^~[\\/]') { $d = Join-Path $userHome $d.Substring(2) }
        elseif ($d -match '^[\\/](?![\\/])') { $d = Join-Path ([IO.Path]::GetPathRoot($userHome)) $d.Substring(1) }
        elseif (-not [IO.Path]::IsPathRooted($d)) { $d = Join-Path $userHome $d }
        return [IO.Path]::GetFullPath($d)
    }
    # a test must never take (or wait on) the real lock of this PC
    if ($env:PYTEST_CURRENT_TEST) { throw 'tests must set BIOME_BRAIN_STATE_DIR (see tests/conftest.py)' }
    Join-Path $userHome 'BiomeBrain\state'
}

function Get-BBNow { [long][math]::Floor(([DateTime]::UtcNow - (New-Object DateTime 1970, 1, 1)).TotalSeconds) }

# A field of a record, whether it was read from a file or made here.
function Get-BBField($Rec, [string] $Name) {
    if ($null -eq $Rec) { return $null }
    if ($Rec -is [Collections.IDictionary]) { if ($Rec.Contains($Name)) { return $Rec[$Name] }; return $null }
    $p = $Rec.PSObject.Properties[$Name]
    if ($p) { return $p.Value }
    $null
}

# JSON text in plain ASCII, as Python's json.dumps(ensure_ascii=True) writes it.
function ConvertTo-BBJson($Value) {
    if ($null -eq $Value) { return 'null' }
    if ($Value -is [bool]) { if ($Value) { return 'true' }; return 'false' }
    if ($Value -is [string] -or $Value -is [char]) {
        $sb = New-Object Text.StringBuilder
        [void]$sb.Append('"')
        foreach ($c in ([string]$Value).ToCharArray()) {
            $n = [int]$c
            if ($n -eq 34) { [void]$sb.Append('\"') }
            elseif ($n -eq 92) { [void]$sb.Append('\\') }
            elseif ($n -eq 10) { [void]$sb.Append('\n') }
            elseif ($n -eq 13) { [void]$sb.Append('\r') }
            elseif ($n -eq 9) { [void]$sb.Append('\t') }
            elseif ($n -lt 32 -or $n -gt 126) { [void]$sb.Append('\u' + $n.ToString('x4')) }
            else { [void]$sb.Append($c) }
        }
        [void]$sb.Append('"')
        return $sb.ToString()
    }
    if ($Value -is [ValueType]) { return [Convert]::ToString($Value, [Globalization.CultureInfo]::InvariantCulture) }
    if ($Value -is [Collections.IDictionary]) {
        $parts = @(foreach ($k in @($Value.Keys)) { (ConvertTo-BBJson ([string]$k)) + ': ' + (ConvertTo-BBJson $Value[$k]) })
        return '{' + ($parts -join ', ') + '}'
    }
    if ($Value -is [Collections.IEnumerable]) {
        $parts = @(foreach ($v in $Value) { ConvertTo-BBJson $v })
        return '[' + ($parts -join ', ') + ']'
    }
    $parts = @(foreach ($p in $Value.PSObject.Properties) { (ConvertTo-BBJson $p.Name) + ': ' + (ConvertTo-BBJson $p.Value) })
    '{' + ($parts -join ', ') + '}'
}

# A record file, or $null when it is missing or not a JSON object. A file
# another program has open for a moment (a move in progress) is tried again.
function Read-BBJson([string] $Path) {
    for ($i = 0; $i -lt 10; $i++) {
        $text = $null
        try { $text = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) }
        catch {
            $e = $_.Exception.GetBaseException()
            if ($e -is [IO.FileNotFoundException] -or $e -is [IO.DirectoryNotFoundException]) { return $null }
            Start-Sleep -Milliseconds 50
            continue
        }
        try { $o = ConvertFrom-Json -InputObject $text } catch { return $null }
        if ($o -is [Management.Automation.PSCustomObject]) { return $o }
        return $null
    }
    $null
}

# Written beside the file and moved over it, so a reader never sees half a record.
# -OnlyNew: only if there is no such file yet. Then it answers $true (written)
# or $false (a file is there; it is left alone). File.Move never moves over a
# file, and it is one step for Windows: two writers cannot both win.
function Write-BBJson([string] $Path, $Obj, [switch] $OnlyNew) {
    $tmp = "$Path.$PID.tmp"
    [IO.File]::WriteAllText($tmp, (ConvertTo-BBJson $Obj), (New-Object Text.UTF8Encoding $false))
    $err = $null
    for ($i = 0; $i -lt 10; $i++) {
        try {
            if ($OnlyNew) {
                if ([IO.File]::Exists($Path)) { [IO.File]::Delete($tmp); return $false }
                [IO.File]::Move($tmp, $Path)
                return $true
            }
            if ([IO.File]::Exists($Path)) { [IO.File]::Replace($tmp, $Path, [NullString]::Value) }
            else { [IO.File]::Move($tmp, $Path) }
            return
        } catch { $err = $_; Start-Sleep -Milliseconds 50 }
    }
    try { [IO.File]::Delete($tmp) } catch { }
    throw $err
}

function Remove-BBFile([string] $Path) {
    for ($i = 0; $i -lt 10; $i++) {
        try { [IO.File]::Delete($Path); return } catch { Start-Sleep -Milliseconds 50 }
    }
}

# True if the lock is held (by any program, this one included). It only reads
# byte 0, which fails while that byte is locked, so it never gets in a
# starter's way.
function Test-BBLock([string] $Name = 'build') {
    $path = Join-Path (Get-BBStateDir) "$Name.lock"
    for ($i = 0; $i -lt 10; $i++) {
        $r = $null
        try { $r = New-Object IO.FileStream($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite) }
        catch {
            $e = $_.Exception.GetBaseException()
            if ($e -is [IO.FileNotFoundException] -or $e -is [IO.DirectoryNotFoundException]) { return $false }
            Start-Sleep -Milliseconds 50      # a scanner has it open for a moment
            continue
        }
        try { [void]$r.ReadByte(); return $false }
        catch { return $true }
        finally { $r.Dispose() }
    }
    $false
}

# The start time of a process as text (its creation FILETIME, the same number
# runlock.py reads): with the pid it names one process for good. $null: no
# such process. '': it is there but its start time cannot be read.
function Get-BBPidToken([int] $ProcessId = $PID) {
    if ($ProcessId -le 0) { return $null }
    $p = $null
    try { $p = [Diagnostics.Process]::GetProcessById($ProcessId) } catch { return $null }
    try { return $p.StartTime.ToFileTimeUtc().ToString() } catch { return '' } finally { $p.Dispose() }
}

function Read-BBSidecar {
    $rec = Read-BBJson (Join-Path (Get-BBStateDir) 'build.json')
    $rid = Get-BBField $rec 'run_id'
    if ($rid -is [string] -and $rid -cmatch '^[0-9a-f]{12}\z') { return $rec }
    $null
}

function Read-BBEnd($RunId) {
    if ($RunId -isnot [string] -or $RunId -cnotmatch '^[0-9a-f]{12}\z') { return $null }
    Read-BBJson (Join-Path (Join-Path (Get-BBStateDir) 'runs') "$RunId.json")
}

# Write a run's end record, unless it has one. A record that only says "ended,
# not known how" (rc null) gives way to one that knows, and is itself only
# written where there is no record: it cannot land on top of "stopped".
function Write-BBEnd($Rec, $Rc, [bool] $Cancelled = $false) {
    $out = [ordered]@{}
    if ($Rec -is [Collections.IDictionary]) { foreach ($k in @($Rec.Keys)) { $out[[string]$k] = $Rec[$k] } }
    elseif ($null -ne $Rec) { foreach ($p in $Rec.PSObject.Properties) { $out[$p.Name] = $p.Value } }
    $rid = Get-BBField $out 'run_id'
    if ($rid -isnot [string] -or $rid -cnotmatch '^[0-9a-f]{12}\z') { return $false }
    $cur = Read-BBEnd $rid
    if ($null -ne $cur) {
        $knows = ($null -ne (Get-BBField $cur 'rc')) -or [bool](Get-BBField $cur 'cancelled')
        if ($knows -or ($null -eq $Rc -and -not $Cancelled)) { return $false }
    }
    foreach ($k in 'ended', 'rc', 'cancelled') { if ($out.Contains($k)) { $out.Remove($k) } }
    $out['ended'] = Get-BBNow
    if ($null -eq $Rc) { $out['rc'] = $null } else { $out['rc'] = [int]$Rc }
    $out['cancelled'] = $Cancelled
    try {
        $runs = Join-Path (Get-BBStateDir) 'runs'
        [void][IO.Directory]::CreateDirectory($runs)
        if ($null -eq $Rc -and -not $Cancelled) { return [bool](Write-BBJson (Join-Path $runs "$rid.json") $out -OnlyNew) }
        Write-BBJson (Join-Path $runs "$rid.json") $out
    } catch { return $false }
    $true
}

# The lock is free but a build.json was left behind: its holder died (a normal
# end deletes build.json first). Write its end record with rc null, so History
# shows it.
function Close-BBDead {
    $rec = Read-BBSidecar                  # read first, then look at the lock
    if ($null -eq $rec -or (Test-BBLock 'build')) { return }
    if ($null -ne (Read-BBEnd (Get-BBField $rec 'run_id'))) { return }
    [void](Write-BBEnd $rec $null)
}

# @{ Busy; Run }. Busy with no Run: a build is just starting.
function Get-BBCurrent {
    if (-not (Test-BBLock 'build')) {
        try { Close-BBDead } catch { }
        return @{ Busy = $false; Run = $null }
    }
    $rec = Read-BBSidecar
    if ($null -eq $rec -or $null -ne (Read-BBEnd (Get-BBField $rec 'run_id'))) { return @{ Busy = $true; Run = $null } }
    # a record whose process is gone belongs to a holder that died
    $now = ''                              # '': cannot tell
    $procId = Get-BBField $rec 'pid'
    if ($procId -is [int] -or $procId -is [long]) {
        try { $now = Get-BBPidToken ([int]$procId) } catch { $now = '' }
    }
    $token = [string](Get-BBField $rec 'pid_token')
    if ($null -eq $now -or ($now -and $token -and $now -ne $token)) { return @{ Busy = $true; Run = $null } }
    @{ Busy = $true; Run = $rec }
}

# True while a build runs on this PC (any Biome Brain command, any window).
function Test-BBBusy { (Get-BBCurrent).Busy }

# The record of the build that is running, or $null (nothing runs, or one is
# just starting).
function Read-BBRun { (Get-BBCurrent).Run }

# The address of the GUI that is open on this PC, or ''. Only ever this PC's
# own address: anything else in the file is dropped.
function Read-BBGuiUrl {
    if (-not (Test-BBLock 'gui')) { return '' }
    $rec = $null
    for ($i = 0; $i -lt 20; $i++) {        # it may still be starting: up to 1 s
        $rec = Read-BBJson (Join-Path (Get-BBStateDir) 'gui.json')
        if ($null -ne $rec) { break }
        Start-Sleep -Milliseconds 50
    }
    $url = Get-BBField $rec 'url'
    if ($url -is [string] -and $url -cmatch '^http://(127\.0\.0\.1|localhost):\d{1,5}/\z') { return $url }
    ''
}

function Format-BBDuration([double] $Seconds) {
    if ([double]::IsNaN($Seconds)) { $Seconds = 0 }
    $s = [long][math]::Min(1e15, [math]::Max([double]0, [math]::Floor($Seconds)))
    if ($s -lt 60) { return "$s s" }
    $m = [long][math]::Floor($s / 60)
    if ($m -lt 60) { return "$m min" }
    '{0} h {1:00} min' -f [long][math]::Floor($m / 60), ($m % 60)
}

# What a refused start prints: the same words as `biome-brain` (runlock.py).
# With no -Run it reads who holds the lock now.
function Format-BBBusy($Run, $GuiUrl) {
    # the lock is held whatever the records say: one that cannot be read only costs the details
    if (-not $PSBoundParameters.ContainsKey('Run')) { try { $Run = Read-BBRun } catch { $Run = $null } }
    if (-not $PSBoundParameters.ContainsKey('GuiUrl')) { try { $GuiUrl = Read-BBGuiUrl } catch { $GuiUrl = '' } }
    $lines = @('Biome Brain is already running a build on this PC.')
    if ($null -eq $Run) { $lines += '  What:    a build that is just starting' }
    else {
        $what = [string](Get-BBField $Run 'label')
        if (-not $what) { $what = [string](Get-BBField $Run 'kind') }
        if (-not $what) { $what = 'a build' }
        $started = 0.0
        try { $started = [double](Get-BBField $Run 'started') } catch { }
        if ([double]::IsNaN($started) -or [double]::IsInfinity($started)) { $started = 0.0 }
        $where = 'from the command line'
        if ((Get-BBField $Run 'started_by') -eq 'gui') { $where = 'from the GUI' }
        $clock = '?'                       # a time no clock can show
        try { $clock = (New-Object DateTime 1970, 1, 1, 0, 0, 0, ([DateTimeKind]::Utc)).AddSeconds($started).ToLocalTime().ToString('HH:mm') } catch { }
        $lines += "  What:    $what"
        $lines += "  Started: $clock ($(Format-BBDuration ((Get-BBNow) - $started)) ago), $where"
        $log = [string](Get-BBField $Run 'log_path')
        if ($log) { $lines += "  Log:     $log" }
    }
    if ($GuiUrl) { $lines += "  Watch:   $GuiUrl" } else { $lines += "  Watch:   run 'biome-brain gui'" }
    $lines += 'Only one build can run at a time. Wait for it to finish, then try again.'
    $lines -join [Environment]::NewLine
}

# Keep the newest end records and logs. A file that is open somewhere (the GUI
# is reading it) is left for next time.
function Clear-BBOldFiles {
    $root = Get-BBStateDir
    foreach ($spec in @(@('', '', 0), @('runs', '.json', 50), @('logs', '.log', 30))) {
        try {
            $dir = $root
            if ($spec[0]) { $dir = Join-Path $root $spec[0] }
            $keep = @()
            foreach ($f in @(Get-ChildItem -LiteralPath $dir -File -ErrorAction SilentlyContinue)) {
                if ($f.Name.EndsWith('.tmp')) {
                    if (((Get-Date) - $f.LastWriteTime).TotalSeconds -gt 3600) { try { $f.Delete() } catch { } }
                } elseif ($spec[1] -and $f.Name.EndsWith($spec[1])) { $keep += $f }
            }
            foreach ($f in @($keep | Sort-Object LastWriteTimeUtc -Descending | Select-Object -Skip $spec[2])) {
                try { $f.Delete() } catch { }
            }
        } catch { }
    }
}

# The lock this PowerShell holds: @{ Handle; Owner (script path); RunId; Run }, or $null.
function Get-BBHeld { Get-Variable -Name BBRunLock -Scope Global -ValueOnly -ErrorAction SilentlyContinue }

# True when this PowerShell lives only as long as the script: it was started
# for the script (powershell -File ...) and has no -NoExit. Then Stop from the
# GUI may end it. A window somebody types in is never ended.
function Test-BBDedicated([string] $ScriptPath) {
    try {
        if ($Host.Name -ne 'ConsoleHost') { return $false }
        $exe = [Diagnostics.Process]::GetCurrentProcess().ProcessName
        if ($exe -ne 'powershell' -and $exe -ne 'pwsh') { return $false }
        $line = [Environment]::CommandLine
        if ($line -match '(^|\s)[-/]noe(x(i(t)?)?)?(\s|$)') { return $false }
        $leaf = [IO.Path]::GetFileName($ScriptPath)
        return [bool]($leaf -and $line.IndexOf($leaf, [StringComparison]::OrdinalIgnoreCase) -ge 0)
    } catch { return $false }
}

# What a script says when the state folder cannot be used: one plain line,
# the same words as `biome-brain` (runlock.locked_run).
function Format-BBStateError([string] $State, $Err) {
    $why = ''
    try { $why = $Err.Exception.GetBaseException().Message } catch { $why = [string]$Err }
    "Biome Brain could not use its state folder ($State): $why " +
        'Set BIOME_BRAIN_STATE_DIR to a folder you can write to, then try again.'
}

# Take the build lock for a script.
#   $null     a script further up the call stack holds it: carry on, nothing to release
#   'busy'    another build is running: print Format-BBBusy and exit 75
#   a table   the lock is yours: give it to Exit-BBRunLock in a finally
# -Arguments: the script's $PSBoundParameters (for the record and the log).
# -Fields: out_dir, profile, bundle, addon, world (what the GUI shows).
# The run's output goes to logs/<run_id>.log through Start-Transcript; a
# transcript that cannot start costs the log, never the build.
function Enter-BBRunLock {
    param(
        [Parameter(Mandatory)] [string] $Kind,
        [Parameter(Mandatory)] [string] $Label,
        [string] $ScriptPath = '',
        $Arguments = $null,
        [hashtable] $Fields = @{}
    )
    $held = Get-BBHeld
    if ($held -and $held.Handle) {
        # [0] is this function, [1] the script asking, [2..] whoever called it
        $frames = @(Get-PSCallStack)
        for ($i = 2; $i -lt $frames.Count; $i++) {
            if ($held.Owner -and $frames[$i].ScriptName -eq $held.Owner) { return $null }
        }
        # left open by a run in this window that never got to its end: drop it
        try { $held.Handle.Dispose() } catch { }
        $global:BBRunLock = $null
    }

    $state = Get-BBStateDir
    $fs = $null; $err = $null
    try {
        [void][IO.Directory]::CreateDirectory((Join-Path $state 'runs'))
        [void][IO.Directory]::CreateDirectory((Join-Path $state 'logs'))
        $lockPath = Join-Path $state 'build.lock'
        for ($i = 0; $i -lt 10 -and -not $fs; $i++) {
            try { $fs = New-Object IO.FileStream($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::ReadWrite) }
            catch { $err = $_; Start-Sleep -Milliseconds 50 }      # a scanner has it open for a moment
        }
    } catch { $err = $_ }
    if (-not $fs) { throw (Format-BBStateError $state $err) }
    try { $fs.Lock(0, 1) } catch { $fs.Dispose(); return 'busy' }

    $sidecar = Join-Path $state 'build.json'
    $ok = $false; $wrote = $false
    try {
        $old = Read-BBSidecar
        # A build the GUI started runs under the GUI's run id and label.
        $rid = "$env:BIOME_BRAIN_RUN_ID".Trim()
        $byGui = ($env:BIOME_BRAIN_ORIGIN -eq 'gui') -and ($rid -cmatch '^[0-9a-f]{12}\z') -and ($null -eq (Read-BBEnd $rid))
        if ($byGui -and $env:BIOME_BRAIN_LABEL) { $Label = $env:BIOME_BRAIN_LABEL }
        if (-not $byGui) { $rid = [guid]::NewGuid().ToString('N').Substring(0, 12) }
        # they were for this run only (Workbench, started below, outlives it)
        foreach ($n in 'BIOME_BRAIN_RUN_ID', 'BIOME_BRAIN_ORIGIN', 'BIOME_BRAIN_LABEL') {
            [Environment]::SetEnvironmentVariable($n, $null, 'Process')
        }
        $Label = ($Label -replace '[\r\n]+', ' ').Trim()
        $cmd = @($ScriptPath)
        if ($Arguments) {
            foreach ($k in @($Arguments.Keys)) {
                $v = $Arguments[$k]
                if ($v -is [switch]) { if ($v.IsPresent) { $cmd += "-$k" } }
                else { $cmd += "-$k"; $cmd += [string]$v }
            }
        }
        $log = Join-Path (Join-Path $state 'logs') "$rid.log"
        $token = Get-BBPidToken $PID
        if ($null -eq $token) { $token = '' }
        $rec = [ordered]@{
            v = 1; run_id = $rid; kind = $Kind; label = $Label
            started_by = $(if ($byGui) { 'gui' } else { 'command_line' })
            host = 'powershell'; dedicated = (Test-BBDedicated $ScriptPath)
            pid = $PID; pid_token = $token; started = (Get-BBNow)
            cmd = $cmd; cwd = $PWD.ProviderPath
            log_path = $log; log_format = 'transcript'
        }
        foreach ($k in 'out_dir', 'profile', 'bundle', 'addon', 'world') { $rec[$k] = [string]$Fields[$k] }
        # Our record goes in first, so nobody reads a dead holder's as ours.
        try { Write-BBJson $sidecar $rec } catch { throw (Format-BBStateError $state $_) }
        $wrote = $true
        $run = @{ Rec = $rec; Transcript = $false }
        $global:BBRunLock = @{ Handle = $fs; Owner = $ScriptPath; RunId = $rid; Run = $run }
        try {
            if ($null -ne $old -and (Get-BBField $old 'run_id') -ne $rid) { [void](Write-BBEnd $old $null) }   # the last holder died without a word
            Clear-BBOldFiles
        } catch { }
        try {
            $line = ($cmd | ForEach-Object { if ($_ -match '[\s"]' -or $_ -eq '') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) -join ' '
            # the BOM makes Start-Transcript -Append go on in UTF-8
            [IO.File]::WriteAllText($log, "`$ $Label`r`n`$ $line`r`n", (New-Object Text.UTF8Encoding $true))
            # -LiteralPath: a folder name may hold [ or ], which -Path reads as a pattern
            Start-Transcript -LiteralPath $log -Append -Force -ErrorAction Stop | Out-Null
            $run.Transcript = $true
        } catch { Write-Host "(this build has no log file: $($_.Exception.Message))" }
        $ok = $true
        return $run
    } finally {
        if (-not $ok) {                    # an error or Ctrl+C on the way in: leave nothing held
            if ($wrote) { Remove-BBFile $sidecar }
            try { $fs.Unlock(0, 1) } catch { }
            try { $fs.Dispose() } catch { }
            $global:BBRunLock = $null
        }
    }
}

# Give the lock back: end record, build.json away, unlock, in that order (a
# free lock with a build.json always means "died"). -Rc: the script's exit
# code; under 0 means it was cut short (Ctrl+C), recorded as stopped. Safe to
# call with $null or 'busy' (then it does nothing), and it never throws.
function Exit-BBRunLock($Run, $Rc = 1) {
    if ($Run -is [string]) { return }
    $held = Get-BBHeld
    if (-not $held -or -not $held.Handle) { return }
    if ($null -eq $Run) {
        # Nothing to give back, unless Ctrl+C fell between Enter-BBRunLock and
        # the script's "$bbRun =": then the lock is this script's all the same.
        $frames = @(Get-PSCallStack)
        if (-not $held.Owner -or $frames.Count -lt 2 -or $frames[1].ScriptName -ne $held.Owner) { return }
        $Run = $held.Run
        if ($null -eq $Run) { return }
    }
    $rid = Get-BBField $Run.Rec 'run_id'
    if ($held.RunId -ne $rid) { return }
    try {
        if ($Run.Transcript) { try { Stop-Transcript -ErrorAction Stop | Out-Null } catch { } }
        $cancelled = $false
        if ($null -eq $Rc -or [int]$Rc -lt 0) { $Rc = 130; $cancelled = $true }
        [void](Write-BBEnd $Run.Rec ([int]$Rc) $cancelled)
        Remove-BBFile (Join-Path (Get-BBStateDir) 'build.json')
    } catch { }
    finally {
        try { $held.Handle.Unlock(0, 1) } catch { }
        try { $held.Handle.Dispose() } catch { }
        $global:BBRunLock = $null
    }
}
