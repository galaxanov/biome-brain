<#
.SYNOPSIS
  Puts the current weather and ocean files into a world that is already built,
  and sets the world's weather. Minutes, no rebuild.

.DESCRIPTION
  Copies Biome Brain's weather (Terrains/BiomeBrain/WeatherPresets) and ocean
  (Terrains/BiomeBrain/BB_Ocean*) from this checkout into the addon, then edits
  five entities in the world's .layer text, nothing else:
    time-and-weather manager  WeatherStateMachine (-Weather)
    fog                       the keys given with -Fog
    world                     ShoreSimulation, where the ocean is Biome Brain's
                              and none is set yet (the shore breakers need it)
    terrain                   LayerPreset "Terrain", where none is set: without
                              it the wheels of cars do not touch the ground
                              (worlds built before 15 December 2026)
  The terrain, the ground paint, the plants, the objects and your own entities
  are not touched.

  Workbench and the game must be closed: Workbench would write its own copy of
  the world over the edit, and both read the files only when they start. What
  is replaced is backed up first (Documents/BiomeBrain backups, the newest
  -KeepBackups kept, and always the first one: the world before this script
  ever changed it). To go back, copy the files of the backup over the
  addon's; to take only the weather off again: -Weather stock.

  The shore breakers also need a shore map, which only Workbench can make:
  -ShoreMap starts Workbench on the addon, opens the world, builds the map
  (<World>.smd, <World>_SMD.conf, .Shore/ beside it), saves and closes
  Workbench again (no Workbench may run before). A world built by
  Build-EnfusionMap.ps1 from 14 December 2026 on has one already; build it again
  when the coast changes.

  One build at a time on this PC: refused (exit code 75) while a Biome Brain
  build runs. -WhatIf changes nothing, so it runs at any time.

.PARAMETER Weather
  ca-coast-summer, ca-coast-indian-summer (September and October), ca-coast-shoulder,
  ca-coast-winter (clear, marine layer,
  cloud and rain in that season's shares), stock (the game's own weather), or a
  state machine of your own as "{GUID}path.conf". Left out: the world keeps the
  weather it has; only the files are brought up to date.

.PARAMETER Fog
  Fog entity keys to set, "Key=value", several with commas: HeightDensity,
  DistanceDensity, HazeDensity, HeightOffset, FogHeightStart, FakeDistFog. An
  empty value ("HeightOffset=") takes the key out: the game's default.

.EXAMPLE
  ./Update-Atmosphere.ps1 -AddonDir "C:/Users/me/BiomeBrain/addons/point sur" -World pointsur -Weather ca-coast-summer
#>
param(
    [Parameter(Mandatory)] [string] $AddonDir,
    [Parameter(Mandatory)] [string] $World,
    [string] $Weather,
    [string[]] $Fog = @(),
    # leave the ocean files and the world's ocean keys as they are
    [switch] $NoOcean,
    # then let Workbench build the shore map (it starts and closes by itself)
    [switch] $ShoreMap,
    [switch] $WhatIf,
    # go on although Workbench or the game runs (it does not have this addon open)
    [switch] $Force,
    [switch] $NoBackup,
    [string] $BackupRoot = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'BiomeBrain backups'),
    [ValidateRange(1, 100)] [int] $KeepBackups = 2
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'RunLock.ps1')
. (Join-Path $PSScriptRoot 'OceanAngle.ps1')

# the same names as WEATHER_MACHINES in src/biome_brain/manifest.py
$machines = @{
    'ca-coast-summer'   = '{6B7E21C4D5A90321}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_Summer.conf'
    'ca-coast-shoulder' = '{6B7E21C4D5A90322}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_Shoulder.conf'
    'ca-coast-indian-summer' = '{6B7E21C4D5A90324}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_IndianSummer.conf'
    'ca-coast-winter'   = '{6B7E21C4D5A90323}Terrains/BiomeBrain/WeatherPresets/BB_WeatherStates_Winter.conf'
}
$shoreSim = '{FF44213235FE9E4C}Terrains/Common/Water/Ocean/Simulation/ShoreSim_base.emat'
$fogKeys = 'HeightDensity', 'DistanceDensity', 'HazeDensity', 'HeightOffset', 'FogHeightStart', 'FakeDistFog'

if (-not ('BiomeBrain.LayerEdit' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace BiomeBrain {
// Sets plain keys of top-level entities in a .layer file; every other line is
// copied as it is. Line by line: a 20 km world's layer is 180 MB.
public static class LayerEdit {
    static int Delta(string s) {                    // { minus }, outside "quoted strings"
        int d = 0; bool q = false;
        foreach (char c in s) {
            if (c == '"') q = !q;
            else if (!q) { if (c == '{') d++; else if (c == '}') d--; }
        }
        return d;
    }
    static string KeyOf(string line) {
        string t = line.Trim();
        if (t.StartsWith("\"")) { int e = t.IndexOf('"', 1); return e < 0 ? t : t.Substring(1, e - 1); }
        int sp = t.IndexOf(' ');
        return sp < 0 ? t : t.Substring(0, sp);
    }
    static string ValueOf(string line, string key) {
        string t = line.Trim();
        return t.Substring(t.IndexOf(key) + key.Length).Trim().TrimStart('"').Trim().Trim('"');
    }

    // edits: { class, key, value as written ("" = take the key out), "missing" = only where
    // the key is not there, "has" = only where the entity's text holds this }.
    // An empty dst changes nothing. Returns one line per change; seen gets every class met.
    public static List<string> Apply(string src, string dst, List<string[]> edits, HashSet<string> seen) {
        var log = new List<string>();
        byte[] head = new byte[3];
        using (var f = File.OpenRead(src)) f.Read(head, 0, 3);
        bool bom = head[0] == 0xEF && head[1] == 0xBB && head[2] == 0xBF;
        string nl = "\n"; bool lastNl = false;
        using (var r = new StreamReader(src)) {
            int ch; while ((ch = r.Read()) >= 0) { if (ch == '\r') { nl = "\r\n"; break; } if (ch == '\n') break; }
        }
        using (var f = File.OpenRead(src)) {
            if (f.Length > 0) { f.Seek(-1, SeekOrigin.End); lastNl = f.ReadByte() == '\n'; }
        }
        StreamWriter w = string.IsNullOrEmpty(dst) ? null : new StreamWriter(dst, false, new UTF8Encoding(bom));
        bool first = true;
        Action<string> put = delegate(string s) {
            if (w == null) return;
            if (!first) w.Write(nl);
            w.Write(s); first = false;
        };
        try {
            int depth = 0;
            List<string> block = null; string cls = null;
            foreach (string line in File.ReadLines(src)) {
                int d0 = depth; depth += Delta(line);
                if (block == null && d0 == 0 && depth == 1) {
                    int sp = line.IndexOf(' ');
                    string c = sp < 0 ? line : line.Substring(0, sp);
                    foreach (var e in edits) if (e[0] == c) { cls = c; block = new List<string>(); seen.Add(c); break; }
                }
                if (block == null) { put(line); continue; }
                block.Add(line);
                if (depth == 0) {
                    foreach (var e in edits) if (e[0] == cls) Edit(block, e, log);
                    foreach (string s in block) put(s);
                    block = null;
                }
            }
            if (depth != 0 || block != null) throw new InvalidDataException(src + ": braces do not balance, left unchanged");
            if (lastNl && w != null) w.Write(nl);
        } finally { if (w != null) w.Dispose(); }
        return log;
    }

    static void Edit(List<string> block, string[] e, List<string> log) {
        string key = e[1], value = e[2];
        if (e[4] != "") {
            bool has = false;
            foreach (string s in block) if (s.Contains(e[4])) has = true;
            if (!has) return;
        }
        int at = -1, after = 0, depth = 0;
        for (int i = 0; i < block.Count; i++) {
            if (i > 0 && depth == 1 && Delta(block[i]) == 0) {
                string k = KeyOf(block[i]);
                if (k == key) at = i;
                if (k == "coords") after = i;
            }
            depth += Delta(block[i]);
        }
        string line = value == "" ? null : " " + key + " " + value;
        if (at < 0) {
            if (line == null) return;
            block.Insert(after + 1, line);
            log.Add(e[0] + ": " + key + " " + value.Trim('"') + " (was not set)");
            return;
        }
        if (e[3] == "missing" || block[at].Trim() == (line ?? "").Trim()) return;
        log.Add(e[0] + ": " + key + " " + (line == null ? "taken out" : value.Trim('"')) + " (was " + ValueOf(block[at], key) + ")");
        if (line == null) block.RemoveAt(at); else block[at] = line;
    }
}
}
'@
}

$AddonDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($AddonDir)
$layers = Join-Path $AddonDir "${World}_Layers"
if (-not (Test-Path -LiteralPath $layers)) { throw "no ${layers}: is -World right?" }

# what to set
$edits = New-Object 'System.Collections.Generic.List[string[]]'
if ($Weather) {
    $machine = if ($machines.ContainsKey($Weather)) { $machines[$Weather] }
               elseif ($Weather -eq 'stock') { '' }
               elseif ($Weather -match '^\{[0-9A-Fa-f]{16}\}[^"]+\.conf$') { $Weather }
               else { throw "-Weather '$Weather' is none of $(($machines.Keys | Sort-Object) -join ', '), stock or a `"{GUID}path.conf`"" }
    $edits.Add([string[]]@('TimeAndWeatherManagerEntity', 'WeatherStateMachine', $(if ($machine) { '"' + $machine + '"' } else { '' }), '', ''))
}
foreach ($pair in @($Fog | ForEach-Object { $_ -split ',' } | Where-Object { $_.Trim() })) {
    $k, $v = $pair.Trim() -split '=', 2
    if ($fogKeys -notcontains $k -or $null -eq $v -or $v -notmatch '^(-?\d+(\.\d+)?)?$') { throw "-Fog '$pair': want Key=number with Key one of $($fogKeys -join ', ')" }
    $edits.Add([string[]]@('GenericWorldFogEntity', $k, $v, '', ''))
}
if (-not $NoOcean) {
    $edits.Add([string[]]@('GenericWorldEntity', 'ShoreSimulation', ('"' + $shoreSim + '"'), 'missing', 'BB_OceanSimSwell_01.emat'))
}

$edits.Add([string[]]@('GenericTerrainEntity', 'LayerPreset', '"Terrain"', 'missing', ''))

# Copies of this checkout's files, as they should be in the addon
$own = Join-Path (Split-Path $PSScriptRoot) 'addon'
$wanted = @(Get-ChildItem (Join-Path $own 'Terrains/BiomeBrain/WeatherPresets') -File)
if (-not $NoOcean) { $wanted += @(Get-ChildItem (Join-Path $own 'Terrains/BiomeBrain') -File -Filter 'BB_Ocean*') }
# the swell angle of this map, from where the bundle the world was built from
# says the swell comes from (OceanAngle.ps1; not the angle the bundle stored)
$angle = $null
$manifest = Get-ChildItem (Join-Path $AddonDir 'source/*/manifest.json') -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($manifest -and -not $NoOcean) {
    $oceanAngle = Resolve-BBOceanAngle $manifest.FullName
    $angle = $oceanAngle.Angle
    if ($oceanAngle.Note) { Write-Host $oceanAngle.Note }
}
$utf8 = New-Object Text.UTF8Encoding $false
$stale = @(foreach ($f in $wanted) {
    $text = [IO.File]::ReadAllText($f.FullName)
    if ($angle -and $f.Name -eq 'BB_OceanSimSwell_01.emat') {
        $text = [regex]::Replace($text, '(?m)^([ \t]*OceanWindAngle[ \t]+)[^\s]+', ('${1}' + $angle))
    }
    $dst = Join-Path $AddonDir $f.FullName.Substring($own.Length + 1)
    # line endings aside: git and Workbench each write their own
    if (-not (Test-Path -LiteralPath $dst) -or [IO.File]::ReadAllText($dst).Replace("`r", '') -cne $text.Replace("`r", '')) { @{ Path = $dst; Text = $text } }
})

$bbRun = $null; $bbRc = -1                 # -1: cut short (Ctrl+C), recorded as stopped
try {
if (-not $WhatIf) {
    $bbRun = Enter-BBRunLock -Kind 'update_atmosphere' -Label "Update weather and ocean: $World" -ScriptPath $PSCommandPath -Arguments $PSBoundParameters -Fields @{
        out_dir = $AddonDir; addon = (Split-Path $AddonDir -Leaf); world = $World }
    if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }
}
if (-not $WhatIf -and -not $Force) {
    $open = @(Get-Process -Name 'ArmaReforger*' -ErrorAction SilentlyContinue)
    if ($open) { throw "$($open[0].ProcessName) is running (pid $($open[0].Id)). Close Workbench and the game first, or give -Force if neither has this addon open." }
}
$would = if ($WhatIf) { '(would change) ' } else { '' }

# The layer texts first, into new files beside the old: a file that cannot be
# read stops the script here, with nothing changed.
$seen = New-Object 'System.Collections.Generic.HashSet[string]'
$edited = @()
try {
    foreach ($f in @(Get-ChildItem -LiteralPath $layers -Filter *.layer)) {
        $tmp = $f.FullName + '.bbtmp'
        $edited += @{ File = $f; Tmp = $tmp; Log = @() }
        $edited[-1].Log = @([BiomeBrain.LayerEdit]::Apply($f.FullName, $(if ($WhatIf) { $null } else { $tmp }), $edits, $seen))
    }
    foreach ($e in $edits) {
        if ($e[3] -ne 'missing' -and -not $seen.Contains($e[0])) { throw "no $($e[0]) in ${layers}: nothing changed. Was this world built by Biome Brain?" }
    }
    $edited = @(foreach ($e in $edited) { if ($e.Log.Count) { $e } elseif (Test-Path -LiteralPath $e.Tmp) { Remove-Item -LiteralPath $e.Tmp -Force } })

    if (-not $WhatIf -and -not $NoBackup -and ($edited.Count -or $stale.Count)) {
        $prefix = (Split-Path $AddonDir -Leaf) + "-${World}_atmosphere-"
        $bak = Join-Path $BackupRoot ($prefix + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        foreach ($p in @($edited | ForEach-Object { $_.File.FullName }) + @($stale | ForEach-Object { $_.Path })) {
            if (-not (Test-Path -LiteralPath $p)) { continue }
            $to = Join-Path $bak $p.Substring($AddonDir.TrimEnd('\', '/').Length + 1)
            New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
            Copy-Item -LiteralPath $p $to
        }
        if (Test-Path -LiteralPath $bak) { Write-Host "backup: $bak" }
        # the newest -KeepBackups, and always the oldest: the world as it was
        # before this script first changed it
        $old = @(Get-ChildItem $BackupRoot -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name.StartsWith($prefix) } |
            Sort-Object Name -Descending)
        if ($old.Count -gt $KeepBackups + 1) {
            $old | Select-Object -Skip $KeepBackups | Select-Object -SkipLast 1 | Remove-Item -Recurse -Force
        }
    }
    foreach ($s in $stale) {
        if (-not $WhatIf) {
            New-Item -ItemType Directory -Force (Split-Path $s.Path) | Out-Null
            [IO.File]::WriteAllText($s.Path, $s.Text, $utf8)
        }
        Write-Host "${would}file: $($s.Path.Substring($AddonDir.TrimEnd('\', '/').Length + 1))"
    }
    foreach ($e in $edited) {
        if (-not $WhatIf) { Move-Item -LiteralPath $e.Tmp $e.File.FullName -Force }
        $e.Log | ForEach-Object { Write-Host "$would$($e.File.Name): $_" }
    }
} finally {
    Get-ChildItem -LiteralPath $layers -Filter *.layer.bbtmp | Remove-Item -Force
}
if (-not $stale.Count -and -not $edited.Count) { Write-Host 'nothing to change: the world has these files and settings already' }

# A resource Workbench has never registered is not found by its GUID.
$rdb = Join-Path $AddonDir 'resourceDatabase.rdb'
$known = if (Test-Path -LiteralPath $rdb) { [Text.Encoding]::GetEncoding(28591).GetString([IO.File]::ReadAllBytes($rdb)) } else { '' }
$unknown = @($wanted | Where-Object { $_.Extension -ne '.meta' } | ForEach-Object { $_.FullName.Substring($own.Length + 1).Replace('\', '/') } |
    Where-Object { $known.IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -lt 0 })

# -ShoreMap: Workbench builds the world's shore map (the breakers run along it),
# then closes. It also registers the files Workbench did not know yet.
if ($ShoreMap -and -not $WhatIf) {
    $wbExe = @(Get-Process -Name 'ArmaReforger*' -ErrorAction SilentlyContinue)
    if ($wbExe) { throw "-ShoreMap starts its own Workbench, and $($wbExe[0].ProcessName) is running (pid $($wbExe[0].Id)). Close it first." }
    $tools = $PSScriptRoot
    $wb = Join-Path $tools 'Invoke-Workbench.ps1'
    function Call($fn, $params = @{}, [int] $TimeoutMs = 600000) {
        $r = & $wb $fn $params -TimeoutMs $TimeoutMs
        if ($r.ErrorCode -ne 'Ok') { throw "$fn failed: $($r.ErrorCode) $($r.Response)" }
        $res = ($r.Response | ConvertFrom-Json).Result
        if ($res -match '^(ERROR|no World Editor)') { throw "$fn : $res" }
        $res
    }
    # the NET API functions Workbench runs here are this checkout's
    $scriptDst = Join-Path $AddonDir 'Scripts/WorkbenchGame/BiomeBrain'
    New-Item -ItemType Directory -Force $scriptDst | Out-Null
    Copy-Item (Join-Path (Split-Path $tools) 'scripts/WorkbenchGame/BiomeBrain/*.c') $scriptDst -Force
    Write-Host 'shore map: starting Workbench'
    $proc = & (Join-Path $tools 'Start-Workbench.ps1') -Gproj (Join-Path $AddonDir 'addon.gproj') -Wait | Select-Object -Last 1
    try {
        if ((& $wb BB_Status).ErrorCode -ne 'Ok') { throw 'Workbench has no Biome Brain API (the scripts did not compile: see its console.log)' }
        foreach ($u in $unknown) { try { Call BB_RegisterResource @{ AbsPath = (Join-Path $AddonDir $u) } | Out-Null } catch { } }
        $unknown = @()
        Call BB_OpenWorld @{ WorldPath = "$World.ent" } | Out-Null
        $t0 = (Get-Date).AddSeconds(-2)
        Call BB_BuildShoreMap -TimeoutMs 900000 | Write-Host
        Call BB_Save | Out-Null
        $smd = Get-Item -LiteralPath (Join-Path $AddonDir "$World.smd") -ErrorAction SilentlyContinue
        if ($smd -and $smd.LastWriteTime -ge $t0) { Write-Host "shore map: $World.smd written" }
        else { throw "Workbench wrote no $World.smd" }
    } finally {
        if ($proc -is [Diagnostics.Process] -and -not $proc.HasExited) {
            # the first close shuts the World Editor and leaves Workbench's own
            # window (seen 14 Dec 2026); the second closes that
            foreach ($try in 1..3) {
                $proc.Refresh()
                [void]$proc.CloseMainWindow()
                if ($proc.WaitForExit(20000)) { break }
            }
            if (-not $proc.HasExited) { Write-Host "WARNING: Workbench (pid $($proc.Id)) did not close; close it by hand" }
        }
    }
}
if ($unknown) {
    Write-Host "WARNING: this addon's resource database does not know $($unknown.Count) of the files yet:"
    $unknown | ForEach-Object { Write-Host "  $_" }
    Write-Host '  Open the addon in Workbench once (Start-Workbench.ps1), then for each file run'
    Write-Host "  ./Invoke-Workbench.ps1 BB_RegisterResource @{ AbsPath = '$AddonDir\<file>' } and close Workbench."
}
$bbRc = 0
} catch {
    $bbRc = 1
    if ($bbRun) { Write-Host "!! $($_.Exception.Message)" }
    throw
} finally {
    Exit-BBRunLock $bbRun $bbRc
}
