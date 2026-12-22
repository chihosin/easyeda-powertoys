import pytest
from easyeda_powertoys.eprj3 import Atom, Document, compact
from easyeda_powertoys.pcb_rules import inspect_rules


def document(*selectors):
    rows = []

    def add(kind, *uid, **body):
        rows.append(
            Atom(
                "x.epcb2",
                "pcb",
                len(rows) + 1,
                {"type": kind, "id": compact([kind, *uid])},
                body,
            )
        )

    for net, positive in (("P", True), ("N", False)):
        add(
            "NET",
            net,
            differentialName="USB",
            isPositiveNet=positive,
            equalLengthGroupName="g",
        )
        add(
            "LINE",
            net,
            netName=net,
            startX=0,
            startY=0 if positive else 10,
            endX=100,
            endY=0 if positive else 10,
            layerId=1,
            width=4,
        )
    add(
        "LINE",
        "inner",
        netName="P",
        startX=0,
        startY=0,
        endX=500,
        endY=0,
        layerId=16,
        width=6,
    )
    for name, state in (("normal", "DEFAULT"), ("tight", "NORMAL")):
        add(
            "RULE",
            "NET_LENGTH_TOLERANCE",
            name,
            ruleState=state,
            ruleContext={"unit": "mil", "netLengthTolerance": 4},
        )
    for scope, order, name in selectors:
        add(
            "RULE_SELECTOR",
            scope,
            ruleOrder=order,
            ruleKeyValue={"NET_LENGTH_TOLERANCE": name},
        )
    return Document(rows)


def test_numeric_order_is_not_proof_of_precedence():
    doc = document(
        (["DIFF_PAIR", "USB"], 2, "tight"), (["EQLEN_GRP", "g"], 4, "normal")
    )
    report = inspect_rules(doc, "P", "N", ())
    legacy = report["effective"]["NET_LENGTH_TOLERANCE"]
    assert legacy["rule"] == "tight"
    assert legacy["priority_status"] == "unresolved"
    (problem,) = [
        d for d in report["unresolved"] if d.get("type") == "NET_LENGTH_TOLERANCE"
    ]
    assert [(c["scope"], c["order"], c["rule"]) for c in problem["candidates"]] == [
        (["DIFF_PAIR", "USB"], 2, "tight"),
        (["EQLEN_GRP", "g"], 4, "normal"),
    ]
    assert all(c["source"]["type"] == "RULE_SELECTOR" for c in problem["candidates"])
    assert report["equal_length"]["g"]["status"] == "unresolved"


def test_agreement_and_default_need_no_precedence_or_inner_measurement():
    doc = document((["DIFF_PAIR", "USB"], 2, "tight"), (["EQLEN_GRP", "g"], 4, "tight"))
    report = inspect_rules(doc, "P", "N", ())
    assert report["effective"]["NET_LENGTH_TOLERANCE"]["priority_status"] == "agreed"
    assert report["tracks"]["P"]["length_mm"] == pytest.approx(2.54)
    assert report["equal_length"]["g"]["status"] == "within"
    fallback = inspect_rules(document(), "P", "N", ())
    assert fallback["effective"]["NET_LENGTH_TOLERANCE"]["priority_status"] == "default"


@pytest.mark.parametrize("order", [None, True, "4", -1, 1.5])
def test_unknown_priority_retains_source_and_scope(order):
    report = inspect_rules(document((["NET", "P"], order, "tight")), "P", "N", ())
    assert "NET_LENGTH_TOLERANCE" not in report["effective"]
    (problem,) = [
        d for d in report["unresolved"] if d.get("type") == "NET_LENGTH_TOLERANCE"
    ]
    assert problem["scope"] == ["NET", "P"] and problem["order"] == order
    assert problem["source"]["type"] == "RULE_SELECTOR"


def test_unsupported_precedence_provides_no_actionable_limit():
    doc = document(
        (["DIFF_PAIR", "USB"], 2, "tight"), (["EQLEN_GRP", "g"], 4, "normal")
    )
    report = inspect_rules(doc, "P", "N", ())
    assert report["effective"]["NET_LENGTH_TOLERANCE"]["limits_mm"] == {}


def test_unrelated_pair_cannot_hide_single_net_default():
    doc = document((["NET_TO_NET", "A", "B"], 2, "tight"))
    report = inspect_rules(doc, "P", None, ())
    assert report["effective"]["NET_LENGTH_TOLERANCE"]["rule"] == "normal"
    assert report["equal_length"]["g"]["status"] == "within"


@pytest.mark.parametrize("declared", [True, False])
def test_defaults_are_advisory_even_without_native_pair(declared):
    rows = list(document().atoms)
    if not declared:
        for row in rows:
            if row.key[1] == "NET":
                row.body.pop("differentialName")
    rows.append(
        Atom(
            "x.epcb2",
            "pcb",
            len(rows) + 1,
            {"type": "RULE", "id": compact(["RULE", "DIFFER_ENTAIL", "dx"])},
            {
                "ruleState": "DEFAULT",
                "ruleContext": {
                    "unit": "mil",
                    "differPairLenTolerMax": 5,
                    "spacing": {
                        "content": [{"layerId": 1, "spacMin": 5, "spacDef": 7}]
                    },
                    "stroWidth": {
                        "content": [
                            {"layerId": 1, "stroMin": 4, "stroDef": 6, "stroMax": 20}
                        ]
                    },
                },
            },
        )
    )
    result = inspect_rules(Document(rows), "P", "N", ())["comparison"]
    assert result["declared"] is declared
    assert result["length"]["status"] == ("within" if declared else "unresolved")
    (section,) = result["parallel_straights_mm"]
    assert section["status"] == ("within" if declared else "unresolved")
    assert section["delta_from_default_mm"] == pytest.approx(-0.0254)
    deviations = result["width_deviations"]
    assert {row["net"] for row in deviations} == {"P", "N"}
    assert all(
        row["default_mm"] == pytest.approx(0.1524)
        and row["width_mm"] == pytest.approx(0.1016)
        for row in deviations
    )
