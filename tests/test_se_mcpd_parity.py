"""The call-form wrapper stays in step with the se handler (no database).

Every verb the handler supports is an action of ``precis_se.mcpd.Se``, and
every argument the handler takes (its parameters, its ``ARGS`` keys,
``extent`` on get) is a documented parameter of that action or sits in the
module's ``EXCLUDED`` with a reason that is also a line of
``tests/data/mcpd_wrapper_exclusions.se.txt``.

precis-mcp's own ``tests/test_mcpd_wrapper_parity.py`` walks only the
wrappers it ships, so since the split nothing there sees this one. The
comparison is precis-mcp's public check for a kind package,
``precis.testing.mcpd_wrapper``; its docstring lists what it covers.
"""

from __future__ import annotations

import ast
import inspect
from importlib.metadata import entry_points
from pathlib import Path

from precis.testing.mcpd_wrapper import assert_wrapper_parity
from precis_se import mcpd as wrapper
from precis_se.handler import SeHandler

KIND = "se"
EXCLUSIONS_FILE = Path(__file__).parent / "data" / "mcpd_wrapper_exclusions.se.txt"


def test_the_wrapper_is_in_step_with_the_handler() -> None:
    assert_wrapper_parity(KIND, wrapper.Se, SeHandler, exclusions_file=EXCLUSIONS_FILE)


def test_the_installed_handler_of_the_kind_is_the_one_compared() -> None:
    """The check above names ``SeHandler`` itself. This one holds that the
    handler precis-mcp finds for the kind is that class, and that the
    comparison passes when the check looks the handler up on its own."""
    found = [e.load() for e in entry_points(group="precis.handlers") if e.name == KIND]
    assert found == [SeHandler]
    assert_wrapper_parity(KIND, wrapper.Se, exclusions_file=EXCLUSIONS_FILE)


def test_the_wrapper_does_not_import_the_handler() -> None:
    """The public check refuses imports of precis-mcp's handlers, store,
    runtime and dispatcher. The handler of this package is one more: nothing
    of it is imported when an assistant lists its tools."""
    forbidden = "precis_se.handler"
    bad = []
    for node in ast.walk(ast.parse(inspect.getsource(wrapper))):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            parts = (["precis_se"] if node.level else []) + (
                [node.module] if node.module else []
            )
            base = ".".join(parts)
            modules = [base, *(f"{base}.{alias.name}" for alias in node.names)]
        else:
            continue
        bad += [m for m in modules if m == forbidden or m.startswith(forbidden + ".")]
    assert not bad, f"src/precis_se/mcpd.py imports {bad}"
