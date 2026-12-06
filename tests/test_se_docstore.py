"""The document store: one contract, held by every implementation.

The contract is ``tests/docstore_contract.py``: one function over a store
factory, with nothing of this package in it. It is the same file as in
the other package that carries the stores. Here it runs against
:class:`MemoryStore`, :class:`DirectoryStore` and the logging store used
by the design tests, one case per rule. Tests of the package's helpers
and of how each store keeps its documents follow.
"""

from __future__ import annotations

import ast
import json
import sys
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from precis_se import docstore, host
from precis_se.docstore import (
    ANY,
    BadDocument,
    BadName,
    Delete,
    DirectoryStore,
    DocumentStore,
    MemoryStore,
    Restore,
    RevisionConflict,
    Version,
    Write,
    canonical_json,
    check_name,
    readable_json,
    revision_of,
)
from tests._documents import LoggingStore

pytest.register_assert_rewrite("tests.docstore_contract")
from tests import docstore_contract as contract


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


# --- the contract --------------------------------------------------------------


@pytest.mark.parametrize("check", contract.CHECKS, ids=lambda check: check.__name__)
def test_the_contract(
    check: Callable[[Any, Any], None], make: Callable[[], DocumentStore]
) -> None:
    check(make(), docstore)


def test_check_store_holds_a_store_to_every_rule(
    make: Callable[[], DocumentStore],
) -> None:
    contract.check_store(make, docstore)


def test_check_store_names_the_rule_a_store_breaks() -> None:
    class Silent(MemoryStore):
        atomic = "yes"  # type: ignore[assignment]

    class Overwriting(MemoryStore):
        """Takes a revision for a wish: it writes over whatever is there."""

        def apply(self, changes: Any) -> dict[str, str | None]:
            return super().apply(
                [
                    Write(c.name, c.content, expect=ANY)
                    if isinstance(c, Write) and isinstance(c.expect, str)
                    else c
                    for c in changes
                ]
            )

    class HoldsBoth(MemoryStore):
        """What a dict can: `a` beside `a/b.json`."""

        def _clear(self, steps: Any) -> None:
            return None

    with pytest.raises(AssertionError, match="^a_store_says_whether_a_unit_is_atomic"):
        contract.check_store(Silent, docstore)
    with pytest.raises(AssertionError, match="^expect_is_compare_and_swap: "):
        contract.check_store(Overwriting, docstore)
    with pytest.raises(AssertionError, match="^a_name_is_not_a_directory_of_another: "):
        contract.check_store(HoldsBoth, docstore)


def test_the_contract_imports_the_standard_library_only() -> None:
    """It is copied as it is to where another store is built."""
    assert _imports(Path(contract.__file__)) <= set(sys.stdlib_module_names)


def test_the_store_module_imports_the_standard_library_only() -> None:
    """Nothing of precis and nothing of the rest of the package: it is what
    a host without precis-mcp keeps designs in."""
    imported = _imports(Path(docstore.__file__))
    assert imported <= set(sys.stdlib_module_names), imported - set(
        sys.stdlib_module_names
    )


def test_the_documents_of_a_host_are_this_interface() -> None:
    assert host.Documents is DocumentStore


def test_the_module_exports_the_contract_api() -> None:
    api = {
        "ANY",
        "Write",
        "Delete",
        "Restore",
        "Document",
        "Version",
        "BadName",
        "BadDocument",
        "DocumentMissing",
        "RevisionConflict",
    }
    assert api <= set(docstore.__all__)


# --- what is of the two stores of the package ----------------------------------


def test_every_store_is_a_document_store(make: Callable[[], DocumentStore]) -> None:
    assert isinstance(make(), DocumentStore)


def test_each_store_says_what_it_keeps(tmp_path: Path) -> None:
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


def test_a_change_names_its_expectation() -> None:
    write = Write("a.json", {"n": 1}, expect=None)
    assert (write.name, write.content, write.expect) == ("a.json", {"n": 1}, None)
    assert Delete("a.json", expect=ANY) == Delete("a.json", expect=ANY)
    restore = Restore("a.json", "old", expect="current")
    assert (restore.name, restore.revision, restore.expect) == (
        "a.json",
        "old",
        "current",
    )
    assert repr(ANY) == "ANY"
    with pytest.raises(TypeError):
        Write("a.json", {}, None)  # type: ignore[misc]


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


def test_a_name_that_would_be_a_directory_names_both_documents(
    documents: DocumentStore,
) -> None:
    documents.write_json("caster/archive/3/ref.json", {}, expect=None)
    documents.write_bytes("caster/notes", b"", expect=None)
    with pytest.raises(BadName, match=r"'caster/notes' would be a directory of"):
        documents.write_json("caster/notes/x.json", {}, expect=None)
    with pytest.raises(BadName, match="is not a directory of another's"):
        documents.write_bytes("caster/archive", b"", expect=None)
    with pytest.raises(BadName, match="'n' would be a directory of 'n/m.json'"):
        documents.apply(
            [Write("n/m.json", 1, expect=None), Write("n", b"", expect=None)]
        )
    assert documents.names() == ["caster/archive/3/ref.json", "caster/notes"]


# --- the two spellings of JSON ------------------------------------------------


def test_canonical_json_has_one_spelling() -> None:
    value = {"z": [1.0, 2, "é", None], "a": {"b": False, "a": 1e-7}}
    assert canonical_json(value) == '{"a":{"a":1e-07,"b":false},"z":[1.0,2,"é",null]}'


def test_readable_json_is_stable_and_reads_back() -> None:
    value = {
        "form": 1,
        "empty": {},
        "note": "é",
        "ports": [
            {"name": "p", "pose": [0.0, 0.0, 1.0], "roles": ["shaft"]},
            {"name": "q", "pose": [0.0, 0.0, -1.0], "roles": ["bore"]},
        ],
        "path": [[0, 0], [20.0, 0], [20.0, 15.0], [0, 15.0], [0, 0]],
    }
    text = readable_json(value)
    assert json.loads(text) == value
    assert text == readable_json(json.loads(text))
    assert text == (
        "{\n"
        ' "empty": {},\n'
        ' "form": 1,\n'
        ' "note": "é",\n'
        ' "path": [[0, 0], [20.0, 0], [20.0, 15.0], [0, 15.0], [0, 0]],\n'
        ' "ports": [\n'
        '  {"name": "p", "pose": [0.0, 0.0, 1.0], "roles": ["shaft"]},\n'
        '  {"name": "q", "pose": [0.0, 0.0, -1.0], "roles": ["bore"]}\n'
        " ]\n"
        "}\n"
    )


def test_readable_json_keeps_on_one_line_what_fits_in_a_hundred_characters() -> None:
    fits, too_long = ["a" * 96], ["a" * 97]
    assert readable_json(fits) == '["' + "a" * 96 + '"]\n'
    assert readable_json(too_long) == '[\n "' + "a" * 97 + '"\n]\n'
    # Indentation counts: the same list one level down has one character less.
    assert readable_json({"k": fits, "pad": "x" * 100}).splitlines()[1:4] == [
        ' "k": [',
        '  "' + "a" * 96 + '"',
        " ],",
    ]


# --- what only a directory shows -------------------------------------------


def test_directory_layout_and_what_it_ignores(tmp_path: Path) -> None:
    root = tmp_path / "designs"
    with pytest.raises(FileNotFoundError):
        DirectoryStore(root)
    store = DirectoryStore(root, create=True)
    store.write_json("caster/design.json", {"b": 1, "a": [1, 2]}, expect=None)
    store.write_bytes("caster/hub.step", b"ISO-10303-21;\n", expect=None)
    assert (root / "caster/design.json").read_text(encoding="utf-8") == (
        '{"a": [1, 2], "b": 1}\n'
    )
    assert (root / "caster/hub.step").read_bytes() == b"ISO-10303-21;\n"
    # A version-control directory, a leftover temporary file and what a file
    # manager leaves are not documents.
    (root / ".git").mkdir()
    (root / ".git/config.json").write_text("{}")
    (root / "caster/.tmp-leftover").write_text("x")
    (root / "caster/.DS_Store").write_text("x")
    assert store.names() == ["caster/design.json", "caster/hub.step"]
    # Deleting the last document of a directory removes the directory.
    store.write_json("caster/old/retired-1.json", {}, expect=None)
    store.delete("caster/old/retired-1.json", expect=ANY)
    assert not (root / "caster/old").exists()
    assert (root / "caster").is_dir()


def test_directory_reads_a_file_a_person_edited(tmp_path: Path) -> None:
    store = DirectoryStore(tmp_path, create=True)
    before = store.write_json("d/design.json", {"title": "a", "n": [1, 2]}, expect=None)
    path = tmp_path / "d/design.json"
    # Respelled, same value: the same revision.
    path.write_text('{ "n": [1,\n 2], "title": "a" }', encoding="utf-8")
    assert store.revision("d/design.json") == before
    assert store.read("d/design.json").revision == before
    assert store.versions("d/design.json") == [
        Version(before, datetime.fromtimestamp(path.stat().st_mtime, UTC), None)
    ]
    # Changed: another revision, and a write that expected the old one fails.
    path.write_text('{"n": [1, 2], "title": "b"}', encoding="utf-8")
    assert store.revision("d/design.json") != before
    with pytest.raises(RevisionConflict):
        store.write_json("d/design.json", {}, expect=before)
    assert store.read_json("d/design.json")["title"] == "b"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(BadDocument, match=r"d/design\.json"):
        store.read_json("d/design.json")


def test_directory_does_not_follow_a_name_out_of_the_root(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.json").write_text("{}")
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    store = DirectoryStore(root)
    with pytest.raises(BadName):
        store.read_json("link/secret.json")
    with pytest.raises(BadName):
        store.write_json("link/new.json", {}, expect=ANY)
    assert store.names() == []
    assert not (outside / "new.json").exists()


def test_directory_makes_a_unit_in_the_order_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not atomic: when the process dies in the middle, the files replaced
    up to then stay. The caller orders a unit so that this can be read."""
    store = DirectoryStore(tmp_path)
    store.write_json("d/a.json", 1, expect=None)
    real = DirectoryStore._replace
    written: list[str] = []

    def dies_at_the_second(path: Path, data: bytes) -> None:
        if len(written) == 1:
            raise OSError("the disk is full")
        written.append(path.name)
        real(path, data)

    monkeypatch.setattr(DirectoryStore, "_replace", staticmethod(dies_at_the_second))
    with pytest.raises(OSError, match="the disk is full"):
        store.apply(
            [
                Write("d/b.json", 2, expect=None),
                Write("d/a.json", 3, expect=ANY),
                Write("d/c.json", 4, expect=None),
            ]
        )
    assert written == ["b.json"]
    assert store.names() == ["d/a.json", "d/b.json"]
    assert (store.read_json("d/a.json"), store.read_json("d/b.json")) == (1, 2)


def test_directory_refuses_a_name_before_it_changes_a_file(tmp_path: Path) -> None:
    """The operating system refuses a file where a directory is, and a
    file under a file, with errors of its own and only when the write's
    turn comes. The store says it first, so a unit is not made in part."""
    store = DirectoryStore(tmp_path)
    store.write_bytes("d/main.py", b"", expect=None)
    store.write_json("d/checks/0001.json", {}, expect=None)
    for clash in (
        Write("d/checks", b"", expect=None),
        Write("d/main.py/x.json", {}, expect=None),
    ):
        with pytest.raises(BadName):
            store.apply([Write("d/first.json", 1, expect=None), clash])
        assert not (tmp_path / "d/first.json").exists()
    assert sorted(p.name for p in (tmp_path / "d").iterdir()) == ["checks", "main.py"]
    # A directory that holds no document is in the way all the same: one a
    # person made, one with a file that is no document, a file that no
    # legal name leads to.
    (tmp_path / "d/empty").mkdir()
    (tmp_path / "d/kept").mkdir()
    (tmp_path / "d/kept/README.md").write_text("a person's own\n")
    (tmp_path / "d/dangling").symlink_to(tmp_path / "nowhere")
    for name in ("d/empty", "d/kept", "d/dangling/x.txt"):
        with pytest.raises(BadName):
            store.write_bytes(name, b"", expect=ANY)
    # (the link that leads to no file is not listed: it cannot be read)
    assert store.names() == ["d/checks/0001.json", "d/main.py"]
    assert store.revision("d/dangling") is None
    assert (tmp_path / "d/kept/README.md").read_text() == "a person's own\n"
    # Under a directory that holds no document yet a document is written.
    store.write_json("d/empty/a.json", 1, expect=None)
    assert store.read_json("d/empty/a.json") == 1


def test_directory_does_not_list_a_file_that_has_no_legal_name(tmp_path: Path) -> None:
    store = DirectoryStore(tmp_path)
    store.write_json("caster/design.json", {}, expect=None)
    (tmp_path / "caster/README.md").write_text("a person's own\n")
    (tmp_path / "caster/_scratch.json").write_text("{}")
    (tmp_path / "Notes").mkdir()
    (tmp_path / "Notes/a.json").write_text("{}")
    assert store.names() == ["caster/design.json"]
    with pytest.raises(BadName):
        store.read("caster/README.md")
    # What is not a document is left where it is.
    store.delete("caster/design.json", expect=ANY)
    assert (tmp_path / "caster/README.md").read_text() == "a person's own\n"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    return imported
