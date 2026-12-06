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
// added at import. Rows whose prefab is still a placeholder are skipped and
// counted. Y is snapped to the terrain.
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

		array<string> files = {"buildings", "fences", "walls", "trees", "powerlines", "powertowers"};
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
				if (!m_mPrefab.Find(key, real) || real.StartsWith("PLACEHOLDER"))
				{
					unmapped++;
					unmappedName = prefab;
					continue;
				}
				prefab = real;
				yaw += m_mYawOffset.Get(key);
				if (kind == "trees")
					yaw = Math.RandomFloat(0, 360);
			}

			float x = nums[0];
			float z = nums[2];
			vector pos = Vector(x, GroundY(x, z), z);
			serial++;
			IEntitySource e = m_API.CreateEntity(prefab, "BB_Obj_" + kind + "_" + serial.ToString(), layerId, null, pos, Vector(0, yaw, 0));
			if (e)
				made++;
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
