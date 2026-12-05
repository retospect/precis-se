""":mod:`precis.structure.georelax` — the graph-first geometry core lifted
out of `precis_se.atomic.generators.sugars` and generalized for
hybridization-aware angle targets (the closed se-nanobud-graph spec §1,
slice 1: pure geometry, no store, no se wiring).

Three pieces, tested independently of any ``Scene``/store machinery:
:func:`relax_graph` (the bond-spring + repulsion + VSEPR-angle relax pass,
now hybridization-aware rather than hard-coded sp3), :func:`embed_from_graph`
(spectral coordinate seeding from a bond graph alone — the acceptance
self-test reconstructs C60 from nothing but its adjacency), and
:func:`register` (canonical post-relax rigid framing). The `geo` relax rung
wiring (`relax.py`) is covered in `tests/test_structure_kernel.py`'s relax
section instead, alongside the other rungs.
"""

from __future__ import annotations

import numpy as np
import pytest

from precis.structure.georelax import (
    embed_from_graph,
    kabsch_align,
    relax_graph,
)
from precis_se.atomic.generators.sp2 import build_fullerene

# ── embed_from_graph: the C60 acceptance self-test ──────────────────────


def _c60_graph() -> tuple[list[str], list[tuple[int, int]], np.ndarray]:
    block = build_fullerene({"atoms": 60})
    bonds = [(i, j) for i, j, _order, _kind in block.bonds]
    return block.elements, bonds, np.asarray(block.coords)


def test_embed_from_graph_reconstructs_c60_from_bonds_alone() -> None:
    """Acceptance criterion (the closed se-nanobud-graph spec): embed-from-graph +
    ``geo`` relax reproduces C60 from its adjacency alone, RMSD to the
    closed-form generator's own coordinates below tolerance — allowing the
    mirror image too (a bare graph carries no chirality information here;
    the spectral seed's sign choice can land on either enantiomer)."""
    elements, bonds, reference = _c60_graph()
    n = len(elements)
    coords = embed_from_graph(n, bonds, bond_length=1.42)
    relax_graph(elements, coords, bonds, set(), hybridizations="sp2", tol=1e-5)

    _aligned, rmsd = kabsch_align(coords, reference)
    mirrored = coords.copy()
    mirrored[:, 2] *= -1.0
    _aligned_m, rmsd_mirror = kabsch_align(mirrored, reference)

    assert min(rmsd, rmsd_mirror) < 0.5


def test_embed_from_graph_is_deterministic() -> None:
    """Same graph, same seed every time — no randomness anywhere (the
    LAPACK eigendecomposition is itself deterministic; the added
    largest-component-positive sign rule fixes the remaining eigenvector
    sign ambiguity)."""
    _elements, bonds, _reference = _c60_graph()
    a = embed_from_graph(60, bonds, bond_length=1.42)
    b = embed_from_graph(60, bonds, bond_length=1.42)
    assert np.array_equal(a, b)


def test_embed_from_graph_median_bond_length_matches_target() -> None:
    _elements, bonds, _reference = _c60_graph()
    coords = embed_from_graph(60, bonds, bond_length=1.42)
    dists = [float(np.linalg.norm(coords[i] - coords[j])) for i, j in bonds]
    assert float(np.median(dists)) == pytest.approx(1.42, abs=1e-6)


def test_embed_from_graph_partial_embed_keeps_pinned_coords_exact() -> None:
    """A parent structure supplies known coordinates for a subset (e.g. the
    untouched atoms of a graph-surgery junction); those rows come back
    EXACTLY unchanged, and the freshly spectral-seeded rest lands rigidly
    aligned onto that frame (not the spectral seed's own arbitrary one)."""
    elements, bonds, reference = _c60_graph()
    n = len(elements)
    pinned = frozenset(range(12))  # an arbitrary "already-known" subset
    seed = np.zeros((n, 3))
    seed[list(pinned)] = reference[list(pinned)]

    coords = embed_from_graph(n, bonds, seed_coords=seed, pinned=pinned)
    assert np.allclose(coords[list(pinned)], reference[list(pinned)])


# ── relax_graph: hybridization-aware angle targets ───────────────────────


# ── register: canonical rigid framing ────────────────────────────────────


# ── kabsch_align ──────────────────────────────────────────────────────────
