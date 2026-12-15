# Helpers shared by Update-GroundPaint.ps1 and Update-Objects.ps1 (the fast
# look loop: change a built world's ground paint or objects without building
# it again). Dot-source it. Keep this file plain ASCII.

# Why $AddonDir/$World is not a world Biome Brain built, or $null when it is:
# an addon with that world, a terrain, and Biome Brain's imported entities
# (BB_Road_/BB_River_/BB_Veg_/BB_Obj_) in the world's layer files.
function Get-BBWorldProblem([string] $AddonDir, [string] $World) {
    if (-not (Test-Path -LiteralPath (Join-Path $AddonDir 'addon.gproj'))) { return "no addon.gproj in '$AddonDir'" }
    if (-not (Test-Path -LiteralPath (Join-Path $AddonDir "$World.ent"))) { return "no world $World.ent in '$AddonDir'" }
    $terr = @(Get-ChildItem -LiteralPath (Join-Path $AddonDir 'Terrain') -Filter *.terr -ErrorAction SilentlyContinue)
    if ($terr.Count -ne 1) { return "no terrain (Terrain/*.terr) in '$AddonDir'" }
    $layers = @(Get-ChildItem -LiteralPath (Join-Path $AddonDir "${World}_Layers") -Filter *.layer -ErrorAction SilentlyContinue)
    $ours = @($layers | Where-Object { Select-String -LiteralPath $_.FullName -Pattern 'BB_(Road|River|Veg|Obj)_' -List -Quiet })
    if (-not $ours.Count) { return "$World in '$AddonDir' holds no Biome Brain import (no BB_ entities in ${World}_Layers): it was not built by Biome Brain" }
    $null
}

# The bundle copy a build left in the addon: source/<bundle folder name>, else
# the only folder under source/. $null when there is none.
function Get-BBSourceCopy([string] $AddonDir, [string] $Bundle) {
    $root = Join-Path $AddonDir 'source'
    $named = Join-Path $root (Split-Path $Bundle -Leaf)
    if (Test-Path -LiteralPath (Join-Path $named 'heightmap.asc')) { return $named }
    $dirs = @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'heightmap.asc') })
    if ($dirs.Count -eq 1) { return $dirs[0].FullName }
    $null
}

# SHA-256 of a file, or '' when it does not exist.
function Get-BBHash([string] $Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return '' }
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

# Relative paths (forward slashes) of the files under $From whose content
# differs from (or is missing in) $To. -Filter: a wildcard on the file name.
# -NewMetaOnly: a .meta file counts only when $To has none (Workbench rewrites
# the .meta of the resources it registers, so an addon's copy differs from the
# repository's without any change that matters; its GUID is in the name line).
function Get-BBChangedFiles([string] $From, [string] $To, [string] $Filter = '*', [switch] $NewMetaOnly) {
    if (-not (Test-Path -LiteralPath $From)) { return @() }
    $base = (Resolve-Path -LiteralPath $From).Path.TrimEnd('\', '/')
    $out = @()
    foreach ($f in Get-ChildItem -LiteralPath $base -Recurse -File -Filter $Filter) {
        $rel = $f.FullName.Substring($base.Length + 1).Replace('\', '/')
        $dst = Join-Path $To $rel
        if ($NewMetaOnly -and $f.Extension -eq '.meta' -and (Test-Path -LiteralPath $dst)) { continue }
        if ((Get-BBHash $f.FullName) -ne (Get-BBHash $dst)) { $out += $rel }
    }
    $out
}

# The terrain grid of an addon: vertices per side and metres per cell, read
# from the .terr HEAD chunk (FORM file, big-endian chunk sizes).
function Get-BBTerrainGrid([string] $TerrainDir) {
    $terr = @(Get-ChildItem -LiteralPath $TerrainDir -Filter *.terr)[0].FullName
    $b = [IO.File]::ReadAllBytes($terr)
    $o = 12
    while ($o + 8 -le $b.Length) {
        $tag = [Text.Encoding]::ASCII.GetString($b, $o, 4)
        $sz = ([int]$b[$o + 4] -shl 24) -bor ([int]$b[$o + 5] -shl 16) -bor ([int]$b[$o + 6] -shl 8) -bor [int]$b[$o + 7]
        if ($tag -eq 'HEAD') {
            return [pscustomobject]@{ Verts = [BitConverter]::ToInt32($b, $o + 8); Cell = [BitConverter]::ToSingle($b, $o + 8 + 16) }
        }
        $o += 8 + $sz
    }
    throw "no HEAD chunk in $terr"
}

# ncols and cellsize of an ESRI ASCII grid.
function Get-BBAscGrid([string] $Asc) {
    $h = @{}
    Get-Content -LiteralPath $Asc -TotalCount 6 | ForEach-Object { $k, $v = $_ -split '\s+', 2; $h[$k.ToLower()] = [double]$v }
    [pscustomobject]@{ Cols = [int]$h['ncols']; Cell = $h['cellsize'] }
}

# The addon's GUID (addon.gproj).
function Get-BBAddonGuid([string] $AddonDir) {
    [regex]::Match((Get-Content -LiteralPath (Join-Path $AddonDir 'addon.gproj') -Raw), 'GUID "([0-9A-Fa-f]{16})"').Groups[1].Value
}

# Workbench processes started on this addon (its addon.gproj on the command line).
function Get-BBAddonWorkbench([string] $AddonDir) {
    $gproj = [IO.Path]::GetFullPath((Join-Path $AddonDir 'addon.gproj'))
    @(Get-CimInstance Win32_Process -Filter "Name LIKE 'ArmaReforgerWorkbench%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($gproj, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
}

# Game processes (not Workbench) that load this addon: its GUID or folder on
# the command line. The game reads the terrain files while it runs.
function Get-BBAddonGame([string] $AddonDir) {
    $guid = Get-BBAddonGuid $AddonDir
    $dir = [IO.Path]::GetFullPath($AddonDir).TrimEnd('\')
    @(Get-CimInstance Win32_Process -Filter "Name LIKE 'ArmaReforger%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notlike 'ArmaReforgerWorkbench*' -and $_.CommandLine -and
            (($guid -and $_.CommandLine.IndexOf($guid, [StringComparison]::OrdinalIgnoreCase) -ge 0) -or
             $_.CommandLine.IndexOf($dir, [StringComparison]::OrdinalIgnoreCase) -ge 0) })
}

# Copy the listed relative paths from $From to $To, keeping the old copies
# (and which did not exist) under $Backup first. Returns the backup entries.
function Copy-BBFilesWithBackup([string] $From, [string] $To, [string[]] $Rel, [string] $Backup) {
    $entries = @()
    foreach ($r in $Rel) {
        $dst = Join-Path $To $r
        $had = Test-Path -LiteralPath $dst -PathType Leaf
        if ($had) {
            $bk = Join-Path $Backup $r
            New-Item -ItemType Directory -Force (Split-Path $bk) | Out-Null
            Copy-Item -LiteralPath $dst $bk -Force
        }
        $entries += [pscustomobject]@{ Path = $dst; Backup = $(if ($had) { Join-Path $Backup $r } else { $null }) }
        New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
        Copy-Item -LiteralPath (Join-Path $From $r) $dst -Force
    }
    $entries
}

# Put files back as Copy-BBFilesWithBackup found them.
function Restore-BBFiles($Entries) {
    foreach ($e in $Entries) {
        if ($e.Backup) { Copy-Item -LiteralPath $e.Backup $e.Path -Force }
        elseif (Test-Path -LiteralPath $e.Path) { Remove-Item -LiteralPath $e.Path -Force }
    }
}

# A whole folder copied aside (robocopy-free: Copy-Item keeps dot folders).
function Backup-BBFolder([string] $Folder, [string] $To) {
    New-Item -ItemType Directory -Force $To | Out-Null
    Copy-Item -LiteralPath $Folder -Destination $To -Recurse -Force
    Join-Path $To (Split-Path $Folder -Leaf)
}

# Put a folder back from its copy: the current one is replaced whole.
function Restore-BBFolder([string] $Copy, [string] $Folder) {
    if (Test-Path -LiteralPath $Folder) { Remove-Item -LiteralPath $Folder -Recurse -Force }
    Copy-Item -LiteralPath $Copy -Destination (Split-Path $Folder) -Recurse -Force
}

# Megabytes of a folder.
function Get-BBFolderMB([string] $Folder) {
    if (-not (Test-Path -LiteralPath $Folder)) { return 0 }
    [math]::Round(((Get-ChildItem -LiteralPath $Folder -Recurse -File -Force | Measure-Object Length -Sum).Sum) / 1MB, 1)
}
