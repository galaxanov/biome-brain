<#
Biome Brain installer for Windows (PowerShell). One command to a working GUI.

  .\install.ps1                 # core install
  .\install.ps1 -Objects        # also install the Overture building export (duckdb)
  .\install.ps1 -Shortcut       # also add a desktop shortcut, no prompt
  .\install.ps1 -NoShortcut     # never add a desktop shortcut, no prompt

With neither shortcut switch it asks (when run interactively) whether to add a
desktop shortcut that launches the GUI. Safe to re-run.

If PowerShell blocks the script, run it once as:
  powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
[CmdletBinding()]
param(
  [switch]$Objects,
  [switch]$Shortcut,
  [switch]$NoShortcut
)
$ErrorActionPreference = "Stop"

function Say($m)  { Write-Host "==> $m" -ForegroundColor Cyan }
function Warn($m) { Write-Host "!!  $m" -ForegroundColor Yellow }
function Die($m)  { Write-Host "xx  $m" -ForegroundColor Red; exit 1 }

$HereDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $HereDir
$Venv = Join-Path $HereDir ".venv"

# 1) Python 3.11+ — prefer the 'py -3' launcher, then python / python3.
$PyExe = $null
$PyArgs = @()
$cands = @()
if (Get-Command py -ErrorAction SilentlyContinue) { $cands += ,@("py", "-3") }
foreach ($n in "python", "python3") {
  if (Get-Command $n -ErrorAction SilentlyContinue) { $cands += ,@($n) }
}
foreach ($c in $cands) {
  $exe = $c[0]
  $pre = @()
  if ($c.Count -gt 1) { $pre = $c[1..($c.Count - 1)] }
  try {
    $ok = & $exe @pre -c "import sys;print(1 if sys.version_info[:2]>=(3,11) else 0)"
  } catch {
    continue
  }
  if ("$ok".Trim() -eq "1") { $PyExe = $exe; $PyArgs = $pre; break }
}
if (-not $PyExe) {
  Die "No Python 3.11+ found. Install it from python.org (tick 'Add python.exe to PATH'), then re-run."
}
$pv = & $PyExe @PyArgs -c "import sys;print('%d.%d'%sys.version_info[:2])"
$PyPath = & $PyExe @PyArgs -c "import sys;print(sys.executable)"
Say "Python $pv OK ($PyPath)"

# 2) Virtual environment + install. Prefer uv when present; else venv + pip.
$Target = "."
$Label = "Biome Brain"
if ($Objects) { $Target = ".[objects]"; $Label = "Biome Brain + object export (duckdb)" }

if (Get-Command uv -ErrorAction SilentlyContinue) {
  Say "Using uv"
  if (-not (Test-Path $Venv)) { & uv venv --python $PyPath $Venv }
  Say "Installing $Label"
  $env:VIRTUAL_ENV = $Venv
  & uv pip install --quiet -e $Target
} else {
  if (-not (Test-Path $Venv)) {
    Say "Creating virtual environment (.venv)"
    & $PyExe @PyArgs -m venv $Venv
  } else {
    Say "Reusing existing .venv"
  }
  $PyVenv = Join-Path $Venv "Scripts\python.exe"
  & $PyVenv -m pip install --quiet --upgrade pip
  Say "Installing $Label"
  & $PyVenv -m pip install --quiet -e $Target
}

# 3) Smoke test — the rasterio/geopandas wheels bundle GDAL on Windows.
$PyVenv = Join-Path $Venv "Scripts\python.exe"
& $PyVenv -c "import rasterio, geopandas" 2>$null
if ($LASTEXITCODE -ne 0) {
  Die "rasterio/geopandas failed to import. Try: `"$PyVenv`" -m pip install --force-reinstall rasterio geopandas"
}
$Bb = Join-Path $Venv "Scripts\biome-brain.exe"
& $Bb profiles *> $null
if ($LASTEXITCODE -eq 0) { Say "Install OK." }
else { Warn "Installed, but 'biome-brain profiles' did not run cleanly. Check the output above." }

# 4) Optional desktop shortcut (.lnk) with the vintage icon.
function New-BiomeShortcut {
  $desktop = [Environment]::GetFolderPath("Desktop")
  if (-not $desktop -or -not (Test-Path $desktop)) {
    Warn "No Desktop folder found; skipping the shortcut."
    return
  }
  $lnkPath = Join-Path $desktop "Biome Brain.lnk"
  $icon = Join-Path $HereDir "brand\terrain-builder-icon.ico"
  $ws = New-Object -ComObject WScript.Shell
  $lnk = $ws.CreateShortcut($lnkPath)
  $lnk.TargetPath = Join-Path $Venv "Scripts\biome-brain.exe"
  $lnk.Arguments = "gui"
  $lnk.WorkingDirectory = $HereDir
  if (Test-Path $icon) { $lnk.IconLocation = $icon }
  $lnk.Description = "Biome Brain terrain vegetation control panel"
  $lnk.Save()
  Say "Desktop shortcut added: $lnkPath"
}

$doShortcut = $false
if ($Shortcut) { $doShortcut = $true }
elseif ($NoShortcut) { $doShortcut = $false }
elseif ([Environment]::UserInteractive) {
  $ans = Read-Host "Add a desktop shortcut to launch the GUI? [Y/n]"
  if ($ans -notmatch '^[Nn]') { $doShortcut = $true }
}
if ($doShortcut) { New-BiomeShortcut }

Write-Host ""
Say "Done. Start the control panel with:"
Write-Host "    .\.venv\Scripts\biome-brain.exe gui"
Write-Host "  Then open http://localhost:8713 in your browser."
