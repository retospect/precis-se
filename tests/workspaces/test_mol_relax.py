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

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("rdkit")

import precis_geom.assembly as pga
import precis_geom.mol as mol
from hexfold.prism import prism_tube
from hexfold.stick import stick
from precis.dispatch import Hub
from precis.errors import BadInput
from precis.store import Store
from precis_geom import steps
from precis_se.handler import SeHandler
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


# ── bad calls ───────────────────────────────────────────────────────────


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
    if store.get_ref(kind="se", id="relax-ws") is None:
        store.insert_ref(kind="se", slug="relax-ws", title="relax ws", meta={})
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
