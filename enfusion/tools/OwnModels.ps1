# Biome Brain's own models that ship as .fbx files (enfusion/models, in the
# folders they have in the addon; their .meta and GUID are in enfusion/addon).
# Build-EnfusionMap.ps1 dot-sources this and has Workbench make the game's file
# (.xob) of each in every build, so a changed model needs no hand work.

function Import-BBOwnModels([string] $Models, [string] $AddonDir, [scriptblock] $Invoke, [int] $WaitSec = 60) {
    # $Invoke: one NET API call (function name, parameters), answers with its Result
    $root = (Resolve-Path -LiteralPath $Models).Path.TrimEnd('\', '/')
    foreach ($f in @(Get-ChildItem -LiteralPath $root -Recurse -File -Filter *.fbx)) {
        $fbx = Join-Path $AddonDir $f.FullName.Substring($root.Length + 1)
        $xob = [IO.Path]::ChangeExtension($fbx, '.xob')
        $was = if (Test-Path -LiteralPath $xob) { (Get-Item -LiteralPath $xob).LastWriteTimeUtc } else { $null }
        $why = $null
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
        if (-not $why) { "$($f.BaseName): made from its .fbx" }
        elseif ($was) { "WARNING: $($f.BaseName): the model already in the addon stays ($why)" }
        else { "WARNING: $($f.BaseName): no model, it will be invisible on the map ($why)" }
    }
}
