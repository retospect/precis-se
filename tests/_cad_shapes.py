"""Mesh and cad fixtures shared with precis-mcp's cad tests.

Copied from precis-mcp ``tests/test_cad_mesh_check.py`` and
``tests/test_cad_printability.py`` (commit e1e52603c), which test the cad
kernel there. The se print tests feed the same shapes to the se views; a
test tree cannot import another distribution's tests, so the shapes are
repeated here. Keep them the same as the originals.
"""

from __future__ import annotations

from typing import Any

import numpy as np

#: A wide top on a narrow stem: stem-down it overhangs, stem-up it prints.
T_SHAPE = """
component t
top   add box:w40mmd40mmh10mm  @0mm,0mm,10mm
stem  add box:w10mmd10mmh10mm  @0mm,0mm,0mm
"""


def union(*boxes: tuple[tuple[float, ...], tuple[float, ...]]) -> Any:
    """Boolean union of boxes through manifold3d -> welded (verts, faces)."""
    import manifold3d as m3d

    solid = None
    for lo, hi in boxes:
        size = [h - lo_ for lo_, h in zip(lo, hi, strict=True)]
        b = m3d.Manifold.cube(size).translate(list(lo))
        solid = b if solid is None else solid + b
    assert solid is not None
    return manifold_mesh(solid)


def manifold_mesh(solid: Any) -> Any:
    mesh = solid.to_mesh()
    return (
        np.asarray(mesh.vert_properties, dtype=np.float64)[:, :3],
        np.asarray(mesh.tri_verts, dtype=np.int64),
    )


def ledge_with_plateau_dimple() -> Any:
    """Column (10 x 10 x 100, so the lift is a tiny share of the volume) +
    ledge (underside z=5.62) whose whole far edge is pulled down 0.34 mm to
    z=5.28: a two-vertex floor, 1.7 layers deep at 0.2 mm."""
    v, f = union(
        ((0.0, 0.0, 0.0), (10.0, 10.0, 100.0)),
        ((10.0, 3.0, 5.62), (15.0, 7.0, 9.0)),
    )
    far = (np.abs(v[:, 0] - 15.0) < 1e-4) & (np.abs(v[:, 2] - 5.62) < 1e-3)
    assert int(far.sum()) == 2
    v = v.copy()
    v[far, 2] = 5.28
    return v, f


def block_with_fin(rounded_foot: bool) -> Any:
    """A 10 x 4 x 8 block on the bed with a 1 mm fin sticking 12 mm out of
    its y+ face. The rounded foot is the fin as a voxel field tessellates:
    0.2 mm wide at the bed, full width only at z = 0.7."""
    import manifold3d as m3d

    block = m3d.Manifold.cube([10.0, 4.0, 8.0])
    y0, y1 = 3.9, 16.0
    foot = (
        [(0.4, 0.0), (0.6, 0.0), (0.0, 0.7), (1.0, 0.7)]
        if rounded_foot
        else [
            (0.0, 0.0),
            (1.0, 0.0),
        ]
    )
    prof = [*foot, (0.0, 8.0), (1.0, 8.0)]
    fin = m3d.Manifold.hull_points([(x, y, z) for y in (y0, y1) for x, z in prof])
    return manifold_mesh(block + fin)
