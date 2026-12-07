"""Construction traces as read from a freshly loaded design on each store."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mcp_dispatch_store import RevisionConflict

from precis.dispatch import Hub
from precis_se.design_documents import DocumentDesigns
from precis_se.handler import SeHandler
from precis_se.ops import OP_TRACE_ROOT, apply_ops
from tests.test_se_design_stores import _built, _new
from tests.test_se_history_stores import backend as backend
from tests.test_structure_completion import save_pair

_POSE = {"op": "set_pose", "block": "rim", "pose": "[0 0 1] m"}
_BUILD = [{"op": "add_block", "name": "rim"}, _POSE]


def _run(root, edition):
    return {
        "schema": 1,
        "run": {"edition": edition},
        "frames": [
            {
                "id": 0,
                "key": root,
                "parent": None,
                "file": "main.py",
                "line": 1,
                "qual": "build",
                "occ": 0,
                "kind": "root",
            }
        ],
    }


def _capture_units(documents, monkeypatch):
    units = []
    apply = documents.apply

    def capture(changes):
        unit = list(changes)
        result = apply(unit)
        units.append(unit)
        return result

    monkeypatch.setattr(documents, "apply", capture)
    return units


def test_op_trace_continues_across_saves(backend, monkeypatch):
    host, documents = backend
    ref = _new(host.designs, "wheel")
    key = {"run_job": ref, "root": OP_TRACE_ROOT}
    tree = _built(_BUILD)
    units = _capture_units(documents, monkeypatch) if documents is not None else []
    host.designs.save(ref_id=ref, tree=tree, card_text="wheel")
    assert tree.op_frames == []
    loaded = host.designs.load(ref)
    first = loaded.traces(key)
    assert [(f["id"], f["qual"]) for f in first["frames"]] == [
        (0, "ops"),
        (1, "set_pose"),
    ]
    apply_ops(loaded, [_POSE])
    host.designs.save(ref_id=ref, tree=loaded, card_text="wheel")
    assert loaded.op_frames == []
    loaded = host.designs.load(ref)
    second = loaded.traces(key)
    assert second["frames"][:-1] == first["frames"]
    last = second["frames"][-1]
    assert (last["id"], last["occ"], last["parent"]) == (2, 1, OP_TRACE_ROOT)
    assert last["key"] != first["frames"][1]["key"]
    if documents is not None:
        op = "designs/wheel/traces/op.json"
        design = "designs/wheel/design.json"
        assert [
            [w.name for w in unit]
            for unit in units
            if any(w.name == design for w in unit)
        ] == [[design, op]] * 2
        row = documents.read_json(op)
        assert row == {"format": 1, "at": row["at"], "trace": second}
        assert datetime.fromisoformat(row["at"])
        units.clear()
    else:
        [chunk] = [c for c in host.text.chunks_of(ref) if c.chunk_kind == "ws_trace"]
    host.designs.save(ref_id=ref, tree=loaded, card_text="updated card")
    assert host.designs.load(ref).traces(key) == second
    if documents is not None:
        assert [[w.name for w in unit] for unit in units] == [[design]]
    else:
        assert [
            c.id for c in host.text.chunks_of(ref) if c.chunk_kind == "ws_trace"
        ] == [chunk.id]


def test_import_traces_by_job_root_and_time(backend):
    host, documents = backend
    ref = _new(host.designs, "wheel")
    job = (
        100
        if documents is not None
        else host.records.create("job", slug=None, title="import", meta={}).id
    )
    key = {"run_job": ref, "root": OP_TRACE_ROOT}
    host.designs.save(ref_id=ref, tree=_built(_BUILD), card_text="wheel")
    resolver = host.designs.load(ref).traces
    op = resolver(key)
    assert resolver({"root": OP_TRACE_ROOT}) is op
    first, newer, other, on_job = [
        _run("build", 1),
        _run("build", 2),
        _run("other", 3),
        _run("build", 4),
    ]
    for trace, home in [
        (first, None),
        (on_job, job),
        (newer, None),
        (other, None),
        ({"schema": 999, "frames": []}, None),
        (None, None),
    ]:
        host.designs.keep_run(
            ref,
            workspace="wheel",
            manifest="manifest\n",
            trace=trace,
            truncated=home is not None,
            run_job=home,
        )
    # The first lookup of each reference is lazy. All aliases of the design
    # refer to the same cache entry.
    assert resolver({}) == other
    assert resolver({"run_job": ref}) is resolver({"run_job": None})
    assert resolver({"root": "build"}) == newer
    assert resolver({"run_job": ref, "root": "other"}) == other
    assert resolver({"run_job": job}) == on_job
    assert resolver({"run_job": job, "root": "build"}) == on_job
    assert resolver({"run_job": job, "root": "other"}) is None
    assert resolver({"root": "missing"}) is None
    assert resolver({"run_job": job + 1000000}) is None
    assert resolver({"root": OP_TRACE_ROOT}) is op
    if documents is not None:
        row = documents.read_json("designs/wheel/traces/runs/2.json")
        assert row == {
            "format": 1,
            "at": row["at"],
            "workspace": "wheel",
            "manifest": "manifest\n",
            "trace": on_job,
            "truncated": True,
            "run_job": job,
        }
        assert datetime.fromisoformat(row["at"])
        assert documents.read_json("designs/wheel/traces/runs/6.json")["trace"] is None
        unrelated = _new(host.designs, "axle")
        assert host.designs.load(unrelated).traces({"run_job": job}) is None
    loaded = host.designs.load(ref)
    apply_ops(loaded, [_POSE])
    host.designs.save(ref_id=ref, tree=loaded, card_text="wheel")
    fresh = host.designs.load(ref).traces
    assert fresh({}) == fresh(key)
    assert fresh({"root": "build"}) == newer
    assert resolver({}) == other


def test_keep_run_shares_the_design_mutation(backend, monkeypatch):
    host, documents = backend
    ref = _new(host.designs, "wheel")
    args = {"workspace": "lathe", "manifest": "first", "trace": _run("build", 1)}
    units = _capture_units(documents, monkeypatch) if documents is not None else []
    with pytest.raises(RuntimeError, match="abort"), host.designs.mutation(ref) as tx:
        host.designs.keep_run(ref, **args, tx=tx)
        host.designs.save(ref_id=ref, tree=_built(_BUILD), card_text="wheel", tx=tx)
        raise RuntimeError("abort")
    assert host.designs.load(ref).traces({}) is None
    with host.designs.mutation(ref) as tx:
        host.designs.keep_run(ref, **args, tx=tx)
        host.designs.keep_run(ref, **{**args, "trace": _run("build", 2)}, tx=tx)
        host.designs.set_header(ref, title="Wheel assembly", meta={}, tx=tx)
        if documents is not None:
            assert host.designs.load(ref, tx=tx).traces({}) == _run("build", 2)
    assert host.designs.load(ref).traces({}) == _run("build", 2)
    if documents is not None:
        design, one, two = units[-1]
        assert [w.name for w in (design, one, two)] == [
            "designs/wheel/design.json",
            "designs/wheel/traces/runs/1.json",
            "designs/wheel/traces/runs/2.json",
        ]
        assert one.expect is two.expect is None
        assert documents.revision("designs/wheel/traces/op.json") is None


def test_a_run_kept_under_the_designs_own_number_is_the_designs(backend):
    host, _ = backend
    ref = _new(host.designs, "wheel")
    host.designs.keep_run(
        ref, workspace="wheel", manifest="m", trace=_run("build", 1), run_job=ref
    )
    assert host.designs.load(ref).traces({"root": "build"}) == _run("build", 1)


def test_a_save_in_the_unit_of_another_design_goes_out_on_its_own(backend):
    host, _ = backend
    wheel, axle = _new(host.designs, "wheel"), _new(host.designs, "axle")
    key = {"root": OP_TRACE_ROOT}
    with host.designs.mutation(wheel) as tx:
        host.designs.save(ref_id=axle, tree=_built(_BUILD), card_text="axle", tx=tx)
    assert host.designs.load(axle).traces(key)["frames"][1]["qual"] == "set_pose"
    assert host.designs.load(wheel).traces(key) is None


def test_slug_reuse_keeps_traces_with_the_original_design(backend):
    host, docs = backend
    ref = _new(host.designs, "wheel")
    host.designs.save(ref_id=ref, tree=_built(_BUILD), card_text="wheel")
    host.designs.keep_run(
        ref, workspace="wheel", manifest="first", trace=_run("build", 1)
    )
    resolver = host.designs.load(ref).traces
    host.designs.retire(ref)
    new = _new(host.designs, "wheel")
    assert host.designs.load(new).traces({}) is None
    if docs is None:
        assert resolver({"root": OP_TRACE_ROOT})["frames"][1]["qual"] == "set_pose"
        assert host.designs.load(ref).traces({"root": "build"}) == _run("build", 1)
    else:
        assert resolver({"root": OP_TRACE_ROOT}) is None
        assert host.designs.load(ref).traces({"root": "build"}) is None
        traces = docs.names("designs/by-id/")
        run = next(name for name in traces if name.endswith("/traces/runs/1.json"))
        assert docs.read_json(run)["trace"] == _run("build", 1)


@pytest.mark.parametrize("creating", [False, True])
def test_trace_view_of_a_bound_block(backend, creating):
    host, documents = backend
    slug = "completion-read"
    meta = {"generated": {"workspace": "wheel"}, "frames": {"earlier": 42}}
    if documents is None:
        record = save_pair(host.store)
        host.records.patch_meta(record.id, meta)
    else:
        record = SimpleNamespace(id=100, meta=meta.copy())
        host.records = Mock()
        host.records.fills.side_effect = lambda *ops: set(ops) <= {"get", "patch_meta"}
        host.records.get.side_effect = lambda kind, name: (
            record if (kind, name) == ("structure", slug) else None
        )
        host.records.patch_meta.side_effect = lambda ref_id, patch, tx: (
            record.meta.update(patch)
        )
        host.structures = Mock()
        host.structures.load.return_value = (SimpleNamespace(atoms={}), {})
    tree = _built(
        [
            _BUILD[0],
            {"op": "set_binding", "block": "rim", "kind": "structure", "design": slug},
            _POSE,
        ]
    )
    if creating:
        with host.designs.creation(slug="wheel", title="Wheel", meta={}) as (
            tx,
            design,
        ):
            host.designs.save(ref_id=design.id, tree=tree, card_text="wheel", tx=tx)
            if documents is not None:
                host.records.patch_meta.assert_not_called()
        ref = host.designs.find("wheel").id
    else:
        ref = _new(host.designs, "wheel")
        host.designs.save(ref_id=ref, tree=tree, card_text="wheel")
    if documents is not None:
        assert host.records.patch_meta.call_args.kwargs["tx"] is None
    patched = host.records.get("structure", slug).meta
    assert patched["generated"] == {
        "workspace": "wheel",
        "trace": {"run_job": ref, "root": OP_TRACE_ROOT},
    }
    assert patched["frames"] == {"earlier": 42, "rim": 1}
    # The SQL host is the adapter of a store; the hub takes the store.
    handler = SeHandler(hub=Hub(store=host if documents is not None else host.store))
    assert handler.get(id="wheel", view="trace").body == (
        "trace completion-read — workspace None, 2 frames\n"
        "  ops\nmade-by:\n  rim: op set_pose (call 0)\n"
        "asks: args={'atom': '<block>/<path>'|'frame': '<key>'|'atoms': [...]|'against': <run_job>}"
    )


def test_append_order_when_the_clock_stands_still(backend):
    host, documents = backend
    if documents is not None:
        designs = DocumentDesigns(
            documents, now=lambda: datetime(2026, 1, 1, tzinfo=UTC)
        )
    else:
        designs = host.designs
    ref = _new(designs, "wheel")
    tree = _built(_BUILD)
    designs.save(ref_id=ref, tree=tree, card_text="wheel")
    args = {"workspace": "wheel", "manifest": "first", "trace": _run("build", 1)}
    designs.keep_run(ref, **args)
    assert designs.load(ref).traces({}) == args["trace"]
    apply_ops(tree, [_POSE])
    designs.save(ref_id=ref, tree=tree, card_text="wheel")
    assert designs.load(ref).traces({})["run"] == {"op": True}
    if documents is not None:
        with pytest.raises(RevisionConflict), designs.mutation(ref) as tx:
            designs.keep_run(ref, **args, tx=tx)
            designs.keep_run(ref, **{**args, "trace": _run("build", 2)})
        assert designs.load(ref).traces({}) == _run("build", 2)
