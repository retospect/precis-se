"""A memory store that logs each accepted change as ``(operation, name)``."""

from __future__ import annotations

from collections.abc import Iterable

from mcp_dispatch_store import Delete, MemoryStore, Restore, Write


class LoggingStore(MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.apply_calls = 0
        self.log: list[tuple[str, str]] = []

    def apply(
        self, changes: Iterable[Write | Delete | Restore]
    ) -> dict[str, str | None]:
        self.apply_calls += 1
        changes = list(changes)
        made = super().apply(changes)
        self.log.extend(
            (type(change).__name__.lower(), change.name) for change in changes
        )
        return made
