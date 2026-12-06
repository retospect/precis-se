"""Which module of precis-mcp is a kernel, which a small library, and the
table of the marks that follows from it (``tests/needs.json``).

No import of pytest or of precis-mcp: ``scripts/test-needs`` reads this
with any Python. ``tests/_needs.py`` says what the marks mean and measures.
"""

from __future__ import annotations

import ast
from pathlib import Path

#: The computing libraries: geometry, structures, solvers. All are modules
#: of precis-mcp but ``hexfold``, a distribution of its own from 0.3.6 on.
KERNEL = (
    "hexfold",
    "precis.cad",
    "precis.sheet",
    "precis.structsolve",
    "precis.structure",
    "precis.viz3d",
    "precis_bio",
    "precis_chain",
    "precis_chem",
    "precis_dft",
    "precis_diag",
    "precis_estimate",
    "precis_flow",
    "precis_geom",
    "precis_pathway",
    "precis_surface",
)

#: The small libraries: errors, units, tables, the interfaces the package
#: implements. A test that runs these and nothing else needs nothing.
LIBRARY = (
    "precis._result_budget",
    "precis.blocktree",
    "precis.component_series",
    "precis.design",
    "precis.enclosure_screws",
    "precis.errors",
    "precis.finding_id",
    "precis.fit_classes",
    "precis.format",
    "precis.hints",
    "precis.mcpd.verbcall",  # the text of a call in a hint; no service
    "precis.protocol",
    "precis.serve_ledger",
    "precis.testing",
    "precis.thread_forming",
    "precis.tool_ledger",
    "precis.utils",
)

#: Under a library, and of the service all the same.
NOT_LIBRARY = ("precis.utils.llm",)

#: The store. It sets no mark here: a test that needs its database carries
#: ``db``, which the fixtures of the test say and not the measurement. What
#: the store calls in other modules is not in the measurement at all.
STORE = ("precis.store",)

#: The table of the marks, beside this file.
TABLE = Path(__file__).with_name("needs.json")


def _under(module: str, prefixes: tuple[str, ...]) -> bool:
    return any(module == p or module.startswith(p + ".") for p in prefixes)


def needs_of(modules: list[str]) -> set[str]:
    """``kernel`` and ``host``, as the modules a test ran say."""
    needs = set()
    for module in modules:
        if _under(module, KERNEL):
            needs.add("kernel")
        elif _under(module, NOT_LIBRARY) or not _under(module, LIBRARY + STORE):
            needs.add("host")
    return needs


def file_and_name(nodeid: str) -> tuple[str, str]:
    """``("tests/test_x.py", "TestA::test_b")``: the file and the test in
    it, without the parameters of one case."""
    file, _, name = nodeid.partition("::")
    return file, name.split("[")[0]


def marks_of(nodeid: str, table: dict[str, dict[str, list[str]]]) -> set[str]:
    file, name = file_and_name(nodeid)
    return {need for need, names in table.get(file, {}).items() if name in names}


def merged(
    old: dict[str, dict[str, list[str]]], measured: dict[str, set[str]]
) -> dict[str, dict[str, set[str]]]:
    """The table ``old`` with what a measurement shows added. ``measured``
    is test, with the parameters of the case, to the needs it showed.

    A mark is added and never taken away. The table keeps a mark per test,
    a report has an entry per case, and a run that left cases out (the
    ones with a database, say) says nothing of what those need."""
    table: dict[str, dict[str, set[str]]] = {}
    for file, by_need in old.items():
        for need, names in by_need.items():
            table.setdefault(file, {}).setdefault(need, set()).update(names)
    for nodeid, needs in measured.items():
        file, name = file_and_name(nodeid)
        for need in needs:
            table.setdefault(file, {}).setdefault(need, set()).add(name)
    return table


def defined_in(path: Path) -> set[str]:
    """The tests a file defines, named as the table names them, found by
    reading the file."""
    found: set[str] = set()

    def walk(body: list[ast.stmt], classes: tuple[str, ...]) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("test"):
                    found.add("::".join((*classes, node.name)))
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                walk(node.body, (*classes, node.name))

    walk(ast.parse(path.read_text(encoding="utf-8")).body, ())
    return found
