<#
.SYNOPSIS
  Paint an Enfusion terrain's surface materials (grass, forest floor, sand,
  rock, seabed) from a Biome Brain bundle, without the editor's Terrain Tool
  Paint tab.

.DESCRIPTION
  Reads <Handoff>/surface_layers.json and its surface_<name>.png masks (paint
  order bottom to top: layer 0 is the base, each later layer covers it where its
  mask is white), adds SeaBed_01 wherever the ground is below sea level (0 m),
  and writes:

    <Name>.terr                MATS = uint16 8, then per material int32 length
                               (with NUL) + "{GUID}path.emat\0". TEXS bytes 4-5 =
                               uint16 layer pixels per tile (256).
    .Data/<Name>_<N>.ttile     LRS2 = per block int32 global block index
                               (bz * blocksX + bx), uint16 count, uint16 material
                               indices (ascending). TMAT = per block a BMAT
                               chunk: uint16 bx, bz, count, indices; when count > 1
                               a 10-byte header (00 00 00 40 01 00 00 10 00 00)
                               and the dominant material of each of the block's
                               64x64 pixels, packed LSB first (1 bit for 2
                               materials, 2 for 3-4, 3 for 5).
    .Data/<Name>_<N>_layer.edds  DDS (no DX10 header) 256x256 32-bit, "ENF1",
                               one COPY chunk. Per pixel, bytes 0-3 are the weights
                               (0-255) of the block's materials 2..5; the block's
                               first material takes what is left (255 - sum).
                               Rows run south to north, like the heights.
    .Data/<Name>_<N>.ttile     GCTD = where grass blades grow: uint16 1 + n*n,
                               then per block with any grass uint16 bx, bz, the
                               OR of its cells, and n*n cells (rows south to
                               north): bit i = the block's material i grows
                               grass there. <Name>.terr GRAS = float metres per
                               cell, uint16 n (Arland: 64 m blocks, 10.667, 6).
                               Without them the game draws no grass blades at
                               all, only the clutter plants.

  The layout was read from Arland's painted terrain (tiles 100, 140, 180, 200):
  every block whose first material is the base matched this model exactly.
  A block holds at most 5 materials; the smallest extra ones are dropped
  (never a road or river bed) and hand their ground to a like material left
  in the block. The summary line says how many blocks that happened in.

  Close the world in Workbench first (open another one): the editor keeps the
  terrain in memory and would overwrite these on its next save.

.EXAMPLE
  ./Write-SurfaceLayers.ps1 -TerrainDir ".../addons/point sur/Terrain" -Handoff ".../source/map/handoff"
#>
param(
    [Parameter(Mandatory)] [string] $TerrainDir,
    [Parameter(Mandatory)] [string] $Handoff,
    [int] $BlurPx = 3,              # soft edge between materials, in layer pixels
    [double] $SeaLevel = 0.0,
    [string] $Seabed = '{E9483C91F7CE3928}Terrains/Common/Surfaces/SeaBed_01.emat'
)
$ErrorActionPreference = 'Stop'

# Surface material for each Biome Brain surface name (used when the layer's
# material_prefab is empty). All ship with Arma Reforger (Terrains/Common/Surfaces)
# except Terrains/BiomeBrain/*, Biome Brain's own tinted copies (enfusion/addon),
# which are copied into the addon when used.
$redSoil = '{1247DCAE62103FB8}Terrains/BiomeBrain/BB_RedSoil_01.emat'
$defaults = @{
    grass        = '{5E80F5F438B08C00}Terrains/Common/Surfaces/Grass_01.emat'
    pine_floor   = '{B065B644DA70652D}Terrains/Common/Surfaces/ForestPine_01_Base.emat'
    # cypress_floor: needle litter under the cypress rows by the sea (cypress.py):
    # the pine floor without its forest plants
    cypress_floor = '{9C52E07B3D16FA84}Terrains/BiomeBrain/BB_CypressFloor_01.emat'
    forest_floor = '{1D56AF99835B3D59}Terrains/Common/Surfaces/ForestDeciduous_01_Base.emat'
    # sand: pale dry sand (Dirt_03 tinted; the game ships no sand texture),
    # sand footsteps, nothing growing. SeaBed_01 grew seaweed on the beach.
    sand         = '{C32430231559C6CC}Terrains/BiomeBrain/BB_Sand_01.emat'
    # wet_sand: the same sand, dark: the swash and the shallow sea floor off a
    # beach (shoreline.py)
    wet_sand     = '{C77627BF5454F58D}Terrains/BiomeBrain/BB_WetSand_01.emat'
    rock         = '{F606AF5AE35A6C4C}Terrains/Common/Surfaces/Rock_01.emat'
    water_edge   = '{C46E7B12213D58DE}Terrains/Common/Surfaces/Grass_03_coastal.emat'
    crop         = '{07FC277559849F54}Terrains/Common/Surfaces/Crop_Field_01.emat'
    scrub        = '{5DB25651114863A5}Terrains/Common/Surfaces/Heather_01.emat'
    # chaparral: red-brown soil (ForestClearing_Deciduous_01 tinted to the
    # Santa Lucia trail and road-cut colour, USDA 5YR-7.5YR; the stock dirts
    # read grey-yellow and mountain grass olive) under dense shrub clutter
    # (Configs/Clutter/BiomeBrain: big coppice and dwarf-birch shrubs, dry
    # heather, Artemisia), blended with the satellite colour (SatMapBlend 0.7)
    # so slopes past the clutter range still read as brush, not bare soil
    chaparral    = $redSoil
    # California's summer-dry ground (enfusion.py surface_for): golden grass
    # with oat tussocks, dead thistle, dock, yarrow and sage mounds; the same grass with leaf litter under open
    # oaks; dark duff with ferns under redwood; dry ground with low
    # grey-green shrubs for coastal sage. Flat copies of stock materials, a
    # few lines changed each (enfusion/addon/Terrains/BiomeBrain).
    dry_grass     = '{7359F9BFE135331F}Terrains/BiomeBrain/BB_GoldenGrass_01.emat'
    # the golden grass mottled by the satellite (enfusion.grass_mottling):
    # green patches take the stock mountain grass, its blades and clutter,
    # tinted olive; bare-brown patches the red-brown soil with short, sparse
    # golden blades and no clutter
    dry_grass_green = '{6C9BD26D2E38BE09}Terrains/BiomeBrain/BB_GreenGrass_01.emat'
    dry_grass_bare  = '{108B57DBED871038}Terrains/BiomeBrain/BB_GrassBare_01.emat'
    oak_floor     = '{9704643F689FB8A1}Terrains/BiomeBrain/BB_OakFloor_01.emat'
    redwood_floor = '{2BFC1CA69740A225}Terrains/BiomeBrain/BB_RedwoodFloor_01.emat'
    sage_scrub    = '{8D3E940C889C935E}Terrains/BiomeBrain/BB_SageScrub_01.emat'
    # rocky_grass: the golden grass on steep bare slopes with loose stones and
    # rock debris in its clutter and a stony middle texture (headland.py)
    rocky_grass   = '{43236F0D0C8412D1}Terrains/BiomeBrain/BB_RockyGrass_01.emat'
    dune         = '{FA496A6CA63EEB3D}Terrains/Common/Surfaces/BeachGrass_01.emat'
    dirt         = '{B7455636ABA4F383}Terrains/Common/Surfaces/Dirt_01.emat'
    road_bed     = '{B7455636ABA4F383}Terrains/Common/Surfaces/Dirt_01.emat'
    # riverbed: golden-brown gravel (Pebbles_01 tinted warm, as the Big Sur
    # River bed shows through its clear water)
    riverbed     = '{878A3CA79940D73B}Terrains/BiomeBrain/BB_RiverBed_01.emat'
    # late edge layers (groundedges.py): ungrazed tall grass beside roads and
    # fences (the golden grass, taller, oat grass, thistle, dock); raw
    # orange-brown regolith on creek cut banks, the bluff, road cuts and
    # steep bare grass (Dirt_03 tinted, small stones, nothing growing); the
    # green rush, nettle and dock strip along open creeks
    verge        = '{5212C62EBDCEE3F5}Terrains/BiomeBrain/BB_Verge_01.emat'
    cut_bank     = '{D7A3D3A0F1C4B802}Terrains/BiomeBrain/BB_CutBank_01.emat'
    creek_fringe = '{A3A0FFF937A8D2AF}Terrains/BiomeBrain/BB_CreekFringe_01.emat'
    # shoulder: pale tan gravel beside the main roads, where the satellite
    # photo shows it (shoulder.py): Dirt_03 with its fine stones, tinted to
    # the photo's colour, nothing growing
    shoulder     = '{E41B7A5D2C9F6038}Terrains/BiomeBrain/BB_Shoulder_01.emat'
    # lush canyon floors (lushcanyon.py): dark moist litter under ferns, herbs
    # and nettles; grey rock walls with ferns and dry grass on the ledges
    canyon_floor = '{AFE00B1ED159931A}Terrains/BiomeBrain/BB_CanyonFloor_01.emat'
    canyon_wall  = '{578753981F43B6E0}Terrains/BiomeBrain/BB_CanyonWall_01.emat'
}

$json = Get-Content (Join-Path $Handoff 'surface_layers.json') -Raw | ConvertFrom-Json
$masks = New-Object System.Collections.Generic.List[string]
$emats = New-Object System.Collections.Generic.List[string]
$surfs = New-Object System.Collections.Generic.List[string]
foreach ($l in ($json.layers | Sort-Object order)) {
    $emat = "$($l.material_prefab)"
    if (-not $emat) { $emat = $defaults["$($l.surface)"] }
    if (-not $emat) { Write-Warning "surface '$($l.surface)' has no material; using grass"; $emat = $defaults.grass }
    $m = Join-Path $Handoff $l.mask
    if (-not (Test-Path $m)) { Write-Warning "missing mask $m; skipped"; continue }
    $masks.Add($m); $emats.Add($emat); $surfs.Add("$($l.surface)")
}
if ($masks.Count -eq 0) { throw "no surface masks in $Handoff" }
# Biome Brain's own materials go into the addon (with their .meta, so their
# GUIDs hold) before the terrain names them.
if ($emats | Where-Object { $_ -match '\}Terrains/BiomeBrain/' }) {
    $addonRoot = Split-Path (Resolve-Path $TerrainDir).Path -Parent
    foreach ($sub in 'Terrains/BiomeBrain', 'Configs/Clutter/BiomeBrain') {   # materials and their ground cover
        $own = Join-Path $PSScriptRoot "../addon/$sub"
        $to = Join-Path $addonRoot $sub
        New-Item -ItemType Directory -Force $to | Out-Null
        Copy-Item (Join-Path $own '*') $to -Recurse -Force
    }
}

# Which materials grow grass blades: a material file with a PlantMat. Ours are
# read; of the game's, these have one (the ones Arland's GCTD data names, and
# their relatives). Forest floors, rock, sand, dirt and roads have none.
$stockGrass = '/(Grass_|BeachGrass_|MountainGrass_|Heather_|Crop_Field_)[^/]*\.emat$'
$grows = New-Object System.Collections.Generic.List[bool]
foreach ($e in $emats) {
    $own = Join-Path $PSScriptRoot ('../addon/' + ($e -replace '^\{[0-9A-F]{16}\}', ''))
    $grows.Add($(if (Test-Path $own) { [bool](Select-String -Path $own -Pattern '^\s*PlantMat\s' -Quiet) } else { $e -match $stockGrass }))
}

Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

public static class BBSurfaceWriter
{
    const int TexSize = 256;      // layer pixels per tile (Arland: 256)
    const int MaxPerBlock = 5;    // base + 4 weight channels
    // A block with more than MaxPerBlock materials loses its weakest. Road and
    // river beds are never the ones to go (plants would grow through the road),
    // and a material that goes hands its ground to a relative left in the
    // block (a redwood floor to another forest floor; the oak floor, which is
    // golden grass with leaf litter, to a grass), not to whatever is there.
    // The shoulders stay for the road bed they lie on.
    // The wet sand and the sea bed stay too: a sea bed that went gave its ground
    // to the dry sand, a pale square with 64 m sides in the water off the beach.
    static readonly string[] KeepFirst = { "road_bed", "riverbed", "wet_sand", "shoulder" };
    // What goes first: crumbs, a material on under CrumbShare of the block that
    // has a stronger relative there to take its ground (a few bare spots in the
    // golden grass, a corner of another forest floor). Then the edge strips
    // (groundedges.py), creek fringe before verge: narrow strips are always the
    // weakest of a block, and one that goes ends the strip at a straight
    // 64 m block edge, which shows more than a missing crumb. Then the rest.
    const double CrumbShare = 0.08;
    const double BeachWeight = 8.0;
    // Loose stones end sooner than the other paints. Where a little of them is
    // blended in, their tallest stones alone come through, pale plates lying on
    // the next ground: creek pebbles on the bank beside a trail, the gravel of
    // a shoulder on the face under it.
    const int StonyBlurPx = 1;
    static readonly string[] Stony = { "riverbed", "shoulder" };
    static readonly string[] DropFirst = { "verge", "creek_fringe" };
    static readonly string[][] Families = {
        new[] { "grass", "dry_grass", "dry_grass_green", "dry_grass_bare", "oak_floor", "crop", "water_edge", "verge", "creek_fringe", "rocky_grass" },
        new[] { "forest_floor", "pine_floor", "cypress_floor", "redwood_floor", "canyon_floor" },
        new[] { "scrub", "sage_scrub", "chaparral" },
        new[] { "sand", "wet_sand", "dune" },
        new[] { "rock", "canyon_wall" },
        new[] { "road_bed", "shoulder", "riverbed", "dirt", "gravel", "asphalt" } };
    // cut_bank is in no family: a dropped cut bank falls to the ground around
    // it (grass or scrub), never to the always-kept pebble riverbed or road bed
    // beside it (a 30-degree creek bank turned golden pebbles)

    // Grass cells: the engine splits a terrain block into n x n cells of about
    // 10 m. A material grows grass in a cell where its paint passes GrassMin
    // (of 255) anywhere in it; that gives 99 % of Arland's own cells.
    const double GrassCellM = 10.0;
    const int GrassMin = 14;

    static int BE32(byte[] b, int o) { return (b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]; }
    static void PutBE32(Stream s, int v) { s.WriteByte((byte)(v >> 24)); s.WriteByte((byte)(v >> 16)); s.WriteByte((byte)(v >> 8)); s.WriteByte((byte)v); }

    // (tag, payload) list of an Enfusion FORM file
    static List<KeyValuePair<string, byte[]>> ReadForm(byte[] b, out string kind)
    {
        kind = Encoding.ASCII.GetString(b, 8, 4);
        var list = new List<KeyValuePair<string, byte[]>>();
        int o = 12;
        while (o + 8 <= b.Length)
        {
            string tag = Encoding.ASCII.GetString(b, o, 4);
            int sz = BE32(b, o + 4);
            byte[] p = new byte[sz];
            Buffer.BlockCopy(b, o + 8, p, 0, sz);
            list.Add(new KeyValuePair<string, byte[]>(tag, p));
            o += 8 + sz;   // no padding: Arland has odd-sized chunks back to back
        }
        return list;
    }

    static byte[] WriteForm(string kind, List<KeyValuePair<string, byte[]>> chunks)
    {
        var body = new MemoryStream();
        body.Write(Encoding.ASCII.GetBytes(kind), 0, 4);
        foreach (var c in chunks)
        {
            body.Write(Encoding.ASCII.GetBytes(c.Key), 0, 4);
            PutBE32(body, c.Value.Length);
            body.Write(c.Value, 0, c.Value.Length);
        }
        var m = new MemoryStream();
        m.Write(Encoding.ASCII.GetBytes("FORM"), 0, 4);
        PutBE32(m, (int)body.Length);
        body.WriteTo(m);
        return m.ToArray();
    }

    static void Set(List<KeyValuePair<string, byte[]>> chunks, string tag, byte[] payload, string after)
    {
        for (int i = 0; i < chunks.Count; i++)
            if (chunks[i].Key == tag) { chunks[i] = new KeyValuePair<string, byte[]>(tag, payload); return; }
        int at = chunks.Count;
        for (int i = 0; i < chunks.Count; i++) if (chunks[i].Key == after) at = i + 1;
        chunks.Insert(at, new KeyValuePair<string, byte[]>(tag, payload));
    }

    static byte[] Get(List<KeyValuePair<string, byte[]>> chunks, string tag)
    {
        foreach (var c in chunks) if (c.Key == tag) return c.Value;
        return null;
    }

    // Grey value (0-255) of a mask, row by row from the north edge. Masks and
    // layers are kept as one byte per pixel: a 20 km map's layer grid is
    // 20480 x 20480, and as floats its nine layers took 15 GB.
    static byte[] LoadMask(string path, out int w, out int h)
    {
        using (var bmp = new Bitmap(path))
        {
            w = bmp.Width; h = bmp.Height;
            var r = new Rectangle(0, 0, w, h);
            var d = bmp.LockBits(r, ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
            var row = new byte[d.Stride];
            var g = new byte[w * h];
            for (int y = 0; y < h; y++)
            {
                Marshal.Copy(IntPtr.Add(d.Scan0, y * d.Stride), row, 0, row.Length);
                for (int x = 0; x < w; x++)
                {
                    int o = x * 4;
                    g[y * w + x] = (byte)(((row[o] + row[o + 1] + row[o + 2]) * row[o + 3] + 382) / 765);
                }
            }
            bmp.UnlockBits(d);
            return g;
        }
    }

    // One layer's rows z0 .. z0+rows-1 of the N x N layer grid (row 0 = south):
    // the mask `src` (w x h, row 0 = north) resampled (bilinear) and softened by
    // a box blur of radius r, clamped at the map's edges. Only these rows and
    // the r on either side are worked out, so a big map never holds a whole
    // layer: 19 layers of a 20 km map are 8 GB at 20480 x 20480, and 2 GB as
    // masks. The values are those of blurring the whole grid.
    static void LayerBand(byte[] src, int w, int h, int N, int r, int z0, int rows, byte[] band, byte[] near)
    {
        int n = 2 * r + 1, a = Math.Max(0, z0 - r), b = Math.Min(N, z0 + rows + r);
        // near (the caller's, (rows + 2r) x N): rows a .. b-1, blurred along the row
        var line = new byte[N];
        var ux = new int[N]; var uf = new double[N];
        for (int x = 0; x < N; x++)
        {
            double u = (x + 0.5) * w / N - 0.5;
            ux[x] = Math.Max(0, Math.Min(w - 2, (int)Math.Floor(u))); uf[x] = Math.Max(0, Math.Min(1, u - ux[x]));
        }
        for (int z = a; z < b; z++)
        {
            double v = (N - 1 - z + 0.5) * h / N - 0.5;
            int y0 = Math.Max(0, Math.Min(h - 2, (int)Math.Floor(v))); double fy = Math.Max(0, Math.Min(1, v - y0));
            for (int x = 0; x < N; x++)
            {
                int o = y0 * w + ux[x]; double fx = uf[x];
                line[x] = (byte)Math.Round((src[o] * (1 - fx) + src[o + 1] * fx) * (1 - fy)
                                         + (src[o + w] * (1 - fx) + src[o + w + 1] * fx) * fy);
            }
            int at = (z - a) * N, s = 0;
            for (int i = -r; i <= r; i++) s += line[Math.Max(0, Math.Min(N - 1, i))];
            for (int x = 0; x < N; x++)
            {
                near[at + x] = (byte)((s + n / 2) / n);
                s += line[Math.Min(N - 1, x + r + 1)] - line[Math.Max(0, x - r)];
            }
        }
        var sum = new int[N];                       // down the columns
        for (int i = -r; i <= r; i++)
        {
            int at = (Math.Max(0, Math.Min(N - 1, z0 + i)) - a) * N;
            for (int x = 0; x < N; x++) sum[x] += near[at + x];
        }
        for (int z = z0; z < z0 + rows; z++)
        {
            int to = (z - z0) * N;
            for (int x = 0; x < N; x++) band[to + x] = (byte)((sum[x] + n / 2) / n);
            if (z + 1 == z0 + rows) break;
            int add = (Math.Min(N - 1, z + r + 1) - a) * N, sub = (Math.Max(0, z - r) - a) * N;
            for (int x = 0; x < N; x++) sum[x] += near[add + x] - near[sub + x];
        }
    }

    static byte[] LayerEdds(byte[] pix)
    {
        var m = new MemoryStream(); var w = new BinaryWriter(m);
        w.Write(0x20534444); w.Write(124);
        w.Write(0x0002100F);
        w.Write(TexSize); w.Write(TexSize);
        w.Write(TexSize * 4);
        w.Write(0); w.Write(1);
        w.Write(0); w.Write(Encoding.ASCII.GetBytes("ENF1"));
        for (int i = 0; i < 9; i++) w.Write(0);
        w.Write(32); w.Write(0x41);
        w.Write(0); w.Write(32);
        w.Write(0x00FF0000); w.Write(0x0000FF00); w.Write(0x000000FF); w.Write(unchecked((int)0xFF000000));
        w.Write(0x1000);
        for (int i = 0; i < 4; i++) w.Write(0);
        w.Write(0x59504F43); w.Write(pix.Length);    // "COPY"
        w.Write(pix);
        return m.ToArray();
    }

    public static string Run(string terrDir, string[] maskPaths, string[] layerEmats, string[] surfaces, bool[] layerGrows, string seabed, double seaLevel, int blurPx)
    {
        string terrPath = Directory.GetFiles(terrDir, "*.terr")[0];
        string name = Path.GetFileNameWithoutExtension(terrPath);
        string kind;
        var terr = ReadForm(File.ReadAllBytes(terrPath), out kind);
        byte[] head = Get(terr, "HEAD");
        int verts = BitConverter.ToInt32(head, 0);
        int blockCells = BitConverter.ToInt32(head, 8) - 1;
        int blocks = BitConverter.ToInt32(head, 12);
        float scale = BitConverter.ToSingle(head, 20), zero = BitConverter.ToSingle(head, 24);
        int tileCells = blockCells * blocks;
        int tiles = (verts - 1) / tileCells;
        int blocksX = tiles * blocks;
        int bpx = TexSize / blocks;                 // layer pixels per block side (64)
        int N = tiles * TexSize;                    // global layer grid
        int tv = tileCells + 1;
        double blockM = blockCells * BitConverter.ToSingle(head, 16);
        int gn = Math.Max(1, (int)Math.Floor(blockM / GrassCellM));   // grass cells per block side

        // material table: layer materials, then seabed
        var mats = new List<string>();
        var layerMat = new int[layerEmats.Length];
        for (int i = 0; i < layerEmats.Length; i++)
        {
            int k = mats.IndexOf(layerEmats[i]);
            if (k < 0) { k = mats.Count; mats.Add(layerEmats[i]); }
            layerMat[i] = k;
        }
        int seaMat = mats.IndexOf(seabed);
        if (seaMat < 0) { seaMat = mats.Count; mats.Add(seabed); }
        int M = mats.Count;
        var keep = new bool[M]; var family = new int[M]; var drop = new int[M];
        for (int k = 0; k < M; k++) family[k] = -1;
        for (int i = 0; i < layerEmats.Length; i++)
        {
            if (Array.IndexOf(KeepFirst, surfaces[i]) >= 0) keep[layerMat[i]] = true;
            int d = Array.IndexOf(DropFirst, surfaces[i]);
            if (d >= 0) drop[layerMat[i]] = d + 1;      // 1 = kept longer than 2
            for (int f = 0; f < Families.Length; f++)
                if (family[layerMat[i]] < 0 && Array.IndexOf(Families[f], surfaces[i]) >= 0) family[layerMat[i]] = f;
        }
        keep[seaMat] = true;                             // the sea floor
        int wetMat = Array.IndexOf(surfaces, "wet_sand"), rockMat = Array.IndexOf(surfaces, "rock");
        if (wetMat >= 0) wetMat = layerMat[wetMat];
        if (rockMat >= 0) rockMat = layerMat[rockMat];
        int sandMat = Array.IndexOf(surfaces, "sand"), duneMat = Array.IndexOf(surfaces, "dune");
        if (sandMat >= 0) sandMat = layerMat[sandMat];
        if (duneMat >= 0) duneMat = layerMat[duneMat];
        int canyonMat = Array.IndexOf(surfaces, "canyon_floor");
        if (canyonMat >= 0) canyonMat = layerMat[canyonMat];
        var grows = new bool[M];
        for (int i = 0; i < layerEmats.Length; i++) grows[layerMat[i]] = layerGrows[i];
        long grassCells = 0;
        if (family[seaMat] < 0) family[seaMat] = 3;      // the sea floor's relatives are the beach

        // the masks as they are; each tile row takes its own rows of the layer
        // grid from them (LayerBand)
        var src = new byte[maskPaths.Length][]; var band = new byte[maskPaths.Length][];
        var maskW = new int[maskPaths.Length]; var maskH = new int[maskPaths.Length];
        for (int l = 1; l < maskPaths.Length; l++)      // layer 0 is the base: covers everything
        {
            src[l] = LoadMask(maskPaths[l], out maskW[l], out maskH[l]);
            band[l] = new byte[TexSize * N];
        }
        blurPx = Math.Max(0, blurPx);
        var near = new byte[(TexSize + 2 * blurPx) * N];

        // heights, for the seabed
        var hgt = new float[verts, verts];
        string data = Path.Combine(terrDir, ".Data");
        for (int tz = 0; tz < tiles; tz++)
            for (int tx = 0; tx < tiles; tx++)
            {
                string k2;
                var t = ReadForm(File.ReadAllBytes(Path.Combine(data, name + "_" + (tz * tiles + tx) + ".ttile")), out k2);
                byte[] hg = Get(t, "HGHT");
                for (int z = 0; z < tv; z++)
                    for (int x = 0; x < tv; x++)
                        hgt[tz * tileCells + z, tx * tileCells + x] = zero + BitConverter.ToUInt16(hg, (z * tv + x) * 2) * scale;
            }
        double cellsPerPx = (double)tileCells / TexSize;

        var count = new long[M];
        int painted = 0, maxInBlock = 0, overBlocks = 0, maxWanted = 0; double lostPx = 0, movedPx = 0;
        var w8 = new float[M];
        // per-pixel weights of every material over one tile: one array for all
        // (every pixel is written again for each tile), as is the layer image.
        // 6400 tiles of a 20 km map would leave 35 GB of them to collect
        var W = new float[TexSize * TexSize, M];
        byte[] pix = new byte[TexSize * TexSize * 4];
        for (int tz = 0; tz < tiles; tz++)
        {
            GC.Collect();       // the last row's tile files (some 100 MB), and at first what reading the masks left
            for (int l = 1; l < src.Length; l++)
                LayerBand(src[l], maskW[l], maskH[l], N, Array.IndexOf(Stony, surfaces[l]) >= 0 ? Math.Min(StonyBlurPx, blurPx) : blurPx, tz * TexSize, TexSize, band[l], near);
            for (int tx = 0; tx < tiles; tx++)
            {
                for (int py = 0; py < TexSize; py++)
                    for (int px = 0; px < TexSize; px++)
                    {
                        int gz = tz * TexSize + py, gx = tx * TexSize + px;
                        Array.Clear(w8, 0, M);
                        // The base shows only where no layer paints. Painted over
                        // one another, two layers meeting at a soft edge (half and
                        // half) would leave a quarter to the base: a fringe of the
                        // base material along every edge, and one of the block's
                        // five materials spent on it. So the layers share what
                        // their masks cover between them.
                        float rest = 1, cover = 0;
                        for (int l = 1; l < band.Length; l++)
                        {
                            float a = band[l][py * N + gx] / 255f;
                            if (a <= 0) continue;
                            for (int k = 0; k < M; k++) w8[k] *= 1 - a;
                            w8[layerMat[l]] += a;
                            rest *= 1 - a; cover += a;
                        }
                        float open = Math.Max(0f, 1 - cover);
                        if (rest > open && rest < 0.9999f)
                        {
                            float up = (1 - open) / (1 - rest);
                            for (int k = 0; k < M; k++) w8[k] *= up;
                            rest = open;
                        }
                        w8[layerMat[0]] += rest;
                        // seabed below sea level, blended over the last metre
                        double u = gx * cellsPerPx + cellsPerPx / 2, v = gz * cellsPerPx + cellsPerPx / 2;
                        int x0 = Math.Min((int)u, verts - 2), z0 = Math.Min((int)v, verts - 2);
                        double fx = u - x0, fz = v - z0;
                        double hh = (hgt[z0, x0] * (1 - fx) + hgt[z0, x0 + 1] * fx) * (1 - fz) + (hgt[z0 + 1, x0] * (1 - fx) + hgt[z0 + 1, x0 + 1] * fx) * fz;
                        float sea = (float)Math.Max(0, Math.Min(1, (seaLevel - hh) / 1.0 + 0.5));
                        // ...but not on ground a layer paints: the beach at the water and
                        // the shallow floor off it (wet_sand, rock) keep their own paint.
                        // SeaBed_01 is dark weedy rock: in a wave's trough the shallows
                        // showed it as black patches, and it was the black edge of the sand
                        sea = Math.Min(sea, open);
                        if (sea > 0) { for (int k = 0; k < M; k++) w8[k] *= 1 - sea; w8[seaMat] += sea; }
                        int p = py * TexSize + px;
                        for (int k = 0; k < M; k++) W[p, k] = w8[k];
                    }

                int n = tz * tiles + tx;
                string kt;
                var tile = ReadForm(File.ReadAllBytes(Path.Combine(data, name + "_" + n + ".ttile")), out kt);
                var lrs = new MemoryStream(); var lw = new BinaryWriter(lrs);
                var tmat = new MemoryStream();
                var gctd = new MemoryStream(); var gw = new BinaryWriter(gctd);
                gw.Write((ushort)(1 + gn * gn));
                Array.Clear(pix, 0, pix.Length);

                for (int bz = 0; bz < blocks; bz++)
                    for (int bx = 0; bx < blocks; bx++)
                    {
                        // materials present in this block, strongest first
                        var total = new double[M]; var peak = new float[M];
                        for (int y = 0; y < bpx; y++)
                            for (int x = 0; x < bpx; x++)
                            {
                                int p = (bz * bpx + y) * TexSize + bx * bpx + x;
                                for (int k = 0; k < M; k++) { total[k] += W[p, k]; if (W[p, k] > peak[k]) peak[k] = W[p, k]; }
                            }
                        var used = new List<int>();
                        for (int k = 0; k < M; k++) if (peak[k] > 0.02f) used.Add(k);
                        if (used.Count == 0) used.Add(layerMat[0]);
                        // at the water the beach is what one looks at: there sand and
                        // dune count BeachWeight times their paint, and so does the floor
                        // of a creek canyon that opens on it (Bixby Creek)
                        bool beach = wetMat >= 0 && used.Contains(wetMat);
                        Func<int, double> weight = k => beach && (k == sandMat || k == duneMat || k == canyonMat) ? BeachWeight * total[k] : total[k];
                        used.Sort((a, b) => keep[a] != keep[b] ? (keep[a] ? -1 : 1)
                                          : drop[a] != drop[b] ? drop[a].CompareTo(drop[b])
                                          : weight(b).CompareTo(weight(a)));
                        maxWanted = Math.Max(maxWanted, used.Count);
                        // a shore block that is too full: its sea bed, which starts 3-5 m
                        // under water, goes to the painted floor beside it. Its straight
                        // edge lies in the deep; one in the beach or the dune shows
                        if (used.Count > MaxPerBlock && used.Contains(seaMat))
                        {
                            int floor = wetMat >= 0 && used.Contains(wetMat) ? wetMat
                                      : rockMat >= 0 && used.Contains(rockMat) ? rockMat : -1;
                            if (floor >= 0 && floor != seaMat)
                            {
                                for (int y = 0; y < bpx; y++)
                                    for (int x = 0; x < bpx; x++)
                                    {
                                        int p = (bz * bpx + y) * TexSize + bx * bpx + x;
                                        W[p, floor] += W[p, seaMat]; W[p, seaMat] = 0;
                                    }
                                total[floor] += total[seaMat];
                                movedPx += total[seaMat];
                                used.Remove(seaMat);
                            }
                        }
                        if (used.Count > MaxPerBlock)
                        {
                            // crumbs to the end of the list, the strongest first among them
                            var crumb = used.FindAll(k => !keep[k] && drop[k] == 0 && family[k] >= 0
                                && weight(k) < (beach ? 2 : 1) * CrumbShare * bpx * bpx
                                && used.Exists(o => o != k && !keep[o] && drop[o] == 0 && family[o] == family[k] && total[o] > total[k]));
                            used.RemoveAll(k => crumb.Contains(k)); used.AddRange(crumb);
                        }
                        if (used.Count > MaxPerBlock)
                        {
                            overBlocks++;                  // the engine holds 5 per block: the weakest go
                            for (int j = MaxPerBlock; j < used.Count; j++)
                            {
                                int gone = used[j], heir = -1;
                                for (int i = 0; i < MaxPerBlock; i++)
                                    if (family[gone] >= 0 && family[used[i]] == family[gone] && (heir < 0 || total[used[i]] > total[heir])) heir = used[i];
                                if (heir < 0) { lostPx += total[gone]; continue; }
                                movedPx += total[gone];
                                for (int y = 0; y < bpx; y++)
                                    for (int x = 0; x < bpx; x++)
                                    {
                                        int p = (bz * bpx + y) * TexSize + bx * bpx + x;
                                        W[p, heir] += W[p, gone];
                                    }
                            }
                            used.RemoveRange(MaxPerBlock, used.Count - MaxPerBlock);
                        }
                        used.Sort();                       // ascending material index; first = base
                        int cnt = used.Count;
                        maxInBlock = Math.Max(maxInBlock, cnt);
                        if (cnt > 1) painted++;

                        int gb = (tz * blocks + bz) * blocksX + tx * blocks + bx;
                        lw.Write(gb); lw.Write((ushort)cnt);
                        foreach (int k in used) lw.Write((ushort)k);

                        var bm = new MemoryStream(); var bw = new BinaryWriter(bm);
                        bw.Write((ushort)(tx * blocks + bx)); bw.Write((ushort)(tz * blocks + bz)); bw.Write((ushort)cnt);
                        foreach (int k in used) bw.Write((ushort)k);
                        int bits = cnt <= 1 ? 0 : cnt <= 2 ? 1 : cnt <= 4 ? 2 : 3;
                        byte[] packed = new byte[bpx * bpx * bits / 8];
                        var cells = new byte[gn * gn]; byte any = 0;
                        for (int y = 0; y < bpx; y++)
                            for (int x = 0; x < bpx; x++)
                            {
                                int p = (bz * bpx + y) * TexSize + bx * bpx + x;
                                double sum = 0;
                                foreach (int k in used) sum += W[p, k];
                                if (sum <= 1e-6) sum = 1;
                                // the grass cells this pixel touches (one, or two on a border)
                                int cy0 = y * gn / bpx, cy1 = Math.Min(gn - 1, ((y + 1) * gn - 1) / bpx);
                                int cx0 = x * gn / bpx, cx1 = Math.Min(gn - 1, ((x + 1) * gn - 1) / bpx);
                                for (int j = 0; j < cnt; j++)
                                    if (grows[used[j]] && W[p, used[j]] / sum * 255 > GrassMin)
                                    {
                                        byte b = (byte)(1 << j); any |= b;
                                        for (int cy = cy0; cy <= cy1; cy++) for (int cx = cx0; cx <= cx1; cx++) cells[cy * gn + cx] |= b;
                                    }
                                int best = 0; double bestW = -1; int acc = 0;
                                for (int j = 0; j < cnt; j++)
                                {
                                    double v = W[p, used[j]] / sum;
                                    if (v > bestW) { bestW = v; best = j; }
                                    if (j == 0) continue;
                                    int q = (int)Math.Round(v * 255);
                                    if (acc + q > 255) q = 255 - acc;
                                    acc += q;
                                    pix[p * 4 + j - 1] = (byte)q;
                                }
                                count[used[best]]++;
                                if (bits > 0)
                                {
                                    int bit = (y * bpx + x) * bits;
                                    for (int i = 0; i < bits; i++)
                                        if (((best >> i) & 1) != 0) packed[(bit + i) >> 3] |= (byte)(1 << ((bit + i) & 7));
                                }
                            }
                        if (bits > 0)
                        {
                            bw.Write(new byte[] { 0x00, 0x00, 0x00, 0x40, 0x01, 0x00, 0x00, 0x10, 0x00, 0x00 });
                            bw.Write(packed);
                        }
                        if (any != 0)
                        {
                            gw.Write((ushort)(tx * blocks + bx)); gw.Write((ushort)(tz * blocks + bz));
                            gw.Write(any); gw.Write(cells);
                            foreach (byte c in cells) if (c != 0) grassCells++;
                        }
                        byte[] body = bm.ToArray();
                        tmat.Write(Encoding.ASCII.GetBytes("BMAT"), 0, 4);
                        PutBE32(tmat, body.Length);
                        tmat.Write(body, 0, body.Length);
                    }

                for (int i = tile.Count - 1; i >= 0; i--) if (tile[i].Key == "GCTD") tile.RemoveAt(i);
                if (gctd.Length > 2) Set(tile, "GCTD", gctd.ToArray(), "BERR");   // before LRS2, as the game has it
                Set(tile, "LRS2", lrs.ToArray(), gctd.Length > 2 ? "GCTD" : "BERR");
                Set(tile, "TMAT", tmat.ToArray(), "LRS2");
                File.WriteAllBytes(Path.Combine(data, name + "_" + n + ".ttile"), WriteForm(kt, tile));
                File.WriteAllBytes(Path.Combine(data, name + "_" + n + "_layer.edds"), LayerEdds(pix));
            }
        }

        // material list and layer resolution in the .terr
        var ms = new MemoryStream(); var mw = new BinaryWriter(ms);
        mw.Write((ushort)8);
        foreach (string s in mats) { byte[] a = Encoding.ASCII.GetBytes(s); mw.Write(a.Length + 1); mw.Write(a); mw.Write((byte)0); }
        Set(terr, "MATS", ms.ToArray(), "TEXS");
        var gs = new MemoryStream(); var gsw = new BinaryWriter(gs);
        gsw.Write((float)(blockM / gn)); gsw.Write((ushort)gn);
        Set(terr, "GRAS", gs.ToArray(), "MATS");
        byte[] texs = Get(terr, "TEXS");
        if (texs != null && texs.Length >= 6) { texs[4] = (byte)(TexSize & 0xFF); texs[5] = (byte)(TexSize >> 8); }
        File.WriteAllBytes(terrPath, WriteForm(kind, terr));

        long all = 0; foreach (long c in count) all += c;
        var sb = new StringBuilder();
        sb.AppendFormat("surfaces: {0} tiles, {1} blocks with blends (max {2} materials in a block); ", tiles * tiles, painted, maxInBlock);
        for (int k = 0; k < M; k++)
        {
            string s = mats[k]; int slash = s.LastIndexOf('/');
            sb.AppendFormat("{0} {1:0.#}%{2}", s.Substring(slash + 1).Replace(".emat", ""), 100.0 * count[k] / Math.Max(1, all), k < M - 1 ? ", " : "");
        }
        sb.AppendFormat("; grass blades on {0:0.#}% of the map", 100.0 * grassCells / ((double)blocksX * blocksX * gn * gn));
        if (overBlocks > 0)
            sb.AppendFormat("; {0} of {1} blocks had more than {2} materials (up to {3}): {4:0.###}% of the map went to a like material, {5:0.###}% to its neighbours",
                overBlocks, blocksX * blocksX, MaxPerBlock, maxWanted, 100.0 * movedPx / ((double)N * N), 100.0 * lostPx / ((double)N * N));
        return sb.ToString();
    }
}
'@
Write-Host ([BBSurfaceWriter]::Run((Resolve-Path $TerrainDir).Path, $masks.ToArray(), $emats.ToArray(), $surfs.ToArray(), $grows.ToArray(), $Seabed, $SeaLevel, $BlurPx))
