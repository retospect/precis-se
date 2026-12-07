"""precis-mcp as the host for :mod:`precis_se.host`.

Each entry in the ``_OPS`` table names a store operation, a hub call or a
function of a precis-mcp module. The adapter opens its own connections for
job lane queries, design chat and structure saves. For direct calls it
passes only the arguments the caller gave, so a read-only store or a test
double can take fewer arguments than precis-mcp's store. The store calls
``tx`` its ``conn`` and ``include_retired`` its ``include_deleted``.

With ``PRECIS_SE_DESIGNS=sql`` (the default), designs are rows of the
``se_*`` tables. :class:`_Designs` hands operations on those rows to
:mod:`precis_se.persist`. :class:`_Hexfold` uses :mod:`precis_se.catalogue_sql`
for the environment-keyed catalogue table. With ``PRECIS_SE_DESIGNS=documents``,
designs, references, history, states and hexfold use the documents precis-mcp supplies
through :func:`use_documents`. Every other need still uses precis-mcp.

A few operations have no operation of the store behind them and are a
statement on precis-mcp's tables. Those statements are here and nowhere
else in the package; their entry in ``_OPS`` is ``pool``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime
from importlib import import_module
from typing import TYPE_CHECKING, Any, ClassVar

import psycopg

from precis.design import history as design_history
from precis.design import scenarios as design_scenarios
from precis.design import states as block_states
from precis.dispatch import Hub
from precis.errors import BadInput, NotFound, Unsupported
from precis.store.types import Tag
from precis_se import catalogue_sql, needs, persist
from precis_se.design_documents import DocumentHost
from precis_se.host import (
    SQL_UNDO_MESSAGE,
    Answer,
    Designs,
    Documents,
    Hexfold,
    History,
    Host,
    Item,
    NotSetUp,
    Queued,
    References,
    States,
    Turn,
    Tx,
    conv_slug,
)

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
    #: (dotted for a part of the store), or a fully qualified module function
    _OPS: ClassVar[dict[str, str]] = {}

    def __init__(self, store: Any) -> None:
        self._store = store

    def fills(self, *operations: str) -> bool:
        return all(self._has(op) for op in operations)

    def _has(self, operation: str) -> bool:
        dotted = self._OPS[operation]
        if dotted.startswith("precis."):
            module, _, name = dotted.rpartition(".")
            return callable(getattr(import_module(module), name, None))
        target = self._store
        for name in dotted.split("."):
            if not hasattr(target, name):
                return False
            target = getattr(target, name)
        return True

    def _on(self, tx: Tx) -> Any:
        """The unit of work the caller is in, or a connection of the pool
        for one statement."""
        if tx is _UNSET or tx is None:
            return self._store.pool.connection()
        return nullcontext(tx)


class _Designs(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "find": "get_ref",
        "newest": "list_refs",
        "create": "insert_ref",
        "stamp_meta": "stamp_ref_meta",
        "creation": "tx",
        "reference": "get_ref",
        "mutation": "tx",
        "load": "pool",
        "save": "tx",
        "uses": "pool",
        "set_ray_digests": "pool",
        "keep_run": "tx",
        "retire": "tx",
        "provenance": "pool",
        "header": "pool",
        "set_header": "pool",
        "merge_meta": "pool",
        "slug_of": "pool",
        "block_uids": "pool",
        "overview": "pool",
        "completion_snapshot": "pool",
    }

    def _has(self, operation: str) -> bool:
        if operation in ("restore", "publish_needs"):
            return False
        if operation == "creation":
            return super()._has("creation") and super()._has("create")
        return super()._has(operation) and (
            operation != "set_ray_digests" or persist.can_store_rays(self._store)
        )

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

    @contextmanager
    def creation(
        self, *, slug: str, title: str, meta: dict[str, Any]
    ) -> Iterator[tuple[Tx, Any]]:
        with self._store.tx() as conn:
            yield conn, self.create(slug=slug, title=title, meta=meta, tx=conn)

    def reference(self, ref_id: int, *, tx: Tx = _UNSET) -> dict[str, str | None]:
        ref = self.find(ref_id, include_retired=True, tx=tx)
        if ref is None or ref.slug is None:
            raise NotFound(f"se design {ref_id} not found")
        return {"path": f"designs/{ref.slug}/design.json", "revision": None}

    def restore(self, ref_id: int, state: str, *, tx: Tx) -> None:
        raise NotSetUp(SQL_UNDO_MESSAGE)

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
        self,
        *,
        ref_id: int,
        tree: SeTree,
        card_text: str,
        index_op_frames: bool = True,
        tx: Tx = _UNSET,
    ) -> None:
        persist.save_tree(
            self._store,
            ref_id=ref_id,
            tree=tree,
            card_text=card_text,
            **_given(conn=tx, index_op_frames=_UNSET if index_op_frames else False),
        )

    def uses(self, kind: str, slug: str, *, tx: Tx = _UNSET) -> list[int]:
        return persist.design_uses(self._store, kind, slug, **_given(conn=tx))

    def set_ray_digests(
        self,
        ref_id: int,
        *,
        block: str,
        ray: str,
        digests: list[dict[str, Any]],
        tx: Tx,
    ) -> None:
        persist.set_ray_digests(ref_id, block=block, ray=ray, digests=digests, conn=tx)

    def keep_run(
        self,
        ref_id: int,
        *,
        workspace: str,
        manifest: str,
        trace: dict[str, Any] | None,
        truncated: bool = False,
        run_job: int | None = None,
        tx: Tx | None = None,
    ) -> None:
        from precis.store.types import ChunkInsert
        from precis_geom import trace_schema

        home = run_job if run_job is not None else ref_id
        text = _Text(self._store)
        with nullcontext(tx) if tx is not None else self._store.tx() as conn:
            first = text.next_ord(home, tx=conn)
            chunks = [
                ChunkInsert(
                    ord=first,
                    text=manifest,
                    meta={"chunk_kind": "ws_manifest", "workspace": workspace},
                )
            ]
            if trace is not None:
                chunks.append(
                    ChunkInsert(
                        ord=first + 1,
                        text=trace_schema.dumps(trace),
                        meta={
                            "chunk_kind": "ws_trace",
                            "workspace": workspace,
                            "truncated": truncated,
                        },
                    )
                )
            text.insert_chunks(home, chunks, tx=conn)

    def retire(self, ref_id: int) -> tuple[int, list[str], dict[str, str]]:
        return persist.retire_design(self._store, ref_id)

    def provenance(
        self, *, ref_id: int | None = _UNSET, margin_only: bool = _UNSET
    ) -> list[dict[str, Any]]:
        return persist.provenance_rows(
            self._store, **_given(ref_id=ref_id, margin_only=margin_only)
        )

    def header(
        self, ref_id: int, *, tx: Tx = _UNSET
    ) -> tuple[str | None, dict[str, Any]] | None:
        return persist.design_header(self._store, ref_id, **_given(conn=tx))

    def set_header(
        self, ref_id: int, *, title: str, meta: dict[str, Any], tx: Tx = _UNSET
    ) -> None:
        persist.set_design_header(
            self._store, ref_id, title=title, meta=meta, **_given(conn=tx)
        )

    def merge_meta(
        self, ref_id: int, patch: dict[str, Any], *, tx: Tx = _UNSET
    ) -> None:
        persist.merge_design_meta(self._store, ref_id, patch, **_given(conn=tx))

    def slug_of(self, ref_id: int) -> str | None:
        return persist.design_slug(self._store, ref_id)

    def block_uids(self, ref_id: int) -> dict[str, int]:
        return persist.block_uids(self._store, ref_id)

    def overview(self, *, limit: int) -> list[dict[str, Any]]:
        return persist.design_overview(self._store, limit=limit)

    def completion_snapshot(self, ref_id: int, *, tx: Tx = _UNSET) -> Any:
        from precis_se import completion

        return completion.se_completion_snapshot(self._store, ref_id, **_given(conn=tx))


class _History(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "current_revision": "precis.design.history.current_revision",
        "mint_envelope_revision": "precis.design.history.mint_envelope_revision",
        "revision_log": "precis.design.history.revision_log",
        "checkpoint": "precis.design.history.save_checkpoint",
        "load_checkpoint": "precis.design.history.load_checkpoint",
        "list_checkpoints": "precis.design.history.list_checkpoints",
        "record_save": "precis.design.history.record_revision",
        "list_revisions": "precis.design.history.list_revisions",
        "revision": "precis.design.history.revision",
        "record_branch": "precis.design.history.record_branch",
        "copy_core_rows": "precis.design.history.copy_core_rows",
        "get_branch": "precis.design.history.get_branch",
        "list_branches": "precis.design.history.list_branches",
    }

    def current_revision(self, ref_id: int, *, tx: Tx = _UNSET) -> int:
        return design_history.current_revision(self._store, ref_id, **_given(conn=tx))

    def mint_envelope_revision(
        self,
        ref_id: int,
        *,
        reason: str | None = _UNSET,
        block_uid: int | None = _UNSET,
        set_by: str | None = _UNSET,
        tx: Tx = _UNSET,
    ) -> int:
        return design_history.mint_envelope_revision(
            self._store,
            ref_id,
            **_given(reason=reason, block_uid=block_uid, set_by=set_by, conn=tx),
        )

    def revision_log(self, ref_id: int, *, tx: Tx = _UNSET) -> list[dict[str, Any]]:
        return design_history.revision_log(self._store, ref_id, **_given(conn=tx))

    def checkpoint(
        self,
        ref_id: int,
        *,
        label: str,
        headline: dict[str, Any] | None = _UNSET,
        reason: str | None = _UNSET,
        set_by: str | None = _UNSET,
        tx: Tx = _UNSET,
    ) -> design_history.Checkpoint:
        snapshot = persist.load_tree(self._store, ref_id, **_given(conn=tx))
        return self._save_checkpoint(
            ref_id,
            snapshot,
            label=label,
            headline=headline,
            reason=reason,
            set_by=set_by,
            tx=tx,
        )

    def _save_checkpoint(
        self,
        ref_id: int,
        snapshot: SeTree,
        *,
        label: str,
        headline: dict[str, Any] | None,
        reason: str | None = _UNSET,
        set_by: str | None = _UNSET,
        tx: Tx,
    ) -> design_history.Checkpoint:
        return design_history.save_checkpoint(
            self._store,
            ref_id,
            label=label,
            payload=persist.tree_to_json(snapshot),
            **_given(
                headline=headline,
                reason=reason,
                set_by=set_by,
                conn=tx,
            ),
        )

    def load_checkpoint(
        self, ref_id: int, label: str, *, tx: Tx = _UNSET
    ) -> design_history.Checkpoint | None:
        return design_history.load_checkpoint(
            self._store, ref_id, label, **_given(conn=tx)
        )

    def list_checkpoints(
        self, ref_id: int, *, tx: Tx = _UNSET
    ) -> list[design_history.Checkpoint]:
        return design_history.list_checkpoints(self._store, ref_id, **_given(conn=tx))

    def record_save(
        self,
        ref_id: int,
        *,
        ops: list[dict[str, Any]],
        turn: str | None = None,
        tx: Tx,
    ) -> int:
        rev = len(self.list_revisions(ref_id, tx=tx)) + 1
        snapshot = persist.load_tree(self._store, ref_id, conn=tx)
        checkpoint = self._save_checkpoint(
            ref_id,
            snapshot,
            label=f"rev-{rev}",
            headline={"rev": rev, "blocks": len(snapshot.blocks)},
            tx=tx,
        )
        design_history.record_revision(
            self._store,
            ref_id,
            rev=rev,
            ops=ops,
            turn=turn,
            checkpoint_id=checkpoint.id,
            conn=tx,
        )
        return rev

    def list_revisions(
        self, ref_id: int, *, tx: Tx = _UNSET
    ) -> list[design_history.Revision]:
        return design_history.list_revisions(self._store, ref_id, **_given(conn=tx))

    def revision(
        self, ref_id: int, rev: int, *, tx: Tx = _UNSET
    ) -> design_history.Revision | None:
        return design_history.revision(self._store, ref_id, rev, **_given(conn=tx))

    def record_branch(
        self,
        ref_id: int,
        *,
        reason: str,
        parent_ref_id: int | None = _UNSET,
        parent_branch_id: int | None = _UNSET,
        headline: dict[str, Any] | None = _UNSET,
        envelope_revision: int | None = _UNSET,
        set_by: str | None = _UNSET,
        tx: Tx = _UNSET,
    ) -> design_history.Branch:
        return design_history.record_branch(
            self._store,
            ref_id,
            reason=reason,
            **_given(
                parent_ref_id=parent_ref_id,
                parent_branch_id=parent_branch_id,
                headline=headline,
                envelope_revision=envelope_revision,
                set_by=set_by,
                conn=tx,
            ),
        )

    def copy_core_rows(
        self, src_ref_id: int, dst_ref_id: int, *, tx: Tx = _UNSET
    ) -> dict[str, int]:
        return design_history.copy_core_rows(
            self._store, src_ref_id, dst_ref_id, **_given(conn=tx)
        )

    def get_branch(
        self, ref_id: int, *, tx: Tx = _UNSET
    ) -> design_history.Branch | None:
        return design_history.get_branch(self._store, ref_id, **_given(conn=tx))

    def list_branches(
        self, *, parent_ref_id: int | None = _UNSET, tx: Tx = _UNSET
    ) -> list[design_history.Branch]:
        return design_history.list_branches(
            self._store, **_given(parent_ref_id=parent_ref_id, conn=tx)
        )


class _States(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "set_states": "precis.design.states.set_states",
        "set_state_pose": "precis.design.states.set_state_pose",
        "states_for": "precis.design.states.states_for",
        "design_states": "precis.design.states.design_states",
        "state_carrying_uids": "precis.design.states.state_carrying_uids",
        "set_transitions": "precis.design.states.set_transitions",
        "transitions_for": "precis.design.states.transitions_for",
        "set_current_state": "precis.design.states.set_current_state",
        "current_state": "precis.design.states.current_state",
        "get_scenario": "precis.design.scenarios.get_scenario",
        "list_scenarios": "precis.design.scenarios.list_scenarios",
        "set_design_scenario": "precis.design.scenarios.set_design_scenario",
        "design_scenario": "precis.design.scenarios.design_scenario",
    }

    def set_states(
        self,
        ref_id: int,
        block_uid: int,
        states: Iterable[block_states.BlockState],
        *,
        tx: Tx = _UNSET,
    ) -> None:
        return block_states.set_states(
            self._store, ref_id, block_uid, states, **_given(conn=tx)
        )

    def set_state_pose(
        self,
        ref_id: int,
        block_uid: int,
        state_name: str,
        pose: Mapping[str, Any] | None,
        *,
        tx: Tx = _UNSET,
    ) -> None:
        return block_states.set_state_pose(
            self._store, ref_id, block_uid, state_name, pose, **_given(conn=tx)
        )

    def states_for(
        self, ref_id: int, block_uid: int, *, tx: Tx = _UNSET
    ) -> list[block_states.BlockState]:
        return block_states.states_for(
            self._store, ref_id, block_uid, **_given(conn=tx)
        )

    def design_states(
        self, ref_id: int, *, tx: Tx = _UNSET
    ) -> dict[int, list[block_states.BlockState]]:
        return block_states.design_states(self._store, ref_id, **_given(conn=tx))

    def state_carrying_uids(self, ref_id: int, *, tx: Tx = _UNSET) -> set[int]:
        return block_states.state_carrying_uids(self._store, ref_id, **_given(conn=tx))

    def set_transitions(
        self,
        ref_id: int,
        block_uid: int,
        transitions: Iterable[block_states.Transition],
        *,
        tx: Tx = _UNSET,
    ) -> None:
        return block_states.set_transitions(
            self._store, ref_id, block_uid, transitions, **_given(conn=tx)
        )

    def transitions_for(
        self, ref_id: int, block_uid: int, *, tx: Tx = _UNSET
    ) -> list[block_states.Transition]:
        return block_states.transitions_for(
            self._store, ref_id, block_uid, **_given(conn=tx)
        )

    def set_current_state(
        self,
        ref_id: int,
        block_uid: int,
        state_name: str,
        *,
        set_by: str | None = _UNSET,
        tx: Tx = _UNSET,
    ) -> None:
        return block_states.set_current_state(
            self._store, ref_id, block_uid, state_name, **_given(set_by=set_by, conn=tx)
        )

    def current_state(
        self, ref_id: int, block_uid: int, *, tx: Tx = _UNSET
    ) -> str | None:
        return block_states.current_state(
            self._store, ref_id, block_uid, **_given(conn=tx)
        )

    def get_scenario(
        self, scenario_id: str, *, tx: Tx = _UNSET
    ) -> design_scenarios.Scenario | None:
        return design_scenarios.get_scenario(
            self._store, scenario_id, **_given(conn=tx)
        )

    def list_scenarios(self, *, tx: Tx = _UNSET) -> list[design_scenarios.Scenario]:
        return design_scenarios.list_scenarios(self._store, **_given(conn=tx))

    def set_design_scenario(
        self,
        ref_id: int,
        scenario_id: str,
        *,
        set_by: str | None = _UNSET,
        tx: Tx = _UNSET,
    ) -> None:
        return design_scenarios.set_design_scenario(
            self._store, ref_id, scenario_id, **_given(set_by=set_by, conn=tx)
        )

    def design_scenario(
        self, ref_id: int, *, tx: Tx = _UNSET
    ) -> design_scenarios.Scenario | None:
        return design_scenarios.design_scenario(self._store, ref_id, **_given(conn=tx))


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
        "resolve_handle": "resolve_handle",
        "kind_of": "pool",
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

    def resolve_handle(self, handle: str) -> Any:
        return self._store.resolve_handle(handle)

    def kind_of(self, ref_id: int) -> str | None:
        with self._store.pool.connection() as conn:
            row = conn.execute(
                "SELECT kind FROM refs WHERE ref_id = %s", (ref_id,)
            ).fetchone()
        return str(row[0]) if row is not None else None


class _Structures(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "load": "structure_load",
        "save": "structure_save",
        "version": "structure_version",
        "record_run": "structure_record_run",
        "positions_snapshot": "structure_positions_snapshot",
        "delete": "structure_delete",
        "pi_data": "pool",
    }

    def load(self, ref_id: int, *, version: int | None = _UNSET) -> tuple[Any, Any]:
        return self._store.structure_load(ref_id, **_given(version=version))

    def save(
        self,
        *,
        tags: list[str] | None = None,
        finish: Callable[[Any], dict[str, Any]] | None = None,
        **fields: Any,
    ) -> tuple[Any, bool]:
        with self._store.tx() as conn:
            ref, created = self._store.structure_save(**fields, conn=conn)
            if finish is not None:
                snapshot = self.positions_snapshot(ref.id, tx=conn)
                self._store.stamp_ref_meta(ref.id, finish(snapshot), conn=conn)
            for tag in tags or ():
                self._store.add_tag(ref.id, Tag.parse(tag), set_by="system", conn=conn)
            return ref, created

    def version(self, ref_id: int) -> int:
        return self._store.structure_version(ref_id)

    def record_run(self, ref_id: int, **run: Any) -> Any:
        return self._store.structure_record_run(ref_id, **run)

    def positions_snapshot(self, ref_id: int, *, tx: Tx = _UNSET) -> Any:
        return self._store.structure_positions_snapshot(ref_id, **_given(conn=tx))

    def delete(self, ref_id: int) -> int:
        return self._store.structure_delete(ref_id)

    def pi_data(self, ref_id: int, pi_key: str) -> dict[str, Any] | None:
        try:
            with self._store.pool.connection() as conn:
                row = conn.execute(
                    "SELECT data FROM structure_pi WHERE ref_id = %s AND pi_key = %s",
                    (ref_id, pi_key),
                ).fetchone()
        except psycopg.errors.UndefinedTable:
            # Pre-0238 DB — the row cannot exist.
            return None
        return dict(row[0]) if row is not None else None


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
        "design_tree_finding": "pool",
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

    def design_tree_finding(self, node_id: str) -> int | None:
        with self._store.pool.connection() as conn:
            row = conn.execute(
                "SELECT ref_id FROM refs WHERE kind = 'finding' "
                "AND meta->'dtree'->>'id' = %s AND retired_at IS NULL "
                "ORDER BY ref_id LIMIT 1",
                (node_id,),
            ).fetchone()
        return int(row[0]) if row is not None else None


class _Hexfold(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {"get": "pool", "put": "tx", "rows": "pool"}

    def get(
        self, key_hash: str, *, tx: Tx | None = None
    ) -> tuple[str, dict[str, Any]] | None:
        with self._on(tx) as conn:
            return catalogue_sql.get(conn, key_hash)

    def put(
        self, rows: list[dict[str, Any]], *, force: bool = False, tx: Tx | None = None
    ) -> None:
        with self._store.tx() if tx is None else nullcontext(tx) as conn:
            catalogue_sql.put(conn, rows, force=force)

    def rows(
        self,
        *,
        zone: str | None = None,
        source: str | None = None,
        without_source: str | None = None,
        tx: Tx | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        with self._on(tx) as conn:
            return catalogue_sql.rows(
                conn, zone=zone, source=source, without_source=without_source
            )


class _Links(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "of": "links_for",
        "add": "add_link",
        "remove": "remove_link",
        "neighbourhood": "neighbourhood",
        "tags": "tags_for",
        "add_tag": "add_tag",
        "check_tags": "precis.store.types.Tag",
        "apply_tags": "precis.utils.link_tag_ops.apply_tag_ops",
        "targets": "pool",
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

    def check_tags(
        self, kind: str, *, tags: list[str] | None, untags: list[str] | None
    ) -> None:
        for value in [*(tags or []), *(untags or [])]:
            Tag.parse_strict(value, kind=kind)

    def apply_tags(
        self,
        kind: str,
        ref_id: int,
        *,
        tags: list[str] | None,
        untags: list[str] | None,
    ) -> tuple[int, int]:
        from precis.utils.link_tag_ops import apply_tag_ops

        return apply_tag_ops(self._store, kind, ref_id, tags=tags, untags=untags)

    def add_tag(self, ref_id: int, tag: Any, *, set_by: str, tx: Tx = _UNSET) -> None:
        self._store.add_tag(ref_id, tag, set_by=set_by, **_given(conn=tx))

    def targets(
        self,
        ref_id: int,
        relation: str,
        *,
        for_update: bool = _UNSET,
        tx: Tx = _UNSET,
    ) -> list[int]:
        sql = (
            "SELECT dst_ref_id FROM links WHERE src_ref_id=%s AND relation=%s "
            "ORDER BY dst_ref_id"
        )
        if for_update is not _UNSET and for_update:
            sql += " FOR UPDATE"
        with self._on(tx) as conn:
            rows = conn.execute(sql, (ref_id, relation)).fetchall()
        return [int(r[0]) for r in rows]


#: The folder of a workspace and its files: the rows
#: :mod:`precis.handlers._python_ws` reads for the ``ws-<slug>`` python
#: roots (``_FOLDER_SQL``/``_FILES_SQL``). precis cannot import precis_se,
#: so the reader keeps its own copy; keep these aligned with it.
_WS_FOLDER_SQL = """
SELECT r.ref_id, r.meta FROM refs r
WHERE r.kind = 'folder' AND (%s OR r.retired_at IS NULL)
  AND (r.meta->'workspace'->>'slug' = %s
       OR EXISTS (SELECT 1 FROM ref_identifiers ri
                   WHERE ri.ref_id = r.ref_id AND ri.id_kind = 'cite_key'
                     AND ri.id_value = %s))
ORDER BY r.retired_at DESC NULLS FIRST, r.ref_id
"""
_WS_FILES_SQL = """
SELECT ref_id,
       COALESCE(meta->>'workspace_path', meta->>'harvest_orig_path')
  FROM refs
 WHERE parent_id = %s AND kind = 'plaintext' AND retired_at IS NULL
"""


class _Text(_Need):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "search": "chunks.search_chunks",
        "bump_salience": "chunks.bump_salience",
        "chunks_of": "chunks.list_chunks_for_ref",
        "insert_chunks": "chunks.insert_chunks",
        "create_draft": "drafts.create_draft",
        "add_draft_chunks": "drafts.add_chunks",
        "texts_of": "pool",
        "next_ord": "pool",
        "workspace_folders": "pool",
        "workspace_files": "pool",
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

    def texts_of(self, ref_id: int, chunk_kind: str) -> list[str]:
        with self._store.pool.connection() as conn:
            rows = conn.execute(
                "SELECT text FROM chunks WHERE ref_id = %s AND "
                "chunk_kind = %s ORDER BY ord DESC",
                (ref_id, chunk_kind),
            ).fetchall()
        return [r[0] for r in rows]

    def next_ord(self, ref_id: int, *, tx: Tx = _UNSET) -> int:
        with self._on(tx) as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(ord), -1) + 1 FROM chunks WHERE ref_id = %s",
                (ref_id,),
            ).fetchone()
        return int(row[0])

    def workspace_folders(
        self, workspace: str, *, include_retired: bool = False, tx: Tx = _UNSET
    ) -> list[tuple[int, dict[str, Any] | None]]:
        with self._on(tx) as conn:
            rows = conn.execute(
                _WS_FOLDER_SQL, (include_retired, workspace, f"ws-{workspace}")
            ).fetchall()
        return [(int(r[0]), r[1]) for r in rows]

    def workspace_files(
        self, folder_id: int, *, tx: Tx = _UNSET
    ) -> list[tuple[int, str | None]]:
        with self._on(tx) as conn:
            rows = conn.execute(_WS_FILES_SQL, (folder_id,)).fetchall()
        return [(int(r[0]), r[1]) for r in rows]


class _HubNeed(_Need):
    __slots__ = ("_hub",)

    def __init__(self, store: Any, hub: Hub | None) -> None:
        super().__init__(store)
        self._hub = hub

    def _require_hub(self, operation: str) -> Hub:
        if self._hub is None:
            raise NotSetUp(f"{operation} requires a hub")
        return self._hub


class _Kinds(_HubNeed):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {"find": "precis.handlers.paper.PaperHandler"}

    def _has(self, operation: str) -> bool:
        return operation == "find" and self._hub is not None

    def find(
        self, *, types: Sequence[str], q: str | None = None, n: int = 50
    ) -> list[Item]:
        hub = self._require_hub("kinds.find")
        for kind in types:
            if kind != "paper":
                raise Unsupported(f"kinds.find does not support kind {kind!r}")
        if not types or n <= 0:
            return []

        from precis.handlers.paper import PaperHandler

        hits = PaperHandler(hub=hub).search_hits(q=q, page_size=n)
        return [
            Item(
                handle=hit.uhandle
                or (f"paper:{hit.slug}" if hit.slug else str(hit.ref_id)),
                title=hit.title,
                text=getattr(hit, "snippet", None)
                or getattr(hit, "text", None)
                or getattr(hit, "preview", None)
                or "",
            )
            for hit in hits
        ]


@dataclass(frozen=True)
class _StoredTurn(Turn):
    """The SQL chunk also has a timestamp for the web panel."""

    created_at: datetime


class _Chat(_HubNeed):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "append_turn": "tx",
        "turns": "pool",
        "owns": "pool",
    }

    def _owned_conv(
        self,
        design: str,
        kind: str,
        conn: Tx,
        *,
        reject: bool = False,
        allow_empty: bool = False,
        owner: int | None = None,
    ) -> Any:
        records = _Records(self._store)
        conv = records.get("conv", conv_slug(design), include_retired=True, tx=conn)
        if conv is None:
            return None
        parent = records.get(kind, design, tx=conn)
        links = _Links(self._store).targets(
            conv.id, "related-to", for_update=allow_empty, tx=conn
        )
        meta = conv.meta or {}
        exact_meta = meta.get("design_kind") == kind and meta.get("design") == design
        legacy_meta = meta.get("design_kind") in (None, kind) and meta.get(
            "design"
        ) in (None, design)
        parent_ok = parent is not None and (owner is None or parent.id == owner)
        linked = parent_ok and links == [parent.id]
        empty = (
            allow_empty
            and parent_ok
            and not links
            and exact_meta
            and not self._store.chunks.list_chunks_for_ref(conv.id, conn=conn)
        )
        if conv.retired_at is None and (
            (linked and (exact_meta or legacy_meta)) or empty
        ):
            return conv
        if reject:
            raise BadInput("conversation ownership mismatch; reload the design")
        return None

    def owns(self, design: str, *, kind: str) -> bool:
        with self._store.pool.connection() as conn:
            return self._owned_conv(design, kind, conn, reject=True) is not None

    def turns(self, design: str, *, kind: str | None) -> list[Turn]:
        with self._store.pool.connection() as conn:
            conv = self._owned_conv(design, "se" if kind is None else kind, conn)
            if conv is None:
                return []
            return [
                _StoredTurn(
                    f"{conv.slug}~{b.ord}",
                    b.ord,
                    b.text or "",
                    b.meta or {},
                    created_at=b.created_at,
                )
                for b in self._store.chunks.list_chunks_for_ref(conv.id, conn=conn)
                if kind is None
                or (
                    (b.meta or {}).get("design_kind") in (None, kind)
                    and (b.meta or {}).get("design") in (None, design)
                )
            ]

    def append_turn(
        self,
        design: str,
        *,
        kind: str,
        owner: int | None,
        turn: str,
        role: str,
        text: str,
        meta: dict[str, Any],
    ) -> str:
        from precis.handlers.conversation import ConversationHandler

        hub = self._hub or Hub(store=self._store)
        with self._store.tx() as conn:
            if owner is None:
                parent = _Records(self._store).get(kind, design, tx=conn)
                if parent is None:
                    raise BadInput("conversation ownership mismatch; reload the design")
                owner = parent.id

            def validate(c: Tx) -> None:
                self._owned_conv(
                    design, kind, c, owner=owner, reject=True, allow_empty=True
                )

            appended = ConversationHandler(hub=hub).append_turn(
                slug=conv_slug(design),
                body=text,
                author=role,
                msg_id=turn,
                title=f"design chat — {kind} {design}",
                meta=meta,
                ref_meta={"design_kind": kind, "design": design},
                related_ref_id=owner,
                conn=conn,
                before_append=validate,
            )
            return appended.turn


class _Jobs(_HubNeed):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "slice_budget_s": "precis.workers.executors._common.slice_budget_s",
        "lane_has_waiters": "precis.workers.executors._common.lane_has_waiters",
        "queue": "hub.sibling('job').put",
        "record": "precis.workers._mint.mint_background_job",
    }

    def _has(self, operation: str) -> bool:
        if operation == "queue":
            return self._hub is not None
        if operation in ("slice_budget_s", "lane_has_waiters") and not hasattr(
            self._store, "pool"
        ):
            return False
        return super()._has(operation)

    def slice_budget_s(self, executor: str) -> float | None:
        from precis.workers.executors._common import slice_budget_s

        with self._store.pool.connection() as conn:
            return slice_budget_s(conn, executor)

    def lane_has_waiters(
        self, *, executor: str, node: str | None, exclude: int | None
    ) -> bool:
        from precis.workers.executors._common import lane_has_waiters

        with self._store.pool.connection() as conn:
            return lane_has_waiters(
                conn, executor=executor, node=node, exclude_ref_id=exclude
            )

    def queue(
        self,
        *,
        job_type: str,
        executor: str,
        parent_id: int,
        params: dict[str, Any],
        idem_key: str,
    ) -> Queued:
        job = self._require_hub("jobs.queue").sibling("job")
        result = job.put(
            job_type=job_type,
            executor=executor,
            parent_id=parent_id,
            params=params,
            idem_key=idem_key,
        )
        return Queued(
            result.body,
            getattr(result, "ref_id", None),
            bool(getattr(result, "reused", False)),
        )

    def record(
        self,
        *,
        job_type: str,
        executor: str,
        title: str,
        status: str,
        tx: Tx | None = None,
    ) -> Any:
        from precis.workers._mint import mint_background_job

        with self._store.tx() if tx is None else nullcontext(tx) as conn:
            return mint_background_job(
                self._store,
                conn=conn,
                job_type=job_type,
                executor=executor,
                title=title,
                status=status,
            )


class _Models(_HubNeed):
    __slots__ = ()
    _OPS: ClassVar[dict[str, str]] = {
        "ask": "precis.utils.llm.router.route",
        "embed": "precis.utils.embed_query.embed_query",
    }

    def _has(self, operation: str) -> bool:
        if operation == "embed" and self._hub is None:
            return False
        return super()._has(operation)

    def ask(
        self,
        *,
        tier: str,
        source: str,
        prompt: str,
        ref_id: int | None = None,
        **options: Any,
    ) -> Answer:
        from precis.utils.llm.router import LlmRequest, Tier, route

        result = route(
            LlmRequest(
                tier=Tier(tier), source=source, prompt=prompt, ref_id=ref_id, **options
            )
        )
        return Answer(result.text, result.data, result.error)

    def embed(self, text: str) -> list[float] | None:
        from precis.utils.embed_query import embed_query

        return embed_query(self._require_hub("models.embed").embedder, text)


documents_for: Callable[[Any], Documents] | None = None


def use_documents(factory: Callable[[Any], Documents] | None) -> None:
    """Register precis-mcp's factory for the documents of a store, or clear it.
    The host side fills this hook. Se never builds a store of records itself.
    """
    global documents_for
    documents_for = factory


class PrecisHost(Host):
    """A precis-mcp store and the hub when the caller supplied one."""

    __slots__ = ("hub", "store")

    def __init__(self, store: Any, *, hub: Hub | None = None) -> None:
        self.store = store
        self.hub = hub

    def documents(self) -> Documents:
        """Return the documents precis-mcp supplies for this store."""
        if documents_for is None:
            raise NotSetUp(
                "this host hands se no documents yet: precis-mcp does not fill Host.documents"
            )
        return documents_for(self.store)

    def _document_host(self) -> DocumentHost | None:
        setting = needs.designs_store.value() or "sql"
        if setting == "sql":
            return None
        if setting == "documents":
            return DocumentHost(self.documents(), tree_host=self.store)
        raise BadInput(
            f"PRECIS_SE_DESIGNS must be 'sql' or 'documents', got {setting!r}"
        )

    @property
    def designs(self) -> Designs:  # type: ignore[override]
        host = self._document_host()
        return host.designs if host is not None else _Designs(self.store)

    @property
    def references(self) -> References:  # type: ignore[override]
        host = self._document_host()
        return host.references if host is not None else super().references

    @property
    def history(self) -> History:  # type: ignore[override]
        host = self._document_host()
        return host.history if host is not None else _History(self.store)

    @property
    def states(self) -> States:  # type: ignore[override]
        host = self._document_host()
        return host.states if host is not None else _States(self.store)

    @property
    def records(self) -> _Records:  # type: ignore[override]
        return _Records(self.store)

    @property
    def kinds(self) -> _Kinds:  # type: ignore[override]
        return _Kinds(self.store, self.hub)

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
    def hexfold(self) -> Hexfold:  # type: ignore[override]
        host = self._document_host()
        return host.hexfold if host is not None else _Hexfold(self.store)

    @property
    def links(self) -> _Links:  # type: ignore[override]
        return _Links(self.store)

    @property
    def text(self) -> _Text:  # type: ignore[override]
        return _Text(self.store)

    @property
    def chat(self) -> _Chat:  # type: ignore[override]
        return _Chat(self.store, self.hub)

    @property
    def jobs(self) -> _Jobs:  # type: ignore[override]
        return _Jobs(self.store, self.hub)

    @property
    def models(self) -> _Models:  # type: ignore[override]
        return _Models(self.store, self.hub)


NEEDS: dict[str, type[_Need]] = {
    "designs": _Designs,
    "history": _History,
    "states": _States,
    "records": _Records,
    "kinds": _Kinds,
    "structures": _Structures,
    "cad": _Cad,
    "catalogue": _Catalogue,
    "hexfold": _Hexfold,
    "links": _Links,
    "text": _Text,
    "chat": _Chat,
    "jobs": _Jobs,
    "models": _Models,
}
