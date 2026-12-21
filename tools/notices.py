"""Collect registry license declarations and packaged notices for the native build."""

import json
import os
import sys
from pathlib import Path


def main(dest):
    meta = json.load(sys.stdin)
    binary = (dest / "easyeda-cruncher-cli").read_bytes()
    roots = [Path.cwd(), Path.home(), Path(meta["target_directory"])]
    if "CARGO_HOME" in os.environ:
        roots.append(Path(os.environ["CARGO_HOME"]).resolve())
    if any(os.fsencode(root) in binary for root in roots if root != Path("/")):
        raise SystemExit("Refusing native artifact containing a local build path.")
    lines = [
        "Dependency inventory from Cargo.lock, including build and optional dependencies."
    ]
    for crate in sorted(meta["packages"], key=lambda c: (c["name"], c["version"])):
        if crate["source"] is None:
            continue
        lines.extend(
            [
                "",
                f"{crate['name']} {crate['version']}",
                crate["license"] or "See license file",
                crate["repository"] or crate["source"],
            ]
        )
        root = Path(crate["manifest_path"]).parent
        files = {
            p
            for p in root.iterdir()
            if p.name.lower().startswith(
                ("license", "licence", "notice", "copying", "copyright")
            )
            and p.is_file()
        }
        if crate["license_file"]:
            f = Path(crate["license_file"])
            if f.is_file() and f.resolve().is_relative_to(root.resolve()):
                files.add(f)
        if not files:
            key = f"{crate['name']}-{crate['version']}"
            if crate["name"] == "r-efi":
                files.add(root / "AUTHORS")
            else:
                extra = Path(__file__).parent / "licenses" / (key + ".txt")
                if not extra.is_file():
                    raise SystemExit(f"No packaged notice for {key}")
                files.add(extra)
        for f in sorted(files):
            lines.extend([f.name, f.read_text(encoding="utf-8").strip()])
    (dest / "THIRD_PARTY.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
