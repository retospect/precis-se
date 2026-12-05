"""A document store whose revisions are serial numbers.

The two stores of :mod:`precis_se.docstore` take the revision of a document
from its content. A store over records of a database would use the version
of the record: every write gets a new revision, also one that changes
nothing. The tests of the document store of designs run on this one, so
that nothing there counts on a revision being a hash, and it is held to
the same contract as the other two (``tests/test_se_docstore.py``).

``log`` is every write and delete in order, as ``(operation, name)``.
"""

from __future__ import annotations

from collections.abc import Iterable

from precis_se.docstore import Delete, MemoryStore, Write


class SerialStore(MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self._serial = 0
        self.log: list[tuple[str, str]] = []

    def apply(self, changes: Iterable[Write | Delete]) -> dict[str, str | None]:
        made = super().apply(changes)
        for name, revision in made.items():
            if revision is None:
                self.log.append(("delete", name))
                continue
            self._serial += 1
            content, _ = self._docs[name]
            self._docs[name] = (content, f"r{self._serial}")
            made[name] = f"r{self._serial}"
            self.log.append(("write", name))
        return made
