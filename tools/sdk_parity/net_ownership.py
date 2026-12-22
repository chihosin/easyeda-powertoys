"""Open the saved project and consume every physical network assignment."""

from easyeda_powertoys import Project
from easyeda_powertoys.eprj3 import decode


def prepare(path, side):
    def run():
        project = Project.read(path)
        doc = project.board().pcb
        result = {
            "source": project.digest,
            "nets": [decode(a.key[2])[1] for a in doc.of("NET")],
            "pads": [(a.key[2], a.body["padNet"]) for a in doc.of("PAD_NET")],
            "copper": [
                (a.key, a.body["netName"]) for a in doc.atoms if "netName" in a.body
            ],
        }
        if side == "B":
            summary = project.summary()
            if summary["duplicates"] or summary["sha256"] != project.digest:
                raise ValueError("invalid project inventory")
        return result

    return run
