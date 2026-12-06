"""What each test needs of precis-mcp: the marks, and the measurement they
come from.

A test is marked by what it needs besides this package:

``db``      the test database (set by ``tests/conftest.py`` from the
            fixtures of the test);
``kernel``  code of the computing libraries of precis-mcp, or of hexfold;
``host``    code of the service of precis-mcp besides its store: the hub,
            the handlers of other kinds, jobs, the web app, the MCP
            runtime, the model router. Everything of precis-mcp that is
            neither a kernel, nor one of the small libraries, nor the store.

A test with none of the three needs nothing but the package and the small
libraries. ``kernel`` and ``host`` are read from ``tests/needs.json``, a
table that ``scripts/test-needs`` writes from measurements;
``tests/_needs_table.py`` says which module of precis-mcp is which.

``--needs-report=FILE`` measures: every test runs under ``sys.monitoring``
and FILE gets, per test, the modules of precis-mcp whose code ran while the
test did. ``--needs-check`` measures as well and fails the run when a test
ran code of a kernel or of the service and does not carry the mark. A mark
that a run did not need is no failure: a result may have come from a cache.

What is measured is the body of the test and the setup of the fixtures that
the test tree defines. The fixtures of ``tests/conftest.py`` and of
precis-mcp's pytest plugin are left out: they run around every test (the
resets) or are known by name (the database fixtures set ``db``).

A function is reported once per test: the callback turns its event off, and
the events are turned on again when the next test starts. A fixture of a
wider scope than one test is set up once for several: what its setup ran is
counted for each test that asks for it, parameter by parameter.
Code that the store of precis-mcp calls is the store's and is not counted:
a function of ``precis.store`` is, what runs beneath it is not, whichever
module it is in. A test that needs the store says so with ``db``.

Not counted either, because which test it falls on is chance: code that
runs because a module is imported (the first test to import it), code that
a logging handler runs (an earlier test may have installed it), and code of
another thread than the one that runs the test (an earlier test may have
left it running). A test that was skipped is not in the measurement at all.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests._needs_table import TABLE, marks_of, needs_of

#: The packages a wheel of precis-mcp installs, and hexfold, which was one
#: of them up to precis-mcp 9.0 and is a distribution of its own.
PACKAGES = (
    "asa_bot",
    "asa_slack",
    "hexfold",
    "precis",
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
    "precis_web",
    "precis_ws",
)

#: Where the fixtures are defined that are not measured.
_NOT_MEASURED = ("tests.conftest", "precis.testing", "_pytest", "pytest", "xdist")

_TOOL = 4
_KEY = "needs"
_LOGGING = logging.__file__


class _Meter:
    def __init__(self) -> None:
        self.roots: dict[str, str] = {}
        for package in PACKAGES:
            spec = importlib.util.find_spec(package)
            for place in (spec.submodule_search_locations or ()) if spec else ():
                self.roots[str(Path(place).resolve())] = package
        #: where the store of precis-mcp is: what it calls is its own
        self.store = tuple(
            str(Path(root, "store")) + "/"
            for root, package in self.roots.items()
            if package == "precis"
        )
        self.files: set[str] = set()
        self.depth = 0
        self.thread = threading.get_ident()
        #: (fixture, parameter) -> the modules its setup ran, for the
        #: tests that reuse what it made
        self.of_fixture: dict[tuple[int, int], set[str]] = {}
        self.modules: dict[str, str | None] = {}
        monitoring = sys.monitoring
        monitoring.use_tool_id(_TOOL, "precis-se needs")
        monitoring.register_callback(_TOOL, monitoring.events.PY_START, self._started)

    def _started(self, code: Any, _offset: int) -> Any:
        if self.module(code.co_filename) is None:
            return sys.monitoring.DISABLE
        if threading.get_ident() != self.thread:
            # A thread that an earlier test left running. Left on.
            return None
        frame = sys._getframe(2)  # the caller of the function that starts
        while frame is not None:
            caller = frame.f_code.co_filename
            if (
                caller.startswith(self.store)
                or caller.startswith("<frozen importlib")
                or caller == _LOGGING
            ):
                # Run by the store for itself, by an import (which test
                # imports a module first is chance) or by a logging handler
                # (which an earlier test may have installed). Left on, so a
                # call that the test makes itself is still seen.
                return None
            frame = frame.f_back
        self.files.add(code.co_filename)
        return sys.monitoring.DISABLE

    def module(self, filename: str) -> str | None:
        """``precis.cad.graph`` for a file of precis-mcp, else ``None``."""
        if filename not in self.modules:
            found = None
            path = Path(filename)
            for root, package in self.roots.items():
                if path.is_relative_to(root):
                    inner = path.relative_to(root).with_suffix("").parts
                    found = ".".join((package, *inner)).removesuffix(".__init__")
                    break
            self.modules[filename] = found
        return self.modules[filename]

    def open(self) -> None:
        self.depth += 1
        if self.depth == 1:
            self.thread = threading.get_ident()
            sys.monitoring.set_events(_TOOL, sys.monitoring.events.PY_START)

    def close(self) -> None:
        self.depth -= 1
        if self.depth == 0:
            sys.monitoring.set_events(_TOOL, 0)

    def taken(self) -> set[str]:
        """The modules seen since the last call, and a fresh start."""
        modules = {m for m in map(self.module, self.files) if m is not None}
        self.files = set()
        sys.monitoring.restart_events()
        return modules


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--needs-report",
        metavar="FILE",
        default=None,
        help="measure which modules of precis-mcp each test runs; write JSON to FILE",
    )
    parser.addoption(
        "--needs-check",
        action="store_true",
        help="measure, and fail when a test runs a kernel or the service "
        "of precis-mcp without the mark (tests/needs.json)",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "kernel: the test runs code of the computing libraries (the cad "
        "kernel and precis.structure of precis-mcp, hexfold and the like). Set from "
        "tests/needs.json.",
    )
    config.addinivalue_line(
        "markers",
        "host: the test runs code of the service of precis-mcp besides its "
        "store (hub, handlers of other kinds, jobs, web app, MCP runtime, "
        "model router). Set from tests/needs.json.",
    )
    if config.getoption("--needs-report") or config.getoption("--needs-check"):
        config.pluginmanager.register(_Plugin(config), "precis-se-needs")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    table = json.loads(TABLE.read_text(encoding="utf-8")) if TABLE.exists() else {}
    for item in items:
        for need in sorted(marks_of(item.nodeid, table)):
            item.add_marker(getattr(pytest.mark, need))


class _Plugin:
    def __init__(self, config: pytest.Config) -> None:
        self.config = config
        self.meter = _Meter()
        self.of_test: set[str] = set()
        self.report: dict[str, dict[str, Any]] = {}
        self.skipped: set[str] = set()

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> Iterator[None]:
        self.meter.taken()
        self.of_test = set()
        return (yield)

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(self, fixturedef: Any, request: Any) -> Iterator[Any]:
        module = getattr(fixturedef.func, "__module__", "") or ""
        if module.startswith(_NOT_MEASURED):
            return (yield)
        if self.meter.depth == 0:
            self.meter.taken()  # every function is reported to this fixture anew
        self.meter.open()
        try:
            return (yield)
        finally:
            self.meter.close()
            if self.meter.depth == 0:
                ran = self.meter.taken()
                self.of_test |= ran
                if fixturedef.scope != "function":
                    slot = (id(fixturedef), getattr(request, "param_index", 0))
                    self.of_fixture.setdefault(slot, set()).update(ran)

    @property
    def of_fixture(self) -> dict[tuple[int, int], set[str]]:
        return self.meter.of_fixture

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Iterator[None]:
        self.meter.open()
        try:
            return (yield)
        finally:
            self.meter.close()
            self.of_test |= self.meter.taken()

    @pytest.hookimpl(wrapper=True, trylast=True)
    def pytest_runtest_teardown(self, item: pytest.Item) -> Iterator[None]:
        try:
            return (yield)
        finally:
            info = getattr(item, "_fixtureinfo", None)
            callspec = getattr(item, "callspec", None)
            indices = callspec.indices if callspec is not None else {}
            for name, defs in (info.name2fixturedefs.items()) if info else ():
                for fixturedef in defs:
                    slot = (id(fixturedef), indices.get(name, 0))
                    self.of_test |= self.of_fixture.get(slot, set())
            item.user_properties.append((_KEY, sorted(self.of_test)))

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when != "teardown":
            if report.skipped and not hasattr(report, "wasxfail"):
                self.skipped.add(report.nodeid)
            return
        if report.nodeid in self.skipped:
            return  # it did not run: the run says nothing of what it needs
        for key, value in report.user_properties:
            if key == _KEY:
                marks = sorted(
                    {"db", "slow", "kernel", "host"}.intersection(report.keywords)
                )
                self.report[report.nodeid] = {"marks": marks, "modules": value}

    def _unmarked(self) -> dict[str, list[str]]:
        """Test -> the needs it showed and is not marked with."""
        unmarked = {}
        for nodeid, entry in self.report.items():
            missing = needs_of(entry["modules"]) - set(entry["marks"])
            if missing:
                unmarked[nodeid] = sorted(missing)
        return unmarked

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if hasattr(self.config, "workerinput"):
            return  # a worker of xdist: the controller writes and checks
        if target := self.config.getoption("--needs-report"):
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            Path(target).write_text(
                json.dumps(self.report, indent=0, sort_keys=True), encoding="utf-8"
            )
        if self.config.getoption("--needs-check") and self._unmarked():
            if session.exitstatus == pytest.ExitCode.OK:
                session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        counts: dict[str, int] = {}
        for entry in self.report.values():
            needs = needs_of(entry["modules"]) | {"db"}.intersection(entry["marks"])
            key = " + ".join(sorted(needs)) or "nothing"
            counts[key] = counts.get(key, 0) + 1
        terminalreporter.section("what the tests need, as measured")
        for key, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            terminalreporter.line(f"{count:6d}  {key}")
        if not self.config.getoption("--needs-check"):
            return
        unmarked = self._unmarked()
        for nodeid, missing in sorted(unmarked.items()):
            terminalreporter.line(f"not marked {', '.join(missing)}: {nodeid}")
        if unmarked:
            terminalreporter.line(
                f"{len(unmarked)} tests run more than tests/needs.json says: "
                "measure with --needs-report and run scripts/test-needs"
            )
