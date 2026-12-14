<#
.SYNOPSIS
  Takes a Biome Brain import back out of a world's layer files, keeping
  everything else (your own entities, edits to the environment, other layers).

.DESCRIPTION
  Removes every entity the import created: roads (BB_Road_*), rivers
  (BB_River_*), forest outlines and their generators (BB_Veg_*) and placed
  objects (BB_Obj_*), each with everything nested under it. An entity group
  that only held them goes too. Nothing else in the file changes, byte for byte.

  It edits the .layer text files with the world CLOSED, never in the editor:
  opening a world that holds imported roads sets every road generator
  reshaping the ground on the GPU, and saving meanwhile crashed Workbench
  ("Assertion failed: GPU error!") four times out of four. Build-EnfusionMap.ps1
  -Update runs this with Workbench parked on an empty test world.

  The layer folder is backed up first (Documents/BiomeBrain backups, the
  newest -KeepBackups kept).

  Edits you made TO imported entities (a moved road point, a reshaped forest)
  go with them: the next import puts the bundle's version back.

  One build at a time on this PC: run on its own, this script is refused while
  another Biome Brain build runs (it prints what is running and exits with
  code 75), and other builds are refused while it runs. It shows in the GUI
  like any build. -WhatIf changes nothing, so it runs at any time.

.EXAMPLE
  ./Remove-BiomeBrainImport.ps1 -AddonDir "C:/Users/me/BiomeBrain/addons/point sur" -World pointsur
#>
param(
    [Parameter(Mandatory)] [string] $AddonDir,
    [Parameter(Mandatory)] [string] $World,
    [switch] $WhatIf,
    [switch] $NoBackup,
    [string] $BackupRoot = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'BiomeBrain backups'),
    [ValidateRange(1, 100)] [int] $KeepBackups = 3
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'RunLock.ps1')

if (-not ('BiomeBrain.LayerStrip' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace BiomeBrain {
public static class LayerStrip {
    static readonly Regex Mine = new Regex("^\"?BB_(Road|River|Veg|Obj)_", RegexOptions.Compiled);

    // net { minus } outside "quoted strings" (GUIDs such as "{6B12...}" hold braces)
    static int Delta(string s) {
        int d = 0; bool q = false;
        foreach (char c in s) {
            if (c == '"') q = !q;
            else if (!q) { if (c == '{') d++; else if (c == '}') d--; }
        }
        return d;
    }

    // the imported entity a line opens, if any: `Class Name ... {` (or a bare
    // `Name ... {`) at the top level, `"Name" {` inside a $grp group
    static Match MineAt(string line, bool inGroup) {
        string t = line.Trim();
        Match m = Mine.Match(t);
        if (m.Success || inGroup) return m;
        int sp = t.IndexOf(' ');
        return sp < 0 ? m : Mine.Match(t.Substring(sp + 1));
    }

    // Copies src to dst without the imported entities. Returns removed counts
    // by kind (Road, River, Veg, Obj). An empty dst only counts.
    public static Dictionary<string, int> Strip(string src, string dst) {
        var removed = new Dictionary<string, int> { {"Road", 0}, {"River", 0}, {"Veg", 0}, {"Obj", 0} };
        byte[] head = new byte[3];
        using (var f = File.OpenRead(src)) f.Read(head, 0, 3);
        bool bom = head[0] == 0xEF && head[1] == 0xBB && head[2] == 0xBF;
        string nl = "\n";
        using (var r = new StreamReader(src)) {
            int ch; while ((ch = r.Read()) >= 0) { if (ch == '\r') { nl = "\r\n"; break; } if (ch == '\n') break; }
        }
        StreamWriter w = string.IsNullOrEmpty(dst) ? null : new StreamWriter(dst, false, new UTF8Encoding(bom));
        try {
            int depth = 0;
            int skipTo = -1;            // skipping until depth comes back to this
            bool inGroup = false;       // inside a top-level $grp block
            string groupHead = null;    // its header, written once a kept child shows up
            bool groupWritten = false;
            foreach (string line in File.ReadLines(src)) {
                int d0 = depth, d1 = depth + Delta(line);
                depth = d1;
                if (skipTo >= 0) { if (d1 <= skipTo) skipTo = -1; continue; }
                if (d0 == 0 && line.StartsWith("$grp") && d1 > 0) {
                    inGroup = true; groupHead = line; groupWritten = false; continue;
                }
                if (inGroup && d0 == 1 && d1 == 0) {          // the group closes
                    inGroup = false;
                    if (groupWritten && w != null) { w.Write(line); w.Write(nl); }
                    continue;
                }
                bool opens = (d0 == 0 && !inGroup) || (inGroup && d0 == 1);
                if (opens) {
                    var m = MineAt(line, inGroup);
                    if (m.Success) {
                        removed[m.Groups[1].Value]++;
                        if (d1 > d0) skipTo = d0;
                        continue;
                    }
                    if (inGroup && !groupWritten) {
                        groupWritten = true;
                        if (w != null) { w.Write(groupHead); w.Write(nl); }
                    }
                }
                if (w != null) { w.Write(line); w.Write(nl); }
            }
            if (depth != 0) throw new InvalidDataException(src + ": braces do not balance (" + depth + "), left unchanged");
        } finally { if (w != null) w.Dispose(); }
        return removed;
    }
}
}
'@
}

$layers = Join-Path $AddonDir "${World}_Layers"
if (-not (Test-Path $layers)) { throw "no ${layers}: is -World right?" }
$files = @(Get-ChildItem $layers -Filter *.layer |
    Where-Object { Select-String -Path $_.FullName -Pattern 'BB_(Road|River|Veg|Obj)_' -List -Quiet })
if (-not $files) { Write-Host "no Biome Brain import in $layers"; return }

# One build at a time on this PC (RunLock.ps1), from here to the end of the
# file. -WhatIf writes nothing and takes no lock. Under Build-EnfusionMap.ps1
# -Update the build script holds the lock already and Enter-BBRunLock says so.
$bbRun = $null; $bbRc = -1                 # -1: cut short (Ctrl+C), recorded as stopped
try {
if (-not $WhatIf) {
    $bbRun = Enter-BBRunLock -Kind 'remove_import' -Label "Remove import: $World" -ScriptPath $PSCommandPath -Arguments $PSBoundParameters -Fields @{
        out_dir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($AddonDir)
        addon = (Split-Path $AddonDir -Leaf); world = $World }
    if ($bbRun -eq 'busy') { $bbRun = $null; Write-Host (Format-BBBusy); exit 75 }
}

if (-not $WhatIf -and -not $NoBackup) {
    New-Item -ItemType Directory -Force $BackupRoot | Out-Null
    $prefix = (Split-Path $AddonDir -Leaf) + "-${World}_Layers-"
    $bak = Join-Path $BackupRoot ($prefix + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    Copy-Item $layers $bak -Recurse
    Write-Host "backup: $bak"
    Get-ChildItem $BackupRoot -Directory | Where-Object { $_.Name.StartsWith($prefix) } |
        Sort-Object Name -Descending | Select-Object -Skip $KeepBackups | Remove-Item -Recurse -Force
}

$total = @{ Road = 0; River = 0; Veg = 0; Obj = 0 }
foreach ($f in $files) {
    $tmp = $f.FullName + '.bbtmp'
    $dst = if ($WhatIf) { $null } else { $tmp }
    try { $n = [BiomeBrain.LayerStrip]::Strip($f.FullName, $dst) }
    catch { if (Test-Path $tmp) { Remove-Item $tmp -Force }; throw }
    if (-not $WhatIf) { Move-Item $tmp $f.FullName -Force }
    foreach ($k in @($n.Keys)) { $total[$k] += $n[$k] }
    Write-Host ("{0}: {1} roads, {2} rivers, {3} forest areas, {4} objects{5}" -f $f.Name, $n['Road'], $n['River'], $n['Veg'], $n['Obj'], $(if ($WhatIf) { ' (would be removed)' } else { ' removed' }))
}
[pscustomobject]$total
$bbRc = 0
} catch {
    $bbRc = 1
    if ($bbRun) { Write-Host "!! $($_.Exception.Message)" }     # for the log; a calling script prints its own
    throw
} finally {
    Exit-BBRunLock $bbRun $bbRc
}
