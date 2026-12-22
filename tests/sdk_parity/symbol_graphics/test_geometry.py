def test_upstream_graphic_bounds():
    from easyeda_powertoys import (
        BoundingBox,
        SymArc,
        SymBezier,
        SymCircle,
        SymPolyline,
        SymRectangle,
        SymText,
        SymTextBox,
    )

    for item in (
        SymArc(1, 2, 3, -1, -1, 4),
        SymPolyline([(1, 2), (3, -1), (-1, 4)]),
        SymBezier([(1, 2), (3, -1), (-1, 4)]),
        SymRectangle(3, 4, -1, -1),
        SymTextBox("ABC", -1, -1, 90, 4, 5),
    ):
        assert item.get_bounds() == BoundingBox(-1, -1, 3, 4)
    assert SymCircle(1, 2, 3).get_bounds() == BoundingBox(-2, -1, 4, 5)
    assert SymPolyline().get_bounds().is_empty
    assert SymText("XY").get_bounds().width == 2 * 1.27 * 0.7
