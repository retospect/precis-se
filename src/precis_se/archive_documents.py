"""The documents a host of documents reads, made from the rows of an export.

:func:`converted` takes what the export read of one design (the rows of
its ``design_*`` tables and the chunks on its record, as JSON) and gives
the documents of ``history_documents``, ``states_documents`` and the
traces of ``design_documents`` in their stored form. It reads no database
and writes nothing, so it is tested without one
(``tests/test_se_archive_documents.py``); ``tests/test_se_export_documents.py``
holds a host over the exported documents to the SQL host, answer for answer.

What is decided here:

* **Old saves are listed, not restorable.** A row of ``design_revisions``
  becomes ``revisions/<rev>.json`` with ``state: null``: the tree it had
  is the ``payload`` of its checkpoint, which stays in the archive.
* **Named checkpoints** are those no save names. They are numbered -1,
  -2, ... in the order of their old ids, and a label of the form
  ``rev-N`` among them becomes ``archived-rev-N``, since ``rev-N`` is the
  label of save N.
* **A branch** names its parent by folder and generation, as the host
  does, and its parent branch by the design that owns it.
* **Traces.** The first stored trace whose root frame is the op root is
  ``traces/op.json``. A manifest is a run, with the trace stored right
  after it; a trace alone is a run with an empty manifest. Times keep the
  order of the chunks.
* **Structures** are not converted: there is no code for them here.

What has no document is named in the second value, one line each.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import fields
from datetime import datetime, timedelta
from operator import itemgetter
from typing import Any

from precis.design.scenarios import Scenario, ServiceEnvironment
from precis_se import persist
from precis_se.ops import OP_TRACE_ROOT

Row = dict[str, Any]


def _pick(row: Row, *keys: str) -> Row:
    return {key: row.get(key) for key in keys}


def catalogue_document(row: Row) -> Row:
    return {
        "format": 1,
        **_pick(row, "zone", "source", "hexfold_version", "updated_at"),
        "key": row["key_json"],
        "row": row["row_json"],
    }


def scenario_document(row: Row, environment: Row | None) -> Row:
    scenario = {f.name: row[f.name] for f in fields(Scenario) if f.name in row}
    scenario["objective_weights"] = row["objective_weights"] or {}
    env = None
    if environment is not None:
        env = _pick(environment, *(f.name for f in fields(ServiceEnvironment)))
        env["chemical_exposure"] = environment["chemical_exposure"] or []
    return {**scenario, "service_environment": env}


def _history(
    ref_id: int,
    rows: dict[str, list[Row]],
    folders: dict[int, str],
    branch_owner: dict[int, int],
    archive_only: list[str],
) -> dict[str, Row]:
    docs = {}
    checkpoints = {row["id"]: row for row in rows.get("design_checkpoints", [])}
    referenced = set()
    for row in rows.get("design_revisions", []):
        rev = row["rev"]
        cp = checkpoints.get(row.get("checkpoint_id"))
        if cp is not None:
            referenced.add(cp["id"])
        docs[f"revisions/{rev}.json"] = {
            "format": 1,
            **_pick(row, "rev", "ops", "turn", "created_at"),
            "headline": cp["headline"] if cp is not None else {"rev": rev},
            "envelope_revision": cp["envelope_revision"] if cp is not None else 0,
            "state": None,
        }

    labels = {}
    original_labels = {cp["label"] for cp in checkpoints.values()}
    for old_id, cp in sorted(checkpoints.items()):
        label = cp["label"]
        if re.fullmatch(r"rev-[1-9][0-9]*", label):
            if old_id in referenced:
                continue
            label = f"archived-{label}"
            # Preserve a pre-existing named checkpoint with this spelling.
            while label in original_labels:
                label = f"archived-{label}"
        labels[label] = {
            "id": -1 - len(labels),
            "state": None,
            **_pick(
                cp, "envelope_revision", "headline", "reason", "set_by", "created_at"
            ),
        }
    envelope = [
        _pick(row, "revision", "reason", "block_uid", "set_by", "created_at")
        for row in sorted(
            rows.get("design_envelope_revisions", []), key=itemgetter("revision")
        )
    ]
    branch = None
    for row in rows.get("design_branches", []):
        parent = row["parent_ref_id"]
        slug = folders.get(parent)
        parent_branch = row["parent_branch_id"]
        branch = {
            "id": ref_id,
            "parent_slug": slug,
            "parent_branch_id": branch_owner.get(parent_branch),
            **_pick(
                row, "reason", "headline", "set_by", "envelope_revision", "created_at"
            ),
        }
        if slug is not None:
            generation = sum(i < parent and name == slug for i, name in folders.items())
            if generation:
                branch["parent_generation"] = generation
        elif parent is not None:
            archive_only.append(
                f"design_branches: parent design {parent} is outside the export"
            )
        if parent_branch is not None and parent_branch not in branch_owner:
            archive_only.append(
                f"design_branches: parent branch {parent_branch} is outside the export"
            )

    if labels or envelope or branch:
        docs["history.json"] = {
            "format": 1,
            "checkpoints": labels,
            "next_checkpoint": -1 - len(labels),
            "envelope": envelope,
            "branch": branch,
        }
    return docs


def _states(rows: dict[str, list[Row]]) -> Row | None:
    blocks: dict[str, Row] = defaultdict(
        lambda: {"states": [], "transitions": [], "current": None}
    )
    for row in sorted(rows.get("design_states", []), key=itemgetter("name")):
        blocks[str(row["block_uid"])]["states"].append(
            _pick(
                row,
                "name",
                "envelope",
                "descr",
                "port_pose_overrides",
                "occupancy",
                "pose",
            )
        )
    edge = ("from_state", "to_state", "driver_kind")
    for row in sorted(rows.get("design_transitions", []), key=itemgetter(*edge)):
        blocks[str(row["block_uid"])]["transitions"].append(
            {
                **_pick(row, *edge, "driver_ref"),
                "params": row.get("params") or {},
                "requires": row.get("requires") or {},
            }
        )
    for row in rows.get("design_block_state", []):
        blocks[str(row["block_uid"])]["current"] = {
            "name": row["state_name"],
            "set_by": row["set_by"],
            "at": row["set_at"],
        }
    links = rows.get("design_scenario_link", [])
    scenario = None
    if links:
        row = links[0]
        scenario = {
            "id": row["scenario_id"],
            "set_by": row["set_by"],
            "at": row["set_at"],
        }
    if blocks or scenario:
        return {"format": 1, "blocks": dict(blocks), "scenario": scenario}
    return None


def _traces(chunks: list[Row], archive_only: list[str]) -> dict[str, Row]:
    docs: dict[str, Row] = {}
    run = 0
    previous = None
    # A manifest starts its run immediately. Only the next ordinal may fill it.
    pending: tuple[int, Row] | None = None
    live = (
        c
        for c in chunks
        if c["chunk_kind"] in ("ws_manifest", "ws_trace")
        and c.get("retired_at") is None
    )
    for chunk in sorted(live, key=itemgetter("ord")):
        n = chunk["ord"]
        meta = chunk.get("meta") or {}
        manifest = chunk["chunk_kind"] == "ws_manifest"
        trace = None
        is_op = False
        if not manifest:
            trace = persist.matching_trace(chunk["text"], None)
            if trace is None:
                archive_only.append(f"ws_trace at ord {n}: could not parse trace")
            elif "traces/op.json" not in docs:
                is_op = any(
                    f.get("parent") is None and f.get("key") == OP_TRACE_ROOT
                    for f in trace["frames"]
                )
            if not is_op and pending is not None and pending[0] == n:
                pending[1].update(trace=trace, truncated=bool(meta.get("truncated")))
                continue
            if trace is None:
                continue
        if is_op:
            name = "traces/op.json"
            body = {"trace": trace}
        else:
            run += 1
            name = f"traces/runs/{run}.json"
            body = {
                "run_job": None,
                "workspace": meta.get("workspace"),
                "manifest": chunk["text"] if manifest else "",
                "trace": trace,
                "truncated": False if manifest else bool(meta.get("truncated")),
            }
        at = datetime.fromisoformat(chunk["created_at"])
        if previous is not None and at <= previous:
            at = previous + timedelta(microseconds=1)
        previous = at
        docs[name] = {"format": 1, "at": at.isoformat(), **body}
        pending = (n + 1, docs[name]) if manifest else None
    return docs


def converted(
    *,
    folder: str,
    ref_id: int,
    rows: dict[str, list[Row]],
    chunks: list[Row],
    folders: dict[int, str],
    branch_owner: dict[int, int],
) -> tuple[dict[str, Any], list[str]]:
    """``({name: document}, [what stays in the archive only])`` for one design.

    ``folder`` is where the design keeps its side documents, ``rows`` the
    rows of its tables by table name, ``chunks`` the chunks on its record,
    ``folders`` the folder of every exported design by id, and
    ``branch_owner`` the design of every exported branch by the branch's
    old id.
    """
    archive_only = []
    payloads = sum(
        row.get("payload") is not None for row in rows.get("design_checkpoints", [])
    )
    if payloads:
        archive_only.append(
            f"design_checkpoints: {payloads} {'payload' if payloads == 1 else 'payloads'} "
            "(old saves are listed, not restorable)"
        )
    for table in ("design_load_case_exemptions", "design_situations"):
        if held := rows.get(table):
            archive_only.append(
                f"{table}: {len(held)} {'row' if len(held) == 1 else 'rows'}"
            )
    field_count = sum(c["chunk_kind"] == "field" for c in chunks)
    if field_count:
        archive_only.append(
            f"field: {field_count} {'chunk' if field_count == 1 else 'chunks'}"
        )
    docs = _history(ref_id, rows, folders, branch_owner, archive_only)
    if states := _states(rows):
        docs["states.json"] = states
    docs.update(_traces(chunks, archive_only))
    return {f"{folder}/{name}": body for name, body in docs.items()}, archive_only
