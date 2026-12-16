// Biome Brain: how every object is set on the ground. One rule for all kinds,
// the same as src/biome_brain/grounding.py (the words there explain it; a test
// runs the part between the <math> marks against the Python).
//
// The places where a model touches the ground come from BB_ModelFeet.c (read
// from the game's meshes). A model that is not in it gets them from its box.

class BB_SeatModel : Managed
{
	string m_sKind;
	float m_fHeight;                 // over the pivot
	float m_fFrom;                   // where a piece or a log starts and ends
	float m_fTo;
	float m_fRise;                   // a fence piece made for a slope: its own rise per metre
	ref array<float> m_aFeet = {};   // x z y x z y ...
	ref array<float> m_aDoors = {};  // x z sill x z sill ...: where one stands before a door
}

class BB_Seat
{
	// <math>
	static const float TOLERANCE_M = 0.1;
	static const float WARN_M = 0.25;
	static const float BRUSH_LEAN_DEG = 40;
	static const float BURY_M = 0.3;
	static const float BURY_MOST_M = 1.2;
	static const float BURIED_SHARE = 0.2;
	static const float DOOR_UP_M = 0.45;
	static const float DOOR_IN_M = 0.25;

	// what Place and Measure find
	float m_fY;            // height of the pivot
	vector m_vRight;       // the model's axes
	vector m_vUp;
	vector m_vFwd;
	float m_fGap;          // the worst foot is this far over the ground (under 0: all are in it)
	bool m_bBuried;        // nearly nothing shows, or a house stands deep in the hill

	protected string m_sLean;        // how a kind leans: "", "x", "z", "plane"
	protected float m_fMost;         // degrees at most
	protected float m_fSink;         // goes down at most this share of its height...
	protected float m_fSinkM;        // ...and this many metres

	protected void Set(string lean, float most, float sink, float sinkM)
	{
		m_sLean = lean;
		m_fMost = most;
		m_fSink = sink;
		m_fSinkM = sinkM;
	}

	protected void Policy(string kind)
	{
		if (kind == "building")
			Set("", 0, 1, 6);
		else if (kind == "piece")
			Set("x", 40, 0.5, 0.6);
		else if (kind == "fence")
			Set("x", 25, 0.5, 0.6);
		else if (kind == "pole")
			Set("", 0, 0.2, 1);
		else if (kind == "tree")
			Set("", 0, 0.12, 1.2);
		else if (kind == "bush")
			Set("plane", 20, 0.35, 1);
		else if (kind == "mat")
			Set("plane", 35, 0.35, 0.5);
		else if (kind == "log")
			Set("z", 35, 0.5, 0.6);
		else if (kind == "stump")
			Set("plane", 25, 0.6, 0.8);
		else if (kind == "rock")
			Set("", 0, 0.75, 3);
		else if (kind == "own")
			Set("", 0, 0, 0);
		else
			Set("plane", 15, 0.35, 0.5);
	}

	//! The axes of a model with this yaw whose ground line rises a per metre
	//! along its X and b along its Z. The yaw stays what it was.
	void Axes(float yaw, float a, float b)
	{
		float t = yaw * Math.DEG2RAD;
		float s = Math.Sin(t);
		float c = Math.Cos(t);
		float nx = -a * c - b * s;
		float nz = a * s - b * c;
		float nl = Math.Sqrt(nx * nx + 1 + nz * nz);
		m_vUp = Vector(nx / nl, 1 / nl, nz / nl);
		float fl = Math.Sqrt(1 + b * b);
		m_vFwd = Vector(s / fl, b / fl, c / fl);
		m_vRight = Vector(m_vUp[1] * m_vFwd[2] - m_vUp[2] * m_vFwd[1], m_vUp[2] * m_vFwd[0] - m_vUp[0] * m_vFwd[2], m_vUp[0] * m_vFwd[1] - m_vUp[1] * m_vFwd[0]);
	}

	//! A model point (metres at scale 1) as an offset from the pivot.
	protected vector Off(float px, float pz, float py, float scale)
	{
		float x = (m_vRight[0] * px + m_vUp[0] * py + m_vFwd[0] * pz) * scale;
		float y = (m_vRight[1] * px + m_vUp[1] * py + m_vFwd[1] * pz) * scale;
		float z = (m_vRight[2] * px + m_vUp[2] * py + m_vFwd[2] * pz) * scale;
		return Vector(x, y, z);
	}

	//! Ground under a model point.
	protected float Under(float x, float z, float px, float pz, float scale)
	{
		vector o = Off(px, pz, 0, scale);
		return Ground(x + o[0], z + o[2]);
	}

	//! Where the rule puts an object of this model: m_fY and the axes.
	//! hand: placed by hand, the pivot stays on the ground. sink: a generated
	//! row's own depth in the ground, the least it goes down.
	void Place(notnull BB_SeatModel m, float x, float z, float yaw, float scale, bool hand, float sink)
	{
		Policy(m.m_sKind);
		// closed brush: its sink brings it down to the height the lidar saw, and
		// its wide mounds lie on the slope
		if (sink > 0 && (m.m_sKind == "bush" || m.m_sKind == "mat"))
			m_fMost = BRUSH_LEAN_DEG;
		Axes(yaw, 0, 0);
		float a = 0;
		float b = 0;
		if (m_sLean == "x")
		{
			a = (Under(x, z, m.m_fTo, 0, scale) - Under(x, z, m.m_fFrom, 0, scale)) / ((m.m_fTo - m.m_fFrom) * scale);
			a = (a - m.m_fRise) / (1 + a * m.m_fRise);
		}
		else if (m_sLean == "z")
			b = (Under(x, z, 0, m.m_fTo, scale) - Under(x, z, 0, m.m_fFrom, scale)) / ((m.m_fTo - m.m_fFrom) * scale);
		else if (m_sLean == "plane")
		{
			float hx = 0.2;
			float hz = 0.2;
			for (int i = 0; i + 2 < m.m_aFeet.Count(); i += 3)
			{
				hx = Math.Max(hx, Math.AbsFloat(m.m_aFeet[i]));
				hz = Math.Max(hz, Math.AbsFloat(m.m_aFeet[i + 1]));
			}
			a = (Under(x, z, hx, 0, scale) - Under(x, z, -hx, 0, scale)) / (2 * hx * scale);
			b = (Under(x, z, 0, hz, scale) - Under(x, z, 0, -hz, scale)) / (2 * hz * scale);
		}
		float much = Math.Sqrt(a * a + b * b);
		float most = Math.Tan(m_fMost * Math.DEG2RAD);
		if (much > most)
		{
			a = a * most / much;
			b = b * most / much;
		}
		if (a != 0 || b != 0)
			Axes(yaw, a, b);

		float level = Ground(x, z);
		float need = 1000000;            // with the pivot here no foot hangs
		float sum = 0;
		float high = -1000000;
		int n = 0;
		for (int j = 0; j + 2 < m.m_aFeet.Count(); j += 3)
		{
			vector o = Off(m.m_aFeet[j], m.m_aFeet[j + 1], m.m_aFeet[j + 2], scale);
			float g = Ground(x + o[0], z + o[2]);
			need = Math.Min(need, g - o[1]);
			high = Math.Max(high, g);
			sum += g;
			n++;
		}
		if (n == 0)
			need = level;
		else if (m.m_sKind == "building" && !hand)
			level = Math.Max(sum / n, high - BURY_M);
		else if (m_sLean == "x" || m_sLean == "z")
		{
			// the line from end to end, at the pivot
			vector e;
			if (m_sLean == "x")
				e = Off(m.m_fFrom, 0, 0, scale);
			else
				e = Off(0, m.m_fFrom, 0, scale);
			level = Ground(x + e[0], z + e[2]) - e[1];
		}
		float down = Math.Max(Math.Min(m_fSink * m.m_fHeight * scale, m_fSinkM) - sink, 0);
		level = level - sink;
		m_fY = Math.Max(Math.Min(level, need), level - down);
		if (m.m_sKind == "building" && !hand)
			OpenDoor(m, x, z, scale);
	}

	//! A building goes down to where its first outside door can be used.
	protected void OpenDoor(notnull BB_SeatModel m, float x, float z, float scale)
	{
		float best = -1000000;
		for (int i = 0; i + 2 < m.m_aDoors.Count(); i += 3)
		{
			vector o = Off(m.m_aDoors[i], m.m_aDoors[i + 1], m.m_aDoors[i + 2], scale);
			float g = Ground(x + o[0], z + o[2]);
			float at = Math.Min(g + DOOR_UP_M, m_fY);
			if (at >= g - o[1] - DOOR_IN_M && at >= m_fY - (BURY_MOST_M - BURY_M))
				best = Math.Max(best, at);
		}
		if (best > -1000000)
			m_fY = best;
	}

	//! The gap and the bury of an object as it stands (m_fY and the axes).
	void Measure(notnull BB_SeatModel m, float x, float z, float scale)
	{
		m_fGap = -1000000;
		float bury = -1000000;
		for (int i = 0; i + 2 < m.m_aFeet.Count(); i += 3)
		{
			vector o = Off(m.m_aFeet[i], m.m_aFeet[i + 1], m.m_aFeet[i + 2], scale);
			vector line = Off(m.m_aFeet[i], m.m_aFeet[i + 1], 0, scale);
			float g = Ground(x + o[0], z + o[2]);
			m_fGap = Math.Max(m_fGap, m_fY + o[1] - g);
			bury = Math.Max(bury, g - m_fY - line[1]);
		}
		if (m.m_sKind == "building")
			m_bBuried = bury > BURY_MOST_M + 0.05;
		else
			m_bBuried = m_fY + m.m_fHeight * scale * m_vUp[1] - Ground(x, z) < BURIED_SHARE * m.m_fHeight * scale;
	}
	// </math>

	protected WorldEditorAPI m_API;
	protected static ref map<string, string> s_mText;
	protected static ref map<string, ref BB_SeatModel> s_mModel;
	ref map<string, int> m_mUnknown = new map<string, int>();   // models seated by their box

	void BB_Seat(WorldEditorAPI api)
	{
		m_API = api;
		s_mText = new map<string, string>();
		BB_ModelFeet.Fill(s_mText);
		s_mModel = new map<string, ref BB_SeatModel>();
	}

	float m_fMapSize;                // metres, set by BB_Features: for feet beyond the map's edge

	protected float Ground(float x, float z)
	{
		float y;
		if (m_API.TryGetTerrainSurfaceY(x, z, y))
			return y;
		// off the map: the height of its edge, as offline (grounding.sampler)
		if (m_fMapSize > 1 && m_API.TryGetTerrainSurfaceY(Math.Clamp(x, 0.05, m_fMapSize - 0.05), Math.Clamp(z, 0.05, m_fMapSize - 0.05), y))
			return y;
		return 0;
	}

	//------------------------------------------------------------------------
	//! The feet of a prefab from the table, null when it is not in it.
	BB_SeatModel Known(string prefab)
	{
		if (prefab.Length() < 18 || !prefab.StartsWith("{"))
			return null;
		string guid = prefab.Substring(1, 16);
		BB_SeatModel m;
		if (s_mModel.Find(guid, m))
			return m;
		string text;
		if (!s_mText.Find(guid, text))
			return null;
		array<string> tok = {};
		text.Split(" ", tok, true);
		m = new BB_SeatModel();
		m.m_sKind = tok[0];
		m.m_fHeight = tok[1].ToFloat();
		m.m_fFrom = tok[2].ToFloat();
		m.m_fTo = tok[3].ToFloat();
		int feetAt = 4;
		if (m.m_sKind == "fence")
		{
			m.m_fRise = tok[4].ToFloat();
			feetAt = 5;
		}
		int doorsAt = feetAt + 1 + 3 * tok[feetAt].ToInt();
		for (int i = feetAt + 1; i < tok.Count(); i++)
		{
			if (i < doorsAt)
				m.m_aFeet.Insert(tok[i].ToFloat());
			else
				m.m_aDoors.Insert(tok[i].ToFloat());
		}
		s_mModel.Set(guid, m);
		return m;
	}

	//! The prefab an entity was made from.
	static string PrefabOf(IEntitySource src)
	{
		BaseContainer from = src.GetAncestor();
		if (!from)
			return "";
		return from.GetResourceName();
	}

	//! The feet of an entity's model: the table's, else from its box.
	BB_SeatModel ModelOf(IEntitySource src, IEntity ent)
	{
		string prefab = PrefabOf(src);
		BB_SeatModel m = Known(prefab);
		if (m || !ent)
			return m;
		string key = "box " + prefab;
		m_mUnknown.Set(prefab, m_mUnknown.Get(prefab) + 1);
		if (!prefab.IsEmpty() && s_mModel.Find(key, m))
			return m;
		vector lo, hi;
		ent.GetBounds(lo, hi);
		m = new BB_SeatModel();
		m.m_fHeight = Math.Max(hi[1], 0.1);
		float wide = Math.Max(hi[0] - lo[0], hi[2] - lo[2]);
		float share = 0.7;                  // of the box: the corners of few models are on the ground
		float foot = Math.Min(lo[1], 0);
		m.m_sKind = "prop";
		if (prefab.Contains("/BiomeBrain/ShoreRocks/"))
			m.m_sKind = "rock";
		else if (prefab.Contains("/BiomeBrain/") || prefab.Contains("Stairs"))
			m.m_sKind = "own";              // our cave, its rocks and the footbridge stand where they are put
		else if (prefab.Contains("/Rocks/"))
			m.m_sKind = "rock";
		else if (prefab.Contains("/Vegetation/Tree"))
		{
			m.m_sKind = "tree";
			share = Math.Min(0.7, 1 / Math.Max(wide, 0.1));   // the trunk, not the crown
		}
		else if (prefab.Contains("/Vegetation/"))
			m.m_sKind = "mat";
		else if (prefab.Contains("/Structures/") && lo[1] < -0.8 && wide > 1.2)
			m.m_sKind = "building";
		else if (lo[1] < -0.2)
			m.m_sKind = "pole";
		for (int i = 0; i < 4; i++)
		{
			float fx = lo[0];
			float fz = lo[2];
			if (i == 1 || i == 2)
				fx = hi[0];
			if (i >= 2)
				fz = hi[2];
			m.m_aFeet.Insert(fx * share);
			m.m_aFeet.Insert(fz * share);
			m.m_aFeet.Insert(foot * 0.5);
		}
		if (!prefab.IsEmpty())
			s_mModel.Set(key, m);
		return m;
	}

	//------------------------------------------------------------------------
	//! The axes as the "angles" of an entity (pitch, yaw, roll), by the engine's
	//! own conversion (as the editor's align-to-ground tool does it).
	vector Angles()
	{
		vector mat[4];
		mat[0] = m_vRight;
		mat[1] = m_vUp;
		mat[2] = m_vFwd;
		mat[3] = vector.Zero;
		vector ypr = Math3D.MatrixToAngles(mat);
		return Vector(ypr[1], ypr[0], ypr[2]);
	}

	//! Take the axes of an entity as the engine really has them.
	void ReadAxes(IEntity ent)
	{
		vector mat[4];
		ent.GetTransform(mat);
		m_vRight = mat[0].Normalized();
		m_vUp = mat[1].Normalized();
		m_vFwd = mat[2].Normalized();
	}

	static float ScaleOf(IEntitySource src)
	{
		float scale;
		if (!src.Get("scale", scale) || scale <= 0)
			return 1;
		return scale;
	}

	//! One line about models that are not in the table.
	string Unknown()
	{
		if (m_mUnknown.Count() == 0)
			return "";
		int all = 0;
		string first;
		foreach (string prefab, int count : m_mUnknown)
		{
			all += count;
			if (first.Length() < 300)
				first += " " + prefab;
		}
		return string.Format("objects: %1 of %2 models not in BB_ModelFeet.c are seated by their box (scripts/measure_feet.py adds them):%3", all, m_mUnknown.Count(), first);
	}
}
