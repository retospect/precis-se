"""The ``xtb`` relax rung (GFN2-xTB via tblite's ASE calculator) — the
in-product relaxer of record for hexfold blocks (gr472846: GFN2-xTB for
now; MACE optional). The pillar.hx neck — a (6,0) tube fused k=0 onto a
C60 − hexagon ball, open rim H-terminated — is the 2026-10-11 reference
relaxer run (hexfold-corner/s4_xtb.py): six seam C–C bonds at ~1.403 Å
after a whole-molecule FIRE relax.

Only the real-backend tests (the neck geometry, the charged and open-shell
species) need the wheel itself (PyPI has no linux-aarch64 wheel, so they
skip there unless the wheelhouse build is installed); the recording /
refusal / render tests stub or block the import and run on every platform.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from precis.dispatch import Hub
from precis.structure.cell import Cell
from precis.structure.relax import relax
from precis.structure.scene import Atom as StructAtom
from precis.structure.scene import Scene as StructScene
from precis_se.atomic.generate import generated_cell
from precis_se.handler import SeHandler
from tests import _tblite

#: The pillar.hx neck — (6,0) tube fused k=0 onto the C60 − hexagon ball,
#: open rim H-terminated (the 2026-10-11 reference recipe's neck case at
#: k=0; k=0..3 all converged to the same six 1.403 Å seam bonds).
_NECK_SPEC = (
    "hexfold 0.2\n"
    "origin t\n"
    "t: tube(6,0, len=5)\n"
    "c: fullerene(C60) - hexagon@(0,0,A)\n"
    "t.out --fuse k=0--> c.hole\n"
    "terminate: t.in = H\n"
)


def _skip_unless_tblite() -> None:
    """Skip without *loading* tblite (gr778235) — ``tests/_tblite`` carries
    the why."""
    _tblite.skip_unless_tblite()


def _neck() -> tuple[StructScene, list[str], np.ndarray, np.ndarray]:
    """The pillar-neck stick seed as a Scene, plus the atom labels / bond
    index pairs / per-atom instance tags the assertions need."""
    from hexfold.build import build
    from hexfold.stick import stick

    net = build(_NECK_SPEC, strict=False)
    assert not net.report.errors()
    pos = np.asarray(stick(net), dtype=float)
    scene = StructScene(cell=generated_cell(pos))
    labels: list[str] = []
    for i, a in enumerate(net.atoms):
        label = scene.next_label(a.element)
        frac = scene.cell.wrap(scene.cell.cart_to_frac(np.asarray(pos[i], dtype=float)))
        scene.atoms[label] = StructAtom(label=label, element=a.element, frac=frac)
        labels.append(label)
    return (
        scene,
        labels,
        np.array([(i, j) for i, j, *_ in net.bonds]),
        np.array([a.instance for a in net.atoms]),
    )


def _cart(scene: StructScene, labels: list[str]) -> np.ndarray:
    return np.array([scene.cell.frac_to_cart(scene.atoms[la].frac) for la in labels])


@pytest.mark.slow
@pytest.mark.timeout(1200)  # CI worst 474s x2.5 for runner variance (gr503084)
def test_xtb_relaxes_the_pillar_neck(monkeypatch: pytest.MonkeyPatch) -> None:
    """GFN2-xTB on the fused tube→C60 neck: converges from the stick seed,
    the six seam C–C bonds land at 1.40 ± 0.02 Å (the 2026-10-11
    reference), and no non-bonded pair falls under 2.0 Å."""
    _skip_unless_tblite()
    # gr778235: bound the spawned child's OMP fan-out — each tblite worker
    # thread takes the OMP_STACKSIZE floor (1G) plus per-thread scratch,
    # and the hosted macOS legs (-n auto on ~7 GB runners) are where
    # xdist workers die under memory pressure.
    monkeypatch.setenv("OMP_NUM_THREADS", "2")
    scene, labels, bonds, inst = _neck()
    res = relax(scene, fidelity="xtb", steps=1500)
    assert res.rung == "xtb" and res.model == "gfn2-xtb"
    assert res.converged is True
    assert res.curve and res.curve[-1] <= 0.05 + 1e-4
    out = _cart(scene, labels)
    i, j = bonds[:, 0], bonds[:, 1]
    seam = ((inst[i] == "t") & (inst[j] == "c")) | ((inst[i] == "c") & (inst[j] == "t"))
    assert int(seam.sum()) == 6
    bl = np.linalg.norm(out[i] - out[j], axis=1)
    assert np.allclose(bl[seam], 1.40, atol=0.02)
    bonded = {tuple(sorted(p)) for p in bonds.tolist()}
    dmin = min(
        float(np.linalg.norm(out[a] - out[b]))
        for a in range(len(out))
        for b in range(a + 1, len(out))
        if (a, b) not in bonded
    )
    assert dmin > 2.0


def test_se_summary_reports_live_xtb_rung(store: Any) -> None:
    """A generated hexfold block's desc froze ``fidelity=stick`` at mint
    time; after an xtb relax on the bound structure the block view and
    the design summary line report the live rung instead — the stored
    generator record itself is untouched."""
    store.structure_save(
        slug="hx-xtb-struct",
        title="pillar neck",
        scene=StructScene(
            cell=Cell.from_lengths_angles(20, 20, 20, pbc=(False, False, False)),
            atoms={"aC1": StructAtom("aC1", "C", np.zeros(3))},
        ),
        version=1,
        card_text="xtb relax summary test.",
        relax_summary={
            "rung": "xtb",
            "converged": True,
            "n_steps": 33,
            "max_disp": 0.5,
            "energy": -12.3,
            "max_force": 0.03,
            "model": "gfn2-xtb",
        },
    )
    se = SeHandler(hub=Hub(store=store))
    se.put(
        id="hx-xtb-design",
        text=json.dumps(
            {
                "ops": [
                    {
                        "op": "add_block",
                        "name": "post",
                        "envelope": "sphere:r2e-10",
                        "desc": (
                            "hexfold 0.3.6 spec (66 atoms); fidelity=stick "
                            "seed=cylinder; coordinates derived, not part of "
                            "the format"
                        ),
                    },
                    {
                        "op": "bind_structure",
                        "block": "post",
                        "design": "hx-xtb-struct",
                        "ports": {},
                    },
                ]
            }
        ),
    )
    block = se.get(id="hx-xtb-design", view="block", args={"name": "post"}).body
    assert "fidelity=xtb, converged" in block and "max_force" in block
    assert "fidelity=stick" not in block
    tree = se.get(id="hx-xtb-design", view="tree").body
    assert "fidelity=xtb, converged" in tree and "fidelity=stick" not in tree
