"""SeHandler — the ``se`` (structural envelope) kind.

An ``se`` design is a slug-addressed ref whose content is a **block tree**
(:mod:`precis_se.ops`/:mod:`precis_se.persist`) — nested building blocks
with cad-DSL spatial envelopes in **metres**, rough poses, read-time
template instancing, first-class linear/polar **arrays**, and the L2
invariant tier: joints (kinematic class × mechanism —
:mod:`precis_se.joints`), named measures with tolerance relations
(:mod:`precis_se.measures`), and loads; slice 4's interrogation ledger
(:mod:`precis_se.notes`) and design-freedom vocabulary (interval
measures, ``origin: user|proposed|generated``, relation ``scale``, the closed unit
registry — :mod:`precis_se.freedom`). Maps onto the verbs as of this
round (se slices 1-3 + 4's store half, me694842 "Ship
order"):

- ``put``    — create/replace a design from a JSON payload
  ``{description?, ops: [...]}`` (``id=`` the design slug). A re-put
  soft-retires the prior blocks and reinserts the new tree (the
  ``structure`` re-put shape). The store-aware ops (the atomic mode's
  ``bind_structure``/``unbind_structure``/``generate``, plus ``realize``)
  are intercepted before the pure ops table sees them —
  :func:`precis_se.atomic.apply.apply_ops_with_atomic`, the
  ``import_fragment`` precedent.
- ``edit``   — apply more ops (``ops=`` or ``text=`` JSON) to an existing
  design's live tree.
- ``get``    — list designs (no ``id``), a design's nested tree TOC
  (``id=slug``, the default view — siblings in connect order when
  any connect joins them, else alphabetical), one block's full record
  (``view='block'``, ``args={'block': ...}``), every block's ports with
  each port's connect peer (``view='ports'``), measures + stack-up (``view='measures'`` —
  :mod:`precis_se.measures`), the deterministic datum ranking and which
  measures hang off each datum (``view='datums'`` —
  :mod:`precis_se.datums`), every pocket's regions with their measure
  specs (``view='pockets'`` — :mod:`precis_se.pockets`), feasibility findings with the
  filled-fraction honesty header (``view='validate'`` —
  :mod:`precis_se.validate`), the signed envelope gap between two blocks
  (``view='clearance'``, ``args={'a': ..., 'b': ...}``, the cad kernel
  at metres — the nm clearance view's design, transferred; omit ``args``
  for an all-pairs digest over the design's CONNECTS, worst gap first),
  "does anything collide in ANY declared state" swept across the cross
  product of every state-carrying block's own states (``view='sweep'`` —
  blocktree slice 2's discrete-domain mirror of cad's continuous-joint
  sweep; :func:`precis_se.validate.envelope_overlaps` re-run per
  combination, combo count budget-bounded and never silently truncated),
  or the
  graph-tier DRC report (``view='drc'`` — :mod:`precis_se.drc`: joint
  contradictions, mechanism-implied demands, unresolvable relations,
  the declared-vs-derived axis-travel probe), the bought-item rollup
  (``view='bom'`` — :mod:`precis_se.bom`: quantities multiplied through
  the tree's array multiplicities, priced and massed from the
  ``component`` kind's own spec values), the "what do I order" report
  (``view='order'`` — :mod:`precis_se.order`: the instanced tree walked to
  purchasable leaves and bought-whole assemblies, merged with explicit BOM
  lines, plus a to-make table for the rest), the interrogation ledger with
  open questions first (``view='interview'`` — :mod:`precis_se.notes`),
  or the what-is-still-undecided report (``view='freedom'`` —
  :mod:`precis_se.freedom`, DRC's honest counterpart). The atomic mode
  adds two (:mod:`precis_se.atomic.render`): advisory L4 mechanics
  ceilings (``view='mechanics'``) and a deterministic paper query over the
  design's own vocabulary (``view='literature'``, optional
  ``args={'block': ...}``).
- ``delete`` — soft-retire a whole design.
- ``search`` — find designs by intent over each design's one
  ``card_combined`` chunk; ``search_hits`` opts into the cross-kind
  fan-out (``kind='*'``).

Ships live: the kind carries no per-plugin dark switch. An operator who
needs it off uses ``PRECIS_KINDS_DISABLED``, the one general control,
rather than a private per-kind switch. Direct construction (as in tests) is
unaffected by the flag; it only gates the registry.

See `me694842` for the full design. The agent-facing
skill lands last, after behavior exists (ship order step 7 — a skill
describing target state misdirects agents).

**Discrete block states** rent the shared design core
(:mod:`precis.design.states`, not an se-local table — the same mechanism
serves macro bistables and photoswitches/conformers, per that module's A9
hysteresis warning: a state-carrying block's state is not a function of its
parameter vector, so nothing here memoizes by configuration alone).
The op grammar and the transient ``args={'state': ...}`` read are skill
``precis-se-help``'s; the code seams are :func:`_materialize_states` (state
and transition rows are written once ``persist.save_tree`` has minted every
block's uid) and :func:`_apply_state_arg`. A port override applies only to a
port carrying a pose of its own. ``view='sweep'`` budget-bounds the cross
product of states, and :func:`precis.design.states.state_carrying_uids`
decides which blocks enter it. ``SeHandler.edit(turn=)`` stamps the
originating web chat turn onto the revision row; the apply policy by op class
is :mod:`precis_se.web.design_turn`'s.
"""

from __future__ import annotations

import itertools
import json
import logging
import math
import re
import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final

import numpy as np

from precis.blocktree.types import no_block_msg, parse_template_ref
from precis.cad.export import ExportError, needs_field_backend
from precis.cad.vec import as_vec3 as cad_as_vec3
from precis.cad.vec import pose as cad_pose
from precis.cad.vec import rotation as cad_rotation
from precis.design import history as design_history
from precis.design import states as design_states
from precis.dispatch import Hub, InitError
from precis.errors import BadInput, NotFound, Unsupported
from precis.format import render_agent_table
from precis.mcpd.verbcall import render_verb
from precis.protocol import ArgsSpec, Handler, KindSpec
from precis.response import Response
from precis.store._mappers import SEMANTIC_DISTANCE_FLOOR
from precis.utils.next_block import render_next_section
from precis.utils.search_merge import (
    SearchHit,
    distance_as_similarity,
    scores_are_distances,
)
from precis.utils.text import slugify
from precis.utils.units import (
    Dimension,
    capture_used_units,
    format_quantity,
    format_quantity_column,
    format_vector,
    parse_prefunits,
    prefunits_scope,
    sticky_prefunits_scope,
)
from precis_se import bom as se_bom
from precis_se import contracts as se_contracts
from precis_se import datums as se_datums
from precis_se import drc as se_drc
from precis_se import dtree_hints as se_dtree_hints
from precis_se import finding_id as se_finding_id
from precis_se import joints as se_joints
from precis_se import kinematics as se_kinematics
from precis_se import kinematics_drc as se_kinematics_drc
from precis_se import library as se_library
from precis_se import manufacture as se_manufacture
from precis_se import modes as se_modes
from precis_se import mold as se_mold
from precis_se import order as se_order
from precis_se import persist, simp_bridge, workspace_import
from precis_se import pick as se_pick
from precis_se import precedent as se_precedent
from precis_se import printgroup as se_printgroup
from precis_se import printing as se_printing
from precis_se import printscale as se_printscale
from precis_se import stability as se_stability
from precis_se import validate as se_validate
from precis_se.atomic import clearance as se_atomic_clearance
from precis_se.atomic import render as se_atomic_render
from precis_se.atomic import sites as se_atomic_sites
from precis_se.atomic import validate as se_atomic_validate
from precis_se.atomic.apply import PendingJob, apply_ops_with_atomic
from precis_se.chain import drc as se_chain_drc
from precis_se.chain import findings as se_chain_findings
from precis_se.flatpack import checks as se_flatpack_checks
from precis_se.host import SQL_UNDO_MESSAGE, DocumentRevision, NotSetUp, host_of
from precis_se.identity import AmbiguousLabel, block_by_uid, resolve_block
from precis_se.ops import (
    SeBlock,
    SeTree,
    effective_dof,
    effective_envelope,
    effective_ports,
    resolve_template,
    template_names,
)
from precis_se.pocket_realize import PocketRealizeRequest
from precis_se.spatial_needs import implements_meta
from precis_se.state_arg import resolve_state_arg

if TYPE_CHECKING:  # pragma: no cover - typing only
    from precis.store import Store

log = logging.getLogger(__name__)

from precis_se.tree_views import (
    _ATOMIC_PORT_SCHEMA,
    _POSE_PORT_SCHEMA,
    _REV_LABEL_PREFIX,
    _apply_state_arg,
    _array_label,
    _atom_lookup,
    _binding_line,
    _blocks_by_uid,
    _BlockTrace,
    _card_text,
    _catalogue_join_lines,
    _checkpoint_label,
    _ClearanceUnavailable,
    _combo_label,
    _desc_with_relax,
    _envelope_marks,
    _fab_fdm_cell,
    _fab_group_cell,
    _fill_fraction_line,
    _finding_frames,
    _findings_table,
    _fmt3,
    _fmt_envelope,
    _fmt_leak_thresh,
    _group_frame_origin,
    _headline_text,
    _kinematics_row,
    _load_cases_arg,
    _manufacture_lines,
    _measure_row,
    _mesh_checks_not_run_line,
    _meta_prefunits,
    _mode_line,
    _opt_text,
    _pair_clearance,
    _PairClearance,
    _payload,
    _pick_ordinal,
    _port_cells,
    _pose_sweep_combo,
    _render_branch_result,
    _render_chain,
    _render_connects,
    _render_datums,
    _render_fasten,
    _render_freedom,
    _render_fret,
    _render_group_block,
    _render_group_summary,
    _render_interview,
    _render_measures,
    _render_pair_clearance,
    _render_pockets,
    _render_ports,
    _render_print_block,
    _render_print_summary,
    _render_stability,
    _render_topology,
    _render_tree,
    _restore_sweep_domain,
    _short,
    _shows_atomic_ports,
    _shows_port_poses,
    _snapshot_sweep_domain,
    _split_atom_ref,
    _stackup_rows,
    _stored_report_lines,
    _summary_skips_mesh_checks,
    _tightening_echo,
    _trace_context,
    _unknown_view_next,
    _vet_put_payload,
    _vet_view_args,
    _withheld_edge_store,
    validate_digest,
)


def validate_findings(
    store: Store,
    tree: SeTree,
    ref_id: int,
    load_cases: list[se_stability.LoadCase] | None = None,
    deadline: float | None = None,
) -> list[Any]:
    """Every ``view='validate'`` finding (pure + store-aware + atomic),
    shared with ``view='drc'``'s validate digest, the put/edit reply digest
    and the ``/se/<slug>`` page so none disagree about what validate found.
    ``load_cases`` layers named cases onto the sign-aware completeness
    rule (the complementarity bridge; the stored ``objectives.force``
    field is always the implicit ``'declared'`` case). ``deadline`` (a
    ``time.monotonic()`` timestamp — :data:`precis_se.validate.
    VALIDATE_VIEW_BUDGET_S` bounds the whole view, gr529278) pre-empts
    each later stage once it has passed: the stage is reported as
    ``check_not_run`` ("not run: budget exceeded") rather than started."""

    def expired() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    findings = list(
        se_validate.validate(tree, load_cases=load_cases, deadline=deadline)
    )
    if expired():
        findings.append(se_validate.not_run_finding("port_override_unapplied"))
    else:
        findings.extend(
            se_validate.port_override_unapplied_findings(store, tree, ref_id)
        )
    if expired():
        findings.append(se_validate.not_run_finding("atomic checks (bound structures)"))
    else:
        bound_scenes, bound_full_scenes = se_atomic_render.hydrate_bound_scenes(
            store, tree
        )
        generated_records = se_atomic_render.bound_generated_records(store, tree)
        chain_records = se_atomic_render.bound_chain_records(store, tree)
        findings.extend(
            se_atomic_validate.validate_atomic(
                tree,
                bound_scenes=bound_scenes,
                bound_full_scenes=bound_full_scenes,
                generated_bound=frozenset(generated_records),
                generated_records=generated_records,
                chain_records=chain_records,
            )
        )
    return findings


#: Sentinel for "the get wrapper did not prefetch the ref" — distinct
#: from ``None`` (prefetch ran and the design is absent, which must
#: raise the same ``NotFound`` a fresh lookup would).
_MISSING: Final = object()


class SeHandler(Handler):
    #: args= keys each verb reads out of ``args`` (gr475332); dispatch
    #: rejects any other key. ``get`` is the union of ``_VIEW_ARGS`` (a test
    #: pins that); ``put`` mirrors ``_PUT_PAYLOAD_KEYS``; ``edit`` reads only
    #: ``ops`` from its payload.
    ARGS: ClassVar[dict[str, ArgsSpec]] = {
        "get": ArgsSpec(
            {
                "state",
                "name",
                "block",
                "target",
                "z_offset_A",
                "format",
                "a",
                "b",
                "walker",
                "shown_design_token",
                "cursor",
                "atom",
                "token",
                "fmt",
                "max_steps",
                "path",
                "previous",
                "scale",
                "load_cases",
                "bistable",
                "sweep",
                "pocket_gap_A",
                "face",
                "exposure_A",
                "lining",
                "cargo_A3",
                "against",
                "from",
                "kind",
                "bundle",
                "origin",
                "direction",
                "length",
                "fields",
                "step",
                "reach",
                "margin",
                "limit",
                "offset",
                "page",
                "page_size",
                "atoms",
                "frame",
                "touched",
                "charge",
                "multiplicity",
                "density",
                "inlet",
                "outlet",
                "dv",
                "n",
                "nx",
                "frames",
                "arg",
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
                "prefunits",
                "recompute",
                # view='inspect' (precis.structure.inspectview.INSPECT_ARGS)
                "probe",
                "with",
                "axis",
                "normal",
                "pitch",
                "radius",
                "profile_samples",
                "events",
                "nominal",
                "ratio",
                "method",
                "grid",
                "radii",
            }
        ),
        "put": ArgsSpec({"description", "ops", "scenario", "prefunits"}),
        "edit": ArgsSpec({"ops", "prefunits"}),
    }

    #: ``edit(id=[...])`` repeats the same ops per id in one transaction
    #: (gr514482) — every write goes through the store, so atomic() covers it.
    edit_id_list: ClassVar[str] = "repeat"

    spec: ClassVar[KindSpec] = KindSpec(
        kind="se",
        plugin_api=1,  # precis.protocol.PLUGIN_API this model is built for
        title="Structural envelope",
        description=(
            "A scale-agnostic structural/space-planner design (precis-se "
            "plugin — the one design kind from nano to macro): nested blocks with "
            "cad-DSL envelopes in METRES, poses, read-time template "
            "instancing, and first-class arrays. put/edit take typed ops "
            "(add_block/instance_block/array_block/set_pose/set_envelope/"
            "remove_block/add_port/remove_port/update_port/set_port_pose/connect/disconnect/"
            "set_joint/set_load/add_measure/set_measure/remove_measure/"
            "add_pocket/set_pocket/remove_pocket/"
            "add_ray/set_ray/remove_ray/observe_ray/"
            "set_mode/set_material/set_binding/add_bom/remove_bom/add_note/"
            "remove_note/formfind/declare_threading/remove_threading/"
            "declare_dof/clear_dof/bind_structure/unbind_structure/"
            "generate/realize/set_build_frame/clear_build_frame/"
            "set_chromophore/set_optical_link/set_optics/"
            "declare_states/declare_transitions/set_current_state/"
            "declare_helix/declare_strand/add_domain/unpair/remove_domain/"
            "fill_complement/clear_chain/layout_chain/import_trace); "
            "undo (edit only, sole op) restores the previous save of design.json "
            "on a store with history. Pass an integer in 'to' to restore that save. "
            "import_workspace(workspace=, run={relpath:text} OR "
            "staged=<sha256>, files?=, dry_run?=, "
            "target?='design'|'fork') — edit-only, the sole op "
            "of its call — imports a workspace run's out/ tree into the "
            "design (precis-workspace-help); workspace_upload_link(ttl_s?=) "
            "mints the single-use POST URL whose answer feeds 'staged'; "
            "declare_helix block= n_units= (bp) + lattice='honeycomb'|"
            "'square' row= col= OR path={'waypoints':[[x,y,z],…]} declares "
            "the block to BE a helix (nucleic='DNA'|'RNA', phase0=, "
            "min_bend_radius=, min_gap= — lengths need units); "
            "import_trace name= source=<PDB/mmCIF text or structure:<slug>> chain?= "
            "start?=/end?= step?='per-residue'|'per-ss-segment' tube_radius?= "
            "imports a protein C-alpha trace as helix block(s) + their tube; "
            "declare_strand block= sequence?= declares a strand, and "
            "add_domain strand= helix= start= end= forward= "
            "loop_before_nt?= geometry?= routes it (pairing is DERIVED from "
            "co-occupancy, never declared); fill_complement strand?= writes "
            "a strand's sequence as its partners' complement; layout_chain block?= "
            "max_seg_len?= materialises a helix's tube as <helix>.s<k> "
            "children; "
            "declare_states block= states=[{'name','envelope'?,"
            "'port_pose_overrides'?,'descr'?}] declares a block's discrete "
            "states (a bistable's {loaded,bonded} or a photoswitch's "
            "{trans,cis}) — port_pose_overrides={port: {'direction'?:"
            "[x,y,z], 'pose'?:[dx,dy,dz], 'rot'?:[rx,ry,rz]}} overrides "
            "that port in the state: direction outright, pose/rot as a "
            "rigid DELTA in the block frame (applied only to a port that "
            "carries a pose of its own); add_port/set_port_pose "
            'pose="[x y z] mm" rot="[rx ry rz] deg" place the port itself '
            "in the block's local frame (rot needs pose); "
            "declare_transitions block= transitions=[{'from_state',"
            "'to_state','driver_kind','driver_ref'?,'params'?}] adds "
            "DIRECTED stimulus-labelled edges (driver_kind: light|"
            "reaction|redox|ph|thermal|mechanical); set_current_state "
            "block= state= PERSISTENTLY poses a block into one of its "
            "declared states. "
            "get lists designs or renders one (view='tree'|'block'|'report'|'catalogue'|'surface_deviation'|"
            "'ports'|'connects'|'topology'|'chain'|'measures'|'revisions'|'datums'|'pockets'|'validate'|"
            "'clearance'|'sweep'|'stations'|'pick'|'surface'|"
            "'drc'|'bom'|'interview'|'freedom'|'stability'|'mechanics'|"
            "'literature'|'fret'|'print'|'fab'; block takes "
            '"block": "<block>"; surface_deviation takes block and uses a matching exact '
            "generated target receipt when target is omitted (legacy data unavailable). "
            "Explicit target.features overrides it, with optional rigid z_offset_A; "
            'stored local Å atoms, no fitting/generation; clearance takes "a": "<a>", "b": "<b>" '
            "and runs the cad kernel's signed-distance gap between two "
            "blocks' posed envelopes, or omit args for an all-pairs "
            "clearance digest over the design's CONNECTS, worst gap "
            "first; view='tree'|'block'|'clearance' additionally take "
            '"state": {"<block>": "<state name>"} — a TRANSIENT '
            "pose override for this read only, never written back (use "
            "set_current_state to persist a pose); view='sweep' takes no "
            "args and checks EVERY combination of every state-carrying "
            "block's declared states at once — does anything collide in "
            "any declared state, reusing the same overlap check as "
            "view='validate', reported per combination, with a hard combo "
            "count budget it names rather than silently truncates); "
            "delete soft-retires; "
            "search finds "
            "by intent, or, with wants=, ranks every library block against "
            "a per-attribute wishlist (never a strict filter — "
            "wants={'stimulus':'light','bistable':True,'joining':'CuAAC'}, "
            "each value a target|[lo,hi]|{'target'?,'min'?,'max'?,'tol'?,"
            "'weight'?}; q= then narrows the candidate designs instead of "
            "filtering). connect wires two 'block.port' endpoints; a "
            "joint= is {'class': rigid|revolute|prismatic|cylindrical|"
            "screw|planar|ball|compliant|captive|axial, 'axis'?, 'mechanism'?: "
            "snap|screw|press|clamp|key|magnet|bearing|bond|integral|fuse|"
            "adhesive|rivet|pin|cable|tensioner|spring, "
            "'params'?}. 'axial' is a pin-ended member whose params "
            "capacity pair decides tie/strut/rod (tension_capacity/"
            "compression_capacity N, free_length m, rate N/m, preload N "
            "tension-positive). Spring connects take params.spring with kind "
            "(compression/extension on axial, torsion on revolute, flexure "
            "on prismatic or revolute), stiffness, preload (default zero) "
            "and travel [min,max] relative to the authored pose. "
            "See view='joints' for units. view='stability' runs Maxwell/Calladine "
            "over the axial members (rigid / mechanism / "
            "prestress-stabilized, self-stress state reported), a "
            "taut/slack load-path section from the active-set "
            "complementarity solve, and, when "
            "any member declares a preload, checks the declared preloads "
            "against the self-stress space (implied forces on the rest "
            "completed and vetted). Load cases are a view-layer "
            'argument: "load_cases": [{"name": "<name>", "loads": {"<block>": ["<x>", "<y>", "<z>"]}}]'
            " adds named cases on top of the "
            "implicit 'declared' case the stored objectives.force field "
            "makes — accepted on view='stability'|'drc'|'validate' (the "
            "sign-aware completeness findings name member and case), and "
            '"bistable": {"member": "a.port—b.port", "trans": "<m>", "cis": "<m>"}'
            " on view='stability' probes whether a "
            "photoswitch member's two free lengths are two stable "
            "equilibria of one structure. The "
            "formfind op solves force-density form-finding over those "
            "members (anchors = objectives.fixed; q_tie/q_strut/q_rod "
            "role defaults +1/-1/+1, per-member q=[{'a','b','q'}] "
            "overrides) and writes the equilibrium poses back stamped "
            "origin='proposed' — by default only already-proposed poses "
            "move; move=[...]|'all' authorizes more. "
            "Loads (set_load): force/torque 3-vectors (N, N·m), duty, "
            "cycles, on blocks or connects; fixed=true|['x','y','z'...] "
            "on a block grounds its translations (stability supports). "
            "Measures (add_measure; "
            "unit m default | count | ratio | deg, or measurand=<taxon "
            "measurand> for any property — charge, contact angle, field; "
            "add_pocket names a set of region selectors (patch:/ring:/"
            "sites:/atoms:) — see precis-se-regions-help) carry tolerance "
            "RELATIONS between named measures ({'source':"
            "'block.measure','scale':<×, default 1>,'offset','tol'} + "
            "hard/soft/gauge); prefer declaring an acceptable SET over "
            "forcing a point: min=/max= declare an interval ('bore ≥ "
            "4mm'), and origin= (user|proposed, also on set_envelope/"
            "set_pose) records whose choice a number is — a proposer "
            "revises its own, treats the user's as contract. "
            "view='measures' shows the stack-up evaluation; "
            "view='freedom' lists what is still undecided and by whom. "
            "add_note keeps the design interview durable (kind=question|"
            "answer|decision|principles, re= links a response to its question, "
            "about= anchors blocks/measures); view='interview' renders "
            "it, open questions first. "
            "view='validate' leads with filled-fraction honesty and "
            "warns on undeclared envelope interpenetration; view='drc' "
            "runs the graph tier (joint contradictions, "
            "mechanism-implied demands, unresolvable relations, "
            "declared-vs-derived axis-travel probe). Envelopes reuse the "
            "cad mini-DSL (e.g. 'cyl:r0.02h0.01' = a 2 cm-radius disc) — "
            "every field beyond a block's name is optional (suggestive "
            "by contract; an empty design reads as unfilled, not done). "
            "A thing BOUGHT is never a block: add_bom hangs a "
            "component/part on a block (block=) or a connect (a=/b=) with "
            "a per-occurrence qty, and view='bom' rolls it up through the "
            "array multiplicities with cost/mass from the component kind. "
            "set_mode assigns how a block gets made ('purchase' and "
            "'atomic' today; fdm/laser/stock-cut/cnc-2.5ax/sla are "
            "recordable intent until their implementers ship); "
            "set_binding points a block at a cad, structure, component, part "
            "or pcb design. A pcb binding reads the board's published profile. "
            "view='drc' reports a changed profile or a mode that conflicts "
            "with the binding. "
            "realize block= mode= mints a block's first implementation: a "
            "stored cad design seeded from its effective envelope (its own "
            "local frame, identity pose), bound (kind='cad') and moded — "
            "deterministic, no LLM guessing; refused on an already-bound "
            "block (unbind first) or an envelope-less one (set_envelope "
            "first); an array/template member realizes through its "
            "template. It never mints fasteners — which hardware to buy "
            "is a design decision. realize strategy='simp' volfrac= "
            "load_at= fixed_at= [pitch= build_dir= round=|open=|close= "
            "max_iter= min_member=] instead enqueues an se_simp job: a SIMP topology "
            "solve over the block's envelope (its objectives.force/fixed "
            "as loads/supports, placed at a face token x+..z- or a posed "
            "port), bound back as a cad design rooted at a field leaf, "
            "build_dir pinned; re-realize mints a sibling cad design, "
            "never overwrites (advisory tier — see precis-se-print-help). "
            "view='print' is the fdm implementer: omit args for one "
            "section per fdm block (mode, realized/unrealized, proposed/"
            'pinned build frame + score, findings); "block": "<block>" '
            "for one block's full orientation-candidate table; "
            "args={'block':...,'fmt':'stl'|'3mf'[,'path':...]} writes the "
            "file in the build frame (manifold3d required). "
            "set_build_frame block= down=[x,y,z] pins a block's print "
            "orientation (view='print' still searches every read and "
            "reports how much worse the pin scores); clear_build_frame "
            "block= removes the pin. set_mode block= mode='fdm/<m>' "
            "intent='model' makes an ancestor block a PRINT GROUP "
            "(members = the blocks below it; no schema): one build frame "
            "scored on the union of the members, one 3MF with an object "
            "per member in world pose, every purchase member printed as "
            "a catalog stand-in (no_stand_in finding when nothing gives "
            "one); a SIMP member pins the group frame (search skipped, "
            "said so); view='fab' collapses the group to one row; "
            "intent='manufacture' is refused, not built yet. "
            "view='fab' is the design's whole "
            "fabrication plan — one row per implementation-bearing block "
            "(any source: purchase/fdm/atomic/unimplemented), qty "
            "through the array multiplicities, status and the handle "
            "that fetches the thing. "
            "ATOMIC MODE (the merged nm kind): a block whose realization "
            "is chemistry binds a structure design and states its L2 "
            "explicitly — declare_threading a through b (a macrocycle on "
            "an axle), declare_dof block= kind=rotational|translational "
            "axis_ports=[p,q] (two of the block's own ports), add_port "
            "expected_element=/expected_hybridization= for the atom a "
            "stub will attach to, and connect kind='bond'|'interaction' "
            "(a bond needs both ports to afford the role — 'covalent' by "
            "default, or objectives={'role':...}); view='topology' shows "
            "the threading pairs and declared dof together. "
            "bind_structure block= design= ports={port: atom} maps a "
            "block's ports onto atoms of a real structure design, gated "
            "by each port's expected_element (unbind_structure clears "
            "it); generate runs a parametric block factory "
            "(generator='cnt'|'fullerene'|'cone'|'cyclodextrin', "
            "params={...}, name=<new block>) — deterministic geometry, no "
            "LLM guessing: it mints and binds the structure design "
            "itself. view='mechanics' renders advisory (never-gating) L4 "
            "ceilings: min-cut tensile between bond-connected blocks, "
            "Euler buckling for tube-shaped generated blocks, harmonic "
            "strain energy vs VSEPR ideal angles — defect-free continuum "
            "estimates, never validate findings. view='literature' builds "
            "a deterministic (no-LLM) paper-search query from a block's "
            "desc/use/name + connect objective vocabulary (or the whole "
            "design's, with no block named) and runs it against the paper "
            "corpus. view='surface' args={'block':...,'charge'?,"
            "'multiplicity'?,'format'?:'json'} paints a bound molecule's "
            "vdW surface with GFN2 point-charge ESP, H-bond and polarity "
            "classes (computed on read; precis-se-regions-help). "
            "The LLM traverses a block tree, never atoms "
            "directly. "
            "OPTICAL DOMAIN (FRET, precis_se.fret): set_chromophore "
            "block= label= dipole=[x,y,z] (block frame) quantum_yield= "
            "lifetime_s= emission=/absorption=[[wavelength_nm,value],...] "
            "attaches a donor/acceptor card to a block (clear=true "
            "removes it); set_optical_link a= b= min_efficiency= "
            "(0,1) [channel=] [reason=] declares an existing connect's "
            "required transfer efficiency (null clears it) — both "
            "endpoints need a chromophore first; set_optics "
            "medium_index= [excitation_nm=] declares the design's "
            "optical context (clear=true removes it; undeclared falls "
            "back to a stated default). view='fret' solves every "
            "chromophore block as a donor against every other at once "
            "(the competing-acceptor branching ratios share one "
            "denominator — never a per-pair number), checks each "
            "declared link's realised efficiency against its "
            "min_efficiency, and flags orientation-nulled/too-close/"
            "negligible declared links plus undeclared crosstalk. "
            "array_block patterns a template block N times "
            "(linear={'count','pitch','axis'} in metres, or "
            "polar={'count','radius','axis'}, axis default +z) — the "
            "block tree stays canonical, members are derived. The "
            "se_propose job, realization and manufacturing modes land in "
            "later slices. The LLM traverses a block tree, never raw "
            "geometry. link records typed relations from the design "
            "(target='kind:identifier', rel= default related-to; "
            "rel='parent' places it into a folder) and view='links' "
            "shows the graph both directions — e.g. link a design to "
            "the quest it serves (rel='serves') or to its sibling "
            "variant."
        ),
        supports_get=True,
        supports_put=True,
        supports_edit=True,
        supports_delete=True,
        supports_search=True,
        supports_search_hits=True,
        supports_tag=True,
        supports_link=True,
        is_numeric=False,
        id_required=False,
        placement="artifact",
        corpus_role="none",
        # The compute lane: realize(strategy='simp') parents its se_simp job
        # on the se design (the artifact owns its derived build step, the
        # same posture as pcb's place/route jobs).
        can_own_jobs=True,
        views=(
            "completion",
            "completion_digest",
            "tree",
            "block",
            "surface_deviation",
            "report",
            "catalogue",
            "ports",
            "connects",
            "topology",
            "chain",
            "export",
            "cut",
            "measures",
            "revisions",
            "branches",
            "diff",
            "provenance",
            "contracts",
            "datums",
            "pockets",
            "ray",
            "rays",
            "inspect",
            "validate",
            "clearance",
            "sites",
            "sweep",
            "stations",
            "pick",
            "surface",
            "flow",
            "drc",
            "kinematics",
            "bom",
            "order",
            "fasten",
            "interview",
            "freedom",
            "stability",
            "mechanics",
            "literature",
            "fret",
            "print",
            "fab",
            "assembly_check",
            "trace",
            "parameterize",
            "joints",
            "fit",
            "ops",
            "links",
            "suggest_checks",
        ),
    )

    def __init__(self, *, hub: Hub) -> None:
        if hub.store is None:
            raise InitError("se: store required")
        self.hub = hub
        self.store = hub.store

    def _apply(
        self,
        tree: SeTree,
        ops: list[dict[str, Any]],
        *,
        slug: str,
        pending_jobs: list[PendingJob],
        flatpack_params: list[dict[str, Any]],
    ) -> str | None:
        """Walk one ``put``/``edit``'s ops list. Delegates to
        :func:`~precis_se.atomic.apply.apply_ops_with_atomic` rather than
        calling :func:`~precis_se.ops.apply_ops` directly: the store-aware
        ops (the atomic mode's ``bind_structure``/``unbind_structure``/
        ``generate``, plus ``realize``) are intercepted before the pure
        table ever sees them, and ``add_block``'s deferred ``dof``
        axis-port check runs once the whole list has been walked (that
        function's docstring for both). ``realize(strategy='simp')``
        requests land in ``pending_jobs`` for :meth:`_enqueue_simp` once
        the tree is saved. Returns the store-aware ops' echo, or
        ``None``."""
        return apply_ops_with_atomic(
            self.store,
            tree,
            ops,
            design_slug=slug,
            pending_jobs=pending_jobs,
            flatpack_params=flatpack_params,
        )

    def _run_pending(self, ref: Any, tree: SeTree, requests: list[PendingJob]) -> str:
        """After the tree is saved: enqueue one ``se_simp`` job per
        validated ``realize(strategy='simp')`` (never inline — a solve is
        minutes; :mod:`precis_se.simp_bridge`'s docstring), and for each
        ``realize(strategy='manufacture')`` either fuse inline
        (``request.sync`` — small group, no SIMP member;
        :func:`precis_se.manufacture.run_manufacture` takes the per-ref
        lock itself) or enqueue an ``se_manufacture`` job. Idempotent per
        (design, block, inputs): the idem key is the bridge's own
        ``inputs_sha`` (request + envelope + objectives + pose + effective
        ports — or, for a group, every member), so a re-submit of the same
        problem collapses onto the in-flight job, while a changed load, a
        moved port or a finished job mints a fresh one (a finished run's
        re-realize is the sibling the spec asks for)."""
        bodies: list[str] = []
        for req in requests:
            if isinstance(req, se_manufacture.ManufactureRequest):
                bodies.append(self._run_manufacture(ref, tree, req))
                continue
            if isinstance(req, PocketRealizeRequest):
                bodies.append(self._enqueue_pocket_realize(ref, req))
                continue
            # The SAME hash the job re-checks before binding
            # (simp_bridge.inputs_sha: envelope, objectives, pose, effective
            # ports incl. a load_at/fixed_at port's pose) — one function, so
            # the dedupe key and the staleness check can never drift.
            digest = (simp_bridge.inputs_sha(tree, req) or "gone")[:16]
            params: dict[str, Any] = {
                "se_ref_id": int(ref.id),
                "slug": str(ref.slug),
                **req.to_params(),
            }
            try:
                job_resp = host_of(self.hub).jobs.queue(
                    job_type=simp_bridge.JOB_TYPE,
                    executor="job_inproc",
                    parent_id=int(ref.id),
                    params=params,
                    idem_key=f"{simp_bridge.JOB_TYPE}:{ref.id}:{req.block}:{digest}",
                )
            except Exception as exc:
                # The tree tx has already committed: a failed enqueue must
                # not turn a saved edit into a raised call. Say so, loudly,
                # and let the caller re-run the realize op alone.
                log.warning(
                    "se_simp: enqueue failed for %s.%s: %s", ref.slug, req.block, exc
                )
                bodies.append(
                    f"## se_simp — {req.block} NOT queued\n"
                    f"simp solve NOT queued for {req.block!r}: {exc} — the tree "
                    "edits in this call were saved; re-run "
                    f"realize(block={req.block!r}, strategy='simp', ...) on its own"
                )
                continue
            bodies.append(
                f"## se_simp — {req.block} enqueued\n{job_resp.body}\n\n"
                f"Next: {render_verb('get', 'se', id=str(ref.slug), view='print', block=req.block)}"
                f" once the job lands "
                "(the block reads unrealized until then)."
            )
        return "\n\n".join(bodies)

    def _enqueue_pocket_realize(self, ref: Any, req: PocketRealizeRequest) -> str:
        """Mint the ``se_pocket_realize`` job a ``PocketRealizeRequest``
        prepared — the ``pocket_realize`` op's no-tblite path (Q13,
        gr519389). Post-commit like ``se_simp``: the job reloads the
        tree this call saved, so minting here — not inside the op —
        means ``load_tree`` sees the pocket this call may have added.
        A failed enqueue does NOT raise: the tree edits already
        committed, and the caller can re-run the op alone."""
        params: dict[str, Any] = {
            "se_ref_id": int(ref.id),
            "slug": str(ref.slug),
            "wall": req.wall,
            "pocket": req.pocket,
            "candidates": list(req.candidates),
            "target_node": req.target_node,
        }
        if req.cap is not None:
            params["cap"] = req.cap
        if req.dft is not None:
            params["dft"] = req.dft
        try:
            job_resp = host_of(self.hub).jobs.queue(
                job_type="se_pocket_realize",
                executor="ssh_node",
                parent_id=int(ref.id),
                params=params,
                idem_key=f"se_pocket_realize:{ref.id}:{req.digest}",
            )
        except Exception as exc:
            log.warning(
                "se_pocket_realize: enqueue failed for %s.%s: %s",
                ref.slug,
                req.wall,
                exc,
            )
            return (
                f"## pocket_realize — {req.wall} NOT queued\n"
                f"relax job NOT queued for pocket {req.pocket!r} on "
                f"{req.wall!r}: {exc} — the tree edits in this call were "
                "saved; re-run pocket_realize on its own"
            )
        return (
            f"## pocket_realize — {req.wall} enqueued\n{job_resp.body}\n\n"
            f"Next: {render_verb('get', 'job', id=job_resp.ref_id)} once the job "
            "lands — its job_summary chunk carries the ranking "
            "pocket_realize echoes inline, its job_result chunk the "
            "full JSON (the card caps it; view='result' returns all)."
        )

    def _run_manufacture(
        self, ref: Any, tree: SeTree, req: se_manufacture.ManufactureRequest
    ) -> str:
        """One ``realize(strategy='manufacture')``: inline when the op
        said so, else an ``se_manufacture`` job (:meth:`_run_pending`)."""
        slug = str(ref.slug)
        nxt = (
            f"Next: {render_verb('get', 'se', id=slug, view='print', block=req.block)}"
            f" — frame, objects, gaps, cavity "
            "pause heights; add 'fmt': '3mf' to export."
        )
        if req.sync:
            try:
                outcome = se_manufacture.run_manufacture(self.store, int(ref.id), req)
            except se_manufacture.ManufactureError as exc:
                # The tree edits are saved; only the fuse failed — say so.
                return (
                    f"## se_manufacture — {req.block} NOT fused\n{exc}\n\n"
                    "The tree edits in this call were saved; fix the cause and "
                    f"re-run realize(block={req.block!r}, strategy='manufacture', ...)"
                )
            return f"## se_manufacture — {req.block} fused\n{outcome.echo}\n\n{nxt}"
        digest = (se_manufacture.inputs_sha(tree, req) or "gone")[:16]
        params: dict[str, Any] = {
            "se_ref_id": int(ref.id),
            "slug": slug,
            **req.to_params(),
        }
        try:
            job_resp = host_of(self.hub).jobs.queue(
                job_type=se_manufacture.JOB_TYPE,
                executor="job_inproc",
                parent_id=int(ref.id),
                params=params,
                idem_key=f"{se_manufacture.JOB_TYPE}:{ref.id}:{req.block}:{digest}",
            )
        except Exception as exc:
            log.warning(
                "se_manufacture: enqueue failed for %s.%s: %s", slug, req.block, exc
            )
            return (
                f"## se_manufacture — {req.block} NOT queued\n"
                f"fuse NOT queued for {req.block!r}: {exc} — the tree edits in this "
                "call were saved; re-run "
                f"realize(block={req.block!r}, strategy='manufacture', ...) on its own"
            )
        return (
            f"## se_manufacture — {req.block} enqueued\n{job_resp.body}\n\n{nxt} "
            "(once the job lands; the root keeps its previous binding until then)"
        )

    def _foreign_resolver(self) -> Callable[[str], SeTree | None]:
        """One cross-design ``template`` resolver
        (:attr:`~precis.blocktree.types.Tree.foreign`, docs/backlog/
        blocktree-library-build-plan.md slice 1) for ONE put/edit/get call,
        so the same foreign design read from many ports, blocks or
        cycle-check hops within that call costs one fetch, not one per hop.

        The tree ``load_tree`` hands back already carries a resolver of its
        own; this one replaces it for the handler's own trees purely to
        widen the cache's scope from "this tree" to "this call" — a ``put``
        builds its tree from nothing (no load to inherit a resolver from),
        and ``edit`` runs the cycle check over a tree plus whatever
        foreign designs it reaches."""
        return persist.foreign_resolver(self.store)

    def bound_structures(self, design: str) -> dict[str, str]:
        """``{block name: structure slug}`` for every ordinary block of
        ``design`` bound to a ``structure`` — how a draft view figure
        resolves ``source='se:<design>'`` + ``block`` (core reaches se only
        through ``Hub.sibling``). Instances are skipped: they never own a
        binding (bind via the template). Raises ``NotFound`` for an unknown
        design."""
        ref = host_of(self.store).designs.find(str(design).strip())
        if ref is None:
            raise persist.design_not_found(self.store, design)
        tree = host_of(self.store).designs.load(ref.id)
        return {
            name: str(n.bound)
            for name, n in tree.blocks.items()
            if n.template is None and n.bound_kind == "structure" and n.bound
        }

    # ── put ──────────────────────────────────────────────────────────
    def put(
        self,
        *,
        id: str | int | None = None,
        text: str | None = None,
        title: str | None = None,
        args: dict[str, Any] | None = None,
        ops: list[dict[str, Any]] | None = None,
        tags: list[str] | None = None,
        untags: list[str] | None = None,
        **_kw: Any,
    ) -> Response:
        used: dict[Dimension, str | None] = {}
        with capture_used_units(used):
            return self._put_impl(
                id=id,
                text=text,
                title=title,
                args=args,
                ops=ops,
                tags=tags,
                untags=untags,
                **_kw,
            )

    def _put_impl(
        self,
        *,
        id: str | int | None = None,
        text: str | None = None,
        title: str | None = None,
        args: dict[str, Any] | None = None,
        ops: list[dict[str, Any]] | None = None,
        tags: list[str] | None = None,
        untags: list[str] | None = None,
        **_kw: Any,
    ) -> Response:
        if id is None or not str(id).strip():
            # gr503029: like the other kinds, a title-driven put derives
            # its slug — but never silently OVERWRITES the design that
            # slug names (put is a full replace; pass id= deliberately
            # when the address is known).
            if title is not None and str(title).strip():
                slug = slugify(str(title).strip(), max_len=64)
                if not slug:
                    raise BadInput(
                        'create {"path": "se/put"} cannot derive a slug: title= has no '
                        "alphanumeric characters",
                        next='create {"path": "se/put", "id": "<slug>", "title": "<title>"} with '
                        "an explicit design slug",
                    )
                if host_of(self.store).designs.find(slug) is not None:
                    raise BadInput(
                        f'create {{"path": "se/put"}}: the slug {slug!r} derived from '
                        f"title={title!r} already names a design — put is a "
                        "full replace, so deriving it here is a clobber",
                        next=f"{render_verb('put', 'se', id=slug)} deliberately, "
                        "or change title=",
                    )
                id = slug
            else:
                raise BadInput(
                    'create {"path": "se/put"} requires id= (the design slug) or '
                    "title= (the slug is derived from it)",
                    next='create {"path": "se/put", "id": "caster1", "text": "{\\"ops\\":[{\\"op\\":\\"add_block\\",\\"name\\":\\"fork\\",\\"envelope\\":\\"box:w0.04d0.02h0.08\\"}]}"}'
                    " — or "
                    'create {"path": "se/put", "title": "Caster 1", "text": "..."}',
                )
        slug = str(id).strip()
        payload = _payload(text, args)
        _vet_put_payload(payload)
        if ops is None:
            ops = payload.get("ops") or []
        if not isinstance(ops, list):
            raise BadInput(
                'create {"path": "se/put"} \'ops\' must be a list of typed ops'
            )
        door_hit = next(
            (
                str(o.get("op"))
                for o in ops
                if isinstance(o, dict)
                and o.get("op") in workspace_import.WORKSPACE_DOOR_OPS
            ),
            None,
        )
        if door_hit is not None:
            raise BadInput(
                f'{door_hit} is an op of create {{"path": "se/edit"}} — put builds a '
                "fresh tree and the workspace door ops need an existing "
                "design ref",
                next='create {"path": "se/put", "id": "<id>"} the design first, then '
                'create {"path": "se/edit", "id": "<id>", "ops": [{"op": "import_workspace", "workspace": "<slug>", "run": {}}]}',
            )
        description = str(payload.get("description") or "").strip()
        scenario_id = _vet_scenario(self.store, payload.get("scenario"))
        # ``prefunits`` is the sticky display preference: stored verbatim
        # (canonical {dimension: symbol}) into refs.meta, and bound for
        # THIS call's own render — put is a full replace, so an absent key
        # drops a prior sticky pref just like ``description`` does.
        call_pref = parse_prefunits(payload.get("prefunits"), arg_name="prefunits")
        host = host_of(self.store)
        designs = host.designs
        if tags or untags:
            host.links.check_tags("se", tags=tags, untags=untags)
        existing = designs.find(slug)
        if not ops and existing is not None:
            _refuse_empty_replace(self.store, existing, slug)
        tree = SeTree()
        # own_slug is known from id= before the ref row even exists — needed
        # for a foreign design's template to recognise a hop back into THIS
        # design (cross-design cycle detection, ops._find_instance_cycle).
        tree.own_slug = slug
        tree.foreign = self._foreign_resolver()
        pending_jobs: list[PendingJob] = []
        flatpack_params: list[dict[str, Any]] = []
        echo = self._apply(
            tree,
            ops,
            slug=slug,
            pending_jobs=pending_jobs,
            flatpack_params=flatpack_params,
        )
        ttl = (title or slug).strip() or slug
        meta: dict[str, Any] = {"description": description}
        if tree.implemented_needs:
            meta["implements"] = implements_meta(tree)
        # The flatpack params home (build 3): a put that ran the op writes
        # the new params; a put that didn't keeps the existing record —
        # a replace doesn't mint panels, but the sheet job regenerates
        # from these params either way.
        if flatpack_params:
            meta["flatpack"] = flatpack_params[-1]
        elif existing is not None and (existing.meta or {}).get("flatpack"):
            meta["flatpack"] = existing.meta["flatpack"]
        if call_pref:
            meta["prefunits"] = dict(call_pref)
        envelopes_before: dict[int, tuple[str, str | None]] = {}
        with ExitStack() as unit:
            if existing is None:
                conn, ref = unit.enter_context(
                    designs.creation(slug=slug, title=ttl, meta=meta)
                )
            else:
                ref = existing
                conn = unit.enter_context(designs.mutation(ref.id))
                # A replace keeps a block's uid by label (persist._assign_uids),
                # so the stored tree is the before-picture its tightenings
                # are measured against.
                envelopes_before = _envelope_marks(designs.load(ref.id, tx=conn))
                designs.set_header(ref.id, title=ttl, meta=meta, tx=conn)
            designs.save(
                ref_id=ref.id,
                tree=tree,
                card_text=_card_text(ttl, description, tree),
                tx=conn,
            )
            # Every block now carries the uid it was saved under — the
            # shared design-core tables' write only becomes possible here.
            _materialize_states(self.store, ref.id, tree, conn=conn, set_by="se.put")
            tightened = _mint_tightenings(
                self.store, ref.id, envelopes_before, tree, conn=conn, set_by="se.put"
            )
            _record_revision(self.store, ref.id, ops=ops, conn=conn)
            if scenario_id is not None:
                # Same transaction as the tree: a design and the production
                # context that decides which physics runs on it are one
                # fact. An ABSENT key leaves the existing choice standing —
                # put replaces the block tree, and the scenario is not part
                # of it (design-state-core.md item 3: a design references
                # one scenario).
                host.states.set_design_scenario(
                    ref.id, scenario_id, set_by="se.put", tx=conn
                )
        if existing is None:
            ref = designs.find(slug)
            if ref is None:
                raise persist.design_not_found(self.store, slug)
        tag_note = ""
        if tags or untags:
            try:
                added, removed = host.links.apply_tags(
                    "se", ref.id, tags=tags, untags=untags
                )
                tag_note = f"\n\ntags: +{added}, -{removed}"
            except Exception as exc:
                tag_note = f"\n\ntags not applied: {exc}"
                if tags:
                    tag_note += "\nrequested additions: " + ", ".join(tags)
                if untags:
                    tag_note += "\nrequested removals: " + ", ".join(untags)
        persist.sync_realized_by(self.store, ref.id, tree)
        verb = "created" if existing is None else "replaced"
        with prefunits_scope(call_pref), sticky_prefunits_scope(call_pref):
            body = f"# se design '{slug}' {verb}\n\n" + _render_tree(
                tree, ttl, description
            )
            if echo:
                body += f"\n\n{echo}"
            tightening = _tightening_echo(tightened)
            if tightening:
                body += f"\n\n{tightening}"
            if pending_jobs:
                body += "\n\n" + self._run_pending(ref, tree, pending_jobs)
            body += "\n\n" + self._reply_digest(tree, ref.id)
        return Response(body=body + tag_note)

    # ── edit ─────────────────────────────────────────────────────────
    def edit(
        self,
        *,
        id: str | int | None = None,
        ops: list[dict[str, Any]] | None = None,
        text: str | None = None,
        args: dict[str, Any] | None = None,
        turn: str | None = None,
        **_kw: Any,
    ) -> Response:
        used: dict[Dimension, str | None] = {}
        with capture_used_units(used):
            return self._edit_impl(
                id=id, ops=ops, text=text, args=args, turn=turn, **_kw
            )

    def _edit_impl(
        self,
        *,
        id: str | int | None = None,
        ops: list[dict[str, Any]] | None = None,
        text: str | None = None,
        args: dict[str, Any] | None = None,
        turn: str | None = None,
        **_kw: Any,
    ) -> Response:
        """``turn`` is the workbench chat turn this edit came from
        (``<conv-slug>~<block ordinal>``, :mod:`precis_se.web.design_turn`),
        stamped onto the revision row; ``None`` for every other caller."""
        if id is None or not str(id).strip():
            raise BadInput('create {"path": "se/edit"} requires id= (the design slug)')
        # ``ops=`` given directly still honours a payload's ``prefunits``
        # key; an absent text/args parses as the empty payload.
        payload = _payload(text, args) if ops is None or text or args else {}
        call_pref = parse_prefunits(payload.get("prefunits"), arg_name="prefunits")
        op_list = ops
        if op_list is None:
            op_list = payload.get("ops", payload if isinstance(payload, list) else [])
        ref = host_of(self.store).designs.find(str(id).strip())
        if ref is None:
            nxt = (
                f"{render_verb('put', 'se', id=str(id).strip())} first — "
                "the workspace door ops need an existing design"
                if any(
                    isinstance(o, dict)
                    and o.get("op") in workspace_import.WORKSPACE_DOOR_OPS
                    for o in op_list or []
                )
                else None
            )
            raise persist.design_not_found(self.store, str(id).strip(), next=nxt)
        if not op_list and "prefunits" not in payload:
            raise BadInput(
                'create {"path": "se/edit"} requires ops=',
                next=f"{render_verb('edit', 'se', id=str(ref.slug), ops=[{'op': 'add_block', 'name': 'hub', 'parent': 'fork'}])}",
            )
        # The workspace door ops are whole-run doors, not tree ops —
        # intercepted here like the design-history ops, BEFORE
        # ``tree_mutation`` (and before the dry_run-join check: the op's
        # own ``dry_run`` key means "show me, write nothing").
        door_op = next(
            (
                o
                for o in op_list
                if isinstance(o, dict)
                and o.get("op") in workspace_import.WORKSPACE_DOOR_OPS
            ),
            None,
        )
        if door_op is not None:
            door_name = str(door_op.get("op"))
            if len(op_list) != 1:
                raise BadInput(
                    f"{door_name} must be the only op in its edit call",
                    next=f"{
                        render_verb(
                            'edit',
                            'se',
                            id=str(ref.slug),
                            ops=[
                                {
                                    'op': 'import_workspace',
                                    'workspace': '<slug>',
                                    'run': {'manifest.json': '<manifest.json>'},
                                }
                            ],
                        )
                    }",
                )
            if "prefunits" in payload:
                raise BadInput(
                    f"prefunits cannot ride a {door_name} op — it "
                    "returns before the meta write; send the prefunits "
                    "change as a separate edit"
                )
            if door_name == "workspace_upload_link":
                return Response(
                    body=workspace_import.workspace_upload_link_op(
                        self.store, design=str(ref.slug), op=door_op
                    )
                )
            return Response(
                body=workspace_import.import_workspace_op(
                    self.store, design=str(ref.slug), op=door_op
                )
            )
        # Sticky ``meta.prefunits``: an edit carrying ``prefunits`` rewrites
        # the map wholesale (replace, not merge — predictable like put's
        # description), inside the same transaction as the ops.
        sticky_pref = call_pref if "prefunits" in payload else _meta_prefunits(ref.meta)
        description = str((ref.meta or {}).get("description") or "").strip()
        ttl = ref.title or str(ref.slug)
        if "prefunits" in payload and any(
            isinstance(o, dict) and (o.get("op") in _HISTORY_OPS or o.get("dry_run"))
            for o in op_list
        ):
            raise BadInput(
                "prefunits cannot ride an op list containing a design-history op "
                f"({', '.join(_HISTORY_OPS)}) or a dry_run — those return before "
                "the meta write; send the prefunits change as a separate edit"
            )
        history_op = next(
            (
                str(o["op"])
                for o in op_list
                if isinstance(o, dict) and o.get("op") in _HISTORY_OPS
            ),
            None,
        )
        if history_op is not None:
            if len(op_list) != 1:
                raise BadInput(
                    f"{history_op} must be the only op in its edit call",
                    next=f"{render_verb('edit', 'se', id=str(ref.slug), ops=[{'op': history_op}])}",
                )
            if history_op == "undo":
                return self._undo(ref, op_list[0], turn=turn)
            if history_op == "restore_revision":
                return self._restore_revision(ref, op_list, turn=turn)
            if history_op == "restore":
                return self._restore_label(ref, op_list, turn=turn)
            if history_op == "checkpoint":
                return self._checkpoint(ref, op_list[0])
            return self._pin(ref, op_list[0])
        if any(isinstance(o, dict) and o.get("dry_run") for o in op_list):
            return self._join_dry_run(ref, op_list)
        pending_jobs: list[PendingJob] = []
        flatpack_params: list[dict[str, Any]] = []
        # load -> apply -> save under the design's per-ref lock
        # (persist.tree_mutation's invariant): the retire-all/reinsert-all
        # save would otherwise silently drop a concurrent edit or the
        # se_simp job's bind, whichever committed first. A failing op
        # raises before anything is written and the tx rolls back.
        with host_of(self.store).designs.mutation(ref.id) as conn:
            tree = host_of(self.store).designs.load(ref.id, tx=conn)
            tree.own_slug = str(ref.slug)
            tree.foreign = self._foreign_resolver()
            if "prefunits" in payload:
                # jsonb || merges top-level keys, so a concurrent write to a
                # *different* meta key (version, description) survives —
                # re-reading ref.meta here and rewriting the whole dict
                # would clobber it.
                host_of(self.store).designs.merge_meta(
                    ref.id, {"prefunits": dict(call_pref)}, tx=conn
                )
            tightened: list[int] = []
            if op_list:
                envelopes_before = _envelope_marks(tree)
                echo = self._apply(
                    tree,
                    op_list,
                    slug=str(ref.slug),
                    pending_jobs=pending_jobs,
                    flatpack_params=flatpack_params,
                )
                if any(op["op"] == "implements" for op in op_list):
                    host_of(self.store).designs.merge_meta(
                        ref.id, {"implements": implements_meta(tree)}, tx=conn
                    )
                if flatpack_params:
                    # meta['flatpack'] is a top-level merge, not a replace —
                    # the rest of the meta (description, …) is untouched.
                    host_of(self.store).designs.merge_meta(
                        ref.id, {"flatpack": flatpack_params[-1]}, tx=conn
                    )
                host_of(self.store).designs.save(
                    ref_id=ref.id,
                    tree=tree,
                    card_text=_card_text(ttl, description, tree),
                    tx=conn,
                )
                # Same reasoning as put: block_uid only exists once save_tree
                # has run, so the shared design-core write lands in the same
                # transaction right after it, never before.
                _materialize_states(
                    self.store, ref.id, tree, conn=conn, set_by="se.edit"
                )
                tightened = _mint_tightenings(
                    self.store,
                    ref.id,
                    envelopes_before,
                    tree,
                    conn=conn,
                    set_by="se.edit",
                )
                _record_revision(self.store, ref.id, ops=op_list, turn=turn, conn=conn)
            else:
                # A prefunits-only edit: nothing about the tree changed, so
                # no save and no empty revision row.
                echo = None
        persist.sync_realized_by(self.store, ref.id, tree)
        with sticky_prefunits_scope(sticky_pref), prefunits_scope(call_pref):
            body = f"# se design '{ref.slug}' edited\n\n" + _render_tree(
                tree, ttl, description
            )
            if echo:
                body += f"\n\n{echo}"
            tightening = _tightening_echo(tightened)
            if tightening:
                body += f"\n\n{tightening}"
            if pending_jobs:
                body += "\n\n" + self._run_pending(ref, tree, pending_jobs)
            body += "\n\n" + self._reply_digest(tree, ref.id)
        try:
            leaf_rows = se_dtree_hints.leaf_hint_rows(self.store, op_list)
        except Exception as exc:
            # the edit already landed — a hint-path fault must not turn
            # the ack into a raised call (:meth:`_reply_digest` posture).
            log.warning("se: leaf hints failed for %s: %s", ref.id, exc)
            leaf_rows = []
        if leaf_rows:
            body += render_next_section(leaf_rows)
        return Response(body=body)

    def _join_dry_run(self, ref: Any, op_list: list[dict[str, Any]]) -> Response:
        """``{"op": "join", ..., "dry_run": true}`` — resolve, compose and
        report a join, write nothing: no lock, no ``save_tree``, no
        revision row, no structure mint, no catalogue seeding. The sections
        are the very renderers ``view='report'`` and ``view='catalogue'``
        use, fed the record a real join would have stored."""
        op = op_list[0]
        if len(op_list) != 1 or op.get("op") != "join":
            raise BadInput(
                "dry_run is a flag on a single join op, alone in its edit call "
                "(it writes nothing, so it cannot ride with ops that do)",
                next=f"{render_verb('edit', 'se', id=str(ref.slug), ops=[{'op': 'join', 'name': 'x', 'a': 'p.out', 'b': 'q.in', 'dry_run': True}])}",
            )
        from precis_se.atomic.catalogue import DbCatalogueStore
        from precis_se.atomic.join import prepare_join

        tree = host_of(self.store).designs.load(ref.id)
        tree.own_slug = str(ref.slug)
        tree.foreign = self._foreign_resolver()
        echo, pending = prepare_join(self.store, tree, op, str(ref.slug))
        assert pending is not None  # a join always yields a record
        rec = pending.generated
        withheld = _withheld_edge_store(DbCatalogueStore(self.store).measured("edge"))
        lines = [
            f"# se design '{ref.slug}' join dry run — nothing written",
            echo,
            "",
            "# Build report (as view='report' would show it once minted)",
            f"## block '{pending.block_name}'",
            f"structure: {pending.struct_slug}",
            f"generator: {rec.get('generator', '?')}",
            *_stored_report_lines(rec),
            "",
            "# Catalogue resolution (as view='catalogue' would show it)",
            *_catalogue_join_lines(
                pending.block_name, pending.struct_slug, rec, withheld
            ),
        ]
        return Response(body="\n".join(lines))

    def _undo(self, ref: Any, op: dict[str, Any], *, turn: str | None) -> Response:
        """Restore design.json, synchronize published needs and record the undo in one unit."""
        host = host_of(self.store)
        designs = host.designs
        menu = render_verb("get", "se", id=str(ref.slug), view="revisions")
        to = op.get("to")
        if "to" in op and (isinstance(to, bool) or not isinstance(to, int)):
            raise BadInput("undo requires an integer 'to' when given", next=menu)
        with designs.mutation(ref.id) as tx:
            current = designs.reference(ref.id, tx=tx)["revision"]
            if not designs.fills("restore"):
                if current is None:
                    raise NotSetUp(SQL_UNDO_MESSAGE, next=menu)
                raise NotSetUp(
                    "this store keeps no earlier states",
                    next="Use a document store with history to keep future saves for undo.",
                )
            revs = host.history.list_revisions(ref.id, tx=tx)
            if to is None:
                if len(revs) < 2:
                    raise BadInput(
                        "nothing to undo; make a second save first", next=menu
                    )
                target = revs[-2]
            else:
                target = next((r for r in revs if r.rev == to), None)
                if target is None:
                    have = (
                        f"available revisions: {revs[0].rev}..{revs[-1].rev}"
                        if revs
                        else "this design has no recorded revisions"
                    )
                    raise NotFound(
                        f"se design {ref.slug!r} has no revision {to}; {have}",
                        next=menu,
                    )
            if not isinstance(target, DocumentRevision) or target.state is None:
                raise BadInput(
                    f"rev {target.rev} is from before the port; its tree is in the export's archive and cannot be restored",
                    next=menu,
                )
            if target.state == current:
                raise BadInput(
                    f"se design {ref.slug!r} is already in that state (rev {target.rev})",
                    next=menu,
                )
            try:
                designs.restore(ref.id, target.state, tx=tx)
            except NotFound as exc:
                raise NotFound(f"rev {target.rev}: {exc}", next=menu) from exc
            new_rev = host.history.record_save(
                ref.id, ops=[{"op": "undo", "to": target.rev}], turn=turn, tx=tx
            )
            tree = designs.load(ref.id, tx=tx)
            header = designs.header(ref.id, tx=tx)
            assert header is not None
            title, meta = header
        persist.sync_realized_by(self.store, ref.id, tree)
        return Response(
            body=(
                f"# se design '{ref.slug}' undone to rev {target.rev} (recorded as rev {new_rev})\n\n"
                + _render_tree(
                    tree,
                    title or str(ref.slug),
                    str(meta.get("description") or "").strip(),
                )
            )
        )

    def _restore_revision(
        self, ref: Any, op_list: list[dict[str, Any]], *, turn: str | None
    ) -> Response:
        """``restore_revision`` — put the design back to checkpoint ``rev-N``
        through the normal edit save path, so the restore is itself a new
        revision (history stays append-only; nothing is rewound)."""
        rev_raw = op_list[0].get("rev")
        if isinstance(rev_raw, bool) or not isinstance(rev_raw, int):
            raise BadInput(
                "restore_revision requires an integer 'rev'",
                next=f"{render_verb('get', 'se', id=str(ref.slug), view='revisions')}",
            )

        def missing(conn: Any) -> NotFound:
            revs = host_of(self.store).history.list_revisions(ref.id, tx=conn)
            have = (
                f"available revisions: {revs[0].rev}..{revs[-1].rev}"
                if revs
                else "this design has no recorded revisions"
            )
            return NotFound(
                f"se design {str(ref.slug)!r} has no revision {rev_raw}; {have}"
            )

        return self._restore_checkpoint(
            ref, f"rev-{rev_raw}", f"rev {rev_raw}", op_list, turn=turn, missing=missing
        )

    def _restore_label(
        self, ref: Any, op_list: list[dict[str, Any]], *, turn: str | None
    ) -> Response:
        """``restore`` — the named-checkpoint twin of ``restore_revision``
        (design-state-core.md item 5's ``checkpoint``/``restore`` pair)."""
        label = _checkpoint_label(op_list[0], ref.slug)

        def missing(conn: Any) -> NotFound:
            named = [
                c.label
                for c in host_of(self.store).history.list_checkpoints(ref.id, tx=conn)
                if not c.label.startswith(_REV_LABEL_PREFIX)
            ]
            have = (
                "checkpoints: " + ", ".join(sorted(named))
                if named
                else "this design has no named checkpoints"
            )
            return NotFound(
                f"se design {str(ref.slug)!r} has no checkpoint {label!r}; {have}"
            )

        return self._restore_checkpoint(
            ref, label, f"checkpoint {label!r}", op_list, turn=turn, missing=missing
        )

    def _restore_checkpoint(
        self,
        ref: Any,
        label: str,
        shown: str,
        op_list: list[dict[str, Any]],
        *,
        turn: str | None,
        missing: Callable[[Any], NotFound],
    ) -> Response:
        """Put the design back to the snapshot under ``label`` through the
        normal save path; the restore records itself as a new revision."""
        description = str((ref.meta or {}).get("description") or "").strip()
        ttl = ref.title or str(ref.slug)
        with host_of(self.store).designs.mutation(ref.id) as conn:
            ckpt = host_of(self.store).history.load_checkpoint(ref.id, label, tx=conn)
            if ckpt is None:
                raise missing(conn)
            envelopes_before = _envelope_marks(
                host_of(self.store).designs.load(ref.id, tx=conn)
            )
            tree = persist.tree_from_json(ckpt.payload, store=self.store)
            tree.own_slug = str(ref.slug)
            tree.foreign = self._foreign_resolver()
            host_of(self.store).designs.save(
                ref_id=ref.id,
                tree=tree,
                card_text=_card_text(ttl, description, tree),
                tx=conn,
            )
            _materialize_states(self.store, ref.id, tree, conn=conn, set_by="se.edit")
            # A restore can put back an envelope tighter than the live one,
            # so it is scored by the same rule as any other save.
            tightened = _mint_tightenings(
                self.store, ref.id, envelopes_before, tree, conn=conn, set_by="se.edit"
            )
            new_rev = _record_revision(
                self.store, ref.id, ops=op_list, turn=turn, conn=conn
            )
        persist.sync_realized_by(self.store, ref.id, tree)
        tightening = _tightening_echo(tightened)
        return Response(
            body=(
                f"# se design '{ref.slug}' restored to {shown} "
                f"(recorded as rev {new_rev})\n\n"
            )
            + _render_tree(tree, ttl, description)
            + (f"\n\n{tightening}" if tightening else "")
        )

    def _checkpoint(self, ref: Any, op: dict[str, Any]) -> Response:
        """``checkpoint`` — snapshot the live tree under a caller-chosen
        label (spec §5.3 ``checkpoint(design, label)``). Writes no revision:
        the tree did not change. A second checkpoint under the same label
        replaces the first."""
        label = _checkpoint_label(op, ref.slug)
        reason = _opt_text(op.get("reason"))
        host = host_of(self.store)
        # Keep the headline and the labelled state on the same saved tree.
        with host.designs.mutation(ref.id) as tx:
            snapshot = host.designs.load(ref.id, tx=tx)
            headline = self._headline(snapshot, ref.id)
            ckpt = host.history.checkpoint(
                ref.id,
                label=label,
                headline=headline,
                reason=reason,
                set_by="se.edit",
                tx=tx,
            )
        slug = str(ref.slug)
        return Response(
            body=(
                f"# se design '{slug}' checkpoint {label!r} saved\n\n"
                f"envelope revision {ckpt.envelope_revision} · "
                f"{_headline_text(headline)}\n\n"
                f"restore: {render_verb('edit', 'se', id=slug, ops=[{'op': 'restore', 'label': label}])}"
            )
        )

    def _headline(self, tree: SeTree, ref_id: int) -> dict[str, Any]:
        """A design's headline numbers (spec §5.6: mass, worst utilisation,
        cost) as se can state them today: block count, validate error and
        warning counts, and BOM ``mass``/``unit_cost`` totals ONLY when every
        bought item is priced/massed. A partial total is left out rather
        than shown — absent is unknown, never zero. Worst utilisation is
        absent for the same reason: se computes no per-block utilisation
        yet."""
        findings = self._validate_findings(tree, ref_id)
        out: dict[str, Any] = {
            "blocks": len(tree.blocks),
            "validate_errors": sum(1 for f in findings if f.severity == "error"),
            "validate_warnings": sum(1 for f in findings if f.severity == "warn"),
        }
        totals = self._bom_totals(tree)
        if totals is not None:
            cost, cost_covered, mass, mass_covered, n = totals
            if cost_covered == n:
                out["unit_cost"] = cost
            if mass_covered == n:
                out["mass"] = mass
        return out

    def _pin(self, ref: Any, op: dict[str, Any]) -> Response:
        """``pin`` — a branch, never an overwrite (spec §5.6): copy the live
        design into a new slug (block uids preserved, so the two diff
        block-by-block), apply the op's own ``ops`` to the COPY only, and
        answer with a :class:`~precis.design.history.BranchResult` — the
        branch's headline against its parent's. The parent is untouched,
        so a pin is always reversible: both designs stay live."""
        parent_slug = str(ref.slug)
        new_slug = str(op.get("as") or "").strip()
        if not new_slug:
            raise BadInput(
                "pin needs 'as' (the branch design's slug)",
                next=f"{render_verb('edit', 'se', id=parent_slug, ops=[{'op': 'pin', 'as': f'{parent_slug}-b1', 'reason': 'why', 'ops': []}])}",
            )
        reason = _opt_text(op.get("reason"))
        if reason is None:
            raise BadInput(
                "pin needs a one-line 'reason' — it is the branch's whole "
                "browsing surface (view='branches')"
            )
        branch_ops = op.get("ops") or []
        if not isinstance(branch_ops, list) or not all(
            isinstance(o, dict) for o in branch_ops
        ):
            raise BadInput("pin's 'ops' must be a list of typed ops for the branch")
        if any(o.get("op") in _HISTORY_OPS for o in branch_ops):
            raise BadInput("pin's 'ops' cannot carry another design-history op")
        door_hit = next(
            (
                str(o.get("op"))
                for o in branch_ops
                if o.get("op") in workspace_import.WORKSPACE_DOOR_OPS
            ),
            None,
        )
        if door_hit is not None:
            raise BadInput(
                f"pin's 'ops' cannot carry a {door_hit} op — run it "
                "on the branch design after the pin lands"
            )
        designs = host_of(self.store).designs
        if designs.find(new_slug) is not None:
            raise BadInput(
                f"se design {new_slug!r} already exists — a pin never overwrites; "
                "choose a new 'as' slug"
            )
        parent_tree = designs.load(ref.id)
        parent_headline = self._headline(parent_tree, ref.id)
        tree = persist.tree_from_json(
            persist.tree_to_json(parent_tree), store=self.store
        )
        tree.own_slug = new_slug
        tree.foreign = self._foreign_resolver()
        envelopes_before = _envelope_marks(tree)
        pending_jobs: list[PendingJob] = []
        flatpack_params: list[dict[str, Any]] = []
        echo = None
        if branch_ops:
            echo = self._apply(
                tree,
                branch_ops,
                slug=new_slug,
                pending_jobs=pending_jobs,
                flatpack_params=flatpack_params,
            )
        meta = {
            k: v
            for k, v in (ref.meta or {}).items()
            if k in ("description", "prefunits", "flatpack")
        }
        if flatpack_params:
            meta["flatpack"] = flatpack_params[-1]
        description = str(meta.get("description") or "").strip()
        title = str(op.get("title") or "").strip() or new_slug
        parent_branch = host_of(self.store).history.get_branch(ref.id)
        parent_branch_id = parent_branch.id if parent_branch else None
        with designs.creation(slug=new_slug, title=title, meta=meta) as (conn, new_ref):
            designs.save(
                ref_id=new_ref.id,
                tree=tree,
                card_text=_card_text(title, description, tree),
                tx=conn,
            )
            # Core rows (scenario, exemptions, revision log, states) follow
            # the uids the save just carried over.
            host_of(self.store).history.copy_core_rows(ref.id, new_ref.id, tx=conn)
            _materialize_states(
                self.store, new_ref.id, tree, conn=conn, set_by="se.pin"
            )
            tightened = _mint_tightenings(
                self.store,
                new_ref.id,
                envelopes_before,
                tree,
                conn=conn,
                set_by="se.pin",
            )
            _record_revision(self.store, new_ref.id, ops=[op], conn=conn)
            host_of(self.store).history.record_branch(
                new_ref.id,
                reason=reason,
                parent_ref_id=ref.id,
                parent_branch_id=parent_branch_id,
                set_by="se.pin",
                tx=conn,
            )
        new_ref = designs.find(new_slug)
        if new_ref is None:
            raise persist.design_not_found(self.store, new_slug)
        persist.sync_realized_by(self.store, new_ref.id, tree)
        # The headline needs the committed branch (validate reads over the
        # store's own connections), so the ledger row is completed after.
        branch = host_of(self.store).history.record_branch(
            new_ref.id,
            reason=reason,
            parent_ref_id=ref.id,
            parent_branch_id=parent_branch_id,
            headline=self._headline(tree, new_ref.id),
            set_by="se.pin",
        )
        result = design_history.branch_result(
            branch,
            parent_headline=parent_headline,
            infeasible=self._what_broke(parent_tree, ref.id, tree, new_ref.id),
        )
        body = _render_branch_result(result, parent_slug, new_slug, parent_headline)
        if echo:
            body += f"\n\n{echo}"
        tightening = _tightening_echo(tightened)
        if tightening:
            body += f"\n\n{tightening}"
        if pending_jobs:
            body += "\n\n" + self._run_pending(new_ref, tree, pending_jobs)
        return Response(body=body)

    def _what_broke(
        self, parent: SeTree, parent_id: int, branch: SeTree, branch_id: int
    ) -> dict[str, Any] | None:
        """BranchResult's ``infeasible``: the first validate ERROR the
        branch has that its parent did not (by rule + subject), as
        ``{what_broke, which_constraint}``; ``None`` when the pin introduced
        no new error. An error the parent already carried is not something
        the pin broke."""
        before = {
            (f.rule, f.subject)
            for f in self._validate_findings(parent, parent_id)
            if f.severity == "error"
        }
        for f in self._validate_findings(branch, branch_id):
            if f.severity == "error" and (f.rule, f.subject) not in before:
                return {
                    "what_broke": f"{f.subject}: {f.detail}",
                    "which_constraint": f.rule,
                }
        return None

    def _render_branches(self, ref: Any) -> str:
        """``view='branches'`` — one line per branch (spec §5.6: no tree
        browser). Shows where this design came from, when it is a branch,
        and every branch pinned off it."""
        slug = str(ref.slug)
        lines = [f"# se design '{slug}' branches", ""]
        mine = host_of(self.store).history.get_branch(ref.id)
        if mine is not None:
            parent_slug = (
                self._slug_of(mine.parent_ref_id)
                if mine.parent_ref_id is not None
                else "?"
            )
            lines += [
                f"branch of {parent_slug!r} (branch #{mine.id}, envelope revision "
                f"{mine.envelope_revision}): {mine.reason}",
                "",
            ]
        children = host_of(self.store).history.list_branches(parent_ref_id=ref.id)
        if not children:
            lines.append(
                "no branches pinned off this design — "
                f"{render_verb('edit', 'se', id=slug, ops=[{'op': 'pin', 'as': '<slug>', 'reason': '...', 'ops': []}])}"
            )
            return "\n".join(lines)
        lines.append(f"{len(children)} branch(es):")
        for b in children:
            lines.append(
                f"- {self._slug_of(b.ref_id)!r} (#{b.id}): {b.reason} · "
                f"{_headline_text(b.headline)}"
            )
        return "\n".join(lines)

    def _render_diff(self, ref: Any, args: dict[str, Any] | None) -> str:
        """``view='diff'``, ``args={'against': '<slug>'}`` — spec §5.6's
        ``diff_branches``: per-block deltas between two se designs, joined
        on block uid. A pin preserves uids, so a branch lines up with its
        parent block-by-block and a relabel reads as a relabel, not as one
        removal plus one addition."""
        other_slug = str((args or {}).get("against") or "").strip()
        slug = str(ref.slug)
        if not other_slug:
            raise BadInput(
                'view=\'diff\' needs "against": "<other se design>"',
                next=f"{render_verb('get', 'se', id=slug, view='diff', against='<parent or branch slug>')}",
            )
        other = host_of(self.store).designs.find(other_slug)
        if other is None:
            raise persist.design_not_found(self.store, other_slug)
        mine = _blocks_by_uid(host_of(self.store).designs.load(ref.id))
        theirs = _blocks_by_uid(host_of(self.store).designs.load(other.id))
        lines = [f"# se diff '{other_slug}' → '{slug}' (joined on block uid)", ""]
        changed = 0
        for uid in sorted(set(mine) | set(theirs)):
            a, b = theirs.get(uid), mine.get(uid)
            if a is None and b is not None:
                lines.append(f"+ #{uid} {b['name']!r} added")
            elif b is None and a is not None:
                lines.append(f"- #{uid} {a['name']!r} removed")
            elif a is not None and b is not None and a != b:
                deltas = [
                    f"{k}: {_short(a.get(k))} -> {_short(b.get(k))}"
                    for k in sorted(set(a) | set(b))
                    if a.get(k) != b.get(k)
                ]
                lines.append(f"~ #{uid} {b['name']!r}: " + "; ".join(deltas))
            else:
                continue
            changed += 1
        if not changed:
            lines.append("no block differs")
        shared = len(set(mine) & set(theirs))
        lines += ["", f"{changed} block(s) differ; {shared} uid(s) shared"]
        return "\n".join(lines)

    def _render_provenance(self, ref: Any, args: dict[str, Any] | None) -> str:
        """``view='provenance'`` — every stored number's provenance claim
        (design-state-core.md item 4): block facets and measures, one row
        each. ``args={'margin': true}`` narrows to the **margin audit**
        (entries carrying ``margin_origin``). A number with no row made no
        claim — absent is unknown, never a default."""
        margin_only = bool((args or {}).get("margin"))
        rows = host_of(self.store).designs.provenance(
            ref_id=ref.id, margin_only=margin_only
        )
        slug = str(ref.slug)
        title = "margin audit" if margin_only else "provenance"
        if not rows:
            what = (
                "no number carries a margin_origin"
                if margin_only
                else "no number carries a provenance claim yet (solvers stamp "
                "theirs; ops take provenance=)"
            )
            return f"# se design '{slug}' {title}\n\n{what}"
        lines = [
            f"# se design '{slug}' {title} ({len(rows)})",
            "",
            "| block | param | source | fidelity | solver | margin_origin | "
            "assumptions |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in rows:
            e = r["entry"]
            lines.append(
                f"| {r['block']} | {r['param']} | {e.get('source', '?')} | "
                f"{e.get('fidelity') or '—'} | {e.get('solver_id') or '—'} | "
                f"{e.get('margin_origin') or '—'} | "
                f"{'; '.join(e.get('assumptions') or []) or '—'} |"
            )
        return "\n".join(lines)

    def _render_contracts(self, tree: SeTree, ref: Any) -> str:
        """``view='contracts'`` — every connect's six-component contract
        (``?`` = unknown, never zero) with each component's provenance
        source, then the insertion cones and whether one assembly
        direction satisfies them all (:mod:`precis_se.contracts`)."""
        slug = str(ref.slug)
        lines = [f"# se design '{slug}' contracts", ""]
        declared = [c for c in tree.connects if c.contract is not None]
        bare = len(tree.connects) - len(declared)
        if declared:
            head = " | ".join(se_contracts.COMPONENTS)
            lines += [
                f"| connect | {head} | provenance |",
                "|---|" + "---|" * len(se_contracts.COMPONENTS) + "---|",
            ]
            for c in declared:
                loads = (c.contract or {}).get("loads") or {}
                claims = (c.contract or {}).get("provenance") or {}
                cells = " | ".join(
                    f"{loads[k]:g}" if k in loads else "?"
                    for k in se_contracts.COMPONENTS
                )
                sources = ", ".join(
                    f"{k} {claims[k].get('source', '?')}"
                    for k in se_contracts.COMPONENTS
                    if k in claims
                )
                lines.append(
                    f"| {c.a_block}.{c.a_port}—{c.b_block}.{c.b_port} | {cells} | "
                    f"{sources or '—'} |"
                )
            lines.append("")
        lines.append(
            f"{len(declared)} connect(s) with a contract, {bare} without "
            "(forces N, moments N·m, design frame; ? = unknown)"
        )
        cones = [
            (name, node) for name, node in sorted(tree.blocks.items()) if node.insertion
        ]
        lines += ["", "## insertion cones", ""]
        if not cones:
            lines.append(
                "none declared — set_insertion(block=, direction=, half_angle=)"
            )
            return "\n".join(lines)
        world: list[tuple[list[float], float]] = []
        for name, node in cones:
            ins = node.insertion or {}
            d = cad_pose(cad_as_vec3(node.pose), cad_as_vec3(node.rot)).apply_dir(
                cad_as_vec3(ins["direction"])
            )
            axis = [float(v) for v in d]
            world.append((axis, float(ins["half_angle_rad"])))
            lines.append(
                f"- {name}: axis [{', '.join(f'{v:.3g}' for v in axis)}] ± "
                f"{math.degrees(float(ins['half_angle_rad'])):.3g}°"
            )
        common = se_contracts.common_direction(world)
        lines.append("")
        lines.append(
            "one assembly direction fits all: ["
            + ", ".join(f"{v:.3g}" for v in common)
            + "]"
            if common is not None
            else "NO single assembly direction fits every cone "
            "(validate: insertion_cones_disjoint)"
        )
        return "\n".join(lines)

    def _slug_of(self, ref_id: int) -> str:
        """An se design's slug by ref id (``ref <id>`` when it is gone)."""
        slug = host_of(self.store).designs.slug_of(ref_id)
        return slug if slug is not None else f"ref {ref_id}"

    def _render_revisions(self, ref: Any) -> str:
        host = host_of(self.store)
        revs = host.history.list_revisions(ref.id)
        if not revs:
            return (
                f"# se design '{ref.slug}' revisions\n\n"
                "no recorded revisions (saved before the ledger existed)"
            )
        ckpts = {c.id: c for c in host.history.list_checkpoints(ref.id)}
        held = set()
        if host.designs.fills("restore"):
            path = host.designs.reference(ref.id)["path"]
            assert path is not None
            held = {version.revision for version in host.documents().versions(path)}
        lines = [
            f"# se design '{ref.slug}' revisions ({len(revs)})",
            "",
            "| rev | time (UTC) | ops | blocks | undo |",
            "|---|---|---|---|---|",
        ]
        for r in revs:
            when = (
                r.created_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%SZ")
                if r.created_at
                else "?"
            )
            names = ", ".join(
                str(o.get("op", "?")) for o in r.ops if isinstance(o, dict)
            )
            ck = ckpts.get(r.checkpoint_id) if r.checkpoint_id is not None else None
            blocks = (ck.headline or {}).get("blocks", "?") if ck else "?"
            if isinstance(r, DocumentRevision) and r.state is None:
                undo = "before the port"
            elif isinstance(r, DocumentRevision) and r.state in held:
                undo = "reachable"
            else:
                undo = "not held"
            lines.append(f"| {r.rev} | {when} | {names or '—'} | {blocks} | {undo} |")
        lines += [
            "",
            f"restore: {render_verb('edit', 'se', id=str(ref.slug), ops=[{'op': 'restore_revision', 'rev': '<N>'}])}",
        ]
        named = [c for c in ckpts.values() if not c.label.startswith(_REV_LABEL_PREFIX)]
        if named:
            lines += ["", f"## named checkpoints ({len(named)})", ""]
            for c in named:  # newest first, as list_checkpoints orders them
                why = f" — {c.reason}" if c.reason else ""
                lines.append(
                    f"- {c.label!r}: envelope revision {c.envelope_revision} · "
                    f"{_headline_text(c.headline)}{why}"
                )
            lines += [
                "",
                f"restore one: {render_verb('edit', 'se', id=str(ref.slug), ops=[{'op': 'restore', 'label': '<label>'}])}",
            ]
        return "\n".join(lines)

    # ── get ──────────────────────────────────────────────────────────
    def get(
        self,
        *,
        id: str | int | None = None,
        view: str | None = None,
        args: dict[str, Any] | None = None,
        **_kw: Any,
    ) -> Response:
        """Thin display-preference shell: binds the respond-in-kind
        recorder, the sticky ``meta.prefunits`` and per-call
        ``args.prefunits`` scopes for the whole get
        (:mod:`precis.utils.units`). The ref fetch doubles as the sticky
        read and is handed to ``_get_impl`` so the get does one
        ``get_ref``, not two."""
        used: dict[Dimension, str | None] = {}
        call_pref = parse_prefunits(
            (args or {}).get("prefunits"), arg_name="args.prefunits"
        )
        meta_pref: dict[Dimension, str] = {}
        ref: Any = _MISSING
        if (
            isinstance(id, (str, int))
            and str(id).strip() not in ("", "/")
            and (view or "").strip().lower() not in ("completion", "completion_digest")
        ):
            ref = host_of(self.store).designs.find(
                id if isinstance(id, int) else id.strip()
            )
            if ref is not None:
                meta_pref = _meta_prefunits(ref.meta)
        with (
            capture_used_units(used),
            sticky_prefunits_scope(meta_pref),
            prefunits_scope(call_pref),
        ):
            return self._get_impl(
                id=id, view=view, args=args, _prefetched_ref=ref, **_kw
            )

    def _get_impl(
        self,
        *,
        id: str | int | None = None,
        view: str | None = None,
        args: dict[str, Any] | None = None,
        _prefetched_ref: Any = _MISSING,
        **_kw: Any,
    ) -> Response:
        if id is None or (isinstance(id, str) and id.strip() in ("", "/")):
            if (view or "").strip().lower() == "joints":
                # The joint vocabulary is design-independent — it serves
                # without an id so a script/skill author can reach it
                # before any design exists (gr518167).
                return Response(body=se_joints.render_vocabulary())
            if (view or "").strip().lower() in ("completion", "completion_digest"):
                raise BadInput("completion requires a specific SE design id")
            if (view or "").strip().lower() == "surface_deviation":
                raise BadInput(
                    "surface_deviation requires a specific SE design id",
                    next='get {"path": "se/get", "id": "<design>", "view": "surface_deviation", "block": "<bound-block-or-#uid>", "target": {"features": []}, "z_offset_A": 0}'
                    "; features=[] explicitly authors a flat sheet; "
                    "supply your authored feature profiles for a shaped target",
                )
            return self._render_list()
        completion_view = (view or "").strip().lower()
        if _prefetched_ref is not _MISSING:
            ref = _prefetched_ref
        else:
            ref = host_of(self.store).designs.find(
                id if isinstance(id, int) else str(id).strip()
            )
        if ref is None:
            hint = (
                "se get without an id lists the live designs. A retired design "
                "is not found by its number once a newer design has taken its slug."
                if isinstance(id, int)
                else None
            )
            raise persist.design_not_found(self.store, str(id).strip(), next=hint)
        if completion_view in ("completion", "completion_digest"):
            from precis_se.completion import read_se_completion

            try:
                body = read_se_completion(
                    self.store,
                    ref.id,
                    args or {},
                    digest=completion_view == "completion_digest",
                )
            except (ValueError, TypeError) as exc:
                raise BadInput(str(exc)) from exc
            if body is None:
                raise NotFound(f"se design {id!r} no longer exists")
            return Response(body=body, ref_id=ref.id)
        tree = host_of(self.store).designs.load(ref.id)
        tree.own_slug = str(ref.slug)
        tree.foreign = self._foreign_resolver()
        v = (view or "").strip().lower()
        _vet_view_args(v, args)
        state_map = _state_arg_map(self.store, ref.id, tree, args)
        if state_map:
            _apply_state_arg(tree, state_map)
        if v in ("", "tree"):
            description = str((ref.meta or {}).get("description") or "").strip()
            tag_line = ""
            ref_tags = host_of(self.store).links.tags(ref.id)
            if ref_tags:
                tag_line = "\ntags: " + " ".join(str(t) for t in ref_tags)
            return Response(
                body=_render_tree(
                    tree,
                    ref.title or str(ref.slug),
                    description,
                    bound_summaries=se_atomic_render.bound_structure_summaries(
                        self.store, tree
                    ),
                    relax_states=se_atomic_render.bound_relax_states(self.store, tree),
                )
                + tag_line
            )
        if v in ("block", "surface_deviation"):
            # gr503026: 'block' is the canonical selector (every sibling
            # view names it that); 'name' stays accepted as a deprecated
            # alias and appends a hint to the rendered body.
            name = (args or {}).get("block")
            alias = (args or {}).get("name")
            if (
                name is not None
                and alias is not None
                and str(name).strip() != str(alias).strip()
            ):
                raise BadInput(
                    f"{render_verb('get', 'se', view=v)}: args 'block' and 'name' "
                    f"disagree ({str(name).strip()!r} vs "
                    f"{str(alias).strip()!r}) — 'block' is canonical; "
                    "'name' is the deprecated alias"
                )
            sel = name if name is not None else alias
            if not sel or not str(sel).strip():
                raise BadInput(
                    f'{render_verb("get", "se", view=v)} requires "block": "<block>"'
                )
            block_name = str(sel).strip()
            deprecated_hint = (
                '\n\n⚠ "name": "<name>" is a deprecated alias on this '
                'view — use "block": "<block>"'
                if alias is not None
                else ""
            )
            # A label OR a uid ('#41') — :mod:`precis_se.identity`, the
            # agent-facing half of the uid cutover.
            try:
                node = resolve_block(tree, block_name)
            except AmbiguousLabel as exc:
                raise BadInput(str(exc)) from exc
            if node is None:
                raise NotFound(no_block_msg(tree, block_name))
            if v == "surface_deviation":
                from precis_se.atomic.surface_deviation import render_surface_deviation

                return Response(
                    body=render_surface_deviation(
                        self.store, node, args or {}, design_slug=str(ref.slug)
                    )
                    + deprecated_hint
                )
            return Response(
                body=_render_block(tree, node, self.store, ref.id) + deprecated_hint
            )
        if v == "report":
            return Response(body=_render_report(self.store, tree, args))
        if v == "catalogue":
            return Response(body=_render_catalogue(self.store, tree, args))
        if v == "ports":
            return Response(body=_render_ports(tree))
        if v == "connects":
            return Response(body=_render_connects(tree))
        if v == "topology":
            return Response(body=_render_topology(tree))
        if v == "chain":
            return Response(body=_render_chain(tree))
        if v == "export":
            from precis_se.chain.export import render_export

            def _load_structure(slug: str) -> tuple[Any, dict[str, Any]] | None:
                src = host_of(self.store).records.get("structure", slug)
                if src is None:
                    return None
                scene, _handles = host_of(self.store).structures.load(src.id)
                return scene, dict(src.meta or {})

            return Response(
                body=render_export(
                    tree,
                    (args or {}).get("format"),
                    design=str(ref.slug or id),
                    load_structure=_load_structure,
                )
            )
        if v == "cut":
            return Response(body=self._render_cut(ref, args))
        if v == "revisions":
            return Response(body=self._render_revisions(ref))
        if v == "branches":
            return Response(body=self._render_branches(ref))
        if v == "diff":
            return Response(body=self._render_diff(ref, args))
        if v == "provenance":
            return Response(body=self._render_provenance(ref, args))
        if v == "contracts":
            return Response(body=self._render_contracts(tree, ref))
        if v == "measures":
            return Response(body=_render_measures(tree))
        if v == "datums":
            return Response(body=_render_datums(tree))
        if v == "pockets":
            return Response(body=_render_pockets(tree))
        if v == "ray":
            return Response(body=self._render_ray(tree, ref, args or {}))
        if v == "rays":
            from precis_se import rays as se_rays

            return Response(body=se_rays.render_rays(tree, str(ref.slug)))
        if v == "inspect":
            from precis_se.inspect_view import render_inspect

            return Response(body=render_inspect(tree, str(ref.slug), args or {}))
        if v == "suggest_checks":
            from precis_se import suggest_checks as se_suggest

            return Response(body=se_suggest.render_suggest_checks(tree, str(ref.slug)))
        if v == "validate":
            return Response(body=self._render_validate(tree, ref.id, args))
        if v == "trace":
            return Response(body=self._render_trace(tree, ref.id, args))
        if v == "parameterize":
            return Response(body=self._render_parameterize(tree, ref, args))
        if v == "mechanics":
            return Response(body=se_atomic_render.render_mechanics(self.store, tree))
        if v == "literature":
            block_arg = (args or {}).get("block")
            lit_block: str | None = str(block_arg).strip() if block_arg else None
            if lit_block and lit_block not in tree.blocks:
                raise NotFound(no_block_msg(tree, lit_block))
            return se_atomic_render.render_literature(
                host_of(self.hub), tree, ref, block_name=lit_block
            )
        if v == "clearance":
            return Response(body=_render_clearance(self.store, tree, args))
        if v == "sites":
            with se_atomic_clearance.atomic_help_hint():
                body = se_atomic_sites.render_sites(self.store, tree, args)
            return Response(body=body)
        if v == "sweep":
            return Response(body=_render_sweep(self.store, ref.id, tree))
        if v == "stations":
            return Response(body=_render_stations(self.store, ref.id, tree, args))
        if v == "pick":
            return Response(body=_render_pick(self.store, tree, args))
        if v == "surface":
            from precis_se.properties.surface import render_surface

            name = (args or {}).get("block")
            if not name or not str(name).strip():
                raise BadInput(
                    'get {"path": "se/get", "view": "surface"} requires "block": "<block>"',
                    next="args={'block': '<structure-bound block>', "
                    "'charge'?: 0, 'multiplicity'?: 2, 'format'?: 'json'}",
                )
            try:
                node = resolve_block(tree, str(name).strip())
            except AmbiguousLabel as exc:
                raise BadInput(str(exc)) from exc
            if node is None:
                raise NotFound(no_block_msg(tree, str(name).strip()))
            return Response(body=render_surface(self.store, node, args or {}))
        if v == "flow":
            from precis_se.flow import render_flow

            return Response(body=render_flow(self.store, tree, args or {}))
        if v == "drc":
            # One wall-clock deadline for the whole view (gr529278): the
            # fdm print-status pass and the validate digest share it —
            # the pointer does not open a fresh budget of its own.
            deadline = time.monotonic() + se_validate.VALIDATE_VIEW_BUDGET_S
            body = _render_drc(
                tree,
                self.store,
                ref.id,
                _scenario_line(self.store, ref.id)
                + "\n"
                + _envelope_revision_line(self.store, ref.id),
                args,
            )
            try:
                body += self._fdm_drc_pointer(tree, deadline=deadline)
            except se_printing.PrintUnsupported as exc:
                raise Unsupported(
                    str(exc), next="pip install --force-reinstall 'precis-mcp'"
                ) from exc
            digest, qualifier = self._validate_digest(
                self._validate_findings(tree, ref.id, deadline=deadline)
            )
            if qualifier:
                body = body.replace(
                    "✓ no DRC findings", "no DRC findings" + qualifier, 1
                )
            return Response(body=body.rstrip("\n") + "\n\n" + digest)
        if v == "kinematics":
            return Response(body=self._render_kinematics(tree, ref.id))
        if v == "joints":
            return Response(body=se_joints.render_vocabulary())
        if v == "bom":
            return Response(body=self._render_bom(tree))
        if v == "order":
            return Response(body=self._render_order(tree, ref.id))
        if v == "fasten":
            return Response(body=_render_fasten(tree))
        if v == "fit":
            from precis_se import fit as se_fit

            return Response(body=se_fit.render_fit(self.store, tree, ref, args))
        if v == "interview":
            return Response(body=_render_interview(tree))
        if v == "freedom":
            return Response(body=_render_freedom(tree))
        if v == "assembly_check":
            from precis_se import assembly_check as se_assembly_check

            return Response(
                body=se_assembly_check.render(
                    se_assembly_check.assembly_check(self.store, tree, ref.id)
                )
            )
        if v == "stability":
            return Response(body=_render_stability(tree, args))
        if v == "fret":
            return Response(body=_render_fret(tree))
        if v == "print":
            return self._render_print(tree, ref, args or {})
        if v == "fab":
            return Response(body=self._render_fab(tree))
        if v == "ops":
            from precis_se.ops_export import render_ops

            slug = str(ref.slug)
            return Response(
                body=render_ops(tree, ref.title or slug, args, slug=slug),
                # An oversized unsliced export refuses with the targeted
                # slice call rather than returning a partial payload.
                result_budget_hint=(
                    f"{render_verb('get', 'se', id=slug, view='ops', page='<n>', page_size='<count>')}"
                    " "
                    "fetches one slice of the ops list — the concatenated "
                    "slices' `ops` arrays are the whole replayable export"
                ),
            )
        if v == "links":
            from precis.handlers._links_render import render_links_view

            a = args or {}
            return render_links_view(
                self.store,
                ref,
                sense="se",
                limit=a.get("limit"),
                cursor=a.get("cursor"),
            )
        raise BadInput(
            f"unknown se view {view!r}",
            next=_unknown_view_next(v),
        )

    def eye(
        self,
        *,
        id: str | int | None = None,
        extent: Any = "fisheye",
        q: str | None = None,
        ring: Any = None,
    ) -> Response:
        """The fisheye ladder — ``<slug>`` is the note eye, ``<slug>~<focus>``
        the spatial eye (:mod:`precis_se.eyeview`; structure-workspaces
        slice 2e). Focus: ``<block>#<label>`` / ``<block>/<path>`` /
        ``#uid:<path>`` / ``<block>#<ord>`` (one atom), ``frame:<key>``
        (a trace frame), or any region selector (``pi:<block>#<id>``,
        ``atoms:``, ``sites:``, ``mol:``, …). ``eyeview`` lazy-imports
        back into this module for ``_trace_context``/``_atom_lookup``."""
        from precis.handlers._eye import EYE_NEXT
        from precis.utils.eye_render import parse_extent
        from precis_se import eyeview

        try:
            ext, recall = parse_extent(extent)
        except ValueError as exc:
            raise BadInput(str(exc), next=EYE_NEXT) from exc
        s = str(id or "").strip()
        slug, sep, focus = s.partition("~")
        ref = host_of(self.store).designs.find(slug)
        if ref is None:
            raise NotFound(
                f"se design {slug!r} not found",
                next='search {"t": "se", "q": "..."} to find one',
            )
        if not sep or not focus.strip():
            return Response(
                body=eyeview.note_eye(
                    self.store, ref, ext, recall=recall, q=q, ring=ring
                )
            )
        if focus.lstrip("-").isdigit():
            # A digit ~ suffix is the chunk selector, not an atom
            # ordinal — the base eye's note/chunk path owns it.
            return super().eye(id=s, extent=extent, q=q, ring=ring)
        if recall:
            raise Unsupported(eyeview._RECALL_MSG, next=eyeview._RECALL_NEXT)
        tree = host_of(self.store).designs.load(ref.id)
        tree.own_slug = str(ref.slug)
        tree.foreign = self._foreign_resolver()
        if focus.startswith("ray:"):
            return Response(
                body=eyeview.ray_eye(
                    self.store, tree, str(ref.slug), focus[len("ray:") :].strip(), ext
                )
            )
        return Response(
            body=eyeview.render(
                self.store, tree, str(ref.slug), focus, ext, q=q, ring=ring
            )
        )

    def _validate_findings(
        self,
        tree: SeTree,
        ref_id: int,
        load_cases: list[se_stability.LoadCase] | None = None,
        deadline: float | None = None,
    ) -> list[Any]:
        """Method seam over :func:`validate_findings` (``view='drc'``)."""
        return validate_findings(
            self.store, tree, ref_id, load_cases=load_cases, deadline=deadline
        )

    def _reply_digest(self, tree: SeTree, ref_id: int) -> str:
        """The one-line validate digest a put/edit reply ends with
        (gr470909 — a silent pile-up stayed silent because nothing on the
        write path said "validate has findings"). Findings, never a
        refusal: the edit is already saved, and a validate crash must not
        turn it into a raised call."""
        try:
            digest, _qualifier = self._validate_digest(
                self._validate_findings(tree, ref_id)
            )
        except Exception as exc:
            log.warning("se: reply validate digest failed for %s: %s", ref_id, exc)
            return "validate: unavailable — see view='validate'"
        return digest

    @staticmethod
    def _validate_digest(findings: list[Any]) -> tuple[str, str]:
        """Method seam over :func:`validate_digest` (``view='drc'``)."""
        return validate_digest(findings)

    def _render_ray(self, tree: SeTree, ref: Any, args: dict[str, Any]) -> str:
        """``view='ray'`` (structure-workspaces 2r): a stored ray by
        ``name`` — or a transient one from ``block``/``origin``/
        ``direction``/``length`` — recomputed; ``from`` resumes past the
        hit cap; ``against`` (``'last'``/digest index/``'v<N>'`` — a
        design revision's checkpoint digest, gr521594) diffs against the
        events recomputed at that digest's structure versions."""
        from precis.utils.units import parse_quantity
        from precis_se import rays as se_rays

        slug = str(ref.slug)
        name = args.get("name")
        try:
            if name:
                hit = se_rays.find_ray(tree, str(name).strip())
                if hit is None:
                    roster = ", ".join(s.name for _b, s in se_rays.all_rays(tree))
                    raise NotFound(
                        f"no ray {name!r} on {slug} (rays: {roster or 'none'})",
                        next=f"{render_verb('get', 'se', id=slug, view='rays')}",
                    )
                block, spec = hit
            else:
                block = str(args.get("block") or "").strip()
                if not block or "length" not in args:
                    raise BadInput(
                        'view=\'ray\' needs "name": "<ray>" or a transient '
                        "ray {'block', 'origin', 'direction', 'length'}",
                        next=f"{render_verb('get', 'se', id=slug, view='rays')}",
                    )
                try:
                    bnode = resolve_block(tree, block)
                except AmbiguousLabel as exc:
                    raise BadInput(
                        str(exc), next="name the block by uid ('#<uid>') instead"
                    ) from exc
                if bnode is None:
                    raise NotFound(
                        no_block_msg(tree, block),
                        next=f"{render_verb('get', 'se', id=slug)} lists the blocks",
                    )
                block = bnode.name
                spec = se_rays.RaySpec(name="(transient)")
                se_rays.apply_fields(spec, args, partial=False)
            obs = se_rays.observe(tree, block, spec, slug=slug)
            if args.get("against") is not None:
                against = args["against"]
                if isinstance(against, str) and re.fullmatch(
                    r"v\d+", against.strip(), re.IGNORECASE
                ):
                    dg = self._ray_digest_at_revision(
                        ref, spec, int(against.strip()[1:])
                    )
                else:
                    dg = se_rays.pick_digest(
                        spec, against, current_hash=se_rays.event_hash(obs)
                    )
                scenes = {}
                for sslug, ver in (dg.get("structures") or {}).items():
                    sref = host_of(self.store).records.get("structure", sslug)
                    if sref is None or ver is None:
                        continue
                    scenes[sslug], _h = host_of(self.store).structures.load(
                        sref.id, version=int(ver)
                    )
                old = se_rays.observe(tree, block, spec, slug=slug, scenes=scenes)
                vers = " · ".join(
                    f"{s} v{v}→v{obs.structures.get(s)}"
                    for s, v in sorted((dg.get("structures") or {}).items())
                )
                return "\n".join(
                    [
                        se_rays.header(obs),
                        f"against {args['against']} ({dg.get('at')}"
                        + (
                            f" · {', '.join(f'{k} {v}' for k, v in dg['service'].items())}"
                            if dg.get("service")
                            else ""
                        )
                        + f"; {vers or '—'})",
                        *se_rays.diff_lines(old, obs),
                    ]
                )
        except se_rays.RayError as exc:
            raise BadInput(
                str(exc), next=f"{render_verb('get', 'se', id=slug, view='rays')}"
            ) from exc
        start = None
        if args.get("from") is not None:
            raw = args["from"]
            start = (
                float(raw)
                if isinstance(raw, (int, float))
                else float(parse_quantity(str(raw), "length", arg_name="from"))
            )
        lines = [se_rays.header(obs)]
        made = se_rays.made_by_text(self.store, tree, block, spec)
        if made:
            lines.append(made)
        lines.extend(se_rays.hit_lines(obs, start=start))
        return "\n".join(lines)

    def _ray_digest_at_revision(self, ref: Any, spec: Any, n: int) -> dict[str, Any]:
        """``against='v<N>'`` (gr521594): the newest digest the rev-N
        checkpoint stored for this ray. Its ``structures`` map is the
        version pin ``observe(scenes=…)`` replays at — a rev-N snapshot
        carries each block's ``rays`` with their digests, so "what did
        this ray see at rev N" is a checkpoint read, not a replay. The
        digest's ``at`` may predate the rev (digests land on observe,
        checkpoints on save); the versions are what matter."""
        slug = str(ref.slug)
        if n < 1:
            raise BadInput(
                "against='v<N>' — revisions are 1-based",
                next=f"{render_verb('get', 'se', id=slug, view='revisions')}",
            )
        ckpt = host_of(self.store).history.load_checkpoint(ref.id, f"rev-{n}")
        if ckpt is None:
            revs = host_of(self.store).history.list_revisions(ref.id)
            raise BadInput(
                f"{slug} has no rev-{n} ({len(revs)} revision(s) recorded)",
                next=f"{render_verb('get', 'se', id=slug, view='revisions')}",
            )
        for b in ckpt.payload.get("blocks") or []:
            ray = (b.get("rays") or {}).get(spec.name)
            if ray is not None and ray.get("digests"):
                return dict(ray["digests"][-1])
        raise BadInput(
            f"rev-{n}'s checkpoint has no digest for ray {spec.name!r} — "
            "the ray was not observed before that revision",
            next=f"{render_verb('get', 'se', id=slug, view='ray', name='<name>', against='last')}",
        )

    def _render_trace(
        self, tree: SeTree, ref_id: int, args: dict[str, Any] | None = None
    ) -> str:
        """``view='trace'`` — the construction-trace asks (spec
        §Construction traces, slice 2t): ``atom`` → who put it here
        (``touched`` adds the modifier frames), ``frame`` → the frame
        card, ``atoms`` → the set's LCA + coverage, ``against`` → run vs
        run diff, no args → the design's trace summary. The stored doc is
        the ``ws_trace`` chunk on the run job (or the design's own ref for
        a containerless import); bound structures' ``maker`` ids index
        into it (:mod:`precis_se.traceview`)."""
        from precis_se import traceview as tv

        a = args or {}
        ctx = _trace_context(tree)
        docs = [bt.doc for bt in ctx.values() if bt.doc is not None]
        if "against" in a:
            raw = str(a.get("against")).strip()
            if not raw.isdigit():
                raise BadInput(
                    f"view='trace' args['against'] is a run job ref id, "
                    f"got {a.get('against')!r}",
                    next=_TRACE_NEXT,
                )
            if not docs:
                raise BadInput(_NO_TRACE, next=_TRACE_NEXT)
            new = next(d for d in docs if d is not None)
            old = (getattr(tree, "traces", None) or (lambda r: None))(
                {"run_job": int(raw)}
            )
            if old is None:
                raise BadInput(
                    f"no ws_trace chunk on ref {raw} — 'against' names a "
                    "run job (or the design ref for a containerless import)",
                    next=_TRACE_NEXT,
                )
            return f"run diff vs {raw}:\n" + tv.render_diff(
                tv.diff(tv.Trace(old), tv.Trace(new)), ws=tv.Trace(new).ws
            )
        if not docs:
            return _NO_TRACE
        traces = {id(d): tv.Trace(d) for d in docs}
        if "atom" in a:
            blk, ref = _split_atom_ref(tree, a["atom"])
            if blk is None:
                blk = str(a.get("block") or "").strip() or None
            hit = _atom_lookup(ctx, tree, blk, ref)
            if isinstance(hit, str):
                raise BadInput(hit, next=_TRACE_NEXT)
            name, ordinal, atom = hit
            bt = ctx[name]
            tr = traces[id(bt.doc)]
            fr = tr.maker_frame(atom.maker)
            if fr is None:
                return (
                    f"{name}/{list(bt.scene.atoms)[ordinal]}: no maker — the "
                    "atom was not placed by a traced call"
                )
            body = tv.chain_line(tr.path(fr), fr, ws=tr.ws)
            if a.get("touched"):
                mods = [f for f in tr.modifiers(ordinal) if f is not fr]
                if mods:
                    body += "\nchanged by: " + " · ".join(
                        tv.line(f, tr.ws) for f in mods
                    )
            return body
        if "atoms" in a:
            items = a["atoms"]
            if not isinstance(items, (list, tuple)):
                items = [x.strip() for x in str(items).split(",") if x.strip()]
            makers: list[int] = []
            bt0: _BlockTrace | None = None
            misses: list[str] = []
            for item in items:
                blk, ref = _split_atom_ref(tree, item)
                if blk is None:
                    blk = str(a.get("block") or "").strip() or None
                hit = _atom_lookup(ctx, tree, blk, ref)
                if isinstance(hit, str):
                    raise BadInput(f"atoms item {item!r}: {hit}", next=_TRACE_NEXT)
                name, _ordinal, atom = hit
                bt = ctx[name]
                if bt.doc is None:
                    misses.append(name)
                    continue
                if bt0 is not None and bt.doc is not bt0.doc:
                    raise BadInput(
                        "the atoms span several run traces — the LCA is "
                        "per-run; query per block or per run",
                        next=_TRACE_NEXT,
                    )
                bt0 = bt
                if atom.maker is not None:
                    makers.append(int(atom.maker))
            if bt0 is None or not makers:
                raise BadInput(
                    _NO_TRACE if not misses else f"no makers on {', '.join(misses)}",
                    next=_TRACE_NEXT,
                )
            tr = traces[id(bt0.doc)]
            lca = tr.lca(makers)
            if lca is None:
                return "no common frame — the atoms have no makers in this trace"
            ids = tr.subtree_ids(str(lca["key"]))
            covered = sum(1 for m in makers if m in ids)
            placed = {
                i
                for i, at in enumerate(bt0.scene.atoms.values())
                if at.maker is not None and int(at.maker) in ids
            }
            parts = [
                f"LCA: {tv.line(lca)} · covers {covered}/{len(makers)}",
            ]
            rest = len(placed) - covered
            if rest > 0:
                parts.append(
                    f"it also made {rest} not in your set → frame:{lca['key']}/rest"
                )
            stray_ids = {m for m in makers if m not in ids}
            if stray_ids:
                stray = sorted(
                    {
                        tv.line(fr)
                        for m in stray_ids
                        if (fr := tr.maker_frame(m)) is not None
                    }
                )
                parts.append("strays into: " + " · ".join(stray))
            return "\n".join(parts)
        if "frame" in a:
            key = str(a["frame"]).strip()
            for bt in ctx.values():
                if bt.doc is None:
                    continue
                tr = traces[id(bt.doc)]
                fr = tr.frame(key)
                if fr is None:
                    continue
                samples = []
                if bt.scene is not None:
                    ids = tr.subtree_ids(key)
                    labels = list(bt.scene.atoms)
                    samples = [
                        f"{next(n for n, b in ctx.items() if b is bt)}/{labels[i]}"
                        for i, at in enumerate(bt.scene.atoms.values())
                        if at.maker is not None and int(at.maker) in ids
                    ][:3]
                return tv.card(tr, key, samples=samples)
            top = [
                f["key"] for tr in traces.values() for f in tr.children.get(None, [])
            ]
            raise BadInput(
                f"frame {key!r} is not in any of this design's traces",
                next=_TRACE_NEXT,
                options=top,
            )
        # No args: the design's trace summary — one line per top frame,
        # then which script line made which block (gr514244 — the macro
        # leg's per-block made-by is the listing a structure-only
        # summary never had). Instance nodes resolve to their
        # template's maker line, so the listing names template blocks.
        out = []
        seen: set[int] = set()
        for name in sorted(ctx):
            bt = ctx[name]
            if bt.doc is None or id(bt.doc) in seen:
                continue
            seen.add(id(bt.doc))
            tr = traces[id(bt.doc)]
            run = tr.run
            out.append(
                f"trace {bt.bound} — workspace {run.get('workspace')}, "
                f"{len(tr.frames)} frames"
            )
            for f in tr.children.get(None, []):
                out.append(f"  {tv.line(f, tr.ws)}")
            if len(out) > 40:
                break
        made = [
            f"  {name}: {line.removeprefix('made-by: ')}"
            for name, node in sorted(tree.blocks.items())
            if node.template is None and (line := _made_by_line(self.store, tree, node))
        ]
        if made:
            out.append("made-by:")
            out.extend(made)
        out.append(
            "asks: args={'atom': '<block>/<path>'|'frame': '<key>'|"
            "'atoms': [...]|'against': <run_job>}"
        )
        return "\n".join(out)

    def _render_parameterize(
        self, tree: SeTree, ref: Any, args: dict[str, Any] | None = None
    ) -> str:
        """``view='parameterize'`` (gr521589) — a trace ``frame`` plus an
        ``arg`` name → the parameter-extracting rewrite of the workspace
        script, as a unified diff. Read-only: the frame's ``args`` digest
        names the value the arg was bound to and ``src``/``line`` locate
        the call site; the script text comes from the workspace's folder
        (the same refs the ``ws-<slug>`` python root materialises —
        ``WorkspaceRoots._folder``/``._files`` are the DB read half of
        it). The agent applies the proposal through the normal
        ``edit(kind='plaintext')`` path and re-runs."""
        from precis.handlers._python_ws import WorkspaceRoots
        from precis_se import parameterize as se_parameterize
        from precis_se import traceview as tv

        a = args or {}
        frame_sel = str(a.get("frame") or "").strip()
        arg = str(a.get("arg") or "").strip()
        if not frame_sel or not arg:
            raise BadInput(
                'view=\'parameterize\' needs "frame": "<key>", "arg": "<arg name>"',
                next=_PARAM_NEXT,
            )
        key = frame_sel.removeprefix("frame:").strip()
        ctx = _trace_context(tree)
        hit: tuple[_BlockTrace, tv.Trace, dict[str, Any]] | None = None
        for bt in ctx.values():
            if bt.doc is None:
                continue
            tr = tv.Trace(bt.doc)
            fr = tr.frame(key)
            if fr is not None:
                hit = (bt, tr, fr)
                break
        if hit is None:
            docs = [bt.doc for bt in ctx.values() if bt.doc is not None]
            if not docs:
                raise BadInput(_NO_TRACE, next=_TRACE_NEXT)
            top = [
                f["key"]
                for tr in {id(d): tv.Trace(d) for d in docs}.values()
                for f in tr.children.get(None, [])
            ]
            raise BadInput(
                f"frame {key!r} is not in any of this design's traces",
                next=_PARAM_NEXT,
                options=top,
            )
        bt, tr, fr = hit
        if not fr.get("src"):
            raise BadInput(
                f"frame {key} has no src — it was minted outside the "
                "workspace script (a driver or library line)",
                next=f"{render_verb('get', 'se', id=str(ref.slug), view='trace', frame=key)}"
                f" shows the frame's site",
            )
        file = str(fr.get("file") or "")
        fargs = fr.get("args") or {}
        if arg not in fargs:
            raise BadInput(
                f"frame {key}'s args digest has no {arg!r} "
                f"(args: {', '.join(sorted(fargs)) or 'none'})",
                next=f'"frame": {json.dumps(key, ensure_ascii=False, default=str)}, "arg": "<digest name>"',
            )
        ws = str((bt.meta.get("generated") or {}).get("workspace") or tr.ws or "")
        if not ws:
            raise BadInput(
                f"frame {key}'s run names no workspace — no script folder to rewrite",
                next="parameterize reads workspace runs only — an op "
                "trace has no script",
            )
        roots = WorkspaceRoots(self.store)
        folder = roots._folder(ws)
        if folder is None:
            raise BadInput(
                f"workspace {ws!r} has no folder ref — its script files "
                "were never synced",
                next=f"re-import with 'files' — {render_verb('edit', 'se', ops=[{'op': 'import_workspace', 'workspace': ws, 'run': {}, 'files': {}}])}",
            )
        folder_id, _ws_meta = folder
        scripts = roots._files(folder_id)
        script = scripts.get(file)
        if script is None:
            raise BadInput(
                f"{file!r} is not in workspace {ws!r}'s folder "
                f"({', '.join(sorted(scripts)) or 'empty'})",
                next="re-sync 'files' via the import_workspace op — the "
                "folder is the script's live copy",
            )
        rw = se_parameterize.parameterize(
            script,
            int(fr.get("line") or 0),
            arg,
            value=fargs[arg],
            src=str(fr.get("src")),
            filename=file,
            frame=fr,
        )
        body = [rw.summary]
        if rw.note:
            body.append(rw.note)
        body += ["", rw.diff]
        if rw.candidates:
            body += [
                "",
                f"candidates — the same literal elsewhere in {rw.scope} "
                "(listed, not rewritten):",
                *(f"  {file}:{c.line}: {c.text}" for c in rw.candidates),
            ]
        file_slug = workspace_import._file_slug(file)
        body.append(
            render_next_section(
                [
                    (
                        f"{render_verb('edit', 'plaintext', id=f'ws-{ws}--{file_slug}', mode='find-replace', find='<find>', text='<text>')}",
                        "apply the diff's hunks — the folder file is the "
                        "live script; re-run the workspace after",
                    ),
                ]
            )
        )
        return "\n".join(body)

    def _render_validate(
        self, tree: SeTree, ref_id: int, args: dict[str, Any] | None = None
    ) -> str:
        """``view='validate'`` — :mod:`precis_se.validate`'s findings plus
        :func:`precis_se.atomic.validate.validate_atomic`'s, under the
        filled-fraction honesty header, on BOTH the clean and the findings
        branch (a fresh scaffold trivially has no findings, and a bare
        check-mark would misread as done).

        :func:`precis_se.validate.validate` stays pure over ``tree`` by
        contract; two store-aware finding sets are appended here instead
        — :func:`precis_se.validate.port_override_unapplied_findings`
        (R2, declared states live in the shared ``design_states`` table,
        not on the tree) and the atomic chemistry checks, which need
        every bound ``structure`` design hydrated
        (:func:`precis_se.atomic.render.hydrate_bound_scenes` — the
        "assemble in the view path, keep the checker pure" split), and a
        design with no ``structure`` binding anywhere hydrates nothing, so
        a plain se design pays one set-comprehension for the atomic tier.

        The header also records **which scenario governed** these checks
        (:func:`_scenario_line`) — a verdict whose production context isn't
        stated can't be re-read later."""
        previous = se_finding_id.parse_previous(args)
        deadline = time.monotonic() + se_validate.VALIDATE_VIEW_BUDGET_S
        findings = self._validate_findings(
            tree,
            ref_id,
            load_cases=_load_cases_arg(tree, args),
            deadline=deadline,
        )
        header_lines = [
            _fill_fraction_line(tree),
            _scenario_line(self.store, ref_id),
            _envelope_revision_line(self.store, ref_id),
        ]
        atomic_line = se_atomic_render.atomic_fill_line(tree)
        if atomic_line:
            header_lines.append(atomic_line)
            header_lines.extend(se_atomic_render.relaxed_by_lines(self.store, tree))
        try:
            fdm_status = self._fdm_print_status(tree, deadline=deadline)
        except se_printing.PrintUnsupported as exc:
            raise Unsupported(
                str(exc), next="pip install --force-reinstall 'precis-mcp'"
            ) from exc
        fdm_checked = sum(
            1 for _, r in fdm_status if r.printed is not None and r.checks_ran
        )
        header_lines.append(
            f"{fdm_checked}/{len(fdm_status)} fdm block(s) print-checked"
        )
        fdm_notes = [
            f"{name}: {note}" for name, r in fdm_status for note in r.check_notes
        ]
        if fdm_notes:
            header_lines.append("fdm print-check: " + "; ".join(fdm_notes))
        fdm_cites = [
            f"{name}/{f.rule}: {f.comparison or f.detail}"
            for name, r in fdm_status
            for f in r.findings
        ]
        if fdm_cites:
            header_lines.append("fdm findings: " + "; ".join(fdm_cites))
        fill_block = "\n".join(header_lines)
        if not findings:
            clean = f"✓ no validator findings\n{fill_block}"
            _, clean_delta = se_finding_id.annotate([], [], previous)
            return f"{clean}\n\n{clean_delta}" if clean_delta else clean
        n_error = sum(1 for f in findings if f.severity == "error")
        n_warn = sum(1 for f in findings if f.severity == "warn")
        n_info = sum(1 for f in findings if f.severity == "info")
        fmap = _finding_frames(tree, [f.subject for f in findings])
        rows, delta_text = se_finding_id.annotate(
            [
                {
                    "severity": f.severity,
                    "rule": f.rule,
                    "subject": f.subject,
                    "measured": f.measured_text,
                    "expected": f.expected_text,
                    "comparison": f.comparison or "",
                    "detail": f.detail,
                    **({"frame": fmap[f.subject]} if f.subject in fmap else {}),
                }
                for f in findings
            ],
            [se_finding_id.finding_id(f.rule, f.subject) for f in findings],
            previous,
        )
        schema = _FINDING_SCHEMA_DELTA if previous is not None else _FINDING_SCHEMA
        if fmap:
            schema = [*schema[:-1], "frame", schema[-1]]
        info_suffix = f", {n_info} info" if n_info else ""
        return (
            f"# {n_error} error(s), {n_warn} warning(s){info_suffix}\n"
            f"{fill_block}\n\n"
            + (delta_text + "\n\n" if delta_text else "")
            + render_agent_table(rows, schema=schema)
        )

    def _render_kinematics(self, tree: SeTree, ref_id: int) -> str:
        """``view='kinematics'`` — R2 (docs/backlog/
        port-rotation-and-lever-composition.md): every declared
        transition's derived swing, ONE :func:`~precis.format.
        render_agent_table` for the whole design
        (:func:`precis_se.kinematics.derive`; ``block`` is a column, not
        a section header — a design with several state-carrying blocks
        gets one table, not one per block). An ordinary block that
        declares no states at all gets its own one-line note instead of
        silently vanishing — the same "say so, don't just omit" rule the
        rest of se's suggestive-by-contract views follow (an instance
        never gets a line: declared states live on its template, which
        renders its own)."""
        result = se_kinematics.derive(self.store, tree, ref_id)
        lines: list[str] = []
        for name in sorted(tree.blocks):
            node = tree.blocks[name]
            if node.template is not None:
                continue
            if name not in result.state_carrying_blocks:
                lines.append(f"{name}: no declared states")
        if result.rows:
            if lines:
                lines.append("")
            lines.append(
                render_agent_table(
                    [_kinematics_row(r) for r in result.rows],
                    schema=[
                        "block",
                        "transition",
                        "port",
                        "axis",
                        "angle",
                        "arm (envelope)",
                        "tip",
                        "step_angle",
                        "note",
                    ],
                )
            )
        if not lines:
            return "(no blocks yet — unfilled)"
        return "\n".join(lines)

    def _render_bom(self, tree: SeTree) -> str:
        """The bought-item rollup: one row per ``component``/``part``,
        quantities multiplied through the tree's array multiplicities
        (:mod:`precis_se.bom`), with unit cost and mass resolved from the
        ``component`` kind's own sourced spec values.

        The one place in se that touches another kind's store surface, and
        deliberately read-only: a BOM is a *view over* the component store,
        never a second copy of it. An item that isn't in the store yet
        renders `—` and is counted as uncovered, exactly as an unpriced
        component does in `component`'s own BOM."""
        totals = se_bom.rollup(tree)
        lines = ["# BOM — bought items (quantities include array multiplicity)"]
        if not totals:
            lines.append("")
            lines.append(
                "(nothing bought yet — add_bom hangs a component/part off a "
                "block or a connect)"
            )
            lines.extend(self._tensioner_instructions(tree))
            return "\n".join(lines)

        rows: list[dict[str, Any]] = []
        total_cost = 0.0
        cost_covered = 0
        total_mass = 0.0
        mass_covered = 0
        unknown: list[str] = []
        unresolved: list[str] = []

        for total in totals:
            resolved = self._resolve_item(total.item_kind, total.item)
            qty_display = "?" if total.total is None else f"{total.total:g}"
            if total.mixed_uom:
                # Summing metres and each is not a quantity — say so
                # instead of picking one and printing a number.
                qty_display += f" ⚠ mixed uom: {', '.join(sorted(total.uoms))}"
            elif total.uom:
                qty_display += f" {total.uom}"
            cost_display = "—"
            mass_display = "—"
            item_display = f"{total.item_kind}:{total.item}"
            if resolved is None:
                unknown.append(item_display)
            else:
                ref_id, label = resolved
                item_display = f"{label} ({item_display})"
                if total.item_kind == "component":
                    cost_num = self._spec_number(ref_id, "unit_cost")
                    if cost_num is not None:
                        cost_display = f"{cost_num:g}"
                        if total.total is not None:
                            total_cost += total.total * cost_num
                            cost_covered += 1
                    mass_num = self._spec_number(ref_id, "mass")
                    if mass_num is not None:
                        mass_display = f"{mass_num:g}"
                        if total.total is not None:
                            total_mass += total.total * mass_num
                            mass_covered += 1
            if total.unresolved:
                unresolved.extend(
                    f"{target} ({total.item_kind}:{total.item})"
                    for target, _qty, occ in total.contributions
                    if occ is None
                )
            rows.append(
                {
                    "item": item_display,
                    "qty": qty_display,
                    "unit_cost": cost_display,
                    "unit_mass": mass_display,
                    "for": ", ".join(
                        f"{target} {qty:g}×{'?' if occ is None else occ}"
                        for target, qty, occ in total.contributions
                    ),
                }
            )

        n = len(rows)
        lines.append(
            render_agent_table(
                rows, schema=["item", "qty", "unit_cost", "unit_mass", "for"]
            )
        )
        lines.append("")
        lines.append(
            f"unit_cost total: {total_cost:g} — priced: {cost_covered} of {n} item(s)"
        )
        lines.append(
            f"mass total: {total_mass:g} — massed: {mass_covered} of {n} item(s)"
        )
        if unknown:
            lines.append("")
            lines.append(
                f"⚠ not in the store: {', '.join(sorted(set(unknown)))} — "
                "totals exclude them (put the component first, or fix the slug)"
            )
        if unresolved:
            lines.append(
                f"⚠ target not in the tree: {', '.join(sorted(set(unresolved)))} "
                "— quantity unknown, excluded from totals"
            )
        lines.extend(self._tensioner_instructions(tree))
        return "\n".join(lines)

    @staticmethod
    def _tensioner_instructions(tree: SeTree) -> list[str]:
        """Assembly lines tying each ``tensioner`` joint's preload to its
        nipple: turns = (preload / rate) / thread pitch (gr334786)."""
        out: list[str] = []
        for c in tree.connects:
            joint = c.joint or {}
            if joint.get("mechanism") != "tensioner":
                continue
            params = joint.get("params") or {}
            plan = se_joints.nipple_turns(params)
            if plan is None:
                continue
            out.append(
                f"- {c.a_block}.{c.a_port}—{c.b_block}.{c.b_port}: tension to "
                f"{params['preload']:g} N = {plan['turns']:.2f} nipple turns "
                f"({plan['extension_m'] * 1000:.3f} mm stretch at "
                f"{plan['pitch_m'] * 1000:.4g} mm thread pitch)"
            )
        return ["", "## Assembly — tensioning", *out] if out else []

    def _render_order(self, tree: SeTree, ref_id: int) -> str:
        """``view='order'`` — "what do I order": the instanced tree walked
        to purchasable leaves and bought-whole assemblies
        (:mod:`precis_se.order`), merged with the design's explicit BOM
        lines, plus a to-make table for what's left. Store-aware the same
        way :meth:`_render_bom` is, but the rollup itself takes the
        plain ``store`` (:func:`precis_se.order.rollup`'s own docstring —
        handler ↔ order would cycle otherwise)."""
        report = se_order.rollup(self.store, tree, ref_id)
        if not report.has_blocks:
            return "# view='order' — what to order\n\n(no blocks yet — unfilled)"

        lines = [
            "# view='order' — what to order (quantities include array multiplicity)"
        ]

        if not report.purchasable:
            lines.append("")
            lines.append(
                "(nothing to order yet — bind a block to a component or "
                "part, or add_bom)"
            )
            lines.append(f"to make: {len(report.to_make)}")
        else:
            rows: list[dict[str, Any]] = []
            total_cost = 0.0
            cost_covered = 0
            total_mass = 0.0
            mass_covered = 0
            unknown: list[str] = []
            for line in report.purchasable:
                item_display = f"{line.item_kind}:{line.item}"
                if line.label:
                    item_display = f"{line.label} ({item_display})"
                if not line.in_store:
                    unknown.append(item_display)
                qty_display = "?" if line.qty is None else f"{line.qty:g}"
                covered = sum(
                    c.covers for c in line.contributions if c.covers is not None
                )
                if covered:
                    qty_display += f" (covers {covered} block(s))"
                cost_display = "—" if line.unit_cost is None else f"{line.unit_cost:g}"
                mass_display = "—" if line.mass is None else f"{line.mass:g}"
                # A priced item whose QTY never resolved (e.g. a bom line
                # naming a block no longer in the tree) is still unpriced
                # from the totals' point of view — nothing to multiply the
                # price by (_render_bom's own rule).
                if line.unit_cost is not None and line.qty is not None:
                    cost_covered += 1
                    total_cost += line.qty * line.unit_cost
                if line.mass is not None and line.qty is not None:
                    mass_covered += 1
                    total_mass += line.qty * line.mass
                used_by = sorted(
                    {c.label for c in line.contributions if c.source == "binding"}
                )
                via = sorted({c.source for c in line.contributions})
                rows.append(
                    {
                        "item": item_display,
                        "qty": qty_display,
                        "category": line.category or "—",
                        "mpn": line.mpn or "—",
                        "unit_cost": cost_display,
                        "unit_mass": mass_display,
                        "used by": ", ".join(used_by) or "—",
                        "via": ", ".join(via),
                    }
                )
            n = len(rows)
            lines.append(
                render_agent_table(
                    rows,
                    schema=[
                        "item",
                        "qty",
                        "category",
                        "mpn",
                        "unit_cost",
                        "unit_mass",
                        "used by",
                        "via",
                    ],
                )
            )
            lines.append("")
            # The P/L pair counts TEMPLATES (one leaf template per binding
            # contribution — a line merges several templates onto one row,
            # and a bom-line-only line contributes none); `priced`/`massed`
            # below stay LINE-based (`n`), the unit the store price/mass
            # actually attaches to.
            purchasable_templates = sum(
                1
                for line in report.purchasable
                for c in line.contributions
                if c.source == "binding"
            )
            leaf_total = purchasable_templates + len(report.to_make)
            lines.append(
                f"purchasable: {purchasable_templates} of {leaf_total} leaf "
                f"template(s) · to make: {len(report.to_make)}"
            )
            lines.append(f"priced: {cost_covered} of {n} line(s)")
            lines.append(f"massed: {mass_covered} of {n} line(s)")
            if cost_covered == n:
                lines.append(f"total: {total_cost:g}")
            else:
                lines.append(
                    f"total: ≥ {total_cost:g} (partial, {cost_covered} of {n})"
                )
            if unknown:
                lines.append("")
                lines.append(
                    f"⚠ not in the store: {', '.join(sorted(set(unknown)))} — "
                    "priced/massed as unknown (put the component first, or "
                    "fix the slug)"
                )

        if report.to_make:
            lines.append("")
            lines.append("## to make")
            lines.append(
                render_agent_table(
                    [
                        {
                            "block": r.block,
                            "mode": r.mode or "—",
                            "qty": f"{r.qty:g}",
                        }
                        for r in report.to_make
                    ],
                    schema=["block", "mode", "qty"],
                )
            )
        return "\n".join(lines)

    def _spec_number(self, ref_id: int, spec_id: str) -> float | None:
        """One component's current numeric value for ``spec_id``, through
        the component store's own single "current value" authority
        (``component_current_spec_value``) — so an se BOM and a
        ``component`` BOM can never disagree about a price."""
        row = host_of(self.store).catalogue.component_value(ref_id, spec_id)
        if row is None:
            return None
        value = row.get("value_num")
        return None if value is None else float(value)

    def _resolve_item(self, item_kind: str, item: str) -> tuple[int, str] | None:
        """``(ref_id, label)`` for a BOM line's item, or ``None`` when the
        store has no such row. Never raises — an unresolvable item is a
        *report*, not a failed read."""
        try:
            ref = host_of(self.store).records.get(item_kind, item)
        except Exception:  # pragma: no cover — defensive: a kind may be dark
            return None
        if ref is None:
            return None
        return ref.id, str(ref.title or ref.slug or ref.id)

    def _bom_cost_mass_footer(self, tree: SeTree) -> str | None:
        """The same unit_cost/mass total numbers ``view='bom'`` computes
        (:meth:`_render_bom`) — reused by ``view='fab'``'s footer when any
        purchase row exists, se-print-implementer.md's "the view='bom'
        cost/mass line": one BOM total, never two truths. ``None`` when
        nothing is bought at all (``view='bom'``'s own empty case)."""
        totals = self._bom_totals(tree)
        if totals is None:
            return None
        total_cost, cost_covered, total_mass, mass_covered, n = totals
        return (
            f"unit_cost total: {total_cost:g} — priced: {cost_covered} of {n} item(s)\n"
            f"mass total: {total_mass:g} — massed: {mass_covered} of {n} item(s)"
        )

    def _bom_totals(self, tree: SeTree) -> tuple[float, int, float, int, int] | None:
        """``(cost, priced, mass, massed, items)`` over the BOM rollup — the
        one computation behind :meth:`_bom_cost_mass_footer` and a pin's
        headline (:meth:`_headline`). ``None`` when nothing is bought."""
        totals = se_bom.rollup(tree)
        if not totals:
            return None
        total_cost = 0.0
        cost_covered = 0
        total_mass = 0.0
        mass_covered = 0
        for total in totals:
            if total.item_kind != "component" or total.total is None:
                continue
            resolved = self._resolve_item(total.item_kind, total.item)
            if resolved is None:
                continue
            ref_id, _label = resolved
            cost_num = self._spec_number(ref_id, "unit_cost")
            if cost_num is not None:
                total_cost += total.total * cost_num
                cost_covered += 1
            mass_num = self._spec_number(ref_id, "mass")
            if mass_num is not None:
                total_mass += total.total * mass_num
                mass_covered += 1
        return total_cost, cost_covered, total_mass, mass_covered, len(totals)

    def _fdm_print_status(
        self, tree: SeTree, *, deadline: float | None = None
    ) -> list[tuple[str, se_printing.BlockPrintReport]]:
        """Every fdm-family (ordinary, template-owning) block's
        :class:`~precis_se.printing.BlockPrintReport`, name-sorted — the
        one store-aware pass ``view='validate'``'s header line and
        ``view='drc'``'s pointer line both read, so the two counts can
        never drift apart. ``deadline`` (``time.monotonic()`` — the
        validate view's :data:`~precis_se.validate.VALIDATE_VIEW_BUDGET_S`)
        bounds each block's mesh-dependent work: a field-backed solid
        meshes at a capped pitch and a block the deadline has passed gets
        a "not run: budget exceeded" note instead of hanging the view
        (gr529278)."""
        out: list[tuple[str, se_printing.BlockPrintReport]] = []
        for name in sorted(tree.blocks):
            node = tree.blocks[name]
            if node.template is not None:
                continue
            family = se_modes.family_of(node.mode)
            if family is None or family.key != "fdm":
                continue
            budget_s = (
                None if deadline is None else max(0.0, deadline - time.monotonic())
            )
            report = se_printing.report_for(
                tree,
                name,
                cad_store_reader=self.store,
                mesh_checks=False,
                budget_s=budget_s,
            )
            assert report is not None  # already gated on family.key == 'fdm'
            out.append((name, report))
        return out

    def _fdm_drc_pointer(self, tree: SeTree, *, deadline: float | None = None) -> str:
        """``view='drc'``'s appended pointer (se-print-implementer.md): one
        line per fdm block naming its process-finding count and
        ``view='print'`` — the design-DRC view stays design-tier, but a red
        print is never missed. The pointer reads the same
        :meth:`_fdm_print_status` ``view='validate'``'s header does, under
        the caller's ``deadline`` — the ``view='drc'`` branch opens one
        :data:`~precis_se.validate.VALIDATE_VIEW_BUDGET_S` deadline at its
        top, shared with the render and the digest, so the view's total
        stays inside a single budget (gr529278); this never opens a fresh
        one."""
        status = self._fdm_print_status(tree, deadline=deadline)
        if not status:
            return ""
        lines = ["", "## fdm print-check (view='print' for the full report)"]
        for name, report in status:
            n = len(report.findings)
            lines.append(
                f"- {name}: {n} process finding(s) — "
                f"view='print' \"block\": {json.dumps(name, ensure_ascii=False, default=str)}"
            )
            lines.extend(
                f"  · {f.rule}: {f.comparison or f.detail}" for f in report.findings
            )
        return "\n" + "\n".join(lines)

    def _render_print(self, tree: SeTree, ref: Any, args: dict[str, Any]) -> Response:
        """``view='print'`` — Engine 3's report
        (:mod:`precis_se.printing`): no args renders one section per
        fdm-family block; ``block=`` alone renders one block's full
        orientation-candidate table; ``block=``+``fmt=`` writes the file
        (``manifold3d`` required — the existing ``Unsupported`` + install
        hint on a broken venv, mirroring ``handlers/cad.py``)."""
        block_arg = args.get("block")
        block = str(block_arg).strip() if block_arg else ""
        fmt_arg = args.get("fmt")
        if fmt_arg is not None and not block:
            raise BadInput("view='print': fmt= needs block= (which block to export)")
        if not block:
            return Response(body=self._render_print_all(tree))
        node = tree.blocks.get(block)
        if node is None:
            raise NotFound(no_block_msg(tree, block))
        if node.template is not None:
            raise BadInput(
                f"block {block!r} is an instance (of {node.template!r}) — print "
                f"status lives on the template; view='print' "
                f'"block": {json.dumps(node.template, ensure_ascii=False, default=str)} instead'
            )
        if se_printgroup.is_group_root(tree, block):
            try:
                group_scale = se_printscale.parse_scale(args.get("scale"))
            except se_printscale.PrintParamError as exc:
                raise BadInput(f"view='print': {exc.reason}") from exc
            if group_scale != 1.0:
                raise BadInput(
                    f"view='print': scale= is not supported for print group "
                    f"root {block!r} — only single-block exports are scaled"
                )
            return self._render_print_group(tree, ref, block, args)
        try:
            scale = se_printscale.parse_scale(args.get("scale"))
            se_printscale.check_floor(tree, block, None, scale)
        except se_printscale.PrintParamError as exc:
            raise BadInput(f"view='print': {exc.reason}") from exc
        except se_printscale.BelowFloor as exc:
            raise BadInput(
                f"view='print': scale {scale:g} is below the printable floor; "
                f"min_scale={exc.min_scale:g}"
            ) from exc
        try:
            report = se_printing.report_for(
                tree, block, cad_store_reader=self.store, scale=scale
            )
        except se_printing.PrintUnsupported as exc:
            raise Unsupported(
                str(exc), next="pip install --force-reinstall 'precis-mcp'"
            ) from exc
        if report is None:
            raise BadInput(
                f"block {block!r}'s resolved mode family isn't fdm — "
                "view='print' only covers fdm blocks; view='fab' covers "
                "every source"
            )
        if fmt_arg is None:
            return Response(body=_render_print_block(report))
        fmt = str(fmt_arg).strip().lower()
        if fmt not in ("stl", "3mf"):
            raise BadInput(
                f"view='print': fmt= must be 'stl' or '3mf', got {fmt_arg!r}"
            )
        raw_path = args.get("path")
        out = (
            Path(str(raw_path)).expanduser()
            if raw_path
            else Path(tempfile.gettempdir())
            / (
                f"{ref.slug}-{block}.{fmt}"
                if scale == 1.0
                else se_printscale.scaled_filename(str(ref.slug), block, scale, fmt)
            )
        )
        try:
            exported = se_printing.export_block_mesh(
                report, fmt, out, title=f"{ref.slug}-{block}"
            )
        except se_printing.PrintUnsupported as exc:
            raise Unsupported(
                str(exc), next="pip install --force-reinstall 'precis-mcp'"
            ) from exc
        except (se_printing.NothingToExport, ExportError) as exc:
            raise BadInput(str(exc)) from exc
        path = exported.path
        assert report.printed is not None and report.chosen_down is not None
        size = path.stat().st_size
        if needs_field_backend(report.printed.spec):
            kernel = (
                "sampled SDF field, marching cubes at pitch "
                + (
                    format_quantity(report.pitch, "length")
                    if report.pitch is not None
                    else "auto"
                )
                + "; blend seams are not exact radii"
            )
        else:
            kernel = "manifold3d mesh"
        shown = exported.findings
        error_findings = [f for f in shown if f.severity == "error"]
        lines = [
            f"# exported {ref.slug}:{block} → {fmt.upper()} ({kernel})",
            f"{path}  ({size:,} bytes)",
            f"build frame: down={se_printing.format_down(report.chosen_down)} "
            f"({'pinned' if report.pinned else 'proposed'})",
        ]
        if error_findings:
            lines.append("")
            lines.append(
                "⚠ exported WITH error-severity finding(s) — a file "
                "never leaves without its warnings:"
            )
            lines.append(_findings_table(error_findings))
        return Response(body="\n".join(lines))

    def _render_print_group(
        self, tree: SeTree, ref: Any, root: str, args: dict[str, Any]
    ) -> Response:
        """``view='print' args={'block': <group root>}`` — the group's one
        frame + per-member findings (:mod:`precis_se.printgroup`); with
        ``fmt='3mf'`` the one-object-per-member export. STL is refused for
        a group (no objects)."""
        try:
            report = se_printgroup.report_for(tree, root, cad_store_reader=self.store)
        except se_printing.PrintUnsupported as exc:
            raise Unsupported(
                str(exc), next="pip install --force-reinstall 'precis-mcp'"
            ) from exc
        assert report is not None
        fmt_arg = args.get("fmt")
        if fmt_arg is None:
            return Response(body=_render_group_block(report))
        fmt = str(fmt_arg).strip().lower()
        if fmt != "3mf":
            raise BadInput(
                f"view='print': a print group exports as fmt='3mf' only (one "
                f"object per member; stl has no objects), got {fmt_arg!r}"
            )
        detail: se_manufacture.ManufactureDetail | None = report.manufacture
        if detail is not None and not detail.realized:
            raise BadInput(
                f"print group {root!r} (intent manufacture) has no fused "
                f"realization to export — realize(block={root!r}, "
                "strategy='manufacture', gap=<m>, fit=<m>) first"
            )
        if detail is None and (not report.exportable or report.chosen_down is None):
            raise BadInput(
                f"print group {root!r} has nothing to export — no realized fdm "
                "member and no stand-in (see view='print' "
                f'"block": {json.dumps(root, ensure_ascii=False, default=str)})'
            )
        if report.chosen_down is None:
            raise BadInput(f"print group {root!r} has no build frame to export in")
        raw_path = args.get("path")
        out = (
            Path(str(raw_path)).expanduser()
            if raw_path
            else Path(tempfile.gettempdir()) / f"{ref.slug}-{root}.3mf"
        )
        mesh_findings: list[se_validate.ValidationIssue] = []
        try:
            path = se_printgroup.write_group_mesh(report, out, mesh_findings)
        except se_printing.PrintUnsupported as exc:
            raise Unsupported(
                str(exc), next="pip install --force-reinstall 'precis-mcp'"
            ) from exc
        except ExportError as exc:
            raise BadInput(str(exc)) from exc
        size = path.stat().st_size
        error_findings = [
            f for f in [*report.findings, *mesh_findings] if f.severity == "error"
        ]
        if detail is not None:
            object_names = [n for n, _v, _t in detail.objects]
            what = "one per connected component of the fused root"
        else:
            object_names = [m.block for m in report.exportable]
            what = "members in world pose"
        lines = [
            f"# exported {ref.slug}:{root} → 3MF (print group, intent "
            f"{report.intent}, {len(object_names)} object(s): "
            + ", ".join(object_names)
            + ")",
            f"{path}  ({size:,} bytes)",
            f"build frame: down={se_printing.format_down(report.chosen_down)} "
            f"({_group_frame_origin(report)}) — shared by every object, {what}",
        ]
        if report.search_skipped:
            lines.append(report.search_skipped)
        if detail is not None:
            lines.extend(
                line
                for line in _manufacture_lines(report)
                if line.startswith(("gap ", "cavity ", "elided fasteners"))
            )
        if error_findings:
            lines.append("")
            lines.append(
                "⚠ exported WITH error-severity finding(s) — a file "
                "never leaves without its warnings:"
            )
            lines.append(_findings_table(error_findings))
        return Response(body="\n".join(lines))

    def _render_print_all(self, tree: SeTree) -> str:
        """``view='print'`` with no args — one section per print group,
        then one per fdm-family block outside any group, then a pointer to
        ``view='fab'`` for everything else."""
        grouped = se_printgroup.grouped_blocks(tree)
        names = sorted(
            name
            for name, node in tree.blocks.items()
            if node.template is None
            and name not in grouped
            and (fam := se_modes.family_of(node.mode)) is not None
            and fam.key == "fdm"
        )
        if not names and not grouped:
            return (
                "# view='print' — no fdm-mode block in this design\n"
                "(set_mode block=... mode='fdm/<material>' first, or "
                "view='fab' for the whole fabrication plan)"
            )
        sections = []
        mesh_skipped: list[str] = []
        for root in se_printgroup.group_roots(tree):
            try:
                group = se_printgroup.report_for(
                    tree, root, cad_store_reader=self.store
                )
            except se_printing.PrintUnsupported as exc:
                raise Unsupported(
                    str(exc), next="pip install --force-reinstall 'precis-mcp'"
                ) from exc
            assert group is not None
            sections.append(_render_group_summary(group))
        for name in names:
            try:
                report = se_printing.report_for(
                    tree, name, cad_store_reader=self.store, mesh_checks=False
                )
            except se_printing.PrintUnsupported as exc:
                raise Unsupported(
                    str(exc), next="pip install --force-reinstall 'precis-mcp'"
                ) from exc
            assert report is not None
            if _summary_skips_mesh_checks(report):
                mesh_skipped.append(name)
            sections.append(_render_print_summary(report))
        if mesh_skipped:
            sections.append(_mesh_checks_not_run_line(mesh_skipped))
        return (
            "\n\n".join(sections)
            + "\n\nNext: view='fab' for the whole fabrication plan."
        )

    def _render_fab(self, tree: SeTree) -> str:
        """``view='fab'`` — the design's whole fabrication plan
        (se-print-implementer.md): one row per implementation-bearing
        block, any source, pointing at each row's own handle. Never
        exports itself — every row's handle is the export route."""
        occ = se_bom.design_occurrences(tree)
        grouped = se_printgroup.grouped_blocks(tree)
        rows: list[dict[str, Any]] = []
        counts: dict[str, int] = {}
        for name in sorted(tree.blocks):
            node = tree.blocks[name]
            if node.template is not None:
                continue
            qty = occ.get(name, 0)
            mode = node.mode
            family = se_modes.family_of(mode)
            if name in grouped and grouped[name] != name:
                continue  # a group member: its group's one row carries it
            if name in grouped:
                # A print group collapses to one row (se-print-in-place-
                # groups.md's fab behaviour, kept by its successor spec).
                try:
                    group = se_printgroup.report_for(
                        tree, name, cad_store_reader=self.store
                    )
                except se_printing.PrintUnsupported as exc:
                    raise Unsupported(
                        str(exc), next="pip install --force-reinstall 'precis-mcp'"
                    ) from exc
                assert group is not None
                key, source = "fdm", str(mode)
                status, handle = _fab_group_cell(group)
            elif mode is None:
                if node.bound_kind == "pcb" and node.bound:
                    # A bound board is its own realization — no mode to
                    # assign; the pcb DRC findings carry the honesty.
                    key, source, status, handle = (
                        "purchase",
                        "pcb",
                        f"bound: pcb:{node.bound}",
                        f"{node.bound} (pcb kind)",
                    )
                else:
                    key, source, status, handle = "unassigned", "—", "—", "set_mode"
            elif family is None:
                key, source = "unknown", mode
                status, handle = "⚠ unknown family — set_mode to repair", "set_mode"
            elif family.key == "purchase":
                key, source = "purchase", mode
                if node.bound_kind in ("component", "part") and node.bound:
                    status = f"bound: {node.bound_kind}:{node.bound}"
                    handle = f"{node.bound} (view='bom')"
                else:
                    status, handle = "no item", "set_binding"
            elif family.key == "atomic":
                key, source = "atomic", mode
                if node.bound_kind == "structure" and node.bound:
                    status = f"bound: {node.bound}"
                    handle = f"view='block' \"block\": {json.dumps(name, ensure_ascii=False, default=str)}"
                else:
                    status, handle = "unbound", "bind_structure / generate"
            elif family.key == "fdm":
                key, source = "fdm", mode
                try:
                    report = se_printing.report_for(
                        tree, name, cad_store_reader=self.store, mesh_checks=False
                    )
                except se_printing.PrintUnsupported as exc:
                    raise Unsupported(
                        str(exc), next="pip install --force-reinstall 'precis-mcp'"
                    ) from exc
                assert report is not None
                status, handle = _fab_fdm_cell(name, mode, report)
            elif not family.implemented:
                key, source = family.key, mode
                status, handle = (
                    "planned, not checked",
                    f"{family.key} — no implementer yet",
                )
            else:  # pragma: no cover - every implemented family is handled above
                key, source, status, handle = family.key, mode, "—", "—"
            counts[key] = counts.get(key, 0) + 1
            rows.append(
                {
                    "block": name,
                    "qty": f"{qty:g}",
                    "source": source,
                    "status": status,
                    "handle": handle,
                }
            )
        if not rows:
            return "# view='fab' — no blocks in this design"
        lines = [
            "# view='fab' — the fabrication plan (one row per "
            "implementation-bearing block)",
            render_agent_table(
                rows, schema=["block", "qty", "source", "status", "handle"]
            ),
            "",
            "totals: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())),
        ]
        footer = self._bom_cost_mass_footer(tree)
        if footer:
            lines.append(footer)
        return "\n".join(lines)

    def _render_cut(self, ref: Any, args: dict[str, Any] | None) -> str:
        """``view='cut'`` — the flat-pack cut file itself, body only.

        Regenerates the sheet job from the design's ``meta['flatpack']``
        params home (every export regenerates; nothing stores the panels)
        and runs the ``precis.sheet`` exporter for ``args['format']``
        (``svg`` → LightBurn SVG, ``cricut`` → Design Space SVG, ``dxf`` →
        DXF R12 for the Maslow). The notes live in the file's leading
        comment — the SVG ``<!-- -->`` / DXF group-999 the exporters
        write — parts, sheet size, utilisation, the colour→settings
        table and the figures used. A sibling of ``view='export'``'s
        ``render_export``, not a branch inside it."""
        from precis.sheet.dxf import export_dxf
        from precis.sheet.svg_cricut import export_cricut_svg
        from precis.sheet.svg_laser import export_laser_svg
        from precis_se.flatpack import flatpack_box
        from precis_se.flatpack.panels import FlatpackError

        fmt = str((args or {}).get("format") or "").strip().lower()
        if fmt not in ("svg", "dxf", "cricut"):
            raise BadInput(
                f"cut: format {fmt or '(missing)'!r} — one of svg, dxf, cricut",
                next='get {"path": "se/get", "id": "<id>", "view": "cut", "format": "svg"}',
            )
        params = (ref.meta or {}).get("flatpack")
        if not isinstance(params, dict):
            raise BadInput(
                f"se design {ref.slug!r} has no flatpack params — write it "
                "with a flatpack_box op first",
                next='create {"path": "se/put", "id": "<id>", "ops": [{"op": "flatpack_box", "params": {"W": 50, "H": 50, "D": 50}}]}',
            )
        kw = dict(params)
        if kw.get("sheet") is not None:
            kw["sheet"] = tuple(kw["sheet"])
        try:
            fp = flatpack_box(**kw)
        except (FlatpackError, TypeError, KeyError) as exc:
            raise BadInput(
                f"cut: the stored flatpack params for {ref.slug!r} no "
                f"longer rebuild: {exc}",
                next="re-run the flatpack_box op through edit to refresh "
                "meta['flatpack']",
            ) from exc
        job = fp.job
        if fmt == "dxf":
            return export_dxf(job).text
        if fmt == "cricut":
            return export_cricut_svg(job).text
        return export_laser_svg(job).text

    # ── delete ───────────────────────────────────────────────────────
    def delete(self, *, id: str | int | None = None, **_kw: Any) -> Response:
        if id is None or not str(id).strip():
            raise BadInput(
                'destroy {"path": "se/delete"} requires id= (the design slug)'
            )
        ref = host_of(self.store).designs.find(str(id).strip())
        if ref is None:
            raise persist.design_not_found(self.store, str(id).strip())
        # gr459058: the retire cascades to the structures this design's
        # blocks minted/bound, except ones another live design still binds
        # or the (undecided) building-block promotion protects.
        n, retired, kept = host_of(self.store).designs.retire(ref.id)
        body = f"retired se design '{ref.slug}' ({n} block(s))"
        if retired:
            body += f"\n\nretired {len(retired)} bound structure(s): " + ", ".join(
                retired
            )
        if kept:
            body += f"\n\n{len(kept)} structure(s) stay live:\n" + "\n".join(
                f"  {s} ({why})" for s, why in sorted(kept.items())
            )
        return Response(body=body)

    # ── tag ──────────────────────────────────────────────────────────
    def tag(
        self,
        *,
        id: Any = None,
        add: list[str] | None = None,
        remove: list[str] | None = None,
        **_kw: Any,
    ) -> Response:
        """The shared ref-level tag op, plus the ``STATUS:done`` soft
        finish gate (S4, gr516957): marking a design done appends the
        finish check — parts with no ``principles`` note, connects with
        no ``params.leaf`` — to the ack. Warnings, never a refusal; a
        gate crash must not turn a landed tag into a raised call
        (:meth:`_reply_digest`'s posture)."""
        resp = super().tag(id=id, add=add, remove=remove, **_kw)
        if not any(str(t).strip().upper() == "STATUS:DONE" for t in add or []):
            return resp
        try:
            from precis.utils.slug_ref import resolve_live_slug_ref

            ref = resolve_live_slug_ref(self.store, kind="se", id=id)
            warn = se_dtree_hints.finish_warnings(
                host_of(self.store).designs.load(ref.id)
            )
            if warn:
                resp = replace(resp, body=resp.body + "\n\n" + warn)
        except Exception as exc:
            log.warning("se: finish gate failed for %r: %s", id, exc)
        return resp

    # ── link ─────────────────────────────────────────────────────────
    def link(  # type: ignore[override]
        self,
        *,
        id: str | int,
        target: str | None = None,
        mode: str = "add",
        rel: str | None = None,
        **_kw: Any,
    ) -> Response:
        """Add/remove a typed relation from this design to another ref —
        the quest/todo it serves (``rel='serves'``), a sibling variant
        (``rel='related-to'``), a motivating paper (``rel='cites'``); any
        registered relation works (gr332020: designs must not live outside
        the ref graph). The reserved virtual ``rel='parent'`` is folder
        placement — a ``refs.parent_id`` write, never a stored link.
        ``view='links'`` renders the graph both directions."""
        from precis.handlers._placement import RESERVED_PARENT_REL, place_ref
        from precis.handlers._slug_ref_shared import resolve_live_slug_ref
        from precis.utils.link_tag_ops import (
            apply_link_ops,
            format_link_tag_ack,
            require_link_target,
            validate_link_mode,
        )

        if rel == RESERVED_PARENT_REL:
            ref = resolve_live_slug_ref(self.store, kind="se", id=str(id).strip())
            return place_ref(self.store, kind="se", ref=ref, target=target, mode=mode)
        target = require_link_target("se", target)
        validate_link_mode(mode)
        ref = resolve_live_slug_ref(self.store, kind="se", id=str(id).strip())
        n_added, n_removed, proposals = apply_link_ops(
            self.store,
            ref.id,
            link=target if mode == "add" else None,
            unlink=target if mode == "remove" else None,
            rel=rel,
        )
        return Response(
            body=format_link_tag_ack(
                kind=self.spec.kind,
                ref_label=str(ref.slug),
                n_links_added=n_added,
                n_links_removed=n_removed,
                n_tags_added=0,
                n_tags_removed=0,
                proposals=proposals,
            )
        )

    # ── search ───────────────────────────────────────────────────────
    def search(
        self,
        *,
        q: str | None = None,
        mode: str | None = None,
        page_size: int = 20,
        wants: dict[str, Any] | None = None,
        compose: dict[str, Any] | str | None = None,
        **_kw: Any,
    ) -> Response:
        # Ranked library search (blocktree-library-build-plan.md §Slice 4)
        # and the composition proposer (port-pose-and-composition-search.md,
        # precis_se.compose): `wants=` / `compose=` make `q=` optional —
        # with one, the card search narrows the CANDIDATE designs; a narrow
        # to zero falls back to the whole library and says so, rather than
        # reading as "no matches" (this surface is never a strict filter).
        # Checked before the q-only BadInput below, on purpose — that guard
        # is unchanged for the plain-search caller.
        if wants is not None or compose is not None:
            narrowed_slugs: set[str] | None = None
            narrow_note = ""
            if q is not None and str(q).strip():
                # Resolve once here — ``_card_search`` never embeds
                # (gr614312).
                query_vec = None
                if (mode or "").strip().lower() != "lexical":
                    query_vec = host_of(self.hub).models.embed(str(q))
                triples = self._card_search(
                    str(q), query_vec=query_vec, mode=mode, page_size=500
                )
                slugs = {ref.slug for _b, ref, _s in triples}
                if slugs:
                    narrowed_slugs = slugs
                    narrow_note = f"(q={q!r} narrowed to {len(slugs)} design(s))"
                else:
                    narrow_note = (
                        f"(q={q!r} matched no designs — showing the whole library)"
                    )
            return Response(
                body=se_library.render_search(
                    self.store,
                    wants=wants,
                    compose=compose,
                    q=q,
                    narrowed_slugs=narrowed_slugs,
                    narrow_note=narrow_note,
                    page_size=page_size,
                )
            )
        if q is None or not str(q).strip():
            raise BadInput(
                'search {"t": "se"} requires q=',
                next='search {"t": "se", "q": "caster fork wheel"}',
            )
        # Resolve once here — ``_card_search`` never embeds (gr614312).
        query_vec = None
        if (mode or "").strip().lower() != "lexical":
            query_vec = host_of(self.hub).models.embed(str(q))
        triples = self._card_search(
            str(q), query_vec=query_vec, mode=mode, page_size=page_size
        )
        if not triples:
            return Response(
                body=f"no se designs match {q!r}\n\n"
                "Next: widen with mode='semantic', or add a 'description' "
                "to a design so it's findable by purpose."
            )
        lines = [f"# {len(triples)} se design(s) for {q!r}"]
        for _block, ref, _score in triples:
            desc = (ref.meta or {}).get("description") or ""
            lines.append(f"- {ref.slug}  {ref.title}  {desc}".rstrip())
        return Response(body="\n".join(lines))

    def _card_search(
        self,
        q: str,
        *,
        query_vec: list[float] | None,
        mode: str | None,
        page_size: int,
    ) -> list[Any]:
        """``query_vec`` arrives caller-resolved: ``None`` here means the
        lexical leg, never "embed now" — a retry inside this helper would
        hand the store a vector the caller's ``scores_are_distances`` flag
        doesn't know about (gr614312)."""
        if not (q and q.strip()):
            return []
        if (mode or "").strip().lower() == "lexical":
            query_vec = None
        return host_of(self.store).text.search(
            q=q,
            query_vec=query_vec,
            mode=mode,
            kind="se",
            limit=page_size,
            max_distance=SEMANTIC_DISTANCE_FLOOR,
            card_kinds=("card_combined",),
        )

    def search_hits(  # type: ignore[override]
        self,
        *,
        q: str,
        page_size: int = 10,
        query_vec: list[float] | None = None,
        mode: str | None = None,
        **_kw: Any,
    ) -> list[SearchHit]:
        # Resolve the vector here so the distance flag knows whether
        # the semantic leg ran (gr614312 — distances become similarity).
        if (mode or "").strip().lower() == "lexical":
            query_vec = None
        elif query_vec is None:
            query_vec = host_of(self.hub).models.embed(q)
        triples = self._card_search(
            q, query_vec=query_vec, mode=mode, page_size=page_size
        )
        is_distance = scores_are_distances(mode, query_vec)
        host_of(self.store).text.bump_salience([b.id for b, _r, _s in triples])
        out: list[SearchHit] = []
        for block, ref, score in triples:
            text = (getattr(block, "text", "") or "").strip()
            preview = text if len(text) <= 200 else text[:199].rstrip() + "…"
            out.append(
                SearchHit(
                    score=(
                        distance_as_similarity(score) if is_distance else float(score)
                    ),
                    kind="se",
                    title=ref.title or ref.slug or "",
                    preview=preview,
                    slug=ref.slug,
                    ref_id=ref.id,
                    dedupe_key=f"se:{ref.slug or ref.id}",
                )
            )
        return out

    # ── helpers ──────────────────────────────────────────────────────
    def _render_list(self) -> Response:
        refs = host_of(self.store).designs.newest(limit=50)
        if not refs:
            return Response(
                body='no se designs yet\n\nNext: create {"path": "se/put", "id": "caster1", "text": "{\\"ops\\":[{\\"op\\":\\"add_block\\",\\"name\\":\\"fork\\"}]}"}'
            )
        lines = [f"# {len(refs)} se design(s)"]
        for r in refs:
            desc = (r.meta or {}).get("description") or ""
            lines.append(f"- {r.slug}  {desc}".rstrip())
        return Response(body="\n".join(lines))


def _vet_scenario(store: Any, raw: Any) -> str | None:
    """``put``'s ``scenario`` key → a scenario id that exists, or ``None``
    when the caller didn't name one.

    se's first rental of the shared design core
    (:mod:`precis.design.scenarios`, docs/backlog/design-state-core.md —
    rented exactly as the cad kernel is, no new kind and no verb of its
    own). Checked here, before anything is written, because an unknown
    scenario id would otherwise land as a silent no-governance design: the
    whole point of the scenario is that validate can say which production
    context its verdict assumed."""
    if raw is None:
        return None
    scenario_id = str(raw).strip()
    if not scenario_id:
        return None
    if host_of(store).states.get_scenario(scenario_id) is None:
        known = " | ".join(
            s.scenario_id for s in host_of(store).states.list_scenarios()
        )
        raise BadInput(
            f"unknown scenario {scenario_id!r} — known: {known}",
            next='create {"path": "se/put", "id": "caster1", "text": "{\\"scenario\\": \\"prototype\\", \\"ops\\": [...]}"}',
        )
    return scenario_id


def _scenario_line(store: Any, ref_id: int) -> str:
    """The one-line "which production context governed this verdict"
    header carried by ``view='validate'`` and ``view='drc'``.

    No scenario is a real answer, not a gap to paper over (design-state-
    core.md item 3): a design sketched before anyone decided how many to
    build has none, and the honest line says so rather than implying a
    default governed the run."""
    scenario = host_of(store).states.design_scenario(ref_id)
    if scenario is None:
        return (
            "scenario: none chosen — no production context governed these "
            "checks (set one with put's scenario= key)"
        )
    bits = [f"scenario: {scenario.scenario_id}"]
    if scenario.quantity is not None:
        bits.append(f"{scenario.quantity} off")
    env = scenario.service_environment
    if env is not None:
        bits.append(
            f"lifetime checks {'ON' if scenario.lifetime_checks else 'off'} "
            f"({env.env_id})"
        )
    if scenario.objective_weights:
        weights = ", ".join(
            f"{k} {v:g}" for k, v in sorted(scenario.objective_weights.items())
        )
        bits.append(f"weights: {weights}")
    return " · ".join(bits)


def _envelope_revision_line(store: Any, ref_id: int) -> str:
    """The "scored under envelope revision N" header line beside
    :func:`_scenario_line` in ``view='validate'`` and ``view='drc'``
    (design-state-core.md item 5): a verdict copied out of this view can
    later be checked against :func:`precis.design.history.current_revision`
    and read as stale once an envelope has tightened since."""
    log_rows = host_of(store).history.revision_log(ref_id)
    if not log_rows:
        return "envelope revision: 0 (no envelope tightened since creation)"
    last = log_rows[-1]
    why = f" — last: {last['reason']}" if last.get("reason") else ""
    return f"envelope revision: {int(last['revision'])}{why}"


#: Design-history ops (design-state-core.md item 5): edit-only, each the
#: sole op of its call, intercepted by :meth:`SeHandler._edit_impl` before
#: the op table — like ``restore_revision``, they act on the design's
#: history (snapshot, restore, branch), not on its tree.
_HISTORY_OPS = ("restore_revision", "undo", "checkpoint", "restore", "pin")


def _mint_tightenings(
    store: Any,
    ref_id: int,
    before: dict[int, tuple[str, str | None]],
    tree: SeTree,
    *,
    conn: Any,
    set_by: str,
) -> list[int]:
    """Mint one envelope revision per surviving block whose envelope was
    replaced by a different non-null one in this save; return the
    revisions minted, oldest first.

    "Tightening" is read as *any* replacement of a set envelope, not only a
    geometrically contained one: a cad DSL envelope has no cheap
    containment test, and the revision exists so a stale result is
    detectable — over-minting costs a re-score, under-minting trusts a
    stale one. A block added in this save mints nothing (no result was
    ever scored against it), and a cleared envelope (``null``) mints
    nothing (dropping a constraint cannot make a feasible result
    infeasible). Runs after ``save_tree`` so every block carries its uid,
    and before :func:`_record_revision` so the ``rev-N`` snapshot records
    the revision it was saved under."""
    minted: list[int] = []
    for uid, (name, envelope) in _envelope_marks(tree).items():
        prior = before.get(uid)
        if prior is None or envelope is None or envelope == prior[1]:
            continue
        was = prior[1] if prior[1] is not None else "none"
        minted.append(
            host_of(store).history.mint_envelope_revision(
                ref_id,
                reason=f"{name}: {was} -> {envelope}",
                block_uid=uid,
                set_by=set_by,
                tx=conn,
            )
        )
    return minted


def _record_revision(
    store: Any,
    ref_id: int,
    *,
    ops: list[dict[str, Any]],
    conn: Any,
    turn: str | None = None,
) -> int:
    """Record the tree just saved and return its revision number."""
    return host_of(store).history.record_save(ref_id, ops=ops, turn=turn, tx=conn)


def _materialize_states(
    store: Any, ref_id: int, tree: SeTree, *, conn: Any, set_by: str
) -> None:
    """Write this call's ``declare_states``/``declare_transitions``/
    ``set_current_state`` ops (:mod:`precis_se.ops`) into the shared
    design-core tables (:mod:`precis.design.states`) — blocktree slice 2's
    second rental of the shared design core, the same posture as
    :func:`_vet_scenario`.

    Deliberately run *after* ``persist.save_tree`` (both ``put`` and
    ``edit`` call this once the save has returned, in the same
    transaction) because the shared tables key on ``block_uid``, which
    only exists once that save has minted or adopted one for every block —
    ``node.pending_states``/``pending_transitions``/
    ``pending_current_state`` (set by the three ops, ``None`` when none of
    them ran for that block) is exactly the payload this was waiting to
    write. States land before transitions before current-state, block by
    block: a call that declares states and transitions (or poses into a
    just-declared state) for the same block in one shot must see its own
    new states already written before its transitions' endpoints are
    checked against the shared FK, or before ``set_current_state`` can
    validate against them."""
    for node in tree.blocks.values():
        if (
            node.pending_states is None
            and node.pending_transitions is None
            and node.pending_current_state is None
            and node.pending_state_poses is None
        ):
            continue
        assert node.uid is not None, (
            "save_tree mints a uid for every block before this runs"
        )
        uid: int = node.uid
        if node.pending_states is not None:
            states = [
                design_states.BlockState(
                    block_uid=uid,
                    name=s["name"],
                    envelope=s["envelope"],
                    port_pose_overrides=s["port_pose_overrides"],
                    descr=s["descr"],
                    occupancy=s.get("occupancy"),
                )
                for s in node.pending_states
            ]
            try:
                host_of(store).states.set_states(ref_id, uid, states, tx=conn)
            except design_states.StateError as exc:
                raise BadInput(f"declare_states: {exc}") from exc
        if node.pending_transitions is not None:
            # Slice 5 (blocktree-library-build-plan.md): a 'reaction'
            # transition's driver_ref is a claim about a bonded-state
            # PRODUCT — the whole point of pointing it at an rxn slug is
            # the precedent read (precis_se.precedent). A slug that does
            # not resolve is refused here, loudly, in the same transaction
            # as the rest of this edit — never stored as a dangling label.
            for t in node.pending_transitions:
                if t["driver_kind"] != "reaction":
                    continue
                slug = t["driver_ref"]
                if not slug:
                    raise BadInput(
                        "declare_transitions: a driver_kind='reaction' "
                        "transition needs driver_ref=<rxn slug> — "
                        'create {"path": "rxn/put", "id": "<slug>", "rxn_smiles": "<rxn_smiles>"} first'
                    )
                if host_of(store).records.get("rxn", slug) is None:
                    raise BadInput(
                        f"declare_transitions: driver_ref {slug!r} does not "
                        f"resolve to an rxn — {render_verb('put', 'rxn', id=slug, rxn_smiles='<rxn_smiles>')}"
                        " first"
                    )
            transitions = [
                design_states.Transition(
                    block_uid=uid,
                    from_state=t["from_state"],
                    to_state=t["to_state"],
                    driver_kind=t["driver_kind"],
                    driver_ref=t["driver_ref"],
                    params=t["params"],
                    requires=t.get("requires") or {},
                )
                for t in node.pending_transitions
            ]
            try:
                host_of(store).states.set_transitions(ref_id, uid, transitions, tx=conn)
            except design_states.StateError as exc:
                raise BadInput(f"declare_transitions: {exc}") from exc
        if node.pending_current_state is not None:
            # No StateError to catch here — set_current_state itself never
            # raises one (design/states.py); an unknown state name would
            # otherwise surface as a raw FK violation, so the known names
            # are checked here instead, se's own rejection-message style
            # (name what IS declared).
            declared = {
                s.name for s in host_of(store).states.states_for(ref_id, uid, tx=conn)
            }
            if node.pending_current_state not in declared:
                known = ", ".join(sorted(declared)) or "(none — declare_states first)"
                raise BadInput(
                    f"set_current_state: block {node.name!r} has no state "
                    f"{node.pending_current_state!r} — declared: {known}"
                )
            host_of(store).states.set_current_state(
                ref_id,
                uid,
                node.pending_current_state,
                set_by=set_by,
                tx=conn,
            )
        if node.pending_state_poses is not None:
            # A station settle's output (relax_chain state={...}) — the one
            # writer of the derived pose slot. After the states, so a call
            # that declares stations and settles one in one shot stores the
            # pose on the row it just made.
            for state_name, pose in node.pending_state_poses.items():
                try:
                    host_of(store).states.set_state_pose(
                        ref_id, uid, state_name, pose, tx=conn
                    )
                except design_states.StateError as exc:
                    raise BadInput(f"relax_chain(state=): {exc}") from exc


def _refuse_empty_replace(store: Any, existing: Any, slug: str) -> None:
    """A ``put`` whose op list is empty must not silently turn a populated
    design into an empty one. The shape reaches here two ways — a caller
    passing ``text='{"ops": []}'`` and, more often, a caller whose ops
    never arrived (an ``ops=`` kwarg the MCP ``put`` schema does not carry
    is dropped before dispatch). Either way the design's blocks are the
    evidence, so refuse while they exist; a design with no blocks may be
    re-put empty (an unfilled design is a legitimate first save)."""
    live = host_of(store).designs.load(existing.id)
    if not live.blocks:
        return
    raise BadInput(
        f"{render_verb('put', 'se', id=slug)} with no ops would replace a "
        f"{len(live.blocks)}-block design with an empty one — put is a full "
        "replace and the ops list arrived empty (an ops= kwarg is not part of "
        "put's schema; the ops go in text= as JSON). To add to the design use "
        "edit; to start over, delete it first",
        next=(
            f"{render_verb('edit', 'se', id=slug, text='{"ops":[{"op":"add_block","name":"hub"}]}')}"
            f" · {render_verb('delete', 'se', id=slug)}"
        ),
    )


def _bound_last_relax(store: Any, node: SeBlock) -> dict[str, Any] | None:
    """``meta['last_relax']`` of the structure a block binds — the CURRENT
    relax state of its stored atoms, versus the generator's ``fidelity=``
    claim frozen into ``desc`` at mint time. ``None`` when unbound or the
    slug does not resolve (degrades silently, like
    :func:`_generated_section`)."""
    if node.bound_kind != "structure" or not node.bound or store is None:
        return None
    try:
        ref = host_of(store).records.get("structure", node.bound)
    except Exception:
        return None
    lr = (getattr(ref, "meta", None) or {}).get("last_relax") if ref else None
    return lr if isinstance(lr, dict) else None


def _render_report(store: Any, tree: SeTree, args: dict[str, Any] | None) -> str:
    """Read stored reports for direct blocks.

    The report rows are pure stored-record reads; each bound structure's
    ``validator:`` line beside them deliberately pays a geometry read (one
    ``structure_load`` on a miss, then memoised —
    :func:`precis_se.atomic.render.cached_validator_summary`), so this view
    is no longer strictly geometry-free. A store that cannot load geometry
    at all still renders every report row, with the line degrading to
    ``validator: unavailable`` (never "clean")."""
    selector = (args or {}).get("block")
    if selector is not None:
        if not isinstance(selector, str) or not selector.strip():
            raise BadInput("report block must be a non-empty label or uid")
        try:
            node = resolve_block(tree, selector.strip())
        except AmbiguousLabel as exc:
            raise BadInput(str(exc)) from exc
        if node is None:
            raise NotFound(no_block_msg(tree, selector))
        nodes = [node]
    else:
        nodes = [tree.blocks[name] for name in sorted(tree.blocks)]
    lines = [
        "# Stored build reports",
        "Recorded at build time; not current validation.",
    ]
    if not nodes:
        lines.append("No blocks in this design.")
    for node in nodes:
        lines.extend(["", f"## block '{node.name}'"])
        if node.bound_kind != "structure" or not node.bound:
            lines.append("Stored report unavailable: no bound structure.")
            continue
        lines.append(f"structure: {node.bound}")
        ref = host_of(store).records.get("structure", node.bound)
        # The bound structure's CURRENT validator read next to the stored
        # build report (gr486404): the rows below are build-time evidence,
        # this line is what the geometry checks out as now.
        lines.append(
            se_atomic_validate.validator_summary_text(
                se_atomic_render.cached_validator_summary(store, ref)
            )
            + " — current geometry"
        )
        rec = (getattr(ref, "meta", None) or {}).get("generated") if ref else None
        if not isinstance(rec, dict) or not isinstance(rec.get("report"), dict):
            lines.append(
                "Stored report unavailable: structure or build report missing."
            )
            continue
        lines.append(f"generator: {rec.get('generator', '?')}")
        lines.extend(_stored_report_lines(rec))
    return "\n".join(lines)


def _render_catalogue(store: Any, tree: SeTree, args: dict[str, Any] | None) -> str:
    """Catalogue rows the design's joins can see, then each join side's
    recorded resolution — the label ``compose`` carried on the seam
    record, never re-derived. The only lookup done here is which withheld
    (measured) row the gate kept from that side, so the common case
    "the pinned constant governed" is visible next to what it displaced."""
    from hexfold.catalogue import EdgeMotif
    from precis_se.atomic.catalogue import UNTRUSTED_SOURCE, DbCatalogueStore

    selector = (args or {}).get("block")
    if selector is not None:
        if not isinstance(selector, str) or not selector.strip():
            raise BadInput("catalogue block must be a non-empty label or uid")
        try:
            node = resolve_block(tree, selector.strip())
        except AmbiguousLabel as exc:
            raise BadInput(str(exc)) from exc
        if node is None:
            raise NotFound(no_block_msg(tree, selector))
        nodes = [node]
    else:
        nodes = [tree.blocks[name] for name in sorted(tree.blocks)]

    cat = DbCatalogueStore(store)
    preferred = [r for r in cat.rows("edge") if isinstance(r, EdgeMotif)]
    withheld = [r for r in cat.measured("edge") if isinstance(r, EdgeMotif)]
    withheld_store = _withheld_edge_store(withheld)

    def _row_cells(r: EdgeMotif, status: str) -> dict[str, str]:
        return {
            "status": status,
            "rim": r.key.rim_type or "mixed",
            "N": "*" if r.key.N is None else str(r.key.N),
            "rung": r.key.rung,
            "sigma": r.key.sigma,
            "radius": str(r.seam_radius),
            "leak": _fmt_leak_thresh(r.leak_thresh),
            "source": r.source,
            "key": r.key.hash()[:12],
        }

    lines = [
        "# Catalogue resolution",
        "Rows as stored now (se_hexfold_catalogue, edge zone); per-join "
        "resolution as recorded at join time. Read-only, no recomputation.",
        "",
        f"## catalogue rows ({len(preferred)} preferred, {len(withheld)} withheld)",
        f"withheld = source={UNTRUSTED_SOURCE!r}, kept from resolve_edge by the "
        "measured-row gate (gripe 456641); a join reads preferred rows only.",
    ]
    rows = [_row_cells(r, "preferred") for r in preferred] + [
        _row_cells(r, "withheld") for r in withheld
    ]
    if rows:
        lines.append(
            render_agent_table(
                rows,
                schema=[
                    "status",
                    "rim",
                    "N",
                    "rung",
                    "sigma",
                    "radius",
                    "leak",
                    "source",
                    "key",
                ],
            )
        )
    else:
        lines.append("No rows: the catalogue has not been seeded (a join seeds it).")

    joins = 0
    for node in nodes:
        rec: Any = None
        if node.bound_kind == "structure" and node.bound:
            ref = host_of(store).records.get("structure", node.bound)
            rec = (getattr(ref, "meta", None) or {}).get("generated") if ref else None
        if not isinstance(rec, dict) or rec.get("generator") != "join":
            if selector is not None:
                lines.extend(
                    [
                        "",
                        f"## block '{node.name}'",
                        "Not a join: no catalogue resolution to show "
                        f"(generator={rec.get('generator', '?') if isinstance(rec, dict) else 'none'}).",
                    ]
                )
            continue
        joins += 1
        lines.extend(
            _catalogue_join_lines(node.name, str(node.bound), rec, withheld_store)
        )
    if joins == 0 and selector is None:
        lines.extend(["", "No join blocks in this design."])
    return "\n".join(lines)


def _generated_section(store: Any, node: SeBlock) -> list[str]:
    """``## generated`` — the generator's build record a ``generate`` op
    persisted on the bound structure ref (``meta["generated"]``,
    :func:`precis_se.atomic.generate.generated_record`): what the block
    was compiled from, its ring census, and the build report's findings
    (``extent.snap``, ``fit.propagated``, ``seam.rings``, …). Empty for a
    block that was not generated, is unbound, or whose structure predates
    the record (2026-09-27); a store that cannot resolve the slug degrades
    to nothing rather than failing the whole view."""
    if node.bound_kind != "structure" or not node.bound or store is None:
        return []
    try:
        ref = host_of(store).records.get("structure", node.bound)
    except Exception:
        return []
    rec = (getattr(ref, "meta", None) or {}).get("generated") if ref else None
    if not isinstance(rec, dict):
        return []
    lines = [f"## generated ({rec.get('generator', '?')})"]
    facts = []
    for key in (
        "hexfold",
        "seed_kind",
        "n_atoms",
        "n_bonds",
        "chiral_index",
        "radius_A",
    ):
        if key in rec:
            facts.append(f"{key}={rec[key]}")
    rings = rec.get("rings")
    if isinstance(rings, dict) and rings:
        census = ", ".join(
            f"{k}:{v}" for k, v in sorted(rings.items(), key=lambda kv: int(kv[0]))
        )
        facts.append(f"rings={{{census}}}")
    if facts:
        lines.append("  ".join(facts))
    if rec.get("generator") == "hexfold_scene":
        from precis_se.atomic.generators.hexfold_scene import stored_top_diagnostics

        lines.extend(stored_top_diagnostics(rec))
    # ``join``'s own facts (`me630418`, the retired
    # docs/backlog/hexfold-integration.md step 5 slice 1): the two parts it was composed from and the seam itself —
    # a join record carries no ``spec``/``rings`` of its own (module
    # docstring: composed at read time, never persisted whole), so these
    # are its only shape-specific lines.
    if rec.get("generator") == "join":
        parts = rec.get("parts")
        if isinstance(parts, list):
            for part in parts:
                if not isinstance(part, dict):
                    continue
                lines.append(
                    f"  part {part.get('block')}: {part.get('structure')} "
                    f"v{part.get('version')} port={part.get('port')} "
                    f"n_atoms={part.get('n_atoms')}"
                )
        seam = rec.get("seam")
        if isinstance(seam, dict) and seam:
            rings = seam.get("rings")
            census = (
                ", ".join(
                    f"{k}:{v}"
                    for k, v in sorted(rings.items(), key=lambda kv: int(kv[0]))
                )
                if isinstance(rings, dict) and rings
                else "{}"
            )
            lines.append(
                f"  seam: motif={seam.get('motif')} k={seam.get('k')} "
                f"N={seam.get('N')} rings={{{census}}} radius={seam.get('radius')}"
            )
    spec = rec.get("spec")
    if isinstance(spec, str) and spec.strip():
        lines.append("")
        lines.append("spec (regeneration input):")
        lines.append("```")
        lines.append(spec.rstrip("\n"))
        lines.append("```")
    lines.extend(_stored_report_lines(rec, aggregate=True))
    return lines


def _made_by_line(
    store: Any, tree: SeTree, node: SeBlock, *, frame_id: int | None = None
) -> str | None:
    """``made-by: ws-hcol::main.bundle (main.py:30) → junction(k=3)#1``
    — the python id first so ``get(kind='python', id=…)`` is one paste
    (structure-workspaces slice 2p, spec §Structure fisheye). The
    block's manifest-entry frame resolves through its bound ref's
    ``generated.trace``; an ``op`` frame reads ``made-by: op <op>
    (call <ledger id>)``. ``None`` when the block carries no trace.
    ``frame_id`` names another frame of the same run — a block child's
    maker (an ``out.ray``, slice 2r) — resolved the same way."""
    owner = tree.blocks.get(node.template) if node.template else node
    owner = owner or node
    if owner.bound_kind not in ("structure", "cad") or not owner.bound or store is None:
        return None
    try:
        bref = host_of(store).records.get(owner.bound_kind, owner.bound)
    except Exception:
        return None
    if bref is None:
        return None
    meta = bref.meta or {}
    gen = meta.get("generated") or {}
    fid = frame_id if frame_id is not None else gen.get("frame")
    if fid is None:
        fid = (meta.get("frames") or {}).get(owner.name)
    if fid is None:
        return None
    resolver = getattr(tree, "traces", None)
    doc = resolver(gen.get("trace")) if resolver is not None else None
    if doc is None:
        return None
    from precis_se import traceview as tv

    tr = tv.Trace(doc)
    fr = tr.maker_frame(int(fid))
    if fr is None:
        return None
    if fr.get("kind") == "op":
        return f"made-by: op {fr.get('qual')} (call {fr.get('line')})"
    user = tv.nearest_user(tr, fr)
    ws = gen.get("workspace") or tr.ws
    leaf = tv.line(fr)
    if user is not None and ws:
        head = f"ws-{ws}::{user.get('qual')} ({user.get('file')}:{user.get('line')})"
        return f"made-by: {head}" + ("" if user is fr else f" → {leaf}")
    return f"made-by: {leaf}"


def _render_block(tree: SeTree, node: SeBlock, store: Any, ref_id: int) -> str:
    # The uid is shown because it is the ADDRESS that survives a relabel —
    # args={'block': '#41'} reaches this block whatever it is called
    # (precis_se.identity). A block added but not yet saved has none.
    uid = f"  (uid #{node.uid})" if node.uid is not None else ""
    lines = [f"# block '{node.name}'{uid}"]
    if node.template and node.array:
        lines.append(f"array of: {node.template}  ({_array_label(node.array)})")
    elif node.template:
        lines.append(f"instance of: {node.template}")
    # gr514241: a template reads as the library part it is — its pose is
    # not a placement, and the facet writes (mode, envelope, ports,
    # measures) are what instances resolve through.
    if node.name in template_names(tree):
        users = sorted(
            n.name
            for n in tree.blocks.values()
            if n.template is not None and n.template == node.name
        )
        lines.append(
            "template (library part — not placed in the assembly"
            + (f"; instanced by: {', '.join(users)}" if users else "")
            + ")"
        )
    lines.append(f"parent: {node.parent or '(root)'}")
    # AUTHORED (parent-frame) value — the byte-exact argument set_pose
    # round-trips (precis_se.ops.SeBlock.local_pose/local_rot docstring).
    # The COMPOSED world placement rides along, separately labelled, only
    # when it actually differs — never confusable with the value above,
    # and never the one to paste back into set_pose.
    if node.posed_by_state:
        # gr458145: with args.state the value below is the state's STORED
        # pose (relax_chain(state=)'s output), not the authored one — say so,
        # and keep the authored value visible so neither reads as the other.
        lines.append(
            f"pose: {format_vector(node.local_pose, 'length')}  (state "
            f"{node.posed_by_state!r}, STORED by relax_chain(state=) — parent "
            "frame; the authored value is the same view without args.state)"
        )
        lines.append(
            f"rot: {format_vector(node.local_rot, 'angle')}  "
            f"(state {node.posed_by_state!r})"
        )
    else:
        lines.append(
            f"pose: {format_vector(node.local_pose, 'length')}  (authored, "
            "parent frame — root's parent is world)"
        )
        lines.append(f"rot: {format_vector(node.local_rot, 'angle')}")
    world_differs = list(node.pose) != list(node.local_pose) or list(node.rot) != list(
        node.local_rot
    )
    if world_differs:
        lines.append(
            f"world pose: {format_vector(node.pose, 'length')}  (composed "
            "from ancestors — NOT what set_pose takes)"
        )
        lines.append(f"world rot: {format_vector(node.rot, 'angle')}")
    if node.template:
        # desc/use stay raw (an instance genuinely has none — those keys
        # are rejected at mint time); envelope resolves via the template,
        # marked as inherited.
        env = effective_envelope(tree, node)
        marker = f" (from {node.template})" if env else ""
        lines.append(f"envelope: {_fmt_envelope(env) if env else '—'}{marker}")
    else:
        lines.append(
            f"envelope: {_fmt_envelope(node.envelope) if node.envelope else '— (unfilled)'}"
        )
    lines.append(
        f"desc: {_desc_with_relax(node.descr, _bound_last_relax(store, node)) if node.descr else '—'}"
    )
    lines.append(f"use: {node.use or '—'}")
    if node.objectives:
        lines.append(f"loads: {json.dumps(node.objectives)}")
    dof = effective_dof(tree, node)
    if dof:
        # Atomic mode only, and shown only when declared — a bolted
        # bracket's record must not carry a 'dof: —' line it can never
        # fill (mode-scoped help, nm-se-merge.md).
        via = f" (from {node.template})" if node.template else ""
        lines.append(f"dof: {json.dumps(dof)}{via}")
    lines.append(_mode_line(tree, node))
    lines.append(_binding_line(tree, node))
    occurrences = se_bom.design_occurrences(tree).get(node.name, 0)
    if occurrences != 1:
        lines.append(f"realized: ×{occurrences} (arrays/instances included)")

    measures_owner = node.template or node.name
    own_measures = [m for m in tree.measures if m.block == measures_owner]
    if own_measures:
        via = f" (via template {node.template!r})" if node.template else ""
        lines.append("")
        lines.append(f"## measures{via}")
        lines.append(
            render_agent_table(
                [_measure_row(m) for m in own_measures],
                schema=["measure", "value", "relation", "strength", "reason"],
            )
        )

    generated = _generated_section(store, node)
    if generated:
        lines.append("")
        lines.extend(generated)
    made_by = _made_by_line(store, tree, node)
    if made_by is not None:
        lines.append(made_by)
    # The bound structure's CURRENT validator read, beside the stored build
    # report above — a clean stored report does not mean the geometry
    # validates (gr486404). Degrades to nothing like ``_generated_section``.
    if node.bound_kind == "structure" and node.bound:
        try:
            bound_ref = host_of(store).records.get("structure", node.bound)
        except Exception:
            bound_ref = None
        if bound_ref is not None:
            lines.append(
                se_atomic_validate.validator_summary_text(
                    se_atomic_render.cached_validator_summary(store, bound_ref)
                )
                + " — current geometry"
            )

    # Blocktree slice 2 — declared states + transitions
    # (docs/backlog/blocktree-library-build-plan.md §Slice 2). A LOCAL
    # instance/array shows its TEMPLATE's — the same rule as mode/dof/
    # envelope, since it's the same design's ref_id and the shared tables
    # (:mod:`precis.design.states`) key on (ref_id, block_uid). A
    # CROSS-design template is deliberately skipped here (not resolved):
    # its states live under the FOREIGN design's ref_id, which this design
    # does not have, so guessing would read the wrong row rather than
    # degrade to "none" — states/transitions stay a same-design-only read
    # until cross-design resolution earns its own round. A block that
    # never declared any (the common case today) gets NO section at all —
    # the whole point of "a block with no declared states has exactly one
    # implicit state" is that its rendered shape doesn't change either.
    states_owner: Any = node
    if node.template is not None:
        design_slug, _ = parse_template_ref(node.template)
        states_owner = (
            resolve_template(tree, node.template) if design_slug is None else None
        )
    states_uid: int | None = getattr(states_owner, "uid", None)
    states = (
        host_of(store).states.states_for(ref_id, states_uid)
        if states_uid is not None
        else []
    )
    if states_uid is not None and states:
        via = f" (from template {node.template!r})" if node.template else ""
        lines.append("")
        lines.append(f"## states{via}")
        lines.append(
            render_agent_table(
                [
                    {
                        "name": s.name,
                        "envelope": s.envelope or "—",
                        "port_pose_overrides": (
                            json.dumps(s.port_pose_overrides)
                            if s.port_pose_overrides
                            else "—"
                        ),
                        "occupancy": (json.dumps(s.occupancy) if s.occupancy else "—"),
                        "pose": (
                            "stored (relaxed)"
                            if s.pose is not None
                            else ("UNRELAXED" if s.occupancy else "—")
                        ),
                        "descr": s.descr or "—",
                    }
                    for s in states
                ],
                schema=[
                    "name",
                    "envelope",
                    "port_pose_overrides",
                    "occupancy",
                    "pose",
                    "descr",
                ],
            )
        )
        transitions = host_of(store).states.transitions_for(ref_id, states_uid)
        if transitions:
            lines.append("")
            lines.append(f"## transitions{via}")
            lines.append(
                render_agent_table(
                    [
                        {
                            "from": t.from_state,
                            "to": t.to_state,
                            "driver_kind": t.driver_kind,
                            "driver_ref": (
                                f"rxn:{t.driver_ref}"
                                if t.driver_kind == "reaction" and t.driver_ref
                                else (t.driver_ref or "—")
                            ),
                            "params": json.dumps(t.params) if t.params else "—",
                            "requires": json.dumps(t.requires) if t.requires else "—",
                        }
                        for t in transitions
                    ],
                    schema=[
                        "from",
                        "to",
                        "driver_kind",
                        "driver_ref",
                        "params",
                        "requires",
                    ],
                )
            )

    ports = effective_ports(tree, node)
    lines.append("")
    if ports:
        via = f" (resolved via template {node.template!r})" if node.template else ""
        lines.append(f"## ports{via}")
        atomic = _shows_atomic_ports(ports.values())
        posed = _shows_port_poses(ports.values())
        extra = (
            *(_POSE_PORT_SCHEMA if posed else ()),
            *(_ATOMIC_PORT_SCHEMA if atomic else ()),
        )
        lines.append(
            render_agent_table(
                [_port_cells(p, atomic=atomic, posed=posed) for p in ports.values()],
                schema=["port", "roles", "direction", "annotations", *extra],
            )
        )
    else:
        lines.append("## ports\n(none)")

    touching = [c for c in tree.connects if node.name in (c.a_block, c.b_block)]
    lines.append("")
    if touching:
        lines.append("## connects")
        # The atomic ``kind`` column appears only when an edge carries one
        # — the same mode-scoped rule as the ports table's two.
        kind_schema = ["kind"] if any(c.kind for c in touching) else []
        rows = [
            {
                "a": f"{c.a_block}.{c.a_port}",
                "b": f"{c.b_block}.{c.b_port}",
                "joint": json.dumps(c.joint) if c.joint else "—",
                "objectives": json.dumps(c.objectives) if c.objectives else "—",
                **({"kind": c.kind or "—"} if kind_schema else {}),
            }
            for c in touching
        ]
        lines.append(
            render_agent_table(
                rows, schema=["a", "b", "joint", *kind_schema, "objectives"]
            )
        )
    else:
        lines.append("## connects\n(none)")

    threaded = [t for t in tree.threading if node.name in (t.a, t.b)]
    if threaded:
        lines.append("")
        lines.append("## threading")
        lines.append(
            render_agent_table(
                [{"relation": f"{t.a} threaded through {t.b}"} for t in threaded],
                schema=["relation"],
            )
        )

    bought = [
        line
        for line in tree.bom
        if line.block == node.name
        or (line.is_connect and node.name in (line.a_block, line.b_block))
    ]
    if bought:
        lines.append("")
        lines.append("## bought (per occurrence)")
        lines.append(
            render_agent_table(
                [
                    {
                        "item": f"{line.item_kind}:{line.item}",
                        "qty": f"{line.qty:g}" + (f" {line.uom}" if line.uom else ""),
                        "for": line.target,
                        "reason": line.reason or "—",
                    }
                    for line in bought
                ],
                schema=["item", "qty", "for", "reason"],
            )
        )
    return "\n".join(lines)


_NO_TRACE = (
    "no construction trace on this design — view='trace' reads the "
    "trace.json a workspace run stores on its job (structure and "
    "cad-bound macro blocks alike; atom asks stay structure-bound — "
    "precis-workspace-help); hand-built and generator blocks have none"
)

#: ``next=`` hint every ``view='trace'`` refusal carries (mcp-authoring):
#: the copy-pasteable call that lists the asks and their arg shapes.
_TRACE_NEXT = 'get {"path": "se/get", "id": "<slug>", "view": "trace"}'

#: The ``view='parameterize'`` call shape — its refusals' ``next=``.
_PARAM_NEXT = 'get {"path": "se/get", "id": "<slug>", "view": "parameterize", "frame": "<key>", "arg": "<arg name>"}'


def _region_pin_findings(store: Any, tree: SeTree) -> list[se_validate.ValidationIssue]:
    """``region_pin_stale`` (warn): one per ``atoms:``/``sites:`` measure
    whose block is bound to a different structure (or a later version of
    it) than the one the indices were declared against
    (:func:`precis_se.datums.stale_pin_note`). Store-aware — the current
    version is a ``structure`` ref's ``meta['version']`` — so it lives
    here, beside the other store-read passes, not in the store-free
    ``se_drc.drc``."""
    if tree.structure_versions is None:
        tree.structure_versions = persist.structure_version_resolver(store)
    out: list[se_validate.ValidationIssue] = []
    for m in tree.measures:
        note = se_datums.stale_pin_note(tree, m)
        if note is not None:
            out.append(
                se_validate.ValidationIssue(
                    rule="region_pin_stale",
                    subject=f"{m.block}.{m.name}",
                    detail=note,
                    severity="warn",
                )
            )
    return out


_FINDING_SCHEMA = [
    "id",
    "severity",
    "rule",
    "subject",
    "measured",
    "expected",
    "comparison",
    "detail",
]
_FINDING_SCHEMA_DELTA = [
    "id",
    "delta",
    "severity",
    "rule",
    "subject",
    "measured",
    "expected",
    "comparison",
    "detail",
]


def _render_drc(
    tree: SeTree,
    store: Any,
    ref_id: int,
    scenario_line: str = "",
    args: dict[str, Any] | None = None,
) -> str:
    """``view='drc'`` — the graph-tier report (:mod:`precis_se.drc`):
    findings under the filled-fraction header (same honesty rule as
    validate — a clean empty design is unfilled, not done) and the
    governing-scenario line (``scenario_line``, the design core rental —
    the handler resolves it; this stays store-free), then the DOF probe
    outcomes (including honest skips) and any stack-up problems' full
    rows.

    ``se_drc.drc(tree)`` itself stays store-free by contract (its own
    docstring says so); the joining-precedent findings
    (:mod:`precis_se.precedent`, blocktree slice 5) need the store (an
    rxn's ``reaction_class`` + precedent count, a foreign template's
    design ref id) so they are read here, the one place in this render
    that already has ``store``/``ref_id`` on hand, and appended AFTER
    ``drc()``'s own findings — never inside it.

    :func:`precis_se.chain.findings.findings` is the first handler-side
    pass that **replaces** pure findings rather than appending: a
    single-stranded span measured against ssDNA's coded persistence length
    and again against the design's own ``material`` Lp row would be two
    findings about one span, and the store-read value is strictly better
    information. It returns the rules it supersedes alongside its rows and
    the drop happens **here**, at the one place that owns this list —
    never inside the pass, and never by the pass mutating what
    ``se_drc.drc`` returned."""
    previous = se_finding_id.parse_previous(args)
    report = se_drc.drc(tree, load_cases=_load_cases_arg(tree, args))
    report.findings.extend(se_precedent.findings(store, tree, ref_id))
    report.findings.extend(se_kinematics_drc.findings(store, tree, ref_id))
    report.findings.extend(_region_pin_findings(store, tree))
    chain_extra = se_chain_findings.findings(store, tree, ref_id)
    if chain_extra.supersedes:
        report.findings = [
            f for f in report.findings if f.rule not in chain_extra.supersedes
        ]
    report.findings.extend(chain_extra.rows)
    # Flat-pack checks (me694692 build
    # 3): read the design's meta['flatpack'] params home — store-aware,
    # so they live here, not in the store-free drc() — and are appended
    # after the other store-aware passes like the precedent/kinematics
    # rows above.
    report.findings.extend(se_flatpack_checks.findings(store, tree, ref_id))
    # mold.undercut (se-cylinder-wrap-mold slice 2): relief leaves on
    # cad-bound blocks are checked against their own slide pull — an
    # error finding refuses the map until clipped via view='mold'.
    report.findings.extend(se_mold.findings(store, tree, ref_id))
    fill_line = _fill_fraction_line(tree)
    if scenario_line:
        fill_line = f"{fill_line}\n{scenario_line}"
    lines: list[str] = []
    fmap = _finding_frames(tree, [f.subject for f in report.findings])
    drc_rows, delta_text = se_finding_id.annotate(
        [
            {
                "severity": f.severity,
                "rule": f.rule,
                "subject": f.subject,
                "measured": f.measured_text,
                "expected": f.expected_text,
                "comparison": f.comparison or "",
                "detail": f.detail,
                **({"frame": fmap[f.subject]} if f.subject in fmap else {}),
            }
            for f in report.findings
        ],
        [se_finding_id.finding_id(f.rule, f.subject) for f in report.findings],
        previous,
    )
    if not report.findings:
        lines.append(f"✓ no DRC findings\n{fill_line}")
        if delta_text:
            lines.append(f"\n{delta_text}")
    else:
        n_error = sum(1 for f in report.findings if f.severity == "error")
        n_warn = sum(1 for f in report.findings if f.severity == "warn")
        lines.append(f"# {n_error} error(s), {n_warn} warning(s)\n{fill_line}\n")
        if delta_text:
            lines.append(f"{delta_text}\n")
        drc_schema = _FINDING_SCHEMA_DELTA if previous is not None else _FINDING_SCHEMA
        if fmap:
            drc_schema = [*drc_schema[:-1], "frame", drc_schema[-1]]
        lines.append(render_agent_table(drc_rows, schema=drc_schema))
    if report.dof_probes:
        lines.append("")
        lines.append("## declared-vs-derived DOF (axis-travel probe, advisory)")
        lines.append(
            render_agent_table(
                [
                    {"connect": p.subject, "class": p.klass, "outcome": p.outcome}
                    for p in report.dof_probes
                ],
                schema=["connect", "class", "outcome"],
            )
        )
    problems = [r for r in report.stackup if r.problem is not None]
    if problems:
        lines.append("")
        lines.append("## stack-up problems (full rows in view='measures')")
        lines.append(
            render_agent_table(
                _stackup_rows(problems),
                schema=["measure", "declared", "derived", "chain", "status"],
            )
        )
    return "\n".join(lines)


def _state_arg_map(
    store: Any, ref_id: int, tree: SeTree, args: dict[str, Any] | None
) -> dict[str, design_states.BlockState]:
    """``args.state`` → ``{block label: BlockState}`` — se's discrete-domain
    analogue of cad's ``CadHandler._state_arg`` (blocktree slice 2's
    get-time posing rung). The resolution itself is
    :func:`precis_se.state_arg.resolve_state_arg`, shared with the
    ``relax_chain`` op's ``state=`` key so both reject an unknown block or
    an undeclared state the same way, naming what IS available. Only
    called once :func:`_vet_view_args` has confirmed ``view`` accepts
    ``state`` at all (:data:`_STATE_VIEWS`)."""
    if not args or args.get("state") is None:
        return {}
    return resolve_state_arg(store, ref_id, tree, args["state"])


#: Cap on the number of unique CONNECTS pairs the no-args clearance digest
#: (gr338444) will actually query — a survey, not an unbounded fan-out of
#: SDF solves. Pairs beyond this many are simply not computed; the digest
#: says so ("showing first N of M") rather than silently truncating.
_CLEARANCE_DIGEST_BUDGET = 64


def _joint_class_for(tree: SeTree, a_name: str, b_name: str) -> str | None:
    """The declared ``joint`` class (``rigid``/``revolute``/...) of the
    CONNECTS edge between ``a_name`` and ``b_name``, order-independent, or
    ``None`` when no connect names that pair or it declares no joint."""
    pair = frozenset((a_name, b_name))
    for conn in tree.connects:
        if frozenset((conn.a_block, conn.b_block)) != pair:
            continue
        joint = getattr(conn, "joint", None)
        if joint and joint.get("class"):
            return str(joint["class"])
    return None


def _render_clearance(store: Store, tree: SeTree, args: dict[str, Any] | None) -> str:
    """``view='clearance'`` — with ``args={'a': ..., 'b': ...}``, one
    targeted signed gap between two named blocks: atom-and-vdW when both
    are structure-bound (:mod:`precis_se.atomic.clearance`, which also
    takes ``sweep``/``pocket_gap_A`` for the rotor-angle table and the
    pocket census), the envelope SDF otherwise. With no args
    (or an empty dict), an all-pairs digest instead: every unique block
    pair named by the design's CONNECTS, worst gap first — a design-wide
    interference/contact survey rather than a single probe (gr338444)."""
    a_name = (args or {}).get("a")
    b_name = (args or {}).get("b")
    if not a_name and not b_name:
        return _render_clearance_digest(store, tree, se_finding_id.parse_previous(args))
    if not a_name or not b_name:
        raise BadInput(
            'get {"path": "se/get", "view": "clearance"} requires '
            '"a": "<block>", "b": "<block>"'
        )
    a_name, b_name = str(a_name).strip(), str(b_name).strip()
    if a_name == b_name:
        raise BadInput(
            'get {"path": "se/get", "view": "clearance"}: \'a\' and \'b\' must differ'
        )
    a_node, b_node = tree.blocks.get(a_name), tree.blocks.get(b_name)
    if a_node is None:
        raise NotFound(no_block_msg(tree, a_name))
    if b_node is None:
        raise NotFound(no_block_msg(tree, b_name))
    if se_atomic_clearance.is_atomic_pair(a_node, b_node):
        with se_atomic_clearance.atomic_help_hint():
            return se_atomic_clearance.render_atomic_clearance(
                store, tree, a_name, b_name, args or {}
            )
    for key in ("sweep", "pocket_gap_A", "lining", "cargo_A3"):
        if (args or {}).get(key) is not None:
            raise BadInput(
                f"view='clearance' {key!r} only applies to an atomic pair — "
                f"{a_name!r} vs {b_name!r} is not two structure-bound "
                "blocks; drop it to query the envelope gap",
                next=se_atomic_clearance.ATOMIC_HELP_HINT,
            )
    try:
        pc = _pair_clearance(tree, a_name, b_name)
    except _ClearanceUnavailable as exc:
        raise BadInput(str(exc)) from None
    return _render_pair_clearance(tree, pc)


def _render_clearance_digest(
    store: Store, tree: SeTree, previous: list[str] | None = None
) -> str:
    """All-pairs clearance survey: every unique block pair named by a
    CONNECTS edge (self-connects excluded), worst gap first. A pair that
    can't be queried (missing/invalid envelope, incompatible scales, a
    dangling structure binding) is skipped with a one-line note rather
    than aborting the whole survey. Atomic pairs (both structure-bound)
    measure atoms, the rest measure envelopes — mixed designs get both
    paths on the same rows."""
    seen: set[frozenset[str]] = set()
    pairs: list[tuple[str, str]] = []
    for conn in tree.connects:
        if conn.a_block == conn.b_block:
            continue
        key = frozenset((conn.a_block, conn.b_block))
        if key in seen:
            continue
        seen.add(key)
        pairs.append((conn.a_block, conn.b_block))

    if not pairs:
        return (
            "# clearance digest\n"
            "no CONNECTS in this design yet — nothing to survey. connect "
            "two block.port endpoints, or query a pair directly: "
            'view=\'clearance\', "a": "<a>", "b": "<b>"'
        )

    total_pairs = len(pairs)
    truncated = total_pairs > _CLEARANCE_DIGEST_BUDGET
    if truncated:
        pairs = pairs[:_CLEARANCE_DIGEST_BUDGET]

    needs_scenes = any(
        (na := tree.blocks.get(a_name)) is not None
        and (nb := tree.blocks.get(b_name)) is not None
        and se_atomic_clearance.is_atomic_pair(na, nb)
        for a_name, b_name in pairs
    )
    _bound_scenes, bound_full_scenes = (
        se_atomic_render.hydrate_bound_scenes(store, tree) if needs_scenes else ({}, {})
    )

    computed: list[_PairClearance] = []
    notes: list[str] = []
    for a_name, b_name in pairs:
        try:
            computed.append(
                _pair_clearance(
                    tree, a_name, b_name, bound_full_scenes=bound_full_scenes
                )
            )
        except (_ClearanceUnavailable, NotFound) as exc:
            notes.append(f"- {a_name!r} vs {b_name!r}: skipped — {exc}")

    # Worst (most negative = deepest interference) gap first; a bonded or
    # nested atomic pair overlaps by construction, so it ranks after the
    # measured clearances.
    relation_tags = set(se_atomic_clearance.RELATION_NOTES)
    computed.sort(key=lambda pc: (pc.verdict in relation_tags, pc.gap_m))

    # id = the pair, never the gap: a deeper interference between the same
    # two blocks is the same row (``still``), not gone + new.
    gap_unit, gap_cells = format_quantity_column(
        [pc.gap_m for pc in computed], "length"
    )
    gap_key = f"gap ({gap_unit})" if gap_unit else "gap"
    rows, delta_text = se_finding_id.annotate(
        [
            {
                "a": pc.a_name,
                "b": pc.b_name,
                "joint": _joint_class_for(tree, pc.a_name, pc.b_name) or "—",
                gap_key: gap_cell,
                "via": pc.via,
                "tag": pc.verdict,
            }
            for pc, gap_cell in zip(computed, gap_cells, strict=True)
        ],
        [
            se_finding_id.finding_id("clearance", f"{pc.a_name}—{pc.b_name}")
            for pc in computed
        ],
        previous,
    )
    header = f"# clearance digest — {len(computed)} pair(s) from CONNECTS"
    if truncated:
        header += f" (showing first {_CLEARANCE_DIGEST_BUDGET} of {total_pairs})"
    # Atomic rows carry each bound structure's relaxation rung in the
    # header, like the targeted view — 'stick' means preview geometry.
    rungs = {
        name: se_atomic_clearance._rung_of(store, tree.blocks[name])
        for pc in computed
        if pc.via == "atoms"
        for name in (pc.a_name, pc.b_name)
        if name in tree.blocks
    }
    if rungs:
        header += (
            "\nrungs: "
            + ", ".join(f"{name}={rung}" for name, rung in rungs.items())
            + " — stick/preview geometry unless the bound structures "
            "were relaxed"
        )
    schema = ["id", "a", "b", "joint", gap_key, "via", "tag"]
    if previous is not None:
        schema.insert(1, "delta")
    table = render_agent_table(rows, schema=schema)
    body = f"{header}\n\n" + (f"{delta_text}\n\n" if delta_text else "") + table
    shown = sorted({pc.verdict for pc in computed} & relation_tags)
    if shown:
        body += "\n\n" + "\n".join(
            f"{tag}: {se_atomic_clearance.RELATION_NOTES[tag]}" for tag in shown
        )
    if notes:
        body += "\n\n" + "\n".join(notes)
    return body


# ── view='pick' — every level an atom belongs to ────────────────────────
# (se-pick-hierarchy, the chain-design instance)


def _render_pick(store: Any, tree: SeTree, args: dict[str, Any] | None) -> str:
    """``view='pick'`` — ``args={'block': <label or #uid>, 'atom': <ordinal
    or scene label>}`` or ``args={'token': '<se:…>'}``: the level list
    :mod:`precis_se.pick` derives, innermost first, one citable token per
    row. The atom form is what turns a finding's ``aO44`` into "O3' of DA
    8" on ``stem@3``; the token form reads any row's token back."""
    args = args or {}
    subject, levels = pick_levels(
        store,
        tree,
        block=str(args.get("block") or "").strip(),
        atom=args.get("atom"),
        token=str(args.get("token") or "").strip(),
    )
    lines = [f"# pick — {subject}", "", "| level | what | token |", "|---|---|---|"]
    lines += [f"| {row.level} | {row.label} | `{row.token}` |" for row in levels]
    return "\n".join(lines) + "\n"


def pick_levels(
    store: Any, tree: SeTree, *, block: str = "", atom: Any = None, token: str = ""
) -> tuple[str, list[se_pick.PickLevel]]:
    """``(subject, levels)`` for ``view='pick'`` and the web viewer's
    ``/se/<slug>/pick`` route — one resolution, two renderings. Takes
    ``block`` + ``atom`` or ``token``; raises :class:`BadInput` /
    :class:`NotFound` with the message that says what would resolve."""
    if (
        bool(token) == bool(block)
        or (block and atom is None)
        or (token and atom is not None)
    ):
        raise BadInput(
            'get {"path": "se/get", "view": "pick"} takes args={\'block\': <label or #uid>, '
            '\'atom\': <0-based ordinal or scene label>} OR "token": "<se:UID|se:UID#ATOM|se:UID/REGION|se:UID@OFFSET>"'
        )
    try:
        if token:
            ref = se_pick.parse_token(token)
            node = block_by_uid(tree, ref.uid)
        else:
            ref = None
            node = resolve_block(tree, block)
            if node is None:
                raise NotFound(no_block_msg(tree, block))
        labels, record = (
            se_atomic_render.bound_pick_inputs(store, node)
            if node is not None
            else (None, None)
        )
        if ref is not None:
            subject = token
            levels = se_pick.resolve_token(tree, ref, labels=labels, record=record)
        else:
            assert node is not None
            if labels is None:
                # Name the block's own token: its uid is shown nowhere else
                # on this path, and a bare '<se:UID>' leaves the agent to
                # find it.
                levels_hint = (
                    f', or pass "token": {json.dumps(se_pick.format_token(int(node.uid)), ensure_ascii=False, default=str)}'
                    f" for its block levels"
                    if node.uid is not None
                    else ""
                )
                raise BadInput(
                    f"view='pick': block {node.name!r} has no bound structure, so "
                    f"it has no atoms to pick — realize it first{levels_hint}"
                )
            ordinal = _pick_ordinal(atom, labels, node.name)
            levels = se_pick.atom_levels(
                tree, node, ordinal, labels=labels, record=record
            )
            name = se_pick.atom_name(labels, record, ordinal)
            subject = f"atom {ordinal} ({name}) of {node.name!r}"
    except (se_pick.PickError, AmbiguousLabel) as exc:
        raise BadInput(f"view='pick': {exc}") from exc
    return subject, levels


# ── view='stations' — the walker's cursor per station ───────────────────
# (se-walker-light-protocol slice C)


def _render_stations(
    store: Any, ref_id: int, tree: SeTree, args: dict[str, Any] | None
) -> str:
    """``view='stations'`` — ``args={'walker': <block>, 'cursor'?: <port>,
    'target'?: '<block>.<port>'}``: one row per declared state of the
    walker, posed from the state's STORED pose exactly as
    ``args={'state': ...}`` would pose it (:func:`_apply_state_arg` over
    the same snapshot/restore the sweep uses), reporting the walker's world
    position, its cursor port's world position and, against a target
    port, the straight-line distance and the approach angle (0° = the
    cursor's direction points straight into the target port's; a
    ``realize_chain`` ``sites`` port such as ``f1.n5_c5m`` is the intended
    target — the feedstock site the cursor must reach). A station whose
    occupancy is declared but never settled has no stored pose and gets an
    ``UNRELAXED`` row with no geometry rather than the walker's default
    pose dressed up as a station. Surface gaps are ``view='clearance'``'s
    (``args={'a': <walker>, 'b': <foothold>, 'state': {...}}``), not
    repeated here."""
    args = args or {}
    walker = str(args.get("walker") or "").strip()
    if not walker:
        raise BadInput(
            'get {"path": "se/get", "view": "stations"} requires args={\'walker\': <block>, '
            "'cursor'?: '<port on the walker>', 'target'?: '<block>.<port>'}"
        )
    node = tree.blocks.get(walker)
    if node is None:
        raise NotFound(no_block_msg(tree, walker))
    if node.uid is None:
        raise BadInput(f"view='stations': block {walker!r} is not saved yet")
    states = host_of(store).states.states_for(ref_id, node.uid)
    if not states:
        raise BadInput(
            f"view='stations': block {walker!r} has no declared states — "
            "declare_stations (or declare_states with occupancy) first"
        )
    cursor_arg = args.get("cursor")
    cursor = (
        str(cursor_arg).strip()
        if cursor_arg
        else ("cursor" if "cursor" in node.ports else None)
    )
    if cursor is not None and cursor not in node.ports:
        raise BadInput(
            f"view='stations': {walker!r} has no port {cursor!r} — its ports: "
            f"{', '.join(sorted(node.ports)) or 'none'}"
        )
    target_arg = args.get("target")
    target: tuple[str, str] | None = None
    if target_arg:
        text = str(target_arg).strip()
        if "." not in text:
            raise BadInput(
                f"view='stations': target {text!r} must be '<block>.<port>' (a "
                "realize_chain sites port such as 'f1.n5_c5m', a layout_chain "
                "helix end such as 'f1.s0.3p', or any posed port)"
            )
        t_block, t_port = text.rsplit(".", 1)
        t_node = tree.blocks.get(t_block)
        if t_node is None:
            raise NotFound(no_block_msg(tree, t_block))
        if t_port not in t_node.ports:
            raise BadInput(
                f"view='stations': {t_block!r} has no port {t_port!r} — its ports: "
                f"{', '.join(sorted(t_node.ports)) or 'none'}"
            )
        if t_node.ports[t_port].pose is None:
            raise BadInput(
                f"view='stations': target port {text!r} has no pose — a distance "
                "needs a point (set_port_pose, a layout_chain segment's 5p/3p "
                "end, or a realize_chain sites port)"
            )
        target = (t_block, t_port)

    def world_point(
        block: SeBlock, port_name: str
    ) -> tuple[np.ndarray, np.ndarray | None]:
        port = block.ports[port_name]
        rot = np.asarray(cad_rotation(*(float(v) for v in block.rot)).R, dtype=float)
        origin = np.asarray(block.pose, dtype=float).reshape(3)
        local = np.asarray(
            port.pose if port.pose is not None else (0.0, 0.0, 0.0), dtype=float
        )
        direction = (
            rot @ np.asarray(port.direction, dtype=float).reshape(3)
            if port.direction is not None
            else None
        )
        return origin + rot @ local.reshape(3), direction

    schema = ["state", "pose", "walker xyz"]
    if cursor is not None:
        schema.append("cursor xyz")
    if target is not None:
        schema += ["to target", "approach"]
    rows: list[dict[str, str]] = []
    originals = _snapshot_sweep_domain(tree, [walker])
    try:
        for state in states:
            _restore_sweep_domain(tree, originals)
            row: dict[str, str] = {"state": state.name}
            if state.pose is None and state.occupancy:
                row["pose"] = "UNRELAXED"
                for key in schema[2:]:
                    row[key] = "—"
                rows.append(row)
                continue
            row["pose"] = "stored" if state.pose is not None else "default"
            _apply_state_arg(tree, {walker: state})
            posed = tree.blocks[walker]
            row["walker xyz"] = f"[{_fmt3([float(v) for v in posed.pose])}] m"
            point = np.asarray(posed.pose, dtype=float).reshape(3)
            heading: np.ndarray | None = None
            if cursor is not None:
                point, heading = world_point(posed, cursor)
                row["cursor xyz"] = f"[{_fmt3([float(v) for v in point])}] m"
            if target is not None:
                t_point, t_dir = world_point(tree.blocks[target[0]], target[1])
                row["to target"] = format_quantity(
                    float(np.linalg.norm(t_point - point)), "length"
                )
                if heading is not None and t_dir is not None:
                    h = heading / (np.linalg.norm(heading) or 1.0)
                    d = t_dir / (np.linalg.norm(t_dir) or 1.0)
                    cos = float(np.clip(np.dot(h, -d), -1.0, 1.0))
                    row["approach"] = f"{math.degrees(math.acos(cos)):.0f}°"
                else:
                    row["approach"] = "— (no direction on cursor or target)"
            rows.append(row)
    finally:
        _restore_sweep_domain(tree, originals)

    what = f"walker {walker!r}"
    if cursor is not None:
        what += f", cursor {walker}.{cursor}"
    if target is not None:
        what += f", target {target[0]}.{target[1]}"
    lines = [
        f"# stations — {what}",
        "(each row is posed from the state's STORED pose, the one "
        "relax_chain(state=) settled; UNRELAXED = occupancy declared, never "
        "settled — no geometry is invented for it)",
        "",
        render_agent_table(rows, schema=schema),
    ]
    n_unrelaxed = sum(1 for r in rows if r["pose"] == "UNRELAXED")
    if n_unrelaxed:
        lines.append("")
        lines.append(
            f"{n_unrelaxed} station(s) UNRELAXED — {
                render_verb(
                    'edit',
                    'se',
                    id='<id>',
                    ops=[{'op': 'relax_chain', 'state': {walker: '<state>'}}],
                )
            } settles one"
        )
    return "\n".join(lines)


# ── sweep ────────────────────────────────────────────────────────────────

#: Cap on the number of discrete-state COMBINATIONS ``view='sweep'`` will
#: actually check. N state-carrying blocks with k states each is k^N
#: combinations — same shape of problem as the clearance digest's pair
#: count (:data:`_CLEARANCE_DIGEST_BUDGET`), same fix: a hard count cap,
#: and combinations beyond it are reported UNCHECKED, never silently
#: dropped (blocktree-library-build-plan.md §Slice 2's "swept across all
#: states" — an honest partial sweep, not a truncated one that reads as
#: complete).
_SWEEP_COMBO_BUDGET = 64

#: Overall wall-clock budget for the WHOLE sweep, seconds — NOT one
#: allowance per combination. Each combination's ``envelope_overlaps``
#: call used to get its own fresh ``validate._OVERLAP_BUDGET_S`` (30s)
#: allowance, so a full ``_SWEEP_COMBO_BUDGET``-combination sweep could
#: run up to combo_budget × 30s ≈ 32 minutes while every other se view
#: caps near 30s (pre-ship review, blocktree slice 2). One deadline for
#: the whole sweep, shared across every combination's call (each call is
#: passed whatever time is actually left), keeps the ceiling the same
#: order of magnitude as a single ``envelope_overlaps`` call regardless of
#: how many combinations are in the domain. Same value as
#: ``validate._OVERLAP_BUDGET_S`` by design — duplicated rather than
#: imported since that name is private to its own module.
_SWEEP_WALL_BUDGET_S = 30.0


def _sweep_domain(
    store: Any, ref_id: int, tree: SeTree
) -> list[tuple[str, list[design_states.BlockState]]]:
    """Every STATE-CARRYING ordinary block in this design (more than one
    declared state — :func:`precis.design.states.state_carrying_uids`, the
    A9 rule's own gate on what may enter a product at all), paired with
    its declared states, in block-name order for a deterministic combo
    enumeration. A block that never called ``declare_states``, or declared
    exactly one, has exactly one implicit state and contributes NOTHING to
    the product — including it would multiply the combination count for a
    block that can never actually differ, which is exactly the mistake
    this helper exists to avoid.

    Instance/array blocks are skipped — the same "declared states live on
    the template" rule :func:`_state_arg_map` already enforces; an
    instance's uid never carries its own ``design_states`` rows."""
    carrying = host_of(store).states.state_carrying_uids(ref_id)
    domain: list[tuple[str, list[design_states.BlockState]]] = []
    if not carrying:
        return domain
    for name in sorted(tree.blocks):
        node = tree.blocks[name]
        if node.template is not None or node.uid is None or node.uid not in carrying:
            continue
        domain.append((name, host_of(store).states.states_for(ref_id, node.uid)))
    return domain


#: The chain rules the sweep reports per combination — the two a station
#: changes: a leg that cannot reach its foothold, and tubes that touch.
_SWEEP_CHAIN_RULES = frozenset({"chain_loop_short", "chain_clash"})


def _render_sweep(store: Any, ref_id: int, tree: SeTree) -> str:
    """``view='sweep'`` — "does anything collide in ANY declared state?"
    (blocktree-library-build-plan.md §Slice 2's "Done when": "swept across
    all states"). cad's ``view='sweep'`` finds collision windows across a joint's
    continuous ``limits:``; se's discrete-domain mirror enumerates the
    cross product of every state-carrying block's declared states instead
    — same question, discrete domain, same report shape (per-combination
    hits, an honest budget line rather than a silent truncation).

    A loop over posed evaluations reusing what already exists —
    :func:`_apply_state_arg` for the pose,
    :func:`precis_se.validate.envelope_overlaps` for the clash — never a
    second geometry engine. No caching/memoization here at all (the A9
    hysteresis rule's warning is moot for a sweep: every combination is
    computed fresh, never looked up by a configuration-only key).

    A design with no state-carrying blocks is a sensible, non-error
    result — se's absence-is-not-failure posture, not an empty-design
    error.

    Bounded two ways, complementary and separately reported:
    :data:`_SWEEP_COMBO_BUDGET` caps how many combinations are even
    attempted; :data:`_SWEEP_WALL_BUDGET_S` caps the whole loop's
    wall-clock, shared across every attempted combination's
    ``envelope_overlaps`` call rather than handed out fresh per call — a
    combination cannot silently borrow another combination's time budget
    and blow the total past what every other se view is bounded by."""
    domain = _sweep_domain(store, ref_id, tree)
    if not domain:
        return (
            "# sweep\n\nno state-carrying blocks in this design (a block "
            "needs 2+ declared states to enter the sweep) — nothing to "
            'check\n\nNext: create {"path": "se/edit", "id": "<id>", "ops": [{"op": "declare_states", "block": "<name>", "states": [{"name": "a"}, {"name": "b"}]}]}'
        )
    domain_names = [name for name, _ in domain]
    state_lists = [states for _, states in domain]
    total_combos = 1
    for states in state_lists:
        total_combos *= len(states)
    truncated = total_combos > _SWEEP_COMBO_BUDGET
    combos = list(
        itertools.islice(itertools.product(*state_lists), _SWEEP_COMBO_BUDGET)
    )

    originals = _snapshot_sweep_domain(tree, domain_names)
    hit_rows: list[dict[str, Any]] = []
    chain_rows: list[dict[str, str]] = []
    unrelaxed_combos = 0
    cross_scale_seen: set[tuple[str, str]] = set()
    unchecked_geometry: set[tuple[str, str]] = set()
    checked = 0
    # One deadline for the whole sweep (:data:`_SWEEP_WALL_BUDGET_S`), not
    # one fresh allowance per combination — each ``envelope_overlaps`` call
    # below is passed whatever's actually left of it, so a wide domain
    # degrades to reporting the tail as unchecked rather than running
    # unbounded (pre-ship review, blocktree slice 2).
    deadline = time.monotonic() + _SWEEP_WALL_BUDGET_S
    time_budget_exceeded = False
    try:
        for combo in combos:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                time_budget_exceeded = True
                break
            label = _combo_label(domain_names, combo)
            unrelaxed = [
                (name, st.name)
                for name, st in zip(domain_names, combo, strict=True)
                if st.occupancy and st.pose is None
            ]
            if unrelaxed:
                # A station with no settled pose: the walker would sit at
                # its default pose, which is a guess — report, don't check.
                unrelaxed_combos += 1
                for name, st in unrelaxed:
                    chain_rows.append(
                        {
                            "states": label,
                            "rule": "chain_state_unrelaxed",
                            "subject": f"{name}={st}",
                            "detail": (
                                "occupancy declared but no stored pose — "
                                "relax_chain state={...} settles and stores it; "
                                "this combination's geometry is unchecked"
                            ),
                        }
                    )
                continue
            _pose_sweep_combo(tree, originals, domain_names, combo)
            overlaps, cross_scale, unchecked_budget = se_validate.envelope_overlaps(
                tree, budget_s=remaining
            )
            checked += 1
            for issue in se_chain_drc.findings(tree):
                if issue.rule in _SWEEP_CHAIN_RULES:
                    chain_rows.append(
                        {
                            "states": label,
                            "rule": issue.rule,
                            "subject": issue.subject,
                            "detail": issue.detail,
                        }
                    )
            for a_name, b_name, gap in overlaps:
                hit_rows.append(
                    {
                        "states": label,
                        "pair": f"{a_name} ↔ {b_name}",
                        "gap": gap,
                    }
                )
            cross_scale_seen.update(cross_scale)
            unchecked_geometry.update(unchecked_budget)
    finally:
        # Leave the tree exactly as loaded — the sweep's own poses are
        # every bit as transient as a single args={'state': ...} read's
        # (never written back; use set_current_state to persist one).
        _restore_sweep_domain(tree, originals)

    failing = {r["states"] for r in hit_rows} | {
        r["states"] for r in chain_rows if r["rule"] != "chain_state_unrelaxed"
    }
    verdict = (
        "no interference in any checked state ✓"
        if not failing
        else f"⚠ {len(failing)} failing combination(s)"
    )
    if unrelaxed_combos:
        verdict += f"; {unrelaxed_combos} UNRELAXED (chain_state_unrelaxed)"
    lines = [
        f"# sweep — {len(domain)} state-carrying block(s), "
        f"{checked}/{total_combos} combination(s) checked: {verdict}",
        "states swept: "
        + "; ".join(
            f"{name} ({', '.join(s.name for s in states)})" for name, states in domain
        ),
    ]
    if truncated:
        lines.append(
            f"⚠ {total_combos - len(combos)} combination(s) UNCHECKED — the "
            f"sweep's combination budget ({_SWEEP_COMBO_BUDGET}) ran out "
            "before reaching them; they are unchecked, not clear (narrow "
            "the state-carrying set to sweep it in full)"
        )
    if time_budget_exceeded:
        lines.append(
            f"⚠ {len(combos) - checked} combination(s) UNCHECKED — the "
            f"sweep's overall wall-clock budget ({_SWEEP_WALL_BUDGET_S:g}s) "
            "ran out before reaching them; they are unchecked, not clear. "
            "This is a separate cap from the combination-budget count "
            "(time, not a combination count) — narrow the state-carrying "
            "set or the design's geometry to sweep it in full"
        )
    body = "\n".join(lines) + "\n"
    if hit_rows:
        gap_unit, gap_cells = format_quantity_column(
            [float(r["gap"]) for r in hit_rows], "length"
        )
        gap_key = f"gap ({gap_unit})" if gap_unit else "gap"
        for row, cell in zip(hit_rows, gap_cells, strict=True):
            row.pop("gap")
            row[gap_key] = cell
        body += "\n" + render_agent_table(hit_rows, schema=["states", "pair", gap_key])
    if chain_rows:
        body += "\n" + render_agent_table(
            chain_rows, schema=["states", "rule", "subject", "detail"]
        )
    if cross_scale_seen:
        pairs_sorted = sorted(cross_scale_seen)
        shown = ", ".join(f"{a}—{b}" for a, b in pairs_sorted[:5])
        more = f" (+{len(pairs_sorted) - 5} more)" if len(pairs_sorted) > 5 else ""
        body += (
            f"\n\n⚠ cross-scale unverifiable in {len(pairs_sorted)} pair(s) "
            f"(at least one checked state): {shown}{more} — block sizes "
            "differ too much to share one SDF query"
        )
    if unchecked_geometry:
        pairs_sorted = sorted(unchecked_geometry)
        shown = ", ".join(f"{a}—{b}" for a, b in pairs_sorted[:5])
        more = f" (+{len(pairs_sorted) - 5} more)" if len(pairs_sorted) > 5 else ""
        body += (
            f"\n\n⚠ {len(pairs_sorted)} pair(s) UNCHECKED by the per-state "
            f"geometry budget (at least one checked state): {shown}{more} "
            "— not clear, not reached"
        )
    return body
