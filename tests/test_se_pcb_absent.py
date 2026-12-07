"""Binding records intent when the host cannot supply a published board."""

import ast
from pathlib import Path

import pytest
from mcp_dispatch_store import MemoryStore

import precis_se
from precis_se.design_documents import DocumentHost
from precis_se.host import Host
from precis_se.ops import effective_envelope, effective_ports
from tests._things import ThingStore
from tests.test_se_pcb_binding import (
    PROFILE,
    BoardReferences,
    board_findings,
    put_board,
)


@pytest.mark.parametrize(
    "references,reason",
    [
        (
            BoardReferences({}),
            "pcb controller: no published profile; run pcb's mechanical op",
        ),
        (Host.references, "pcb boards are not available on this host"),
        (None, "pcb boards are not available on this host"),
    ],
    ids=["absent", "unfilled", "se-only"],
)
def test_unresolved_binding(references, reason):
    host = DocumentHost(ThingStore(MemoryStore()))
    if references is not None:
        host.references = references
    handler, ref_id = put_board(host)
    tree = host.designs.load(ref_id)
    node = tree.blocks["card"]
    assert (node.bound_kind, node.bound) == ("pcb", "controller")
    assert node.bound_ref == {"path": PROFILE, "revision": None}
    assert node.derived.why_not == reason
    assert effective_envelope(tree, node) is None and not effective_ports(tree, node)
    assert reason in board_findings(tree)["pcb_binding_unresolved"]
    handler.edit(
        id="carrier", ops=[{"op": "set_binding", "block": "card", "clear": True}]
    )
    node = host.designs.load(ref_id).blocks["card"]
    assert node.bound_ref is None and node.derived is None


def test_se_imports_no_pcb_code():
    for path in Path(precis_se.__file__).parent.rglob("*.py"):
        names = []
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.extend(f"{node.module}.{alias.name}" for alias in node.names)
        for name in names:
            assert not any(
                name == target or name.startswith(target + ".")
                for target in ("precis_pcb", "precis_geom.pcb_shape")
            ), (path.name, name)
