# Build progress for Build-EnfusionMap.ps1 -Resume: the steps of a build that
# are saved in the world, and a signature of the bundle and options they came
# from. Dot-source it. A resume against a changed bundle is refused, so a
# rebuilt bundle never mixes with tiles imported from the old one.

function Get-BundleSignature([string] $Bundle, [hashtable] $Options) {
    # size and time of every file the import reads (hashing a 2 GB heightmap
    # would cost more than it saves), plus the options that change the result
    $files = @('heightmap.asc', 'report.json', 'roads.layer', 'road_markings.layer', 'rivers.layer', 'satellite_map.png',
               'handoff/vegetation_outlines.txt', 'handoff/surface_layers.json')
    $files += @(Get-ChildItem (Join-Path $Bundle 'objects') -Filter *.csv -ErrorAction SilentlyContinue |
                ForEach-Object { 'objects/' + $_.Name })
    $parts = @(foreach ($f in ($files | Sort-Object)) {
        $p = Join-Path $Bundle $f
        if (Test-Path $p) { $i = Get-Item $p; "$f $($i.Length) $($i.LastWriteTimeUtc.Ticks)" } else { "$f -" }
    })
    $parts += @($Options.Keys | Sort-Object | ForEach-Object { "$_=$($Options[$_])" })
    $sha = [Security.Cryptography.SHA256]::Create()
    try { ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($parts -join "`n")) | ForEach-Object { $_.ToString('x2') }) -join '' }
    finally { $sha.Dispose() }
}

# The steps already done, or none when there is no progress file. Throws when
# the file is from another bundle or other options.
function Read-BuildProgress([string] $Path, [string] $Signature) {
    if (-not (Test-Path $Path)) { return @() }
    $p = Get-Content $Path -Raw | ConvertFrom-Json
    if ($p.signature -ne $Signature) {
        throw "the bundle or the build options changed since $Path was written, so its saved tiles would mix two builds. Build into a new -AddonDir (and -World) to start over."
    }
    return @($p.done)
}

# Record one step as saved. Written to a temporary file and moved into place,
# so a crash mid-write never leaves a broken progress file.
function Add-BuildProgress([string] $Path, [string] $Signature, [string] $Step) {
    $done = @()
    if (Test-Path $Path) {
        $p = Get-Content $Path -Raw | ConvertFrom-Json
        if ($p.signature -eq $Signature) { $done = @($p.done) }
    }
    if ($done -notcontains $Step) { $done += $Step }
    $tmp = "$Path.tmp"
    [IO.File]::WriteAllText($tmp, (ConvertTo-Json @{ signature = $Signature; done = $done } -Depth 3))
    Move-Item $tmp $Path -Force
}
