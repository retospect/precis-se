"""Design history beside each design document.

A save adds revisions/<N>.json. Its snapshot, like a named checkpoint,
is a revision of design.json. Only history.json changes when a label,
envelope tightening or branch is recorded. Saves from a database export
are listed. Their trees stay in the archive and cannot be loaded here.
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from mcp_dispatch_store import DocumentMissing, Write, revision_of
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from precis.design.history import Branch, Checkpoint, Revision
from precis.errors import BadInput
from precis_se import persist
from precis_se.design_documents import DocumentDesigns, _Mutation
from precis_se.host import DocumentRevision
from precis_se.states_documents import copied_state_counts


def _empty() -> dict[str, Any]:
    return {
        "format": 1,
        "checkpoints": {},
        "next_checkpoint": -1,
        "envelope": [],
        "branch": None,
    }


def _history(unit: _Mutation) -> dict[str, Any]:
    if unit.kept is None:
        return _empty()
    return unit.json(f"{unit.folder}/history.json") or _empty()


def _write_history(unit: _Mutation, history: dict[str, Any]) -> None:
    unit.stage(f"{unit.folder}/history.json", history)


def _envelope(history: dict[str, Any]) -> int:
    log = history["envelope"]
    return log[-1]["revision"] if log else 0


def _revision(row: dict[str, Any]) -> Revision:
    return DocumentRevision(
        state=row["state"],
        rev=row["rev"],
        ops=deepcopy(row["ops"]),
        turn=row["turn"],
        checkpoint_id=row["rev"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def _checkpoint(ref_id: int, label: str, row: dict[str, Any]) -> Checkpoint:
    return Checkpoint(
        id=row["id"] if "id" in row else row["rev"],
        ref_id=ref_id,
        label=label,
        envelope_revision=row["envelope_revision"],
        headline=deepcopy(row["headline"]),
        reason=row.get("reason"),
        set_by=row.get("set_by"),
        created_at=datetime.fromisoformat(row["created_at"]),
    )


class DocumentHistory:
    """The history need over the same documents and unit of work as the designs."""

    def __init__(self, designs: DocumentDesigns) -> None:
        self.designs = designs

    def fills(self, *operations: str) -> bool:
        return all(
            op
            in {
                "current_revision",
                "mint_envelope_revision",
                "revision_log",
                "checkpoint",
                "load_checkpoint",
                "list_checkpoints",
                "record_save",
                "list_revisions",
                "revision",
                "record_branch",
                "copy_core_rows",
                "get_branch",
                "list_branches",
            }
            for op in operations
        )

    def current_revision(self, ref_id: int, *, tx: _Mutation | None = None) -> int:
        return _envelope(_history(self.designs._view(ref_id, tx)))

    def mint_envelope_revision(
        self,
        ref_id: int,
        *,
        reason: str | None = None,
        block_uid: int | None = None,
        set_by: str | None = None,
        tx: _Mutation | None = None,
    ) -> int:
        with self.designs._writing(ref_id, tx) as unit:
            history = _history(unit)
            revision = _envelope(history) + 1
            history["envelope"].append(
                dict(
                    revision=revision,
                    reason=reason,
                    block_uid=block_uid,
                    set_by=set_by,
                    created_at=self.designs._now().isoformat(),
                )
            )
            _write_history(unit, history)
            return revision

    def revision_log(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> list[dict[str, Any]]:
        return [
            {**row, "created_at": datetime.fromisoformat(row["created_at"])}
            for row in _history(self.designs._view(ref_id, tx))["envelope"]
        ]

    @staticmethod
    def _row(unit: _Mutation, rev: int | str) -> dict[str, Any] | None:
        if unit.kept is None:
            return None
        return unit.json(f"{unit.folder}/revisions/{rev}.json")

    def _snapshot_time(
        self,
        unit: _Mutation,
        history: dict[str, Any],
        numbers: list[int],
    ) -> str:
        """Keep the menu in save order even when two clock readings tie.

        Named and per-save checkpoints have separate id sequences. Their
        ids alone cannot break a clock tie between the two kinds.
        """
        at = self.designs._now()
        rows = list(history["checkpoints"].values())
        if numbers and (last := self._row(unit, numbers[-1])) is not None:
            rows.append(last)
        for row in rows:
            previous = datetime.fromisoformat(row["created_at"])
            if at <= previous:
                at = previous + timedelta(microseconds=1)
        return at.isoformat()

    def record_save(
        self,
        ref_id: int,
        *,
        ops: list[dict[str, Any]],
        turn: str | None = None,
        tx: _Mutation | None = None,
    ) -> int:
        with self.designs._writing(ref_id, tx) as unit:
            assert unit.kept is not None
            numbers = unit.numbers("revisions")
            rev = len(numbers) + 1
            history = _history(unit)
            row = dict(
                format=1,
                rev=rev,
                ops=deepcopy(ops),
                turn=turn,
                created_at=self._snapshot_time(unit, history, numbers),
                headline={
                    "rev": rev,
                    "blocks": len((unit.kept.body.get("tree") or {}).get("blocks", [])),
                },
                envelope_revision=_envelope(history),
            )
            unit.pin(f"rev-{rev}", row)
            name = f"{unit.folder}/revisions/{rev}.json"
            unit.writes[name] = Write(name, row, expect=None)
            # Check the envelope we read along with the save it numbered.
            _write_history(unit, history)
            return rev

    def revision(
        self, ref_id: int, rev: int, *, tx: _Mutation | None = None
    ) -> Revision | None:
        if rev < 1:
            return None
        row = self._row(self.designs._view(ref_id, tx), rev)
        return _revision(row) if row is not None else None

    def list_revisions(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> list[Revision]:
        unit = self.designs._view(ref_id, tx)
        return [
            _revision(row)
            for n in unit.numbers("revisions")
            if (row := self._row(unit, n)) is not None
        ]

    def checkpoint(
        self,
        ref_id: int,
        *,
        label: str,
        headline: dict[str, Any] | None = None,
        reason: str | None = None,
        set_by: str | None = None,
        tx: _Mutation | None = None,
    ) -> Checkpoint:
        label = (label or "").strip()
        if not label:
            raise ValueError("a checkpoint needs a non-empty label")
        if re.fullmatch(r"rev-[1-9][0-9]*", label):
            raise BadInput(
                f"checkpoint label {label!r} is reserved for a recorded save"
            )
        with self.designs._writing(ref_id, tx) as unit:
            assert unit.kept is not None
            payload = persist.tree_to_json(self.designs._tree(ref_id, unit.kept.body))
            history = _history(unit)
            labels = history["checkpoints"]
            if label in labels:
                ident = labels[label]["id"]
            else:
                ident = history["next_checkpoint"]
                history["next_checkpoint"] -= 1
            row = dict(
                id=ident,
                envelope_revision=_envelope(history),
                headline=deepcopy(headline or {}),
                reason=reason,
                set_by=set_by,
                created_at=self._snapshot_time(
                    unit, history, unit.numbers("revisions")
                ),
            )
            unit.pin(label, row)
            labels[label] = row
            _write_history(unit, history)
            return replace(_checkpoint(ref_id, label, row), payload=payload)

    def load_checkpoint(
        self, ref_id: int, label: str, *, tx: _Mutation | None = None
    ) -> Checkpoint | None:
        unit = self.designs._view(ref_id, tx)
        if unit.kept is None:
            return None
        row = _history(unit)["checkpoints"].get(label)
        if row is None:
            match = re.fullmatch(r"rev-([1-9][0-9]{0,18})", label)
            row = self._row(unit, match[1]) if match else None
        if row is None or row["state"] is None:
            return None
        state = row["state"]
        if label in unit.snapshots:
            _, body = unit.snapshots[label]
        else:
            try:
                body = unit.documents.read(unit.kept.path, state).json
            except DocumentMissing:
                return None
        payload = persist.tree_to_json(self.designs._tree(ref_id, body))
        return replace(_checkpoint(ref_id, label, row), payload=payload)

    def list_checkpoints(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> list[Checkpoint]:
        unit = self.designs._view(ref_id, tx)
        labels = dict(_history(unit)["checkpoints"])
        for n in unit.numbers("revisions"):
            row = self._row(unit, n)
            if row is not None:
                labels[f"rev-{n}"] = row
        checkpoints = [_checkpoint(ref_id, label, row) for label, row in labels.items()]
        return sorted(checkpoints, key=lambda cp: (cp.created_at, cp.id), reverse=True)

    def record_branch(
        self,
        ref_id: int,
        *,
        reason: str,
        parent_ref_id: int | None = None,
        parent_branch_id: int | None = None,
        headline: dict[str, Any] | None = None,
        envelope_revision: int | None = None,
        set_by: str | None = None,
        tx: _Mutation | None = None,
    ) -> Branch:
        reason = (reason or "").strip()
        if not reason:
            raise ValueError(
                "a branch needs a one-line reason — a branch list nobody can read "
                "is a tree browser with extra steps"
            )
        with self.designs._writing(ref_id, tx) as unit:
            parent = None
            parent_identity = None
            if parent_ref_id is not None:
                slug = (
                    unit.kept.body["slug"]
                    if parent_ref_id == ref_id and unit.kept
                    else unit.documents.slug_of(parent_ref_id)
                )
                if slug is None:
                    raise ForeignKeyViolation(
                        f"parent design {parent_ref_id} not found"
                    )
                path = self.designs._design_path(slug)
                if parent_ref_id == ref_id:
                    assert unit.kept is not None
                    revision = (
                        revision_of(unit.kept.body)
                        if unit.creating
                        else unit.kept.revision
                    )
                    parent_identity = unit.kept.body.get("identity")
                else:
                    if tx is None:
                        revision = unit.documents.revision(path)
                        try:
                            found = unit.documents.read(path, revision)
                        except DocumentMissing:
                            found = None
                    else:
                        found = unit.read(path)
                        revision = found.revision if found else None
                    if found is None or unit.documents.thing(slug) != parent_ref_id:
                        raise ForeignKeyViolation(
                            f"parent design {parent_ref_id} not found"
                        )
                    parent_identity = found.json.get("identity")
                parent = {"path": path, "revision": revision}
            if (
                parent_branch_id is not None
                and self.get_branch(parent_branch_id, tx=unit) is None
            ):
                raise ForeignKeyViolation(f"parent branch {parent_branch_id} not found")
            history = _history(unit)
            previous = history["branch"]
            row = dict(
                reason=reason,
                parent=parent,
                headline=deepcopy(headline or {}),
                set_by=set_by,
                envelope_revision=(
                    self.current_revision(parent_ref_id or ref_id, tx=unit)
                    if envelope_revision is None
                    else envelope_revision
                ),
                created_at=previous["created_at"]
                if previous
                else self.designs._now().isoformat(),
            )
            if parent_identity is not None:
                # A directory can discard the pinned revision after a header edit.
                row["parent_identity"] = parent_identity
            history["branch"] = row
            _write_history(unit, history)
            return self._branch(ref_id, row, unit)

    def _parent(self, row: dict[str, Any], tx: _Mutation | None) -> _Mutation | None:
        parent = row["parent"]
        if not parent:
            return None
        path = parent["path"]
        slug = self.designs.namespace.design_of(path)
        if slug is None or path != self.designs._design_path(slug):
            return None
        number = (
            tx.ref_id
            if tx and tx.kept and tx.kept.path == path
            else self.designs._documents.thing(slug)
        )
        if number is None:
            return None
        owner = self.designs._view(number, tx)
        if owner.kept is None or owner.kept.path != path:
            return None
        identity = row.get("parent_identity")
        if identity is not None:
            return owner if identity == owner.kept.body.get("identity") else None
        revision = parent["revision"]
        if revision is None or revision == owner.kept.revision:
            return owner
        try:
            original = owner.documents.read(path, revision)
        except DocumentMissing:
            return None
        if original.json.get("identity") == owner.kept.body.get("identity"):
            return owner
        return None

    def _branch(self, ref_id: int, row: dict[str, Any], tx: _Mutation | None) -> Branch:
        parent = self._parent(row, tx)
        return Branch(
            id=ref_id,
            ref_id=ref_id,
            parent_ref_id=parent.ref_id if parent else None,
            parent_branch_id=parent.ref_id
            if parent and _history(parent)["branch"]
            else None,
            reason=row["reason"],
            headline=deepcopy(row["headline"]),
            envelope_revision=row["envelope_revision"],
            set_by=row["set_by"],
            created_at=datetime.fromisoformat(row["created_at"]),
        )

    def get_branch(self, ref_id: int, *, tx: _Mutation | None = None) -> Branch | None:
        row = _history(self.designs._view(ref_id, tx))["branch"]
        return self._branch(ref_id, row, tx) if row else None

    def list_branches(
        self, *, parent_ref_id: int | None = None, tx: _Mutation | None = None
    ) -> list[Branch]:
        namespace = self.designs.namespace
        names = set(self.designs._documents.names(namespace.prefix + "/"))
        if tx is not None:
            names.update(tx.writes)
        branches = []
        for name in names:
            if not name.endswith("/history.json"):
                continue
            slug = namespace.design_of(name)
            if slug is None or name != f"{namespace.prefix}/{slug}/history.json":
                continue
            number = (
                tx.ref_id
                if tx and tx.kept and tx.kept.body["slug"] == slug
                else self.designs._documents.thing(slug)
            )
            if number is None:
                continue
            branch = self.get_branch(number, tx=tx)
            if branch and (
                parent_ref_id is None or branch.parent_ref_id == parent_ref_id
            ):
                branches.append(branch)
        return sorted(
            branches, key=lambda branch: (branch.created_at, branch.id), reverse=True
        )

    def copy_core_rows(
        self, src_ref_id: int, dst_ref_id: int, *, tx: _Mutation | None = None
    ) -> dict[str, int]:
        if src_ref_id == dst_ref_id:
            raise ValueError("a branch copy needs two different designs")
        src = self.designs._view(src_ref_id, tx)
        log = _history(src)["envelope"]
        states = src.read(f"{src.folder}/states.json") if src.kept is not None else None
        counts = dict(
            design_scenario_link=0,
            design_load_case_exemptions=0,
            design_envelope_revisions=len(log),
            design_states=0,
            design_transitions=0,
            design_block_state=0,
        )
        if log or states is not None:
            with self.designs._writing(dst_ref_id, tx) as dst:
                if log:
                    history = _history(dst)
                    existing = {row["revision"] for row in history["envelope"]}
                    if any(row["revision"] in existing for row in log):
                        raise UniqueViolation(
                            "the branch already has an envelope revision"
                        )
                    history["envelope"] = sorted(
                        [*history["envelope"], *log], key=lambda row: row["revision"]
                    )
                    _write_history(dst, history)
                if states is not None:
                    name = f"{dst.folder}/states.json"
                    held = dst.json(name)
                    # The copy is the document whole. Over states of the
                    # branch's own it would drop them, so it is refused.
                    if held is not None and (held["blocks"] or held["scenario"]):
                        raise UniqueViolation(
                            "the branch already has states or a scenario"
                        )
                    dst.stage(name, states.json)
                    counts.update(copied_state_counts(states.json))
        return counts
