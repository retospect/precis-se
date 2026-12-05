"""``precis.cad.mold.pull_check`` — the mold-release check (cylinder
wrap + mold, slice 2): map-space edges on
relief leaves, analytic faces on the rest, and the ``relief_fit='clip'``
fixer. The se-side ``mold.undercut`` finding rides the same check."""

import math

import numpy as np

from precis.cad.hmap import HeightMap, hmap_sketch

_R = 0.05
_H = 0.10
_DEPTH = 0.002
_ALPHA = math.radians(2.0)


# ---------------------------------------------------------------------------
# se side: the mold.undercut finding rides the bound cad design
# ---------------------------------------------------------------------------


def test_se_drc_finds_undercut(store):
    """A block bound to a cad design whose relief undercuts lands the
    ``mold.undercut`` error naming the layout and area."""
    from precis.dispatch import Hub
    from precis.handlers.cad import CadHandler
    from precis_se import mold as se_mold
    from precis_se.ops import SeBlock, SeTree

    cad = CadHandler(hub=Hub(store=store))
    cad.put(id="moldwheel", text="component w\nbase add box:w10mmd10mmh10mm")
    ref = store.get_ref(kind="cad", id="moldwheel")
    m = np.zeros((128, 32))
    m[:, 8:24] = 1.0
    hm = HeightMap(m, seam="wall")
    sha = store.put_hmap(ref.id, hm, provenance={"source": "mold-test"})
    cad.put(
        id="moldwheel",
        text=f"component w\nbase add relief:r50mmh100mmd2mmk2a2degmap:{sha}",
    )
    node = SeBlock(name="wheel", bound_kind="cad", bound="moldwheel")
    tree = SeTree(blocks={"wheel": node})
    found = se_mold.findings(store, tree, ref.id)
    assert len(found) == 1
    f = found[0]
    assert f.rule == "mold.undercut"
    assert f.severity == "error"
    assert "k=2" in f.detail and "mm²" in f.detail
    # and a mold-clean design finds nothing
    m2 = hmap_sketch(
        128,
        32,
        [[(0.3, 0.3), (0.5, 0.3), (0.5, 0.7), (0.3, 0.7)]],
        radius=_R,
        height=_H,
        depth=_DEPTH,
        k=3,
        alpha=_ALPHA,
    )
    cad.put(id="moldok", text="component w\nbase add box:w10mmd10mmh10mm")
    ref2 = store.get_ref(kind="cad", id="moldok")
    sha2 = store.put_hmap(ref2.id, m2, provenance={"source": "mold-test"})
    cad.put(
        id="moldok",
        text=f"component w\nbase add relief:r50mmh100mmd2mmmap:{sha2}",
    )
    tree2 = SeTree(
        blocks={"wheel2": SeBlock(name="wheel2", bound_kind="cad", bound="moldok")}
    )
    assert se_mold.findings(store, tree2, ref2.id) == []


# ---------------------------------------------------------------------------
# slice 3: mold cavity geometry — scale, layout, moldability, piece specs
# ---------------------------------------------------------------------------
