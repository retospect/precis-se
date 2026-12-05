"""What the handler shows of a tree without asking a host.

Every function here reads a tree it is given (and what the caller read
for it: the record of the design, the arguments of the call) and returns
text or a value. None of them names a store, a host, a unit of work or a
hub, and none calls a function that does: ``tests/test_se_host_routing.py``
holds the module to that. They do use the kernels (``precis.cad``,
``hexfold``, ``precis.structure``) and the other modules of this package.

The module was cut out of :mod:`precis_se.handler` by that one line, so it
is ordered as the handler was and not by subject: the renderers of the
views that need nothing but the tree (tree, ports, connects, topology,
measures, datums, pockets, chain, fret, freedom, stability, fasten, the
blocks of the print and group views), the arguments each view takes
(:data:`_VIEW_ARGS`) and their vetting, the pose a ``state=`` argument puts
on a tree, the clearance of one pair of blocks, and the small formatting
helpers all of them share.

What needs a host stays in :mod:`precis_se.handler`: the handler itself,
and the views that read a record, a structure, a state or a finding
besides the tree (block, report, catalogue, drc, clearance, stations,
sweep, pick).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from difflib import get_close_matches
from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray

from precis.blocktree.types import no_block_msg
from precis.cad import dsl as cad_dsl
from precis.cad import relate as cad_relate
from precis.cad.graph import Design as CadDesign
from precis.cad.vec import euler_rad_from_matrix as cad_euler_rad
from precis.cad.vec import rotation as cad_rotation
from precis.design import states as design_states
from precis.errors import BadInput, NotFound
from precis.format import render_agent_table
from precis.mcpd.verbcall import render_verb
from precis.structure import inspectview
from precis.utils.units import (
    Dimension,
    format_quantity,
    format_vector,
    parse_prefunits,
)
from precis_se import bolt_group as se_bolt_group
from precis_se import datums as se_datums
from precis_se import fasten as se_fasten
from precis_se import freedom as se_freedom
from precis_se import fret, persist
from precis_se import kinematics as se_kinematics
from precis_se import manufacture as se_manufacture
from precis_se import modes as se_modes
from precis_se import notes as se_notes
from precis_se import pick as se_pick
from precis_se import printgroup as se_printgroup
from precis_se import printing as se_printing
from precis_se import stability as se_stability
from precis_se import validate as se_validate
from precis_se.atomic import clearance as se_atomic_clearance
from precis_se.atomic import validate as se_atomic_validate
from precis_se.chain import layout as se_chain_layout
from precis_se.chain import nucleic as se_nucleic
from precis_se.chain import occupancy as se_chain_occupancy
from precis_se.chain.pairing import (
    CROWDED,
    PAIRED,
    PARALLEL,
    SINGLE,
    UNPAIRED,
    derive_pairing,
    helix_indels,
    strand_length_nt,
    watson_crick,
)
from precis_se.chain.vocab import (
    HELIX_ROLE,
    SEGMENT_ROLE,
    STRAND_ROLE,
    ChainError,
    chain_role,
    group_domains,
)
from precis_se.identity import resolve_block
from precis_se.measures import LEGACY_MEASURANDS, measurand_name
from precis_se.measures import stackup as se_stackup
from precis_se.ops import (
    PortSpec,
    SeBlock,
    SeTree,
    compose_world_pose,
    effective_chromophore,
    effective_dof,
    effective_envelope,
    effective_ports,
    resolve_template,
    template_names,
)
from precis_se.pockets import region_measures as se_region_measures
from precis_se.properties import COMPUTERS, is_checked
from precis_se.springs import solve_joint_springs
from precis_se.state_arg import merged_occupancy


def validate_digest(findings: list[Any]) -> tuple[str, str]:
    """(one-line digest, headline qualifier) — ``view='drc'``, the put/edit
    reply and the ``/se/<slug>`` page."""
    bad = [f for f in findings if f.severity in ("error", "warn")]
    if not bad:
        return "validate: clean", ""
    n_error = sum(1 for f in bad if f.severity == "error")
    n_warn = len(bad) - n_error
    # an error leads the digest even when a warning came first in findings
    # order (gr470909: the atom clash must not hide behind an envelope warn)
    first = next((f for f in bad if f.severity == "error"), bad[0])
    digest = (
        f"validate: {n_error} error(s), {n_warn} warning(s) — "
        f"first: {first.rule} {first.detail}; see view='validate'"
    )
    parts = []
    if n_error:
        parts.append(f"{n_error} error(s)")
    if n_warn:
        parts.append(f"{n_warn} warning(s)")
    return digest, "; validate has " + " and ".join(parts)


# ── payload / rendering (module-level, no store access) ────────────────


def _payload(text: str | None, args: dict[str, Any] | None) -> dict[str, Any]:
    if args:
        return dict(args)
    if text and text.strip():
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BadInput(f"se payload must be JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise BadInput("se payload must be a JSON object {description?, ops}")
        return obj
    return {}


#: The only top-level keys ``put`` consumes.
_PUT_PAYLOAD_KEYS = frozenset({"description", "ops", "scenario", "prefunits"})

#: Checkpoint labels under this prefix are the per-save revision snapshots
#: :func:`_record_revision` writes; a named checkpoint may not take one.
_REV_LABEL_PREFIX = "rev-"


def _opt_text(raw: Any) -> str | None:
    """A stripped string, or ``None`` for absent/blank."""
    text = str(raw).strip() if raw is not None else ""
    return text or None


def _checkpoint_label(op: dict[str, Any], slug: Any) -> str:
    """``checkpoint``/``restore``'s ``label``, vetted: non-empty and not in
    the ``rev-`` namespace the revision snapshots own."""
    label = _opt_text(op.get("label"))
    if label is None:
        raise BadInput(
            f"{op.get('op')} needs a 'label'",
            next=f"{render_verb('edit', 'se', id=str(slug), ops=[{'op': op.get('op'), 'label': 'before-fork-swap'}])}",
        )
    if label.startswith(_REV_LABEL_PREFIX):
        raise BadInput(
            f"checkpoint label {label!r} is reserved — 'rev-N' labels are the "
            "per-save revision snapshots (restore one with restore_revision)"
        )
    return label


def _headline_text(headline: Mapping[str, Any]) -> str:
    """One line of headline numbers, in a fixed key order."""
    if not headline:
        return "no headline recorded"
    return ", ".join(f"{k} {_fmt_headline(v)}" for k, v in sorted(headline.items()))


def _fmt_headline(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def _render_branch_result(
    result: Any, parent_slug: str, branch_slug: str, parent_headline: Mapping[str, Any]
) -> str:
    """``pin``'s reply: the :class:`~precis.design.history.BranchResult` as
    a comparison table — headline per side and the delta — plus the
    ``infeasible`` verdict and how to reach both designs."""
    lines = [
        f"# se design '{parent_slug}' pinned → branch '{branch_slug}' "
        f"(branch #{result.branch_id})",
        "",
        f"reason: {result.reason}",
        "",
        f"| headline | {parent_slug} | {branch_slug} | delta |",
        "|---|---|---|---|",
    ]
    keys = sorted(set(parent_headline) | set(result.headline))
    for key in keys:
        was = parent_headline.get(key)
        now = result.headline.get(key)
        delta = result.delta_vs_parent.get(key)
        if delta is None:
            shown = "—"
        elif "delta" in delta:
            pct = delta.get("pct")
            shown = f"{_fmt_headline(delta['delta'])}" + (
                f" ({pct:+.1f}%)" if pct is not None else ""
            )
        else:
            shown = "changed"
        lines.append(
            f"| {key} | {'—' if was is None else _fmt_headline(was)} | "
            f"{'—' if now is None else _fmt_headline(now)} | {shown} |"
        )
    lines.append("")
    if result.infeasible:
        lines.append(
            f"infeasible: {result.infeasible['what_broke']} "
            f"(constraint: {result.infeasible['which_constraint']})"
        )
    else:
        lines.append("feasible: the pin introduced no new validate error")
    lines += [
        "",
        f"both designs stay live: {render_verb('get', 'se', id=parent_slug)} · "
        f"{render_verb('get', 'se', id=branch_slug)} · view='branches' on either",
    ]
    return "\n".join(lines)


def _blocks_by_uid(tree: SeTree) -> dict[int, dict[str, Any]]:
    """``{uid: block as tree_to_json serialises it}`` — the unit
    ``view='diff'`` compares."""
    return {
        int(b["uid"]): b
        for b in persist.tree_to_json(tree)["blocks"]
        if b.get("uid") is not None
    }


def _short(value: Any, limit: int = 60) -> str:
    """A diff cell: the value's repr, cut to ``limit`` characters."""
    text = "none" if value is None else repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _envelope_marks(tree: SeTree) -> dict[int, tuple[str, str | None]]:
    """``{uid: (label, envelope)}`` for every ordinary block that has a
    uid — the before/after evidence :func:`_mint_tightenings` compares.
    Instances are skipped: their envelope lives on the template, which is
    itself an ordinary block in this map."""
    return {
        int(node.uid): (name, node.envelope)
        for name, node in tree.blocks.items()
        if node.uid is not None and node.template is None
    }


def _tightening_echo(minted: list[int]) -> str | None:
    """The reply line a save that tightened an envelope ends with, or
    ``None`` when nothing tightened."""
    if not minted:
        return None
    revs = ", ".join(str(r) for r in minted)
    return (
        f"envelope revision {minted[-1]} (minted: {revs}) — results scored "
        "under an earlier revision are now stale; see view='validate'"
    )


def _vet_put_payload(payload: dict[str, Any]) -> None:
    """Reject an unrecognised top-level ``put`` payload shape loudly,
    before any op is applied or anything is written — ``put`` is a full
    replace, so a payload that isn't the ``{description?, ops}`` shape
    (e.g. a caller's own ``{blocks, connects}`` sketch, mistaken for se's
    op-list vocabulary) must never be quietly discarded as a no-op replace
    that empties a real design (gripe 334778)."""
    strays = sorted(set(payload) - _PUT_PAYLOAD_KEYS)
    if strays:
        known = " | ".join(sorted(_PUT_PAYLOAD_KEYS))
        raise BadInput(
            f'create {{"path": "se/put"}} payload has unrecognised key(s) '
            f"{', '.join(strays)} — valid top-level keys: {known}. put is "
            "a full replace, so an unrecognised shape is rejected rather "
            "than silently emptying the design"
        )


def _card_text(title: str, description: str, tree: SeTree) -> str:
    """The one embeddable summary per design — title + block names + every
    block's desc/use text + the design's own description, so
    ``search(kind='se')`` lands on intent."""
    names = ", ".join(sorted(tree.blocks)) or "(no blocks yet)"
    bits = [b.descr for b in tree.blocks.values() if b.descr]
    bits += [b.use for b in tree.blocks.values() if b.use]
    port_bits = [
        f"{port.name}({', '.join(port.roles)})" if port.roles else port.name
        for block in tree.blocks.values()
        for port in block.ports.values()
    ]
    intent = f" {description}" if description else ""
    body = f" {' '.join(bits)}" if bits else ""
    ports = f" Ports: {', '.join(port_bits)}." if port_bits else ""
    return (
        f"{title} (structural envelope design).{intent} Blocks: {names}.{body}{ports}"
    )


def _fmt_envelope(env: str) -> str:
    """Listing form of a stored envelope: same cad-DSL text, every number
    trimmed to 6 significant digits. Storage keeps full ``repr`` precision
    (lossless re-parse), which leaks Å→m float noise into the view —
    ``h3.3329300000000004e-09`` next to ``r1.41053e-09`` (gr345300). A
    non-DSL envelope (or an unparseable one) is shown verbatim."""
    try:
        spec = cad_dsl.parse(env)
    except Exception:
        return env
    trimmed = {k: float(f"{v:.6g}") for k, v in spec.params.items()}
    return cad_dsl.format_spec(cad_dsl.ShapeSpec(spec.alias, trimmed))


def _fmt3(v: list[float]) -> str:
    return ", ".join(f"{x:g}" for x in v)


def _array_label(spec: dict[str, Any]) -> str:
    """The compact array marker on a tree/block line — e.g.
    ``×6 polar r=0.04 axis=[0, 0, 1]`` / ``×10 linear pitch=0.005
    axis=[0, 0, 1]`` (metres)."""
    axis = spec.get("axis") or [0.0, 0.0, 1.0]
    if spec.get("kind") == "linear":
        return (
            f"×{spec.get('count')} linear pitch={spec.get('pitch'):g} "
            f"axis=[{_fmt3(axis)}]"
        )
    return f"×{spec.get('count')} polar r={spec.get('radius'):g} axis=[{_fmt3(axis)}]"


#: Atomic-mode dof kinds, abbreviated for the one-line tree marker.
_DOF_ABBR = {"rotational": "rot", "translational": "trans"}


def _dof_marker(dof: dict[str, Any] | None) -> str:
    if not dof:
        return ""
    kind = str(dof.get("kind") or "?")
    return f"[{_DOF_ABBR.get(kind, kind)}]"


def _fmt_expected(element: str | None, hybridization: str | None) -> str:
    """The ``expected`` cell of a ports table — the chemistry an atomic
    port demands of the atom it will attach to."""
    bits = [b for b in (element, hybridization) if b]
    return " ".join(bits) if bits else "—"


def _fmt_bound(port: PortSpec) -> str:
    """The port→atom map cell (:class:`~precis_se.ops.PortSpec`'s
    ``bound_design``/``bound_atom`` — the "one fact, two projections"
    port's atom-side half, set by ``bind_structure``). ``axis_atom``/
    ``phase_atom`` (R1, docs/backlog/port-rotation-and-lever-composition.md)
    ride along when the port was mapped with the object form — the frame
    references a measured ``rot`` came from."""
    if not (port.bound_design and port.bound_atom):
        return "—"
    cell = f"{port.bound_design}:{port.bound_atom}"
    if port.axis_atom and port.phase_atom:
        cell += f" (axis={port.axis_atom} phase={port.phase_atom})"
    return cell


#: The atomic mode's own port columns, appended to a ports table only
#: when :func:`_shows_atomic_ports` says something fills them.
_ATOMIC_PORT_SCHEMA = ("expected", "bound")

#: The port-pose column, appended on the same conditional rule as
#: :data:`_ATOMIC_PORT_SCHEMA`: a design whose ports carry no pose (the
#: common case — the slot is nullable by design) renders exactly as it did
#: before this column existed, rather than growing a column of dashes.
_POSE_PORT_SCHEMA = ("pose",)


def _shows_atomic_ports(ports: Iterable[PortSpec]) -> bool:
    """Whether a ports table should carry the two atomic columns —
    mode-scoped help (nm-se-merge.md): a frame of bolted extrusions must
    not grow ``expected``/``bound`` columns of dashes, and an atomic
    design must not hide its chemistry."""
    return any(
        p.expected_element or p.expected_hybridization or p.bound_design for p in ports
    )


def _shows_port_poses(ports: Iterable[PortSpec]) -> bool:
    """Whether a ports table should carry the ``pose`` column — the same
    mode-scoped rule the atomic two get: the slot is nullable on purpose
    (:class:`~precis.blocktree.types.Port`), so a design that never filled
    it must not grow a column of dashes."""
    return any(p.pose is not None for p in ports)


def _fmt_port_pose(port: PortSpec) -> str:
    """The ``pose`` cell — the port's OWN origin (and frame, when it has
    one) in the block's local frame, EACH with its own provenance (R1,
    docs/backlog/port-rotation-and-lever-composition.md: ``pose_source``
    and ``rot_source`` are independent stamps, so they render right next
    to the value they each describe), e.g. ``[0, 0, 0.004] · declared rot
    [0, 1.5708, 0] · bound``. ``rot`` is omitted rather than printed as
    zeros when the port carries none: unrotated and "no rotation stated"
    mean the same thing, unlike ``pose``, whose absence is exactly what
    the dash is there to report."""
    if port.pose is None:
        return "—"
    cell = f"{format_vector(port.pose, 'length')} · {port.pose_source or '?'}"
    if port.rot is not None:
        cell += f" rot {format_vector(port.rot, 'angle')} · {port.rot_source or '?'}"
    return cell


def _port_cells(port: PortSpec, *, atomic: bool, posed: bool = False) -> dict[str, str]:
    """One ports-table row's cells for ``port``. The atomic two and the
    pose one ride along only when the table declares them — a row key
    outside the schema would still reach the JSON backend, which ignores
    ``schema``."""
    cells = {
        "port": port.name,
        "roles": ", ".join(port.roles) or "—",
        "direction": f"[{_fmt3(port.direction)}]" if port.direction else "—",
        "annotations": json.dumps(port.annotations) if port.annotations else "—",
    }
    if posed:
        cells["pose"] = _fmt_port_pose(port)
    if atomic:
        cells["expected"] = _fmt_expected(
            port.expected_element, port.expected_hybridization
        )
        cells["bound"] = _fmt_bound(port)
    return cells


#: The ``fidelity=<word>`` claim a generated block's stored ``desc``
#: carries — rewritten at render time when the bound structure relaxed
#: past the generator's own tier (see :func:`_desc_with_relax`).
_FIDELITY_TOKEN = re.compile(r"\bfidelity=\w+")


def _desc_with_relax(descr: str, lr: dict[str, Any] | None) -> str:
    """Render a block desc's ``fidelity=`` claim against the bound
    structure's recorded last relax — ``fidelity=xtb, converged, max_force
    0.03 eV/Å`` instead of the generator's ``fidelity=stick``. The stored
    provenance itself is untouched (``view='block'``'s ``## generated``
    section still shows it verbatim); this only upgrades the *read* so a
    summary no longer states the preview tier once a real relax rung
    exists. A desc without a ``fidelity=`` claim gains the clause
    appended; ``None`` / absent last_relax leaves the text alone."""
    if not isinstance(lr, dict) or not lr.get("rung"):
        return descr
    state = "converged" if lr.get("converged") else "non-converged"
    clause = f"fidelity={lr['rung']}, {state}"
    if lr.get("max_force") is not None:
        clause += f", max_force {lr['max_force']:g} eV/Å"
    if _FIDELITY_TOKEN.search(descr):
        return _FIDELITY_TOKEN.sub(clause, descr, count=1)
    return f"{descr}; {clause}"


def _block_line(
    tree: SeTree,
    node: SeBlock,
    relax_states: Mapping[str, dict[str, Any] | None] | None = None,
) -> str:
    # AUTHORED (parent-frame) value only — this is the byte-exact argument
    # ``set_pose`` round-trips (precis_se.ops.SeBlock.local_pose/local_rot
    # docstring). Printing the composed WORLD ``node.pose``/``node.rot``
    # here would be a copy-paste trap: a reader pastes the tree-view number
    # back into ``set_pose`` and the block moves a second time. See
    # ``_render_tree``'s header line for the frame legend, and
    # ``view='block'`` for the composed world placement when it differs.
    parts = [node.name]
    if node.template and node.array:
        parts.append(f"(array of {node.template} {_array_label(node.array)})")
    elif node.template:
        parts.append(f"(instance of {node.template})")
    env = effective_envelope(tree, node)
    if env:
        marker = f" (from {node.template})" if node.template else ""
        parts.append(f"env={_fmt_envelope(env)}{marker}")
    parts.append(f"pose={format_vector(node.local_pose, 'length')}")
    if any(node.local_rot):
        parts.append(f"rot={format_vector(node.local_rot, 'angle')}")
    dof = effective_dof(tree, node)
    if dof:
        marker = f" (from {node.template})" if node.template else ""
        parts.append(f"{_dof_marker(dof)}{marker}")
    n_ports = len(effective_ports(tree, node))
    if n_ports:
        parts.append(f"[{n_ports} port{'s' if n_ports != 1 else ''}]")
    if node.descr:
        lr = (
            (relax_states or {}).get(node.bound)
            if node.bound_kind == "structure" and node.bound
            else None
        )
        parts.append(f"— {_desc_with_relax(node.descr, lr)}")
    return "  ".join(parts)


def _sibling_order(tree: SeTree, names: list[str]) -> list[str]:
    """Order one sibling group along its connects, not the alphabet
    (gr334772: a linear chain printed anchor_a, anchor_b, azo, rod_a,
    rod_b and left the reader to re-derive the physical order from
    poses). Connects between two blocks of the group are edges; each
    connected component is walked from its lowest-pose end (a chain's
    degree-1 endpoint when it has one), neighbours by pose; components
    come out lowest-pose first; blocks with no connect in the group
    follow alphabetically. Alphabetical when nothing connects."""
    group = set(names)
    adj: dict[str, set[str]] = {n: set() for n in names}
    for c in tree.connects:
        if c.a_block in group and c.b_block in group and c.a_block != c.b_block:
            adj[c.a_block].add(c.b_block)
            adj[c.b_block].add(c.a_block)
    if not any(adj.values()):
        return sorted(names)

    def _pos(n: str) -> tuple[float, float, float, str]:
        x, y, z = tree.blocks[n].pose
        return (float(x), float(y), float(z), n)

    ordered: list[str] = []
    seen: set[str] = set()
    connected = sorted((n for n in names if adj[n]), key=_pos)
    for start in connected:
        if start in seen:
            continue
        component = {start}
        frontier = [start]
        while frontier:
            n = frontier.pop()
            for m in adj[n]:
                if m not in component:
                    component.add(m)
                    frontier.append(m)
        ends = [n for n in component if len(adj[n]) == 1]
        head = min(ends or component, key=_pos)
        stack = [head]
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            ordered.append(n)
            stack.extend(
                sorted((m for m in adj[n] if m not in seen), key=_pos, reverse=True)
            )
    ordered.extend(sorted(n for n in names if n not in seen))
    return ordered


def _render_tree(
    tree: SeTree,
    title: str,
    description: str,
    *,
    bound_summaries: Mapping[str, dict[str, Any]] | None = None,
    relax_states: Mapping[str, dict[str, Any] | None] | None = None,
) -> str:
    lines = [f"# se design '{title}'"]
    if description:
        lines.append(description)
    if not tree.blocks:
        lines.append("\n(no blocks yet — unfilled)")
        return "\n".join(lines)
    lines.append(
        "(pose/rot below are each block's AUTHORED value, in its parent's "
        "frame — root's parent is world; that is the value set_pose takes, "
        "and the trailing unit is the display unit (stored SI). "
        "view='block' also shows the composed world placement when it "
        "differs.)"
    )
    children: dict[str | None, list[str]] = {}
    for name, node in tree.blocks.items():
        children.setdefault(node.parent, []).append(name)
    reordered = False
    for parent, kids in children.items():
        ordered = _sibling_order(tree, kids)
        if ordered != sorted(kids):
            reordered = True
        children[parent] = ordered
    if reordered:
        lines.append(
            "(siblings listed in connect order — see view='ports' for each peer)"
        )

    # gr514241: a template (instance-named, or ``template: true`` on a
    # workspace block) is a library part — never a placed part, so it
    # leaves the part walk and is listed once, below. Its own
    # ``children`` entries stay keyed under its name: an instance still
    # expands the template's subtree under itself.
    templates = template_names(tree)

    def _walk(name: str, depth: int, path: tuple[str, ...]) -> None:
        node = tree.blocks[name]
        block_line = _block_line(tree, node, relax_states)
        if (
            bound_summaries is not None
            and node.bound_kind == "structure"
            and node.bound
        ):
            bound = bound_summaries.get(node.bound)
            if bound is not None:
                segments = []
                if bound.get("build") is not None:
                    segments.append(
                        se_atomic_validate.build_report_text(bound["build"])
                    )
                segments.append(
                    se_atomic_validate.validator_summary_text(bound.get("validator"))
                )
                block_line += " · " + " · ".join(segments)
        lines.append(f"{'  ' * depth}- {block_line}")
        # A node's subtree comes from up to two keys: blocks parented to
        # THIS node (``children`` under its own name — gr514243: a bolt
        # parented to an *instance* vanished when only the template key
        # was walked) and — for an instance/array — its template's name
        # (the template's subtree resolved here at read time, never
        # copied onto the instance row). ``path`` carries every expansion
        # source already on the walk — defense in depth against a cyclic
        # parent/instance chain that reached storage despite
        # ops._find_instance_cycle (hand-corrupted data): render must
        # never infinite-recurse regardless of what's stored.
        sources = (node.template, name) if node.template else (name,)
        for source in sources:
            if source in path:
                lines.append(
                    f"{'  ' * (depth + 1)}⚠ instance cycle: "
                    f"{' → '.join((*path, source))} — not expanding further"
                )
                continue
            for child in children.get(source, []):
                if child not in templates:
                    _walk(child, depth + 1, (*path, source))

    lines.append("")
    for root in children.get(None, []):
        if root not in templates:
            _walk(root, 0, ())
    if templates:
        instanced_by: dict[str, list[str]] = {t: [] for t in templates}
        for n in tree.blocks.values():
            if n.template is not None and n.template in instanced_by:
                instanced_by[n.template].append(n.name)
        lines.append("")
        lines.append("templates (library parts — instanced, never placed themselves):")

        def _walk_template_kids(parent: str, depth: int, path: tuple[str, ...]) -> None:
            # The template's own subtree is the library part's internal
            # shape — render it nested here too, so a template nothing
            # instances yet still shows what it is made of. Templates
            # inside it (instanced subtrees) get their own row.
            if parent in path:
                return
            for child in children.get(parent, []):
                if child in templates:
                    continue
                cnode = tree.blocks[child]
                lines.append(
                    f"{'  ' * depth}- {_block_line(tree, cnode, relax_states)}"
                )
                _walk_template_kids(child, depth + 1, (*path, parent))

        for tname in sorted(templates):
            tnode = tree.blocks[tname]
            tparts = [tname]
            tenv = effective_envelope(tree, tnode)
            if tenv:
                tparts.append(f"env={_fmt_envelope(tenv)}")
            tn_ports = len(effective_ports(tree, tnode))
            if tn_ports:
                tparts.append(f"[{tn_ports} port{'s' if tn_ports != 1 else ''}]")
            users = sorted(instanced_by[tname])
            if users:
                tparts.append("instanced by: " + ", ".join(users))
            if tnode.descr:
                tparts.append(f"— {_desc_with_relax(tnode.descr, None)}")
            lines.append(f"- {'  '.join(tparts)}")
            _walk_template_kids(tname, 1, ())
    return "\n".join(lines)


def _fmt_leak_thresh(th: Any) -> str:
    if isinstance(th, list | tuple) and len(th) == 2:
        return f"{th[0]:g} Å / {th[1]:g}°"
    return "?"


def _withheld_edge_store(withheld: list[Any]) -> Any:
    """The measured-row gate's withheld edge rows as a lookup store."""
    from hexfold.catalogue import MemoryStore

    mem = MemoryStore()
    for r in withheld:
        mem.put(r)
    return mem


def _catalogue_join_lines(
    name: str,
    struct: str,
    rec: dict[str, Any],
    withheld_store: Any,
) -> list[str]:
    """One join block's resolution section, from its (stored or dry-run)
    ``generated`` record — shared by ``view='catalogue'`` and the join dry
    run so the two cannot drift."""
    from hexfold.catalogue import resolve_edge

    lines: list[str] = []
    seam: dict[str, Any] = rec["seam"] if isinstance(rec.get("seam"), dict) else {}
    parts: list[Any] = rec["parts"] if isinstance(rec.get("parts"), list) else []
    lines.extend(
        [
            "",
            f"## block '{name}' (join, rung={seam.get('rung', rec.get('relaxer', '?'))})",
            f"structure: {struct}",
        ]
    )
    types: dict[str, Any] = seam["types"] if isinstance(seam.get("types"), dict) else {}
    radii: dict[str, Any] = (
        seam["radius"] if isinstance(seam.get("radius"), dict) else {}
    )
    radius_src: dict[str, Any] = (
        seam["radius_source"] if isinstance(seam.get("radius_source"), dict) else {}
    )
    cat_rec: dict[str, Any] = (
        seam["catalogue"] if isinstance(seam.get("catalogue"), dict) else {}
    )
    for i, side in enumerate(("a", "b")):
        part: dict[str, Any] = (
            parts[i] if i < len(parts) and isinstance(parts[i], dict) else {}
        )
        rim = types.get(side)
        rim_txt = (
            f"rim {rim[0]}{rim[1]}"
            if isinstance(rim, list) and len(rim) == 2
            else "mixed rim"
        )
        lines.append(
            f"- {side}: {part.get('block', '?')}.{part.get('port', '?')}  {rim_txt}"
        )
        side_rec = cat_rec.get(side)
        if not isinstance(side_rec, dict):
            lines.append(
                f"    resolution label not recorded (pre-2026-10-09 join); "
                f"radius in force {radii.get(side, '?')} "
                f"({radius_src.get(side, '?')})"
            )
            continue
        row = side_rec.get("row")
        if not side_rec.get("consulted"):
            lines.append("    catalogue not consulted (mixed rim or no catalogue)")
        elif isinstance(row, dict):
            lines.append(
                f"    consulted: {side_rec.get('label')} — key "
                f"{str(row.get('key_hash', ''))[:12]} source={row.get('source')} "
                f"radius {row.get('seam_radius')} leak "
                f"{_fmt_leak_thresh(row.get('leak_thresh'))}"
            )
        else:
            lines.append(f"    consulted: {side_rec.get('label')} — no row matched")
        lines.append(
            f"    in force: radius {radii.get(side, '?')} "
            f"({side_rec.get('radius_source')}); leak "
            f"{_fmt_leak_thresh(side_rec.get('thresh'))} "
            f"({side_rec.get('thresh_source')})"
        )
        if side_rec.get("consulted") and isinstance(rim, list) and len(rim) == 2:
            sigma_txt = side_rec.get("sigma")
            w_row, w_label = resolve_edge(
                withheld_store,
                str(rim[0]),
                int(rim[1]),
                str(seam.get("rung", "stick")),
                None,
                sigma=float(sigma_txt) if sigma_txt else None,
            )
            if w_row is None:
                lines.append("    withheld: none for this environment")
            else:
                lines.append(
                    f"    withheld: {w_label} — key {w_row.key.hash()[:12]} "
                    f"radius {w_row.seam_radius} leak "
                    f"{_fmt_leak_thresh(w_row.leak_thresh)} (measured-row gate)"
                )
    return lines


#: WARN codes whose finding rows ``view='block'`` folds into one
#: count+worst+where aggregate — the full row list stays in
#: ``view='report'`` (gr503025: ``geom.angle.dev`` fires per (ring,
#: vertex), so each shared k3 seam junction lists twice and a six-seam
#: record floods the block view).
_AGGREGATE_WARN_CODES = frozenset({"geom.angle.dev"})


def _aggregate_warn_row(code: str, fs: list[dict[str, Any]]) -> dict[str, str]:
    """One table row folding ``code``'s stored findings: ``where`` is the
    distinct locations (numeric sort when they are), the message carries
    the count and the worst offender — max |angle_deg − ideal_deg| from
    the finding ``data`` when present, else the first stored row (the
    checker's own emission order is worst-first)."""
    wheres = list(dict.fromkeys(str(f.get("where") or "—") for f in fs))
    try:
        wheres = sorted(wheres, key=int)
    except ValueError:
        pass

    def deviation(f: dict[str, Any]) -> float | None:
        data = f.get("data")
        if not isinstance(data, dict):
            return None
        try:
            return abs(float(data["angle_deg"]) - float(data["ideal_deg"]))
        except (KeyError, TypeError, ValueError):
            return None

    devs = [(d, f) for f in fs if (d := deviation(f)) is not None]
    worst = max(devs, key=lambda t: t[0])[1] if devs else fs[0]
    return {
        "severity": str(fs[0].get("severity", "")),
        "code": code,
        "where": ", ".join(wheres),
        "message": f"×{len(fs)} — worst: {worst.get('message', '')}; "
        "full list in view='report'",
        "span": "—",
    }


def _stored_report_lines(rec: dict[str, Any], *, aggregate: bool = False) -> list[str]:
    """Shared table for stored build reports; never recomputes findings.
    ``aggregate`` folds :data:`_AGGREGATE_WARN_CODES` WARN rows into one
    count+worst+where row each — the ``view='block'`` read; ``view='report'``
    and the join dry run keep every row."""
    lines: list[str] = []
    report = rec.get("report") if isinstance(rec.get("report"), dict) else None
    findings = report.get("findings") if report is not None else None
    if report is not None and isinstance(findings, list) and findings:
        lines.append("")
        lines.append(
            f"report: {'ok' if report.get('ok') else 'NOT ok'} — "
            f"{len(findings)} finding(s)"
        )
        folded: dict[str, list[dict[str, Any]]] = {}
        if aggregate:
            folded = {
                code: [
                    f
                    for f in findings
                    if isinstance(f, dict)
                    and str(f.get("severity", "")).upper() == "WARN"
                    and str(f.get("code", "")) == code
                ]
                for code in _AGGREGATE_WARN_CODES
            }
            folded = {code: fs for code, fs in folded.items() if fs}
        rows = []
        emitted: set[str] = set()
        for f in findings:
            if not isinstance(f, dict):
                continue
            code = str(f.get("code", ""))
            if code in folded and str(f.get("severity", "")).upper() == "WARN":
                if code not in emitted:
                    emitted.add(code)
                    rows.append(_aggregate_warn_row(code, folded[code]))
                continue
            span = f.get("span")
            rows.append(
                {
                    "severity": str(f.get("severity", "")),
                    "code": code,
                    "where": str(f.get("where") or "—"),
                    "message": str(f.get("message", "")),
                    "span": f"{span[0]}:{span[1]}"
                    if isinstance(span, list) and len(span) == 2
                    else "—",
                }
            )
        lines.append(
            render_agent_table(
                rows, schema=["severity", "code", "where", "message", "span"]
            )
        )
    elif report is not None and isinstance(findings, list):
        lines.append("")
        lines.append(f"report: {'ok' if report.get('ok') else 'NOT ok'} — no findings")
    else:
        lines.append("Stored findings unavailable: missing or malformed findings list.")
    return lines


def _mode_line(tree: SeTree, node: SeBlock) -> str:
    """The block's manufacturing mode, with the honesty marker: a family
    whose implementer hasn't shipped reads as *intent*, never as a checked
    plan (:mod:`precis_se.modes`). An instance shows its template's — LOCAL
    or cross-design (:func:`~precis_se.ops.resolve_template`)."""
    owner = resolve_template(tree, node.template) if node.template else node
    mode = getattr(owner, "mode", None)
    if not mode:
        return "mode: — (unassigned)"
    via = f" (from {node.template})" if node.template else ""
    family = se_modes.family_of(mode)
    if family is None:
        return f"mode: {mode}{via}  ⚠ unknown family — set_mode to repair"
    if not family.implemented:
        return f"mode: {mode}{via}  (recorded intent — no implementer yet)"
    return f"mode: {mode}{via}  — {family.summary}"


def _binding_line(tree: SeTree, node: SeBlock) -> str:
    """The block's L3 realization binding — what its solid actually *is*
    (a cad/nm design, or a bought component/part). An instance shows its
    template's — LOCAL or cross-design
    (:func:`~precis_se.ops.resolve_template`)."""
    owner = resolve_template(tree, node.template) if node.template else node
    bound_kind = getattr(owner, "bound_kind", None)
    bound = getattr(owner, "bound", None)
    if owner is None or not bound_kind or not bound:
        return "realization: — (envelope only)"
    via = f" (from {node.template})" if node.template else ""
    return f"realization: {bound_kind}:{bound}{via}"


def _render_ports(tree: SeTree) -> str:
    """``view='ports'`` — every block's live ports; an instance's/array's
    row resolves from its template (:func:`effective_ports`), marked. The
    ``peer`` column is the other end of every connect on that port
    (gr334772: reconstructing a chain used to cost one view='block' call
    per block)."""
    by_block = {
        name: effective_ports(tree, tree.blocks[name]) for name in sorted(tree.blocks)
    }
    peers: dict[tuple[str, str], list[str]] = {}
    for c in tree.connects:
        peers.setdefault((c.a_block, c.a_port), []).append(f"{c.b_block}.{c.b_port}")
        peers.setdefault((c.b_block, c.b_port), []).append(f"{c.a_block}.{c.a_port}")
    # One design-wide decision, not one per block: a table whose rows had
    # different column sets would be unreadable (and the JSON backend
    # ignores ``schema``, so a stray key would simply appear).
    atomic = _shows_atomic_ports(
        p for ports in by_block.values() for p in ports.values()
    )
    posed = _shows_port_poses(p for ports in by_block.values() for p in ports.values())
    extra = (
        *(_POSE_PORT_SCHEMA if posed else ()),
        *(_ATOMIC_PORT_SCHEMA if atomic else ()),
    )
    rows = []
    for name, ports in by_block.items():
        node = tree.blocks[name]
        block_label = f"{name} (via {node.template})" if node.template else name
        for p in ports.values():
            rows.append(
                {
                    "block": block_label,
                    **_port_cells(p, atomic=atomic, posed=posed),
                    "peer": ", ".join(sorted(peers.get((name, p.name), []))) or "—",
                }
            )
    if not rows:
        return "# se ports\n\n(no ports declared yet)"
    return f"# {len(rows)} port(s)\n" + render_agent_table(
        rows,
        schema=["block", "port", "peer", "roles", "direction", "annotations", *extra],
    )


def _render_connects(tree: SeTree) -> str:
    """``view='connects'`` — the whole-design connects/joints table
    (gr514236): every connect, one row, ``a.port`` ↔ ``b.port`` with its
    ``joint``/``kind``/``objectives`` — the columns ``view='block'``
    shows per block, in a stable order (``tree.connects`` is an
    unordered list)."""
    if not tree.connects:
        return "# se connects\n\n(no connects declared yet)"
    # The atomic ``kind`` column appears only when an edge carries one —
    # the same mode-scoped rule as view='block''s table.
    kind_schema = ["kind"] if any(c.kind for c in tree.connects) else []
    rows = [
        {
            "a": f"{c.a_block}.{c.a_port}",
            "b": f"{c.b_block}.{c.b_port}",
            "joint": json.dumps(c.joint) if c.joint else "—",
            "objectives": json.dumps(c.objectives) if c.objectives else "—",
            **({"kind": c.kind or "—"} if kind_schema else {}),
        }
        for c in sorted(
            tree.connects,
            key=lambda c: (c.a_block, c.a_port, c.b_block, c.b_port),
        )
    ]
    return f"# {len(rows)} connect(s)\n" + render_agent_table(
        rows, schema=["a", "b", "joint", *kind_schema, "objectives"]
    )


def _render_topology(tree: SeTree) -> str:
    """``view='topology'`` — the atomic mode's L2 statements in one table:
    every live threading pair, plus every block's declared dof. Pure over
    ``tree`` (no store access — unlike ``validate``/``clearance``, a
    topology fact never depends on hydrated structure/cad data)."""
    lines = ["# se topology (L2: threading, declared dof, strand domains)", ""]
    lines.append("## threading")
    if tree.threading:
        lines.append(
            render_agent_table(
                [
                    {"a": t.a, "b": t.b, "relation": f"{t.a} threaded through {t.b}"}
                    for t in tree.threading
                ],
                schema=["a", "b", "relation"],
            )
        )
    else:
        lines.append("(none)")
    lines.append("")
    lines.append("## dof")
    dof_rows = []
    for name in sorted(tree.blocks):
        node = tree.blocks[name]
        dof = effective_dof(tree, node)
        if not dof:
            continue
        via = f" (via {node.template})" if node.template else ""
        dof_rows.append(
            {
                "block": f"{name}{via}",
                "kind": dof.get("kind", "—"),
                "axis_ports": ", ".join(dof.get("axis_ports") or []),
            }
        )
    if dof_rows:
        lines.append(
            render_agent_table(dof_rows, schema=["block", "kind", "axis_ports"])
        )
    else:
        lines.append("(none)")
    # The nucleic-acid domain's route rows share this table in the store
    # (``se_topology`` ``kind='domain'``, migration 0015), so they share the
    # view: one place to read every L2 topology fact. The derived pairing
    # and the geometry live in ``view='chain'``, not here.
    lines.append("")
    lines.append("## domains (strand routes — se_topology kind='domain')")
    domain_rows = [
        {
            "strand": d.strand,
            "ord": str(d.ord),
            "helix": d.helix,
            "offsets": f"[{d.start}:{d.end})",
            "dir": "forward" if d.forward else "reverse",
            "loop_before": "—"
            if d.loop_before_nt is None
            else f"{d.loop_before_nt} nt",
            "geometry": d.geometry or "—",
        }
        for d in sorted(tree.domains, key=lambda d: (d.strand, d.ord))
    ]
    if domain_rows:
        lines.append(
            render_agent_table(
                domain_rows,
                schema=[
                    "strand",
                    "ord",
                    "helix",
                    "offsets",
                    "dir",
                    "loop_before",
                    "geometry",
                ],
            )
        )
    else:
        lines.append("(none)")
    return "\n".join(lines)


def _segment_cell(ranges: list[tuple[int, int]], *, laid_out: bool) -> str:
    """``view='chain'``'s ``segments`` cell for one helix.

    Reports the **unit counts of the ranges themselves**, never the
    ``max_seg_len`` they were cut with: a 4-unit helix on the honeycomb has
    one segment of 4 units, and printing the 21-unit cap there reads as a
    claim about the helix (the slice-1 dogfood's complaint). A trailing
    short segment makes the
    spans non-uniform, so the cap is shown as a bound (``≤``) rather than a
    figure. ``laid_out=False`` says outright that these are the segments
    ``layout_chain`` *would* cut, because no child exists yet."""
    if not ranges:
        return "—" if laid_out else "not laid out (no units)"
    spans = {end - start + 1 for start, end in ranges}
    size = f"{spans.pop()}" if len(spans) == 1 else f"≤{max(spans)}"
    body = f"{len(ranges)} × {size} units"
    return body if laid_out else f"not laid out (would be {body})"


def _twist_cell(geom: Any) -> str:
    """A lattice helix's real-twist residual and its register edits
    (:func:`precis_se.chain.layout.twist_residual`); ``—`` for a free path."""
    if geom.lattice is None:
        return "—"
    edits = (
        f"+{geom.insertions}/-{geom.deletions} · "
        if (geom.insertions or geom.deletions)
        else ""
    )
    residual = math.degrees(se_chain_layout.twist_residual(geom))
    return f"{edits}{residual:+.1f}°"


def _render_chain(tree: SeTree) -> str:
    """``view='chain'`` — the nucleic-acid domain's one readout
    (:mod:`precis_se.chain`): every helix with its motif, run
    length, turns, segment tiling and occupancy; every strand with its
    route; and the derived pairing summary.

    Pure over ``tree`` like ``view='topology'`` — a chain fact is a
    function of the declaration and the kernel arithmetic, never of
    hydrated store data. Occupancy is DERIVED here, not stored
    (:func:`precis_se.chain.pairing.derive_pairing`), so the table can
    never disagree with what DRC checks.
    """
    lines = ["# se chain (nucleic acids: helices, strands, derived pairing)", ""]
    pairing = derive_pairing(tree)
    indels = helix_indels(tree)
    tables = group_domains(list(tree.domains))
    helix_rows: list[dict[str, Any]] = []
    geoms: dict[str, Any] = {}
    for name in sorted(tree.blocks):
        node = tree.blocks[name]
        if chain_role(node) != HELIX_ROLE:
            continue
        try:
            geom = se_chain_layout.helix_geometry(node)
        except (ChainError, KeyError, ValueError) as exc:
            helix_rows.append(
                {
                    "helix": name,
                    "motif": f"malformed — {exc}",
                    "n": "—",
                    "turns": "—",
                    "site": "—",
                    "segments": "—",
                    "occupancy": "—",
                    "twist": "—",
                }
            )
            continue
        geoms[name] = geom
        per = se_chain_layout.units_per_segment(geom)
        stored = sorted(
            (
                (child.chain or {})
                for child in tree.blocks.values()
                if chain_role(child) == SEGMENT_ROLE
                and (child.chain or {}).get("helix") == name
            ),
            key=lambda rec: int(rec.get("ord", 0)),
        )
        # The stored children, when there are any — NOT a recomputed tiling.
        # This column is a claim about the tree, and a `max_seg_len` that has
        # changed since `layout_chain` ran would make the two disagree.
        ranges = (
            [(int(rec["start"]), int(rec["end"])) for rec in stored]
            if stored
            else se_chain_layout.segment_ranges(geom.n_units, per)
        )
        segments = _segment_cell(ranges, laid_out=bool(stored))
        counts = {PAIRED: 0, SINGLE: 0, PARALLEL: 0, CROWDED: 0, UNPAIRED: 0}
        for offset in range(geom.n_units):
            occ = pairing.at(name, offset)
            if occ is not None:
                counts[occ.status] += 1
        # A deleted offset holds no base: it is not free for a strand either.
        n_deleted = len(pairing.indels[name].deletions) if name in pairing.indels else 0
        free = geom.n_units - sum(counts.values()) - n_deleted
        occupancy = f"{counts[PAIRED]} paired · {counts[SINGLE]} single · {free} free"
        if n_deleted:
            occupancy += f" · {n_deleted} deleted"
        if counts[UNPAIRED]:
            occupancy += f" · {counts[UNPAIRED]} unpaired"
        if counts[PARALLEL] or counts[CROWDED]:
            occupancy += f" · {counts[PARALLEL] + counts[CROWDED]} CONFLICT"
        lattice_site = ((node.chain or {}).get("path") or {}).get("lattice") or {}
        site = (
            f"{geom.lattice} ({lattice_site.get('row')},{lattice_site.get('col')})"
            if geom.lattice and lattice_site
            else (geom.lattice or "free path")
        )
        helix_rows.append(
            {
                "helix": name,
                "motif": f"{geom.motif.name} ({geom.nucleic})",
                "n": str(geom.n_units),
                "turns": f"{geom.n_units * geom.motif.twist / (2.0 * math.pi):.2f}",
                "site": site,
                "segments": segments,
                "occupancy": occupancy,
                "twist": _twist_cell(geom),
            }
        )
    lines.append("## helices")
    lines.append(
        render_agent_table(
            helix_rows,
            schema=[
                "helix",
                "motif",
                "n",
                "turns",
                "site",
                "segments",
                "occupancy",
                "twist",
            ],
        )
        if helix_rows
        else "(none)"
    )
    strand_rows: list[dict[str, Any]] = []
    for name in sorted(tree.blocks):
        node = tree.blocks[name]
        if chain_role(node) != STRAND_ROLE:
            continue
        route = tables.by_strand.get(name, [])
        record = node.chain or {}
        sequence = record.get("sequence")
        loops = [d.loop_before_nt or 0 for d in route[1:]]
        strand_rows.append(
            {
                "strand": name,
                "nucleic": str(record.get("nucleic") or "DNA"),
                "route_nt": str(strand_length_nt(route, indels)),
                "sequence": f"{len(sequence)} nt" if sequence else "(none)",
                "domains": ", ".join(
                    f"#{d.ord} {d.helix}[{d.start}:{d.end}]{'→' if d.forward else '←'}"
                    for d in route
                )
                or "(none)",
                "loops": ", ".join(f"{n} nt" for n in loops) or "(none)",
            }
        )
    lines.append("")
    lines.append("## strands")
    lines.append(
        render_agent_table(
            strand_rows,
            schema=["strand", "nucleic", "route_nt", "sequence", "domains", "loops"],
        )
        if strand_rows
        else "(none)"
    )
    lines.append("")
    lines.append("## derived pairing (co-occupancy of a helix offset, never declared)")
    if pairing.offsets:
        runs = pairing.single_runs()
        unpaired = f" · {len(pairing.unpaired)} unpaired" if pairing.unpaired else ""
        lines.append(
            f"{len(pairing.pairs)} paired offset(s){unpaired} · "
            f"{len(pairing.singles)} "
            f"single-stranded in {len(runs)} run(s) · {len(pairing.conflicts)} "
            "conflict(s)"
        )
        # The letters, read: an agent (or Reto in the viewer) asking "do
        # these base pairs in fact match" gets a number, not a render. An
        # undeclared pair is judged strict Watson–Crick, a declared one by
        # its family's curated table — the same two verdicts the drc's
        # chain_pairing_mismatch / chain_pairing_geometry rows carry.
        tally = {"complementary": 0, "mismatched": 0, "unverifiable": 0}
        for occ in pairing.pairs:
            a, b = occ.occupants[0].letter, occ.occupants[1].letter
            verdict: bool | None
            if occ.geometry is None:
                verdict = watson_crick(occ)
            elif (
                not a
                or not b
                or se_nucleic.canonical_base(a) is None
                or se_nucleic.canonical_base(b) is None
            ):
                verdict = None
            else:
                verdict = se_nucleic.pair_allowed(occ.geometry, a, b)
            if verdict is None:
                tally["unverifiable"] += 1
            elif verdict:
                tally["complementary"] += 1
            else:
                tally["mismatched"] += 1
        lines.append(
            f"letters: {tally['complementary']} complementary (Watson–Crick, or "
            f"the declared family's table) · {tally['mismatched']} MISMATCHED · "
            f"{tally['unverifiable']} unverifiable (unsequenced or N)"
        )
        lines.append("")
        lines.append(
            render_agent_table(
                [
                    {
                        "span": f"{helix}[{first}:{last + 1}]",
                        "nt": str(pairing.run_nt(helix, first, last)),
                        "contour": format_quantity(
                            pairing.run_nt(helix, first, last)
                            * se_nucleic.SS_CONTOUR_PER_NT_M,
                            "length",
                        ),
                    }
                    for helix, first, last in runs
                ],
                schema=["span", "nt", "contour"],
            )
            if runs
            else (
                "(no single-stranded runs — every occupied offset is paired "
                "or marked unpaired)"
                if pairing.unpaired
                else "(every occupied offset is paired)"
            )
        )
    else:
        lines.append("(no domains — a helix with no strand on it is unoccupied)")
    return "\n".join(lines)


def _fmt_num(v: Any) -> str:
    """``:g`` when the value is a number; ``repr`` otherwise — a
    hand-corrupted stored relation must render legibly (and be flagged by
    DRC), never crash the read path."""
    try:
        return f"{float(v):g}"
    except (TypeError, ValueError):
        return repr(v)


def _fmt_len(v: float) -> str:
    """A metre value through the shared neat formatter — ``15 mm``, ``2.3
    nm`` — instead of a bare metre float, so an agent thinking in any
    non-metre unit sees its magnitude in a scale-appropriate unit rather
    than counting zeros."""
    return format_quantity(v, "length")


def _fmt_rel_quantity(v: Any, unit: str) -> str:
    """A relation's ``offset``/``tol`` through the unit formatter when it
    is a number; ``repr`` otherwise (a hand-corrupted stored relation must
    render legibly and be flagged by DRC, never crash the view)."""
    try:
        return _fmt_in_unit(float(v), unit)
    except (TypeError, ValueError):
        return repr(v)


def _fmt_in_unit(v: float | None, unit: str) -> str:
    """``_fmt_len``'s neat-formatter gloss for metre measures; a bare
    ``:g`` + unit word for the rest of the closed registry."""
    if v is None:
        return "—"
    if unit == "m":
        return _fmt_len(v)
    return f"{v:g} {unit}".rstrip()


def _fmt_band(m: Any) -> str:
    """The declared acceptable band, one-sided ends included — the
    declarative set a point ``value`` (if any) was chosen from."""
    if m.min_value is None and m.max_value is None:
        return "—"
    if m.max_value is None:
        return f"≥ {_fmt_in_unit(m.min_value, m.unit)}"
    if m.min_value is None:
        return f"≤ {_fmt_in_unit(m.max_value, m.unit)}"
    return f"[{_fmt_in_unit(m.min_value, m.unit)}, {_fmt_in_unit(m.max_value, m.unit)}]"


def _measure_row(m: Any, tree: Any = None) -> dict[str, str]:
    rel = "—"
    if m.relation is not None:
        if m.relation.get("source"):
            scale = m.relation.get("scale", 1)
            scale_part = "" if scale == 1 else f"{_fmt_num(scale)} × "
            # offset/tol are in the measure's unit: humanize them like the
            # value/band/derived cells beside them, so ``± 50 pm`` reads
            # next to ``2.46 nm`` and a mistyped exponent shows
            # (gr454488 residual 6). A corrupt stored number still
            # renders (repr) rather than crashing the read path.
            rel = (
                f"= {scale_part}{m.relation['source']} "
                f"+ {_fmt_rel_quantity(m.relation.get('offset', 0), m.unit)} "
                f"± {_fmt_rel_quantity(m.relation.get('tol', 0), m.unit)}"
            )
        if m.relation.get("feature"):
            rel = (
                f"feature {m.relation['feature']}"
                if rel == "—"
                else rel + f" · feature {m.relation['feature']}"
            )
    row = {
        # The measurand rides in the name cell only when there is one, so
        # a legacy measure's row stays byte-identical.
        "measure": f"{m.block}.{m.name}"
        + (f" [{measurand_name(m)}]" if getattr(m, "measurand", None) else ""),
        "value": _fmt_in_unit(m.value, m.unit),
        "band": _fmt_band(m),
        "relation": rel,
        "strength": m.strength,
        "origin": m.origin,
        "reason": m.reason or "—",
        "datum": m.datum or "frame",
        "derived": "—",
    }
    is_feature_measure = bool(
        (m.relation or {}).get("feature") or (m.datum and m.datum != "frame")
    )
    if tree is not None and is_feature_measure:
        # The geometric number beside the declared one — evaluation is
        # cheap (envelope ray exits, no field solve) and stateless. Only a
        # measure that names a feature (or a non-frame datum) is a
        # geometric measurement; a plain anchor or a source-related
        # measure has nothing to derive, and evaluating it just appended
        # "no 'feature' selector … nothing to measure" to every row
        # (dogfood 2026-09-27).
        try:
            mv = se_datums.evaluate_measure(tree, m)
        except (se_datums.MeasureError, cad_dsl.DslError):
            mv = None
        if mv is not None:
            if mv.value is not None:
                row["derived"] = _fmt_in_unit(mv.value, m.unit)
                if mv.datum_resolved:
                    row["datum"] = f"{m.datum or 'frame'} → {mv.datum_resolved}"
            if mv.notes:
                row["reason"] = "; ".join(
                    part for part in [m.reason or "", *mv.notes] if part
                )
    return row


def _stackup_rows(results: list[Any]) -> list[dict[str, str]]:
    rows = []
    for r in results:
        if r.derived is not None:
            derived = (
                f"{_fmt_in_unit(r.derived, r.unit)} "
                f"± {_fmt_in_unit(r.tol_accum, r.unit)}"
            )
        elif r.derived_min is not None:
            derived = (
                f"[{_fmt_in_unit(r.derived_min, r.unit)}, "
                f"{_fmt_in_unit(r.derived_max, r.unit)}] "
                f"± {_fmt_in_unit(r.tol_accum, r.unit)}"
            )
        else:
            derived = "—"
        rows.append(
            {
                "measure": r.measure,
                "declared": _fmt_in_unit(r.declared, r.unit),
                "derived": derived,
                "chain": " → ".join(r.chain),
                "status": r.problem or "ok",
            }
        )
    return rows


def _render_measures(tree: SeTree) -> str:
    """``view='measures'`` — every measure (its own unit; metres default)
    with its declared band and tolerance relation, then the stack-up
    evaluation (:func:`precis_se.measures.stackup`): each related
    measure's derived value (or band, from an interval anchor) ±
    accumulated worst-case tolerance, with unresolved/cyclic/mismatching
    chains named in the status column (DRC turns those into findings)."""
    if not tree.measures:
        return (
            "# se measures  (units: metres unless a measure declares "
            "count | ratio | deg)\n\n(no measures declared yet)\n\n"
            'Next: create {"path": "se/edit", "id": "<id>", "ops": [{"op": "add_measure", "block": "wheel", "name": "bore_d", "relation": {"source": "hub.od_d", "offset": 0.0002, "tol": 5e-05}, "strength": "hard"}]}'
        )
    lines = [f"# {len(tree.measures)} measure(s)  (units: metres unless noted)"]
    lines.append(
        render_agent_table(
            [_measure_row(m, tree) for m in tree.measures],
            schema=[
                "measure",
                "value",
                "band",
                "relation",
                "datum",
                "derived",
                "strength",
                "origin",
                "reason",
            ],
        )
    )
    results = se_stackup(tree.measures)
    lines.append("")
    if results:
        lines.append("## stack-up (worst-case linear: Σ|tol| along the chain)")
        lines.append(
            render_agent_table(
                _stackup_rows(results),
                schema=["measure", "declared", "derived", "chain", "status"],
            )
        )
    else:
        lines.append("## stack-up\n(no relations declared — nothing to evaluate)")
    return "\n".join(lines)


def _render_datums(tree: SeTree) -> str:
    """``view='datums'`` — per block: the deterministic datum ranking
    (:func:`precis_se.datums.rank_datums`) with reasons, and which
    measures hang off each datum (declared selector, or ``frame`` when
    the column is NULL — the pose-frame default)."""
    lines = [
        "# se datums  (a datum is a feature of the block, never an "
        "optimiser DOF; NULL datum = pose frame)"
    ]
    if not tree.blocks:
        lines.append("\n(no blocks)")
        return "\n".join(lines)
    for name, node in tree.blocks.items():
        ranked = se_datums.rank_datums(tree, node)
        lines.append(f"\n## {name}")
        # A measure hangs off the datum its selector RESOLVES to — a
        # predicate (`face:largest`, `face:normal=+z`) never string-equals
        # a ranked row's concrete identity, so match on the resolution.
        # Declared text matches directly; else the resolution, in the
        # ranked rows' identity form (`face:<instance>.<tag>`).
        # Unresolvable declared selectors still hang by text (a port
        # without a direction is ranked but not measurable).
        hangs_on: dict[str, set[str]] = {}
        for m in tree.measures:
            if m.block != name:
                continue
            declared = m.datum or "frame"
            ids = {declared}
            try:
                res = se_datums.resolve(tree, node, declared)
            except se_datums.MeasureError:
                res = None
            if res is not None and res.resolved is not None:
                ids.add(f"face:{res.resolved}" if res.kind == "face" else res.resolved)
            hangs_on[m.name] = ids
        rows = []
        for i, r in enumerate(ranked, 1):
            hanging = sorted(
                f"{m.name} (default)"
                if not m.datum
                else f"{m.name} (declared)"
                if m.datum == r.datum
                else f"{m.name} (declared {m.datum})"
                for m in tree.measures
                if m.block == name and r.datum in hangs_on.get(m.name, ())
            )
            rows.append(
                {
                    "rank": str(i),
                    "datum": r.datum,
                    "score": "—" if math.isinf(r.score) else f"{r.score:.4g}",
                    "reason": r.reason,
                    "measures": ", ".join(hanging) if hanging else "—",
                }
            )
        lines.append(
            render_agent_table(
                rows, schema=["rank", "datum", "score", "reason", "measures"]
            )
        )
    return "\n".join(lines)


def _region_measure_line(m: Any, tree: SeTree | None = None) -> str:
    """One region measure as one line: measurand, unit, band/value,
    strength, and whether anything computes it (slice B's computers) — and
    a pinned ``atoms:``/``sites:`` region that has gone stale. A count on
    an ``mcone:`` region reads its wall atoms inside the cone."""
    from precis_se.properties.computers import cone_atom_count

    if m.measurand is not None:
        what = f"measurand {measurand_name(m)} (tn{m.measurand_ref})"
    else:
        legacy = LEGACY_MEASURANDS.get(m.unit)
        what = f"unit {m.unit}" + (f" (≙ measurand {legacy})" if legacy else "")
    parts = [f"{m.block}.{m.name}", what]
    if m.measurand is not None:
        parts.append(f"unit {m.unit or '(categorical)'}")
    parts.append(f"band {_fmt_band(m)}")
    if m.value is not None:
        parts.append(f"value {_fmt_in_unit(m.value, m.unit)}")
    parts.append(m.strength)
    if not is_checked(m.measurand):
        parts.append("realised: — (no computer — measurand_unchecked)")
    elif m.measurand is not None and m.measurand in COMPUTERS and tree is not None:
        computer = COMPUTERS[m.measurand]
        try:
            realised = computer(tree, m)
        except Exception as exc:  # a read-time check never crashes the read
            realised = None
            parts.append(f"realised: — ({type(exc).__name__}: {exc})")
        else:
            if realised is None:
                reason = getattr(computer, "reason", None) or "no value"
                parts.append(f"realised: — ({reason})")
            else:
                parts.append(f"realised: {_fmt_in_unit(realised, m.unit)}")
    elif tree is not None and (cone := cone_atom_count(tree, m)) is not None:
        count, reason = cone
        parts.append(
            f"realised: {count:g} wall atom(s) in cone"
            if count is not None
            else f"realised: — ({reason or 'no value'})"
        )
    else:
        parts.append("realised: —")
    if tree is not None and se_datums.stale_pin_note(tree, m) is not None:
        parts.append(f"pin {m.datum_pin} STALE (region_pin_stale)")
    return "  - " + " · ".join(parts)


def _render_pockets(tree: SeTree) -> str:
    """``view='pockets'`` — every pocket (:mod:`precis_se.pockets`), one
    H2 per pocket so the pager breaks between pockets, then one line per
    region and one per region measure (membership derived from each
    measure's ``datum``). No pockets is an empty list, never an error."""
    found = [
        (name, pocket)
        for name in sorted(tree.blocks)
        for pocket in tree.blocks[name].pockets.values()
    ]
    lines = [
        f"# se pockets — {len(found)} pocket(s)  (a region's measures are "
        "the measures whose datum names its selector)"
    ]
    if not found:
        lines.append(
            "\n(no pockets declared)\n\n"
            'Next: create {"path": "se/edit", "id": "<id>", "ops": [{"op": "add_pocket", "block": "cavity", "name": "site", "regions": [{"selector": "patch:cavity.top@0,0+1e-9x1e-9", "measures": [{"name": "q_top", "measurand": "surface charge density", "min": -1.0, "max": -0.5, "strength": "hard"}]}]}]}'
        )
        return "\n".join(lines)
    for block, pocket in found:
        lines.append(f"\n## {block}.{pocket.name}")
        lines.append(
            f"shape: {pocket.shape or '— (unshaped)'} · regions: {len(pocket.regions)}"
        )
        for selector in pocket.regions:
            # Grouped by measurand identity (the taxon ref id — a slug is
            # only its current name), legacy unit-only measures first.
            members = sorted(
                se_region_measures(tree, block, selector),
                key=lambda m: (m.measurand_ref or 0, m.name),
            )
            lines.append(f"- region {selector} — {len(members)} measure(s)")
            lines.extend(_region_measure_line(m, tree) for m in members)
    return "\n".join(lines)


class _BlockTrace(NamedTuple):
    """One bound block's trace access for ``view='trace'`` and the
    findings ``frame`` column: the bound scene (``maker`` ids index
    scene order — ``None`` for a cad-bound block, a solid has no atoms)
    and the run's parsed trace doc."""

    bound: str
    scene: Any
    meta: dict[str, Any]
    doc: dict[str, Any] | None


def _trace_context(tree: SeTree) -> dict[str, _BlockTrace]:
    """block name → its bound ref's scene + run trace doc
    (:attr:`SeTree.structures`/``cad_designs``/``traces`` resolvers;
    instance blocks map to their template's binding). Cad-bound (macro)
    blocks map too — ``scene`` is ``None`` — so a macro-only run's
    trace still answers the summary/frame/``against`` asks (gr514244);
    atom asks stay structure-bound (``_atom_lookup`` refuses them).
    Blocks with no binding or no loadable bound ref are absent."""
    resolver = getattr(tree, "structures", None)
    cad_resolver = getattr(tree, "cad_designs", None)
    traces = getattr(tree, "traces", None)
    out: dict[str, _BlockTrace] = {}
    for name, node in tree.blocks.items():
        owner = tree.blocks.get(node.template) if node.template else node
        owner = owner or node
        if not owner.bound:
            continue
        gen: dict[str, Any] = {}
        if owner.bound_kind == "structure":
            if resolver is None:
                continue
            bound = resolver(owner.bound)
            if bound is None:
                continue
            gen = (bound.meta or {}).get("generated") or {}
            doc = traces(gen.get("trace")) if traces is not None else None
            out[name] = _BlockTrace(
                bound=owner.bound,
                scene=bound.scene,
                meta=dict(bound.meta or {}),
                doc=doc,
            )
        elif owner.bound_kind == "cad":
            if cad_resolver is None:
                continue
            got = cad_resolver(owner.bound)
            if got is None:
                continue
            _design, meta = got
            gen = (meta or {}).get("generated") or {}
            doc = traces(gen.get("trace")) if traces is not None else None
            out[name] = _BlockTrace(
                bound=owner.bound,
                scene=None,
                meta=dict(meta or {}),
                doc=doc,
            )
    return out


def _split_atom_ref(tree: SeTree, text: Any) -> tuple[str | None, str | None]:
    """``(block token, atom ref)`` for the ``atom``/``atoms`` ask's forms:
    ``<block>/<AtomPath-or-label>`` (``p/w3/(2,1,A)``), ``<block>#<label>``
    (``p#aC12``), ``<#uid>/<path>`` (``#41/w3/(0,0,A)``), ``<se:UID#ORD>``,
    or a bare label/ordinal (``block`` comes from ``args['block']``)."""
    s = str(text).strip()
    m = re.match(r"^<?se:(\d+)#(\d+)>?$", s)
    if m:
        return f"#{m.group(1)}", m.group(2)
    if s.startswith("#"):
        mm = re.match(r"^#(\d+)[/:]?(.*)$", s)
        if mm:
            return f"#{mm.group(1)}", mm.group(2) or None
    hi = s.find("#")
    si = s.find("/")
    if hi != -1 and (si == -1 or hi < si):
        return s[:hi] or None, s[hi + 1 :]
    if si != -1:
        return s[:si], s[si + 1 :]
    return None, s or None


def _atom_lookup(
    ctx: dict[str, _BlockTrace],
    tree: SeTree,
    block_token: str | None,
    ref: str | None,
) -> tuple[str, int, Any] | str:
    """``(block name, scene ordinal, atom)`` or an error string. ``ref``
    is an ordinal (digits), a label, or an AtomPath — scene labels carry
    the path text, so one lookup covers all three."""
    from precis_se.identity import AmbiguousLabel

    try:
        node = resolve_block(tree, block_token or "")
    except AmbiguousLabel as exc:
        return str(exc)
    if node is None:
        return f"no block {block_token!r} on this design"
    owner = tree.blocks.get(node.template) if node.template else node
    bt = ctx.get((owner or node).name) or ctx.get(node.name)
    if bt is None:
        return f"block {node.name!r} binds no traced structure"
    if bt.scene is None:
        return (
            f"block {node.name!r} is cad-bound — atom asks read "
            "structure-bound (atomic) blocks only; try 'frame' or the "
            "block's made-by on its eye"
        )
    labels = list(bt.scene.atoms)
    if ref is None:
        return f"atom ref missing after {block_token!r}"
    if ref.isdigit():
        i = int(ref)
        if i >= len(labels):
            return f"{node.name!r} has {len(labels)} atoms — no ordinal {i}"
        return node.name, i, bt.scene.atoms[labels[i]]
    bt.scene.number_atoms()
    ref = bt.scene.resolve_atom(ref)
    if ref not in bt.scene.atoms:
        shown = ", ".join(bt.scene.atom_name(la) for la in labels[:8])
        return f"no atom {ref!r} on {node.name!r} (atoms: {shown}…)"
    return node.name, labels.index(ref), bt.scene.atoms[ref]


def _finding_frames(tree: SeTree, subjects: list[str]) -> dict[str, str]:
    """subject → ``main.py:30 bundle → junction#7`` for findings whose
    subject resolves to a traced entity (an atom path's ``maker``, a
    block/port's ``generated.frame``/``annotations.frame``) — the frame
    column ``view='validate'``/``view='drc'`` gain once a workspace-built
    structure is bound. Empty dict when nothing resolves (or no trace
    exists): the column is omitted, not emptied."""
    ctx = _trace_context(tree)
    if not ctx:
        return {}
    from precis_se.traceview import Trace, creator_text

    traces = {id(bt.doc): Trace(bt.doc) for bt in ctx.values() if bt.doc is not None}
    if not traces:
        return {}
    out: dict[str, str] = {}
    for subject in subjects:
        head = subject.split("—")[0].strip()
        got: Any = None
        if "/" in head or "#" in head:
            blk, ref = _split_atom_ref(tree, head)
            hit = _atom_lookup(ctx, tree, blk, ref)
            if not isinstance(hit, str):
                _name, _i, atom = hit
                bt = ctx.get(_name)
                if bt is not None and bt.doc is not None:
                    got = (traces[id(bt.doc)], atom.maker)
        if got is None:
            blk, _, port = head.partition(".")
            node = tree.blocks.get(blk)
            if node is None:
                continue
            owner = tree.blocks.get(node.template) if node.template else node
            bt = ctx.get((owner or node).name) or ctx.get(node.name)
            if bt is None or bt.doc is None:
                continue
            fid = None
            if port:
                p = effective_ports(tree, node).get(port)
                ann = getattr(p, "annotations", None) or {}
                fid = ann.get("frame")
            if fid is None:
                fid = (bt.meta.get("generated") or {}).get("frame")
            got = (traces[id(bt.doc)], fid)
        tr, fid = got
        if fid is None:
            continue
        fr = tr.maker_frame(int(fid))
        if fr is not None:
            out[subject] = creator_text(tr, fr)
    return out


def _anchor_resolves(tree: SeTree, anchor: str) -> bool:
    """An ``about`` anchor resolves as a block name, or as a
    ``'block.measure'`` pair (split on the last dot, the relation-source
    rule)."""
    if anchor in tree.blocks:
        return True
    blk, sep, msr = anchor.rpartition(".")
    if not sep:
        return False
    return any(m.block == blk and m.name == msr for m in tree.measures)


def _note_line(tree: SeTree, n: Any) -> str:
    when = n.created_at.strftime("%Y-%m-%d") if n.created_at else "(unsaved)"
    parts = [f"- **{n.name}** ({n.kind}, {n.origin}, {when}): {n.body}"]
    if n.re is not None:
        target = any(x.name == n.re for x in tree.notes)
        parts.append(
            f"  re: {n.re}" + ("" if target else " (orphaned — that note was removed)")
        )
    if n.about:
        rendered = [
            a if _anchor_resolves(tree, a) else f"{a} (dangling)" for a in n.about
        ]
        parts.append(f"  about: {', '.join(rendered)}")
    return "\n".join(parts)


def _render_interview(tree: SeTree) -> str:
    """``view='interview'`` — the interrogation ledger
    (:mod:`precis_se.notes`): open questions first (what a propose job —
    or a human — should answer next), then the full timeline in created
    order. A question is *open* until a live answer/decision names it in
    ``re`` (derived, never stored)."""
    if not tree.notes:
        return (
            "# se interview\n\n(no notes yet — the ledger is empty)\n\n"
            'Next: create {"path": "se/edit", "id": "<id>", "ops": [{"op": "add_note", "name": "q-bore", "kind": "question", "text": "what bearing bore?", "about": ["wheel.bore_d"]}]}'
            " — answers/decisions link "
            "back via 're'"
        )
    open_qs = se_notes.open_questions(tree.notes)
    lines = [
        f"# se interview — {len(tree.notes)} note(s), {len(open_qs)} open question(s)"
    ]
    if open_qs:
        lines.append("\n## open questions (unanswered — answer or decide)")
        for n in open_qs:
            lines.append(_note_line(tree, n))
    lines.append("\n## timeline")
    for n in tree.notes:
        lines.append(_note_line(tree, n))
    return "\n".join(lines)


def _render_freedom(tree: SeTree) -> str:
    """``view='freedom'`` — :mod:`precis_se.freedom`: what is still
    undecided, and by whom. DRC's honest counterpart — this view lists
    liberties, not defects."""
    report = se_freedom.freedom(tree)
    lines = ["# se freedom — what is still undecided, and by whom"]
    empty = not (
        report.motions
        or report.unconnected
        or report.undecided
        or report.unenveloped
        or report.soft_measures
        or report.loads_recorded
        or report.proposed_facets
    )
    if empty:
        lines.append(
            f"\n(nothing undecided that this view can see — "
            f"{len(tree.blocks)} block(s), {len(tree.measures)} "
            "measure(s). An EMPTY design also reads as fully decided "
            "here: pair with view='validate' for filled-fraction honesty)"
        )
        return "\n".join(lines)
    if report.motions:
        lines.append("\n## kinematic freedom (declared moving joints)")
        for mo in report.motions:
            axis = _fmt3(mo.axis) if mo.axis else "no axis"
            lines.append(f"- {mo.subject}: {mo.klass} ({axis})")
    if report.unconnected:
        lines.append("\n## unconnected blocks (free in all 6 DOF)")
        lines.append("- " + ", ".join(report.unconnected))
    if report.undecided:
        lines.append("\n## undecided measures")
        lines.append(
            render_agent_table(
                [
                    {
                        "measure": u.measure,
                        "state": u.state,
                        "band": (
                            f"[{_fmt_in_unit(u.band[0], u.unit)}, "
                            f"{_fmt_in_unit(u.band[1], u.unit)}]"
                            if u.band
                            else "—"
                        ),
                        "unit": u.unit,
                        "origin": u.origin,
                    }
                    for u in report.undecided
                ],
                schema=["measure", "state", "band", "unit", "origin"],
            )
        )
    if report.unenveloped:
        lines.append("\n## blocks without an envelope (space unclaimed)")
        lines.append("- " + ", ".join(report.unenveloped))
    if report.soft_measures or report.loads_recorded:
        lines.append("\n## declared but unevaluated (no engaged consumer yet)")
        if report.soft_measures:
            lines.append(
                f"- soft measure(s): {', '.join(report.soft_measures)} — "
                "objectives, evaluated by nothing until compliance "
                "advisories ship (ship-order step 6)"
            )
        if report.loads_recorded:
            lines.append(
                f"- {report.loads_recorded} block(s)/connect(s) carry "
                "loads — recorded intent; the deformation/compression "
                "evaluators are ship-order step 6"
            )
    by_whom = ", ".join(f"{k}: {v}" for k, v in sorted(report.measure_origins.items()))
    if by_whom:
        lines.append(f"\nmeasure origins — {by_whom}")
    if report.proposed_facets:
        lines.append(
            "proposed (revisable) facets: " + ", ".join(report.proposed_facets)
        )
    return "\n".join(lines)


def _findings_table(findings: list[se_validate.ValidationIssue]) -> str:
    """The ``view='print'`` findings table — ``measured``/``expected``/
    ``suggested_fix`` plus the derived ``comparison`` column (gr551980:
    the measured-vs-threshold verdict spelled out, e.g. ``measured
    0.62 mm < 0.80 mm (min_wall)``)."""
    return render_agent_table(
        [
            {
                "severity": f.severity,
                "rule": f.rule,
                "subject": f.subject,
                "measured": f.measured_text,
                "expected": f.expected_text,
                "comparison": f.comparison or "",
                "detail": f.detail,
                "suggested_fix": f.suggested_fix or "",
            }
            for f in findings
        ],
        schema=[
            "severity",
            "rule",
            "subject",
            "measured",
            "expected",
            "comparison",
            "detail",
            "suggested_fix",
        ],
    )


def _frame_origin(report: se_printing.BlockPrintReport) -> str:
    """``pinned`` / ``proposed`` / ``simp`` — the last when the frame was
    baked in by a SIMP solve (:attr:`~precis_se.printing.BlockPrintReport.
    search_skipped`), which is a pin the block did not choose by hand."""
    if report.search_skipped:
        return "simp"
    return "pinned" if report.pinned else "proposed"


def _summary_skips_mesh_checks(report: se_printing.BlockPrintReport) -> bool:
    """True when a ``mesh_checks=False`` report is realized with a build
    frame — the shipped-mesh rules (``floating_island``,
    ``slicer_cantilever``) had a mesh to judge but did not run."""
    return (
        not report.mesh_checked
        and report.printed is not None
        and report.chosen_down is not None
    )


def _mesh_checks_not_run_line(blocks: list[str]) -> str:
    """The summary's one-line notice that the shipped-mesh rules did not run."""
    names = blocks[0] if len(blocks) == 1 else "<block>"
    return (
        "shipped-mesh checks (floating_island, slicer_cantilever) not run in "
        f'this summary — view=\'print\' "block": "{names}" runs them'
    )


def _render_print_summary(report: se_printing.BlockPrintReport) -> str:
    """One ``## block`` section of ``view='print'``'s no-args summary —
    mode, realized/unrealized, the proposed/pinned frame with its score,
    then findings. The shipped-mesh rules do not run here, and a section
    without findings says so rather than reading as a clean mesh."""
    lines = [f"## {report.block} — mode {report.mode}", *report.check_notes]
    if report.printed is None:
        if not report.check_notes:
            lines.append("unrealized — no bound cad design yet")
    else:
        lines.append(
            f"realized: {report.printed.volume_after_m3 * 1e9:.4g} mm³ "
            f"({len(report.printed.features)} stamped feature(s))"
        )
        if report.chosen_down is not None:
            origin = _frame_origin(report)
            score_bit = (
                f", score {report.chosen_score.total:.4g}"
                if report.chosen_score is not None
                else ""
            )
            lines.append(
                f"build frame ({origin}): "
                f"down={se_printing.format_down(report.chosen_down)}{score_bit}"
            )
            if report.best_other:
                lines.append(f"vs best: {report.best_other}")
            if report.search_skipped:
                lines.append(report.search_skipped)
    skipped = _summary_skips_mesh_checks(report)
    if report.findings:
        lines.append(_findings_table(report.findings))
    else:
        lines.append(
            "no findings from the checks run here" if skipped else "no findings"
        )
    return "\n".join(lines)


def _mesh_check_counts_line(report: se_printing.BlockPrintReport) -> str:
    """The block view's one line on the shipped-mesh rules: the counts
    (``0`` included) when they ran, ``not run`` plus the reason when not."""
    skip_reasons = [
        f.detail
        for f in report.findings
        if f.rule in ("floating_island", "slicer_cantilever")
        and f.severity == "info"
        and "skipped" in f.detail
    ]
    if report.pitch is None and report.print_mesh is not None:
        skip_reasons.append("the mode's layer_height does not resolve")
    if not report.mesh_checked or report.print_mesh is None:
        reason = "; ".join(skip_reasons)
        return "shipped-mesh checks: not run" + (f" — {reason}" if reason else "")
    pm = report.print_mesh
    if skip_reasons:
        return "shipped-mesh checks: not run — " + "; ".join(skip_reasons)
    shipped = [f for f in report.findings if f.severity != "info"]
    islands = 0
    for f in shipped:
        if f.rule != "floating_island":
            continue
        m = re.search(r"\((\d+) in total\)", f.detail)
        # the overflow line stands for every island past the listed ones
        islands += int(m.group(1)) - se_printing.MAX_LISTED_ISLANDS if m else 1
    canti = [f for f in shipped if f.rule == "slicer_cantilever"]
    n_err = sum(f.severity == "error" for f in canti)
    n_warn = sum(f.severity == "warn" for f in canti)
    return (
        f"shipped-mesh checks ({len(pm.parts)} part(s), build frame, welded"
        + (f", tail lift tol {pm.tol_mm:.3g} mm" if pm.tol_mm is not None else "")
        + f"): floating_island {islands} · slicer_cantilever {n_err} error / "
        f"{n_warn} warn"
    )


def _render_print_block(report: se_printing.BlockPrintReport) -> str:
    """``view='print' args={'block': ...}`` — one block's full
    orientation-candidate table plus findings."""
    lines = [
        f"# view='print' — {report.block} (mode {report.mode})",
        *report.check_notes,
    ]
    if report.printed is None:
        lines.append("")
        if not report.check_notes:
            lines.append("unrealized — no bound cad design yet")
            lines.append("")
        lines.append(
            _findings_table(report.findings) if report.findings else "no findings"
        )
        return "\n".join(lines)
    lines.append(
        f"volume: {report.printed.volume_before_m3 * 1e9:.4g} mm³ before, "
        f"{report.printed.volume_after_m3 * 1e9:.4g} mm³ after "
        f"{len(report.printed.features)} stamped feature(s)"
    )
    if report.chosen_down is not None:
        origin = _frame_origin(report)
        lines.append("")
        lines.append(
            f"build frame ({origin}): down={se_printing.format_down(report.chosen_down)}"
        )
        if report.best_other:
            lines.append(f"vs best: {report.best_other}")
        if report.search_skipped:
            lines.append(report.search_skipped)
        if report.candidates:
            top = report.candidates[: se_printing.CANDIDATE_TABLE_N]
            term_keys = sorted(top[0].terms.keys())
            lines.append("")
            lines.append(
                render_agent_table(
                    [
                        {
                            "down": se_printing.format_down(c.down),
                            "score": f"{c.score:.4g}",
                            **{k: f"{c.terms[k]:.4g}" for k in term_keys},
                        }
                        for c in top
                    ],
                    schema=["down", "score", *term_keys],
                )
            )
    if report.chosen_down is not None:
        lines.append("")
        lines.append(_mesh_check_counts_line(report))
    lines.append("")
    lines.append(_findings_table(report.findings) if report.findings else "no findings")
    return "\n".join(lines)


def _fab_fdm_cell(
    name: str, mode: str, report: se_printing.BlockPrintReport
) -> tuple[str, str]:
    """``view='fab'``'s ``(status, handle)`` pair for one fdm-family row —
    se-print-implementer.md's status priority: unrealized, else abstract
    joints, else the process-finding count, else the frame's pinned/
    proposed origin."""
    if report.printed is None:
        return "unrealized", f"realize(block={name!r}, mode={mode!r})"
    bits = ["realized"]
    n_abs = sum(1 for f in report.findings if f.rule == "abstract_joint")
    if n_abs:
        bits.append(f"abstract joints: {n_abs}")
    other = [
        f
        for f in report.findings
        if f.rule != "abstract_joint" and f.severity != "info"
    ]
    if other:
        bits.append(f"print-checked: {len(other)} finding(s)")
    elif not n_abs:
        bits.append("pinned" if report.pinned else "proposed")
    handle = f'view=\'print\' "block": {json.dumps(name, ensure_ascii=False, default=str)}, "fmt": "stl"'
    return ", ".join(bits), handle


def _group_frame_origin(report: se_printgroup.GroupPrintReport) -> str:
    """``pinned`` / ``simp`` / ``proposed`` for a group's frame — the same
    vocabulary :func:`_frame_origin` uses for one block."""
    if report.pinned:
        return "pinned"
    if report.search_skipped:
        return "simp"
    return "proposed"


def _group_header_lines(report: se_printgroup.GroupPrintReport) -> list[str]:
    """The lines both group renders share: the roll-up, the frame, the
    skipped-search receipt, one line per member."""
    lines = [
        f"members: {report.member_count} ("
        f"printed {report.count(se_printgroup.PRINTED)}, "
        f"stand-in {report.count(se_printgroup.STAND_IN)}, "
        f"unrealized {report.count(se_printgroup.UNREALIZED)}, "
        f"skipped {report.count(se_printgroup.SKIPPED)}"
        + (
            f", nested groups {n_nested}"
            if (n_nested := report.count(se_printgroup.NESTED))
            else ""
        )
        + ")"
    ]
    if report.chosen_down is not None:
        score_bit = (
            f", score {report.chosen_score.total:.4g} (union of the members)"
            if report.chosen_score is not None
            else ""
        )
        lines.append(
            f"group build frame ({_group_frame_origin(report)}): "
            f"down={se_printing.format_down(report.chosen_down)}{score_bit}"
        )
        if report.best_other:
            lines.append(f"vs best: {report.best_other}")
        if report.search_skipped:
            lines.append(report.search_skipped)
    else:
        lines.append("no build frame — nothing placed")
    lines.extend(f"- {m.block}: {m.note}" for m in report.members)
    if report.manufacture is not None:
        lines.extend(_manufacture_lines(report))
    return lines


def _manufacture_lines(report: se_printgroup.GroupPrintReport) -> list[str]:
    """The ``manufacture`` block of a group render: the joint plan, then —
    once realized — the fused design, its objects, the measured gaps, the
    cavities with their pause heights, the elided fasteners."""
    detail: se_manufacture.ManufactureDetail = report.manufacture
    plan = detail.plan
    lines: list[str] = []
    comps = plan.components()
    lines.append(
        "fused components: "
        + (
            "; ".join("+".join(c) for c in comps)
            if comps
            else "none (no printed member placed)"
        )
    )
    if plan.dof_edges:
        lines.append(
            "DOF joints (each printed side carved back gap/2 from its partner): "
            + "; ".join(f"{e.subject} ({e.klass})" for e in plan.dof_edges)
        )
        if plan.bridged:
            lines.append(
                "BRIDGED by a rigid path — not print-in-place, export refused: "
                + "; ".join(f"{e.a}–{e.b}" for e in plan.bridged)
            )
    else:
        lines.append("DOF joints: none")
    s = detail.summary
    if not detail.realized:
        cav = [str(c["block"]) for c in s.get("cavities") or []]
        lines.append("cavities planned: " + (", ".join(cav) if cav else "none"))
        eli = [str(e["block"]) for e in s.get("elided") or []]
        lines.append("fasteners to elide: " + (", ".join(eli) if eli else "none"))
        lines.append(
            "fused realization: none yet — see the manufacture_unrealized finding"
        )
        return lines
    gap = s.get("gap_m")
    fit = s.get("fit_m")
    lines.append(
        f"fused design {detail.cad_slug!r}: pitch "
        f"{format_quantity(float(s.get('pitch_m') or 0.0), 'length')} "
        f"({s.get('pitch_source')}), gap "
        + (
            f"{format_quantity(float(gap), 'length')} ({s.get('gap_source')}"
            + (
                f", floor {s['gap_floor_mm']:g} mm"
                if s.get("gap_floor_mm") is not None
                else ", floor uncalibrated"
            )
            + ")"
            if gap is not None
            else "— (no DOF joint)"
        )
        + ", fit "
        + (f"{format_quantity(float(fit), 'length')}" if fit is not None else "—")
        + ", blend "
        + (
            f"{format_quantity(float(s.get('blend_m') or 0.0), 'length')}"
            if s.get("blend_m")
            else "0 (plain min)"
        )
        + (" — STALE, see manufacture_stale" if detail.stale else "")
    )
    parts = list(s.get("parts") or [])
    export = dict(s.get("export") or {})
    shape = export.get("shape") or s.get("grid") or []
    lines.append(
        "root: analytic member trees (holes and their compensation intact) + a "
        "field leaf only where a field op is required; export grid "
        + ("x".join(str(int(n)) for n in shape) if shape else "?")
        + f" at pitch {format_quantity(float(s.get('pitch_m') or 0.0), 'length')}"
        + (
            f" ({int(export['cells'])} export cells + "
            f"{int(s.get('field_cells') or 0)} field cells)"
            if export.get("cells") is not None
            else ""
        )
    )
    for p in parts:
        kind = "cavity " if p.get("kind") == "cavity" else ""
        grid_bits = (
            " "
            + "x".join(str(int(n)) for n in p["grid"])
            + f" = {p.get('cells')} cells"
            if p.get("grid")
            else ""
        )
        lines.append(f"- {kind}{p.get('block')}: {p.get('form')}{grid_bits}")
    objs = s.get("objects") or []
    lines.append(
        f"objects ({len(objs)}, one per connected component): "
        + ", ".join(str(o["name"]) for o in objs)
    )
    for g in detail.gaps:
        lines.append(
            f"gap {g['a']}–{g['b']}: measured "
            f"{format_quantity(float(g['measured_m']), 'length')} min separation "
            f"({g['subject']})"
        )
    if detail.pauses:
        for block, height, source in detail.pauses:
            lines.append(
                f"cavity {block!r} ({source}): top layer at "
                f"{format_quantity(height, 'length')} above the bed — mid-print "
                "pause here to insert the part (no insertion path is searched; "
                "the bambuuzle rung injects the pause)"
            )
    elif detail.cavities:
        lines.append(
            "cavities: "
            + ", ".join(str(c["block"]) for c in detail.cavities)
            + " (pause heights need a build frame)"
        )
    else:
        lines.append("cavities: none")
    lines.append(
        "elided fasteners: " + (", ".join(detail.elided) if detail.elided else "none")
    )
    return lines


def _render_group_summary(report: se_printgroup.GroupPrintReport) -> str:
    """One ``## group`` section of ``view='print'``'s no-args summary."""
    lines = [
        f"## {report.root} — print group, intent {report.intent}, mode {report.mode}",
        *_group_header_lines(report),
    ]
    lines.append(_findings_table(report.findings) if report.findings else "no findings")
    return "\n".join(lines)


def _render_group_block(report: se_printgroup.GroupPrintReport) -> str:
    """``view='print' args={'block': <group root>}`` — the group frame, the
    candidate table (when a search ran), every member's findings."""
    lines = [
        f"# view='print' — {report.root} (print group, intent "
        f"{report.intent}, mode {report.mode})",
        "",
        *_group_header_lines(report),
    ]
    if report.candidates:
        top = report.candidates[: se_printing.CANDIDATE_TABLE_N]
        term_keys = sorted(top[0].terms.keys())
        lines.append("")
        lines.append(
            render_agent_table(
                [
                    {
                        "down": se_printing.format_down(c.down),
                        "score": f"{c.score:.4g}",
                        **{k: f"{c.terms[k]:.4g}" for k in term_keys},
                    }
                    for c in top
                ],
                schema=["down", "score", *term_keys],
            )
        )
    lines.append("")
    lines.append(_findings_table(report.findings) if report.findings else "no findings")
    lines.append("")
    if report.manufacture is not None and not report.manufacture.realized:
        lines.append(
            f"Next: realize(block={report.root!r}, strategy='manufacture', "
            "gap=<m>, fit=<m>, blend=<m>?) fuses the group; then view='print' "
            f'"block": {json.dumps(report.root, ensure_ascii=False, default=str)}, "fmt": "3mf" writes one object '
            "per connected component."
        )
    elif report.manufacture is not None:
        lines.append(
            f'Next: view=\'print\' "block": {json.dumps(report.root, ensure_ascii=False, default=str)}, "fmt": "3mf" '
            "writes one 3MF, one object per connected component of the fused "
            "root, in the group frame."
        )
    else:
        lines.append(
            f'Next: view=\'print\' "block": {json.dumps(report.root, ensure_ascii=False, default=str)}, "fmt": "3mf" '
            "writes one 3MF, one object per member, in the group frame."
        )
    return "\n".join(lines)


def _fab_group_cell(report: se_printgroup.GroupPrintReport) -> tuple[str, str]:
    """``view='fab'``'s ``(status, handle)`` for a print group's one row:
    the intent, member count, stand-in count, and the artifact handle."""
    bits = [
        f"print group (intent {report.intent})",
        f"{report.member_count} member(s)",
    ]
    if report.manufacture is not None:
        detail: se_manufacture.ManufactureDetail = report.manufacture
        if detail.realized:
            bits.append(
                f"intent manufacture, {len(detail.summary.get('objects') or [])} "
                f"objects, {len(detail.cavities)} cavities, "
                f"{len(detail.elided)} elided"
            )
        else:
            bits.append("intent manufacture, not fused yet")
    else:
        bits.append(f"{report.count(se_printgroup.STAND_IN)} stand-in(s)")
    serious = [f for f in report.findings if f.severity != "info"]
    if serious:
        bits.append(f"{len(serious)} finding(s)")
    elif report.chosen_down is not None:
        bits.append(_group_frame_origin(report))
    handle = f'view=\'print\' "block": {json.dumps(report.root, ensure_ascii=False, default=str)}, "fmt": "3mf"'
    return ", ".join(bits), handle


#: Share of a donor's excitation an UNDECLARED pair has to reach before
#: it is worth a finding — a comm-system crosstalk threshold, not a
#: numerical tolerance (hence no ``*_EPS``/``*_TOL`` name): below it, two
#: chromophores merely being in the same design is not actionable; above
#: it, an agent that thought it was building one channel has quietly
#: built two.
_CROSSTALK_NOTABLE_FRACTION = 0.05


def _fret_length(value_m: float) -> str:
    """One FRET-scale length for a human reader — same neat SI-prefixed
    formatter the rest of se's views use (:func:`_mm`'s sibling), so a
    5 nm separation reads as ``5 nm`` and not ``5e-09 m``."""
    return format_quantity(value_m, "length")


def _isolation_str(db: float) -> str:
    if math.isinf(db):
        return "+∞ dB" if db > 0 else "−∞ dB"
    return f"{db:+.1f} dB"


def _fret_chromophores(
    tree: SeTree,
) -> tuple[
    dict[str, tuple[fret.Chromophore, NDArray[np.float64], NDArray[np.float64]]],
    list[str],
]:
    """Every block with an effective chromophore, resolved to its physics
    card plus its world-space position/dipole — the collection step
    shared by every section of ``view='fret'``.

    World placement matches ``view='clearance'``'s own v1 convention
    (:func:`_pair_clearance`/``precis_se.validate._posed_component``): a
    block's own ``pose``/``rot`` ARE its world placement, never composed
    through a parent chain — nested-frame inheritance is a later
    increment, tracked in the same place clearance's is, and this view
    stays consistent with the rest of se rather than quietly disagreeing
    about what "world space" means.

    A card that fails to build (a stored dipole that norms to zero, a
    donor emission spectrum that integrates to zero) is excluded rather
    than raised through — se designs are suggestive by contract, and a
    half-built optical card is a finding for the header, never a crash
    for the whole view."""
    chromo: dict[
        str, tuple[fret.Chromophore, NDArray[np.float64], NDArray[np.float64]]
    ] = {}
    bad: list[str] = []
    for name in sorted(tree.blocks):
        node = tree.blocks[name]
        raw = effective_chromophore(tree, node)
        if raw is None:
            continue
        try:
            card = fret.chromophore_from_spec(raw)
            position = np.asarray([float(v) for v in node.pose], dtype=np.float64)
            r_world = cad_rotation(*(float(v) for v in node.rot)).R
            world_dip = fret.world_dipole(card.dipole, r_world)
        except (fret.FretError, TypeError, ValueError, IndexError) as exc:
            bad.append(f"{name}: {exc}")
            continue
        chromo[name] = (card, position, world_dip)
    return chromo, bad


def _render_fret(tree: SeTree) -> str:
    """``view='fret'`` — the L4 optical-link (FRET) budget: every
    chromophore-bearing block's realised transfer channels, solved
    together per donor (:func:`precis_se.fret.solve_donor` — the
    competition the physics enforces, never a per-pair number in
    isolation), checked against any connect's declared ``optical``
    requirement, and flagged for the geometry pitfalls the r⁻⁶ formula
    itself cannot see (an orientation null, a too-close Dexter pair,
    unintended crosstalk to a block nobody declared a link to).

    Never stored: a design's poses move underneath it on every edit, so
    this is recomputed from the realised geometry on every read — the
    same rule ``view='clearance'``/``view='drc'`` already follow.
    """
    optics = tree.optics or {}
    medium_declared = tree.optics is not None
    medium_index = float(optics.get("medium_index", fret.DEFAULT_MEDIUM_INDEX))
    excitation_nm = optics.get("excitation_nm")

    chromo, bad = _fret_chromophores(tree)
    lines: list[str] = [f"# fret — {len(chromo)} chromophore block(s)"]
    if medium_declared:
        lines.append(f"medium index: {medium_index:g} (declared)")
    else:
        lines.append(
            f"medium index: {medium_index:g} (ASSUMED — set_optics not "
            "declared; this is precis_se.fret.DEFAULT_MEDIUM_INDEX, not a "
            "measured value)"
        )
    if excitation_nm is not None:
        lines.append(f"pump: {float(excitation_nm):g} nm")
    else:
        lines.append(
            "pump: not declared (set_optics excitation_nm=) — "
            "spectral crosstalk NOT evaluated"
        )
    for msg in bad:
        lines.append(f"⚠ {msg} — excluded from the budget")
    # An array node is ONE row in `tree.blocks`; its members are derived at
    # read time and have no poses here. Counting it once at the array
    # node's own pose is an undercount of N-1 emitters, and an undercount
    # that looks like an answer is worse than no answer — so say it.
    arrayed = sorted(
        name
        for name, node in tree.blocks.items()
        if node.array is not None and effective_chromophore(tree, node) is not None
    )
    for name in arrayed:
        lines.append(
            f"⚠ '{name}' is an array of chromophore blocks — counted ONCE at "
            "the array node's own pose. Members are derived at read time and "
            "are not expanded here, so this budget undercounts both the "
            "emitters and the crosstalk between them"
        )

    if not chromo:
        lines.append("")
        lines.append(
            "no optical domain in this design — no block carries a "
            "chromophore card (set_chromophore to add one)"
        )
        return "\n".join(lines)

    ids = {name: i for i, name in enumerate(sorted(chromo))}
    id_names = {i: name for name, i in ids.items()}
    budgets: dict[str, fret.DonorBudget] = {}
    for donor_name, (donor_card, donor_pos, donor_dip) in chromo.items():
        acceptors = [
            fret.PairGeometry(
                block_uid=ids[acc_name],
                chromophore=acc_card,
                separation=acc_pos - donor_pos,
                world_dipole=acc_dip,
            )
            for acc_name, (acc_card, acc_pos, acc_dip) in chromo.items()
            if acc_name != donor_name
        ]
        budgets[donor_name] = fret.solve_donor(
            donor_uid=ids[donor_name],
            donor=donor_card,
            donor_world_dipole=donor_dip,
            acceptors=acceptors,
            refractive_index=medium_index,
        )

    if len(chromo) == 1:
        (only,) = chromo
        lines.append("")
        lines.append(
            f"only one chromophore block ('{only}') — a donor with no "
            "acceptor in range is not an error"
        )
        return "\n".join(lines)

    lines.append("")
    lines.append("## per-donor budget (channels strongest-first)")
    for name in sorted(chromo):
        card = chromo[name][0]
        budget = budgets[name]
        lines.append("")
        lines.append(f"### {name} — donor, τ={card.lifetime_s:g} s")
        if not budget.channels:
            lines.append("(no other chromophore block)")
        else:
            lines.append(
                render_agent_table(
                    [
                        {
                            "acceptor": id_names[ch.block_uid],
                            "separation": _fret_length(ch.separation_m),
                            "kappa_sq": f"{ch.kappa_sq:.3f}",
                            "R0": _fret_length(ch.forster_radius_m),
                            "efficiency": f"{ch.efficiency * 100:.2f}%",
                            "regime": ch.regime.value,
                        }
                        for ch in budget.channels
                    ],
                    schema=[
                        "acceptor",
                        "separation",
                        "kappa_sq",
                        "R0",
                        "efficiency",
                        "regime",
                    ],
                )
            )
        lines.append(f"residual (own decay): {budget.residual_efficiency * 100:.2f}%")

    declared_pairs: set[frozenset[str]] = set()
    verdict_rows: list[dict[str, Any]] = []
    findings: list[str] = []
    # Narrowed once here rather than re-``float()``-ed at the call site:
    # ``excitation_nm`` comes off a jsonb payload as ``Any | None``, and a
    # bare ``float(...)`` guarded by a separate bool is something mypy
    # cannot follow.
    pump_nm = float(excitation_nm) if excitation_nm is not None else None
    show_crosstalk = pump_nm is not None
    for c in tree.connects:
        if c.optical is None:
            continue
        a, b = c.a_block, c.b_block
        declared_pairs.add(frozenset((a, b)))
        min_eff = float(c.optical["min_efficiency"])
        row: dict[str, Any] = {
            "link (a→b, a=donor)": f"{a} → {b}",
            "min_efficiency": f"{min_eff * 100:.1f}%",
        }
        if a not in chromo or b not in chromo:
            missing = ", ".join(x for x in (a, b) if x not in chromo)
            row |= {
                "efficiency": "—",
                "verdict": "N/A",
                "isolation": "—",
                "sensitivity": "—",
            }
            if show_crosstalk:
                row["crosstalk"] = "—"
            verdict_rows.append(row)
            findings.append(
                f"declared link {a}→{b}: {missing} has no chromophore card "
                "— set_chromophore, or clear the link, to resolve"
            )
            continue
        budget = budgets[a]
        channel = budget.channel_for(ids[b])
        assert (
            channel is not None
        )  # every other chromophore block is a candidate acceptor
        verdict = "PASS" if channel.efficiency >= min_eff else "FAIL"
        row |= {
            "efficiency": f"{channel.efficiency * 100:.2f}%",
            "verdict": verdict,
            "isolation": _isolation_str(budget.isolation_db(ids[b])),
            # Sensitivity is meaningful only where the r⁻⁶ law is what
            # governs. Quoting ×6.00 for a coincident or nulled pair would
            # be the limit of a formula for a link that does not exist —
            # exactly the plausible-but-empty number the rest of this leg
            # refuses to print.
            "sensitivity": (
                f"×{fret.distance_sensitivity(channel.efficiency):.2f} "
                "efficiency error per unit distance error"
                if channel.regime is fret.Regime.FORSTER
                else "—"
            ),
        }
        if pump_nm is not None:
            donor_card, acc_card = chromo[a][0], chromo[b][0]
            xtalk = fret.spectral_crosstalk(donor_card, acc_card, pump_nm)
            row["crosstalk"] = (
                "∞ (pump misses donor)" if math.isinf(xtalk) else f"{xtalk:.3g}"
            )
        verdict_rows.append(row)

        if verdict == "FAIL":
            findings.append(
                f"declared link {a}→{b} FAILS its {min_eff * 100:.1f}% "
                f"requirement: realised {channel.efficiency * 100:.2f}%"
            )
        if channel.regime is fret.Regime.ORIENTATION_NULL:
            headroom = fret.orientation_headroom(channel.kappa_sq)
            findings.append(
                f"declared link {a}→{b} is orientation-nulled (κ²="
                f"{channel.kappa_sq:.4f}, {headroom * 100:.1f}% of "
                "isotropic) — the fix is rotating one of the two blocks, "
                "not moving them"
            )
        elif channel.regime is fret.Regime.DEXTER:
            findings.append(
                f"declared link {a}→{b} is inside the Dexter crossover "
                f"({_fret_length(channel.separation_m)} apart) — no "
                "Förster number is quoted: exchange transfer competes and "
                "the point-dipole model is unsafe this close"
            )
        elif channel.regime is fret.Regime.NEGLIGIBLE:
            findings.append(
                f"declared link {a}→{b} is negligible at this separation "
                f"({_fret_length(channel.separation_m)}, R0="
                f"{_fret_length(channel.forster_radius_m)}) — not a "
                "working link"
            )
        elif channel.regime is fret.Regime.COINCIDENT:
            findings.append(
                f"declared link {a}→{b} has both blocks at the same pose — "
                "no separation vector, so no efficiency can be computed. "
                "set_pose on one of them; this is what an unplaced design "
                "looks like, not a broken one"
            )

    if verdict_rows:
        lines.append("")
        lines.append("## declared links")
        crosstalk_schema = ["crosstalk"] if show_crosstalk else []
        lines.append(
            render_agent_table(
                verdict_rows,
                schema=[
                    "link (a→b, a=donor)",
                    "min_efficiency",
                    "efficiency",
                    "verdict",
                    "isolation",
                    "sensitivity",
                    *crosstalk_schema,
                ],
            )
        )

    for donor_name in sorted(chromo):
        budget = budgets[donor_name]
        for ch in budget.channels:
            if ch.regime is not fret.Regime.FORSTER:
                continue
            if ch.efficiency < _CROSSTALK_NOTABLE_FRACTION:
                continue
            acc_name = id_names[ch.block_uid]
            if frozenset((donor_name, acc_name)) in declared_pairs:
                continue
            findings.append(
                f"undeclared crosstalk: {donor_name} transfers "
                f"{ch.efficiency * 100:.1f}% to {acc_name} though no "
                "optical link declares this pair — set_optical_link if "
                "intended, or move/rotate the blocks apart if not"
            )

    lines.append("")
    if findings:
        lines.append(f"## findings ({len(findings)})")
        for finding in findings:
            lines.append(f"- {finding}")
    else:
        lines.append("✓ no fret findings")
    return "\n".join(lines)


def _load_cases_arg(
    tree: SeTree, args: dict[str, Any] | None
) -> list[se_stability.LoadCase] | None:
    """``args={'load_cases': [{'name': '<case>', 'loads': {'<block>':
    [x, y, z], …}}, …]}`` → the normalized ``(name, {block: vec})`` list
    the complementarity bridge takes — the view-layer load-case
    vocabulary (complementarity-solver's open question, resolved
    2026-10-13: named cases are an argument, never stored objectives; the
    stored ``objectives.force`` field is always the implicit ``'declared'``
    case). Accepted by ``view='stability'|'drc'|'validate'``."""
    raw = (args or {}).get("load_cases")
    if raw is None:
        return None
    shape = (
        "[{'name': '<case>', 'loads': {'<block>': [x, y, z]}}] — a named "
        "case's 'loads' is that case's complete per-block force field"
    )
    if not isinstance(raw, list) or not raw:
        raise BadInput(f"load_cases must be a non-empty list {shape}")
    out: list[se_stability.LoadCase] = []
    for case in raw:
        if not isinstance(case, dict):
            raise BadInput(f"each load case must be an object — {shape}")
        name = str(case.get("name") or "").strip()
        if not name:
            raise BadInput(f"each load case needs a non-empty 'name' — {shape}")
        if name == se_stability.DECLARED_CASE:
            raise BadInput(
                f"load case name {se_stability.DECLARED_CASE!r} is the "
                "implicit stored-objectives case — pick another name"
            )
        loads = case.get("loads")
        if not isinstance(loads, dict):
            raise BadInput(f"load case {name!r} needs a 'loads' map — {shape}")
        normed: dict[str, list[float]] = {}
        for block, vec in loads.items():
            block_name = str(block)
            if block_name not in tree.blocks:
                raise BadInput(
                    f"load case {name!r}: block {block_name!r} does not "
                    "exist in this design"
                )
            try:
                vec3 = [float(v) for v in vec]
            except (TypeError, ValueError) as exc:
                raise BadInput(
                    f"load case {name!r}: force on {block_name!r} must be "
                    f"a 3-vector, got {vec!r}"
                ) from exc
            if len(vec3) != 3 or not all(math.isfinite(v) for v in vec3):
                raise BadInput(
                    f"load case {name!r}: force on {block_name!r} must be "
                    f"a finite 3-vector, got {vec!r}"
                )
            normed[block_name] = vec3
        out.append((name, normed))
    return out


def _bistable_arg(args: dict[str, Any] | None) -> tuple[str, float, float] | None:
    """``args={'bistable': {'member': 'a.port—b.port', 'trans': <m>,
    'cis': <m>}}`` → ``(member subject, length_a, length_b)`` for the
    slice-3 two-equilibria probe on ``view='stability'``."""
    raw = (args or {}).get("bistable")
    if raw is None:
        return None
    shape = "{'member': 'a.port—b.port', 'trans': <m>, 'cis': <m>}"
    if not isinstance(raw, dict):
        raise BadInput(f"bistable must be an object {shape}")
    member = str(raw.get("member") or "").strip()
    if not member:
        raise BadInput(f"bistable needs a 'member' subject — {shape}")
    lengths: list[float] = []
    for key in ("trans", "cis"):
        val: Any = raw.get(key)
        try:
            length = float(val)
        except (TypeError, ValueError) as exc:
            raise BadInput(
                f"bistable {key!r} must be a positive free length in metres — {shape}"
            ) from exc
        if not math.isfinite(length) or length <= 0.0:
            raise BadInput(
                f"bistable {key!r} must be a positive free length in "
                f"metres, got {val!r}"
            )
        lengths.append(length)
    return member, lengths[0], lengths[1]


def _render_stability(tree: SeTree, args: dict[str, Any] | None = None) -> str:
    """``view='stability'`` — the Maxwell/Calladine report
    (:mod:`precis_se.stability`): counts, verdict, and the per-member
    self-stress state, under the model-assumption header (pin nodes at
    port world positions, axial subgraph only — the honesty the tripwire contract
    demands); then the complementarity bridge's taut/slack section (the
    pin-reduction active-set solve per load case —
    :func:`se_stability.load_path_report`) and, when
    ``args={'bistable': ...}`` names a member's ``{trans, cis}`` free
    lengths, the slice-3 two-equilibria probe
    (:func:`se_stability.probe_member_bistability`)."""
    report = se_stability.classify(tree)
    lines = [
        "# stability — axial subgraph (Maxwell/Calladine)",
        "model: axial members attach at their PORT world positions "
        "(block pose + port pose); a block whose members meet it at "
        "different points is a 6-DOF rigid body, otherwise a pin node at "
        "its pose; rigid connects merge their blocks into one rigid body; "
        "fixed pins each grounded block's point on its body (x/y/z; "
        "x+y+z on a body's only support clamps all 6 DOF; rx/ry/rz ground "
        "rotations; pinned=true keeps rotations free, a ball joint); pin-ended axial members only — other non-axial "
        "connects and envelope contact are NOT modelled",
        "",
        f"j={report.j} node(s)  b={report.b} member(s)  c={report.c} "
        f"grounded DOF(s)  rank={report.rank}",
        f"m={report.m} mechanism(s) (rb={report.rb_dim} rigid-body, "
        f"internal={report.m_internal})  s={report.s} self-stress state(s)",
        "",
    ]
    if report.partial:
        lines += [
            f"PARTIAL ANALYSIS: {len(report.unmodelled_connects)} rigid "
            "connect(s) are not modelled — read the verdict as axial-only",
            "",
        ]
    lines.append(f"verdict: {report.verdict}")
    for note in report.notes:
        lines.append(f"note: {note}")
    if report.members:
        lines.append("")
        lines.append(
            render_agent_table(
                [
                    {
                        "member": row.subject,
                        "role": row.role,
                        "length": "—" if row.length is None else f"{row.length:g} m",
                        "self_stress": "—"
                        if row.self_stress is None
                        else f"{row.self_stress:+.3f}",
                        "note": row.skipped or "",
                    }
                    for row in report.members
                ],
                schema=["member", "role", "length", "self_stress", "note"],
            )
        )
        if any(row.self_stress is not None for row in report.members):
            lines.append(
                "self_stress: tension-positive coefficients of the "
                "reported state, normalized to the largest magnitude — "
                "a ray, so only ratios and signs mean anything"
            )
    prestress = se_stability.prestress_report(tree)
    if prestress is not None:
        lines.append("")
        lines.append("## prestress — declared preloads vs the self-stress space")
        if prestress.nothing_to_verify:
            lines.append("no preload declared — nothing to verify")
        elif prestress.compatible is None:
            lines.append("not checkable: no analysable axial system")
        elif prestress.compatible:
            lines.append(
                "declared preload(s) ARE a self-stress state — "
                f"out-of-balance {prestress.residual:g} N ≤ tolerance "
                f"{prestress.tolerance:g} N"
            )
        else:
            lines.append(
                "declared preload(s) are NOT a self-stress state — "
                f"out-of-balance {prestress.residual:g} N at node "
                f"'{prestress.worst_node}' (tolerance "
                f"{prestress.tolerance:g} N)"
            )
        lines.append(
            render_agent_table(
                [
                    {
                        "member": row.subject,
                        "role": row.role,
                        "declared": "—"
                        if row.declared is None
                        else f"{row.declared:g} N",
                        "implied": "—" if row.implied is None else f"{row.implied:g} N",
                        "note": row.skipped or row.flag or "",
                    }
                    for row in prestress.rows
                ],
                schema=["member", "role", "declared", "implied", "note"],
            )
        )
        lines.append(
            "implied: the completed self-stress member force (tension-positive N)"
        )
        for note in prestress.notes:
            lines.append(f"note: {note}")
        for f in prestress.findings:
            lines.append(f"finding: {f.subject} — {f.detail}")

    load_path = se_stability.load_path_report(
        tree, load_cases=_load_cases_arg(tree, args)
    )
    if load_path is not None:
        lines.append("")
        lines.append(
            "## load path — taut/slack per member under each load case "
            "(active-set complementarity solve; pin reduction of the "
            "assembled system)"
        )
        for case in load_path.cases:
            if case.error is not None:
                lines.append(f"case {case.name!r}: NOT SOLVED — {case.error}")
            else:
                lines.append(
                    f"case {case.name!r}: solved in {case.iterations} "
                    f"active-set iteration(s), residual {case.residual:.3g}"
                )
                lines.append(
                    render_agent_table(
                        [
                            {
                                "member": m.subject,
                                "role": m.role,
                                "idiom": m.idiom,
                                "force": f"{m.force:g} N",
                                "status": m.status,
                            }
                            for m in case.members
                        ],
                        schema=["member", "role", "idiom", "force", "status"],
                    )
                )
            for solved_member in case.members:
                if solved_member.travel_issue:
                    lines.append(
                        f"finding: {solved_member.subject} — {solved_member.travel_issue}"
                    )
            if case.note:
                lines.append(f"note: {case.note}")
        if load_path.skipped:
            lines.append(
                "skipped members (not in the solve — UNCHECKED, not clear): "
                + "; ".join(
                    f"{subject} ({reason})" for subject, reason in load_path.skipped
                )
            )
        for note in load_path.notes:
            lines.append(f"note: {note}")

    joint_springs = solve_joint_springs(tree)
    if joint_springs:
        lines.extend(
            (
                "",
                "## Joint springs — single-axis equilibrium under declared joint loads",
            )
        )
        for spring in joint_springs:
            lines.append(
                f"{spring.subject} ({spring.kind}): {spring.load:g} {spring.load_unit} "
                f"at {spring.displacement:g} {spring.travel_unit}"
            )
            if spring.issue:
                lines.append(f"finding: {spring.subject} — {spring.issue}")

    bistable = _bistable_arg(args)
    if bistable is not None:
        member, length_a, length_b = bistable
        probe = se_stability.probe_member_bistability(tree, member, length_a, length_b)
        lines.append("")
        lines.append(
            f"## bistability probe — {probe.member} "
            f"(trans={probe.length_a:g} m, cis={probe.length_b:g} m free "
            "length, two assignments over the same topology)"
        )
        if probe.error is not None:
            lines.append(f"not checked: {probe.error}")
        else:
            assert probe.result is not None
            res = probe.result
            lines.append(f"bistable: {'YES' if res.bistable else 'no'}")
            for label, state in zip(("trans", "cis"), res.states, strict=True):
                if state.stable:
                    verdict = "stable equilibrium"
                elif state.solved:
                    verdict = "solved but NOT second-order stable"
                else:
                    verdict = f"no equilibrium ({state.error})"
                lines.append(f"state {label}: {verdict}")
            if res.barrier is not None:
                lines.append(f"barrier estimate: {res.barrier:.6g} (energy units)")
            for note in res.notes:
                lines.append(f"note: {note}")
            for label, state in zip(("trans", "cis"), res.states, strict=True):
                for note in state.notes:
                    lines.append(f"note ({label}): {note}")
        for note in probe.notes:
            lines.append(f"note: {note}")
    return "\n".join(lines)


def _mm(value: float | None) -> str:
    """One length for a human reader, through the shared neat formatter
    (``15 mm``, ``2.3 m``) — se stores metres; every number in this view
    is converted once, here, and the string carries its own unit, so a
    view that mixed units would be the bug this subsystem keeps having,
    printed."""
    return "—" if value is None else format_quantity(value, "length")


def _n(value: float | None) -> str:
    """One force for a human reader (``12 N``, ``1.2 kN``) — the same
    one-place rule as :func:`_mm`, for the bolted-joint table's
    newtons."""
    return "—" if value is None else format_quantity(value, "force")


def _fmt_v3n(v: list[float]) -> str:
    """A bare 3-vector of newtons / newton-metres — the unit lives on the
    line, matching the `[x y z]` style the loads vocabulary writes."""
    return " ".join(f"{c:g}" for c in v)


def _render_fasten(tree: SeTree) -> str:
    """``view='fasten'`` — what each screw joint does to the parts it
    joins (:mod:`precis_se.fasten`): the stack its axis walks through, the
    grip and length check, the thread's lead and travel limits, which
    driver can reach the head (rung 3b), and every feature it stamps —
    the clearance holes, the head's countersink or counterbore, and the
    far end, which on a printed member is whatever
    ``params.thread_strategy`` named and nothing at all when it named
    nothing (rung 3c). Screw connects clamping the same members close as
    bolted joints — their pooled declared load shared out across the
    bolts with each bolt's shear, tension and margin
    (:mod:`precis_se.bolt_group`, gr827329).

    The holes are **derived**: regenerated from the connect on every read,
    stored nowhere, so this view is the feature list — there is no other
    copy of it to drift."""
    results = se_fasten.fasten(tree)
    if not results:
        return (
            "✓ no screw joints\n"
            "This view covers connects whose joint declares the `screw` "
            "mechanism (threaded fastening) or the `screw` kinematic class "
            "(a helical pair). Nothing here declares either yet."
        )
    lines: list[str] = [f"# {len(results)} screw joint(s)"]
    for res in results:
        who = res.component or res.fastener or "no fastener"
        head = f"\n## {res.subject} — {who}"
        if res.thread_size:
            head += f" ({res.thread_size})"
        lines.append(head)
        if res.why_not:
            lines.append(f"⚠ {res.why_not}")
        if res.members:
            lines.append(
                render_agent_table(
                    [
                        {
                            "member": m.block,
                            "from": _mm(m.t_in),
                            "to": _mm(m.t_out),
                            "thickness": _mm(m.thickness_m),
                            "note": (
                                f"bought {m.form}"
                                if m.bought and m.form
                                else "bought"
                                if m.bought
                                else "designed"
                            ),
                            "made by": m.mode or "—",
                        }
                        for m in res.members
                    ],
                    schema=["member", "from", "to", "thickness", "note", "made by"],
                )
            )
            lines.append(
                f"grip {_mm(res.grip_m)} · stack {_mm(res.stack_m)}"
                # Only the nut is worth saying here: 'tapped' is the
                # internal "no nut in the stack" classification, and
                # printing it beside a far end the pass refused to decide
                # was two lines of one view contradicting each other.
                + (" · terminated by a nut" if res.termination == "nut" else "")
                + f" · screw is {_mm(res.length_m)} under the head, needs "
                f"{_mm(res.required_length_m)}"
            )
            if res.tool:
                lines.append(f"driven with: {res.tool}")
            lines.append(
                "far end: "
                + (
                    f"{res.thread_strategy} into "
                    f"{res.material_class or 'an undeclared material'}"
                    if res.thread_strategy
                    else "UNDECIDED — see the finding below"
                )
            )
        if res.thread is not None:
            t = res.thread
            txt = (
                f"thread: {_mm(t.lead_m)} of travel per turn "
                f"(pitch {_mm(t.pitch_m)} × {t.starts} start)"
            )
            if t.engagement_m is not None and t.turns is not None:
                txt += (
                    f" — {_mm(t.engagement_m)} engaged, "
                    f"{t.turns:.1f} turns from first thread to seated"
                )
            if res.declared_lead_m is not None:
                txt += f" · joint declares {_mm(res.declared_lead_m)}/turn"
            lines.append(txt)
        if res.holes:
            lines.append(
                f"holes stamped by this joint (derived from the connect, "
                f"regenerated on every read) — fit {res.fit.fit_class!r}"
                if res.fit
                else "holes stamped by this joint"
            )
            lines.append(
                render_agent_table(
                    [
                        {
                            "feature": h.name,
                            "member": h.block,
                            "kind": h.kind,
                            "diameter": _mm(h.diameter_m),
                            "depth": _mm(h.depth_m),
                            # A blind tapped/core hole is drilled past its
                            # full-form thread; both numbers matter to the
                            # person cutting it.
                            "full thread": (
                                _mm(h.thread_depth_m) if h.thread_depth_m else "—"
                            ),
                            "across flats": (
                                _mm(h.across_flats_m) if h.across_flats_m else "—"
                            ),
                        }
                        for h in res.holes
                    ],
                    schema=[
                        "feature",
                        "member",
                        "kind",
                        "diameter",
                        "depth",
                        "full thread",
                        "across flats",
                    ],
                )
            )
            # Where each non-clearance number came from, once per kind. A
            # shop rule and a published table must not read alike, and the
            # table has no room to say which is which.
            seen: set[str] = set()
            for h in res.holes:
                if h.kind == "clearance" or not h.source or h.kind in seen:
                    continue
                seen.add(h.kind)
                lines.append(f"  {h.kind}: {h.source}")
        for f in res.findings:
            mark = {"info": "ℹ", "error": "✗"}.get(getattr(f, "severity", "warn"), "⚠")
            lines.append(f"{mark} {f.rule}: {f.detail}")
    # Bolted-joint load sharing (gr827329): one section per member-set,
    # each bolt's share of the pooled declared load and its margin.
    groups: list[se_bolt_group.BoltGroup] = []
    for res in results:
        grp = res.bolt_group
        if grp is not None and all(grp is not seen for seen in groups):
            groups.append(grp)
    for grp in groups:
        lines.append(
            f"\n## bolted joint {' + '.join(grp.members)} — "
            f"{len(grp.bolts)} bolt(s) share the declared load"
        )
        lines.append(
            "load at the stiffness centroid "
            f"[{_mm(grp.centroid[0])} {_mm(grp.centroid[1])} {_mm(grp.centroid[2])}]: "
            f"force [{_fmt_v3n(grp.force)}] N · "
            f"moment about it [{_fmt_v3n(grp.moment)}] N·m"
        )
        lines.append(
            render_agent_table(
                [
                    {
                        "joint": share.subject,
                        "bolt": share.fastener or "—",
                        "share": f"{share.weight:.0%}",
                        "shear": _n(share.shear_n),
                        "axial share": _n(share.tension_share_n),
                        "tension": _n(share.tension_n),
                        "shear margin": _n(share.shear_margin_n),
                        "tension margin": _n(share.tension_margin_n),
                        "clamp left": _n(share.clamp_margin_n),
                    }
                    for share in grp.bolts
                ],
                schema=[
                    "joint",
                    "bolt",
                    "share",
                    "shear",
                    "axial share",
                    "tension",
                    "shear margin",
                    "tension margin",
                    "clamp left",
                ],
            )
        )
        for note in grp.notes:
            lines.append(f"  note: {note}")
    return "\n".join(lines)


def _fill_fraction_line(tree: SeTree) -> str:
    """``view='validate'``'s filled-fraction honesty header (the maze.py
    lesson, nm's ``_fill_fraction_line`` transferred): at this round a
    block is "filled" when it declares an envelope (L1) — the L3 binding
    notion arrives with realization. Ordinary blocks only: an instance/
    array fills exactly when its template does, and a template
    (gr514241, :func:`precis_se.ops.template_names`) is a library part —
    its envelope is what the instances inherit, so it is nobody's
    "filled" here."""
    templates = template_names(tree)
    ordinary = [
        n
        for n in tree.blocks.values()
        if n.template is None and n.name not in templates
    ]
    if not ordinary:
        if tree.blocks:
            return (
                "0/0 block(s) filled — every block is an instance or a "
                "library template (templates carry the envelope their "
                "instances inherit; view='tree' lists them)"
            )
        return "0/0 block(s) filled — no blocks declared yet (unfilled)"
    filled = [n for n in ordinary if n.envelope]
    line = f"{len(filled)}/{len(ordinary)} block(s) have envelopes (L1 filled)"
    if not filled:
        line += (
            " — UNFILLED scaffold: zero findings below means nothing is "
            "wrong YET, not that this design is done"
        )
    return line


#: Views that accept a TRANSIENT ``args={'state': {block: state_name}}``
#: pose override (blocktree slice 2's get-time posing rung,
#: :func:`_state_arg_map`/:func:`_apply_state_arg`) — se's discrete-domain
#: analogue of cad's ``CadHandler._state_arg`` continuous joint state.
#: ``tree``/``block`` so a posed block's own summary/record reads
#: correctly; ``clearance`` so a posed pair can be probed for clash the
#: same way an unposed one already is (the plan's "posed in either,
#: probed for clash in each"). Deliberately NOT ``drc`` — wiring per-state
#: clash into its own findings is a later round (docs/backlog/
#: blocktree-library-build-plan.md §Slice 2, "leave drc.py alone" this
#: round) — nor any other view; se has no ``view='sweep'`` at all yet.
_STATE_VIEWS = frozenset({"", "tree", "block", "clearance", "chain", "drc"})

#: ``view='inspect'``'s arg grammar (the structure kind's, one definition).
_INSPECT_ARGS = inspectview.INSPECT_ARGS

#: Every ``get(kind='se')`` view's accepted ``args=`` keys — the single
#: source :func:`_vet_view_args` checks a caller's ``args`` dict against
#: (nm's ``_VIEW_ARGS`` transferred by the merge, extended to se's views).
#: Only a view listed here gets checked at all; an unrecognized ``view=``
#: falls through to the plain "unknown se view" error unchanged, from
#: :meth:`SeHandler.get`.
_VIEW_ARGS: dict[str, frozenset[str]] = {
    "completion": frozenset({"shown_design_token"}),
    "completion_digest": frozenset({"shown_design_token"}),
    "": frozenset({"state"}),
    "tree": frozenset({"state"}),
    "block": frozenset({"block", "name", "state"}),
    "report": frozenset({"block"}),
    "catalogue": frozenset({"block"}),
    "surface_deviation": frozenset({"block", "name", "target", "z_offset_A"}),
    "ports": frozenset(),
    "connects": frozenset(),
    "topology": frozenset(),
    "chain": frozenset({"state"}),
    "export": frozenset({"format"}),
    "cut": frozenset({"format"}),
    "measures": frozenset(),
    "revisions": frozenset(),
    "branches": frozenset(),
    "diff": frozenset({"against"}),
    "provenance": frozenset({"margin"}),
    "contracts": frozenset(),
    "datums": frozenset(),
    "pockets": frozenset(),
    "ray": frozenset(
        {
            "name",
            "from",
            "against",
            "block",
            "origin",
            "direction",
            "length",
            "fields",
            "step",
            "reach",
            "frame",
            "kind",
            "bundle",
        }
    ),
    "rays": frozenset(),
    "inspect": frozenset({"block", *_INSPECT_ARGS}),
    "suggest_checks": frozenset(),
    "validate": frozenset({"previous", "load_cases"}),
    "clearance": frozenset(
        {"a", "b", "state", "previous", "sweep", "pocket_gap_A", "lining", "cargo_A3"}
    ),
    "sites": frozenset(
        {
            "block",
            "a",
            "b",
            "face",
            "exposure_A",
            "pocket_gap_A",
            "limit",
            "page",
            "page_size",
        }
    ),
    "sweep": frozenset(),
    "stations": frozenset({"walker", "cursor", "target"}),
    "pick": frozenset({"block", "atom", "token"}),
    "surface": frozenset(
        {"block", "charge", "multiplicity", "scale", "density", "format"}
    ),
    "drc": frozenset({"state", "previous", "load_cases"}),
    "trace": frozenset({"atom", "atoms", "frame", "touched", "against", "block"}),
    "parameterize": frozenset({"frame", "arg"}),
    "kinematics": frozenset(),
    "joints": frozenset(),
    "bom": frozenset(),
    "order": frozenset(),
    "fasten": frozenset(),
    "fit": frozenset({"recompute"}),
    "interview": frozenset(),
    "freedom": frozenset(),
    "assembly_check": frozenset(),
    "stability": frozenset({"load_cases", "bistable"}),
    "mechanics": frozenset(),
    "literature": frozenset({"block"}),
    "fret": frozenset(),
    "flow": frozenset(
        {
            "block",
            "inlet",
            "outlet",
            "dv",
            "n",
            "nx",
            "frames",
            "profile",
            "zplane",
            "seed",
            "seed_z",
            "alpha",
            "mu",
            "rho",
            "dp",
            "u0",
            "particle_d",
            "rho_p",
            "molecular_d",
            "mean_free_path",
            "format",
        }
    ),
    # view='links': limit/cursor page the shared link table (gr627629)
    "links": frozenset({"limit", "cursor"}),
    "print": frozenset({"block", "fmt", "path", "scale"}),
    "fab": frozenset(),
    "ops": frozenset({"offset", "limit", "page", "page_size"}),
}
assert {v for v, keys in _VIEW_ARGS.items() if "state" in keys} == _STATE_VIEWS

#: args keys every view accepts — display knobs, not view inputs.
#: ``prefunits`` (``"nm,deg,kg"`` or a ``{dimension: unit}`` map) overrides
#: the sticky ``meta.prefunits`` for this call's rendered quantities.
_GLOBAL_ARGS = frozenset({"prefunits"})


def _meta_prefunits(meta: Any) -> dict[Dimension, str]:
    """The sticky ``meta.prefunits`` on a ref, resolved to the canonical
    ``{dimension: symbol}`` — corrupt stored prefs read as absent (they
    are a display knob, not data; a get must not fail over one)."""
    if not isinstance(meta, dict) or meta.get("prefunits") is None:
        return {}
    try:
        return parse_prefunits(meta["prefunits"], arg_name="meta.prefunits")
    except BadInput:
        return {}


def _vet_view_args(view: str, args: dict[str, Any] | None) -> None:
    """Reject any ``args=`` key a view doesn't accept — loudly, rather
    than silently ignoring it (gripe 334766: ``args={'state': ...}`` used
    to be accepted and dropped on every view, returning a confident answer
    over the wrong (or just the default) geometry with no error at all).
    ``state`` poses declared block states (blocktree slice 2) on the views
    listed in :data:`_STATE_VIEWS`; elsewhere it still gets its own
    pointed message rather than a generic "unknown key", since a caller
    reaching for it on, say, ``view='drc'`` is reaching for a real
    capability that just isn't wired there yet. Checked against
    :data:`_VIEW_ARGS` — the same table both this function and every
    ``view=`` branch above implicitly agree on, so an accepted key can
    never silently drift out of sync with what a view actually reads."""
    if not args:
        return
    allowed = _VIEW_ARGS.get(view)
    if allowed is None:
        return  # unrecognized view — the dispatch above raises its own error
    unknown = sorted(set(args) - allowed - _GLOBAL_ARGS)
    if not unknown:
        return
    accepted = ", ".join(sorted(allowed | _GLOBAL_ARGS))
    if "state" in unknown:
        supported = ", ".join(sorted(f"{v or 'tree'!r}" for v in _STATE_VIEWS))
        raise BadInput(
            f"state is not supported on view={view or 'tree'!r} — declared "
            f"block states pose on view={supported} only",
            next=f"accepted args for view={view or 'tree'!r}: {accepted}",
        )
    raise BadInput(
        f"unknown args key(s) {unknown} for view={view or 'tree'!r}; "
        f"accepted: {accepted}"
    )


def _apply_state_arg(
    tree: SeTree, resolved: dict[str, design_states.BlockState]
) -> None:
    """Mutate ``tree`` in place so every downstream view reads the posed
    geometry — TRANSIENT, for this one ``get`` only: the tree is a fresh
    load discarded at the end of the call (nothing here ever reaches
    ``save_tree``; the persistent counterpart is the ``set_current_state``
    op, materialized by :func:`_materialize_states`).

    Envelope: the state's own (``None`` = unchanged, the block keeps its
    default). Ports: ``port_pose_overrides``, keyed by port name
    (vetted at ``declare_states`` time,
    :func:`~precis_se.ops._vet_port_pose_overrides`) —

    * ``direction`` replaces the port's direction outright (already
      unit-normalized at write time);
    * ``pose``/``rot`` are a rigid DELTA in the block frame: the
      translation adds to the port's own origin, the rotation composes on
      top of the port's own frame.

    A delta on a port whose own :attr:`~precis.blocktree.types.Port.pose`
    is ``None`` is **not** applied — the pose stays null and the
    consumers keep their envelope approximation, because there is no
    origin to displace and inventing one (implicitly ``[0,0,0]``) would
    manufacture a position the design never declared. The state row still
    shows the raw override JSON, so the intent is visible either way.

    An override naming a port the block doesn't currently have is skipped
    rather than raised — the same read-time honesty a dangling reference
    gets elsewhere in se; wiring a checker for it is drc.py's job, out of
    scope this round.

    Walker states (``se-walker-light-protocol``) add two facets, applied
    in this order: the state's stored **pose** first (the block's own
    parent-relative ``{xyz, rot}``, written by ``relax_chain(state=)``;
    world poses are recomposed so children follow), then the states'
    merged **occupancy**, which rewrites the tree's domain rows for this
    read (:func:`precis_se.chain.occupancy.apply_occupancy`) so pairing,
    the chain findings and ``view='chain'`` all report the station."""
    posed = False
    for name, state in resolved.items():
        node = tree.blocks[name]
        if state.pose is not None:
            xyz = state.pose.get("xyz")
            rot = state.pose.get("rot")
            if xyz is not None:
                node.local_pose = [float(v) for v in xyz]
            if rot is not None:
                node.local_rot = [float(v) for v in rot]
            node.posed_by_state = state.name  # read-time marker (gr458145)
            posed = True
        if state.envelope is not None:
            node.envelope = state.envelope
        for port_name, override in (state.port_pose_overrides or {}).items():
            port = node.ports.get(port_name)
            if port is None or not isinstance(override, dict):
                continue
            direction = override.get("direction")
            if direction is not None:
                port.direction = list(direction)
            _apply_port_delta(port, override)
    if posed:
        compose_world_pose(tree)
    occupancy = merged_occupancy(resolved)
    if occupancy:
        tree.domains = se_chain_occupancy.apply_occupancy(tree.domains, occupancy)


def _apply_port_delta(port: PortSpec, override: dict[str, Any]) -> None:
    """Apply one state's rigid ``pose``/``rot`` delta to ``port``, in the
    block's local frame. No-op for a pose-less port (see
    :func:`_apply_state_arg`) — R2 (docs/backlog/
    port-rotation-and-lever-composition.md) checks that precondition
    itself: :func:`precis_se.validate.port_override_unapplied_findings`
    (write-time echo) and a pose-less port's ``view='kinematics'`` row
    (:mod:`precis_se.kinematics`). Rotation composes through the cad
    kernel's own transforms rather than a second Euler implementation
    here — a null port ``rot`` reads as zeros, and the composed matrix
    goes back to Euler radians via
    :func:`~precis.cad.vec.euler_rad_from_matrix`.

    Frame: the delta rotation is expressed in the BLOCK frame — the same
    frame the ``pose`` delta is added in — so the result is
    ``R_delta @ R_port`` (a hinge swinging the port about a block axis),
    NOT the port-local ``R_port @ R_delta`` that a scene mate's spin uses.
    Off-axis base + delta pairs do not commute, so the order is pinned by
    a multi-axis test, not just the single-axis ones. The matrix
    arithmetic itself is :func:`precis_se.kinematics.compose_port_rot` —
    factored out there (not here) so :mod:`precis_se.kinematics` can read
    the composed matrix directly, without this function's Euler
    round-trip, and the two can never drift onto different arithmetic."""
    delta_pose = override.get("pose")
    delta_rot = override.get("rot")
    if (delta_pose is None and delta_rot is None) or port.pose is None:
        return
    if delta_pose is not None:
        port.pose = [p + float(d) for p, d in zip(port.pose, delta_pose, strict=True)]
    if delta_rot is not None:
        composed_R = se_kinematics.compose_port_rot(port.rot, delta_rot)
        # ``-0.0`` is what the arcsin/arctan2 round trip hands back for an
        # untouched axis; it compares equal to zero but RENDERS as "-0",
        # which reads like a real (tiny, negative) angle. Normalize once,
        # here, rather than teaching every renderer about it.
        port.rot = [0.0 if x == 0.0 else x for x in cad_euler_rad(composed_R)]


def _kinematics_row(row: se_kinematics.KinematicsRow) -> dict[str, str]:
    """One ``view='kinematics'`` table row, formatted (:meth:`SeHandler.
    _render_kinematics`) — the three-way note (module docstring of
    :mod:`precis_se.kinematics`): ``no pose`` (the precondition failed —
    never confused with a real ``—``), ``— (no change)`` (a real
    comparison, the frame just didn't move), or the sourced ``step_angle``
    provenance / its disagreement with the derived angle."""
    if row.no_pose:
        return {
            "block": row.block,
            "transition": row.transition,
            "port": row.port,
            "axis": "no pose",
            "angle": "no pose",
            "arm (envelope)": "—",
            "tip": "—",
            "step_angle": "—",
            "note": "no pose",
        }
    if row.axis is None:
        axis_str = "—"
        angle_str = "—"
        note = "— (no change)"
    else:
        axis_str = " ".join(f"{c:.3f}" for c in row.axis)
        angle_str = format_quantity(row.angle_rad, "angle")
        if row.disagree:
            note = "sourced step_angle disagrees"
        elif row.step_angle_source:
            note = row.step_angle_source
        else:
            note = "—"
    return {
        "block": row.block,
        "transition": row.transition,
        "port": row.port,
        "axis": axis_str,
        "angle": angle_str,
        "arm (envelope)": (
            "—" if row.arm_m is None else format_quantity(row.arm_m, "length")
        ),
        "tip": "—" if row.tip_m is None else format_quantity(row.tip_m, "length"),
        "step_angle": (
            "—"
            if row.step_angle_rad is None
            else format_quantity(row.step_angle_rad, "angle")
        ),
        "note": note,
    }


def _clearance_verdict(gap: float, resolution: float) -> str:
    """Verdict for a signed gap, honest about the query's own resolution.

    ``resolution`` is :attr:`~precis.cad.relate.ClearanceResult.resolution`
    — a fraction of the smaller block's size, so the band means the same
    thing whatever the design is drawn in. A gap inside it is *not* clear
    and *not* interference: the query cannot tell (gr334763 — printing an
    unqualified "clear" for a sub-resolution gap is how a real
    interpenetration read as clearance)."""
    if gap < -resolution:
        return "interference"
    if abs(gap) <= resolution:
        return "≈ touching (within resolution)"
    return "clear"


@dataclass
class _PairClearance:
    """One pairwise clearance query's result, already reduced to display
    units (metres) — the shared payload both the targeted ``view='clearance'``
    render and the no-args all-pairs digest build their output from."""

    a_name: str
    b_name: str
    gap_m: float
    resolution_m: float
    verdict: str
    witness_m: list[float]
    #: which path measured it — ``"envelope"`` (cad kernel SDF) or
    #: ``"atoms"`` (structure-bound vdW); the digest shows it so the two
    #: verdict vocabularies can't be misread as one scale.
    via: str = "envelope"


class _ClearanceUnavailable(Exception):
    """A clearance query between two named blocks could not run — no
    effective envelope on one side, incompatible scales, or a corrupt
    stored envelope. Raised by :func:`_pair_clearance` only; the targeted
    ``view='clearance'`` (explicit ``a=``/``b=``) re-raises this as
    ``BadInput`` since the caller asked about that one pair specifically,
    while the no-args all-pairs digest catches it and renders a one-line
    skip note instead — a survey shouldn't abort on one bad pair."""


def _pair_clearance(
    tree: SeTree,
    a_name: str,
    b_name: str,
    bound_full_scenes: Mapping[str, Any] | None = None,
) -> _PairClearance:
    """Signed minimum gap between two named blocks. Two paths, chosen by
    what the blocks are bound to: **both structure-bound** (atomic mode)
    measures atom-to-atom with van der Waals radii in Å
    (:mod:`precis_se.atomic.clearance` — the valve spec's clearance stub);
    anything else measures the envelope SDF
    (:func:`precis.cad.relate.clearance`, the exact-sign CSG SDF at
    metres — nm's ``_render_clearance`` transferred; its shaft-in-bored-hub
    case is literally se's hub-through-wheel interface). **Nested blocks
    v1**: a block's envelope is its own only — a child's envelope is never
    unioned into its parent's; array members are not expanded (the array
    node is posed once, at its own pose).

    Raises ``NotFound`` for an unknown block name, and
    :class:`_ClearanceUnavailable` for any condition that keeps the query
    from running at all (see that class's docstring)."""
    a_node = tree.blocks.get(a_name)
    if a_node is None:
        raise NotFound(no_block_msg(tree, a_name))
    b_node = tree.blocks.get(b_name)
    if b_node is None:
        raise NotFound(no_block_msg(tree, b_name))

    # gr514241: a template is a library part, never placed — its stored
    # pose (usually the origin) would measure a phantom part. Its
    # instances carry the real geometry.
    tmpl = template_names(tree)
    for name in (a_name, b_name):
        if name in tmpl:
            raise _ClearanceUnavailable(
                f"block {name!r} is a template (library part), not a "
                "placed part — query one of its instances instead "
                "(view='tree' lists the design's templates)"
            )

    if se_atomic_clearance.is_atomic_pair(a_node, b_node):
        hit = se_atomic_clearance.pair_gap_m(a_node, b_node, bound_full_scenes or {})
        if hit is None:
            raise _ClearanceUnavailable(
                f"blocks {a_name!r} and {b_name!r} are structure-bound, but "
                "a bound structure is missing or has no atoms — the atomic "
                "clearance path can't measure this pair"
            )
        gap_m, verdict, witness_m = hit
        verdict = se_atomic_clearance.pair_relation(tree, a_name, b_name) or verdict
        return _PairClearance(
            a_name=a_name,
            b_name=b_name,
            gap_m=gap_m,
            resolution_m=0.0,
            verdict=verdict,
            witness_m=witness_m,
            via="atoms",
        )

    envelopes: dict[str, str] = {}
    for name, node in ((a_name, a_node), (b_name, b_node)):
        env = effective_envelope(tree, node)
        if not env:
            raise _ClearanceUnavailable(
                f"block {name!r} has no effective envelope — set one "
                "(set_envelope, or instance a block that has one) before "
                "requesting clearance"
            )
        envelopes[name] = env

    design = CadDesign()
    # Out-of-band designs (nanoscale, planetary) are normalized into kernel
    # units at this seam — the kernel's tolerances are absolute in the
    # numbers it is handed (see validate.kernel_scale); results divide back
    # to metres below.
    scale = se_validate.kernel_scale(
        (envelopes[a_name], a_node), (envelopes[b_name], b_node)
    )
    if scale is None:
        raise _ClearanceUnavailable(
            f"blocks {a_name!r} and {b_name!r} differ too much in size to "
            "share one clearance query (the SDF grid cannot resolve both "
            "bodies at once) — cross-scale seating is a v1 limit; check "
            "each block against a similar-sized neighbour instead"
        )
    for name, node in ((a_name, a_node), (b_name, b_node)):
        if (
            se_validate._posed_component(design, name, envelopes[name], node, scale)
            is None
        ):
            # A stored-but-now-invalid envelope (hand-corrupted data) must
            # surface as a legible message, not a raw traceback — the
            # write path validates via the same parser, but this is a
            # read-time re-check over whatever is actually stored. Re-run
            # the parse/build here purely to name the cause (the seam's
            # shared helper swallowed it into its None).
            try:
                cad_dsl.build_config(envelopes[name])
                cause = "parsed, but its solid is degenerate at this scale"
            except (cad_dsl.DslError, ValueError) as exc:
                cause = str(exc)
            raise _ClearanceUnavailable(
                f"block {name!r} has an invalid envelope {envelopes[name]!r}: {cause}"
            )
    result = cad_relate.clearance(design, a_name, b_name)
    # Verdict thresholds live in kernel space — judge the RAW gap against
    # the RAW resolution; dividing first would re-break nanoscale. Display
    # converts both back to metres below.
    verdict = _clearance_verdict(result.gap, result.resolution)
    return _PairClearance(
        a_name=a_name,
        b_name=b_name,
        gap_m=result.gap / scale,
        resolution_m=result.resolution / scale,
        verdict=verdict,
        witness_m=[float(x) / scale for x in result.point],
    )


def _render_pair_clearance(tree: SeTree, pc: _PairClearance) -> str:
    lines = [f"# clearance: {pc.a_name!r} vs {pc.b_name!r}"]
    lines.append(f"gap: {format_quantity(pc.gap_m, 'length')}  ({pc.verdict})")
    lines.append(
        f"resolution: ±{format_quantity(pc.resolution_m, 'length')} (scale-relative)"
    )
    lines.append(f"witness point: [{_fmt3(pc.witness_m)}] m")
    for name in (pc.a_name, pc.b_name):
        kids_with_env = [
            c.name
            for c in tree.blocks.values()
            if c.parent == name and effective_envelope(tree, c)
        ]
        if kids_with_env:
            lines.append(
                f"note: block {name!r} has children with their own "
                f"envelope(s) ({', '.join(sorted(kids_with_env))}) — v1 "
                f"clearance uses only {name!r}'s own envelope, not a "
                "subtree union (a later increment)"
            )
    return "\n".join(lines)


def _pick_ordinal(atom: Any, labels: list[str], block: str) -> int:
    """``atom`` as a 0-based ordinal: an int (or digit string) is one, any
    other string is a scene label — the form a finding prints."""
    if isinstance(atom, int) and not isinstance(atom, bool):
        return atom
    text = str(atom).strip()
    if text.isdigit():
        return int(text)
    if text in labels:
        return labels.index(text)
    raise se_pick.PickError(
        f"the structure bound to {block!r} has no atom labelled {text!r} — "
        "pass a 0-based ordinal or a label from the structure's own listing"
    )


def _combo_label(
    domain_names: list[str], combo: tuple[design_states.BlockState, ...]
) -> str:
    return ", ".join(
        f"{name}={s.name}" for name, s in zip(domain_names, combo, strict=True)
    )


#: One block's un-posed sweep baseline: its envelope, plus each port's
#: ``(direction, pose, rot)`` — every field :func:`_apply_state_arg` can
#: touch. A ``pose``/``rot`` override is a *delta* (it accumulates), so
#: missing one here would silently compound across combinations rather
#: than merely leaking one.
_PortBaseline = dict[
    str, tuple[list[float] | None, list[float] | None, list[float] | None]
]
_BlockBaseline = tuple[str | None, _PortBaseline, list[float], list[float]]


@dataclass
class _SweepBaseline:
    """The un-posed sweep baseline: per state-carrying block its envelope,
    ports and parent-relative pose (a walker state's stored pose replaces
    it), plus the design's domain rows as declared (a walker state's
    occupancy rewrites them)."""

    blocks: dict[str, _BlockBaseline]
    domains: list[Any]


def _snapshot_sweep_domain(tree: SeTree, domain_names: list[str]) -> _SweepBaseline:
    """Each state-carrying block's UN-posed envelope + per-port
    direction/pose/rot, before the sweep touches anything — the base every
    combination resets to (:func:`_pose_sweep_combo`) so combo *i+1* never
    inherits combo *i*'s overrides, and the tree is restored to exactly
    this once the sweep is done (the loaded tree is discarded at the end of
    ``get`` regardless, but a mid-call reader — e.g. a future finding that
    runs after this one in the same call — must not see a stale posed
    state)."""
    return _SweepBaseline(
        blocks={
            name: (
                tree.blocks[name].envelope,
                {
                    p: (
                        list(port.direction) if port.direction is not None else None,
                        list(port.pose) if port.pose is not None else None,
                        list(port.rot) if port.rot is not None else None,
                    )
                    for p, port in tree.blocks[name].ports.items()
                },
                list(tree.blocks[name].local_pose),
                list(tree.blocks[name].local_rot),
            )
            for name in domain_names
        },
        domains=list(tree.domains),
    )


def _restore_sweep_domain(tree: SeTree, originals: _SweepBaseline) -> None:
    for name, (env0, ports0, local_pose, local_rot) in originals.blocks.items():
        node = tree.blocks[name]
        node.envelope = env0
        node.local_pose = list(local_pose)
        node.local_rot = list(local_rot)
        for port_name, (direction, pose, rot) in ports0.items():
            port = node.ports.get(port_name)
            if port is None:
                continue
            port.direction = None if direction is None else list(direction)
            port.pose = None if pose is None else list(pose)
            port.rot = None if rot is None else list(rot)
    tree.domains = list(originals.domains)
    compose_world_pose(tree)


def _pose_sweep_combo(
    tree: SeTree,
    originals: _SweepBaseline,
    domain_names: list[str],
    combo: tuple[design_states.BlockState, ...],
) -> None:
    """Reset every state-carrying block to its snapshot, then pose this ONE
    combination via :func:`_apply_state_arg` — the same transient posing
    surface ``args={'state': ...}`` already uses, reused rather than
    reinvented."""
    _restore_sweep_domain(tree, originals)
    state_map = dict(zip(domain_names, combo, strict=True))
    _apply_state_arg(tree, state_map)


#: ``get``'s view roster, grouped by family — the ``next=`` hint on an
#: unknown ``view=``. Every dispatched view appears exactly once; the
#: families keep the ~45 names scannable (gr514236: the old one-line
#: ~50-view wall named everything and was findable in nothing).
_VIEW_FAMILIES: tuple[tuple[str, str], ...] = (
    (
        "shape",
        "tree block ports connects topology chain datums pockets surface_deviation",
    ),
    (
        "records",
        "completion completion_digest report catalogue measures contracts "
        "provenance revisions branches diff interview freedom ops links "
        "export cut trace parameterize joints",
    ),
    (
        "checks",
        "validate drc clearance sites sweep stations pick stability "
        "assembly_check mechanics kinematics surface flow fret fit "
        "suggest_checks",
    ),
    ("build", "bom order fasten print fab ray rays inspect literature"),
)

#: Every view name in :data:`_VIEW_FAMILIES` — difflib's candidate list
#: for the nearest-match suggestion.
_VIEWS_ALL = sorted({v for _fam, names in _VIEW_FAMILIES for v in names.split()})

#: Words a caller reaches for when they want the connects/joints table
#: under a near-miss spelling — these get a pointed answer naming the
#: real view instead of the roster. ('joints' IS a real view — the
#: joint vocabulary, gr518167.)
_CONNECT_LIKE_VIEWS = frozenset({"connect", "joint"})


def _unknown_view_next(v: str) -> str:
    """The ``next=`` for an unrecognized ``view=`` (gr514236). Connects
    and joints get a pointed answer naming where they actually render.
    Anything else gets the closest real view name plus
    :data:`_VIEW_FAMILIES` — every view, one line per family, instead of
    the old ~50-view single-line wall."""
    if v in _CONNECT_LIKE_VIEWS:
        return (
            "view='connects' is the whole-design connects/joints table; "
            "per-port peers also show in view='ports' (the 'peer' column) "
            'and per-block in view=\'block\' "block": "<block>"; '
            "view='clearance' with no args is the all-pairs CONNECTS digest"
        )
    nearest = get_close_matches(v, _VIEWS_ALL, n=1, cutoff=0.0)
    roster = "\n".join(
        f"{fam}: " + " ".join(f"view={n!r}" for n in names.split())
        for fam, names in _VIEW_FAMILIES
    )
    if nearest:
        return f"did you mean view={nearest[0]!r}?\n{roster}"
    return roster
