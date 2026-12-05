"""``pga.ray`` / ``out.ray`` — structure-workspaces slice 2r script side
(DB-free): units, ``along``/``axis`` builders, the manifest ``rays`` row
and its round-trip through the importer's validator."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from precis.structure.cell import Cell
from precis.structure.scene import Atom, Scene
from precis_geom import assembly as pga
from precis_geom import out as geom_out
from precis_geom import trace as _trace
from precis_se.workspace_import import _vet_manifest


def _chain() -> Scene:
    """4 C atoms on the z axis, 1.5 Å apart (extent 4.5 Å)."""
    cell = Cell(np.eye(3) * 50.0, (False, False, False))
    atoms = {}
    for i in range(4):
        la = f"aC{i + 1}"
        atoms[la] = Atom(
            label=la, element="C", frac=np.array([0.5, 0.5, (10.0 + 1.5 * i) / 50.0])
        )
    return Scene(cell=cell, atoms=atoms)


def test_run_writes_manifest_rays(tmp_path: Path) -> None:
    run = geom_out.Run(tmp_path)
    with _trace.run():
        run.block("p", _chain())
        r = pga.ray("r1", "[0 0 -2] nm", [0, 0, 1], "12 nm", block="p", step=0.5)
        run.ray(r)
        run.ray(pga.ray("r2", [0, 0, 0], [1, 0, 0], 1e-9, block="p", frame="world"))
        with pytest.raises(ValueError, match="duplicate"):
            run.ray(r)
        with pytest.raises(ValueError, match="not declared"):
            run.ray("r3", [0, 0, 0], [1, 0, 0], 1e-9, block="nope")
    run.finish()
    doc = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    row = doc["rays"][0]
    assert set(row) == {
        "name",
        "block",
        "origin",
        "direction",
        "length",
        "kind",
        "step",
        "frame",
    }
    assert row["name"] == "r1" and row["block"] == "p"
    assert row["origin"] == pytest.approx([0.0, 0.0, -2e-9])
    assert row["direction"] == [0.0, 0.0, 1.0]
    assert row["length"] == pytest.approx(1.2e-8)
    assert row["step"] == 0.5 and row["kind"] == "probe"
    assert isinstance(row["frame"], int)
    assert doc["rays"][1]["in"] == "world"
    vetted = _vet_manifest(doc)["rays"]
    assert [v["name"] for v in vetted] == ["r1", "r2"]
