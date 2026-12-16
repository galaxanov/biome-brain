"""Own materials stay as bright as the game's own (bixby test, 15 December 2026: a tint of
1.7 made the footbridge white in the sun). A tint multiplies the texture's linear colour."""
import os
import re

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "enfusion", "addon", "Assets", "Structures", "BiomeBrain")
# linear mean of the stock textures' colour, measured from the game's files
MEAN = {"ST_WoodPlanks_01_BCR": (0.185, 0.177, 0.166), "ST_Concrete_Wood_01_BCR": (0.466, 0.457, 0.447),
        "ST_Concrete_Clean_01_BCR": (0.425, 0.404, 0.376), "ST_Concrete_Mid_01_BCR": (0.443, 0.438, 0.428),
        "Road_Asphalt_E_01_BCR": (0.076, 0.074, 0.072)}


def layers(text):
    for n in ("", "2"):
        c = re.search(rf"^ Color{n} (\S+) (\S+) (\S+) 1$", text, re.M)
        t = re.search(rf'^ BCRMap{n} "\{{\w+\}}[^"]*/(\w+)\.edds"', text, re.M)
        if t:
            yield [float(v) for v in c.groups()], t.group(1)


def read(path):
    with open(os.path.join(DATA, path), encoding="utf-8") as f:
        return f.read()


def test_timber_and_concrete_are_no_brighter_than_stock():
    seen = 0
    for root, _dirs, files in os.walk(DATA):
        for f in files:
            if not f.endswith(".emat") or "_Line_" in f:         # paint is bright
                continue
            for tint, tex in layers(read(os.path.join(root, f))):
                albedo = [a * b for a, b in zip(tint, MEAN[tex])]
                assert max(tint) <= 1 and 0.02 < max(albedo) < 0.15, (f, tex, albedo)
                seen += 1
    assert seen >= 8


def test_no_tan_boulder_is_tinted_over_one():
    d = os.path.join(DATA, "..", "..", "Rocks", "BiomeBrain", "TanBoulder_01", "Data")
    for n in ("01", "02", "03", "MLOD"):
        with open(os.path.join(d, f"BB_TanBoulder_{n}.emat"), encoding="utf-8") as f:
            tints = re.findall(r"^ Color2? (\S+) (\S+) (\S+) 1$", f.read(), re.M)
        assert tints and all(float(v) < 1 for t in tints for v in t), n


def test_the_sand_is_no_brighter_than_stock_concrete():
    """The same 0.15 of the light at most; ST_Dirt_Sand_BCR reflects 0.618 of it."""
    for n in ("BB_Sand_01", "BB_WetSand_01"):
        with open(os.path.join(DATA, "..", "..", "..", "Terrains", "BiomeBrain", n + ".emat"), encoding="utf-8") as f:
            tint = [float(v) for v in re.search(r"^ Color (\S+) (\S+) (\S+) 1$", f.read(), re.M).groups()]
        assert 0.02 < max(tint) * 0.618 < 0.15, n


def test_the_deck_has_the_road_s_colours():
    """Road_Asphalt_E_01, and Runway_Line50_01 with its yellow twin, as the game has them."""
    d = "BixbyBridge_01/Data/BB_Bixby_"
    for name, tint in (("Asphalt_01", "0.753 0.753 0.753"), ("Line_White_01", "0.49 0.459 0.424"),
                       ("Line_Yellow_01", "0.333 0.204 0")):
        assert f" Color {tint} 1\n" in read(f"{d}{name}.emat"), name
    assert " RoughnessScale 1.05\n" in read(d + "Asphalt_01.emat")
