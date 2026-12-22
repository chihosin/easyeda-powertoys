"""Standalone worker. Run only with the isolated provider's Python interpreter."""

import hashlib
import json
import sys
from importlib import import_module
from importlib.metadata import distribution
from pathlib import Path

REVISION = "ba26d9fd8a19107190fb4f53de23274bddc21bcc"
VERSION = "2026.9.11"
SOURCE_SHA256 = "c1b90d4b4b810775257565c13bb4ad37980cf1a938d95f6355ec6745d4d5b17c"


def provider():
    dist = distribution("easyeda-monkey")
    (entry,) = dist.entry_points.select(group="console_scripts", name="easyeda-monkey")
    if dist.version != VERSION or entry.value != "easyeda_monkey.cli:main":
        raise ValueError(f"Expected Wavenumber {VERSION} at {REVISION}")
    package = entry.module.split(".")[0]
    root = Path(dist.locate_file(package))
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    if digest.hexdigest() != SOURCE_SHA256:
        raise ValueError("Installed Wavenumber sources differ from the pinned revision")
    if Path(import_module(package).__file__).parent != root:
        raise ValueError("Wavenumber import and installation paths differ")
    return package, entry


def main():
    lcsc, mode, parent = sys.argv[1:]
    if Path(sys.prefix).samefile(parent):
        raise ValueError("Use a separate Wavenumber environment")
    package, entry = provider()
    raw = Path("source.json")
    if mode == "refresh":
        status = entry.load()(["fetch-part", lcsc, "--raw", "--output", str(raw)])
        if status:
            raise ValueError(f"fetch-part returned {status}")
    data = json.loads(raw.read_bytes())
    symbol = import_module(".easyeda_symbol", package).EasyEdaSymbol.from_json(data)
    footprint = import_module(".easyeda_footprint", package).EasyEdaFootprint.from_json(
        data
    )
    models = import_module(
        ".easyeda_3d_model", package
    ).extract_3d_models_from_api_response(data)
    units = import_module(".easyeda_types", package)
    if (
        not symbol.pins
        or not footprint.pads
        or not (symbol.info.lcsc_id == footprint.info.lcsc_id == lcsc)
    ):
        raise ValueError("Missing pins, pads or exact supplier identity")
    payload = {
        "lcsc": lcsc,
        "mil_per_unit": units.EE_PCB_UNIT_TO_NM / units.NM_PER_MIL,
        "pins": [{"number": pin.number, "name": pin.name} for pin in symbol.pins],
        "pads": [pad.to_json() for pad in footprint.pads],
        "models": [model.to_json() for model in models],
    }
    Path("part.json").write_text(
        json.dumps(payload, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
