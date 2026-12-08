<#
.SYNOPSIS
  Write a Biome Brain heightmap.asc straight into an Enfusion terrain's tile files.

.DESCRIPTION
  Workbench 1.9 refuses WorldEditorAPI.SetTerrainSurfaceTile from a plugin, so this
  writes the terrain on disk instead. Close the world in Workbench first (do not
  save it afterwards from a session that still has the old heights loaded).

  A terrain folder (made once by right-click GenericTerrainEntity -> Create new
  terrain) holds:
    <Name>.terr                     FORM/TERR, HEAD chunk at byte 32:
                                    int32 vertsX, int32 vertsZ, int32 blockVerts,
                                    int32 blocksPerTile, float cell, float heightScale,
                                    float zeroOffset
    .EditorData/<Name>_<N>.bterr    FORM/EDTR, DATA chunk at byte 32:
                                    float32[tv*tv] heights in metres (editor source)
    .Data/<Name>_<N>.ttile          FORM/TERR, HGHT chunk at byte 32:
                                    uint16[tv*tv] = round((h - zeroOffset) / heightScale)
  Tile N = tz * tilesX + tx, tz = 0 at the south edge. Inside a tile, sample
  (lx, lz) is at index lz * tv + lx, lz = 0 at the tile's south edge. Tiles share
  edge vertices: tv = 129, step 128. Chunk sizes in FORM headers are big-endian,
  payloads little-endian. Formats were confirmed against tiles the editor itself
  wrote from the same .asc (big sur test 4).

  A terrain holds -204.8..1843.2 m. Heights outside that (a real sea floor
  drops to hundreds of metres) are clamped in both files, and the count is
  reported as "clipped".

  heightmap.asc row 0 is the north edge. A file one sample short of the terrain's
  vertex count (N samples for N cells) repeats its last north/east row, the same
  as the editor's own .asc importer does.

  Once the tiles are written it leaves heights_check.txt beside the .asc: the
  grid header and the five heights the import plugin reads back (corners and
  centre), so a headless import does not parse the whole file in script.

.EXAMPLE
  ./Write-TerrainHeights.ps1 -Asc .../source/map-coastal-full/heightmap.asc -TerrainDir ".../big sur test 5/Terrain"
#>
param(
    [Parameter(Mandatory)] [string] $Asc,
    [Parameter(Mandatory)] [string] $TerrainDir,
    [switch] $NoBackup,
    # Outside the addon on purpose: a copy inside it would duplicate the terrain's resource GUIDs.
    [string] $BackupRoot = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'BiomeBrain backups'),
    # older backups of the same terrain are deleted (each is a full copy, ~165 MB for 2 km)
    [ValidateRange(1, 100)] [int] $KeepBackups = 3
)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Globalization;

public static class BBTerrainWriter
{
    static int BE32(byte[] b, int o) { return (b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]; }

    public static string Run(string ascPath, string terrDir)
    {
        string terr = Directory.GetFiles(terrDir, "*.terr")[0];
        string name = Path.GetFileNameWithoutExtension(terr);
        byte[] h = File.ReadAllBytes(terr);
        if (System.Text.Encoding.ASCII.GetString(h, 24, 4) != "HEAD")
            throw new Exception("Unexpected .terr layout (no HEAD chunk at byte 24)");
        int vx = BitConverter.ToInt32(h, 32), vz = BitConverter.ToInt32(h, 36);
        int blockVerts = BitConverter.ToInt32(h, 40), blocksPerTile = BitConverter.ToInt32(h, 44);
        float cell = BitConverter.ToSingle(h, 48), scale = BitConverter.ToSingle(h, 52), zero = BitConverter.ToSingle(h, 56);
        int step = (blockVerts - 1) * blocksPerTile;    // 32 * 4 = 128
        int tv = step + 1;                              // 129
        int tilesX = (vx - 1) / step, tilesZ = (vz - 1) / step;

        // a check file from an earlier run must not outlive a failed write
        string check = Path.Combine(Path.GetDirectoryName(ascPath), "heights_check.txt");
        File.Delete(check);

        // --- read asc (row 0 = north) ---
        int cols = 0, rows = 0; float acell = 0, nodata = -9999;
        float[] grid;
        using (var r = new StreamReader(ascPath))
        {
            for (int i = 0; i < 6; i++)
            {
                var t = r.ReadLine().Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                string k = t[0].ToLowerInvariant();
                if (k == "ncols") cols = int.Parse(t[1]);
                else if (k == "nrows") rows = int.Parse(t[1]);
                else if (k == "cellsize") acell = float.Parse(t[1], CultureInfo.InvariantCulture);
                else if (k == "nodata_value") nodata = float.Parse(t[1], CultureInfo.InvariantCulture);
            }
            grid = new float[cols * rows];
            for (int rr = 0; rr < rows; rr++)
            {
                var t = r.ReadLine().Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                if (t.Length < cols) throw new Exception("asc row " + rr + " has " + t.Length + " values, expected " + cols);
                for (int c = 0; c < cols; c++)
                {
                    float v = float.Parse(t[c], CultureInfo.InvariantCulture);
                    grid[rr * cols + c] = v == nodata ? 0f : v;
                }
            }
        }
        if (Math.Abs(acell - cell) > 0.001f) throw new Exception("cell size: terrain " + cell + " m, asc " + acell + " m");
        if (!(vx == cols || vx == cols + 1) || !(vz == rows || vz == rows + 1))
            throw new Exception("grid: terrain " + vx + "x" + vz + " vertices, asc " + cols + "x" + rows + " samples");

        float lo = 1e9f, hi = -1e9f;
        float maxH = zero + 65535 * scale;
        int clipped = 0;
        var fbuf = new byte[tv * tv * 4];
        var ubuf = new byte[tv * tv * 2];
        for (int tz = 0; tz < tilesZ; tz++)
        for (int tx = 0; tx < tilesX; tx++)
        {
            for (int lz = 0; lz < tv; lz++)
            {
                int gz = Math.Min(tz * step + lz, rows - 1);
                int row = rows - 1 - gz;
                for (int lx = 0; lx < tv; lx++)
                {
                    int gx = Math.Min(tx * step + lx, cols - 1);
                    float v = grid[row * cols + gx];
                    if (v < lo) lo = v; if (v > hi) hi = v;
                    // clamp both files alike, so the editor's heights and the
                    // game's tiles never disagree
                    if (v < zero) { v = zero; clipped++; } else if (v > maxH) { v = maxH; clipped++; }
                    int i = lz * tv + lx;
                    Buffer.BlockCopy(BitConverter.GetBytes(v), 0, fbuf, i * 4, 4);
                    ushort u = (ushort)Math.Max(0, Math.Min(65535, Math.Round((v - zero) / scale)));
                    ubuf[i * 2] = (byte)(u & 0xFF); ubuf[i * 2 + 1] = (byte)(u >> 8);
                }
            }
            int n = tz * tilesX + tx;
            Patch(Path.Combine(terrDir, ".EditorData", name + "_" + n + ".bterr"), "DATA", fbuf);
            string tile = Path.Combine(terrDir, ".Data", name + "_" + n + ".ttile");
            Patch(tile, "HGHT", ubuf);
            PatchBounds(tile, ubuf, tv, blockVerts - 1, scale);
        }

        // the points BB_ImportBundlePlugin.c's SelfCheck reads, in its order
        // (SW, SE, NW, NE, centre): "height <metres> <gx east> <gz north>"
        int[] gxs = { 2, cols - 3, 2, cols - 3, cols / 2 };
        int[] gzs = { 2, 2, rows - 3, rows - 3, rows / 2 };
        var lines = new System.Collections.Generic.List<string>();
        lines.Add("ncols " + cols);
        lines.Add("nrows " + rows);
        lines.Add("cellsize " + acell.ToString(CultureInfo.InvariantCulture));
        for (int i = 0; i < gxs.Length; i++)
            lines.Add(string.Format(CultureInfo.InvariantCulture, "height {0:0.###} {1} {2}",
                grid[(rows - 1 - gzs[i]) * cols + gxs[i]], gxs[i], gzs[i]));
        File.WriteAllLines(check, lines.ToArray());

        return string.Format(CultureInfo.InvariantCulture,
            "terrain '{0}': {1}x{2} vertices, {3}x{4} tiles of {5}, cell {6} m, range {7:0.###}..{8:0.###} m; asc {9}x{10}, heights {11:0.##}..{12:0.##} m; clipped {13}",
            name, vx, vz, tilesX, tilesZ, tv, cell, zero, maxH, cols, rows, lo, hi, clipped);
    }

    // BERR holds 9 floats per block: min q, max q, then LOD error terms, then the
    // block's centre vertex height in metres above zeroOffset. Fresh terrains
    // store "not computed" error terms (0, 0, 1e6 x4), which the engine accepts;
    // we keep those and refresh the bounds, which culling depends on.
    static void PatchBounds(string path, byte[] ubuf, int tv, int cells, float scale)
    {
        byte[] b = File.ReadAllBytes(path);
        int o = 32 + BE32(b, 28); if (o % 2 == 1) o++;   // after HGHT
        if (System.Text.Encoding.ASCII.GetString(b, o, 4) != "BERR")
            throw new Exception(path + ": expected BERR after HGHT");
        int per = (tv - 1) / cells;
        if (BE32(b, o + 4) != per * per * 36)
            throw new Exception(path + ": BERR is " + BE32(b, o + 4) + " bytes, expected " + (per * per * 36));
        for (int bz = 0; bz < per; bz++)
        for (int bx = 0; bx < per; bx++)
        {
            int mn = 65535, mx = 0;
            for (int z = 0; z <= cells; z++)
            for (int x = 0; x <= cells; x++)
            {
                int i = (bz * cells + z) * tv + bx * cells + x;
                int v = ubuf[2 * i] | (ubuf[2 * i + 1] << 8);
                if (v < mn) mn = v; if (v > mx) mx = v;
            }
            int e = o + 8 + (bz * per + bx) * 36;
            Buffer.BlockCopy(BitConverter.GetBytes((float)mn), 0, b, e, 4);
            Buffer.BlockCopy(BitConverter.GetBytes((float)mx), 0, b, e + 4, 4);
            int ci = (bz * cells + cells / 2) * tv + bx * cells + cells / 2;
            float centre = (ubuf[2 * ci] | (ubuf[2 * ci + 1] << 8)) * scale;
            Buffer.BlockCopy(BitConverter.GetBytes(centre), 0, b, e + 32, 4);
        }
        File.WriteAllBytes(path, b);
    }

    static void Patch(string path, string chunk, byte[] payload)
    {
        byte[] b = File.ReadAllBytes(path);
        if (System.Text.Encoding.ASCII.GetString(b, 24, 4) != chunk)
            throw new Exception(path + ": expected " + chunk + " chunk at byte 24");
        int size = BE32(b, 28);
        if (size != payload.Length)
            throw new Exception(path + ": " + chunk + " is " + size + " bytes, expected " + payload.Length);
        Buffer.BlockCopy(payload, 0, b, 32, payload.Length);
        File.WriteAllBytes(path, b);
    }
}
'@

$TerrainDir = (Resolve-Path $TerrainDir).Path
if (-not $NoBackup) {
    New-Item -ItemType Directory -Force $BackupRoot | Out-Null
    $addon = Split-Path (Split-Path $TerrainDir -Parent) -Leaf
    $bak = Join-Path $BackupRoot ("$addon-" + (Split-Path $TerrainDir -Leaf) + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    Copy-Item $TerrainDir $bak -Recurse
    Write-Host "backup: $bak"
    # keep only the newest $KeepBackups for this terrain (each is a full copy)
    $prefix = "$addon-" + (Split-Path $TerrainDir -Leaf) + '-'
    $old = Get-ChildItem $BackupRoot -Directory | Where-Object { $_.Name.StartsWith($prefix) } |
        Sort-Object Name -Descending | Select-Object -Skip $KeepBackups
    foreach ($d in $old) { Remove-Item $d.FullName -Recurse -Force; Write-Host "removed old backup: $($d.Name)" }
}
Write-Host ([BBTerrainWriter]::Run((Resolve-Path $Asc).Path, $TerrainDir))
