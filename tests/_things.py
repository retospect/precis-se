"""A document host's things, maintained after each accepted unit of changes."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING, Any, cast
from weakref import proxy

from mcp_dispatch_store import (
    Delete,
    Document,
    DocumentMissing,
    DocumentStore,
    MemoryStore,
    Restore,
    Write,
    check_bytes_name,
    check_json_name,
    revision_of,
)

from precis_se.design_documents import NAMESPACE, DocumentHost, SeNamespace
from precis_se.host import Described, Found, Namespace
from precis_se.load_documents import Adopt, converted

if TYPE_CHECKING:
    from precis.store import Store


@dataclass
class _Thing:
    slug: str | None
    description: Described | None = None
    retired: bool = False


@dataclass
class _Found:
    slug: str
    title: str
    score: float = 1.0


class ThingStore:
    """A document store with one numbered thing per design."""

    def __init__(
        self,
        documents: DocumentStore,
        namespace: Namespace = NAMESPACE,
        *,
        publish: Callable[
            [str, Described | None, int | None, _Thing | None, Any], int | None
        ]
        | None = None,
        transaction: Callable[[], AbstractContextManager[Any]] = nullcontext,
        lookup: Callable[[int | str], Any] | None = None,
    ) -> None:
        self._documents = documents
        self._publish = publish
        self._transaction = transaction
        self._lookup = lookup
        self.namespace = namespace
        self.atomic = documents.atomic
        self.history = documents.history
        self.names = documents.names
        self.revision = documents.revision
        self.versions = documents.versions
        self.read = documents.read
        self.read_json = documents.read_json
        self.read_bytes = documents.read_bytes
        self._lock = RLock()
        self._things: dict[int, _Thing] = {}
        self._numbers: dict[str, int] = {}
        self._next = 1

    def adopt(self, rows: Iterable[Adopt]) -> None:
        for row in rows:
            self._things[row.number] = _Thing(row.slug)
            self._numbers[row.slug] = row.number
            self._next = max(self._next, row.number + 1)

    def thing(self, slug: str) -> int | None:
        with self._lock:
            if self._lookup is not None:
                ref = self._lookup(slug)
                return ref.id if ref is not None else None
            return self._numbers.get(slug)

    def slug_of(self, number: int) -> str | None:
        with self._lock:
            if self._lookup is not None:
                ref = self._lookup(number)
                return ref.slug if ref is not None else None
            held = self._things.get(number)
            return held.slug if held else None

    def search(self, query: str, *, limit: int) -> list[Found]:
        with self._lock:
            query = query.casefold()
            return [
                _Found(held.slug, desc.title)
                for number in sorted(self._things, reverse=True)
                if (held := self._things[number]).slug
                and not held.retired
                and (desc := held.description)
                and (query in desc.title.casefold() or query in desc.text.casefold())
            ][: max(limit, 0)]

    def _read(self, name: str) -> Document | None:
        try:
            return self.read(name)
        except DocumentMissing:
            return None

    def apply(
        self, changes: Iterable[Write | Delete | Restore]
    ) -> dict[str, str | None]:
        with self._lock:
            changes = list(changes)
            slugs = dict.fromkeys(
                slug
                for change in changes
                if (slug := self.namespace.design_of(change.name)) is not None
            )
            if not slugs:
                return self._documents.apply(changes)
            proposed = {c.name: c for c in changes}

            def read(name: str) -> Document | None:
                change = proposed.get(name)
                if isinstance(change, Delete):
                    return None
                if isinstance(change, Restore):
                    return self.read(name, change.revision)
                if isinstance(change, Write):
                    field = "json" if name.endswith(".json") else "data"
                    return Document(
                        name, revision_of(change.content), **{field: change.content}
                    )
                return self._read(name)

            # A rejected document expectation rolls back the record writes too.
            updates = []
            with self._transaction() as tx:
                for slug in slugs:
                    desc = self.namespace.describe(slug, read)
                    old = self._numbers.get(slug)
                    held = self._things.get(old) if old is not None else None
                    if (
                        held
                        and held.retired == (desc is None)
                        and (desc is None or held.description == desc)
                    ):
                        continue
                    number = old
                    if (
                        desc
                        and held
                        and held.retired
                        and not (
                            desc.identity is not None
                            and held.description
                            and desc.identity == held.description.identity
                        )
                    ):
                        number = None
                    if self._publish:
                        number = self._publish(
                            slug, desc, number, held if number is not None else None, tx
                        )
                    if number is not None or desc is not None:
                        updates.append((slug, old, number, desc))
                made = self._documents.apply(changes)
            for slug, old, number, desc in updates:
                if number is None:
                    number = self._next
                    self._next += 1
                if old is not None and old != number:
                    self._things[old].slug = None
                self._numbers[slug] = number
                held = self._things.setdefault(number, _Thing(slug))
                held.retired = desc is None
                if desc is not None:
                    held.description = desc
            return made

    def write_json(self, name: str, value: Any, *, expect: Any) -> str:
        return cast(
            str, self.apply([Write(check_json_name(name), value, expect=expect)])[name]
        )

    def write_bytes(self, name: str, data: bytes, *, expect: Any) -> str:
        return cast(
            str, self.apply([Write(check_bytes_name(name), data, expect=expect)])[name]
        )

    def delete(self, name: str, *, expect: Any) -> None:
        self.apply([Delete(name, expect=expect)])

    def restore(self, name: str, revision: str, *, expect: Any) -> str:
        self.apply([Restore(name, revision, expect=expect)])
        return revision


def record_things(store: Store) -> ThingStore:
    """Publish the documents and their precis-mcp record changes as one test unit."""
    # Keep the weak-key cache from retaining a finished test's store.
    records = proxy(store)

    def lookup(key: str | int) -> Any:
        return records.get_ref(kind="se", id=key, include_deleted=True)

    def publish(
        slug: str,
        desc: Described | None,
        number: int | None,
        held: _Thing | None,
        tx: Any,
    ) -> int | None:
        previous = held.description if held else None
        if desc is None:
            if number is not None:
                records.retire_ref(number, conn=tx)
            return number
        if number is None:
            number = records.insert_ref(
                kind="se",
                slug=slug,
                title=desc.title,
                meta=dict(desc.data),
                conn=tx,
            ).id
        else:
            if held and held.retired:
                records.restore_ref(number, conn=tx)
            records.update_ref(
                number, title=desc.title, meta_patch=dict(desc.data), conn=tx
            )
            if previous and (removed := previous.data.keys() - desc.data.keys()):
                records.clear_ref_meta_keys(number, removed, source="se", conn=tx)
        if desc.text != (previous.text if previous else ""):
            records.chunks.upsert_card_combined(number, desc.text, conn=tx)
        return number

    return ThingStore(
        MemoryStore(),
        NAMESPACE,
        publish=publish,
        lookup=lookup,
        transaction=lambda: records.tx(),
    )


def loaded(
    source: DocumentStore,
    *,
    prefix: str = "designs",
    target: DocumentStore | None = None,
) -> DocumentHost:
    """Load an export into a fresh host with its existing thing numbers."""
    writes, adopt = converted(source, prefix=prefix)
    things = ThingStore(
        target if target is not None else MemoryStore(), SeNamespace(prefix)
    )
    things.adopt(adopt)
    things.apply(writes)
    return DocumentHost(things, prefix=prefix)
