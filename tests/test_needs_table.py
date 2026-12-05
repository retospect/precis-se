"""The table of the marks ``kernel`` and ``host`` (``tests/needs.json``).

That a test runs no more than its marks say is held by measuring
(``--needs-check``, which ``scripts/ci test`` passes). This file holds what
can be read without running anything.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._needs_table import (
    TABLE,
    defined_in,
    file_and_name,
    marks_of,
    merged,
    needs_of,
)

REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("modules", "needs"),
    [
        ([], set()),
        (["precis.errors", "precis.utils.units", "precis.blocktree.types"], set()),
        (["precis.cad.graph", "precis.utils.units"], {"kernel"}),
        (["hexfold.catalogue"], {"kernel"}),
        (["precis_geom.assembly"], {"kernel"}),
        (["precis.workers._mint"], {"host"}),
        (["precis.utils.llm.router"], {"host"}),
        (["precis_web.app", "precis.structure.atoms"], {"host", "kernel"}),
        # The store sets no mark: its database is the mark db, by fixture.
        (["precis.store.refs"], set()),
        # A module of precis-mcp that no list names is of the service.
        (["precis.something_new"], {"host"}),
    ],
)
def test_a_module_says_what_a_test_needs(modules: list[str], needs: set[str]) -> None:
    assert needs_of(modules) == needs


def test_a_test_is_named_without_its_parameters() -> None:
    assert file_and_name("tests/test_x.py::TestA::test_b[case-1]") == (
        "tests/test_x.py",
        "TestA::test_b",
    )
    table = {"tests/test_x.py": {"kernel": ["TestA::test_b"], "host": ["test_c"]}}
    assert marks_of("tests/test_x.py::TestA::test_b[case-1]", table) == {"kernel"}
    assert marks_of("tests/test_x.py::test_c", table) == {"host"}
    assert marks_of("tests/test_y.py::test_c", table) == set()


def test_a_measurement_adds_marks_and_takes_none_away() -> None:
    """A report of the cases without a database says nothing of the case
    with one: the mark that case needs stays."""
    old = {"tests/test_x.py": {"host": ["test_b"], "kernel": ["test_c"]}}
    measured = {
        "tests/test_x.py::test_b[documents]": {"kernel"},
        "tests/test_x.py::test_c": set(),
        "tests/test_y.py::test_d": {"host", "kernel"},
        "tests/test_y.py::test_e": set(),
    }
    assert merged(old, measured) == {
        "tests/test_x.py": {"host": {"test_b"}, "kernel": {"test_b", "test_c"}},
        "tests/test_y.py": {"host": {"test_d"}, "kernel": {"test_d"}},
    }
    assert merged({}, {}) == {}


def test_the_table_names_tests_that_exist() -> None:
    table = json.loads(TABLE.read_text(encoding="utf-8"))
    gone = sorted(
        f"{file}::{name}"
        for file, by_need in table.items()
        for names in by_need.values()
        for name in set(names)
        - (defined_in(REPO / file) if (REPO / file).exists() else set())
    )
    assert gone == [], "run scripts/test-needs --prune"


def test_the_table_is_written_in_one_form() -> None:
    text = TABLE.read_text(encoding="utf-8")
    table = json.loads(text)
    assert all(set(by_need) <= {"kernel", "host"} for by_need in table.values())
    written = {
        file: {need: sorted(set(names)) for need, names in sorted(by_need.items())}
        for file, by_need in sorted(table.items())
    }
    assert text == json.dumps(written, indent=1) + "\n"
