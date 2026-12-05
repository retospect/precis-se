"""The package asks its host and does not reach into the store behind it.

``precis_se.host`` names what the package needs from outside. Under
precis-mcp the handle the package is given is a precis-mcp store, and
``precis_se.host_precis`` is the one module that knows what a store can do.
These tests read the source of the package and hold four lines:

1. An attribute of a store is read in the adapter, in the SQL store of
   designs, and in the few places pinned in :data:`REACHES`.
2. No operation of a store is named anywhere else, whatever the variable
   that holds the store is called.
3. SQL is run in the modules of :data:`SQL_MODULES`.
4. The handle is still handed to the functions of precis-mcp counted in
   :data:`HANDED_ON`. That table is the rest of the way to a package that
   runs without precis-mcp: each row is a function that takes a store and
   has no operation in ``precis_se.host`` yet.
5. What goes around the handle is counted in :data:`AROUND`: the hub of
   precis-mcp, the model router and the embedder. ``precis_se.host`` names
   the two needs behind them (``Jobs``, ``Models``); no host is asked for
   them yet.

Each table is exact. A new use fails the test; so does a pin that nothing
needs any more, so the tables stay the truth.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import precis_se
from precis_se import host_precis

SRC = Path(precis_se.__file__).resolve().parent

#: The adapter: everything a store can do is named here and nowhere else.
ADAPTER = "host_precis.py"

#: Where an attribute of a store is read besides the adapter, and why.
REACHES: dict[str, dict[str, str]] = {
    "persist.py": {
        "tx": "the SQL store of designs opens its own unit of work",
        "pool": "the SQL store of designs reads on a connection of the pool",
        "chunks": "a save writes the search text of the design with its rows",
    },
    "completion.py": {
        "pool": "the completion snapshot is one statement of the SQL store",
    },
    "scratch_import.py": {
        "connect": "a command-line entry opens the store it works on",
        "close": "and closes it",
    },
}

#: Where a statement is run, and why there.
SQL_MODULES: dict[str, str] = {
    "persist.py": "the SQL store of designs",
    "completion.py": "the completion snapshot of the SQL store of designs",
    "atomic/catalogue.py": "the package's own table se_hexfold_catalogue",
    ADAPTER: "statements on tables of precis-mcp, each behind a named operation",
}

#: Functions of precis-mcp that are given the handle, and how many calls
#: give it. They are not operations of ``precis_se.host``: a host other
#: than precis-mcp cannot serve them yet.
HANDED_ON: dict[str, int] = {
    # the history of a design: revisions, branches, checkpoints
    "precis.design.history.copy_core_rows": 1,
    "precis.design.history.current_revision": 1,
    "precis.design.history.get_branch": 2,
    "precis.design.history.list_branches": 1,
    "precis.design.history.list_checkpoints": 2,
    "precis.design.history.list_revisions": 7,
    "precis.design.history.load_checkpoint": 3,
    "precis.design.history.mint_envelope_revision": 1,
    "precis.design.history.record_branch": 2,
    "precis.design.history.record_revision": 1,
    "precis.design.history.revision": 1,
    "precis.design.history.revision_log": 1,
    "precis.design.history.save_checkpoint": 2,
    # scenarios and states of a design
    "precis.design.scenarios.design_scenario": 1,
    "precis.design.scenarios.get_scenario": 2,
    "precis.design.scenarios.list_scenarios": 2,
    "precis.design.scenarios.set_design_scenario": 2,
    "precis.design.states.current_state": 1,
    "precis.design.states.design_states": 2,
    "precis.design.states.set_current_state": 1,
    "precis.design.states.set_state_pose": 1,
    "precis.design.states.set_states": 1,
    "precis.design.states.set_transitions": 1,
    "precis.design.states.state_carrying_uids": 2,
    "precis.design.states.states_for": 8,
    "precis.design.states.transitions_for": 7,
    "precis.design.uids.mint_uids": 1,
    # finding a record by what a caller wrote
    "precis.cad_resolve.design_resolver": 5,
    "precis.handlers._slug_ref_shared.resolve_live_slug_ref": 8,
    "precis.utils.slug_ref.resolve_live_slug_ref": 3,
    # links, tags and placement of a record
    "precis.handlers._links_render.render_links_view": 1,
    "precis.handlers._placement.place_ref": 1,
    "precis.utils.link_tag_ops.apply_link_ops": 1,
    "precis.utils.link_tag_ops.apply_tag_ops": 1,
    # jobs
    "precis.workers._mint.mint_background_job": 1,
    "precis.workers.executors._common.yield_claim": 1,
    # the rest
    "hexfold.catalogue.resolve_edge": 1,
    "precis.dispatch.Hub": 3,
    "precis.file_links.mint": 1,
    "precis.handlers._python_ws.WorkspaceRoots": 1,
    "precis.secrets.get_secret": 1,
    "precis.utils.eye_render._ordered_body": 1,
    "precis.utils.eye_render._rings": 1,
    "precis_web.relax_provenance.bound_structures": 1,
    "precis_web.relax_provenance.structure_relax": 1,
}


#: What the package reaches around its handle, and in which module how
#: often.
AROUND: dict[str, dict[str, int]] = {
    # hub.sibling("job").put(...): the handler queues its three job types
    "a job is queued through the hub": {"handler.py": 3},
    # precis.utils.llm.router.route(LlmRequest(...))
    "a language model is asked": {
        "atomic/propose.py": 1,
        "web/design_turn.py": 1,
        "web/routes/blocktree_view.py": 1,
    },
    # embed_query(self.embedder, q): the three searches of the handler,
    # and the line that takes the embedder from the hub (read and kept)
    "the embedder of the hub is read": {"handler.py": 5},
    # any other use of the hub: the handler is made with it and hands it
    # to the literature view, which searches the paper kind; the design
    # chat and the pages run se calls through it
    "the hub is named": {
        "atomic/render.py": 1,
        "handler.py": 9,
        "web/design_turn.py": 13,
        "web/routes/blocktree_view.py": 4,
    },
}


def _modules() -> Iterator[tuple[str, ast.Module]]:
    for path in sorted(SRC.rglob("*.py")):
        yield path.relative_to(SRC).as_posix(), ast.parse(path.read_text())


def _last_name(node: ast.AST) -> str:
    """``store`` of ``store``, of ``self.store`` and of ``rt._store``."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _is_store(node: ast.AST) -> bool:
    """Whether the expression is, by its name, a store: ``store``,
    ``self._store``, ``job_store``, the class ``Store``."""
    return _last_name(node).lower().endswith("store")


def _outside(origin: str) -> bool:
    """Whether a dotted name is of precis-mcp: one of its packages, which
    are ``hexfold`` and everything called ``precis…`` but this package."""
    top = origin.split(".")[0]
    return top == "hexfold" or (top.startswith("precis") and top != "precis_se")


def test_an_attribute_of_a_store_is_read_where_it_is_pinned() -> None:
    found: dict[str, set[str]] = {}
    for rel, tree in _modules():
        if rel == ADAPTER:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and _is_store(node.value):
                found.setdefault(rel, set()).add(node.attr)
    assert found == {rel: set(pins) for rel, pins in REACHES.items()}


def test_no_operation_of_a_store_is_named_outside_the_adapter() -> None:
    """The first test knows a store by the name of its variable. This one
    knows the operations by their names, whatever holds the store. An
    operation of the host that has the name of the store operation behind
    it (``cad.put_field``) is left out: the two cannot be told apart."""
    tables = [need._OPS for need in host_precis.NEEDS.values()]
    of_the_host = {operation for table in tables for operation in table}
    of_a_store = {
        target.split(".")[-1]
        for table in tables
        for target in table.values()
        if target not in ("pool", "tx")
    } - of_the_host
    assert {"get_ref", "insert_ref", "structure_load", "search_chunks"} <= of_a_store

    named = {
        (rel, node.attr)
        for rel, tree in _modules()
        if rel != ADAPTER
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in of_a_store
    }
    assert named == set()


def test_sql_is_run_in_the_modules_that_are_stores() -> None:
    running = {
        rel
        for rel, tree in _modules()
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("execute", "executemany", "cursor")
    }
    assert running == set(SQL_MODULES)


def test_the_handle_is_handed_to_the_functions_that_are_counted() -> None:
    found: Counter[str] = Counter()
    for _rel, tree in _modules():
        imported: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    imported[alias.asname or alias.name] = f"{node.module}.{alias.name}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imported[alias.asname or alias.name.split(".")[0]] = alias.name
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            given = [*node.args, *(keyword.value for keyword in node.keywords)]
            if not any(_is_store(value) for value in given):
                continue
            attributes: list[str] = []
            callee = node.func
            while isinstance(callee, ast.Attribute):
                attributes.append(callee.attr)
                callee = callee.value
            origin = imported.get(callee.id) if isinstance(callee, ast.Name) else None
            if origin is not None and _outside(origin):
                found[".".join([origin, *reversed(attributes)])] += 1
    assert dict(found) == HANDED_ON


def test_what_goes_around_the_handle_is_counted() -> None:
    found: dict[str, Counter[str]] = {reach: Counter() for reach in AROUND}
    for rel, tree in _modules():
        routers = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module == "precis.utils.llm.router"
            for alias in node.names
            if alias.name == "route"
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                callee = node.func
                if isinstance(callee, ast.Attribute) and callee.attr == "sibling":
                    kind = node.args[0].value if node.args else None  # type: ignore[attr-defined]
                    assert kind == "job", f"{rel}: a kind reached through the hub"
                    found["a job is queued through the hub"][rel] += 1
                if isinstance(callee, ast.Name) and callee.id in routers:
                    found["a language model is asked"][rel] += 1
            if isinstance(node, ast.Attribute) and node.attr == "embedder":
                found["the embedder of the hub is read"][rel] += 1
            if _last_name(node) in ("hub", "_hub") and isinstance(
                node, (ast.Name, ast.Attribute)
            ):
                found["the hub is named"][rel] += 1
    assert {reach: dict(counts) for reach, counts in found.items()} == AROUND
