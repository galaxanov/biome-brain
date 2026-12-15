// Biome Brain NET API endpoints (Workbench NET API, 127.0.0.1:5775 when enabled
// in Workbench Options). A NetApiHandler subclass's name is its APIFunc name.
// Client: enfusion/tools/Invoke-Workbench.ps1, e.g.
//   ./Invoke-Workbench.ps1 BB_Status
//   ./Invoke-Workbench.ps1 BB_Import @{ BundleDir = 'C:/.../source/map-coastal-full' }
//   ./Invoke-Workbench.ps1 BB_Save

//------------------------------------------------------------------------------
class BB_EmptyRequest : JsonApiStruct
{
}

class BB_TextResponse : JsonApiStruct
{
	string Result;

	void BB_TextResponse()
	{
		RegV("Result");
	}
}

//------------------------------------------------------------------------------
//! World path, terrain grid and heights at the four corners and centre.
class BB_Status : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		string s = string.Format("entities=%1", api.GetEditorEntityCount());
		int res = api.GetTerrainResolutionX(0);
		s += string.Format(" terrainVerts=%1x%2 tiles=%3x%4 cell=%5", res, api.GetTerrainResolutionY(0), api.GetTerrainTilesX(0), api.GetTerrainTilesY(0), api.GetTerrainUnitScale(0));
		if (res > 0)
		{
			vector bmin, bmax;
			we.GetTerrainBounds(bmin, bmax);
			s += string.Format(" bounds=%1..%2", bmin, bmax);
			s += string.Format(" h(SW 2,2)=%1 h(SE 2045,2)=%2 h(NW 2,2045)=%3 h(NE 2045,2045)=%4 h(C 1024,1024)=%5",
				api.GetTerrainSurfaceY(2, 2), api.GetTerrainSurfaceY(2045, 2), api.GetTerrainSurfaceY(2, 2045),
				api.GetTerrainSurfaceY(2045, 2045), api.GetTerrainSurfaceY(1024, 1024));
		}
		resp.Result = s;
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_ImportRequest : JsonApiStruct
{
	string BundleDir;
	bool Heights = true;
	bool Roads = true;
	bool Objects = true;
	bool Vegetation = true;
	string Tile;        // optional: import one tile, names tagged "@Tile"
	string TileRect;    // "x0 z0 x1 z1" in map metres (a string: whole numbers do not parse into floats)

	void BB_ImportRequest()
	{
		RegV("BundleDir");
		RegV("Heights");
		RegV("Roads");
		RegV("Objects");
		RegV("Vegetation");
		RegV("Tile");
		RegV("TileRect");
	}
}

//! Run the Import bundle plugin without dialogs.
class BB_Import : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_ImportRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_ImportRequest req = BB_ImportRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		if (!we)
		{
			resp.Result = "ERROR: World Editor module not available";
			return resp;
		}
		BB_ImportBundlePlugin plugin = BB_ImportBundlePlugin.Cast(we.GetPlugin(BB_ImportBundlePlugin));
		if (!plugin)
		{
			resp.Result = "ERROR: BB_ImportBundlePlugin not registered (scripts not compiled?)";
			return resp;
		}
		resp.Result = plugin.RunHeadless(req.BundleDir, req.Heights, req.Roads, req.Objects, req.Vegetation, req.Tile, req.TileRect);
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_FindRequest : JsonApiStruct
{
	string Search;   // substring(s) separated by '|', all must match the path
	string Ext = "et";
	int Max = 200;
	int Offset = 0;  // replies over ~1 MB come back empty: page with Offset/Max

	void BB_FindRequest()
	{
		RegV("Search");
		RegV("Ext");
		RegV("Max");
		RegV("Offset");
	}
}

class BB_FindResponse : JsonApiStruct
{
	ref array<string> Found = {};
	int Total;

	void BB_FindResponse()
	{
		RegV("Found");
		RegV("Total");
	}
}

//! Search the resource database (all loaded addons, packed game data included).
class BB_FindResources : NetApiHandler
{
	protected ref array<string> m_aHits;

	override JsonApiStruct GetRequest()
	{
		return new BB_FindRequest();
	}

	protected void OnFound(ResourceName resName, string filePath = "")
	{
		m_aHits.Insert(resName);
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_FindRequest req = BB_FindRequest.Cast(request);
		BB_FindResponse resp = new BB_FindResponse();
		m_aHits = {};
		array<string> terms = {};
		req.Search.Split("|", terms, true);
		array<string> exts = {req.Ext};
		Workbench.SearchResources(OnFound, exts, terms);
		resp.Total = m_aHits.Count();
		for (int i = req.Offset; i < m_aHits.Count() && i < req.Offset + req.Max; i++)
			resp.Found.Insert(m_aHits[i]);
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_VarsRequest : JsonApiStruct
{
	string EntityName;   // editor entity name, e.g. "world" or "Terrain"

	void BB_VarsRequest()
	{
		RegV("EntityName");
	}
}

//! List an entity's class, variables (name, type, set or default) and value as text.
class BB_Vars : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_VarsRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_VarsRequest req = BB_VarsRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		IEntitySource src;
		for (int i = 0; i < api.GetEditorEntityCount(); i++)
		{
			IEntitySource e = api.GetEditorEntity(i);
			if (e && !src && (e.GetName() == req.EntityName || e.GetClassName() == req.EntityName))
				src = e;   // by name, or the first entity of that class
		}
		if (!src)
		{
			resp.Result = "no entity named " + req.EntityName;
			return resp;
		}
		string s = "class " + src.GetClassName() + "\n";
		for (int v = 0; v < src.GetNumVars(); v++)
		{
			string name = src.GetVarName(v);
			string val;
			if (src.GetDataVarType(v) == DataVarType.RESOURCE_NAME_ARRAY)
			{
				array<ResourceName> list = {};
				src.Get(name, list);
				foreach (ResourceName item : list)
					val += item + ",";
			}
			else if (src.GetDataVarType(v) == DataVarType.OBJECT_ARRAY || src.GetDataVarType(v) == DataVarType.OBJECT)
			{
				s += name + ":\n" + Dump(src, name, src.GetDataVarType(v), "  ", 0);
				continue;
			}
			else
				src.Get(name, val);
			s += string.Format("%1 type=%2 set=%3 value=%4\n", name, typename.EnumToString(DataVarType, src.GetDataVarType(v)), src.IsVariableSet(name), val);
		}
		resp.Result = s;
		return resp;
	}

	//! Nested objects and object arrays (e.g. a forest generator's levels), as
	//! indented "name = value" lines, a few levels deep.
	protected string Dump(BaseContainer owner, string varName, DataVarType type, string indent, int depth)
	{
		if (depth > 5)
			return indent + "...\n";
		array<BaseContainer> items = {};
		if (type == DataVarType.OBJECT)
		{
			BaseContainer one = owner.GetObject(varName);
			if (one)
				items.Insert(one);
		}
		else
		{
			BaseContainerList list = owner.GetObjectArray(varName);
			if (list)
			{
				for (int i = 0; i < list.Count(); i++)
					items.Insert(list.Get(i));
			}
		}
		string s;
		foreach (int n, BaseContainer c : items)
		{
			s += string.Format("%1[%2] %3\n", indent, n, c.GetClassName());
			for (int v = 0; v < c.GetNumVars(); v++)
			{
				string name = c.GetVarName(v);
				DataVarType t = c.GetDataVarType(v);
				if (t == DataVarType.OBJECT || t == DataVarType.OBJECT_ARRAY)
				{
					s += indent + "  " + name + ":\n" + Dump(c, name, t, indent + "    ", depth + 1);
					continue;
				}
				string val;
				c.Get(name, val);
				s += string.Format("%1  %2 = %3\n", indent, name, val);
			}
		}
		return s;
	}
}

//------------------------------------------------------------------------------
class BB_SetVarRequest : JsonApiStruct
{
	string EntityName;   // editor entity name, or the first entity of that class
	string Var;          // a top-level variable, e.g. "HeightDensity"
	string Value;        // as text, e.g. "0.5" or "0.8 0.8 0.85 0"

	void BB_SetVarRequest()
	{
		RegV("EntityName");
		RegV("Var");
		RegV("Value");
	}
}

//! Set one top-level variable of an entity (for trying environment settings
//! live, e.g. the fog). Not saved until BB_Save.
class BB_SetVar : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_SetVarRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_SetVarRequest req = BB_SetVarRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		// "*RiverEntity": every entity of that class, not just the first
		bool all = req.EntityName.StartsWith("*");
		string want = req.EntityName;
		if (all)
			want = req.EntityName.Substring(1, req.EntityName.Length() - 1);
		array<IEntitySource> srcs = {};
		for (int i = 0; i < api.GetEditorEntityCount(); i++)
		{
			IEntitySource e = api.GetEditorEntity(i);
			if (!e || (!all && !srcs.IsEmpty()))
				continue;
			if ((e.GetName() == want || e.GetClassName() == want) && srcs.Find(e) < 0)
				srcs.Insert(e);
			// generators sit under their spline
			for (int c = 0; all && c < e.GetNumChildren(); c++)
			{
				IEntitySource ch = e.GetChild(c);
				if (ch && ch.GetClassName() == want && srcs.Find(ch) < 0)
					srcs.Insert(ch);
			}
		}
		if (srcs.IsEmpty())
		{
			resp.Result = "no entity named " + req.EntityName;
			return resp;
		}
		api.BeginEntityAction("Biome Brain set " + req.Var);
		int done = 0;
		foreach (IEntitySource src : srcs)
		{
			if (api.SetVariableValue(src, null, req.Var, req.Value))
				done++;
		}
		api.EndEntityAction("Biome Brain set " + req.Var);
		string now;
		srcs[0].Get(req.Var, now);
		resp.Result = string.Format("%1 of %2 set: %3.%4 = %5", done, srcs.Count(), srcs[0].GetName(), req.Var, now);
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_DumpResourceRequest : JsonApiStruct
{
	string ResPath;       // e.g. "{GUID}Terrains/Common/Surfaces/Dirt_01.emat"
	string OutPath;       // file to write the resource's text form to

	void BB_DumpResourceRequest()
	{
		RegV("ResPath");
		RegV("OutPath");
	}
}

//! Write a game resource (a material, a prefab) out as text, to read its
//! settings or start a tinted copy from it.
class BB_DumpResource : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_DumpResourceRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_DumpResourceRequest req = BB_DumpResourceRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		Resource res = Resource.Load(req.ResPath);
		if (!res || !res.IsValid())
		{
			resp.Result = "cannot load " + req.ResPath;
			return resp;
		}
		BaseContainer bc = res.GetResource().ToBaseContainer();
		if (!bc)
		{
			resp.Result = "no container in " + req.ResPath;
			return resp;
		}
		bool ok = BaseContainerTools.SaveContainer(bc, req.ResPath, req.OutPath);
		resp.Result = string.Format("%1 class=%2 vars=%3 -> %4", ok, bc.GetClassName(), bc.GetNumVars(), req.OutPath);
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_RegisterRequest : JsonApiStruct
{
	string AbsPath;       // a new file inside an addon, e.g. a material

	void BB_RegisterRequest()
	{
		RegV("AbsPath");
	}
}

//! Register a new file of an addon with the resource database (writes its
//! .meta) and return its "{GUID}path" name.
class BB_RegisterResource : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_RegisterRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_RegisterRequest req = BB_RegisterRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		ResourceManager rm = Workbench.GetModule(ResourceManager);
		MetaFile meta = rm.GetMetaFile(req.AbsPath);
		if (!meta)
		{
			rm.RegisterResourceFile(req.AbsPath, false);
			meta = rm.GetMetaFile(req.AbsPath);
		}
		if (!meta)
		{
			resp.Result = "cannot register " + req.AbsPath;
			return resp;
		}
		meta.Save();
		resp.Result = meta.GetResourceID();
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_ImportSourceRequest : JsonApiStruct
{
	string AbsPath;       // the .fbx, inside the open addon
	string OutPath;       // the game file it becomes (.xob or .anm); its .meta is there already

	void BB_ImportSourceRequest()
	{
		RegV("AbsPath");
		RegV("OutPath");
	}
}

//! Build the game file of an .fbx whose .meta is already written (by
//! `biome-brain import-fbx`, which chose model or animation). It never registers
//! a file without a .meta: Workbench would stop on its "model or animation"
//! question. It touches no file itself (FileIO would bring up Workbench's
//! script permission box). Answers with the resource's name, {GUID}path.
class BB_ImportSource : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_ImportSourceRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_ImportSourceRequest req = BB_ImportSourceRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		ResourceManager rm = Workbench.GetModule(ResourceManager);
		if (!rm)
		{
			Workbench.OpenModule(ResourceManager);
			rm = Workbench.GetModule(ResourceManager);
		}
		if (!rm)
		{
			resp.Result = "ERROR: no Resource Manager";
			return resp;
		}
		MetaFile meta = rm.GetMetaFile(req.OutPath);
		string via = "out";
		if (!meta)
		{
			meta = rm.GetMetaFile(req.AbsPath);
			via = "source";
		}
		if (!meta)
		{
			resp.Result = "ERROR: Workbench does not see " + req.OutPath + ".meta";
			return resp;
		}
		string name = meta.GetResourceID();
		resp.Result = name + " (" + via + ", source " + meta.GetSourceFilePath() + ")";
		rm.RebuildResourceFile(req.AbsPath, "PC", false);
		return resp;
	}
}

//------------------------------------------------------------------------------
//! Height of every imported object above the terrain under it, per kind.
class BB_GroundCheck : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		map<string, int> count = new map<string, int>();
		map<string, float> sum = new map<string, float>();
		map<string, float> worst = new map<string, float>();
		map<string, string> worstAt = new map<string, string>();
		map<string, int> off = new map<string, int>();
		for (int i = 0; i < api.GetEditorEntityCount(); i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			string name = src.GetName();
			if (!name.StartsWith("BB_Obj_"))
				continue;
			array<string> parts = {};
			name.Split("_", parts, true);
			string kind = parts[2];
			vector pos;
			src.Get("coords", pos);
			IEntity ent = api.SourceToEntity(src);
			if (ent)
				pos = ent.GetOrigin();     // where the engine really has it (coords Y may be terrain-relative)
			float ground = api.GetTerrainSurfaceY(pos[0], pos[2]);
			float d = pos[1] - ground;
			count.Set(kind, count.Get(kind) + 1);
			sum.Set(kind, sum.Get(kind) + d);
			if (Math.AbsFloat(d) > 0.5)
				off.Set(kind, off.Get(kind) + 1);
			if (Math.AbsFloat(d) > Math.AbsFloat(worst.Get(kind)))
			{
				worst.Set(kind, d);
				vector stored;
				src.Get("coords", stored);
				worstAt.Set(kind, string.Format("%1 %2 origin %3 coords %4 ground %5 parent=%6", name, src.GetClassName(), pos, stored, ground, src.GetParent() != null));
			}
		}
		string s;
		foreach (string k, int c : count)
		{
			s += string.Format("%1: %2 objects, mean %3 m above ground, %4 off by over 0.5 m, worst %5 m\n", k, c, sum.Get(k) / c, off.Get(k), worst.Get(k));
			if (worstAt.Contains(k))
				s += "  worst: " + worstAt.Get(k) + "\n";
		}
		resp.Result = s;
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_OpenWorldRequest : JsonApiStruct
{
	string WorldPath; // resource path in the project, e.g. "pointsur.ent", or "{GUID}pointsur.ent"
	bool SaveFirst = true; // save the open world before switching (skipped for the scratch world)

	void BB_OpenWorldRequest()
	{
		RegV("WorldPath");
		RegV("SaveFirst");
	}
}

//! Open the World Editor and load a world (the built-in OpenResource does not load worlds).
class BB_OpenWorld : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_OpenWorldRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_OpenWorldRequest req = BB_OpenWorldRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		if (!Workbench.OpenModule(WorldEditor))
		{
			resp.Result = "ERROR: could not open the World Editor module";
			return resp;
		}
		WorldEditor we = Workbench.GetModule(WorldEditor);
		if (!we)
		{
			resp.Result = "ERROR: World Editor module not available";
			return resp;
		}
		string world = req.WorldPath;
		ResourceName rn = Workbench.GetResourceName(world);
		if (!rn.IsEmpty())
			world = rn;
		// Save the world that is open first: switching away from unsaved edits
		// either loses them or raises a "save changes?" box that blocks this
		// API. Bohemia's packed test world (the build's scratch world) is read-only
		// and never edited, so it is skipped.
		string saved;
		WorldEditorAPI api = we.GetApi();
		if (req.SaveFirst && api)
		{
			string current;
			api.GetWorldPath(current);
			if (!current.IsEmpty() && !current.Contains("TestFramework/empty.ent"))
			{
				if (we.ExecuteAction({"File", "Force Save All"}) || we.Save())
					saved = "saved " + current + ", then ";
				else
				{
					resp.Result = "ERROR: could not save " + current + " before switching worlds";
					return resp;
				}
			}
		}
		if (we.SetOpenedResource(world))
			resp.Result = "OK: " + saved + "opened " + world;
		else
			resp.Result = "ERROR: SetOpenedResource failed for " + world;
		return resp;
	}
}

//------------------------------------------------------------------------------
//! Save the open world (and its terrain).
class BB_Save : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		if (!we)
		{
			resp.Result = "ERROR: World Editor module not available";
			return resp;
		}
		// Save() writes the world only; terrain the road generators reshaped stays
		// unsaved and the editor asks about it (a modal box) when the world closes.
		// File > Force Save All writes both.
		if (we.ExecuteAction({"File", "Force Save All"}))
			resp.Result = "OK: saved (world and terrain)";
		else if (we.Save())
			resp.Result = "OK: saved (world only; Force Save All was not available)";
		else
			resp.Result = "ERROR: save failed";
		return resp;
	}
}

//------------------------------------------------------------------------------
//! Re-seat imported objects on the terrain as it is now (after road generators
//! have finished reshaping it) and fill in missing sky/ocean settings.
class BB_Settle : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		BB_FeatureImporter features = new BB_FeatureImporter(api);
		features.SettleObjects();
		features.ApplyEnvironment();
		resp.Result = features.GetReport();
		return resp;
	}
}
//------------------------------------------------------------------------------
//! Build the open world's shore map (the menu's "Build shore map"): the distance
//! to the shore the breakers run along. It is written beside the world
//! (<world>.smd, <world>_SMD.conf, .Shore) and has to be built again when the
//! coast changes. The world must be saved first.
class BB_BuildShoreMap : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		BaseWorld world = api.GetWorld();
		if (!world || !world.IsOcean())
		{
			resp.Result = "shore map: the world has no ocean (skipped)";
			return resp;
		}
		api.BuildShoreMap();
		resp.Result = "shore map: build asked for";
		return resp;
	}
}

//------------------------------------------------------------------------------
class BB_OceanProbeRequest : JsonApiStruct
{
	string Grid;        // "x0 z0 step count" in map metres (a string: whole numbers do not parse into floats)

	void BB_OceanProbeRequest()
	{
		RegV("Grid");
	}
}

//! Wave heights right now on a square grid of open sea: a line
//! "ticks_ms world_ms", then one line per row from south to north, each from
//! west to east, in mm. Measure-OceanDirection.ps1 calls it again and again to
//! find out which way the swell runs.
class BB_OceanProbe : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_OceanProbeRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_OceanProbeRequest req = BB_OceanProbeRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		BaseWorld world = api.GetWorld();
		if (!world || !world.IsOcean())
		{
			resp.Result = "ERROR: the world has no ocean";
			return resp;
		}
		array<string> tok = {};
		req.Grid.Split(" ", tok, true);
		if (tok.Count() != 4)
		{
			resp.Result = "ERROR: Grid must be \"x0 z0 step count\", got \"" + req.Grid + "\"";
			return resp;
		}
		float x0 = tok[0].ToFloat();
		float z0 = tok[1].ToFloat();
		float step = tok[2].ToFloat();
		int count = tok[3].ToInt();
		string s = string.Format("%1 %2\n", System.GetTickCount(), world.GetWorldTime());
		for (int r = 0; r < count; r++)
		{
			string row = "";
			for (int c = 0; c < count; c++)
			{
				int mm = Math.Round(world.GetOceanHeight(x0 + c * step, z0 + r * step) * 1000);
				row += mm.ToString() + " ";
			}
			s += row + "\n";
		}
		resp.Result = s;
		return resp;
	}
}

//------------------------------------------------------------------------------
//! List the open world's entities that are not Biome Brain imports:
//! name, class, prefab, position.
class BB_ListEntities : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "no World Editor API (open a world)";
			return resp;
		}
		string s;
		for (int i = 0; i < api.GetEditorEntityCount(); i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			if (!src || src.GetName().StartsWith("BB_Obj_") || src.GetName().StartsWith("BB_Road"))
				continue;
			string prefab;
			BaseContainer anc = src.GetAncestor();
			if (anc)
				prefab = anc.GetResourceName();
			vector pos;
			src.Get("coords", pos);
			s += string.Format("%1 | %2 | %3 | %4 | parent=%5\n", src.GetName(), src.GetClassName(), prefab, pos, src.GetParent() != null);
		}
		resp.Result = s;
		return resp;
	}
}
//------------------------------------------------------------------------------
//! Select every top-level entity except the world and terrain (and Biome
//! Brain's own imports), so they can be copied as text from the editor.
class BB_SelectEnvironment : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api = we.GetApi();
		api.ClearEntitySelection();
		int n;
		for (int i = 0; i < api.GetEditorEntityCount(); i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			if (!src || src.GetParent() || src.GetName().StartsWith("BB_"))
				continue;
			string cls = src.GetClassName();
			if (cls == "GenericWorldEntity" || cls == "GenericTerrainEntity")
				continue;
			api.AddToEntitySelection(src);
			n++;
		}
		api.UpdateSelectionGui();
		resp.Result = string.Format("selected %1", n);
		return resp;
	}
}
//------------------------------------------------------------------------------
//! Remove the environment entities (light, post-process, fog, managers,
//! ambient sound, forest sync) so the import can add them again.
class BB_ResetEnvironment : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_EmptyRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api = we.GetApi();
		array<IEntitySource> doomed = {};
		array<string> keys = {"GenericWorldLightEntity", "GenericWorldPPEffect", "GenericWorldFogEntity", "SCR_CameraManager", "TimeAndWeatherManager", "AmbientSounds", "ForestSyncManager"};
		for (int i = 0; i < api.GetEditorEntityCount(); i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			if (!src || src.GetParent())
				continue;
			string id = src.GetClassName();
			BaseContainer anc = src.GetAncestor();
			if (anc)
				id += " " + anc.GetResourceName();
			foreach (string k : keys)
			{
				if (id.Contains(k))
				{
					doomed.Insert(src);
					break;
				}
			}
		}
		api.BeginEntityAction("Biome Brain reset environment");
		if (doomed.Count() > 0)
			api.DeleteEntities(doomed);
		api.EndEntityAction("Biome Brain reset environment");
		resp.Result = string.Format("removed %1", doomed.Count());
		return resp;
	}
}
//------------------------------------------------------------------------------
class BB_CameraRequest : JsonApiStruct
{
	float X, Y, Z;          // camera position, world metres
	float TX, TY, TZ;       // point to look at

	void BB_CameraRequest()
	{
		RegV("X"); RegV("Y"); RegV("Z");
		RegV("TX"); RegV("TY"); RegV("TZ");
	}
}

//! Move the World Editor camera to X,Y,Z looking at TX,TY,TZ.
class BB_Camera : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_CameraRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_CameraRequest req = BB_CameraRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api = we.GetApi();
		vector pos = Vector(req.X, req.Y, req.Z);
		vector look = Vector(req.TX, req.TY, req.TZ) - pos;
		look.Normalize();
		api.SetCamera(pos, look);
		resp.Result = string.Format("camera at %1 looking %2", pos, look);
		return resp;
	}
}
//------------------------------------------------------------------------------
class BB_PreviewRequest : JsonApiStruct
{
	string Prefabs;         // ';'-separated prefab resource names
	float X, Z;             // where the row starts (world metres)
	float Spacing = 8;      // metres between them, along +X
	bool Clear = true;      // remove the previous preview row first

	void BB_PreviewRequest()
	{
		RegV("Prefabs"); RegV("X"); RegV("Z"); RegV("Spacing"); RegV("Clear");
	}
}

//! Place a row of prefabs on the ground (named BB_Preview_<i>) to compare
//! candidate trees, bushes and rocks, and report each one's size (bounding box
//! width x depth x height, metres). Prefabs "" with Clear removes the row.
class BB_Preview : NetApiHandler
{
	override JsonApiStruct GetRequest() { return new BB_PreviewRequest(); }

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_PreviewRequest req = BB_PreviewRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api = we.GetApi();
		string s;
		api.BeginEntityAction("Biome Brain preview");
		if (req.Clear)
		{
			array<IEntitySource> doomed = {};
			for (int i = 0; i < api.GetEditorEntityCount(); i++)
			{
				IEntitySource src = api.GetEditorEntity(i);
				if (src && src.GetName().StartsWith("BB_Preview_"))
					doomed.Insert(src);
			}
			if (doomed.Count() > 0)
				api.DeleteEntities(doomed);
			s += string.Format("removed %1\n", doomed.Count());
		}
		array<string> names = {};
		req.Prefabs.Split(";", names, true);
		for (int k = 0; k < names.Count(); k++)
		{
			float x = req.X + k * req.Spacing;
			vector pos = Vector(x, api.GetTerrainSurfaceY(x, req.Z), req.Z);
			IEntitySource e = api.CreateEntity(names[k], "BB_Preview_" + k.ToString(), api.GetCurrentEntityLayerId(), null, pos, vector.Zero);
			if (!e)
			{
				s += string.Format("%1 | could not create\n", names[k]);
				continue;
			}
			vector mins, maxs;
			IEntity ent = api.SourceToEntity(e);
			if (ent)
			{
				// terrain-relative prefabs add the ground to the stored Y: store
				// whatever puts the origin on the ground (as SettleObjects does)
				float base = ent.GetOrigin()[1] - pos[1];
				if (Math.AbsFloat(base) > 0.01)
				{
					api.SetVariableValue(e, null, "coords", string.Format("%1 %2 %3", pos[0], pos[1] - base, pos[2]));
					ent = api.SourceToEntity(e);
				}
				ent.GetWorldBounds(mins, maxs);
			}
			s += string.Format("%1 | x=%2 | %3 x %4 x %5 m\n", names[k], x,
				Math.Round((maxs[0] - mins[0]) * 10) / 10, Math.Round((maxs[2] - mins[2]) * 10) / 10,
				Math.Round((maxs[1] - mins[1]) * 10) / 10);
		}
		api.EndEntityAction("Biome Brain preview");
		resp.Result = s;
		return resp;
	}
}
//------------------------------------------------------------------------------
class BB_ProbeRequest : JsonApiStruct
{
	float X, Z;
	void BB_ProbeRequest() { RegV("X"); RegV("Z"); }
}

//! Ground height at X,Z, and the nearest Biome Brain object there: its stored
//! coords, its world position as the engine has it, and its parent.
class BB_Probe : NetApiHandler
{
	override JsonApiStruct GetRequest() { return new BB_ProbeRequest(); }

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_ProbeRequest req = BB_ProbeRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api = we.GetApi();
		string s = string.Format("ground(api)=%1\n", api.GetTerrainSurfaceY(req.X, req.Z));
		BaseWorld world = api.GetWorld();
		if (world)
			s += string.Format("ground(world)=%1\n", world.GetSurfaceY(req.X, req.Z));
		IEntitySource best;
		float bestD = 1e9;
		for (int i = 0; i < api.GetEditorEntityCount(); i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			if (!src || !src.GetName().StartsWith("BB_Obj_"))
				continue;
			vector p;
			src.Get("coords", p);
			float d = (p[0] - req.X) * (p[0] - req.X) + (p[2] - req.Z) * (p[2] - req.Z);
			if (d < bestD)
			{
				bestD = d;
				best = src;
			}
		}
		if (best)
		{
			vector c;
			best.Get("coords", c);
			IEntity ent = api.SourceToEntity(best);
			vector wp;
			if (ent)
				wp = ent.GetOrigin();
			s += string.Format("%1 coords=%2 entityOrigin=%3 parent=%4 layer=%5\n", best.GetName(), c, wp, best.GetParent() != null, best.GetLayerID());
		}
		resp.Result = s;
		return resp;
	}
}
//------------------------------------------------------------------------------
class BB_OrientRequest : JsonApiStruct
{
	string Prefix = "BB_Obj_fences_";
	int Max = 12;
	void BB_OrientRequest() { RegV("Prefix"); RegV("Max"); }
}

//! For imported objects: the stored yaw, and the world bearing (clockwise from
//! north) of the model's longest horizontal axis, to find a prefab's yaw offset;
//! then its prefab, its place and how far the model reaches from its pivot along
//! its own X and Z (a piece laid from its start reaches from 0 to its length).
class BB_Orient : NetApiHandler
{
	override JsonApiStruct GetRequest() { return new BB_OrientRequest(); }

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_OrientRequest req = BB_OrientRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api = we.GetApi();
		string s;
		int n;
		for (int i = 0; i < api.GetEditorEntityCount() && n < req.Max; i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			if (!src || !src.GetName().StartsWith(req.Prefix))
				continue;
			IEntity ent = api.SourceToEntity(src);
			if (!ent)
				continue;
			vector mins, maxs;
			ent.GetBounds(mins, maxs);
			vector m[4];
			ent.GetTransform(m);
			bool alongX = (maxs[0] - mins[0]) >= (maxs[2] - mins[2]);
			vector axis = m[2];
			if (alongX)
				axis = m[0];
			float bearing = Math.Atan2(axis[0], axis[2]) * Math.RAD2DEG;
			vector ang;
			src.Get("angles", ang);
			s += string.Format("%1 storedYaw=%2 longAxis=%3 size=%4 x %5 worldBearing=%6", src.GetName(), ang[1], alongX, maxs[0] - mins[0], maxs[2] - mins[2], bearing);
			string prefab;
			BaseContainer anc = src.GetAncestor();
			if (anc)
				prefab = anc.GetResourceName();
			s += string.Format(" x=%1..%2 z=%3..%4 at=%5 %6 prefab=%7\n", mins[0], maxs[0], mins[2], maxs[2], m[3][0], m[3][2], prefab);
			n++;
		}
		resp.Result = s;
		return resp;
	}
}
