"""Design revision record — design-workbench build, slice 2 ("Record"),
acceptance **S2 record** and the store half of **S2 scrubber**.

* ``StructureHandler.put``/``.edit``/``.derive`` write one
  ``design_revisions`` row per version, ``ops`` verbatim, no checkpoint
  (atoms are versioned in rows).
* ``SeHandler.put``/``.edit`` write one row per save whose snapshot is a
  ``design_checkpoints`` row (``rev-<N>``) that round-trips through
  :func:`precis_se.persist.tree_from_json` to the tree ``load_tree``
  returns — block uids included.
* ``structure_load(ref_id, version=N)`` is the scene as of save N for
  every N; ``version=None`` is unchanged (live).
"""

from __future__ import annotations

import json

import pytest

from precis.dispatch import Hub
from precis.errors import NotFound
from precis.store import Store
from precis_se import persist
from precis_se.handler import SeHandler
from precis_se.host import host_of

_CASTER_OPS = [
    {
        "op": "add_block",
        "name": "fork",
        "envelope": "box:w0.04d0.02h0.08",
        "desc": "the load-bearing fork",
    },
    {
        "op": "add_block",
        "name": "hub",
        "parent": "fork",
        "envelope": "cyl:r0.008h0.03",
        "use": "axle seat",
    },
    {"op": "add_port", "block": "fork", "name": "p1"},
    {"op": "add_port", "block": "hub", "name": "p2"},
    # Endpoints deliberately NOT in canonical order — save_tree sorts
    # them, and the snapshot must show the rows, not the submitted tree.
    {"op": "connect", "a": "hub.p2", "b": "fork.p1"},
    {"op": "add_measure", "block": "hub", "name": "od", "min": 4e-3, "max": 8e-3},
    {
        "op": "add_note",
        "name": "q-bore",
        "kind": "question",
        "text": "what bearing bore?",
        "about": ["hub"],
    },
]


@pytest.fixture
def se(hub: Hub, store: Store) -> SeHandler:
    return SeHandler(hub=hub)


def _ref_id(store: Store, slug: str) -> int:
    ref = host_of(store).designs.find(slug)
    assert ref is not None
    return int(ref.id)


# ── S2 record: structure ───────────────────────────────────────────────────


# ── S2 record: se ──────────────────────────────────────────────────────────


def test_se_edit_records_one_revision_whose_snapshot_round_trips(
    se: SeHandler, store: Store
) -> None:
    se.put(id="caster1", text=json.dumps({"ops": _CASTER_OPS}))
    ref_id = _ref_id(store, "caster1")
    before = host_of(store).history.list_revisions(ref_id)
    assert [r.rev for r in before] == [1]
    assert before[0].ops == _CASTER_OPS

    ops = [{"op": "add_block", "name": "cap", "parent": "hub", "pose": "[0 0 0.02] m"}]
    se.edit(id="caster1", ops=ops)

    after = host_of(store).history.list_revisions(ref_id)
    assert len(after) == len(before) + 1
    new = after[-1]
    assert new.rev == 2
    assert new.ops == ops
    assert new.checkpoint_id is not None

    # The snapshot is the design_checkpoints row labelled rev-2 …
    checkpoint = host_of(store).history.load_checkpoint(ref_id, "rev-2")
    assert checkpoint is not None and checkpoint.id == new.checkpoint_id
    assert checkpoint.headline == {"rev": 2, "blocks": 3}
    # … and it round-trips to exactly what load_tree returns — uids,
    # canonicalised connect endpoints, stamped note timestamps and all.
    restored = persist.tree_from_json(checkpoint.payload, store=store)
    live = host_of(store).designs.load(ref_id)
    assert restored == live
    assert {n.uid for n in restored.blocks.values()} == {
        n.uid for n in live.blocks.values()
    }
    assert all(n.uid is not None for n in restored.blocks.values())

    # rev-1 still describes the pre-edit tree (two blocks, no cap).
    first = host_of(store).history.load_checkpoint(ref_id, "rev-1")
    assert first is not None
    assert set(persist.tree_from_json(first.payload).blocks) == {"fork", "hub"}


def test_se_snapshot_rejects_a_foreign_payload() -> None:
    with pytest.raises(ValueError, match="not an se tree snapshot"):
        persist.tree_from_json({"blocks": []})


# ── S2 scrubber (store): structure_load(version=N) ─────────────────────────


# ── put with no ops never empties a populated design (gripe 458472) ────────


def test_se_put_with_no_ops_refuses_to_empty_a_populated_design(
    se: SeHandler, store: Store
) -> None:
    from precis.errors import BadInput

    se.put(id="caster", text=json.dumps({"ops": _CASTER_OPS}))
    ref_id = _ref_id(store, "caster")
    # The two ways an empty op list reaches put: an explicit empty list, and
    # a payload with no ops at all (an ops= kwarg the MCP put schema does not
    # carry is dropped before dispatch, so this is what such a call becomes).
    for text in ('{"ops": []}', ""):
        with pytest.raises(BadInput, match="would replace a 2-block design"):
            se.put(id="caster", text=text)
    assert set(host_of(store).designs.load(ref_id).blocks) == {"fork", "hub"}
    # No revision was recorded for the refused calls.
    assert [r.rev for r in host_of(store).history.list_revisions(ref_id)] == [1]
    # A brand-new slug may still start empty (an unfilled design is a
    # legitimate first save), and so may a design that has no blocks.
    assert "no blocks yet" in se.put(id="blank", text="").body
    assert "no blocks yet" in se.put(id="blank", text='{"ops": []}').body


def _block_set(store: Store, ref_id: int) -> set[str]:
    return set(host_of(store).designs.load(ref_id).blocks)


def test_se_restore_revision_brings_back_rev_n_and_records_itself(
    se: SeHandler, store: Store
) -> None:
    se.put(id="caster1", text=json.dumps({"ops": _CASTER_OPS}))
    ref_id = _ref_id(store, "caster1")
    se.edit(
        id="caster1",
        ops=[
            {"op": "add_block", "name": "cap", "parent": "hub", "pose": "[0 0 0.02] m"}
        ],
    )
    assert _block_set(store, ref_id) == {"fork", "hub", "cap"}
    # Wipe the design down to a single block, then restore rev 2.
    se.put(
        id="caster1",
        ops=[{"op": "add_block", "name": "only", "envelope": "box:w0.01d0.01h0.01"}],
    )
    assert _block_set(store, ref_id) == {"only"}
    wiped_rev = len(host_of(store).history.list_revisions(ref_id))

    restore = [{"op": "restore_revision", "rev": 2}]
    out = se.edit(id="caster1", ops=restore)

    assert "restored to rev 2" in out.body
    assert _block_set(store, ref_id) == {"fork", "hub", "cap"}
    revs = host_of(store).history.list_revisions(ref_id)
    assert len(revs) == wiped_rev + 1
    assert revs[-1].ops == restore
    assert revs[-1].rev == wiped_rev + 1


def test_se_restore_unknown_revision_names_the_available_range(
    se: SeHandler,
) -> None:
    se.put(id="caster1", text=json.dumps({"ops": _CASTER_OPS}))
    with pytest.raises(NotFound, match=r"available revisions: 1\.\.1"):
        se.edit(id="caster1", ops=[{"op": "restore_revision", "rev": 9}])


def test_se_view_revisions_lists_rev_time_ops_and_block_count(
    se: SeHandler,
) -> None:
    se.put(id="caster1", text=json.dumps({"ops": _CASTER_OPS}))
    se.edit(id="caster1", ops=[{"op": "add_block", "name": "cap", "parent": "hub"}])
    body = se.get(id="caster1", view="revisions").body
    rows = [ln for ln in body.splitlines() if ln.startswith("| ") and "rev" not in ln]
    assert len(rows) == 2
    assert rows[0].startswith("| 1 |") and "add_block" in rows[0]
    undo = "reachable" if host_of(se.store).designs.fills("restore") else "not held"
    assert rows[0].endswith(f"| 2 | {undo} |")
    assert rows[1].startswith("| 2 |") and rows[1].endswith(f"| 3 | {undo} |")
    assert "Z |" in rows[1]
