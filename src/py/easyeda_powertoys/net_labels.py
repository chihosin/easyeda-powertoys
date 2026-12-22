# Pin-driver naming adapted from KiCad Monkey kicad_netlist_compiler.py
# c85d679c8de4bbba2abe9d966185f7d45cc93556, Copyright 2026 Wavenumber LLC (MIT).
"""Optional report labels. All geometry, native keys and writes retain PCB names."""

from collections import defaultdict


def _escape(text):
    return text.replace("\r", "").replace("\n", "").replace("/", "{slash}")


def automatic_name(terminals, duplicates):
    """Rank pin drivers of an unlabeled logical net with a physical assignment."""
    candidates = []
    isolated = len(terminals) == 1 or any(t.nc for t in terminals)
    drivers = [t for t in terminals if not t.designator.startswith("#")] or terminals
    for t in drivers:
        pin = _escape("" if t.pin == "~" else t.pin)
        nc = t.pin_type == "no_connect"
        unconnected = isolated or nc
        if t.pin_name in ("", "~", t.pin):
            suffix = "Pad" + pin
        else:
            suffix = _escape(t.pin_name)
            if unconnected or (t.designator, t.pin_name, nc) in duplicates:
                suffix += "-Pad" + pin
        low = suffix.startswith("Pad") or "-Pad" in suffix
        candidates.append(
            (low, t.designator + "-" + suffix, t.designator, t.pin, unconnected)
        )
    _, segment, _, _, unconnected = min(candidates)
    prefix = "unconnected" if unconnected else "Net"
    return f"{prefix}-({segment})"


def reporting_labels(board):
    """Fail on broken physical joins or any collision with an existing name."""
    connections = board.design.connections()
    numbers = defaultdict(set)
    for link in connections:
        t = link.terminal
        numbers[t.designator, t.pin_name, t.pin_type == "no_connect"].add(t.pin)
    duplicates = {k for k, v in numbers.items() if len(v) > 1}
    reserved = {n.name for n in board.nets}
    labels = {}
    for link in connections:
        name = link.pcb_net_name
        if not name or not link.net.auto_named or name in labels:
            continue
        label = automatic_name(link.net.terminals, duplicates)
        if label != name and label in reserved:
            raise ValueError(f"Ambiguous automatic net label {label!r}")
        labels[name] = label
        reserved.add(label)
    return labels
