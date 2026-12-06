"""The hexfold catalogue as one document per environment hash.

A row belongs to no design. Even with the token of a design mutation,
put publishes its own unit at once. Its rows survive a later failure of
that design's unit.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from mcp_dispatch_store import ANY, DocumentMissing, RevisionConflict, Write

from precis_se.host import Documents, Tx


class DocumentHexfold:
    def __init__(
        self, documents: Documents, designs_prefix: str, now: Callable[[], datetime]
    ) -> None:
        self._documents = documents
        self._prefix = str(PurePosixPath(designs_prefix).with_name("catalogue")) + "/"
        self._now = now

    def fills(self, *operations: str) -> bool:
        return all(op in {"get", "put", "rows"} for op in operations)

    def get(
        self, key_hash: str, *, tx: Tx | None = None
    ) -> tuple[str, dict[str, Any]] | None:
        try:
            body = self._documents.read_json(f"{self._prefix}{key_hash}.json")
        except DocumentMissing:
            return None
        return body["zone"], body["row"]

    def put(
        self, rows: list[dict[str, Any]], *, force: bool = False, tx: Tx | None = None
    ) -> None:
        writes: dict[str, Write] = {}
        updated_at = self._now().isoformat()
        for row in rows:
            name = f"{self._prefix}{row['key_hash']}.json"
            if not force and (
                name in writes or self._documents.revision(name) is not None
            ):
                continue
            body = {
                "format": 1,
                "zone": row["zone"],
                "key": row["key"],
                "row": row["row"],
                "source": row["source"],
                "hexfold_version": row["hexfold_version"],
                "updated_at": updated_at,
            }
            writes[name] = Write(name, body, expect=ANY if force else None)
        while writes:
            try:
                self._documents.apply(writes.values())
                return
            except RevisionConflict as conflict:
                # A concurrent insert won. The refused unit wrote nothing.
                del writes[conflict.name]

    def rows(
        self,
        *,
        zone: str | None = None,
        source: str | None = None,
        without_source: str | None = None,
        tx: Tx | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        result = []
        for name in self._documents.names(self._prefix):
            body = self._documents.read_json(name)
            if zone is not None and body["zone"] != zone:
                continue
            if source is not None and body["source"] != source:
                continue
            if without_source is not None and body["source"] == without_source:
                continue
            result.append((body["zone"], body["row"]))
        return result
