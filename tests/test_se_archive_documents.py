"""Read the documents made from archive rows without a database."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from mcp_dispatch_store import MemoryStore, Write

from precis.design.states import BlockState, Transition
from precis_se.archive_documents import catalogue_document, converted, scenario_document
from precis_se.design_documents import DocumentHost, SeNamespace
from precis_se.ops import OP_TRACE_ROOT
from tests._things import ThingStore, loaded
from tests.test_se_trace_stores import _run

AT = "2024-01-02T03:04:05+00:00"
FOLDER = "designs/axle"


def _convert(rows=None, chunks=()):
    return converted(
        folder=FOLDER,
        ref_id=4,
        rows=rows or {},
        chunks=list(chunks),
        folders={7: "by-id", 4: "axle", 3: "by-id"},
        branch_owner={50: 7},
    )


def _checkpoint(ident, label):
    return dict(
        id=ident,
        label=label,
        envelope_revision=2,
        headline={"blocks": 4},
        payload={"tree": "archive only"},
        reason="after tightening",
        set_by="user",
        created_at=AT,
    )


def _revision(cp=81):
    return dict(
        rev=1,
        ops=[{"op": "add_block", "name": "rim"}],
        turn="first",
        created_at=AT,
        checkpoint_id=cp,
    )


def _envelope(n):
    return dict(
        revision=n, reason=f"limit {n}", block_uid=9, set_by="user", created_at=AT
    )


def _branch(parent):
    return dict(
        id=73,
        parent_ref_id=parent,
        parent_branch_id=50,
        reason="trial",
        headline={"blocks": 4},
        envelope_revision=2,
        set_by="user",
        created_at=AT,
    )


def _states():
    return {
        "design_states": [
            {
                "block_uid": 9,
                "name": "open",
                "port_pose_overrides": {},
                "occupancy": {"a": None},
                "pose": {"xyz": [1, 0, 0]},
            },
            {
                "block_uid": 9,
                "name": "closed",
                "port_pose_overrides": None,
                "occupancy": None,
                "pose": None,
            },
        ],
        "design_transitions": [
            dict(
                block_uid=9,
                from_state="open",
                to_state="closed",
                driver_kind=kind,
                driver_ref="latch",
                params={"force": 1},
                requires=None,
            )
            for kind in ("thermal", "mechanical")
        ],
        "design_block_state": [
            dict(block_uid=9, state_name="closed", set_by="tech", set_at=AT)
        ],
        "design_scenario_link": [dict(scenario_id="batch", set_by="tech", set_at=AT)],
    }


def _chunk(n, kind, text, **meta):
    return dict(
        ord=n, chunk_kind=kind, text=text, meta=meta, retired_at=None, created_at=AT
    )


def _trace(n, root, **meta):
    return _chunk(n, "ws_trace", json.dumps(_run(root, n)), **meta)


def test_no_side_documents_for_an_empty_archive():
    assert _convert() == ({}, [])


def test_revision_uses_its_checkpoint_headline_and_its_own_time():
    cp = {**_checkpoint(81, "rev-1"), "created_at": "2023-01-01T00:00:00Z"}
    docs, _ = _convert({"design_revisions": [_revision()], "design_checkpoints": [cp]})
    assert docs == {
        f"{FOLDER}/revisions/1.json": {
            "format": 1,
            "rev": 1,
            "ops": _revision()["ops"],
            "turn": "first",
            "created_at": AT,
            "headline": {"blocks": 4},
            "envelope_revision": 2,
            "state": None,
        }
    }


@pytest.mark.parametrize("cp", [None, 39])
def test_revision_with_a_missing_checkpoint(cp):
    docs, _ = _convert({"design_revisions": [_revision(cp)]})
    row = docs[f"{FOLDER}/revisions/1.json"]
    assert (row["headline"], row["envelope_revision"], row["state"]) == (
        {"rev": 1},
        0,
        None,
    )


def test_orphan_revision_labels_and_named_ids_in_old_id_order():
    docs, _ = _convert(
        {
            "design_revisions": [_revision(3)],
            "design_checkpoints": [
                _checkpoint(22, "archived-rev-9"),
                _checkpoint(10, "rev-9"),
                _checkpoint(8, "rev-8"),
                _checkpoint(3, "named"),
            ],
        }
    )
    history = docs[f"{FOLDER}/history.json"]
    assert history["next_checkpoint"] == -5
    assert {label: row["id"] for label, row in history["checkpoints"].items()} == {
        "named": -1,
        "archived-rev-8": -2,
        "archived-archived-rev-9": -3,
        "archived-rev-9": -4,
    }
    assert history["checkpoints"]["named"] == {
        "id": -1,
        "state": None,
        "envelope_revision": 2,
        "headline": {"blocks": 4},
        "reason": "after tightening",
        "set_by": "user",
        "created_at": AT,
    }


def test_envelope_order_and_empty_checkpoint_number():
    docs, _ = _convert({"design_envelope_revisions": [_envelope(2), _envelope(1)]})
    assert docs[f"{FOLDER}/history.json"] == {
        "format": 1,
        "checkpoints": {},
        "next_checkpoint": -1,
        "envelope": [_envelope(1), _envelope(2)],
        "branch": None,
    }


@pytest.mark.parametrize(
    ("parent", "generation"), [(3, {}), (7, {"parent_generation": 1})]
)
def test_branch_ids_and_parent_generation(parent, generation):
    docs, notes = _convert({"design_branches": [_branch(parent)]})
    assert not notes
    assert docs[f"{FOLDER}/history.json"]["branch"] == {
        "id": 4,
        "parent_slug": "by-id",
        "parent_branch_id": 7,
        **generation,
        "reason": "trial",
        "headline": {"blocks": 4},
        "envelope_revision": 2,
        "set_by": "user",
        "created_at": AT,
    }


def test_parent_outside_the_export():
    docs, notes = _convert({"design_branches": [_branch(20)]})
    assert docs[f"{FOLDER}/history.json"]["branch"]["parent_slug"] is None
    assert notes == ["design_branches: parent design 20 is outside the export"]


def test_state_columns_keep_null_and_empty_values_distinct():
    docs, _ = _convert(_states())
    data = docs[f"{FOLDER}/states.json"]
    assert data["format"] == 1
    assert data["scenario"] == {"id": "batch", "set_by": "tech", "at": AT}
    block = data["blocks"]["9"]
    assert block["current"] == {"name": "closed", "set_by": "tech", "at": AT}
    closed, opened = block["states"]
    assert closed == dict(
        name="closed",
        envelope=None,
        descr=None,
        port_pose_overrides=None,
        occupancy=None,
        pose=None,
    )
    assert opened["port_pose_overrides"] == {} and opened["occupancy"] == {"a": None}
    assert opened["pose"] == {"xyz": [1, 0, 0]}
    assert [t["driver_kind"] for t in block["transitions"]] == ["mechanical", "thermal"]
    assert block["transitions"][0]["requires"] == {}


def test_only_blocks_with_rows_are_written_and_the_links_are_optional():
    docs, _ = _convert(
        {
            "design_states": [
                {
                    "block_uid": 2,
                    "name": "latched",
                    "envelope": "small",
                    "descr": "locked",
                },
                {"block_uid": 1, "name": "free"},
            ]
        }
    )
    data = docs[f"{FOLDER}/states.json"]
    assert data["scenario"] is None
    assert set(data["blocks"]) == {"1", "2"}
    latched = data["blocks"]["2"]
    assert latched["current"] is None and latched["transitions"] == []
    assert [(s["name"], s["envelope"], s["descr"]) for s in latched["states"]] == [
        ("latched", "small", "locked")
    ]
    linked, _ = _convert({"design_scenario_link": _states()["design_scenario_link"]})
    assert linked[f"{FOLDER}/states.json"]["blocks"] == {}


def test_shared_library_keeps_scenario_and_environment_fields_and_sql_order():
    env = dict(
        env_id="bench",
        name="Bench",
        lifetime_checks=True,
        chemical_exposure=None,
        status="core",
        created_at=AT,
    )

    def scenario(ident, status, quantity, linked):
        return scenario_document(
            dict(
                scenario_id=ident,
                name=ident,
                quantity=quantity,
                status=status,
                objective_weights={},
                service_env_id="bench" if linked else None,
                created_at=AT,
            ),
            env if linked else None,
        )

    rows = [
        scenario("unused", "proposed", None, False),
        scenario("many", "core", 100, True),
        scenario("few", "core", 1, True),
    ]
    assert "created_at" not in rows[1] and "service_env_id" not in rows[1]
    assert "created_at" not in rows[1]["service_environment"]
    store = MemoryStore()
    store.write_json("a/scenarios.json", {"format": 1, "scenarios": rows}, expect=None)
    library = DocumentHost(
        ThingStore(store, SeNamespace("a/designs")), prefix="a/designs"
    ).states.list_scenarios()
    assert [s.scenario_id for s in library] == ["few", "many", "unused"]
    assert library[0].service_environment.chemical_exposure == ()
    assert library[-1].service_environment is None


def test_only_the_first_live_op_root_is_the_op_document():
    nested = _run("outer", 1)
    nested["frames"].append(
        {**_run(OP_TRACE_ROOT, 1)["frames"][0], "id": 1, "parent": "outer"}
    )
    docs, _ = _convert(
        chunks=[
            _trace(5, OP_TRACE_ROOT),
            _trace(4, OP_TRACE_ROOT),
            _chunk(2, "ws_trace", json.dumps(nested)),
            {**_trace(1, OP_TRACE_ROOT), "retired_at": AT},
            _chunk(3, "ws_manifest", "without a run trace"),
        ]
    )
    assert docs[f"{FOLDER}/traces/op.json"]["trace"] == _run(OP_TRACE_ROOT, 4)
    runs = [docs[f"{FOLDER}/traces/runs/{n}.json"] for n in (1, 2, 3)]
    assert [row["trace"] for row in runs] == [nested, None, _run(OP_TRACE_ROOT, 5)]


def test_only_adjacent_trace_pairs_and_unpaired_trace_becomes_a_run():
    docs, _ = _convert(
        chunks=[
            _chunk(1, "ws_manifest", "first", workspace="lathe"),
            _trace(2, "paired", workspace="different", truncated=True),
            _chunk(4, "ws_manifest", "second"),
            {**_trace(5, "retired"), "retired_at": AT},
            _trace(6, "unpaired", workspace="mill"),
        ]
    )
    runs = [docs[f"{FOLDER}/traces/runs/{n}.json"] for n in (1, 2, 3)]
    assert [{k: v for k, v in row.items() if k != "at"} for row in runs] == [
        dict(
            format=1,
            workspace="lathe",
            run_job=None,
            manifest="first",
            trace=_run("paired", 2),
            truncated=True,
        ),
        dict(
            format=1,
            workspace=None,
            run_job=None,
            manifest="second",
            trace=None,
            truncated=False,
        ),
        dict(
            format=1,
            workspace="mill",
            run_job=None,
            manifest="",
            trace=_run("unpaired", 6),
            truncated=False,
        ),
    ]


def test_timestamps_in_first_chunk_order_across_op_and_runs():
    docs, _ = _convert(
        chunks=[
            _trace(7, "solo"),
            _trace(6, OP_TRACE_ROOT),
            _chunk(2, "ws_manifest", "paired"),
            {**_trace(3, "paired"), "created_at": "2030-01-01T00:00:00Z"},
            {
                **_chunk(10, "ws_manifest", "clock moved back"),
                "created_at": "2020-01-01T00:00:00Z",
            },
        ]
    )
    for offset, path in enumerate(("runs/1", "op", "runs/2", "runs/3")):
        at = datetime.fromisoformat(AT) + timedelta(microseconds=offset)
        assert docs[f"{FOLDER}/traces/{path}.json"]["at"] == at.isoformat()


def test_unparsable_trace_alone_and_after_a_manifest():
    docs, notes = _convert(
        chunks=[
            _chunk(1, "ws_trace", "invalid private text"),
            _chunk(2, "ws_manifest", "keep"),
            _chunk(3, "ws_trace", "invalid paired text", truncated=True),
        ]
    )
    assert list(docs) == [f"{FOLDER}/traces/runs/1.json"]
    row = next(iter(docs.values()))
    assert (row["manifest"], row["trace"], row["truncated"]) == ("keep", None, True)
    assert notes == [
        "ws_trace at ord 1: could not parse trace",
        "ws_trace at ord 3: could not parse trace",
    ]


def test_archive_only_counts_payloads_rows_and_field_chunks():
    _, notes = _convert(
        {
            "design_checkpoints": [
                _checkpoint(8, "first"),
                {**_checkpoint(9, "empty"), "payload": None},
            ],
            "design_situations": [{}, {}],
            "design_load_case_exemptions": [{}],
        },
        [_chunk(1, "field", "private")],
    )
    assert notes == [
        "design_checkpoints: 1 payload (old saves are listed, not restorable)",
        "design_load_case_exemptions: 1 row",
        "design_situations: 2 rows",
        "field: 1 chunk",
    ]


def test_document_host_reads_the_export_and_continues_history():
    store = MemoryStore()
    parent, ref = 1, 2
    folders = {parent: "base", ref: "axle"}
    store.write_json(
        "designs/index.json",
        {
            "format": "se-designs/1",
            "next_uid": 10,
            "next_id": 3,
            "folders": {str(n): slug for n, slug in folders.items()},
        },
        expect=None,
    )
    for n, slug in folders.items():
        store.write_json(
            f"designs/{slug}/design.json",
            {"format": "se-design/1", "id": n, "slug": slug, "title": slug.title()},
            expect=None,
        )
    docs, _ = converted(
        folder=FOLDER,
        ref_id=ref,
        folders={parent: "base", ref: "axle"},
        branch_owner={},
        rows={
            "design_checkpoints": [_checkpoint(81, "rev-1"), _checkpoint(42, "first")],
            "design_revisions": [_revision()],
            "design_envelope_revisions": [_envelope(1), _envelope(2)],
            "design_branches": [{**_branch(parent), "parent_branch_id": None}],
            **_states(),
        },
        chunks=[
            _trace(1, OP_TRACE_ROOT),
            _chunk(2, "ws_manifest", "import"),
            _trace(3, "build"),
        ],
    )
    catalog = dict(
        key_json={"a": 1},
        row_json={"b": 2},
        zone="edge",
        source="test",
        hexfold_version="1",
        updated_at=AT,
    )
    docs["catalogue/h1.json"] = catalogue_document(catalog)
    docs["scenarios.json"] = {
        "format": 1,
        "scenarios": [
            scenario_document(
                dict(
                    scenario_id="batch",
                    name="Batch",
                    objective_weights={},
                    created_at=AT,
                ),
                None,
            )
        ],
    }
    store.apply([Write(name, body, expect=None) for name, body in docs.items()])

    host = loaded(store)
    history = host.history
    (rev,) = history.list_revisions(ref)
    assert rev == history.revision(ref, 1)
    assert (rev.rev, rev.ops, rev.turn, rev.checkpoint_id) == (
        1,
        _revision()["ops"],
        "first",
        1,
    )
    saves = history.list_checkpoints(ref)
    assert [(s.id, s.label, s.headline) for s in saves] == [
        (1, "rev-1", {"blocks": 4}),
        (-1, "first", {"blocks": 4}),
    ]
    assert all(history.load_checkpoint(ref, s.label) is None for s in saves)
    assert history.revision_log(ref) == [
        {**_envelope(i), "created_at": datetime.fromisoformat(AT)} for i in (1, 2)
    ]
    assert history.current_revision(ref) == 2
    branch = history.get_branch(ref)
    assert (branch.id, branch.parent_ref_id, branch.reason) == (ref, parent, "trial")
    assert host.states.design_states(ref) == {
        9: [
            BlockState(9, "closed"),
            BlockState(
                9,
                "open",
                port_pose_overrides={},
                occupancy={"a": None},
                pose={"xyz": [1, 0, 0]},
            ),
        ]
    }
    assert host.states.transitions_for(ref, 9) == [
        Transition(
            9,
            "open",
            "closed",
            kind,
            driver_ref="latch",
            params={"force": 1},
            requires={},
        )
        for kind in ("mechanical", "thermal")
    ]
    assert host.states.current_state(ref, 9) == "closed"
    assert host.states.design_scenario(ref).name == "Batch"
    traces = host.designs.load(ref).traces
    assert traces({"root": OP_TRACE_ROOT}) == _run(OP_TRACE_ROOT, 1)
    assert traces({}) == _run("build", 3)
    assert host.hexfold.rows() == [("edge", {"b": 2})]

    assert history.record_save(ref, ops=[]) == 2
    assert history.checkpoint(ref, label="next").id == -2
    assert history.load_checkpoint(ref, "next") is not None
    assert history.load_checkpoint(ref, "rev-2") is not None
