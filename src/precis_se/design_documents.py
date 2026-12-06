"""The designs kept as named documents: the second store of designs.

:mod:`precis_se.persist` keeps a design as rows of the ``se_*`` tables.
This module keeps it as one JSON document. It is written against
:data:`precis_se.host.Documents` and nothing else, so whatever implements
named documents keeps designs: a directory on disk
(:class:`precis_se.docstore.DirectoryStore`), or records of a file type in
a database.

Layout under ``prefix`` (``designs`` unless said otherwise):

``<prefix>/index.json``
    ``{"format", "next_id", "next_uid", "folders": {"<id>": "<slug>"}}``:
    the next id of a design, the next uid of a block, and the folder of
    every id handed out, which is the slug the design was made with.
``<prefix>/<slug>/design.json``
    The design of that slug: the live one, or the one retired last when
    none is live. ``{"format", "id", "slug", "title", "meta",
    "created_at", "updated_at", "retired_at", "card", "tree",
    "retired_tree"}``. ``tree`` is the live block tree in the form
    :func:`precis_se.persist.saved_json` gives it, ``card`` the search
    text of the design, ``retired_tree`` the tree a retired design had.
``<prefix>/<slug>/retired-<id>.json``
    A retired design whose slug a later design took. Its ``slug`` is
    ``null`` from then on, as the SQL store has it, and ``slug_was`` says
    what it was.

The design's op trace is in ``traces/op.json``. Each workspace import
keeps its manifest and trace in ``traces/runs/<n>.json``.

A design's revisions, named checkpoints, envelope log and branch are
kept beside it by :mod:`precis_se.history_documents`. Its block states and
scenario are kept there by :mod:`precis_se.states_documents`. If its slug is
taken again, these documents and the traces move into ``retired-<id>/``
in that folder.
An earlier state of the design itself stays at the name it was saved at.

:mod:`precis_se.catalogue_documents` keeps the shared hexfold catalogue
beside the designs folder, one document per environment hash.

**Designs that come from the SQL store.**
:mod:`precis_se.export_documents` writes the designs of a database into
this layout, each with the id it had. A retired design that had lost its
slug there is at ``<prefix>/by-id/retired-<id>.json``: the index names
that folder for its id, and it is found by its id as any retired design
is. Beside the designs of a folder the export leaves ``archive/<id>/``
with the rows the design had. This store does not read the archives.

Both stores keep the same tree for the same saves, and answer the same at
the edges (``tests/test_se_design_stores.py``). What they share to get
there: the JSON form of a tree, the rule by which a block keeps or gets
its uid (:func:`precis_se.persist.assign_uids`), the form a save keeps
(:func:`precis_se.persist.saved_json`) and the wiring of a loaded tree
(:func:`precis_se.persist.tree_from_json`).

**Units of work.** Documents have no transactions; a write names the
revision it expects. :meth:`DocumentDesigns.mutation` reads the design
and yields a token. The operations that are given the token as ``tx=``
work on the token's copy, and the copy is written once when the block
ends, expecting the revision that was read. Another writer in between
makes that write raise :class:`~precis_se.docstore.RevisionConflict`; an
exception inside the block leaves the document as it was. Without a
token each operation reads, changes and writes on its own.

**The index is written first.** A new design is one unit of the document
store (:meth:`~precis_se.docstore.DocumentStore.apply`): the index, the
retired design of the slug moved aside, the design. A unit that is refused
changes nothing, so a design that loses its slug to another writer uses up
no id. On a store whose units are not atomic (a directory) a process can
die between two of the writes. The index hands out the ids, so it goes
first: what is left then is an id that no design has, which reads as "no
such design". The other order would leave a design whose id the next
design is given too. The uids of new blocks are taken from the index in a
write of their own, before the design is written, for the same reason,
and so that two designs saved at once do not wait on each other.

**Where this store differs from the SQL store:**

* A slug names a folder, so it must be one segment of a document name
  (:func:`precis_se.docstore.check_name`): lower-case letters, digits,
  ``.``, ``_`` and ``-``, starting with a letter or a digit and not ending
  with a dot. The SQL store takes any text.
* ``updated_at`` moves with every write of the design but one, the
  digests of a ray alone; in the SQL store it moves with ``stamp_meta``
  only.
* A save to a design that is not there raises ``NotFound``; the SQL store
  fails on the foreign key.

**Not kept by this store**, and kept by the SQL store:

* the uid of a block of *another* design that a template names: when that
  block is relabelled there, the reference here dangles;
* a search index: ``card`` is in the document and nothing indexes it;
* :meth:`~precis_se.host.Designs.completion_snapshot`, which answers
  :class:`~precis_se.host.NotSetUp`;
* structures: their records are the host's. :meth:`DocumentDesigns.retire`
  writes the design first and then retires, through the host's records
  and in a call each, the structures no other live design binds; the SQL
  store does all of it in one transaction. A host that only looks
  records up names them as kept, and a host without records names none;
* a unit of work over more than one design. A design shares its unit
  with its history. :class:`DocumentHost` has no ``transaction``.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, NamedTuple, TypeVar

from psycopg.errors import ForeignKeyViolation

from precis.errors import BadInput, Conflict, NotFound
from precis_geom import trace_schema
from precis_se import persist
from precis_se.catalogue_documents import DocumentHexfold
from precis_se.docstore import (
    ANY,
    BadName,
    Delete,
    Document,
    DocumentMissing,
    RevisionConflict,
    Write,
    check_name,
    revision_of,
)
from precis_se.host import Documents, Host, NotSetUp
from precis_se.ops import OP_TRACE_ROOT, SeTree

INDEX_FORMAT: Final = "se-designs/1"
DESIGN_FORMAT: Final = "se-design/1"

#: Why a structure that a retired design bound is still there.
STRUCTURE_STAYS: Final = "designs kept as documents retire no structure"

#: How often a write of the index is tried again when another writer got
#: there first. The index changes only when a design or a block is new.
_INDEX_TRIES: Final = 16

#: The operations of :class:`precis_se.host.Designs` this store carries out.
_FILLED: Final = frozenset(
    {
        "find",
        "newest",
        "create",
        "stamp_meta",
        "mutation",
        "load",
        "save",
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
    }
)

_T = TypeVar("_T")


def _when(text: Any) -> datetime | None:
    return datetime.fromisoformat(text) if isinstance(text, str) else None


def is_slug(slug: Any) -> bool:
    """Whether ``slug`` can be the slug of a design in this store: one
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


@dataclass(frozen=True)
class DesignRecord:
    """The record of a design as this store keeps it."""

    id: int
    slug: str | None
    title: str | None
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    retired_at: datetime | None = None


class _Kept(NamedTuple):
    """A design as read: its document, the revision it had and where it is."""

    body: dict[str, Any]
    revision: str
    path: str


class _Mutation:
    """The token of :meth:`DocumentDesigns.mutation`: the design as read
    and whether anything changed it. ``kept`` is ``None`` when there is no
    such design: the unit of work then holds nothing."""

    def __init__(self, ref_id: int, kept: _Kept | None, documents: Documents) -> None:
        self.ref_id = ref_id
        self.kept = kept
        self.active = True
        self.changed = False
        self.documents = documents
        self.reads: dict[str, Document | None] = {}
        self.writes: dict[str, Write] = {}
        self.snapshots: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    @property
    def folder(self) -> str:
        """Where the design keeps its history, also after its slug is reused."""
        assert self.kept is not None
        parent, name = self.kept.path.rsplit("/", 1)
        return parent if name == "design.json" else f"{parent}/{name[:-5]}"

    def read(self, name: str) -> Document | None:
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

    def numbers(self, folder: str) -> list[int]:
        """Numbered JSON documents below the design, including staged writes."""
        if self.kept is None:
            return []
        prefix = f"{self.folder}/{folder}/"
        names = set(self.documents.names(prefix)) | {
            n for n in self.writes if n.startswith(prefix)
        }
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

    def commit(self, now: Callable[[], datetime]) -> None:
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
        changes = [Write(self.kept.path, self.kept.body, expect=self.kept.revision)]
        # On files a process can die between replacements. Content goes
        # first, then the immutable saves, then the menu that names them.
        history = f"{self.folder}/history.json"
        changes.extend(write for name, write in self.writes.items() if name != history)
        if history in self.writes:
            changes.append(self.writes[history])
        self.documents.apply(changes)


class DocumentDesigns:
    """:class:`precis_se.host.Designs` over :class:`~precis_se.host.Documents`.

    ``host`` is what a loaded tree is wired to: the other needs of the
    host this store is part of. Without one a loaded tree is bare design
    data. ``now`` is the clock; a test sets it.
    """

    def __init__(
        self,
        documents: Documents,
        host: Host | None = None,
        *,
        prefix: str = "designs",
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._documents = documents
        self._host = host
        self._prefix = check_name(prefix)
        self._index_name = f"{self._prefix}/index.json"
        self._now = now if now is not None else lambda: datetime.now(UTC)

    def fills(self, *operations: str) -> bool:
        return all(operation in _FILLED for operation in operations)

    # ── the documents ────────────────────────────────────────────────────

    def _design_path(self, slug: str) -> str:
        if is_slug(slug):
            return f"{self._prefix}/{slug}/design.json"
        raise BadInput(
            f"se design slug {slug!r} cannot name a folder of documents: use "
            "lower-case letters, digits, '.', '_' and '-', starting with a "
            "letter or a digit and not ending with a dot, and not 'index.json'"
        )

    def _retired_path(self, slug: str, ref_id: int) -> str:
        return f"{self._prefix}/{slug}/retired-{ref_id}.json"

    def _index(self) -> tuple[dict[str, Any], str | None]:
        try:
            found = self._documents.read(self._index_name)
        except DocumentMissing:
            return (
                {"format": INDEX_FORMAT, "next_id": 1, "next_uid": 1, "folders": {}},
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

        def take(index: dict[str, Any]) -> list[int]:
            first = int(index["next_uid"])
            index["next_uid"] = first + count
            return list(range(first, first + count))

        return self._change_index(take)

    def _at(self, path: str) -> _Kept | None:
        try:
            found = self._documents.read(path)
        except DocumentMissing:
            return None
        return _Kept(found.json, found.revision, path)

    def _read(
        self, design: int | str, *, include_retired: bool = False
    ) -> _Kept | None:
        """A design as it is stored. An ``int`` is an id, a ``str`` a slug,
        as the SQL store reads them: a slug names the live design, or with
        ``include_retired`` the one retired last when none is live."""
        if isinstance(design, int):
            folder = self._index()[0]["folders"].get(str(design))
            if folder is None:
                return None
            kept = self._at(self._design_path(folder))
            if kept is None or kept.body.get("id") != design:
                kept = self._at(self._retired_path(folder, design))
        else:
            try:
                kept = self._at(self._design_path(design))
            except BadInput:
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
    def _record(body: dict[str, Any]) -> DesignRecord:
        return DesignRecord(
            id=int(body["id"]),
            slug=body.get("slug"),
            title=body.get("title"),
            meta=dict(body.get("meta") or {}),
            created_at=_when(body.get("created_at")),
            updated_at=_when(body.get("updated_at")),
            retired_at=_when(body.get("retired_at")),
        )

    def _live(
        self, *, include_retired: bool = False, tx: _Mutation | None = None
    ) -> Iterator[dict[str, Any]]:
        """The documents of the live designs, the newest first."""
        folders = self._index()[0]["folders"]
        for ref_id in sorted(map(int, folders), reverse=True):
            if isinstance(tx, _Mutation) and tx.ref_id == ref_id:
                kept = tx.kept
            elif include_retired:
                kept = self._read(ref_id, include_retired=True)
            else:
                kept = self._at(self._design_path(folders[str(ref_id)]))
            if kept is not None and kept.body["id"] == ref_id:
                if include_retired or kept.body.get("retired_at") is None:
                    yield kept.body

    # ── the record of a design ───────────────────────────────────────────

    def find(
        self, design: int | str, *, include_retired: bool = False, tx: Any = None
    ) -> DesignRecord | None:
        body: dict[str, Any] | None = None
        held = tx.kept if isinstance(tx, _Mutation) else None
        if held is not None and design in (held.body["id"], held.body["slug"]):
            body = held.body
            if body.get("retired_at") is not None and not include_retired:
                body = None
        else:
            kept = self._read(design, include_retired=include_retired)
            body = kept.body if kept is not None else None
        return self._record(body) if body is not None else None

    def uses(self, kind: str, slug: str, *, tx: _Mutation | None = None) -> list[int]:
        return sorted(
            body["id"] for body in self._live(tx=tx) if (kind, slug) in _bindings(body)
        )

    def newest(self, *, limit: int, offset: int = 0) -> list[DesignRecord]:
        records: list[DesignRecord] = []
        for position, body in enumerate(self._live()):
            if position >= offset + limit:
                break
            if position >= offset:
                records.append(self._record(body))
        return records

    def create(
        self, *, slug: str, title: str, meta: dict[str, Any], tx: Any = None
    ) -> DesignRecord:
        """A new design. Its slug is free when no live design holds it: a
        retired design of that slug moves aside and keeps its id.

        One unit of the document store, the index first (module
        docstring). When another writer changed the index in between, the
        unit is made again from what is there then."""
        path = self._design_path(slug)
        for attempt in range(_INDEX_TRIES):
            held = self._at(path)
            if held is not None and held.body.get("retired_at") is None:
                raise Conflict(
                    f"slug {slug!r} is held by a live se design: "
                    "the new design cannot take it"
                )
            index, index_revision = self._index()
            ref_id = int(index["next_id"])
            index["next_id"] = ref_id + 1
            index["folders"][str(ref_id)] = slug
            at = self._now().isoformat()
            body = {
                "format": DESIGN_FORMAT,
                "id": ref_id,
                "slug": slug,
                "title": title,
                "meta": dict(meta),
                "created_at": at,
                "updated_at": at,
                "retired_at": None,
                "card": "",
                "tree": None,
            }
            unit: list[Write | Delete] = [
                Write(self._index_name, index, expect=index_revision)
            ]
            if held is not None:
                # The copy before the design that replaces it: were the last
                # write lost, the retired design would be in both places,
                # and in neither otherwise.
                unit.append(
                    Write(
                        self._retired_path(slug, int(held.body["id"])),
                        {**held.body, "slug": None, "slug_was": slug},
                        expect=ANY,
                    )
                )
                unit.extend(self._move_history(slug, int(held.body["id"])))
            unit.append(
                Write(path, body, expect=held.revision if held is not None else None)
            )
            try:
                self._documents.apply(unit)
            except RevisionConflict as conflict:
                if conflict.name != self._index_name:
                    raise Conflict(
                        f"slug {slug!r} was taken while this design was made"
                    ) from None
                if attempt == _INDEX_TRIES - 1:
                    raise  # the index kept changing
                continue
            return self._record(body)
        raise AssertionError("unreachable")

    def _move_history(self, slug: str, old_id: int) -> list[Write | Delete]:
        """Move the retired design's history aside with its record."""
        folder = f"{self._prefix}/{slug}/"
        names = self._documents.names(folder + "revisions/")
        names.extend(self._documents.names(folder + "traces/"))
        names.extend([folder + "history.json", folder + "states.json"])
        changes: list[Write | Delete] = []
        for name in names:
            found = self._at(name)
            if found is not None:
                aside = f"{folder}retired-{old_id}/{name.removeprefix(folder)}"
                # A directory may already have made the copy before a
                # previous attempt stopped. Its content must still match.
                expect = found.revision if self._documents.revision(aside) else None
                changes.extend(
                    [
                        Write(aside, found.body, expect=expect),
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
        for body in self._live():
            if len(rows) >= limit:
                break
            rows.append(
                {
                    "ref_id": int(body["id"]),
                    "slug": body["slug"],
                    "title": body.get("title"),
                    "n_blocks": len(_blocks(body)),
                    "updated_at": _when(body.get("updated_at")),
                }
            )
        return rows

    def completion_snapshot(self, ref_id: int, *, tx: Any = None) -> Any:
        raise NotSetUp(
            "a document store of designs has no completion snapshot: "
            "designs.completion_snapshot is not set up"
        )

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
        finally:
            token.active = False

    def load(self, ref_id: int, *, tx: Any = None) -> SeTree:
        """The live tree of a design. A design that is retired, or that is
        not there, has no live blocks, as with the SQL store."""
        return self._tree(ref_id, self._body(ref_id, tx) or {}, tx=tx)

    def _tree(self, ref_id: int, body: dict[str, Any], *, tx: Any = None) -> SeTree:
        tree = persist.tree_from_json(
            body.get("tree") or {"format": persist.TREE_JSON_FORMAT},
            store=self._host,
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
        self, *, ref_id: int, tree: SeTree, card_text: str, tx: Any = None
    ) -> None:
        def keep(body: dict[str, Any]) -> None:
            persist.assign_uids(tree, _uids(body), self._mint)
            body["tree"] = persist.saved_json(tree, now=self._now())
            body["card"] = card_text

        # A unit of work on another design is not this one's: the save
        # then goes out on its own, as it did before it carried a trace.
        token = tx if isinstance(tx, _Mutation) and tx.ref_id == ref_id else None
        with self._writing(ref_id, token, require_design=False) as unit:
            if not self._change(ref_id, unit, keep):
                raise NotFound(f"se design {ref_id} not found")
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
            if self._host is not None and self._host.records.fills("get", "patch_meta"):
                persist.patch_op_records(
                    self._host.records, ref_id, tree, added, tx=unit
                )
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
        for body in self._live(include_retired=True):
            if ref_id is not None and int(body["id"]) != ref_id:
                continue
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
                    "ref_id": int(body["id"]),
                    "block": block,
                    "param": param,
                    "entry": dict(entry or {}),
                }
                for block, param, entry in claims
                if not margin_only or "margin_origin" in (entry or {})
            ]
        rows.sort(key=lambda row: (row["ref_id"], row["block"], row["param"]))
        return rows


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
    """A host that keeps designs, history, states and the hexfold catalogue
    as documents. A design that binds a structure, a cad design or a component
    says, where it is asked for one, that the host keeps none."""

    def __init__(
        self,
        documents: Documents,
        *,
        prefix: str = "designs",
        now: Callable[[], datetime] | None = None,
    ) -> None:
        from precis_se.history_documents import DocumentHistory
        from precis_se.states_documents import DocumentStates

        self.designs = DocumentDesigns(documents, self, prefix=prefix, now=now)
        self.history = DocumentHistory(self.designs)
        self.states = DocumentStates(self.designs)
        self.hexfold = DocumentHexfold(documents, prefix, self.designs._now)
