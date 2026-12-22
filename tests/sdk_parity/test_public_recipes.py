"""Exercise the documentation shipped in an installed wheel."""

import ast
import re
from inspect import signature
from pathlib import Path
from runpy import run_path
from typing import get_type_hints

from easyeda_powertoys import EasyEDADesign, EasyEDAPcb, skill_path


def test_installed_recipes(tmp_path):
    doc = Path(skill_path()).parent / "references/sdk.md"
    blocks = re.findall(r"```python\n(.*?)\n```", doc.read_text(), re.DOTALL)
    assert len(blocks) == 4
    for body in blocks:
        tree = ast.parse(body)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names]
                if isinstance(node, ast.ImportFrom):
                    names.append(node.module)
                assert all(
                    not part.startswith("_") for n in names for part in n.split(".")
                )
            if isinstance(node, ast.Attribute):
                assert not node.attr.startswith("_")
    script = tmp_path / "recipes.py"
    script.write_text("\n".join(blocks))
    ns = run_path(str(script))
    for key, args in {
        "endpoints": ("d", "name"),
        "branch": ("d", "ref", "fixed", "lines", "offset"),
        "confirm": ("candidate", "client", "dest", "movable", "allowed"),
        "measure": ("d", "evidence", "name", "start", "end"),
    }.items():
        assert tuple(signature(ns[key]).parameters) == args
        assert set(get_type_hints(ns[key])) == {*args, "return"}
    assert get_type_hints(EasyEDADesign.from_file)["return"] is EasyEDADesign
    assert get_type_hints(EasyEDAPcb.pad)["local_id"] == str | None
    for method, args, kwargs in [
        (EasyEDADesign.from_file, ("file",), {"board": None}),
        (EasyEDAPcb.pad, (None, "R", "1"), {"local_id": "a"}),
        (
            EasyEDAPcb.authorize,
            (None,),
            {"nets": [], "primitives": [], "fixed": [], "movable": []},
        ),
        (
            EasyEDAPcb.verify_copy,
            (None, Path("new")),
            {
                "client": None,
                "expected_digest": "",
                "movable": set(),
                "allow_primitives": set(),
            },
        ),
    ]:
        signature(method).bind(*args, **kwargs)
