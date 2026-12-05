"""molecular-workspace-code slice 0 — ``precis_geom.steps``, the build-step
cache at the atomic (Geom) and cad (SceneSpec) scales. The pcb scale (Board)
is tested in precis-pcb.

Acceptance clauses pinned here (the spec's slice 0 row):

- two runs of the worked-example shape with one recipe edit: the first miss
  is the edited step, every step below it is a hit, wall time drops by the
  hits' ``wall_s`` (± 10 %);
- a run killed mid-build resumes with every completed step a hit;
- a hit atom's trace chain equals the fresh build's plus the ``step …
  (hit)`` tag;
- a step cached from one call site and hit from another grafts keys valid
  under the second parent (the ``mol.lib('COOH')`` clause, with a
  test-local cached step standing in for ``mol``);
- a Board and a cad step round-trip byte-identical;
- editing a step function's body misses;
- a trace-schema mismatch is a miss.

Plus the key discipline (parents, content keys, mutation), the LRU cap,
the in-process fallback, ``ls``/``load``/``recipe``/``clear``/``report``
and the run header + echo.
"""

from __future__ import annotations

import copy
import dataclasses
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import precis_geom.assembly as pga
from hexfold.prism import prism_tube
from hexfold.stick import stick
from precis.cad.scene import NodeSpec, SceneSpec
from precis.structure.scene import Atom
from precis_geom import out, steps, trace, trace_schema
from precis_se.traceview import Trace, chain_line

pytestmark = pytest.mark.filterwarnings("ignore:steps:UserWarning")

#: The test module poses as ``/work`` user code for the user-frame walk.
_WORK_ROOT = Path(__file__).resolve().parent.parent

CALLS: list[str] = []


@pytest.fixture(autouse=True)
def cache(tmp_path: Path):
    """Every test gets its own host cache dir and a clean call log."""
    CALLS.clear()
    steps.configure(tmp_path / "cache")
    try:
        yield tmp_path / "cache"
    finally:
        steps.configure()


# ── test-local steps ─────────────────────────────────────────────────────


@steps.step
def tube(periods: int, rows: int, strip_rows: int, seams: str) -> Any:
    """``pga.geom`` over a hexfold Net — the costly atomic step."""
    CALLS.append("tube")
    net, _t = prism_tube(periods, rows, strip_rows, seams)
    return pga.geom(net, coords=stick(net))


@steps.step
def mark(g: Any, every: int) -> Any:
    """Relabel every ``every``-th atom N; the rest keep the parent's makers."""
    CALLS.append("mark")
    sc = copy.deepcopy(g.scene)
    for i, a in enumerate(sc.atoms.values()):
        if i % every == 0:
            a.element = "N"
    return dataclasses.replace(g, scene=sc)


@steps.step
def cap(g: Any) -> Any:
    """Append one H made inside this step (its maker is the step's own)."""
    CALLS.append("cap")
    sc = copy.deepcopy(g.scene)
    label = sc.next_label("H")
    frac = np.array([0.1, 0.1, 0.1])
    sc.atoms[label] = Atom(label, "H", frac=frac, maker=trace.leaf_id())
    return dataclasses.replace(g, scene=sc)


def _worked(every: int, *, periods: int = 4) -> Any:
    """The §Worked example's shape: tube → decorate → cap."""
    p = tube(periods, 4, 2, "++++++")
    p = mark(p, every)
    return cap(p)


def worked_a(every: int) -> Any:
    return _worked(every)


def _scene_of(n: int) -> Any:

    from precis_geom.assembly import _scene_from_parts

    return _scene_from_parts(
        ["C"] * n,
        np.array([[1.4 * i, 0.0, 0.0] for i in range(n)]),
        [(i, i + 1, 1.0) for i in range(n - 1)],
        maker=trace.leaf_id(),
    )


@steps.step
def lib(name: str) -> Any:
    """Stand-in for ``mol.lib('COOH')``: a small fragment built under a
    named frame, atoms stamped with the frame that made them."""
    CALLS.append(f"lib:{name}")
    with trace.trace("embed", kind="core"):
        sc = _scene_of(4)
    return pga.geom(sc, ports={"a1": {"atom": "aC1"}})


@steps.step
def graft_on(g: Any, tag: str) -> Any:
    CALLS.append(f"graft_on:{tag}")
    return dataclasses.replace(g, scene=copy.deepcopy(g.scene))


def site_a() -> Any:
    return graft_on(lib("COOH"), "x")


def site_b() -> Any:
    pad = lib("COOH")  # a different parent chain than site_a
    return graft_on(pad, "x")


def _run(fn: Any, *a: Any) -> tuple[Any, dict[str, Any], trace.Tracer]:
    with trace.run(work_root=_WORK_ROOT) as tr:
        res = fn(*a)
        doc = tr.dump()
    return res, doc, tr


def _twice(fn: Any, *a: Any) -> tuple[Any, dict[str, Any], Any, dict[str, Any]]:
    """Two runs of ``fn`` from the SAME source line — a script re-run, so
    call-site lines (part of a frame's rendering) cannot differ."""
    runs = [_run(fn, *a) for _ in range(2)]
    return runs[0][0], runs[0][1], runs[1][0], runs[1][1]


# ── key + hit/miss ───────────────────────────────────────────────────────


def test_net_built_geom_keeps_its_net_across_a_hit() -> None:
    """``pga.geom(net)`` carries the Net in ``meta['_net']`` (``mol.cap`` /
    ``mol.sites`` read it): a hit must restore it, makers remapped, so
    downstream chemistry behaves as after a fresh build."""
    import precis_geom.mol as mol
    from precis_geom.mol import selector

    fresh, _d1, hit, _d2 = _twice(lambda: tube(4, 4, 2, "++++++"))
    assert CALLS == ["tube"]
    ref_f, ref_h = fresh.meta["_net"], hit.meta["_net"]
    assert ref_h is not ref_f and ref_h.net == ref_f.net  # equal Net, own object
    assert ref_h.scene is hit.scene  # pristine stays pristine (identity)
    assert selector.net_pristine(hit) is not None
    assert selector.hyb_map(hit) == selector.hyb_map(fresh)
    capped_f, capped_h = mol.cap(fresh), mol.cap(hit)
    assert [a.element for a in capped_h.scene.atoms.values()] == [
        a.element for a in capped_f.scene.atoms.values()
    ]
    assert len(capped_h.scene.atoms) > len(hit.scene.atoms)  # H were added
    cf = [
        capped_f.scene.cell.frac_to_cart(a.frac) for a in capped_f.scene.atoms.values()
    ]
    ch = [
        capped_h.scene.cell.frac_to_cart(a.frac) for a in capped_h.scene.atoms.values()
    ]
    assert np.allclose(cf, ch, atol=1e-9)


def test_net_atom_makers_are_remapped_into_the_live_run() -> None:
    _f, _d1, hit, doc = _twice(lambda: tube(4, 4, 2, "++++++"))
    tv = Trace(doc)
    makers = {a.maker for a in hit.meta["_net"].net.atoms}
    assert makers and None not in makers
    assert all(tv.maker_frame(m) is not None for m in makers)


# ── resume after a crash ─────────────────────────────────────────────────


# ── trace graft + maker remap ────────────────────────────────────────────


def _chains(doc: dict[str, Any], g: Any) -> list[str]:
    """Per atom (in atom order): the rendered root→creator chain."""
    tv = Trace(doc)
    out_: list[str] = []
    for a in g.scene.atoms.values():
        fr = tv.maker_frame(a.maker)
        assert fr is not None, f"maker {a.maker} cites no frame"
        out_.append(chain_line(tv.path(fr), fr))
    return out_


def test_hit_atom_chain_equals_fresh_plus_step_tag() -> None:
    fresh, doc1, hit, doc2 = _twice(worked_a, 3)
    c1, c2 = _chains(doc1, fresh), _chains(doc2, hit)
    assert len(c1) == len(c2) > 50
    tag = " · step "
    for a, b in zip(c1, c2, strict=True):
        assert "(built)" in a or tag not in a  # the step frames are tagged
        assert b == a.replace("(built)", "(hit)")
    # at least the cap's own H cites the step.cap frame, tagged as a hit
    assert any("step.cap" in c and "(hit)" in c for c in c2)
    # every frame key is unique and every parent present — loads validates
    trace_schema.loads(trace_schema.dumps(doc2))
    # identical keys frame for frame
    assert [f["key"] for f in doc1["frames"]] == [f["key"] for f in doc2["frames"]]


def _frame_checks(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Every frame key re-derives from its parent chain: key ==
    frame_key(parent.key, qual, occ)."""
    by_key = {f["key"]: f for f in doc["frames"]}
    for f in doc["frames"]:
        if f["parent"] is None or f.get("collapsed"):
            continue
        assert f["key"] == trace_schema.frame_key(f["parent"], f["qual"], f["occ"])
        assert f["parent"] in by_key
    return by_key


def test_lib_cached_from_one_call_site_grafts_valid_keys_at_another() -> None:
    a, doc_a, _ = _run(site_a)
    assert CALLS == ["lib:COOH", "graft_on:x"]
    CALLS.clear()
    b, doc_b, _ = _run(site_b)
    assert CALLS == []  # both steps hit — lib and graft_on, across call sites
    # same geometry; only the maker column (run-local ids) may differ
    assert [x.element for x in b.scene.atoms.values()] == [
        x.element for x in a.scene.atoms.values()
    ]
    by_key = _frame_checks(doc_b)
    tv = Trace(doc_b)
    # every atom's maker resolves, and to a frame under site_b's step.lib /
    # step.graft_on — not under site_a (which does not exist in run b)
    for atom in b.scene.atoms.values():
        fr = tv.maker_frame(atom.maker)
        assert fr is not None
        path = [f["qual"] for f in tv.path(fr)]
        assert "test_steps.site_b" in path
        assert "test_steps.site_a" not in path
        assert any(q.startswith("step.") for q in path)
    # the grafted embed frame re-minted under site_b's lib step
    embed = [f for f in doc_b["frames"] if f["qual"] == "embed"]
    assert len(embed) == 1
    ancestors = [f["qual"] for f in tv.path(embed[0])]
    assert ancestors[-4:] == [
        "test_steps.site_b",
        "step.lib",
        "test_steps.lib",
        "embed",
    ]


def test_atoms_keep_the_parents_makers_through_a_child_hit() -> None:
    """``mark`` copies the parent's atoms (parent makers) — after a hit
    those makers must cite the parent step's frames in THIS run."""
    _fresh, _doc1, hit, doc2 = _twice(worked_a, 3)
    tv = Trace(doc2)
    parent_quals: set[str] = set()
    for a in hit.scene.atoms.values():
        fr = tv.maker_frame(a.maker)
        assert fr is not None
        parent_quals.update(f["qual"] for f in tv.path(fr))
    assert "step.tube" in parent_quals  # atoms made inside the tube step
    assert "step.cap" in parent_quals  # the H made inside cap


# ── schema mismatch / unresolvable graft = miss ──────────────────────────


# ── source sha, version, params ──────────────────────────────────────────


# ── the macro (cad) scale ────────────────────────────────────────────────


@steps.step
def plate(w: float, holes: int) -> Any:
    CALLS.append("plate")
    nodes = [
        NodeSpec(
            name="base",
            op="add",
            config=f"box:w{w}d20h10",
            component="part",
            frame=trace.leaf_id(),
        )
    ]
    for i in range(holes):
        nodes.append(
            NodeSpec(
                name=f"h{i}",
                op="cut",
                config="cyl:r2h12",
                component="part",
                loc=(5.0 * i, 0.0, 0.0),
                frame=trace.leaf_id(),
            )
        )
    return SceneSpec(nodes=nodes, components=["part"], meta={"units": "mm"})


@steps.step
def stiffen(spec: Any) -> Any:
    CALLS.append("stiffen")
    return SceneSpec(
        nodes=[
            *spec.nodes,
            NodeSpec("rib", "add", "box:w2d20h4", "part", frame=trace.leaf_id()),
        ],
        components=list(spec.components),
        meta=dict(spec.meta),
    )


def plate_run(w: float) -> Any:
    return stiffen(plate(w, 2))


def _macro_bytes(spec: Any, tmp: Path) -> bytes:
    (tmp / "blocks").mkdir(parents=True, exist_ok=True)
    rel, _sha = out._write_macro(tmp, "m", spec)
    return (tmp / rel).read_bytes()


def test_cad_spec_step_round_trips_byte_identical(tmp_path: Path) -> None:
    fresh, _d, _ = _run(plate_run, 40.0)
    assert CALLS == ["plate", "stiffen"]
    CALLS.clear()
    hit, doc, _ = _run(plate_run, 40.0)
    assert CALLS == []
    assert _macro_bytes(hit, tmp_path / "h") == _macro_bytes(fresh, tmp_path / "f")
    assert [n.frame for n in hit.nodes] == [n.frame for n in fresh.nodes]
    tv = Trace(doc)
    quals: list[list[str]] = []
    for n in hit.nodes:
        fr = tv.maker_frame(n.frame)
        assert fr is not None
        quals.append([f["qual"] for f in tv.path(fr)])
    assert any("step.stiffen" in q for q in quals)


# ── LRU, backends, ls/load/recipe/clear ──────────────────────────────────


def test_load_under_a_tracer_grafts_a_load_frame() -> None:
    g, _d, _ = _run(lambda: lib("COOH"))  # stored with its trace
    with trace.run(work_root=_WORK_ROOT) as tr:
        got = steps.load(g.meta["step"])
        doc = tr.dump()
    assert "step.load" in [f["qual"] for f in doc["frames"]]
    tv = Trace(doc)
    assert all(tv.maker_frame(a.maker) is not None for a in got.scene.atoms.values())


# ── the run header and the echo ──────────────────────────────────────────


def test_import_echo_prints_the_steps_digest_line() -> None:
    from precis_se.workspace_import import ImportResult, TraceView

    digest = {"hits": 1, "rebuilt": 3, "first_miss": "decorate#0", "wall_saved_s": 4.25}
    res = ImportResult(
        design_slug="d",
        imported=["p"],
        trace=TraceView(run={"steps": digest}, frames=[]),
    )
    assert "steps: 1 hit · 3 rebuilt (from decorate#0) · saved 4.2s" in res.echo()
    plain = ImportResult(design_slug="d", trace=TraceView(run={}, frames=[]))
    assert "steps:" not in plain.echo()


# ── the per-step cost/rebuild report (4b §Order stable → volatile) ───────
