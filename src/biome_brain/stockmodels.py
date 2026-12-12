"""Models that ship with Arma Reforger, for the object export (objects.py).

Every name is a full resource name, "{GUID}path", checked against the game's
own resource database (resourceDatabase.rdb, Reforger 1.x). Sizes are the
bounding box of the model, read from the game files; they include roof
overhang and steps. None of this was measured in Workbench: if a model sits
turned or shifted on its footprint, fix its row here.

A building row is (resource, long side m, short side m, the model axis its
long side lies on, centre offset X, centre offset Z, nested entities, house).
  * axis: "x" or "z". Yaw 0 points the model's +Z north and +X east.
  * centre offset: where the middle of the model is, from its pivot, in model
    metres. The exporter shifts the pivot so the middle lands on the footprint.
  * nested entities: the doors, windows and furniture a client loads with the
    model. A furnished house is 70-350 entities; a shed is 1-40.
  * house: a dwelling. Everything else is an outbuilding (shed, garage, barn).
A model whose name says it has no walls (`nowalls`) is marked open: it is
never what a house outline turns into when plain models are asked for.
"""
from __future__ import annotations

_S = "Prefabs/Structures/"

BUILDING_ROWS = (
    ("{9562159FDE627B33}Prefabs/Structures/Recreation/Houses/Cottage_E_01/Cottage_E_01.et",
     9.35, 6.0, "z", 0.1, 0.51, 26, True),
    ("{C212C8AC6001F002}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01.et",
     13.5, 7.13, "x", 0.86, -0.03, 76, True),
    ("{748640C90A664E29}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01_panels.et",
     13.5, 7.13, "x", 0.86, -0.03, 75, True),
    ("{4459413B98E2C9AD}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I02/House_Wooden_E_1I02.et",
     14.77, 13.05, "x", 1.18, 1.28, 192, True),
    ("{ACCE1E281C0C1DAB}Prefabs/Structures/Houses/Prefabricated/House_Prefab_2I02/House_Prefab_2I02t.et",
     15.08, 9.95, "z", -0.33, 0.93, 196, True),
    ("{A43A9D7D878F6EC0}Prefabs/Structures/Houses/Prefabricated/House_Prefab_2I01/House_Prefab_2I01_v1.et",
     16.65, 13.43, "x", 2.25, -0.1, 195, True),
    ("{34D88C9132A17F8F}Prefabs/Structures/Houses/Prefabricated/House_Prefab_2I01/House_Prefab_2I01_v2.et",
     16.65, 13.43, "x", 2.25, -0.1, 213, True),
    ("{CD370ECB385DE67A}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01.et",
     21.21, 16.18, "z", -2.22, 1.07, 218, True),
    ("{87D032F62D9FF82F}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01_Green.et",
     21.21, 16.18, "z", -2.22, 1.07, 218, True),
    ("{18B2439FBF6CADFD}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01_Wood.et",
     21.21, 16.18, "z", -2.22, 1.07, 218, True),
    ("{F08D8E78433D713A}Prefabs/Structures/Houses/Shed/Shed_01/Shed_01.et",
     3.57, 2.68, "x", 0.08, -0.06, 3, False),
    ("{8590602F727399F4}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_small.et",
     3.46, 2.63, "x", -0.01, -0.01, 6, False),
    ("{D61A7F2891D457C6}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_square.et",
     4.42, 3.74, "x", 0.02, -0.02, 14, False),
    ("{24BA2E136E8815C2}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_line.et",
     6.56, 2.76, "x", 0.02, -0.03, 6, False),
    ("{6FA58B435F69B179}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_big_V1.et",
     6.47, 3.7, "x", -0.01, -0.03, 34, False),
    ("{03F1BFA3E3AD3E57}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_big_V2.et",
     7.03, 3.73, "x", -0.02, 0.0, 19, False),
    ("{8597237EA3C59701}Prefabs/Structures/Houses/Shed/Shed_03/Shed_03.et",
     6.84, 3.89, "x", 0.0, 0.0, 1, False),
    ("{EF96889E35217E1E}Prefabs/Structures/Houses/Shed/Shed_03/Shed_03_wide.et",
     12.35, 3.89, "x", -0.02, -0.03, 1, False),
    ("{EC144DD40FCC3F05}Prefabs/Structures/Houses/Shed/Shed_06/Shed_06_blue.et",
     5.74, 4.24, "z", 0.0, 0.0, 4, False),
    ("{36DF3E586EBE4E7A}Prefabs/Structures/Houses/Shed/Shed_06/Shed_06_grey.et",
     5.74, 4.24, "z", 0.0, 0.0, 4, False),
    ("{238D17E46511B19F}Prefabs/Structures/Houses/Shed/Shed_06/Shed_06_red.et",
     5.74, 4.24, "z", 0.0, 0.0, 4, False),
    ("{325991D9993FA95B}Prefabs/Structures/Houses/Village/HouseAddon_Shed_E_01/HouseAddon_Shed_E_01.et",
     8.52, 4.87, "z", -0.32, -0.01, 5, False),
    ("{A548C1C5370D0734}Prefabs/Structures/Houses/Garage/Garage_E_01/Garage_E_01.et",
     9.85, 4.91, "z", 0.01, 0.56, 11, False),
    ("{448D2BD96AA205E4}Prefabs/Structures/Houses/Village/HouseAddon_Garage_E_01/HouseAddon_Garage_E_01.et",
     8.15, 6.97, "z", 0.05, -0.6, 45, False),
    ("{DC1CA32A90006916}Prefabs/Structures/Houses/Village/HouseAddon_Workshop_E_01/HouseAddon_Workshop_E_01.et",
     8.1, 6.95, "x", 0.04, -0.7, 39, False),
    ("{C4FD5AA3368F166C}Prefabs/Structures/Industrial/Sheds/ShedMetal_03/ShedMetal_03_v1.et",
     11.24, 5.52, "x", 0.18, 0.02, 1, False),
    ("{F9F2F6D2BD65B719}Prefabs/Structures/Industrial/Houses/Workshop_01/Workshop_01_Side.et",
     5.83, 5.44, "z", 0.01, 0.0, 31, False),
    ("{5F00FD9BDAD8C1A5}Prefabs/Structures/Industrial/Houses/Workshop_01/Workshop_01_Garage.et",
     8.32, 5.82, "x", 0.21, 0.0, 34, False),
    ("{CFF7F6F7042AFFEF}Prefabs/Structures/Industrial/Houses/Workshop_01/Workshop_01_Main.et",
     12.15, 7.57, "x", -0.12, 0.12, 67, False),
    ("{4DC0293EF161C898}Prefabs/Structures/Industrial/Houses/Workshop_02/Workshop_02.et",
     15.47, 8.92, "z", -0.02, -1.54, 73, False),
    ("{F5A2DC0597B53E19}Prefabs/Structures/Agriculture/Barn/Barn_E_02/Barn_E_02.et",
     9.46, 8.53, "x", -0.08, -0.1, 6, False),
    ("{C363B659675041BA}Prefabs/Structures/Agriculture/Barn/Barn_E_03/Barn_E_03_closed.et",
     17.8, 7.29, "x", -0.22, 0.0, 33, False),
    ("{66F1A0049CC2F5BD}Prefabs/Structures/Agriculture/Barn/Barn_E_03/Barn_E_03_open.et",
     17.8, 7.29, "x", -0.22, 0.0, 34, False),
    ("{99F6E8E52B71B137}Prefabs/Structures/Agriculture/Barn/Barn_E_01/Barn_E_01.et",
     15.12, 10.77, "x", 0.0, -0.05, 41, False),
    ("{5943A8F87263D906}Prefabs/Structures/Agriculture/Barn/Barn_E_01/Barn_E_01_old.et",
     15.12, 10.77, "x", 0.0, -0.05, 41, False),
    ("{10297A86E459E9D4}Prefabs/Structures/Agriculture/Barn/Barn_E_01/Barn_E_01_white.et",
     15.12, 10.77, "x", 0.0, -0.05, 41, False),
    ("{DEBC2FB8DA61B83E}Prefabs/Structures/Industrial/Sheds/ShedMetal_02/ShedMetal_02_short_nowalls.et",
     16.25, 11.24, "x", 0.11, 0.09, 1, False),
    ("{FD627D9924A59061}Prefabs/Structures/Industrial/Sheds/ShedMetal_02/ShedMetal_02_long_walls.et",
     31.02, 11.24, "x", -0.05, 0.09, 5, False),
    ("{0C55DFF2B0385FFE}Prefabs/Structures/Agriculture/Hayloft/Hayloft_E_01/Hayloft_E_01_wood.et",
     24.94, 18.71, "x", 0.12, 0.04, 104, False),
    ("{EC63F328F15AD3AF}Prefabs/Structures/Agriculture/Hayloft/Hayloft_E_01/Hayloft_E_01_metal.et",
     25.13, 18.71, "x", -0.82, -0.04, 128, False),
    ("{B15E04A8710481BE}Prefabs/Structures/Agriculture/ShedMetal_04/ShedMetal_04.et",
     42.75, 16.22, "z", 0.0, 0.0, 1, False),
    ("{12310677867A85D4}Prefabs/Structures/Industrial/Houses/Warehouse_01/Warehouse_01.et",
     41.26, 19.23, "x", 0.17, 1.34, 214, False),
    ("{4E0845B85F4535D8}Prefabs/Structures/Agriculture/CowShed/CowShed_E_01/CowShed_E_01_short.et",
     46.66, 19.56, "z", 0.57, 1.91, 307, False),
    ("{8ED47AC94995D71A}Prefabs/Structures/Agriculture/CowShed/CowShed_E_01/CowShed_E_01_long.et",
     70.56, 19.71, "z", 0.54, -10.04, 350, False),
)

# resource -> {"long", "short", "axis", "ox", "oz", "nested", "house", "open"}
BUILDING_MODELS = {
    r[0]: {"long": r[1], "short": r[2], "axis": r[3], "ox": r[4], "oz": r[5],
           "nested": r[6], "house": r[7], "open": "nowalls" in r[0]}
    for r in BUILDING_ROWS
}


def buildings_for(bucket: str, buckets) -> list[str]:
    """The default models of a size bucket: those whose own footprint (long x
    short side) falls in it. `buckets` is objects.SIZE_BUCKETS."""
    out = []
    lo = 0.0
    for hi, key in buckets:
        if key == bucket:
            out = [r[0] for r in BUILDING_ROWS if lo < r[1] * r[2] <= hi]
        lo = hi
    return out


def short_name(resource: str) -> str:
    """'Shed_01' from '{GUID}Prefabs/.../Shed_01.et'."""
    return resource.rsplit("/", 1)[-1].rsplit(".", 1)[0]


# --- pieces laid end to end along a line: (resource, length m) --------------
# Each runs along the model's +X from a pivot at its start (the tested pole
# fence does), so its yaw is the line's bearing + 270.
_FENCE = _S + "Walls/Pole/PoleFence_01/"
FENCE_PIECES = (
    ("{AE971BD9E187C0F8}" + _FENCE + "PoleFence_01_6m_A.et", 6.0),
    ("{C2C32F395D434FD6}" + _FENCE + "PoleFence_01_6m_B.et", 6.0),
    ("{AF1A678815A3E17A}" + _FENCE + "PoleFence_01_6m_C.et", 6.0),
    ("{46C94CC89A608559}" + _FENCE + "PoleFence_01_3m.et", 3.0),
)
# Road-side fences (roadfence.py): the real ones are wooden posts about 1.2 m
# high, 4-5 m apart, with wire. The game has no plain post-and-wire fence (its
# wire fences are the military NetFence_USSR); PoleFence_02 is the nearest:
# a light wooden fence 1.25 m high in 4 m and 8 m pieces (fewer pieces per
# metre than PoleFence_01), the same destructible prop class, built along +X
# from its pivot like PoleFence_01. Not yet looked at in Workbench.
_FENCE2 = _S + "Walls/Pole/PoleFence_02/"
ROADSIDE_FENCE_PIECES = (
    ("{8A96055ECB4E0721}" + _FENCE2 + "PoleFence_02_8m_A.et", 8.0),
    ("{E6C231BE778A880F}" + _FENCE2 + "PoleFence_02_8m_B.et", 8.0),
    ("{035E7D477B6F1F64}" + _FENCE2 + "PoleFence_02_8m_C.et", 8.0),
    ("{3E6A587F0E039653}" + _FENCE2 + "PoleFence_02_8m_D.et", 8.0),
    ("{A0034468130DC93D}" + _FENCE2 + "PoleFence_02_4m_A.et", 4.0),
    ("{CC577088AFC94613}" + _FENCE2 + "PoleFence_02_4m_B.et", 4.0),
)
# dry stone, 1.2 m high and about 2 m thick: a field wall, not a garden wall
_WALL = _S + "Walls/Stone/StoneWall_01/"
WALL_PIECES = (
    ("{EEE23553967B32A8}" + _WALL + "StoneWall_01_8m.et", 8.0),
    ("{20304FC74D23C37F}" + _WALL + "StoneWall_01_4m_A.et", 4.0),
    ("{781EA3F923020334}" + _WALL + "StoneWall_01_4m_B.et", 4.0),
)
_RAIL = _S + "Infrastructure/Barriers/CrashBarrier_E_01/"
GUARDRAIL_PIECES = (
    ("{B7CF685E88661983}" + _RAIL + "CrashBarrier_E_01_12m.et", 12.0),
    ("{3E32CCC5E9979C47}" + _RAIL + "CrashBarrier_E_01_6m.et", 6.0),
    ("{F24ABA1DC86025DB}" + _RAIL + "CrashBarrier_E_01_3m.et", 3.0),
)
# The crash barrier Bohemia placed on Everon (1,305 pieces), as a swap:
# lengths_m 8, 4.
GUARDRAIL_ALT = (
    "{425B3F37AE13AE3C}" + _S + "Walls/Crashbarrier/CrashBarrier_01/CrashBarrier_01_8m_V1.et",
    "{0CE7F74D834F0D7A}" + _S + "Walls/Crashbarrier/CrashBarrier_01/CrashBarrier_01_4m_V1.et",
)

# --- power: pole model, pole spacing (m), and the generator that strings
# wires between the same poles (used only with output.objects.power_wires) ---
_PWR = _S + "Infrastructure/Power/Powerlines/"
_PGEN = "Prefabs/WEGenerators/Powerline/"
POWER = {
    # power=line: a wooden pole with a cross-arm, 11 m
    "power_pole": ("{7A54E4814FBE393B}" + _PWR + "PowerLine_HV_03/PowerLine_HV_03_pole.et", 50.0,
                   "{B060731772C6D28D}" + _PGEN + "PG_PowerLine_HV_03_Wooden.et"),
    # power=minor_line: a plain 8 m wooden pole
    "power_pole_minor": ("{64EDA881A2C6291C}" + _PWR + "PowerLine_01/PowerLine_01_pole_small_hook.et", 35.0,
                         "{20E4877A07D28502}" + _PGEN + "PG_PowerLine_01_WoodenSmall.et"),
    # a line with power=tower nodes: a 15 m steel lattice pole
    "power_tower": ("{BA6809BF385C961A}" + _PWR + "PowerLine_HV_02/PowerLine_HV_02_pole.et", 80.0,
                    "{6958471456266DD6}" + _PGEN + "PG_PowerLine_HV_02_Metal.et"),
}

# --- single structures and camp furniture (objects/sites.csv) ---------------
SITES = {
    "lighthouse": "{1D75F5616BC5A335}" + _S + "Infrastructure/Naval/Lighthouse/LighthouseSmall_01/LighthouseSmall_01.et",
    # storage tanks by mapped width: under 3.5 m, to 10 m, larger
    "storage_tank_small": "{C7BE6D1395342D32}Prefabs/Props/Agriculture/WaterTank_01_v1.et",
    "storage_tank": "{D44E66C875C41446}" + _S + "Industrial/Containers/FuelTanks/FuelTank_01/FuelTank_01_green.et",
    "storage_tank_large": "{D39297A56E6648F0}" + _S + "Industrial/Containers/FuelTanks/FuelTank_03/FuelTank_03_green.et",
    "water_tower": "{A6CCEBBD4B24A35F}" + _S + "Agriculture/WaterTowers/WaterTower_01/WaterTower_01.et",
    "mast": "{6A004A8F0571D456}" + _S + "Infrastructure/Towers/TransmitterTower_01/TransmitterTower_01_small.et",
    "toilet": "{7A04C0C85BEC7916}" + _S + "Civilian/Latrine_01.et",
    "picnic_table": "{C8A5C92E74ABB5EA}Prefabs/Props/Civilian/PicnicTable/PicnicTable_01.et",
}
# The game's one campfire. Not placed by default: the prefab is lit when the
# world starts (m_eInitialLightState LIT_ON_SPAWN), with a light, a looping
# sound and network replication, and the game ships no unlit one. Whoever
# wants a burning fire beside every camp table adds a "fireplace" entry with
# this name to prefab_mapping.json.
FIREPLACE_LIT = "{D9842C11742C00CF}Prefabs/Props/Civilian/Fireplace_01.et"

# How wide each structure of SITES stands on the ground (m, the model's short
# side): two of a kind mapped closer than this are one, and a tank model is
# chosen by the mapped width (objects.site_instances).
SITE_WIDTH_M = {"lighthouse": 10.1, "storage_tank_small": 1.4, "storage_tank": 4.6,
                "storage_tank_large": 16.0, "water_tower": 7.8, "mast": 3.0}


def all_resources() -> list[str]:
    """Every resource name in this file (the tests check their form)."""
    out = [r[0] for r in BUILDING_ROWS]
    out += [p for p, _l in FENCE_PIECES + ROADSIDE_FENCE_PIECES + WALL_PIECES
            + GUARDRAIL_PIECES]
    out += list(GUARDRAIL_ALT)
    for pole, _sp, gen in POWER.values():
        out += [pole, gen]
    out += list(SITES.values()) + [FIREPLACE_LIT]
    return out
