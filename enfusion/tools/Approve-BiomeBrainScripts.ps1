<#
.SYNOPSIS
  Answer "Yes to All" on Workbench's "Script Authorization Required" box, but
  only when it asks about Biome Brain's own scripts.

.DESCRIPTION
  Workbench asks before a script uses file access (FileIO), and asks again
  each time that script changes. Biome Brain's import plugin reads the bundle's
  files, so every plugin update stops the build on this box until someone
  answers. Build-EnfusionMap.ps1 runs this watcher while it drives Workbench,
  at the user's request, so builds run unattended.

  The box comes once per Workbench session, at the plugin's first file access.
  It presses "Yes to All" only on a box that:
    - is titled "Script Authorization Required",
    - belongs to a running Workbench process, and
    - asks about a script under Scripts/WorkbenchGame/BiomeBrain/ (the files
      the build has just copied from this repository) using FileIO.
  A box about any other script or method is left alone, for the user to answer.

.PARAMETER WaitSeconds
  Keep watching this long (0 = check once).

.PARAMETER Describe
  Print each authorization box's text and buttons, and press nothing.

.OUTPUTS
  The number of boxes answered.
#>
param(
    [double] $WaitSeconds = 0,
    [double] $PollSeconds = 0.5,
    [switch] $Describe
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
if (-not ('BBWin32' -as [type])) {
    Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class BBWin32 {
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hWnd, uint msg, IntPtr w, IntPtr l);
}
'@
}

$A = [Windows.Automation.AutomationElement]
$TS = [Windows.Automation.TreeScope]
# The box reads: Allow script 'Scripts/WorkbenchGame/BiomeBrain/BB_Features.c:742'
# to access potentially dangerous method 'FileIO.OpenFile'?
# Only file access (FileIO) asked for by our scripts is answered.
$OurScript = "(?s)Allow script 'Scripts/WorkbenchGame/BiomeBrain/BB_\w+\.c(:\d+)?'.*method 'FileIO\.\w+'"

function Get-WorkbenchPids {
    @(Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.ProcessName -like 'ArmaReforgerWorkbench*' } | ForEach-Object { $_.Id })
}

function Answer-Once {
    $pids = Get-WorkbenchPids
    if (-not $pids) { return 0 }
    $answered = 0
    $title = New-Object Windows.Automation.PropertyCondition($A::NameProperty, 'Script Authorization Required')
    foreach ($win in $A::RootElement.FindAll($TS::Descendants, $title)) {
        if ($pids -notcontains $win.Current.ProcessId) { continue }
        $all = @($win.FindAll($TS::Descendants, [Windows.Automation.Condition]::TrueCondition))
        $texts = @($all | ForEach-Object { $_.Current.Name } | Where-Object { $_ })
        $buttons = @($all | Where-Object {
            $_.Current.ControlType -eq [Windows.Automation.ControlType]::Button -or $_.Current.ClassName -eq 'Button' })
        if ($Describe) {
            Write-Host "box (pid $($win.Current.ProcessId), class $($win.Current.ClassName)):"
            $texts | ForEach-Object { Write-Host "  text: $_" }
            $buttons | ForEach-Object { Write-Host "  button: '$($_.Current.Name)' class $($_.Current.ClassName) handle $($_.Current.NativeWindowHandle)" }
            continue
        }
        # Only our own scripts. Anything else stays for the user to decide.
        if (-not ($texts -match $OurScript)) { continue }
        $yes = $buttons | Where-Object { ($_.Current.Name -replace '&', '') -match '^\s*Yes to All\s*$' } | Select-Object -First 1
        if (-not $yes) { continue }
        $pattern = $null
        if ($yes.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
            $pattern.Invoke()
        } else {
            $h = [IntPtr]$yes.Current.NativeWindowHandle
            if ($h -eq [IntPtr]::Zero) { continue }
            [void][BBWin32]::PostMessage($h, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)   # BM_CLICK
        }
        $answered++
        $which = ($texts -match $OurScript | Select-Object -First 1)
        Write-Host "answered Yes to All on Script Authorization Required ($which)"
    }
    $answered
}

$total = 0
$until = (Get-Date).AddSeconds($WaitSeconds)
do {
    # UI Automation can time out while Workbench is busy (a big save): skip
    # that look and try again on the next one, never stop watching
    try { $total += Answer-Once } catch { }
    if ($WaitSeconds -le 0) { break }
    Start-Sleep -Milliseconds ([int]($PollSeconds * 1000))
} while ((Get-Date) -lt $until)
$total
