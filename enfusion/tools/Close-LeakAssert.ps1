<#
.SYNOPSIS
  Press "Ignore" on Workbench's "Resources are leaking!" assertion box.

.DESCRIPTION
  Reloading scripts in Workbench (ReloadScripts over the NET API) makes Bohemia's
  own tools report leaked script instances, and the diag build stops on a modal
  "Enfusion engine / Assertion failed / Resources are leaking!" box with
  Abort / Retry / Ignore. Ignore is the safe answer: the reload has already
  happened, and Workbench carries on. Until someone answers, the NET API hangs.

  This finds that box with Windows UI Automation and presses Ignore. It only
  acts on a window titled "Enfusion engine" that belongs to a Workbench process
  AND whose text says "Resources are leaking". It never touches any other box,
  in particular not "Script Authorization Required", which is a security prompt
  for the user to answer.

.PARAMETER WaitSeconds
  Keep watching this long (0 = check once). Used by Build-EnfusionMap.ps1 while
  a reload runs.

.OUTPUTS
  The number of boxes closed.
#>
param(
    [double] $WaitSeconds = 0,
    [double] $PollSeconds = 0.5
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

function Get-WorkbenchPids {
    @(Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.ProcessName -like 'ArmaReforgerWorkbench*' } | ForEach-Object { $_.Id })
}

function Close-Once {
    $pids = Get-WorkbenchPids
    if (-not $pids) { return 0 }
    $closed = 0
    $title = New-Object Windows.Automation.PropertyCondition($A::NameProperty, 'Enfusion engine')
    foreach ($win in $A::RootElement.FindAll($TS::Children, $title)) {
        if ($pids -notcontains $win.Current.ProcessId) { continue }
        # the box's message must be the leak report, nothing else
        $texts = $win.FindAll($TS::Descendants, [Windows.Automation.Condition]::TrueCondition) |
            ForEach-Object { $_.Current.Name }
        if (-not ($texts -match 'Resources are leaking')) { continue }
        # A classic Win32 message box (#32770): UI Automation reports its buttons
        # as panes of class "Button", so match the class, and press it with
        # BM_CLICK on its window handle (posted, so this never blocks).
        $btnCond = New-Object Windows.Automation.AndCondition(
            (New-Object Windows.Automation.PropertyCondition($A::ClassNameProperty, 'Button')),
            (New-Object Windows.Automation.PropertyCondition($A::NameProperty, 'Ignore')))
        $btn = $win.FindFirst($TS::Children, $btnCond)
        if (-not $btn) { continue }
        $h = [IntPtr]$btn.Current.NativeWindowHandle
        if ($h -eq [IntPtr]::Zero) { continue }
        [void][BBWin32]::PostMessage($h, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)   # BM_CLICK
        $closed++
        Write-Host 'closed a "Resources are leaking" box (Ignore)'
    }
    $closed
}

$total = 0
$until = (Get-Date).AddSeconds($WaitSeconds)
do {
    $total += Close-Once
    if ($WaitSeconds -le 0) { break }
    Start-Sleep -Milliseconds ([int]($PollSeconds * 1000))
} while ((Get-Date) -lt $until)
$total
