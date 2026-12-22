"""Assembly eligibility and complete, external EasyEDA fit decisions.

Standalone value types adapted from kicad_variants.py at
c85d679c8de4bbba2abe9d966185f7d45cc93556. Copyright 2026 Wavenumber LLC.
MIT license (see LICENSE). No native variant data is written.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .easyeda_pcb import EasyEDAPcb
    from .easyeda_schematic import EasyEDASchematic


@dataclass(frozen=True)
class VariantOverride:
    reference: str
    variant_name: str
    dnp: bool | None = None
    exclude_from_bom: bool | None = None
    exclude_from_pos_files: bool | None = None
    exclude_from_sim: bool | None = None
    in_bom: bool | None = None
    on_board: bool | None = None
    in_pos_files: bool | None = None
    fields: dict = field(default_factory=dict)
    symbol_override: str | None = None
    pin_map_override: Any = None


@dataclass(frozen=True)
class EffectiveSymbolProperties:
    reference: str
    lib_id: str
    value: str
    dnp: bool
    exclude_from_sim: bool
    in_bom: bool
    on_board: bool
    in_pos_files: bool
    fields: dict = field(default_factory=dict)
    symbol_override: str | None = None
    pin_map_override: Any = None


@dataclass(frozen=True)
class EffectiveFootprintProperties:
    reference: str
    footprint_lib: str
    dnp: bool
    exclude_from_bom: bool
    exclude_from_pos_files: bool
    fields: dict = field(default_factory=dict)
    exclude_from_sim: bool = False


@dataclass(frozen=True)
class AssemblyComponent:
    reference: str
    symbol: EffectiveSymbolProperties | None
    footprint: EffectiveFootprintProperties | None
    effective_dnp: bool
    effective_in_bom: bool
    effective_on_board: bool
    effective_in_pos_files: bool

    fit: str | None = field(default=None, kw_only=True)

    @property
    def fitted(self) -> bool:
        return not self.effective_dnp

    @property
    def bom(self) -> bool:
        return self.fitted and self.effective_in_bom

    @property
    def placement(self) -> bool:
        """Machine placement requires an actual, fitted SMT footprint."""
        return (
            self.footprint is not None
            and self.fitted
            and self.fit == "smt"
            and self.effective_on_board
            and self.effective_in_pos_files
        )


def _symbol_override(ref, v):
    return VariantOverride(
        ref,
        v.name,
        dnp=v.dnp,
        exclude_from_sim=v.exclude_from_sim,
        in_bom=v.in_bom,
        on_board=v.on_board,
        in_pos_files=v.in_pos_files,
        fields=dict(v.fields),
        symbol_override=v.symbol_override,
        pin_map_override=v.pin_map_override,
    )


def _footprint_override(ref, v):
    return VariantOverride(
        ref,
        v.name,
        dnp=v.dnp,
        exclude_from_sim=v.exclude_from_sim,
        exclude_from_bom=v.exclude_from_bom,
        exclude_from_pos_files=v.exclude_from_pos_files,
        fields={f.name: f.value for f in v.fields},
    )


def collect_symbol_overrides(
    schematic: EasyEDASchematic, *, variant_name: str | None = None
):
    """Yield explicit symbol-instance overrides, separate from external fit plans."""
    for sym in schematic.symbols:
        for inst in sym.instances:
            for v in inst.variants:
                if variant_name is None or variant_name == v.name:
                    yield _symbol_override(sym.reference, v)


def collect_footprint_overrides(pcb: EasyEDAPcb, *, variant_name: str | None = None):
    """Yield explicit footprint overrides in document order."""
    for fp in pcb.footprints:
        for v in fp.variants:
            if variant_name is None or variant_name == v.name:
                yield _footprint_override(fp.get_property_value("Reference"), v)


def _fields(item):
    return {p.key if hasattr(p, "key") else p.name: p.value for p in item.properties}


def _apply(base, override, flags):
    fields = base.fields | override.fields
    updates = {
        k: getattr(override, k) for k in flags if getattr(override, k) is not None
    }
    return replace(base, fields=fields, **updates)


def _native_symbol(sym, path):
    """Accept either a native occurrence ID, an instance UUID path or walk_symbols path."""
    sheet = sym._sheet
    target = path.strip("/")
    if not any(i.path == target for i in sym.instances):
        matches = []
        for page in sheet.design.schematic_instances():
            if page.schematic.uuid != sheet.uuid:
                continue
            ids = page.sheet_path_uuids.strip("/")
            root = page.sheet_instance_path.split("_$")[1].split("~")[0]
            if target in (ids, (root + "/" + ids).rstrip("/")):
                matches.append(page.sheet_instance_path)
        if len(matches) != 1:
            raise ValueError(f"Unknown or ambiguous symbol instance {path!r}")
        target = matches[0]
    view = sheet._view(target)
    return next(s for s in view.symbols if s.uuid == sym.uuid)


def resolve_symbol(
    sym: Any,
    variant_name: str | None,
    sheet_path: str | None = None,
    *,
    schematic: EasyEDASchematic | None = None,
) -> EffectiveSymbolProperties:
    """Resolve one native occurrence or one standalone symbol-instance override."""
    if schematic is not None and getattr(schematic, "rule_areas", None):
        raise ValueError("Rule-area variant propagation is unsupported")
    selected = [i for i in sym.instances if sheet_path is None or i.path == sheet_path]
    if sym.source is not None:
        if variant_name is not None:
            raise ValueError("Use assemble with an explicit external variant")
        if sheet_path is not None:
            sym = _native_symbol(sym, sheet_path)
        ref = sym.reference
    else:
        ref = (selected[0].reference if selected else "") or sym.reference
    base = EffectiveSymbolProperties(
        ref,
        sym.lib_id,
        sym.value,
        sym.dnp,
        bool(sym.exclude_from_sim),
        sym.in_bom,
        sym.on_board,
        sym.in_pos_files is not False,
        _fields(sym),
    )
    if variant_name is None:
        return base
    variant = next(
        (v for i in selected for v in i.variants if v.name == variant_name), None
    )
    if variant is None:
        raise ValueError(f"Unknown symbol variant {variant_name!r}")
    resolved = _apply(
        base,
        _symbol_override(ref, variant),
        (
            "dnp",
            "exclude_from_sim",
            "in_bom",
            "on_board",
            "in_pos_files",
            "symbol_override",
            "pin_map_override",
        ),
    )
    return replace(
        resolved,
        lib_id=resolved.symbol_override or base.lib_id,
        value=resolved.fields.get("Value", base.value),
    )


def resolve_footprint(
    fp: Any, variant_name: str | None
) -> EffectiveFootprintProperties:
    """Resolve standalone field and placement overrides without modifying a footprint."""
    ref = fp.get_property_value("Reference")
    base = EffectiveFootprintProperties(
        ref,
        fp.library_link,
        fp.is_dnp,
        fp.is_excluded_from_bom,
        fp.is_excluded_from_pos_files,
        _fields(fp),
        fp.is_excluded_from_sim,
    )
    if variant_name is None:
        return base
    if fp._pcb is not None:
        raise ValueError("Use assemble with an explicit external variant")
    variant = next((v for v in fp.variants if v.name == variant_name), None)
    if variant is None:
        raise ValueError(f"Unknown footprint variant {variant_name!r}")
    return _apply(
        base,
        _footprint_override(ref, variant),
        ("dnp", "exclude_from_bom", "exclude_from_pos_files", "exclude_from_sim"),
    )


def _join(ref, sym, fp, fit=None):
    physical = not ref.startswith("#")
    dnp = bool((sym and sym.dnp) or (fp and fp.dnp))
    in_bom = (
        physical
        and (sym is None or sym.in_bom)
        and (fp is None or not fp.exclude_from_bom)
    )
    on_board = sym is None or sym.on_board
    in_pos = physical and (not fp.exclude_from_pos_files if fp else sym.in_pos_files)
    return AssemblyComponent(
        ref, sym, fp, dnp, in_bom, on_board, in_pos, fit="dnp" if dnp and fit else fit
    )


def _standalone(schematic, variant_name):
    result = {}
    known = variant_name is None
    for sym, path, page in schematic.walk_symbols(include_off_board_sheets=False):
        selected = path if any(i.path == path for i in sym.instances) else None
        name = None
        if variant_name is not None and any(
            v.name == variant_name
            for i in sym.instances
            if selected is None or i.path == selected
            for v in i.variants
        ):
            name = variant_name
            known = True
        effective = resolve_symbol(sym, name, selected, schematic=page)
        if effective.reference:
            result[effective.reference] = _join(effective.reference, effective, None)
    if not known:
        raise ValueError(f"Unknown variant {variant_name!r}")
    return list(result.values())


def _identity(model, part):
    """Recover the native component and footprint IDs before title substitution."""
    from .schematic import value
    from .schematic_graph import _component_identity

    page = model.pages[part.source["instance"]]
    comp = page.components[part.source["id"]]
    uid, ref = _component_identity(model, page, comp)
    if ref != part.ref:
        raise ValueError(f"Mismatched component identity at {part.ref}")
    footprint = value(comp.attrs, "Footprint") or comp.record.body.get("attrs", {}).get(
        "Footprint"
    )
    if not footprint and (device := value(comp.attrs, "Device")):
        (meta,) = model.project.documents[device][0].of("META")
        footprint = meta.body.get("attributes", {}).get("Footprint")
    return uid, footprint


def assemble(
    schematic: EasyEDASchematic | None,
    pcb: EasyEDAPcb | None = None,
    variant_name: str | None = None,
    *,
    variant: dict | None = None,
) -> list[AssemblyComponent]:
    """Join a saved board's pages and placements, or inspect a standalone schematic.

    For Pro, pass the complete external plan as variant. An optional variant_name
    requires that exact plan. Without either argument, read the saved flags.
    BOM and POS eligibility stay independent of DNP. Use bom for fitted BOM
    membership, fitted for assembly review and placement for machine placement.
    """
    from .assembly import apply_variant, read_assembly
    from .easyeda_schematic import component_flag
    from .fab import saved_board

    if schematic is None and pcb is None:
        if variant_name is not None or variant is not None:
            raise ValueError("Cannot apply a variant without any components")
        return []
    if schematic is not None and schematic.design is None:
        if pcb is not None or variant is not None:
            raise ValueError(
                "Standalone schematic cannot resolve a saved assembly plan"
            )
        return _standalone(schematic, variant_name)
    if variant_name is not None and (
        not isinstance(variant, dict) or variant.get("name") != variant_name
    ):
        raise ValueError(f"Required variant {variant_name}")
    symbols = {}
    identities = {}
    footprints = {}
    fits = {}
    if schematic is not None:
        design = schematic.design
        design.assert_current()
        if schematic is not design.top_schematic:
            raise ValueError("Assembly requires the board's top schematic")
        if (
            design._schematic_edit is not None
            and design._schematic_edit.preview()["actions"]
        ):
            raise ValueError("Save schematic edits before resolving assembly")
        if pcb is not None and (
            design.project_path,
            design.version,
            design.board_uuid,
        ) != (pcb.design.project_path, pcb.design.version, pcb.design.board_uuid):
            raise ValueError("Mismatched assembly sources")
        parts = read_assembly(
            design.project.source, design.board_uuid, source="schematic"
        )
        if variant is not None:
            parts = apply_variant(parts, variant)
        for p in parts:
            if pcb is not None:
                uid, library_link = _identity(design._schematic_model(), p)
                identities[uid] = (p.ref, library_link)
            f = p.fields
            component_flag("DNP", f.get("DNP", "no"), p.source)
            board = component_flag(
                "Convert to PCB", f.get("Convert to PCB", "yes"), p.source
            )
            symbols[p.ref] = EffectiveSymbolProperties(
                p.ref,
                f["Symbol"],
                f.get("Value") or f["Comment"],
                p.fit == "dnp",
                False,
                p.in_bom,
                board,
                board,
                f,
            )
            fits[p.ref] = p.fit
    if pcb is not None:
        saved_board(pcb)
        constraints = pcb.design.constraints(
            variant=variant, require_variant=variant_name
        )
        by_record = {f.uuid: f for f in pcb.footprints}
        for p in constraints.parts:
            fp = by_record[p.source["id"]]
            if (fp.native_instance_id in identities or p.ref in symbols) and (
                identities.get(fp.native_instance_id) != (p.ref, fp.library_link)
                or fp._atom.body.get("attrs", {}).get(
                    "Unique ID", fp.native_instance_id
                )
                != fp.native_instance_id
            ):
                raise ValueError(
                    f"Mismatched component identity or footprint at {p.ref}"
                )
            footprints[p.ref] = EffectiveFootprintProperties(
                p.ref,
                fp.library_link,
                p.fit == "dnp",
                not p.in_bom,
                fp.is_excluded_from_pos_files,
                p.fields,
                fp.is_excluded_from_sim,
            )
            fits[p.ref] = p.fit
    return [
        _join(ref, symbols.get(ref), footprints.get(ref), fit)
        for ref, fit in fits.items()
    ]
