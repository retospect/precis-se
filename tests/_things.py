"""A document host's things, maintained after each accepted unit of changes."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from threading import RLock
from typing import Any, cast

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
)

from precis_se.design_documents import NAMESPACE, DocumentHost, SeNamespace
from precis_se.host import Described, Found, Namespace
from precis_se.load_documents import Adopt, converted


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
        self, documents: DocumentStore, namespace: Namespace = NAMESPACE
    ) -> None:
        self._documents = documents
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
            return self._numbers.get(slug)

    def slug_of(self, number: int) -> str | None:
        with self._lock:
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
            made = self._documents.apply(changes)
            slugs = dict.fromkeys(self.namespace.design_of(name) for name in made)
            for slug in slugs:
                if slug is None:
                    continue
                desc = self.namespace.describe(slug, self._read)
                number = self.thing(slug)
                held = self._things[number] if number is not None else None
                if desc is None:
                    if held is not None:
                        held.retired = True
                    continue
                if (
                    held
                    and held.retired
                    and not (
                        desc.identity is not None
                        and held.description
                        and desc.identity == held.description.identity
                    )
                ):
                    held.slug = None
                    held = None
                if held is None:
                    held = self._things[self._next] = _Thing(slug)
                    self._numbers[slug] = self._next
                    self._next += 1
                held.retired = False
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
