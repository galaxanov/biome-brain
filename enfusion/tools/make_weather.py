"""Writes Biome Brain's coast weather (enfusion/addon/Terrains/BiomeBrain/
WeatherPresets) from the numbers in this file.

    python enfusion/tools/make_weather.py            # rewrite the configs
    python enfusion/tools/make_weather.py --check    # exit 1 if they differ

To tune the weather: change a number under "The numbers to tune", run this,
then `Update-Atmosphere.ps1 -AddonDir ... -World ...` puts it into a built
world (no rebuild). What each state should look like and what to try when it
does not: docs/workbench-tests/ground-and-air.md, section 5.

What it writes
  BB_MarineLayer_items.conf   the sky of the marine layer, whole file
  BB_Variant_MarineLayer.conf its wind and fog, whole file
  BB_Variant_OffshoreWind.conf the warm land wind of Indian summer, whole file
  BB_WeatherStates_*.conf     only the body of each state's WeatherVariant0
                              (wind, fog, rain, sky). States, transitions and
                              hours are edited in those files by hand.
A world built before finds a new file after Update-Atmosphere.ps1 copied it.

The item lists. Enfusion keeps a sky as flat lists of five numbers: item id,
component, key number, x, value. The names below were read from the string
tables of the Workbench program (14 Dec 2026), e.g. item 44 is
CloudHeightRange, cloud base and top in metres. One line here is
`id Name x:value x:value ... | next component`. x is, per list:
  light, camera, air   sun angle in degrees (0 = horizon, 90 = overhead)
  clouds               believed the sun angle as 0..1: 0.5 = horizon, 1 =
                       overhead (the stock night keys sit under 0.5); a curve
                       on it did not behave so in the game (MARINE_CLOUDS)
  high clouds          time of day as 0..1: 0.75 = 18:00
  fog                  the fog amount of the weather, 0..1
A list given in a sky replaces the whole stock list, so each is written whole.
"""

from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "addon", "Terrains", "BiomeBrain", "WeatherPresets")
STOCK = "Terrains/Common/WeatherPresets/StateMachine/Items/"

# --------------------------------------------------------------------------- #
# The numbers to tune
# --------------------------------------------------------------------------- #
# Wind: speed in m/s and the compass heading it blows TOWARD (135 = a
# north-west wind). The config counts the same way, as a share of a turn: north
# 0, east 0.25, south 0.5, west 0.75. Measured in the game (14 December 2026):
# GetWindDirection returns the config value x 360, and the shore breakers (which
# grow with an onshore wind) came up on the west-facing beach at 140 and on the
# south-facing one at 315, so that is the heading blown toward. The first
# version counted east 0, north 0.25, which put the everyday wind in from the
# south-east and the winter storms in from the west.
NW = (126, 144)             # the coast's everyday wind, with the swell
OFFSHORE = (215, 235)       # a north-east wind off the hot land (autumn)
SOUTHERLY = (340, 359)      # a winter storm comes up the coast from the south (no wrap past 0)

# Fog: amount 0..1, low and high. Height density 1 as in every stock state (a
# density, not metres).
# GetFogAmount reads 0 in every forced state, stock Rainy too, so a list that
# climbs with the amount may do nothing: the marine layer's real fog is
# MARINE_MIST below.
MARINE_FOG = (0.25, 0.45)
MARINE_WIND = (1, 4, NW)
# The mist of the marine layer: density of the fog entity's distance fog, the
# same at every fog amount. Seen in the game (15 December 2026): 0.4 hardly
# shows, 0.6 makes Point Sur rock a pale ghost 1.3 km off, climbing to 1 with
# the amount hides the rock, 2 whites out the beach.
MARINE_MIST = 0.6
# Cloud base and top, metres. 500 is the lowest base the editor takes. The real
# layer on this coast has its top at 250-450 m, but a deck 300 m thick drew as
# loose puffs in the game; 900 m reads as one grey sheet from below.
MARINE_DECK = (500, 1400)

SEASONS = {
    # haze: fog amount in clear weather, or None for the stock (empty) fog
    # pattern. All None: the game test of 14 December 2026 showed a haze of
    # 0.03-0.08 alone (stock sky, bisect body N) turning the clear sky milky
    # (top of frame RGB 185,212,233 against the stock 102,163,213).
    # cirrus: opacity of the painted high cloud and the hours (start, full,
    # full, end) it shows: the golden hour of that season.
    "Summer": {
        "clear": {"wind": (4, 7, NW), "haze": None, "deck": MARINE_DECK,
                  "cirrus": (0.3, 15.5, 17.5, 19.5, 20.5)},
        "cloudy": {"wind": (3, 7, NW)},
        "overcast": {"wind": (3, 7, NW)},
        "rainy": {"wind": (5, 9, SOUTHERLY), "rain": (0.3, 0.7), "fog": (0.2, 0.4)},
    },
    "Shoulder": {
        "clear": {"wind": (4, 8, NW), "haze": None, "deck": MARINE_DECK,
                  "cirrus": (0.3, 14.5, 16.5, 18.5, 19.5)},
        "cloudy": {"wind": (4, 8, NW)},
        "overcast": {"wind": (4, 8, SOUTHERLY)},
        "rainy": {"wind": (7, 11, SOUTHERLY), "rain": (0.4, 0.9), "fog": (0.2, 0.45)},
    },
    # Indian summer, September and October: the warmest, clearest and calmest
    # weeks on this coast (docs/seasons.md). Weak sea wind, the marine layer
    # rare and short, now and then a warm land wind ("offshore", a state of its
    # own: the stock clear sky with a north-east wind). Not seen in the game yet.
    "IndianSummer": {
        "clear": {"wind": (2, 5, NW), "haze": None, "deck": MARINE_DECK,
                  "cirrus": (0.3, 14.5, 16.5, 18.5, 19.5)},
        "cloudy": {"wind": (2, 5, NW)},
        "overcast": {"wind": (3, 6, SOUTHERLY)},
        "rainy": {"wind": (5, 9, SOUTHERLY), "rain": (0.3, 0.7), "fog": (0.2, 0.4)},
        "offshore": {"wind": (3, 7, OFFSHORE), "haze": None, "deck": MARINE_DECK,
                     "cirrus": (0.3, 14.5, 16.5, 18.5, 19.5)},
    },
    # Winter: a southerly builds, rain with a low base, then a hard clear
    # north-wester. Crisp air, no haze. No lightning (under 3% of days).
    "Winter": {
        "clear": {"wind": (4, 8, NW), "haze": None, "deck": None,
                  "cirrus": (0.35, 13, 15, 17, 18)},
        "cloudy": {"wind": (5, 9, NW)},
        "overcast": {"wind": (7, 11, SOUTHERLY)},
        "rainy": {"wind": (10, 15, SOUTHERLY), "rain": (0.6, 1), "fog": (0.3, 0.6)},
    },
}

# The marine layer: the stock overcast sky with a low deck that the sun eats.
# Coverage 2 is closed (stock overcast), 0 none. The first version let the sun
# eat the deck (coverage 2.2 at a low sun, 0.9 at a high one, density 1.5). In
# the game (14 December 2026, seven hours of one July day) it did the opposite:
# blue sky with wisps at 07:00 and 19:30, a white sheet at noon. Whatever the
# cause (the x of a cloud list, or coverage over 2), it was not what was meant,
# so the deck is now closed at every hour, as dense as stock overcast, and the
# machine's hours clear it: the summer machine moves to Clear by early afternoon.
MARINE_CLOUDS = {
    44: "CloudHeightRange 0.2:%d | 0.2:%d" % MARINE_DECK,
    47: "TopOffset 0.2:150",                          # stock (40 with a 300 m deck broke it into puffs)
    55: "CoverageModifier 0.5:2",                     # stock overcast
    # The shaded side of the cloud. Stock is blue (0.19, 0.42, 0.96 under a low
    # sun), so the deck drew as a blue sky from 06:30 to 08:00; a near-neutral
    # grey makes it a grey lid at every hour.
    56: "ShadowHazeColor 0.42:0.5 0.7:0.7 | 0.42:0.54 0.7:0.74 | 0.42:0.6 0.7:0.79",
}
# The camera from 40 degrees of sun up: stock overcast makes a white noon with
# burnt ground wherever the deck lets a shaft of sun through (mean 191-208
# against 137 in full sun). Seen in the game: a HIGHER TargetEVLimitBright is a
# darker picture, and so is TargetEV -0.5. Wrong ways, both tried: a weaker sun
# (DirectLightLV) and TargetBrightness -0.5, each opens the exposure more.
MARINE_CAMERA = {11: "TargetEV 0:0 40:-0.5",
                 12: "TargetEVLimitBright -10:-3 0:-7.25 8:-6.25 30:-5.7 45:-4.8 80:-4.25"}

# Clear weather: sea haze. Stock air has its haze 2.2 km deep and thin, so near
# and far ridges look alike. Salt haze lies low (about 0.9 km): over twice the
# haze at sea level, the same as stock at 1,300 m (the highest ridges), less
# above, the same total at noon. Far headlands go blue-white one behind the
# other and the low sun goes gold. MieScale is per km at sea level.
# Off. In the game test of 14 December 2026 the clear land was a washed-out
# cyan; the cause was the light list (WARM_EVENING_LIGHT), found after this was
# turned off. With both off clear weather looks like the stock game, which was
# shot and approved; this haze alone was not shot again. Note MieScale's x is
# the sun angle, not the height.
COAST_HAZE = False
CLEAR_AIR_COAST = {
    20: "MieScale 0:0.018 15:0.03 59.825:0.048",      # stock 0:0.004 59.825:0.02
    24: "MieExpDistrib 0:0.9",                        # stock 2.2
    25: "MiePhaseFunctionG 0:0.76",                   # stock 0.7: a tighter glow round the sun
}
# Evening light: the last ten degrees of sun warmer than the stock white. Off:
# in the game test of 14 December 2026 this list (it replaces the whole stock
# SunLightingParams of Variant_Clear_Cirrus_items) turned all clear land cyan at
# every hour, and the stock evening is already gold without it.
WARM_EVENING_LIGHT = False
CLEAR_LIGHT_COAST = {0: "DirectLightColor 10:1 | 0:0.88 12:0.937 | 0:0.76 12:0.88"}
# Winter rain: a lower base than the stock 850 m, as deep.
RAINY_CLOUDS_COAST = {44: "CloudHeightRange 0.2:600 | 0.2:2200"}

# --------------------------------------------------------------------------- #
# The stock lists the numbers above change
# --------------------------------------------------------------------------- #
CLEAR_LIGHT = """
0 DirectLightColor 10:1 | 10:0.937 | 10:0.88
1 DirectLightLV 0:10
6 ShadowFactor 90:1
2 IndirectLightColor 90:1 | 90:1 | 90:1
3 IndirectLightLV 90:1
7 ProbeReflectionEV 0:1.5
8 ProbeDiffuseEV 0:1.5
9 ProbeReflectionColor 90:1 | 90:1 | 90:1
10 ProbeDiffuseColor 90:1 | 90:1 | 90:1
4 ProbeDesaturateSkyBox 90:0.16
5 ProbeReflectionDesaturation -88:0.12 -20:0.12 50:0.36 90:0.4
45 ProbeDiffuseDesaturation -88:0.16 -18:0.16 60:0.6 90:0.64
77 LightGlobalAOPower 0:0.2
"""
OVERCAST_LIGHT = """
0 DirectLightColor 10:1 | 10:0.937 | 10:0.88
1 DirectLightLV 0:10
6 ShadowFactor 0:1
2 IndirectLightColor 0:1 | 0:1 | 0:1
3 IndirectLightLV 0:1
7 ProbeReflectionEV 45:1.5
8 ProbeDiffuseEV 45:1.5
9 ProbeReflectionColor 0:1 | 0:1 | 0:1
10 ProbeDiffuseColor 0:1 | 0:1 | 0:1
4 ProbeDesaturateSkyBox 0:0.16
5 ProbeReflectionDesaturation -88:0.12 -16:0.12 56:0.36 88:0.4
45 ProbeDiffuseDesaturation -88:0.16 -20:0.16 64:0.6 88:0.64
77 LightGlobalAOPower 0:0.1
"""
OVERCAST_CAMERA = """
11 TargetEV 0:0
16 TargetBrightness -90:0 90:0
12 TargetEVLimitBright -10:-3 0:-7.25 8:-6.25 40:-5.5 80:-5.25
13 TargetEVLimitDark -10:-6 0:-10
"""
CLEAR_AIR = """
14 SunIntensityLV 0:8
78 ResidualLightLV -8:-6 0:2 88:2
15 DirectionalIntensity 45:0.6
95 AerialPerspectiveStart 0:0
96 AerialPerspectiveStartTransition 0:0
97 AerialPerspectiveStrength 0:1
98 AerialPerspectiveRaymarchDistance 0:250
17 RayleighScale 0:0.033
18 RayleighScattering 0:0.196 | 0:0.48 | 0:0.96
19 RayleighExpDistrib 0:8
20 MieScale 0:0.004 59.825:0.02
21 MieAbsorptionScale 0:0.02
22 MieScattering 0:1 | 0:1 | 0:1
23 MieAbsorption 0:1 | 0:1 | 0:1
24 MieExpDistrib 0:2.2
25 MiePhaseFunctionG 0:0.7
26 AbsorptionScale 0:0.002
27 Absorption 0:0.612 | 0:1 | 0:0.243
28 AbsorptionTent 0:25 | 0:1 | 0:15
29 FogLV 0:0
30 SunTint 0:0.992 | 0:0.992 | 0:0.992
137 GroundIntensityLV -90:0
138 GroundColor -90:0 | -90:0.357 | -90:1
"""
OVERCAST_AIR = """
14 SunIntensityLV 0:8
78 ResidualLightLV -8:-6 0:2 88:2
15 DirectionalIntensity 45:0.6
95 AerialPerspectiveStart 0:0
96 AerialPerspectiveStartTransition 0:0
97 AerialPerspectiveStrength 0:1
98 AerialPerspectiveRaymarchDistance 0:250
17 RayleighScale 0:0.033
18 RayleighScattering 0:0.196 | 0:0.48 | 0:0.96
19 RayleighExpDistrib 0:8
20 MieScale 0:0.004 59.825:0.02
21 MieAbsorptionScale 0:0.02
22 MieScattering 0:1 | 0:1 | 0:1
23 MieAbsorption 0:1 | 0:1 | 0:1
24 MieExpDistrib 0:2.2
25 MiePhaseFunctionG 0:0.7
26 AbsorptionScale 0:0.002
27 Absorption 0:0.612 | 0:1 | 0:0.243
28 AbsorptionTent 0:25 | 0:1 | 0:15
29 FogLV 0:0
30 SunTint 0:0.992 | 0:0.992 | 0:0.992
137 GroundIntensityLV -90:0
138 GroundColor -90:0.028 | -90:0.03 | -90:0.032
"""
CLEAR_CLOUDS = """
42 CloudsLV 0.5:0
43 CloudsSizeXZ 0.2:0.1
44 CloudHeightRange 0.2:850 | 0.2:2200
57 ShadowHazeLV 0:-8 0.2:-8 0.44:-8 0.48:-4 0.58:0 0.98:2
56 ShadowHazeColor 0.42:0.194 0.7:0.639 | 0.42:0.42 0.7:0.761 | 0.42:0.96 0.7:0.961
58 ShadowHazeBlendAmount 0.5:0
47 TopOffset 0.2:150
48 SunPower 0.48:-9 0.5:1
49 SunOcclusionStrength 0:0 1:0
134 SelfShadowStrength 0:1
51 CurlTile 0.2:0.12
52 CurlStrength 0.2:0
53 OverallDensity 0.5:1
55 CoverageModifier 0.5:0
62 SilverLining 0.2:0.3
136 MacroOffset 0:-0.4
"""
OVERCAST_CLOUDS = """
42 CloudsLV 0.5:0
43 CloudsSizeXZ 0.2:0.1
44 CloudHeightRange 0.2:850 | 0.2:2200
57 ShadowHazeLV 0:-8 0.2:-8 0.44:-8 0.48:-4 0.58:0 0.98:2
56 ShadowHazeColor 0.42:0.194 0.7:0.639 | 0.42:0.42 0.7:0.761 | 0.42:0.96 0.7:0.961
58 ShadowHazeBlendAmount 0.5:1
47 TopOffset 0.2:150
48 SunPower 0.48:-9 0.5:1
49 SunOcclusionStrength 0:0 1:0
134 SelfShadowStrength 0:1
51 CurlTile 0.2:0.12
52 CurlStrength 0.2:0
53 OverallDensity 0.5:1
55 CoverageModifier 0.5:2
62 SilverLining 0.2:0.3
136 MacroOffset 0:0
"""
CLEAR_HIGH_CLOUDS = """
99 IntensityLV 0:4 0.488:4 1:4
100 GodRaysMaskStrength 0:10 1:10
101 GlobalRotOffset 0:359 1:359
103 GlobalRotationSpeed 0:0 0.5:0 1:0
104 GlobalNoiseInfluence 0:0.045 1:0.045
105 GlobalNoiseSpeed 0:0.02 1:0.02
106 GlobalNoiseScale 0:0.439 1:0.439
102 Opacity0 0:0 1:0
108 Opacity1 0:0 0.49:0 1:0
114 Opacity2 0:0 0.498:0 1:0
120 Opacity3 0:0 0.504:0 1:0
"""
OVERCAST_FOG = """
64 DistanceDensity 0:0 1:1
65 HazeDensity 0:1
83 AtmoDistanceFogStart 0:0.7
84 AtmoDistanceFogEnd 0:1 0.5:1 1:1
130 AtmoHorizonFogScale 0:1
131 AtmoHorizonFogBias 0:1 1:1
"""


def rows(table: str, changes: dict | None = None) -> list[tuple[int, str]]:
    """(id, "Name keys") of a table, with the changed items put in place."""
    out, changes = [], dict(changes or {})
    for line in table.strip().splitlines():
        i, rest = line.split(" ", 1)
        new = changes.pop(int(i), None)
        if new is not None and new.split()[0] != rest.split()[0]:
            raise ValueError(f"item {i} is {rest.split()[0]}, not {new.split()[0]}")
        out.append((int(i), new or rest))
    if changes:
        raise ValueError(f"no such items here: {sorted(changes)}")
    return out


def item_list(name: str, table: str, changes: dict | None = None) -> list[str]:
    """One list of a sky as config lines."""
    out = [name + " {"]
    for i, rest in rows(table, changes):
        for comp, keys in enumerate(rest.split(" ", 1)[1].split("|")):
            xs = [tuple(float(v) for v in k.split(":")) for k in keys.split()]
            if [x for x, _ in xs] != sorted({x for x, _ in xs}):
                raise ValueError(f"item {i}: keys must rise: {keys}")
            for n, (x, value) in enumerate(xs):
                out += [f" {v:g}" for v in (i, comp, n, x, value)]
    return out + ["}"]


def pattern_angle(heading: float) -> float:
    """Compass heading blown toward -> the config's 0..1 (north 0, east 0.25)."""
    return round((heading / 360) % 1.0, 3)


def wind_lines(guid: str, wind) -> list[str]:
    lo, hi, headings = wind
    angles = sorted(pattern_angle(h) for h in headings)
    return [f'WindPattern WeatherWindPattern "{{{guid}}}" {{', " WindPatternDurationMin 1", " WindPatternDurationMax 3",
            f" WindSpeedMin {lo:g}", f" WindSpeedMax {hi:g}",
            f" WindAngleMin {angles[0]:g}", f" WindAngleMax {angles[1]:g}", "}"]


def fog_lines(guid: str, amount) -> list[str]:
    return [f'FogPattern WeatherFogPattern "{{{guid}}}" {{', f" FogMinAmount {amount[0]:g}",
            f" FogMaxAmount {amount[1]:g}", " FogMinHeight 1", " FogMaxHeight 1", "}"]


def rain_lines(guid: str, rain) -> list[str]:
    return [f'RainPattern WeatherRainPattern "{{{guid}}}" {{', f" RainIntensityMin {rain[0]:g}",
            f" RainIntensityMax {rain[1]:g}", "}"]


def sky_lines(guid: str, stock: str, lists: list[list[str]]) -> list[str]:
    body = [" " + line for one in lists for line in one]
    return [f'WeatherItems WeatherItems "{{{guid}}}" : "{stock}" {{'] + body + ["}"]


# The ids of the parts inside the four stock variants: an override names the
# part it changes by the id it has there.
def clear_body(s: dict) -> list[str]:
    opacity, *hours = s["cirrus"]
    cirrus = " ".join(f"{h / 24:.4g}:{o:g}" for h, o in zip(hours, (0, opacity, opacity, 0)))
    lists = [item_list("SunLightingParams", CLEAR_LIGHT, CLEAR_LIGHT_COAST)] if WARM_EVENING_LIGHT else []
    if COAST_HAZE:
        lists.append(item_list("SunAtmosphereParams", CLEAR_AIR, CLEAR_AIR_COAST))
    if s["deck"]:
        # no cloud shows in clear weather; with the marine layer's heights the
        # deck grows and thins in place instead of sinking from 850 m
        lists.append(item_list("CloudsParams", CLEAR_CLOUDS,
                               {k: MARINE_CLOUDS[k] for k in (44, 47)}))
    lists.append(item_list("DistCloudsParams", CLEAR_HIGH_CLOUDS, {102: f"Opacity0 0:0 {cirrus} 1:0"}))
    fog = fog_lines("6178DD5554EBC2DA", s["haze"]) if s["haze"] else []
    return (wind_lines("5588C3235D66E504", s["wind"]) + fog
            + sky_lines("55586BF7F75072B4", "{07D08003D9BEFBE7}" + STOCK + "Variant_Clear_Cirrus_items.conf", lists))


def rainy_body(s: dict) -> list[str]:
    return (wind_lines("55888E8D20E30B1B", s["wind"]) + rain_lines("55888E8D20E30BEF", s["rain"])
            + fog_lines("61B6B2FBDACEF58D", s["fog"])
            + sky_lines("55586BF449B5E217", "{E4E8BBFE89D46E6A}" + STOCK + "Variant_Rainy_Stratus_items.conf",
                        [item_list("CloudsParams", OVERCAST_CLOUDS, RAINY_CLOUDS_COAST)]))


def variant_bodies(season: str) -> dict[str, list[str]]:
    s = SEASONS[season]
    return {"Clear": clear_body(s["clear"]),
            "Cloudy": wind_lines("5588AC8D6DA8EB85", s["cloudy"]["wind"]),
            "Overcast": wind_lines("5588AC8D6DAADDD5", s["overcast"]["wind"]),
            "Rainy": rainy_body(s["rainy"])}


CLEAR_TRANSITIONS = """VariantTransitions {
 WeatherTransition "{5554F043A2CEEF8B}" {
  DestName "Cirrus"
  TransitionDurationHoursMax 1
 }
}"""


def machine(text: str, season: str) -> str:
    """The machine's text with the body of each stock state's first variant
    written anew; every other line as it was."""
    for state, body in variant_bodies(season).items():
        if state == "Clear":                         # the stock machine overrides this one itself
            cut = next(i for i, line in enumerate(body) if line.startswith("WeatherItems"))
            body = body[:cut] + CLEAR_TRANSITIONS.splitlines() + body[cut:]
        rx = re.compile(r'(   StateName "%s"\n.*?\n   WeatherVariant0 WeatherVariant [^\n]*\{\n)(.*?)(^   \}\n)' % state, re.S | re.M)
        new = "".join("    " + line + "\n" for line in body)
        text, n = rx.subn(lambda m: m.group(1) + new + m.group(3), text)
        if n != 1:
            raise ValueError(f"{season}: no single {state} state")
    return text


def marine_items() -> str:
    lists = [item_list("SunLightingParams", OVERCAST_LIGHT), ["MoonLightingParams +{", "}"],
             item_list("SunCameraParams", OVERCAST_CAMERA, MARINE_CAMERA),
             item_list("SunAtmosphereParams", OVERCAST_AIR, CLEAR_AIR_COAST if COAST_HAZE else None), ["MoonAtmosphereParams +{", "}"],
             item_list("CloudsParams", OVERCAST_CLOUDS, MARINE_CLOUDS),
             item_list("FogEntityParams", OVERCAST_FOG, {64: f"DistanceDensity 0:{MARINE_MIST:g} 1:{MARINE_MIST:g}"})]
    head = 'WeatherItems : "{22BB8FE416F87D7B}' + STOCK + 'Variant_Clear_items.conf" {'
    return "\n".join([head] + [" " + line for one in lists for line in one] + ["}"])


def marine_variant() -> str:
    body = (wind_lines("5588AC8D6DAADDD5", MARINE_WIND)
            + ['RainPattern WeatherRainPattern "{5588AC8D6DAADC4C}" {', "}"]
            + fog_lines("61B6B2FA16D667E0", MARINE_FOG)
            + ['LightningPattern WeatherLightningPattern "{5944CA4E7F00B8A7}" {', "}",
               "VariantTransitions {", ' WeatherTransition "{55568B9CF085CFC4}" {', '  DestName "Stratus"',
               "  TransitionProbability 1", "  TransitionDurationHoursMax 1", " }", "}",
               'WeatherItems WeatherItems "{55586BF7B7920170}" : '
               '"{6B7E21C4D5A90312}Terrains/BiomeBrain/WeatherPresets/BB_MarineLayer_items.conf" {', "}",
               "DurationMin 1.5", "DurationMax 4"])
    return "\n".join(["WeatherVariant {", ' VariantName "Stratus"'] + [" " + line for line in body] + ["}"])


def offshore_variant() -> str:
    """The stock clear sky as the coast's Clear has it, with the land wind."""
    body = clear_body(SEASONS["IndianSummer"]["offshore"])
    cut = next(i for i, line in enumerate(body) if line.startswith("WeatherItems"))
    body = body[:cut] + CLEAR_TRANSITIONS.splitlines() + body[cut:]
    head = ('WeatherVariant : "{15F7DB9A715C980E}Terrains/Common/WeatherPresets/StateMachine/'
            'Variants/Variant_Clear_Cirrus.conf" {')
    return "\n".join([head] + [" " + line for line in body] + ["}"])


def build(read) -> dict[str, str]:
    """{file name: text}; read(name) gives the text of a file as it is now."""
    out = {"BB_MarineLayer_items.conf": marine_items(), "BB_Variant_MarineLayer.conf": marine_variant(),
           "BB_Variant_OffshoreWind.conf": offshore_variant()}
    for season in SEASONS:
        name = f"BB_WeatherStates_{season}.conf"
        out[name] = machine(read(name), season)
    return out


def _read(name: str) -> str:
    with open(os.path.join(OUT, name), encoding="utf-8") as f:      # any newline -> \n
        return f.read()


def main(argv: list[str]) -> int:
    stale = {name: text for name, text in build(_read).items() if _read(name) != text}
    if "--check" in argv:
        for name in stale:
            print("differs:", name)
        return 1 if stale else 0
    for name, text in stale.items():
        with open(os.path.join(OUT, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("wrote", name)
    if not stale:
        print("nothing to change")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
