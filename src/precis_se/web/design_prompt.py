"""The design tree a chat prompt describes and the model that answers it."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from precis_se import persist as se_persist
from precis_se.host import host_of
from precis_se.ops import SeTree, effective_ports
from precis_se.tree_views import (
    _binding_line,
    _render_ports,
    _render_topology,
    _render_tree,
)

#: ``prompt -> reply text``. The default is the router at ``Tier.BIG``
#: (:func:`router_call`); tests inject a stub and never reach the router.
ModelCall = Callable[[str], str]


def load_design_tree(store: Any, ref: Any) -> SeTree:
    tree = host_of(store).designs.load(ref.id)
    tree.own_slug = str(ref.slug)
    tree.foreign = se_persist.foreign_resolver(store)
    return tree


def _se_identity_lines(tree: SeTree) -> str:
    """uid + realization per block — what ``view='tree'`` leaves out and a
    turn needs (a clicked handle is a uid; a realize decision reads the
    binding)."""
    rows = []
    for name in sorted(tree.blocks):
        node = tree.blocks[name]
        uid = f"#{node.uid}" if node.uid is not None else "(unsaved)"
        ports = ", ".join(sorted(effective_ports(tree, node))) or "—"
        rows.append(f"  {uid} {name}: ports {ports}; {_binding_line(tree, node)}")
    return "\n".join(rows) if rows else "  (none)"


def _se_connect_lines(tree: SeTree) -> str:
    rows = []
    for c in tree.connects:
        extra = []
        if c.joint:
            extra.append(f"joint={json.dumps(c.joint)}")
        if c.kind:
            extra.append(f"kind={c.kind}")
        if c.objectives:
            extra.append(f"objectives={json.dumps(c.objectives)}")
        tail = f"  ({'; '.join(extra)})" if extra else ""
        rows.append(f"  {c.a_block}.{c.a_port} — {c.b_block}.{c.b_port}{tail}")
    return "\n".join(rows) if rows else "  (none)"


def design_digest(store: Any, ref: Any) -> str:
    tree = load_design_tree(store, ref)
    description = str((ref.meta or {}).get("description") or "").strip()
    parts = [
        _render_tree(tree, ref.title or str(ref.slug), description),
        "## blocks (uid · ports · realization)\n" + _se_identity_lines(tree),
        "## connects\n" + _se_connect_lines(tree),
        _render_ports(tree),
        _render_topology(tree),
    ]
    if tree.measures:
        parts.append(
            "## measures\n" + "\n".join(f"  {m.block}.{m.name}" for m in tree.measures)
        )
    if tree.notes:
        parts.append(
            "## notes\n"
            + "\n".join(f"  {n.name} [{n.kind}] {n.body}" for n in tree.notes)
        )
    return "\n\n".join(parts)


def router_call(store: Any, ref_id: int) -> ModelCall:
    """The default ``model_call``: one tool-less ``Tier.BIG`` route, spend
    attributed to the design. Raises on a transport error."""

    def call(prompt: str) -> str:
        res = host_of(store).models.ask(
            tier="big",
            source="design-chat",
            ref_id=ref_id,
            prompt=prompt,
            tools_needed=False,
            mcp_config=None,
            disallowed_tools=("WebFetch", "WebSearch"),
            timeout_s=120.0,
        )
        if res.error:
            raise RuntimeError(res.error)
        return res.text or ""

    return call
