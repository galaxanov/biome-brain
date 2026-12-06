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

	void BB_ImportRequest()
	{
		RegV("BundleDir");
		RegV("Heights");
		RegV("Roads");
		RegV("Objects");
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
		resp.Result = plugin.RunHeadless(req.BundleDir, req.Heights, req.Roads, req.Objects);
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
		if (we.Save())
			resp.Result = "OK: saved";
		else
			resp.Result = "ERROR: save failed";
		return resp;
	}
}
