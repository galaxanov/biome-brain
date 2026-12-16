"""Ground sizes of stock prefabs Biome Brain does not place itself, for
objects placed by hand (handplaced.footprint): the ground a hand-placed model
covers, so generated objects make room for it.

Each value is (size along the model's X m, size along its Z m, centre offset
X, centre offset Z, height m): the bounding box of the prefab's own mesh (the
nearest MeshObject in its inheritance chain), read from the game's .pak files
the same way the sizes in stockmodels.py were (its Shed_01 comes out 3.57 x
2.68 m, centre +0.08/-0.06). Child entities a prefab spawns are not counted.
At yaw 0 the model's +X points east and +Z north. Made by
scripts/measure_prefabs.py from the prefabs named in
docs/site-prefabs.md and the site files in placements/ (2026-12-14); add a row for any other prefab a site uses.
"""
from __future__ import annotations

MEASURED = {
    "{49E2D1A3DE5ED007}Prefabs/Props/Agriculture/Beehive_01/Beehive_01_stack.et":
        (1.62, 0.54, 0.02, -0.02, 0.95),
    "{FBC8A28A5C908D2F}Prefabs/Props/Agriculture/Cartwheel_01.et":
        (1.21, 0.27, 0.0, 0.05, 1.21),
    "{DE59CB05202006E8}Prefabs/Props/Agriculture/CultivatorWreck_01.et":
        (2.64, 2.09, -0.09, 0.14, 1.62),
    "{6A8D0F8B78685E0A}Prefabs/Props/Agriculture/Farm/HayBale_01.et":
        (2.0, 1.58, 0.0, 0.0, 2.0),
    "{24DE47095BD6BE7B}Prefabs/Props/Agriculture/Farm/HayBale_01_square_big.et":
        (1.74, 3.16, -0.03, -0.05, 1.76),
    "{C959D3CF939EBBB3}Prefabs/Props/Agriculture/Farm/HayBale_01_square_small.et":
        (0.85, 1.06, -0.01, -0.01, 0.65),
    "{E537DCDB9B3F2278}Prefabs/Props/Agriculture/Farm/HayPile_01.et":
        (2.69, 3.44, 0.17, -0.03, 0.81),
    "{57237781CE749464}Prefabs/Props/Agriculture/Farm/Trough_01.et":
        (0.71, 3.0, -0.04, 0.03, 0.59),
    "{3AB2B7156B3A0F3D}Prefabs/Props/Agriculture/MilkCan_01.et":
        (0.37, 0.36, 0.0, -0.0, 0.6),
    "{A98BA618430E9BAA}Prefabs/Props/Agriculture/PlowWreck_01.et":
        (1.24, 2.18, 0.13, -0.53, 1.7),
    "{7BBFCFCCEE86C4AD}Prefabs/Props/Agriculture/RakeManure_01.et":
        (1.0, 0.07, 0.0, 0.03, 1.9),
    "{B724309521EEFC42}Prefabs/Props/Agriculture/WaterTank_01_v2.et":
        (1.43, 4.08, 0.0, 0.82, 2.04),
    "{33C0565C5FE1ED74}Prefabs/Props/Civilian/BenchStreet/BenchStreet_02.et":
        (2.19, 0.7, 0.0, -0.02, 1.03),
    "{45F7BDF237E75478}Prefabs/Props/Civilian/Birdhouse_01/Birdhouse_01_pole.et":
        (0.09, 0.07, 0.0, 0.0, 2.04),
    "{05C216FAF8F7C8D9}Prefabs/Props/Civilian/BoatTrailer_01/BoatTrailer_01.et":
        (2.55, 6.22, -0.28, -0.12, 0.8),
    "{BCE07A58672955B9}Prefabs/Props/Civilian/Bucket_01.et":
        (0.43, 0.41, -0.0, 0.0, 0.4),
    "{62B2ADC4243454F9}Prefabs/Props/Civilian/Jerrycan_01.et":
        (0.16, 0.37, 0.0, -0.0, 0.52),
    "{FE47006C7C7869FE}Prefabs/Props/Civilian/LadderWooden_01.et":
        (0.49, 0.09, 0.0, -0.0, 2.96),
    "{6105032F794BA64B}Prefabs/Props/Civilian/LogChopping_01.et":
        (0.47, 0.49, -0.0, 0.01, 0.72),
    "{0879933F4FDD2C2B}Prefabs/Props/Civilian/SackUniversal_01_Pile.et":
        (1.96, 1.48, 0.09, 0.04, 1.26),
    "{EAD5A53F3695CB5F}Prefabs/Props/Civilian/Scythe_01.et":
        (0.17, 0.75, -0.02, 0.25, 1.7),
    "{6DD0648BB7A52420}Prefabs/Props/Civilian/Wheelbarrow_01.et":
        (0.87, 2.16, -0.0, -0.05, 0.67),
    "{8937AFC38700A6BA}Prefabs/Props/Construction/BrickPile/BrickPileOld_01_Medium.et":
        (1.54, 1.25, 0.02, -0.01, 0.89),
    "{086E85DB687EA38F}Prefabs/Props/Construction/GravelPile_01/GravelPile_01_medium.et":
        (9.02, 5.41, 0.46, 0.24, 1.23),
    "{67B5336A6D63CCA4}Prefabs/Props/Construction/PlankPile/PlankPile_01_Medium.et":
        (2.3, 4.35, -0.01, 0.03, 0.86),
    "{D63716E01EF9AC74}Prefabs/Props/Forest/ForestBench_01/ForestBench_01.et":
        (2.22, 2.03, 0.0, -0.01, 1.14),
    "{32654927F2657E8A}Prefabs/Props/Forest/WoodPile/WoodLog_01_A.et":
        (0.33, 6.0, -0.03, 0.06, 0.29),
    "{13FD3EC5D111AD6D}Prefabs/Props/Forest/WoodPile/WoodPile_01_A.et":
        (1.92, 6.6, -0.01, -0.01, 1.61),
    "{4D1517866E9C2362}Prefabs/Props/Forest/WoodPile/WoodPile_02_A.et":
        (1.27, 1.3, 0.02, 0.02, 1.41),
    "{1D1BBD7F52F71839}Prefabs/Props/Forest/WoodPile/WoodPile_02_scattered.et":
        (4.86, 3.87, -0.03, -0.05, 1.08),
    "{D21564294140A9B1}Prefabs/Props/Garbage/Bins/TrashBin_03/TrashBin_03_full.et":
        (0.45, 0.26, -0.0, 0.07, 0.97),
    "{07D5C7C755C719BE}Prefabs/Props/Garbage/Generic/Junk_01/Junk_01_pile_medium.et":
        (5.66, 4.57, -0.2, 0.09, 0.71),
    "{986F38072A8DD563}Prefabs/Props/Garbage/Generic/Junk_01/Junk_01_single_planks.et":
        (2.18, 4.72, -0.05, 0.1, 0.28),
    "{CEA239D9E1899899}Prefabs/Props/Garbage/Tires/TirePile_01_small.et":
        (2.01, 2.27, 0.07, -0.01, 0.64),
    "{6929659CE9375CAF}Prefabs/Props/Garbage/Tires/TireTractor_01_single.et":
        (1.4, 1.4, -0.0, -0.0, 0.38),
    "{6FD54E69CFDD6B07}Prefabs/Props/Industrial/BarrelFuel_01_closed_old.et":
        (0.67, 0.67, 0.02, 0.01, 1.01),
    "{DF3EF41CE4D441DE}Prefabs/Props/Industrial/BarrelMetal_01_rust.et":
        (0.76, 0.76, 0.0, -0.0, 1.1),
    "{DCEF57FE4913A7E1}Prefabs/Props/Industrial/CargoContainers/CargoContainer_01/CargoContainer_01_20ft_grey_rusty.et":
        (2.52, 6.14, 0.0, -0.0, 2.6),
    "{47E258BBC8968F11}Prefabs/Props/Industrial/GasTank_01_rusty.et":
        (0.34, 0.34, 0.0, 0.0, 0.64),
    "{D7F69BF7D2DCA0A8}Prefabs/Props/Industrial/Pallets/Pallet_01.et":
        (0.81, 1.23, -0.01, 0.01, 0.14),
    "{1112756E8A13445B}Prefabs/Props/Industrial/Pallets/Pallet_01_Pile.et":
        (0.99, 1.45, 0.01, -0.01, 0.98),
    "{51B08BDA20AF8FF7}Prefabs/Props/Industrial/Pallets/WoodenPalletBox_01.et":
        (1.14, 1.32, 0.0, -0.0, 1.01),
    "{DA861447E6D426AE}Prefabs/Props/Industrial/Repair/VehicleGarbage_01_pile_small.et":
        (1.06, 0.99, 0.1, -0.09, 1.22),
    "{9BA378AC3199FA48}Prefabs/Props/Naval/Shipyard/MetalSheetStack/MetalSheetStack_low.et":
        (3.88, 8.63, -0.0, -0.24, 0.99),
    "{3AC9CDFE7E068E5E}Prefabs/Props/Services/Post/Mailbox_02.et":
        (0.49, 0.37, -0.0, 0.03, 2.01),
    "{654B33C808C4D93E}Prefabs/Props/Wrecks/M151A2_wreck/M151A2_wreck_static.et":
        (1.87, 3.78, 0.02, -0.06, 1.1),
    "{6BE5C753730DBFED}Prefabs/Props/Wrecks/M923A1_wreck/M923A1_wreck_static.et":
        (3.2, 8.27, 0.21, -0.36, 2.8),
    "{1A1CE09F7BCA6650}Prefabs/Props/Wrecks/S105_wreck/S105_wreck_static.et":
        (2.48, 4.53, 0.01, -0.03, 1.46),
    "{002B8C09F0E7E371}Prefabs/Props/Wrecks/S1203_wreck/S1203_wreck_static.et":
        (1.83, 4.59, 0.01, 0.04, 1.8),
    "{56FFF0C990358ED2}Prefabs/Props/Wrecks/UAZ452_wreck/UAZ452_wreck_static.et":
        (2.27, 4.57, 0.01, -0.04, 1.87),
    "{44277710A8E45F97}Prefabs/Props/Wrecks/UAZ469_wreck/UAZ469_wreck_rusty_static.et":
        (2.27, 4.09, -0.03, 0.17, 1.63),
    "{E005876522A8CE1D}Prefabs/Structures/Agriculture/Henhouse/Henhouse_01/Henhouse_01.et":
        (3.31, 1.25, 0.72, 0.11, 2.78),
    "{5E2D1B8A1BD00158}Prefabs/Structures/Agriculture/ShedMetal_04/ShedMetal_E_04_covered.et":
        (16.22, 42.75, 0.0, 0.0, 12.61),
    "{F1E0197D444D3A19}Prefabs/Structures/BuildingParts/Doors/DoorSet_MetalGate_01_Long.et":
        (8.31, 0.2, 4.15, 0.0, 4.95),
    "{A2B0F8F4BC1D4FF7}Prefabs/Structures/BuildingParts/Doors/DoorSet_NetFence_02_Gate_01.et":
        (8.01, 0.09, 4.0, -0.0, 4.0),
    "{1B5F9D4618592659}Prefabs/Structures/BuildingParts/Doors/DoorSet_WoodenFenceOld_01_gate.et":
        (1.4, 0.11, 0.64, 0.0, 2.41),
    "{9CB0B2BE02D86B08}Prefabs/Structures/BuildingParts/Doors/DoorSet_WoodenFence_01_Gate.et":
        (0.12, 0.07, 0.06, 0.0, 1.54),
    "{0B8558B95D5FC67E}Prefabs/Structures/BuildingParts/Doors/DoorSet_WoodenFence_04_Gate.et":
        (3.54, 0.09, 1.8, 0.04, 2.9),
    "{3091168E31EA4734}Prefabs/Structures/Civilian/ClotheslinePole_01.et":
        (1.56, 0.11, 0.0, -0.02, 2.93),
    "{FEB4961C91993C22}Prefabs/Structures/Civilian/DogHouse_01.et":
        (0.89, 1.08, 0.0, 0.0, 0.94),
    "{7EBB8862CCCADAC2}Prefabs/Structures/Civilian/MessageBoard/MessageBoard_01/MessageBoard_01.et":
        (2.55, 1.07, 0.01, -0.08, 2.74),
    "{E7EC0E80F0645DFE}Prefabs/Structures/Houses/Town/House_Town_E_2I03/House_Town_E_2I03.et":
        (20.33, 12.6, -0.02, 0.05, 22.45),
    "{5CADC96916FF1CC4}Prefabs/Structures/Houses/Villa/Villa_E_2I01/Villa_E_2I01.et":
        (15.27, 12.72, -0.49, 1.4, 19.58),
    "{A5852E783291D18A}Prefabs/Structures/Houses/Village/House_Village_E_1I06/House_Village_E_1I06_white.et":
        (18.3, 14.02, -1.53, -1.32, 16.55),
    "{389D6DF9941FF22D}Prefabs/Structures/Industrial/Containers/FuelTanks/FuelTank_01/FuelTank_01_grey.et":
        (5.16, 4.64, -0.06, 0.07, 10.2),
    "{51F233A0BA73532A}Prefabs/Structures/Industrial/Houses/Office_E_01/Office_E_01.et":
        (17.02, 15.03, -0.3, -0.14, 16.57),
    "{D445D04331B6809E}Prefabs/Structures/Industrial/Houses/PortableCabin_E_01/PortableCabin_E_01_white.et":
        (3.79, 6.41, 0.02, -0.05, 6.62),
    "{A42182DF49D50A3B}Prefabs/Structures/Industrial/Houses/PortableCabin_E_02/PortableCabin_E_02.et":
        (3.68, 2.94, 0.0, 0.02, 6.46),
    "{07F043DD6AACCD0B}Prefabs/Structures/Infrastructure/Barriers/BarGate_01/BarGate_01.et":
        (8.74, 0.47, -0.2, -0.01, 4.59),
    "{AF1D1DE6FEC098F5}Prefabs/Structures/Infrastructure/Lamps/LampStreet_E_01/LampStreet_E_01_6m_off.et":
        (0.7, 0.7, 0.0, -0.0, 6.12),
    "{4F3627AC1E51584D}Prefabs/Structures/Infrastructure/Naval/Lighthouse/LighthouseMedium_01/LighthouseMedium_01.et":
        (11.19, 11.19, 0.0, -0.0, 41.69),
    "{0027D6C6A3BD5D77}Prefabs/Structures/Infrastructure/Naval/Lighthouse/Lighthouse_04/Lighthouse_04.et":
        (5.15, 4.75, -0.01, 0.0, 35.97),
    "{8C2E9411E2F50460}Prefabs/Structures/Infrastructure/Power/DieselPowerPlant_01/DieselPowerPlant_01.et":
        (39.58, 29.54, 11.3, 1.49, 25.23),
    "{B9AEDBE988F20A1A}Prefabs/Structures/Infrastructure/Towers/AntennaR404_01/AntennaR404_01.et":
        (41.8, 41.8, 0.0, 0.0, 33.62),
    "{7E2380494811A5FB}Prefabs/Structures/Infrastructure/Towers/TransmitterTower_01/TransmitterTower_01_medium.et":
        (5.99, 7.04, 0.02, 0.08, 43.47),
    "{2E64D491F4B08FA5}Prefabs/Structures/Infrastructure/Waterworks/WellPump_01/WellPump_01_green.et":
        (0.73, 0.59, 0.08, 0.02, 1.42),
    "{E55FC02F8C1518A2}Prefabs/Structures/Military/Flags/FlagPole_02/FlagPole_02_V1_US.et":
        (0.14, 0.19, 0.01, -0.02, 5.55),
    "{56073EA03FCF2043}Prefabs/Structures/Military/Houses/Barracks_01/Barracks_01_military_white.et":
        (15.94, 30.14, 0.0, -1.21, 11.68),
    "{11F6A51BF6F04ABB}Prefabs/Structures/Military/Houses/Barracks_E_02/Barracks_E_02.et":
        (45.97, 16.13, -0.06, -0.14, 13.72),
    "{FF1362C170CD4625}Prefabs/Structures/Military/Houses/Cafeteria_E_01/Cafeteria_E_01_white.et":
        (45.9, 17.7, 1.24, 0.38, 15.56),
    "{3AE5243288F71FA6}Prefabs/Structures/Military/Houses/ClubMilitary_01/ClubMilitary_E_01.et":
        (15.09, 19.63, -0.0, 1.26, 9.62),
    "{F16324CB8CB07C00}Prefabs/Structures/Military/Houses/GarageMilitary_E_01/GarageMilitary_E_01.et":
        (49.79, 25.52, 4.09, 3.75, 17.02),
    "{6AB811A185D78D2A}Prefabs/Structures/Services/Government/MunicipalOffice_E_01/MunicipalOffice_E_01_Military.et":
        (24.06, 17.76, 0.36, 0.56, 20.61),
    "{2C0E3DD6C31A73A3}Prefabs/Structures/Signs/Generic/SignGeneric_01_MilitaryArea_pole.et":
        (0.08, 0.08, 0.0, 0.0, 2.93),
    "{56CF62993AA1EF58}Prefabs/Structures/Signs/Generic/SignGeneric_01_NoEntry_V1_pole.et":
        (0.08, 0.08, 0.0, 0.0, 2.93),
    "{6358CFA73325EF5A}Prefabs/Structures/Signs/Generic/SignGeneric_01_DumpingProhibited_pole.et":
        (0.08, 0.08, 0.0, 0.0, 2.93),
    "{25A6AF67C5C1FEDA}Prefabs/Structures/Signs/Warnings/SignStop_01_pole.et":
        (0.08, 0.08, 0.0, 0.0, 2.93),
    "{CEF58C0B884B0277}Prefabs/Structures/BuildingParts/Doors/DoorSet_NetFence_01_Gate_02_brown.et":
        (3.7, 0.1, 1.85, 0.0, 2.61),
    "{CBB323D90F2FF29F}Prefabs/Structures/Walls/Net/NetFence_02/NetFence_02_8m.et":
        (8.0, 0.08, 3.99, -0.0, 4.01),
    "{095FFDBA7FE56C82}Prefabs/Structures/Walls/Stone/StoneRetainingWall_01/StoneRetainingWall_01_4m.et":
        (4.15, 2.59, 0.0, -0.0, 6.49),
    "{E8C4D8095BADC7E4}Prefabs/Structures/Walls/Stone/StoneRetainingWall_01/StoneRetainingWall_01_8m.et":
        (8.16, 2.58, -0.01, -0.01, 6.49),
    "{87F6AE2A70BE4B6B}Prefabs/Structures/Walls/Wooden/WoodenFence_03/WoodenFence_03_4m.et":
        (3.97, 0.1, 1.98, -0.01, 1.54),
    "{416B7DC556DF2D00}Prefabs/Structures/Walls/Wooden/WoodenRural_01/WoodenRural_01_4m.et":
        (3.91, 0.19, 1.95, -0.01, 3.32),
    "{5EE5B7AA967CD253}Prefabs/Structures/Walls/Wooden/WoodenRural_01/WoodenRural_01_8m.et":
        (8.02, 0.23, 4.01, -0.01, 3.4),
    "{24D791DCBDAE9148}Prefabs/Props/Recreation/Beach/Lounger_01/Lounger_01_stripes.et":
        (0.77, 2.02, 0.0, -0.01, 0.76),
    "{2DEFFC3B4DE1E33A}Prefabs/Structures/Walls/Net/NetFence_02/NetFence_02_2m.et":
        (2.03, 0.07, 1.01, 0.0, 4.0),
    "{3D9B780ABF8DEE7C}Prefabs/Props/Recreation/Beach/Caravan_03/Caravan_03.et":
        (2.13, 5.76, 0.02, 0.3, 3.55),
    "{458419F02F587136}Prefabs/Structures/Walls/Wooden/WoodenFence_04/WoodenFence_04_8m.et":
        (8.07, 0.14, 4.03, 0.01, 2.57),
    "{5726FEB3D7266124}Prefabs/Props/Recreation/Beach/Lounger_01/Lounger_01_red.et":
        (0.77, 2.02, 0.0, -0.01, 0.76),
    "{5AE594B3B9430C4A}Prefabs/Structures/Walls/Net/NetFence_02/NetFence_02_4m.et":
        (4.01, 0.07, 2.0, 0.0, 4.0),
    "{72E42BEAFED9B5A7}Prefabs/Props/Garbage/Bins/GarbageContainer_01.et":
        (1.6, 1.1, -0.03, 0.08, 1.49),
    "{735E970ACBB1B473}Prefabs/Rocks/Granite/Granite_Boulder_01.et":
        (3.9, 3.78, 0.11, 0.0, 3.71),
    "{76AF1688C649DC10}Prefabs/Rocks/Granite/Granite_ForestStone_03.et":
        (2.65, 3.8, -0.04, 0.41, 2.01),
    "{7E8CF7366D10C7C4}Prefabs/Props/Recreation/Beach/Lounger_01/Lounger_01_blue.et":
        (0.77, 2.02, 0.0, -0.01, 0.76),
    "{7FCD4E7C25D886A8}Prefabs/Structures/Signs/Traffic/SignBusStop_01.et":
        (0.3, 0.61, 0.0, 0.28, 2.9),
    "{93335A71CAAC4B7B}Prefabs/Rocks/Granite/Granite_ForestStone_02.et":
        (3.94, 3.48, -0.25, 0.22, 2.02),
    "{99659783E1880A9E}Prefabs/Structures/Infrastructure/Waterworks/WaterTower_02/WaterTower_USSR_02_short.et":
        (2.62, 3.77, 0.0, 0.58, 14.48),
    "{A41F3C430B10DA50}Prefabs/Structures/Walls/Wooden/WoodenFence_04/WoodenFence_04_4m.et":
        (4.07, 0.13, 2.03, 0.0, 2.57),
    "{A4D0B331414901A5}Prefabs/Structures/Commercial/FuelStations/FuelStation_E_01/HouseAddons/FuelStation_E_01_tankpistol.et":
        (1.37, 0.73, -0.21, 0.0, 1.91),
    "{B16FF595DD1EE501}Prefabs/Props/Services/Post/PostOfficeBox_01_Stand.et":
        (0.78, 0.43, 0.0, 0.02, 1.71),
    "{B5963E922C972A4A}Prefabs/Structures/Infrastructure/Landlines/PhoneBooth_E/PhoneBooth_E_01.et":
        (1.72, 1.62, 0.0, -0.13, 3.37),
    "{C4EAB3F9F0AB37B2}Prefabs/Structures/Infrastructure/Power/Utility/ElectricCabinet_01/ElectricCabinet_01_double.et":
        (1.82, 0.53, 0.01, 0.0, 1.85),
    "{CDD3B17516DFF55A}Prefabs/Props/Garbage/Bins/TrashBinAnimal_01/TrashBinAnimal_01.et":
        (0.38, 0.61, 0.0, 0.0, 1.1),
    "{E0673017CF2EAAE4}Prefabs/Structures/Signs/Warnings/SignFuelStation_01_pole.et":
        (0.08, 0.08, 0.0, 0.0, 2.93),
    "{EA34FD3A068E550A}Prefabs/Props/Commercial/NewspaperStand_01.et":
        (0.5, 0.4, 0.0, 0.0, 2.02),
    "{EDBC0E94793BA9F1}Prefabs/Structures/Houses/Village/House_Village_E_1I01/House_Village_E_1I01.et":
        (9.9, 12.47, -0.14, 0.16, 15.28),
    "{FF676E917668C455}Prefabs/Rocks/Granite/Granite_ForestStone_01.et":
        (3.9, 3.35, 0.03, -0.09, 2.73),
    "{1A1CE09F7BCA6650}Prefabs/Props/Wrecks/S105_wreck/S105_wreck_static.et":
        (2.48, 4.53, 0.01, -0.03, 1.46),
    "{4D1517866E9C2362}Prefabs/Props/Forest/WoodPile/WoodPile_02_A.et":
        (1.27, 1.3, 0.02, 0.02, 1.41),
    "{6105032F794BA64B}Prefabs/Props/Civilian/LogChopping_01.et":
        (0.47, 0.49, 0.0, 0.01, 0.72),
    # wooden fishermen's cabins (bixby-canyon-cabins) and ferns
    "{1FFA94F4319C780D}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_01/FishermanShed_01_V1.et":
        (5.01, 6.66, -0.14, 0.05, 6.85),
    "{B952B23CBCF785AB}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_01/FishermanShed_01_V2.et":
        (5.01, 6.66, -0.14, 0.05, 6.85),
    "{73AEA0148D58F723}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_02/FishermanShed_02_V1.et":
        (4.28, 6.1, 0.32, -0.06, 7.27),
    "{B3F7E2710AE7762C}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_02/FishermanShed_02_V2.et":
        (4.28, 6.1, 0.32, -0.06, 7.27),
    "{1A6F379C9755CB88}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_green.et":
        (7.32, 9.62, 0.0, 0.0, 7.9),
    "{6C54C04A8C567370}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_red.et":
        (7.32, 9.62, 0.0, 0.0, 7.9),
    "{C04429E5BE065E0C}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_weathered.et":
        (7.32, 9.62, 0.0, 0.0, 7.9),
    "{9BE32164370257C3}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_yellow.et":
        (7.32, 9.62, 0.0, 0.0, 7.9),
    "{AF2C42DD5F33C2EA}Prefabs/Vegetation/Plant/c_dryopteris_filix-mas_01.et":
        (1.34, 1.36, 0.08, 0.07, 0.44),
    "{6606A4D5521D79CE}Prefabs/Vegetation/Plant/c_pteridium_aquilinum_01.et":
        (0.75, 0.94, 0.04, 0.14, 0.42),
    "{3042375F6C45AF68}Prefabs/Vegetation/Plant/p_urtica_dioica_0s.et":
        (1.25, 1.07, 0.0, 0.01, 1.14),
    "{2BBA69F7F0BCD76E}Prefabs/Rocks/Granite/GraniteRock_01_Forest.et":
        (15.58, 12.2, 0.12, -0.05, 7.92),
    # Biome Brain's own models (assets/bixby), measured in Blender
    "{B1B5B7A1C0DE0021}Prefabs/Rocks/BiomeBrain/BB_SeaCave_01.et":
        (24.99, 24.77, -0.04, -4.41, 37.8),
    "{B1B5B7A1C0DE0022}Prefabs/Rocks/BiomeBrain/BB_BeachRock_01_A.et":
        (2.32, 1.62, 0.37, -0.05, 1.87),
    "{B1B5B7A1C0DE0023}Prefabs/Rocks/BiomeBrain/BB_BeachRock_01_B.et":
        (2.92, 2.05, -0.3, 0.03, 2.54),
    "{B1B5B7A1C0DE0024}Prefabs/Rocks/BiomeBrain/BB_BeachRock_01_C.et":
        (4.4, 2.71, -0.06, -0.09, 1.87),
    # (the stock beach stones with a tan material: assets/bixby/write_boulders.py)
    "{B1B5B7A1C0DE00A1}Prefabs/Rocks/BiomeBrain/ShoreRocks/BB_TanBoulder_01.et":
        (3.9, 3.35, 0.03, -0.09, 2.73),
    "{B1B5B7A1C0DE00A2}Prefabs/Rocks/BiomeBrain/ShoreRocks/BB_TanBoulder_02.et":
        (3.94, 3.48, -0.25, 0.22, 2.02),
    "{B1B5B7A1C0DE00A3}Prefabs/Rocks/BiomeBrain/ShoreRocks/BB_TanBoulder_03.et":
        (2.65, 3.8, -0.04, 0.41, 2.01),
    # (Bixby cliff pieces: assets/bixby/build_cliffs.py)
    "{B1B5B7A1C0DE0330}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFoot_01_A.et":
        (9.83, 4.66, -0.08, 0.12, 4.14),
    "{B1B5B7A1C0DE0331}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFoot_01_B.et":
        (10.06, 4.85, 0.06, 0.47, 3.26),
    "{B1B5B7A1C0DE0332}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFoot_01_C.et":
        (6.21, 5.93, 0.08, 0.81, 4.45),
    "{B1B5B7A1C0DE0333}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFoot_01_D.et":
        (11.70, 7.00, 0.06, 1.33, 2.25),
    "{B1B5B7A1C0DE0334}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFace_01_A.et":
        (16.50, 10.08, -0.16, -2.43, 13.53),
    "{B1B5B7A1C0DE0335}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFace_01_B.et":
        (17.22, 9.72, -0.01, -2.11, 12.48),
    "{B1B5B7A1C0DE0336}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFace_01_C.et":
        (9.37, 6.97, 0.36, -1.46, 8.29),
    "{B1B5B7A1C0DE0337}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFace_01_D.et":
        (10.03, 7.02, 0.03, -1.39, 8.26),
    "{B1B5B7A1C0DE0338}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFace_01_E.et":
        (10.17, 7.54, -0.04, -1.62, 9.28),
    "{B1B5B7A1C0DE0339}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFace_01_F.et":
        (6.90, 10.89, 0.11, -1.35, 14.66),
    "{B1B5B7A1C0DE033A}Prefabs/Rocks/BiomeBrain/BixbyCliff_01/BB_CliffFace_01_G.et":
        (6.80, 11.90, 0.13, -1.28, 15.71),
    "{B1B5B7A1C0DE0025}Prefabs/Structures/BiomeBrain/BB_Footbridge_01.et":
        (2.04, 13.36, 0.0, -0.89, 4.31),
    "{B1B5B7A1C0DE0026}Prefabs/Structures/BiomeBrain/BB_DoorStep_01.et":
        (1.8, 0.42, 0.01, 0.0, 0.43),
    "{B1B5FE4CE0000111}Prefabs/Structures/Walls/BiomeBrain/WireFence_01/BB_WireFence_01_End.et":
        (0.18, 0.18, 0.0, 0.0, 1.36),
}

# The outside doors of a building placed by hand: (x, z) of the doorway's middle in
# model metres on the outer face of its +Z or -Z wall, or (x, z, way) with the way it
# looks, degrees clockwise from +Z (a porch or steps count as part of the house).
# Read from the model: the door socket (`socket_door_ext_right_01`) and the hole in the
# wall. The ground before one is kept free of trees, bushes and stones
# (handplaced.door_spaces).
DOORS = {
    "{D61A7F2891D457C6}Prefabs/Structures/Houses/Shed/Shed_02/Shed_02_square.et":
        ((0.69, 1.6),),                # beside the window; 1.0 x 2.1 m
    "{4459413B98E2C9AD}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I02/House_Wooden_E_1I02.et":
        ((-2.7, 1.27, 270), (6.8, 4.0, 0)),    # into the hall; into the glazed porch
    "{C212C8AC6001F002}Prefabs/Structures/Houses/Wooden/House_Wooden_E_1I01/House_Wooden_E_1I01.et":
        ((5.8, 2.9),),                 # the foot of the porch steps
    "{18B2439FBF6CADFD}Prefabs/Structures/Houses/Farm/FarmHouse_E_1L01/FarmHouse_E_1L01_Wood.et":
        ((-8.2, -1.8, 0),),
    "{9562159FDE627B33}Prefabs/Structures/Recreation/Houses/Cottage_E_01/Cottage_E_01.et":
        ((0.1, 5.0),),                 # the porch
    "{1FFA94F4319C780D}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_01/FishermanShed_01_V1.et":
        ((0.62, 2.8),),
    "{B952B23CBCF785AB}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_01/FishermanShed_01_V2.et":
        ((0.62, 2.8),),
    "{73AEA0148D58F723}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_02/FishermanShed_02_V1.et":
        ((-0.35, 2.55),),
    "{B3F7E2710AE7762C}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_02/FishermanShed_02_V2.et":
        ((-0.35, 2.55),),
    "{1A6F379C9755CB88}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_green.et":
        ((0.0, 4.5),),
    "{6C54C04A8C567370}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_red.et":
        ((0.0, 4.5),),
    "{C04429E5BE065E0C}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_weathered.et":
        ((0.0, 4.5),),
    "{9BE32164370257C3}Prefabs/Structures/Infrastructure/Naval/Sheds/FishermanShed_03/FishermanShed_E_03_yellow.et":
        ((0.0, 4.5),),
}
