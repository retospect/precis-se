"""Derive se geometry from a published pcb mechanical profile.

Lengths in the profile are millimetres. Numeric geometry crosses to metres
through catalog.to_metres and the envelope through the CAD DSL's unit tokens.
The block origin is at the centre of the outline box in x/y and the lowest
extent of the stack in z. Mounting-hole ports lie on the slab's lower face.

One rigid segment holds the slab, placed-part keep-out columns, mounting
holes and keep-out polygons. PCB publishes resolved heights and their sources.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from precis.cad import dsl as cad_dsl
from precis_se import catalog
from precis_se.ops import PortSpec

# The largest package height used before pcb published resolved heights.
_LEGACY_HEIGHT_MM = 11.5


@dataclass(frozen=True)
class BoardDerived:
    """What a bound pcb design yields: one envelope, the mounting-hole
    ports, the itemised segments, and — when resolution fails — the
    reason. ``envelope``/``ports``/``why_not`` duck-type
    :class:`precis_se.catalog.Derived` so ``effective_envelope``/
    ``effective_ports`` treat it unchanged; ``segments`` is the richer
    per-item list (slab, prisms, holes, keepouts) in metres, block frame."""

    envelope: str | None = None
    ports: dict[str, PortSpec] | None = None
    segments: list[dict[str, Any]] = field(default_factory=list)
    why_not: str | None = None
    revision: str | None = None
    binding_stale: bool = False

    @property
    def ok(self) -> bool:
        return self.envelope is not None


def _m(value_mm: Any) -> float:
    """One pcb mm value in metres — the narrow bridge, same helper every
    number in this module crosses. ``mm`` is a unit the table always
    knows, so a ``None`` back from :func:`catalog.to_metres` means a
    non-numeric input, which is a caller bug, not a unit gap."""
    metres = catalog.to_metres(float(value_mm), "mm")
    assert metres is not None  # 'mm' is always in the table
    return metres


def _envelope_box(w_mm: float, d_mm: float, h_mm: float) -> str:
    """The one conservative box, built as a unit-tagged DSL string from
    mm values and converted by the DSL parser itself — the only mm→m
    route this module takes for geometry it *emits* (numbers a consumer
    reads numerically go through :func:`_m`). The emitted form is the
    canonical bare-metres spec every stored envelope parses as."""
    tagged = f"box:w{w_mm:g}mmd{d_mm:g}mmh{h_mm:g}mm"
    return cad_dsl.format_spec(cad_dsl.parse(tagged, require_units=True))


def _part_height(part: dict[str, Any]) -> tuple[float, str, str | None]:
    if part["height_mm"] is None and "height_from" not in part:
        return _LEGACY_HEIGHT_MM, "proposed", "profile without a resolved height"
    origin = "user" if part.get("height_from", "user") == "user" else "proposed"
    return part["height_mm"], origin, part.get("height_source")


def derive_board(profile: dict[str, Any]) -> BoardDerived:
    """Map a form-1 profile into block-local geometry."""
    if profile.get("form") != 1 or profile.get("units") != "mm":
        return BoardDerived(why_not="expected a form 1 pcb profile in mm")
    outline = profile["outline"]
    blocks = profile["blocks"]
    points = outline or [(p["x"], p["y"]) for p in blocks]
    if not points:
        return BoardDerived(why_not="pcb profile has no outline or placed parts")
    xs, ys = zip(*points, strict=True)
    width, depth = max(xs) - min(xs), max(ys) - min(ys)
    cx, cy = min(xs) + width / 2, min(ys) + depth / 2

    def point(x: float, y: float) -> list[float]:
        return [_m(x - cx), _m(y - cy)]

    thickness = profile["thickness_mm"]
    parts = [(p, _part_height(p)) for p in blocks]
    bottom = max(
        (height for p, (height, _, _) in parts if p["layer"] == "bottom"), default=0
    )
    slab_top = bottom + thickness
    stack_top = slab_top
    prisms = []
    for part, (height, origin, source) in parts:
        if part["layer"] == "bottom":
            low, high = bottom - height, bottom
        else:
            low, high = slab_top, slab_top + height
            stack_top = max(stack_top, high)
        x, y = point(part["x"], part["y"])
        prisms.append(
            {
                "refdes": part["refdes"],
                "layer": part["layer"],
                "x_m": x,
                "y_m": y,
                "z_m": [_m(low), _m(high)],
                "height_m": _m(height),
                "origin": origin,
                "source": source,
            }
        )

    holes = []
    ports = {}
    for i, hole in enumerate(profile["holes"], start=1):
        name = f"H{i}"
        x, y = point(hole["x"], hole["y"])
        dimensions = {"diameter_m": _m(hole["diameter"]), "through_m": _m(thickness)}
        holes.append({"name": name, "x_m": x, "y_m": y, **dimensions})
        ports[name] = PortSpec(
            name=name,
            roles=["bore"],
            direction=[0.0, 0.0, 1.0],
            pose=[x, y, _m(bottom)],
            pose_source="bound",
            annotations=dimensions,
        )
    segment = {
        "slab": {
            "outline": [point(x, y) for x, y in outline],
            "thickness_m": _m(thickness),
            "z_m": [_m(bottom), _m(slab_top)],
        },
        "prisms": prisms,
        "holes": holes,
        "keepouts": [
            {
                "poly": [point(x, y) for x, y in k["poly"]],
                "layers": list(k["layers"]),
                "reason": k["reason"],
            }
            for k in profile["keepouts"]
        ],
    }
    return BoardDerived(
        envelope=_envelope_box(width, depth, stack_top),
        ports=ports or None,
        segments=[segment],
    )


__all__ = ["BoardDerived", "derive_board"]
