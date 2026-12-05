"""Named documents in memory: the :class:`precis_se.host.Documents` the tests
of the document store of designs run on.

The package holds no implementation of ``Documents``. This one states the
interface in the smallest form: a revision is a serial number of the store,
so every write of every document gets a new one.
"""

from __future__ import annotations

import json
from typing import Any

from precis_se.host import ANY_REVISION, Document, RevisionConflict, document_path


class MemoryDocuments:
    def __init__(self) -> None:
        #: path -> (revision, "json" or "bytes", content)
        self._kept: dict[str, tuple[str, str, Any]] = {}
        self._serial = 0
        #: every write and delete, in order: (operation, path)
        self.log: list[tuple[str, str]] = []

    def _expect(self, path: str, expect: str | None) -> None:
        kept = self._kept.get(document_path(path))
        if expect is None:
            if kept is not None:
                raise RevisionConflict(f"{path} exists")
        elif expect != ANY_REVISION and (kept is None or kept[0] != expect):
            raise RevisionConflict(
                f"{path} is at {kept[0] if kept else 'nothing'}, not {expect}"
            )

    def _keep(self, path: str, kind: str, content: Any, expect: str | None) -> str:
        self._expect(path, expect)
        self._serial += 1
        self._kept[path] = (str(self._serial), kind, content)
        self.log.append(("write", path))
        return str(self._serial)

    def read(self, path: str) -> Document | None:
        kept = self._kept.get(document_path(path))
        if kept is None:
            return None
        revision, kind, content = kept
        if kind == "json":
            return Document(path, revision, json=json.loads(content))
        return Document(path, revision, data=content)

    def write_json(self, path: str, value: Any, *, expect: str | None) -> str:
        # Kept as text: what is read back is JSON and nothing the writer
        # still holds.
        return self._keep(path, "json", json.dumps(value), expect)

    def write_bytes(self, path: str, data: bytes, *, expect: str | None) -> str:
        return self._keep(path, "bytes", bytes(data), expect)

    def delete(self, path: str, *, expect: str | None) -> None:
        if expect is None or document_path(path) not in self._kept:
            raise RevisionConflict(f"{path}: nothing to delete at {expect}")
        self._expect(path, expect)
        del self._kept[path]
        self.log.append(("delete", path))

    def names(self, prefix: str = "") -> list[str]:
        return sorted(path for path in self._kept if path.startswith(prefix))
