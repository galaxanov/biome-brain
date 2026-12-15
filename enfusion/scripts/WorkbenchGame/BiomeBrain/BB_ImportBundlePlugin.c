// Biome Brain bundle importer: World Editor plugin.
//
// Install: copy enfusion/scripts/ into your addon so this file lands at
//   <addon>/Scripts/WorkbenchGame/BiomeBrain/BB_ImportBundlePlugin.c
// then in World Editor: Plugins -> Biome Brain -> Import bundle.
//
// What it does (v1): writes heightmap.asc straight into the open world's
// terrain with WorldEditorAPI.SetTerrainSurfaceTile, then reads sample
// points back with GetTerrainSurfaceY and reports whether they match, so a
// flipped or transposed import is caught immediately instead of by eye.
//
// What it cannot do (no script API in Workbench 1.9): create the terrain,
// import the satellite map, import surface masks. Do those in the Terrain
// Tool; this plugin checks the terrain exists and matches the grid first.
//
// Coordinates: bundle convention is SW corner = (0,0), +X east, +Z north.
// heightmap.asc row 0 is the NORTH edge (ESRI ASCII grid), so world grid
// row gz (0 = south) reads asc row (nrows - 1 - gz).

[WorkbenchPluginAttribute(name: "Import bundle", description: "Import a Biome Brain map bundle into the open world", wbModules: {"WorldEditor"}, category: "Biome Brain", awesomeFontCode: 0xF6FC)]
class BB_ImportBundlePlugin : WorldEditorPlugin
{
	[Attribute(defvalue: "", desc: "Absolute path of the bundle folder (the one holding heightmap.asc), e.g. C:/Users/me/Documents/My Games/ArmaReforgerWorkbench/addons/mymap/source/map-coastal-full")]
	protected string m_sBundleDir;

	[Attribute(defvalue: "1", desc: "Write heightmap.asc into the terrain")]
	protected bool m_bHeights;

	[Attribute(defvalue: "1", desc: "Create roads.layer splines with their road generators")]
	protected bool m_bRoads;

	[Attribute(defvalue: "1", desc: "Place objects/*.csv (prefabs from objects/prefab_mapping.json)")]
	protected bool m_bObjects;

	[Attribute(defvalue: "1", desc: "Fill handoff/vegetation_outlines.txt areas with Reforger forest and brushland generators")]
	protected bool m_bVegetation;

	[Attribute(defvalue: "0", desc: "Mirror east-west. Leave off unless the self-check reports a mismatch that this fixes.")]
	protected bool m_bFlipX;

	[Attribute(defvalue: "0", desc: "Mirror north-south. Leave off unless the self-check reports a mismatch that this fixes.")]
	protected bool m_bFlipZ;

	// ASC grid, row 0 = north
	protected int m_iCols;
	protected int m_iRows;
	protected float m_fCell;
	protected float m_fNoData;
	protected ref array<float> m_aHeights;
	// heights_check.txt: the five SelfCheck heights, in place of the whole grid
	protected ref array<float> m_aCheckHeights;

	// Headless mode (NET API, see BB_NetApi.c): no dialogs, messages collected here.
	protected bool m_bHeadless;
	protected string m_sReport;

	// One tile of a big map (see BB_FeatureImporter.SetTile); "" = whole map.
	protected string m_sTile;
	protected float m_fTX0, m_fTZ0, m_fTX1, m_fTZ1;

	//------------------------------------------------------------------------
	override void Run()
	{
		if (!Workbench.ScriptDialog("Biome Brain: import bundle", "Pick the bundle folder. The terrain must already exist (right-click the GenericTerrainEntity -> Create new terrain) with the grid from the bundle's ENFUSION_IMPORT.md.", this))
			return;
		m_bHeadless = false;
		DoImport();
	}

	//------------------------------------------------------------------------
	//! Run the import without dialogs; returns "OK: ..." or "ERROR: ...".
	//! tile/tileRect: import only the features in one tile, "x0 z0 x1 z1" in
	//! map metres, tagging their names with tile ("" = the whole map).
	string RunHeadless(string bundleDir, bool heights = true, bool roads = true, bool objects = true, bool vegetation = true, string tile = "", string tileRect = "")
	{
		m_bHeadless = true;
		m_sReport = "";
		m_sTile = "";
		if (!tile.IsEmpty())
		{
			array<string> r = {};
			tileRect.Split(" ", r, true);
			if (r.Count() != 4)
				return "ERROR: TileRect must be \"x0 z0 x1 z1\", got \"" + tileRect + "\"";
			m_sTile = tile;
			m_fTX0 = r[0].ToFloat();
			m_fTZ0 = r[1].ToFloat();
			m_fTX1 = r[2].ToFloat();
			m_fTZ1 = r[3].ToFloat();
		}
		m_sBundleDir = bundleDir;
		m_bHeights = heights;
		m_bRoads = roads;
		m_bObjects = objects;
		m_bVegetation = vegetation;
		bool ok = DoImport();
		m_bHeadless = false;
		if (ok)
			return "OK: " + m_sReport;
		return "ERROR: " + m_sReport;
	}

	//------------------------------------------------------------------------
	protected void Note(string msg)
	{
		Print("[BiomeBrain] " + msg);
		m_sReport += msg + "\n";
	}

	//------------------------------------------------------------------------
	protected bool DoImport()
	{
		m_aHeights = null; // re-read the file on every run
		m_aCheckHeights = null;
		string dir = m_sBundleDir.Trim();
		dir.Replace("\\", "/");
		if (dir.Length() > 0 && dir.Substring(dir.Length() - 1, 1) == "/")
			dir = dir.Substring(0, dir.Length() - 1);
		if (dir.IsEmpty())
			return Fail("No bundle folder given.");

		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
			return Fail("World Editor API unavailable. Open a world first.");

		if (!EnsureTerrainEntity(api))
			return false;

		// Terrain data (the .terr + tiles) can only be made by the editor's
		// "Create new terrain" dialog; no script API exists for it in 1.9.
		if (api.GetTerrainResolutionX(0) <= 0)
		{
			string grid = "the grid in ENFUSION_IMPORT.md";
			if (ReadAsc(dir + "/heightmap.asc"))
				grid = string.Format("%1 x %2 cells of %3 m, blocks per tile 4, height scale 0.03125, zero height 10 percent", m_iCols, m_iRows, m_fCell);
			return Fail("MANUAL STEP: the terrain entity 'Terrain' is placed at 0,0,0 and selected. Right-click it in the Hierarchy -> Create new terrain, set " + grid + ", click Create, save (Ctrl+S), then run Import bundle again.");
		}

		if (m_bHeights && !ImportHeights(we, api, dir + "/heightmap.asc"))
			return false;

		// roads before objects: road generators flatten terrain, objects then sit on it
		BB_FeatureImporter features = new BB_FeatureImporter(api);
		if (!m_sTile.IsEmpty())
		{
			features.SetTile(m_sTile, m_fTX0, m_fTZ0, m_fTX1, m_fTZ1);
			Note(string.Format("tile %1: %2..%3 m east, %4..%5 m north", m_sTile, m_fTX0, m_fTX1, m_fTZ0, m_fTZ1));
		}
		int layerId = api.GetCurrentEntityLayerId();
		if (m_bRoads)
		{
			features.ImportRoads(dir + "/roads.layer", layerId);
			features.ImportRoadMarkings(dir + "/road_markings.layer", layerId);
			features.ImportBridges(dir + "/objects/bridges.csv", layerId);
			features.ImportRivers(dir + "/rivers.layer", layerId);
		}
		if (m_bVegetation)
			features.ImportVegetation(dir + "/handoff/vegetation_outlines.txt", layerId,
				m_bObjects && features.HasRows(dir + "/objects/scrub.csv"));
		else
			features.ClearVegetation();
		if (m_bObjects)
			features.ImportObjects(dir + "/objects", layerId);
		// the road generators reshape the ground; settle every object on the final terrain
		if (m_bRoads || m_bObjects)
			features.SettleObjects();
		// sky, sun, clouds and the ocean: a new world has none of them
		features.ApplyEnvironment(features.ManifestField(dir, "environment"));
		features.ApplyLocation(dir);
		m_sReport += features.GetReport();

		Note("import finished");
		if (!m_bHeadless)
		{
			Workbench.Dialog("Biome Brain", "Import finished. Check the log (Log Console) for the self-check, then save the world (Ctrl+S).");
			// road generators flatten the ground after a frame or two (the editor
			// kept running behind the dialog); seat the objects on the final ground
			// (and the bridges at their heights)
			if (m_bRoads)
				features.SettleObjects();
		}
		return true;
	}

	//------------------------------------------------------------------------
	//! Make sure exactly one GenericTerrainEntity exists, at 0,0,0, so the
	//! bundle's SW-corner-origin coordinates line up with no offset.
	protected bool EnsureTerrainEntity(WorldEditorAPI api)
	{
		IEntitySource terrain;
		int found = 0;
		int n = api.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			if (src && src.GetClassName() == "GenericTerrainEntity")
			{
				found++;
				if (!terrain)
					terrain = src;
			}
		}
		if (found > 1)
			return Fail(string.Format("This world has %1 GenericTerrainEntity entities. Delete the extras and keep one.", found));

		api.BeginEntityAction("Biome Brain terrain entity");
		if (!terrain)
		{
			terrain = api.CreateEntity("GenericTerrainEntity", "Terrain", api.GetCurrentEntityLayerId(), null, vector.Zero, vector.Zero);
			if (!terrain)
			{
				api.EndEntityAction("Biome Brain terrain entity");
				return Fail("Could not create a GenericTerrainEntity.");
			}
			Print("[BiomeBrain] created GenericTerrainEntity 'Terrain' at 0,0,0");
		}
		else
		{
			vector pos;
			terrain.Get("coords", pos);
			if (pos != vector.Zero)
			{
				api.SetVariableValue(terrain, null, "coords", "0 0 0");
				PrintFormat("[BiomeBrain] moved GenericTerrainEntity from %1 to 0,0,0", pos);
			}
		}
		// the physics layers every stock terrain has (GenericTerrain_Default.et). A
		// bare GenericTerrainEntity has none: people stand on it, but the wheels
		// of vehicles find no ground and no car can drive.
		string preset;
		terrain.Get("LayerPreset", preset);
		if (preset.IsEmpty())
		{
			if (api.SetVariableValue(terrain, null, "LayerPreset", "Terrain"))
				Print("[BiomeBrain] terrain: LayerPreset set to Terrain (vehicles can drive)");
			else
				Print("[BiomeBrain] terrain: could not set LayerPreset to Terrain: vehicles will not drive", LogLevel.WARNING);
		}
		api.EndEntityAction("Biome Brain terrain entity");
		api.SetEntitySelection(terrain);
		return true;
	}

	//------------------------------------------------------------------------
	protected bool ImportHeights(WorldEditor we, WorldEditorAPI api, string ascPath)
	{
		// --- terrain must exist and match the grid ---
		int resX = api.GetTerrainResolutionX(0);
		int resZ = api.GetTerrainResolutionY(0);
		int tilesX = api.GetTerrainTilesX(0);
		int tilesZ = api.GetTerrainTilesY(0);
		float unit = api.GetTerrainUnitScale(0);
		vector bmin, bmax;
		we.GetTerrainBounds(bmin, bmax);
		PrintFormat("[BiomeBrain] terrain: res %1 x %2, tiles %3 x %4, cell %5 m, bounds %6 .. %7", resX, resZ, tilesX, tilesZ, unit, bmin, bmax);

		if (resX <= 0 || tilesX <= 0)
			return Fail("No terrain found. Place a GenericTerrainEntity at 0,0,0, right-click it -> Create new terrain, save, then run this again.");

		// A headless build wrote the heights with Write-TerrainHeights.ps1, which
		// left the five points to check; parsing a 20 km heightmap.asc (780 MB)
		// in script for them takes minutes and may not work at all.
		string checkPath = ascPath;
		checkPath.Replace("heightmap.asc", "heights_check.txt");
		bool fromCheck = m_bHeadless && !m_bFlipX && !m_bFlipZ && ReadHeightsCheck(checkPath);
		if (!fromCheck && !m_aHeights && !ReadAsc(ascPath))
			return false;

		// The editor reports VERTICES: N cells -> N + 1 vertices per side. Accept a
		// file with the same count, or one short (Biome Brain writes N samples for
		// an N-cell terrain); the missing north/east edge repeats the last sample.
		bool sameX = resX == m_iCols || resX == m_iCols + 1;
		bool sameZ = resZ == m_iRows || resZ == m_iRows + 1;
		if (!sameX || !sameZ)
			return Fail(string.Format("Grid mismatch: terrain has %1 x %2 vertices but heightmap.asc is %3 x %4 samples. Recreate the terrain with the grid from ENFUSION_IMPORT.md.", resX, resZ, m_iCols, m_iRows));
		if (resX != m_iCols)
			PrintFormat("[BiomeBrain] terrain is %1 x %2 vertices, file %3 x %4: last north/east edge repeats the nearest sample", resX, resZ, m_iCols, m_iRows);
		if (Math.AbsFloat(unit - m_fCell) > 0.001)
			return Fail(string.Format("Cell size mismatch: terrain %1 m, heightmap.asc %2 m.", unit, m_fCell));

		if (fromCheck)
		{
			Note("checking the terrain against heights_check.txt");
			if (SelfCheck(api, bmin))
				return true;
			return Fail("The terrain does not match heights_check.txt. Close the world, run enfusion/tools/Write-TerrainHeights.ps1 on this terrain folder, reopen the world and import again.");
		}

		// Already written (e.g. by enfusion/tools/Write-TerrainHeights.ps1)? Then just verify.
		if (SelfCheck(api, bmin, true))
		{
			Note("terrain already matches heightmap.asc; skipping the height write");
			return true;
		}

		// --- tile layout, measured from tile 0,0 rather than assumed ---
		array<float> tile = {};
		if (!api.GetTerrainSurfaceTile(0, 0, 0, tile) || tile.Count() == 0)
			return Fail("Could not read terrain tile 0,0.");
		int tw = Math.Round(Math.Sqrt(tile.Count()));
		int th = tw;
		if (tw * th != tile.Count())
			return Fail(string.Format("Tile 0,0 has %1 samples, which is not square. Report this.", tile.Count()));
		// Tiles either share their edge vertices (tw = step + 1) or do not (tw = step).
		int stepX = tw;
		int stepZ = th;
		if ((resX - 1) == (tw - 1) * tilesX)
		{
			stepX = tw - 1;
			stepZ = th - 1;
		}
		PrintFormat("[BiomeBrain] writing %1 tiles of %2 x %3 samples, tile step %4", tilesX * tilesZ, tw, th, stepX);

		// --- write ---
		PrintFormat("[BiomeBrain] active editor tool: '%1'", api.GetCurrentToolName());
		bool began = api.BeginTerrainAction("Biome Brain heightmap");
		PrintFormat("[BiomeBrain] BeginTerrainAction returned %1", began);
		int bad = 0;
		for (int tz = 0; tz < tilesZ; tz++)
		{
			for (int tx = 0; tx < tilesX; tx++)
			{
				if (!api.GetTerrainSurfaceTile(0, tx, tz, tile))
				{
					api.EndTerrainAction("Biome Brain heightmap");
					return Fail(string.Format("Could not read terrain tile %1,%2.", tx, tz));
				}
				if (tile.Count() != tw * th)
				{
					api.EndTerrainAction("Biome Brain heightmap");
					return Fail(string.Format("Tile %1,%2 has %3 samples, expected %4 x %5. Tile layout differs from what this plugin assumes; report this.", tx, tz, tile.Count(), tw, th));
				}
				for (int lz = 0; lz < th; lz++)
				{
					int gz = tz * stepZ + lz;
					for (int lx = 0; lx < tw; lx++)
					{
						int gx = tx * stepX + lx;
						tile[lz * tw + lx] = SampleGrid(gx, gz);
					}
				}
				if (!api.SetTerrainSurfaceTile(0, tx, tz, tile))
				{
					api.EndTerrainAction("Biome Brain heightmap");
					return Fail(string.Format("The editor refused to write terrain tile %1,%2 (SetTerrainSurfaceTile returned false; active tool '%3'). Close the world, run enfusion/tools/Write-TerrainHeights.ps1 on this terrain folder, reopen the world and run Import bundle again to verify.", tx, tz, api.GetCurrentToolName()));
				}
			}
			PrintFormat("[BiomeBrain] heights: tile row %1 / %2", tz + 1, tilesZ);
		}
		api.EndTerrainAction("Biome Brain heightmap");

		if (bad > 0)
			PrintFormat("[BiomeBrain] WARNING: %1 tiles could not be read or written", bad, level: LogLevel.WARNING);

		SelfCheck(api, bmin);
		return true;
	}

	//------------------------------------------------------------------------
	//! Height for world grid point (gx east, gz north), honouring flip options.
	protected float SampleGrid(int gx, int gz)
	{
		// clamp: the terrain may have one more vertex per side than the file
		if (gx > m_iCols - 1) gx = m_iCols - 1;
		if (gz > m_iRows - 1) gz = m_iRows - 1;
		int col = gx;
		if (m_bFlipX)
			col = m_iCols - 1 - gx;
		int row = m_iRows - 1 - gz; // asc row 0 = north
		if (m_bFlipZ)
			row = gz;
		float v = m_aHeights[row * m_iCols + col];
		if (v == m_fNoData)
			return 0;
		return v;
	}

	//------------------------------------------------------------------------
	//! Read back the four corners and the centre and compare with the file.
	//! A point deeper than a terrain can hold (a real sea floor) was clamped to
	//! the floor by Write-TerrainHeights.ps1, and counts as a match there.
	protected bool SelfCheck(WorldEditorAPI api, vector origin, bool quiet = false)
	{
		array<int> gxs = {2, m_iCols - 3, 2, m_iCols - 3, m_iCols / 2};
		array<int> gzs = {2, 2, m_iRows - 3, m_iRows - 3, m_iRows / 2};
		array<string> names = {"SW", "SE", "NW", "NE", "centre"};
		int worst = 0;
		float worstErr = 0;
		for (int i = 0; i < gxs.Count(); i++)
		{
			float wx = origin[0] + gxs[i] * m_fCell;
			float wz = origin[2] + gzs[i] * m_fCell;
			float got = api.GetTerrainSurfaceY(wx, wz); // world Y; terrain entity sits at Y = 0
			float want;
			if (m_aCheckHeights)
				want = m_aCheckHeights[i];
			else
				want = SampleGrid(gxs[i], gzs[i]);
			float err = Math.AbsFloat(got - want);
			// -204.78125 m: the lowest height of an Enfusion terrain
			if (want < -204.78125 && Math.AbsFloat(got + 204.78125) <= 0.5)
				err = 0;
			if (!quiet)
				Note(string.Format("check %1 (x %2, z %3): terrain %4 m, file %5 m, diff %6", names[i], wx, wz, got, want, err));
			if (err > worstErr)
			{
				worstErr = err;
				worst = i;
			}
		}
		bool ok = worstErr <= 0.5;
		if (quiet)
		{
			if (ok)
				Note("self-check passed: terrain matches heightmap.asc at corners and centre");
			return ok;
		}
		if (!ok)
			Note(string.Format("SELF-CHECK FAILED: worst point %1 off by %2 m. Heights may be flipped/transposed or clipped by the terrain's height range.", names[worst], worstErr));
		else
			Note("self-check passed: terrain matches heightmap.asc at corners and centre");
		return ok;
	}

	//------------------------------------------------------------------------
	//! heights_check.txt (see Write-TerrainHeights.ps1): the grid header and one
	//! "height <metres> <gx> <gz>" line per SelfCheck point. False when there is
	//! no usable file, and the caller reads heightmap.asc instead.
	protected bool ReadHeightsCheck(string path)
	{
		if (!FileIO.FileExists(path))
			return false;
		FileHandle f = FileIO.OpenFile(path, FileMode.READ);
		if (!f)
			return false;
		m_iCols = 0;
		m_iRows = 0;
		m_fCell = 0;
		array<float> want = {};
		string line;
		array<string> tok = {};
		while (f.ReadLine(line) >= 0)
		{
			tok.Clear();
			line.Split(" ", tok, true);
			if (tok.Count() < 2)
				continue;
			if (tok[0] == "ncols")
				m_iCols = tok[1].ToInt();
			else if (tok[0] == "nrows")
				m_iRows = tok[1].ToInt();
			else if (tok[0] == "cellsize")
				m_fCell = tok[1].ToFloat();
			else if (tok[0] == "height")
				want.Insert(tok[1].ToFloat());
		}
		f.Close();
		if (m_iCols <= 0 || m_iRows <= 0 || m_fCell <= 0 || want.Count() != 5)
			return false;
		m_aCheckHeights = want;
		return true;
	}

	//------------------------------------------------------------------------
	protected bool ReadAsc(string path)
	{
		FileHandle f = FileIO.OpenFile(path, FileMode.READ);
		if (!f)
			return Fail("Cannot open " + path);

		m_iCols = 0;
		m_iRows = 0;
		m_fCell = 0;
		m_fNoData = -9999;
		string line;
		array<string> tok = {};

		// 6-line header (ncols, nrows, xllcorner, yllcorner, cellsize, NODATA_value)
		for (int h = 0; h < 6; h++)
		{
			if (f.ReadLine(line) < 0)
			{
				f.Close();
				return Fail("heightmap.asc header is truncated");
			}
			tok.Clear();
			line.Split(" ", tok, true);
			if (tok.Count() < 2)
				continue;
			string key = tok[0];
			key.ToLower();
			if (key == "ncols")
				m_iCols = tok[1].ToInt();
			else if (key == "nrows")
				m_iRows = tok[1].ToInt();
			else if (key == "cellsize")
				m_fCell = tok[1].ToFloat();
			else if (key == "nodata_value")
				m_fNoData = tok[1].ToFloat();
		}
		if (m_iCols <= 0 || m_iRows <= 0 || m_fCell <= 0)
		{
			f.Close();
			return Fail(string.Format("heightmap.asc header unreadable (ncols %1, nrows %2, cellsize %3)", m_iCols, m_iRows, m_fCell));
		}
		PrintFormat("[BiomeBrain] reading %1: %2 x %3, cell %4 m", path, m_iCols, m_iRows, m_fCell);

		m_aHeights = {};
		float lo = 1e9;
		float hi = -1e9;
		for (int r = 0; r < m_iRows; r++)
		{
			if (f.ReadLine(line) < 0)
			{
				f.Close();
				return Fail(string.Format("heightmap.asc ends at row %1 of %2", r, m_iRows));
			}
			tok.Clear();
			line.Split(" ", tok, true);
			if (tok.Count() < m_iCols)
			{
				f.Close();
				return Fail(string.Format("heightmap.asc row %1 has %2 values, expected %3 (line %4 chars; ReadLine may be truncating long lines)", r, tok.Count(), m_iCols, line.Length()));
			}
			for (int c = 0; c < m_iCols; c++)
			{
				float v = tok[c].ToFloat();
				m_aHeights.Insert(v);
				if (v != m_fNoData)
				{
					if (v < lo) lo = v;
					if (v > hi) hi = v;
				}
			}
			if (r % 256 == 0)
				PrintFormat("[BiomeBrain] read row %1 / %2", r, m_iRows);
		}
		f.Close();
		PrintFormat("[BiomeBrain] heightmap.asc range %1 .. %2 m", lo, hi);
		return true;
	}

	//------------------------------------------------------------------------
	protected bool Fail(string msg)
	{
		Print("[BiomeBrain] " + msg, LogLevel.ERROR);
		m_sReport += msg + "\n";
		if (!m_bHeadless)
			Workbench.Dialog("Biome Brain import failed", msg);
		return false;
	}

	//------------------------------------------------------------------------
	[ButtonAttribute("Import", true)]
	protected int ButtonImport()
	{
		return 1;
	}

	[ButtonAttribute("Cancel")]
	protected int ButtonCancel()
	{
		return 0;
	}
}
