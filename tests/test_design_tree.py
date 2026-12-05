"""Design-tree manifest schema, validation and export (slice S0, pure)."""

from __future__ import annotations

from pathlib import Path

import pytest

from precis import design_tree
from precis.design_tree import (
    DesignTree,
    load_dir,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "design_tree"


@pytest.fixture(scope="module")
def tree() -> DesignTree:
    return load_dir(FIXTURE_DIR)


def test_implies_tokens_match_the_joint_vocabulary() -> None:
    """Every ``implies`` class/mechanism in the packaged manifests is a
    ``precis_se.joints`` token — the manifest validator checks only the
    field's shape (joints.py already imports this module, so the
    vocabulary can't be imported here), and a typo'd token would be a
    silent never-match for the connect walk's leaf hints."""
    from precis_se import joints

    tree = load_dir(design_tree.packaged_data_dir() / "design-tree")
    implied = [
        (nid, node.record["implies"])
        for nid, node in tree.nodes.items()
        if node.record.get("implies")
    ]
    assert implied, "no leaf carries implies — the S2 mapping is missing"
    for nid, implies in implied:
        assert implies["class"] in joints.KINEMATIC_CLASSES, nid
        mech = implies.get("mechanism")
        assert mech is None or mech in joints.MECHANISMS, nid
