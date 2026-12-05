"""precis_geom.flow + precis_geom.physics.evaluate(['flow']) — the DB-free
half of se-flow-kernel slice 4a: the cad → Domain adapter a workspace
script runs, the physics-only Outcome, common random numbers, purity,
hard measures, the inline budget, and parity with the server's
FLOW_COMPUTERS (one implementation).
"""

from __future__ import annotations

from precis_geom import flow as geom_flow
from precis_geom.flow import (
    GapDomain,
)
from precis_geom.physics import (
    FLOW_MEASURANDS,
    evaluate,
)
from precis_se import flow as se_flow
from precis_se.measures import MeasureSpec
from precis_se.ops import SeTree, apply_ops


def test_se_reexports_the_wheel_adapter() -> None:
    """One implementation: se's names are the wheel module's objects."""
    assert se_flow.domain_from_solid is geom_flow.domain_from_solid
    assert se_flow.PortPatch is geom_flow.PortPatch
    assert se_flow.Chamber is GapDomain


def _box_chamber_tree() -> SeTree:
    tree = SeTree()
    apply_ops(
        tree,
        [
            {"op": "add_block", "name": "c", "envelope": "box:w0.1d0.03h0.001"},
            {
                "op": "add_pocket",
                "block": "c",
                "name": "flow",
                "shape": (
                    "flow:in=patch:c.side3@0,0+0.006x0.001;"
                    "out=patch:c.side1@0,0+0.006x0.001;dv=6;profile=plug"
                ),
                "regions": [
                    {"selector": "patch:c.side1@0,0+0.006x0.001"},
                    {"selector": "patch:c.bottom@0,0+0.06x0.02"},
                ],
            },
        ],
    )
    return tree


def test_server_computers_equal_evaluate() -> None:
    """The server's FLOW_COMPUTERS number is evaluate's number for the
    same chamber, ports, seed and cells — exactly (one implementation)."""
    tree = _box_chamber_tree()
    placed = se_flow._chamber_placed(None, tree, "c")
    assert placed is not None
    out_patch = "patch:c.side1@0,0+0.006x0.001"
    floor = "patch:c.bottom@0,0+0.06x0.02"
    out = evaluate(
        placed,
        ["flow"],
        {
            "inlet": se_flow.patch_port(tree, "c", "patch:c.side3@0,0+0.006x0.001"),
            "outlet": se_flow.patch_port(tree, "c", out_patch),
            "dv": 6.0,
            "profile": "plug",
            "evenness_region": se_flow.patch_port(tree, "c", floor),
        },
        seed=0,
        cells=geom_flow.DEFAULT_NX,
    )
    for slug in FLOW_MEASURANDS:
        datum = floor if slug == "evenness" else out_patch
        m = MeasureSpec(block="c", name=slug, datum=datum, measurand=slug, unit="ratio")
        # flat chamber: no crossings — evenness is a reason on both sides
        assert se_flow.FLOW_COMPUTERS[slug](tree, m) == out.measures.get(slug), slug


# ── review follow-ups (slice-4a review) ────────────────────────────────
