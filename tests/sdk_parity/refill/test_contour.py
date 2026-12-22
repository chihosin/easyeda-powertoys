from easyeda_powertoys.copper import _matches_pour_path


def test_reversed_closed_polygon_only():
    a = [
        [
            150.0,
            235.0,
            "L",
            349.99999999999994,
            235.0,
            350.0,
            365.0,
            150.0,
            365.0,
            150.0,
            235.0,
        ]
    ]
    b = [[150, 235, "L", 150, 365, 350, 365, 350, 235, 150, 235]]
    assert _matches_pour_path(a, b)
    assert _matches_pour_path(a, a)
    for index, name in [(4, 365.002), (6, 235), (2, "ARC"), (10, 236)]:
        changed = [b[0].copy()]
        changed[0][index] = name
        assert not _matches_pour_path(a, changed)
    assert not _matches_pour_path(a, [b[0][:-2]])
    assert not _matches_pour_path(a, b + b)
    assert not _matches_pour_path([a[0][:-2]], [b[0][:-2]])
    assert not _matches_pour_path(
        a, [[150, 235, "L", 350, 365, 150, 365, 350, 235, 150, 235]]
    )
