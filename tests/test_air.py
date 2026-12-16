"""The air of a Biome Brain world: the profile keys output.environment and
output.weather, the manifest keys the Workbench plugin reads, and the weather
state machines Biome Brain ships (enfusion/addon/Terrains/BiomeBrain/
WeatherPresets). Workbench is the only thing that can load a config, so what
can be checked offline is checked here: the text keeps the stock file's shape,
every state leads somewhere, and the chain, simulated, gives the shares of
clear, marine-layer, cloudy and rainy time the climate research asks for."""

from __future__ import annotations

import importlib.util
import json
import os
import re

import numpy as np
import pytest

from biome_brain import manifest
from biome_brain.profile import ProfileError, load_profile

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
WEATHER = os.path.join(ROOT, "enfusion", "addon", "Terrains", "BiomeBrain", "WeatherPresets")
PLUGIN = os.path.join(ROOT, "enfusion", "scripts", "WorkbenchGame", "BiomeBrain")

# % of time clear / marine layer / cloudy and overcast / rain: the month table
# of docs/reviews/2026-12-08/research_big-sur-climate.md, averaged per season.
# Summer has more cloud than the table (7): the marine layer breaks up through
# fair-weather cloud every morning (it is the sky a visitor sees first)
TARGETS = {"Summer": (42, 34, 24, 0), "Shoulder": (54, 22, 19, 5), "Winter": (52, 10, 27, 11),
           # September and October (docs/seasons.md); clear counts the offshore wind
           "IndianSummer": (77, 8, 14, 1)}
OWN_STATES = {"IndianSummer": ["MarineLayer", "OffshoreWind"]}
STOCK_STATES = ["Clear", "Cloudy", "Overcast", "Rainy"]
STOCK_STATE_IDS = ["5554DA5A67ACC7E5", "5556710B6B2315D0", "55568B9A09118BA8", "5556B626F7F40452"]


def _read(*parts):
    return open(os.path.join(*parts), encoding="utf-8").read().replace("\r\n", "\n")


def _machine(season):
    """{state: {"dur": (min, max), "to": [(dest, p, (min, max))]}}, the state
    order, the state ids and the start state of a shipped machine."""
    text = _read(WEATHER, f"BB_WeatherStates_{season}.conf")
    assert text.count("{") == text.count("}")
    states, ids = {}, []
    for block in re.split(r"(?=^  SCR_WeatherState )", text, flags=re.M)[1:]:
        ids.append(re.match(r'  SCR_WeatherState "\{([0-9A-F]{16})\}"', block).group(1))
        name = re.search(r'^   StateName "(\w+)"', block, re.M).group(1)
        trans = re.search(r"^   Transitions \{\n(.*?)^   \}\n", block, re.M | re.S).group(1)
        to = []
        for t in re.findall(r"WeatherTransition \"\{[0-9A-F]{16}\}\" \{\n(.*?)\n    \}", trans, re.S):
            f = dict(re.findall(r"^\s+(\w+) (\S+)$", t, re.M))
            to.append((f["DestName"].strip('"'), float(f["TransitionProbability"]),
                       (float(f["TransitionDurationHoursMin"]), float(f["TransitionDurationHoursMax"]))))
        dur = (float(re.search(r"^   StateDurationHoursMin (\S+)", block, re.M).group(1)),
               float(re.search(r"^   StateDurationHoursMax (\S+)", block, re.M).group(1)))
        states[name] = {"dur": dur, "to": to}
    start = re.search(r'^ StartState "(\w+)"', text, re.M).group(1)
    return states, ids, start, text


def _shares(states):
    """Long-run % of time per state: visits of the chain times the hours each
    visit lasts; a transition counts half to each end (it blends between them)."""
    names = list(states)
    P = np.zeros((len(names), len(names))); T = np.zeros_like(P)
    for i, s in enumerate(names):
        for dest, p, tr in states[s]["to"]:
            P[i, names.index(dest)] = p; T[i, names.index(dest)] = sum(tr) / 2
    w, v = np.linalg.eig(P.T)
    visits = np.real(v[:, np.argmin(abs(w - 1))]); visits = visits / visits.sum()
    hours = np.zeros(len(names))
    for i, s in enumerate(names):
        hours[i] += visits[i] * sum(states[s]["dur"]) / 2
        for j in range(len(names)):
            hours[i] += visits[i] * P[i, j] * T[i, j] / 2
            hours[j] += visits[i] * P[i, j] * T[i, j] / 2
    return dict(zip(names, 100 * hours / hours.sum()))


def _marine_by_hour(states, start, days, seed, start_hour, step=0.25):
    """Mean marine-layer weight (0..1) per clock hour over the first `days`."""
    rng = np.random.default_rng(seed)
    n = int(days * 24 / step)
    w = np.zeros(n)
    s, t = start, 0.0
    while t < days * 24:
        d = rng.uniform(*states[s]["dur"])
        if s == "MarineLayer":
            w[int(t / step):min(n, int((t + d) / step) + 1)] = 1
        t += d
        to = states[s]["to"]
        dest, _p, tr = to[rng.choice(len(to), p=[p for _, p, _ in to])]
        x = rng.uniform(*tr)
        for i in range(int(t / step), min(n, int((t + x) / step) + 1)):
            f = min(1.0, max(0.0, ((i + 0.5) * step - t) / x))
            w[i] = (1 - f) * (s == "MarineLayer") + f * (dest == "MarineLayer")
        t += x; s = dest
    hours = ((start_hour + (np.arange(n) + 0.5) * step) % 24).astype(int)
    return np.array([w[hours == h].mean() for h in range(24)])


# --------------------------------------------------------------------------- #
# profile -> manifest
# --------------------------------------------------------------------------- #
def test_air_keys_of_a_profile_reach_the_manifest_by_name():
    assert manifest.air_block(None) == {} and manifest.air_block({"enfusion": True}) == {}
    air = manifest.air_block({"environment": "ca-coast", "weather": "ca-coast-summer"})
    assert air == {"environment": "ca-coast",
                   "weather_machine": manifest.WEATHER_MACHINES["ca-coast-summer"]}
    own = "{0123456789ABCDEF}Terrains/Mine/MyWeather.conf"
    assert manifest.air_block({"weather": own}) == {"weather_machine": own}
    with pytest.raises(ValueError):
        manifest.air_block({"environment": "mars"})
    with pytest.raises(ValueError):
        manifest.air_block({"weather": "summer"})


def test_a_wrong_air_name_stops_the_profile_load(tmp_path):
    src = _read(ROOT, "profiles", "worldwide.yaml")
    assert "\noutput:\n" in src
    bad = tmp_path / "bad.yaml"
    bad.write_text(src.replace("\noutput:\n", "\noutput:\n  weather: sunny\n"), encoding="utf-8")
    with pytest.raises(ProfileError, match="output.weather"):
        load_profile(str(bad))
    ok = tmp_path / "ok.yaml"
    ok.write_text(src.replace("\noutput:\n", "\noutput:\n  environment: ca-coast\n  weather: ca-coast-winter\n"),
                  encoding="utf-8")
    assert load_profile(str(ok)).output["weather"] == "ca-coast-winter"


def test_manifest_carries_the_air_keys_only_when_the_profile_names_them(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    from affine import Affine
    from biome_brain.area import TerrainArea
    area = TerrainArea(crs=rasterio.crs.CRS.from_epsg(32610), transform=Affine(2, 0, 601000, 0, -2, 4018348),
                       cell_m=2.0, rows=4, cols=4, nodata=-999999.0)
    dem = np.full((4, 4), 10, "float32")
    reg = {"dem": dem, "ocean": dem < 0, "land": dem >= 0}

    class Prof:
        name = "p"; raw = {}; output = {"environment": "ca-coast", "weather": "ca-coast-summer"}
    m = manifest.write_manifest(str(tmp_path / "a"), {}, Prof, area, reg)
    on_disk = json.load(open(tmp_path / "a" / "manifest.json"))
    assert m["environment"] == on_disk["environment"] == "ca-coast"
    assert on_disk["weather_machine"].endswith("BB_WeatherStates_Summer.conf")
    # the plugin's reader takes the first quoted text after the key: each key
    # must be there once, and never with a null
    text = open(tmp_path / "a" / "manifest.json").read()
    assert text.count('"environment"') == 1 and text.count('"weather_machine"') == 1

    class Plain:
        name = "p"; raw = {}; output = {}
    m = manifest.write_manifest(str(tmp_path / "b"), {}, Plain, area, reg)
    assert "environment" not in m and "weather_machine" not in m
    assert "environment" not in open(tmp_path / "b" / "manifest.json").read()


def test_big_sur_profiles_take_the_coast_air_and_the_summer_weather():
    for name in ("point-sur-20k", "big-sur"):
        out = load_profile(os.path.join(ROOT, "profiles", name + ".yaml")).output
        assert out["environment"] == "ca-coast"
        assert out["weather"] == "ca-coast-summer"
    for path in os.listdir(os.path.join(ROOT, "profiles")):
        if path.startswith("ca-") or path == "worldwide.yaml":
            out = load_profile(os.path.join(ROOT, "profiles", path)).output or {}
            assert "environment" not in out and "weather" not in out, path


# --------------------------------------------------------------------------- #
# the weather configs
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("season", list(TARGETS))
def test_weather_machine_keeps_the_stock_shape(season):
    states, ids, start, text = _machine(season)
    stock_head = ('WeatherStateMachine {\n MasterCycle WeatherItems "{5588C27273A5E3E8}" : '
                  '"{22BB8FE416F87D7B}Terrains/Common/WeatherPresets/StateMachine/Items/Variant_Clear_items.conf" {\n }\n States {\n')
    assert text.startswith(stock_head)
    # game scripts and Game Master know the four stock states by name and by
    # place in the list: they stay first, in order, with their stock ids
    assert list(states) == STOCK_STATES + OWN_STATES.get(season, ["MarineLayer"])
    assert ids[:4] == STOCK_STATE_IDS
    assert start in states
    for name, st in states.items():
        assert st["to"], f"{name} leads nowhere"
        assert sum(p for _, p, _ in st["to"]) == pytest.approx(1.0)
        assert all(dest in states and dest != name for dest, _, _ in st["to"])
        assert 0 < st["dur"][0] <= st["dur"][1]
        assert all(0 < lo <= hi for _, _, (lo, hi) in st["to"])
    all_ids = re.findall(r'"\{([0-9A-F]{16})\}"', text)
    assert len(all_ids) == len(set(all_ids))
    # the marine layer is the stock overcast state with Biome Brain's variant
    marine = text[text.index('StateName "MarineLayer"'):]
    assert "BB_Variant_MarineLayer.conf" in marine and 'StartVariant "Stratus"' in marine
    assert 'UiIcon "{E72405E0209CB3CC}UI/Textures/Editor/Attributes/Weather/Attribute_Weather_Overcast.edds"' in text


@pytest.mark.parametrize("season", list(TARGETS))
def test_weather_machine_gives_the_seasons_weather(season):
    states, _ids, _start, _text = _machine(season)
    sh = _shares(states)
    got = (sh["Clear"] + sh.get("OffshoreWind", 0), sh["MarineLayer"], sh["Cloudy"] + sh["Overcast"], sh["Rainy"])
    for want, have, what in zip(TARGETS[season], got, ("clear", "marine layer", "cloud", "rain")):
        assert abs(want - have) <= 2.5, f"{season}: {what} {have:.1f}% of the time, wanted {want}%"


def test_indian_summer_is_the_clearest_warmest_stretch():
    states, _ids, start, text = _machine("IndianSummer")
    sh, summer = _shares(states), _shares(_machine("Summer")[0])
    assert start == "Clear"
    assert sh["MarineLayer"] < summer["MarineLayer"] / 3 and sh["Rainy"] < 1.5
    # now and then the warm land wind: 1-2 spells of 1-3 days a month at most
    assert 5 <= sh["OffshoreWind"] <= 15
    assert states["OffshoreWind"]["to"][0][0] == "Clear"
    assert '"{6B7E21C4D5A90313}Terrains/BiomeBrain/WeatherPresets/BB_Variant_OffshoreWind.conf"' in text
    v = _read(WEATHER, "BB_Variant_OffshoreWind.conf")
    assert v.count("{") == v.count("}") and "Fog" not in v and "Rain" not in v
    num = lambda t, key: float(re.search(r"^\s+%s (\S+)$" % key, t, re.M).group(1))
    # from the north-east: blows toward the south-west, out to sea
    assert 360 * (num(v, "WindAngleMin") + num(v, "WindAngleMax")) / 2 == pytest.approx(225, abs=2)
    # the sea wind is the weakest of the year
    clear = text[text.index('StateName "Clear"'):]
    assert num(clear, "WindSpeedMax") < num(_machine("Summer")[3], "WindSpeedMax")
    for name in ("BB_Variant_OffshoreWind.conf", "BB_WeatherStates_IndianSummer.conf"):
        assert re.search(r'Name "\{[0-9A-F]{16}\}Terrains/BiomeBrain/WeatherPresets/%s"' % re.escape(name),
                         _read(WEATHER, name + ".meta"))
    assert manifest.WEATHER_MACHINES["ca-coast-indian-summer"] in _read(
        WEATHER, "BB_WeatherStates_IndianSummer.conf.meta")


def test_summer_has_no_rain_and_its_fog_keeps_to_the_night_and_morning():
    states, _ids, start, _text = _machine("Summer")
    # dry summers: nothing leads to rain (the state stays for Game Master)
    reach, todo = set(), [start]
    while todo:
        s = todo.pop()
        if s not in reach:
            reach.add(s); todo += [d for d, p, _ in states[s]["to"] if p > 0]
    assert "Rainy" not in reach and "Overcast" not in reach
    # the world opens as the marine layer has just broken into cloud; clear by the
    # afternoon, and the layer builds again after midnight. The machine has no
    # clock: one round of the three states adds up to a day, so the rhythm holds
    # from the stock 09:36 start and from a scenario's 08:00 alike, and still
    # after a week.
    assert start == "Cloudy"
    round_ = {"Cloudy": "Clear", "Clear": "MarineLayer", "MarineLayer": "Cloudy"}
    loop = 0
    for state, dest in round_.items():
        assert [d for d, _p, _t in states[state]["to"]] == [dest]
        loop += (sum(states[state]["dur"]) + sum(states[state]["to"][0][2])) / 2
    assert loop == pytest.approx(24.0)
    for start_hour in (9.6, 8.0):
        for days in (1, 7):
            by_hour = np.mean([_marine_by_hour(states, start, days, seed, start_hour) for seed in range(60)], axis=0)
            assert by_hour[11:20].max() < 0.1, (start_hour, days, by_hour.round(2))     # no fog by day
            assert by_hour[3:6].min() > 0.55, (start_hour, days, by_hour.round(2))      # marine layer before dawn


def _make_weather():
    spec = importlib.util.spec_from_file_location(
        "make_weather", os.path.join(ROOT, "enfusion", "tools", "make_weather.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _items(text):
    """{list: {(id, component): [(x, value), ...]}} of the sky lists in a text."""
    out = {}
    for name, body in re.findall(r"^ +(\w+Params) \{\n([^{}]*?)\n? +\}", text, re.M):
        v = [float(x) for x in body.split()]
        assert len(v) % 5 == 0, name
        keys = out.setdefault(name, {})
        for i in range(0, len(v), 5):
            item, comp, n, x, value = v[i:i + 5]
            at = keys.setdefault((int(item), int(comp)), [])
            assert len(at) == n, f"{name}: item {item} key {n} out of order"
            at.append((x, value))
    return out


def test_the_shipped_weather_is_what_make_weather_writes():
    made = _make_weather().build(lambda name: _read(WEATHER, name))
    assert len(made) == 7
    for name, text in made.items():
        assert text == _read(WEATHER, name), f"{name}: run enfusion/tools/make_weather.py"


def test_marine_layer_is_a_low_closed_deck_with_light_wind():
    v = _read(WEATHER, "BB_Variant_MarineLayer.conf")
    assert v.startswith('WeatherVariant {\n VariantName "Stratus"\n')
    assert v.count("{") == v.count("}")
    num = lambda key: float(re.search(r"^\s+%s (\S+)$" % key, v, re.M).group(1))
    # inside the fog seen working in the stock Rainy preview (0.3 to 0.6), or lighter
    assert 0.15 <= num("FogMinAmount") < num("FogMaxAmount") <= 0.6
    assert (num("WindSpeedMin"), num("WindSpeedMax")) == (1, 4)
    assert "RainIntensity" not in v                                     # no rain in the marine layer
    assert '"{6B7E21C4D5A90312}Terrains/BiomeBrain/WeatherPresets/BB_MarineLayer_items.conf"' in v
    text = _read(WEATHER, "BB_MarineLayer_items.conf")
    assert text.startswith('WeatherItems : "{22BB8FE416F87D7B}Terrains/Common/WeatherPresets/StateMachine/Items/Variant_Clear_items.conf" {')
    clouds = _items(text)["CloudsParams"]
    base, top = clouds[44, 0][0][1], clouds[44, 1][0][1]
    # 500 m: the lowest base the editor takes; under 900 m thick it drew as puffs
    assert base == 500 and 1200 <= top <= 1600
    # closed at every hour, as stock overcast: a curve over the sun angle came
    # out inverted in the game, so the machine's hours clear it instead
    assert clouds[55, 0] == [(0.5, 2.0)]
    # the shaded side of the deck is near grey, not the stock blue (it drew as a
    # blue sky at 07:00), and the mist does not wait for a fog amount
    for x in (0, 1):
        rgb = [clouds[56, c][x][1] for c in range(3)]
        assert max(rgb) - min(rgb) <= 0.1, rgb
    assert {v for _x, v in _items(text)["FogEntityParams"][64, 0]} == {0.6}
    # clear weather has no fog of its own: 0.03 of it made the sky milky
    assert "WeatherFogPattern" not in _machine("Summer")[3].split('StateName "Cloudy"')[0]
    # clear weather holds the deck's heights, so the deck thins where it is
    for season in ("Summer", "Shoulder", "IndianSummer"):
        clear = _items(_machine(season)[3].split('StateName "Cloudy"')[0])["CloudsParams"]
        assert (clear[44, 0], clear[44, 1]) == (clouds[44, 0], clouds[44, 1])


@pytest.mark.parametrize("season", list(TARGETS))
def test_the_coast_wind(season):
    text = _machine(season)[3]
    def variant(state):
        return re.search(r'StateName "%s"\n.*?(WeatherVariant0 .*?)^   WeatherVariant1' % state, text, re.S | re.M).group(1)
    def wind(state):
        f = dict(re.findall(r"^\s+Wind(\w+) (\S+)$", variant(state), re.M))
        lo, hi = float(f["AngleMin"]), float(f["AngleMax"])
        assert 0 <= lo < hi <= 1 and hi - lo < 0.1                # one narrow range, no wrap past north
        # the config counts a turn from north toward east, the heading blown toward
        # (measured in the game: GetWindDirection = value x 360, breakers on the lee)
        return float(f["SpeedMin"]), float(f["SpeedMax"]), 360 * (lo + hi) / 2
    assert wind("Clear")[2] == pytest.approx(135, abs=2)      # north-west: blows toward the south-east
    assert wind("Rainy")[2] == pytest.approx(350, abs=2)      # storms blow up the coast from the south
    assert (2 if season == "IndianSummer" else 3) <= wind("Clear")[0] < wind("Clear")[1] <= 8
    if season == "Winter":
        assert wind("Rainy")[:2] == (10, 15) and wind("Overcast")[2] == pytest.approx(350, abs=2)
        assert "RainIntensityMax 1\n" in variant("Rainy")
    # every override names the part it changes by the id it has in the stock variant
    for state, guid in (("Clear", "5588C3235D66E504"), ("Cloudy", "5588AC8D6DA8EB85"),
                        ("Overcast", "5588AC8D6DAADDD5"), ("Rainy", "55888E8D20E30B1B")):
        assert 'WeatherWindPattern "{%s}"' % guid in variant(state)


# --------------------------------------------------------------------------- #
# the Workbench plugin (text only: nothing here can compile it)
# --------------------------------------------------------------------------- #
def test_plugin_gives_the_new_air_to_new_worlds_only():
    c = _read(PLUGIN, "BB_Features.c")
    env = c[c.index("void ApplyEnvironment("):c.index("//! First entity whose class name is cls")]
    # other profiles keep the stock grey fog; the coast preset turns it blue-white
    assert '"Color=0.5 0.5 0.5 0"' in env and '"ColorBack=0.4 0.4 0.4 0"' in env
    coast = env[env.index('if (environment == "ca-coast")'):]
    assert '"Color=0.47 0.50 0.55 0"' in coast[:200] and '"ColorBack=0.29 0.42 0.54 0"' in coast[:200]
    # what Biome Brain's worlds did not have before goes to a world with no
    # light yet (a new one): an existing world keeps the air it has
    guard = env.index("bool fresh = true;")
    assert env.index('FindByClass("GenericWorldLightEntity")', guard) < env.index("BeginEntityAction")
    for line in ('SetIfEmpty(world, "LensFlaresConfig"', 'SetIfEmpty(world, "ShoreWetnessHeightAbove"',
                 'AddPrefabOnce("EnvironmentProbe"'):
        at = env.index(line)
        assert "if (fresh)" in env[env.rindex("\n\t\tif (", 0, at):at], line
    # the creeks' wet band is ours to set (ShoreWetness per river): in every world,
    # with the values all stock islands share
    for key, v in (("HeightAbove", "0"), ("FadeAbove", "0.1"), ("HeightBelow", "0"),
                   ("FadeBelow", "1.6"), ("FadeCoef", "1")):
        at = env.index(f'SetIfEmpty(world, "RiverWetness{key}", "{v}")')
        assert at < env.index("if (fresh)")
    # the ocean is Biome Brain's own already and is left as it was
    assert "BB_Ocean_01.emat" in env and "BB_OceanSimSwell_01.emat" in env
    # the import passes the profile's preset on; the map's own weather is set
    # only when the manifest names one
    plug = _read(PLUGIN, "BB_ImportBundlePlugin.c")
    assert 'features.ApplyEnvironment(features.ManifestField(dir, "environment"));' in plug
    loc = c[c.index("void ApplyLocation("):c.index("protected float GroundY(")]
    assert 'StringField(all, "weather_machine")' in loc and '"WeatherStateMachine=" + machine' in loc
    assert "if (!machine.IsEmpty())" in loc
