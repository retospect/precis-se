"""The needs of the package (``precis_se.host``) and precis-mcp as the host
(``precis_se.host_precis``). No database.

Three things are held here:

- the interfaces and the precis-mcp host name the same operations;
- every operation hands on to the precis-mcp operation its table names, with
  exactly the arguments the caller gave, and that operation exists in the
  installed precis-mcp;
- a need that is not filled says so.
"""

from __future__ import annotations

import inspect
from contextlib import contextmanager, nullcontext
from importlib import import_module
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import psycopg
import pytest

from precis.dispatch import Hub
from precis.errors import BadInput, Unsupported
from precis.response import Response
from precis_se import host, host_precis, persist
from precis_se.host import Host, NotSetUp, host_of

NEED_PROTOCOLS = {
    "designs": host.Designs,
    "history": host.History,
    "states": host.States,
    "records": host.Records,
    "kinds": host.Kinds,
    "structures": host.Structures,
    "cad": host.Cad,
    "catalogue": host.Catalogue,
    "hexfold": host.Hexfold,
    "links": host.Links,
    "text": host.Text,
    "chat": host.Chat,
    "jobs": host.Jobs,
    "models": host.Models,
}

#: Store operations that precis-pcb adds; the package asks ``fills`` first.
FROM_PRECIS_PCB = {"pcb_load", "pcb_features_list"}


def _operations(cls: type) -> set[str]:
    return {
        name
        for name, member in vars(cls).items()
        if inspect.isfunction(member) and not name.startswith("_")
    }


class Recorder:
    """A store double: any operation exists and records its call."""

    def __init__(self, *, without: tuple[str, ...] = ()) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self._without = without
        self._prefix = ""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name in self._without:
            raise AttributeError(name)
        if name in ("chunks", "drafts"):
            part = Recorder()
            part.calls = self.calls
            part._prefix = f"{name}."
            return part

        def operation(*args: Any, **kwargs: Any) -> str:
            self.calls.append((self._prefix + name, args, kwargs))
            return f"result of {name}"

        return operation


def test_design_store_setting_is_read_on_access(monkeypatch):
    store = Recorder()
    adapter = host_of(store)
    for setting in (None, "", "sql"):
        if setting is None:
            monkeypatch.delenv("PRECIS_SE_DESIGNS", raising=False)
        else:
            monkeypatch.setenv("PRECIS_SE_DESIGNS", setting)
        for need in ("designs", "history", "states", "hexfold"):
            assert isinstance(getattr(adapter, need), host_precis.NEEDS[need])

    monkeypatch.setenv("PRECIS_SE_DESIGNS", "unknown")
    for need in ("designs", "history", "states", "hexfold"):
        with pytest.raises(BadInput, match="PRECIS_SE_DESIGNS.*sql.*documents"):
            getattr(adapter, need)


def test_precis_uses_the_documents_of_its_store(monkeypatch):
    from mcp_dispatch_store import MemoryStore

    from precis_se.catalogue_documents import DocumentHexfold
    from precis_se.design_documents import DocumentDesigns
    from precis_se.history_documents import DocumentHistory
    from precis_se.states_documents import DocumentStates
    from tests._things import ThingStore

    store = Recorder()
    documents = ThingStore(MemoryStore())
    factory = Mock(return_value=documents)
    monkeypatch.setattr(host_precis, "documents_for", None)
    host_precis.use_documents(factory)
    adapter = host_of(store)
    assert adapter.documents() is documents
    factory.assert_called_once_with(store)
    monkeypatch.setenv("PRECIS_SE_DESIGNS", "documents")
    for need, implementation in (
        ("designs", DocumentDesigns),
        ("history", DocumentHistory),
        ("states", DocumentStates),
        ("hexfold", DocumentHexfold),
    ):
        filled = getattr(adapter, need)
        assert isinstance(filled, implementation)
        assert filled.fills(*host_precis.NEEDS[need]._OPS)
        assert not filled.fills("unknown")
    record = adapter.designs.create(slug="wheel", title="Wheel", meta={})
    assert documents.read_json("designs/wheel/design.json")["title"] == "Wheel"
    assert documents.thing("wheel") == record.id
    wire = Mock(wraps=persist.tree_from_json)
    monkeypatch.setattr(persist, "tree_from_json", wire)
    assert adapter.designs.load(record.id).field_loader == "result of field_loader"
    assert wire.call_args.kwargs["store"] is store
    assert store.calls == [("field_loader", (), {})]


def test_precis_without_documents_still_supplies_records(monkeypatch):
    monkeypatch.setenv("PRECIS_SE_DESIGNS", "documents")
    monkeypatch.setattr(host_precis, "documents_for", Mock())
    host_precis.use_documents(None)
    adapter = host_of(Recorder())
    assert adapter.records.get("cad", "wheel") == "result of get_ref"
    message = (
        "this host hands se no documents yet: precis-mcp does not fill Host.documents"
    )
    for operation in (
        adapter.documents,
        lambda: adapter.designs.find("wheel"),
        lambda: adapter.history.list_revisions(1),
        lambda: adapter.states.list_scenarios(),
        lambda: adapter.hexfold.rows(),
    ):
        with pytest.raises(NotSetUp) as error:
            operation()
        assert str(error.value) == message


# ── the interfaces and the precis-mcp host agree ─────────────────────────


@pytest.mark.usefixtures("sql_adapter")
def test_the_host_has_one_attribute_per_need() -> None:
    assert set(host_precis.NEEDS) == set(NEED_PROTOCOLS)
    for need in NEED_PROTOCOLS:
        assert isinstance(
            getattr(host_precis.PrecisHost(None), need), host_precis.NEEDS[need]
        )


@pytest.mark.parametrize("need", sorted(NEED_PROTOCOLS))
def test_precis_fills_every_operation_of_the_need(need: str) -> None:
    declared = _operations(NEED_PROTOCOLS[need])
    filled = host_precis.NEEDS[need]
    assert _operations(filled) == declared
    document_only = {"restore"} if need == "designs" else set()
    assert set(filled._OPS) == declared - document_only
    for operation in document_only:
        assert not filled(Recorder()).fills(operation)
    for operation in sorted(declared):
        want = inspect.signature(getattr(NEED_PROTOCOLS[need], operation))
        got = inspect.signature(getattr(filled, operation))
        assert list(got.parameters) == list(want.parameters), (need, operation)
        assert [p.kind for p in got.parameters.values()] == [
            p.kind for p in want.parameters.values()
        ], (need, operation)


def test_the_store_of_precis_mcp_has_every_operation_named() -> None:
    from precis.store import Store
    from precis.store._chunks_ops import ChunkStore
    from precis.store._draft_ops import DraftStore

    parts = {"chunks": ChunkStore, "drafts": DraftStore}
    missing = []
    for need, filled in host_precis.NEEDS.items():
        for operation, target in filled._OPS.items():
            if target == "hub.sibling('job').put":
                from precis.handlers.job import JobHandler

                assert callable(Hub.sibling) and callable(JobHandler.put)
                continue
            if target.startswith("precis."):
                module, _, name = target.rpartition(".")
                assert callable(getattr(import_module(module), name))
                continue
            head, _, tail = target.partition(".")
            if head in FROM_PRECIS_PCB:
                continue
            if not hasattr(Store, head) or (tail and not hasattr(parts[head], tail)):
                missing.append(f"{need}.{operation} -> {target}")
    assert not missing


# ── each operation hands on what it was given ────────────────────────────

TX = object()

#: need, operation, positional, keywords -> store operation, positional, keywords
HANDED_ON = [
    ("designs", "find", ("d",), {}, "get_ref", (), {"kind": "se", "id": "d"}),
    (
        "designs",
        "find",
        (7,),
        {"include_retired": True, "tx": TX},
        "get_ref",
        (),
        {"kind": "se", "id": 7, "include_deleted": True, "conn": TX},
    ),
    (
        "designs",
        "newest",
        (),
        {"limit": 50},
        "list_refs",
        (),
        {"kind": "se", "order_by": "id_desc", "limit": 50},
    ),
    (
        "designs",
        "newest",
        (),
        {"limit": 5, "offset": 10},
        "list_refs",
        (),
        {"kind": "se", "order_by": "id_desc", "limit": 5, "offset": 10},
    ),
    (
        "designs",
        "create",
        (),
        {"slug": "d", "title": "D", "meta": {}},
        "insert_ref",
        (),
        {"kind": "se", "slug": "d", "title": "D", "meta": {}},
    ),
    (
        "designs",
        "create",
        (),
        {"slug": "d", "title": "D", "meta": {}, "tx": TX},
        "insert_ref",
        (),
        {"kind": "se", "slug": "d", "title": "D", "meta": {}, "conn": TX},
    ),
    (
        "designs",
        "stamp_meta",
        (3, {"k": 1}),
        {"tx": TX},
        "stamp_ref_meta",
        (3, {"k": 1}),
        {"conn": TX},
    ),
    ("records", "get", ("cad", "p"), {}, "get_ref", (), {"kind": "cad", "id": "p"}),
    (
        "records",
        "get",
        ("structure", 4),
        {"tx": TX, "include_retired": True},
        "get_ref",
        (),
        {"kind": "structure", "id": 4, "include_deleted": True, "conn": TX},
    ),
    ("records", "by_ids", ([1, 2],), {}, "fetch_refs_by_ids", ([1, 2],), {}),
    (
        "records",
        "newest",
        ("structure",),
        {"limit": 8},
        "list_refs",
        (),
        {"kind": "structure", "order_by": "id_desc", "limit": 8},
    ),
    (
        "records",
        "create",
        ("folder",),
        {"slug": None, "title": "t", "meta": {}, "tx": TX},
        "insert_ref",
        (),
        {"kind": "folder", "slug": None, "title": "t", "meta": {}, "conn": TX},
    ),
    (
        "records",
        "create",
        ("plaintext",),
        {"slug": "s", "title": "t", "meta": {}, "parent_id": 9, "tx": TX},
        "insert_ref",
        (),
        {
            "kind": "plaintext",
            "slug": "s",
            "title": "t",
            "meta": {},
            "parent_id": 9,
            "conn": TX,
        },
    ),
    ("records", "stamp_meta", (3, {"k": 1}), {}, "stamp_ref_meta", (3, {"k": 1}), {}),
    (
        "records",
        "patch_meta",
        (3, {"k": 1}),
        {"tx": TX},
        "update_ref",
        (3,),
        {"meta_patch": {"k": 1}, "conn": TX},
    ),
    ("records", "retire", (3,), {}, "retire_ref", (3,), {}),
    ("records", "retire", (3,), {"tx": TX}, "retire_ref", (3,), {"conn": TX}),
    ("records", "restore", (3,), {"tx": TX}, "restore_ref", (3,), {"conn": TX}),
    ("records", "resolve_handle", ("me5",), {}, "resolve_handle", ("me5",), {}),
    ("structures", "load", (3,), {}, "structure_load", (3,), {}),
    (
        "structures",
        "load",
        (3,),
        {"version": 2},
        "structure_load",
        (3,),
        {"version": 2},
    ),
    ("structures", "version", (3,), {}, "structure_version", (3,), {}),
    (
        "structures",
        "record_run",
        (3,),
        {"fidelity": "f", "n_steps": 1},
        "structure_record_run",
        (3,),
        {"fidelity": "f", "n_steps": 1},
    ),
    (
        "structures",
        "positions_snapshot",
        (3,),
        {},
        "structure_positions_snapshot",
        (3,),
        {},
    ),
    (
        "structures",
        "positions_snapshot",
        (3,),
        {"tx": TX},
        "structure_positions_snapshot",
        (3,),
        {"conn": TX},
    ),
    ("structures", "delete", (3,), {}, "structure_delete", (3,), {}),
    ("cad", "load", (3,), {}, "cad_load", (3,), {}),
    (
        "cad",
        "save",
        (),
        {"slug": "s", "title": "t", "spec": 1, "card_text": "c"},
        "cad_save",
        (),
        {"slug": "s", "title": "t", "spec": 1, "card_text": "c"},
    ),
    (
        "cad",
        "save",
        (),
        {"slug": "s", "title": "t", "spec": 1, "card_text": "c", "tx": TX},
        "cad_save",
        (),
        {"slug": "s", "title": "t", "spec": 1, "card_text": "c", "conn": TX},
    ),
    ("cad", "delete", (3,), {}, "cad_delete", (3,), {}),
    (
        "cad",
        "put_field",
        (3, "fld"),
        {"provenance": {"a": 1}},
        "put_field",
        (3, "fld"),
        {"provenance": {"a": 1}},
    ),
    ("cad", "field_loader", (), {}, "field_loader", (), {}),
    (
        "catalogue",
        "component_values",
        (3,),
        {},
        "component_current_spec_values",
        (3,),
        {},
    ),
    (
        "catalogue",
        "component_value",
        (3, "mass"),
        {},
        "component_current_spec_value",
        (3, "mass"),
        {},
    ),
    ("catalogue", "component_spec", ("mass",), {}, "component_spec_get", ("mass",), {}),
    ("catalogue", "material_values", (3,), {}, "material_values_for_ref", (3,), {}),
    ("catalogue", "material_property", ("e",), {}, "material_property_get", ("e",), {}),
    ("catalogue", "board", (3,), {}, "pcb_load", (3,), {}),
    ("catalogue", "board_features", (3,), {}, "pcb_features_list", (3,), {}),
    ("catalogue", "reaction_precedents", ("c",), {}, "rxn_precedent_count", ("c",), {}),
    (
        "catalogue",
        "taxon_start_nodes_reached",
        (3,),
        {},
        "taxon_start_nodes_reached",
        (3,),
        {},
    ),
    (
        "links",
        "of",
        (3,),
        {"direction": "in"},
        "links_for",
        (3,),
        {"direction": "in"},
    ),
    (
        "links",
        "of",
        (3,),
        {"direction": "out", "relation": "made-of"},
        "links_for",
        (3,),
        {"direction": "out", "relation": "made-of"},
    ),
    (
        "links",
        "add",
        (),
        {"src_ref_id": 1, "dst_ref_id": 2, "relation": "r", "meta": {}},
        "add_link",
        (),
        {"src_ref_id": 1, "dst_ref_id": 2, "relation": "r", "meta": {}},
    ),
    (
        "links",
        "add",
        (),
        {"src_ref_id": 1, "dst_ref_id": 2, "relation": "r", "set_by": "x", "tx": TX},
        "add_link",
        (),
        {"src_ref_id": 1, "dst_ref_id": 2, "relation": "r", "set_by": "x", "conn": TX},
    ),
    (
        "links",
        "remove",
        (),
        {"src_ref_id": 1, "dst_ref_id": 2, "relation": "r"},
        "remove_link",
        (),
        {"src_ref_id": 1, "dst_ref_id": 2, "relation": "r"},
    ),
    ("links", "neighbourhood", ("se", 3), {}, "neighbourhood", ("se", 3), {}),
    ("links", "tags", (3,), {}, "tags_for", (3,), {}),
    (
        "links",
        "add_tag",
        (3, "tag"),
        {"set_by": "system", "tx": TX},
        "add_tag",
        (3, "tag"),
        {"set_by": "system", "conn": TX},
    ),
    (
        "text",
        "search",
        (),
        {"q": "x", "kind": "se"},
        "chunks.search_chunks",
        (),
        {"q": "x", "kind": "se"},
    ),
    ("text", "bump_salience", ([1],), {}, "chunks.bump_salience", ([1],), {}),
    ("text", "chunks_of", (3,), {}, "chunks.list_chunks_for_ref", (3,), {}),
    (
        "text",
        "chunks_of",
        (3,),
        {"tx": TX},
        "chunks.list_chunks_for_ref",
        (3,),
        {"conn": TX},
    ),
    (
        "text",
        "insert_chunks",
        (3, ["c"]),
        {"replace": True, "tx": TX},
        "chunks.insert_chunks",
        (3, ["c"]),
        {"replace": True, "conn": TX},
    ),
    (
        "text",
        "create_draft",
        (),
        {"name": "n", "title": "t", "kind": "make"},
        "drafts.create_draft",
        (),
        {"name": "n", "title": "t", "kind": "make"},
    ),
    (
        "text",
        "add_draft_chunks",
        (),
        {"ref_id": 3, "text": "t"},
        "drafts.add_chunks",
        (),
        {"ref_id": 3, "text": "t"},
    ),
]


@pytest.mark.parametrize(
    ("need", "operation", "args", "kwargs", "target", "t_args", "t_kwargs"),
    HANDED_ON,
    ids=[f"{row[0]}.{row[1]}-{i}" for i, row in enumerate(HANDED_ON)],
)
@pytest.mark.usefixtures("sql_adapter")
def test_an_operation_hands_on_what_it_was_given(
    need: str,
    operation: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    target: str,
    t_args: tuple[Any, ...],
    t_kwargs: dict[str, Any],
) -> None:
    store = Recorder()
    result = getattr(getattr(host_of(store), need), operation)(*args, **kwargs)
    assert store.calls == [(target, t_args, t_kwargs)]
    if operation not in ("stamp_meta", "retire", "add_tag", "bump_salience"):
        assert result == f"result of {target.rpartition('.')[2]}"


#: Operations with no store operation behind them: they are a statement,
#: in persist.py for designs, catalogue_sql.py for hexfold, and
#: host_precis.py for the rest. Each is held by a test below; the names are checked against the
#: tables so that a new one cannot go untested.
BY_PERSIST = {
    ("designs", "uses"),
    ("designs", "set_ray_digests"),
    ("designs", "mutation"),
    ("designs", "load"),
    ("designs", "save"),
    ("designs", "retire"),
    ("designs", "provenance"),
    ("designs", "header"),
    ("designs", "set_header"),
    ("designs", "merge_meta"),
    ("designs", "slug_of"),
    ("designs", "block_uids"),
    ("designs", "overview"),
    ("designs", "completion_snapshot"),
}
BY_STATEMENT = {
    ("chat", "append_turn"),
    ("chat", "owns"),
    ("chat", "turns"),
    ("designs", "creation"),
    ("designs", "keep_run"),
    ("records", "kind_of"),
    ("catalogue", "design_tree_finding"),
    ("hexfold", "get"),
    ("hexfold", "put"),
    ("hexfold", "rows"),
    ("links", "targets"),
    ("structures", "pi_data"),
    ("text", "texts_of"),
    ("text", "next_ord"),
    ("text", "workspace_folders"),
    ("text", "workspace_files"),
}


BY_MODULE = {
    (need, operation)
    for need in ("history", "states")
    for operation in _operations(NEED_PROTOCOLS[need])
}


SNAPSHOT_OPERATIONS = {("history", "checkpoint"), ("history", "record_save")}


@pytest.mark.usefixtures("sql_adapter")
def test_snapshot_operations_read_the_stored_tree_and_pass_on_the_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = object()
    history = host_of(store).history
    module = host_precis.design_history
    assert history._OPS["checkpoint"] == "precis.design.history.save_checkpoint"
    assert history._OPS["record_save"] == "precis.design.history.record_revision"
    load = Mock()
    load.return_value.blocks = {"base": object()}
    payload = {"blocks": ["base"]}
    serialise = Mock(return_value=payload)
    save = Mock()
    monkeypatch.setattr(persist, "load_tree", load)
    monkeypatch.setattr(persist, "tree_to_json", serialise)
    monkeypatch.setattr(module, "save_checkpoint", save)
    assert history.checkpoint(3, label="before") is save.return_value
    load.assert_called_once_with(store, 3)
    serialise.assert_called_once_with(load.return_value)
    save.assert_called_once_with(store, 3, label="before", payload=payload)

    existing = Mock(return_value=[object()])
    record = Mock()
    monkeypatch.setattr(module, "list_revisions", existing)
    monkeypatch.setattr(module, "record_revision", record)
    assert history.record_save(3, ops=[{"op": "edit"}], turn="t", tx=TX) == 2
    existing.assert_called_once_with(store, 3, conn=TX)
    load.assert_called_with(store, 3, conn=TX)
    save.assert_called_with(
        store,
        3,
        label="rev-2",
        payload=payload,
        headline={"rev": 2, "blocks": 1},
        conn=TX,
    )
    record.assert_called_once_with(
        store,
        3,
        rev=2,
        ops=[{"op": "edit"}],
        turn="t",
        checkpoint_id=save.return_value.id,
        conn=TX,
    )


@pytest.mark.parametrize(("need", "name"), sorted(BY_MODULE - SNAPSHOT_OPERATIONS))
@pytest.mark.usefixtures("sql_adapter")
def test_design_module_operations_hand_on_the_store_and_arguments(
    need: str, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = object()
    adapter = getattr(host_of(store), need)
    module_name, _, function = adapter._OPS[name].rpartition(".")
    assert function == name
    module = import_module(module_name)
    signature = inspect.signature(getattr(module, name))
    params = list(signature.parameters.values())[1:]
    operation = getattr(adapter, name)

    assert adapter.fills(name)
    target = Mock()
    monkeypatch.setattr(module, name, target)
    args = [object() for p in params if p.kind == p.POSITIONAL_OR_KEYWORD]
    for include_optional in (False, True):
        kwargs = {
            p.name: object()
            for p in params
            if p.kind == p.KEYWORD_ONLY and (include_optional or p.default is p.empty)
        }
        given = dict(kwargs)
        if "conn" in given:
            given["tx"] = given.pop("conn")
        assert operation(*args, **given) is target.return_value
        target.assert_called_once_with(store, *args, **kwargs)
        target.reset_mock()

    monkeypatch.delattr(module, name)
    assert not adapter.fills(name)


def test_tag_shortcuts_check_both_lists_and_apply_in_their_own_transaction(monkeypatch):
    store = Recorder()
    links = host_of(store).links
    for additions, removals in ((["OPEN:review", ""], []), (["OPEN:review"], [""])):
        with pytest.raises(BadInput):
            links.check_tags("se", tags=additions, untags=removals)
    links.check_tags("se", tags=["OPEN:review"], untags=["OPEN:old"])
    assert store.calls == []
    apply = Mock(return_value=(1, 1))
    monkeypatch.setattr(links._OPS["apply_tags"], apply)
    assert links.apply_tags("se", 7, tags=["OPEN:review"], untags=["OPEN:old"]) == (
        1,
        1,
    )
    apply.assert_called_once_with(
        store, "se", 7, tags=["OPEN:review"], untags=["OPEN:old"]
    )


def test_every_operation_of_the_tables_is_exercised() -> None:
    by_table = {
        (need, operation): target
        for need, filled in host_precis.NEEDS.items()
        for operation, target in filled._OPS.items()
    }
    statements = {key for key, target in by_table.items() if target in ("pool", "tx")}
    assert statements == BY_PERSIST | BY_STATEMENT
    store_calls = {(row[0], row[1]) for row in HANDED_ON}
    composed = {
        ("kinds", "find"),
        ("structures", "save"),
        ("designs", "reference"),
        ("links", "check_tags"),
        ("links", "apply_tags"),
        ("jobs", "slice_budget_s"),
        ("jobs", "lane_has_waiters"),
        ("jobs", "queue"),
        ("jobs", "record"),
        ("models", "ask"),
        ("models", "embed"),
    }
    assert store_calls == set(by_table) - statements - BY_MODULE - composed


def test_kinds_find_maps_paper_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Mock(spec=Hub)
    kinds = host_of(hub).kinds
    handler = Mock()
    monkeypatch.setattr(kinds._OPS["find"], handler)
    handler.return_value.search_hits.return_value = [
        SimpleNamespace(uhandle="pa12", title="First", preview="excerpt"),
        SimpleNamespace(uhandle=None, slug="rim", title="Second", snippet="snippet"),
        SimpleNamespace(uhandle=None, slug=None, ref_id=14, title="Third", text="text"),
        SimpleNamespace(uhandle="pa15", title="Fourth"),
    ]
    assert kinds.fills("find")
    assert kinds.find(types=["paper"], q="rim", n=4) == [
        host.Item("pa12", "First", "excerpt"),
        host.Item("paper:rim", "Second", "snippet"),
        host.Item("14", "Third", "text"),
        host.Item("pa15", "Fourth", ""),
    ]
    handler.assert_called_once_with(hub=hub)
    handler.return_value.search_hits.assert_called_once_with(q="rim", page_size=4)
    with pytest.raises(Unsupported, match="patent"):
        kinds.find(types=["paper", "patent"])
    bare = host_of(Recorder()).kinds
    assert not bare.fills("find")
    with pytest.raises(NotSetUp, match=r"kinds\.find"):
        bare.find(types=["paper"])


def test_jobs_and_models_fill_what_the_handle_can_reach() -> None:
    from mcp_dispatch_store import MemoryStore

    from precis_se.design_documents import DocumentHost
    from tests._things import ThingStore

    store = Recorder()
    hub = Hub(store=store)
    bare = host_of(store)
    whole = host_of(hub)
    assert whole.store is store and whole.hub is hub
    assert whole.jobs.fills("queue", "record") and whole.models.fills("ask", "embed")
    assert bare.jobs.fills("record") and bare.models.fills("ask")
    assert not bare.jobs.fills("queue") and not bare.models.fills("embed")
    with pytest.raises(NotSetUp, match=r"jobs\.queue"):
        bare.jobs.queue(
            job_type="run", executor="worker", parent_id=3, params={}, idem_key="k"
        )
    with pytest.raises(NotSetUp, match=r"models\.embed"):
        bare.models.embed("query")
    documents = DocumentHost(ThingStore(MemoryStore()))
    for need, name in (
        (documents.jobs, "queue"),
        (documents.jobs, "record"),
        (documents.models, "ask"),
        (documents.models, "embed"),
    ):
        assert not need.fills(name)
        with pytest.raises(NotSetUp, match=name):
            getattr(need, name)


@pytest.mark.parametrize(("ref_id", "reused"), [(17, True), (21, False), (None, None)])
def test_queue_hands_on_the_job_and_returns_its_receipt(ref_id, reused) -> None:
    job = Mock()
    job.put.return_value = Response(body="job reply", ref_id=ref_id, reused=reused)
    jobs = host_of(Hub(store=Recorder(), handlers={"job": job})).jobs
    assert jobs._OPS["queue"] == "hub.sibling('job').put"
    args = dict(
        job_type="run", executor="worker", parent_id=3, params={"n": 2}, idem_key="k"
    )
    assert jobs.queue(**args) == host.Queued("job reply", ref_id, bool(reused))
    job.put.assert_called_once_with(**args)
    job.put.side_effect = ValueError("queue unavailable")
    with pytest.raises(ValueError, match="queue unavailable"):
        jobs.queue(**args)


@pytest.mark.parametrize("with_tx", [True, False])
def test_record_mints_the_job_in_one_transaction(with_tx, monkeypatch) -> None:
    store = Mock()
    store.tx.return_value = nullcontext(TX)
    jobs = host_of(store).jobs
    assert jobs._OPS["record"] == "precis.workers._mint.mint_background_job"
    mint = Mock()
    monkeypatch.setattr(jobs._OPS["record"], mint)
    args = dict(
        job_type="ws_run",
        executor="job_inproc",
        title="scratch import",
        status="succeeded",
    )
    assert jobs.record(**args, **({"tx": TX} if with_tx else {})) is mint.return_value
    mint.assert_called_once_with(store, conn=TX, **args)
    assert store.tx.call_count == (0 if with_tx else 1)


@pytest.mark.parametrize("with_ref", [True, False])
def test_ask_hands_on_the_request_and_returns_the_answer(with_ref, monkeypatch) -> None:
    from precis.utils.llm.router import LlmRequest, LlmResult, Tier

    models = host_of(Recorder()).models
    assert models._OPS["ask"] == "precis.utils.llm.router.route"
    data = {"kind": "question"} if with_ref else None
    error = None if with_ref else "unavailable"
    result = LlmResult(
        text="reply",
        data=data,
        error=error,
        tier=Tier.BIG,
        model="model",
        cost_usd=None,
        turns_used=None,
    )
    route = Mock(return_value=result)
    monkeypatch.setattr(models._OPS["ask"], route)
    options = dict(tools_needed=False, timeout_s=120.0, disallowed_tools=("WebFetch",))
    if with_ref:
        options["ref_id"] = 3
    assert models.ask(
        tier="big", source="design-chat", prompt="question", **options
    ) == host.Answer("reply", data, error)
    route.assert_called_once_with(
        LlmRequest(tier=Tier.BIG, source="design-chat", prompt="question", **options)
    )
    assert route.call_args.args[0].tier is Tier.BIG


def test_a_hub_over_another_host_gives_that_host() -> None:
    """A hub whose store is a host of documents is not precis-mcp's: the
    host answers as it is, and queues no job through the hub."""
    from mcp_dispatch_store import MemoryStore

    from precis_se.design_documents import DocumentHost
    from tests._things import ThingStore

    documents = DocumentHost(ThingStore(MemoryStore()))
    assert host_of(Hub(store=documents)) is documents
    with pytest.raises(NotSetUp):
        _ = host_of(Hub(store=documents)).jobs.queue


def test_embed_uses_the_hubs_embedder_and_returns_its_vector(monkeypatch) -> None:
    hub = Hub(store=Recorder())
    models = host_of(hub).models
    assert models._OPS["embed"] == "precis.utils.embed_query.embed_query"
    assert models.embed("query") is None
    hub.embedder = Mock()
    vector = [0.1, 0.3]
    embed_query = Mock(return_value=vector)
    monkeypatch.setattr(models._OPS["embed"], embed_query)
    assert models.embed("query") is vector
    embed_query.assert_called_once_with(hub.embedder, "query")


@pytest.mark.parametrize(
    ("method", "options"),
    [("search", {}), ("search", {"wants": {"length": 1}}), ("search_hits", {})],
)
def test_handler_searches_hand_the_hubs_vector_to_the_store(
    method, options, monkeypatch
):
    from precis_se.handler import SeHandler

    store = Mock()
    store.chunks.search_chunks.return_value = []
    vector = [0.2, 0.1]
    embedder = Mock()
    embedder.embed_one.return_value = vector
    handler = SeHandler(hub=Hub(store=store, embedder=embedder))
    monkeypatch.setattr("precis_se.library.render_search", Mock(return_value="matches"))
    getattr(handler, method)(q="wheel", **options)
    embedder.embed_one.assert_called_once_with("wheel")
    store.chunks.search_chunks.assert_called_once()
    assert store.chunks.search_chunks.call_args.kwargs["query_vec"] is vector


@pytest.mark.usefixtures("sql_adapter")
def test_the_tree_operations_are_persist_s_looked_up_when_called(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A test that replaces ``persist.load_tree`` must reach every reader of
    a tree, so the host looks the function up at the call. A replacement is
    often written to take the store and the id only: ``tx`` is handed on
    only when it was given."""
    store = object()
    seen: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def note(name: str) -> Any:
        def replacement(*args: Any, **kwargs: Any) -> str:
            seen.append((name, args, kwargs))
            return name

        return replacement

    for name in (
        "load_tree",
        "save_tree",
        "retire_design",
        "design_uses",
        "set_ray_digests",
        "provenance_rows",
        "design_header",
        "set_design_header",
        "merge_design_meta",
        "design_slug",
        "block_uids",
        "design_overview",
    ):
        monkeypatch.setattr(persist, name, note(name))
    monkeypatch.setattr(
        "precis_se.completion.se_completion_snapshot", note("se_completion_snapshot")
    )

    @contextmanager
    def mutation(*args: Any) -> Any:
        seen.append(("tree_mutation", args, {}))
        yield TX

    monkeypatch.setattr(persist, "tree_mutation", mutation)

    designs = host_of(store).designs
    assert designs.load(3) == "load_tree"
    designs.load(3, tx=TX)
    with designs.mutation(3) as tx:
        assert tx is TX
    designs.save(ref_id=3, tree="tree", card_text="card")
    designs.save(ref_id=3, tree="tree", card_text="card", tx=TX)
    assert designs.uses("cad", "x") == "design_uses"
    designs.uses("structure", "x", tx=TX)
    designs.set_ray_digests(3, block="b", ray="r", digests=[], tx=TX)
    assert designs.retire(3) == "retire_design"
    designs.provenance()
    designs.provenance(ref_id=3, margin_only=True)
    assert designs.header(3) == "design_header"
    designs.header(3, tx=TX)
    designs.set_header(3, title="T", meta={"k": 1}, tx=TX)
    designs.merge_meta(3, {"k": 1}, tx=TX)
    assert designs.slug_of(3) == "design_slug"
    assert designs.block_uids(3) == "block_uids"
    assert designs.overview(limit=9) == "design_overview"
    assert designs.completion_snapshot(3) == "se_completion_snapshot"
    designs.completion_snapshot(3, tx=TX)
    assert seen == [
        ("load_tree", (store, 3), {}),
        ("load_tree", (store, 3), {"conn": TX}),
        ("tree_mutation", (store, 3), {}),
        ("save_tree", (store,), {"ref_id": 3, "tree": "tree", "card_text": "card"}),
        (
            "save_tree",
            (store,),
            {"ref_id": 3, "tree": "tree", "card_text": "card", "conn": TX},
        ),
        ("design_uses", (store, "cad", "x"), {}),
        ("design_uses", (store, "structure", "x"), {"conn": TX}),
        (
            "set_ray_digests",
            (3,),
            {"block": "b", "ray": "r", "digests": [], "conn": TX},
        ),
        ("retire_design", (store, 3), {}),
        ("provenance_rows", (store,), {}),
        ("provenance_rows", (store,), {"ref_id": 3, "margin_only": True}),
        ("design_header", (store, 3), {}),
        ("design_header", (store, 3), {"conn": TX}),
        ("set_design_header", (store, 3), {"title": "T", "meta": {"k": 1}, "conn": TX}),
        ("merge_design_meta", (store, 3, {"k": 1}), {"conn": TX}),
        ("design_slug", (store, 3), {}),
        ("block_uids", (store, 3), {}),
        ("design_overview", (store,), {"limit": 9}),
        ("se_completion_snapshot", (store, 3), {}),
        ("se_completion_snapshot", (store, 3), {"conn": TX}),
    ]


# ── the statements ───────────────────────────────────────────────────────


class Statements:
    """A connection double: it records each statement and answers with the
    rows queued for it."""

    def __init__(self, *answers: list[tuple[Any, ...]]) -> None:
        self.answers = list(answers)
        self.ran: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Statements:
        self.ran.append((" ".join(sql.split()), params))
        self._rows = self.answers.pop(0) if self.answers else []
        return self

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class Pooled:
    """A store double with a pool only: every connection it lends is the
    same :class:`Statements`, and it counts how many it lent."""

    def __init__(self, conn: Statements) -> None:
        self.conn = conn
        self.lent = 0
        self.pool = self

    @contextmanager
    def connection(self) -> Any:
        self.lent += 1
        yield self.conn


@pytest.mark.parametrize("with_job", [False, True])
@pytest.mark.usefixtures("sql_adapter")
def test_keep_run_writes_the_import_chunks_on_one_connection(with_job):
    from precis_geom import trace_schema

    store = Recorder()
    tx = Statements([(7,)])
    trace = {"schema": 1, "run": {}, "frames": []} if with_job else None
    home = 4 if with_job else 3
    host_of(store).designs.keep_run(
        3,
        workspace="wheel",
        manifest="the manifest",
        trace=trace,
        truncated=with_job,
        run_job=4 if with_job else None,
        tx=tx,
    )
    assert tx.ran[0][1] == (home,)
    [(method, (target, chunks), kwargs)] = store.calls
    assert (method, target, kwargs) == ("chunks.insert_chunks", home, {"conn": tx})
    expected = [
        (7, "the manifest", {"chunk_kind": "ws_manifest", "workspace": "wheel"})
    ]
    if with_job:
        expected.append(
            (
                8,
                trace_schema.dumps(trace),
                {"chunk_kind": "ws_trace", "workspace": "wheel", "truncated": True},
            )
        )
    assert [(c.ord, c.text, c.meta) for c in chunks] == expected


def test_the_statements_of_the_precis_host() -> None:
    conn = Statements(
        [("cad",)],
        [],
        [(41,)],
        [],
        [(5,), (9,)],
        [(7,)],
        [(11, {"workspace": {"slug": "w"}}), (12, None)],
        [(21, "a/b.py"), (22, None)],
    )
    store = Pooled(conn)
    host = host_of(store)
    assert host.records.kind_of(3) == "cad"
    assert host.records.kind_of(4) is None
    assert host.catalogue.design_tree_finding("n1") == 41
    assert host.catalogue.design_tree_finding("n2") is None
    assert host.links.targets(3, "related-to") == [5, 9]
    assert host.text.next_ord(3) == 7
    assert host.text.workspace_folders("w") == [
        (11, {"workspace": {"slug": "w"}}),
        (12, None),
    ]
    assert host.text.workspace_files(11) == [(21, "a/b.py"), (22, None)]
    assert store.lent == 8
    assert [params for _, params in conn.ran] == [
        (3,),
        (4,),
        ("n1",),
        ("n2",),
        (3, "related-to"),
        (3,),
        (False, "w", "ws-w"),
        (11,),
    ]
    assert conn.ran[4][0] == (
        "SELECT dst_ref_id FROM links WHERE src_ref_id=%s AND relation=%s "
        "ORDER BY dst_ref_id"
    )


@pytest.mark.usefixtures("sql_adapter")
def test_hexfold_uses_the_callers_connection_or_one_unit_of_its_own():
    class Store(Pooled):
        tx = Pooled.connection

    row = dict(
        key_hash="abc",
        zone="edge",
        key={},
        row={"k": 1},
        source="measured",
        hexfold_version="v",
    )
    stored = ("edge", row["row"])
    for caller_owns in (True, False):
        conn = Statements([], [], [stored], [stored])
        store = Store(conn)
        catalogue = host_of(store).hexfold
        tx = conn if caller_owns else None
        catalogue.put([row, row], force=caller_owns, tx=tx)
        assert catalogue.get("abc", tx=tx) == stored
        assert catalogue.rows(
            zone="edge", source="measured", without_source="forced", tx=tx
        ) == [stored]
        assert store.lent == (0 if caller_owns else 3)
        for sql, params in conn.ran[:2]:
            assert ("DO UPDATE SET" if caller_owns else "DO NOTHING") in sql
            assert tuple(getattr(p, "obj", p) for p in params) == (
                "abc",
                "edge",
                {},
                {"k": 1},
                "measured",
                "v",
            )
        assert conn.ran[2][1] == ("abc",)
        assert conn.ran[3] == (
            "SELECT zone, row_json FROM se_hexfold_catalogue WHERE zone = %s "
            "AND source = %s AND source <> %s ORDER BY key_hash",
            ("edge", "measured", "forced"),
        )


def test_the_statements_a_loaded_tree_asks_by() -> None:
    """The stored pi perception of a structure and the texts of a record's
    chunks: what the resolvers of a loaded tree read."""
    conn = Statements([({"rings": [[0, 1, 2]]},)], [], [("newest",), ("older",)])
    store = Pooled(conn)
    host = host_of(store)
    assert host.structures.pi_data(3, "k1") == {"rings": [[0, 1, 2]]}
    assert host.structures.pi_data(3, "k2") is None
    assert host.text.texts_of(3, "ws_trace") == ["newest", "older"]
    assert [params for _, params in conn.ran] == [
        (3, "k1"),
        (3, "k2"),
        (3, "ws_trace"),
    ]
    assert conn.ran[2][0] == (
        "SELECT text FROM chunks WHERE ref_id = %s AND chunk_kind = %s "
        "ORDER BY ord DESC"
    )


@pytest.mark.usefixtures("sql_adapter")
def test_reobserve_without_the_rays_table_reads_only_the_catalog() -> None:
    from precis_se.rays import reobserve_rays

    class Connection(Statements):
        @contextmanager
        def cursor(self):
            yield self

    conn = Connection([(False,)])
    assert reobserve_rays(host_of(Pooled(conn)), "sheet") == []
    assert conn.ran == [("SELECT to_regclass('se_rays') IS NOT NULL AS ok", ())]


def test_a_database_without_the_pi_table_has_no_pi_data() -> None:
    class NoTable(Statements):
        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Statements:
            raise psycopg.errors.UndefinedTable("structure_pi")

    assert host_of(Pooled(NoTable())).structures.pi_data(3, "k") is None


def test_a_statement_runs_in_the_unit_of_work_it_is_given() -> None:
    """With ``tx=`` the statement runs on that token and no connection is
    taken from the pool; ``for_update`` holds the rows it read."""
    tx = Statements([(5,)], [(0,)], [], [])
    store = Pooled(Statements())
    host = host_of(store)
    assert host.links.targets(3, "related-to", for_update=True, tx=tx) == [5]
    assert host.text.next_ord(3, tx=tx) == 0
    assert host.text.workspace_folders("w", tx=tx) == []
    assert host.text.workspace_files(11, tx=tx) == []
    assert store.lent == 0
    assert tx.ran[0][0].endswith("ORDER BY dst_ref_id FOR UPDATE")
    assert not host.links.targets(3, "r", for_update=False, tx=Statements())


def test_jobs_query_the_lane_on_connections_the_adapter_opens(monkeypatch):
    store = Pooled(Statements())
    jobs = host_of(store).jobs
    budget = Mock(return_value=4.5)
    waiters = Mock(return_value=True)
    monkeypatch.setattr(jobs._OPS["slice_budget_s"], budget)
    monkeypatch.setattr(jobs._OPS["lane_has_waiters"], waiters)
    assert jobs.fills("slice_budget_s", "lane_has_waiters")
    assert jobs.slice_budget_s("worker") == 4.5
    assert jobs.lane_has_waiters(executor="worker", node=None, exclude=12)
    budget.assert_called_once_with(store.conn, "worker")
    waiters.assert_called_once_with(
        store.conn, executor="worker", node=None, exclude_ref_id=12
    )
    assert store.lent == 2


def test_plain_structure_save_only_writes_the_scene():
    store = Mock()
    store.tx.return_value = nullcontext(TX)
    store.structure_save.return_value = (Mock(), False)
    assert (
        host_of(store).structures.save(slug="tube") == store.structure_save.return_value
    )
    store.tx.assert_called_once_with()
    store.structure_save.assert_called_once_with(slug="tube", conn=TX)
    store.structure_positions_snapshot.assert_not_called()
    store.stamp_ref_meta.assert_not_called()
    store.add_tag.assert_not_called()


def test_structure_save_finishes_and_tags_on_its_write_connection():
    from precis.store.types import Tag

    store = Mock()
    ref = Mock(id=7)
    store.structure_save.return_value = (ref, True)
    store.tx.return_value = nullcontext(TX)
    structures = host_of(store).structures
    finish = Mock(return_value={"receipt": "bound"})
    assert structures.save(slug="tube", tags=["terminated:h"], finish=finish) == (
        ref,
        True,
    )
    store.tx.assert_called_once_with()
    store.structure_save.assert_called_once_with(slug="tube", conn=TX)
    store.structure_positions_snapshot.assert_called_once_with(7, conn=TX)
    finish.assert_called_once_with(store.structure_positions_snapshot.return_value)
    store.stamp_ref_meta.assert_called_once_with(7, {"receipt": "bound"}, conn=TX)
    store.add_tag.assert_called_once_with(
        7, Tag.parse("terminated:h"), set_by="system", conn=TX
    )


@pytest.mark.sql_designs
def test_the_statements_on_the_row_of_a_design() -> None:
    """persist.py's statements on the record of a design: what each sends
    and what it makes of the answer. Their SQL runs in the database tests
    of the handler, the importers and the pages."""
    conn = Statements(
        [("Box", {"description": "d"})],
        [("Bare", None)],
        [],
        [],
        [],
        [("box-3",)],
        [],
        [(7, "lid"), (8, "base")],
        [(3, "box-3", "Box", 2, "2026-12-05"), (2, "old", None, 0, "2026-12-01")],
    )
    store = Pooled(conn)
    assert persist.design_header(store, 3) == ("Box", {"description": "d"})
    assert persist.design_header(store, 4) == ("Bare", {})
    assert persist.design_header(store, 5) is None
    persist.set_design_header(store, 3, title="T", meta={"k": 1})
    persist.merge_design_meta(store, 3, {"k": 2})
    assert persist.design_slug(store, 3) == "box-3"
    assert persist.design_slug(store, 4) is None
    assert persist.block_uids(store, 3) == {"lid": 7, "base": 8}
    assert persist.design_overview(store, limit=50) == [
        {
            "ref_id": 3,
            "slug": "box-3",
            "title": "Box",
            "n_blocks": 2,
            "updated_at": "2026-12-05",
        },
        {
            "ref_id": 2,
            "slug": "old",
            "title": None,
            "n_blocks": 0,
            "updated_at": "2026-12-01",
        },
    ]
    assert store.lent == 9
    sent = [tuple(getattr(p, "obj", p) for p in params) for _, params in conn.ran]
    assert sent == [
        (3,),
        (4,),
        (5,),
        ("T", {"k": 1}, 3),
        ({"k": 2}, 3),
        (3,),
        (4,),
        (3,),
        (50,),
    ]
    assert conn.ran[3][0] == "UPDATE refs SET title = %s, meta = %s WHERE ref_id = %s"
    assert conn.ran[4][0] == "UPDATE refs SET meta = meta || %s WHERE ref_id = %s"

    tx = Statements([("In", {})], [], [])
    assert persist.design_header(store, 3, conn=tx) == ("In", {})
    persist.set_design_header(store, 3, title="T", meta={}, conn=tx)
    persist.merge_design_meta(store, 3, {}, conn=tx)
    assert store.lent == 9
    assert len(tx.ran) == 3


# ── what a host fills ────────────────────────────────────────────────────


def test_fills_asks_the_store_for_the_operation_behind_the_name() -> None:
    whole = host_of(Recorder())
    assert whole.catalogue.fills("board", "board_features")
    assert whole.text.fills("search", "create_draft")
    part = host_of(Recorder(without=("pcb_load", "chunks")))
    assert not part.catalogue.fills("board")
    assert part.catalogue.fills("component_values")
    assert not part.text.fills("search")
    assert part.text.fills("create_draft")
    with pytest.raises(KeyError):
        whole.catalogue.fills("no-such-operation")


def test_a_host_passes_through_and_a_store_is_wrapped() -> None:
    class Mine(Host):
        pass

    mine = Mine()
    assert host_of(mine) is mine
    store = Recorder()
    wrapped = host_of(store)
    assert isinstance(wrapped, host_precis.PrecisHost)
    assert wrapped.store is store


def test_a_need_that_is_not_filled_says_which() -> None:
    bare = Host()
    for need in NEED_PROTOCOLS:
        assert not getattr(bare, need).fills("anything")
    with pytest.raises(NotSetUp, match=r"keeps no structures: structures\.load"):
        bare.structures.load(3)
