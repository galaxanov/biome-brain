# The seasons of the Big Sur coast, and the season option

What the grass, the fog, the sky, the wind and the air do in each month at
Point Sur, and how `output.season` follows it. Written 15 December 2026.
Confidence: **high** = measured near here or in several good sources,
**medium** = one good source or a nearby place, **low** = a guide book, an
estimate or a read excerpt.

## Month by month

Grass: NDVI (greenness, 0.2 = dry straw, 0.6 = lush) from Sentinel-2, medians
of 138 pure grass plots on the 20 km Point Sur map, 2022 to 2025, clear dates
only [1]. Sunny = steep and facing south (55 plots), shady = steep and facing
north (17), seaward = steep and facing west (35), near the sea = within 1 km
(45). Rain, warm days: Big Sur Station, normals 1991-2020 [2]; shore: Monterey
[3]. Fog: share of foggy days [4]. Clear: share of time clear or partly cloudy
from reanalysis, which does not see the summer sea fog: the sky above it [5].
Wind: mean at buoy 46042 [6].

| Month | All grass | Sunny | Shady | Seaward | Near the sea | Rain mm (days) | Warm day, valley / shore C | Foggy days % | Clear % | Wind m/s |
|---|---|---|---|---|---|---|---|---|---|---|
| Jan | 0.56 | 0.54 | 0.51 | 0.52 | 0.65 | 241 (11) | 16 / 16 | 11 | 51 | 5.7 |
| Feb | 0.62 | 0.60 | 0.61 | 0.62 | 0.73 | 218 (11) | 16 / 16 | 14 | 49 | 5.9 |
| Mar | 0.66 | 0.61 | 0.67 | 0.65 | 0.75 | 171 (10) | 18 / 17 | 14 | 53 | 6.4 |
| Apr | 0.66 | 0.62 | 0.70 | 0.66 | 0.73 | 75 (6) | 20 / 17 | 23 | 60 | 6.5 |
| May | 0.60 | 0.56 | 0.64 | 0.60 | 0.71 | 29 (4) | 21 / 18 | 29 | 68 | 6.4 |
| Jun | 0.34 | 0.26 | 0.34 | 0.34 | 0.50 | 5 (1) | 23 / 19 | 46 | 81 | 6.6 |
| Jul | 0.25 | 0.23 | 0.28 | 0.28 | 0.41 | 2 (0) | 24 / 20 | 54 | 90 | 5.5 |
| Aug | 0.24 | 0.22 | 0.25 | 0.25 | 0.37 | 1 (0) | 25 / 20 | 51 | 91 | 5.2 |
| Sep | 0.24 | 0.21 | 0.24 | 0.24 | 0.36 | 3 (1) | 25 / 22 | 49 | 88 | 4.6 |
| Oct | 0.23 | 0.21 | 0.23 | 0.24 | 0.37 | 48 (3) | 23 / 22 | 39 | 75 | 5.0 |
| Nov | 0.29 | 0.26 | 0.31 | 0.29 | 0.40 | 106 (7) | 19 / 18 | 17 | 60 | 5.5 |
| Dec | 0.42 | 0.39 | 0.41 | 0.40 | 0.55 | 233 (11) | 15 / 15 | 12 | 52 | 5.7 |

Confidence: grass high (measured here; the shady class has few plots), rain,
warmth and wind high, foggy days low (an unofficial 2003 guide), clear medium.

## What it adds up to

- **Green from January to May, dry from July to October** (high). The turn is
  quick: between May and June the plots fall from 0.60 to 0.34. Green starts
  again with the November and December rain. The park service at Golden Gate
  [7] and a photographer who works this coast (Mitchell [8]: greening speeds
  up in March, strongest late March and April) say the same.
- **September and October do not look greener or more golden than July and
  August** (high): 0.23 to 0.25 all four months. Indian summer differs by the
  sky, the warmth and the wind, not by the grass.
- **Indian summer is real here** (high): the shore's warmest days are in
  September and October [3], the wind is the weakest of the year [6], and
  guides agree that the fog mostly goes after early September [9]. It is not
  gone: fog days fall from about half to 39% in October (low) [4].
- **Summer fog is a thing of the shore** (high): ceilings at or under 400 m in
  40-44% of June to September hours at the coast's airports, most in early
  August, twice as often at night [10]; on the land of this steep coast under
  3 hours a day, 12 to 14 just offshore [11].
- **Offshore (north-east) wind** comes a few times in autumn and brings the
  hot, clear days (medium). How often: about 1 or 2 spells of 1 to 3 days a
  month in the dry season, from a read excerpt of the sanctuary's climate page
  (low).

## The owner's memory: gold higher up and on the dry sides, greener near the water

| Claim | Sentinel-2 here | Other sources | So |
|---|---|---|---|
| Shady (north) sides stay green longer | Yes, March to May and in June: in May the index rises with north-facing ground (t 3.2, NDVI t 5.4). From July all slopes are gold | Southern California: growth goes on about a month longer on north slopes (Hufstader); one Central Coast soil survey found no effect | True while the hills turn. High |
| Greener near the sea | Yes, in every month: NDVI 0.36 against 0.20 inland in September (t 3 to 5) | Coastal prairie bunchgrass can stay green all year in the fog belt [12] | True. High |
| More gold higher up | A little, in spring and early summer: t about 2, and partly the same thing as distance from the sea | Soil under these grasslands dries first (Potter 2014) | Weak. Medium |
| Greener beside a creek | Not measurable on 10 m pixels (t under 1.5) | Point Reyes: wet lower slopes stay active through the summer | Not shown here; not in the option. Low |
| Slopes facing the sea are greener | No effect of their own once north and the distance to the sea are counted (t 1 to 2) | - | Not shown |

On the satellite photo the maps use (four dates, see below) the same signs
show within one date, but weakly.

## The photo

`satellite_map.png` of Point Sur is ESRI World Imagery. Its public metadata
(asked 15 December 2026; the export is of 10 December, release 2026.R02, so
very likely the same pictures) gives four dates on the 20 km map: 6 May 2024
(the coast and the west), 19 June 2024 (the north edge and the south coast), 3
October 2024 (the middle) and 23 July 2025 (the east). So the green coast and
the gold inland are partly May against October. The NDVI is NAIP of 30 May and
4 June 2024.

## The choices

`output.season` in a profile, `--season` on `run`, `run-full --bundle` and
`bundle-full`, "Season of the grass" in the GUI's options, or on a finished
bundle:

```bash
biome-brain season out/point-sur-20k indian-summer
```

| Name | Months | Grass | Weather |
|---|---|---|---|
| `satellite` (default) | as photographed | the photo's own colours | the profile's `output.weather` |
| `spring` | February to April | nearly all green; sunny slopes least | `ca-coast-shoulder` |
| `early-summer` | May and June | turning: gold inland, high and on sunny slopes, green near the sea and on shady slopes | `ca-coast-shoulder` |
| `summer` (also `foggy-summer`) | July and August | gold; some green within a kilometre or so of the sea | `ca-coast-summer` |
| `indian-summer` (also `autumn`) | September and October | gold as in summer, the green by the sea a little less | `ca-coast-indian-summer` |

How it works: `src/biome_brain/season.py`. Each place gets a green index from
its height, the way its slope faces, its distance to the sea and whether it
lies in a hollow (a small term: right in sign in the dry months, not proven).
The numbers are the fit on the 138 plots above, brought to the photo's scale.
The photo's grass is moved so that its mean over about 100 m has that index;
its own pattern inside that, its brightness and its blue stay, and no pixel
goes past the golds and greens the photo itself has (pushed on, straw turns
pink). The ground
paint is then chosen from the moved map. Trees, scrub, rock, sand, roofs and
dune fields are not touched.

The weather `ca-coast-indian-summer`: about 77% of the time clear (a tenth of
the time with a warm north-east wind of 3-7 m/s, else a weak north-west one),
8% marine layer for 1 to 2.5 hours at a time, 14% cloud, under 1% rain. It
uses the game's own evening light, which is gold already: a warmer light list
turned the land cyan in the game test of 14 December 2026. **Not seen in the
game yet.**

## Sources

1. Sentinel-2 L2A, [Planetary Computer](https://planetarycomputer.microsoft.com/dataset/sentinel-2-l2a), its public statistics service (no login, no download).
2. [NOAA NCEI normals 1991-2020, Big Sur Station](https://www.ncei.noaa.gov/access/services/data/v1?dataset=normals-monthly-1991-2020&stations=USC00040790&format=csv).
3. [The same, Monterey](https://www.ncei.noaa.gov/access/services/data/v1?dataset=normals-monthly-1991-2020&stations=USC00045795&format=csv).
4. [Sunshine Guide to the Big Sur Coast, 2003](https://climates.com/USA/PDF/CA069USA.pdf) (unofficial, no method given).
5. [WeatherSpark, Big Sur](https://weatherspark.com/y/150470/Average-Weather-in-Big-Sur-California-United-States-Year-Round).
6. [NDBC buoy 46042, means](https://www.ndbc.noaa.gov/data/climatic/46042.txt).
7. [National Park Service, Golden Gate: prairies](https://www.nps.gov/goga/learn/nature/prairies.htm).
8. [G Dan Mitchell, Coastal Gully, 9 March 2024](https://gdanmitchell.com/2024/03/09/coastal-gully) (Point Sur).
9. [California Crossings, best time to visit Big Sur](https://californiacrossings.com/best-time-to-visit-big-sur/).
10. [Johnstone and Dawson 2010, PNAS](https://pmc.ncbi.nlm.nih.gov/articles/PMC2822705).
11. [Torregrosa and others 2016](https://repository.library.noaa.gov/view/noaa/25326/noaa_25326_DS1.pdf), with the [USGS fog maps](https://www.usgs.gov/news/state-news-release/new-california-fog-maps-reveal-pictures-planning).
12. [National Park Service, Point Reyes: grasses](https://www.nps.gov/pore/learn/nature/grasses.htm); [UC Davis Bodega, coastal prairie](https://marinescience.ucdavis.edu/bml/bmr/coastal-prairie-management).

Hufstader, Potter 2014 and the Point Reyes hillslope study were read as search
excerpts only. The longer climate notes are in
`docs/reviews/2026-12-08/research_big-sur-climate.md`.
