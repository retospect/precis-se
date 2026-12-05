"""The call-form wrapper stays in step with the se handler (no database).

Every verb the handler supports is an action of ``precis_se.mcpd.Se``, and
every argument the handler takes (its parameters, its ``ARGS`` keys,
``extent`` on get) is a documented parameter of that action or sits in the
module's ``EXCLUDED`` with a reason that is also a line of
``tests/data/mcpd_wrapper_exclusions.se.txt``.

This is the se part of precis-mcp's ``tests/test_mcpd_wrapper_parity.py``.
That test walks the built-in wrappers only (``precis.mcpd.kinds.KINDS``), so
since the split nothing there sees this wrapper. The comparison itself is
precis-mcp's: ``precis.mcpd._inventory``, which its wrapper generator uses
too.
"""

from __future__ import annotations

import ast
import inspect
import typing
from pathlib import Path
from typing import Any, Literal, get_args, get_origin

import pytest
from mcp_dispatch import Plugin
from mcp_dispatch.registry import Action, Package, Registry

from precis.mcpd import _inventory as inventory
from precis.mcpd.kinds._forward import ARGS_PREFIX
from precis_se import mcpd as wrapper
from precis_se.handler import SeHandler

KIND = "se"
EXCLUSIONS_FILE = Path(__file__).parent / "data" / "mcpd_wrapper_exclusions.se.txt"
MIN_REASON = 20
SKELETON_MARK = "TODO(mcpd)"
FORBIDDEN_IMPORTS = (
    "precis.handlers",
    "precis.store",
    "precis.runtime",
    "precis.dispatch",
    "precis_se.handler",
)

VERBS = tuple(inventory.supported_verbs(SeHandler))


def _package() -> Package:
    """The wrapper as the library reflects it: its actions and its search."""
    return Registry(builtin_skills=False).register(KIND, wrapper.Se)


PACKAGE = _package()


def _action(verb: str) -> Action | None:
    return PACKAGE.search if verb == "search" else PACKAGE.actions.get(verb)


def _literal_values(hint: Any) -> set[Any] | None:
    """The values of a ``Literal`` hint (also inside ``| None``), else None."""
    if get_origin(hint) is Literal:
        return set(get_args(hint))
    found: set[Any] = set()
    for member in get_args(hint):
        values = _literal_values(member)
        if values is not None:
            found |= values
    return found or None


def test_the_wrapper_is_a_plugin_of_the_se_kind() -> None:
    assert issubclass(wrapper.Se, Plugin)
    assert wrapper.KIND == KIND
    assert inventory.handler_kinds().get(KIND) is SeHandler


def test_wrapper_verbs_are_the_handlers_verbs() -> None:
    have = {
        name
        for name, action in PACKAGE.actions.items()
        if action.fn.__module__ == wrapper.__name__
    }
    have |= {"search"} if PACKAGE.search else set()
    want = set(VERBS)
    assert have == want, (
        f"the handler supports {sorted(want)} and the wrapper has actions "
        f"{sorted(have)}. Missing: {sorted(want - have)}; extra: "
        f"{sorted(have - want)}."
    )


@pytest.mark.parametrize("verb", VERBS)
def test_every_handler_argument_is_exposed_or_excluded(verb: str) -> None:
    action = _action(verb)
    assert action is not None, f"the wrapper has no action for verb {verb!r}"
    needed = inventory.argument_set(SeHandler, verb)
    renames = dict(wrapper.RENAMES.get(verb, {}))
    for name, target in renames.items():
        if target.startswith(ARGS_PREFIX):
            key = target.removeprefix(ARGS_PREFIX)
            assert target in needed and needed[target].source == "args", (
                f"se/{verb}: RENAMES sends {name!r} to {target!r}, but `{key}` "
                "is not a key of the handler's ARGS that collides with a core "
                "parameter of this verb"
            )
    found = inventory.argument_differences(
        SeHandler,
        verb,
        [p.name for p in action.params],
        list(action.doc.args),
        renames,
        wrapper.EXCLUDED.get(verb, {}),
    )
    assert not found, (
        "wrapper out of step with the handler:\n  "
        + "\n  ".join(found)
        + "\nFix the parameters, the `Args:` entries, or EXCLUDED of "
        "src/precis_se/mcpd.py (an exclusion also needs its line in "
        "tests/data/mcpd_wrapper_exclusions.se.txt)."
    )


def _snapshot() -> set[tuple[str, str, str, str]]:
    found = set()
    for line in EXCLUSIONS_FILE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split(None, 3)
        assert len(parts) == 4, f"a line is `kind verb argument reason`; got {line!r}"
        found.add((parts[0], parts[1], parts[2], parts[3].strip()))
    return found


def test_exclusions_name_real_arguments_with_a_reason() -> None:
    for verb, entries in wrapper.EXCLUDED.items():
        needed = inventory.argument_set(SeHandler, verb)
        for argument, reason in entries.items():
            assert argument in needed, (
                f"se/{verb}: EXCLUDED names {argument!r}, which the handler "
                f"does not take (it takes {sorted(needed)})"
            )
            assert len(reason.strip()) >= MIN_REASON, (
                f"se/{verb}: the exclusion of {argument!r} needs a reason of "
                f"at least {MIN_REASON} characters"
            )


def test_exclusions_match_the_reviewed_snapshot() -> None:
    declared = {
        (KIND, verb, argument, reason)
        for verb, entries in wrapper.EXCLUDED.items()
        for argument, reason in entries.items()
    }
    snapshot = _snapshot()
    added = sorted(declared - snapshot)
    stale = sorted(snapshot - declared)
    assert not added and not stale, (
        f"EXCLUDED in src/precis_se/mcpd.py and {EXCLUSIONS_FILE.name} differ. "
        f"In the module but not in the file (add a line `kind verb argument "
        f"reason`): {added}. In the file but not in the module (stale, delete "
        f"it): {stale}."
    )


@pytest.mark.parametrize("verb", VERBS)
def test_mode_and_view_literals_cover_the_spec(verb: str) -> None:
    action = _action(verb)
    assert action is not None
    names = {p.name for p in action.params}
    hints = typing.get_type_hints(action.fn, include_extras=True)
    facts = inventory.kind_spec_facts(SeHandler)

    if "mode" in names and verb in ("put", "edit"):
        spec_modes = set(facts.modes if verb == "put" else facts.edit_modes)
        literal = _literal_values(hints["mode"])
        if spec_modes:
            assert literal is not None and spec_modes <= literal, (
                f"se/{verb}: `mode` must be a Literal covering the handler's "
                f"modes {sorted(spec_modes)}; got "
                f"{sorted(literal) if literal else 'no Literal'}."
            )
        else:
            assert literal is None, (
                f"se/{verb}: the handler declares no modes, so `mode` is a "
                "plain `str | None` here, not a Literal."
            )

    if "view" in names:
        literal = _literal_values(hints["view"])
        if literal is None:
            return
        known = set(facts.views) | set(facts.accepted_views)
        if verb == "get":
            assert known <= literal, (
                f"se/get: `view` is a Literal that lacks "
                f"{sorted(known - literal)}, which the handler accepts."
            )
        else:
            assert not known or literal <= known, (
                f"se/{verb}: `view` has values {sorted(literal - known)} that "
                f"the handler's views {sorted(known)} do not include."
            )


def test_the_wrapper_does_not_import_the_handler() -> None:
    """A wrapper only forwards the call: nothing of the handlers, the store
    or the runtime is imported when an assistant lists its tools."""
    tree = ast.parse(inspect.getsource(wrapper))
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            modules = [node.module or ""]
        elif isinstance(node, ast.ImportFrom):
            modules = ["precis_se." + (node.module or "")]
        else:
            continue
        bad += [
            m
            for m in modules
            if any(m == f or m.startswith(f + ".") for f in FORBIDDEN_IMPORTS)
        ]
    assert not bad, f"src/precis_se/mcpd.py imports {bad}"


def test_no_skeleton_text_is_left() -> None:
    left = [
        n
        for n, line in enumerate(inspect.getsource(wrapper).splitlines(), 1)
        if SKELETON_MARK in line
    ]
    assert not left, (
        f"src/precis_se/mcpd.py still has {SKELETON_MARK} on lines {left}: an "
        "assistant reads that text as help."
    )
