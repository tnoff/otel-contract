from sample_app.orders import place_order, ship_order


def test_place_ok():
    assert place_order("o-1", "sku-1", 2, "us")


def test_place_rejected_bad_qty():
    assert not place_order("o-2", "sku-1", 0, "eu")


def test_place_rejected_bad_region():
    assert not place_order("o-3", "sku-1", 1, "mars")


def test_ship():
    place_order("o-5", "sku-1", 1, "eu")
    ship_order("o-5", "eu")
