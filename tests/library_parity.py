"""Read the same immutable projects through independent native and SDK implementations."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from easyeda_powertoys import Project
from easyeda_powertoys.library import Library, load_bundle


def compare(executable, path):
    library = Library(Project.read(path))
    result = subprocess.run(
        [executable, path], capture_output=True, check=True, env={"PATH": ""}
    )
    actual = json.loads(result.stdout)
    with TemporaryDirectory() as tmp:
        dest = Path(tmp) / "library"
        library.extract(dest)
        assert library.extract(dest)["created"] == 0
        saved = load_bundle(dest)
        models = {m["device"]: m for m in saved["models"]}
        assert actual.keys() == {a["uuid"] for a in saved["assets"]}
        for asset in saved["assets"]:
            uid = asset["uuid"]
            other = actual[uid]
            for field in ("uuid", "kind", "title", "identity", "revision", "sha256"):
                assert asset[field] == other[field], (
                    uid,
                    field,
                    asset[field],
                    other[field],
                )
            assert [c["path"] for c in asset["copies"]] == other["paths"]
            if uid in models:
                model = models[uid]
                assert other["model_status"] == model["status"], (uid, model)
                assert other["model"] == (model["model"] or None)
                assert other["transform"] == (model["transform"] or None)
    print(path.name, len(actual), saved["model_status"])


if __name__ == "__main__":
    for source in sys.argv[2:]:
        compare(sys.argv[1], Path(source))
