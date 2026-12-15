# Helpers shared by Look.ps1, Update-GroundPaint.ps1 and Update-Objects.ps1 (the
# fast look loop: change a built world's ground paint or objects without
# building it again), and the tool record Build-EnfusionMap.ps1 leaves.
# Dot-source it. Keep this file plain ASCII.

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
    # a build that stopped half way left the new bundle's copy in source/ but
    # an unfinished world: comparing with that copy would find "nothing changed"
    $prog = Join-Path $AddonDir "$World.build_progress.json"
    if (Test-Path -LiteralPath $prog) {
        $done = @()
        try { $done = @((Get-Content -LiteralPath $prog -Raw | ConvertFrom-Json).done) } catch { }
        if ($done -notcontains 'textures') { return "the build of $World in '$AddonDir' did not finish (${World}.build_progress.json): finish it with Build-EnfusionMap.ps1 -Resume, or build it again" }
    }
    $null
}

# ---------------------------------------------------------------------------
# an update that was cut off (a kill, a power cut): the marker file it leaves
# ---------------------------------------------------------------------------
# Written once the backup is complete and before the first file is replaced;
# removed when the update is done or everything is back. While it exists the
# world may be half changed, whatever the bundle copy in source/ says.
function Get-BBMarkerPath([string] $AddonDir, [string] $World) { Join-Path $AddonDir "$World.update_in_progress.json" }

# -Folders: @{ <folder> = <its copy in the backup> }; -Files: entries of Backup-BBFiles.
function Set-BBMarker([string] $AddonDir, [string] $World, [string] $What, [string] $Backup, [hashtable] $Folders = @{}, $Files = @()) {
    $f = @($Folders.Keys | ForEach-Object { [pscustomobject]@{ Folder = $_; Copy = $Folders[$_] } })
    $o = [pscustomobject]@{ what = $What; backup = $Backup; folders = $f; files = @($Files) }
    $path = Get-BBMarkerPath $AddonDir $World
    $tmp = "$path.tmp"
    [IO.File]::WriteAllText($tmp, (ConvertTo-Json $o -Depth 5))
    Move-Item -LiteralPath $tmp $path -Force
}

function Clear-BBMarker([string] $AddonDir, [string] $World) {
    $path = Get-BBMarkerPath $AddonDir $World
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
}

# Puts back what a marker names, then removes the marker. Throws when a copy
# is missing (the marker stays). Safe to run twice. Call it with the build lock
# held and no Workbench or game on the addon.
function Restore-BBMarker([string] $AddonDir, [string] $World) {
    $path = Get-BBMarkerPath $AddonDir $World
    if (-not (Test-Path -LiteralPath $path)) { return $false }
    $m = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
    foreach ($f in @($m.folders)) {
        if ($f -and -not (Test-Path -LiteralPath $f.Copy)) { throw "an earlier update ($($m.what)) was cut off and its backup is gone ($($f.Copy)): build the world again" }
    }
    foreach ($f in @($m.folders)) { if ($f) { Restore-BBFolder $f.Copy $f.Folder } }
    Restore-BBFiles @($m.files | Where-Object { $_ })
    Remove-Item -LiteralPath $path -Force
    $true
}

# ---------------------------------------------------------------------------
# which tools wrote a world: <World>.tools.json
# ---------------------------------------------------------------------------
# The same bundle painted by a changed Write-SurfaceLayers.ps1 is another
# ground, which comparing bundles cannot see.
$script:BBPaintTools = @('Write-SurfaceLayers.ps1')
$script:BBSatelliteTools = @('Write-SatelliteMap.ps1')
$script:BBBuildTools = @('Build-EnfusionMap.ps1', 'New-BiomeBrainAddon.ps1', 'Write-TerrainHeights.ps1', 'Write-NormalMaps.ps1')

# SHA-256 of text files with the line ends made equal (checkouts differ in them).
function Get-BBTextHash([string[]] $Paths) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $all = New-Object Text.StringBuilder
        foreach ($p in $Paths) {
            [void]$all.Append([IO.Path]::GetFileName($p)).Append("`n")
            if (Test-Path -LiteralPath $p) { [void]$all.Append([IO.File]::ReadAllText($p).Replace("`r`n", "`n")) }
            [void]$all.Append("`0")
        }
        ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($all.ToString())) | ForEach-Object { $_.ToString('x2') }) -join ''
    } finally { $sha.Dispose() }
}

# paint / satellite / build hashes of the tools in $Tools, and of the import
# plugin beside them (without BB_FastLoop.c: it only adds the update calls)
function Get-BBToolHashes([string] $Tools, [bool] $SatelliteUncompressed = $false) {
    [pscustomobject]@{
        paint = Get-BBTextHash @($script:BBPaintTools | ForEach-Object { Join-Path $Tools $_ })
        satellite = (Get-BBTextHash @($script:BBSatelliteTools | ForEach-Object { Join-Path $Tools $_ })) + $(if ($SatelliteUncompressed) { ' bgra' } else { ' bc1' })
        build = Get-BBTextHash @($script:BBBuildTools | ForEach-Object { Join-Path $Tools $_ })
        plugin = Get-BBTextHash @(Get-ChildItem (Join-Path (Split-Path $Tools) 'scripts/WorkbenchGame/BiomeBrain') -Filter *.c -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -ne 'BB_FastLoop.c' } | Sort-Object Name | ForEach-Object { $_.FullName })
    }
}

function Get-BBToolRecord([string] $AddonDir, [string] $World) {
    $p = Join-Path $AddonDir "$World.tools.json"
    $rec = [pscustomobject]@{ paint = ''; satellite = ''; build = ''; plugin = '' }
    if (Test-Path -LiteralPath $p) {
        try { $o = Get-Content -LiteralPath $p -Raw | ConvertFrom-Json } catch { $o = $null }
        if ($o) { foreach ($k in 'paint', 'satellite', 'build', 'plugin') { $rec.$k = "$($o.$k)" } }
    }
    $rec
}

# -Parts: which of paint, satellite, build, plugin the current tools have just written.
function Set-BBToolRecord([string] $AddonDir, [string] $World, [string] $Tools, [string[]] $Parts, [bool] $SatelliteUncompressed = $false) {
    $rec = Get-BBToolRecord $AddonDir $World
    $now = Get-BBToolHashes $Tools $SatelliteUncompressed
    foreach ($k in $Parts) { $rec.$k = $now.$k }
    $p = Join-Path $AddonDir "$World.tools.json"
    [IO.File]::WriteAllText("$p.tmp", ($rec | ConvertTo-Json))
    Move-Item -LiteralPath "$p.tmp" $p -Force
}

# ---------------------------------------------------------------------------
# what a new bundle changes in a built world
# ---------------------------------------------------------------------------
# objects/*.csv the plugin places (BB_FeatureImporter.ImportObjects) and the
# mapping it reads; the other files of objects/ are for people and Python
$script:BBObjectFiles = @(@('buildings', 'fences', 'roadside_fences', 'walls', 'trees', 'scrub', 'rocks', 'outcrops', 'powerlines',
    'powertowers', 'guardrails', 'sites', 'handplaced') | ForEach-Object { "$_.csv" }) + @('prefab_mapping.json')
# what only a build puts into a world
$script:BBBuildFiles = @('heightmap.asc', 'roads.layer', 'road_markings.layer', 'rivers.layer', 'handoff/vegetation_outlines.txt')

# The manifest.json fields an import reads, as one text.
function Get-BBManifestKey([string] $Bundle) {
    $p = Join-Path $Bundle 'manifest.json'
    if (-not (Test-Path -LiteralPath $p)) { return '' }
    try { $m = Get-Content -LiteralPath $p -Raw | ConvertFrom-Json } catch { return 'unreadable' }
    $parts = foreach ($k in 'environment', 'weather_machine', 'location') {
        $v = $m.PSObject.Properties[$k]
        "$k=" + $(if ($v) { ConvertTo-Json $v.Value -Compress -Depth 6 } else { '' })
    }
    $parts -join ';'
}

function Test-BBHasRows([string] $Csv) {
    (Test-Path -LiteralPath $Csv) -and [bool](Select-String -LiteralPath $Csv -Pattern '^\s*"' -List -Quiet)
}

# @{ Build = reasons; Paint = reasons; Objects = reasons }: what $Bundle (with
# the tools, plugin and resources of $Repo) changes in the built world. Build
# reasons mean the fast paths are not valid. No world there: a Build reason.
# When in doubt it says Build: a wrong "nothing changed" shows old pictures as new.
function Get-BBWorldChange([string] $Bundle, [string] $AddonDir, [string] $World, [string] $Repo, [bool] $SatelliteUncompressed = $false) {
    $build = @(); $paint = @(); $obj = @()
    $why = Get-BBWorldProblem $AddonDir $World
    if ($why) { return [pscustomobject]@{ Build = @($why); Paint = @(); Objects = @() } }
    if (Test-Path -LiteralPath (Get-BBMarkerPath $AddonDir $World)) {
        return [pscustomobject]@{ Build = @('an earlier update of this world was cut off'); Paint = @(); Objects = @() }
    }
    $src = Get-BBSourceCopy $AddonDir $Bundle
    if (-not $src) { return [pscustomobject]@{ Build = @("no bundle copy under '$AddonDir/source'"); Paint = @(); Objects = @() } }
    $differs = { param($rel) (Get-BBHash (Join-Path $Bundle $rel)) -ne (Get-BBHash (Join-Path $src $rel)) }

    foreach ($f in $script:BBBuildFiles) { if (& $differs $f) { $build += $f } }
    if ((Get-BBManifestKey $Bundle) -ne (Get-BBManifestKey $src)) { $build += 'manifest.json (environment, weather or location)' }
    if ((Test-BBHasRows (Join-Path $Bundle 'objects/scrub.csv')) -ne (Test-BBHasRows (Join-Path $src 'objects/scrub.csv'))) {
        $build += 'objects/scrub.csv came or went (the scrub areas depend on it)' }
    $tools = Join-Path $Repo 'enfusion/tools'
    $now = Get-BBToolHashes $tools $SatelliteUncompressed
    $rec = Get-BBToolRecord $AddonDir $World
    if (-not $rec.build) { $build += 'no record of the tools that built it (an older or a resumed build)' }
    else {
        if ($rec.build -ne $now.build) { $build += 'build scripts' }
        if ($rec.plugin -ne $now.plugin) { $build += 'import plugin (enfusion/scripts)' }
    }

    $res = Join-Path $Repo 'enfusion/addon'
    $resChanged = @(Get-BBChangedFiles $res $AddonDir -NewMetaOnly)
    $new = @($resChanged | Where-Object { $_ -notlike '*.meta' -and -not (Test-Path -LiteralPath (Join-Path $AddonDir $_)) })
    if ($new.Count) { $build += "new resource files Workbench must register ($($new -join ', '))" }
    $rest = @($resChanged | Where-Object { $_ -notlike 'Terrains/*' -and $_ -notlike 'Configs/*' })
    if ($rest.Count) { $build += "resources ($($rest -join ', '))" }
    # sky, ocean, river water and weather are read by the world, not by the paint
    foreach ($r in $resChanged) {
        if ($rest -notcontains $r -and $new -notcontains $r -and $new -notcontains ($r -replace '\.meta$', '')) { $paint += $r }
    }

    $js = Get-Content -LiteralPath (Join-Path $Bundle 'handoff/surface_layers.json') -Raw | ConvertFrom-Json
    foreach ($f in @('handoff/surface_layers.json') + @($js.layers | ForEach-Object { 'handoff/' + $_.mask })) { if (& $differs $f) { $paint += $f } }
    if (& $differs 'satellite_map.png') { $paint += 'satellite_map.png' }
    if ($rec.paint -ne $now.paint) { $paint += 'Write-SurfaceLayers.ps1' }
    if ($rec.satellite -ne $now.satellite) { $paint += 'Write-SatelliteMap.ps1' }

    foreach ($f in $script:BBObjectFiles) { if (& $differs "objects/$f") { $obj += "objects/$f" } }
    [pscustomobject]@{ Build = @($build); Paint = @($paint); Objects = @($obj) }
}

# One hash over everything a picture of the world depends on (the addon's
# terrain, layers, resources): a shot taken at another hash shows another world.
function Get-BBWorldHash([string] $AddonDir, [string] $World) {
    $files = @()
    foreach ($d in 'Terrain', "${World}_Layers", 'Terrains', 'Configs') {
        $p = Join-Path $AddonDir $d
        if (Test-Path -LiteralPath $p) { $files += @(Get-ChildItem -LiteralPath $p -Recurse -File -Force | Where-Object { $_.Extension -ne '.meta' }) }
    }
    $ent = Join-Path $AddonDir "$World.ent"
    if (Test-Path -LiteralPath $ent) { $files += Get-Item -LiteralPath $ent }
    $root = [IO.Path]::GetFullPath($AddonDir).TrimEnd('\')
    $lines = @($files | ForEach-Object { $_.FullName.Substring($root.Length) + ' ' + (Get-BBHash $_.FullName) } | Sort-Object)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($lines -join "`n")) | ForEach-Object { $_.ToString('x2') }) -join '' }
    finally { $sha.Dispose() }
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

# Workbench processes whose project cannot be told from their command line (one
# opened from the launcher and switched by hand, or run as administrator): any
# of them may have this addon open.
function Get-BBUnknownWorkbench {
    if ($env:BIOME_BRAIN_TEST_IGNORE_WORKBENCH) { return @() }      # the tests: whatever runs on the PC is not theirs
    @(Get-CimInstance Win32_Process -Filter "Name LIKE 'ArmaReforgerWorkbench%'" -ErrorAction SilentlyContinue |
        Where-Object { "$($_.CommandLine)" -notmatch '(?i)-gproj\s' })
}

# Asks a Workbench this run started to close, as a person would (never kills
# it). Says what its window showed each time it was asked. $true: it closed.
function Close-BBWorkbench($Process) {
    foreach ($n in 1..4) {
        $Process.Refresh()
        if ($Process.HasExited) { return $true }
        Write-Host ("closing Workbench (pid {0}), try {1}: window '{2}'" -f $Process.Id, $n, $Process.MainWindowTitle)
        [void]$Process.CloseMainWindow(); [void]$Process.WaitForExit(20000)
    }
    $Process.Refresh()
    [bool]$Process.HasExited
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

# Keep the files $Rel of $To (and which do not exist) under $Backup. Changes
# nothing in $To. Returns the entries Restore-BBFiles takes.
function Backup-BBFiles([string] $To, [string[]] $Rel, [string] $Backup) {
    foreach ($r in $Rel) {
        if (-not $r) { continue }
        $dst = Join-Path $To $r
        $had = Test-Path -LiteralPath $dst -PathType Leaf
        if ($had) {
            $bk = Join-Path $Backup $r
            New-Item -ItemType Directory -Force (Split-Path $bk) | Out-Null
            Copy-Item -LiteralPath $dst $bk -Force
        }
        [pscustomobject]@{ Path = $dst; Backup = $(if ($had) { Join-Path $Backup $r } else { $null }) }
    }
}

# Copy the listed relative paths from $From to $To.
function Copy-BBFiles([string] $From, [string] $To, [string[]] $Rel) {
    foreach ($r in $Rel) {
        if (-not $r) { continue }
        $dst = Join-Path $To $r
        New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
        Copy-Item -LiteralPath (Join-Path $From $r) $dst -Force
    }
}

# Put files back as Backup-BBFiles found them.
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
