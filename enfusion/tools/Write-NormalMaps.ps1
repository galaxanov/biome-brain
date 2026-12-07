<#
.SYNOPSIS
  Generate an Enfusion terrain's normal maps from its heights, without the
  editor's Terrain Tool > Manage > Generate Normal Map dialog.

.DESCRIPTION
  Reads every tile's heights (.Data/<Name>_<N>.ttile, HGHT chunk), stitches them
  into one grid so slopes are continuous across tile edges, and writes per tile:
    .EditorData/<Name>_<N>_normal.dds   DDS (no DX10 header), 256x256, 32-bit BGRA,
                                        1 mip. Unit normal n = (-dh/dx, 1, -dh/dz)
                                        normalised; A = 127.5 + 127.5*nx,
                                        G = 127.5 + 127.5*nz, R = B = 0.
                                        Rows run south to north.
    .Data/<Name>_<N>_normal.edds        runtime copy the engine loads: DDS + DX10
                                        header with "ENF1", full mip chain in COPY
                                        chunks, smallest first. The editor writes
                                        BC7 (some mips LZ4-packed); this writes the
                                        same pixels uncompressed (DXGI 87).
  The encoding was fitted against normal maps the editor generated for big sur
  test 4 (correlation 0.98-0.999, mean error 1-2 of 255).

  Close the world in Workbench first (open another one): the editor keeps the
  terrain in memory and would overwrite these on its next save.

.EXAMPLE
  ./Write-NormalMaps.ps1 -TerrainDir ".../addons/point sur/Terrain"
#>
param(
    [Parameter(Mandatory)] [string] $TerrainDir,
    [int] $TexSize = 256
)
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Text;

public static class BBNormalWriter
{
    static int BE32(byte[] b, int o) { return (b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]; }

    // Offset of a chunk's payload inside an Enfusion FORM file, or -1.
    static int Chunk(byte[] b, string tag, out int size)
    {
        int o = 12;
        while (o + 8 <= b.Length)
        {
            int sz = BE32(b, o + 4);
            if (Encoding.ASCII.GetString(b, o, 4) == tag) { size = sz; return o + 8; }
            o += 8 + sz + (sz % 2);
        }
        size = 0;
        return -1;
    }

    // Legacy DDS header exactly as Workbench writes the editor normal map.
    static byte[] DdsHeader(int size)
    {
        var m = new MemoryStream(); var w = new BinaryWriter(m);
        w.Write(0x20534444); w.Write(124);
        w.Write(0x0002100F);                 // caps | height | width | pitch | pixelformat | mipcount
        w.Write(size); w.Write(size);
        w.Write(size * 4);                   // pitch
        w.Write(0); w.Write(1);              // depth, mips
        for (int i = 0; i < 11; i++) w.Write(0);
        w.Write(32); w.Write(0x41);          // pixel format: RGB | ALPHAPIXELS
        w.Write(0); w.Write(32);
        w.Write(0x00FF0000); w.Write(0x0000FF00); w.Write(0x000000FF); w.Write(unchecked((int)0xFF000000));
        w.Write(0x1000);
        for (int i = 0; i < 4; i++) w.Write(0);
        return m.ToArray();
    }

    // Runtime .edds: DX10 header with "ENF1", mips smallest first in COPY chunks.
    static byte[] Edds(byte[] bgra, int size)
    {
        var mips = new System.Collections.Generic.List<byte[]>();
        mips.Add(bgra);
        int s = size;
        while (s > 1)
        {
            byte[] prev = mips[mips.Count - 1];
            int n = s / 2;
            byte[] next = new byte[n * n * 4];
            for (int y = 0; y < n; y++)
                for (int x = 0; x < n; x++)
                {
                    // average the normal, then renormalise it
                    double nx = 0, nz = 0;
                    for (int dy = 0; dy < 2; dy++)
                        for (int dx = 0; dx < 2; dx++)
                        {
                            int p = ((2 * y + dy) * s + 2 * x + dx) * 4;
                            nx += (prev[p + 3] - 127.5) / 127.5;
                            nz += (prev[p + 1] - 127.5) / 127.5;
                        }
                    nx /= 4; nz /= 4;
                    double ny2 = Math.Max(0.0, 1 - nx * nx - nz * nz);
                    double len = Math.Sqrt(nx * nx + nz * nz + ny2);
                    if (len < 1e-6) len = 1;
                    int q = (y * n + x) * 4;
                    next[q + 1] = Enc(nz / len);
                    next[q + 3] = Enc(nx / len);
                }
            mips.Add(next);
            s = n;
        }
        int levels = mips.Count;
        var m = new MemoryStream(); var w = new BinaryWriter(m);
        w.Write(0x20534444); w.Write(124);
        w.Write(0x000A1007);                 // + MIPMAPCOUNT, LINEARSIZE
        w.Write(size); w.Write(size);
        w.Write(size * size * 4);
        w.Write(0); w.Write(levels);
        w.Write(0); w.Write(Encoding.ASCII.GetBytes("ENF1"));
        for (int i = 0; i < 9; i++) w.Write(0);
        w.Write(32); w.Write(0x4); w.Write(0x30315844);          // FOURCC "DX10"
        w.Write(32); w.Write(0x00FF0000); w.Write(0x0000FF00); w.Write(0x000000FF); w.Write(unchecked((int)0xFF000000));
        w.Write(0x401008);                   // caps: complex | mipmap | texture
        for (int i = 0; i < 4; i++) w.Write(0);
        w.Write(87);                         // DXGI_FORMAT_B8G8R8A8_UNORM (normals are linear)
        w.Write(3); w.Write(0); w.Write(1); w.Write(0);
        for (int i = levels - 1; i >= 0; i--) { w.Write(0x59504F43); w.Write(mips[i].Length); }  // "COPY"
        for (int i = levels - 1; i >= 0; i--) w.Write(mips[i]);
        return m.ToArray();
    }

    static byte Enc(double v) { return (byte)Math.Max(0, Math.Min(255, Math.Round(127.5 + 127.5 * v))); }

    public static string Run(string terrDir, int texSize)
    {
        string terr = Directory.GetFiles(terrDir, "*.terr")[0];
        string name = Path.GetFileNameWithoutExtension(terr);
        byte[] h = File.ReadAllBytes(terr);
        int hs;
        int head = Chunk(h, "HEAD", out hs);
        int verts = BitConverter.ToInt32(h, head);
        int blockCells = BitConverter.ToInt32(h, head + 8) - 1;    // 33 verts = 32 cells
        int blocks = BitConverter.ToInt32(h, head + 12);
        float cell = BitConverter.ToSingle(h, head + 16);
        float scale = BitConverter.ToSingle(h, head + 20);
        int tileCells = blockCells * blocks;
        int tiles = (verts - 1) / tileCells;
        int tv = tileCells + 1;

        // one stitched height grid, metres (the offset does not matter for slopes)
        var grid = new float[verts, verts];
        string data = Path.Combine(terrDir, ".Data");
        for (int tz = 0; tz < tiles; tz++)
            for (int tx = 0; tx < tiles; tx++)
            {
                byte[] t = File.ReadAllBytes(Path.Combine(data, name + "_" + (tz * tiles + tx) + ".ttile"));
                int sz;
                int o = Chunk(t, "HGHT", out sz);
                if (o < 0 || sz < tv * tv * 2) throw new Exception("tile " + (tz * tiles + tx) + ": no HGHT");
                for (int z = 0; z < tv; z++)
                    for (int x = 0; x < tv; x++)
                        grid[tz * tileCells + z, tx * tileCells + x] = BitConverter.ToUInt16(t, o + (z * tv + x) * 2) * scale;
            }

        // central-difference slopes at every vertex (one-sided at the map edge)
        var gx = new float[verts, verts];
        var gz = new float[verts, verts];
        for (int z = 0; z < verts; z++)
            for (int x = 0; x < verts; x++)
            {
                int x0 = Math.Max(0, x - 1), x1 = Math.Min(verts - 1, x + 1);
                int z0 = Math.Max(0, z - 1), z1 = Math.Min(verts - 1, z + 1);
                gx[z, x] = (grid[z, x1] - grid[z, x0]) / ((x1 - x0) * cell);
                gz[z, x] = (grid[z1, x] - grid[z0, x]) / ((z1 - z0) * cell);
            }

        byte[] hdr = DdsHeader(texSize);
        string ed = Path.Combine(terrDir, ".EditorData");
        double perPx = (double)tileCells / texSize;
        double steepest = 0;
        for (int tz = 0; tz < tiles; tz++)
            for (int tx = 0; tx < tiles; tx++)
            {
                byte[] pix = new byte[texSize * texSize * 4];
                for (int py = 0; py < texSize; py++)
                    for (int px = 0; px < texSize; px++)
                    {
                        // texel centre in global vertex units, bilinear between vertices
                        double u = tx * tileCells + (px + 0.5) * perPx;
                        double v = tz * tileCells + (py + 0.5) * perPx;
                        int x0 = Math.Min((int)u, verts - 2), z0 = Math.Min((int)v, verts - 2);
                        double fx = u - x0, fz = v - z0;
                        double dx = Bil(gx, x0, z0, fx, fz), dz = Bil(gz, x0, z0, fx, fz);
                        double len = Math.Sqrt(1 + dx * dx + dz * dz);
                        steepest = Math.Max(steepest, Math.Sqrt(dx * dx + dz * dz));
                        int q = (py * texSize + px) * 4;
                        pix[q + 1] = Enc(-dz / len);   // G = normal z
                        pix[q + 3] = Enc(-dx / len);   // A = normal x
                    }
                int n = tz * tiles + tx;
                byte[] dds = new byte[hdr.Length + pix.Length];
                Buffer.BlockCopy(hdr, 0, dds, 0, hdr.Length);
                Buffer.BlockCopy(pix, 0, dds, hdr.Length, pix.Length);
                File.WriteAllBytes(Path.Combine(ed, name + "_" + n + "_normal.dds"), dds);
                File.WriteAllBytes(Path.Combine(data, name + "_" + n + "_normal.edds"), Edds(pix, texSize));
            }
        return string.Format("normals: {0} tiles of {1}x{1} px, steepest slope {2:0.#} degrees", tiles * tiles, texSize, Math.Atan(steepest) * 180 / Math.PI);
    }

    static double Bil(float[,] g, int x, int z, double fx, double fz)
    {
        double a = g[z, x] * (1 - fx) + g[z, x + 1] * fx;
        double b = g[z + 1, x] * (1 - fx) + g[z + 1, x + 1] * fx;
        return a * (1 - fz) + b * fz;
    }
}
'@
Write-Host ([BBNormalWriter]::Run((Resolve-Path $TerrainDir).Path, $TexSize))
