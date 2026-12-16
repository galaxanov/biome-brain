// Biome Brain: roads, rivers, vegetation and objects import (called by BB_ImportBundlePlugin).
//
// Roads: reads the bundle's roads.layer (one SplineShapeEntity per road, local
// metres from the SW corner, generator prefab named in a "fq:" comment) and
// creates each spline in the editor, then a RoadGeneratorEntity prefab as its
// direct child (its RoadWidth set when the line gives "width:"). Creating the
// generator in the editor avoids the 4% load hang a generator nested in a
// .layer file causes. Spline Y is snapped to the live terrain, not taken from
// the file. road_markings.layer (the painted lines beside the main roads)
// goes the same way, each spline with a stock runway line generator.
//
// Rivers: reads rivers.layer the same way and puts an R_RiverMedium_01 river
// generator under each spline, its Width from the file. Spline Y is the
// channel bed from the file (never rising downstream), not the live terrain.
//
// Objects: reads objects/{buildings,fences,roadside_fences,walls,trees,powerlines,powertowers,guardrails,sites,handplaced}.csv
// rows `"prefab" X Y Z Yaw Pitch Roll Scale` (yaw = compass bearing, clockwise
// from north/+Z). outcrops.csv (granite outcrops, outcrops.py) is the one file
// whose Pitch and Roll (degrees the model's +Z end and +X side are raised) and
// Y (the ground less the rock's sink) are used. A prefab "PLACEHOLDER_<KEY>" is replaced by the "prefab" of
// key <key> in objects/prefab_mapping.json, and that key's "yaw_offset" is
// added at import. A key left as a placeholder there falls back to a tested
// Arma Reforger prefab (DefaultObjectPrefab); rows with no prefab either way
// are skipped and counted. Y, pitch and roll come from the live terrain under
// the model's own feet (BB_Seat.c: one rule for every kind), except in
// handplaced.csv (objects placed by hand, placements/<profile>/*.csv): a row
// with a 9th number keeps that height over the ground (its offset, in m; a
// row's Y is never compared with the live ground, which the road generator
// may have flattened), also when the objects are settled.
//
// Everything created is named with a "BB_" prefix; a re-run deletes those first.

class BB_FeatureImporter
{
	static const string BRIDGE_PREFIX = "BB_Road_Bridge_";
	static const float ROCK_SINK_M = 0.25;  // rocks.csv boulders sit this deep in the ground
	static const string HAND_PREFIX = "BB_Obj_handplaced_";
	static const string ROCK_PREFIX = "BB_Obj_rocks_";       // objects/rocks.csv: boulders, beach props
	static const string CANYON_PREFIX = "BB_Obj_canyon_";    // objects/canyon.csv: lush canyon floors
	static const float OUTCROP_SINK_MAX_M = 12;
	protected WorldEditorAPI m_API;
	protected string m_sReport;
	protected float m_fMapSize = 2048; // set from the terrain: vertices-1 * cell
	protected ref map<string, string> m_mPrefab = new map<string, string>();
	protected ref map<string, float> m_mYawOffset = new map<string, float>();
	protected int m_iElsewhere;        // features skipped: they belong to another tile
	protected int m_iSwapped;          // forest generator trees swapped to Californian species
	protected ref BB_Seat m_Seat;      // the seating rule and the models' feet
	protected bool m_bWaterWarned;     // the clear river water is missing (said once)

	void BB_FeatureImporter(WorldEditorAPI api)
	{
		m_API = api;
		int verts = api.GetTerrainResolutionX(0);
		if (verts > 1)
			m_fMapSize = (verts - 1) * api.GetTerrainUnitScale(0);
	}

	string GetReport()
	{
		return m_sReport;
	}

	//------------------------------------------------------------------------
	// Tiles: a big map is imported one tile at a time (Build-EnfusionMap.ps1
	// -TileSize), saving and reopening the world in between, so Workbench's
	// memory follows the tile, not the map. A feature belongs to the tile its
	// first point (objects: its position) lies in. Names get "@<tag>", and a
	// tile import deletes and settles only its own tile's entities.
	protected string m_sTile;          // "" = the whole map
	protected float m_fTX0, m_fTZ0, m_fTX1, m_fTZ1;

	void SetTile(string tag, float x0, float z0, float x1, float z1)
	{
		m_sTile = tag;
		m_fTX0 = x0;
		m_fTZ0 = z0;
		m_fTX1 = x1;
		m_fTZ1 = z1;
	}

	bool IsTiled()
	{
		return !m_sTile.IsEmpty();
	}

	//! True if x,z is in the current tile (always, with no tile). A tile's
	//! east and north edges belong to the next tile, except at the map edge. A
	//! point a little off the map (a painted line beside a road that starts on
	//! the edge) belongs to the edge tile: no tile took it before.
	bool InTile(float x, float z)
	{
		if (m_sTile.IsEmpty())
			return true;
		x = Math.Clamp(x, 0, m_fMapSize);
		z = Math.Clamp(z, 0, m_fMapSize);
		bool inX = x >= m_fTX0 && (x < m_fTX1 || m_fTX1 >= m_fMapSize);
		bool inZ = z >= m_fTZ0 && (z < m_fTZ1 || m_fTZ1 >= m_fMapSize);
		return inX && inZ;
	}

	//! True if any of the square x0..x1, z0..z1 can be in the current tile.
	protected bool BlockInTile(float x0, float z0, float x1, float z1)
	{
		return x1 >= m_fTX0 && x0 <= m_fTX1 && z1 >= m_fTZ0 && z0 <= m_fTZ1;
	}

	//! "; N in other tiles" for a tile import's report line.
	protected string Elsewhere()
	{
		if (!IsTiled() || m_iElsewhere == 0)
			return "";
		return string.Format("; %1 in other tiles", m_iElsewhere);
	}

	//! An entity name with the tile tag on the end.
	string Tagged(string name)
	{
		if (m_sTile.IsEmpty())
			return name;
		return name + "@" + m_sTile;
	}

	//! True if src is one of ours with this prefix and belongs to the current
	//! tile: tagged with it, or untagged (a whole-map import) and placed in it.
	protected bool Mine(IEntitySource src, string prefix)
	{
		if (!src)
			return false;
		string name = src.GetName();
		if (!name.StartsWith(prefix))
			return false;
		if (m_sTile.IsEmpty())
			return true;
		if (name.EndsWith("@" + m_sTile))
			return true;
		if (name.Contains("@"))
			return false;
		vector pos;
		src.Get("coords", pos);
		return InTile(pos[0], pos[2]);
	}

	protected void Note(string msg)
	{
		Print("[BiomeBrain] " + msg);
		m_sReport += msg + "\n";
	}

	//------------------------------------------------------------------------
	//! Delete every entity whose name starts with prefix (with a tile set: in
	//! that tile only). Returns the count.
	int DeleteByPrefix(string prefix)
	{
		array<IEntitySource> doomed = {};
		int n = m_API.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (Mine(src, prefix))
				doomed.Insert(src);
		}
		if (doomed.Count() > 0)
			m_API.DeleteEntities(doomed);
		return doomed.Count();
	}

	//------------------------------------------------------------------------
	//! Seat every imported object on the terrain as it is now, by the one rule of
	//! BB_Seat.c: no side of its model hangs in the air. Road generators flatten
	//! the ground a frame or more after they are created, so this runs again after
	//! the plugin's closing dialog and from the NET API (BB_Settle, until nothing
	//! moves). Returns the number moved.
	int SettleObjects()
	{
		int moved = 0, seen = 0, stubborn = 0;
		string stubbornName;
		float worst = 0;
		int start = System.GetTickCount();
		BB_Seat seat = Seat();
		seat.m_mUnknown.Clear();
		m_API.BeginEntityAction("Biome Brain settle objects");
		int n = m_API.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (!Mine(src, "BB_Obj_"))
				continue;
			string name = src.GetName();
			// outcrops were seated with their own sink and lean at import, and keep
			// clear of the roads whose generators reshape the ground
			if (name.StartsWith("BB_Obj_outcrops_"))
				continue;
			FreePlacement(src);
			IEntity ent = m_API.SourceToEntity(src);
			BB_SeatModel model = seat.ModelOf(src, ent);
			seen++;
			vector pos, angles;
			src.Get("coords", pos);
			src.Get("angles", angles);
			float g;
			if (!model || Held(name))
				g = GroundY(pos[0], pos[2]) + HandOffset(name);   // its own height over the ground
			else
			{
				seat.Place(model, pos[0], pos[2], angles[1], BB_Seat.ScaleOf(src), name.StartsWith(HAND_PREFIX), -HandOffset(name));
				g = seat.m_fY;
				vector lean = seat.Angles();
				if (Math.AbsFloat(lean[0] - angles[0]) > 0.2 || Math.AbsFloat(lean[2] - angles[2]) > 0.2)
					m_API.SetVariableValue(src, null, "angles", string.Format("%1 %2 %3", lean[0], angles[1], lean[2]));
			}
			// Many prefabs keep coords Y relative to the terrain, so the engine adds
			// the ground height to it. Measure what the stored Y really becomes
			// (entity origin minus stored Y: 0 for absolute, the ground for
			// terrain-relative) and store whatever puts the origin at g.
			float base = 0;
			src.Get("coords", pos);
			ent = m_API.SourceToEntity(src);      // a changed variable may have made it anew
			if (ent)
				base = ent.GetOrigin()[1] - pos[1];
			float d = pos[1] + base - g;     // how far the object really is above its target
			if (Math.AbsFloat(d) < 0.01)
				continue;
			if (Math.AbsFloat(d) > Math.AbsFloat(worst))
				worst = d;
			m_API.SetVariableValue(src, null, "coords", string.Format("%1 %2 %3", pos[0], g - base, pos[2]));
			moved++;
			// is it there? If the engine put it somewhere worse, it gets its old place back
			ent = m_API.SourceToEntity(src);
			if (!ent || Math.AbsFloat(ent.GetOrigin()[1] - g) < 0.02)
				continue;
			stubborn++;
			if (stubborn == 1)
				stubbornName = name + " " + BB_Seat.PrefabOf(src);
			if (Math.AbsFloat(ent.GetOrigin()[1] - g) <= Math.AbsFloat(d))
				continue;
			m_API.SetVariableValue(src, null, "angles", string.Format("%1 %2 %3", angles[0], angles[1], angles[2]));
			m_API.SetVariableValue(src, null, "coords", string.Format("%1 %2 %3", pos[0], pos[1], pos[2]));
		}
		m_API.EndEntityAction("Biome Brain settle objects");
		Note(string.Format("objects: settled %1 of %2 onto the ground (largest correction %3 m, measured at the entity origin) in %4 s", moved, seen, worst, (System.GetTickCount() - start) / 1000));
		if (stubborn > 0)
			Note(string.Format("objects: %1 would not stay where they were put (the first: %2)", stubborn, stubbornName));
		if (!seat.Unknown().IsEmpty())
			Note(seat.Unknown());
		return moved + SettleBridges();
	}

	protected BB_Seat Seat()
	{
		if (!m_Seat)
			m_Seat = new BB_Seat(m_API);
		m_Seat.m_fMapSize = m_fMapSize;
		return m_Seat;
	}

	//! True for an object that keeps a height of its own over the ground: one
	//! placed by hand with a height, and generated ones held over it (a log
	//! across a creek). A generated rock's sink is only the least it goes down.
	protected static bool Held(string name)
	{
		if (name.StartsWith(HAND_PREFIX))
			return name.Contains("_z");
		return HandOffset(name) > 0;
	}

	//------------------------------------------------------------------------
	//! The floating check: for every imported object, how far the part of its
	//! model that should be on the ground stands over it, measured on the entity
	//! as the engine has it. One line per kind, and the worst places with their
	//! coordinates in `path` (a text file). "FLOATING" starts the first line when
	//! anything hangs over BB_Seat.WARN_M.
	string CheckGround(string path)
	{
		map<string, int> count = new map<string, int>();
		map<string, int> held = new map<string, int>();
		map<string, int> over = new map<string, int>();
		map<string, int> far = new map<string, int>();
		map<string, int> buried = new map<string, int>();
		map<string, float> worst = new map<string, float>();
		array<string> places = {};
		int hanging = 0, all = 0;
		int start = System.GetTickCount();
		BB_Seat seat = Seat();
		int n = m_API.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (!Mine(src, "BB_Obj_"))
				continue;
			IEntity ent = m_API.SourceToEntity(src);
			if (!ent)
				continue;
			string name = src.GetName();
			string kind = name.Substring(7, name.Length() - 7);
			kind = kind.Substring(0, kind.IndexOf("_"));
			if (name.StartsWith("BB_Obj_roadside_fences_"))
				kind = "roadside_fences";
			count.Set(kind, count.Get(kind) + 1);
			all++;
			BB_SeatModel model = seat.ModelOf(src, ent);
			if (!model || model.m_sKind == "own" || Held(name))
			{
				held.Set(kind, held.Get(kind) + 1);
				continue;
			}
			vector at = ent.GetOrigin();
			seat.ReadAxes(ent);
			seat.m_fY = at[1];
			seat.Measure(model, at[0], at[2], BB_Seat.ScaleOf(src));
			float gap = seat.m_fGap;
			if (seat.m_bBuried)
				buried.Set(kind, buried.Get(kind) + 1);
			if (!worst.Contains(kind) || gap > worst.Get(kind))
				worst.Set(kind, gap);
			if (gap > BB_Seat.TOLERANCE_M)
				over.Set(kind, over.Get(kind) + 1);
			if (gap <= BB_Seat.WARN_M && !seat.m_bBuried)
				continue;
			string what = "buried";
			if (gap > BB_Seat.WARN_M)
			{
				far.Set(kind, far.Get(kind) + 1);
				hanging++;
				what = "gap";
			}
			int cm = Math.Round(Math.Max(gap, 0) * 100);
			string order = cm.ToString();
			while (order.Length() < 6)
				order = "0" + order;
			places.Insert(string.Format("%1 %2 %3 m at %4 %5 (height %6) %7 %8", order, what, cm * 0.01, at[0], at[2], at[1], name, BB_Seat.PrefabOf(src)));
		}
		string s = string.Format("ground check: %1 objects, none over %2 m off the ground (%3 s)\n", all, BB_Seat.WARN_M, (System.GetTickCount() - start) / 1000);
		if (hanging > 0)
			s = string.Format("FLOATING: %1 of %2 objects hang over %3 m off the ground (%4 s)\n", hanging, all, BB_Seat.WARN_M, (System.GetTickCount() - start) / 1000);
		foreach (string k, int c : count)
			s += string.Format("  %1: %2 objects, worst gap %3 m, %4 over 0.1 m, %5 over 0.25 m, %6 buried, %7 held at their own height\n", k, c, worst.Get(k), over.Get(k), far.Get(k), buried.Get(k), held.Get(k));
		places.Sort(true);
		FileHandle f;
		if (!path.IsEmpty())
			f = FileIO.OpenFile(path, FileMode.WRITE);
		if (f)
		{
			f.WriteLine(s);
			f.WriteLine("The worst places first: centimetres, what, gap, east and north in the map's metres.");
			foreach (int p, string place : places)
			{
				if (p < 1000)
					f.WriteLine(place);
			}
			f.Close();
			s += "  worst places: " + path + "\n";
		}
		else if (places.Count() > 0)
			s += "  worst: " + places[0] + "\n";
		return s;
	}

	//------------------------------------------------------------------------
	//! Put every bridge deck and pier back at its own height (see BridgeName).
	//! The game's building prefabs keep coords Y relative to the terrain, so a
	//! piece placed right moves along when a road or river generator reshapes the
	//! ground under its pivot, or the ground changes on a reload. Runs with
	//! SettleObjects, so everywhere the objects are settled. Returns the number moved.
	int SettleBridges()
	{
		int seen = 0, moved = 0;
		float worst = 0;
		m_API.BeginEntityAction("Biome Brain settle bridges");
		int n = m_API.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (!Mine(src, BRIDGE_PREFIX))
				continue;
			IEntity ent = m_API.SourceToEntity(src);
			if (!ent)
				continue;
			seen++;
			float d = ent.GetOrigin()[1] - BridgeHeight(src.GetName());
			if (Math.AbsFloat(d) < 0.01)
				continue;
			if (Math.AbsFloat(d) > Math.AbsFloat(worst))
				worst = d;
			vector pos;
			src.Get("coords", pos);
			m_API.SetVariableValue(src, null, "coords", string.Format("%1 %2 %3", pos[0], pos[1] - d, pos[2]));
			moved++;
		}
		m_API.EndEntityAction("Biome Brain settle bridges");
		if (seen > 0)
			Note(string.Format("objects: bridges held at their height, %1 of %2 pieces moved back (largest correction %3 m)", moved, seen, worst));
		return moved;
	}

	//! The name of a bridge piece holds its height, so it can be put back with no
	//! bundle at hand (BB_Settle after a reload): BB_Road_Bridge_<n>_Y<millimetres
	//! + 1,000,000: never negative, a pier's pivot can lie under the sea level>.
	protected string BridgeName(int serial, float y)
	{
		int mm = Math.Round(y * 1000);
		mm += 1000000;
		return BRIDGE_PREFIX + serial.ToString() + "_Y" + mm.ToString();
	}

	protected float BridgeHeight(string name)
	{
		int at = name.IndexOf("_Y") + 2;
		int end = name.IndexOf("@");           // the tile tag
		if (end < 0)
			end = name.Length();
		int mm = name.Substring(at, end - at).ToInt();
		mm -= 1000000;
		return mm * 0.001;
	}

	//------------------------------------------------------------------------
	//! The height over the ground an object's row carries: the "_z<cm>" of its
	//! name (BB_Obj_handplaced_<serial>_z<cm>[@tile]), 0 without one.
	static float HandOffset(string name)
	{
		string rest = name;
		int at = rest.IndexOf("@");
		if (at >= 0)
			rest = rest.Substring(0, at);
		int zi = rest.IndexOf("_z");
		if (zi < 0)
		{
			if (name.StartsWith(ROCK_PREFIX))
				return -ROCK_SINK_M;   // a boulder of an older bundle sits in the gravel, not on it
			return 0;
		}
		return rest.Substring(zi + 2, rest.Length() - zi - 2).ToInt() * 0.01;
	}

	//------------------------------------------------------------------------
	//! Give the world everything Bohemia's EmptyArland world has around its
	//! terrain: sky, sun/moon/stars, clouds and ocean (settings on the
	//! GenericWorldEntity), plus the lighting, post-process stack, fog, camera
	//! manager, time-and-weather manager, ambient sounds and forest sync manager
	//! (entities). Values were copied from EmptyArland's layer text. A new world
	//! has none of them: no water, and terrain that renders white with no light.
	//! Settings already set and entities already present are left alone.
	//! environment is the profile's air preset (manifest.json "environment"):
	//! "ca-coast" gives a new world a cool blue-white haze in place of the grey.
	void ApplyEnvironment(string environment = "")
	{
		IEntitySource world = FindByClass("GenericWorldEntity");
		if (!world)
		{
			Note("environment: no GenericWorldEntity in the world, skipped");
			return;
		}
		// A world this has not run on has no light yet. What every stock world has
		// and Biome Brain's did not (lens flares, wet shore, a sky probe) goes to
		// such a world only: an existing world keeps the air it has.
		bool fresh = true;
		if (FindByClass("GenericWorldLightEntity"))
			fresh = false;

		m_API.BeginEntityAction("Biome Brain environment");
		int added = 0;
		added += SetIfEmpty(world, "SkyPreset", "{621C7F2EC2763297}Terrains/Common/Sky/Atmosphere/Atmosphere.emat");
		added += SetIfEmpty(world, "PlanetPreset", "{C8DD10DC67D45E10}Terrains/Common/Sky/Planets/Stars_01.emat,{7037BF6589EEFD5D}Terrains/Common/Sky/Planets/Sun_01.emat,{63C716F4064F5D43}Terrains/Common/Sky/Planets/Moon_01.emat,{E9A96C987913DBD2}Terrains/Common/Sky/Clouds/Clouds_Distant_Semi01.emat");
		added += SetIfEmpty(world, "CloudsRenderer", "1");
		added += SetIfEmpty(world, "CloudsPreset", "{D3683C927920C51D}Terrains/Common/Sky/Clouds/Clouds_Volumetric.emat");
		// Pacific swell: Biome Brain's copies (enfusion/addon)
		// of the stock ocean material (darker, colder scattering than its teal, which
		// glowed electric blue on big crests; stronger shore foam) and of Windy2's
		// simulation at a higher wind (13 instead of 10.2) with the stock
		// material's foam threshold (a low one turns the whole sea white), and
		// nearly no waves running against the wind (0.05 instead of 0.661: that
		// sea stood still or ran out from the beach). Build-EnfusionMap.ps1
		// writes the map's own OceanWindAngle into the addon's copy.
		added += SetIfEmpty(world, "OceanMaterial", "{5A5C7EAD2A305E51}Terrains/BiomeBrain/BB_Ocean_01.emat");
		added += SetIfEmpty(world, "OceanSimulation", "{3E540F41717BDE37}Terrains/BiomeBrain/BB_OceanSimSwell_01.emat");
		// The breakers at the shore are a second wave system, which runs toward
		// the land by the distance to it. The ocean material's ShoreWave values do
		// nothing without this setting and a shore map (BB_BuildShoreMap). Every
		// stock island has both. Only under Biome Brain's own sea: an ocean the
		// user chose keeps its shore as it is (Update-Atmosphere.ps1 does the same).
		ResourceName oceanSim;
		world.Get("OceanSimulation", oceanSim);
		if (oceanSim.Contains("BB_OceanSimSwell_01"))
			added += SetIfEmpty(world, "ShoreSimulation", "{FF44213235FE9E4C}Terrains/Common/Water/Ocean/Simulation/ShoreSim_base.emat");
		// the wet band along rivers and creeks: the values of every stock island.
		// Without them the engine soaks the banks far above the water, and creek
		// banks and boulders shone white-blue like a sheet of ice. Biome Brain
		// switches that band on for each of its creeks, so every world gets them.
		added += SetIfEmpty(world, "RiverWetnessHeightAbove", "0");
		added += SetIfEmpty(world, "RiverWetnessFadeAbove", "0.1");
		added += SetIfEmpty(world, "RiverWetnessHeightBelow", "0");
		added += SetIfEmpty(world, "RiverWetnessFadeBelow", "1.6");
		added += SetIfEmpty(world, "RiverWetnessFadeCoef", "1");
		if (fresh)
		{
			// lens flares and the wet band along the shore: the values Everon,
			// Arland and Kolguyev share (GenericWorld_Eden.et)
			added += SetIfEmpty(world, "LensFlaresConfig", "{92489E4CCCB3D82F}Configs/LensFlares/LensFlares.conf");
			added += SetIfEmpty(world, "ShoreWetnessHeightAbove", "0.5");
			added += SetIfEmpty(world, "ShoreWetnessFadeAbove", "3");
			added += SetIfEmpty(world, "ShoreWetnessHeightBelow", "0.25");
			added += SetIfEmpty(world, "ShoreWetnessFadeBelow", "5");
			added += SetIfEmpty(world, "ShoreWetnessFadeCoef", "8");
		}

		int layer = m_API.GetCurrentEntityLayerId();
		vector mid = Vector(m_fMapSize * 0.5, 0, m_fMapSize * 0.5);

		// sun light and exposure: Everon's (Lighting_Eden.et)
		if (!FindByClass("GenericWorldLightEntity"))
		{
			IEntitySource light = m_API.CreateEntity("GenericWorldLightEntity", "Lighting", layer, null, vector.Zero, Vector(-45, -155, 0));
			SetAll(light, {"DirectLightLV=15", "DirectLightColor=1 1 1 0", "IndirectLightLV=14", "IndirectLightColor=1 1 1 0",
				"ShadowFactor=1", "PenumbraMultiplier=50", "SunAngularSize=0.5", "TargetEV=1.75", "TargetEVLimitBright=0.5", "TargetEVLimitDark=-0.5", "ManualHDRBrightnessLV=13"});
			added++;
		}

		// post-process stack: one parent effect with the rest as children, as
		// the stock worlds have it (GenericWorldPP_Default.et)
		if (!FindByClass("GenericWorldPPEffect"))
		{
			IEntitySource pp = m_API.CreateEntity("GenericWorldPPEffect", "PP_SSR", layer, null, vector.Zero, vector.Zero);
			SetAll(pp, {"Priority=0", "Profile=4"});
			PPChild(pp, layer, "HeightmapAO", {"Priority=1", "Material={A71F44A2FFA0FEA7}Common/Postprocess/HeightmapAO.emat"});
			PPChild(pp, layer, "GodRays", {"Priority=2", "Profile=1"});
			PPChild(pp, layer, "UnderWater", {"Priority=3", "Profile=5"});
			PPChild(pp, layer, "RainEffect", {"Priority=4", "Profile=7", "Material={FA4DE95A7276143D}Common/Postprocess/rain.emat"});
			PPChild(pp, layer, "SSDO", {"Priority=14", "Profile=3"});
			PPChild(pp, layer, "HBAO", {"Priority=15", "Profile=0"});
			PPChild(pp, layer, "HDR", {"Priority=16", "Profile=2"});
			PPChild(pp, layer, "PPAA", {"Priority=17", "Profile=6"});
			PPChild(pp, layer, "PP_Noise", {"Priority=19", "Material={BA5DE2A5962C178C}Common/Postprocess/NightNoise.emat"});
			added++;
		}

		// distance and height fog: the stock densities (FogHaze_Default.et, which
		// Everon uses unchanged). The coast preset turns the grey toward the cool
		// blue-white of a Big Sur clear day: bright haze toward the sun, clear
		// horizon blue away from it, at the stock brightness.
		if (!FindByClass("GenericWorldFogEntity"))
		{
			string fogColor = "Color=0.5 0.5 0.5 0";
			string fogBack = "ColorBack=0.4 0.4 0.4 0";
			if (environment == "ca-coast")
			{
				fogColor = "Color=0.47 0.50 0.55 0";
				fogBack = "ColorBack=0.29 0.42 0.54 0";
			}
			IEntitySource fog = m_API.CreateEntity("GenericWorldFogEntity", "Fog_Haze", layer, null, mid, vector.Zero);
			SetAll(fog, {"FakeDistFog=1", "HeightDensity=0.94", "DistanceDensity=0.362", "HeightOffset=0", fogColor, fogBack});
			added++;
		}

		// game-side managers (prefabs)
		added += AddPrefabOnce("SCR_CameraManager", "{33F9FD881E3700CC}Prefabs/World/Game/SCR_CameraManager.et", "CameraManager", vector.Zero);
		added += AddPrefabOnce("TimeAndWeatherManager", "{A3BAF78F6F03315B}Prefabs/World/Game/TimeAndWeatherManager.et", "TimeAndWeatherManager", vector.Zero);
		// Everon's ambient sounds: the base set (Arland's is this one without the
		// distant sounds and the crop-field bed; the game ships no coast set)
		added += AddPrefabOnce("AmbientSounds", "{434AFBBE90F2B078}Prefabs/Sounds/Environment/AmbientSounds_Everon.et", "AmbientSounds", vector.Zero);
		added += AddPrefabOnce("ForestSyncManager", "{7699E66077068406}Prefabs/World/Game/ForestSyncManager.et", "ForestSyncManager", mid);
		// the sky probe every stock world has (Everon's), 100 m over the middle of
		// the map: it lights the shadows and the reflections with the sky's colour
		if (fresh)
			added += AddPrefabOnce("EnvironmentProbe", "{CEEBCF612761AF3E}Prefabs/World/Game/Eden/EnvProbe_Eden.et", "EnvProbe", Vector(mid[0], Math.Max(GroundY(mid[0], mid[2]), 0.0) + 100, mid[2]));

		m_API.EndEntityAction("Biome Brain environment");
		Note(string.Format("environment: %1 item(s) added (sky, sun/moon, clouds, ocean, lighting, post-process, fog, camera, time and weather, ambient sound, forest sync, sky probe)", added));
	}

	//! First entity whose class name is cls.
	protected IEntitySource FindByClass(string cls)
	{
		for (int i = 0; i < m_API.GetEditorEntityCount(); i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (src && src.GetClassName() == cls)
				return src;
		}
		return null;
	}

	//! Create prefab unless an entity whose class or prefab path contains key exists.
	protected int AddPrefabOnce(string key, string prefab, string name, vector pos)
	{
		for (int i = 0; i < m_API.GetEditorEntityCount(); i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (!src)
				continue;
			if (src.GetClassName().Contains(key))
				return 0;
			BaseContainer anc = src.GetAncestor();
			if (anc && anc.GetResourceName().Contains(key))
				return 0;
		}
		if (!m_API.CreateEntity(prefab, name, m_API.GetCurrentEntityLayerId(), null, pos, vector.Zero))
		{
			Note("environment: could not create " + prefab);
			return 0;
		}
		return 1;
	}

	protected void PPChild(IEntitySource parent, int layer, string name, array<string> values)
	{
		IEntitySource e = m_API.CreateEntity("GenericWorldPPEffect", name, layer, parent, vector.Zero, vector.Zero);
		SetAll(e, values);
	}

	//! Set "key=value" pairs on an entity.
	protected void SetAll(IEntitySource src, array<string> values)
	{
		if (!src)
			return;
		foreach (string kv : values)
		{
			int eq = kv.IndexOf("=");
			string key = kv.Substring(0, eq);
			if (!m_API.SetVariableValue(src, null, key, kv.Substring(eq + 1, kv.Length() - eq - 1)))
				Note(string.Format("environment: could not set %1 on %2", key, src.GetName()));
		}
	}

	protected int SetIfEmpty(IEntitySource src, string key, string value)
	{
		if (src.IsVariableSet(key))
			return 0;
		if (!m_API.SetVariableValue(src, null, key, value))
		{
			Note("environment: could not set " + key);
			return 0;
		}
		return 1;
	}

	//------------------------------------------------------------------------
	//! A text value of the bundle's manifest.json ("" when the file or the
	//! field is missing): "environment", the profile's air preset.
	string ManifestField(string bundleDir, string field)
	{
		FileHandle f = FileIO.OpenFile(bundleDir + "/manifest.json", FileMode.READ);
		if (!f)
			return "";
		string all, line;
		while (f.ReadLine(line) >= 0)
			all += line + " ";
		f.Close();
		return StringField(all, field);
	}

	//------------------------------------------------------------------------
	//! Put the sun, moon and clock where the map really is: read "location"
	//! (lat, lon, utc_offset_h) from the bundle's manifest.json and set them on
	//! the time-and-weather manager. Without it the manager keeps its prefab's
	//! made-up place, so sunrise, sun angle and shadows are wrong for the map.
	void ApplyLocation(string bundleDir)
	{
		FileHandle f = FileIO.OpenFile(bundleDir + "/manifest.json", FileMode.READ);
		if (!f)
		{
			Note("location: no manifest.json in the bundle; sun and clock left as they are");
			return;
		}
		string all, line;
		while (f.ReadLine(line) >= 0)
			all += line + " ";
		f.Close();
		int at = all.IndexOf("\"location\"");
		if (at < 0 || all.IndexOfFrom(at, "\"lat\"") < 0)
		{
			Note("location: manifest.json has no location (re-export with a newer Biome Brain); sun and clock left as they are");
			return;
		}
		string body = all.Substring(at, all.Length() - at);
		float lat = NumberField(body, "lat");
		float lon = NumberField(body, "lon");
		float utc = NumberField(body, "utc_offset_h");

		IEntitySource tw;
		for (int i = 0; i < m_API.GetEditorEntityCount() && !tw; i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (src && src.GetClassName().Contains("TimeAndWeatherManager"))
				tw = src;
		}
		if (!tw)
		{
			Note("location: no time-and-weather manager in the world");
			return;
		}
		m_API.BeginEntityAction("Biome Brain location");
		SetAll(tw, {"Latitude=" + lat.ToString(), "Longitude=" + lon.ToString(), "UTC TimeZone=" + utc.ToString()});
		// the map's own weather, when its profile names one (output.weather): a
		// state machine config, in place of the stock one the manager came with
		string machine = StringField(all, "weather_machine");
		if (!machine.IsEmpty())
			SetAll(tw, {"WeatherStateMachine=" + machine});
		m_API.EndEntityAction("Biome Brain location");
		Note(string.Format("location: sun and clock set to lat %1, lon %2, UTC%3", lat, lon, utc));
		if (!machine.IsEmpty())
			Note("weather: state machine " + machine);
	}

	//------------------------------------------------------------------------
	//! The game's fences, walls, guard rails and tree stumps carry "placement
	//! slopelandcontact": the editor then sets their height and lean itself, over
	//! whatever is stored. The seating rule does that here, so it is turned off.
	protected bool FreePlacement(IEntitySource src)
	{
		int mode;
		if (!src.Get("placement", mode) || mode == 0)
			return false;
		return m_API.SetVariableValue(src, null, "placement", "none");
	}

	protected float GroundY(float x, float z)
	{
		float y;
		if (m_API.TryGetTerrainSurfaceY(x, z, y))
			return y;
		return 0;
	}

	//------------------------------------------------------------------------
	//! Parse a list of numbers from a line (space separated).
	protected void Numbers(string line, notnull array<float> vals)
	{
		vals.Clear();
		array<string> tok = {};
		line.Split(" ", tok, true);
		foreach (string t : tok)
		{
			int parsed;
			float v = t.ToFloat(0, 0, parsed);
			if (parsed > 0)
				vals.Insert(v);
		}
	}

	//------------------------------------------------------------------------
	bool ImportRoads(string layerPath, int layerId)
	{
		FileHandle f = FileIO.OpenFile(layerPath, FileMode.READ);
		if (!f)
		{
			Note("roads: no " + layerPath + " (skipped)");
			return true;
		}

		// the painted lines (road_markings.layer) are named BB_Road_<n>_<kind>: they go too
		int removed = DeleteByPrefix("BB_Road_");
		if (removed > 0)
			Note(string.Format("roads: removed %1 roads and road lines from a previous import", removed));
		m_iElsewhere = 0;

		if (!m_API.AreGeneratorEventsEnabled())
			m_API.ToggleGeneratorEvents(true);

		int roads = 0, generators = 0, failed = 0, decks = 0;
		m_API.BeginEntityAction("Biome Brain roads");
		ReadRoadSplines(f, layerId, roads, generators, failed, decks);
		m_API.EndEntityAction("Biome Brain roads");
		f.Close();

		Note(string.Format("roads: %1 splines created, %2 road generators attached, %3 failed", roads - m_iElsewhere, generators, failed) + Elsewhere());
		if (decks > 0)
			Note(string.Format("roads: %1 bridge spans left to their decks (objects/bridges.csv)", decks));
		return failed == 0;
	}

	//------------------------------------------------------------------------
	//! Painted lines: road_markings.layer beside roads.layer, in its format.
	//! Each spline gets the stock line generator its "fq:" names (a runway
	//! line, RoadGeneratorEntity "Not-a-road") with RoadWidth = its "width:".
	//! Run after ImportRoads, which deletes the lines of an earlier import.
	bool ImportRoadMarkings(string layerPath, int layerId)
	{
		FileHandle f = FileIO.OpenFile(layerPath, FileMode.READ);
		if (!f)
		{
			Note("road lines: no " + layerPath + " (skipped)");
			return true;
		}
		m_iElsewhere = 0;
		if (!m_API.AreGeneratorEventsEnabled())
			m_API.ToggleGeneratorEvents(true);

		int lines = 0, generators = 0, failed = 0, decks = 0;
		m_API.BeginEntityAction("Biome Brain road lines");
		ReadRoadSplines(f, layerId, lines, generators, failed, decks);
		m_API.EndEntityAction("Biome Brain road lines");
		f.Close();

		if (lines > 0 || failed > 0)
			Note(string.Format("road lines: %1 lines created, %2 line generators attached, %3 failed", lines - m_iElsewhere, generators, failed) + Elsewhere());
		return failed == 0;
	}

	//------------------------------------------------------------------------
	//! The SplineShapeEntity blocks of a roads.layer-format file: the name, the
	//! generator prefab ("fq:", to the line's end), its RoadWidth ("width:",
	//! before "fq:"; none = the prefab's own) and the points.
	protected void ReadRoadSplines(FileHandle f, int layerId, inout int splines, inout int generators, inout int failed, inout int decks)
	{
		string line, name, prefab;
		float width;
		vector origin;
		bool inEntity, deck;
		string flush = ""; // "start", "end", "start+end": the ends that meet a bridge deck
		ref array<vector> pts = {};
		array<float> nums = {};
		while (f.ReadLine(line) >= 0)
		{
			string t = line.Trim();
			if (t.StartsWith("SplineShapeEntity "))
			{
				// a bridge deck (bridges.py): no spline and no road generator, so
				// nothing reshapes the canyon; ImportBridges lays the deck itself
				if (inEntity && deck)
					decks++;
				else if (inEntity && CreateRoad(name, prefab, width, origin, pts, layerId, generators, flush))
					splines++;
				else if (inEntity)
					failed++;
				inEntity = true;
				deck = t.Contains("| bridge: deck");
				flush = "";
				int fl = t.IndexOf("| flush: ");
				if (fl >= 0)
				{
					flush = t.Substring(fl + 9, t.Length() - fl - 9);
					int bar = flush.IndexOf("|");
					if (bar >= 0)
						flush = flush.Substring(0, bar);
				}
				pts.Clear();
				origin = vector.Zero;
				array<string> tok = {};
				t.Split(" ", tok, true);
				name = "BB_" + tok[1];
				prefab = "";
				int fq = t.IndexOf("fq: ");
				if (fq >= 0)
					prefab = t.Substring(fq + 4, t.Length() - fq - 4).Trim();
				width = 0;
				int wi = t.IndexOf("width: ");
				if (wi >= 0 && (fq < 0 || wi < fq))
				{
					string rest = t.Substring(wi + 7, t.Length() - wi - 7);
					array<string> wtok = {};
					rest.Split(" ", wtok, true);
					if (wtok.Count() > 0)
						width = wtok[0].ToFloat();
				}
			}
			else if (inEntity && t.StartsWith("coords "))
			{
				Numbers(t.Substring(7, t.Length() - 7), nums);
				if (nums.Count() >= 3)
					origin = Vector(nums[0], nums[1], nums[2]);
			}
			else if (inEntity && t.StartsWith("Position "))
			{
				Numbers(t.Substring(9, t.Length() - 9), nums);
				if (nums.Count() >= 3)
					pts.Insert(Vector(nums[0], nums[1], nums[2]));
			}
		}
		if (inEntity && deck)
			decks++;
		else if (inEntity && CreateRoad(name, prefab, width, origin, pts, layerId, generators, flush))
			splines++;
		else if (inEntity)
			failed++;
	}

	//------------------------------------------------------------------------
	//! Bridge decks and piers: objects/bridges.csv (bridges.py), rows
	//! "prefab" X Y Z Yaw Pitch Roll Scale with Y the pivot's ABSOLUTE height
	//! (never snapped to the ground: a deck hangs over a canyon) and Roll the
	//! deck's rise along its +X. Named BB_Road_Bridge_*, so a road re-import
	//! and Remove-BiomeBrainImport.ps1 take them out with the roads.
	int ImportBridges(string path, int layerId)
	{
		FileHandle f = FileIO.OpenFile(path, FileMode.READ);
		if (!f)
			return 0;
		string line;
		array<float> nums = {};
		int made = 0, failed = 0, flipped = 0, lifted = 0, elsewhere = 0, serial = 0;
		m_API.BeginEntityAction("Biome Brain bridges");
		while (f.ReadLine(line) >= 0)
		{
			string t = line.Trim();
			if (t.IsEmpty() || !t.StartsWith("\""))
				continue;
			int q = t.IndexOfFrom(1, "\"");
			string prefab = t.Substring(1, q - 1);
			Numbers(t.Substring(q + 1, t.Length() - q - 1), nums);
			if (nums.Count() < 6)
				continue;
			float x = nums[0];
			float y = nums[1];
			float z = nums[2];
			float yaw = nums[3];
			float roll = nums[5];
			serial++;
			if (!InTile(x, z))
			{
				elsewhere++;
				continue;
			}
			IEntitySource e = m_API.CreateEntity(prefab, Tagged(BridgeName(serial, y)), layerId, null, Vector(x, y, z), Vector(0, yaw, roll));
			if (!e)
			{
				failed++;
				continue;
			}
			made++;
			IEntity ent = m_API.SourceToEntity(e);
			if (!ent)
				continue;
			// the tilt: the piece's +X must rise when roll > 0. Which way the
			// engine turns a positive roll is read back here, not assumed.
			if (Math.AbsFloat(roll) > 0.01)
			{
				vector m[4];
				ent.GetTransform(m);
				if ((m[0][1] > 0) != (roll > 0))
				{
					m_API.SetVariableValue(e, null, "angles", string.Format("0 %1 %2", yaw, -roll));
					flipped++;
					ent = m_API.SourceToEntity(e);
				}
			}
			// a prefab may keep coords Y relative to the terrain: measure where
			// the origin really is and store what puts it at y
			if (ent)
			{
				vector pos;
				e.Get("coords", pos);
				float d = ent.GetOrigin()[1] - y;
				if (Math.AbsFloat(d) > 0.01)
				{
					m_API.SetVariableValue(e, null, "coords", string.Format("%1 %2 %3", x, pos[1] - d, z));
					lifted++;
				}
			}
		}
		m_API.EndEntityAction("Biome Brain bridges");
		f.Close();
		if (made + failed + elsewhere == 0)
			return 0;
		// "-> N placed": Build-EnfusionMap.ps1 counts it, or a tile that holds only
		// a piece of bridge would pass for empty and not be saved
		string msg = string.Format("objects: bridges.csv -> %1 placed", made);
		if (failed > 0)
			msg += string.Format(", %1 failed to create", failed);
		if (flipped > 0)
			msg += string.Format(", %1 tilts turned the other way (engine roll sign)", flipped);
		if (lifted > 0)
			msg += string.Format(", %1 heights corrected (terrain-relative prefab)", lifted);
		if (IsTiled() && elsewhere > 0)
			msg += string.Format(", %1 in other tiles", elsewhere);
		Note(msg);
		return made;
	}

	//------------------------------------------------------------------------
	//! Rivers: reads the bundle's rivers.layer (one SplineShapeEntity per
	//! waterway, points in flow direction, Y = channel bed that never rises
	//! downstream) and creates each spline with a river generator as its direct
	//! child. Unlike roads, Y comes from the file: snapping it to the ground
	//! would undo the downhill-only profile at bridges and culverts.
	bool ImportRivers(string layerPath, int layerId)
	{
		FileHandle f = FileIO.OpenFile(layerPath, FileMode.READ);
		if (!f)
		{
			Note("rivers: no " + layerPath + " (skipped)");
			return true;
		}

		int removed = DeleteByPrefix("BB_River_");
		if (removed > 0)
			Note(string.Format("rivers: removed %1 rivers from a previous import", removed));
		m_iElsewhere = 0;

		if (!m_API.AreGeneratorEventsEnabled())
			m_API.ToggleGeneratorEvents(true);

		string line, name, prefab;
		float width;
		vector origin;
		bool inEntity;
		ref array<vector> pts = {};
		array<float> nums = {};
		int rivers = 0, generators = 0;

		m_API.BeginEntityAction("Biome Brain rivers");
		while (f.ReadLine(line) >= 0)
		{
			string t = line.Trim();
			if (t.StartsWith("SplineShapeEntity "))
			{
				if (inEntity && CreateRiver(name, prefab, width, origin, pts, layerId, generators))
					rivers++;
				inEntity = true;
				pts.Clear();
				origin = vector.Zero;
				array<string> tok = {};
				t.Split(" ", tok, true);
				name = "BB_" + tok[1];
				prefab = DefaultRiverPrefab();
				int fq = t.IndexOf("fq: ");
				if (fq >= 0)
					prefab = t.Substring(fq + 4, t.Length() - fq - 4).Trim();
				width = 3;
				int wi = t.IndexOf("width: ");
				if (wi >= 0)
				{
					string rest = t.Substring(wi + 7, t.Length() - wi - 7);
					array<string> wtok = {};
					rest.Split(" ", wtok, true);
					if (wtok.Count() > 0)
						width = wtok[0].ToFloat();
				}
				// A creek reach holds water only when it carries `water: <m>`, the
				// water width (every creek by default); unmarked reaches stay dry.
				if (t.Contains("// stream"))
				{
					int wa = t.IndexOf("water: ");
					if (wa < 0)
						prefab = "";
					else
					{
						string wrest = t.Substring(wa + 7, t.Length() - wa - 7);
						array<string> watok = {};
						wrest.Split(" ", watok, true);
						if (watok.Count() > 0)
							width = watok[0].ToFloat();
					}
				}
			}
			else if (inEntity && t.StartsWith("coords "))
			{
				Numbers(t.Substring(7, t.Length() - 7), nums);
				if (nums.Count() >= 3)
					origin = Vector(nums[0], nums[1], nums[2]);
			}
			else if (inEntity && t.StartsWith("Position "))
			{
				Numbers(t.Substring(9, t.Length() - 9), nums);
				if (nums.Count() >= 3)
					pts.Insert(Vector(nums[0], nums[1], nums[2]));
			}
		}
		if (inEntity && CreateRiver(name, prefab, width, origin, pts, layerId, generators))
			rivers++;
		m_API.EndEntityAction("Biome Brain rivers");
		f.Close();

		Note(string.Format("rivers: %1 splines created, %2 river generators attached", rivers - m_iElsewhere, generators) + Elsewhere());
		return true;
	}

	//------------------------------------------------------------------------
	//! Arma Reforger's river generator (Prefabs/WEGenerators/Water).
	protected string DefaultRiverPrefab()
	{
		return "{B7B923DFE6B4F9B9}Prefabs/WEGenerators/Water/River/R_RiverMedium_01.et";
	}

	//------------------------------------------------------------------------
	//! Clear river water: RiverSurface_01 with WaterVisibility 14 (was 1),
	//! a faint warm Color and caustics on the bed.
	protected string RiverWater()
	{
		return "{7E0BBA364EEF8B03}Terrains/BiomeBrain/BB_RiverClear_01.emat";
	}

	//------------------------------------------------------------------------
	protected bool CreateRiver(string name, string prefab, float width, vector origin, array<vector> pts, int layerId, inout int generators)
	{
		if (pts.Count() < 2)
			return false;
		if (!InTile(origin[0] + pts[0][0], origin[2] + pts[0][2]))
		{
			m_iElsewhere++;
			return true;
		}
		name = Tagged(name);
		// the exporter clips to the map; keep a hair inside the edge
		array<vector> world = {};
		foreach (vector lp : pts)
		{
			vector w = origin + lp;
			w[0] = Math.Clamp(w[0], 0.1, m_fMapSize - 0.1);
			w[2] = Math.Clamp(w[2], 0.1, m_fMapSize - 0.1);
			world.Insert(w);
		}
		vector anchor = world[0];
		IEntitySource spline = m_API.CreateEntity("SplineShapeEntity", name, layerId, null, anchor, vector.Zero);
		if (!spline)
		{
			Note("rivers: could not create " + name);
			return false;
		}
		for (int i = 0; i < world.Count(); i++)
		{
			vector local = world[i] - anchor;
			m_API.CreateObjectArrayVariableMember(spline, null, "Points", "ShapePoint", i);
			array<ref ContainerIdPathEntry> path = {new ContainerIdPathEntry("Points", i)};
			m_API.SetVariableValue(spline, path, "Position", string.Format("%1 %2 %3", local[0], local[1], local[2]));
		}
		if (prefab.IsEmpty())
			return true;   // a spline only (a dry creek)
		IEntitySource gen = m_API.CreateEntity(prefab, "", layerId, spline, vector.Zero, vector.Zero);
		if (!gen)
		{
			Note("rivers: could not create generator " + prefab + " under " + name);
			return true;
		}
		generators++;
		// RiverEntity's water width (R_RiverMedium_01 ships at 3 m)
		if (!m_API.SetVariableValue(gen, null, "Width", width.ToString()))
			Note("rivers: could not set the width of " + name);
		// dark, wet ground along the water's edge
		if (!m_API.SetVariableValue(gen, null, "ShoreWetness", "1"))
			Note("rivers: could not set wet banks on " + name);
		// clear water over the gravel bed (RiverSurface_01 turns
		// opaque olive 1 m down); Biome Brain's copy ships in enfusion/addon
		string water = RiverWater();
		Resource res = Resource.Load(water);
		if (res && res.IsValid())
			m_API.SetVariableValue(gen, null, "Material", water);
		else if (!m_bWaterWarned)
		{
			m_bWaterWarned = true;
			Note("rivers: " + water + " is not in the addon; rivers keep Reforger's water");
		}
		return true;
	}

	//------------------------------------------------------------------------
	//! Clip a polyline (world XZ) to [lo,hi]x[lo,hi]; returns the inside runs.
	//! Segments crossing the edge are cut exactly at it (Liang-Barsky).
	protected void ClipToMap(array<vector> world, float lo, float hi, notnull array<ref array<vector>> runs)
	{
		runs.Clear();
		ref array<vector> run;
		for (int i = 0; i + 1 < world.Count(); i++)
		{
			vector a = world[i];
			vector b = world[i + 1];
			float dx = b[0] - a[0];
			float dz = b[2] - a[2];
			float t0 = 0;
			float t1 = 1;
			array<float> p = {-dx, dx, -dz, dz};
			array<float> q = {a[0] - lo, hi - a[0], a[2] - lo, hi - a[2]};
			bool outside = false;
			for (int k = 0; k < 4; k++)
			{
				if (p[k] == 0)
				{
					if (q[k] < 0)
						outside = true;
					continue;
				}
				float r = q[k] / p[k];
				if (p[k] < 0)
				{
					if (r > t0) t0 = r;
				}
				else if (r < t1)
					t1 = r;
			}
			if (outside || t0 > t1)
			{
				run = null; // segment fully outside: end the current run
				continue;
			}
			vector ca = Vector(a[0] + t0 * dx, 0, a[2] + t0 * dz);
			vector cb = Vector(a[0] + t1 * dx, 0, a[2] + t1 * dz);
			if (!run || t0 > 0)
			{
				run = {ca};
				runs.Insert(run);
			}
			run.Insert(cb);
			if (t1 < 1)
				run = null; // left the map: next inside segment starts a new run
		}
	}

	//------------------------------------------------------------------------
	protected bool CreateRoad(string name, string prefab, float width, vector origin, array<vector> pts, int layerId, inout int generators, string flush = "")
	{
		if (pts.Count() < 2)
			return false;
		if (!InTile(origin[0] + pts[0][0], origin[2] + pts[0][2]))
		{
			m_iElsewhere++;
			return true;
		}

		array<vector> world = {};
		foreach (vector lp : pts)
			world.Insert(origin + lp);
		array<ref array<vector>> runs = {};
		// 0.1 m inside: terrain height lookups fail exactly on the edge
		ClipToMap(world, 0.1, m_fMapSize - 0.1, runs);
		if (runs.Count() == 0)
		{
			Note("roads: " + name + " lies entirely outside the map (skipped)");
			return true;
		}
		bool clipped = runs.Count() > 1 || runs[0].Count() != world.Count();
		if (clipped)
			Note(string.Format("roads: %1 clipped to the map edge (%2 piece(s))", name, runs.Count()));

		for (int r = 0; r < runs.Count(); r++)
		{
			string piece = name;
			if (r > 0)
				piece = name + "_" + (r + 1).ToString();
			if (runs[r].Count() >= 2)
			{
				// flush: the road's own first/last point only, not a cut at the map edge
				bool first = flush.Contains("start") && vector.DistanceXZ(runs[r][0], world[0]) < 0.2;
				bool last = flush.Contains("end") && vector.DistanceXZ(runs[r][runs[r].Count() - 1], world[world.Count() - 1]) < 0.2;
				CreateRoadPiece(Tagged(piece), prefab, width, runs[r], layerId, generators, first, last);
			}
		}
		return true;
	}

	//------------------------------------------------------------------------
	protected bool CreateRoadPiece(string name, string prefab, float width, array<vector> world, int layerId, inout int generators, bool flushStart = false, bool flushEnd = false)
	{
		// anchor at the first point, on the ground
		vector p0 = world[0];
		vector anchor = Vector(p0[0], GroundY(p0[0], p0[2]), p0[2]);
		IEntitySource spline = m_API.CreateEntity("SplineShapeEntity", name, layerId, null, anchor, vector.Zero);
		if (!spline)
		{
			Note("roads: could not create " + name);
			return false;
		}

		for (int i = 0; i < world.Count(); i++)
		{
			vector w = world[i];
			vector local = Vector(w[0] - anchor[0], GroundY(w[0], w[2]) - anchor[1], w[2] - anchor[2]);
			m_API.CreateObjectArrayVariableMember(spline, null, "Points", "ShapePoint", i);
			array<ref ContainerIdPathEntry> path = {new ContainerIdPathEntry("Points", i)};
			m_API.SetVariableValue(spline, path, "Position", string.Format("%1 %2 %3", local[0], local[1], local[2]));
		}

		if (prefab.IsEmpty())
		{
			Note("roads: " + name + " names no generator prefab; spline only");
			return true;
		}
		IEntitySource gen = m_API.CreateEntity(prefab, "", layerId, spline, vector.Zero, vector.Zero);
		if (!gen)
		{
			Note("roads: could not create generator " + prefab + " under " + name);
			return true;
		}
		generators++;
		if (width > 0)
			SetRoadWidth(gen, width, name);
		if (flushStart)
			NoEndPiece(gen, "BeginningPiece", name);
		if (flushEnd)
			NoEndPiece(gen, "EndPiece", name);
		return true;
	}

	//------------------------------------------------------------------------
	//! No fade-out segment at a road's end that meets a bridge deck or another road
	//! ("flush:" in roads.layer): the stock asphalt thins out over its last 4 m,
	//! which left a strip of dirt across the road.
	protected void NoEndPiece(IEntitySource gen, string key, string name)
	{
		bool done = false;
		for (int c = 0; c < gen.GetNumChildren(); c++)
		{
			IEntitySource ch = gen.GetChild(c);
			if (ch && ch.GetClassName() == "RoadEntity" && m_API.SetVariableValue(ch, null, key, "none"))
				done = true;
		}
		if (done)
			Print("roads: " + name + " goes on, no fade at its " + key);
		else
			Note("roads: could not set the " + key + " of " + name);
	}

	//------------------------------------------------------------------------
	//! A road or line generator's width: its RoadWidth (what the stock
	//! RG_Road_Asphalt_E_01_Narrow changes against E_01), and the Width of the
	//! RoadEntity the prefab carries under it, when the editor shows one.
	protected void SetRoadWidth(IEntitySource gen, float width, string name)
	{
		string w = width.ToString();
		if (!m_API.SetVariableValue(gen, null, "RoadWidth", w))
			Note("roads: could not set the RoadWidth of " + name);
		for (int c = 0; c < gen.GetNumChildren(); c++)
		{
			IEntitySource ch = gen.GetChild(c);
			if (ch && ch.GetClassName() == "RoadEntity")
				m_API.SetVariableValue(ch, null, "Width", w);
		}
	}

	//------------------------------------------------------------------------
	//! Arma Reforger prefab for a prefab_mapping.json key the user left as a
	//! PLACEHOLDER, so a fresh export still builds a complete map. Each was placed
	//! and checked on Point Sur. yawOffset turns the model to the exporter's
	//! bearing convention (the pole fence's long side is its local X axis).
	//! "" = no tested default (walls, power lines): those rows stay skipped.
	protected string DefaultObjectPrefab(string key, out float yawOffset)
	{
		yawOffset = 0;
		if (key == "shed")
			return "{F08D8E78433D713A}Prefabs/Structures/Houses/Shed/Shed_01/Shed_01.et";
		if (key == "small")
			return "{C212C8AC6001F002}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01.et";
		if (key == "medium")
			return "{CD370ECB385DE67A}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01.et";
		if (key == "large")
			return "{99F6E8E52B71B137}Prefabs/Structures/Agriculture/Barn/Barn_E_01/Barn_E_01.et";
		if (key == "fence")
		{
			yawOffset = 270;
			return "{46C94CC89A608559}Prefabs/Structures/Walls/Pole/PoleFence_01/PoleFence_01_3m.et";
		}
		if (key == "tree")
			return "{C1F4CA4F9D788CE5}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_pinus_sylvestris_3s.et";
		// scrub.csv bushes. Coastal sage scrub is knee to waist high, dark
		// grey-green and close to continuous, so these are Reforger's smallest
		// mounded shrubs: grey willow, dog rose and raspberry
		if (key == "bush_a")
			return "{124518D13290A687}Prefabs/Vegetation/Bush/b_salix_cinerea_0.et";
		if (key == "bush_b")
			return "{1F1980176A5052DC}PrefabLibrary/DefaultLibrary/Vegetation/Bushes/b_rosa_canina_0s.et";
		if (key == "bush_c")
			return "{5D1A7A4A41161E8A}PrefabLibrary/DefaultLibrary/Vegetation/Bushes/b_rubus_idaeus_0s.et";
		// scrub.csv chaparral and coastal sage scrub: Reforger's widest mounded
		// shrubs (the exporter scales them down for sage scrub), so a bounded bush
		// count still closes into a thicket: wide grey willow, spreading juniper, hazel
		if (key == "chaparral_a")
			return "{23C0BE9D80929DBD}Prefabs/Vegetation/Bush/b_salix_cinerea_1w.et";
		if (key == "chaparral_b")
			return "{A43BE7E364B5CD67}Prefabs/Vegetation/Bush/b_juniperus_communis_2w.et";
		if (key == "chaparral_c")
			return "{C98A6C1C2372354E}Prefabs/Vegetation/Bush/b_corylus_avellana_1.et";
		// scrub.csv closed scrub on a lidar canopy (brush.py MODELS)
		if (key == "brush_mat")
			return "{A43BE7E364B5CD67}Prefabs/Vegetation/Bush/b_juniperus_communis_2w.et";
		if (key == "brush_low")
			return "{B9D966CCC7F6DF22}Prefabs/Vegetation/Bush/Betula_Nana/b_betula_nana_1d.et";
		if (key == "brush_mound")
			return "{23C0BE9D80929DBD}Prefabs/Vegetation/Bush/b_salix_cinerea_1w.et";
		if (key == "brush_tall")
			return "{BA785041AC632123}Prefabs/Vegetation/Bush/b_salix_cinerea_1.et";
		// rocks.csv river boulders: rounded, water-worn granite stones and a
		// big boulder now and then
		if (key == "rock_a")
			return "{07FBB9A2F51332E4}Prefabs/Rocks/Granite/Granite_BeachStone_01.et";
		if (key == "rock_b")
			return "{6BAF8D4249D7BDCA}Prefabs/Rocks/Granite/Granite_BeachStone_02.et";
		if (key == "rock_c")
			return "{735E970ACBB1B473}Prefabs/Rocks/Granite/Granite_Boulder_01.et";
		return "";
	}

	//------------------------------------------------------------------------
	//! Reforger forest generator for a Biome Brain forest type and density class
	//! (1 sparse .. 3 dense). All ship with Arma Reforger (Prefabs/WEGenerators).
	protected string DefaultForestPrefab(string forestType, int density)
	{
		if (forestType == "scrub")
		{
			if (density <= 1)
				return "{EBD3B60C5329E2BF}Prefabs/WEGenerators/Brushland/FG_Brushland_Sparse.et";
			return "{16355DFD11BB9AB5}Prefabs/WEGenerators/Brushland/FG_Brushland_Dense.et";
		}
		if (forestType == "coniferous")
			return "{C2879E679F39F08B}Prefabs/WEGenerators/Forest/FG_Forest_PinusWeathered_1.et";
		if (forestType == "deciduous")
			return "{1209A690258A7A18}Prefabs/WEGenerators/Forest/FG_Forest_Hornbeam.et";
		// Montane hardwood-conifer is conifer-led (Douglas-fir down the slopes,
		// pines on the ridges, tanoak and madrone between): the spruce-pine
		// stand, its birch swapped for broadleaf after (SwapForType). Riparian
		// starts from hornbeam. Redwood: the tall spruce stand.
		if (forestType == "mixed")
			return "{5A5A06188A91D905}Prefabs/WEGenerators/Forest/FG_Forest_Spruce_1/FG_Forest_Spruce_Pine_Mix_50.et";
		if (forestType == "riparian" || forestType == "riparian_own" || forestType == "low_oak")
			return "{1209A690258A7A18}Prefabs/WEGenerators/Forest/FG_Forest_Hornbeam.et";
		if (forestType == "redwood" || forestType == "redwood_own")
			return "{D7B139B90DE43563}Prefabs/WEGenerators/Forest/FG_Forest_Spruce_1/FG_Forest_Spruce_Tall_Cluster_1.et";
		return "";
	}

	//------------------------------------------------------------------------
	//! Every Reforger forest generator mixes in silver birch, whose white trunks
	//! California has none of. In a default generator (not one the user chose)
	//! each birch becomes a tree of the forest's own kind at the same size:
	//! hornbeam in oak woodland, pine among pines, hornbeam (tanoak, bay) under the redwoods,
	//! hornbeam (tanoak, madrone) in montane hardwood-conifer, whose autumn
	//! larch becomes pine. Riparian forest turns hornbeam into
	//! alder and birch into crack willow. Tree counts stay as they are.
	//! Returns the number of trees swapped.
	//! Hornbeam at every size: Reforger's darkest broadleaf, the stand-in for
	//! tanoak, madrone and bay.
	protected array<string> Hornbeams()
	{
		array<string> trees = {
			"{79BC4FC331405E37}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_0.et",
			"{5D51E831072581F3}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_0s.et",
			"{99D77B10B980D106}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_1f.et",
			"{B3453920EE605F13}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_2s.et",
			"{77C3AA0150C50FE6}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_3f.et",
			"{C44F51A81AC2B063}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_3s.et"};
		return trees;
	}

	protected int SwapForType(IEntitySource gen, string forestType)
	{
		if (forestType == "deciduous")
			return SwapSpecies(gen, "betula_pendula", SpeciesIn(gen, "carpinus_betulus"));
		if (forestType == "coniferous")
			return SwapSpecies(gen, "betula_pendula", SpeciesIn(gen, "pinus_sylvestris"));
		// Redwood forest has a broadleaf understory (tanoak, bay laurel): the
		// stand's birch becomes hornbeam, which also softens its edge where it
		// meets the alders along the river.
		if (forestType == "redwood")
			return SwapSpecies(gen, "betula_pendula", Hornbeams());
		// redwood_own, riparian_own (assets/plants/own_trees.py): the same stands
		// with Biome Brain's own coast redwoods and alders
		if (forestType == "redwood_own")
		{
			array<string> tall = {
				"{B1B5B7A1C0DE066A}Prefabs/Vegetation/BiomeBrain/BB_Redwood_34m_01.et",
				"{B1B5B7A1C0DE0661}Prefabs/Vegetation/BiomeBrain/BB_Redwood_40m_01.et",
				"{B1B5B7A1C0DE066A}Prefabs/Vegetation/BiomeBrain/BB_Redwood_34m_01.et"};
			array<string> young = {"{B1B5B7A1C0DE0660}Prefabs/Vegetation/BiomeBrain/BB_Redwood_15m_01.et"};
			return SwapSpecies(gen, "betula_pendula", Hornbeams())
				+ SwapOwn(gen, "picea_abies", tall, 2, 9, 0.75, 1.1)
				+ SwapOwn(gen, "picea_abies", young, 1, 1, 0.6, 1.1);
		}
		if (forestType == "riparian_own")
		{
			array<string> own = {
				"{B1B5B7A1C0DE0663}Prefabs/Vegetation/BiomeBrain/BB_Alder_01_A.et",
				"{B1B5B7A1C0DE0665}Prefabs/Vegetation/BiomeBrain/BB_Alder_01_C.et",
				"{B1B5B7A1C0DE0666}Prefabs/Vegetation/BiomeBrain/BB_Alder_01_D.et"};
			array<string> sallows = {
				"{5D765B912A33A615}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_salix_fragilis_2s.et",
				"{2A7C3319DE914965}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_salix_fragilis_3s.et"};
			return SwapOwn(gen, "carpinus_betulus", own, 1, 9, 0.75, 1.1) + SwapSpecies(gen, "betula_pendula", sallows);
		}
		if (forestType == "mixed")
			return SwapSpecies(gen, "betula_pendula", Hornbeams()) + SwapSpecies(gen, "larix_decidua", SpeciesIn(gen, "pinus_sylvestris"));
		// Conifer forest on the map where the lidar sees no tall crown: low live
		// oak. The broad hornbeams (20 and 28 m) scaled to 6-12 m: dark, round
		// and without fruit (rowans stood here, with red berries no Californian
		// tree has). The waist-high hornbeams stay.
		if (forestType == "low_oak")
		{
			array<string> low = {
				"{B3453920EE605F13}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_2s.et",
				"{C44F51A81AC2B063}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_carpinus_betulus_3s.et"};
			array<float> lowest = {0.32, 0.27};
			array<float> highest = {0.58, 0.42};
			return SwapSpecies(gen, "carpinus_betulus", low, 1, lowest, highest)
				+ SwapSpecies(gen, "betula_pendula", low, 1, lowest, highest);
		}
		if (forestType == "riparian")
		{
			array<string> alders = {
				"{D255E35F1D5D8DB4}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_alnus_glutinosa_2f.et",
				"{61D918F6575A3231}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_alnus_glutinosa_2s.et",
				"{16D3707EA3F8DD41}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_alnus_glutinosa_3s.et"};
			array<string> willows = {
				"{5D765B912A33A615}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_salix_fragilis_2s.et",
				"{2A7C3319DE914965}PrefabLibrary/DefaultLibrary/Vegetation/Trees/t_salix_fragilis_3s.et"};
			return SwapSpecies(gen, "carpinus_betulus", alders) + SwapSpecies(gen, "betula_pendula", willows);
		}
		return 0;
	}

	//! Standing trees of species `fromToken` and of size class minSize to maxSize
	//! become our own models, which carry no size token, taken in turn. Fallen
	//! trunks and stumps stay.
	protected int SwapOwn(IEntitySource gen, string fromToken, array<string> targets, int minSize, int maxSize, float lowest, float highest)
	{
		array<BaseContainer> trees = {};
		array<ref array<ref ContainerIdPathEntry>> paths = {};
		GeneratorTrees(gen, trees, paths);
		array<int> idx = {};
		for (int n = 0; n < trees.Count(); n++)
		{
			string prefab, shape;
			if (!trees[n] || !trees[n].Get("m_Prefab", prefab))
				continue;
			string low = prefab;
			low.ToLower();
			if (low.IndexOf(fromToken) < 0 || low.IndexOf("fallen") >= 0 || low.IndexOf("stump") >= 0)
				continue;
			int size = TreeSize(prefab, shape);
			if (size >= minSize && size <= maxSize)
				idx.Insert(n);
		}
		for (int m = 0; m < idx.Count(); m++)
		{
			m_API.SetVariableValue(gen, paths[idx[m]], "m_Prefab", targets[m % targets.Count()]);
			m_API.SetVariableValue(gen, paths[idx[m]], "m_fMinScale", lowest.ToString());
			m_API.SetVariableValue(gen, paths[idx[m]], "m_fMaxScale", highest.ToString());
		}
		return idx.Count();
	}

	//! Size class of a vegetation prefab, from its size token: "t_betula_pendula_2sw"
	//! -> 2 (shape "sw"), "T_Pinus_sylvestris_02_1f" -> 1 ("02" is a model variant);
	//! -1 for stumps, branches and debris, which have none.
	protected int TreeSize(string prefab, out string shape)
	{
		shape = "";
		string low = prefab;
		low.ToLower();
		array<string> dirs = {};
		low.Split("/", dirs, true);
		if (dirs.IsEmpty())
			return -1;
		string file = dirs[dirs.Count() - 1];
		file.Replace(".et", "");
		array<string> parts = {};
		file.Split("_", parts, true);
		string digits = "0123456789";
		int size = -1;
		foreach (string part : parts)
		{
			if (part.Length() < 1 || part.Length() > 4)
				continue;
			if (digits.IndexOf(part.Get(0)) < 0)
				continue;
			if (part.Length() > 1 && digits.IndexOf(part.Get(1)) >= 0)
				continue;
			size = part.Get(0).ToInt();
			shape = part.Substring(1, part.Length() - 1);
		}
		return size;
	}

	//! The distinct sized prefabs of one species (a lower-case name token) in a generator.
	protected array<string> SpeciesIn(IEntitySource gen, string token)
	{
		array<string> found = {};
		array<BaseContainer> trees = {};
		GeneratorTrees(gen, trees, null);
		foreach (BaseContainer tree : trees)
		{
			string prefab, shape;
			if (!tree || !tree.Get("m_Prefab", prefab))
				continue;
			string low = prefab;
			low.ToLower();
			if (low.IndexOf(token) >= 0 && TreeSize(prefab, shape) >= 0 && found.Find(prefab) < 0)
				found.Insert(prefab);
		}
		return found;
	}

	//! Every tree and cluster object of a forest generator, with the container
	//! path to each (levels / tree groups / trees, and clusters / objects).
	protected void GeneratorTrees(IEntitySource gen, array<BaseContainer> trees, array<ref array<ref ContainerIdPathEntry>> paths)
	{
		BaseContainerList levels = gen.GetObjectArray("m_aLevels");
		for (int i = 0; levels && i < levels.Count(); i++)
		{
			BaseContainerList groups = levels.Get(i).GetObjectArray("m_aTreeGroups");
			for (int j = 0; groups && j < groups.Count(); j++)
			{
				BaseContainerList list = groups.Get(j).GetObjectArray("m_aTrees");
				for (int k = 0; list && k < list.Count(); k++)
				{
					trees.Insert(list.Get(k));
					if (paths)
					{
						array<ref ContainerIdPathEntry> lp = {new ContainerIdPathEntry("m_aLevels", i), new ContainerIdPathEntry("m_aTreeGroups", j), new ContainerIdPathEntry("m_aTrees", k)};
						paths.Insert(lp);
					}
				}
			}
		}
		BaseContainerList clusters = gen.GetObjectArray("m_aClusters");
		for (int c = 0; clusters && c < clusters.Count(); c++)
		{
			BaseContainerList objs = clusters.Get(c).GetObjectArray("m_aObjects");
			for (int o = 0; objs && o < objs.Count(); o++)
			{
				trees.Insert(objs.Get(o));
				if (paths)
				{
					array<ref ContainerIdPathEntry> cp = {new ContainerIdPathEntry("m_aClusters", c), new ContainerIdPathEntry("m_aObjects", o)};
					paths.Insert(cp);
				}
			}
		}
	}

	//! Each sized tree of species `fromToken` becomes the target of the nearest
	//! size (the same shape letter where one has it), the targets taken in turn.
	//! Trees under minSize stay as they are. `lowest` and `highest` are the
	//! scale range per target (left out: the generator's own range stays).
	protected int SwapSpecies(IEntitySource gen, string fromToken, array<string> targets, int minSize = 0, array<float> lowest = null, array<float> highest = null)
	{
		if (!targets || targets.IsEmpty())
			return 0;
		array<BaseContainer> trees = {};
		array<ref array<ref ContainerIdPathEntry>> paths = {};
		GeneratorTrees(gen, trees, paths);
		array<int> idx = {};
		array<string> to = {};
		int turn;
		for (int n = 0; n < trees.Count(); n++)
		{
			string prefab, shape;
			if (!trees[n] || !trees[n].Get("m_Prefab", prefab))
				continue;
			string low = prefab;
			low.ToLower();
			if (low.IndexOf(fromToken) < 0)
				continue;
			int size = TreeSize(prefab, shape);
			if (size < minSize)
				continue;
			int best = 99;
			foreach (string cand : targets)
			{
				string cs;
				int csize = TreeSize(cand, cs);
				if (csize >= 0 && Math.AbsInt(csize - size) < best)
					best = Math.AbsInt(csize - size);
			}
			array<string> near = {};
			array<string> same = {};
			foreach (string t : targets)
			{
				string ts;
				int tsize = TreeSize(t, ts);
				if (tsize < 0 || Math.AbsInt(tsize - size) != best)
					continue;
				near.Insert(t);
				if (!shape.IsEmpty() && !ts.IsEmpty() && ts.Get(0) == shape.Get(0))
					same.Insert(t);
			}
			if (!same.IsEmpty())
				near = same;
			if (near.IsEmpty())
				continue;
			idx.Insert(n);
			to.Insert(near[turn % near.Count()]);
			turn++;
		}
		for (int m = 0; m < idx.Count(); m++)
		{
			m_API.SetVariableValue(gen, paths[idx[m]], "m_Prefab", to[m]);
			int target = targets.Find(to[m]);
			if (!lowest || !highest || target < 0)
				continue;
			m_API.SetVariableValue(gen, paths[idx[m]], "m_fMinScale", lowest[target].ToString());
			m_API.SetVariableValue(gen, paths[idx[m]], "m_fMaxScale", highest[target].ToString());
		}
		return idx.Count();
	}

	//------------------------------------------------------------------------
	//! Vegetation: handoff/vegetation_outlines.txt (written by the exporter or
	//! `biome-brain enfusion <bundle> --write`). Each AREA becomes a closed
	//! PolylineShapeEntity with a forest generator prefab as its child, which
	//! fills the outline with trees or bushes.
	//! Remove the forest areas of a previous import (also when vegetation is off).
	int ClearVegetation()
	{
		int removed = DeleteByPrefix("BB_Veg_");
		if (removed > 0)
			Note(string.Format("vegetation: removed %1 areas from a previous import", removed));
		return removed;
	}

	//! True if a CSV has at least one object row (a quoted prefab).
	bool HasRows(string path)
	{
		FileHandle f = FileIO.OpenFile(path, FileMode.READ);
		if (!f)
			return false;
		string line;
		bool found;
		while (!found && f.ReadLine(line) >= 0)
			found = line.Trim().StartsWith("\"");
		f.Close();
		return found;
	}

	//! scrubAsBushes: objects/scrub.csv already fills the scrub areas with single
	//! bushes, so they get no forest generator. Reforger's brushland generators
	//! mix in pine and birch clumps, and real coastal scrub has no trees. An
	//! area with its own prefab in the outlines file still gets that prefab.
	bool ImportVegetation(string path, int layerId, bool scrubAsBushes = false)
	{
		ClearVegetation();
		FileHandle f = FileIO.OpenFile(path, FileMode.READ);
		if (!f)
		{
			Note("vegetation: no " + path + " (run `biome-brain enfusion <bundle> --write` to make it; skipped)");
			return true;
		}
		if (!m_API.AreGeneratorEventsEnabled())
			m_API.ToggleGeneratorEvents(true);

		string line, forestType, prefab;
		int density;
		float densityScale;
		bool inArea;
		ref array<vector> pts = {};
		array<float> nums = {};
		int areas = 0, failed = 0, bushOnly = 0;
		m_iElsewhere = 0;
		m_iSwapped = 0;
		bool ownPrefab;
		map<string, int> byType = new map<string, int>();

		m_API.BeginEntityAction("Biome Brain vegetation");
		while (f.ReadLine(line) >= 0)
		{
			string t = line.Trim();
			if (t.IsEmpty() || t.StartsWith("#"))
				continue;
			if (t.StartsWith("AREA "))
			{
				array<string> tok = {};
				t.Split(" ", tok, true);
				forestType = "";
				prefab = "";
				density = 2;
				if (tok.Count() > 1) forestType = tok[1];
				if (tok.Count() > 2) density = tok[2].ToInt();
				if (tok.Count() > 4 && tok[4] != "-") prefab = tok[4];
				densityScale = 1;
				if (tok.Count() > 5) densityScale = tok[5].ToFloat();
				ownPrefab = !prefab.IsEmpty();
				if (prefab.IsEmpty())
					prefab = DefaultForestPrefab(forestType, density);
				pts.Clear();
				inArea = true;
				continue;
			}
			if (t == "END")
			{
				if (inArea && scrubAsBushes && forestType == "scrub" && !ownPrefab)
				{
					bushOnly++;
					inArea = false;
					continue;
				}
				if (inArea && pts.Count() > 0 && !InTile(pts[0][0], pts[0][2]))
				{
					m_iElsewhere++;
					inArea = false;
					continue;
				}
				string swapType;
				if (!ownPrefab)
					swapType = forestType;     // a default generator: Californian species
				if (inArea && CreateVegetationArea(Tagged("BB_Veg_" + (areas + failed + m_iElsewhere + 1).ToString()), prefab, pts, layerId, densityScale, swapType))
				{
					areas++;
					byType.Set(forestType, byType.Get(forestType) + 1);
				}
				else if (inArea)
					failed++;
				inArea = false;
				continue;
			}
			if (inArea)
			{
				Numbers(t, nums);
				if (nums.Count() >= 2)
					pts.Insert(Vector(nums[0], 0, nums[1]));
			}
		}
		m_API.EndEntityAction("Biome Brain vegetation");
		f.Close();

		string kinds;
		for (int i = 0; i < byType.Count(); i++)
		{
			if (i > 0) kinds += ", ";
			kinds += string.Format("%1 %2", byType.GetElement(i), byType.GetKey(i));
		}
		string msg = string.Format("vegetation: %1 areas with forest generators (%2), %3 failed", areas, kinds, failed) + Elsewhere();
		if (bushOnly > 0)
			msg += string.Format("; %1 scrub areas left to scrub.csv bushes", bushOnly);
		if (m_iSwapped > 0)
			msg += string.Format("; %1 generator tree kinds swapped to Californian species", m_iSwapped);
		Note(msg);
		return failed == 0;
	}

	//------------------------------------------------------------------------
	protected bool CreateVegetationArea(string name, string prefab, array<vector> pts, int layerId, float densityScale = 1, string swapType = "")
	{
		if (pts.Count() < 3 || prefab.IsEmpty())
			return false;
		float lo = 0.1;
		float hi = m_fMapSize - 0.1;
		vector p0 = pts[0];
		float ax = Math.Clamp(p0[0], lo, hi);
		float az = Math.Clamp(p0[2], lo, hi);
		vector anchor = Vector(ax, GroundY(ax, az), az);
		IEntitySource outline = m_API.CreateEntity("PolylineShapeEntity", name, layerId, null, anchor, vector.Zero);
		if (!outline)
		{
			Note("vegetation: could not create " + name);
			return false;
		}
		m_API.SetVariableValue(outline, null, "IsClosed", "1");
		for (int i = 0; i < pts.Count(); i++)
		{
			vector w = pts[i];
			float x = Math.Clamp(w[0], lo, hi);
			float z = Math.Clamp(w[2], lo, hi);
			m_API.CreateObjectArrayVariableMember(outline, null, "Points", "ShapePoint", i);
			array<ref ContainerIdPathEntry> path = {new ContainerIdPathEntry("Points", i)};
			m_API.SetVariableValue(outline, path, "Position", string.Format("%1 %2 %3", x - anchor[0], GroundY(x, z) - anchor[1], z - anchor[2]));
		}
		// Thinned or re-speciesed forest: a generator fills its outline when it
		// is attached to it, with the densities and trees it has then; later
		// edits to it or the outline do not refill it from script. So it is
		// created with generator events off (attached, empty), its densities
		// lowered and species swapped, and then detached and attached again
		// with events on, which fills it once.
		bool thin = (densityScale > 0 && densityScale < 0.999) || !swapType.IsEmpty();
		if (thin)
			m_API.ToggleGeneratorEvents(false);
		IEntitySource gen = m_API.CreateEntity(prefab, "", layerId, outline, vector.Zero, vector.Zero);
		if (!gen)
		{
			if (thin)
				m_API.ToggleGeneratorEvents(true);
			Note("vegetation: could not create generator " + prefab + " under " + name);
			m_API.DeleteEntities({outline});     // no empty outline left behind
			return false;
		}
		if (thin)
		{
			if (densityScale > 0 && densityScale < 0.999)
				ScaleForestDensity(gen, densityScale);
			if (!swapType.IsEmpty())
				m_iSwapped += SwapForType(gen, swapType);
			m_API.RemoveEntityFromParent(gen);
			// Detached, it keeps the outline's world position as its own
			// coords, and re-attaching keeps those as an offset from the
			// outline: the forest would grow at twice the height. Put it back
			// on the outline's origin first.
			m_API.SetVariableValue(gen, null, "coords", "0 0 0");
			m_API.ToggleGeneratorEvents(true);
			m_API.ParentEntity(outline, gen, false);
		}
		return true;
	}

	//------------------------------------------------------------------------
	//! Multiply a forest generator's tree densities (each level's m_fDensity,
	//! trees per hectare, and each cluster's m_fMin/MaxCDENSHA, clusters per
	//! hectare) by scale, with generator events off.
	protected void ScaleForestDensity(IEntitySource gen, float scale)
	{
		// (list, index, variable, new value) of every change, applied in order
		array<string> lists = {};
		array<int> idx = {};
		array<string> vars = {};
		array<float> vals = {};
		BaseContainerList levels = gen.GetObjectArray("m_aLevels");
		for (int i = 0; levels && i < levels.Count(); i++)
		{
			float d;
			BaseContainer lv = levels.Get(i);
			if (lv && lv.Get("m_fDensity", d) && d > 0)
			{
				lists.Insert("m_aLevels"); idx.Insert(i); vars.Insert("m_fDensity"); vals.Insert(d * scale);
			}
		}
		array<string> clusterVars = {"m_fMinCDENSHA", "m_fMaxCDENSHA"};
		BaseContainerList clusters = gen.GetObjectArray("m_aClusters");
		for (int j = 0; clusters && j < clusters.Count(); j++)
		{
			BaseContainer cl = clusters.Get(j);
			if (!cl)
				continue;
			foreach (string v : clusterVars)
			{
				float c;
				if (cl.Get(v, c) && c > 0)
				{
					lists.Insert("m_aClusters"); idx.Insert(j); vars.Insert(v); vals.Insert(c * scale);
				}
			}
		}
		for (int k = 0; k < vars.Count(); k++)
		{
			array<ref ContainerIdPathEntry> path = {new ContainerIdPathEntry(lists[k], idx[k])};
			m_API.SetVariableValue(gen, path, vars[k], vals[k].ToString());
		}
	}

	//------------------------------------------------------------------------
	//! Minimal reader for objects/prefab_mapping.json: "key": { "prefab": "...", "yaw_offset": n }
	bool LoadMapping(string path)
	{
		FileHandle f = FileIO.OpenFile(path, FileMode.READ);
		if (!f)
		{
			Note("objects: no " + path);
			return false;
		}
		string all, line;
		while (f.ReadLine(line) >= 0)
			all += line + " ";
		f.Close();

		// Walk the top-level object, quote-aware: prefab names contain braces
		// ("{GUID}Prefabs/...") and the _note value contains quotes and braces.
		int n = all.Length();
		int i = all.IndexOf("{") + 1;
		while (i > 0 && i < n)
		{
			string ch = all.Get(i);
			if (ch != "\"")
			{
				i++;
				continue;
			}
			int k1 = SkipString(all, i);          // index just past the closing quote
			string key = all.Substring(i + 1, k1 - i - 2);
			int j = SkipSpace(all, k1);
			if (j >= n || all.Get(j) != ":")
			{
				i = k1;
				continue;
			}
			j = SkipSpace(all, j + 1);
			if (j < n && all.Get(j) == "{")
			{
				int end = MatchBrace(all, j);
				string body = all.Substring(j, end - j + 1);
				string prefab = StringField(body, "prefab");
				if (!prefab.IsEmpty())
				{
					key.ToLower();
					m_mPrefab.Set(key, prefab);
					m_mYawOffset.Set(key, NumberField(body, "yaw_offset"));
				}
				i = end + 1;
			}
			else if (j < n && all.Get(j) == "\"")
				i = SkipString(all, j);           // skip a string value (e.g. _note)
			else
				i = j + 1;
		}
		return true;
	}

	//! s.Get(start) is a quote; returns the index just past its closing quote.
	protected int SkipString(string s, int start)
	{
		int n = s.Length();
		for (int i = start + 1; i < n; i++)
		{
			string ch = s.Get(i);
			if (ch == "\\")
				i++;
			else if (ch == "\"")
				return i + 1;
		}
		return n;
	}

	protected int SkipSpace(string s, int i)
	{
		int n = s.Length();
		while (i < n)
		{
			string ch = s.Get(i);
			if (ch != " " && ch != "\t" && ch != "\r" && ch != "\n")
				break;
			i++;
		}
		return i;
	}

	//! s.Get(start) is "{"; returns the index of its matching "}", ignoring braces in strings.
	protected int MatchBrace(string s, int start)
	{
		int n = s.Length();
		int depth = 0;
		int i = start;
		while (i < n)
		{
			string ch = s.Get(i);
			if (ch == "\"")
			{
				i = SkipString(s, i);
				continue;
			}
			if (ch == "{")
				depth++;
			else if (ch == "}")
			{
				depth--;
				if (depth == 0)
					return i;
			}
			i++;
		}
		return n - 1;
	}

	protected string StringField(string body, string field)
	{
		int i = body.IndexOf("\"" + field + "\"");
		if (i < 0)
			return "";
		int c = body.IndexOfFrom(i, ":");
		int q0 = body.IndexOfFrom(c, "\"");
		int q1 = body.IndexOfFrom(q0 + 1, "\"");
		if (q0 < 0 || q1 < 0)
			return "";
		return body.Substring(q0 + 1, q1 - q0 - 1);
	}

	protected float NumberField(string body, string field)
	{
		int i = body.IndexOf("\"" + field + "\"");
		if (i < 0)
			return 0;
		int c = body.IndexOfFrom(i, ":");
		return body.Substring(c + 1, body.Length() - c - 1).Trim().ToFloat();
	}

	//------------------------------------------------------------------------
	bool ImportObjects(string objectsDir, int layerId)
	{
		if (!LoadMapping(objectsDir + "/prefab_mapping.json"))
			return true;

		int removed = DeleteByPrefix("BB_Obj_");
		if (removed > 0)
			Note(string.Format("objects: removed %1 objects from a previous import", removed));

		array<string> files = {"buildings", "fences", "roadside_fences", "walls", "trees", "scrub", "rocks", "canyon", "outcrops", "powerlines", "powertowers", "guardrails", "sites", "handplaced"};
		int serial = 0;
		m_API.BeginEntityAction("Biome Brain objects");
		foreach (string kind : files)
			serial = ImportCsv(objectsDir + "/" + kind + ".csv", kind, layerId, serial);
		m_API.EndEntityAction("Biome Brain objects");
		return true;
	}

	protected int ImportCsv(string path, string kind, int layerId, int serial)
	{
		FileHandle f = FileIO.OpenFile(path, FileMode.READ);
		if (!f)
			return serial;

		string line;
		array<float> nums = {};
		int made = 0, unmapped = 0, failed = 0, elsewhere = 0;
		string unmappedName;
		bool skipBlock;                  // canyon.csv: the rows of a square outside the tile
		while (f.ReadLine(line) >= 0)
		{
			if (line.StartsWith("#block "))
			{
				Numbers(line.Substring(7, line.Length() - 7), nums);
				skipBlock = IsTiled() && nums.Count() >= 4 && !BlockInTile(nums[0], nums[1], nums[2], nums[3]);
				continue;
			}
			if (skipBlock)
			{
				elsewhere++;
				continue;
			}
			string t = line.Trim();
			if (t.IsEmpty() || !t.StartsWith("\""))
				continue;
			int q = t.IndexOfFrom(1, "\"");
			string prefab = t.Substring(1, q - 1);
			Numbers(t.Substring(q + 1, t.Length() - q - 1), nums);
			if (nums.Count() < 4)
				continue;

			float yaw = nums[3];
			// a named model (beach stairs, driftwood: beach.py) stands on the
			// ground as it is; only the placeholder boulders sink in
			bool placeholder = prefab.StartsWith("PLACEHOLDER_");
			if (placeholder)
			{
				string key = prefab.Substring(12, prefab.Length() - 12);
				key.ToLower();
				string real;
				float yawOffset;
				if (m_mPrefab.Find(key, real) && !real.StartsWith("PLACEHOLDER"))
					yawOffset = m_mYawOffset.Get(key);
				else
					real = DefaultObjectPrefab(key, yawOffset);   // not filled in: Reforger's own
				if (real.IsEmpty())
				{
					unmapped++;
					unmappedName = prefab;
					continue;
				}
				prefab = real;
				yaw += yawOffset;                 // trees too: the CSV turns each its own way
			}

			float x = nums[0];
			float z = nums[2];
			if (!InTile(x, z))
			{
				elsewhere++;
				continue;
			}
			vector pos = Vector(x, GroundY(x, z), z);
			vector angles = Vector(0, yaw, 0);
			float scale = 1;                 // the CSV's last column; bushes and trees vary in size
			if (nums.Count() >= 7)
				scale = nums[6];
			if (kind == "rocks" && placeholder && nums.Count() < 8)   // its own sink otherwise
				pos[1] = pos[1] - ROCK_SINK_M;
			bool outcrop = kind == "outcrops" && nums.Count() >= 7;
			if (outcrop)
			{
				// the CSV's Y is the shipped heightmap's ground less the sink
				pos[1] = pos[1] - Math.Clamp(pos[1] - nums[1], 0, OUTCROP_SINK_MAX_M);
				// pitch and roll: how far the model's +Z end and +X side are raised
				Seat().Axes(yaw, Math.Tan(nums[5] * Math.DEG2RAD), Math.Tan(nums[4] * Math.DEG2RAD));
				angles = Seat().Angles();
			}
			serial++;
			string objName = "BB_Obj_" + kind + "_" + serial.ToString();
			if ((kind == "handplaced" || kind == "canyon" || kind == "rocks" || kind == "scrub" || kind == "trees") && nums.Count() >= 8)
			{
				// the row's height over the ground: its 9th number
				int cm = Math.Round(nums[7] * 100);
				if (cm != 0 || kind == "rocks")   // _z0: no sink when settling either
				{
					pos[1] = pos[1] + cm * 0.01;
					objName += "_z" + cm.ToString();
				}
			}
			// on the ground by its model's feet (BB_Seat.c), unless it has a height of its own
			BB_SeatModel model = Seat().Known(prefab);
			if (model && !outcrop && !Held(objName))
			{
				Seat().Place(model, x, z, yaw, scale, kind == "handplaced", -HandOffset(objName));
				pos[1] = Seat().m_fY;
				angles = Seat().Angles();
			}
			IEntitySource e = m_API.CreateEntity(prefab, Tagged(objName), layerId, null, pos, angles);
			if (e)
			{
				made++;
				if (FreePlacement(e))
					m_API.SetVariableValue(e, null, "angles", string.Format("%1 %2 %3", angles[0], angles[1], angles[2]));
				if (outcrop)
				{
					// a terrain-relative prefab adds the ground to the stored Y
					// (as SettleObjects measures): store what puts it at pos
					IEntity ent = m_API.SourceToEntity(e);
					if (ent)
					{
						float base = ent.GetOrigin()[1] - pos[1];
						if (Math.AbsFloat(base) > 0.01)
							m_API.SetVariableValue(e, null, "coords", string.Format("%1 %2 %3", pos[0], pos[1] - base, pos[2]));
					}
				}
				if (Math.AbsFloat(scale - 1) > 0.01)
					m_API.SetVariableValue(e, null, "scale", scale.ToString());
			}
			else
				failed++;
		}
		f.Close();
		string msg = string.Format("objects: %1.csv -> %2 placed", kind, made);
		if (unmapped > 0)
			msg += string.Format(", %1 skipped (no prefab mapped for %2 in prefab_mapping.json)", unmapped, unmappedName);
		if (failed > 0)
			msg += string.Format(", %1 failed to create", failed);
		if (IsTiled() && elsewhere > 0)
			msg += string.Format(", %1 in other tiles", elsewhere);
		Note(msg);
		return serial;
	}
}
