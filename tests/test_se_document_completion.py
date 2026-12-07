"""Completion reads capture one design document, including staged edits."""

from unittest.mock import patch

import pytest
from mcp_dispatch_store import DirectoryStore

from precis.structure.completion import completion_digest
from precis.structure.completion_codec import loads_wire
from precis.structure.completion_types import SeCompletionEnvelope, SeCompletionSnapshot
from precis_se.completion import MAX_BLOCKS, read_se_completion, snapshot_from_document
from precis_se.design_documents import DocumentHost
from precis_se.host import host_of
from precis_se.load_documents import Adopt
from precis_se.ops import apply_ops
from tests._documents import LoggingStore
from tests._structure_completion_fixtures import validate
from tests._things import ThingStore
from tests.test_se_design_stores import _built, _new


@pytest.fixture(params=["memory", "directory"])
def host(request, tmp_path):
    backend = LoggingStore() if request.param == "memory" else DirectoryStore(tmp_path)
    return DocumentHost(ThingStore(backend))


def test_snapshot_reads_one_revision_and_sees_staged_edits(host):
    designs, documents = host.designs, host.documents()
    ref = _new(designs, "wheel")
    assert designs.completion_snapshot(ref)["blocks"] == []
    tree = _built(
        [
            {"op": "add_block", "name": "frame"},
            {"op": "set_binding", "block": "frame", "kind": "cad", "design": "drawing"},
        ]
    )
    designs.save(ref_id=ref, tree=tree, card_text="wheel")
    with patch.object(documents, "read", wraps=documents.read) as read:
        before = designs.completion_snapshot(ref)
        read.assert_called_once_with("designs/wheel/design.json")
    validate(before, SeCompletionSnapshot)
    assert before == designs.completion_snapshot(ref)
    assert before["reason_codes"] == []
    (frame,) = before["blocks"]
    assert frame["applicability"] == "non-atomistic"
    assert frame["binding_status"] == "not-applicable"
    with designs.mutation(ref) as tx:
        apply_ops(
            tree,
            [
                {"op": "set_mode", "block": "frame", "mode": "atomic"},
                {"op": "add_block", "name": "rim", "parent": "frame"},
            ],
        )
        designs.save(ref_id=ref, tree=tree, card_text="wheel", tx=tx)
        with patch.object(documents, "read", wraps=documents.read) as read:
            staged = designs.completion_snapshot(ref, tx=tx)
            read.assert_not_called()
        assert before == designs.completion_snapshot(ref)
    assert staged == designs.completion_snapshot(ref)
    assert staged["design"]["token"] != before["design"]["token"]
    frame, rim = staged["blocks"]
    assert (
        frame["applicability"] == "atomistic" and frame["binding_status"] == "unknown"
    )
    assert rim["parent_uid"] == frame["row_id"] == frame["block_uid"]
    assert rim["applicability"] == rim["binding_status"] == "unknown"
    stale = loads_wire(
        read_se_completion(host, ref, {"shown_design_token": before["design"]["token"]})
    )
    assert stale["binding"] == "stale"
    designs.retire(ref)
    assert designs.completion_snapshot(ref) is None
    assert designs.completion_snapshot(ref + 1000) is None


@pytest.mark.parametrize("binding", ["block", "port"])
def test_unresolved_structure_binding_reaches_the_envelope_and_digest(host, binding):
    tree = _built(
        [
            {"op": "add_block", "name": "wheel"},
            {"op": "add_port", "block": "wheel", "name": "tip"},
            {"op": "add_port", "block": "wheel", "name": "axle"},
        ]
    )
    wheel = tree.blocks["wheel"]
    if binding == "block":
        wheel.bound_kind, wheel.bound = "structure", "sheet"
    else:
        tip = wheel.ports["tip"]
        tip.bound_design, tip.bound_atom = "sheet", "C1"
        tip.axis_atom, tip.phase_atom = "C2", "C3"
    ref = _new(host.designs, "probe")
    host.designs.save(ref_id=ref, tree=tree, card_text="probe")
    snapshot = host.designs.completion_snapshot(ref)
    validate(snapshot, SeCompletionSnapshot)
    assert snapshot["reason_codes"] == ["structure-bindings-unresolved"]
    (block,) = snapshot["blocks"]
    assert (
        block["applicability"] == "atomistic" and block["binding_status"] == "dangling"
    )
    assert all(
        block[k] is None
        for k in ("geometry", "completion", "binding_token", "resolved_structure_id")
    )
    axle, tip = block["port_bindings"]
    assert (axle["name"], axle["row_id"]) == ("axle", 1)
    assert (tip["name"], tip["row_id"]) == ("tip", 2)
    if binding == "port":
        assert tip == dict(
            row_id=2,
            name="tip",
            bound_design="sheet",
            bound_atom="C1",
            axis_atom="C2",
            phase_atom="C3",
            resolved_structure_id=None,
        )
    else:
        assert block["bound_kind"] == "structure" and block["bound_design"] == "sheet"
    envelope = loads_wire(read_se_completion(host, ref, {}))
    validate(envelope, SeCompletionEnvelope)
    assert envelope["reason_codes"] == snapshot["reason_codes"]
    assert envelope["counts"]["unknown_binding_blocks"] == 1
    assert envelope["state"] == "unknown"
    assert not envelope["all_atomistic_blocks_finished"] and not envelope["finished"]
    assert read_se_completion(host, ref, {}, digest=True) == completion_digest(envelope)


def test_document_snapshot_inventory_budget_and_uid_order(host):
    ref = _new(host.designs, "inventory")
    docs = host.documents()
    path = "designs/inventory/design.json"
    doc = docs.read(path)
    blocks = [{"name": f"b{uid}", "uid": uid} for uid in range(MAX_BLOCKS + 2, 0, -1)]
    blocks[0].update(bound_kind="structure", bound="sheet")
    docs.write_json(path, {**doc.json, "tree": {"blocks": blocks}}, expect=doc.revision)
    snapshot = host.designs.completion_snapshot(ref)
    assert [b["block_uid"] for b in snapshot["blocks"]] == list(
        range(1, MAX_BLOCKS + 2)
    )
    assert set(snapshot["reason_codes"]) == {
        "block-inventory-exceeds-read-budget",
        "structure-bindings-unresolved",
    }
    assert not snapshot["complete_inventory"]
    assert snapshot["design"] is snapshot["latest_design"] is None


@pytest.mark.parametrize("uid", [1, None, False])
def test_invalid_or_duplicate_document_uid(uid):
    blocks = [{"uid": 1, "name": "base"}, {"uid": uid, "name": "rim"}]
    snapshot = snapshot_from_document(1, {"tree": {"blocks": blocks}}, "revision")
    assert snapshot["reason_codes"] == ["invalid-block-identity"]
    assert not snapshot["complete_inventory"] and snapshot["blocks"] == []
    assert snapshot["design"] is snapshot["latest_design"] is None


@pytest.mark.db
@pytest.mark.usefixtures("sql_adapter")
def test_sql_and_document_snapshots_of_the_same_saves(store):
    sql = host_of(store).designs
    ref = _new(sql, "wheel")
    documents = ThingStore(LoggingStore())
    documents.adopt([Adopt(ref, "wheel")])
    designs = DocumentHost(documents).designs
    assert _new(designs, "wheel") == ref
    tree = _built(
        [
            {"op": "add_block", "name": "frame"},
            {"op": "set_binding", "block": "frame", "kind": "cad", "design": "drawing"},
            {"op": "add_port", "block": "frame", "name": "tip"},
            {"op": "add_block", "name": "spoke"},
        ]
    )
    for edit in (
        [],
        [
            {
                "op": "instance_block",
                "name": "rim",
                "parent": "frame",
                "template": "spoke",
            }
        ],
    ):
        apply_ops(tree, edit)
        # Both saves carry the same block UIDs, assigned by the first store.
        for backend in (sql, designs):
            backend.merge_meta(ref, {"version": 4})
            backend.save(ref_id=ref, tree=tree, card_text="wheel")
        captures = [backend.completion_snapshot(ref) for backend in (sql, designs)]
        for capture in captures:
            validate(capture, SeCompletionSnapshot)
            assert capture["design"] == capture["latest_design"]
            assert capture["design"]["revision"] == 4
            # SQL tokens include physical row ids. Documents identify their
            # revision and use synthetic row ids for the blocks and ports.
            for identity in ("design", "latest_design"):
                capture[identity] = {**capture[identity], "token": "normalized"}
            for block in capture["blocks"]:
                del block["row_id"]
                for port in block["port_bindings"]:
                    del port["row_id"]
        assert captures[0] == captures[1]
