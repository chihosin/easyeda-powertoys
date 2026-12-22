"""Public behavior of a live model collection."""

from dataclasses import dataclass

import pytest
from easyeda_powertoys.object_collection import EasyEDAObjectCollection


@dataclass
class Pad:
    number: int


class ProbePad(Pad):
    pass


def test_live_query_and_stable_iteration():
    items = []
    objects = EasyEDAObjectCollection(lambda: iter(items), owner=items)
    pads = objects.of_type(Pad).where(number=1)
    assert not objects and pads.first() is None and pads.count() == 0
    with pytest.raises(IndexError):
        _ = objects[0]

    a, b = Pad(1), ProbePad(1)
    items.extend([a, b, Pad(2)])
    assert pads.first() is pads[0] is a
    assert pads[-1] is b
    assert pads[::-1] == [b, a]
    assert repr(pads) == "EasyEDAObjectCollection(owner='list', count=2)"
    pads.to_list().clear()
    snapshot = iter(pads)
    items.remove(a)
    assert list(snapshot) == [a, b]
    assert pads.to_list() == [b]
    b.number = 2
    assert not pads


def test_class_name_and_count_overloads():
    a, b = Pad(1), ProbePad(1)
    objects = EasyEDAObjectCollection(lambda: [a, b, Pad(1), None])
    assert objects.count(Pad) == 3
    assert objects.count("Pad") == 2
    assert objects.count((ProbePad, type(None))) == 2
    assert objects.count(number=1) == 3
    assert objects.count(Pad(1)) == 2
    assert objects.count(None) == 1
    assert objects.count(absent=None) == 4
    assert objects.first("ProbePad", number=1) is b
    assert objects.first(Pad, number=2) is None
    with pytest.raises(TypeError):
        objects.count(a, number=1)


@pytest.mark.parametrize(
    "method,args",
    [
        ("append", (1,)),
        ("clear", ()),
        ("extend", ([2],)),
        ("insert", (0, 2)),
        ("pop", ()),
        ("remove", (1,)),
        ("reverse", ()),
        ("sort", ()),
        ("__setitem__", (0, 2)),
        ("__delitem__", (0,)),
    ],
)
def test_read_only(method, args):
    items = [1]
    objects = EasyEDAObjectCollection(lambda: items)
    with pytest.raises(TypeError):
        getattr(objects, method)(*args)
    assert items == [1]
