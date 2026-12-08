<#
.SYNOPSIS
  Create an Enfusion addon with a world and an empty terrain, without Workbench.

.DESCRIPTION
  Writes everything Workbench's "New addon", "New world" and the terrain entity's
  "Create new terrain" produce, as files:

    <AddonDir>/addon.gproj                      GameProject (depends on Arma Reforger)
    <AddonDir>/<World>.ent (+ .meta)            empty world file
    <AddonDir>/<World>_Layers/default.layer     GenericWorldEntity + GenericTerrainEntity "Terrain"
    <AddonDir>/Terrain/Terrain.terr (+ .meta)   terrain header
    <AddonDir>/Terrain/.EditorData/*.bterr      editor heights (float32, metres)
    <AddonDir>/Terrain/.Data/*.ttile            runtime tiles (uint16 heights + block data)

  The terrain is flat at 0 m, like a freshly created one. Write heights into it
  with Write-TerrainHeights.ps1 (it also updates the per-block bounds). Formats
  were checked byte-for-byte against terrains Workbench 1.9 created itself.

  Open it with: ./Start-Workbench.ps1 -Gproj "<AddonDir>/addon.gproj"

.EXAMPLE
  ./New-BiomeBrainAddon.ps1 -AddonDir "$HOME/Documents/My Games/ArmaReforgerWorkbench/addons/point sur" -Title "Point Sur"
#>
param(
    [Parameter(Mandatory)] [string] $AddonDir,
    [string] $Title,
    [string] $World = 'world',
    # Terrain size in cells per side. Must be a multiple of 128.
    [int] $Cells = 2048,
    # Metres per cell: the heightmap.asc cellsize. Big maps use 2, as Bohemia's
    # Everon, Arland and Kolguyev do.
    [ValidateRange(0.5, 8)] [double] $CellSize = 1,
    [string] $Id,
    [switch] $Force
)
$ErrorActionPreference = 'Stop'
if ($Cells % 128 -ne 0) { throw "-Cells must be a multiple of 128 (tile size), got $Cells" }
if (-not $Title) { $Title = Split-Path $AddonDir -Leaf }
if (-not $Id) { $Id = ($Title -replace '[^A-Za-z0-9_]', '') }
if ((Test-Path $AddonDir) -and (Get-ChildItem $AddonDir -Force | Select-Object -First 1) -and -not $Force) {
    throw "$AddonDir is not empty (use -Force to write into it anyway)"
}

Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Text;

public static class BBTerrainFactory
{
    // Fixed layout of a Workbench 1.9 terrain: 33-vertex blocks, 4x4 blocks per tile.
    const int BlockVerts = 33, BlocksPerTile = 4, Step = 128, TV = 129;
    const float Scale = 0.03125f, Zero = -204.78125f;
    const string DefaultMaterial = "{E755137CEA663544}system/terrain/default.emat";

    static void BE(BinaryWriter w, int v) { w.Write((byte)(v >> 24)); w.Write((byte)(v >> 16)); w.Write((byte)(v >> 8)); w.Write((byte)v); }
    static void Tag(BinaryWriter w, string t) { w.Write(Encoding.ASCII.GetBytes(t)); }

    // FORM container: "FORM" BE(size) type, then chunks: tag BE(size) payload (padded to even)
    static byte[] Form(string type, params object[] chunks)
    {
        var body = new MemoryStream(); var w = new BinaryWriter(body);
        Tag(w, type);
        for (int i = 0; i < chunks.Length; i += 2)
        {
            byte[] p = (byte[])chunks[i + 1];
            Tag(w, (string)chunks[i]); BE(w, p.Length); w.Write(p);
            if (p.Length % 2 == 1) w.Write((byte)0);
        }
        var o = new MemoryStream(); var ow = new BinaryWriter(o);
        Tag(ow, "FORM"); BE(ow, (int)body.Length); ow.Write(body.ToArray());
        return o.ToArray();
    }
    static byte[] Le(params object[] vals)
    {
        var m = new MemoryStream(); var w = new BinaryWriter(m);
        foreach (var v in vals) { if (v is int) w.Write((int)v); else if (v is float) w.Write((float)v); else if (v is ushort) w.Write((ushort)v); else if (v is byte[]) w.Write((byte[])v); }
        return m.ToArray();
    }
    static byte[] Vers() { return Le(9); }

    public static string Create(string terrDir, int cells, float cell)
    {
        int verts = cells + 1, tiles = cells / Step, blocksX = tiles * BlocksPerTile;
        Directory.CreateDirectory(Path.Combine(terrDir, ".Data"));
        Directory.CreateDirectory(Path.Combine(terrDir, ".EditorData"));

        // Terrain.terr: VERS, HEAD, TEXS (none), MATS (default material), GRAS
        byte[] mat = Encoding.ASCII.GetBytes(DefaultMaterial);
        byte[] mats = Le((ushort)8, mat.Length + 1, mat, new byte[] { 0 });
        File.WriteAllBytes(Path.Combine(terrDir, "Terrain.terr"), Form("TERR",
            "VERS", Vers(),
            "HEAD", Le(verts, verts, BlockVerts, BlocksPerTile, cell, Scale, Zero, 9),
            "TEXS", new byte[6],
            "MATS", mats,
            "GRAS", Le(10f, (ushort)0)));

        // .EditorData/Terrain.bterr: global editor header
        File.WriteAllBytes(Path.Combine(terrDir, ".EditorData", "Terrain.bterr"), Form("EDTR",
            "VERS", Vers(),
            "HEAD", Le(verts, verts, 0, 0, 1f, 0, 0)));

        // per tile, flat at 0 m
        ushort q0 = (ushort)Math.Round((0 - Zero) / Scale);
        byte[] hght = new byte[TV * TV * 2];
        for (int i = 0; i < TV * TV; i++) { hght[2 * i] = (byte)q0; hght[2 * i + 1] = (byte)(q0 >> 8); }
        var berr = new MemoryStream(); var bw = new BinaryWriter(berr);
        for (int b = 0; b < BlocksPerTile * BlocksPerTile; b++)
        {
            bw.Write((float)q0); bw.Write((float)q0); bw.Write(0f); bw.Write(0f);
            bw.Write(1e6f); bw.Write(1e6f); bw.Write(1e6f); bw.Write(1e6f);
            bw.Write(q0 * Scale);
        }
        byte[] data = new byte[TV * TV * 4];

        for (int tz = 0; tz < tiles; tz++)
            for (int tx = 0; tx < tiles; tx++)
            {
                int n = tz * tiles + tx;
                var lrs = new MemoryStream(); var lw = new BinaryWriter(lrs);
                for (int bz = 0; bz < BlocksPerTile; bz++)
                    for (int bx = 0; bx < BlocksPerTile; bx++)
                    { lw.Write((tz * BlocksPerTile + bz) * blocksX + tx * BlocksPerTile + bx); lw.Write(1); }
                // TMAT: one BMAT per block, global block x/z, material index 1
                var tmat = new MemoryStream(); var tw = new BinaryWriter(tmat);
                for (int bz = 0; bz < BlocksPerTile; bz++)
                    for (int bx = 0; bx < BlocksPerTile; bx++)
                    { Tag(tw, "BMAT"); BE(tw, 8); tw.Write((ushort)(tx * BlocksPerTile + bx)); tw.Write((ushort)(tz * BlocksPerTile + bz)); tw.Write(1); }
                File.WriteAllBytes(Path.Combine(terrDir, ".Data", "Terrain_" + n + ".ttile"), Form("TERR",
                    "VERS", Vers(), "HGHT", hght, "BERR", berr.ToArray(), "LRS2", lrs.ToArray(), "TMAT", tmat.ToArray()));
                File.WriteAllBytes(Path.Combine(terrDir, ".EditorData", "Terrain_" + n + ".bterr"), Form("EDTR",
                    "VERS", Vers(), "DATA", data));
            }
        return string.Format(System.Globalization.CultureInfo.InvariantCulture,
            "terrain: {0}x{0} vertices, {1}x{1} tiles, {2} m cells", verts, tiles, cell);
    }
}
'@

function New-Guid64 { -join ((1..16) | ForEach-Object { '{0:X}' -f (Get-Random -Maximum 16) }) }
function Write-Text([string] $Path, [string] $Text) {
    New-Item -ItemType Directory -Force (Split-Path $Path -Parent) | Out-Null
    [IO.File]::WriteAllText($Path, $Text.Replace("`r`n", "`n"), (New-Object Text.UTF8Encoding $false))
}

New-Item -ItemType Directory -Force $AddonDir | Out-Null
$AddonDir = (Resolve-Path $AddonDir).Path

# --- addon ---
Write-Text "$AddonDir/addon.gproj" @"
GameProject {
 ID "$Id"
 GUID "$(New-Guid64)"
 TITLE "$Title"
 Dependencies {
  "58D0FB3206B6F859"
 }
}
"@

# --- world: empty .ent, its meta, and the default layer with the world + terrain entities ---
$platforms = 'XBOX_ONE', 'XBOX_SERIES', 'PS4', 'PS5', 'HEADLESS'
$entMeta = "MetaFileClass {`n Name `"{$(New-Guid64)}$World.ent`"`n Configurations {`n  ENTResourceClass PC {`n  }`n"
foreach ($p in $platforms) { $entMeta += "  ENTResourceClass $p : PC {`n  }`n" }
$entMeta += " }`n}`n"
Write-Text "$AddonDir/$World.ent" ''
Write-Text "$AddonDir/$World.ent.meta" $entMeta
Write-Text "$AddonDir/${World}_Layers/default.layer" "GenericWorldEntity world {`n}`nGenericTerrainEntity Terrain {`n}`n"

# --- terrain ---
$terrDir = Join-Path $AddonDir 'Terrain'
Write-Host ([BBTerrainFactory]::Create($terrDir, $Cells, [float]$CellSize))
$conf = @{
    LayerSource  = @{ PC = 'A59F335F96C4442F'; XBOX_ONE = '9843D16A29542D5A'; XBOX_SERIES = '2071F9D39E062268'; PS4 = '4C431036F57D4D58'; PS5 = 'BA3AFE83BEFD6794'; HEADLESS = '3B38AD285230D19F' }
    NormalSource = @{ PC = '835E083C88C3D9C3'; XBOX_ONE = '6C5EFFA712A52100'; XBOX_SERIES = '90ADE65A903F3042'; PS4 = '6F6E5A1432381FD2'; PS5 = '5CEA2418C9F889F8'; HEADLESS = 'EAB38BDFD096C0A6' }
    SuperSource  = @{ PC = 'CBA1266690ABD336'; XBOX_ONE = 'F67DC4532F3BBA43'; XBOX_SERIES = '4E4FECEA9869B571'; PS4 = '227D050FF312DA41'; PS5 = 'D404EBBAB892F08D'; HEADLESS = '5506B811545F4686' }
}
$kind = @{ LayerSource = 'TextureTerrainLayer'; NormalSource = 'TextureTerrainNormal'; SuperSource = 'TextureTerrainSuper' }
$tm = "MetaFileClass {`n Name `"{$(New-Guid64)}Terrain/Terrain.terr`"`n Configurations {`n"
foreach ($p in @('PC') + $platforms) {
    $tm += if ($p -eq 'PC') { "  TerrainResourceClass PC {`n   BlocksPerTile 4`n   TerrainSurfaceBits 8`n   TilesCount $([int][Math]::Pow($Cells / 128, 2))`n" } else { "  TerrainResourceClass $p : PC {`n" }
    foreach ($s in 'LayerSource', 'NormalSource', 'SuperSource') {
        $tm += "   $s SourceTextureClass `"{$(New-Guid64)}`" : `"{$($conf[$s][$p])}Configs/System/ResourceTypes/$p/$($kind[$s]).conf`" {`n   }`n"
    }
    $tm += "  }`n"
}
$tm += " }`n}`n"
Write-Text "$terrDir/Terrain.terr.meta" $tm

Write-Host "addon '$Title' (ID $Id) at $AddonDir; world $World.ent"
Write-Host "open: ./Start-Workbench.ps1 -Gproj `"$(Join-Path $AddonDir 'addon.gproj')`""
