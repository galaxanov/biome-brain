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


# --- the town catalogue (output.objects.town) ---------------------------------
# A town profile (Carmel) picks its buildings from these models by the role of
# each outline (a house, a shop, a church...), not from the size buckets above.
# Row: (resource, size along the model's X m, size along its Z m, centre offset
# X, centre offset Z, nested entities, kind, top m, base m). Sizes, offsets,
# top (highest point over the pivot) and base (lowest point of the mesh, the
# foundation, under the pivot; negative) are the bounding box of the prefab's
# own mesh, read from the game's .pak files as the rows above were (Cottage_E_01
# comes out 6.0 x 9.35, centre 0.1/0.51, as above); nested entities are the
# child entities of the prefab chain, counted from the same files (the counts
# above differ from these by 0-5). Not looked at in Workbench yet.
# Kinds: house (one storey or one and a half), house2 (two storeys), shop,
# church, chapel, civic (town hall, offices), school, fire (fire station),
# hotel, outbuilding (garages, sheds, workshops). The Everon town and village
# houses stand in for Carmel's cottages: nothing in the game is Californian.
TOWN_ROWS = (
    # house
    ("{9562159FDE627B33}Prefabs/Structures/Recreation/Houses/Cottage_E_01/Cottage_E_01.et",
     6.0, 9.35, 0.1, 0.51, 26, "house", 5.08, -2.26),
    ("{C212C8AC6001F002}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01.et",
     13.5, 7.13, 0.86, -0.03, 76, "house", 8.39, -1.93),
    ("{748640C90A664E29}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01_panels.et",
     13.5, 7.13, 0.86, -0.03, 74, "house", 8.39, -1.93),
    ("{4459413B98E2C9AD}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I02/House_Wooden_E_1I02.et",
     14.77, 13.05, 1.18, 1.28, 193, "house", 7.4, -4.63),
    ("{EDBC0E94793BA9F1}Prefabs/Structures/Houses/Village/House_Village_E_1I01/House_Village_E_1I01.et",
     9.9, 12.47, -0.14, 0.16, 121, "house", 10.91, -4.37),
    ("{322D245123EEDC90}Prefabs/Structures/Houses/Village/House_Village_E_1I01/House_Village_E_1I01_V2.et",
     9.9, 12.47, -0.14, 0.16, 121, "house", 10.91, -4.37),
    ("{B27AF198E146D70D}Prefabs/Structures/Houses/Village/House_Village_E_1I01/House_Village_E_1I01_beige.et",
     9.9, 12.47, -0.14, 0.16, 121, "house", 10.91, -4.37),
    ("{6E38A03731914D8F}Prefabs/Structures/Houses/Village/House_Village_E_1I01/House_Village_E_1I01_beige_V2.et",
     9.9, 12.47, -0.14, 0.16, 121, "house", 10.91, -4.37),
    ("{92AC652FED0FC35A}Prefabs/Structures/Houses/Village/House_Village_E_1I02/House_Village_E_1I02_white.et",
     10.97, 20.5, 0.59, -1.01, 233, "house", 11.16, -6.0),
    ("{8ACC8A8EB87A28FF}Prefabs/Structures/Houses/Village/House_Village_E_1I03/House_Village_E_1I03.et",
     15.34, 25.52, -1.59, 0.09, 328, "house", 10.29, -5.95),
    ("{6A5434912CBD0296}Prefabs/Structures/Houses/Village/House_Village_E_1I03/House_Village_E_1I03_yellow.et",
     15.34, 25.52, -1.59, 0.09, 328, "house", 10.29, -5.95),
    ("{230EB641379A24C0}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04sf.et",
     21.1, 11.06, -0.02, -0.17, 176, "house", 11.34, -5.05),
    ("{9EC1D8CA0391BF16}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04sf_green.et",
     21.1, 11.06, -0.02, -0.17, 184, "house", 11.34, -5.05),
    ("{4942F5A04C472230}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04sf_red.et",
     21.1, 11.06, -0.02, -0.17, 177, "house", 11.34, -5.05),
    ("{751E011171780C2E}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04sr.et",
     21.1, 11.06, -0.02, -0.17, 175, "house", 11.34, -5.05),
    ("{5D91774D9139FF87}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04sr_green.et",
     21.1, 11.06, -0.02, -0.17, 174, "house", 11.34, -5.05),
    ("{9A87AD2E3BA2C7FA}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04sr_red.et",
     21.1, 11.06, -0.02, -0.17, 171, "house", 11.34, -5.05),
    ("{2A0D72C46FDCD368}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04t.et",
     20.07, 11.06, -0.53, -0.17, 171, "house", 11.34, -5.05),
    ("{F874C1A05BB6FE2D}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04t_green.et",
     20.07, 11.06, -0.53, -0.17, 187, "house", 11.34, -5.05),
    ("{1E6FF35236AFF31C}Prefabs/Structures/Houses/Village/House_Village_E_1I04/House_Village_E_1I04t_red.et",
     20.07, 11.06, -0.53, -0.17, 187, "house", 11.34, -5.05),
    ("{60333F74EE12B52F}Prefabs/Structures/Houses/Village/House_Village_E_1I05/House_Village_E_1I05s.et",
     26.68, 11.16, -0.38, 0.0, 214, "house", 10.77, -8.94),
    ("{6ABF4CB2949CB4DE}Prefabs/Structures/Houses/Village/House_Village_E_1I05/House_Village_E_1I05t.et",
     24.71, 11.16, 0.61, 0.0, 221, "house", 10.77, -8.94),
    ("{AD57E850A575A54F}Prefabs/Structures/Houses/Village/House_Village_E_1I06/House_Village_E_1I06.et",
     18.3, 14.02, -1.53, -1.32, 256, "house", 12.52, -4.03),
    ("{6A14F65DCEBC58E9}Prefabs/Structures/Houses/Village/House_Village_E_1I06/House_Village_E_1I06_brown.et",
     18.3, 14.02, -1.53, -1.32, 280, "house", 12.52, -4.03),
    ("{A5852E783291D18A}Prefabs/Structures/Houses/Village/House_Village_E_1I06/House_Village_E_1I06_white.et",
     18.3, 14.02, -1.53, -1.32, 280, "house", 12.52, -4.03),
    ("{D424A3CD07F7A6F0}Prefabs/Structures/Houses/Village/House_Village_E_1I08/House_Village_E_1I08t.et",
     18.88, 10.18, -0.0, -0.0, 179, "house", 10.35, -7.0),
    ("{6A4927BB36DFC030}Prefabs/Structures/Houses/Village/House_Village_E_1I08/House_Village_E_1I08t_white.et",
     18.88, 10.18, -0.0, -0.0, 179, "house", 10.35, -7.0),
    ("{6841057AF0A8B904}Prefabs/Structures/Houses/Village/House_Village_E_1L01/House_Village_E_1L01.et",
     20.23, 19.29, 4.11, 2.23, 225, "house", 11.89, -6.0),
    ("{DE43119351D125AC}Prefabs/Structures/Houses/Village/House_Village_E_1L02/House_Village_E_1L02t.et",
     20.57, 25.62, 0.22, 7.34, 218, "house", 11.54, -5.05),
    ("{B2172573ED15AA82}Prefabs/Structures/Houses/Village/House_Village_E_1L03/House_Village_E_1L03t.et",
     25.88, 25.62, 0.24, 7.51, 326, "house", 11.39, -6.45),
    ("{2A0DFE1E88D6D508}Prefabs/Structures/Houses/Village/House_Village_E_1L03/House_Village_E_1L03t_yellow.et",
     25.88, 25.62, 0.24, 7.51, 328, "house", 11.39, -6.45),
    ("{BEF9077AF9F93AE7}Prefabs/Structures/Houses/Village/House_Mountain_E_1I01/House_Mountain_E_1I01.et",
     24.7, 13.52, -0.13, -0.35, 216, "house", 8.88, -5.89),
    ("{678574044F58E1CA}Prefabs/Structures/Houses/Village/House_Mountain_E_1I01/House_Mountain_E_1I01_short.et",
     17.54, 11.57, -3.71, 0.63, 176, "house", 8.88, -5.89),
    ("{CD370ECB385DE67A}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01.et",
     16.18, 21.21, -2.22, 1.07, 217, "house", 11.26, -4.5),
    ("{87D032F62D9FF82F}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01_Green.et",
     16.18, 21.21, -2.22, 1.07, 217, "house", 11.26, -4.5),
    ("{18B2439FBF6CADFD}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01_Wood.et",
     16.18, 21.21, -2.22, 1.07, 217, "house", 11.26, -4.5),
    ("{ACCE1E281C0C1DAB}Prefabs/Structures/Houses/Prefabricated/House_Prefab_2I02/House_Prefab_2I02t.et",
     9.95, 15.08, -0.33, 0.93, 195, "house", 11.59, -4.17),
    # house2
    ("{A43A9D7D878F6EC0}Prefabs/Structures/Houses/Prefabricated/House_Prefab_2I01/House_Prefab_2I01_v1.et",
     16.65, 13.43, 2.25, -0.1, 200, "house2", 11.54, -4.8),
    ("{34D88C9132A17F8F}Prefabs/Structures/Houses/Prefabricated/House_Prefab_2I01/House_Prefab_2I01_v2.et",
     16.65, 13.43, 2.25, -0.1, 218, "house2", 11.54, -4.8),
    ("{5CADC96916FF1CC4}Prefabs/Structures/Houses/Villa/Villa_E_2I01/Villa_E_2I01.et",
     15.27, 12.72, -0.49, 1.4, 338, "house2", 14.68, -4.9),
    ("{38A5F3E4578087AB}Prefabs/Structures/Houses/Town/House_Town_E_2I01/House_Town_E_2I01.et",
     12.36, 16.76, 0.04, -0.33, 302, "house2", 15.12, -5.45),
    ("{C50CF821412A2E0F}Prefabs/Structures/Houses/Town/House_Town_E_2I01/House_Town_E_2I01_orange.et",
     12.36, 16.76, 0.04, -0.33, 302, "house2", 15.12, -5.45),
    ("{54F1C704EB440885}Prefabs/Structures/Houses/Town/House_Town_E_2I02/House_Town_E_2I02.et",
     18.51, 13.37, -0.01, -0.06, 392, "house2", 16.52, -5.74),
    ("{27CC3110521583D6}Prefabs/Structures/Houses/Town/House_Town_E_2I02/House_Town_E_2I02_v2.et",
     18.51, 13.37, -0.01, -0.06, 390, "house2", 16.52, -5.74),
    ("{E7EC0E80F0645DFE}Prefabs/Structures/Houses/Town/House_Town_E_2I03/House_Town_E_2I03.et",
     20.33, 12.6, -0.02, 0.05, 438, "house2", 16.45, -6.0),
    ("{F29BECBA5BAFB1B6}Prefabs/Structures/Houses/Town/House_Town_E_2I03/House_Town_E_2I03_v2.et",
     20.33, 12.6, -0.02, 0.05, 454, "house2", 16.45, -6.0),
    # shop
    ("{92E8F78BCF17D93D}Prefabs/Structures/Commercial/Shops/ShopHouse_E_2l01/ShopHouse_E_2I01t_clothesstore.et",
     12.36, 16.76, 0.04, -0.33, 195, "shop", 15.12, -5.45),
    ("{FF48B5059EB0AC65}Prefabs/Structures/Commercial/Shops/ShopHouse_E_2l01/ShopHouse_E_2I01t_drugstore.et",
     12.36, 16.76, 0.04, -0.33, 230, "shop", 15.12, -5.45),
    ("{F51B9B9BD15BBE64}Prefabs/Structures/Commercial/Shops/ShopHouse_E_2l01/ShopHouse_E_2I01t_householdwares.et",
     12.36, 16.76, 0.04, -0.33, 239, "shop", 15.12, -5.45),
    ("{7A1C57051B31036D}Prefabs/Structures/Commercial/Shops/ShopHouse_E_2l01/ShopHouse_E_2I01t_shoestore.et",
     12.36, 16.76, 0.04, -0.33, 230, "shop", 15.12, -5.45),
    ("{DD6953233EB10B88}Prefabs/Structures/Commercial/Pubs/PubVillage_E_1L01/PubVillage_E_1L01.et",
     16.46, 13.8, -0.0, 0.0, 224, "shop", 11.15, -5.83),
    ("{1B68F3EE279C97A1}Prefabs/Structures/Commercial/Pubs/PubVillage_E_2L01/PubVillage_E_2L01_V1.et",
     17.87, 16.97, -0.55, -1.18, 455, "shop", 11.06, -6.2),
    ("{C7B11EF2ABFDF49F}Prefabs/Structures/Commercial/Pubs/PubVillage_E_2L01/PubVillage_E_2L01_V2.et",
     17.87, 16.97, -0.55, -1.18, 455, "shop", 11.06, -6.2),
    ("{CFE8511B2B7E8AAA}Prefabs/Structures/Commercial/Shops/ShopModern_E_01/ShopModern_E_01.et",
     24.37, 19.84, 0.73, -3.65, 369, "shop", 5.78, -6.0),
    ("{51F233A0BA73532A}Prefabs/Structures/Industrial/Houses/Office_E_01/Office_E_01.et",
     17.02, 15.03, -0.3, -0.14, 254, "shop", 10.57, -6.0),
    ("{B57077CC7F07D01D}Prefabs/Structures/Industrial/Houses/Office_06/Office_E_06.et",
     44.28, 17.75, 0.94, 1.13, 506, "shop", 9.9, -4.0),
    # church
    ("{40BE566C8F18D8B3}Prefabs/Structures/Cultural/Churches/Church_01/Church_01_white.et",
     19.99, 33.76, 1.86, 1.8, 206, "church", 41.37, -6.0),
    ("{22D7D4C89F6AEDDF}Prefabs/Structures/Cultural/Churches/Church_01/Church_01_yellow.et",
     19.99, 33.76, 1.86, 1.8, 206, "church", 41.37, -6.0),
    ("{0FD764569422DBA7}Prefabs/Structures/Cultural/Churches/ChurchSmall_E_01/ChurchSmall_E_01.et",
     15.45, 22.26, 0.0, -1.64, 66, "church", 23.96, -1.94),
    # chapel
    ("{5378B50CC2AC5F2A}Prefabs/Structures/Cultural/Chapels/Chapel_01/Chapel_01_white.et",
     4.66, 4.66, 0.01, -0.07, 4, "chapel", 8.78, -1.38),
    # civic
    ("{363A616E6C64BB7F}Prefabs/Structures/Services/Government/MunicipalOffice_E_01/MunicipalOffice_E_01.et",
     24.06, 17.76, 0.36, 0.56, 492, "civic", 14.81, -5.8),
    ("{1A774A9DF37FE9CA}Prefabs/Structures/Services/Government/MunicipalOffice_E_01/MunicipalOffice_E_01_beige.et",
     24.06, 17.76, 0.36, 0.56, 488, "civic", 14.81, -5.8),
    # school
    ("{B514DD5B90A27E78}Prefabs/Structures/Services/Government/MunicipalOffice_E_01/MunicipalOffice_E_01_school.et",
     24.06, 17.76, 0.36, 0.56, 572, "school", 14.81, -5.8),
    ("{D217E566992B77F4}Prefabs/Structures/Services/Government/MunicipalOffice_E_01/MunicipalOffice_E_01_school_v2.et",
     24.06, 17.76, 0.36, 0.56, 481, "school", 14.81, -5.8),
    # fire
    ("{E8C14F26268A4D6D}Prefabs/Structures/Services/Fire/FireStation_E_01/FireStation_E_01.et",
     15.92, 15.68, -0.18, -0.11, 172, "fire", 9.67, -4.45),
    ("{D4A317DFF3B40BFA}Prefabs/Structures/Services/Fire/FireStation_E_01/FireStation_E_01_white.et",
     15.92, 15.68, -0.18, -0.11, 172, "fire", 9.67, -4.45),
    # hotel
    ("{39FC44E47347DF5D}Prefabs/Structures/Services/Hotels/MountainHotel_01/MountainHotel_01_green.et",
     33.13, 18.87, -3.03, -5.24, 469, "hotel", 8.84, -6.01),
    ("{FC4BFDB06DC30F3F}Prefabs/Structures/Services/Hotels/MountainHotel_01/MountainHotel_01_red.et",
     33.13, 18.87, -3.03, -5.24, 502, "hotel", 8.84, -6.01),
    # outbuilding
    ("{A548C1C5370D0734}Prefabs/Structures/Houses/Garage/Garage_E_01/Garage_E_01.et",
     4.91, 9.85, 0.01, 0.56, 10, "outbuilding", 3.34, -1.21),
    ("{448D2BD96AA205E4}Prefabs/Structures/Houses/Village/HouseAddon_Garage_E_01/HouseAddon_Garage_E_01.et",
     6.97, 8.15, 0.05, -0.6, 44, "outbuilding", 4.6, -2.62),
    ("{325991D9993FA95B}Prefabs/Structures/Houses/Village/HouseAddon_Shed_E_01/HouseAddon_Shed_E_01.et",
     4.87, 8.52, -0.32, -0.01, 4, "outbuilding", 5.08, -2.93),
    ("{DC1CA32A90006916}Prefabs/Structures/Houses/Village/HouseAddon_Workshop_E_01/HouseAddon_Workshop_E_01.et",
     8.1, 6.95, 0.04, -0.7, 38, "outbuilding", 4.7, -2.62),
    ("{F08D8E78433D713A}Prefabs/Structures/Houses/Shed/Shed_01/Shed_01.et",
     3.57, 2.68, 0.08, -0.06, 2, "outbuilding", 2.71, -1.42),
    ("{8590602F727399F4}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_small.et",
     3.46, 2.63, -0.01, -0.01, 6, "outbuilding", 2.72, -1.87),
    ("{D61A7F2891D457C6}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_square.et",
     4.42, 3.74, 0.02, -0.02, 14, "outbuilding", 2.73, -1.88),
    ("{24BA2E136E8815C2}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_line.et",
     6.56, 2.76, 0.02, -0.03, 6, "outbuilding", 2.7, -1.86),
    ("{6FA58B435F69B179}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_big_V1.et",
     6.47, 3.7, -0.01, -0.03, 33, "outbuilding", 2.67, -1.88),
    ("{03F1BFA3E3AD3E57}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_big_V2.et",
     7.03, 3.73, -0.02, -0.0, 18, "outbuilding", 2.76, -1.86),
    ("{EC144DD40FCC3F05}Prefabs/Structures/Houses/Shed/Shed_06/Shed_06_blue.et",
     4.24, 5.74, -0.0, 0.0, 3, "outbuilding", 3.11, -1.77),
    ("{36DF3E586EBE4E7A}Prefabs/Structures/Houses/Shed/Shed_06/Shed_06_grey.et",
     4.24, 5.74, -0.0, 0.0, 3, "outbuilding", 3.11, -1.77),
    ("{238D17E46511B19F}Prefabs/Structures/Houses/Shed/Shed_06/Shed_06_red.et",
     4.24, 5.74, -0.0, 0.0, 3, "outbuilding", 3.11, -1.77),
    ("{5F00FD9BDAD8C1A5}Prefabs/Structures/Industrial/Houses/Workshop_01/Workshop_01_Garage.et",
     8.32, 5.82, 0.21, -0.0, 35, "outbuilding", 4.13, -2.36),
    ("{F9F2F6D2BD65B719}Prefabs/Structures/Industrial/Houses/Workshop_01/Workshop_01_Side.et",
     5.44, 5.83, 0.01, -0.0, 30, "outbuilding", 4.99, -2.36),
)

TOWN_KINDS = ("house", "house2", "shop", "church", "chapel", "civic", "school", "fire",
              "hotel", "outbuilding")


def _town_model(r):
    sx, sz = r[1], r[2]
    return {"long": max(sx, sz), "short": min(sx, sz), "axis": "x" if sx >= sz else "z",
            "ox": r[3], "oz": r[4], "nested": r[5], "kind": r[6],
            "house": r[6] in ("house", "house2"), "open": False, "top": r[7], "base": r[8]}


# resource -> {"long", "short", "axis", "ox", "oz", "nested", "kind", "house",
# "open", "top", "base"}
TOWN_MODELS = {r[0]: _town_model(r) for r in TOWN_ROWS}


def town_models_of(kind: str) -> list[str]:
    """The town catalogue's models of a kind (TOWN_KINDS)."""
    return [r[0] for r in TOWN_ROWS if r[6] == kind]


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
    out = [r[0] for r in BUILDING_ROWS] + [r[0] for r in TOWN_ROWS]
    out += [p for p, _l in FENCE_PIECES + ROADSIDE_FENCE_PIECES + WALL_PIECES
            + GUARDRAIL_PIECES]
    out += list(GUARDRAIL_ALT)
    for pole, _sp, gen in POWER.values():
        out += [pole, gen]
    out += list(SITES.values()) + [FIREPLACE_LIT]
    return out
