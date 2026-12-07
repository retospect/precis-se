"""PCB profile references, live mechanical geometry and the accepted revision."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mcp_dispatch_store import Document, MemoryStore

from precis.cad import dsl
from precis.dispatch import Hub
from precis_se import board, persist
from precis_se.design_documents import DocumentHost
from precis_se.drc import drc
from precis_se.handler import SeHandler
from precis_se.host import host_of
from precis_se.host_precis import PrecisHost
from precis_se.ops import effective_envelope, effective_ports
from tests._things import ThingStore

PROFILE = "pcb/controller/profile.json"
BIND = {"op": "set_binding", "block": "card", "kind": "pcb", "design": "controller"}
OLD, NEW = "a" * 64, "b" * 64
# The design revision pcb made the profile from: se carries it, never checks it.
DESIGN_REV = "f" * 64


class BoardReferences:
    def __init__(self, documents):
        self.documents = documents

    def read(self, path, revision=None):
        assert revision is None, "board geometry must be read live"
        if path in self.documents:
            content, current = self.documents[path]
            return Document(path, current, json=content)
        return None


@pytest.fixture
def profile():
    return {
        "form": 1,
        "for": DESIGN_REV,
        "units": "mm",
        "thickness_mm": 2,
        "outline": [[10, 10], [50, 10], [50, 30], [10, 30]],
        "holes": [{"x": 12, "y": 12, "diameter": 3}, {"x": 48, "y": 28, "diameter": 4}],
        "blocks": [
            {
                "refdes": "U1",
                "x": 20,
                "y": 14,
                "layer": "top",
                "height_mm": 5,
                "height_from": "user",
                "height_source": None,
            },
            {
                "refdes": "C1",
                "x": 42,
                "y": 24,
                "layer": "bottom",
                "height_mm": 3,
                "height_from": "package",
                "height_source": "C1 package note",
            },
        ],
        "keepouts": [
            {
                "poly": [[30, 20], [35, 20], [35, 25]],
                "layers": ["top"],
                "reason": "clip",
            }
        ],
    }


def put_board(handle):
    # ``handle`` is what a hub holds: a document host, or precis-mcp's store.
    handler = SeHandler(hub=Hub(store=handle))
    handler.put(
        id="carrier",
        text=json.dumps(
            {
                "description": "Board carrier",
                "ops": [{"op": "add_block", "name": "card"}, BIND],
            }
        ),
    )
    return handler, host_of(handle).designs.find("carrier").id


def board_findings(tree):
    return {f.rule: f.detail for f in drc(tree).findings if f.rule.startswith("pcb_")}


@pytest.mark.parametrize(
    "backend", ["documents", pytest.param("sql", marks=pytest.mark.db)]
)
def test_binding_geometry_and_round_trip(backend, profile, request, monkeypatch):
    references = BoardReferences(
        {
            PROFILE: (profile, OLD),
        }
    )
    if backend == "sql":
        request.getfixturevalue("sql_adapter")
        store = request.getfixturevalue("store")
        monkeypatch.setattr(PrecisHost, "references", property(lambda self: references))
        host = host_of(store)
    else:
        host = DocumentHost(ThingStore(MemoryStore()))
        host.references = references
    handler, ref_id = put_board(store if backend == "sql" else host)
    tree = host.designs.load(ref_id)
    node = tree.blocks["card"]
    pin = {"path": PROFILE, "revision": OLD}
    assert node.bound_ref == pin
    if backend == "sql":
        assert node.provenance == {}
        assert persist.provenance_rows(store, ref_id=ref_id) == []
    else:
        saved = host.documents().read_json("designs/carrier/design.json")
        block = saved["tree"]["blocks"][0]
        assert block["bound_ref"] == pin and "derived" not in block
    assert dsl.parse(effective_envelope(tree, node)).params == pytest.approx(
        {"w": 0.04, "d": 0.02, "h": 0.010}
    )
    (segment,) = node.derived.segments
    assert segment["slab"] == {
        "outline": [[-0.02, -0.01], [0.02, -0.01], [0.02, 0.01], [-0.02, 0.01]],
        "thickness_m": 0.002,
        "z_m": [0.003, 0.005],
    }
    top, bottom = segment["prisms"]
    assert top == {
        "refdes": "U1",
        "x_m": -0.010,
        "y_m": -0.006,
        "layer": "top",
        "z_m": [0.005, 0.010],
        "height_m": 0.005,
        "origin": "user",
        "source": None,
    }
    assert bottom == {
        "refdes": "C1",
        "x_m": 0.012,
        "y_m": 0.004,
        "layer": "bottom",
        "z_m": [0, 0.003],
        "height_m": 0.003,
        "origin": "proposed",
        "source": "C1 package note",
    }
    ports = effective_ports(tree, node)
    assert set(ports) == {"H1", "H2"}
    for hole, name, xy, diameter in zip(
        segment["holes"],
        ports,
        [[-0.018, -0.008], [0.018, 0.008]],
        [0.003, 0.004],
        strict=True,
    ):
        port = ports[name]
        assert port.pose == pytest.approx([*xy, 0.003])
        assert (
            port.roles == ["bore"]
            and port.direction == [0, 0, 1]
            and port.pose_source == "bound"
        )
        assert port.annotations == {"diameter_m": diameter, "through_m": 0.002}
        assert hole["name"] == name
        assert [hole["x_m"], hole["y_m"]] == pytest.approx(xy)
        assert hole["diameter_m"] == diameter and hole["through_m"] == 0.002
    assert segment["keepouts"] == [
        {
            "poly": [[0, 0], [0.005, 0], [0.005, 0.005]],
            "layers": ["top"],
            "reason": "clip",
        }
    ]
    assert set(board_findings(tree)) == {"pcb_height_proposed"}
    assert "C1 (C1 package note)" in board_findings(tree)["pcb_height_proposed"]

    host.references.documents[PROFILE] = ({**profile, "thickness_mm": 4}, NEW)
    tree = host.designs.load(ref_id)
    assert tree.blocks["card"].bound_ref == pin
    assert dsl.parse(effective_envelope(tree, tree.blocks["card"])).params[
        "h"
    ] == pytest.approx(0.012)
    stale = board_findings(tree)
    assert stale["pcb_binding_stale"] == (
        f"the board controller changed since this design bound it (bound at {OLD[:12]}, now {NEW[:12]}); re-bind to accept"
    )
    assert "pcb_height_proposed" in stale
    handler.edit(id="carrier", ops=[BIND])
    tree = host.designs.load(ref_id)
    assert tree.blocks["card"].bound_ref == {"path": PROFILE, "revision": NEW}
    assert set(board_findings(tree)) == {"pcb_height_proposed"}


def test_independent_pins_and_legacy_snapshot(profile):
    host = DocumentHost(ThingStore(MemoryStore()))
    host.references = BoardReferences({})
    handler, ref_id = put_board(host)
    host.references.documents[PROFILE] = (profile, NEW)
    handler.edit(
        id="carrier",
        ops=[
            {"op": "add_block", "name": "second"},
            {**BIND, "block": "second"},
        ],
    )
    tree = host.designs.load(ref_id)
    assert tree.blocks["card"].bound_ref["revision"] is None
    assert tree.blocks["second"].bound_ref["revision"] == NEW
    assert [f.subject for f in drc(tree).findings if f.rule == "pcb_binding_stale"] == [
        "card"
    ]
    snapshot = persist.tree_to_json(tree)
    del next(b for b in snapshot["blocks"] if b["name"] == "card")["bound_ref"]
    legacy = persist.tree_from_json(snapshot, store=host)
    assert legacy.blocks["card"].bound_ref == {"path": PROFILE, "revision": None}
    assert legacy.blocks["card"].derived.binding_stale
    handler.edit(id="carrier", ops=[{**BIND, "kind": "cad", "design": "tray"}])
    node = host.designs.load(ref_id).blocks["card"]
    assert node.bound_ref is None and node.derived is None


def test_legacy_and_published_fallback_heights(profile):
    bottom = profile["blocks"][1]
    bottom.update(
        height_from="fallback", height_source="largest table row", height_mm=9
    )
    prism = board.derive_board(profile).segments[0]["prisms"][1]
    assert (prism["height_m"], prism["origin"], prism["source"]) == (
        pytest.approx(0.009),
        "proposed",
        "largest table row",
    )
    del bottom["height_from"], bottom["height_source"]
    bottom["height_mm"] = None
    prism = board.derive_board(profile).segments[0]["prisms"][1]
    assert (prism["height_m"], prism["origin"], prism["source"]) == (
        pytest.approx(0.0115),
        "proposed",
        "profile without a resolved height",
    )


def test_empty_board_and_unit_bridge(profile):
    derived = board.derive_board({**profile, "outline": [], "blocks": []})
    assert not derived.ok and derived.why_not
    source = Path(board.__file__).read_text(encoding="utf-8")
    assert not any(scale in source for scale in ("1e-3", "0.001", "1e3", "1000"))
