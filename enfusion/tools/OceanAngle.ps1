# The open-sea swell angle of a map, for Build-EnfusionMap.ps1 and
# Update-Atmosphere.ps1 (dot-sourced by both).
#
# A bundle's manifest.json names where the swell comes from (ocean.swell_from_deg,
# a compass bearing). OceanWindAngle in BB_OceanSimSwell_01.emat is worked out
# from it HERE, with the convention below, and never taken from the manifest's
# stored ocean.wind_angle: that number was worked out under the convention of
# the day the bundle was made, and a corrected convention must reach old
# bundles too. The word must be the same as ANGLE_CONVENTION in
# src/biome_brain/ocean.py (tests/test_ocean.py holds them equal).
$BBOceanAngleConvention = 'math_to'

function Get-BBOceanWindAngle([double] $SwellFrom, [string] $Convention = $BBOceanAngleConvention) {
    $a = switch ($Convention) {
        'compass_from' { $SwellFrom }
        'compass_to'   { $SwellFrom + 180 }
        'math_to'      { 270 - $SwellFrom }
        'math_from'    { 90 - $SwellFrom }
        default        { throw "unknown ocean angle convention '$Convention'" }
    }
    $a = (($a % 360) + 360) % 360
    [math]::Round($a, 1) % 360
}

# @{ Angle = OceanWindAngle text or $null (keep the file as shipped); Note = a line to print }
function Resolve-BBOceanAngle([string] $Manifest) {
    $r = @{ Angle = $null; Note = $null }
    if (-not $Manifest -or -not (Test-Path -LiteralPath $Manifest)) { return $r }
    $m = Get-Content -LiteralPath $Manifest -Raw | ConvertFrom-Json
    $ocean = $m.PSObject.Properties['ocean']
    if ($ocean -and $ocean.Value -and $null -ne $ocean.Value.swell_from_deg) {
        $angle = Get-BBOceanWindAngle ([double]$ocean.Value.swell_from_deg)
        $r.Angle = $angle.ToString([Globalization.CultureInfo]::InvariantCulture)
        $r.Note = "ocean: swell from $($ocean.Value.swell_from_deg) degrees ($($ocean.Value.swell_source)), OceanWindAngle $($r.Angle)"
        return $r
    }
    $elev = $m.PSObject.Properties['elevation']
    if ($elev -and $elev.Value -and $null -ne $elev.Value.ocean_cells -and $elev.Value.ocean_cells -gt 0) {
        $r.Note = ("WARNING: this bundle was made before maps named their swell (no 'ocean' in manifest.json), so " +
            "the sea keeps the shipped north-west swell. On a coast that does not face west, export the bundle again.")
    }
    $r
}
