"""Review and transfer ordinary PCB defaults before placement on Pro 4.1."""

from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .candidate import save_candidate
from .design import MIL, Design, records
from .electrical import (
    pour_rules,
    resolve_rule,
    route_sizes,
    rule_unit_mm,
    spacing_table,
)
from .eprj3 import Project, decode
from .native import examine, parse_documents
from .stackup import COPPER, Stackup, _layers
from .transaction import publish_copy


@dataclass(frozen=True, kw_only=True)
class LayoutRules:
    """Portable all-layer defaults. Both via dimensions are diameters in mil."""

    track_min_mil: float
    track_mil: float
    via_min_outer_mil: float
    via_min_drill_mil: float
    via_outer_mil: float
    via_drill_mil: float
    track_clearance_mil: float
    pour_clearance_mil: float
    smd_connection: str
    smd_gap_mil: float
    smd_spoke_mil: float
    pth_connection: str
    pth_gap_mil: float
    pth_spoke_mil: float

    def __post_init__(self):
        for key, value in asdict(self).items():
            if key.endswith("_mil"):
                if type(value) not in (int, float) or not 0 < value < math.inf:
                    raise ValueError(f"Expected positive finite mils for {key}")
            elif value not in ("DIRECT", "DIVERGENCE"):
                raise ValueError(f"Unsupported pad connection for {key}")
        if (
            self.track_mil < self.track_min_mil
            or self.via_outer_mil < self.via_min_outer_mil
            or self.via_drill_mil < self.via_min_drill_mil
            or self.via_min_outer_mil <= self.via_min_drill_mil
            or self.via_outer_mil <= self.via_drill_mil
        ):
            raise ValueError("Check minima, defaults and via annular rings")

    @property
    def via_ring_mil(self):
        return (self.via_outer_mil - self.via_drill_mil) / 2

    def signal_channel_mm(self, count=1):
        """Width for parallel ordinary tracks, including clearance on both sides."""
        if type(count) is not int or count < 1:
            raise ValueError("Expected a positive track count")
        return (count * self.track_mil + (count + 1) * self.track_clearance_mil) * MIL


_PEERS = ("Track", "SMD Pad", "TH Pad", "Via")
_ZONE = "Copper/Plane Zone"


def _mil(value, scale=1):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("Invalid native dimension")
    return round(value * scale / MIL, 6)


def _uniform(distances, peers):
    values = {_mil(distances[peer]) for peer in peers}
    if len(values) != 1:
        raise ValueError("Mixed clearances require separate design review")
    return values.pop()


def _check_copper_rows(name, rows, required, declared):
    # A lone 1 is Pro's all-layer setting. Repeated rows can also include
    # disabled copper layers, which must agree with the enabled layers.
    if rows.keys() != {"1"}:
        missing = sorted(required - rows.keys())
        unknown = sorted(str(n) for n in rows.keys() - declared)
        if missing or unknown:
            raise ValueError(
                f"{name}: missing layers {missing}, unknown layers {unknown}"
            )

    required_fields = (
        {"trackConnectMode"}
        if name == "trackConnectModel"
        else {"connectMode", "lineClearance", "lineWidth"}
    )
    base = rows["1"]
    for key in sorted(rows, key=int):
        row = rows[key]
        if not isinstance(row, dict) or not row:
            raise ValueError(f"{name} layer {key}: missing fields")
        if absent := sorted(required_fields - row.keys()):
            raise ValueError(f"{name} layer {key}: missing {', '.join(absent)}")
        if "layerId" in row and (
            type(row["layerId"]) is not int or row["layerId"] != int(key)
        ):
            raise ValueError(f"{name} layer {key}: inconsistent layerId")
        fields = (base.keys() | row.keys()) - {"layerId"}
        changed = sorted(
            k
            for k in fields
            if k not in base
            or k not in row
            or base[k] != row[k]
            or isinstance(base[k], bool) != isinstance(row[k], bool)
        )
        if changed:
            raise ValueError(
                f"{name} layers 1 and {key} differ in {', '.join(changed)}"
            )


def _preview_copper(lookup, report):
    """Check the selected default on a private lookup used only for preview."""
    zone = resolve_rule(lookup, "Plane", "Copper Zone", "default")
    form = zone["definition"]["form"]
    groups = ["singleLayerPadModel", "multiLayerPadModel"]
    if "trackConnectModel" in form:
        groups.append("trackConnectModel")
    for name in groups:
        group = form.get(name)
        if (
            not isinstance(group, dict)
            or type(group.get("status")) is not int
            or group["status"] != 1
        ):
            raise ValueError(f"{name}: expected active status 1")
        if not isinstance(group.get("data"), dict) or not group["data"]:
            raise ValueError(f"{name}: missing layer data")
    active = set()
    declared = set()
    if any(form[name]["data"].keys() != {"1"} for name in groups):
        doc = parse_documents(report["source"])[report["pcb"]]
        stack = Stackup.read(doc, report["stackup"])
        declared = {
            str(n)
            for n, row in _layers(doc, "LAYER").items()
            if row["layerType"] in COPPER
        }
        active = set(map(str, stack.layers))
    assignments = {}
    for name in groups:
        rows = form[name]["data"]
        required = {"1", "2"} if name == "singleLayerPadModel" else active
        _check_copper_rows(name, rows, required, declared)
        assignments[name] = sorted(map(int, rows))
        form[name]["data"] = {"1": rows["1"]}
    return assignments if active else {}


def _defaults(rules, *, preview=None):
    """Resolve the default slot in isolation, even on a board with no nets."""
    if rules["region"] or any(rules["net_by_net"].values()):
        raise ValueError("Review region and net-pair rules separately")
    overrides = {}
    for row in rules["net"]:
        if row["type"] != "net" or row["name"] in overrides:
            raise ValueError("Unresolved net selectors")
        overrides[row["name"]] = {
            key: row[key]
            for key in (
                "Track",
                "Via Size",
                "Copper Zone",
                "Safe Spacing",
                "Copper Safe Spacing",
            )
            if row.get(key) not in ("default", None)
        }
    lookup = dict(rules, net=[{"type": "net", "name": "default"}])
    sizes = route_sizes(lookup, "default")
    spaces = spacing_table(lookup, "default")
    assignments = {}
    if preview is not None:
        lookup = deepcopy(lookup)
        assignments = _preview_copper(lookup, preview)
    pours = pour_rules(lookup, "default")
    zone = resolve_rule(lookup, "Plane", "Copper Zone", "default")
    pads = zone["definition"]["form"]
    scale = rule_unit_mm(zone)
    track, outer, drill = (sizes[k] for k in ("width_mm", "diameter_mm", "drill_mm"))
    connections = {}
    for pad, kind in (("smd", "single"), ("pth", "multi")):
        data = pads[kind + "LayerPadModel"]["data"]["1"]
        connections[pad + "_connection"] = pours["pad_connection"][kind]
        connections[pad + "_gap_mil"] = _mil(data["lineClearance"], scale)
        connections[pad + "_spoke_mil"] = _mil(data["lineWidth"], scale)
    profile = LayoutRules(
        track_min_mil=_mil(track["min"]),
        track_mil=_mil(track["default"]),
        via_min_outer_mil=_mil(outer["min"]),
        via_min_drill_mil=_mil(drill["min"]),
        via_outer_mil=_mil(outer["default"]),
        via_drill_mil=_mil(drill["default"]),
        track_clearance_mil=_uniform(spaces["mm"]["Track"], _PEERS),
        pour_clearance_mil=_uniform(pours["spacing_mm"], (*_PEERS, _ZONE)),
        **connections,
    )
    context = {
        "retained_clearances_mil": {
            item: {
                peer: _mil(gap)
                for peer, gap in spaces["mm"][item].items()
                if peer in _PEERS and (item, peer) != ("Via", "Track")
            }
            for item in ("Board Outline", "Hole", "Via")
            if item in spaces["mm"]
        },
        "limits_mil": {
            "track": _mil(track["max"]),
            "outer": _mil(outer["max"]),
            "drill": _mil(drill["max"]),
        },
        "rules": {
            "TRACK": track["rule"],
            "RADIUS": outer["rule"],
            "COPPER": pours["copper_rule"],
            "SAFE": spaces["rule"],
        },
        "net_overrides": {n: v for n, v in overrides.items() if v},
    }
    if assignments:
        context["copper_rule_layers"] = assignments
    return profile, context


def _review(project, report, profile, *, preview=False):
    current, context = _defaults(report["ruleSet"], preview=report if preview else None)
    target = current if profile is None else profile
    maxima = context["limits_mil"]
    if (
        target.track_mil > maxima["track"]
        or target.via_outer_mil > maxima["outer"]
        or target.via_drill_mil > maxima["drill"]
    ):
        raise ValueError("Requested dimensions exceed target maxima")
    before, after = asdict(current), asdict(target)
    review = {
        "source": str(project.manifest),
        "sha256": project.digest,
        "version": report["version"],
        "board": project.board().uuid,
        "pcb": report["pcb"],
        "stackup": report["stackup"],
        **context,
        "current": before,
        "proposed": after,
        "via_ring_mil": target.via_ring_mil,
        "changes": {k: [before[k], v] for k, v in after.items() if before[k] != v},
    }
    review["review_id"] = hashlib.sha256(
        json.dumps(review, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    return review


def _single(group):
    if (
        not group["isOpen"]
        or len(group["content"]) != 1
        or group["content"][0]["layerId"] != 1
    ):
        raise ValueError("Expected one all-layer rule")
    return group["content"][0]


def _apply(design, report, names, profile):
    if any(
        h["type"] in ("VIA", "POUR", "POURED")
        or (
            h["type"] in ("LINE", "ARC", "FILL", "POLY")
            and b.get("layerId") in design.layers
            and b.get("netName")
        )
        for h, b in design.doc
    ):
        raise ValueError("Use an unrouted target for pre-placement import")
    # Pro supplies implicit defaults on open. Materialize only the target's own
    # records and keep the original headers and extension fields when present.
    runtime = parse_documents(report["source"])[report["pcb"]]
    saved = {h["id"]: b for h, b in records(design.doc, "RULE")}
    contexts = {}
    ids = []
    for h, body in records(runtime, "RULE"):
        uid = h["id"]
        record, kind, name = decode(uid)
        if record != "RULE":
            raise ValueError("Unknown native rule identifier")
        if kind not in names or name != names[kind]:
            continue
        if kind in contexts or body["ruleState"] != "DEFAULT":
            raise ValueError("Ambiguous native default")
        if uid not in saved:
            if uid in design.ids:
                raise ValueError("Rule ID collision")
            design.ticket += 1
            saved[uid] = deepcopy(body)
            design.doc.append(
                ({"type": "RULE", "id": uid, "ticket": design.ticket}, saved[uid])
            )
            design.ids.add(uid)
        if saved[uid]["ruleState"] != "DEFAULT" or saved[uid].get("locked"):
            raise ValueError("Unexpected saved default or locked rule")
        contexts[kind] = saved[uid]["ruleContext"]
        ids.append(("RULE", uid))
    if contexts.keys() != names.keys():
        raise ValueError("Missing native defaults")
    _single(contexts["TRACK"]["track"]).update(
        stroMin=profile.track_min_mil, stroDef=profile.track_mil
    )
    # The saved RULE stores radii in mil. The resolved report gives diameters.
    contexts["RADIUS"].update(
        minRadius=profile.via_min_outer_mil / 2,
        minInner=profile.via_min_drill_mil / 2,
        defRadius=profile.via_outer_mil / 2,
        defInner=profile.via_drill_mil / 2,
    )
    for key, pad in (("sglPad", "smd"), ("mulPad", "pth")):
        _single(contexts["COPPER"][key]).update(
            connType=getattr(profile, pad + "_connection"),
            spoSpac=getattr(profile, pad + "_gap_mil"),
            spoWidth=getattr(profile, pad + "_spoke_mil"),
        )
    safe = contexts["SAFE"]
    (table,) = safe["safeSpacing"]
    if safe["isForAll"] != "ALL" or not table["isOpen"] or table["layerId"] != 1:
        raise ValueError("Expected one all-layer spacing table")
    labels = report["ruleSet"]["configuration"]["config"]["Spacing"]["Safe Spacing"][
        names["SAFE"]
    ]["row"]
    for item, peers, value in (
        ("Track", _PEERS, profile.track_clearance_mil),
        (_ZONE, (*_PEERS, _ZONE), profile.pour_clearance_mil),
    ):
        for peer in peers:
            j, i = sorted((labels.index(item), labels.index(peer)))
            table["content"][i][j] = value
    return ids


def _inspect(client, project):
    report = examine(
        client, project.manifest, schematic=False, expected_digest=project.digest
    )
    if Project.read(project.manifest).files != project.files:
        raise ValueError("Project changed during rule inspection")
    return report


def review_layout_rules(
    client,
    project: Project,
    profile: LayoutRules | None = None,
    *,
    destination=None,
    approved=None,
):
    """Preview on a private copy. Publish only a confirmed and reopened candidate."""
    if (destination is None) != (approved is None):
        raise ValueError("Supply both the approved review ID and a fresh destination")
    if destination is not None:
        dest = Path(destination)
        if (
            profile is None
            or dest.resolve().is_relative_to(project.manifest.parent.resolve())
            or dest.exists()
        ):
            raise ValueError("Supply a profile and a new directory outside the project")
    with TemporaryDirectory() as tmp:
        seed = publish_copy(
            project.manifest, Path(tmp) / "source", project.digest, {}, Project.read
        )
        snapshot = Project.read(seed)
        report = _inspect(client, snapshot)
        if Project.read(project.manifest).files != project.files:
            raise ValueError("Source changed during rule inspection")
        review = _review(project, report, profile, preview=profile is None)
        if profile is None:
            return review
        if destination is not None and approved != review["review_id"]:
            raise ValueError("Stale approval. Review the current project and profile")
        # Validate representability before asking the user to approve the proposal.
        pcb = snapshot.board().pcb
        design = Design(snapshot.streams[pcb.atoms[0].path].documents())
        ids = _apply(design, report, review["rules"], profile)
        if destination is None:
            return review
        output = Path(tmp) / "output"
        output.mkdir()
        staged = save_candidate(
            client,
            project.manifest,
            output / dest.name,
            design,
            process_ids=ids,
            expected_digest=project.digest,
        )
        candidate = Project.read(staged)
        reopened = _inspect(client, candidate)
        actual = _review(candidate, reopened, None)
        if (
            report["session"] == reopened["session"]
            or actual["current"] != review["proposed"]
            or any(
                review[k] != actual[k]
                for k in (
                    "board",
                    "pcb",
                    "version",
                    "stackup",
                    "rules",
                    "net_overrides",
                    "limits_mil",
                    "retained_clearances_mil",
                )
            )
        ):
            raise ValueError("Independent rule readback mismatch")
        if Project.read(project.manifest).files != project.files:
            raise ValueError("Source changed during rule import")
        path = publish_copy(staged, dest, candidate.digest, {}, Project.read)
        return dict(review, manifest=str(path), verified_sha256=candidate.digest)
