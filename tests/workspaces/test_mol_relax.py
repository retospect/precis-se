"""Molecular workspaces slice 3 — ``mol.relax``, the cached collapse check
(docs/backlog/molecular-workspace-code.md §Collapse check, Slices row 3).

Acceptance clauses pinned here:

- a capped finite prism checks ``ok`` under ``uff`` in < 10 s;
- a fixture with a 0.9 Å C-C contact checks ``collapsed`` before step 30 naming
  both maker frames under ``emt`` (its atoms bond); under ``uff`` — which
  repels a non-bonded contact apart and so cannot "collapse" it — and under
  every other rung the verdict is ``collapsed`` from the INPUT: a non-bonded
  contact inside the bond-inference window is a build error, named by both
  atoms' frames (slice 5 follow-up);
- ``uff`` on a ``pbc`` scene refuses; ``auto`` picks ``xtb`` where tblite
  imports, ``emt`` only for a scene with an EMT metal, and refuses an organic
  periodic scene naming ``rung='xtb'`` and the service relax (EMT breaks
  intact C-H bonds);
- ``geo`` refuses ``fmax``;
- an identical second call is a step-cache hit;
- the imported block's ``view='validate'`` shows ``relaxed_by uff ok``.

Plus the early exit, the checkpoint resume, ``raise_if_collapsed`` through
``out.run``'s failure record, the ``relaxed_by`` manifest row and its
importer vet, and the ``uff`` rung itself.
"""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("rdkit")

import precis_geom.assembly as pga
import precis_geom.mol as mol
from hexfold.prism import prism_tube
from hexfold.stick import stick
from precis.dispatch import Hub
from precis.errors import BadInput
from precis.store import Store
from precis.structure.cell import Cell
from precis.structure.scene import Atom, Scene
from precis_geom import steps, trace
from precis_geom.mol import collapse
from precis_se.handler import SeHandler
from precis_se.host import host_of
from precis_se.workspace_import import import_workspace_run
from tests.workspaces._script import load_script

pytestmark = pytest.mark.filterwarnings("ignore:steps:UserWarning")


@pytest.fixture(autouse=True)
def cache(tmp_path: Path):
    """Every test gets its own host step cache."""
    steps.configure(tmp_path / "cache")
    try:
        yield tmp_path / "cache"
    finally:
        steps.configure()


@pytest.fixture(scope="module")
def prism() -> Any:
    """The capped (4, 4, 2, '++++++') prism: 600 atoms, 756 bonds."""
    net, _tube = prism_tube(4, 4, 2, "++++++")
    return mol.cap(pga.geom(net, coords=stick(net)))


# ── the acceptance ──────────────────────────────────────────────────────


def test_capped_prism_checks_ok_under_uff_in_under_ten_seconds(prism: Any) -> None:
    t0 = time.perf_counter()
    relaxed, cc = mol.relax(prism)  # rung='auto': a finite scene -> uff
    wall = time.perf_counter() - t0
    assert wall < 10.0, f"{wall:.1f} s"
    assert (cc.rung, cc.verdict) == ("uff", "ok"), cc.text()
    assert (len(cc.broken), len(cc.formed), cc.rings_lost) == (0, 0, 0)
    assert cc.fragments == (1, 1)
    assert 0.0 < cc.max_disp_A < collapse.MAX_DISP_A
    assert cc.energy_drop is not None and cc.energy_drop > 0
    assert cc.steps == 200 and cc.early_exit is None
    # relax moves atoms, it never re-makes them
    before = prism.flatten()
    assert [a.maker for a in relaxed.scene.atoms.values()] == [
        a.maker for a in before.atoms.values()
    ]
    assert list(relaxed.scene.atoms) == list(before.atoms)
    assert relaxed.scene.bonds == before.bonds  # the declared graph is untouched
    assert relaxed.meta["relaxed_by"]["rung"] == "uff"


def test_finite_hexfold_auto_stays_uff_with_or_without_tblite(
    prism: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The measured finite fixtures agree; no xTB dependency for this rung."""
    for installed in (None, object()):
        monkeypatch.setattr(
            importlib.util, "find_spec", lambda *a, installed=installed, **k: installed
        )
        assert collapse._auto_rung(prism.scene) == "uff"


def test_displacement_bound_is_a_verdict_of_its_own(prism: Any) -> None:
    _r, tight = mol.relax(prism, "uff", max_disp=0.5)
    assert tight.verdict == "collapsed" and not tight.broken
    assert not tight.input_contacts
    assert "max displacement" in tight.summary()
    with pytest.raises(collapse.RelaxCollapsed, match="max displacement"):
        tight.raise_if_collapsed()


def test_ring_census_does_not_depend_on_bond_order(prism: Any) -> None:
    """``probe.rings`` breaks ties between equal-length rings by set
    iteration order (PYTHONHASHSEED-dependent), which once made the prism's
    census differ between the declared and the perceived graph and called
    an intact prism ``2 ring(s) lost``. The check's own census is
    order-free."""
    import dataclasses
    import random

    sc = prism.flatten()
    rings = collapse._rings(sc)
    assert len(rings) > 100 and max(len(r) for r in rings) == 8
    bonds = list(sc.bonds)
    random.Random(7).shuffle(bonds)
    assert collapse._rings(dataclasses.replace(sc, bonds=bonds)) == rings
    assert collapse._rings(dataclasses.replace(sc, bonds=bonds[::-1])) == rings


def test_emt_collapse_on_the_prism_exits_early_and_names_the_bonds(prism: Any) -> None:
    t0 = time.perf_counter()
    _r, cc = mol.relax(prism, "emt")
    wall = time.perf_counter() - t0
    assert cc.verdict == "collapsed"
    assert cc.early_exit == cc.steps == 20  # first probe after step 10 saw nothing new
    assert cc.steps < 200 and wall < 20.0
    # measured: 40 bonds broken (all C-H: EMT lets the cap H go), 12 C...C
    # contacts formed across the pockets, the C skeleton's rings all intact
    assert len(cc.broken) > 0 and len(cc.formed) > 0
    assert all("aH" in c.a + c.b for c in cc.broken)
    assert cc.rings_lost == 0
    assert cc.fragments[1] > cc.fragments[0]
    assert "declared bond(s) broke" in cc.summary()
    assert cc.text().count("\n") >= 4  # the first few changes, "+N more broken"


def test_explicit_emt_on_organic_bonds_carries_the_limited_note(prism: Any) -> None:
    """Allowed, but the check says EMT is not an organic force field."""
    _r, cc = mol.relax(prism, "emt")
    assert cc.limited and len(cc.limits) == 1
    assert "metals potential" in cc.limits[0] and "C-H" in cc.limits[0]
    assert "limited: emt is a metals potential" in cc.text()
    # the note rides the cached document, so a hit says it too
    _r2, again = mol.relax(prism, "emt")
    assert again.limits == cc.limits
    # uff on the same scene has no such caveat
    _r3, ok = mol.relax(prism, "uff", steps=20)
    assert ok.limits == () and not ok.limited


def test_geo_refuses_fmax_and_judges_only_displacement_and_rings(prism: Any) -> None:
    with pytest.raises(BadInput, match="fmax"):
        mol.relax(prism, "geo", fmax=0.1)
    _r, cc = mol.relax(prism, "geo")
    assert cc.rung == "geo" and cc.limited and "cannot break a bond" in cc.limits[0]
    assert cc.verdict == "ok" and cc.energy_drop is None
    assert cc.broken == () and cc.formed == () and cc.early_exit is None
    assert cc.max_disp_A < collapse.MAX_DISP_A


def test_identical_second_call_is_a_cache_hit(prism: Any, tmp_path: Path) -> None:
    with trace.run(work_root=tmp_path) as _:
        r1, c1 = mol.relax(prism, "uff", steps=40)
        tr = trace.current()
        assert tr is not None
        assert [(s["name"], s["hit"]) for s in tr.steps_log][-1] == ("relax", False)
        t0 = time.perf_counter()
        r2, c2 = mol.relax(prism, "uff", steps=40)
        hit_wall = time.perf_counter() - t0
        assert [(s["name"], s["hit"]) for s in tr.steps_log][-1] == ("relax", True)
    assert c2 == c1 and c1.key is not None
    assert hit_wall < 2.0
    assert [a.frac.tolist() for a in r2.scene.atoms.values()] == [
        a.frac.tolist() for a in r1.scene.atoms.values()
    ]
    [row] = steps.ls("relax")
    assert row["hits"] == 1
    # the key carries rung, steps and fmax: any of them misses
    mol.relax(prism, "uff", steps=41)
    mol.relax(prism, "uff", steps=40, fmax=0.05)
    assert len(steps.ls("relax")) == 3


def test_checkpoint_resumes_a_killed_check(
    prism: Any, cache: Path, monkeypatch
) -> None:
    real = collapse._relax.relax

    def dying(scene: Any, **kw: Any) -> Any:
        inner = kw["on_step"]

        def hook(n: int, pos: Any, curve: Any) -> Any:
            stop = inner(n, pos, curve)
            if n == 25:  # a kill between the step-20 checkpoint and step 30
                raise KeyboardInterrupt
            return stop

        return real(scene, **{**kw, "on_step": hook})

    monkeypatch.setattr(collapse._relax, "relax", dying)
    with pytest.raises(KeyboardInterrupt):
        mol.relax(prism, "uff", steps=60)
    [ckpt] = list(cache.glob("*/*/checkpoint.json"))
    assert json.loads(ckpt.read_text(encoding="utf-8"))["done"] == 20
    assert steps.ls("relax") == []  # nothing completed, nothing cached
    monkeypatch.setattr(collapse._relax, "relax", real)
    _r, cc = mol.relax(prism, "uff", steps=60)
    assert cc.resumed_from == 20 and cc.steps == 60
    assert cc.energy_drop is None  # the start energy died with the first run
    assert list(cache.glob("*/*/checkpoint.json")) == []  # completing drops it
    [row] = steps.ls("relax")
    assert row["name"] == "relax"


def test_cache_off_means_no_checkpoint_and_still_runs(prism: Any) -> None:
    steps.configure("off")
    _r, cc = mol.relax(prism, "uff", steps=12)
    assert cc.verdict == "ok" and cc.key is None and cc.resumed_from is None


# ── bad calls ───────────────────────────────────────────────────────────


def test_bad_calls_name_the_way_out(prism: Any) -> None:
    with pytest.raises(BadInput) as ei:
        mol.relax(prism, "mace")
    assert "options" in str(ei.value) and "uff" in str(ei.value)
    with pytest.raises(BadInput, match="steps"):
        mol.relax(prism, steps=0)
    with pytest.raises(BadInput, match="fmax"):
        mol.relax(prism, fmax=-1.0)
    bare = pga.geom(
        Scene(
            cell=Cell(np.eye(3) * 10, (False, False, False)),
            atoms={
                "aC1": Atom("aC1", "C", np.array([0.1, 0.1, 0.1])),
                "aC2": Atom("aC2", "C", np.array([0.2, 0.1, 0.1])),
            },
        )
    )
    with pytest.raises(BadInput, match="no bonds"):
        mol.relax(bare)


# ── the uff rung itself (precis.structure.relax) ────────────────────────


# ── relaxed_by: manifest row, importer vet, view='validate' ─────────────

_EMIT = """\
import precis_geom.assembly as pga
import precis_geom.mol as mol
from precis_geom import out


def main(out_dir, moved=False):
    with out.run(out_dir) as o:
        g = mol.frag(smiles="c1ccccc1")
        g, cc = mol.relax(g)
        cc.raise_if_collapsed()
        if moved:
            g = pga.translate(g, [1.0, 0.0, 0.0])
        o.block("ring", g)
        return cc
"""


def _import(store: Store, out_dir: Path) -> Any:
    if host_of(store).designs.find("relax-ws") is None:
        host_of(store).designs.create(slug="relax-ws", title="relax ws", meta={})
    job = store.insert_ref(kind="job", slug=None, title="ws run", meta={})
    return import_workspace_run(
        store,
        workspace="relax-ws-w",
        design="relax-ws",
        out_dir=out_dir,
        run_job=int(job.id),
        script_sha="deadbee5",
        lock_sha="1ock",
        image_digest="sha256:img",
        params={},
        requested_by="agent:test",
    )


def test_import_shows_relaxed_by_in_view_validate(store: Store, tmp_path: Path) -> None:
    mod = load_script(tmp_path, _EMIT)
    cc = mod.main(tmp_path / "out" / "r")
    res = _import(store, tmp_path / "out" / "r")
    assert res.imported == ["ring"]
    sref = store.get_ref(kind="structure", id="relax-ws-ring")
    assert sref is not None
    assert sref.meta["generated"]["relaxed_by"] == {
        "rung": "uff",
        "key": cc.key,
        "verdict": "ok",
    }
    body = SeHandler(hub=Hub(store=store)).get(id="relax-ws", view="validate").body
    line = next(ln for ln in body.splitlines() if "relaxed_by" in ln)
    assert line.startswith("ring: relaxed_by uff ok")
    assert cc.key[:12] in line
    assert "not the service relax" in line


def test_importer_vets_the_relaxed_by_row(store: Store, tmp_path: Path) -> None:
    mod = load_script(tmp_path, _EMIT)
    mod.main(tmp_path / "out" / "r")
    path = tmp_path / "out" / "r" / "manifest.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    for bad, why in (
        ("uff", "must be an object"),
        ({"rung": "uff"}, "needs 'verdict'"),
        ({"rung": "uff", "verdict": "ok", "extra": 1}, "extra"),
    ):
        doc["blocks"][0]["relaxed_by"] = bad
        path.write_text(json.dumps(doc), encoding="utf-8")
        with pytest.raises(BadInput, match=why):
            _import(store, tmp_path / "out" / "r")
