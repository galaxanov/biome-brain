// Biome Brain fast-loop NET API endpoints (enfusion/tools/Update-Objects.ps1).
// Kept in their own file so the import plugin and BB_NetApi.c stay as they are.

//------------------------------------------------------------------------------
class BB_ImportObjectsRequest : JsonApiStruct
{
	string BundleDir;   // the bundle copy inside the addon (source/<bundle>)

	void BB_ImportObjectsRequest()
	{
		RegV("BundleDir");
	}
}

//! Re-import only the object lists (<BundleDir>/objects/*.csv) into the open
//! world: every BB_Obj_ entity is deleted, the CSV rows are placed again and
//! settled on the terrain as it is. Roads, rivers, forest areas, heights,
//! ground paint and the environment are left alone (BB_Import with
//! Vegetation false would clear the forest areas, so it is not used here).
class BB_ImportObjects : NetApiHandler
{
	override JsonApiStruct GetRequest()
	{
		return new BB_ImportObjectsRequest();
	}

	override JsonApiStruct GetResponse(JsonApiStruct request)
	{
		BB_ImportObjectsRequest req = BB_ImportObjectsRequest.Cast(request);
		BB_TextResponse resp = new BB_TextResponse();
		WorldEditor we = Workbench.GetModule(WorldEditor);
		WorldEditorAPI api;
		if (we)
			api = we.GetApi();
		if (!api)
		{
			resp.Result = "ERROR: no World Editor API (open a world)";
			return resp;
		}
		if (api.GetTerrainResolutionX(0) <= 0)
		{
			resp.Result = "ERROR: the open world has no terrain";
			return resp;
		}
		string dir = req.BundleDir.Trim();
		dir.Replace("\\", "/");
		if (dir.Length() > 0 && dir.Substring(dir.Length() - 1, 1) == "/")
			dir = dir.Substring(0, dir.Length() - 1);
		if (dir.IsEmpty() || !FileIO.FileExists(dir + "/objects/prefab_mapping.json"))
		{
			resp.Result = "ERROR: no objects/prefab_mapping.json in '" + dir + "'";
			return resp;
		}
		BB_FeatureImporter features = new BB_FeatureImporter(api);
		features.ImportObjects(dir + "/objects", api.GetCurrentEntityLayerId());
		features.SettleObjects();
		resp.Result = "OK: " + features.GetReport();
		return resp;
	}
}

//------------------------------------------------------------------------------
//! Number of open-world entities per Biome Brain prefix (BB_Road_, BB_River_,
//! BB_Veg_, BB_Obj_) and of the rest: a quick check before and after an update.
class BB_CountImport : NetApiHandler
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
			resp.Result = "ERROR: no World Editor API (open a world)";
			return resp;
		}
		int roads = 0, rivers = 0, veg = 0, obj = 0, other = 0;
		int n = api.GetEditorEntityCount();
		for (int i = 0; i < n; i++)
		{
			IEntitySource src = api.GetEditorEntity(i);
			if (!src)
				continue;
			string name = src.GetName();
			if (name.StartsWith("BB_Road_"))
				roads++;
			else if (name.StartsWith("BB_River_"))
				rivers++;
			else if (name.StartsWith("BB_Veg_"))
				veg++;
			else if (name.StartsWith("BB_Obj_"))
				obj++;
			else
				other++;
		}
		resp.Result = string.Format("OK: roads=%1 rivers=%2 veg=%3 obj=%4 other=%5", roads, rivers, veg, obj, other);
		return resp;
	}
}
