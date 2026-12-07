// Biome Brain: roads and objects import (called by BB_ImportBundlePlugin).
//
// Roads: reads the bundle's roads.layer (one SplineShapeEntity per road, local
// metres from the SW corner, generator prefab named in a "fq:" comment) and
// creates each spline in the editor, then a RoadGeneratorEntity prefab as its
// direct child. Creating the generator in the editor avoids the 4% load hang a
// generator nested in a .layer file causes. Spline Y is snapped to the live
// terrain, not taken from the file.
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

	protected void Note(string msg)
	{
		Print("[BiomeBrain] " + msg);
		m_sReport += msg + "\n";
	}

	//------------------------------------------------------------------------
	//! Delete every entity whose name starts with prefix. Returns the count.
	int DeleteByPrefix(string prefix)
	{
		array<IEntitySource> doomed = {};
		int n = m_API.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = m_API.GetEditorEntity(i);
			if (src && src.GetName().StartsWith(prefix))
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
			if (!src || !src.GetName().StartsWith("BB_Obj_"))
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

		Note(string.Format("roads: %1 splines created, %2 road generators attached, %3 failed", roads, generators, failed));
		return failed == 0;
	}

	//------------------------------------------------------------------------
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
				CreateRoadPiece(piece, prefab, runs[r], layerId, generators);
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
		// scrub.csv bushes, the closest Reforger shrubs to coastal sage and
		// coyote brush: grey willow's low grey-green mound, dog rose, and a
		// juniper now and then (on its own it reads as a young conifer)
		if (key == "bush_a")
			return "{BA785041AC632123}Prefabs/Vegetation/Bush/b_salix_cinerea_1.et";
		if (key == "bush_b")
			return "{6813E89F9EF2BDAC}PrefabLibrary/DefaultLibrary/Vegetation/Bushes/b_rosa_canina_1s.et";
		if (key == "bush_c")
			return "{797885BBBC1FEFA0}PrefabLibrary/DefaultLibrary/Vegetation/Bushes/b_juniperus_communis_1s.et";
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

	bool ImportVegetation(string path, int layerId)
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
		bool inArea;
		ref array<vector> pts = {};
		array<float> nums = {};
		int areas = 0, failed = 0;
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
				if (prefab.IsEmpty())
					prefab = DefaultForestPrefab(forestType, density);
				pts.Clear();
				inArea = true;
				continue;
			}
			if (t == "END")
			{
				if (inArea && CreateVegetationArea("BB_Veg_" + (areas + failed + 1).ToString(), prefab, pts, layerId, forestType, density))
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
		Note(string.Format("vegetation: %1 areas with forest generators (%2), %3 failed", areas, kinds, failed));
		return failed == 0;
	}

	//------------------------------------------------------------------------
	protected bool CreateVegetationArea(string name, string prefab, array<vector> pts, int layerId, string forestType = "", int density = 2)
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
		IEntitySource gen = m_API.CreateEntity(prefab, "", layerId, outline, vector.Zero, vector.Zero);
		if (!gen)
		{
			Note("vegetation: could not create generator " + prefab + " under " + name);
			m_API.DeleteEntities({outline});     // no empty outline left behind
			return false;
		}
		if (forestType == "scrub" && ThickenScrub(gen, density))
		{
			// the generator filled the outline when it was created; settings
			// changed afterwards only apply on the next fill, which a shape change
			// starts: move the first point a millimetre
			vector w0 = pts[0];
			float x0 = Math.Clamp(w0[0], lo, hi);
			float z0 = Math.Clamp(w0[2], lo, hi);
			array<ref ContainerIdPathEntry> p0path = {new ContainerIdPathEntry("Points", 0)};
			m_API.SetVariableValue(outline, p0path, "Position", string.Format("%1 %2 %3", x0 - anchor[0] + 0.001, GroundY(x0, z0) - anchor[1], z0 - anchor[2]));
		}
		return true;
	}

	//------------------------------------------------------------------------
	//! Reforger's brushland generators scatter a few bush clusters per hectare
	//! (m_fMin/MaxCDENSHA 0..4 per cluster type), each holding 2..6 bushes over a
	//! ~7 m circle, so coastal scrub came out as bare ground with a few bushes.
	//! On this generator only (an instance override; the Bohemia prefab is
	//! untouched) bush clusters get SCRUB_CLUSTER_FACTOR times their density
	//! (enough to pack the area: more clusters than fit change nothing) and
	//! ScrubBushFactor(density) times their bushes, and may grow up to
	//! SCRUB_MAX_SLOPE degrees. Tree clusters keep theirs, so scrub does not turn
	//! into woodland.
	static const float SCRUB_MAX_SLOPE = 60;
	static const float SCRUB_CLUSTER_FACTOR = 25;

	protected int ScrubBushFactor(int density)
	{
		if (density >= 3)
			return 4;
		if (density == 2)
			return 3;
		return 2;
	}

	protected bool ThickenScrub(IEntitySource gen, int density)
	{
		BaseContainerList clusters = gen.GetObjectArray("m_aClusters");
		if (!clusters)
			return false;
		bool changed;
		int bushFactor = ScrubBushFactor(density);
		for (int i = 0; i < clusters.Count(); i++)
		{
			BaseContainer cluster = clusters.Get(i);
			BaseContainerList objs = cluster.GetObjectArray("m_aObjects");
			if (!objs || objs.Count() == 0)
				continue;
			bool bushes = true;
			for (int j = 0; j < objs.Count(); j++)
			{
				ResourceName res;
				objs.Get(j).Get("m_Prefab", res);
				if (!res.Contains("/Bushes/"))
					bushes = false;
			}
			if (!bushes)
				continue;
			array<ref ContainerIdPathEntry> path = {new ContainerIdPathEntry("m_aClusters", i)};
			float lo, hi;
			cluster.Get("m_fMinCDENSHA", lo);
			cluster.Get("m_fMaxCDENSHA", hi);
			m_API.SetVariableValue(gen, path, "m_fMinCDENSHA", (Math.Max(lo, 1) * SCRUB_CLUSTER_FACTOR).ToString());
			m_API.SetVariableValue(gen, path, "m_fMaxCDENSHA", (Math.Max(hi, 1) * SCRUB_CLUSTER_FACTOR).ToString());
			for (int j = 0; j < objs.Count(); j++)
			{
				array<ref ContainerIdPathEntry> op = {new ContainerIdPathEntry("m_aClusters", i), new ContainerIdPathEntry("m_aObjects", j)};
				m_API.SetVariableValue(gen, op, "m_fMaxTerrainSlope", SCRUB_MAX_SLOPE.ToString());
				int minCount, maxCount;
				objs.Get(j).Get("m_iMinCount", minCount);
				objs.Get(j).Get("m_iMaxCount", maxCount);
				m_API.SetVariableValue(gen, op, "m_iMinCount", (Math.Max(minCount, 1) * bushFactor).ToString());
				m_API.SetVariableValue(gen, op, "m_iMaxCount", (Math.Max(maxCount, 1) * bushFactor).ToString());
			}
			changed = true;
		}
		return changed;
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
		int made = 0, unmapped = 0, failed = 0;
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
			vector pos = Vector(x, GroundY(x, z), z);
			serial++;
			IEntitySource e = m_API.CreateEntity(prefab, "BB_Obj_" + kind + "_" + serial.ToString(), layerId, null, pos, Vector(0, yaw, 0));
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
		Note(msg);
		return serial;
	}
}
