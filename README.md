# precis-se

The `se` (structural envelope) kind of
[precis](https://github.com/retospect/precis-mcp), as a plugin package.

An se design is a tree of blocks with ports and connections. The kind covers
joints and fasteners, design checks, printing, mould, flat-pack and enclosure
output, flow, and an atomic mode for molecular machines, with its web pages,
guides and job types.

**Status: 0.1.0, the first release with code** (`0.0.1` on PyPI holds
none). The code was split out of precis-mcp on 5 Dec 2026 and needs
precis-mcp 9.0.0 or later, the first release from which the se kind is
removed (the lower bound in `pyproject.toml`). `SPLIT-NOTES.md` says what
moved, what stayed in precis-mcp and what is still open.

## What the package is

One import package, `precis_se`. It is a library user of precis-mcp: it
imports `precis` (the store, the cad kernel, the block-tree spine,
structure), `precis_web`, `precis_geom`, `precis_chain`, `precis_flow`,
`precis_surface` and `hexfold`, which all come with the `precis-mcp`
distribution. Nothing in precis-mcp imports `precis_se`; it finds the package
through entry points:

| Entry-point group | Name | Object | What it adds |
|---|---|---|---|
| `precis.handlers` | `se` | `precis_se.handler:SeHandler` | the kind |
| `precis.mcpd_kinds` | `se` | `precis_se.mcpd:Se` | the call-form wrapper (`se/get`, `se/put`, ...) |
| `precis.job_types` | `se_propose_atomic`, `se_simp`, `se_manufacture`, `hexfold_relax`, `se_pocket_realize` | the `SPEC` of each job module | background jobs |
| `precis.migrations` | `precis_se` | `precis_se.migrations` | the `se_*` tables |
| `precis.skills` | `precis_se` | `precis_se.skills` | the guides: `precis-se-*-help`, `precis-hexfold-*-help`, `precis-workspace-*-help`, `se-design` |
| `precis.skill_evals` | `precis_se` | `precis_se.skill_evals` | the eval cases for those guides |
| `precis.handle_codes` | `se` | `precis_se.handles` | the handle codes of se refs |
| `precis.web` | `se` | `precis_se.web:register` | the pages under `/se` |

The package has no command-line commands, so it registers nothing under
`precis.cli`.

Optional dependencies:

| Extra | Brings | Without it |
|---|---|---|
| `web` | `precis-mcp[web]` (FastAPI and the `precis_web` app) | the kind works; there are no pages |
| `chain` | ViennaRNA | the fold checks of the chain domain report that they are unavailable |
| `pcb` | `precis-pcb` | a block bound to a pcb design says that precis-pcb is missing where its envelope would be; everything else works |

## Layout

```
src/precis_se/            the package
  handler.py, ops.py, persist.py, ...   the kind
  tree_views.py           what the handler shows of a tree without asking a host
  host.py                 what the package asks of its host, as named operations
  host_precis.py          the adapter that answers them with a precis-mcp store
  design_documents.py     designs kept as JSON documents (no database)
  docstore.py             named documents with revisions: in a directory, in memory
  atomic/, chain/, enclosure/, flatpack/, properties/
  migrations/             its SQL migrations (namespace `precis_se`)
  skills/                 its guides, read by precis-mcp's skill loader
  skill_evals/            eval cases for the guides
  mcpd.py                 the call-form wrapper
  web/                    routes, templates, static files, the design chat
tests/                    the tests (they need precis-mcp, see below)
scripts/test              the test runner (container and database)
scripts/ci                the checks of the workflow (no container, no database)
scripts/check_wheel.py    the built wheel against pyproject.toml
scripts/check_entry_points.py   the installed wheel as precis-mcp sees it
scripts/*.mjs             two Node smoke tests of the viewer scripts
scripts/_gr514251_rebuild_unicycle_c1.py   rebuilds one design; kept for its test
docs/backlog/             design notes that came with the code
```

## Tests

The tests need three things this repository does not hold: a precis-mcp
checkout without the se kind, the container image `precis-dev` that carries
precis-mcp's heavy dependencies, and a PostgreSQL with pgvector. All three
come from the precis-mcp checkout. `scripts/test` arranges them: it mounts
that checkout read-only and this repository into one `precis-dev` container,
installs both in editable mode, starts the test database, and runs pytest.

```sh
export PRECIS_MCP_DIR=<a precis-mcp checkout without src/precis_se>
scripts/test --help                 # read this first; it starts nothing
scripts/test --fast                 # no database, no slow tests
scripts/test tests/test_se_ops.py   # one file
scripts/test                        # everything
```

A full run takes a slot in the queue that precis-mcp's own test runs use on
the same machine, so runs of the two repositories do not crowd each other.
`PRECIS_PCB_DIR=<a precis-pcb checkout>` installs precis-pcb as well; without
it the tests that need a real pcb design are skipped.

The database fixtures (`store`, `hub`, ...) come from precis-mcp's pytest
plugin `precis.testing`, which builds the test database from the migrations
of precis-mcp and of every installed plugin package.

### What a test needs

Every test carries marks that say what it needs besides this package:

| Mark | The test needs | Set from |
|---|---|---|
| `db` | the test database | the fixtures of the test |
| `kernel` | the computing libraries of precis-mcp: the cad kernel, `hexfold`, `precis.structure` and the like | `tests/needs.json` |
| `host` | the service of precis-mcp besides its store: the hub, handlers of other kinds, jobs, the web app, the MCP runtime, the model router | `tests/needs.json` |

A test with none of the three needs this package and the small libraries of
precis-mcp (errors, units, the block tree): `pytest -m "not db and not kernel
and not host"` selects those.

`tests/needs.json` is written from a measurement, not by hand:

```sh
scripts/test --needs-report=build/needs.json   # per test, the modules of precis-mcp that ran
scripts/test-needs build/needs.json            # writes tests/needs.json, prints the numbers
```

`scripts/test-needs` adds marks to the table and takes none away, because a
run that left cases out says nothing of what those need. To drop marks that
no test needs any more, remove `tests/needs.json` first and write it from
the report of a full run.

`--needs-check` measures too and fails a run in which a test ran a kernel or
the service without the mark. `scripts/ci test` passes it, so a new test
without a database is held to its marks on every push; pass it to
`scripts/test` for the tests with one. `tests/_needs.py` says how the
measurement works and what it leaves out.

### Without a container

`scripts/ci` is what `.github/workflows/check.yml` runs, one step each, with
uv alone (and node for the tests of the page scripts): lint, the build, the
built wheel against `pyproject.toml`, an install of the wheel with its `web`
and `chain` extras into `.venv-ci`, a load of every entry point, and the
tests that need no database and are not slow. `scripts/ci --help` names the
steps; `scripts/ci lint` is lint and format alone (the rule set is
precis-mcp's). The install step takes precis-mcp from PyPI. To check against
a precis-mcp that is not released, build its wheel and name it:

```sh
PRECIS_SE_CI_WITH="precis-mcp[web]@file://<path to the wheel>" scripts/ci
```

A tag `v<version>` runs the same steps on GitHub before it publishes. The
tests that need a database run only under `scripts/test`.

## Versions

Plain semantic versions. 0.1.0 is the first release with code. A tag
`v<version>` publishes to PyPI after `check.yml` passes on the tagged commit.

## Licence

GPL-3.0-or-later, as precis-mcp.
