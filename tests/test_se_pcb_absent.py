"""A block bound to a pcb design when precis-pcb is not installed.

precis-pcb is an optional dependency (``precis-se[pcb]``). Without it the two
paths that need it (the board outline as an envelope, ``precis_se.board``,
and the load pass that fills it, ``precis_se.persist.attach_boards``) say
what is missing in the block's ``why_not`` and never raise. The tests force
the absent case, so they hold whether or not precis-pcb is installed; what a
bound board yields when it is installed is ``tests/test_se_pcb_binding.py``.
"""

from __future__ import annotations

import pytest

import precis_se.board as se_board
from precis_se import persist
from precis_se.ops import SeBlock, SeTree, effective_envelope, effective_ports


@pytest.fixture
def no_pcb(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both lookups answer as they do when precis-pcb is absent."""
    monkeypatch.setattr(se_board, "pcb_shape_module", lambda: None)
    monkeypatch.setattr(se_board, "pcb_export_module", lambda: None)
    # persist bound the name at import
    monkeypatch.setattr(persist, "pcb_export_module", lambda: None)


def test_the_message_names_the_package_and_the_extra() -> None:
    assert "precis-pcb" in se_board.NEEDS_PCB
    assert "precis-se[pcb]" in se_board.NEEDS_PCB


def test_derive_board_reports_why_not(no_pcb: None) -> None:
    derived = se_board.derive_board({"outline": {"w_mm": 10.0, "h_mm": 10.0}})
    assert not derived.ok
    assert derived.why_not == se_board.NEEDS_PCB
    assert derived.envelope is None
    assert derived.ports is None
    assert derived.segments == []


def test_attach_boards_marks_every_pcb_bound_block(no_pcb: None) -> None:
    tree = SeTree()
    tree.blocks["a"] = SeBlock(name="a", bound_kind="pcb", bound="board-one")
    tree.blocks["b"] = SeBlock(name="b", bound_kind="pcb", bound="board-two")
    tree.blocks["c"] = SeBlock(name="c", bound_kind="cad", bound="part")
    # No store is touched: the refusal comes before any read.
    persist.attach_boards(object(), tree)

    for name, slug in (("a", "board-one"), ("b", "board-two")):
        derived = tree.blocks[name].derived
        assert derived is not None
        assert not derived.ok
        assert slug in derived.why_not
        assert se_board.NEEDS_PCB in derived.why_not
    assert tree.blocks["c"].derived is None


def test_a_marked_block_has_no_envelope_and_no_ports(no_pcb: None) -> None:
    tree = SeTree()
    tree.blocks["a"] = SeBlock(name="a", bound_kind="pcb", bound="board-one")
    persist.attach_boards(object(), tree)
    node = tree.blocks["a"]
    assert effective_envelope(tree, node) is None
    assert not effective_ports(tree, node)


def test_a_design_without_pcb_blocks_is_untouched(no_pcb: None) -> None:
    tree = SeTree()
    tree.blocks["c"] = SeBlock(name="c", bound_kind="cad", bound="part")
    persist.attach_boards(object(), tree)
    assert tree.blocks["c"].derived is None
