# Road sources: what each one knows

Checked on 15 December 2026 with small queries on two areas: the 20 km Point Sur
map (438 OSM ways a car can use) and 4 km of Carmel (1,343 ways in the frozen
snapshot of 14 December).

**One line per road: OSM.** The other sources do not bring a second line for a
road OSM has. They may only fill in what OSM does not say. `roadsurface.py` puts
them in this order and writes the one it used into `roads_reference.csv`
(`surface_from`): the road file's own tags, a tags file, OSM's tags by way id,
Overture, the neighbours of the same name, the class.

| Source | What it has | Against OSM's own tags | Lines | Date, licence | Verdict |
|---|---|---|---|---|---|
| OSM tags (Overpass, OSM API) | surface, tracktype, width, lanes, lane_markings | the reference | the backbone | live, ODbL | **used**. 20 km map: 3 API requests, 300 kB. The API stops at 10 requests (2,000 ways) a map |
| Overture Maps, segments | `road_surface` (paved, unpaved, dirt, gravel, ...), copied from OSM, with the OSM way ids. No lanes or lane markings, hardly any width | Point Sur: right on 81 of the 84 ways where both say something (3 `tracktype=grade2` called paved), silent on 18. Carmel: copies the surface of most streets, silent on about one in five | OSM's, cut at junctions | monthly (2026-11-18 used), ODbL | **used** for ways the lookup did not reach: one query of 30 s, however big the city. It adds nothing where OSM was asked |
| Monterey County, Road_Centerline | `SURFACE` Paved / Unpaved, filled on 19 of 48 lines (Point Sur) and 389 of 889 (Carmel) | right on all 29 (5 unpaved, 24 paved) and all 205 | median 1.4 m from OSM | last edit January 2023, "as is", no open licence named | not used: one county, and it changes no road there. Good as a check |
| Forest Service, RoadBasic | surface type, lanes | right on all 4 ways | median 5 m from OSM | live, US public domain | not used: 3 roads on the map, all tagged in OSM. Worth another look for a map inside a National Forest |
| HPMS 2025 (US DOT, from Caltrans) | pavement type, lanes | paved on all 9 and 43 ways with a value | median 2 m from OSM | yearly, US public domain | not used: pavement type only on the main roads, which are paved anyway |
| TIGER (Census) | class only (`S1500`: 4WD trail), no surface | the class does not tell: 11 of OSM's 13 dirt roads are `S1400`, the class of a city street | median 3.3 m from OSM, 10% over 18 m | yearly, US public domain | not used beside OSM (`sources.roads.source: tiger` stays for maps without OSM) |
| USGS National Map, transportation | class only | as TIGER | TIGER's and the Forest Service's lines | October 2026, US public domain | not used: the same data again |

## Roads OSM does not have

TIGER has 65 km of lines on the 20 km map with no OSM road or trail within 25 m.
Most of them are not there (any more):

- A road cut into a slope leaves a level strip in the lidar. On ground steeper
  than 20% the OSM roads lie on such a strip for 76% of their length, the TIGER
  lines OSM also has for 64%, the TIGER-only lines for 13%. The same lines moved
  to a random place: 8%.
- Where both have the road, OSM is the nearer to the lidar's strip: 84% of it
  within 2 m, TIGER 68%.

So no road is added from TIGER. If that is ever wanted, the lidar strip is the
test to pass, road by road.
