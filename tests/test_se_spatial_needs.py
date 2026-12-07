"""Block need documents, their edit transaction and the findings consumers see."""

from unittest.mock import patch

import pytest
from mcp_dispatch_store import DirectoryStore, MemoryStore, RevisionConflict

from precis.dispatch import Hub
from precis.errors import BadInput
from precis_se import host_precis
from precis_se.design_documents import DocumentHost
from precis_se.handler import SeHandler
from precis_se.host import Host, NotSetUp
from precis_se.ops import PortSpec, SeBlock, SeTree, apply_ops
from precis_se.validate import validate
from tests._documents import LoggingStore
from tests._things import ThingStore

BOX = "box:w2d2h2"


def create(host, slug, *blocks):
    ref = host.designs.create(slug=slug, title=slug, meta={})
    tree = SeTree(blocks={b.name: b for b in blocks})
    host.designs.save(ref_id=ref.id, tree=tree, card_text=slug)
    return ref.id, tree


def test_need_lifecycle_and_same_apply():
    log = LoggingStore()
    host = DocumentHost(ThingStore(log))
    tree = SeTree()
    apply_ops(
        tree,
        [
            {"op": "add_block", "name": "part", "envelope": BOX, "pose": "[10 0 0] m"},
            {"op": "instance_block", "name": "copy", "template": "part"},
        ],
    )
    port = PortSpec(name="plug", pose=[1, 0, 0], direction=[0, 0, 1], roles=["bond"])
    tree.blocks["part"].ports["plug"] = port
    with host.designs.creation(slug="frame", title="Frame", meta={}) as (tx, ref):
        host.designs.save(ref_id=ref.id, tree=tree, card_text="", tx=tx)
        assert not log.names("designs/frame/")
        log.log.clear()
        before = log.apply_calls
    uid = tree.blocks["part"].uid
    name = f"designs/frame/needs/{uid}.json"
    path = f"se/frame/needs/{uid}.json"
    assert log.apply_calls == before + 1
    assert {n for _, n in log.log} == {
        name,
        "designs/frame/design.json",
        "designs/frame/traces/op.json",
    }
    need = host.references.read(path)
    assert need.json == {
        "form": 1,
        "units": "m",
        "block": "part",
        "uid": uid,
        "envelope": BOX,
        "bbox": {"min": [-1, -1, 0], "max": [1, 1, 2]},
        "ports": {
            "plug": {
                "pose": port.pose,
                "direction": port.direction,
                "roles": port.roles,
            }
        },
    }
    ref_id = host.designs.find("frame").id
    tree = host.designs.load(ref_id)

    def save():
        log.log.clear()
        host.designs.save(ref_id=ref_id, tree=tree, card_text="")
        return [op for op, key in log.log if key == name]

    assert save() == []
    tree.blocks["part"].ports["plug"].direction = [1, 0, 0]
    assert save() == ["write"] and host.references.read(path).json["ports"]["plug"][
        "direction"
    ] == [1, 0, 0]
    node = tree.blocks.pop("part")
    node.name = "renamed"
    tree.blocks[node.name] = node
    tree.blocks["copy"].template = node.name
    assert save() == ["write"] and host.references.read(path).json["block"] == "renamed"
    node.envelope = "sphere:r1"
    assert save() == ["write"] and host.references.read(path).json["bbox"]["min"] == [
        -1,
        -1,
        -1,
    ]
    assert host.references.read(path, need.revision) == need
    assert host.references.read(path, "missing") is None
    node.envelope = None
    assert save() == ["delete"] and host.references.read(path) is None
    node.envelope = BOX
    assert save() == ["write"]
    tree.blocks.clear()
    assert save() == ["delete"]
    assert host.references.read(path, need.revision) == need


@pytest.mark.parametrize("backend", [MemoryStore, LoggingStore])
def test_implements_through_edit_and_validation(backend):
    host = DocumentHost(ThingStore(backend()))
    handler = SeHandler(hub=Hub(store=host))
    target, tree = create(
        host,
        "frame",
        SeBlock(
            name="bay",
            envelope=BOX,
            ports={"pin": PortSpec(name="pin", pose=[1, 0, 0])},
        ),
    )
    path = f"se/frame/needs/{tree.blocks['bay'].uid}.json"
    taken = host.references.read(path).revision
    op = {"op": "implements", "need": path}
    impl, _ = create(
        host,
        "module",
        SeBlock(
            name="body",
            envelope=BOX,
            ports={"other": PortSpec(name="other", pose=[1, 0, 0])},
        ),
    )

    def findings():
        return {
            f.rule: f.detail
            for f in validate(host.designs.load(impl))
            if f.rule.startswith("need_")
        }

    with pytest.raises(BadInput, match="own design"):
        handler.edit(id="frame", ops=[op])
    with pytest.raises(BadInput, match="no such need"):
        handler.edit(id="module", ops=[{**op, "need": "se/frame/needs/999.json"}])
    with pytest.raises(BadInput, match="references are not available on this host"):
        handler.edit(id="module", ops=[{**op, "need": "pcb/frame/profile.json"}])
    with pytest.raises(BadInput):
        handler.edit(id="module", ops=[op, {"op": "unknown"}])
    assert "implements" not in host.designs.header(impl)[1]
    handler.edit(id="module", ops=[op])
    assert host.designs.header(impl)[1]["implements"] == [
        {"path": path, "revision": taken}
    ]
    assert findings() == {}
    tree.blocks["bay"].envelope = "box:w1d1h1"
    tree.blocks["bay"].ports["pin"].pose = [0, 0, 0]
    host.designs.save(ref_id=target, tree=tree, card_text="")
    now = host.references.read(path).revision
    issues = findings()
    assert issues["need_stale"] == (
        f"the need {path} changed since this design took it on (taken at {taken[:12]}, now {now[:12]}); take it on again to accept"
    )
    assert "does not fit" in issues["need_fit"] and "'pin'" in issues["need_port"]
    assert issues["need_stale"] in handler.get(id="module", view="validate").body
    handler.edit(id="module", ops=[op])
    assert host.designs.header(impl)[1]["implements"] == [
        {"path": path, "revision": now}
    ]
    assert set(findings()) == {"need_fit", "need_port"}
    with patch.object(
        host.references, "read", side_effect=OSError("temporarily unavailable")
    ):
        assert "temporarily unavailable" in findings()["need_read"]
    tree.blocks.clear()
    host.designs.save(ref_id=target, tree=tree, card_text="")
    assert findings() == {"need_gone": f"the need {path} is gone"}
    handler.edit(id="module", ops=[{**op, "remove": True}])
    assert host.designs.header(impl)[1]["implements"] == [] and findings() == {}


def test_reference_hosts(monkeypatch, tmp_path):
    docs = ThingStore(DirectoryStore(tmp_path))
    adapter = host_precis.PrecisHost(object())
    monkeypatch.setattr(host_precis, "documents_for", lambda store: docs)
    monkeypatch.setenv("PRECIS_SE_DESIGNS", "documents")
    revision = docs.write_json(
        "designs/frame/profile.json", {"test": True}, expect=None
    )
    assert adapter.designs.fills("publish_needs")
    assert adapter.references.read("se/frame/profile.json").revision == revision
    assert adapter.references.read("se/frame/profile.json", revision) is None
    with pytest.raises(NotSetUp):
        adapter.references.read("pcb/frame/profile.json")
    monkeypatch.setenv("PRECIS_SE_DESIGNS", "sql")
    assert not adapter.designs.fills("publish_needs")
    for host in (Host(), adapter):
        assert not host.references.fills("read")
        with pytest.raises(NotSetUp):
            host.references.read("se/frame/profile.json")


def test_sql_implements_is_refused(sql_adapter, hub):
    handler = SeHandler(hub=hub)
    handler.put(id="module", ops=[{"op": "add_block", "name": "body", "envelope": BOX}])
    with pytest.raises(BadInput, match="references are not available on this host"):
        handler.edit(
            id="module", ops=[{"op": "implements", "need": "se/frame/needs/1.json"}]
        )


def test_need_conflict_and_undo():
    docs = ThingStore(MemoryStore())
    host = DocumentHost(docs)
    ref_id, tree = create(host, "frame", SeBlock(name="bay", envelope=BOX))
    state = docs.revision("designs/frame/design.json")
    name = f"designs/frame/needs/{tree.blocks['bay'].uid}.json"
    original = docs.read(name)
    tree.blocks["bay"].envelope = None
    with pytest.raises(RevisionConflict), host.designs.mutation(ref_id) as tx:
        host.designs.save(ref_id=ref_id, tree=tree, card_text="", tx=tx)
        docs.write_json(
            name, {**original.json, "block": "renamed"}, expect=original.revision
        )
    assert docs.revision("designs/frame/design.json") == state
    host.designs.save(ref_id=ref_id, tree=tree, card_text="")
    assert docs.revision(name) is None
    with host.designs.mutation(ref_id) as tx:
        host.designs.restore(ref_id, state, tx=tx)
    assert docs.read(name) == original


def test_placed_array_extent_and_port_tolerances():
    host = DocumentHost(ThingStore(MemoryStore()))
    handler = SeHandler(hub=Hub(store=host))
    _, target = create(
        host,
        "frame",
        SeBlock(
            name="socket",
            envelope="box:w2d3h1",
            ports={"outer": PortSpec(name="outer", pose=[0, 1 + 1e-10, 0])},
        ),
    )
    path = f"se/frame/needs/{target.blocks['socket'].uid}.json"
    handler.put(
        id="assembly",
        ops=[
            {"op": "add_block", "name": "origin", "rot": "[0 0 90] deg"},
            {
                "op": "add_block",
                "name": "tile",
                "pose": "[100 0 0] m",
                "envelope": "box:w1d1h1",
            },
            {"op": "add_port", "block": "tile", "name": "tip", "pose": [0, 0, 0]},
            {
                "op": "array_block",
                "template": "tile",
                "name": "row",
                "parent": "origin",
                "linear": {"count": 2, "pitch": 1, "axis": [1, 0, 0]},
            },
        ],
    )
    handler.edit(id="assembly", ops=[{"op": "implements", "need": path}])
    ref = host.designs.find("assembly")

    def rules():
        return {
            f.rule
            for f in validate(host.designs.load(ref.id))
            if f.rule.startswith("need_")
        }

    # The unplaced template sits far outside. Only the rotated second member
    # supplies the required port, and its far box face sits on the boundary.
    assert rules() == set()
    handler.edit(
        id="assembly",
        ops=[{"op": "set_pose", "block": "row", "pose": "[0.0001 0 0] m"}],
    )
    assert rules() == {"need_port"}
    handler.edit(
        id="assembly", ops=[{"op": "set_pose", "block": "row", "pose": "[0.01 0 0] m"}]
    )
    assert rules() == {"need_port", "need_fit"}
    assert len(host.documents().names("designs/assembly/needs/")) == 1
