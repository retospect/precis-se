"""The namespace contract and the host's updates after a unit."""

from unittest.mock import Mock

import pytest
from mcp_dispatch_store import ANY, MemoryStore, RevisionConflict, Write

from precis.dispatch import Hub
from precis.errors import NotFound
from precis_se.design_documents import NAMESPACE, DocumentHost, SeNamespace
from precis_se.handler import SeHandler
from precis_se.host import Described, Documents, Host, Namespace, NotSetUp
from tests._things import ThingStore


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("designs/axle/design.json", "axle"),
        ("designs/axle/history.json", "axle"),
        ("designs/axle/states.json", "axle"),
        ("designs/axle/revisions/3.json", "axle"),
        ("designs/axle/traces/runs/1.json", "axle"),
        ("designs/by-id/retired-old.json", None),
        ("designs/by-id/retired-old/history.json", None),
        ("designs/index.json", None),
        ("catalogue/item.json", None),
        ("scenarios.json", None),
        ("other/axle/design.json", None),
        ("designs/index.json/design.json", None),
        ("designs/.bad/design.json", None),
        ("designs/axle/../outside", None),
        ("designs/axle", None),
        ("designs/axle/", None),
        ("designs//file", None),
    ],
)
def test_design_of(name, slug):
    assert NAMESPACE.design_of(name) == slug


def test_descriptions_after_a_change():
    store = MemoryStore()
    ns = SeNamespace("project/designs")
    path = "project/designs/wheel/design.json"
    assert ns.describe("wheel", lambda name: None) is None
    body = {
        "tree": {"blocks": [{}, {}]},
        "meta": {"description": "moves"},
        "card": "spec",
    }
    store.write_json(path, body, expect=None)
    assert ns.describe("wheel", store.read) == Described(
        "wheel", "spec", {"blocks": 2, "description": "moves"}
    )
    body.update(identity="stable", title="Wheel", meta={"description": 3})
    store.write_json(path, body, expect=ANY)
    assert ns.describe("wheel", store.read) == Described(
        "Wheel", "spec", {"blocks": 2}, "stable"
    )
    store.write_json(path, {**body, "retired_at": "today"}, expect=ANY)
    assert ns.describe("wheel", store.read) is None
    assert ns.design_of(path) == "wheel" and NAMESPACE.design_of(path) is None


def test_a_thing_follows_the_published_design():
    ns = SeNamespace("parts")
    spy = Mock(wraps=ns)
    store = ThingStore(MemoryStore(), spy)
    host = DocumentHost(store, prefix=ns.prefix)
    assert host.documents() is store and isinstance(store, Documents)
    assert isinstance(host.designs.namespace, Namespace)
    assert host.designs.namespace.prefix == ns.prefix
    with pytest.raises(NotSetUp):
        Host().documents()
    path = "parts/wheel/design.json"
    changes = [
        Write(
            path, {"identity": "one", "title": "Wheel", "card": "round"}, expect=None
        ),
        Write("parts/wheel/states.json", {}, expect=None),
    ]
    first = store.apply(changes)[path]
    spy.describe.assert_called_once()
    store.write_json("parts/rim/design.json", {"title": "Wheel rim"}, expect=None)
    assert [r.slug for r in store.search("WHEEL", limit=2)] == ["rim", "wheel"]
    assert [(r.slug, r.score) for r in store.search("ROUnd", limit=1)] == [
        ("wheel", 1.0)
    ]
    with pytest.raises(RevisionConflict):
        store.apply(changes)
    store.delete(path, expect=first)
    assert store.thing("wheel") == 1 and store.slug_of(1) == "wheel"
    assert not store.search("round", limit=4)
    store.restore(path, first, expect=None)
    assert store.thing("wheel") == 1
    store.write_json(path, {"retired_at": "today", "identity": "one"}, expect=first)
    store.write_json(path, {"title": "New", "identity": "two"}, expect=ANY)
    assert store.thing("wheel") == 3 and store.slug_of(1) is None


def test_get_by_the_number_of_a_displaced_design_says_why_it_is_not_found():
    host = DocumentHost(ThingStore(MemoryStore()))
    old = host.designs.create(slug="rim", title="Old", meta={}).id
    host.designs.retire(old)
    host.designs.create(slug="rim", title="New", meta={})
    with pytest.raises(NotFound) as error:
        SeHandler(hub=Hub(store=host)).get(id=old)
    assert "newer design has taken its slug" in error.value.next
    _, moved = host.designs.newest(limit=50, include_retired=True)
    assert host.designs.find(moved.path, include_retired=True) == moved
