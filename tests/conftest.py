"""Test setup of precis-se.

The database fixtures (``store``, ``hub``, ``hub_no_embedder``,
``runtime_with_store``, ``fresh_db``) and the ``needs_kind`` marker come from
precis-mcp's pytest plugin ``precis.testing``. It builds the test database
from the migrations of precis-mcp plus those of every installed plugin
package, this one included, so the package must be installed (``scripts/test``
does that) for the ``se_*`` tables to exist.

The rest of this file is what the tests here relied on in precis-mcp's own
``tests/conftest.py`` and that the plugin does not carry: two environment
pins, the markers, the ``db`` auto-tag, the resets around each test and the
fixtures without a database. Kept the same as there on purpose; where the two
drift, precis-mcp's is the reference.

Of this package alone: the marks ``kernel`` and ``host`` and the measurement
behind them (``tests/_needs.py``, loaded as a plugin below).

A test tree cannot import another distribution's tests, so these helper
modules beside this file are verbatim copies of files in precis-mcp's
``tests/`` directory: ``__init__.py``, ``_fakes.py``, ``_flow_hex.py``,
``_network.py``, ``_node.py``, ``_script.py``, ``_tblite.py``, ``_timing.py``,
``precis_web/conftest.py``, ``workspaces/_script.py`` and
``workspaces/flow_chamber.py``. ``SPLIT-NOTES.md`` names the commit.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from typing import Any
from weakref import WeakKeyDictionary

# An OpenMP runtime reads OMP_STACKSIZE once, when its first carrier in the
# process initialises; tblite needs the larger stack. Must precede every
# third-party import: conftest is the earliest code an xdist worker runs.
os.environ.setdefault("OMP_STACKSIZE", "1G")
if sys.platform == "darwin":
    for _var in (
        "OMP_NUM_THREADS",
        "OMP_THREAD_LIMIT",
        "OPENBLAS_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ.setdefault(_var, "2")

import pytest

from precis.config import PrecisConfig
from precis.dispatch import Hub, boot
from precis.hints import HintBus
from precis.runtime import PrecisRuntime
from tests._network import _no_outbound_network  # noqa: F401 (autouse fixture)
from tests._node import require_node  # noqa: F401 (fixture for needs_node)

pytest_plugins = ["precis.testing", "tests._needs"]

# Names the tests import from here (``from tests.conftest import id_of``).
from precis.testing.db import (  # noqa: F401
    MIGRATIONS_DIR,
    PG_TEST_DSN,
    _active_dsn,
    chunk_handle,
    denonce,
    id_of,
    record_handle,
    unframe,
)

# struct_relax refuses to mint a job when PRECIS_DFT_NODE is unset and reads
# it at import, which happens at collection: before any fixture runs.
os.environ.setdefault("PRECIS_DFT_NODE", "dft-test-node")
# The server tests were written against the typed verb tools; the pin must
# precede the first import of ``precis.server``.
os.environ.setdefault("PRECIS_MCP_PROFILE", "typed")


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "sql_designs: reads or writes the se_* tables directly"
    )
    config.addinivalue_line(
        "markers",
        "allow_network: permit outbound Python sockets for this test "
        "(tests/_network.py blocks them otherwise).",
    )
    config.addinivalue_line(
        "markers",
        "db: the test needs the PostgreSQL test database at "
        "PRECIS_TEST_PG_URL. Set by itself on every test that uses a "
        "database fixture; skipped when the server is unreachable.",
    )
    config.addinivalue_line(
        "markers",
        "slow: heavy compute (10 s and more). Deselected by scripts/test --fast.",
    )
    config.addinivalue_line(
        "markers",
        "nightly: too heavy for a routine run (30 s and more). Tagged slow "
        "as well, so scripts/test --fast leaves it out; the plain "
        "scripts/test runs it.",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Tag every test that uses a database fixture ``db`` and every
    ``nightly`` test ``slow``, so ``-m 'not db and not slow'`` is a run that
    needs neither the database nor much time."""
    db_fixtures = {
        "store",
        "hub",
        "hub_no_embedder",
        "runtime_with_store",
        "fresh_db",
    }
    documents = os.environ.get("PRECIS_SE_DESIGNS") == "documents"
    for item in items:
        if documents and item.get_closest_marker("sql_designs") is not None:
            item.add_marker(
                pytest.mark.skip(reason="reads or writes the se_* tables directly")
            )
        if db_fixtures.intersection(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.db)
        if item.get_closest_marker("nightly") is not None:
            item.add_marker(pytest.mark.slow)


@pytest.fixture
def sql_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the SQL backend for adapter tests and cross-backend comparisons."""
    monkeypatch.setenv("PRECIS_SE_DESIGNS", "sql")


@pytest.fixture(scope="session", autouse=True)
def _precis_documents() -> Iterator[None]:
    if os.environ.get("PRECIS_SE_DESIGNS") != "documents":
        yield
        return

    from mcp_dispatch_store import MemoryStore

    from precis.store import Store
    from precis_se import host_precis
    from precis_se.design_documents import NAMESPACE
    from tests._things import ThingStore, record_things

    stores: WeakKeyDictionary[Any, ThingStore] = WeakKeyDictionary()

    def documents_for(store: Any) -> ThingStore:
        if store in stores:
            return stores[store]
        if not isinstance(store, Store):
            return stores.setdefault(store, ThingStore(MemoryStore(), NAMESPACE))

        return stores.setdefault(store, record_things(store))

    previous = host_precis.documents_for
    host_precis.use_documents(documents_for)
    try:
        yield
    finally:
        host_precis.use_documents(previous)


# ---------------------------------------------------------------------------
# Resets around each test (process-global state in precis-mcp)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_connection_scope() -> Iterator[None]:
    """Undo any read-scope signal a test leaves behind: it is process-global
    and would scope every later test on the same xdist worker ``read``."""
    yield
    import precis.runtime.scope as _scope

    os.environ.pop(_scope.SERVE_READ_ONLY_ENV, None)
    _scope._serve_read_only = False
    _scope._boot_read_only = False


@pytest.fixture(autouse=True)
def _claim_any_job_type(monkeypatch: pytest.MonkeyPatch) -> None:
    """The claim SQL leaves rows of a job type with no installed spec alone;
    tests queue invented types, so the suite lifts that restriction."""
    from precis.workers.executors import _common

    monkeypatch.setattr(_common, "installed_job_types", lambda: None)


@pytest.fixture(autouse=True)
def _gate_preflight_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite runs without the gate images or docker."""
    monkeypatch.setenv("PRECIS_GATE_PREFLIGHT", "off")


@pytest.fixture(autouse=True)
def _reset_bg_share_ticks() -> Iterator[None]:
    """Zero the per-process background-share tick so a claim test never lands
    on the reserved pick by accumulated count."""
    from precis.workers.executors import _common

    _common._bg_share_ticks.clear()
    yield


@pytest.fixture(autouse=True)
def _reset_design_tree_caches() -> Iterator[None]:
    """Clear ``design_tree``'s cached export reads around each test: a test
    that patches ``load_export`` would otherwise leak its vocabulary to the
    next one on the same xdist worker."""
    from precis import design_tree

    load_export, leaf_ids = design_tree.load_export, design_tree.leaf_ids
    load_export.cache_clear()
    leaf_ids.cache_clear()
    yield
    load_export.cache_clear()
    leaf_ids.cache_clear()


# ---------------------------------------------------------------------------
# Fixtures without a database
# ---------------------------------------------------------------------------


@pytest.fixture
def hints() -> HintBus:
    return HintBus()


@pytest.fixture
def hub_stateless() -> Hub:
    """A hub with no store: the kinds that need none."""
    return boot(store=None)


@pytest.fixture
def runtime_stateless(hub_stateless: Hub) -> PrecisRuntime:
    return PrecisRuntime(config=PrecisConfig(), hub=hub_stateless)


@pytest.fixture
def registry(hub_stateless: Hub) -> Hub:
    return hub_stateless


@pytest.fixture
def runtime(runtime_stateless: PrecisRuntime) -> PrecisRuntime:
    return runtime_stateless
