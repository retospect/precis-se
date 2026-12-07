"""Bindings across designs and ray digests on memory, files and SQL."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mcp_dispatch_store import DirectoryStore, MemoryStore

from precis.structure.importers.extxyz import extxyz_to_scene
from precis_se import persist, rays
from precis_se.design_documents import DocumentDesigns
from tests._things import ThingStore
from tests.test_se_design_stores import _built, _new
from tests.test_se_history_stores import TABLE_BACKENDS
from tests.test_se_history_stores import backend as backend
from tests.workspaces.test_rays import AXIS, FIXTURE


def _design(designs, slug, *, bound=None, port=None, kind="structure", with_rays=False):
    ops = [{"op": "add_block", "name": "p"}]
    if bound:
        ops.append({"op": "set_binding", "block": "p", "kind": kind, "design": bound})
    if port:
        ops.append({"op": "add_port", "block": "p", "name": "tip"})
    if with_rays:
        ops.extend(
            [
                AXIS,
                {"op": "add_block", "name": "u"},
                {**AXIS, "name": "spare", "block": "u"},
            ]
        )
    tree = _built(ops)
    if port:
        tip = tree.blocks["p"].ports["tip"]
        tip.bound_design, tip.bound_atom = port, "aC1"
    ref = _new(designs, slug)
    designs.save(ref_id=ref, tree=tree, card_text=slug)
    return ref


def test_live_designs_using_a_record(backend):
    host, _ = backend
    designs = host.designs
    port = _design(designs, "port", port="sheet")
    both = _design(designs, "both", bound="sheet", port="sheet")
    block = _design(designs, "block", bound="sheet")
    cad = _design(designs, "cad-part", bound="sheet", kind="cad")
    _design(designs, "other", bound="tube")
    designs.retire(_design(designs, "old", bound="sheet"))
    assert designs.uses("structure", "sheet") == [port, both, block]
    assert designs.uses("cad", "sheet") == [cad]
    assert designs.uses("structure", "absent") == []

    # Removing a port in the unit is visible there and after commit.
    with designs.mutation(port) as tx:
        designs.save(ref_id=port, tree=_built([]), card_text="empty", tx=tx)
        assert designs.uses("structure", "sheet", tx=tx) == [both, block]
    assert designs.uses("structure", "sheet") == [both, block]


@pytest.mark.parametrize("backend", TABLE_BACKENDS, indirect=True)
def test_set_ray_digests_in_place(backend):
    host, documents = backend
    designs = host.designs
    ref = _design(designs, "sheet-probe", with_rays=True)
    other = _design(designs, "other-probe", with_rays=True)
    saved_record = designs.find(ref)
    expected = persist.tree_to_json(designs.load(ref))
    other_before = persist.tree_to_json(designs.load(other))
    digests = [{"hash": "first"}, {"hash": "second"}]
    owner = next(b for b in expected["blocks"] if b["name"] == "p")
    owner["rays"]["axis"]["digests"] = digests

    with designs.mutation(ref) as tx:
        if documents is None:
            rows = (
                "SELECT b.id, r.id FROM se_blocks b JOIN se_rays r ON r.block_id = b.id "
                "WHERE b.ref_id = %s ORDER BY b.id, r.id"
            )
            before = tx.execute(rows, (ref,)).fetchall()
        designs.set_ray_digests(ref, block="p", ray="axis", digests=digests, tx=tx)
        assert persist.tree_to_json(designs.load(ref, tx=tx)) == expected
        if documents is None:
            assert tx.execute(rows, (ref,)).fetchall() == before
    assert persist.tree_to_json(designs.load(ref)) == expected
    assert persist.tree_to_json(designs.load(other)) == other_before
    assert designs.find(ref) == saved_record
    assert host.history.list_revisions(ref) == []


class _StructureRecords:
    def __init__(self, *slugs):
        self.live = {
            slug: SimpleNamespace(id=i, meta={"version": 1})
            for i, slug in enumerate(slugs, 1)
        }

    def fills(self, *operations):
        return set(operations) <= {"get", "retire"}

    def get(self, kind, slug):
        return self.live.get(slug) if kind == "structure" else None

    def retire(self, ref_id):
        slug = next(s for s, r in self.live.items() if r.id == ref_id)
        del self.live[slug]


def test_reobserve_only_rays_of_bound_blocks(backend):
    host, documents = backend
    scene = extxyz_to_scene((FIXTURE / "blocks/p.extxyz").read_text(encoding="utf-8"))
    if documents is None:
        host.structures.save(
            slug="sheet", title="Sheet", scene=scene, version=1, card_text="sheet"
        )
    else:
        host.records = _StructureRecords("sheet")
        host.structures = SimpleNamespace(
            load=lambda ref_id: (scene, {}), pi_data=lambda ref_id, key: None
        )
    first = _design(host.designs, "z-probe", bound="sheet", with_rays=True)
    port = _design(host.designs, "port-only", port="sheet", with_rays=True)
    last = _design(host.designs, "a-probe", bound="sheet", with_rays=True)
    service = {"job": 7, "version": 1, "rung": "relax"}
    assert rays.reobserve_rays(host, "sheet", service=service) == [
        ("z-probe", "axis"),
        ("a-probe", "axis"),
    ]
    for ref in (first, last):
        tree = host.designs.load(ref)
        (digest,) = tree.blocks["p"].rays["axis"].digests
        assert digest["service"] == service and digest["structures"] == {"sheet": 1}
        assert digest["key"]["hits"] > 0
        assert tree.blocks["u"].rays["spare"].digests == []
        assert host.history.list_revisions(ref) == []
    assert all(not spec.digests for _, spec in rays.all_rays(host.designs.load(port)))


def test_retire_shared_and_unshared_structures(backend):
    host, documents = backend
    if documents is None:
        for slug in ("tube", "sheet"):
            host.records.create("structure", slug=slug, title=slug, meta={})
    else:
        host.records = _StructureRecords("tube", "sheet")
    holder = _design(host.designs, "holder", bound="sheet", port="tube")
    _design(host.designs, "z-holder", port="sheet")
    _design(host.designs, "a-holder", bound="sheet")
    if documents is not None:
        retire = host.records.retire

        def after_design(ref_id):
            assert host.designs.find(holder) is None
            retire(ref_id)

        host.records.retire = Mock(side_effect=after_design)
    assert host.designs.retire(holder) == (
        1,
        ["tube"],
        {"sheet": "bound by a-holder, z-holder"},
    )
    assert host.records.get("structure", "tube") is None
    assert host.records.get("structure", "sheet") is not None
    if documents is not None:
        host.records.retire.assert_called_once()


@pytest.mark.parametrize("files", [False, True], ids=["memory", "directory"])
def test_retire_without_a_host(files, tmp_path: Path):
    designs = DocumentDesigns(
        ThingStore(DirectoryStore(tmp_path) if files else MemoryStore())
    )
    ref = _design(designs, "holder", bound="sheet", port="tube")
    assert designs.retire(ref) == (1, [], {})
