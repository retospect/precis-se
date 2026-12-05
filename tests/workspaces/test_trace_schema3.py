"""Trace-b: elapsed calls, output provenance and lossless fold detection."""

from precis_geom import trace, trace_schema
from precis_se.traceview import Trace, diff


def _named(doc: dict, qual: str) -> dict:
    return next(f for f in doc["frames"] if f["qual"] == qual)


def _folded_run(tmp_path, *, changed: bool = False) -> dict:
    @trace.traced(name="item")
    def item(i):
        return i * 2

    with trace.run(work_root=tmp_path) as tr:
        for i in range(trace_schema.COLLAPSE_SIBLINGS + 4):
            item(-i if changed and i == trace_schema.COLLAPSE_SIBLINGS + 1 else i)
    return tr.dump()


def test_fold_preserves_endpoints_and_middle_changes(tmp_path) -> None:
    old = _folded_run(tmp_path)
    new = _folded_run(tmp_path, changed=True)
    before = next(f for f in old["frames"] if f.get("collapsed"))
    after = next(f for f in new["frames"] if f.get("collapsed"))
    assert before["args"] == after["args"] == {"i": 64}
    assert before["args_last"] == after["args_last"] == {"i": 67}
    assert before["args_digest"] != after["args_digest"]
    assert before["returns"]["count"] == 4
    assert before["returns"]["first"] == 128
    assert before["returns"]["last"] == 134
    assert before["returns"]["digest"] != after["returns"]["digest"]
    rows = diff(Trace(old), Trace(new))
    changed = next(r for r in rows if r.frame["key"] == after["key"])
    assert changed.kind == "changed"
    assert "args_digest" in changed.note


def test_semantic_diff_ignores_timing_but_compares_returns(tmp_path) -> None:
    result = [1]

    @trace.traced(name="compute")
    def compute():
        return result[0]

    docs = []
    for value in (1, 1, 2):
        result[0] = value
        with trace.run(work_root=tmp_path) as tr:
            compute()
        docs.append(tr.dump())
    _named(docs[1], "compute")["dur_ms"] += 1000
    assert all(r.kind == "unchanged" for r in diff(Trace(docs[0]), Trace(docs[1])))
    assert any(r.note == "ret" for r in diff(Trace(docs[1]), Trace(docs[2])))
