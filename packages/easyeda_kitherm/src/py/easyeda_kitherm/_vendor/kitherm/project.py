"""Project file: everything the user chooses in the wizard, saved as JSON next
to the board (``<board>.thermal.json``). Paths inside are relative to the
project file so the folder can be moved or committed.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from . import kicad

VERSION = 1

# Thermal conductivity presets, W/(m K). Shown in the UI as suggestions.
MATERIALS = {
    "Silicon": 149.0,
    "Silicon carbide (SiC)": 370.0,
    "Gallium nitride (GaN)": 130.0,
    "Copper": 398.0,
    "Aluminium": 237.0,
    "Tin (lead finish)": 66.0,
    # IC pins and exposed pads are the package's lead frame: a copper alloy,
    # not pure copper; older SOIC / TSOP / QFP parts may use Alloy 42
    "Copper alloy leadframe (C194)": 260.0,
    "Copper alloy leadframe (C7025)": 172.0,
    "High-conductivity Cu leadframe (C151 / C18150)": 350.0,
    "Alloy 42 leadframe (Fe-Ni)": 13.0,
    "Gold bond wire": 318.0,
    "Aluminium bond wire": 237.0,
    "FR4": 0.3,
    "Polyimide": 0.2,
    "Aluminium nitride (AlN)": 170.0,
    "Alumina (Al2O3)": 25.0,
    "Silver epoxy": 11.0,
    "Die-attach epoxy (standard)": 1.1,      # AN-1520's die attach; non-conductive epoxies 0.3 ... 1.5
    "Die-attach film (DAF)": 0.3,
    "Silver sinter": 200.0,
    "SAC305 solder": 58.0,
    "SnPb solder": 50.0,
    "Thermal interface pad": 3.0,
    "Mold compound (package)": 0.8,
    "Mold compound, high-thermal": 3.0,
    "IC package body (effective)": 20.0,
    "Ceramic capacitor body": 3.0,
    "Ferrite (inductor body)": 4.0,
    "Moulded inductor body (effective)": 5.0,
    "Air (still)": 0.026,
}

# How the material lists are grouped in the UI (anything not listed: "Other")
MATERIAL_GROUPS = {
    "Semiconductors": ["Silicon", "Silicon carbide (SiC)", "Gallium nitride (GaN)"],
    "Metals": ["Copper", "Aluminium", "Tin (lead finish)"],
    "Lead frames & pins": ["Copper alloy leadframe (C194)", "Copper alloy leadframe (C7025)",
                           "High-conductivity Cu leadframe (C151 / C18150)", "Alloy 42 leadframe (Fe-Ni)",
                           "Gold bond wire", "Aluminium bond wire"],
    "Solders, attach & interface": ["SAC305 solder", "SnPb solder", "Silver sinter", "Silver epoxy",
                                    "Die-attach epoxy (standard)", "Die-attach film (DAF)", "Thermal interface pad"],
    "Package & passive bodies": ["IC package body (effective)", "Mold compound (package)", "Mold compound, high-thermal",
                                 "Ceramic capacitor body", "Ferrite (inductor body)",
                                 "Moulded inductor body (effective)"],
    "Board & substrates": ["FR4", "Polyimide", "Aluminium nitride (AlN)", "Alumina (Al2O3)"],
    "Other": ["Air (still)"],
}

# Presets for a heat source's body + attach.
SOURCE_PRESETS = {
    "bare_die": dict(label="Bare die (silicon on die attach)", contact="full",
                     body=dict(t=0.27, k=149.0), attach=dict(t=0.025, k=11.0)),
    "smd_package": dict(label="SMD package soldered on its pads", contact="pads",
                        body=dict(t=1.0, k=20.0), attach=dict(t=0.05, k=58.0)),
    "exposed_pad": dict(label="Package with exposed thermal pad (QFN, DPAK...)", contact="pads",
                        body=dict(t=0.9, k=30.0), attach=dict(t=0.05, k=58.0)),
    "resistor": dict(label="Chip resistor", contact="pads",
                     body=dict(t=0.45, k=25.0), attach=dict(t=0.05, k=58.0)),
    "custom": dict(label="Custom", contact="full",
                   body=dict(t=0.5, k=10.0), attach=dict(t=0.0, k=58.0)),
}

# Surface groups the model always produces (if non-empty). Per-source groups
# src_<REF>_top / src_<REF>_sides are added for each heat source.
SURFACES = {
    "bottom_cu": "Bottom copper (faces of copper on the bottom of the board)",
    "bottom_bare": "Bottom laminate between the copper, and bottom copper walls",
    "top_cu": "Top copper (faces of copper on the top of the board)",
    "top_bare": "Top laminate between the copper, and top copper walls",
    "edges": "Board edges and cut-outs (or the cut faces of a cropped region)",
    "sources_top": "Far faces of all heat-source bodies (where a heatsink would sit)",
    "sources_sides": "Other exposed faces of all heat-source bodies and attach layers",
}

BC_TYPES = ("fixed", "convection", "flux")


def default_project(board_path: Path, board: kicad.Board | None = None) -> dict:
    board = board or kicad.load_board(board_path)
    diel = {l.name: 0.3 for l in board.stackup if l.type == "dielectric"}
    proj = {
        "version": VERSION,
        "board": board_path.name,
        "output_dir": "thermal_sim",
        "case": "baseline",
        "materials": {
            "copper_k": 398.0,
            "dielectric_k": diel,
            "via_plating": 0.025,
            "via_fill_k": 0.0,
            "pth_fill_k": 58.0,       # components' plated holes: solder round the lead (SAC305); 0 = empty
            "finish": "hasl",         # exposed-copper finish (mask.FINISHES): its emissivity
            "mask_k": 0.25,           # solder mask conductivity; its thickness comes from the stack-up
        },
        "geometry": {
            "copper_source": "kicad",  # "kicad": kicad-cli STEP export (KiCad 9+); "builtin": own reader
            "nets": {"mode": "all"},   # all | sources | power | custom (+ "list")
            "include_tracks": True,
            "include_zones": True,
            "include_vias": True,
            "custom_pads": True,      # read custom pads' primitive outlines
            "region": None,           # [x0, y0, x1, y1] board mm, or None for the whole board
            "solder_mask": "board",   # "board": masked / exposed faces from the board's mask; "none": all one
        },
        "body_outline": "fab",     # new heat-source bodies: "fab" (package outline, else courtyard) or "courtyard"
        "sources": [],
        "boundaries": [
            {"name": "Cold plate under the board", "type": "fixed", "T": 25.0,
             "surfaces": ["bottom_cu", "bottom_bare"]},
        ],
        "ambient_C": 25.0,        # the air temperature: convection boundaries follow it unless they set their own T
        "solver": {"linear_tolerance": "auto"},
    }
    # the sizes Auto all sizes would pick, per part: each heat source added
    # later gets its own near / inside sizes from its dimensions (part_sizes)
    a = auto_mesh(proj, board)
    proj["mesh"] = {k: a[k]["value"] for k in ("fine", "copper", "max", "copper_far", "grade_mm")}
    proj["mesh"]["per_part"] = True
    return proj


def load_board(project: dict, path=None) -> kicad.Board:
    """The project's board with its stack-up overrides applied
    (geometry.layer_thickness: {layer name: mm}, e.g. 1 oz copper on a 2 oz
    design). Use this rather than kicad.load_board wherever thickness matters."""
    b = kicad.load_board(path or board_path(project))
    return kicad.apply_thickness(b, (project.get("geometry") or {}).get("layer_thickness"))


def _r(v):
    """Round a size to 2 significant digits (0.0437 -> 0.044, 1.27 -> 1.3)."""
    if v <= 0:
        return v
    import math
    d = 1 - int(math.floor(math.log10(v)))
    return round(v, max(0, d))


def part_sizes(project: dict, mesh: dict | None = None) -> dict:
    """Element sizes of each heat source in "auto (per part)" mode
    (mesh["per_part"]): {ref: dict(near, inside, step, why)}.

    near    on the board next to the part: its smaller side / 10, within
            0.02 mm ... max (the copper keeps its own size there anyway)
    inside  a box body: a quarter of its thickness or its smaller side / 8,
            within 0.02 mm ... max, or the source's own mesh_size; its attach
            / solder layer takes the near size, no coarser than the copper
    step    a 3D part model: each solid its own size (its part's size / 40 or
            its own thickness, no finer than half the part's near size, or the
            Part models element size; model._part_size); inside is None"""
    m = mesh or project.get("mesh") or {}
    mx = float(m.get("max") or 3.0)
    out = {}
    for s in project.get("sources") or []:
        b = s["body"]
        a = min(float(b["w"]), float(b["h"]))
        near = _r(max(0.02, min(mx, a / 10)))
        why = f"near: smaller side {a:.3g} mm / 10"
        bm = step_model(s)
        if bm:
            user = float(bm.get("mesh_size") or 0)
            out[s["ref"]] = dict(near=near, inside=None, step=True, user=user or None,
                                 why=why + ("; inside: its solids' own sizes" if not user else
                                            f"; inside: {user:g} mm (Part models)"))
            continue
        user = float(s.get("mesh_size") or 0)
        own = min(float(b["t"]) / 4, a / 8)
        inside = _r(user) if user > 0 else _r(max(0.02, min(mx, own)))
        out[s["ref"]] = dict(near=near, inside=inside, step=False, user=user or None,
                             why=why + (f"; inside: {user:g} mm (set on the part)" if user > 0 else
                                        f"; inside: a quarter of its thickness ({float(b['t']):.3g} mm) or its "
                                        "smaller side / 8, whichever is smaller"))
    return out


def auto_mesh(project: dict, board: kicad.Board) -> dict:
    """Suggested element sizes, each with the reason:
    {key: dict(value, why)} for fine (near heat sources), source (in heat
    sources), copper and max."""
    reg = (project.get("geometry") or {}).get("region")
    x0, y0, x1, y1 = reg if reg else board.bbox
    diag = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
    where = "the region" if reg else "the board"
    out = {}
    cu = _r(max(0.08, min(0.5, diag / 100)))
    out["copper"] = dict(value=cu, why=f"{where} diagonal {diag:.0f} mm / 100, kept within 0.08–0.5 mm")
    mx = _r(max(cu, 0.3, min(3.0, diag / 30)))
    out["max"] = dict(value=mx, why=f"{where} diagonal {diag:.0f} mm / 30, kept within 0.3–3 mm")
    srcs = project.get("sources") or []
    box = [s for s in srcs if not step_model(s)]
    if srcs:
        s0 = min(srcs, key=lambda s: min(s["body"]["w"], s["body"]["h"]))
        a = min(s0["body"]["w"], s0["body"]["h"])
        fine = _r(max(0.02, min(cu, a / 10)))
        out["fine"] = dict(value=fine, why=f"smallest heat source {s0['ref']}: {a:.2g} mm / 10, kept within 0.02 mm–copper size")
    else:
        fine = _r(max(0.02, min(0.1, diag / 300)))
        out["fine"] = dict(value=fine, why=f"no heat sources yet: {where} diagonal / 300")
    if box:
        def own(s):
            b = s["body"]
            return min(b["t"] / 4, min(b["w"], b["h"]) / 8)
        s1 = min(box, key=own)
        b = s1["body"]
        v = _r(max(0.02, min(mx, own(s1))))
        out["source"] = dict(value=v, why=f"thinnest heat source {s1['ref']}: a quarter of its thickness ({b['t']:.2g} mm) "
                                          f"or its width / 8, whichever is smaller")
    else:
        out["source"] = dict(value=fine, why="no box heat sources (3D part models have their own size): same as near heat sources")
    t_cu = min([l.thickness for l in board.stackup if l.type == "copper" and l.thickness > 0] or [0.035])
    far = _r(max(cu, min(mx, 2 * cu, 15 * t_cu)))
    out["copper_far"] = dict(value=far, why=f"2 x the copper size, at most 15 x the thinnest copper ({t_cu * 1000:.0f} um) "
                                            "and max: copper far from the heat sources carries little temperature change, "
                                            "but flatter elements make the solver struggle")
    pp = part_sizes(project, dict(copper=cu, max=mx))
    out["per_part"] = dict(value=bool(pp), why="each heat source gets its own sizes, on the board next to it and "
                                                "inside it, from its own dimensions")
    out["parts"] = dict(value=pp, why="per heat source")
    g_far = _r(max(1.0, min(15.0, diag / 3)))
    g_near = _r(max(0.5, g_far / 5))
    out["grade_mm"] = dict(value=[g_near, g_far], why=f"copper keeps its size within {g_near:g} mm of the heat sources and "
                                                      f"reaches the far size at {g_far:g} mm ({where} diagonal / 3, at most 15 mm)")
    return out


BODY_OUTLINES = ("fab", "courtyard")      # what a new heat source's body is sized from (project body_outline)


def body_outline(project: dict | None) -> str:
    """The project's body_outline: "fab" (the package outline on the fab
    layer, else the courtyard; the default) or "courtyard"."""
    o = (project or {}).get("body_outline") or "fab"
    return o if o in BODY_OUTLINES else "fab"


def new_source(fp: kicad.Footprint, preset="smd_package", power=1.0, outline: str = "fab") -> dict:
    """A heat source on footprint fp; its body is sized from outline ("fab":
    the package outline when credible, else the courtyard; "courtyard")."""
    p = copy.deepcopy(SOURCE_PRESETS[preset])
    x0, y0, x1, y1 = fp.body_box(outline)
    return {
        "ref": fp.ref,
        "power": power,
        "preset": preset,
        "contact": p["contact"],
        "body": {"w": round(x1 - x0, 4), "h": round(y1 - y0, 4),
                 "cx": round((x0 + x1) / 2, 4), "cy": round((y0 + y1) / 2, 4),
                 "t": p["body"]["t"], "k": p["body"]["k"]},
        "attach": dict(p["attach"]),
    }


def step_model(src: dict) -> dict | None:
    """The source's STEP body model if it is switched on and set up."""
    bm = src.get("body_model")
    if bm and bm.get("enabled", True) and bm.get("solids"):
        return bm
    return None


def source_power(src: dict) -> float:
    """Total power of a heat source: the sum over its heat-generating solids
    when it uses a STEP model, else its own power."""
    bm = step_model(src)
    if bm:
        return float(sum(float(r.get("power") or 0) for r in bm["solids"] if r.get("role") == "source"))
    return float(src.get("power") or 0)


def set_source_power(src: dict, watts: float) -> None:
    """Set a heat source's total power (the inverse of source_power): with a
    STEP model, its heat-making solids are scaled in proportion (shared
    evenly when they are all at zero)."""
    watts = float(watts)
    src["power"] = watts
    bm = step_model(src)
    if not bm:
        return
    heat = [r for r in bm["solids"] if r.get("role") == "source"]
    if not heat:
        return
    tot = sum(float(r.get("power") or 0) for r in heat)
    for r in heat:
        r["power"] = watts * (float(r.get("power") or 0) / tot if tot > 0 else 1 / len(heat))


def safe(name: str) -> str:
    """Name usable as a Gmsh/Elmer physical group."""
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def migrate(data: dict) -> dict:
    """Older projects: boundary surface "top" became "top_cu" + "top_bare".
    Convection boundaries had their own air temperature T; there is now one,
    the project's ambient_C, so T is dropped (the ambient wins)."""
    for bc in data.get("boundaries") or []:
        if bc.get("type") == "convection":
            bc.pop("T", None)
        s = bc.get("surfaces") or []
        if "top" in s:
            i = s.index("top")
            bc["surfaces"] = list(dict.fromkeys(s[:i] + ["top_cu", "top_bare"] + s[i + 1:]))
    return data


def load(path) -> dict:
    path = Path(path)
    data = migrate(json.loads(path.read_text()))
    data["_path"] = str(path.resolve())
    return data


def save(project: dict, path) -> Path:
    path = Path(path)
    data = {k: v for k, v in project.items() if not k.startswith("_")}
    path.write_text(json.dumps(data, indent=2))
    return path


def project_path_for(board_path: Path) -> Path:
    return board_path.with_name(board_path.stem + ".thermal.json")


METHODS = ("mesh", "voxel")


def method(project: dict) -> str:
    """How the project is solved: "mesh" (Gmsh + Elmer / SPARTA, the default)
    or "voxel" (a rectilinear grid on the GPU, kitherm.voxel)."""
    return (project.get("method") or "mesh").lower()


def board_path(project: dict) -> Path:
    base = Path(project["_path"]).parent
    return (base / project["board"]).resolve()


def output_dir(project: dict) -> Path:
    base = Path(project["_path"]).parent
    return (base / project.get("output_dir", "thermal_sim")).resolve()


def interface_resistance(bc: dict) -> float:
    """Area resistance (m2K/W) of the layers between a fixed-temperature
    boundary and the board: solder mask, TIM, gap pad... (bc["interface"]:
    [{name, t (mm), k (W/mK)}]) plus an optional contact conductance
    bc["contact_h"] (W/m2K). 0 = the board touches the boundary directly."""
    r = sum(float(l.get("t") or 0) * 1e-3 / float(l["k"]) for l in bc.get("interface") or []
            if float(l.get("t") or 0) > 0 and float(l.get("k") or 0) > 0)
    hc = float(bc.get("contact_h") or 0)
    return r + (1.0 / hc if hc > 0 else 0.0)


def effective_bc(bc: dict) -> dict:
    """The boundary as the solver sees it. A fixed temperature behind interface
    layers is exactly a heat-transfer coefficient h = 1 / R'' to that
    temperature (thin layers, no heat stored or spread in them): no layer is
    meshed. A convection boundary is always to the project's ambient air
    (ambient_C), so any T of its own is dropped. Everything else is returned
    unchanged."""
    if bc.get("type") == "convection" and "T" in bc:
        return {k: v for k, v in bc.items() if k != "T"}
    if bc.get("type") == "fixed":
        r = interface_resistance(bc)
        if r > 0:
            return dict(bc, type="convection", h=1.0 / r, emissivity=0.0, via_interface=True, R_interface=r)
    return bc


def boundaries(proj: dict) -> list[dict]:
    """proj["boundaries"] with interface layers turned into their h (effective_bc)."""
    return [effective_bc(b) for b in proj.get("boundaries", [])]


def expand_surfaces(names, source_refs):
    """User surface names -> model surface group names. "top" (before the
    split into top_cu / top_bare) stands for both."""
    out = []
    for n in names:
        if n == "top":
            out += ["top_cu", "top_bare"]
        elif n == "sources_top":
            out += [f"src_{safe(r)}_top" for r in source_refs]
        elif n == "sources_sides":
            out += [f"src_{safe(r)}_sides" for r in source_refs]
        else:
            out.append(n)
    return list(dict.fromkeys(out))


NET_MODES = ("all", "sources", "power", "custom")


def source_nets(project: dict, board: kicad.Board) -> dict:
    """The nets of the heat sources' pads: {"sources": {net: [why]}, "power": {net: [why]}}.
    'power' keeps only each footprint's large pads (kicad.power_pads)."""
    custom = (project.get("geometry") or {}).get("custom_pads", True)
    srcs, power = {}, {}
    for s in project.get("sources", []):
        fp = board.footprint(s["ref"])
        if fp is None:
            continue
        for p in fp.pads:
            if p.net:
                srcs.setdefault(p.net, []).append(f"{s['ref']} pad {p.number or '?'}")
        for p, a in kicad.power_pads(fp, custom=custom):
            power.setdefault(p.net, []).append(f"{s['ref']} pad {p.number or '?'} ({a:.2g} mm2)")
    return dict(sources=srcs, power=power)


def selected_nets(project: dict, board: kicad.Board):
    """The copper nets to model: None = all nets, else a set of net names."""
    cfg = (project.get("geometry") or {}).get("nets") or {}
    mode = cfg.get("mode", "all")
    if mode == "all":
        return None
    if mode == "custom":
        return set(cfg.get("list") or [])
    return set(source_nets(project, board)[mode])


def validate(project: dict, board: kicad.Board | None = None) -> list[str]:
    """Problems that would stop the simulation (empty list = OK)."""
    errs = []
    if board is None:
        try:
            board = kicad.load_board(board_path(project))
        except Exception as e:      # noqa: BLE001
            return [f"cannot read board: {e}"]
    refs = {f.ref for f in board.footprints}
    if not project.get("sources"):
        errs.append("No heat sources: pick at least one component and give it a power.")
    seen = set()
    for s in project.get("sources", []):
        if s["ref"] not in refs:
            errs.append(f"Heat source {s['ref']} is not on the board.")
        if s["ref"] in seen:
            errs.append(f"Heat source {s['ref']} is listed twice.")
        seen.add(s["ref"])
        b = s["body"]
        bm = step_model(s)
        if bm:
            kept = [r for r in bm["solids"] if r.get("role") in ("source", "conductor")]
            if not kept:
                errs.append(f"{s['ref']}: every solid of its 3D model is ignored (Part models step).")
            for r in kept:
                if float(r.get("k") or 0) <= 0:
                    errs.append(f"{s['ref']}: solid '{r.get('name', r['id'])}' needs a conductivity > 0.")
            if not any(r.get("role") == "source" and float(r.get("power") or 0) > 0 for r in bm["solids"]):
                errs.append(f"{s['ref']}: no solid of its 3D model generates heat; set a power on at least one (Part models step).")
            if s["attach"]["t"] > 0 and s["attach"]["k"] <= 0:
                errs.append(f"{s['ref']}: solder conductivity must be > 0.")
            continue
        if min(b["w"], b["h"], b["t"]) <= 0:
            errs.append(f"{s['ref']}: body width, length and thickness must be > 0.")
        if b["k"] <= 0:
            errs.append(f"{s['ref']}: body conductivity must be > 0.")
        if s.get("contact") == "pads" and s["attach"]["t"] <= 0:
            errs.append(f"{s['ref']}: 'pads only' contact needs an attach thickness > 0 (the solder).")
        if s["attach"]["t"] > 0 and s["attach"]["k"] <= 0:
            errs.append(f"{s['ref']}: attach conductivity must be > 0.")
    used = {}
    has_sink = False
    refs_src = [s["ref"] for s in project.get("sources", [])]
    for bc in project.get("boundaries", []):
        if bc["type"] not in BC_TYPES:
            errs.append(f"Boundary '{bc['name']}': unknown type {bc['type']}.")
        if not bc.get("surfaces"):
            errs.append(f"Boundary '{bc['name']}' has no surfaces selected.")
        for s in expand_surfaces(bc.get("surfaces", []), refs_src):
            if s in used:
                errs.append(f"Surface '{s}' is used by both '{used[s]}' and '{bc['name']}'.")
            used[s] = bc["name"]
        for l in bc.get("interface") or []:
            if not (float(l.get("t") or 0) > 0 and float(l.get("k") or 0) > 0):
                errs.append(f"Boundary '{bc['name']}': interface layer '{l.get('name', '?')}' needs a thickness and a conductivity > 0.")
        if bc.get("masked") not in (None, "mask", "none"):
            errs.append(f"Boundary '{bc['name']}': masked must be 'mask' or 'none'.")
        if float(bc.get("contact_h") or 0) < 0:
            errs.append(f"Boundary '{bc['name']}': contact conductance must be ≥ 0.")
        if bc.get("h_mode") not in (None, "fixed", "natural"):
            errs.append(f"Boundary '{bc['name']}': h_mode must be 'fixed' or 'natural'.")
        if bc["type"] == "fixed" or (bc["type"] == "convection" and (bc.get("h", 0) > 0 or bc.get("h_mode") == "natural")):
            has_sink = True
    if not has_sink:
        errs.append("Heat has nowhere to go: add a fixed-temperature or convection boundary.")
    if project.get("geometry", {}).get("orientation") not in (None, "horizontal", "vertical"):
        errs.append("Board orientation must be 'horizontal' or 'vertical'.")
    if project.get("geometry", {}).get("solder_mask") not in (None, "board", "none"):
        errs.append("Solder mask must be 'board' or 'none'.")
    mat = project.get("materials", {})
    if mat.get("finish_emissivity") is not None and not 0 <= float(mat["finish_emissivity"]) <= 1:
        errs.append("Finish emissivity must be between 0 and 1.")
    r = project.get("geometry", {}).get("region")
    if r and (r[2] <= r[0] or r[3] <= r[1]):
        errs.append("Region: x1 must be > x0 and y1 > y0.")
    nets = (project.get("geometry") or {}).get("nets") or {}
    if nets.get("mode", "all") not in NET_MODES:
        errs.append("Copper nets: the mode must be all, sources, power or custom.")
    elif nets.get("mode") == "custom" and not nets.get("list"):
        errs.append("Copper nets: tick at least one net, or choose another mode.")
    for name, v in ((project.get("geometry") or {}).get("layer_thickness") or {}).items():
        try:
            ok = 0.001 <= float(v) <= 5
        except (TypeError, ValueError):
            ok = False
        if not ok:
            errs.append(f"Layer thickness override for {name} must be between 0.001 and 5 mm.")
    if (project.get("geometry") or {}).get("copper_source", "kicad") not in ("kicad", "builtin"):
        errs.append("Copper source must be 'kicad' or 'builtin'.")
    if (project.get("geometry") or {}).get("via_mode", "prisms") not in ("prisms", "blocks"):
        errs.append("Via geometry must be 'prisms' (one per via) or 'blocks' (dense arrays as one block).")
    mat_ = project.get("materials") or {}
    if (mat_.get("via_model") or "auto") not in ("auto", "area", "2d"):
        errs.append("Via model must be 'auto', 'area' (formula) or '2d' (2D cell for every via type).")
    for key, o in (mat_.get("via_types") or {}).items():
        try:
            d = float(str(key).split("@")[0])
            lim = dict(taper_bottom=(0, d), solder_fill=(0, 1), plating_mid=(0, d / 2), backdrill=(0, 10), backdrill_d=(0, 5))
            for k, v in (o or {}).items():
                if k not in lim:
                    errs.append(f"Via type {key}: unknown setting {k!r}.")
                elif v not in (None, "") and not (lim[k][0] <= float(v) <= lim[k][1]):
                    errs.append(f"Via type {key}: {k} must be between {lim[k][0]:g} and {lim[k][1]:g}.")
        except (TypeError, ValueError):
            errs.append(f"Via type {key}: settings must be numbers.")
    m = project.get("mesh", {})
    if not (0 < m.get("fine", 0) <= m.get("copper", 0) <= m.get("max", 0)):
        errs.append("Mesh sizes must satisfy 0 < near heat sources <= copper <= max.")
    if m.get("source") is not None and not (0 < float(m["source"]) <= m.get("max", 0)):
        errs.append("Mesh size in heat sources must be > 0 and <= max.")
    for s in project.get("sources") or []:
        v = s.get("mesh_size")
        if v not in (None, "", 0) and not (0.005 <= float(v) <= m.get("max", 0)):
            errs.append(f"{s.get('ref')}: element size inside the part must be between 0.005 mm and max.")
    if m.get("copper_far") and not (m.get("copper", 0) <= float(m["copper_far"]) <= m.get("max", 0)):
        errs.append("Copper far from heat sources must be between the copper size and max.")
    g = m.get("grade_mm")
    if g and not (len(g) == 2 and 0 <= float(g[0]) < float(g[1])):
        errs.append("Copper grading distances: near must be >= 0 and less than far.")
    st = ((project.get("solver") or {}).get("study") or {})
    if st.get("type", "general") not in ("general", "coupling", "network", "sweep"):
        errs.append(f"unknown study type {st.get('type')!r} (Solve step: What to run)")
    if st.get("type") == "sweep":
        sw = st.get("sweep") or {}
        vals = sw.get("values") or []
        try:
            from .analysis import sweep_params
            ids = {p["id"] for p in sweep_params(project)}
        except Exception:      # noqa: BLE001
            ids = None
        if not sw.get("param") or (ids is not None and sw["param"] not in ids):
            errs.append("Parameter sweep: choose the setting to vary (Solve step)")
        if not (1 <= len(vals) <= 40):
            errs.append("Parameter sweep: give 1 to 40 values (Solve step)")
    how = (project.get("method") or "mesh").lower()     # method(): the name "method" is a local below
    if how not in METHODS:
        errs.append(f"unknown method {project.get('method')!r} (mesh or voxel)")
    elif how == "voxel":
        from .voxel import unsupported
        errs += unsupported(project)
    if (project.get("airflow") or {}).get("enabled"):
        # forced air (a fan): the board <-> air loop (airbox.run_board_loop)
        from . import airbox
        errs += airbox.validate(airbox.settings(project))
        sv = project.get("solver") or {}
        study = ((sv.get("study") or {}).get("type")) or "general"
        method = airbox.settings(project).get("method")
        if method == "quick":
            pass                    # a normal solve with one h: every study works
        elif study != "general":
            errs.append(f"Airflow: only the general study runs with the airflow simulated (not '{study}'); "
                        "set Airflow to Off in Boundary conditions or pick the general study (Solve step)")
        if method != "quick" and (sv.get("adapt") or {}).get("enabled") and (project.get("method") or "mesh").lower() != "voxel":
            errs.append("Airflow: the adaptive mesh is not combined with the airflow simulation yet; turn one "
                        "of them off, or use the quick method")
        if not any(b.get("type") == "convection" and b.get("surfaces") for b in project.get("boundaries") or []):
            errs.append("Airflow: the air replaces the convection boundaries, and there is none; "
                        "add a convection boundary on the faces the air reaches (Boundary conditions)")
    return errs
