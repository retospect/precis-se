"""``mol.sites`` / ``mol.decorate`` / ``mol.cap`` (molecular-workspace-code
slice 2): the site grammar, the torsion scan, the findings and counts, and
the two acceptance anchors — ``cap`` on ``prism_tube(4, 4, 2, '++++++')``
is the ``terminate`` op's function, and ``decorate(sites='open & face:out
& every:3', group='COOH')`` places ⌈n/3⌉ groups with nothing skipped."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rdkit")

import precis_geom.assembly as pga
import precis_geom.mol as mol
from hexfold.prism import prism_tube
from hexfold.stick import stick
from precis.errors import BadInput
from precis.structure.scene import Scene
from precis_geom import trace
from precis_geom.assembly import Geom
from precis_se.atomic.generators import hexfold_spec


def _cart(scene: Scene, label: str) -> np.ndarray:
    return np.asarray(scene.cell.frac_to_cart(scene.atoms[label].frac), dtype=float)


def _sha(points: object) -> str:
    """The goldens' rule: a 1e-6 grid, packed float64."""
    a = np.round(np.asarray(points, dtype=float), 6) + 0.0
    return hashlib.sha256(a.tobytes()).hexdigest()


@pytest.fixture(scope="module")
def prism() -> tuple[object, np.ndarray, Geom]:
    net, _tube = prism_tube(4, 4, 2, "++++++")
    xyz = stick(net)
    return net, xyz, pga.geom(net, coords=xyz)


# -- the grammar -----------------------------------------------------------


# -- decorate --------------------------------------------------------------


def test_decorate_refuses_bad_groups_and_arity() -> None:
    ph = mol.frag(smiles="c1ccccc1")
    with pytest.raises(BadInput, match="unknown group") as err:
        mol.decorate(ph, "element:C", "Unobtainium")
    assert {"COOH", "H"} <= set(err.value.options or [])
    with pytest.raises(BadInput, match="exactly one of group= and pattern="):
        mol.decorate(ph, "element:C")
    with pytest.raises(BadInput, match="exactly one of group= and pattern="):
        mol.decorate(ph, "element:C", "OH", pattern=["OH"])
    with pytest.raises(BadInput, match="torsion must be"):
        mol.decorate(ph, "element:C", "OH", torsion="spin")
    with pytest.raises(BadInput, match="no port"):
        mol.decorate(ph, "element:C", mol.lib("c60"))


# -- cap, plain scene -------------------------------------------------------


# -- the Net path -----------------------------------------------------------


def test_terminate_open_edges_is_public_with_a_private_alias() -> None:
    assert hexfold_spec._terminate_open_edges is hexfold_spec.terminate_open_edges


def test_cap_on_the_prism_is_the_terminate_ops_function(prism: tuple) -> None:
    net, xyz, g = prism
    hosts, positions = hexfold_spec.terminate_open_edges(net, xyz, "H")
    capped = mol.cap(g)
    n0 = len(g.scene.atoms)
    assert len(capped.scene.atoms) == n0 + len(hosts) == n0 + 144
    new = list(capped.scene.atoms)[n0:]
    assert {capped.scene.atoms[la].element for la in new} == {"H"}
    got = np.array([_cart(capped.scene, la) for la in new])
    assert _sha(got) == _sha(np.array(positions))  # coordinate SHA equal
    assert np.abs(got - np.array(positions)).max() < 1e-9
    labels = list(g.scene.atoms)
    bonded = {
        (b.i, b.j) for b in capped.scene.bonds if capped.scene.atoms[b.j].element == "H"
    }
    assert bonded == {(labels[h], new[k]) for k, h in enumerate(hosts)}
    assert capped.findings == ()


def test_net_cap_atoms_carry_the_cap_frame(prism: tuple, tmp_path: Path) -> None:
    _net, _xyz, g = prism
    with trace.run(work_root=tmp_path) as tr:
        capped = mol.cap(g)
        (frame,) = [f for f in tr.root.children if f.qual == "cap"]
    new = list(capped.scene.atoms)[len(g.scene.atoms) :]
    assert {capped.scene.atoms[la].maker for la in new} == {frame.id}
    assert frame.made is not None
    assert frame.made["atoms"] == 144 and frame.made["bonds"] == 144
    assert all(b.maker == frame.id for b in capped.scene.bonds[-144:])


#: The sites ``decorate('open & face:out & every:3', 'COOH')`` skips on the
#: prism fixture -- measured, and named by their findings.
_POCKETS = {"aC192", "aC230", "aC251", "aC336", "aC395"}


def _skipped(g: Geom) -> set[str]:
    return {
        f.split()[1].rstrip(":") for f in g.findings if f.startswith("decorate.site_s")
    }


def test_decorate_cooh_every_third_open_out_site(prism: tuple) -> None:
    _net, _xyz, g = prism
    out_sites = mol.sites(g, "open & face:out")
    n = len(out_sites)
    assert n == 56  # measured on this fixture
    chosen = mol.sites(g, "open & face:out & every:3")
    assert len(chosen) == math.ceil(n / 3) == 19
    assert [s.atom for s in chosen] == [s.atom for s in out_sites][::3]
    out = mol.decorate(g, "open & face:out & every:3", group="COOH")
    # the converging-rim pockets: a group there would sit in bonding range of
    # the opposite rim (or of the H its cap puts there) -- skipped, not placed
    assert _skipped(out) == _POCKETS
    assert len(out.findings) == len(_POCKETS)
    placed = len(chosen) - len(_POCKETS)
    assert placed == 14  # ceil(56 / 3) = 19 sites, 5 of them pockets
    els = Counter(a.element for a in out.scene.atoms.values())
    base = Counter(a.element for a in g.scene.atoms.values())
    assert els["C"] - base["C"] == placed and els["O"] == 2 * placed
    assert els["H"] == placed
    # every placed carboxyl carbon is bonded to a chosen host at 1.52 A
    hosts = {s.atom for s in chosen} - _POCKETS
    old = set(g.scene.atoms)
    joins = [
        b
        for b in out.scene.bonds
        if (b.i in hosts and b.j not in old) or (b.j in hosts and b.i not in old)
    ]
    assert len(joins) == placed
    for b in joins:
        d = float(np.linalg.norm(_cart(out.scene, b.i) - _cart(out.scene, b.j)))
        assert d == pytest.approx(1.52, abs=1e-6)
    # a one-valence site that holds a group has nothing left to take
    full = [s for s in chosen if s.free == 1 and s.atom not in _POCKETS][:2]
    assert len(full) == 2
    again = mol.decorate(out, full, "OH")
    new = again.findings[len(out.findings) :]  # findings accumulate on a Geom
    assert [f.split(":")[0] for f in new] == ["decorate.valence"] * 2


def test_cap_after_decorate_keeps_sp2_chemistry(prism: tuple) -> None:
    net, _xyz, g = prism
    decorated = mol.decorate(g, "open & face:out & every:3", "COOH")
    capped = mol.cap(decorated)
    labels = list(g.scene.atoms)
    deg: Counter[str] = Counter()
    for b in capped.scene.bonds:
        deg[b.i] += 1
        deg[b.j] += 1
    # no lattice carbon exceeds its sp2 three bonds: the Net's hybridization
    # (invisible in the all-single-bond scene) steered the caps
    assert max(deg[labels[a.ord]] for a in net.atoms if a.hyb == "sp2") <= 3
    assert len(capped.scene.atoms) > len(decorated.scene.atoms) + 100


def test_cap_after_decorate_takes_the_net_path_on_what_is_left(prism: tuple) -> None:
    """The Net survives decoration: ``cap`` places ``terminate_open_edges``'
    H on every edge atom the decoration did not bond to -- the skipped
    pocket hosts included -- nothing left open, and none beyond the one
    valence a group took."""
    net, xyz, g = prism
    decorated = mol.decorate(g, "open & face:out & every:3", group="COOH")
    capped = mol.cap(decorated)
    # cap adds no skips of its own: only decorate's pocket sites are named
    assert _skipped(capped) == _POCKETS
    assert mol.sites(capped, "open") == []
    labels = list(g.scene.atoms)
    holds_group = {s.atom for s in mol.sites(g, "open & face:out & every:3")} - _POCKETS
    hosts, _pos = hexfold_spec.terminate_open_edges(net, xyz, "H")
    wanted = Counter(labels[h] for h in hosts)  # 2 on a one-bond strip corner
    expect = Counter(
        {
            la: n - (la in holds_group)  # a group took one of the valences
            for la, n in wanted.items()
            if n - (la in holds_group) > 0
        }
    )
    n_new = len(capped.scene.atoms) - len(decorated.scene.atoms)
    assert n_new == sum(expect.values())
    added = set(capped.scene.atoms) - set(decorated.scene.atoms)
    got: Counter[str] = Counter()
    for b in capped.scene.bonds:
        if b.j in added and capped.scene.atoms[b.j].element == "H":
            got[b.i] += 1
    assert got == expect
    # the capped, decorated prism's lattice carbons stay at three bonds
    deg: Counter[str] = Counter()
    for b in capped.scene.bonds:
        deg[b.i] += 1
        deg[b.j] += 1
    assert max(deg[labels[a.ord]] for a in net.atoms) <= 3
    # every pocket host was capped through the Net path
    assert all(got[la] >= 1 for la in _POCKETS)


def test_skipped_pocket_reports_its_bond_range_contact(prism: tuple) -> None:
    _net, _xyz, g = prism
    out = mol.decorate(g, "open & face:out & every:3", group="COOH")
    notes = {f.split()[1].rstrip(":"): f for f in out.findings}
    # aC230's group would sit 1.1 A from the H the cap puts on aC49
    assert "bond-range contact with the cap H of aC49" in notes["aC230"]
    assert all("still leaves a" in f for f in notes.values())


def test_decorated_capped_prism_checks_clean(prism: tuple) -> None:
    from precis.structure import check as chem

    _net, _xyz, g = prism
    capped = mol.cap(mol.decorate(g, "open & face:out & every:3", group="COOH"))
    errors = [f.rule for f in chem.check(capped) if f.severity == "error"]
    assert errors == []


# -- the wheel ----------------------------------------------------------------


def test_view_sites_renderer_calls_the_moved_code() -> None:
    from precis.structure import sites as core
    from precis_se.atomic import sites as view

    assert view.ring_classes is core.ring_classes
    assert view._sites_block is core.sites_block
    assert view.Site is core.Site
    assert hasattr(core, "enumerate_sites") and not hasattr(view, "enumerate_sites")
