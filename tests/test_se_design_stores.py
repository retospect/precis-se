"""The two stores of designs keep the same tree.

``precis_se.persist`` keeps a design as rows of the ``se_*`` tables,
``precis_se.design_documents`` as one JSON document. Both are the
``designs`` need of a host (``precis_se.host.Designs``), and every test
with the ``designs`` fixture runs on both: the document store without a
database, in memory and as files in a directory, and the SQL store with a
database. The tests that take ``store`` put the same saves into both and
compare what each gives back.

The memory store in ``tests/_documents.py`` logs changes so that the tests
can see which documents a design operation writes.
"""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import psycopg
import pytest
from mcp_dispatch_store import DirectoryStore, RevisionConflict

from precis.errors import BadInput, Conflict, NotFound
from precis_se import persist
from precis_se.design_documents import (
    STRUCTURE_STAYS,
    DocumentDesigns,
    DocumentHost,
    SeNamespace,
)
from precis_se.host import Host, NotSetUp, host_of
from precis_se.ops import SeTree, apply_ops
from tests._documents import LoggingStore
from tests._things import ThingStore
from tests.test_design_revisions import _CASTER_OPS
from tests.test_se_block_uid import _ALL_REFS
from tests.test_se_ops_export import _CART

#: A strand on a helix with two domains, and the optical context: the
#: parts of a tree the other samples do not have.
_HAIRPIN: list[dict[str, Any]] = [
    {"op": "add_block", "name": "stem"},
    {
        "op": "declare_helix",
        "block": "stem",
        "n_units": 4,
        "lattice": "honeycomb",
        "row": 0,
        "col": 0,
        "min_bend_radius": "12 nm",
        "min_gap": "0.6 nm",
    },
    {"op": "add_block", "name": "hp"},
    {"op": "declare_strand", "block": "hp", "sequence": "GGGGAAAACCCC"},
    {
        "op": "add_domain",
        "strand": "hp",
        "helix": "stem",
        "start": 0,
        "end": 4,
        "forward": True,
        "geometry": "WC",
    },
    {
        "op": "add_domain",
        "strand": "hp",
        "helix": "stem",
        "start": 0,
        "end": 4,
        "forward": False,
        "loop_before_nt": 4,
        "overrides": {"2": "W-W-cis"},
    },
    {"op": "set_optics", "medium_index": 1.33},
]

#: A tree no save keeps as it is: a connect and a BOM line whose ends are
#: named in the other order, a note without a time, two strands whose
#: domains are told strand by strand. :func:`_sample` adds what no list of
#: ops leaves in a tree.
_UNSORTED: list[dict[str, Any]] = [
    {"op": "add_block", "name": "zeta", "pose": "[1 2 3] m"},
    {"op": "add_block", "name": "mid", "parent": "zeta"},
    {"op": "add_block", "name": "alpha"},
    {
        "op": "add_port",
        "block": "zeta",
        "name": "p",
        "roles": ["shaft"],
        "pose": "[0 0 1] m",
    },
    {"op": "add_port", "block": "alpha", "name": "q", "roles": ["bore"]},
    {"op": "connect", "a": "zeta.p", "b": "alpha.q"},
    {
        "op": "add_bom",
        "a": "zeta.p",
        "b": "alpha.q",
        "item_kind": "component",
        "item": "pin-3",
        "qty": 2,
    },
    {
        "op": "add_measure",
        "block": "zeta",
        "name": "len",
        "value": 3,
        "min": 2,
        "max": 4,
    },
    {"op": "add_note", "name": "n", "kind": "question", "text": "why"},
    {"op": "add_note", "name": "old", "kind": "question", "text": "since when"},
    {"op": "add_block", "name": "helix"},
    {
        "op": "declare_helix",
        "block": "helix",
        "n_units": 8,
        "lattice": "honeycomb",
        "row": 0,
        "col": 0,
    },
    {"op": "add_block", "name": "s2"},
    {"op": "declare_strand", "block": "s2", "sequence": "GGGGGGGG"},
    {"op": "add_block", "name": "s1"},
    {"op": "declare_strand", "block": "s1", "sequence": "CCCCCCCC"},
    *(
        {
            "op": "add_domain",
            "strand": strand,
            "helix": "helix",
            "start": start,
            "end": start + 4,
            "forward": strand == "s2",
        }
        for strand, start in (("s2", 0), ("s2", 4), ("s1", 4), ("s1", 0))
    ),
    {"op": "set_optics", "medium_index": 1},
]

#: The time of the one note of the samples that has a time when it is saved.
_LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)

SAMPLES: dict[str, list[dict[str, Any]]] = {
    "caster": _CASTER_OPS,
    "all-refs": json.loads(_ALL_REFS)["ops"],
    "cart": _CART,
    "hairpin": _HAIRPIN,
    "unsorted": _UNSORTED,
}

#: An edit of each sample: what a second save has to carry.
EDITS: dict[str, list[dict[str, Any]]] = {
    "caster": [
        {"op": "add_block", "name": "cap", "parent": "hub", "pose": "[0 0 0.02] m"}
    ],
    "all-refs": [{"op": "add_block", "name": "tyre", "parent": "wheel"}],
    "cart": [{"op": "add_block", "name": "handle", "parent": "cart"}],
    "hairpin": [{"op": "add_block", "name": "tail"}],
    "unsorted": [{"op": "add_block", "name": "omega", "parent": "mid"}],
}


def _documents_store() -> DocumentDesigns:
    return DocumentHost(ThingStore(LoggingStore())).designs


@pytest.fixture(
    params=["documents", "files", pytest.param("sql", marks=pytest.mark.db)]
)
def design_host(request: pytest.FixtureRequest) -> Host:
    """The design store under test: of documents in memory, of documents
    as files in a directory, or of precis-mcp."""
    if request.param == "documents":
        return DocumentHost(ThingStore(LoggingStore()))
    if request.param == "files":
        root = request.getfixturevalue("tmp_path")
        return DocumentHost(ThingStore(DirectoryStore(root)))
    request.getfixturevalue("sql_adapter")
    return host_of(request.getfixturevalue("store"))


@pytest.fixture
def designs(design_host: Host) -> Any:
    return design_host.designs


def _built(ops: list[dict[str, Any]]) -> SeTree:
    return apply_ops(SeTree(), copy.deepcopy(ops))


def _sample(sample: str) -> SeTree:
    tree = _built(SAMPLES[sample])
    if sample == "unsorted":
        # What no list of ops leaves in a tree and a caller that builds the
        # tree itself may hand in: the children before their parents, whole
        # numbers, empty containers, a key without a value, a note older
        # than the note before it.
        tree.blocks = dict(reversed(tree.blocks.items()))
        tree.blocks["zeta"].local_pose = [1, 2, 3]
        tree.blocks["zeta"].ports["p"].pose = [0, 0, 1]
        tree.measures[0] = replace(tree.measures[0], value=3, provenance={})
        tree.bom[0] = replace(tree.bom[0], qty=2)
        tree.domains[0] = replace(tree.domains[0], overrides={}, loop_curve=[])
        tree.optics = {"medium_index": 1, "excitation_nm": None}
        tree.notes[1] = replace(tree.notes[1], created_at=_LONG_AGO)
    return tree


def _new(designs: Any, slug: str) -> int:
    record = designs.create(slug=slug, title=slug.title(), meta={"description": slug})
    return int(record.id)


def _saved(designs: Any, slug: str, ops: list[dict[str, Any]] | None = None) -> int:
    """A new design ``slug`` with a first save: of the tree of ``ops``, or
    of the sample of that name."""
    ref_id = _new(designs, slug)
    tree = _built(ops) if ops is not None else _sample(slug)
    designs.save(ref_id=ref_id, tree=tree, card_text=f"card of {slug}")
    return ref_id


def _json(tree: SeTree) -> dict[str, Any]:
    return persist.tree_to_json(tree)


def _uids(tree: SeTree) -> dict[str, int | None]:
    return {name: node.uid for name, node in tree.blocks.items()}


def _comparable(payload: dict[str, Any]) -> dict[str, Any]:
    """A tree as JSON without what two stores cannot agree on: the uid
    numbers (each store mints its own; the order they were given in stays)
    and the moment a store stamped a note (that it did stays)."""
    out = copy.deepcopy(payload)
    order = {
        uid: position
        for position, uid in enumerate(
            sorted({b["uid"] for b in out["blocks"] if b.get("uid") is not None})
        )
    }
    for block in out["blocks"]:
        block["uid"] = order.get(block.get("uid"))
    for note in out["notes"]:
        at = note["created_at"]
        if at is not None:
            long_ago = datetime.fromisoformat(at) == _LONG_AGO
            note["created_at"] = "long ago" if long_ago else "stamped"
    return out


def _assert_same(one: dict[str, Any], other: dict[str, Any]) -> None:
    """The same tree, and the same text: ``2`` and ``2.0`` are equal and are
    not the same JSON."""
    one, other = _comparable(one), _comparable(other)
    assert one == other
    assert json.dumps(one, sort_keys=True) == json.dumps(other, sort_keys=True)


# ── a save and a load ────────────────────────────────────────────────────


@pytest.mark.parametrize("sample", sorted(SAMPLES))
def test_a_load_gives_the_form_a_save_keeps(designs: Any, sample: str) -> None:
    """``persist.saved_json`` says what a save keeps of a tree. Both stores
    give back exactly that: read through the JSON form once, as a load
    does."""
    tree = _sample(sample)
    ref_id = _new(designs, sample)
    designs.save(ref_id=ref_id, tree=tree, card_text="card")
    assert all(uid is not None for uid in _uids(tree).values())

    kept = persist.saved_json(tree, now=datetime(2026, 12, 5, tzinfo=UTC))
    want = _json(persist.tree_from_json(kept))
    _assert_same(_json(designs.load(ref_id)), want)
    assert _uids(designs.load(ref_id)) == _uids(tree)


@pytest.mark.parametrize("sample", sorted(SAMPLES))
def test_saving_what_was_loaded_changes_nothing(designs: Any, sample: str) -> None:
    ref_id = _saved(designs, sample)
    first = designs.load(ref_id)
    before = _json(first)
    designs.save(ref_id=ref_id, tree=first, card_text="card")
    assert _json(designs.load(ref_id)) == before


@pytest.mark.parametrize("sample", sorted(SAMPLES))
def test_an_edit_keeps_the_uids_and_mints_for_what_is_new(
    designs: Any, sample: str
) -> None:
    ref_id = _saved(designs, sample)
    tree = designs.load(ref_id)
    before = _uids(tree)
    added = EDITS[sample][0]["name"]
    apply_ops(tree, copy.deepcopy(EDITS[sample]))
    designs.save(ref_id=ref_id, tree=tree, card_text="card")

    after = _uids(designs.load(ref_id))
    assert {name: after[name] for name in before} == before
    assert after[added] is not None and after[added] not in before.values()
    assert len(set(after.values())) == len(after)


def test_a_block_removed_and_added_again_in_one_edit_is_a_new_block(
    designs: Any,
) -> None:
    """The stored block of that name is gone with the edit; the new one
    must not take its identity."""
    ref_id = _saved(designs, "caster", SAMPLES["caster"])
    tree = designs.load(ref_id)
    before = _uids(tree)
    apply_ops(
        tree,
        [
            {"op": "remove_block", "block": "hub"},
            {"op": "add_block", "name": "hub", "parent": "fork"},
        ],
    )
    designs.save(ref_id=ref_id, tree=tree, card_text="card")
    after = _uids(designs.load(ref_id))
    assert after["fork"] == before["fork"]
    assert after["hub"] not in before.values()


@pytest.mark.parametrize("sample", sorted(SAMPLES))
def test_a_tree_built_again_takes_the_uids_by_label(designs: Any, sample: str) -> None:
    """A ``put`` over a design builds the tree from nothing. A label is
    then all there is to know a block by, so the block keeps the uid of
    the stored block with its label."""
    ref_id = _saved(designs, sample)
    before = _uids(designs.load(ref_id))
    again = _sample(sample)
    assert set(_uids(again).values()) == {None}
    designs.save(ref_id=ref_id, tree=again, card_text="card")
    assert _uids(designs.load(ref_id)) == before


def test_a_save_keeps_one_form_of_a_tree(designs: Any) -> None:
    """What a save changes in a tree, said in full
    (``persist.saved_json``): the order, the ends, the time of a note,
    what counts as nothing, and which numbers are floats."""
    handed_in = _json(_sample("unsorted"))
    assert [b["name"] for b in handed_in["blocks"]][-2:] == ["mid", "zeta"]
    assert handed_in["connects"][0]["a_block"] == "zeta"
    assert handed_in["bom"][0]["a_block"] == "zeta"
    assert [(d["strand"], d["ord"]) for d in handed_in["domains"]] == [
        ("s2", 0),
        ("s2", 1),
        ("s1", 0),
        ("s1", 1),
    ]
    assert [n["name"] for n in handed_in["notes"]] == ["n", "old"]
    assert handed_in["notes"][0]["created_at"] is None

    kept = _json(designs.load(_saved(designs, "unsorted")))
    blocks = {b["name"]: b for b in kept["blocks"]}
    assert list(blocks) == ["s1", "s2", "helix", "alpha", "zeta", "mid"]
    (connect,), (line,), (measure,) = kept["connects"], kept["bom"], kept["measures"]
    assert (connect["a_block"], connect["a_port"]) == ("alpha", "q")
    assert (connect["b_block"], connect["b_port"]) == ("zeta", "p")
    assert (line["a_block"], line["a_port"]) == ("alpha", "q")
    assert (line["b_block"], line["b_port"]) == ("zeta", "p")
    assert [(d["strand"], d["ord"]) for d in kept["domains"]] == [
        ("s1", 0),
        ("s2", 0),
        ("s1", 1),
        ("s2", 1),
    ]
    old, new = kept["notes"]
    assert (old["name"], new["name"]) == ("old", "n")
    assert datetime.fromisoformat(old["created_at"]) == _LONG_AGO
    assert datetime.fromisoformat(new["created_at"]) > _LONG_AGO

    assert measure["provenance"] is None
    of_s2 = [d for d in kept["domains"] if d["strand"] == "s2"]
    assert [(d["overrides"], d["loop_curve"]) for d in of_s2] == [(None, None)] * 2
    assert kept["optics"] == {"medium_index": 1.0}
    numbers = [
        *blocks["zeta"]["local_pose"],
        *blocks["zeta"]["ports"]["p"]["pose"],
        measure["value"],
        line["qty"],
        kept["optics"]["medium_index"],
    ]
    assert numbers == [1.0, 2.0, 3.0, 0.0, 0.0, 1.0, 3.0, 2.0, 1.0]
    assert {type(number) for number in numbers} == {float}


def test_a_design_without_a_save_has_an_empty_tree(designs: Any) -> None:
    ref_id = _new(designs, "bare")
    tree = designs.load(ref_id)
    assert tree.blocks == {} and tree.connects == []
    assert tree.from_persistence
    assert designs.block_uids(ref_id) == {}


# ── the same saves into both stores ──────────────────────────────────────


@pytest.mark.parametrize("sample", sorted(SAMPLES))
@pytest.mark.usefixtures("sql_adapter")
def test_the_two_stores_keep_the_same_tree(store: Any, sample: str) -> None:
    """A save, a load, an edit and a save again, into the rows and into a
    document. What each store gives back is the same tree."""
    stores = {"sql": host_of(store).designs, "documents": _documents_store()}
    kept: dict[str, list[dict[str, Any]]] = {}
    for name, designs in stores.items():
        ref_id = _saved(designs, sample)
        first = _json(designs.load(ref_id))
        tree = designs.load(ref_id)
        apply_ops(tree, copy.deepcopy(EDITS[sample]))
        designs.save(ref_id=ref_id, tree=tree, card_text="card")
        kept[name] = [first, _json(designs.load(ref_id))]
    for of_rows, of_documents in zip(kept["sql"], kept["documents"], strict=True):
        _assert_same(of_documents, of_rows)


@pytest.mark.usefixtures("sql_adapter")
def test_the_two_stores_name_the_same_provenance(store: Any) -> None:
    rows = {}
    for name, designs in (
        ("sql", host_of(store).designs),
        ("documents", _documents_store()),
    ):
        ref_id = _saved(designs, "cart", SAMPLES["cart"])
        rows[name] = [
            [
                {**row, "ref_id": row["ref_id"] == ref_id}
                for row in designs.provenance(ref_id=ref_id, margin_only=margin_only)
            ]
            for margin_only in (False, True)
        ]
    assert rows["documents"] == rows["sql"]
    everything, margins = rows["documents"]
    assert [(row["block"], row["param"]) for row in margins] == [
        ("wheel", "measure:dia")
    ]
    assert ("cart", "envelope") in [(row["block"], row["param"]) for row in everything]


# ── the record of a design ───────────────────────────────────────────────


def test_a_design_is_found_by_slug_and_by_id(designs: Any) -> None:
    ref_id = _new(designs, "box-3")
    for key in ("box-3", ref_id):
        found = designs.find(key)
        assert (found.id, found.slug, found.title) == (ref_id, "box-3", "Box-3")
        assert found.meta == {"description": "box-3"}
        assert found.retired_at is None
    assert designs.find("no-such-design") is None
    assert designs.find(ref_id + 1000) is None
    assert designs.slug_of(ref_id) == "box-3"
    assert designs.slug_of(ref_id + 1000) is None


def test_the_newest_designs_come_first(designs: Any) -> None:
    ids = [_new(designs, slug) for slug in ("one", "two", "three")]
    mine = [r.slug for r in designs.newest(limit=50) if r.id in ids]
    assert mine == ["three", "two", "one"]
    newest = designs.newest(limit=1)
    assert [r.slug for r in newest] == ["three"]
    assert [r.slug for r in designs.newest(limit=1, offset=1)] == ["two"]


def test_the_title_and_the_meta_of_a_design(designs: Any) -> None:
    ref_id = _new(designs, "box")
    assert designs.header(ref_id) == ("Box", {"description": "box"})
    designs.stamp_meta(ref_id, {"version": 2})
    designs.merge_meta(ref_id, {"prefunits": {"length": "mm"}})
    assert designs.header(ref_id) == (
        "Box",
        {"description": "box", "version": 2, "prefunits": {"length": "mm"}},
    )
    designs.set_header(ref_id, title="A box", meta={"description": "new"})
    assert designs.header(ref_id) == ("A box", {"description": "new"})
    found = designs.find(ref_id)
    assert (found.title, found.meta) == ("A box", {"description": "new"})
    assert designs.header(ref_id + 1000) is None


def test_the_list_of_designs_counts_the_blocks(designs: Any) -> None:
    caster = _saved(designs, "caster", SAMPLES["caster"])
    bare = _new(designs, "bare")
    rows = {
        row["ref_id"]: row
        for row in designs.overview(limit=50)
        if row["ref_id"] in (caster, bare)
    }
    assert list(rows) == [bare, caster]
    assert (rows[caster]["slug"], rows[caster]["n_blocks"]) == ("caster", 2)
    assert (rows[bare]["title"], rows[bare]["n_blocks"]) == ("Bare", 0)
    assert rows[caster]["updated_at"] is not None
    assert designs.block_uids(caster) == _uids(designs.load(caster))


def test_a_retired_design_is_absent_and_has_no_blocks(designs: Any) -> None:
    ref_id = _saved(designs, "caster", SAMPLES["caster"])
    assert designs.retire(ref_id) == (2, [], {})

    assert designs.find("caster") is None and designs.find(ref_id) is None
    retired = designs.find(ref_id, include_retired=True)
    assert retired.slug == "caster" and retired.retired_at is not None
    assert designs.find("caster", include_retired=True).id == ref_id
    assert ref_id not in [r.id for r in designs.newest(limit=50)]
    assert ref_id not in [row["ref_id"] for row in designs.overview(limit=50)]
    assert designs.load(ref_id).blocks == {}
    assert designs.block_uids(ref_id) == {}
    assert designs.slug_of(ref_id) == "caster"
    assert designs.provenance(ref_id=ref_id) == []
    assert designs.header(ref_id) == ("Caster", {"description": "caster"})
    with pytest.raises(NotFound, match="not found"):
        designs.retire(ref_id)


def test_a_slug_is_free_again_when_its_design_is_retired(designs: Any) -> None:
    first = _saved(designs, "caster", SAMPLES["caster"])
    with pytest.raises(Conflict, match="held by a live se"):
        _new(designs, "caster")
    designs.retire(first)

    second = _new(designs, "caster")
    assert second != first
    assert designs.find("caster").id == second
    assert designs.find("caster", include_retired=True).id == second
    assert designs.find(first) is None
    old = designs.find(first, include_retired=True)
    if isinstance(designs, DocumentDesigns):
        assert old is None
    else:
        assert (old.id, old.slug) == (first, None) and old.retired_at is not None
    assert (designs.slug_of(first), designs.slug_of(second)) == (None, "caster")
    assert designs.load(second).blocks == {}

    # And once more with a third owner of the same slug.
    designs.retire(second)
    third = _saved(designs, "caster", SAMPLES["caster"])
    assert set(designs.load(third).blocks) == {"fork", "hub"}
    for retired in (first, second):
        found = designs.find(retired, include_retired=True)
        if isinstance(designs, DocumentDesigns):
            assert found is None
        else:
            assert found.id == retired
    mine = [r.id for r in designs.newest(limit=50) if r.slug == "caster"]
    assert mine == [third]


def test_a_design_that_is_not_there(designs: Any) -> None:
    """What each operation answers for an id no design has. The writes of
    the title and the meta do nothing, as an UPDATE of no row does; a save
    and a retire refuse."""
    nothing = _new(designs, "last") + 1000
    assert designs.find(nothing) is None
    assert designs.header(nothing) is None
    assert designs.slug_of(nothing) is None
    assert designs.block_uids(nothing) == {}
    assert designs.load(nothing).blocks == {}
    assert designs.provenance(ref_id=nothing) == []
    designs.stamp_meta(nothing, {"k": 1})
    designs.merge_meta(nothing, {"k": 1})
    designs.set_header(nothing, title="T", meta={})
    with designs.mutation(nothing) as tx:
        assert designs.load(nothing, tx=tx).blocks == {}
        assert designs.header(nothing, tx=tx) is None
        designs.merge_meta(nothing, {"k": 1}, tx=tx)
    assert designs.find(nothing) is None and designs.header(nothing) is None
    with pytest.raises(NotFound):
        designs.retire(nothing)
    with pytest.raises((NotFound, psycopg.errors.ForeignKeyViolation)):
        designs.save(ref_id=nothing, tree=_sample("caster"), card_text="card")


# ── a unit of work on one design ─────────────────────────────────────────


def test_creation_publishes_tree_history_and_states_together(design_host):
    designs = design_host.designs
    with designs.creation(slug="box", title="Box", meta={}) as (tx, ref):
        assert designs.find("box", tx=tx).id == ref.id
        assert designs.find(ref.id, tx=tx).slug == "box"
        designs.set_header(ref.id, title="Box", meta={"version": 1}, tx=tx)
        designs.merge_meta(ref.id, {"review": True}, tx=tx)
        designs.stamp_meta(ref.id, {"version": 2}, tx=tx)
        assert designs.header(ref.id, tx=tx) == ("Box", {"version": 2, "review": True})
        tree = _built([{"op": "add_block", "name": "lid"}])
        designs.save(ref_id=ref.id, tree=tree, card_text="lid", tx=tx)
        assert designs.load(ref.id, tx=tx).blocks["lid"].uid == tree.blocks["lid"].uid
        design_host.states.set_design_scenario(ref.id, "prototype", tx=tx)
        design_host.history.record_save(ref.id, ops=[], tx=tx)
        if isinstance(design_host, DocumentHost):
            assert ref.id == -1
            # The uids of the new block were taken in a write of their own.
            assert design_host.documents().names() == ["designs/index.json"]
            assert design_host.documents().thing("box") is None
    number = designs.find("box").id
    assert number > 0
    snapshot = design_host.history.load_checkpoint(number, "rev-1")
    assert snapshot.payload["blocks"][0]["name"] == "lid"
    assert design_host.states.design_scenario(number).scenario_id == "prototype"
    if isinstance(design_host, DocumentHost):
        backend = design_host.documents()._documents
        if isinstance(backend, LoggingStore):
            # One write of the index for the uids, then the design as one unit.
            assert backend.apply_calls == 2
            names = [name for op, name in backend.log if op == "write"]
            assert names[0:2] == ["designs/index.json", "designs/box/design.json"]
            assert names[-1] == "designs/box/history.json"
            assert {"designs/box/states.json", "designs/box/revisions/1.json"} <= set(
                names
            )


def test_failed_creation_leaves_nothing(design_host):
    designs = design_host.designs
    tree = _built(
        [
            {"op": "add_block", "name": "lid"},
            {"op": "set_pose", "block": "lid", "pose": "[0 0 1] m"},
        ]
    )
    frames = tree.op_frames.copy()
    with pytest.raises(ValueError, match="abort"):
        with designs.creation(slug="box", title="Box", meta={}) as (tx, ref):
            designs.save(
                ref_id=ref.id,
                tree=tree,
                card_text="lid",
                tx=tx,
            )
            design_host.history.record_save(ref.id, ops=[], tx=tx)
            raise ValueError("abort")
    assert designs.find("box", include_retired=True) is None
    if isinstance(design_host, DocumentHost):
        # Only the uids taken for the block are spent; no block has them.
        assert design_host.documents().names() == ["designs/index.json"]
        assert design_host.documents().thing("box") is None
        assert tree.blocks["lid"].uid is None
        assert tree.op_frames == frames


def test_reference_names_the_design_revision(design_host):
    designs = design_host.designs
    number = _new(designs, "box")
    path = "designs/box/design.json"
    revision = (
        design_host.documents().revision(path)
        if isinstance(design_host, DocumentHost)
        else None
    )
    assert designs.reference(number) == {"path": path, "revision": revision}
    with pytest.raises(NotFound):
        designs.reference(number + 1000)


@pytest.mark.parametrize("files", [False, True], ids=["memory", "directory"])
def test_creation_reuses_paths_without_inheriting_retired_history(files, tmp_path):
    backend = DirectoryStore(tmp_path) if files else LoggingStore()
    docs = ThingStore(backend, SeNamespace("project/designs"))
    host = DocumentHost(docs, prefix="project/designs")
    designs = host.designs
    number = _new(designs, "box")
    path = "project/designs/box/design.json"
    assert designs.reference(number) == {"path": path, "revision": docs.revision(path)}
    with pytest.raises(Conflict, match="held by a live"):
        with designs.creation(slug="box", title="Other", meta={}):
            pytest.fail("creation admitted a live slug")
    host.history.record_save(number, ops=[{"old": True}])
    host.states.set_design_scenario(number, "prototype")
    designs.retire(number)
    archive = "project/designs/by-id/retired-" + docs.read_json(path)["identity"]
    if isinstance(backend, LoggingStore):
        before = backend.apply_calls
    with designs.creation(slug="box", title="New", meta={}) as (tx, ref):
        assert host.states.design_scenario(ref.id, tx=tx) is None
        assert host.history.list_revisions(ref.id, tx=tx) == []
        assert host.history.record_save(ref.id, ops=[{"new": True}], tx=tx) == 1
        host.states.set_design_scenario(ref.id, "small_batch", tx=tx)
    if isinstance(backend, LoggingStore):
        assert backend.apply_calls == before + 1
    assert docs.read_json(archive + ".json")["slug_was"] == "box"
    assert docs.read_json(archive + "/revisions/1.json")["ops"] == [{"old": True}]
    assert docs.read_json(archive + "/states.json")["scenario"]["id"] == "prototype"
    new = designs.find("box")
    assert new.id != number
    assert host.history.revision(new.id, 1).ops == [{"new": True}]
    assert host.states.design_scenario(new.id).scenario_id == "small_batch"


@pytest.mark.parametrize("files", [False, True], ids=["memory", "directory"])
def test_competing_creation_publishes_only_the_winner(files, tmp_path):
    docs = ThingStore(DirectoryStore(tmp_path) if files else LoggingStore())
    host = DocumentHost(docs)
    with pytest.raises(
        Conflict, match="slug 'box' was taken while this design was made"
    ):
        with host.designs.creation(slug="box", title="Lost", meta={}) as (tx, ref):
            host.history.record_save(ref.id, ops=[], tx=tx)
            host.states.set_design_scenario(ref.id, "prototype", tx=tx)
            winner = _new(DocumentHost(docs).designs, "box")
    assert docs.names() == ["designs/box/design.json"]
    assert host.designs.find("box").id == winner


def test_a_mutation_keeps_the_tree_and_the_meta_together(designs: Any) -> None:
    ref_id = _saved(designs, "caster", SAMPLES["caster"])
    with designs.mutation(ref_id) as tx:
        tree = designs.load(ref_id)
        apply_ops(tree, copy.deepcopy(EDITS["caster"]))
        designs.merge_meta(ref_id, {"flatpack": {"t": 3}}, tx=tx)
        assert designs.header(ref_id, tx=tx)[1]["flatpack"] == {"t": 3}
        designs.save(ref_id=ref_id, tree=tree, card_text="card", tx=tx)
        # What the unit wrote is read back inside it, uids and all.
        inside = designs.load(ref_id, tx=tx)
        assert set(inside.blocks) == {"fork", "hub", "cap"}
        assert inside.blocks["cap"].uid == tree.blocks["cap"].uid
    assert set(designs.load(ref_id).blocks) == {"fork", "hub", "cap"}
    assert designs.header(ref_id)[1]["flatpack"] == {"t": 3}


def test_a_mutation_that_fails_leaves_the_design_as_it_was(designs: Any) -> None:
    ref_id = _saved(designs, "caster", SAMPLES["caster"])
    before = (_json(designs.load(ref_id)), designs.header(ref_id))

    class Stop(Exception):
        pass

    with pytest.raises(Stop), designs.mutation(ref_id) as tx:
        tree = designs.load(ref_id)
        apply_ops(tree, copy.deepcopy(EDITS["caster"]))
        designs.merge_meta(ref_id, {"flatpack": {"t": 3}}, tx=tx)
        designs.save(ref_id=ref_id, tree=tree, card_text="card", tx=tx)
        raise Stop
    assert (_json(designs.load(ref_id)), designs.header(ref_id)) == before


# ── the document store alone ─────────────────────────────────────────────


def test_a_design_is_one_document_beside_the_index() -> None:
    documents = LoggingStore()
    designs = DocumentHost(ThingStore(documents)).designs
    ref_id = _new(designs, "caster")
    identity = documents.read_json("designs/caster/design.json")["identity"]
    assert len(identity) == 32 and documents.names() == ["designs/caster/design.json"]
    designs.save(
        ref_id=ref_id, tree=_built(SAMPLES["caster"]), card_text="card of caster"
    )
    assert documents.names() == [
        "designs/caster/design.json",
        "designs/caster/needs/1.json",
        "designs/caster/needs/2.json",
        "designs/caster/traces/op.json",
        "designs/index.json",
    ]

    index = documents.read("designs/index.json").json
    design = documents.read("designs/caster/design.json").json
    assert "id" not in design and design["identity"] == identity
    assert (design["format"], design["slug"], design["card"]) == (
        "se-design/2",
        "caster",
        "card of caster",
    )
    assert design["tree"]["format"] == persist.TREE_JSON_FORMAT
    uids = [block["uid"] for block in design["tree"]["blocks"]]
    assert index == {"format": "se-designs/2", "next_uid": max(uids) + 1}

    other = DocumentHost(
        ThingStore(documents, SeNamespace("library/parts")), prefix="library/parts"
    ).designs
    _new(other, "caster")
    assert "library/parts/caster/design.json" in documents.names("library/")


def test_a_mutation_writes_the_design_once() -> None:
    documents = LoggingStore()
    designs = DocumentHost(ThingStore(documents)).designs
    ref_id = _saved(designs, "caster", SAMPLES["caster"])
    del documents.log[:]
    with designs.mutation(ref_id) as tx:
        tree = designs.load(ref_id)
        designs.merge_meta(ref_id, {"k": 1}, tx=tx)
        designs.save(ref_id=ref_id, tree=tree, card_text="card", tx=tx)
        assert documents.log == []
    assert documents.log == [("write", "designs/caster/design.json")]

    del documents.log[:]
    with designs.mutation(ref_id):
        designs.load(ref_id)
    assert documents.log == []


def test_a_write_under_a_mutation_makes_it_fail_and_wins() -> None:
    """Documents have no lock. The unit of work that finds the design
    changed since it read it is the one that fails."""
    designs = _documents_store()
    ref_id = _saved(designs, "caster", SAMPLES["caster"])
    with pytest.raises(RevisionConflict), designs.mutation(ref_id) as tx:
        tree = designs.load(ref_id)
        designs.stamp_meta(ref_id, {"by": "another writer"})
        apply_ops(tree, copy.deepcopy(EDITS["caster"]))
        designs.save(ref_id=ref_id, tree=tree, card_text="card", tx=tx)
    assert designs.header(ref_id)[1]["by"] == "another writer"
    assert set(designs.load(ref_id).blocks) == {"fork", "hub"}


def test_what_the_document_store_refuses() -> None:
    designs = _documents_store()
    slugs = (
        "../box",
        "a/b",
        "",
        ".hidden",
        "with space",
        "Box",
        "box.",
        "index.json",
        "by-id",
    )
    for slug in slugs:
        with pytest.raises(BadInput, match="cannot name a folder"):
            _new(designs, slug)
        assert designs.find(slug) is None
    assert designs.fills(
        "load",
        "save",
        "creation",
        "reference",
        "mutation",
        "overview",
        "completion_snapshot",
    )


def test_a_retired_design_keeps_the_tree_it_had() -> None:
    """Beside the live tree, which is empty from then on. A later design of
    the slug moves the retired one aside."""
    documents = LoggingStore()
    designs = DocumentHost(ThingStore(documents)).designs
    first = _saved(designs, "caster", SAMPLES["caster"])
    designs.retire(first)
    retired = documents.read("designs/caster/design.json").json
    assert retired["tree"] is None
    assert [b["name"] for b in retired["retired_tree"]["blocks"]] == ["fork", "hub"]

    key = f"by-id/retired-{retired['identity']}"
    dest = f"designs/{key}"
    documents.log.clear()
    with patch.object(documents, "apply", wraps=documents.apply) as apply:
        second = _new(designs, "caster")
        apply.assert_called_once()
    assert documents.log == [
        ("write", dest + ".json"),
        ("write", dest + "/traces/op.json"),
        ("delete", "designs/caster/traces/op.json"),
        ("write", dest + "/needs/1.json"),
        ("delete", "designs/caster/needs/1.json"),
        ("write", dest + "/needs/2.json"),
        ("delete", "designs/caster/needs/2.json"),
        ("write", "designs/caster/design.json"),
    ]
    assert documents.read_json(dest + ".json") == {
        **retired,
        "slug": None,
        "slug_was": "caster",
    }
    current = documents.read_json("designs/caster/design.json")
    assert current["identity"] != retired["identity"] and "id" not in current
    assert designs.find(first, include_retired=True) is None
    old = designs.find(key, include_retired=True)
    assert old.id is old.slug is None and old.retired_at is not None
    assert designs.find(key) is None
    assert second > first
    assert designs.newest(include_retired=True, limit=10) == [designs.find(second), old]


def test_reclaiming_a_retired_export_without_identity():
    docs = ThingStore(LoggingStore())
    host = DocumentHost(docs)
    first = _new(host.designs, "wheel")
    host.designs.retire(first)
    name = "designs/wheel/design.json"
    old = docs.read(name)
    legacy = {key: value for key, value in old.json.items() if key != "identity"}
    docs.write_json(
        name, {**legacy, "format": "se-design/1", "id": first}, expect=old.revision
    )
    second = _new(host.designs, "wheel")
    live, aside = host.designs.newest(limit=2, include_retired=True)
    assert live.id == second and aside.id is None
    assert host.designs.find(aside.path, include_retired=True) == aside
    moved = docs.read_json(f"designs/{aside.path}.json")
    assert aside.path == f"by-id/retired-{moved['identity']}"
    assert moved["format"] == "se-design/2" and "id" not in moved


def test_creation_needs_the_host_to_assign_a_number():
    docs = ThingStore(LoggingStore(), SeNamespace("other"))
    with pytest.raises(RuntimeError, match="wheel"):
        _new(DocumentHost(docs).designs, "wheel")


class _Interrupted(LoggingStore):
    """A store in which another writer gets in first: ``before`` is called
    once, when the next unit is handed over and before it is made."""

    before: Callable[[], Any] | None = None

    def apply(self, changes: Iterable[Any]) -> dict[str, str | None]:
        changes = list(changes)
        before, self.before = self.before, None
        if before is not None:
            before()
        return super().apply(changes)


def test_concurrent_creations_at_different_slugs_need_no_index() -> None:
    documents = _Interrupted()
    things = ThingStore(documents)
    designs = DocumentHost(things).designs
    other = DocumentHost(things).designs
    documents.before = lambda: _new(other, "first")
    second = _new(designs, "second")
    assert (other.find("first").id, second) == (1, 2)
    assert documents.revision("designs/index.json") is None


def test_a_new_design_that_loses_its_slug_uses_up_no_id() -> None:
    """A design is one unit of the document store, and a unit that is
    refused changes nothing."""
    documents = _Interrupted()
    things = ThingStore(documents)
    designs = DocumentHost(things).designs
    other = DocumentHost(things).designs
    documents.before = lambda: _new(other, "box")
    with pytest.raises(Conflict, match="was taken while"):
        _new(designs, "box")
    assert documents.revision("designs/index.json") is None
    identity = documents.read_json("designs/box/design.json")["identity"]

    # The retired design of the slug changed while the new one was made.
    other.retire(1)
    before = documents.names()
    documents.before = lambda: other.stamp_meta(1, {"by": "another writer"})
    with pytest.raises(Conflict, match="was taken while this design was made"):
        _new(designs, "box")
    assert documents.names() == before
    assert _new(designs, "box") == 2
    assert f"designs/by-id/retired-{identity}.json" in documents.names()


def test_a_failed_create_leaves_no_thing(tmp_path, monkeypatch):
    docs = ThingStore(DirectoryStore(tmp_path))
    designs = DocumentHost(docs).designs
    with monkeypatch.context() as patch:

        def full(*args):
            raise OSError("the disk is full")

        patch.setattr(os, "replace", full)
        with pytest.raises(OSError, match="the disk is full"):
            _new(designs, "box")
    assert docs.names() == [] and docs.thing("box") is None
    assert _new(designs, "box") == 1


class _Records:
    """The records of a host as far as a store of designs asks for them:
    ``(kind, id or slug) → meta`` of the records that are there."""

    def __init__(self, kept: dict[tuple[str, int | str], dict[str, Any]]) -> None:
        self.kept = kept
        self.asked: list[tuple[str, int | str]] = []

    def fills(self, *operations: str) -> bool:
        return set(operations) <= {"get"}

    def get(self, kind: str, id: int | str, **_: Any) -> Any:
        self.asked.append((kind, id))
        meta = self.kept.get((kind, id))
        return SimpleNamespace(id=id, meta=meta) if meta is not None else None


class _HostWithRecords(Host):
    """Designs as documents in a host that keeps records of other kinds."""

    def __init__(self, records: _Records) -> None:
        self.records = records
        self.designs = DocumentDesigns(ThingStore(LoggingStore()), self)


_HOLDER: list[dict[str, Any]] = [
    {"op": "add_block", "name": "tube"},
    {"op": "set_binding", "block": "tube", "kind": "structure", "design": "cnt-10-10"},
    {"op": "add_block", "name": "rod"},
    {"op": "set_binding", "block": "rod", "kind": "structure", "design": "gone"},
]


def test_a_host_that_only_reads_records_keeps_its_structures() -> None:
    """A host that looks records up names those still there. A store
    without records knows of none and names none."""
    host = _HostWithRecords(_Records({("structure", "cnt-10-10"): {"version": 1}}))
    ref_id = _saved(host.designs, "holder", _HOLDER)
    assert host.designs.retire(ref_id) == (2, [], {"cnt-10-10": STRUCTURE_STAYS})

    alone = _documents_store()
    assert alone.retire(_saved(alone, "holder", _HOLDER)) == (2, [], {})


def test_a_measurand_is_named_after_its_record() -> None:
    """A measure keeps the id of its measurand and the slug it had. Where
    the host keeps records the name shown is the record's, as it is after
    ``persist.load_tree``; a record that is gone leaves the slug kept."""
    records = _Records({("taxon", 7): {"slug": "wall-rate"}})
    designs = _HostWithRecords(records).designs
    tree = _built(
        [
            {"op": "add_block", "name": "cell"},
            *(
                {"op": "add_measure", "block": "cell", "name": name, "value": 1.0}
                for name in ("k1", "k2", "k3", "k4")
            ),
        ]
    )
    for position, taxon in enumerate((7, 7, 8, None)):
        tree.measures[position] = replace(
            tree.measures[position],
            measurand="rate" if taxon is not None else None,
            measurand_ref=taxon,
        )
    ref_id = _new(designs, "cell")
    designs.save(ref_id=ref_id, tree=tree, card_text="card")

    del records.asked[:]
    loaded = designs.load(ref_id)
    assert [
        (m.measurand, m.measurand_ref, m.measurand_live) for m in loaded.measures
    ] == [
        ("rate", 7, "wall-rate"),
        ("rate", 7, "wall-rate"),
        ("rate", 8, None),
        (None, None, None),
    ]
    assert [asked for asked in records.asked if asked[0] == "taxon"] == [
        ("taxon", 7),
        ("taxon", 8),
    ]


def test_a_tree_of_a_document_host_is_wired_to_that_host() -> None:
    """A template of another design resolves through the same store, and a
    need the host does not fill says so where it is asked for."""
    designs = _documents_store()
    _saved(designs, "lib", [{"op": "add_block", "name": "w", "envelope": "box:w1d1h1"}])
    ref_id = _saved(designs, "user", [{"op": "add_block", "name": "x"}])
    tree = designs.load(ref_id)
    assert tree.foreign is not None
    assert set(tree.foreign("lib").blocks) == {"w"}
    assert tree.foreign("no-such-design") is None
    assert tree.field_loader is None
    with pytest.raises(NotSetUp, match="keeps no records"):
        tree.structure_versions("cnt-10-10")
