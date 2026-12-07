"""se's rental of the shared design core's **design history**
(docs/backlog/design-state-core.md item 5, :mod:`precis.design.history`).

Envelope revisions: a save that replaces a surviving block's envelope
mints one revision per block, a new block or a cleared envelope mints
none, validate/DRC say which revision they were scored under, and the
``rev-N`` snapshot written by the same save records it.

Checkpoints and branches: a named ``checkpoint``/``restore`` round-trips
the tree (uids included); ``pin`` copies the design into a new slug,
applies its ops to the copy only, carries the core rows (scenario,
revision log, states) along, and answers with the BranchResult
comparison.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from mcp_dispatch_store import DirectoryStore, MemoryStore, Restore, RevisionConflict

from precis.dispatch import Hub
from precis.errors import BadInput, NotFound
from precis.store import Store
from precis_se import persist
from precis_se.design_documents import DocumentHost
from precis_se.handler import SeHandler
from precis_se.host import NotSetUp, host_of
from precis_se.ops import SeTree
from precis_se.validate import ValidationIssue
from tests._documents import LoggingStore
from tests._things import ThingStore

_CASTER = json.dumps(
    {
        "ops": [
            {"op": "add_block", "name": "fork", "envelope": "box:w0.04d0.02h0.08"},
            {
                "op": "add_block",
                "name": "hub",
                "parent": "fork",
                "envelope": "cyl:r0.008h0.03",
            },
        ]
    }
)


@pytest.fixture
def handler(hub: Hub, store: Store) -> SeHandler:
    return SeHandler(hub=hub)


def _ref_id(store: Store, slug: str) -> int:
    ref = host_of(store).designs.find(slug)
    assert ref is not None
    return int(ref.id)


# ── envelope revisions ───────────────────────────────────────────────────


def test_fresh_design_is_at_revision_zero(handler: SeHandler, store: Store) -> None:
    handler.put(id="caster1", text=_CASTER)
    assert host_of(store).history.current_revision(_ref_id(store, "caster1")) == 0
    body = handler.get(id="caster1", view="validate").body
    assert "envelope revision: 0" in body


def test_set_envelope_on_a_surviving_block_mints_a_revision(
    handler: SeHandler, store: Store
) -> None:
    handler.put(id="caster1", text=_CASTER)
    reply = handler.edit(
        id="caster1",
        ops=[{"op": "set_envelope", "block": "hub", "envelope": "cyl:r0.006h0.03"}],
    ).body
    ref_id = _ref_id(store, "caster1")
    assert host_of(store).history.current_revision(ref_id) == 1
    assert "envelope revision 1" in reply
    (row,) = host_of(store).history.revision_log(ref_id)
    assert "hub: cyl:r0.008h0.03 -> cyl:r0.006h0.03" in row["reason"]
    assert row["block_uid"] is not None
    assert row["set_by"] == "se.edit"
    # Present on the result the same save stored: the rev-N snapshot.
    (latest,) = [
        c for c in host_of(store).history.list_checkpoints(ref_id) if c.label == "rev-2"
    ]
    assert latest.envelope_revision == 1
    assert "envelope revision: 1 — last: hub:" in (
        handler.get(id="caster1", view="validate").body
    )
    assert "envelope revision: 1" in handler.get(id="caster1", view="drc").body


def test_unchanged_new_or_cleared_envelopes_mint_nothing(
    handler: SeHandler, store: Store
) -> None:
    handler.put(id="caster1", text=_CASTER)
    handler.edit(
        id="caster1",
        ops=[
            # same value — not a change
            {"op": "set_envelope", "block": "fork", "envelope": "box:w0.04d0.02h0.08"},
            # a block added in this save — nothing was scored against it
            {"op": "add_block", "name": "axle", "envelope": "cyl:r0.004h0.05"},
            # a cleared envelope loosens, it doesn't tighten
            {"op": "set_envelope", "block": "hub", "envelope": None},
        ],
    )
    assert host_of(store).history.current_revision(_ref_id(store, "caster1")) == 0


def test_two_tightenings_in_one_edit_mint_one_revision_each(
    handler: SeHandler, store: Store
) -> None:
    handler.put(id="caster1", text=_CASTER)
    reply = handler.edit(
        id="caster1",
        ops=[
            {"op": "set_envelope", "block": "fork", "envelope": "box:w0.03d0.02h0.08"},
            {"op": "set_envelope", "block": "hub", "envelope": "cyl:r0.006h0.03"},
        ],
    ).body
    ref_id = _ref_id(store, "caster1")
    assert [r["revision"] for r in host_of(store).history.revision_log(ref_id)] == [
        1,
        2,
    ]
    assert "minted: 1, 2" in reply


def test_a_replacing_put_measures_tightening_against_the_stored_tree(
    handler: SeHandler, store: Store
) -> None:
    """A full ``put`` keeps a block's uid by label, so replacing the
    design with a tighter hub envelope is a tightening of THAT block."""
    handler.put(id="caster1", text=_CASTER)
    tighter = json.loads(_CASTER)
    tighter["ops"][1]["envelope"] = "cyl:r0.007h0.03"
    reply = handler.put(id="caster1", text=json.dumps(tighter)).body
    ref_id = _ref_id(store, "caster1")
    (row,) = host_of(store).history.revision_log(ref_id)
    assert row["set_by"] == "se.put"
    assert "hub:" in row["reason"]
    assert "envelope revision 1" in reply


def test_restore_of_a_tighter_revision_counts_as_a_tightening(
    handler: SeHandler, store: Store
) -> None:
    handler.put(id="caster1", text=_CASTER)  # rev 1: hub r0.008
    handler.edit(
        id="caster1",
        ops=[{"op": "set_envelope", "block": "hub", "envelope": None}],
    )  # rev 2: hub cleared — loosening, no mint
    ref_id = _ref_id(store, "caster1")
    assert host_of(store).history.current_revision(ref_id) == 0
    # Unbounded -> bounded is a tightening: the restore mints.
    reply = handler.edit(id="caster1", ops=[{"op": "restore_revision", "rev": 1}])
    assert host_of(store).history.current_revision(ref_id) == 1
    assert "envelope revision 1" in reply.body
    handler.edit(
        id="caster1",
        ops=[{"op": "set_envelope", "block": "hub", "envelope": "cyl:r0.009h0.03"}],
    )
    handler.edit(id="caster1", ops=[{"op": "restore_revision", "rev": 1}])
    assert host_of(store).history.current_revision(ref_id) == 3


# ── document undo ────────────────────────────────────────────────────────


@pytest.mark.parametrize("backend", [MemoryStore, LoggingStore])
def test_undo_restores_the_document_and_records_the_target(backend):
    store = backend()
    docs = ThingStore(store)
    host = DocumentHost(docs)
    handler = SeHandler(hub=Hub(store=host))
    path = "designs/caster1/design.json"
    handler.put(id="caster1", title="Original caster", text=_CASTER)
    first = docs.read(path)
    handler.put(
        id="caster1",
        title="Single axle",
        text=json.dumps(
            {
                "description": "Replacement",
                "ops": [
                    {"op": "add_block", "name": "axle"},
                    {
                        "op": "declare_states",
                        "block": "axle",
                        "states": [{"name": "open"}],
                    },
                ],
            }
        ),
    )
    second = docs.read(path)
    states = docs.read("designs/caster1/states.json")
    if isinstance(store, LoggingStore):
        applies = store.apply_calls
        store.log.clear()
    reply = handler.edit(id="caster1", ops=[{"op": "undo"}], turn="draft~1").body
    assert reply.startswith("# se design 'caster1' undone to rev 1 (recorded as rev 3)")
    assert "Original caster" in reply and "hub" in reply and "Replacement" not in reply
    assert docs.read(path) == first
    assert docs.read(states.name) == states
    if isinstance(store, LoggingStore):
        assert store.apply_calls == applies + 1
        assert store.log == [
            ("restore", path),
            ("write", "designs/caster1/needs/1.json"),
            ("write", "designs/caster1/needs/2.json"),
            ("write", "designs/caster1/revisions/3.json"),
            ("write", "designs/caster1/history.json"),
        ]
    ref = host.designs.find("caster1")
    revisions = host.history.list_revisions(ref.id)
    assert [r.rev for r in revisions] == [1, 2, 3]
    assert revisions[-1].state == first.revision
    assert revisions[-1].ops == [{"op": "undo", "to": 1}]
    assert revisions[-1].turn == "draft~1"
    with pytest.raises(BadInput, match="already in that state"):
        handler.edit(id="caster1", ops=[{"op": "undo", "to": 1}])
    handler.edit(id="caster1", ops=[{"op": "undo"}])
    assert docs.read(path) == second
    handler.edit(id="caster1", ops=[{"op": "undo", "to": 1}])
    assert docs.read(path) == first


def test_undo_refusals_and_revision_availability():
    docs = ThingStore(MemoryStore())
    host = DocumentHost(docs)
    handler = SeHandler(hub=Hub(store=host))
    ref = host.designs.create(slug="caster1", title="Caster", meta={})
    for count in range(2):
        if count:
            handler.put(id="caster1", text=_CASTER)
        with pytest.raises(BadInput, match="nothing to undo"):
            handler.edit(id="caster1", ops=[{"op": "undo"}])
    handler.edit(id="caster1", ops=[{"op": "remove_block", "block": "hub"}])
    handler.edit(id="caster1", ops=[{"op": "add_block", "name": "axle"}])
    for to in (True, "2", None):
        with pytest.raises(BadInput, match="integer"):
            handler.edit(id="caster1", ops=[{"op": "undo", "to": to}])
    with pytest.raises(NotFound, match=r"no revision 8.*1\.\.3"):
        handler.edit(id="caster1", ops=[{"op": "undo", "to": 8}])
    with pytest.raises(BadInput, match="already in that state"):
        handler.edit(id="caster1", ops=[{"op": "undo", "to": 3}])
    for number, state in [(1, None), (2, "f" * 64)]:
        row = docs.read(f"designs/caster1/revisions/{number}.json")
        docs.write_json(row.name, {**row.json, "state": state}, expect=row.revision)
    with pytest.raises(
        BadInput, match="its tree is in the export's archive and cannot be restored"
    ):
        handler.edit(id="caster1", ops=[{"op": "undo", "to": 1}])
    with pytest.raises(NotFound, match="no longer holds"):
        handler.edit(id="caster1", ops=[{"op": "undo"}])
    listing = handler.get(id="caster1", view="revisions").body.splitlines()
    for n, status in enumerate(["before the port", "not held", "reachable"], 1):
        assert next(row for row in listing if row.startswith(f"| {n} |")).endswith(
            f"| {status} |"
        )
    assert len(host.history.list_revisions(ref.id)) == 3


def test_directory_undo_is_unavailable(tmp_path):
    host = DocumentHost(ThingStore(DirectoryStore(tmp_path)))
    handler = SeHandler(hub=Hub(store=host))
    handler.put(id="caster1", text=_CASTER)
    assert not host.designs.fills("restore")
    with pytest.raises(NotSetUp, match="keeps no earlier states"):
        handler.edit(id="caster1", ops=[{"op": "undo"}])
    ref = host.designs.find("caster1")
    with host.designs.mutation(ref.id) as tx:
        with pytest.raises(
            NotSetUp, match="undo needs a store that keeps earlier states"
        ):
            host.designs.restore(ref.id, "state", tx=tx)
    assert "| not held |" in handler.get(id="caster1", view="revisions").body


def test_restore_is_visible_inside_the_design_mutation():
    docs = ThingStore(MemoryStore())
    host = DocumentHost(docs)
    handler = SeHandler(hub=Hub(store=host))
    path = "designs/caster1/design.json"
    handler.put(id="caster1", title="First", text=_CASTER)
    first = docs.read(path)
    ref = host.designs.find("caster1")
    handler.edit(id="caster1", ops=[{"op": "remove_block", "block": "hub"}])
    host.designs.set_header(ref.id, title="Second", meta={"description": "changed"})
    second = docs.read(path)
    with host.designs.mutation(ref.id) as tx:
        host.designs.restore(ref.id, first.revision, tx=tx)
        assert set(host.designs.load(ref.id, tx=tx).blocks) == {"hub", "fork"}
        assert host.designs.header(ref.id, tx=tx) == (ref.title, ref.meta)
        assert host.designs.find("caster1", tx=tx) == ref
        assert docs.read(path) == second
    assert docs.read(path) == first


def test_concurrent_save_refuses_the_whole_undo(monkeypatch):
    backend = LoggingStore()
    docs = ThingStore(backend)
    host = DocumentHost(docs)
    handler = SeHandler(hub=Hub(store=host))
    handler.put(id="caster1", text=_CASTER)
    path = "designs/caster1/design.json"
    first = docs.read(path)
    handler.edit(id="caster1", ops=[{"op": "remove_block", "block": "hub"}])
    second = docs.read(path)
    ref = host.designs.find("caster1")

    apply = backend.apply
    winner = [{"op": "add_block", "name": "rim"}]

    def race(changes):
        changes = list(changes)
        if isinstance(changes[0], Restore):
            assert changes[0] == Restore(path, first.revision, expect=second.revision)
            handler.edit(id="caster1", ops=winner)
        return apply(changes)

    monkeypatch.setattr(backend, "apply", race)
    with pytest.raises(RevisionConflict):
        handler.edit(id="caster1", ops=[{"op": "undo"}])
    assert set(host.designs.load(ref.id).blocks) == {"fork", "rim"}
    assert [r.ops for r in host.history.list_revisions(ref.id)][2:] == [winner]
    assert (
        docs.read(path).revision
        == docs.read_json("designs/caster1/revisions/3.json")["state"]
    )


@pytest.mark.db
def test_sql_undo_names_restore_revision(handler, sql_adapter):
    handler.put(id="caster1", text=_CASTER)
    with pytest.raises(
        NotSetUp,
        match="undo needs designs kept as documents; restore_revision puts the tree back",
    ):
        handler.edit(id="caster1", ops=[{"op": "undo"}])


# ── named checkpoint / restore ───────────────────────────────────────────


def test_checkpoint_then_restore_round_trips(handler: SeHandler, store: Store) -> None:
    handler.put(id="caster1", text=_CASTER)
    ref_id = _ref_id(store, "caster1")
    before = persist.tree_to_json(host_of(store).designs.load(ref_id))
    reply = handler.edit(
        id="caster1",
        ops=[{"op": "checkpoint", "label": "two-blocks", "reason": "baseline"}],
    ).body
    assert "checkpoint 'two-blocks' saved" in reply
    assert "blocks 2" in reply
    # A checkpoint changes nothing in the tree, so it records no revision.
    assert len(host_of(store).history.list_revisions(ref_id)) == 1
    handler.edit(
        id="caster1",
        ops=[
            {"op": "remove_block", "block": "hub"},
            {"op": "add_block", "name": "axle", "envelope": "cyl:r0.004h0.05"},
        ],
    )
    restored = handler.edit(
        id="caster1", ops=[{"op": "restore", "label": "two-blocks"}]
    ).body
    assert "restored to checkpoint 'two-blocks' (recorded as rev 3)" in restored
    after = persist.tree_to_json(host_of(store).designs.load(ref_id))
    assert after == before  # uids included
    revisions = handler.get(id="caster1", view="revisions").body
    assert "## named checkpoints (1)" in revisions
    assert "'two-blocks'" in revisions and "baseline" in revisions


def test_restore_unknown_label_names_the_checkpoints(handler: SeHandler) -> None:
    handler.put(id="caster1", text=_CASTER)
    handler.edit(id="caster1", ops=[{"op": "checkpoint", "label": "a"}])
    with pytest.raises(NotFound, match="checkpoints: a"):
        handler.edit(id="caster1", ops=[{"op": "restore", "label": "b"}])


def test_checkpoint_label_cannot_take_the_revision_namespace(
    handler: SeHandler,
) -> None:
    handler.put(id="caster1", text=_CASTER)
    with pytest.raises(BadInput, match="reserved"):
        handler.edit(id="caster1", ops=[{"op": "checkpoint", "label": "rev-1"}])


def test_history_ops_ride_alone(handler: SeHandler) -> None:
    handler.put(id="caster1", text=_CASTER)
    with pytest.raises(BadInput, match="must be the only op"):
        handler.edit(
            id="caster1",
            ops=[
                {"op": "checkpoint", "label": "a"},
                {"op": "add_block", "name": "axle"},
            ],
        )


# ── pin -> branch ────────────────────────────────────────────────────────


def _pin_axle(handler: SeHandler) -> str:
    return handler.edit(
        id="caster1",
        ops=[
            {
                "op": "pin",
                "as": "caster1-axle",
                "reason": "try a separate axle",
                "ops": [{"op": "add_block", "name": "axle", "parent": "fork"}],
            }
        ],
    ).body


def test_pin_returns_a_branch_result_and_keeps_both_designs_live(
    handler: SeHandler, store: Store
) -> None:
    handler.put(id="caster1", text=_CASTER)
    parent_id = _ref_id(store, "caster1")
    parent_uids = {
        n: b.uid for n, b in host_of(store).designs.load(parent_id).blocks.items()
    }
    reply = _pin_axle(handler)
    assert "pinned → branch 'caster1-axle'" in reply
    assert "reason: try a separate axle" in reply
    assert "| blocks | 2 | 3 | 1 (+50.0%) |" in reply
    assert "feasible: the pin introduced no new validate error" in reply

    # The parent is untouched; the branch is a full design of its own.
    assert set(host_of(store).designs.load(parent_id).blocks) == {"fork", "hub"}
    branch_id = _ref_id(store, "caster1-axle")
    branch_tree = host_of(store).designs.load(branch_id)
    assert set(branch_tree.blocks) == {"fork", "hub", "axle"}
    # Copied blocks keep their uids (block-by-block diffable); the new one mints.
    for name, uid in parent_uids.items():
        assert branch_tree.blocks[name].uid == uid
    assert branch_tree.blocks["axle"].uid not in parent_uids.values()
    assert "fork" in handler.get(id="caster1-axle", view="tree").body

    rec = host_of(store).history.get_branch(branch_id)
    assert rec is not None and rec.parent_ref_id == parent_id
    assert rec.headline["blocks"] == 3
    (child,) = host_of(store).history.list_branches(parent_ref_id=parent_id)
    assert child.ref_id == branch_id
    assert "'caster1-axle'" in handler.get(id="caster1", view="branches").body
    assert "branch of 'caster1'" in (
        handler.get(id="caster1-axle", view="branches").body
    )
    # The branch's own history starts at the pin.
    assert len(host_of(store).history.list_revisions(branch_id)) == 1


@pytest.mark.parametrize("files", [False, True], ids=["memory", "directory"])
def test_put_and_pin_render_with_the_host_numbers(files, tmp_path, monkeypatch):
    docs = ThingStore(DirectoryStore(tmp_path) if files else LoggingStore())
    host = DocumentHost(docs)
    handler = SeHandler(hub=Hub(store=host))
    synced = []

    def sync(store, ref_id, tree):
        assert docs.thing(tree.own_slug) == ref_id
        synced.append(ref_id)

    monkeypatch.setattr(persist, "sync_realized_by", sync)
    assert "caster1' created" in handler.put(id="caster1", text=_CASTER).body
    reply = _pin_axle(handler)
    parent = docs.thing("caster1")
    child = docs.thing("caster1-axle")
    assert synced == [parent, child]
    assert f"branch #{child}" in reply
    assert host.history.get_branch(child).parent_ref_id == parent


def test_failed_pin_discards_the_branch_and_its_first_save(handler, store, monkeypatch):
    handler.put(id="caster1", text=_CASTER)
    host = host_of(store)

    def fail(self, ref_id, *, tx, **kwargs):
        assert host.history.revision(ref_id, 1, tx=tx) is not None
        raise RuntimeError("branch write failed")

    monkeypatch.setattr(type(host.history), "record_branch", fail)
    with pytest.raises(RuntimeError, match="branch write failed"):
        _pin_axle(handler)
    assert host.designs.find("caster1-axle", include_retired=True) is None
    assert set(host.designs.load(host.designs.find("caster1").id).blocks) == {
        "fork",
        "hub",
    }


def test_pin_carries_scenario_revisions_and_states_to_the_branch(
    handler: SeHandler, store: Store
) -> None:
    text = json.loads(_CASTER)
    text["scenario"] = "prototype"
    text["ops"] += [
        {
            "op": "declare_states",
            "block": "hub",
            "states": [{"name": "open"}, {"name": "latched"}],
        },
        {
            "op": "declare_transitions",
            "block": "hub",
            "transitions": [
                {
                    "from_state": "open",
                    "to_state": "latched",
                    "driver_kind": "mechanical",
                }
            ],
        },
    ]
    handler.put(id="latch1", text=json.dumps(text))
    handler.edit(
        id="latch1",
        ops=[
            {"op": "set_current_state", "block": "hub", "state": "latched"},
            {"op": "set_envelope", "block": "hub", "envelope": "cyl:r0.007h0.03"},
        ],
    )
    handler.edit(
        id="latch1",
        ops=[
            {
                "op": "pin",
                "as": "latch1-b",
                "reason": "tighter fork",
                "ops": [
                    {
                        "op": "set_envelope",
                        "block": "fork",
                        "envelope": "box:w0.03d0.02h0.08",
                    }
                ],
            }
        ],
    )
    parent_id = _ref_id(store, "latch1")
    branch_id = _ref_id(store, "latch1-b")
    scenario = host_of(store).states.design_scenario(branch_id)
    assert scenario is not None and scenario.scenario_id == "prototype"
    # Inherited revision 1 (the parent's hub), then the branch's own fork
    # tightening -> 2; the parent stays at 1.
    assert host_of(store).history.current_revision(branch_id) == 2
    assert host_of(store).history.current_revision(parent_id) == 1
    hub_uid = host_of(store).designs.load(branch_id).blocks["hub"].uid
    assert hub_uid is not None
    assert host_of(store).states.current_state(branch_id, hub_uid) == "latched"
    (t,) = host_of(store).states.transitions_for(branch_id, hub_uid)
    assert t.driver_kind == "mechanical"
    # Independent per design: re-posing the branch leaves the parent alone.
    handler.edit(
        id="latch1-b",
        ops=[{"op": "set_current_state", "block": "hub", "state": "open"}],
    )
    assert host_of(store).states.current_state(parent_id, hub_uid) == "latched"


def test_pin_reports_what_broke(
    handler: SeHandler, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pin whose branch gains a validate ERROR its parent lacked answers
    ``infeasible`` with that rule; an error both sides share is not one the
    pin broke. The finding is injected — se's write-time op guards keep a
    real error from being authored through ops."""
    handler.put(id="caster1", text=_CASTER)
    real = SeHandler._validate_findings

    def findings(
        self: SeHandler, tree: SeTree, ref_id: int, load_cases: Any = None
    ) -> list[Any]:
        out = list(real(self, tree, ref_id, load_cases))
        out.append(ValidationIssue(rule="shared", subject="fork", detail="old"))
        if "axle" in tree.blocks:
            out.append(
                ValidationIssue(rule="axle_clash", subject="axle", detail="hits hub")
            )
        return out

    monkeypatch.setattr(SeHandler, "_validate_findings", findings)
    reply = _pin_axle(handler)
    assert "infeasible: axle: hits hub (constraint: axle_clash)" in reply
    assert "| validate_errors | 1 | 2 | 1 (+100.0%) |" in reply


def test_diff_joins_parent_and_branch_on_uid(handler: SeHandler) -> None:
    handler.put(id="caster1", text=_CASTER)
    handler.edit(
        id="caster1",
        ops=[
            {
                "op": "pin",
                "as": "caster1-b",
                "reason": "slimmer hub, plus an axle",
                "ops": [
                    {
                        "op": "set_envelope",
                        "block": "hub",
                        "envelope": "cyl:r0.006h0.03",
                    },
                    {"op": "add_block", "name": "axle", "parent": "fork"},
                ],
            }
        ],
    )
    body = handler.get(id="caster1-b", view="diff", args={"against": "caster1"}).body
    assert "'axle' added" in body
    assert "'hub': envelope: 'cyl:r0.008h0.03' -> 'cyl:r0.006h0.03'" in body
    assert "'fork'" not in body  # unchanged blocks are not listed
    assert "2 block(s) differ; 2 uid(s) shared" in body
    with pytest.raises(BadInput, match="against"):
        handler.get(id="caster1-b", view="diff")


def test_pin_refuses_an_existing_slug_and_needs_a_reason(handler: SeHandler) -> None:
    handler.put(id="caster1", text=_CASTER)
    handler.put(id="other", text=_CASTER)
    with pytest.raises(BadInput, match="never overwrites"):
        handler.edit(id="caster1", ops=[{"op": "pin", "as": "other", "reason": "x"}])
    with pytest.raises(BadInput, match="reason"):
        handler.edit(id="caster1", ops=[{"op": "pin", "as": "caster1-b"}])
