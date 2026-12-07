"""Slice-3 recipe pins — docs/backlog/skill-graph.md "Slice 3 — recipe pinning".

The slice-2 sweep (docs/backlog/skill-sweep-flags/batch-*.md) flagged each
skill's worked examples as either `drift` (a doc/runtime mismatch — tracked
as separate content bugs, out of scope here) or `pin` (a concrete,
executable recipe worth protecting). This file pins a *selective* subset of
the `pin`-flagged entries: high-traffic, core-workflow recipes whose contract
isn't already covered by an existing handler test suite.

**A pin is a contract check, not an output-equality check.** Each test names
the skill file + section it protects in its docstring, executes (or
statically parses) the documented call shape, and asserts the invariant the
skill claims — no error, the expected keys/markers/values present. When a
future skill edit or runtime change breaks the recipe, the test reddens with
a pointer straight back to the skill section that made the claim.

Read-path / no-store examples run directly against real handler code
(no DB). Write-path examples run against the shared ``store``/``hub``
fixtures (the ephemeral Postgres test DB wired by ``tests/conftest.py``) —
never the session MCP, never prod, matching the slice-3 write-path rule.

Many `pin`-flagged entries from the sweep were investigated and found to
already have dedicated coverage elsewhere (job retry: ``test_job_retry.py``;
`uncited=` search: ``test_uncited_search.py``; material canonical-unit
rejection: ``test_material.py``; todo `view='raw'` meta dump:
``test_todo_views.py``; quest logbook entries: ``test_quest.py`` /
``test_quest_gaps.py``; toon/youtube/random contracts: their own dedicated
test files) — those are intentionally *not* duplicated here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from precis.dispatch import Hub
from precis.handlers.component import ComponentHandler
from precis.mcpd.calls import extract
from precis_se import printgroup as se_printgroup
from precis_se.handler import SeHandler
from precis_se.host import host_of
from tests._skill_roots import skill_path
from tests.test_se_print_intent import _3mf_objects, handler, register_se_simp
from tests.test_se_print_manufacture import _cut_bore


def _mint_slug(hub: Hub, series: str, size: str) -> str:
    """Mint one fastener and return its slug, read from the ``get`` call the
    response ends with (the first line is prose, not a bare slug)."""
    resp = ComponentHandler(hub=hub).put(series=series, size=size)
    assert "skipped" not in resp.body, f"incomplete mint: {resp.body}"
    gets = [
        params
        for _, tool, path, params in extract(resp.body)
        if tool == "get" and path == "component/get"
    ]
    assert gets, f"could not find the minted slug in: {resp.body}"
    return str(gets[-1]["id"])


# fixtures re-exported for pytest (test_se_print_manufacture.py's pattern)
__all__ = ["handler", "register_se_simp"]


def _skill_text(slug: str) -> str:
    path = skill_path(slug)
    assert path.exists(), f"missing skill file: {path}"
    return path.read_text(encoding="utf-8")


# ── precis-gripe-help.md — "File a bug I just noticed" (batch-ac: pin) ────


# ── precis-finding-help.md — "Register a finding..." (batch-ac: pin) ──────


# ── precis-todo-tree-help.md — prio=N / PRIO: alias (batch-ah: pin) ───────


# ── precis-relations.md — "Which relation should I use?" (batch-af: pin) ──


# ── precis-edit-help.md — ambiguous / not-found find= errors (batch-ab) ───


# ── precis-recurring-help.md — "Schedule format" every: clamp (batch-af) ──


# ── precis-cite-paper-help.md — the citation-router table (batch-ab) ──────


# ── precis-se-print-help.md — §1b / §2d / §2e (gr450093 slug-free rewrite) ─
#
# The rewrite that made these sections slug-free (skills must never name a
# live prod design) also made them self-contained, valid-python-literal
# ``ops=[...]`` snippets — this pin runs each one verbatim, straight out of
# the shipped skill text, rather than re-deriving a paraphrase of it that
# could quietly drift from what the doc actually shows.


def _skill_section(slug: str, heading: str) -> str:
    """The skill's markdown between ``## <heading>`` and the next ``## ``
    heading (or EOF)."""
    text = _skill_text(slug)
    pattern = re.compile(
        rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL
    )
    m = pattern.search(text)
    assert m is not None, f"missing '## {heading}' section in {slug}.md"
    return m.group(1)


def _extract_ops_lists(section: str) -> list[list[dict[str, Any]]]:
    """Every non-empty ``"ops"`` payload in a skill section's calls, in
    order — read with :func:`precis.mcpd.calls.extract`, so each is the
    JSON list the skill shows."""
    out: list[list[dict[str, Any]]] = [
        params["ops"]
        for _, _, _, params in extract(section)
        if isinstance(params.get("ops"), list) and params["ops"]
    ]
    assert out, "no ops payload found in section"
    return out


def test_print_help_1b_simp_realize_enqueues_and_reads_unrealized(
    handler: SeHandler, register_se_simp: Any
) -> None:
    """Pins ``precis-se-print-help.md`` ## 1b — ``realize(strategy='simp')``:
    the op only validates and enqueues an ``se_simp`` job (never solves
    inline), so the response carries a job handle and the block still reads
    ``unrealized`` in ``view='print'`` until the job lands."""
    (ops,) = _extract_ops_lists(
        _skill_section(
            "precis-se-print-help",
            "1b — `realize(strategy='simp')`: solve the material instead of seeding it",
        )
    )
    resp = handler.put(id="skillpin-1b", text=json.dumps({"ops": ops}))
    assert "se_simp" in resp.body and "enqueued" in resp.body
    body = handler.get(id="skillpin-1b", view="print", args={"block": "fork"}).body
    assert "unrealized" in body


def test_print_help_2d_model_group_renders_two_members_and_exports_two_objects(
    handler: SeHandler, hub: Hub, tmp_path: Path
) -> None:
    """Pins ``precis-se-print-help.md`` ## 2d — print groups:
    ``intent='model'``: the sketched ``assy`` ⊃ ``clamp``/``bolt`` group
    (``rail`` stays outside it) renders a print-group section naming both
    members and exports one 3MF with exactly 2 objects."""
    screw_slug = _mint_slug(hub, "iso-10642", "M4x12")
    (ops,) = _extract_ops_lists(
        _skill_section(
            "precis-se-print-help",
            "2d — print groups: `intent='model'` on an ancestor block",
        )
    )
    for op in ops:
        if op.get("op") == "set_binding" and op.get("kind") == "component":
            op["design"] = screw_slug
    handler.put(id="skillpin-2d", text=json.dumps({"ops": ops}))
    handler.edit(
        id="skillpin-2d", ops=[{"op": "realize", "block": "clamp", "mode": "fdm/asa"}]
    )
    ref = host_of(handler.store).designs.find("skillpin-2d")
    assert ref is not None
    tree = host_of(handler.store).designs.load(ref.id)
    report = se_printgroup.report_for(tree, "assy", cad_store_reader=handler.store)
    assert report is not None and report.intent == "model"
    assert {m.block for m in report.members} == {"bolt", "clamp"}

    body = handler.get(id="skillpin-2d", view="print", args={"block": "assy"}).body
    assert "print group" in body and "intent model" in body

    handler.edit(
        id="skillpin-2d",
        ops=[{"op": "set_build_frame", "block": "assy", "down": [0, 0, -1]}],
    )
    out = tmp_path / "assy.3mf"
    resp = handler.get(
        id="skillpin-2d",
        view="print",
        args={"block": "assy", "fmt": "3mf", "path": str(out)},
    )
    assert out.exists() and "2 object(s)" in resp.body
    objects = _3mf_objects(out)
    assert set(objects) == {"bolt", "clamp"}


def test_print_help_2e_manufacture_group_exports_two_objects(
    handler: SeHandler, tmp_path: Path
) -> None:
    """Pins ``precis-se-print-help.md`` ## 2e — print groups:
    ``intent='manufacture'``: the sketched pin-in-knuckle hinge, once each
    member is realized and fused (``realize(strategy='manufacture')``),
    exports one 3MF with exactly 2 objects."""
    slug = "skillpin-2e"
    ops_lists = _extract_ops_lists(
        _skill_section(
            "precis-se-print-help",
            "2e — print groups: `intent='manufacture'` — the real part, print-in-place",
        )
    )
    assert len(ops_lists) == 4  # tree+intent, realize(knuckle), realize(pin), fuse
    handler.put(id=slug, text=json.dumps({"ops": ops_lists[0]}))
    handler.edit(id=slug, ops=ops_lists[1])
    handler.edit(id=slug, ops=ops_lists[2])
    _cut_bore(handler, slug)
    resp = handler.edit(id=slug, ops=ops_lists[3])
    assert "se_manufacture" in resp.body and "fused" in resp.body

    out = tmp_path / "hinge.3mf"
    handler.get(
        id=slug,
        view="print",
        args={"block": "hinge", "fmt": "3mf", "path": str(out)},
    )
    assert out.exists()
    objects = _3mf_objects(out)
    assert len(objects) == 2
