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

  -Match widens it to other assertion boxes: Build-EnfusionMap.ps1 passes
  'Assertion failed' for the whole build, so an engine assert (such as the
  diag build's "GPU error!" box, whose Abort button can sit off screen) never
  leaves a build waiting on a box nobody can see. Each box it ignores is
  printed with its text.

.PARAMETER WaitSeconds
  Keep watching this long (0 = check once). Used by Build-EnfusionMap.ps1 while
  a reload runs, and for the whole build.

.PARAMETER Match
  Text the box must contain (any one of them). Default: the leak report only.

.OUTPUTS
  The number of boxes closed.
#>
param(
    [double] $WaitSeconds = 0,
    [double] $PollSeconds = 0.5,
    [string[]] $Match = @('Resources are leaking')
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
        # the box's message must contain one of the -Match texts, nothing else
        $texts = @($win.FindAll($TS::Descendants, [Windows.Automation.Condition]::TrueCondition) |
            ForEach-Object { $_.Current.Name })
        $hit = $false
        foreach ($m in $Match) { if ($texts -match [regex]::Escape($m)) { $hit = $true } }
        if (-not $hit) { continue }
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
        $msg = ($texts | Where-Object { $_ -and $_ -notmatch '^(Abort|Retry|Ignore|Enfusion engine)$' }) -join ' | '
        Write-Host "pressed Ignore on an Enfusion engine box: $msg"
    }
    $closed
}

$total = 0
$until = (Get-Date).AddSeconds($WaitSeconds)
do {
    # UI Automation can time out while Workbench is busy (a big save): skip
    # that look and try again on the next one, never stop watching
    try { $total += Close-Once } catch { }
    if ($WaitSeconds -le 0) { break }
    Start-Sleep -Milliseconds ([int]($PollSeconds * 1000))
} while ((Get-Date) -lt $until)
$total
