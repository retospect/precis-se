"""Scientific/state boundaries: exact snapshots, precedence and no legacy trust."""

from __future__ import annotations

from typing import Any, cast

import numpy as np
import pytest

from precis.dispatch import Hub
from precis.errors import BadInput
from precis.store import Store
from precis.structure import completion_types as contract
from precis.structure.cell import Cell
from precis.structure.completion import se_completion_envelope
from precis.structure.completion_codec import loads_wire
from precis.structure.scene import Atom, Bond, Scene
from precis_se.host import host_of
from precis_se.ops import SeBlock, SeTree
from tests._structure_completion_fixtures import validate


def save_pair(store: Store) -> Any:
    scene = Scene(cell=Cell(np.eye(3) * 10, pbc=(False, False, False)))
    scene.atoms["C1"] = Atom(label="C1", element="C", frac=np.array([0.1, 0, 0]))
    scene.atoms["C2"] = Atom(label="C2", element="C", frac=np.array([0.242, 0, 0]))
    scene.bonds.append(Bond(i="C1", j="C2"))
    return store.structure_save(
        slug="completion-read",
        title="Completion fixture",
        scene=scene,
        version=1,
        card_text="fixture",
    )[0]


def _save_design(store: Store, slug: str, title: str, *blocks: SeBlock) -> int:
    designs = host_of(store).designs
    record = designs.create(slug=slug, title=title, meta={})
    tree = SeTree(blocks={block.name: block for block in blocks})
    designs.save(ref_id=record.id, tree=tree, card_text=title)
    return record.id


@pytest.mark.sql_designs  # resolves the bound structure from the se_* rows; on documents a structure binding stays unresolved (decided 6 Dec)
def test_se_database_snapshot_and_handler_include_dangling_block(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    from precis_se.handler import SeHandler

    ref = save_pair(store)
    ref_id = _save_design(
        store,
        "completion-se",
        "SE completion",
        SeBlock(name="bound", uid=1, bound_kind="structure", bound="completion-read"),
        SeBlock(name="missing", uid=2, bound_kind="structure", bound="absent"),
    )
    captured = host_of(store).designs.completion_snapshot(ref_id)
    assert captured is not None and captured["complete_inventory"]
    assert len(captured["blocks"]) == 2
    assert captured["blocks"][0]["resolved_structure_id"] == ref.id
    assert captured["blocks"][1]["binding_status"] == "dangling"
    result = se_completion_envelope(captured)
    validate(result, contract.SeCompletionEnvelope)
    assert result["counts"]["all_blocks"] == 2
    assert not result["all_atomistic_blocks_finished"] and not result["finished"]

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("completion view must not hydrate a live blocktree")

    monkeypatch.setattr(type(host_of(store).designs), "load", forbidden)
    handler = SeHandler(hub=Hub(store=store))
    assert (
        loads_wire(handler.get(id=ref_id, view="completion").body)["counts"][
            "all_blocks"
        ]
        == 2
    )
    assert (
        "Submission enabled: false"
        in handler.get(id=ref_id, view="completion_digest").body
    )
    with pytest.raises(BadInput):
        handler.get(view="completion")
    with pytest.raises(BadInput):
        handler.get(id=ref_id, view="completion", args={"state": {}})


@pytest.mark.parametrize(
    ("kind", "design", "mode", "expected"),
    [
        (None, None, None, "unknown"),
        (None, None, "future-mode", "unknown"),
        ("cad", None, None, "unknown"),
        ("cad", "declared-cad", None, "non-atomistic"),
        ("component", "declared-component", None, "non-atomistic"),
        ("part", "declared-part", None, "non-atomistic"),
        ("structure", "missing-structure", None, "atomistic"),
        ("cad", "declared-cad", "atomic", "atomistic"),
    ],
)
def test_se_reader_requires_positive_non_atomistic_kind(
    store: Store, kind: str | None, design: str | None, mode: str | None, expected: str
) -> None:
    ref_id = _save_design(
        store,
        "completion-kind-se",
        "Kinds",
        SeBlock(name="block", uid=1, bound_kind=kind, bound=design, mode=mode),
    )
    captured = host_of(store).designs.completion_snapshot(ref_id)
    assert captured is not None
    assert captured["blocks"][0]["applicability"] == expected
    out = se_completion_envelope(captured)
    assert out["state"] == (
        "not-applicable" if expected == "non-atomistic" else "unknown"
    )
    assert not out["all_atomistic_blocks_finished"] and not out["finished"]


@pytest.mark.sql_designs  # resolves the bound structure from the se_* rows; on documents a structure binding stays unresolved (decided 6 Dec)
def test_unbound_block_prevents_finished_mixed_se_inventory(store: Store) -> None:
    save_pair(store)
    ref_id = _save_design(
        store,
        "completion-mixed-se",
        "Mixed",
        SeBlock(name="atoms", uid=1, bound_kind="structure", bound="completion-read"),
        SeBlock(name="solid", uid=2, bound_kind="cad", bound="declared-cad"),
        SeBlock(name="unspecified", uid=3),
    )
    captured = host_of(store).designs.completion_snapshot(ref_id)
    assert captured is not None
    # Isolate applicability aggregation from the zero-trusted-producer reader:
    # a qualified atomistic result is supplied by the test, never by legacy DB JSON.
    nested = captured["blocks"][0]["completion"]
    assert nested is not None
    nested["state"] = "converged"
    nested["finished"] = True
    out = se_completion_envelope(captured)
    assert out["counts"]["atomistic_blocks_finished"] == 1
    assert out["counts"]["non_atomistic_blocks"] == 1
    assert out["counts"]["unknown_applicability_blocks"] == 1
    assert not out["all_atomistic_blocks_finished"] and not out["finished"]
    captured["blocks"].pop()
    assert se_completion_envelope(captured)["all_atomistic_blocks_finished"]


@pytest.mark.sql_designs
def test_se_binding_and_geometry_race_uses_one_captured_statement(store: Store) -> None:
    from collections.abc import Iterator
    from contextlib import contextmanager

    from precis_se.completion import se_completion_snapshot

    ref = save_pair(store)
    design = store.insert_ref(kind="se", slug="completion-race-se", title="SE race")
    with store.pool.connection() as conn:
        conn.execute(
            "INSERT INTO se_blocks(ref_id,uid,name,bound_kind,bound_design) VALUES (%s,1,'bound','structure','completion-read')",
            (design.id,),
        )
    initial = se_completion_snapshot(store, design.id)
    statements = []
    with store.pool.connection() as conn:

        class Cursor:
            def __init__(self, cur: Any) -> None:
                self.cur = cur

            def execute(self, sql: str, params: Any) -> None:
                self.cur.execute(sql, params)
                statements.append(sql)
                with store.pool.connection() as writer:
                    writer.execute(
                        "UPDATE struct_atoms SET fa=fa+0.01 WHERE ref_id=%s", (ref.id,)
                    )
                    writer.execute(
                        "UPDATE se_blocks SET bound_design='now-missing' WHERE ref_id=%s",
                        (design.id,),
                    )

            def fetchone(self) -> Any:
                return self.cur.fetchone()

        class Wrapped:
            @contextmanager
            def cursor(self, **kwargs: Any) -> Iterator[Cursor]:
                with conn.cursor(**kwargs) as cur:
                    yield Cursor(cur)

        captured = se_completion_snapshot(store, design.id, conn=cast(Any, Wrapped()))
        assert len(statements) == 1 and not conn.closed
    latest = se_completion_snapshot(store, design.id)
    assert captured == initial
    assert captured is not None and captured["blocks"][0]["binding_status"] == "exact"
    assert latest is not None and latest["blocks"][0]["binding_status"] == "dangling"
    assert latest["design"] != captured["design"]
