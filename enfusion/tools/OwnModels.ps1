# Biome Brain's own models that ship as .fbx files (enfusion/models, in the
# folders they have in the addon; their .meta and GUID are in enfusion/addon).
# Build-EnfusionMap.ps1 dot-sources this and has Workbench make the game's file
# (.xob) of each, so a changed model needs no hand work. Workbench writes no new
# .xob when nothing changed: what each was made from is noted in the addon
# (source\own_models.txt), and a model that is up to date is left alone.

function Import-BBOwnModels([string] $Models, [string] $AddonDir, [scriptblock] $Invoke, [int] $WaitSec = 60) {
    # $Invoke: one NET API call (function name, parameters), answers with its Result
    $noteFile = Join-Path $AddonDir 'source\own_models.txt'
    $notes = @{}
    if (Test-Path -LiteralPath $noteFile) {
        foreach ($l in Get-Content -LiteralPath $noteFile) { $k, $v = $l -split '\|', 2; if ($v) { $notes[$k] = $v } }
    }
    function Get-Mark([string[]] $Files) {
        ($Files | ForEach-Object { if (Test-Path -LiteralPath $_) { (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash.Substring(0, 16) } else { 'none' } }) -join ' '
    }
    $same = 0
    $root = (Resolve-Path -LiteralPath $Models).Path.TrimEnd('\', '/')
    foreach ($f in @(Get-ChildItem -LiteralPath $root -Recurse -File -Filter *.fbx)) {
        $fbx = Join-Path $AddonDir $f.FullName.Substring($root.Length + 1)
        $xob = [IO.Path]::ChangeExtension($fbx, '.xob')
        $was = if (Test-Path -LiteralPath $xob) { (Get-Item -LiteralPath $xob).LastWriteTimeUtc } else { $null }
        $why = $null
        $key = $f.FullName.Substring($root.Length + 1)
        $from = Get-Mark $f.FullName, "$xob.meta"         # before Workbench touches the .meta
        if ($was -and $notes[$key] -eq "$from $(Get-Mark $xob)") { $same++; continue }
        # without the .meta Workbench would stop on its "model or animation" question
        if (-not (Test-Path -LiteralPath "$xob.meta")) { $why = "$([IO.Path]::GetFileName($xob)).meta is missing" }
        else {
            Copy-Item -LiteralPath $f.FullName -Destination $fbx -Force
            $end = (Get-Date).AddSeconds($WaitSec)
            do {                                  # a running Workbench takes a moment to see new files
                try { $why = [string](& $Invoke 'BB_ImportSource' @{ AbsPath = $fbx; OutPath = $xob }) } catch { $why = $_.Exception.Message }
                $sees = $why -notmatch 'does not see'
                if (-not $sees) { Start-Sleep -Milliseconds 500 }
            } until ($sees -or (Get-Date) -gt $end)
            if ($why -notmatch 'ERROR|failed') {
                while ((Get-Date) -le $end) {
                    if ((Test-Path -LiteralPath $xob) -and (Get-Item -LiteralPath $xob).LastWriteTimeUtc -ne $was) { $why = $null; break }
                    Start-Sleep -Milliseconds 200
                }
                if ($why) { $why = 'Workbench wrote no new .xob, see its console.log' }
            }
        }
        if (-not $why) {
            Start-Sleep -Milliseconds 200         # the file is whole
            $notes[$key] = "$from $(Get-Mark $xob)"
            [void](New-Item -ItemType Directory -Force (Split-Path $noteFile))
            $notes.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)|$($_.Value)" } | Set-Content -LiteralPath $noteFile -Encoding UTF8
            "$($f.BaseName): made from its .fbx"
        }
        elseif ($was) { "WARNING: $($f.BaseName): the model already in the addon stays ($why)" }
        else { "WARNING: $($f.BaseName): no model, it will be invisible on the map ($why)" }
    }
    if ($same) { "$same model(s) are up to date" }
}
