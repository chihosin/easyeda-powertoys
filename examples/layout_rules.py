"""Export or preview ordinary placement rules, then apply a confirmed review."""

import argparse
import json
from pathlib import Path

from easyeda_powertoys import Client, Project
from easyeda_powertoys.eprj3 import decode
from easyeda_powertoys.layout_rules import LayoutRules, review_layout_rules


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--client", type=Path)
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--export", type=Path)
    files.add_argument("--profile", type=Path)
    parser.add_argument("--approve")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    project = Project.read(args.manifest)
    profile = LayoutRules(**decode(args.profile.read_bytes())) if args.profile else None
    with Client(args.client).task() as client:
        review = review_layout_rules(
            client,
            project,
            profile,
            destination=args.out,
            approved=args.approve,
        )
    if args.export:
        if args.export.resolve().is_relative_to(project.manifest.parent.resolve()):
            parser.error("Store profiles outside the project")
        with args.export.open("x", encoding="utf-8") as file:
            print(json.dumps(review["current"], indent=2), file=file)
    print(json.dumps(review, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
