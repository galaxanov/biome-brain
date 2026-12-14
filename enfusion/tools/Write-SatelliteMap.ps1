<#
.SYNOPSIS
  Write a Biome Brain satellite_map.png into an Enfusion terrain's satellite
  ("super texture") tiles, without the editor's Import Satellite Map dialog.

.DESCRIPTION
  What Workbench 1.9's satellite import writes, per terrain tile N:
    .EditorData/<Name>_<N>_supertexture.dds   DDS + DX10 header, 128x128,
                                              DXGI 91 (B8G8R8A8_UNORM_SRGB), 1 mip.
                                              Rows run south to north. Workbench's
                                              import stores the values sRGB-encoded
                                              again; this stores them as in the PNG
                                              (-EditorEncoding to match Workbench).
    .Data/<Name>_<N>_supertexture.edds        runtime copy the engine loads: same header with
                                              "ENF1", COPY chunks, mips. The editor writes BC7;
                                              this writes uncompressed BGRA8 (it does not build
                                              them from the .dds on its own).
  and in <Name>.terr the TEXS chunk = uint16 128 (pixels per tile), uint16 1.
  Checked against a satellite map the editor imported (big sur test 4).

  Close the world in Workbench first. The image covers the whole terrain:
  top = north edge, left = west edge.

.EXAMPLE
  ./Write-SatelliteMap.ps1 -Png .../map-coastal-full/satellite_map.png -TerrainDir ".../addons/point sur/Terrain"
#>
param(
    [Parameter(Mandatory)] [string] $Png,
    [Parameter(Mandatory)] [string] $TerrainDir,
    # Pixels per terrain tile. 0 = from the image: its width / the tile count,
    # rounded to 128, 256 or 512 (a 1 m image on 256 m tiles -> 256).
    [int] $TilePixels = 0,
    # Re-encode the colours to sRGB as Workbench's own import does. Off: the PNG is
    # already sRGB and the tiles are an sRGB format, so encoding again washes the
    # map out (dark 30 shows as 95).
    [switch] $EditorEncoding,
    # Exposure, as a linear-light gain. Bohemia's surface materials brighten the
    # satellite map (SatMapBrightness 0.5 = x2) and expect it dark: Arland's land
    # sits around sRGB 60-80. 0 = automatic: scale so the median land pixel lands
    # at sRGB 72 (never brightens). 1 = keep the photo's colours.
    [double] $Exposure = 0,
    # Store the runtime tiles (.Data/*.edds, what a packed addon ships) as BC1:
    # 1/8 the size of the default uncompressed BGRA8 (a 20 km map at 1 m:
    # about 0.5 GB instead of 3.6 GB). The editor copies (.EditorData) stay
    # uncompressed.
    [switch] $Compress
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @'
using System;
using System.IO;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;

public static class BBSatelliteWriter
{
    static int BE32(byte[] b, int o) { return (b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]; }

    static byte[] DdsHeader(int size)
    {
        var m = new MemoryStream(); var w = new BinaryWriter(m);
        w.Write(0x20534444);                 // "DDS "
        w.Write(124);                        // header size
        w.Write(0x000A100F);                 // flags exactly as Workbench writes them
        w.Write(size); w.Write(size);        // height, width
        w.Write(size * size * 4);            // linear size
        w.Write(0); w.Write(1);              // depth, mip count
        for (int i = 0; i < 11; i++) w.Write(0);
        w.Write(32); w.Write(0x4);           // pixel format: size, flags = FOURCC
        w.Write(0x30315844);                 // "DX10"
        w.Write(32);                         // bit count, then R G B A masks
        w.Write(0x00FF0000); w.Write(0x0000FF00); w.Write(0x000000FF); w.Write(unchecked((int)0xFF000000));
        w.Write(0x1000);                     // caps: texture
        for (int i = 0; i < 4; i++) w.Write(0);
        w.Write(91);                         // DXGI_FORMAT_B8G8R8A8_UNORM_SRGB
        w.Write(3);                          // TEXTURE2D
        w.Write(0); w.Write(1); w.Write(0);  // misc, array size, misc2
        return m.ToArray();
    }

    // Runtime .edds: the DDS + DX10 header with "ENF1" in reserved[0] and the full
    // mip count, then one ("COPY", uint32 size) entry per mip, smallest first,
    // then the mip data in that order. The editor stores BC7 (DXGI 99); this
    // stores the same BGRA8 sRGB pixels as the .dds, uncompressed (DXGI 91).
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
                    for (int c = 0; c < 4; c++)
                    {
                        double sum = 0;
                        for (int dy = 0; dy < 2; dy++)
                            for (int dx = 0; dx < 2; dx++)
                            {
                                int v = prev[((2 * y + dy) * s + 2 * x + dx) * 4 + c];
                                sum += c == 3 ? v : Lin[v];
                            }
                        next[(y * n + x) * 4 + c] = c == 3 ? (byte)Math.Round(sum / 4) : ToSrgb(sum / 4);
                    }
            mips.Add(next);
            s = n;
        }
        int levels = mips.Count;                        // the whole chain, as the editor writes for 128 px (8 levels, 128 .. 1)
        var m = new MemoryStream(); var w = new BinaryWriter(m);
        byte[] hdr = DdsHeader(size);
        BitConverter.GetBytes(0x000A1007).CopyTo(hdr, 8);                 // + MIPMAPCOUNT
        BitConverter.GetBytes(levels).CopyTo(hdr, 28);
        System.Text.Encoding.ASCII.GetBytes("ENF1").CopyTo(hdr, 36);   // reserved1[1], as the editor writes it
        BitConverter.GetBytes(0x401008).CopyTo(hdr, 108);                 // caps: complex | mipmap | texture
        if (Bc1)
        {
            // BC1 (DXGI 72, sRGB): 8 bytes per 4x4 block, 1/8 of BGRA8
            for (int i = 0; i < mips.Count; i++) mips[i] = EncodeBc1(mips[i], size >> i);
            BitConverter.GetBytes(mips[0].Length).CopyTo(hdr, 20);        // linear size
            for (int o = 88; o < 108; o += 4) BitConverter.GetBytes(0).CopyTo(hdr, o);   // no bit count / masks
            BitConverter.GetBytes(72).CopyTo(hdr, 128);                  // DXGI_FORMAT_BC1_UNORM_SRGB
        }
        w.Write(hdr);
        for (int i = levels - 1; i >= 0; i--) { w.Write(0x59504F43); w.Write(mips[i].Length); }   // "COPY"
        for (int i = levels - 1; i >= 0; i--) w.Write(mips[i]);
        return m.ToArray();
    }

    public static bool Bc1 = false;

    // BC1 of a BGRA8 image `s` px square: per 4x4 block the colour box's two
    // corners as RGB565 (c0 > c1: four-colour mode) and the nearest of the four
    // palette colours per pixel. Images under 4 px repeat their pixels.
    static byte[] EncodeBc1(byte[] bgra, int s)
    {
        int nb = Math.Max(1, (s + 3) / 4);
        byte[] outp = new byte[nb * nb * 8];
        var px = new int[16, 3];
        for (int by = 0; by < nb; by++)
            for (int bx = 0; bx < nb; bx++)
            {
                int[] lo = { 255, 255, 255 }, hi = { 0, 0, 0 };
                for (int i = 0; i < 16; i++)
                {
                    int x = Math.Min(s - 1, bx * 4 + (i & 3)), y = Math.Min(s - 1, by * 4 + (i >> 2));
                    int o = (y * s + x) * 4;
                    px[i, 0] = bgra[o + 2]; px[i, 1] = bgra[o + 1]; px[i, 2] = bgra[o];
                    for (int c = 0; c < 3; c++) { lo[c] = Math.Min(lo[c], px[i, c]); hi[c] = Math.Max(hi[c], px[i, c]); }
                }
                int c0 = ((hi[0] >> 3) << 11) | ((hi[1] >> 2) << 5) | (hi[2] >> 3);
                int c1 = ((lo[0] >> 3) << 11) | ((lo[1] >> 2) << 5) | (lo[2] >> 3);
                int k = (by * nb + bx) * 8;
                if (c0 == c1)
                {
                    outp[k] = (byte)c0; outp[k + 1] = (byte)(c0 >> 8); outp[k + 2] = (byte)c1; outp[k + 3] = (byte)(c1 >> 8);
                    continue;                                   // one colour: indices 0
                }
                if (c0 < c1) { int t = c0; c0 = c1; c1 = t; var ta = hi; hi = lo; lo = ta; }
                var pal = new int[4, 3];
                for (int c = 0; c < 3; c++)
                {
                    int a = c == 1 ? ((c0 >> 5) & 63) * 255 / 63 : (c == 0 ? (c0 >> 11) * 255 / 31 : (c0 & 31) * 255 / 31);
                    int b = c == 1 ? ((c1 >> 5) & 63) * 255 / 63 : (c == 0 ? (c1 >> 11) * 255 / 31 : (c1 & 31) * 255 / 31);
                    pal[0, c] = a; pal[1, c] = b; pal[2, c] = (2 * a + b) / 3; pal[3, c] = (a + 2 * b) / 3;
                }
                uint idx = 0;
                for (int i = 0; i < 16; i++)
                {
                    int best = 0, bd = int.MaxValue;
                    for (int j = 0; j < 4; j++)
                    {
                        int d0 = px[i, 0] - pal[j, 0], d1 = px[i, 1] - pal[j, 1], d2 = px[i, 2] - pal[j, 2];
                        int d = d0 * d0 + d1 * d1 + d2 * d2;
                        if (d < bd) { bd = d; best = j; }
                    }
                    idx |= (uint)best << (2 * i);
                }
                outp[k] = (byte)c0; outp[k + 1] = (byte)(c0 >> 8); outp[k + 2] = (byte)c1; outp[k + 3] = (byte)(c1 >> 8);
                BitConverter.GetBytes(idx).CopyTo(outp, k + 4);
            }
        return outp;
    }

    static readonly double[] Lin = BuildLin();
    static double[] BuildLin()
    {
        var t = new double[256];
        for (int i = 0; i < 256; i++) { double c = i / 255.0; t[i] = c <= 0.04045 ? c / 12.92 : Math.Pow((c + 0.055) / 1.055, 2.4); }
        return t;
    }
    static byte ToSrgb(double c)
    {
        double s = c <= 0.0031308 ? 12.92 * c : 1.055 * Math.Pow(c, 1 / 2.4) - 0.055;
        return (byte)Math.Max(0, Math.Min(255, Math.Round(s * 255)));
    }
    static byte Srgb(int v)
    {
        double c = v / 255.0;
        double s = c <= 0.0031308 ? 12.92 * c : 1.055 * Math.Pow(c, 1 / 2.4) - 0.055;
        return (byte)Math.Max(0, Math.Min(255, Math.Round(s * 255)));
    }

    public static string Run(string png, string terrDir, int tilePx, bool editorEncoding, double exposure)
    {
        string terr = Directory.GetFiles(terrDir, "*.terr")[0];
        string name = Path.GetFileNameWithoutExtension(terr);
        byte[] h = File.ReadAllBytes(terr);
        int vx = BitConverter.ToInt32(h, 32);
        int step = (BitConverter.ToInt32(h, 40) - 1) * BitConverter.ToInt32(h, 44);
        int tiles = (vx - 1) / step;
        if (tilePx <= 0)
        {
            int w;
            using (var fs = File.OpenRead(png))
            using (var head = Image.FromStream(fs, false, false)) w = head.Width;   // reads the size only
            double per = (double)w / tiles;
            tilePx = 128;
            while (tilePx < 512 && tilePx * 2 <= per * 1.05) tilePx *= 2;
        }
        int full = tiles * tilePx;

        byte[] px; int bpp;
        using (var src = new Bitmap(png))
        if (src.Width == full && src.Height == full)
        {
            // already the stored size: copy the pixels, no full-size resize
            // (a 20480 px map would need another 1.7 GB bitmap for it)
            bpp = 3;
            var bd = src.LockBits(new Rectangle(0, 0, full, full), ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
            px = new byte[(long)full * full * 3];
            for (int y = 0; y < full; y++)
                Marshal.Copy(new IntPtr(bd.Scan0.ToInt64() + (long)y * bd.Stride), px, y * full * 3, full * 3);
            src.UnlockBits(bd);
        }
        else
        using (var dst = new Bitmap(full, full, PixelFormat.Format32bppArgb))
        {
            bpp = 4;
            using (var g = Graphics.FromImage(dst))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                using (var ia = new ImageAttributes())
                {
                    ia.SetWrapMode(WrapMode.TileFlipXY);   // no dark fringe at the edges
                    g.DrawImage(src, new Rectangle(0, 0, full, full), 0, 0, src.Width, src.Height, GraphicsUnit.Pixel, ia);
                }
            }
            var bd = dst.LockBits(new Rectangle(0, 0, full, full), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
            px = new byte[full * full * 4];
            for (int y = 0; y < full; y++)
                Marshal.Copy(bd.Scan0 + y * bd.Stride, px, y * full * 4, full * 4);
            dst.UnlockBits(bd);
        }

        // exposure: median luminance of land (not blue-dominant) pixels -> sRGB 72
        if (exposure <= 0)
        {
            var hist = new long[256]; long land = 0;
            for (int i = 0; i < px.Length; i += bpp)
            {
                int b = px[i], g = px[i + 1], r = px[i + 2];
                if (b > r + 10) continue;
                hist[(r + g + b) / 3]++; land++;
            }
            int med = 0; long acc = 0;
            for (; med < 255 && land > 0; med++) { acc += hist[med]; if (acc * 2 >= land) break; }
            exposure = land == 0 || med <= 72 ? 1.0 : Lin[72] / Lin[med];
        }
        exposure = Math.Min(exposure, 4.0);
        byte[] lut = new byte[256];
        for (int i = 0; i < 256; i++)
        {
            byte v = ToSrgb(Math.Min(1.0, Lin[i] * exposure));
            lut[i] = editorEncoding ? Srgb(v) : v;
        }

        byte[] hdr = DdsHeader(tilePx);
        byte[] tile = new byte[hdr.Length + tilePx * tilePx * 4];
        Buffer.BlockCopy(hdr, 0, tile, 0, hdr.Length);
        string ed = Path.Combine(terrDir, ".EditorData");
        string data = Path.Combine(terrDir, ".Data");
        for (int tz = 0; tz < tiles; tz++)
            for (int tx = 0; tx < tiles; tx++)
            {
                for (int y = 0; y < tilePx; y++)
                {
                    int imgRow = full - 1 - (tz * tilePx + y);      // tile rows run south to north
                    for (int x = 0; x < tilePx; x++)
                    {
                        int s = (imgRow * full + tx * tilePx + x) * bpp; // BGR(A) in memory
                        int d = hdr.Length + (y * tilePx + x) * 4;
                        tile[d] = lut[px[s]]; tile[d + 1] = lut[px[s + 1]]; tile[d + 2] = lut[px[s + 2]]; tile[d + 3] = 255;
                    }
                }
                File.WriteAllBytes(Path.Combine(ed, name + "_" + (tz * tiles + tx) + "_supertexture.dds"), tile);
                byte[] pix = new byte[tilePx * tilePx * 4];
                Buffer.BlockCopy(tile, hdr.Length, pix, 0, pix.Length);
                File.WriteAllBytes(Path.Combine(data, name + "_" + (tz * tiles + tx) + "_supertexture.edds"), Edds(pix, tilePx));
            }

        // TEXS: uint16 pixels per tile, then 00 01 (satellite map present), as Workbench writes it
        int o = 12;
        while (o + 8 <= h.Length && System.Text.Encoding.ASCII.GetString(h, o, 4) != "TEXS") { int sz = BE32(h, o + 4); o += 8 + sz + (sz % 2); }
        if (o + 8 > h.Length || BE32(h, o + 4) < 4) throw new Exception(terr + ": no TEXS chunk");
        h[o + 8] = (byte)tilePx; h[o + 9] = (byte)(tilePx >> 8); h[o + 10] = 0; h[o + 11] = 1;
        File.WriteAllBytes(terr, h);
        return string.Format("satellite: {0} tiles of {1}x{1} px ({2:0.###} terrain cells per px) from {3}, exposure x{4:0.###}", tiles * tiles, tilePx, (double)step / tilePx, Path.GetFileName(png), exposure);
    }
}
'@
[BBSatelliteWriter]::Bc1 = [bool]$Compress
Write-Host ([BBSatelliteWriter]::Run((Resolve-Path $Png).Path, (Resolve-Path $TerrainDir).Path, $TilePixels, [bool]$EditorEncoding, $Exposure))
