"""Town trees at the road's edge (roadtrees.py)."""
import os

import numpy as np

from biome_brain import roadtrees as R
import test_towngreen as TT


def _layer(path, roads):
    with open(path, "w") as f:
        for k, (head, pts) in enumerate(roads):
            f.write(f"SplineShapeEntity Road_{k} {{ // {head}\n coords {pts[0][0]} 0 {pts[0][1]}\n"
                    " Points {\n")
            for x, z in pts:
                f.write(f"  ShapePoint {{\n   Position {x - pts[0][0]} 0 {z - pts[0][1]}\n  }}\n")
            f.write(" }\n}\n")


def _roads(tmp_path, *roads, rails=()):
    os.makedirs(tmp_path / "objects", exist_ok=True)
    _layer(tmp_path / "roads.layer", roads)
    with open(tmp_path / "objects" / "guardrails.csv", "w") as f:
        for x, z in rails:
            f.write(f'"rail" {x} 0 {z} 0 0 0 1\n')
    return R.town_roads(str(tmp_path))


STREET = "residential | prefab: RG_Road_Asphalt_E_01_Narrow | width: 6 | fq: x"
HIGHWAY = "primary | prefab: RG_Road_Asphalt_E_01 | width: 10 | fq: x"
WALK = "footway | prefab: RG_TrailDirt_01 | fq: x"
OCEAN = "secondary | prefab: RG_Road_Asphalt_E_01 | width: 8 | fq: x"


def test_a_trunk_by_the_asphalt_stays_and_one_over_it_moves_to_the_edge(tmp_path):
    roads = _roads(tmp_path, (STREET, [(0, 50), (100, 50)]))
    edge = 6 * 0.885 / 2 + R.TRUNK_CLEAR_M                     # 3.16 m off the centreline
    x, z, moved, on = R.to_road_edge(roads, [20, 40, 60, 80], [53.2, 51.0, 49.5, 70.0])
    assert moved.tolist() == [False, True, True, False] and not on.any()
    assert z[0] == 53.2 and abs(z[1] - 50 - edge) < 0.05 and abs(50 - z[2] - edge) < 0.05
    assert np.allclose(x, [20, 40, 60, 80])                    # straight to its own side


def test_no_trunk_moves_onto_another_road_or_off_a_highway(tmp_path):
    roads = _roads(tmp_path, (STREET, [(0, 50), (100, 50)]), (STREET, [(0, 55), (100, 55)]),
                   (HIGHWAY, [(0, 150), (100, 150)]))
    # between two streets 5 m apart there is no room: to the outer side
    x, z, moved, on = R.to_road_edge(roads, [50, 50], [50.3, 150.5])
    assert z[0] < 47 and moved.tolist() == [True, False]
    assert on.tolist() == [False, True]                        # over the highway: none


def test_a_divided_streets_median_keeps_its_trees(tmp_path):
    """Ocean Avenue: 11.2 m between the carriageways' centrelines."""
    roads = _roads(tmp_path, (OCEAN, [(0, 50), (100, 50)]), (OCEAN, [(100, 61.2), (0, 61.2)]))
    x, z, moved, on = R.to_road_edge(roads, [10, 50, 80], [55.6, 53.5, 59.0])
    assert not on.any() and moved.tolist() == [False, True, True]
    assert ((z > 54) & (z < 57.2)).all()


def test_trunks_keep_out_of_guard_rails_and_off_through_roads(tmp_path):
    roads = _roads(tmp_path, (HIGHWAY, [(0, 50), (100, 50)]), (OCEAN, [(0, 150), (100, 150)]),
                   rails=[(50, 154.3)])
    x, z, moved, on = R.to_road_edge(roads, [50, 50, 90], [55.0, 154.2, 154.2])
    assert z[0] - 50 >= 10 * 0.885 / 2 + R.RAIL_CLEAR_M        # any highway
    assert z[1] - 150 >= 8 * 0.885 / 2 + R.RAIL_CLEAR_M        # beside a rail
    assert z[2] == 154.2                                       # the same street without one


def test_a_footway_is_walked_past_a_trunk(tmp_path):
    roads = _roads(tmp_path, (WALK, [(0, 50), (100, 50)]))
    _x, z, moved, _on = R.to_road_edge(roads, [10, 30], [50.1, 50.7])
    assert moved.tolist() == [True, False] and abs(z[0] - 50) >= R.FOOT_CLEAR_M


def test_the_build_moves_town_trunks_only(tmp_path):
    """In the bundle step: a town crown over a street becomes a tree at its
    edge; outside the town mask the painted bed keeps trees off as before."""
    bundle, chm = TT._town_bundle(tmp_path)
    rows = TT._tree_rows(bundle)
    x0, z0, x1, z1 = TT.TOWN_BOX
    town = [r for r in rows if x0 + 8 < r[1] < x1 - 8 and z0 + 8 < r[2] < z1 - 8]
    wild = [r for r in rows if not (x0 - 8 < r[1] < x1 + 8 and z0 - 8 < r[2] < z1 + 8)]
    assert town and wild
    a, b = town[0], wild[0]
    _layer(os.path.join(bundle, "roads.layer"),
           [(STREET, [(a[1] - 4, a[2] + 1), (a[1] + 4, a[2] + 1)]),
            (STREET, [(b[1] - 4, b[2] + 1), (b[1] + 4, b[2] + 1)])])
    TT.ST._build(bundle, chm, scattered=300.0)
    after = TT._tree_rows(bundle)

    def near(t, r=3.5):
        return [q for q in after if np.hypot(q[1] - t[1], q[2] - t[2]) < r]
    assert near(a) and all(abs(q[2] - (a[2] + 1)) > 3.1 for q in near(a))
    assert not near(b, 2.0)
