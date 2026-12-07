"""Publish block-local spatial needs and check an assembly against the needs it took on."""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from mcp_dispatch_store import Document

from precis.cad.dsl import build_config
from precis.cad.fit import array_member_transforms
from precis.cad.primitives import Placed
from precis.cad.relate import CONTACT_TOL_REL
from precis.cad.vec import Vec3, as_vec3, identity, pose
from precis.errors import BadInput
from precis_se.host import NotSetUp, References, host_of
from precis_se.ops import (
    SeBlock,
    SeTree,
    effective_envelope,
    effective_ports,
    pose_close,
    template_names,
)

if TYPE_CHECKING:
    from precis_se.validate import ValidationIssue


def need_content(tree: SeTree, node: SeBlock) -> dict[str, Any]:
    """The published extent and port contract, both in the block's own frame."""
    assert node.envelope is not None and node.uid is not None
    try:
        prim = build_config(node.envelope, field_loader=tree.field_loader)
        lo, hi = prim.aabb_local()
        if not np.isfinite([lo, hi]).all():
            raise ValueError("unbounded envelope")
    except ValueError as exc:
        raise BadInput(f"cannot publish the need for {node.name!r}: {exc}") from exc
    return {
        "form": 1,
        "units": "m",
        "block": node.name,
        "uid": node.uid,
        "envelope": node.envelope,
        "bbox": {"min": lo.tolist(), "max": hi.tolist()},
        "ports": {
            name: deepcopy(
                {"pose": port.pose, "direction": port.direction, "roles": port.roles}
            )
            for name, port in effective_ports(tree, node).items()
        },
    }


@dataclass(frozen=True)
class TakenNeed:
    """The saved revision and the result of reading the current document on load."""

    revision: str
    current: Document | None
    error: str | None = None


def load_implements(
    tree: SeTree, entries: list[dict[str, str]], references: References
) -> None:
    for entry in entries:
        path, revision = entry["path"], entry["revision"]
        try:
            need = TakenNeed(revision, references.read(path))
        except Exception as exc:
            need = TakenNeed(revision, None, f"cannot read the need {path}: {exc}")
        tree.implemented_needs[path] = need


def op_implements(
    store: Any, tree: SeTree, op: dict[str, Any], design_slug: str
) -> None:
    path = op.get("need")
    if not isinstance(path, str) or not path:
        raise BadInput("implements requires a need path")
    if path.startswith(f"se/{design_slug}/"):
        raise BadInput("a design cannot implement a need of its own design")
    if path.startswith("se/") and not re.fullmatch(
        r"se/[^/]+/needs/[1-9][0-9]*\.json", path
    ):
        raise BadInput(f"no such need: {path}")
    if not isinstance(op.get("remove", False), bool):
        raise BadInput("implements remove must be true or false")
    try:
        references = host_of(store).references
        if not references.fills("read"):
            raise NotSetUp("references are not available on this host")
        if op.get("remove"):
            tree.implemented_needs.pop(path, None)
            return
        current = references.read(path)
    except NotSetUp as exc:
        raise BadInput("references are not available on this host") from exc
    except Exception as exc:
        raise BadInput(f"cannot read the need {path}: {exc}") from exc
    if current is None:
        raise BadInput(f"no such need: {path}")
    tree.implemented_needs[path] = TakenNeed(current.revision, current)


def implements_meta(tree: SeTree) -> list[dict[str, str]]:
    return [
        {"path": path, "revision": need.revision}
        for path, need in tree.implemented_needs.items()
    ]


def _assembly(tree: SeTree) -> tuple[tuple[Vec3, Vec3] | None, list[list[float]]]:
    """Union of placed envelope boxes and the placed port positions, in metres."""
    boxes = []
    ports = []
    templates = template_names(tree)
    for name, node in tree.blocks.items():
        if name in templates:
            continue
        envelope = effective_envelope(tree, node)
        prim = (
            build_config(envelope, field_loader=tree.field_loader) if envelope else None
        )
        positions = [
            as_vec3(p.pose)
            for p in effective_ports(tree, node).values()
            if p.pose is not None
        ]
        world = pose(as_vec3(node.pose), as_vec3(node.rot))
        for member in (
            array_member_transforms(node.array) if node.array else [identity()]
        ):
            xf = world.compose(member)
            if prim is not None:
                boxes.append(Placed(prim, xf).aabb())
            ports.extend(xf.apply(position).tolist() for position in positions)
    bounds = None
    if boxes:
        lows, highs = zip(*boxes, strict=True)
        bounds = np.min(lows, axis=0), np.max(highs, axis=0)
        if not np.isfinite(bounds).all():
            raise ValueError("unbounded assembled extent")
    return bounds, ports


def findings(tree: SeTree) -> list[ValidationIssue]:
    from precis_se.validate import ValidationIssue

    out = []
    assembly = None
    for path, need in tree.implemented_needs.items():
        doc = need.current
        if doc is None:
            detail = need.error or f"the need {path} is gone"
            out.append(
                ValidationIssue(
                    "need_read" if need.error else "need_gone", path, detail
                )
            )
            continue
        if need.revision != doc.revision:
            out.append(
                ValidationIssue(
                    "need_stale",
                    path,
                    f"the need {path} changed since this design took it on "
                    f"(taken at {need.revision[:12]}, now {doc.revision[:12]}); take it on again to accept",
                    "warn",
                )
            )
        try:
            if assembly is None:
                assembly = _assembly(tree)
            bounds, ports = assembly
            box = doc.json["bbox"]
            lo, hi = as_vec3(box["min"]), as_vec3(box["max"])
            if bounds is not None:
                a, b = bounds
                margin = CONTACT_TOL_REL * min(
                    np.linalg.norm(b - a), np.linalg.norm(hi - lo)
                )
                if np.any(a < lo - margin) or np.any(b > hi + margin):
                    out.append(
                        ValidationIssue(
                            "need_fit",
                            path,
                            f"the assembled extent does not fit the need {path} bbox",
                        )
                    )
            for name, port in doc.json["ports"].items():
                position = port["pose"]
                if position is None or not any(pose_close(p, position) for p in ports):
                    detail = (
                        f"port {name!r} of the need {path} has no declared pose to match"
                        if position is None
                        else f"no port of this design at pose {position} m for port {name!r} of the need {path}"
                    )
                    out.append(ValidationIssue("need_port", f"{path}#{name}", detail))
        except Exception as exc:
            out.append(
                ValidationIssue(
                    "need_fit", path, f"cannot check fit against the need {path}: {exc}"
                )
            )
    return out
