"""The designs kept as named documents: the second store of designs.

:mod:`precis_se.persist` keeps a design as rows of the ``se_*`` tables.
This store writes revisioned JSON and byte documents. The host gives each
design its number and keeps its thing current through :data:`NAMESPACE`.

Under ``prefix`` (by default ``designs``), ``index.json`` holds the format
and the next block uid. Each ``<slug>/design.json`` holds the identity,
slug, title, meta, timestamps, searchable card and live block tree. A
retired design keeps its last tree in ``retired_tree``. When a new design
claims the slug the retired document moves to ``by-id/retired-<identity>.json``
with ``slug_was`` recording the former slug.

Each ordinary block with its own envelope publishes ``<slug>/needs/<uid>.json``
beside the design, with its local bounding box and ports in metres. A design
implementing it pins ``se/<slug>/needs/<uid>.json`` and its revision in
``meta.implements``. The SQL store does not publish needs.

Beside each design are its history, revisions, states and traces. Op traces
live in ``traces/op.json`` and workspace runs in ``traces/runs/<n>.json``.
On slug reuse the side documents move to ``by-id/retired-<identity>/``.
The catalogue and scenario library are shared, beside the designs prefix.
:mod:`precis_se.load_documents` converts version 1 database exports to this
layout and leaves their archives in the source.

Both stores keep the same tree for the same saves, and answer the same at
the edges (``tests/test_se_design_stores.py``). What they share to get
there: the JSON form of a tree, the rule by which a block keeps or gets
its uid (:func:`precis_se.persist.assign_uids`), the form a save keeps
(:func:`precis_se.persist.saved_json`) and the wiring of a loaded tree
(:func:`precis_se.persist.tree_from_json`).

**Units of work.** :meth:`DocumentDesigns.creation` holds a new design and
:meth:`DocumentDesigns.mutation` holds an existing one. Operations given
their token as ``tx=`` see staged changes to the design, history, states and
traces. On successful exit one apply publishes these documents, expecting
the revisions read. Under precis-mcp the accepted run also supplies the
manifest and trace chunks used by the python workspace reader. An exception in the block discards the staged changes.

Creation also stages the move of a retired slug holder and its side
documents. The number inside the block is provisional. The host gives the
design its number when it accepts the apply. Bound records can then be
indexed with that number for op traces. A competing claim raises
:class:`~precis.errors.Conflict`; a competing edit of an existing design
raises :class:`~mcp_dispatch_store.RevisionConflict`. The uids of new
blocks are taken from the index in a write of their own before the apply,
for a new design too: a unit that fails afterwards leaves uids no block
has, and two designs made at once do not refuse each other.

**Where this store differs from the SQL store:**

* A retired design whose slug was reused is listed after numbered designs
  and can be found by its ``by-id/retired-<identity>`` path with
  ``include_retired=True``. Its record has no accessible number.
* A slug names a folder, so it must be one segment of a document name
  (:func:`mcp_dispatch_store.check_name`): lower-case letters, digits,
  ``.``, ``_`` and ``-``, starting with a letter or a digit and not ending
  with a dot. The names ``by-id`` and ``index.json`` are reserved. The SQL store takes any text.
* ``updated_at`` moves with every write of the design but one, the
  digests of a ray alone; in the SQL store it moves with ``stamp_meta``
  only.
* A save to a design that is not there raises ``NotFound``; the SQL store
  fails on the foreign key.

**Not kept by this store**, and kept by the SQL store:

* the uid of a block of *another* design that a template names: when that
  block is relabelled there, the reference here dangles;
* structures: their records are the host's. :meth:`DocumentDesigns.retire`
  writes the design first and then retires, through the host's records
  and in a call each, the structures no other live design binds; the SQL
  store does all of it in one transaction. A host that only looks
  records up names them as kept, and a host without records names none;
* a unit of work over more than one design. A design shares its unit
  with its history and states. :class:`DocumentHost` has no ``transaction``.
"""

from __future__ import annotations

import copy
import logging
import re
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, NamedTuple, TypeVar

from mcp_dispatch_store import (
    BadName,
    Delete,
    Document,
    DocumentMissing,
    Restore,
    RevisionConflict,
    Write,
    check_name,
    is_json_name,
    revision_of,
)
from psycopg.errors import ForeignKeyViolation

from precis.errors import BadInput, Conflict, NotFound
from precis.structure.completion_types import SeCompletionSnapshot
from precis_geom import trace_schema
from precis_se import persist
from precis_se.catalogue_documents import DocumentHexfold
from precis_se.host import Described, Documents, Host, NotSetUp, host_of
from precis_se.ops import OP_TRACE_ROOT, SeBlock, SeTree
from precis_se.spatial_needs import load_implements, need_content

INDEX_FORMAT: Final = "se-designs/2"
DESIGN_FORMAT: Final = "se-design/2"

# No host thing can have this number. It identifies the design only inside creation.
_NEW_DESIGN: Final = -1

#: Why a structure that a retired design bound is still there.
STRUCTURE_STAYS: Final = "designs kept as documents retire no structure"

#: How often a write of the index is tried again when another writer got
#: there first. The index changes only when a block uid is allocated.
_INDEX_TRIES: Final = 16

#: The operations of :class:`precis_se.host.Designs` this store carries out.
_FILLED: Final = frozenset(
    {
        "find",
        "newest",
        "create",
        "creation",
        "reference",
        "stamp_meta",
        "mutation",
        "load",
        "save",
        "publish_needs",
        "uses",
        "set_ray_digests",
        "keep_run",
        "retire",
        "provenance",
        "header",
        "set_header",
        "merge_meta",
        "slug_of",
        "block_uids",
        "overview",
        "completion_snapshot",
    }
)

_T = TypeVar("_T")


def _when(text: Any) -> datetime | None:
    return datetime.fromisoformat(text) if isinstance(text, str) else None


def is_slug(slug: Any) -> bool:
    """Whether ``slug`` is a valid export folder segment: one
    segment of a document name, and not ``index.json``, which is the one
    name beside the folders (a folder of that name would be a document and
    a directory at once)."""
    if not isinstance(slug, str) or "/" in slug or slug == "index.json":
        return False
    try:
        check_name(slug)
    except BadName:
        return False
    return True


class SeNamespace:
    """Describe se designs from the documents under one prefix."""

    name = "se"

    def __init__(self, prefix: str = "designs") -> None:
        self.prefix = check_name(prefix)

    def design_of(self, name: str) -> str | None:
        try:
            check_name(name)
        except BadName:
            return None
        if not name.startswith(self.prefix + "/"):
            return None
        slug, _, tail = name[len(self.prefix) + 1 :].partition("/")
        return slug if tail and is_slug(slug) and slug != "by-id" else None

    def describe(
        self, slug: str, read: Callable[[str], Document | None]
    ) -> Described | None:
        doc = read(f"{self.prefix}/{slug}/design.json")
        if doc is None or doc.json.get("retired_at") is not None:
            return None
        body = doc.json
        data: dict[str, Any] = {"blocks": len(_blocks(body))}
        meta = body.get("meta") or {}
        description = meta.get("description")
        if isinstance(description, str):
            data["description"] = description
        # The python workspace reader discovers imports from the design record.
        if "workspaces" in meta:
            data["workspaces"] = meta["workspaces"]
        return Described(
            body.get("title") or slug,
            body.get("card") or "",
            data,
            body.get("identity"),
        )


class DocumentReferences:
    """Resolve public se paths against this store's design prefix."""

    def __init__(self, documents: Documents, prefix: str) -> None:
        self.documents = documents
        self.prefix = prefix

    def fills(self, *operations: str) -> bool:
        return all(op == "read" for op in operations)

    def read(self, path: str, revision: str | None = None) -> Document | None:
        namespace, _, rest = path.partition("/")
        if namespace != "se":
            raise NotSetUp(
                f"references to {namespace!r} are not available on this host"
            )
        if revision is not None and not self.documents.history:
            return None
        try:
            return self.documents.read(f"{self.prefix}/{rest}", revision)
        except DocumentMissing:
            return None


NAMESPACE = SeNamespace()


@dataclass(frozen=True)
class DesignRecord:
    """The record of a design. Its path is the lookup key for find, including
    after a replacement takes its slug and the record loses its number."""

    kind = "se"

    id: int | None
    slug: str | None
    title: str | None
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    retired_at: datetime | None = None
    path: str | None = None


class _Kept(NamedTuple):
    """A design as read: its document, the revision it had and where it is."""

    body: dict[str, Any]
    revision: str | None
    path: str
    number: int | None


class _Mutation:
    """The design and writes held by creation or mutation. When a mutation
    finds no design, ``kept`` is ``None``."""

    def __init__(self, ref_id: int, kept: _Kept | None, documents: Documents) -> None:
        self.ref_id = ref_id
        self.kept = kept
        self.active = True
        self.creating = ref_id == _NEW_DESIGN and kept is not None
        self.changed = self.creating
        self.restore_state: str | None = None
        self.documents = documents
        # If creation fails, undo the uid and trace changes save made to the
        # caller's tree.
        self.assigned_blocks: list[SeBlock] = []
        self.consumed_frames: list[tuple[SeTree, list[dict[str, Any]]]] = []
        self.op_record_updates: list[tuple[SeBlock, int]] = []
        self.reads: dict[str, Document | None] = {}
        self.writes: dict[str, Write] = {}
        self.need_deletes: dict[str, Delete] = {}
        self.snapshots: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    @property
    def folder(self) -> str:
        """The slug folder of the design held by this mutation."""
        assert self.kept is not None
        return self.kept.path.rsplit("/", 1)[0]

    def read(self, name: str) -> Document | None:
        if self.creating and name.startswith(self.folder + "/"):
            # A new owner starts with empty side documents, even on slug reuse.
            return None
        if name not in self.reads:
            try:
                self.reads[name] = self.documents.read(name)
            except DocumentMissing:
                self.reads[name] = None
        return self.reads[name]

    def json(self, name: str) -> Any:
        """The staged value, or the document as first read in this unit."""
        if name in self.writes:
            return self.writes[name].content
        found = self.read(name)
        return found.json if found else None

    def stage(self, name: str, value: Any) -> None:
        found = self.read(name)
        self.writes[name] = Write(name, value, expect=found.revision if found else None)

    def stage_needs(self, tree: SeTree) -> None:
        """Reconcile against the first read so repeated saves publish only the final diff."""
        prefix = f"{self.folder}/needs/"
        existing = set() if self.creating else set(self.documents.names(prefix))
        existing.update(name for name in self.writes if name.startswith(prefix))
        self.need_deletes.clear()
        for node in tree.blocks.values():
            if node.template is not None or node.envelope is None:
                continue
            name = f"{prefix}{node.uid}.json"
            existing.discard(name)
            content = need_content(tree, node)
            found = self.read(name)
            if found is not None and found.json == content:
                self.writes.pop(name, None)
            else:
                self.stage(name, content)
        for name in sorted(existing):
            self.writes.pop(name, None)
            found = self.read(name)
            if found is not None:
                self.need_deletes[name] = Delete(name, expect=found.revision)

    def numbers(self, folder: str) -> list[int]:
        """Numbered JSON documents below the design, including staged writes."""
        if self.kept is None:
            return []
        prefix = f"{self.folder}/{folder}/"
        names = {n for n in self.writes if n.startswith(prefix)}
        if not self.creating:
            names.update(self.documents.names(prefix))
        return sorted(
            int(number[1])
            for name in names
            if (
                number := re.fullmatch(
                    r"([1-9][0-9]*)\.json", name.removeprefix(prefix)
                )
            )
        )

    def pin(self, label: str, row: dict[str, Any]) -> None:
        assert self.kept is not None
        row["state"] = (
            revision_of(self.kept.body) if self.changed else self.kept.revision
        )
        # A save replaces the tree and a header edit replaces the meta.
        # A shallow view suffices until this unit publishes the content.
        self.snapshots[label] = row, self.kept.body.copy()

    def commit(
        self, now: Callable[[], datetime], *, before: Iterable[Write | Delete] = ()
    ) -> None:
        if self.kept is None or not (self.changed or self.writes):
            return
        # A reclaim moves the retired owner's side files. Even adding its
        # first file must invalidate a move that has already read the design.
        if (
            self.writes
            and self.kept.body.get("retired_at")
            and self.kept.path.endswith("/design.json")
            and revision_of(self.kept.body) == self.kept.revision
        ):
            previous = datetime.fromisoformat(self.kept.body["updated_at"])
            self.kept.body["updated_at"] = max(
                now(), previous + timedelta(microseconds=1)
            ).isoformat()
            state = revision_of(self.kept.body)
            for row, _ in self.snapshots.values():
                if row["state"] == self.kept.revision:
                    row["state"] = state
        # A unit can publish only one state of design.json. Refuse a
        # reference to an intermediate edit that was never stored.
        if self.snapshots:
            final = revision_of(self.kept.body)
            for row, body in self.snapshots.values():
                state = row["state"]
                if state in (final, self.kept.revision):
                    continue
                try:
                    self.documents.read(self.kept.path, state)
                except DocumentMissing:
                    if body.get("tree") is self.kept.body.get("tree"):
                        # A header edit after the save. The same saved tree
                        # is published under the final document digest.
                        row["state"] = final
                        continue
                    raise ValueError(
                        "a snapshot needs a stored state of the design"
                    ) from None
        changes: list[Write | Delete | Restore] = []
        for change in before:
            if isinstance(change, Delete) and change.name in self.writes:
                # The old content is archived. Replace it directly at its old path.
                write = self.writes[change.name]
                self.writes[change.name] = Write(
                    write.name, write.content, expect=change.expect
                )
            else:
                changes.append(change)
        # A later edit in this unit may have changed the restored body.
        if (
            self.restore_state is not None
            and revision_of(self.kept.body) == self.restore_state
        ):
            changes.append(
                Restore(self.kept.path, self.restore_state, expect=self.kept.revision)
            )
        else:
            changes.append(
                Write(self.kept.path, self.kept.body, expect=self.kept.revision)
            )
        # On files a process can die between replacements. Content goes
        # first, then the immutable saves, then the menu that names them.
        history = f"{self.folder}/history.json"
        changes.extend(write for name, write in self.writes.items() if name != history)
        changes.extend(self.need_deletes.values())
        if history in self.writes:
            changes.append(self.writes[history])
        try:
            self.documents.apply(changes)
        except DocumentMissing as exc:
            if self.restore_state is not None and exc.args == (self.kept.path,):
                raise NotFound("the store no longer holds that design version") from exc
            raise


class DocumentDesigns:
    """:class:`precis_se.host.Designs` over :class:`~precis_se.host.Documents`.

    ``host`` is what a loaded tree is wired to: the other needs of the
    host this store is part of. Without one a loaded tree is bare design
    data. ``now`` is the clock; a test sets it.
    """

    def __init__(
        self,
        documents: Documents,
        host: Any = None,
        *,
        prefix: str = "designs",
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._documents = documents
        self._tree_handle = host
        self._host = host_of(host) if host is not None else None
        self.namespace = SeNamespace(prefix)
        self._prefix = self.namespace.prefix
        self.references = DocumentReferences(documents, self._prefix)
        self._index_name = f"{self._prefix}/index.json"
        self._now = now if now is not None else lambda: datetime.now(UTC)

    def fills(self, *operations: str) -> bool:
        return all(
            operation in _FILLED or (operation == "restore" and self._documents.history)
            for operation in operations
        )

    # ── the documents ────────────────────────────────────────────────────

    def _design_path(self, slug: str) -> str:
        if is_slug(slug) and slug != "by-id":
            return f"{self._prefix}/{slug}/design.json"
        raise BadInput(
            f"se design slug {slug!r} cannot name a folder of documents: use "
            "lower-case letters, digits, '.', '_' and '-', starting with a "
            "letter or a digit and not ending with a dot, excluding 'by-id' and 'index.json'"
        )

    def _index(self) -> tuple[dict[str, Any], str | None]:
        try:
            found = self._documents.read(self._index_name)
        except DocumentMissing:
            return (
                {"format": INDEX_FORMAT, "next_uid": 1},
                None,
            )
        return found.json, found.revision

    def _change_index(self, change: Callable[[dict[str, Any]], _T]) -> _T:
        """Change the index, again when another writer got there first."""
        for attempt in range(_INDEX_TRIES):
            index, revision = self._index()
            result = change(index)
            try:
                self._documents.write_json(self._index_name, index, expect=revision)
            except RevisionConflict:
                if attempt == _INDEX_TRIES - 1:
                    raise  # it kept changing
                continue
            return result
        raise AssertionError("unreachable")

    def _mint(self, count: int) -> list[int]:
        if not count:
            return []

        # In a write of its own, also for a new design: a unit that fails
        # afterwards leaves uids no block has, and two designs made at once
        # do not refuse each other over the index.

        def take(index: dict[str, Any]) -> list[int]:
            first = int(index["next_uid"])
            index["next_uid"] = first + count
            return list(range(first, first + count))

        return self._change_index(take)

    def _at(self, path: str, number: int | None = None) -> _Kept | None:
        try:
            found = self._documents.read(path)
        except DocumentMissing:
            return None
        return _Kept(found.json, found.revision, path, number)

    def _read(
        self, design: int | str, *, include_retired: bool = False
    ) -> _Kept | None:
        """A design as it is stored. An ``int`` is an id, a ``str`` a slug,
        as the SQL store reads them: a slug names the live design, or with
        ``include_retired`` the one retired last when none is live."""
        slug = self._documents.slug_of(design) if isinstance(design, int) else design
        if slug is None:
            return None
        if is_slug(slug) and slug != "by-id":
            number = self._documents.thing(slug)
            if number is None or (isinstance(design, int) and number != design):
                return None
            kept = self._at(self._design_path(slug), number)
            if self._documents.thing(slug) != number:
                return None
        elif include_retired and isinstance(design, str) and _retired_key(slug):
            kept = self._at(f"{self._prefix}/{slug}.json")
        else:
            return None
        if kept is None:
            return None
        if kept.body.get("retired_at") is not None and not include_retired:
            return None
        return kept

    def _view(self, ref_id: int, tx: _Mutation | None) -> _Mutation:
        if tx is not None and tx.ref_id == ref_id:
            return tx
        kept = self._read(ref_id, include_retired=True)
        return _Mutation(ref_id, kept, self._documents)

    @contextmanager
    def _writing(
        self, ref_id: int, tx: _Mutation | None, *, require_design: bool = True
    ) -> Iterator[_Mutation]:
        if tx is not None and tx.ref_id != ref_id:
            raise ValueError("a design mutation writes one design")
        with nullcontext(tx) if tx is not None else self.mutation(ref_id) as unit:
            if require_design and unit.kept is None:
                raise ForeignKeyViolation(f"se design {ref_id} not found")
            yield unit

    def _body(self, ref_id: int, tx: Any) -> dict[str, Any] | None:
        """The design as the caller sees it, retired or not: the copy of
        its unit of work, or the document."""
        if isinstance(tx, _Mutation) and tx.ref_id == ref_id:
            return tx.kept.body if tx.kept is not None else None
        kept = self._read(ref_id, include_retired=True)
        return kept.body if kept is not None else None

    def _change(
        self, ref_id: int, tx: Any, change: Callable[[dict[str, Any]], None]
    ) -> bool:
        """Change the design in its unit of work, or in its document.
        Answers whether there was a design to change."""
        if isinstance(tx, _Mutation) and tx.ref_id == ref_id:
            if tx.kept is None:
                return False
            change(tx.kept.body)
            tx.kept.body["updated_at"] = self._now().isoformat()
            tx.changed = True
            return True
        kept = self._read(ref_id, include_retired=True)
        if kept is None:
            return False
        change(kept.body)
        kept.body["updated_at"] = self._now().isoformat()
        self._documents.write_json(kept.path, kept.body, expect=kept.revision)
        return True

    @staticmethod
    def _record(body: dict[str, Any], number: int | None) -> DesignRecord:
        return DesignRecord(
            id=number,
            slug=body.get("slug"),
            title=body.get("title"),
            meta=dict(body.get("meta") or {}),
            created_at=_when(body.get("created_at")),
            updated_at=_when(body.get("updated_at")),
            retired_at=_when(body.get("retired_at")),
            path=body.get("slug") or f"by-id/retired-{body['identity']}",
        )

    def _live(
        self, *, include_retired: bool = False, tx: _Mutation | None = None
    ) -> Iterator[_Kept]:
        """Numbered designs newest first, followed by displaced designs by retirement."""
        numbered = []
        displaced = []
        if tx is not None and tx.creating and tx.kept is not None:
            yield tx.kept
        for name in self._documents.names(self._prefix + "/"):
            slug = self.namespace.design_of(name)
            if slug and name == self._design_path(slug):
                number = self._documents.thing(slug)
                if number is not None:
                    numbered.append(number)
            elif (
                include_retired
                and name.endswith(".json")
                and _retired_key(name[len(self._prefix) + 1 : -5])
            ):
                kept = self._at(name)
                if kept is not None:
                    displaced.append(kept)
        for number in sorted(numbered, reverse=True):
            kept = (
                tx.kept
                if tx is not None and tx.ref_id == number
                else self._read(number, include_retired=include_retired)
            )
            if kept is not None and (
                include_retired or kept.body.get("retired_at") is None
            ):
                yield kept
        yield from sorted(
            displaced,
            key=lambda kept: datetime.fromisoformat(kept.body["retired_at"]),
            reverse=True,
        )

    def find(
        self, design: int | str, *, include_retired: bool = False, tx: Any = None
    ) -> DesignRecord | None:
        kept = tx.kept if isinstance(tx, _Mutation) else None
        if kept is None or design not in (kept.number, kept.body["slug"]):
            kept = self._read(design, include_retired=include_retired)
        if kept is None or (
            not include_retired and kept.body.get("retired_at") is not None
        ):
            return None
        return self._record(kept.body, kept.number)

    def uses(self, kind: str, slug: str, *, tx: _Mutation | None = None) -> list[int]:
        return sorted(
            kept.number
            for kept in self._live(tx=tx)
            if kept.number is not None and (kind, slug) in _bindings(kept.body)
        )

    def newest(
        self, *, limit: int, offset: int = 0, include_retired: bool = False
    ) -> list[DesignRecord]:
        records = []
        for position, kept in enumerate(self._live(include_retired=include_retired)):
            if position >= offset + limit:
                break
            if position >= offset:
                records.append(self._record(kept.body, kept.number))
        return records

    def create(
        self, *, slug: str, title: str, meta: dict[str, Any], tx: Any = None
    ) -> DesignRecord:
        """Publish the new design and move any retired owner aside in the same unit."""
        with self.creation(slug=slug, title=title, meta=meta):
            pass
        record = self.find(slug)
        if record is None:
            raise NotFound(f"se design {slug!r} not found")
        return record

    def reference(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> dict[str, str | None]:
        kept = self._view(ref_id, tx).kept
        if kept is None:
            raise NotFound(f"se design {ref_id} not found")
        return {"path": kept.path, "revision": kept.revision}

    @contextmanager
    def creation(
        self, *, slug: str, title: str, meta: dict[str, Any]
    ) -> Iterator[tuple[_Mutation, DesignRecord]]:
        path = self._design_path(slug)
        held = self._at(path)
        if held is not None and held.body.get("retired_at") is None:
            raise Conflict(
                f"slug {slug!r} is held by a live se design: the new design cannot take it"
            )
        at = self._now().isoformat()
        body = {
            "format": DESIGN_FORMAT,
            "identity": uuid.uuid4().hex,
            "slug": slug,
            "title": title,
            "meta": dict(meta),
            "created_at": at,
            "updated_at": at,
            "retired_at": None,
            "card": "",
            "tree": None,
        }
        before: list[Write | Delete] = []
        if held is not None:
            # A directory retry after a partial move must use the same destination.
            identity = (
                held.body.get("identity")
                or uuid.uuid5(
                    uuid.NAMESPACE_URL, f"se-retired:{path}:{held.revision}"
                ).hex
            )
            aside = f"{self._prefix}/by-id/retired-{identity}"
            retired = {
                **held.body,
                "identity": identity,
                "slug": None,
                "slug_was": slug,
            }
            retired.pop("id", None)
            retired["format"] = DESIGN_FORMAT
            name = aside + ".json"
            expect = revision_of(retired) if self._documents.revision(name) else None
            before.append(Write(name, retired, expect=expect))
            before.extend(self._move_history(slug, aside))
        kept = _Kept(body, held.revision if held else None, path, _NEW_DESIGN)
        token = _Mutation(_NEW_DESIGN, kept, self._documents)
        try:
            yield token, self._record(body, _NEW_DESIGN)
            try:
                token.commit(self._now, before=before)
            except (RevisionConflict, DocumentMissing):
                raise Conflict(
                    f"slug {slug!r} was taken while this design was made"
                ) from None
        except BaseException:
            for block in token.assigned_blocks:
                block.uid = None
            for tree, frames in reversed(token.consumed_frames):
                tree.op_frames[:0] = frames
            raise
        finally:
            token.active = False
        number = self._documents.thing(slug)
        if number is None:
            raise RuntimeError(f"host gave no thing to se design {slug!r}")
        self._publish_indexes(number, token)

    def _publish_indexes(self, number: int, token: _Mutation) -> None:
        if self._host is None:
            return
        for node, frame in token.op_record_updates:
            try:
                persist.patch_op_record(
                    self._host.records, number, node, frame, tx=None
                )
            except Exception:
                logging.getLogger(__name__).exception(
                    "se design %s saved, but its op trace on %s could not be indexed",
                    number,
                    node.bound,
                )

    def _move_history(self, slug: str, destination: str) -> list[Write | Delete]:
        """Move the retired design's history aside with its record."""
        folder = f"{self._prefix}/{slug}/"
        names = self._documents.names(folder + "revisions/")
        names.extend(self._documents.names(folder + "traces/"))
        names.extend(self._documents.names(folder + "needs/"))
        names.extend([folder + "history.json", folder + "states.json"])
        changes: list[Write | Delete] = []
        for name in names:
            try:
                found = self._documents.read(name)
            except DocumentMissing:
                continue
            aside = f"{destination}/{name.removeprefix(folder)}"
            # A directory may already have made the copy before a
            # previous attempt stopped. Its content must still match.
            expect = found.revision if self._documents.revision(aside) else None
            changes.extend(
                [
                    Write(
                        aside,
                        found.json if is_json_name(name) else found.data,
                        expect=expect,
                    ),
                    Delete(name, expect=found.revision),
                ]
            )
        return changes

    def stamp_meta(
        self, ref_id: int, updates: dict[str, Any], *, tx: Any = None
    ) -> None:
        def stamp(body: dict[str, Any]) -> None:
            body["meta"] = {**(body.get("meta") or {}), **updates}

        self._change(ref_id, tx, stamp)

    def merge_meta(self, ref_id: int, patch: dict[str, Any], *, tx: Any = None) -> None:
        self.stamp_meta(ref_id, patch, tx=tx)

    def header(
        self, ref_id: int, *, tx: Any = None
    ) -> tuple[str | None, dict[str, Any]] | None:
        body = self._body(ref_id, tx)
        if body is None:
            return None
        return body.get("title"), dict(body.get("meta") or {})

    def set_header(
        self, ref_id: int, *, title: str, meta: dict[str, Any], tx: Any = None
    ) -> None:
        def replace(body: dict[str, Any]) -> None:
            body["title"] = title
            body["meta"] = dict(meta)

        self._change(ref_id, tx, replace)

    def slug_of(self, ref_id: int) -> str | None:
        body = self._body(ref_id, None)
        slug = body.get("slug") if body is not None else None
        return str(slug) if slug is not None else None

    def block_uids(self, ref_id: int) -> dict[str, int]:
        body = self._body(ref_id, None)
        return _uids(body) if body is not None else {}

    def overview(self, *, limit: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for kept in self._live():
            if kept.number is None:
                continue
            body = kept.body
            if len(rows) >= limit:
                break
            rows.append(
                {
                    "ref_id": kept.number,
                    "slug": body["slug"],
                    "title": body.get("title"),
                    "n_blocks": len(_blocks(body)),
                    "updated_at": _when(body.get("updated_at")),
                }
            )
        return rows

    def completion_snapshot(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> SeCompletionSnapshot | None:
        from precis_se.completion import snapshot_from_document

        unit = self._view(ref_id, tx)
        kept = unit.kept
        if kept is None:
            return None
        revision = revision_of(kept.body) if unit.changed else kept.revision
        assert revision is not None
        # No lookup of structures: a binding to one is reported as missing
        # (decided 6 Dec; structures are made again and resolve by path
        # plus revision in a later step).
        return snapshot_from_document(ref_id, kept.body, revision)

    # ── the tree ─────────────────────────────────────────────────────────

    @contextmanager
    def mutation(self, ref_id: int) -> Iterator[_Mutation]:
        """A unit of work on one design (module docstring). A design that
        is not there gives a unit that holds nothing, as a lock on no row
        does."""
        kept = self._read(ref_id, include_retired=True)
        if kept is not None:
            kept = kept._replace(body=copy.deepcopy(kept.body))
        token = _Mutation(ref_id, kept, self._documents)
        try:
            yield token
            token.commit(self._now)
            self._publish_indexes(ref_id, token)
        finally:
            token.active = False

    def load(self, ref_id: int, *, tx: Any = None) -> SeTree:
        """The live tree of a design. A design that is retired, or that is
        not there, has no live blocks, as with the SQL store."""
        body = self._body(ref_id, tx) or {}
        tree = self._tree(ref_id, body, tx=tx)
        load_implements(
            tree, (body.get("meta") or {}).get("implements") or [], self.references
        )
        return tree

    def restore(self, ref_id: int, state: str, *, tx: _Mutation) -> None:
        """Stage a Restore against the revision read on entry to the mutation."""
        if not self._documents.history:
            raise NotSetUp("undo needs a store that keeps earlier states")
        if (
            not isinstance(tx, _Mutation)
            or not tx.active
            or tx.creating
            or tx.ref_id != ref_id
            or tx.documents is not self._documents
        ):
            raise ValueError("restore needs the active mutation of this design")
        kept = tx.kept
        if kept is None:
            raise NotFound(f"se design {ref_id} not found")
        try:
            body = self._documents.read(kept.path, state).json
        except DocumentMissing as exc:
            raise NotFound("the store no longer holds that design version") from exc
        if body["identity"] != kept.body["identity"]:
            raise NotFound("that version belongs to a previous design with this slug")
        tx.kept = kept._replace(body=body)
        tx.stage_needs(self._tree(ref_id, body, tx=tx))
        tx.restore_state = state
        tx.changed = True

    def _tree(self, ref_id: int, body: dict[str, Any], *, tx: Any = None) -> SeTree:
        tree = persist.tree_from_json(
            body.get("tree") or {"format": persist.TREE_JSON_FORMAT},
            store=self._tree_handle,
        )
        # ``template: true`` of every workspace record of the design, as
        # persist.load_tree reads it from the meta.
        workspaces = (body.get("meta") or {}).get("workspaces") or {}
        for record in workspaces.values():
            if not isinstance(record, dict):
                continue
            for name in record.get("templates") or []:
                node = tree.blocks.get(str(name))
                if node is not None:
                    node.template_only = True

        def read_trace(home: int, root: Any) -> dict[str, Any] | None:
            unit = self._view(
                ref_id, tx if isinstance(tx, _Mutation) and tx.active else None
            )
            return self._read_trace(unit, home, root)

        tree.traces = persist.cached_trace_resolver(ref_id, read_trace)
        if self._host is not None:
            cad = self._host.cad
            tree.field_loader = (
                cad.field_loader() if cad.fills("field_loader") else None
            )
            self._name_measurands(tree, self._host)
        return tree

    @staticmethod
    def _name_measurands(tree: SeTree, host: Host) -> None:
        """A measure names its measurand by the record's id; the slug is a
        name that can change. Where the host keeps records, the name shown
        follows the record, as :func:`precis_se.persist.load_tree` does."""
        records = host.records
        if not records.fills("get"):
            return
        live: dict[int, str | None] = {}
        for spec in tree.measures:
            taxon = spec.measurand_ref
            if taxon is None:
                continue
            if taxon not in live:
                record = records.get("taxon", int(taxon))
                slug = (record.meta or {}).get("slug") if record is not None else None
                live[taxon] = str(slug) if slug else None
            if live[taxon] is not None:
                spec.measurand_live = live[taxon]

    def save(
        self,
        *,
        ref_id: int,
        tree: SeTree,
        card_text: str,
        index_op_frames: bool = True,
        tx: Any = None,
    ) -> None:
        def keep(body: dict[str, Any]) -> None:
            persist.assign_uids(tree, _uids(body), self._mint)
            body["tree"] = persist.saved_json(tree, now=self._now())
            body["card"] = card_text

        # A unit of work on another design is not this one's: the save
        # then goes out on its own, as it did before it carried a trace.
        token = tx if isinstance(tx, _Mutation) and tx.ref_id == ref_id else None
        with self._writing(ref_id, token, require_design=False) as unit:
            if unit.creating:
                unit.assigned_blocks.extend(
                    block for block in tree.blocks.values() if block.uid is None
                )
            if not self._change(ref_id, unit, keep):
                raise NotFound(f"se design {ref_id} not found")
            if self._host is not None:
                # A put or workspace save may hand us a freshly built tree.
                # Resolve ports and field geometry as a loaded tree would.
                persist.attach_catalog(self._tree_handle, tree)
                persist.attach_boards(self._tree_handle, tree)
                if tree.field_loader is None and any(
                    (block.envelope or "").startswith("field:")
                    for block in tree.blocks.values()
                ):
                    cad = self._host.cad
                    if cad.fills("field_loader"):
                        tree.field_loader = cad.field_loader()
            unit.stage_needs(tree)
            if not tree.op_frames:
                return
            name = f"{unit.folder}/traces/op.json"
            prior = self._trace_in(unit.json(name), OP_TRACE_ROOT)
            trace, added = persist.fold_op_frames(
                prior["frames"] if prior else [], copy.deepcopy(tree.op_frames)
            )
            unit.stage(
                name,
                {
                    "format": 1,
                    "at": self._trace_time(unit, unit.numbers("traces/runs")),
                    "trace": trace,
                },
            )
            if (
                index_op_frames
                and self._host is not None
                and self._host.records.fills("get", "patch_meta")
            ):
                # Publish the index only once the trace and design number are final.
                unit.op_record_updates.extend(
                    (copy.copy(node), frame)
                    for node, frame in persist.op_frame_targets(tree, added)
                )
            if unit.creating:
                unit.consumed_frames.append((tree, tree.op_frames.copy()))
        tree.op_frames.clear()

    def set_ray_digests(
        self,
        ref_id: int,
        *,
        block: str,
        ray: str,
        digests: list[dict[str, Any]],
        tx: _Mutation,
    ) -> None:
        with self._writing(ref_id, tx, require_design=False) as unit:
            if unit.kept is None:
                return
            body = unit.kept.body
            for position, node in enumerate(_blocks(body)):
                if node["name"] == block and ray in (node.get("rays") or {}):
                    # A checkpoint in this unit may still name the old tree.
                    if unit.snapshots:
                        body["tree"] = copy.deepcopy(body["tree"])
                        node = body["tree"]["blocks"][position]
                    node["rays"][ray]["digests"] = copy.deepcopy(digests)
                    unit.changed = True
                    return

    def _trace_time(self, unit: _Mutation, runs: list[int]) -> str:
        """Keep append order when the op trace and a run get the same clock reading."""
        folder = f"{unit.folder}/traces"
        names = [f"{folder}/op.json"]
        if runs:
            names.append(f"{folder}/runs/{runs[-1]}.json")
        at = self._now()
        for name in names:
            row = unit.json(name)
            if (
                isinstance(row, dict)
                and (previous := self._stored_time(row)) is not None
                and at <= previous
            ):
                at = previous + timedelta(microseconds=1)
        return at.isoformat()

    @staticmethod
    def _stored_time(row: dict[str, Any]) -> datetime | None:
        try:
            return _when(row.get("at"))
        except ValueError:
            return None

    @staticmethod
    def _trace_in(row: Any, root: Any) -> dict[str, Any] | None:
        if not isinstance(row, dict) or row.get("trace") is None:
            return None
        return persist.matching_trace(trace_schema.dumps(row["trace"]), root)

    def _read_trace(
        self, unit: _Mutation, home: int, root: Any
    ) -> dict[str, Any] | None:
        if unit.kept is None:
            return None
        folder = f"{unit.folder}/traces"
        job = None if home == unit.ref_id else home
        names = [
            f"{folder}/runs/{n}.json" for n in reversed(unit.numbers("traces/runs"))
        ]
        if job is None:
            names.append(f"{folder}/op.json")
        candidates = []
        for name in names:
            row = unit.json(name)
            if (
                isinstance(row, dict)
                and row.get("run_job") == job
                and row.get("trace") is not None
            ):
                at = self._stored_time(row)
                if at is not None:
                    candidates.append((at, row))
        for _, row in sorted(candidates, key=lambda item: item[0], reverse=True):
            doc = self._trace_in(row, root)
            if doc is not None:
                return doc
        return None

    def keep_run(
        self,
        ref_id: int,
        *,
        workspace: str,
        manifest: str,
        trace: dict[str, Any] | None,
        truncated: bool = False,
        run_job: int | None = None,
        tx: Any = None,
    ) -> None:
        token = tx if isinstance(tx, _Mutation) else None
        with self._writing(ref_id, token) as unit:
            runs = unit.numbers("traces/runs")
            n = runs[-1] + 1 if runs else 1
            name = f"{unit.folder}/traces/runs/{n}.json"
            row = {
                "format": 1,
                "at": self._trace_time(unit, runs),
                # The design's own number says what no job says: the run
                # is the design's.
                "run_job": None if run_job == ref_id else run_job,
                "workspace": workspace,
                "manifest": manifest,
                "trace": copy.deepcopy(trace),
                "truncated": truncated,
            }
            unit.writes[name] = Write(name, row, expect=None)

    def retire(self, ref_id: int) -> tuple[int, list[str], dict[str, str]]:
        """Write the retired design first, then retire its unshared structures
        through the host, one call per structure. These writes are separate
        units of work. A failure leaves earlier writes in place."""
        kept = self._read(ref_id)
        if kept is None:
            raise NotFound(f"se design {ref_id} not found (or already retired)")
        body = kept.body
        blocks = _blocks(body)
        bound = sorted({slug for kind, slug in _bindings(body) if kind == "structure"})
        body["retired_at"] = body["updated_at"] = self._now().isoformat()
        # No block of a retired design is live. What it had stays readable.
        body["retired_tree"], body["tree"] = body.get("tree"), None
        self._documents.write_json(kept.path, body, expect=kept.revision)
        records = self._host.records if self._host is not None else None
        if records is None or not records.fills("get"):
            # Without a lookup nothing is known of a structure, so none
            # is said to stay.
            return len(blocks), [], {}
        retired: list[str] = []
        still: dict[str, str] = {}
        for slug in bound:
            record = records.get("structure", slug)
            if record is None:
                continue
            if not records.fills("retire"):
                still[slug] = STRUCTURE_STAYS
                continue
            names = sorted(
                name
                for other in self.uses("structure", slug)
                if (name := self.slug_of(other)) is not None
            )
            if names:
                still[slug] = "bound by " + ", ".join(names)
            elif persist._is_protected_structure(self._tree_handle, record.id):
                still[slug] = "protected"
            else:
                records.retire(record.id)
                retired.append(slug)
        return len(blocks), retired, still

    def provenance(
        self, *, ref_id: int | None = None, margin_only: bool = False
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        # The live blocks of every design, as the SQL store reads the block
        # rows: a retired design has none.
        for kept in self._live():
            if kept.number is None or (ref_id is not None and kept.number != ref_id):
                continue
            body = kept.body
            claims = [
                (str(block["name"]), str(param), entry)
                for block in _blocks(body)
                for param, entry in (block.get("provenance") or {}).items()
            ] + [
                (str(measure["block"]), f"measure:{measure['name']}", entry)
                for measure in (body.get("tree") or {}).get("measures") or []
                if (entry := measure.get("provenance"))
            ]
            rows += [
                {
                    "ref_id": kept.number,
                    "block": block,
                    "param": param,
                    "entry": dict(entry or {}),
                }
                for block, param, entry in claims
                if not margin_only or "margin_origin" in (entry or {})
            ]
        rows.sort(key=lambda row: (row["ref_id"], row["block"], row["param"]))
        return rows


def _retired_key(key: str) -> bool:
    identity = key.removeprefix("by-id/retired-")
    return identity != key and bool(identity) and is_slug(f"retired-{identity}")


def _blocks(body: dict[str, Any]) -> list[dict[str, Any]]:
    return list((body.get("tree") or {}).get("blocks") or [])


def _bindings(body: dict[str, Any]) -> Iterator[tuple[str, str]]:
    for block in _blocks(body):
        if block.get("bound_kind") and block.get("bound"):
            yield block["bound_kind"], block["bound"]
        for port in (block.get("ports") or {}).values():
            if port.get("bound_design"):
                yield "structure", port["bound_design"]


def _uids(body: dict[str, Any]) -> dict[str, int]:
    """``name → uid`` of the live blocks of a design as stored."""
    return {
        str(block["name"]): int(block["uid"])
        for block in _blocks(body)
        if block.get("uid") is not None
    }


class DocumentHost(Host):
    """A host that reads se references and keeps designs, history, states and the hexfold catalogue
    as documents. Loaded trees use ``tree_host`` for their other needs when
    supplied. On its own this host keeps no structures, CAD designs or components."""

    def __init__(
        self,
        documents: Documents,
        *,
        tree_host: Any = None,
        prefix: str = "designs",
        now: Callable[[], datetime] | None = None,
    ) -> None:
        from precis_se.history_documents import DocumentHistory
        from precis_se.states_documents import DocumentStates

        self._documents = documents
        self.designs = DocumentDesigns(
            documents,
            self if tree_host is None else tree_host,
            prefix=prefix,
            now=now,
        )
        self.references = self.designs.references
        self.history = DocumentHistory(self.designs)
        self.states = DocumentStates(self.designs)
        self.hexfold = DocumentHexfold(documents, prefix, self.designs._now)

    def documents(self) -> Documents:
        return self._documents
