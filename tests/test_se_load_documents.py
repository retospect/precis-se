"""Load version 1 exports without keeping design numbers in se documents."""

import uuid

import pytest
from mcp_dispatch_store import DirectoryStore, MemoryStore, Write

from precis_se.design_documents import DocumentHost, SeNamespace
from precis_se.load_documents import Adopt, converted
from tests._things import ThingStore
from tests.test_se_export_documents import host_export as host_export
from tests.test_se_export_documents import unlinked_scenario as unlinked_scenario


def _identity(n):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"se-design:{n}").hex


def _old(prefix):
    store = MemoryStore()
    folders = {1: "axle", 4: "by-id", 8: "axle", 12: "rim", 15: "wheel"}
    designs = {
        1: "axle/retired-1",
        4: "by-id/retired-4",
        8: "axle/design",
        12: "rim/design",
        15: "wheel/design",
    }
    rows = {
        f"{prefix}/index.json": {
            "format": "se-designs/1",
            "next_id": 20,
            "next_uid": 42,
            "folders": {str(n): slug for n, slug in folders.items()},
        }
    }
    parents = {
        1: ("by-id", 0),
        4: ("axle", 1),
        8: ("axle", 0),
        12: ("wheel", 0),
        15: ("by-id", 0),
    }
    for n, rel in designs.items():
        name = f"{prefix}/{rel}"
        slug = folders[n] if rel.endswith("/design") else None
        body = {
            "format": "se-design/1",
            "id": n,
            "slug": slug,
            "title": f"Design {n}",
            "retired_at": "2024-01-01T10:00:00+00:00" if n in (1, 4, 12) else None,
        }
        if n == 4:
            body["identity"] = "existing"
        rows[name + ".json"] = body
        side = name.removesuffix("/design")
        parent, generation = parents[n]
        rows[side + "/history.json"] = {
            "branch": {
                "id": n,
                "parent_slug": parent,
                "parent_generation": generation,
                "parent_branch_id": None,
                "reason": "trial",
                "headline": {},
                "envelope_revision": 0,
                "set_by": None,
                "created_at": "2024-01-01T10:00:00+00:00",
            }
        }
        rows[side + "/revisions/1.json"] = {"rev": 1}
        rows[side + "/states.json"] = {"blocks": {}}
        rows[side + "/traces/runs/1.json"] = {"trace": None}
    rows.update(
        {
            f"{prefix}/axle/archive/8/ref.json": {"id": 8},
            "archive/export.json": {},
            "library/catalogue/a.json": {"zone": "rim"},
            "library/scenarios.json": {"scenarios": []},
            "other.json": {},
            f"{prefix}/axle/opaque": b"data",
        }
    )
    store.apply(Write(name, value, expect=None) for name, value in rows.items())
    return store


@pytest.mark.parametrize("files", [False, True])
def test_load_old_layout(files, tmp_path):
    prefix = "library/designs"
    source = _old(prefix)
    writes, adopt = converted(source, prefix=prefix)
    assert (writes, adopt) == converted(source, prefix=prefix)
    assert adopt == [Adopt(8, "axle"), Adopt(12, "rim"), Adopt(15, "wheel")]
    store = ThingStore(
        DirectoryStore(tmp_path) if files else MemoryStore(), SeNamespace(prefix)
    )
    store.adopt(adopt)
    store.apply(writes)
    host = DocumentHost(store, prefix=prefix)
    assert [(r.id, r.title) for r in host.designs.newest(limit=10)] == [
        (15, "Design 15"),
        (8, "Design 8"),
    ]
    assert store.read_json(prefix + "/index.json") == {
        "format": "se-designs/2",
        "next_uid": 42,
    }
    assert store.read_bytes(prefix + "/axle/opaque") == b"data"
    assert store.read_json("library/scenarios.json") == {"scenarios": []}
    assert store.read_json("library/catalogue/a.json") == {"zone": "rim"}
    for row in adopt:
        assert host.designs.find(row.number, include_retired=True).slug == row.slug
    for number, identity in [(1, _identity(1)), (4, "existing")]:
        key = f"by-id/retired-{identity}"
        aside = host.designs.find(key, include_retired=True)
        assert aside.title == f"Design {number}" and aside.id is None
        assert host.designs.find(number, include_retired=True) is None
        for suffix in ["revisions/1.json", "states.json", "traces/runs/1.json"]:
            old = "axle/retired-1" if number == 1 else "by-id/retired-4"
            assert store.read_json(f"{prefix}/{key}/{suffix}") == source.read_json(
                f"{prefix}/{old}/{suffix}"
            )
    for write in writes:
        assert "/archive/" not in write.name and not write.name.startswith("archive/")
        if write.name.endswith("/history.json"):
            assert not write.content["branch"].keys() & {
                "id",
                "parent_ref_id",
                "parent_branch_id",
                "parent_slug",
                "parent_generation",
            }
        elif isinstance(write.content, dict):
            assert "id" not in write.content
    assert "other.json" not in store.names()
    assert store.read_json(prefix + "/axle/history.json")["branch"]["parent"] == {
        "path": f"{prefix}/by-id/retired-{_identity(1)}.json",
        "revision": None,
    }
    assert store.read_json(prefix + "/by-id/retired-existing/history.json")["branch"][
        "parent"
    ] == {"path": f"{prefix}/axle/design.json", "revision": None}
    assert host.history.get_branch(8).parent_ref_id is None
    assert host.history.get_branch(12).parent_ref_id == 15
    host.designs.retire(15)
    assert host.designs.create(slug="wheel", title="New", meta={}).id == 16
    assert host.history.get_branch(12).parent_ref_id is None


@pytest.mark.db
def test_load_database_export(host_export):
    sql, host, ref, child, _, source = host_export
    writes, adopt = converted(source, prefix="a/designs")
    assert (writes, adopt) == converted(source, prefix="a/designs")
    assert source.read_json("a/designs/index.json")["format"] == "se-designs/1"
    assert source.read_json("a/designs/wheel/design.json")["format"] == "se-design/1"
    assert {row.number for row in adopt} == {ref, child}
    for row in adopt:
        assert host.designs.find(row.number).slug == sql.designs.find(row.number).slug
    for write in writes:
        if write.name.endswith("/design.json"):
            assert "id" not in write.content and write.content["identity"]
        if write.name.endswith("/history.json") and write.content["branch"]:
            assert not write.content["branch"].keys() & {
                "id",
                "parent_branch_id",
                "parent_ref_id",
            }
