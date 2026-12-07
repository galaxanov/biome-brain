// Biome Brain: roads, rivers, vegetation and objects import (called by BB_ImportBundlePlugin).
//
// Roads: reads the bundle's roads.layer (one SplineShapeEntity per road, local
// metres from the SW corner, generator prefab named in a "fq:" comment) and
// creates each spline in the editor, then a RoadGeneratorEntity prefab as its
// direct child. Creating the generator in the editor avoids the 4% load hang a
// generator nested in a .layer file causes. Spline Y is snapped to the live
// terrain, not taken from the file.
//
// Rivers: reads rivers.layer the same way and puts an R_RiverMedium_01 river
// generator under each spline, its Width from the file. Spline Y is the
// channel bed from the file (never rising downstream), not the live terrain.
//
// Objects: reads objects/{buildings,fences,walls,trees,powerlines,powertowers}.csv
// rows `"prefab" X Y Z Yaw Pitch Roll Scale` (yaw = compass bearing, clockwise
// from north/+Z). A prefab "PLACEHOLDER_<KEY>" is replaced by the "prefab" of
// key <key> in objects/prefab_mapping.json, and that key's "yaw_offset" is
// added at import. A key left as a placeholder there falls back to a tested
// Arma Reforger prefab (DefaultObjectPrefab); rows with no prefab either way
// are skipped and counted. Y is snapped to the terrain.
//
// Everything created is named with a "BB_" prefix; a re-run deletes those first.

class BB_FeatureImporter
{
	protected WorldEditorAPI m_API;
	protected string m_sReport;
	protected float m_fMapSize = 2048; // set from the terrain: vertices-1 * cell
	protected ref map<string, string> m_mPrefab = new map<string, string>();
	protected ref map<string, float> m_mYawOffset = new map<string, float>();
	protected int m_iElsewhere;        // features skipped: they belong to another tile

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
	//! east and north edges belong to the next tile, except at the map edge.
	bool InTile(float x, float z)
	{
		if (m_sTile.IsEmpty())
			return true;
		bool inX = x >= m_fTX0 && (x < m_fTX1 || m_fTX1 >= m_fMapSize);
		bool inZ = z >= m_fTZ0 && (z < m_fTZ1 || m_fTZ1 >= m_fMapSize);
		return inX && inZ;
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
	//! Re-seat every imported object on the terrain as it is now. Road generators
	//! flatten the ground a frame or more after they are created, so this runs
	//! again after the plugin's closing dialog and from the NET API (BB_Settle).
	//! Buildings sit halfway down their footprint slope; everything else sits at
	//! the ground under its origin. Returns the number moved.
	int SettleObjects(float buildingRadius = 4.0)
	{
		int moved = 0;
		float worst = 0;
		m_API.BeginEntityAction("Biome Brain settle objects");
		int n = m_API.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (!Mine(src, "BB_Obj_"))
				continue;
			vector pos;
			src.Get("coords", pos);
			float g = GroundY(pos[0], pos[2]);
			if (src.GetName().StartsWith("BB_Obj_buildings_"))
			{
				// halfway between the centre and the lowest footprint point: the
				// foundation covers the downhill side without burying the uphill doors
				float low = g;
				for (int k = 0; k < 8; k++)
				{
					float a = k * Math.PI / 4;
					low = Math.Min(low, GroundY(pos[0] + Math.Cos(a) * buildingRadius, pos[2] + Math.Sin(a) * buildingRadius));
				}
				g = 0.5 * (g + low);
			}
			// Many prefabs keep coords Y relative to the terrain, so the engine adds
			// the ground height to it. Measure what the stored Y really becomes
			// (entity origin minus stored Y: 0 for absolute, the ground for
			// terrain-relative) and store whatever puts the origin at g.
			float base = 0;
			IEntity ent = m_API.SourceToEntity(src);
			if (ent)
				base = ent.GetOrigin()[1] - pos[1];
			float d = pos[1] + base - g;     // how far the object really is above its target
			if (Math.AbsFloat(d) < 0.01)
				continue;
			if (Math.AbsFloat(d) > Math.AbsFloat(worst))
				worst = d;
			m_API.SetVariableValue(src, null, "coords", string.Format("%1 %2 %3", pos[0], g - base, pos[2]));
			moved++;
		}
		m_API.EndEntityAction("Biome Brain settle objects");
		Note(string.Format("objects: settled %1 onto the ground (largest correction %2 m, measured at the entity origin)", moved, worst));
		return moved;
	}

	//------------------------------------------------------------------------
	//! Give the world everything Bohemia's EmptyArland world has around its
	//! terrain: sky, sun/moon/stars, clouds and ocean (settings on the
	//! GenericWorldEntity), plus the lighting, post-process stack, fog, camera
	//! manager, time-and-weather manager, ambient sounds and forest sync manager
	//! (entities). Values were copied from EmptyArland's layer text. A new world
	//! has none of them: no water, and terrain that renders white with no light.
	//! Settings already set and entities already present are left alone.
	void ApplyEnvironment()
	{
		IEntitySource world = FindByClass("GenericWorldEntity");
		if (!world)
		{
			Note("environment: no GenericWorldEntity in the world, skipped");
			return;
		}

		m_API.BeginEntityAction("Biome Brain environment");
		int added = 0;
		added += SetIfEmpty(world, "SkyPreset", "{621C7F2EC2763297}Terrains/Common/Sky/Atmosphere/Atmosphere.emat");
		added += SetIfEmpty(world, "PlanetPreset", "{C8DD10DC67D45E10}Terrains/Common/Sky/Planets/Stars_01.emat,{7037BF6589EEFD5D}Terrains/Common/Sky/Planets/Sun_01.emat,{63C716F4064F5D43}Terrains/Common/Sky/Planets/Moon_01.emat,{E9A96C987913DBD2}Terrains/Common/Sky/Clouds/Clouds_Distant_Semi01.emat");
		added += SetIfEmpty(world, "CloudsRenderer", "1");
		added += SetIfEmpty(world, "CloudsPreset", "{D3683C927920C51D}Terrains/Common/Sky/Clouds/Clouds_Volumetric.emat");
		added += SetIfEmpty(world, "OceanMaterial", "{5BD82BC098CB7A2C}Terrains/Common/Water/Ocean/ocean.emat");
		added += SetIfEmpty(world, "OceanSimulation", "{824449EC2DE478DD}Terrains/Common/Water/Ocean/Simulation/oceanSimIsland.emat");

		int layer = m_API.GetCurrentEntityLayerId();
		vector mid = Vector(m_fMapSize * 0.5, 0, m_fMapSize * 0.5);

		// sun light and exposure
		if (!FindByClass("GenericWorldLightEntity"))
		{
			IEntitySource light = m_API.CreateEntity("GenericWorldLightEntity", "Lighting", layer, null, vector.Zero, Vector(-45, -155, 0));
			SetAll(light, {"DirectLightLV=15", "DirectLightColor=1 1 1 0", "IndirectLightLV=14", "IndirectLightColor=1 1 1 0",
				"ShadowFactor=1", "PenumbraMultiplier=50", "TargetEV=1.7", "TargetEVLimitBright=1", "TargetEVLimitDark=0", "ManualHDRBrightnessLV=13"});
			added++;
		}

		// post-process stack: one parent effect with the rest as children
		if (!FindByClass("GenericWorldPPEffect"))
		{
			IEntitySource pp = m_API.CreateEntity("GenericWorldPPEffect", "PP_SSR", layer, null, vector.Zero, vector.Zero);
			SetAll(pp, {"Priority=0", "Profile=4"});
			PPChild(pp, layer, "GodRays", {"Priority=1", "Profile=1"});
			PPChild(pp, layer, "UnderWater", {"Priority=2", "Profile=5"});
			PPChild(pp, layer, "SSDO", {"Priority=14", "Profile=3"});
			PPChild(pp, layer, "HBAO", {"Priority=15", "Profile=0"});
			PPChild(pp, layer, "HDR", {"Priority=16", "Profile=2"});
			PPChild(pp, layer, "RainEffect", {"Priority=3", "Material={FA4DE95A7276143D}Common/Postprocess/rain.emat"});
			PPChild(pp, layer, "PPAA", {"Priority=17", "Profile=6"});
			added++;
		}

		// distance and height fog
		if (!FindByClass("GenericWorldFogEntity"))
		{
			IEntitySource fog = m_API.CreateEntity("GenericWorldFogEntity", "Fog_Haze", layer, null, mid, vector.Zero);
			SetAll(fog, {"FakeDistFog=1", "HeightDensity=0.94", "DistanceDensity=0.362", "HeightOffset=0", "Color=0.5 0.5 0.5 0", "ColorBack=0.4 0.4 0.4 0"});
			added++;
		}

		// game-side managers (prefabs)
		added += AddPrefabOnce("SCR_CameraManager", "{33F9FD881E3700CC}Prefabs/World/Game/SCR_CameraManager.et", "CameraManager", vector.Zero);
		added += AddPrefabOnce("TimeAndWeatherManager", "{A3BAF78F6F03315B}Prefabs/World/Game/TimeAndWeatherManager.et", "TimeAndWeatherManager", vector.Zero);
		added += AddPrefabOnce("AmbientSounds", "{56DA7A01AE88C7D6}Prefabs/Sounds/Environment/Arland/AmbientSounds_Arland.et", "AmbientSounds", vector.Zero);
		added += AddPrefabOnce("ForestSyncManager", "{7699E66077068406}Prefabs/World/Game/ForestSyncManager.et", "ForestSyncManager", mid);

		m_API.EndEntityAction("Biome Brain environment");
		Note(string.Format("environment: %1 item(s) added (sky, sun/moon, clouds, ocean, lighting, post-process, fog, camera, time and weather, ambient sound, forest sync)", added));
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
		m_API.EndEntityAction("Biome Brain location");
		Note(string.Format("location: sun and clock set to lat %1, lon %2, UTC%3", lat, lon, utc));
	}

	//------------------------------------------------------------------------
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

		int removed = DeleteByPrefix("BB_Road_");
		if (removed > 0)
			Note(string.Format("roads: removed %1 roads from a previous import", removed));
		m_iElsewhere = 0;

		if (!m_API.AreGeneratorEventsEnabled())
			m_API.ToggleGeneratorEvents(true);

		string line, name, prefab;
		vector origin;
		bool inEntity;
		ref array<vector> pts = {};
		array<float> nums = {};
		int roads = 0, generators = 0, failed = 0;

		m_API.BeginEntityAction("Biome Brain roads");
		while (f.ReadLine(line) >= 0)
		{
			string t = line.Trim();
			if (t.StartsWith("SplineShapeEntity "))
			{
				if (inEntity && CreateRoad(name, prefab, origin, pts, layerId, generators))
					roads++;
				else if (inEntity)
					failed++;
				inEntity = true;
				pts.Clear();
				origin = vector.Zero;
				array<string> tok = {};
				t.Split(" ", tok, true);
				name = "BB_" + tok[1];
				prefab = "";
				int fq = t.IndexOf("fq: ");
				if (fq >= 0)
					prefab = t.Substring(fq + 4, t.Length() - fq - 4).Trim();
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
		if (inEntity && CreateRoad(name, prefab, origin, pts, layerId, generators))
			roads++;
		else if (inEntity)
			failed++;
		m_API.EndEntityAction("Biome Brain roads");
		f.Close();

		Note(string.Format("roads: %1 splines created, %2 road generators attached, %3 failed", roads - m_iElsewhere, generators, failed) + Elsewhere());
		return failed == 0;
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
		{
			Note("rivers: no river generator prefab; " + name + " is a spline only");
			return true;
		}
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
	protected bool CreateRoad(string name, string prefab, vector origin, array<vector> pts, int layerId, inout int generators)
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
				CreateRoadPiece(Tagged(piece), prefab, runs[r], layerId, generators);
		}
		return true;
	}

	//------------------------------------------------------------------------
	protected bool CreateRoadPiece(string name, string prefab, array<vector> world, int layerId, inout int generators)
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
		if (gen)
			generators++;
		else
			Note("roads: could not create generator " + prefab + " under " + name);
		return true;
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
		if (forestType == "mixed")
			return "{CCD82E9DD6A982A6}Prefabs/WEGenerators/Forest/FG_Forest_Pioneer_BirchSpruce1.et";
		return "";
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
				if (inArea && CreateVegetationArea(Tagged("BB_Veg_" + (areas + failed + m_iElsewhere + 1).ToString()), prefab, pts, layerId, densityScale))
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
		Note(msg);
		return failed == 0;
	}

	//------------------------------------------------------------------------
	protected bool CreateVegetationArea(string name, string prefab, array<vector> pts, int layerId, float densityScale = 1)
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
		// Thinned forest: a generator fills its outline when it is attached to
		// it, at the densities it has then; later edits to it or the outline do
		// not refill it from script. So it is created with generator events off
		// (attached, empty), its densities lowered, and then detached and
		// attached again with events on, which fills it once, thinned.
		bool thin = densityScale > 0 && densityScale < 0.999;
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
			ScaleForestDensity(gen, densityScale);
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

		array<string> files = {"buildings", "fences", "walls", "trees", "scrub", "powerlines", "powertowers"};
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
		while (f.ReadLine(line) >= 0)
		{
			string t = line.Trim();
			if (t.IsEmpty() || !t.StartsWith("\""))
				continue;
			int q = t.IndexOfFrom(1, "\"");
			string prefab = t.Substring(1, q - 1);
			Numbers(t.Substring(q + 1, t.Length() - q - 1), nums);
			if (nums.Count() < 4)
				continue;

			float yaw = nums[3];
			if (prefab.StartsWith("PLACEHOLDER_"))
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
				yaw += yawOffset;
				if (kind == "trees")
					yaw = Math.RandomFloat(0, 360);
			}

			float x = nums[0];
			float z = nums[2];
			if (!InTile(x, z))
			{
				elsewhere++;
				continue;
			}
			vector pos = Vector(x, GroundY(x, z), z);
			serial++;
			IEntitySource e = m_API.CreateEntity(prefab, Tagged("BB_Obj_" + kind + "_" + serial.ToString()), layerId, null, pos, Vector(0, yaw, 0));
			if (e)
			{
				made++;
				// the CSV's last column; bushes and trees vary in size
				if (nums.Count() >= 7 && Math.AbsFloat(nums[6] - 1) > 0.01)
					m_API.SetVariableValue(e, null, "scale", nums[6].ToString());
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
