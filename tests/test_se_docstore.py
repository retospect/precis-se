"""The document store and its contract come from mcp-dispatch-store.

The contract runs against the memory, directory and logging stores. The
other tests cover the host interface and the store behaviour se relies on.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import mcp_dispatch_store
import pytest
from mcp_dispatch_store import (
    BadName,
    Delete,
    DirectoryStore,
    DocumentStore,
    MemoryStore,
    Version,
    Write,
    check_name,
    revision_of,
)
from mcp_dispatch_store.testing import check_store

from precis_se import host
from tests._documents import LoggingStore
from tests._things import ThingStore


def _factory(kind: str, tmp_path: Path) -> Callable[[], DocumentStore]:
    def fresh() -> DocumentStore:
        if kind == "memory":
            return MemoryStore()
        if kind == "logging":
            return LoggingStore()
        return DirectoryStore(tempfile.mkdtemp(dir=tmp_path))

    return fresh


@pytest.fixture(params=["memory", "directory", "logging"])
def make(request: pytest.FixtureRequest, tmp_path: Path) -> Callable[[], DocumentStore]:
    """A factory of fresh, empty stores of one kind: every kind there is."""
    return _factory(request.param, tmp_path)


@pytest.fixture(params=["memory", "directory"])
def documents(request: pytest.FixtureRequest, tmp_path: Path) -> DocumentStore:
    """A store of the package. Not named ``store``: a test that takes a
    fixture of that name is marked as one that needs the database."""
    return _factory(request.param, tmp_path)()


def test_check_store_holds_a_store_to_every_rule(
    make: Callable[[], DocumentStore],
) -> None:
    check_store(make, mcp_dispatch_store)


def test_the_documents_of_a_host_are_this_interface() -> None:
    bare = MemoryStore()
    assert isinstance(bare, DocumentStore)
    assert not isinstance(bare, host.Documents)
    assert isinstance(ThingStore(bare), host.Documents)


def test_every_store_is_a_document_store(make: Callable[[], DocumentStore]) -> None:
    assert isinstance(make(), DocumentStore)


def test_each_store_says_what_it_keeps(tmp_path: Path) -> None:
    """The export and the design store order their writes by these two."""
    memory, directory = MemoryStore(), DirectoryStore(tmp_path)
    assert memory.atomic is True and memory.history is True
    assert directory.atomic is False and directory.history is False


def test_the_revision_is_a_hash_of_the_content(documents: DocumentStore) -> None:
    """Of the value for JSON, so its spelling does not count, and the same
    in both stores, so a design moved from one to the other keeps its
    documents' revisions."""
    value = {"b": [1, 2.5, None, True], "a": {"é": "x", "n": -0.0}}
    assert documents.write_json("d/design.json", value, expect=None) == revision_of(
        value
    )
    first = documents.write_json("a.json", {"x": 1, "y": [1, 2]}, expect=None)
    second = documents.write_json("b.json", {"y": (1, 2), "x": 1}, expect=None)
    assert first == second == documents.read("b.json").revision
    data = b"\x00\xff line\n"
    assert documents.write_bytes("d/out/part.step", data, expect=None) == revision_of(
        data
    )
    made = documents.apply([Write("c.json", value, expect=None)])
    assert made == {"c.json": revision_of(value)}


def test_the_design_tests_can_count_writes_that_keep_the_same_revision() -> None:
    store = LoggingStore()
    first = store.write_json("a.json", {"n": 1}, expect=None)
    second = store.write_json("a.json", {"n": 1}, expect=first)
    assert second == first == store.revision("a.json")
    store.delete("a.json", expect=second)
    store.restore("a.json", first, expect=None)
    assert store.log == [
        ("write", "a.json"),
        ("write", "a.json"),
        ("delete", "a.json"),
        ("restore", "a.json"),
    ]


def test_memory_records_one_time_and_author_for_a_unit() -> None:
    local = datetime(2026, 1, 2, 10, tzinfo=timezone(timedelta(hours=2)))
    earlier = datetime(2026, 1, 1)
    clock = iter([local, earlier])
    store = MemoryStore(by="editor", clock=clock.__next__)
    first = store.write_json("a.json", 1, expect=None)
    made = store.apply([Delete("a.json", expect=first), Write("b", b"b", expect=None)])
    at = local.astimezone(UTC)
    assert store.versions("a.json") == [
        Version(None, at, "editor"),
        Version(first, at, "editor"),
    ]
    assert store.versions("b") == [Version(made["b"], at, "editor")]


def test_a_bad_name_says_the_rule() -> None:
    with pytest.raises(BadName, match="lower-case letter or a digit"):
        check_name("designs/Caster/design.json")
    assert check_name("designs/caster/design.json") == "designs/caster/design.json"
