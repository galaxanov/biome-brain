from biome_brain.manifest import location_block


def test_point_sur_location():
    # SW corner and size of the Point Sur bundle, UTM 10N
    loc = location_block("EPSG:32610", (598000.0, 4017000.0, 600048.0, 4019048.0))
    assert loc is not None
    assert 36.2 < loc["lat"] < 36.4
    assert -121.95 < loc["lon"] < -121.8
    assert loc["utc_offset_h"] == -8


def test_bad_crs_gives_none():
    assert location_block("not a crs", (0, 0, 1, 1)) is None
