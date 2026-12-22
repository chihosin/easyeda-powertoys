"""Object access to the existing Pro fabrication readers and writers."""

from __future__ import annotations

from . import FabView, saved_board


class Fabrication:
    """A saved fabrication view. Offline artwork is separate from native exports."""

    def __init__(self, source, board=None, *, diagnostic=False):
        self._source = source
        self._project, self.board = saved_board(source, board)
        self.digest = self._project.digest
        self._doc = self._project.board(self.board).pcb
        self.view = FabView.from_project(
            self._project, self.board, diagnostic=diagnostic
        )
        self._diagnostics = tuple(self.view.diagnostics)
        if not diagnostic:
            self._check()

    def _check(self):
        project, board = saved_board(self._source, self.board)
        if (
            project.digest != self.digest
            or project.board(board).pcb.uuid != self._doc.uuid
        ):
            raise ValueError("Changed fabrication source")
        if self._diagnostics:
            raise ValueError(
                "Incomplete fabrication data: " + "; ".join(self._diagnostics)
            )

    def svg(self, layers, **options) -> str:
        """Draw layers using EasyEDA layer keys. Mirror manually for a back view."""
        from .svg import write_svg_board

        self._check()
        return write_svg_board(self.view, layers, **options)

    def gerbers(self, layers=None, *, x2=True, origin=(0, 0)) -> dict[str, str]:
        """Produce individual metric films indexed by native artwork key."""
        from ..stackup import copper_ids
        from .films import artwork_layers, write_gerber

        self._check()
        ids = copper_ids([(a.header, a.body) for a in self._doc.atoms])
        inventory = {layer.key: layer for layer in artwork_layers(self.view, ids)}
        keys = list(inventory if layers is None else layers)
        if not keys or len(set(keys)) != len(keys) or set(keys) - inventory.keys():
            raise ValueError("Select distinct available artwork layers")
        return {
            key: write_gerber(self.view, inventory[key], x2=x2, origin=origin)
            for key in keys
        }

    def excellon(self, *, origin=(0, 0)) -> dict[str, str]:
        """Produce separate plated and non-plated drill tables."""
        from .films import write_excellon

        self._check()
        return write_excellon(self.view, origin=origin)

    def ipc2581(self, *, variant=None, origin=(0, 0)) -> bytes:
        """Write revision B, using the saved stack, time and explicit assembly variant."""
        from ..assembly import apply_variant, read_assembly
        from ..stackup import Stackup
        from .ipc2581 import write_ipc2581

        self._check()
        parts = read_assembly(self._project, self.board)
        if variant is not None:
            parts = apply_variant(parts, variant)
        stack = Stackup.read([(a.header, a.body) for a in self._doc.atoms])
        updated = self._doc.atoms[0].body.get("updateTime")
        if type(updated) is not int:
            raise ValueError("Missing board update time")
        return write_ipc2581(self.view, stack, parts, updated, origin=origin)

    def virtual_view(self, **options) -> FabView:
        """Generate non-electrical layers without adding records to the project."""
        from .virtual import virtual_view

        self._check()
        return virtual_view(self._project, self.board, **options)

    def bake(self, layers, **options):
        """Plan a reversible board drawing on the chosen virtual layers."""
        from .bake import bake

        return bake(self._project, self.board, self.virtual_view(**options), layers)

    def clean(self, receipt, *, layers=None):
        """Remove only drawing items proved to match a previous bake receipt."""
        from .bake import clean

        self._check()
        if receipt.get("document") != self._doc.uuid:
            raise ValueError("Drawing belongs to a different PCB")
        return clean(self._project, receipt, layers=layers)

    def export_native(self, client, *, against, out, ipc2581c=False):
        """Export through Pro only against a passing check for this exact saved copy."""
        from pathlib import Path

        from ..native import export_native

        self._check()
        return export_native(
            client, self._project.manifest, Path(against), Path(out), ipc2581c=ipc2581c
        )
