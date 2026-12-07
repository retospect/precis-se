"""The same history operations on SQL and documents, including a file store
which can load a snapshot only while it still has the named state.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import Any

import psycopg
import pytest
from mcp_dispatch_store import DirectoryStore, MemoryStore, RevisionConflict

from precis.design.history import Branch, Checkpoint, Revision
from precis_se import persist
from precis_se.design_documents import DocumentHost, SeNamespace
from precis_se.host import Host, host_of
from tests._things import ThingStore
from tests.test_se_design_stores import _built, _comparable, _new

# These cases inspect SQL rows only on the SQL branch.
TABLE_BACKENDS = [
    "memory",
    "directory",
    pytest.param("sql", marks=[pytest.mark.db, pytest.mark.sql_designs]),
]


@pytest.fixture(
    params=["memory", "directory", pytest.param("sql", marks=pytest.mark.db)]
)
def backend(
    request: pytest.FixtureRequest,
) -> tuple[Host, ThingStore | None]:
    if request.param == "sql":
        request.getfixturevalue("sql_adapter")
        return host_of(request.getfixturevalue("store")), None
    documents = (
        MemoryStore()
        if request.param == "memory"
        else DirectoryStore(request.getfixturevalue("tmp_path"))
    )
    things = ThingStore(documents)
    return DocumentHost(things), things


def _save(
    host: Host, ref: int, name: str, *, turn: str | None = None
) -> tuple[int, dict[str, Any]]:
    ops = [{"op": "add_block", "name": name}]
    with host.designs.mutation(ref) as tx:
        host.designs.save(ref_id=ref, tree=_built(ops), card_text=name, tx=tx)
        rev = host.history.record_save(ref, ops=ops, turn=turn, tx=tx)
        assert host.history.revision(ref, rev, tx=tx).turn == turn
        tree = persist.tree_to_json(host.designs.load(ref, tx=tx))
        assert host.history.load_checkpoint(ref, f"rev-{rev}", tx=tx).payload == tree
    return rev, tree


def _saves(host: Host, earlier: bool):
    ref = _new(host.designs, "wheel")
    h = host.history
    assert h.list_revisions(ref) == [] and h.revision(ref, 1) is None
    first, before = _save(host, ref, "rim", turn="chat")
    assert h.load_checkpoint(ref, "rev-1").payload == before
    h.mint_envelope_revision(ref, reason="clearance")
    checkpoint = h.checkpoint(
        ref, label="  baseline ", reason="review", headline={"n": 1}, set_by="tester"
    )
    assert isinstance(checkpoint, Checkpoint)
    assert (
        checkpoint.ref_id,
        checkpoint.label,
        checkpoint.envelope_revision,
        checkpoint.payload,
    ) == (ref, "baseline", 1, before)
    assert (checkpoint.reason, checkpoint.headline, checkpoint.set_by) == (
        "review",
        {"n": 1},
        "tester",
    )
    second, after = _save(host, ref, "hub")
    assert (first, second) == (1, 2)
    assert [cp.label for cp in h.list_checkpoints(ref)] == [
        "rev-2",
        "baseline",
        "rev-1",
    ]
    for label in ("rev-1", "baseline"):
        found = h.load_checkpoint(ref, label)
        if earlier:
            assert found.payload == before
        else:
            assert found is None
    replaced = h.checkpoint(ref, label="baseline", headline={"n": 2})
    assert replaced.id == checkpoint.id
    assert replaced == h.load_checkpoint(ref, "baseline")
    assert replaced.payload == after
    revisions = h.list_revisions(ref)
    assert all(isinstance(r, Revision) for r in revisions)
    assert [r.rev for r in revisions] == [1, 2]
    assert [h.revision(ref, i) for i in (1, 2, 3)] == [*revisions, None]
    menu = h.list_checkpoints(ref)
    assert [(cp.label, cp.envelope_revision, cp.headline) for cp in menu] == [
        ("baseline", 1, {"n": 2}),
        ("rev-2", 1, {"rev": 2, "blocks": 1}),
        ("rev-1", 0, {"rev": 1, "blocks": 1}),
    ]
    assert [(r.ops, r.turn) for r in revisions] == [
        ([{"op": "add_block", "name": "rim"}], "chat"),
        ([{"op": "add_block", "name": "hub"}], None),
    ]
    assert all(cp.payload == {} and cp.created_at for cp in menu)
    assert replaced == replace(menu[0], payload=after)
    assert [r.checkpoint_id for r in revisions] == [menu[2].id, menu[1].id]
    host.designs.set_header(ref, title="renamed", meta={})
    for label, payload in (("rev-1", before), ("rev-2", after), ("baseline", after)):
        found = h.load_checkpoint(ref, label)
        if earlier:
            assert found.payload == payload
        else:
            assert found is None
    assert h.list_checkpoints(ref) == menu
    assert h.load_checkpoint(ref, "no such label") is None
    with pytest.raises(ValueError, match="non-empty label"):
        h.checkpoint(ref, label="  ")
    return (
        [_comparable(before), _comparable(after)],
        [
            {
                k: v
                for k, v in asdict(r).items()
                if k not in {"checkpoint_id", "created_at", "state"}
            }
            for r in revisions
        ],
        [
            {
                k: v
                for k, v in asdict(cp).items()
                if k not in {"id", "ref_id", "created_at"}
            }
            for cp in menu
        ],
    )


def test_saves_and_checkpoints(backend):
    host, documents = backend
    _saves(host, earlier=documents is None or documents.history)


@pytest.mark.usefixtures("sql_adapter")
def test_sql_and_documents_give_the_same_history(store):
    assert _saves(host_of(store), True) == _saves(
        DocumentHost(ThingStore(MemoryStore())), True
    )


def test_envelope_and_branches(backend):
    host, documents = backend
    h = host.history
    parent, child, other = [
        _new(host.designs, name) for name in ("wheel", "rim", "hub")
    ]
    assert h.current_revision(parent) == 0
    assert h.revision_log(parent) == []
    assert h.get_branch(child) is None
    assert (
        h.mint_envelope_revision(parent, block_uid=37, reason="fit", set_by="author")
        == 1
    )
    assert h.mint_envelope_revision(parent) == 2
    log = h.revision_log(parent)
    assert [(r["revision"], r["reason"], r["block_uid"], r["set_by"]) for r in log] == [
        (1, "fit", 37, "author"),
        (2, None, None, None),
    ]
    assert all(r["created_at"] for r in log)
    _save(host, parent, "base")
    h.checkpoint(parent, label="before")
    with host.designs.mutation(child) as tx:
        counts = h.copy_core_rows(parent, child, tx=tx)
        assert counts == dict(
            design_scenario_link=0,
            design_load_case_exemptions=0,
            design_envelope_revisions=2,
            design_states=0,
            design_transitions=0,
            design_block_state=0,
        )
        assert h.current_revision(child, tx=tx) == 2
        branch = h.record_branch(
            child, parent_ref_id=parent, reason="  widen ", set_by="author", tx=tx
        )
        assert isinstance(branch, Branch)
        assert h.list_branches(parent_ref_id=parent, tx=tx) == [branch]
    assert branch == h.get_branch(child)
    assert (
        branch.ref_id,
        branch.parent_ref_id,
        branch.reason,
        branch.envelope_revision,
        branch.set_by,
    ) == (child, parent, "widen", 2, "author")
    with pytest.raises(psycopg.errors.UniqueViolation):
        h.copy_core_rows(parent, child)
    assert h.list_checkpoints(child) == h.list_revisions(child) == []
    assert [{**r, "created_at": None} for r in h.revision_log(child)] == [
        {**r, "created_at": None} for r in log
    ]
    assert h.mint_envelope_revision(child) == 3 and h.current_revision(parent) == 2
    second = h.record_branch(
        other,
        reason="try",
        parent_ref_id=child,
        parent_branch_id=branch.id,
        envelope_revision=1,
    )
    updated = h.record_branch(
        child, reason="wider", parent_ref_id=parent, headline={"n": 2}
    )
    assert updated == replace(branch, reason="wider", headline={"n": 2}, set_by=None)
    assert (second.parent_branch_id, second.envelope_revision) == (branch.id, 1)
    assert h.list_branches() == [second, updated]
    assert h.list_branches(parent_ref_id=parent) == [updated]
    assert h.list_branches(parent_ref_id=other) == []
    with pytest.raises(ValueError, match="one-line reason"):
        h.record_branch(child, reason=" ")
    with pytest.raises(ValueError, match="two different designs"):
        h.copy_core_rows(parent, parent)


@pytest.mark.parametrize("backend", TABLE_BACKENDS, indirect=True)
def test_a_repeated_revision_refuses_the_whole_save(backend):
    host, documents = backend
    ref = _new(host.designs, "wheel")
    _save(host, ref, "rim")
    _save(host, ref, "hub")
    # Leave a gap. The next revision is count + 1, which is already taken.
    if documents is None:
        with host.designs.mutation(ref) as tx:
            tx.execute(
                "DELETE FROM design_revisions WHERE ref_id = %s AND rev = 1", (ref,)
            )
        conflict = psycopg.errors.UniqueViolation
    else:
        name = "designs/wheel/revisions/1.json"
        documents.delete(name, expect=documents.revision(name))
        conflict = RevisionConflict
    with pytest.raises(conflict), host.designs.mutation(ref) as tx:
        host.designs.set_header(ref, title="loser", meta={}, tx=tx)
        host.history.mint_envelope_revision(ref, tx=tx)
        host.history.record_save(ref, ops=[], tx=tx)
    assert host.designs.header(ref)[0] == "Wheel"
    assert host.history.current_revision(ref) == 0
    assert [r.rev for r in host.history.list_revisions(ref)] == [2]
    assert host.history.revision(ref, 2).ops == [{"op": "add_block", "name": "hub"}]


def test_document_snapshot_names_the_state_in_the_same_apply(monkeypatch):
    docs = MemoryStore()
    host = DocumentHost(
        ThingStore(docs, SeNamespace("project/designs")), prefix="project/designs"
    )
    ref = _new(host.designs, "wheel")
    units = []
    apply = docs.apply

    def capture(changes):
        unit = list(changes)
        units.append(unit)
        return apply(unit)

    monkeypatch.setattr(docs, "apply", capture)
    with host.designs.mutation(ref) as tx:
        host.designs.save(
            ref_id=ref,
            tree=_built([{"op": "add_block", "name": "rim"}]),
            card_text="wheel",
            tx=tx,
        )
        host.history.mint_envelope_revision(ref, tx=tx)
        host.history.record_save(ref, ops=[], tx=tx)
        host.history.checkpoint(ref, label="good", tx=tx)
        assert host.history.list_checkpoints(ref) == []
    unit = units[-1]
    folder = "project/designs/wheel/"
    assert [step.name.removeprefix(folder) for step in unit] == [
        "design.json",
        "revisions/1.json",
        "history.json",
    ]
    assert unit[1].expect is None
    row = docs.read_json(folder + "revisions/1.json")
    assert set(row) == {
        "format",
        "rev",
        "ops",
        "turn",
        "created_at",
        "state",
        "headline",
        "envelope_revision",
    }
    history = docs.read_json(folder + "history.json")
    checkpoint = history["checkpoints"]["good"]
    assert set(checkpoint) == {
        "id",
        "state",
        "envelope_revision",
        "headline",
        "reason",
        "set_by",
        "created_at",
    }
    assert (checkpoint["id"], history["next_checkpoint"]) == (-1, -2)
    assert row["state"] == checkpoint["state"] == docs.revision(folder + "design.json")
    assert host.history.revision(ref, 1).checkpoint_id == 1


def test_a_stale_history_write_is_refused():
    host = DocumentHost(ThingStore(MemoryStore()))
    ref = _new(host.designs, "wheel")
    with pytest.raises(RevisionConflict), host.designs.mutation(ref) as tx:
        host.history.mint_envelope_revision(ref, tx=tx)
        host.history.checkpoint(ref, label="winner")
    assert host.history.current_revision(ref) == 0
    assert [cp.label for cp in host.history.list_checkpoints(ref)] == ["winner"]


@pytest.mark.parametrize("files", [False, True])
def test_copy_preserves_an_opaque_states_document(tmp_path, files):
    docs = DirectoryStore(tmp_path) if files else MemoryStore()
    host = DocumentHost(ThingStore(docs))
    parent, child = [_new(host.designs, slug) for slug in ("wheel", "rim")]
    state = ["unknown format", {"anything": None}]
    revision = docs.write_json("designs/wheel/states.json", state, expect=None)
    with host.designs.mutation(child) as tx:
        host.history.copy_core_rows(parent, child, tx=tx)
        assert docs.revision("designs/rim/states.json") is None
    assert docs.read_json("designs/rim/states.json") == state
    assert docs.revision("designs/rim/states.json") == revision


def test_reusing_a_slug_starts_a_new_history(backend):
    host, documents = backend
    old = _new(host.designs, "wheel")
    _, before = _save(host, old, "rim")
    child = _new(host.designs, "child")
    branch = host.history.record_branch(child, reason="variant", parent_ref_id=old)
    host.designs.retire(old)
    # Retirement changes the document revision but preserves its owner.
    assert host.history.get_branch(child) == branch
    new = _new(host.designs, "wheel")
    assert _save(host, new, "hub")[0] == 1
    assert host.history.list_branches(parent_ref_id=new) == []
    if documents is None:
        assert host.history.get_branch(child) == branch
        assert host.history.list_branches(parent_ref_id=old) == [branch]
        assert host.history.load_checkpoint(old, "rev-1").payload == before
    else:
        assert host.history.get_branch(child) == replace(branch, parent_ref_id=None)
        assert host.history.list_branches(parent_ref_id=old) == []
        assert host.history.load_checkpoint(old, "rev-1") is None

    other = _new(host.designs, "other")
    newer = host.history.record_branch(
        other, reason="another variant", parent_ref_id=new
    )
    assert host.history.get_branch(other).parent_ref_id == new
    assert host.history.list_branches(parent_ref_id=new) == [newer]
    if documents is not None:
        row = documents.read_json("designs/other/history.json")["branch"]
        path = "designs/wheel/design.json"
        assert row["parent"] == {"path": path, "revision": documents.revision(path)}
        assert not row.keys() & {
            "parent_ref_id",
            "parent_branch_id",
            "parent_slug",
            "parent_generation",
            "id",
        }


def test_a_header_edit_after_recording_in_the_same_unit_names_the_published_state(
    backend,
):
    host, documents = backend
    ref = _new(host.designs, "wheel")
    with host.designs.mutation(ref) as tx:
        host.designs.save(
            ref_id=ref,
            tree=_built([{"op": "add_block", "name": "rim"}]),
            card_text="wheel",
            tx=tx,
        )
        host.history.record_save(ref, ops=[], tx=tx)
        named = host.history.checkpoint(ref, label="good", tx=tx)
        host.designs.set_header(ref, title="Wheel assembly", meta={}, tx=tx)
        assert host.history.load_checkpoint(ref, "good", tx=tx) == named
    assert host.history.load_checkpoint(ref, "good") == named
    assert host.history.load_checkpoint(ref, "rev-1").payload == named.payload


def test_a_unit_with_two_different_unpublished_trees_leaves_no_dangling_snapshot():
    docs = MemoryStore()
    host = DocumentHost(ThingStore(docs))
    ref = _new(host.designs, "wheel")
    with (
        pytest.raises(ValueError, match="needs a stored state"),
        host.designs.mutation(ref) as tx,
    ):
        for name in ("rim", "hub"):
            host.designs.save(
                ref_id=ref,
                tree=_built([{"op": "add_block", "name": name}]),
                card_text=name,
                tx=tx,
            )
            host.history.record_save(ref, ops=[], tx=tx)
    assert host.history.list_revisions(ref) == []
    assert host.designs.load(ref).blocks == {}


def test_reading_absent_history_and_refusing_a_missing_parent(backend):
    host, _ = backend
    ref = _new(host.designs, "wheel")
    missing = ref + 1000000
    h = host.history
    assert h.current_revision(missing) == 0
    assert (
        h.list_checkpoints(missing)
        == h.list_revisions(missing)
        == h.revision_log(missing)
        == []
    )
    assert h.revision(ref, -1) is None
    assert h.get_branch(missing) is None
    assert h.load_checkpoint(missing, "rev-1") is None
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        h.record_branch(ref, reason="try", parent_ref_id=missing)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        h.record_branch(ref, reason="try", parent_branch_id=missing)
    root = h.record_branch(ref, reason="start")
    assert root.parent_ref_id is root.parent_branch_id is None
    assert root.envelope_revision == 0
    assert h.list_branches() == [root]


def test_document_snapshot_labels_are_reserved_for_recorded_saves():
    from precis.errors import BadInput

    host = DocumentHost(ThingStore(MemoryStore()))
    ref = _new(host.designs, "wheel")
    with pytest.raises(BadInput, match="reserved"):
        host.history.checkpoint(ref, label="rev-1")
    assert host.history.list_checkpoints(ref) == []


def test_checkpoint_order_when_the_clock_stands_still():
    from datetime import UTC, datetime

    docs = MemoryStore()
    host = DocumentHost(ThingStore(docs), now=lambda: datetime(2026, 1, 1, tzinfo=UTC))
    ref = _new(host.designs, "wheel")
    host.history.checkpoint(ref, label="first")
    _save(host, ref, "rim")
    host.history.checkpoint(ref, label="second")
    _save(host, ref, "hub")
    host.history.checkpoint(ref, label="first")
    assert [cp.label for cp in host.history.list_checkpoints(ref)] == [
        "first",
        "rev-2",
        "second",
        "rev-1",
    ]
