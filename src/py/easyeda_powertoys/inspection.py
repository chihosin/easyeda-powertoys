"""Review an existing native-check and film bundle with the installed SDK."""

import argparse
import hashlib
import json
import math
from dataclasses import asdict, is_dataclass
from pathlib import Path
from zipfile import BadZipFile

from easyeda_powertoys import EasyEDAError, Project, __version__
from easyeda_powertoys._access import probe_access, programming_paths
from easyeda_powertoys.copper import CopperBoard, CopperEvidenceError, copper_issues
from easyeda_powertoys.delivery import ArtworkConflict, checked_artwork, review
from easyeda_powertoys.eprj3 import decode, inventory
from easyeda_powertoys.geometry import reference_details, reference_obstacles
from easyeda_powertoys.measurements import differential_pair
from easyeda_powertoys.native import (
    _drc_clean,
    check_refill_identity,
    compare_connections,
    read_check,
    verified,
)
from easyeda_powertoys.quality import (
    courtyard_clearance,
    pad_notches,
    pair_geometry,
    rail_profile,
    routing_profile,
    validate_pair_target,
)

__all__ = [
    "encode",
    "inspect_bundle",
    "inspect_design",
    "inspect_films",
    "inspect_native",
    "inspect_process",
    "main",
    "measure",
    "parse",
    "probe_access",
    "programming_paths",
    "receipt",
]


def encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(type(value).__name__)


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "check", "films"):
        parser.add_argument(name, type=Path)
    for name in ("dnp", "mechanical", "signal", "reference-layer"):
        parser.add_argument("--" + name, action="append", default=[])
    parser.add_argument(
        "--saved",
        type=Path,
        help="raw examine(repour=True) report for independent reopen verification",
    )
    parser.add_argument(
        "--artwork",
        action="store_true",
        help="compare two-layer profile, mask and stencil with independent artwork",
    )
    parser.add_argument(
        "--variant", type=Path, help="external assembly plan for BOM and paste review"
    )
    parser.add_argument("--minimum-gap-mm", type=float)
    parser.add_argument(
        "--pair", nargs=4, metavar=("P_START", "P_END", "N_START", "N_END")
    )
    parser.add_argument(
        "--silk-font",
        type=Path,
        help="Local monospaced TrueType face for anchored board STRINGs",
    )
    parser.add_argument("--minimum-silk-iou", type=float)
    parser.add_argument("--tolerance-mm", type=float)
    parser.add_argument(
        "--pair-geometry",
        nargs=4,
        type=float,
        metavar=("WIDTH_MM", "EDGE_GAP_MM", "BAND_MM", "MIN_FRACTION"),
        help="Require both widths and the edge gap within an absolute band on a minimum fraction of the longer path",
    )
    parser.add_argument(
        "--maximum-pair-mm", type=float, help="Limit the longer pad-to-pad estimate"
    )
    parser.add_argument(
        "--maximum-acute",
        type=int,
        help="Limit acute same-net angle pairs, including branches and crossings",
    )
    parser.add_argument(
        "--maximum-pad-notches",
        type=int,
        help="Limit exposed acute pad-to-track notches after drilling and pours",
    )
    parser.add_argument("--minimum-courtyard-mm", type=float)
    parser.add_argument(
        "--courtyard-layer",
        type=int,
        help="Footprint contour layer for same-side spacing",
    )
    parser.add_argument(
        "--minimum-rail-mm2",
        action="append",
        nargs=3,
        metavar=("NET", "LAYER", "AREA"),
        default=[],
        help="Require drilled pour area on this copper layer",
    )
    parser.add_argument("--reference-net")
    args = parser.parse_args(argv)
    try:
        layers = {}
        for mapping in args.reference_layer:
            signal, target = map(int, mapping.split(":"))
            if signal in layers or signal == target:
                raise ValueError("invalid or duplicate reference assignment")
            layers[signal] = target
        args.reference_layer = layers
        args.minimum_rail_mm2 = [
            (n, int(l), float(a)) for n, l, a in args.minimum_rail_mm2
        ]
        return _validate(args)
    except ValueError as exc:
        parser.error(str(exc))


def _validate(args):
    for group in (args.dnp, args.mechanical, args.signal, args.pair or ()):
        if any(not isinstance(x, str) or not x.strip() for x in group):
            raise ValueError("expected non-empty names")
    if args.reference_net is not None and (
        not isinstance(args.reference_net, str) or not args.reference_net.strip()
    ):
        raise ValueError("expected a reference net name")
    if args.maximum_pair_mm is not None and not args.pair:
        raise ValueError("Supply --pair for the maximum length")
    for limit in (args.maximum_acute, args.maximum_pad_notches):
        if limit is not None and (type(limit) is not int or limit < 0):
            raise ValueError("Expected a non-negative integer routing count")
    if (args.courtyard_layer is None) != (args.minimum_courtyard_mm is None) or (
        args.courtyard_layer is not None
        and (type(args.courtyard_layer) is not int or args.courtyard_layer <= 0)
    ):
        raise ValueError(
            "Supply a positive courtyard layer ID and minimum gap together"
        )
    seen = set()
    for row in args.minimum_rail_mm2:
        if not isinstance(row, (tuple, list)) or len(row) != 3:
            raise ValueError("Expected (net, layer, minimum area) per rail")
        net, layer, area = row
        if (
            not isinstance(net, str)
            or not net.strip()
            or type(layer) is not int
            or layer <= 0
            or type(area) not in (float, int)
            or not math.isfinite(area)
            or area <= 0
            or (net, layer) in seen
        ):
            raise ValueError("Expected unique net/layer and positive finite area")
        seen.add((net, layer))
    for value in (
        args.tolerance_mm,
        args.minimum_gap_mm,
        args.maximum_pair_mm,
        args.minimum_courtyard_mm,
    ):
        if value is not None and (
            type(value) not in (float, int) or value < 0 or not math.isfinite(value)
        ):
            raise ValueError("thresholds must be finite non-negative millimetres")
    if bool(args.pair) != (args.tolerance_mm is not None):
        raise ValueError("supply --pair and --tolerance-mm together")
    if (args.silk_font is not None or args.minimum_silk_iou is not None) and (
        not args.artwork
        or args.silk_font is None
        or type(args.minimum_silk_iou) not in (int, float)
        or not 0 < args.minimum_silk_iou <= 1
    ):
        raise ValueError(
            "Supply --artwork, --silk-font and --minimum-silk-iou in (0, 1] together"
        )
    if args.pair_geometry is not None:
        if not args.pair:
            raise ValueError("Pair geometry requires --pair and --tolerance-mm")
        validate_pair_target(args.pair_geometry)
    if args.pair:
        args.pair = [tuple(pin.rsplit(".", 1)) for pin in args.pair]
        if any(len(pin) != 2 or not all(pin) for pin in args.pair):
            raise ValueError("expected REF.PIN for each endpoint")
    if (
        len({bool(args.signal), bool(args.reference_net), bool(args.reference_layer)})
        > 1
    ):
        raise ValueError(
            "supply --signal, --reference-net and --reference-layer together"
        )
    if any(
        type(x) is not int or x <= 0
        for item in args.reference_layer.items()
        for x in item
    ) or any(a == b for a, b in args.reference_layer.items()):
        raise ValueError("expected distinct positive layer IDs")
    return args


def measure(board, args, *, design=None):
    audit = board.audit()
    failures, gaps = copper_issues(audit)
    failed = [f"copper.{k}" for k in failures]
    missing = [f"copper.{k}" for k in gaps]
    result = {
        "copper": audit,
        "evidence": board.evidence,
        "layers": board.layers,
        "minimum_gap_mm": args.minimum_gap_mm,
        "failed": failed,
        "missing": missing,
        "diagnostics": {},
    }
    if audit.get("minimum") is None:
        missing.append("copper.minimum")
    elif (
        args.minimum_gap_mm is not None and audit["minimum"]["mm"] < args.minimum_gap_mm
    ):
        failed.append("copper.minimum")
    if args.pair:
        try:
            pair = differential_pair(
                board, args.pair[:2], args.pair[2:], tolerance=args.tolerance_mm
            )
            result["pair"] = pair
            if pair["matched"] is None:
                missing.append("pair.skew")
            elif not pair["matched"]:
                failed.append("pair.skew")
            if args.maximum_pair_mm is not None:
                if pair["matched"] is None:
                    missing.append("pair.length")
                else:
                    pair["longer_mm"] = max(
                        item["estimated"] for item in pair["paths"].values()
                    )
                    if pair["longer_mm"] > args.maximum_pair_mm + 1e-9:
                        failed.append("pair.length")
            if args.pair_geometry is not None:
                profile = pair_geometry(pair, *args.pair_geometry)
                pair["geometry"] = profile
                if profile["within"] is None:
                    missing.append("pair.geometry")
                elif not profile["within"]:
                    failed.append("pair.geometry")
        except ValueError as exc:
            missing.append("pair")
            result["diagnostics"]["pair"] = str(exc)
    if board.traces:
        profile = routing_profile(board.traces, shorter_than=0)
        result["acute"] = profile["acute_junctions"]
        if args.maximum_acute is not None and len(result["acute"]) > args.maximum_acute:
            failed.append("routing.acute")
    elif args.maximum_acute is not None:
        missing.append("routing.acute")
    result["pad_notches"] = pad_notches(board)
    if args.maximum_pad_notches is not None:
        if not board.traces:
            missing.append("routing.pad_notches")
        elif len(result["pad_notches"]["exposed"]) > args.maximum_pad_notches:
            failed.append("routing.pad_notches")
    if args.minimum_courtyard_mm is not None:
        try:
            if design is None:
                raise ValueError("Expected footprint documents")
            data = courtyard_clearance(
                design, args.courtyard_layer, args.minimum_courtyard_mm
            )
            result["courtyard"] = data
            if data["conflicts"]:
                failed.append("courtyard.spacing")
        except (ValueError, KeyError) as exc:
            missing.append("courtyard")
            result["diagnostics"]["courtyard"] = str(exc)
    for net, layer, minimum in args.minimum_rail_mm2:
        key = f"rail.{net}.{layer}"
        try:
            rails = result.setdefault("rails", {})
            if net not in rails:
                rails[net] = rail_profile(board, net)
            actual = rails[net]["fill_mm2"][layer]
        except (ValueError, KeyError) as exc:
            missing.append(key)
            result["diagnostics"][key] = str(exc)
            continue
        if actual < minimum - 1e-9:
            failed.append(key)
    if args.signal:
        result["reference"] = {}
        for net in args.signal:
            key = f"reference.{net}"
            try:
                data = reference_details(
                    board,
                    [t for t in board.traces if t.net == net],
                    args.reference_net,
                    reference_layers=args.reference_layer,
                )
            except ValueError as exc:
                missing.append(key)
                result["diagnostics"][key] = str(exc)
                continue
            result.setdefault("reference_obstacles", {})[net] = reference_obstacles(
                board, data
            )
            result["reference"][net] = data
            for layer, coverage in data.items():
                del coverage[
                    "missing"
                ]  # gaps already include positions and primitive IDs
                if coverage["status"] != "covered":
                    failed.append(f"{key}.{layer}")
    return result


def inspect_native(result, proof):
    report = proof["report"]
    summary = proof["summary"]
    drc = report["drc"]
    result["native"] = {
        "status": summary["status"],
        "sha256": proof["sha256"],
        "pcb": report["pcb"],
        "drc": drc,
        "connections": compare_connections(report),
        "erc": {key: page["erc"] for key, page in report["sheets"].items()},
    }
    failures, gaps = copper_issues(summary.get("geometry"))
    result["failed"].extend(f"native.copper.{key}" for key in failures)
    result["missing"].extend(f"native.copper.{key}" for key in gaps)
    if summary["status"] not in ("passed", "warnings"):
        result["failed"].append("native.status")
    if summary["status"] == "warnings":
        result["warnings"].append("native.status")
    if summary["pcb_drc"] or not _drc_clean(drc):
        result["failed"].append("native.drc")
    if not drc["groups"]:
        result["missing"].append("native.drc.groups")
    if result["native"]["connections"]["differences"]:
        result["failed"].append("native.connections")
    for page, findings in result["native"]["erc"].items():
        if findings:
            result[
                "warnings" if all(x["type"] == "warn" for x in findings) else "failed"
            ].append(f"native.erc.{page}")


def receipt(path, kind):
    data = decode(path.read_bytes())
    if not isinstance(data, dict):
        raise TypeError(f"Expected {kind} object")
    return verified(data, kind)


def inspect_films(result, args, project, *, variant=None):
    path = args.films / "receipt.json"
    proof = receipt(path, "native-films/2")
    if proof["check_sha256"] != result["native"]["sha256"]:
        raise ValueError("Films and native check do not match")
    if args.artwork:
        films, members = checked_artwork(
            project,
            args.check,
            args.films,
            dnp=args.dnp,
            mechanical=args.mechanical,
            variant=variant,
            silk_font=args.silk_font,
            minimum_silk_iou=args.minimum_silk_iou,
        )
        result["artwork_sha256"] = {
            name: hashlib.sha256(blob).hexdigest() for name, blob in members.items()
        }
    else:
        films = review(
            args.manifest,
            args.check,
            args.films,
            dnp=args.dnp,
            mechanical=args.mechanical,
            variant=variant,
        )
    if decode(path.read_bytes()) != proof:
        raise ValueError("Film receipt changed during review")
    result["film_receipt"] = {"sha256": proof["sha256"], "files": proof["files"]}
    result["films"] = films
    if films["assembly"]["missing_supplier"]:
        result["warnings"].append("assembly.missing_supplier")
    for side, layer in films["layers"].items():
        for key in (
            "missing_traces",
            "missing_vias",
            "missing_pads",
            "copper_missing_mm2",
            "copper_extra_mm2",
            "silk_mask_overlap",
        ):
            if layer[key]:
                result["failed"].append(f"films.{side}.{key}")
        stencil = layer["stencil"]
        if stencil and (
            stencil["shared"] or stencil["missing"] or stencil["unexpected"]
        ):
            result["failed"].append(f"films.{side}.stencil")


def inspect_bundle(args):
    result = {
        "schema": "application-check/1",
        "sdk": __version__,
        "failed": [],
        "warnings": [],
        "missing": [],
        "diagnostics": {},
        "approval": None,
        "requests": {
            k: v
            for k, v in vars(args).items()
            if not isinstance(v, Path)
            and k not in ("saved", "variant")
            and (k != "artwork" or v)
            and (k not in ("silk_font", "minimum_silk_iou") or v is not None)
            and (
                k
                not in (
                    "pair_geometry",
                    "maximum_pair_mm",
                    "maximum_acute",
                    "maximum_pad_notches",
                    "courtyard_layer",
                    "minimum_courtyard_mm",
                )
                or v is not None
            )
            and (k != "minimum_rail_mm2" or v)
        },
    }
    stage = "project"
    try:
        project = Project.read(args.manifest)
        result["project_sha256"] = project.digest
        stage = "native"
        proof = read_check(args.check, project)
        inspect_native(result, proof)
        if args.saved is not None:
            from .pcb import verify_reopen

            stage = "reopen"
            raw = args.saved.read_bytes()
            saved = decode(raw)
            if not isinstance(saved, dict):
                raise ValueError("Expected the raw repour report")
            check_refill_identity(project, saved)
            reopened = proof["report"]
            delta = verify_reopen(project, saved, reopened)
            result["reopen"] = {
                "saved_sha256": hashlib.sha256(raw).hexdigest(),
                "sessions": [saved["session"], reopened["session"]],
                "rebuilt": saved["rebuilt"],
                "delta": delta,
            }
        stage = "copper"
        board = CopperBoard.from_project(project, evidence=proof)
        design = None
        if args.courtyard_layer is not None:
            from .design import Design

            path = project.board().pcb.atoms[0].path
            design = Design(project.streams[path].documents())
        metrics = measure(board, args, design=design)
        if args.maximum_acute is None and metrics.get("acute"):
            result["warnings"].append("routing.acute")
        if args.maximum_pad_notches is None and metrics["pad_notches"]["exposed"]:
            result["warnings"].append("routing.pad_notches")
        for key in ("failed", "missing"):
            result[key].extend(metrics.pop(key))
        result.update(metrics)
        plan = None
        if args.variant is not None:
            stage = "variant"
            variant_bytes = args.variant.read_bytes()
            plan = decode(variant_bytes)
            if not isinstance(plan, dict):
                raise ValueError("Expected an assembly plan")
        stage = "films"
        inspect_films(result, args, project, variant=plan)
        if plan is not None:
            stage = "variant"
            review_result = result["films"].pop("variant")
            result["variant"] = {
                "name": plan["name"],
                "sha256": hashlib.sha256(variant_bytes).hexdigest(),
                **review_result,
            }
            for key in ("non_smt_paste", "supplier_differences", "missing_both"):
                if review_result[key]:
                    result["warnings"].append("variant." + key)
        stage = "binding"
        if (
            inventory(args.manifest.parent) != project.files
            or decode(args.check.read_bytes()) != proof
            or (args.variant is not None and args.variant.read_bytes() != variant_bytes)
            or (args.saved is not None and args.saved.read_bytes() != raw)
        ):
            raise ValueError("Project or check changed during review")
    except (
        OSError,
        ValueError,
        EasyEDAError,
        KeyError,
        TypeError,
        BadZipFile,
        ImportError,
        IndexError,
    ) as exc:
        if isinstance(exc, ArtworkConflict):
            result["film_conflicts"] = exc.conflicts
            if exc.review is not None:
                result["films"] = exc.review
        absent = isinstance(exc, (FileNotFoundError, ImportError, KeyError)) or (
            isinstance(exc, CopperEvidenceError) and exc.code == "MISSING_COPPER"
        )
        result["missing" if absent else "failed"].append(stage)
        result["diagnostics"][stage] = f"{type(exc).__name__}: {exc}"
    result["status"] = (
        "failed"
        if result["failed"]
        else "incomplete"
        if result["missing"]
        else "warnings"
        if result["warnings"]
        else "measured"
    )
    return result


def inspect_design(
    manifest,
    check,
    films,
    *,
    saved=None,
    artwork=False,
    silk_font=None,
    minimum_silk_iou=None,
    variant=None,
    dnp=(),
    mechanical=(),
    minimum_gap_mm=None,
    pair=None,
    tolerance_mm=None,
    pair_geometry=None,
    maximum_pair_mm=None,
    maximum_acute=None,
    maximum_pad_notches=None,
    minimum_courtyard_mm=None,
    courtyard_layer=None,
    minimum_rail_mm2=(),
    signals=(),
    reference_net=None,
    reference_layers=None,
):
    """Check a saved board, its native-check receipt and native-films directory.

    Pass the raw repour JSON path as saved to require a distinct second session.
    Use artwork=True for independent two-layer mask, paste and profile review.
    Pass a variant JSON path in addition to explicit DNP and mechanical lists.
    Supply four REF.PIN strings in positive start/end, negative start/end order.
    Optional pair_geometry is (width_mm, gap_mm, band_mm, minimum_fraction).
    Optional limits cover the longer path, acute centerline angles, exposed
    pad-to-track notches, same-side courtyards and drilled rail fill minima.
    Layer IDs map each signal layer to a different reference layer.
    The application-check/1 report includes failures and missing evidence.
    No result grants production approval.
    """
    for names in (dnp, mechanical, signals, pair, minimum_rail_mm2):
        if isinstance(names, (bytes, str, dict)):
            raise ValueError("expected a sequence of names")  # noqa: TRY004 - invalid inspection option
    args = argparse.Namespace(
        manifest=Path(manifest),
        check=Path(check),
        films=Path(films),
        artwork=artwork,
        silk_font=None if silk_font is None else Path(silk_font),
        minimum_silk_iou=minimum_silk_iou,
        variant=None if variant is None else Path(variant),
        saved=None if saved is None else Path(saved),
        dnp=list(dnp),
        mechanical=list(mechanical),
        minimum_gap_mm=minimum_gap_mm,
        pair=None if pair is None else list(pair),
        tolerance_mm=tolerance_mm,
        pair_geometry=pair_geometry,
        maximum_pair_mm=maximum_pair_mm,
        maximum_acute=maximum_acute,
        maximum_pad_notches=maximum_pad_notches,
        minimum_courtyard_mm=minimum_courtyard_mm,
        courtyard_layer=courtyard_layer,
        minimum_rail_mm2=list(minimum_rail_mm2),
        signal=list(signals),
        reference_net=reference_net,
        reference_layer=dict(reference_layers or {}),
    )
    if args.pair is not None and len(args.pair) != 4:
        raise ValueError("expected four endpoints")
    return inspect_bundle(_validate(args))


def inspect_process(manifest, check, films, *, profile, variant, sections=None):
    """Review an identity-bound native export against a project-supplied profile."""
    from zipfile import ZipFile

    from ._assessment import _describe, digest
    from .artwork import (
        _view_drills,
        drill_operations,
        film_geometry,
        gerber_geometry,
        inner_copper,
    )
    from .assembly import apply_variant, read_assembly
    from .delivery import _check_registered, _match_operations, verify_bundle
    from .dfm import inspect_layers
    from .fab import FabView
    from .fab.films import artwork_layers
    from .native_films import (
        _DRILL_FILMS,
        _LAYER_FILMS,
        _OUTLINE,
        _check_outline,
        _gerber,
    )

    manifest, check, films = map(Path, (manifest, check, films))
    project = Project.read(manifest)
    apply_variant(read_assembly(project), variant)
    view = FabView.from_project(project)
    proof = read_check(check, project)
    report = verify_bundle(manifest, check, films)
    board = CopperBoard.from_project(project, evidence=proof)
    receipt = verified(decode((films / "receipt.json").read_bytes()), "native-films/2")
    archive = films / "gerber.zip"
    images = {
        layer: {"copper": g} for layer, g in inner_copper(archive, board.layers).items()
    }
    with ZipFile(archive) as z:
        names = z.namelist()
        if len(names) != len(set(names)) or any(
            n.lower().endswith(".drl")
            and n not in {s[0] for s in _DRILL_FILMS.values()}
            for n in names
        ):
            raise ValueError("Duplicate or unsupported films")
        outline, _ = _gerber(z, _OUTLINE)
        _check_outline(outline)
        profile_image = gerber_geometry(outline, arc_error=0.0001)
    for layer, side in ((1, "top"), (2, "bottom")):
        images[layer] = {}
        for kind, (name, _) in _LAYER_FILMS[side].items():
            if name in names and kind != "paste":
                try:
                    images[layer][kind] = film_geometry(archive, side, kind)
                except EasyEDAError as exc:
                    if kind != "silk" or "no graphical objects" not in str(exc):
                        raise
    masks = {k for k in (1, 2) if "mask" in images[k]}
    for layer in artwork_layers(view, board.layers):
        if layer.role == "BOARD_OUTLINE":
            _check_registered(view, layer, profile_image, _OUTLINE[0])
        elif layer.role == "SOLDERMASK":
            face = 1 if layer.side == "TOP" else 2
            if face not in masks:
                raise ValueError("Missing mask " + layer.key)
            _check_registered(view, layer, images[face]["mask"], layer.key)
            masks.remove(face)
    if masks:
        raise ValueError("Unexpected mask layer")
    hits = []
    sources = {}
    for role, expected in _view_drills(view).items():
        if expected or _DRILL_FILMS[role][0] in names:
            observed = drill_operations(archive, role)
            matches = _match_operations(expected, observed, 0.003, unique_sources=True)
            if role != "via_subset":
                hits.extend(matches)
                sources.update(
                    {o.source: e.source for e, o in zip(expected, matches, strict=True)}
                )
    from .delivery import _pre_drill_copper

    for layer in board.layers:
        expected = _pre_drill_copper(board, layer)
        image = images[layer].get("copper")
        if (
            image is None
            or not image.buffer(0.003).covers(expected)
            or not expected.buffer(0.003).covers(image)
        ):
            raise ValueError(f"Unregistered copper on layer {layer}")
    result = inspect_layers(board, images, hits, profile, sections=sections)
    result["evidence"].update(
        project_sha256=project.digest,
        board=project.board().uuid,
        pcb=report["pcb"],
        check_sha256=proof["sha256"],
        films_sha256=receipt["sha256"],
        variant_sha256=digest(variant),
        drills=len(hits),
        drill_sources=sources,
        sections_sha256=digest(_describe(sections or {})),
        layers=board.layers,
    )
    if (
        inventory(manifest.parent) != project.files
        or verify_bundle(manifest, check, films) != report
        or decode((films / "receipt.json").read_bytes()) != receipt
        or decode(check.read_bytes()) != proof
    ):
        raise ValueError("Changed inspection inputs")
    return result


def main(argv=None):
    result = inspect_bundle(parse(argv))
    print(
        json.dumps(
            result, default=encode, ensure_ascii=False, allow_nan=False, indent=2
        )
    )
    return {"failed": 1, "incomplete": 2}.get(result["status"], 0)


if __name__ == "__main__":
    raise SystemExit(main())
