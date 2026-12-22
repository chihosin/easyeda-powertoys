"""Detached library SVG text, filters and local substitutions."""

from xml.etree import ElementTree

import easyeda_powertoys as sdk
import pytest


def test_graphical_properties_are_visible_once():
    fp = sdk.EasyEDAFootprint()
    fp.add_object(sdk.Property("Reference", "R1"))
    fp.add_object(sdk.Property("Value", "X", hide=True))
    fp.add_object(sdk.Property("Code", "Y", graphical=False))
    root = ElementTree.fromstring(fp.to_svg())
    assert list(root.itertext()) == ["R1"]
    assert not list(ElementTree.fromstring(fp.to_svg(["B.SilkS"])).itertext())


def test_text_variables_resolve_before_filtering_and_escape_xml():
    fp = sdk.EasyEDAFootprint()
    fp.add_object(sdk.FpText("reference", "REF**", 3, 2, 90))
    label = fp.add_object(
        sdk.FpText("user", "tag ${REFERENCE} & X", 4, 0, layer="B.SilkS")
    )
    fp.add_object(sdk.FpText("user", "%R", 0, 0, hide=True))
    full = ElementTree.fromstring(fp.to_svg())
    assert list(full.itertext()) == ["REF**", "tag REF** & X"]
    assert "rotate(-90)" in full.find("{*}text").get("transform")
    back = ElementTree.fromstring(fp.to_svg(["B.SilkS"]))
    assert list(back.itertext()) == ["tag REF** & X"]
    assert label.text == "tag ${REFERENCE} & X"
    assert back.get("viewBox") == full.get("viewBox")


def test_ambiguous_primary_fields_do_not_guess_source_order():
    fp = sdk.EasyEDAFootprint()
    fp.add_object(sdk.FpText("reference", "REF**", 3, 2))
    fp.add_object(sdk.Property("Reference", "R1"))
    with pytest.raises(ValueError):
        fp.to_svg()
