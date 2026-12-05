"""precis-mcp as the host: every need of :mod:`precis_se.host` filled from
precis-mcp's store.

Each operation hands on to one operation of the store, named in the
``_OPS`` table of its need. An argument the caller did not give is not
handed on either, so a store that takes fewer arguments than precis-mcp's
(a read-only one, a double in a test) is asked for exactly what the caller
asked. Two arguments are renamed on the way: ``tx`` is the store's
``conn``, ``include_retired`` its ``include_deleted``.

The designs are the rows of the ``se_*`` tables: :class:`_Designs` hands
the tree operations to :mod:`precis_se.persist`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any, ClassVar

from precis_se import persist
from precis_se.host import Host, Tx

if TYPE_CHECKING:
    from precis_se.ops import SeTree

#: The default of an argument the caller did not give.
_UNSET: Any = object()


def _given(**arguments: Any) -> dict[str, Any]:
    """The arguments that were given, by the store's name for each."""
    return {name: value for name, value in arguments.items() if value is not _UNSET}


class _Need:
    """One need, filled from the store."""

    __slots__ = ("_store",)

    #: operation of the need -> the attribute of the store it hands on to
    #: (dotted when it is an operation of a part of the store)
    _OPS: ClassVar[dict[str, str]] = {}

    def __init__(self, store: Any) -> None:
        self._store = store

    def fills(self, *operations: str) -> bool:
        return all(self._has(self._OPS[op]) for op in operations)

    def _has(self, dotted: str) -> bool:
        target = self._store
        for name in dotted.split("."):
            if not hasattr(target, name):
                return False
            target = getattr(target, name)
        return True


class _Designs(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "find": "get_ref",
        "newest": "list_refs",
        "create": "insert_ref",
        "stamp_meta": "stamp_ref_meta",
        "mutation": "tx",
        "load": "pool",
        "save": "tx",
        "retire": "tx",
        "provenance": "pool",
    }

    def find(
        self, design: int | str, *, include_retired: bool = _UNSET, tx: Tx = _UNSET
    ) -> Any:
        return self._store.get_ref(
            kind="se", id=design, **_given(include_deleted=include_retired, conn=tx)
        )

    def newest(self, *, limit: int, offset: int = _UNSET) -> list[Any]:
        return self._store.list_refs(
            kind="se", order_by="id_desc", limit=limit, **_given(offset=offset)
        )

    def create(
        self, *, slug: str, title: str, meta: dict[str, Any], tx: Tx = _UNSET
    ) -> Any:
        return self._store.insert_ref(
            kind="se", slug=slug, title=title, meta=meta, **_given(conn=tx)
        )

    def stamp_meta(
        self, ref_id: int, updates: dict[str, Any], *, tx: Tx = _UNSET
    ) -> None:
        self._store.stamp_ref_meta(ref_id, updates, **_given(conn=tx))

    # The tree: persist.py, looked up when called so that a test that
    # replaces one of its functions replaces it here too.

    def mutation(self, ref_id: int) -> AbstractContextManager[Tx]:
        return persist.tree_mutation(self._store, ref_id)

    def load(self, ref_id: int, *, tx: Tx = _UNSET) -> SeTree:
        return persist.load_tree(self._store, ref_id, **_given(conn=tx))

    def save(
        self, *, ref_id: int, tree: SeTree, card_text: str, tx: Tx = _UNSET
    ) -> None:
        persist.save_tree(
            self._store,
            ref_id=ref_id,
            tree=tree,
            card_text=card_text,
            **_given(conn=tx),
        )

    def retire(self, ref_id: int) -> tuple[int, list[str], dict[str, str]]:
        return persist.retire_design(self._store, ref_id)

    def provenance(
        self, *, ref_id: int | None = _UNSET, margin_only: bool = _UNSET
    ) -> list[dict[str, Any]]:
        return persist.provenance_rows(
            self._store, **_given(ref_id=ref_id, margin_only=margin_only)
        )


class _Records(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "get": "get_ref",
        "by_ids": "fetch_refs_by_ids",
        "newest": "list_refs",
        "create": "insert_ref",
        "stamp_meta": "stamp_ref_meta",
        "patch_meta": "update_ref",
        "retire": "retire_ref",
        "restore": "restore_ref",
    }

    def get(
        self,
        kind: str,
        id: int | str,
        *,
        include_retired: bool = _UNSET,
        tx: Tx = _UNSET,
    ) -> Any:
        return self._store.get_ref(
            kind=kind, id=id, **_given(include_deleted=include_retired, conn=tx)
        )

    def by_ids(self, ids: Iterable[int]) -> dict[int, Any]:
        return self._store.fetch_refs_by_ids(ids)

    def newest(self, kind: str, *, limit: int, offset: int = _UNSET) -> list[Any]:
        return self._store.list_refs(
            kind=kind, order_by="id_desc", limit=limit, **_given(offset=offset)
        )

    def create(
        self,
        kind: str,
        *,
        slug: str | None,
        title: str,
        meta: dict[str, Any],
        parent_id: int | None = _UNSET,
        tx: Tx = _UNSET,
    ) -> Any:
        return self._store.insert_ref(
            kind=kind,
            slug=slug,
            title=title,
            meta=meta,
            **_given(parent_id=parent_id, conn=tx),
        )

    def stamp_meta(
        self, ref_id: int, updates: dict[str, Any], *, tx: Tx = _UNSET
    ) -> None:
        self._store.stamp_ref_meta(ref_id, updates, **_given(conn=tx))

    def patch_meta(self, ref_id: int, patch: dict[str, Any], *, tx: Tx = _UNSET) -> Any:
        return self._store.update_ref(ref_id, meta_patch=patch, **_given(conn=tx))

    def retire(self, ref_id: int, *, tx: Tx = _UNSET) -> None:
        self._store.retire_ref(ref_id, **_given(conn=tx))

    def restore(self, ref_id: int, *, tx: Tx = _UNSET) -> bool:
        return self._store.restore_ref(ref_id, **_given(conn=tx))


class _Structures(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "load": "structure_load",
        "save": "structure_save",
        "version": "structure_version",
        "record_run": "structure_record_run",
        "positions_snapshot": "structure_positions_snapshot",
        "delete": "structure_delete",
    }

    def load(self, ref_id: int, *, version: int | None = _UNSET) -> tuple[Any, Any]:
        return self._store.structure_load(ref_id, **_given(version=version))

    def save(self, *, tx: Tx = _UNSET, **fields: Any) -> tuple[Any, bool]:
        return self._store.structure_save(**fields, **_given(conn=tx))

    def version(self, ref_id: int) -> int:
        return self._store.structure_version(ref_id)

    def record_run(self, ref_id: int, **run: Any) -> Any:
        return self._store.structure_record_run(ref_id, **run)

    def positions_snapshot(self, ref_id: int, *, tx: Tx = _UNSET) -> Any:
        return self._store.structure_positions_snapshot(ref_id, **_given(conn=tx))

    def delete(self, ref_id: int) -> int:
        return self._store.structure_delete(ref_id)


class _Cad(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "load": "cad_load",
        "save": "cad_save",
        "delete": "cad_delete",
        "put_field": "put_field",
        "field_loader": "field_loader",
    }

    def load(self, ref_id: int) -> tuple[Any, Any]:
        return self._store.cad_load(ref_id)

    def save(
        self, *, slug: str, title: str, spec: Any, card_text: str, tx: Tx = _UNSET
    ) -> tuple[Any, bool, int]:
        return self._store.cad_save(
            slug=slug, title=title, spec=spec, card_text=card_text, **_given(conn=tx)
        )

    def delete(self, ref_id: int) -> int:
        return self._store.cad_delete(ref_id)

    def put_field(
        self, ref_id: int, field: Any, *, provenance: dict[str, Any] | None = _UNSET
    ) -> str:
        return self._store.put_field(ref_id, field, **_given(provenance=provenance))

    def field_loader(self) -> Callable[..., Any]:
        return self._store.field_loader()


class _Catalogue(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "component_values": "component_current_spec_values",
        "component_value": "component_current_spec_value",
        "component_spec": "component_spec_get",
        "material_values": "material_values_for_ref",
        "material_property": "material_property_get",
        "board": "pcb_load",
        "board_features": "pcb_features_list",
        "reaction_precedents": "rxn_precedent_count",
        "taxon_start_nodes_reached": "taxon_start_nodes_reached",
    }

    def component_values(self, ref_id: int) -> dict[str, Any]:
        return self._store.component_current_spec_values(ref_id)

    def component_value(self, ref_id: int, spec_id: str) -> Any:
        return self._store.component_current_spec_value(ref_id, spec_id)

    def component_spec(self, spec_id: str) -> Any:
        return self._store.component_spec_get(spec_id)

    def material_values(self, ref_id: int) -> list[dict[str, Any]]:
        return self._store.material_values_for_ref(ref_id)

    def material_property(self, prop_id: str) -> dict[str, Any] | None:
        return self._store.material_property_get(prop_id)

    def board(self, ref_id: int) -> dict[str, Any]:
        return self._store.pcb_load(ref_id)

    def board_features(self, ref_id: int) -> list[Any]:
        return self._store.pcb_features_list(ref_id)

    def reaction_precedents(self, reaction_class: str) -> tuple[int, int]:
        return self._store.rxn_precedent_count(reaction_class)

    def taxon_start_nodes_reached(self, ref_id: int) -> list[int]:
        return self._store.taxon_start_nodes_reached(ref_id)


class _Links(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "of": "links_for",
        "add": "add_link",
        "remove": "remove_link",
        "neighbourhood": "neighbourhood",
        "tags": "tags_for",
        "add_tag": "add_tag",
    }

    def of(
        self, ref_id: int, *, direction: str = _UNSET, relation: Any = _UNSET
    ) -> list[Any]:
        return self._store.links_for(
            ref_id, **_given(direction=direction, relation=relation)
        )

    def add(self, *, tx: Tx = _UNSET, **link: Any) -> Any:
        return self._store.add_link(**link, **_given(conn=tx))

    def remove(self, *, src_ref_id: int, dst_ref_id: int, relation: Any) -> int:
        return self._store.remove_link(
            src_ref_id=src_ref_id, dst_ref_id=dst_ref_id, relation=relation
        )

    def neighbourhood(self, kind: str, ref_id: int) -> Any:
        return self._store.neighbourhood(kind, ref_id)

    def tags(self, ref_id: int) -> list[Any]:
        return self._store.tags_for(ref_id)

    def add_tag(self, ref_id: int, tag: Any, *, set_by: str, tx: Tx = _UNSET) -> None:
        self._store.add_tag(ref_id, tag, set_by=set_by, **_given(conn=tx))


class _Text(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "search": "chunks.search_chunks",
        "bump_salience": "chunks.bump_salience",
        "chunks_of": "chunks.list_chunks_for_ref",
        "insert_chunks": "chunks.insert_chunks",
        "create_draft": "drafts.create_draft",
        "add_draft_chunks": "drafts.add_chunks",
    }

    def search(self, **query: Any) -> list[Any]:
        return self._store.chunks.search_chunks(**query)

    def bump_salience(self, chunk_ids: list[int]) -> None:
        self._store.chunks.bump_salience(chunk_ids)

    def chunks_of(self, ref_id: int, *, tx: Tx = _UNSET) -> list[Any]:
        return self._store.chunks.list_chunks_for_ref(ref_id, **_given(conn=tx))

    def insert_chunks(
        self, ref_id: int, chunks: list[Any], *, tx: Tx = _UNSET, **how: Any
    ) -> Any:
        return self._store.chunks.insert_chunks(
            ref_id, chunks, **how, **_given(conn=tx)
        )

    def create_draft(self, **draft: Any) -> tuple[Any, Any]:
        return self._store.drafts.create_draft(**draft)

    def add_draft_chunks(self, **chunk: Any) -> Any:
        return self._store.drafts.add_chunks(**chunk)


class PrecisHost(Host):
    """A precis-mcp store as the host. It keeps nothing but the store, so
    one is made wherever one is asked for."""

    __slots__ = ("store",)

    def __init__(self, store: Any) -> None:
        self.store = store

    @property
    def designs(self) -> _Designs:  # type: ignore[override]
        return _Designs(self.store)

    @property
    def records(self) -> _Records:  # type: ignore[override]
        return _Records(self.store)

    @property
    def structures(self) -> _Structures:  # type: ignore[override]
        return _Structures(self.store)

    @property
    def cad(self) -> _Cad:  # type: ignore[override]
        return _Cad(self.store)

    @property
    def catalogue(self) -> _Catalogue:  # type: ignore[override]
        return _Catalogue(self.store)

    @property
    def links(self) -> _Links:  # type: ignore[override]
        return _Links(self.store)

    @property
    def text(self) -> _Text:  # type: ignore[override]
        return _Text(self.store)

    def transaction(self) -> AbstractContextManager[Tx]:
        return self.store.tx()

    def atomic(self) -> AbstractContextManager[Any]:
        return self.store.atomic()


NEEDS: dict[str, type[_Need]] = {
    "designs": _Designs,
    "records": _Records,
    "structures": _Structures,
    "cad": _Cad,
    "catalogue": _Catalogue,
    "links": _Links,
    "text": _Text,
}
