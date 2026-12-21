"""Capture one installed Python API per interpreter. Diff is structural only."""

import argparse
import ast
import dataclasses
import importlib
import importlib.metadata
import inspect
import json
import re
import sys
from enum import Enum
from enum import property as enum_property
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

PROTOCOLS = {
    "__len__",
    "__iter__",
    "__getitem__",
    "__setitem__",
    "__delitem__",
    "__contains__",
    "__reversed__",
    "__bool__",
    "__index__",
    "__int__",
    "__float__",
    "__str__",
    "__bytes__",
    "__call__",
    "__enter__",
    "__exit__",
}

# These types are reached via fields, without an import at the script entry.
DEEP = {
    "LayerType": "kicad_base",
    "PadShape": "kicad_base",
    "PadType": "kicad_base",
    "FilledPolygon": "kicad_pcb_zone",
    "SchSheetPin": "kicad_sch_sheet",
    "SchSheetProperty": "kicad_sch_sheet",
    "Property": "kicad_property",
}


def stable(value):
    return re.sub(r" at 0x[0-9a-f]+>", ">", repr(value))


def definitions(body):
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.name, node
        elif isinstance(node, (ast.AnnAssign, ast.Assign)):
            for target in (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            ):
                if isinstance(target, ast.Name):
                    yield target.id, node


@lru_cache(maxsize=32)
def source(module):
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    return dict(definitions(tree.body))


def describe(module, qualname, obj, node, kind, *, writable=False):
    row = {
        "module": module.__name__,
        "qualname": qualname,
        "kind": kind,
        "signature": None,
        "default": None,
        "enum": None,
        "read": True,
        "write": writable,
        "error": [],
        "source": f"{module.__name__}:{node.lineno}" if node else None,
        "annotation": ast.unparse(node.annotation)
        if isinstance(node, ast.AnnAssign)
        else None,
    }
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        row["error"] = sorted(
            {
                ast.unparse(exc.func if isinstance(exc, ast.Call) else exc)
                for stmt in ast.walk(node)
                if isinstance(stmt, ast.Raise) and (exc := stmt.exc)
            }
        )
    if kind == "constant":
        row["default"] = stable(obj)
    if kind == "enum":
        row["enum"] = [
            [name, stable(member.value)] for name, member in obj.__members__.items()
        ]
    if callable(obj) and kind != "field":
        try:
            sig = inspect.signature(obj)
        except (TypeError, ValueError) as error:
            row["signature_error"] = re.sub(r" at 0x[0-9a-f]+>", ">", str(error))
        else:
            row["signature"] = re.sub(r" at 0x[0-9a-f]+>", ">", str(sig))
            row["default"] = {
                p.name: stable(p.default)
                for p in sig.parameters.values()
                if p.default is not p.empty
            }
    return row


def members(cls):
    fields = (
        {f.name: f for f in dataclasses.fields(cls)}
        if dataclasses.is_dataclass(cls)
        else {}
    )
    frozen = getattr(getattr(cls, "__dataclass_params__", None), "frozen", False)
    seen = set()
    for base in cls.__mro__:
        if base is object:
            continue
        module = sys.modules[base.__module__]
        definition = (
            source(module).get(base.__name__)
            if module is not sys.modules["builtins"]
            else None
        )
        body = (
            dict(definitions(definition.body))
            if isinstance(definition, ast.ClassDef)
            else {}
        )
        instance = {}
        if init := body.get("__init__"):
            for node in ast.walk(init):
                if isinstance(node, (ast.AnnAssign, ast.Assign)):
                    for target in (
                        node.targets if isinstance(node, ast.Assign) else [node.target]
                    ):
                        if (
                            isinstance(target, ast.Attribute)
                            and isinstance(target.value, ast.Name)
                            and target.value.id == "self"
                        ):
                            instance.setdefault(target.attr, node)
        names = (
            vars(base).keys()
            | vars(base).get("__annotations__", {}).keys()
            | instance.keys()
        )
        for name in sorted(names - seen):
            if name.startswith("_") and name not in PROTOCOLS:
                continue
            seen.add(name)
            obj = vars(base).get(name)
            node = body.get(name) or instance.get(name)
            qualname = f"{base.__qualname__}.{name}"
            write = False
            if isinstance(obj, (property, enum_property)):
                kind, write, obj = "property", obj.fset is not None, obj.fget
                if obj and isinstance(definition, ast.ClassDef):
                    node = next(
                        (
                            n
                            for n in definition.body
                            if getattr(n, "name", None) == name
                        ),
                        node,
                    )
            elif isinstance(obj, (staticmethod, classmethod)):
                kind, obj = type(obj).__name__, getattr(cls, name)
            elif isinstance(obj, Enum):
                kind = "enum_member"
            elif inspect.isroutine(obj):
                kind = "method"
            elif inspect.isdatadescriptor(obj) and name not in fields:
                kind, write = "descriptor", None
            elif (
                name in fields
                or name in instance
                or name in vars(base).get("__annotations__", {})
            ):
                kind, write = "field", not frozen
            else:
                kind = "constant"
            row = describe(module, qualname, obj, node, kind, writable=write)
            if kind == "property":
                prop = vars(base)[name]
                row["read"] = prop.fget is not None
                row["setter"] = str(inspect.signature(prop.fset)) if prop.fset else None
            if name in fields:
                field = fields[name]
                if field.default_factory is not dataclasses.MISSING:
                    row["default"] = "factory " + stable(field.default_factory)
                elif field.default is not dataclasses.MISSING:
                    row["default"] = stable(field.default)
            elif name in instance and instance[name].value:
                row["default"] = ast.unparse(instance[name].value)
            elif kind == "enum_member":
                row["default"] = stable(obj.value)
            yield name, row


def snapshot(package, extra=()):
    exports = list(package.__all__)
    root = package.__name__
    report = {
        "package": root,
        "version": vars(package).get("__version__"),
        "python": sys.version,
        "executable": sys.executable,
        "path": str(Path(package.__file__).resolve()),
        "exports": exports,
        "curated": {},
        "rows": {},
        "blocked": {},
    }
    if report["version"] is None:
        try:
            report["version"] = importlib.metadata.version(root)
        except importlib.metadata.PackageNotFoundError:
            pass
    blocked = report["blocked"]
    if len(set(exports)) != len(exports):
        blocked["duplicates"] = "duplicate names in __all__"
    declaration = source(package).get("__all__")
    if (
        declaration
        and isinstance(declaration.value, (ast.List, ast.Tuple))
        and ast.literal_eval(declaration.value) != exports
    ):
        blocked["__all__"] = "runtime exports differ from literal source"
    deep = {}
    if root == "kicad_monkey":
        contract = importlib.import_module(f"{root}.kicad_api_contract")
        report["curated"] = {
            e.name: e.stratum.name for e in contract.PUBLIC_API_EXPORTS
        }
        if errors := contract.collect_public_api_contract_failures():
            blocked["curated"] = errors
        deep = DEEP.copy()
    for entry in extra:
        submodule, _, name = entry.rpartition(".")
        if not submodule or name in exports or name in deep:
            raise ValueError(f"expected a distinct submodule.Class, got {entry!r}")
        deep[name] = submodule
    for name in [*exports, *deep]:
        try:
            parent = (
                importlib.import_module(f"{root}.{deep[name]}")
                if name in deep
                else package
            )
            obj = getattr(parent, name)
            if inspect.isclass(obj):
                kind = "enum" if issubclass(obj, Enum) else "class"
            else:
                kind = "function" if inspect.isroutine(obj) else "constant"
            if kind == "constant":
                origin = vars(package).get("_LAZY_EXPORT_MODULES", {}).get(name)
                if root == "kicad_monkey" and not origin:
                    origin = "_version" if name == "__version__" else "kicad_sexpr"
                module = (
                    importlib.import_module(f"{root}.{origin}") if origin else parent
                )
                qualname = name
            else:
                module, qualname = inspect.getmodule(obj), obj.__qualname__
            node = source(module).get(qualname)
            report["rows"][name] = describe(module, qualname, obj, node, kind)
            if (
                name
                in {"KiCadPcb", "KiCadSchematic", "KiCadFootprint", "KiCadSymbolLib"}
                and root == "kicad_monkey"
            ):
                report["rows"][name]["instance_fields"] = sorted(
                    k for k in vars(obj()) if not k.startswith("_")
                )
            if inspect.isclass(obj):
                for key, row in members(obj):
                    report["rows"][f"{name}.{key}"] = row
                for field in report["rows"][name].get("instance_fields", []):
                    if f"{name}.{field}" not in report["rows"]:
                        blocked[f"{name}.{field}"] = "unmatched runtime instance field"
        except (
            ImportError,
            AttributeError,
            RuntimeError,
            OSError,
            ValueError,
            TypeError,
            SyntaxError,
        ) as error:
            blocked[name] = f"{type(error).__name__}: {error}"
    report["modules"] = {}
    for module in {row["module"] for row in report["rows"].values()}:
        if path := getattr(sys.modules[module], "__file__", None):
            path = Path(path).resolve()
            report["modules"][module] = {
                "path": str(path),
                "sha256": sha256(path.read_bytes()).hexdigest(),
            }
    return report


def compare(before, after, matrix=None):
    if before["blocked"] or after["blocked"]:
        return {"blocked": [s["blocked"] for s in (before, after) if s["blocked"]]}
    left, right = before["rows"], after["rows"]
    names = {name: name for name in left}
    if matrix is not None:
        names = {k: r["target"] for k, r in matrix.items() if r["class"] in ("A", "B")}
    changed = {}
    if matrix is None:
        for attr in ("exports", "curated"):
            if before[attr] != after[attr]:
                changed[attr] = [before[attr], after[attr]]
    removed = []
    for name, target in names.items():
        if target not in right:
            removed.append(name)
            continue
        ignored = {"source", "instance_fields"}
        if matrix is not None:
            ignored.update(("module", "qualname"))
        a, b = left[name], right[target]
        fields = {
            k: [a.get(k), b.get(k)]
            for k in sorted((a.keys() | b.keys()) - ignored)
            if a.get(k) != b.get(k)
        }
        if fields:
            changed[name] = fields
    return {
        "removed": sorted(removed),
        "added": sorted(right.keys() - set(names.values())),
        "changed": changed,
        "blocked": [s["blocked"] for s in (before, after) if s["blocked"]],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="command")
    capture = sub.add_parser("snapshot")
    capture.add_argument("package")
    capture.add_argument(
        "--deep",
        action="append",
        default=[],
        metavar="submodule.Class",
        help="Include a non-exported candidate type reachable via a field",
    )
    diff = sub.add_parser("diff")
    diff.add_argument("before", type=Path)
    diff.add_argument("after", type=Path)
    diff.add_argument(
        "--matrix", type=Path, help="Compare only A/B targets across packages"
    )
    args = parser.parse_args()
    if args.command == "snapshot":
        try:
            result = snapshot(importlib.import_module(args.package), args.deep)
        except (
            ImportError,
            AttributeError,
            RuntimeError,
            OSError,
            ValueError,
            TypeError,
            SyntaxError,
        ) as error:
            result = {"blocked": {args.package: f"{type(error).__name__}: {error}"}}
        status = 2 if result["blocked"] else 0
    else:
        matrix = json.loads(args.matrix.read_text())["rows"] if args.matrix else None
        result = compare(
            json.loads(args.before.read_text()),
            json.loads(args.after.read_text()),
            matrix,
        )
        status = 2 if result["blocked"] else int(any(result.values()))
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())
