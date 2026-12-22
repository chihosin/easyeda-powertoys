"""Compose a review from a saved graph, local document plots and actual saved artwork."""

from collections import defaultdict
from csv import DictWriter
from html import escape
from io import StringIO
from math import dist

from easyeda_powertoys.assembly import (
    BOM_FIELDS,
    PNP_FIELDS,
    apply_variant,
    bom_rows,
    placement_rows,
    read_assembly,
)
from easyeda_powertoys.drawing import draw_footprint, draw_page, draw_symbol
from easyeda_powertoys.eprj3 import compact, decode
from easyeda_powertoys.fab import FabView
from easyeda_powertoys.fab.paths import bounds
from easyeda_powertoys.fab.svg import write_svg_board
from easyeda_powertoys.library import Library
from easyeda_powertoys.schematic import Schematic


def table(fields, rows):
    out = StringIO(newline="")
    writer = DictWriter(out, fields)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _markers(svg, markers, prefix, radius):
    style = "<style>.spot{fill:transparent;stroke:none}.spot:target,.spot:hover{fill:#ed315355;stroke:#ed3153;stroke-width:0.2%}</style>"
    lines = [style]
    for key, target, (x, y), title, nc in markers:
        if nc:
            lines.append(
                f'<path d="M {x:.8f} {y:.8f} m -1.5 -1.5 l 3 3 m -3 0 l 3 -3" stroke-width="0.8"/>'
            )
        lines.append(
            f'<a href="{prefix}index.html#{target}"><title>{escape(title)}</title><circle class="spot" id="{key}" cx="{x:.8f}" cy="{y:.8f}" r="{radius}"/></a>'
        )
    return svg.removesuffix("</svg>\n") + "\n".join(lines) + "\n</svg>\n"


def _assets(project, files):
    lib = Library(project)
    health = lib.health()
    assets = []
    for uid, doc in sorted(lib.docs.items()):
        if doc.kind not in ("SYMBOL", "FOOTPRINT"):
            continue
        (meta,) = doc.of("META")
        for part in (
            [a.key[2] for a in doc.of("PART")] if doc.kind == "SYMBOL" else [None]
        ):
            path = f"library/{len(assets) + 1}.svg"
            files[path] = (
                draw_symbol(doc, part, project=project).svg
                if part
                else draw_footprint(doc)
            )
            assets.append(
                {
                    "uuid": uid,
                    "part": part,
                    "title": meta.body.get("title", ""),
                    "kind": doc.kind,
                    "svg": path,
                }
            )
    return assets, [
        {"device": r["device"], "status": r["status"]} for r in health["models"]
    ]


def _sheets(schematic, graph, files, markers, warnings):
    sheets = []
    notes = []
    pins = defaultdict(dict)
    for n, g in enumerate(graph["groups"], 1):
        for i, pin in enumerate(g["pins"], 1):
            key = pin["owner"]["id"], pin["source"]["id"]
            pins[pin["instance"]][key] = (n, i, pin)
    variables = {v["instance"]: v["texts"] for v in schematic.variables()["instances"]}
    for instance, page in sorted(schematic.pages.items()):
        by_pin = pins[instance]
        stem = f"schematics/{len(sheets) + 1}"
        svg = stem + ".svg"
        layout = stem + ".layout.json"
        names = {key[0]: p["ref"] for key, (_, _, p) in by_pin.items()}
        texts = {r["source"]["line"]: r["resolved"] for r in variables[instance]}
        for t in variables[instance]:
            if t["unresolved"]:
                warnings.append(f"{instance}: unresolved {t['text']}")
        drawing = draw_page(
            page, references=names, texts=texts, project=schematic.project
        )
        warnings.extend(drawing.layout["diagnostics"])
        targets = []
        for pin in drawing.layout["pins"]:
            binding = by_pin.pop((pin["owner"], pin["source"]["id"]), None)
            if binding:
                n, i, p = binding
                x, y = p["point"]
                if dist(pin["point"], (x, -y)) > 1e-6 or pin["source"] != p["source"]:
                    raise ValueError(f"Misplaced pin {p['ref']}.{p['pin']}")
                key = f"p{n}-{i}"
                pin["id"] = key
                markers[key] = f"{svg}#{key}"
                targets.append(
                    (key, f"n{n}", pin["point"], p["ref"] + "." + p["pin"], p["nc"])
                )
        if by_pin:
            raise ValueError("Unlocated graph pin")
        files[svg] = _markers(drawing.svg, targets, "../", 3)
        files[layout] = compact(drawing.layout)
        sheets.append(
            {
                "instance": instance,
                "document": page.document.uuid,
                "title": schematic.project.profile["sheets"][page.document.uuid].get(
                    "title", ""
                ),
                "svg": svg,
                "layout": layout,
            }
        )
        notes.extend(
            {"instance": instance, **t}
            for t in drawing.layout["texts"]
            if t["source"]["type"] == "TEXT"
        )
    files["notes.json"] = compact(notes)
    return sheets


def _pcb(project, graph, files, links, warnings):
    if not graph["pcb"]:
        return []
    view = FabView.from_project(
        project, graph["board"], allow_missing_outline=True, diagnostic=True
    )
    frame = None
    if not view.layers["BOARD_OUTLINE"]:
        frame = bounds(
            path
            for items in view.layers.values()
            for item in items
            for path in item.paths
        )
    warnings.extend(view.diagnostics)
    bindings = {}
    for n, g in enumerate(graph["groups"], 1):
        for i, p in enumerate(g["pins"], 1):
            for pad in p["pads"]:
                key = (pad["ref"] + "/" + pad["pad"], p["pin"], pad["net"])
                if key in bindings:
                    raise ValueError("Ambiguous physical pad")
                bindings[key] = (n, i)
    layers = []
    routing = []
    for layer, items in sorted(view.layers.items()):
        if layer not in ("TOP", "BOTTOM") and not layer.startswith("INNER_"):
            continue
        path = f"pcb/layers/{layer}.svg"
        svg = write_svg_board(
            view,
            ["BOARD_SUBSTRATE", layer, "DRILLS", "SLOTS", "BOARD_OUTLINE"],
            scale=24,
            frame_mm=frame,
            clip_to_outline=frame is None,
            size_unit="px",
            margin_mm=1,
        )
        targets = []
        for idx, item in enumerate(items, 1):
            x, y, u, v = bounds(item.paths)
            a, b = view.origin
            box = [round(s, 8) for s in (x - a, y - b, u - x, v - y)]
            rec = {
                "layer": layer,
                "source": item.source,
                "kind": item.kind,
                "net": item.net,
                "pin": item.pin,
                "bbox": box,
                "width_mm": item.width,
            }
            routing.append(rec)
            if item.kind == "pad_land":
                binding = bindings.get((item.source, item.pin, item.net))
                if not binding:
                    continue
                n, i = binding
                key = f"a{idx}"
                point = ((x + u) / 2 - a, (y + v) / 2 - b)
                rec["id"] = key
                links[f"p{n}-{i}"].append(
                    {
                        "layer": layer,
                        "source": item.source,
                        "href": path + "#" + key,
                        "bbox": box,
                    }
                )
                targets.append((key, f"n{n}", point, item.source, False))
        files[path] = _markers(svg, targets, "../../", 0.35)
        layers.append({"key": layer, "svg": path, "items": len(items)})
    if not layers:
        raise ValueError("Missing copper layers")
    files["pcb/manifest.json"] = compact(
        {"schema": "easyeda.pcb-layers.v1", "layers": layers}
    )
    files["pcb/board_summary.json"] = compact(
        {
            "pcb": graph["pcb"],
            "origin_mm": view.origin,
            "layers": layers,
            "drills": len(view.layers["DRILLS"]),
            "slots": len(view.layers["SLOTS"]),
        }
    )
    doc = project.board(graph["board"]).pcb
    routes = [
        {"source": r.location(), "body": r.body}
        for r in doc.atoms
        if r.key[1] in ("LINE", "ARC", "VIA", "POUR", "REGION")
    ]
    files["pcb/routing_context.json"] = compact(
        {
            "coordinates": "mm, canvas, Y down",
            "artwork": routing,
            "records": routes,
            "record_coordinates": "mil, document, Y up",
        }
    )
    return layers


def _parts(project, graph, args, files):
    logical = read_assembly(project, graph["board"], "schematic")
    physical = read_assembly(project, graph["board"]) if graph["pcb"] else []
    variant = "basis"
    if args.plan:
        plan = decode(args.plan.read_text(encoding="utf8"))
        variant = plan["name"]
        if variant == "basis" or any(c in variant for c in "/\\:"):
            raise ValueError("Invalid plan name")
        logical = apply_variant(logical, plan)
        if physical:
            physical = apply_variant(physical, plan)
    if args.variant and variant != args.variant:
        raise ValueError("Unknown variant")
    bom = bom_rows(logical, include_dnp=True)
    pnp = placement_rows(physical)
    for row in pnp:
        row["Rotation"] = float(row["Rotation"])
    files["bom.csv"] = table(BOM_FIELDS, bom)
    if graph["pcb"]:
        files["pcb/pnp.csv"] = table(PNP_FIELDS, pnp)

    def rows(data):
        return {r["Designator"]: i for i, r in enumerate(data, 2)}

    b, p = rows(bom), rows(pnp)
    parts = {part.ref: part for part in physical}
    parts.update({part.ref: part for part in logical})
    return variant, [
        {
            "id": f"c{i}",
            "ref": ref,
            "comment": part.fields.get("Comment", ""),
            "footprint": part.fields.get("Footprint", ""),
            "fit": part.fit,
            "bom_row": b.get(ref),
            "pnp_row": p.get(ref),
        }
        for i, (ref, part) in enumerate(sorted(parts.items()), 1)
    ]


def _html(summary):
    def link(path, text):
        return f'<a href="{escape(path)}">{escape(text)}</a>'

    parts = summary["components"]
    by_ref = {p["ref"]: p for p in parts}
    refs = defaultdict(list)
    body = [
        '<html lang="en"><head><meta charset="utf-8"/><title>Design review</title><style>body{font:16px/1.6 system-ui;color:#233446;max-width:1100px;margin:auto;padding:1em}a{color:#006858;padding:4px}table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:6px;border-bottom:1px solid #dde4e3}tr:target,section:target{background:#fff1c7}h2{margin-top:2em}h3{margin-bottom:0}small{color:#4e6275}</style></head><body>',
        f"<h1>Design review · {escape(summary['variant'])}</h1>",
        "<p>Saved project · independent compilation · "
        + link("design_review_report.json", "Diagnostics")
        + link("bom.csv", "BOM")
        + link("compilation.json", "Graph")
        + "</p>",
    ]
    for i, s in enumerate(summary["sheets"], 1):
        body.append(link(s["svg"], f"{i} · {s['title']}"))
    for layer in summary["layers"]:
        body.append(link(layer["svg"], layer["key"]))
    body.append('<h2 id="nets">Networks</h2>')
    for g in summary["networks"]:
        body.append(link("#" + g["id"], g["name"]))
    for g in summary["networks"]:
        body.append(f'<section id="{g["id"]}"><h3>{escape(g["name"])}</h3>')
        for pin in g["pins"]:
            part = by_ref[pin["ref"]]
            refs[pin["ref"]].append(link("#" + g["id"], pin["pin"]))
            body.append(
                "<div>"
                + link("#" + part["id"], pin["ref"])
                + link(pin["sheet"], "Pin " + pin["pin"])
                + " ".join(
                    link(r["href"], r["source"] + " · " + r["layer"])
                    for r in pin["pads"]
                )
                + "</div>"
            )
        body.append("</section>")
    body.append(
        "<h2>Assembly</h2><table><tr><th>Ref</th><th>Part</th><th>Fit</th><th>BOM row</th><th>Placement row</th><th>Pins</th></tr>"
    )
    for p in parts:
        row = [
            escape(p["ref"]),
            escape(p["comment"]),
            p["fit"],
            str(p["bom_row"] or "—"),
            str(p["pnp_row"] or "—"),
            " ".join(refs[p["ref"]]),
        ]
        body.append(f'<tr id="{p["id"]}"><td>' + "</td><td>".join(row) + "</td></tr>")
    body.append("</table><h2>Library</h2>")
    for a in summary["drawings"]:
        body.append(
            "<div>"
            + link(
                a["svg"],
                a["kind"] + " · " + (a["title"] or a["uuid"]) + " " + (a["part"] or ""),
            )
            + "</div>"
        )
    return "\n".join(body + ["</body></html>"])


def review(project, args):
    schematic = Schematic(project, args.board)
    graph = schematic.graph()
    graph["instances"].sort()
    files = {"compilation.json": compact(graph)}
    warnings = []
    markers = {}
    links = defaultdict(list)
    sheets = _sheets(schematic, graph, files, markers, warnings)
    layers = _pcb(project, graph, files, links, warnings)
    assets, models = _assets(project, files)
    variant, parts = _parts(project, graph, args, files)
    networks = []
    for n, g in enumerate(graph["groups"], 1):
        pins = []
        for i, pin in enumerate(g["pins"], 1):
            key = f"p{n}-{i}"
            pads = links[key]
            if {p["source"] for p in pads} != {
                p["ref"] + "/" + p["pad"] for p in pin["pads"]
            }:
                raise ValueError("Unlocated physical pad")
            pins.append(
                {
                    "ref": pin["ref"],
                    "pin": pin["pin"],
                    "nc": pin["nc"],
                    "sheet": markers[key],
                    "pads": pads,
                }
            )
        names = sorted(set(g["names"] + g.get("pcb_names", [])))
        networks.append(
            {
                "id": f"n{n}",
                "name": " / ".join(names)
                or ("NC " if any(p["nc"] for p in pins) else "Group ") + str(n),
                "pins": pins,
            }
        )
    summary = {
        "schema": "easyeda.review-summary.v1",
        "sha256": project.digest,
        "board": graph["board"],
        "variant": variant,
        "sheets": sheets,
        "networks": networks,
        "components": parts,
        "layers": layers,
        "drawings": assets,
    }
    files["index.html"] = _html(summary)
    files["review_summary.json"] = compact(summary)
    files["design_review_report.json"] = compact(
        {
            "source": "saved files",
            "compiler": "independent",
            "native_netlist": False,
            "diagnostics": graph["diagnostics"],
            "models": models,
            "warnings": warnings,
        }
    )
    files["README.md"] = (
        "# Design review\n\nOpen [index.html](index.html) after extraction. Select a network, then a pin or a copper pad. Highlighted points link back to the network. BOM and placement row numbers include the header.\n\nThe graph uses saved schematic records. Inspect [diagnostics](design_review_report.json) before relying on connectivity. Saved artwork can be stale. This review does not run ERC, DRC or repour.\n"
    )
    sources = []
    if args.include_source_docs:
        data = {"profile": project.profile, "files": project.files}
        if not args.no_indexes:
            data["indexes"] = project.summary()
        base = "source_documents/"
        files[base + "design.json"] = compact(data)
        files[base + "netlist.json"] = compact(networks)
        files[base + "design.net"] = table(
            ("Network", "Ref", "Pin", "NC"),
            [
                {
                    "Network": g["name"],
                    "Ref": p["ref"],
                    "Pin": p["pin"],
                    "NC": int(p["nc"]),
                }
                for g in networks
                for p in g["pins"]
            ],
        )
        for path in project.files:
            files[base + "project/" + path] = (
                project.manifest.parent / path
            ).read_bytes()
        sources = sorted(k for k in files if k.startswith(base))
    manifest = {
        "schema": "easyeda.design_review_manifest.d0",
        "project_sha256": project.digest,
        "board": graph["board"],
        "variant": variant,
        "sheets": sheets,
        "layers": layers,
        "source_documents": sources,
    }
    return manifest, {
        k: (v.encode() if isinstance(v, str) else v) for k, v in files.items()
    }
