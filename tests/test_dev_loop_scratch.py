"""dev-loop-scratch slice D0 — the scratch dir, the host-run import
surface, and the ``precis_geom.out`` writer
(docs/backlog/dev-loop-scratch.md §D0).

Acceptance: a scratch script on the Mac host writes an ``out/`` tree that
``precis_se.workspace_import`` accepts; the host-run surface (``precis_geom``
+ the atom-tiler path ``precis_se.atomic``) imports with no container-only
dep; ``scratch/`` exists in every worktree and nothing under it is ever
committed.
"""

from __future__ import annotations

import json
from pathlib import Path

from precis.store import Store
from precis.structure import Scene, apply_ops
from precis.structure.cell import Cell
from precis.structure.importers.extxyz import bonds_from_json, extxyz_to_scene
from precis_geom import out, trace_schema
from precis_se.host import host_of
from precis_se.workspace_import import (
    _spec_from_cad_json,
    _vet_manifest,
    import_workspace_run,
)

ROOT = Path(__file__).resolve().parent.parent


def _strip_scene() -> Scene:
    """A 4-carbon strip in a big non-periodic box — the shape of the
    ``two_blocks`` fixture's block ``p``."""
    scene = Scene(cell=Cell.from_lengths_angles(30, 30, 30, pbc=(False, False, False)))
    apply_ops(
        scene,
        [
            {"op": "add_atom", "element": "C", "cart": [float(1.3 * i), 0.0, 0.0]}
            for i in range(4)
        ]
        + [
            {"op": "add_bond", "i": f"aC{i}", "j": f"aC{i + 1}", "order": 1.0}
            for i in range(1, 4)
        ],
    )
    return scene


# -- scratch/ dir ------------------------------------------------------------


# -- host-run import surface ---------------------------------------------------


# -- precis_geom.out -----------------------------------------------------------


def test_out_run_writes_the_importer_layout(tmp_path: Path) -> None:
    """A ``with out.run(...)`` block produces ``manifest.json`` +
    ``trace.json`` + ``blocks/…`` the importer's own validators accept."""
    out_dir = tmp_path / "out" / "r1"
    with out.run(out_dir, work_root=tmp_path) as o:
        o.block(
            "p",
            _strip_scene(),
            desc="carbon strip",
            ports=[
                {
                    "name": "tail",
                    "atom": "aC4",
                    "roles": ["join"],
                    "expected_element": "C",
                }
            ],
        )
        o.block("plate", "plate add box:w40mmd20mmh10mm", desc="plate part")
        o.instance("pin", template="plate", parent="p", pose="[0 0 10] nm")
        o.connect("p.tail", "pin.top")

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema"] == 1
    _vet_manifest(manifest)  # the importer's own contract — raises naming a key
    assert [b["name"] for b in manifest["blocks"]] == ["p", "plate"]
    assert manifest["blocks"][0]["file"] == "blocks/p.extxyz"
    assert manifest["blocks"][0]["scale"] == "atomic"
    assert manifest["blocks"][1]["file"] == "blocks/plate.cad"
    assert manifest["instances"][0]["name"] == "pin"
    assert manifest["connects"][0]["a"] == "p.tail"
    assert manifest["connects"][0]["b"] == "pin.top"

    # the geometry files the manifest names round-trip through the readers
    scene = extxyz_to_scene((out_dir / "blocks/p.extxyz").read_text(encoding="utf-8"))
    assert len(scene.atoms) == 4 and set(scene.atoms) == {"aC1", "aC2", "aC3", "aC4"}
    bonds = bonds_from_json(
        (out_dir / "blocks/p.bonds.json").read_text(encoding="utf-8")
    )
    assert [(b.i, b.j) for b in bonds] == [
        ("aC1", "aC2"),
        ("aC2", "aC3"),
        ("aC3", "aC4"),
    ]

    # trace.json is a schema-1 document; the out.* calls are core frames and
    # the manifest frame fields cite their run-local ids
    doc = trace_schema.loads((out_dir / "trace.json").read_text(encoding="utf-8"))
    by_id = {f["id"]: f for f in doc["frames"]}
    quals = {f["qual"] for f in doc["frames"]}
    assert {"out.block", "out.instance", "out.connect"} <= quals
    for entry in manifest["blocks"] + manifest["instances"] + manifest["connects"]:
        assert entry["frame"] in by_id


def test_out_block_writes_cad_json_for_a_scenespec(tmp_path: Path) -> None:
    """A macro block may be a SceneSpec — serialised as ``.cad.json`` the
    importer's ``_spec_from_cad_json`` reads back."""
    from precis.cad.scene import NodeSpec, SceneSpec

    spec = SceneSpec(
        nodes=[
            NodeSpec(
                name="plate",
                op="add",
                config="box:w0.04d0.02h0.01",
                component="part",
            )
        ],
        components=["part"],
    )
    out_dir = tmp_path / "out" / "m1"
    with out.run(out_dir, work_root=tmp_path) as o:
        o.block("plate", spec)
    entry = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))[
        "blocks"
    ][0]
    assert entry["file"] == "blocks/plate.cad.json" and entry["scale"] == "macro"
    back = _spec_from_cad_json(
        (out_dir / "blocks/plate.cad.json").read_text(encoding="utf-8"),
        what="plate.cad.json",
    )
    assert len(back.nodes) == 1 and back.nodes[0].config == "box:w0.04d0.02h0.01"


# -- importer acceptance (the D0 acceptance line) ------------------------------


def test_written_out_imports(store: Store, tmp_path: Path) -> None:
    """A scratch-run ``out/`` the writer produced imports through
    :func:`import_workspace_run` — the dev-loop run and the sandboxed
    ``precis_ws.out`` run are the same tree."""
    host_of(store).designs.create(slug="ws-test", title="ws test", meta={})
    job = store.insert_ref(kind="job", slug=None, title="scratch run", meta={})
    out_dir = tmp_path / "out" / "r1"
    with out.run(out_dir, work_root=ROOT) as o:
        o.block(
            "p",
            _strip_scene(),
            desc="carbon strip",
            ports=[
                {
                    "name": "tail",
                    "atom": "aC4",
                    "roles": ["join"],
                    "expected_element": "C",
                }
            ],
        )
    res = import_workspace_run(
        store,
        workspace="scratch",
        design="ws-test",
        out_dir=out_dir,
        run_job=int(job.id),
    )
    assert res.imported == ["p"]
    assert not any(f.startswith("trace.missing") for f in res.findings)
    sref = store.get_ref(kind="structure", id="ws-test-p")
    assert sref is not None
    scene, _h = store.structure_load(sref.id)
    assert len(scene.atoms) == 4 and len(scene.bonds) == 3
