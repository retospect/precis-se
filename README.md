# precis-se

The `se` (structural envelope) kind of
[precis](https://github.com/retospect/precis-mcp), as a plugin package.

An se design is a tree of blocks with ports and connections. The kind covers
joints and fasteners, design checks, printing, mould, flat-pack and enclosure
output, flow, and an atomic mode for molecular machines, with its web pages,
guides and job types.

**Status: 0.2.0.** The code was split out of precis-mcp on 5 Dec 2026
(0.1.0 was the first release with code) and needs precis-mcp 9.0.0 or
later, the first release from which the se kind is removed, and hexfold
0.3.6 or later (the lower bounds in `pyproject.toml`). `SPLIT-NOTES.md` says
what moved, what stayed in precis-mcp and what is still open.

The precis-mcp 9.0 releases ship the files of hexfold themselves, the same
bytes; the release after them depends on hexfold instead. An in-place
upgrade of precis-mcp across that release empties `hexfold/`, because the
installer removes the files with the old precis-mcp and still counts hexfold
as installed. Repair it with `pip install --force-reinstall --no-deps
hexfold`, or build the environment new.

## What the package is

One import package, `precis_se`. It is a library user of precis-mcp: it
imports `precis` (the store, the cad kernel, the block-tree spine,
structure), `precis_web`, `precis_geom`, `precis_chain`, `precis_flow` and
`precis_surface`, which all come with the `precis-mcp` distribution, and
`hexfold`, a distribution of its own. Nothing in precis-mcp imports
`precis_se`; it finds the package through entry points:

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
| `precis.cli` | `se` | `precis_se.cli:COMMANDS` | the `export-documents` and `load-documents` commands |

Optional dependencies:

| Extra | Brings | Without it |
|---|---|---|
| `web` | `precis-mcp[web]` (FastAPI and the `precis_web` app) | the kind works; there are no pages |
| `chain` | ViennaRNA | the fold checks of the chain domain report that they are unavailable |

A PCB-bound block reads the board’s published mechanical profile through
the host’s `references` need. Re-binding accepts the current profile revision.

## Layout

```
src/precis_se/            the package
  handler.py, ops.py, persist.py, ...   the kind
  tree_views.py           what the handler shows of a tree without asking a host
  host.py                 what the package asks of its host, as named operations
  host_precis.py          the adapter that answers them with a precis-mcp store
  design_documents.py     designs kept as JSON documents (no database)
  history_documents.py    revisions, checkpoints, envelope revisions and branches of those designs
  states_documents.py     block states, transitions and the scenario of each design
  catalogue_sql.py        hexfold catalogue rows in the SQL table
  catalogue_documents.py  hexfold catalogue rows as documents, one per environment
  scenario_presets.py     the three default scenarios and their service environments
  export_documents.py     the designs of a database written as documents
  load_documents.py       load and check a sealed export
  cli/                    the se document commands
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

The package asks its host for 101 operations across twelve needs. These include
finding the designs that bind a record, refreshing ray digests, the history
of a design, its workspace import runs, the states and transitions of its
blocks, its scenario, and the shared hexfold catalogue. The host also queues
and records jobs, asks language models and embeds search queries. Outside
the adapter, 33 calls still hand the store to 18 functions directly.

## The designs of a database as documents

`precis se export-documents` writes every se design of a database, live and
retired, to a directory in export format 1. Keep this copy before retiring
the `se_*` tables. A document store can load it and continue without a database.

`mcp-dispatch-store` gives each document a SHA-256 revision taken from its
bytes or its canonical JSON. JSON strings and keys must be encodable as UTF-8.
`versions(name)` lists held states newest first. `read(name, revision)` reads
one, and `restore(name, revision, expect=...)` makes it current again.
`apply` can combine a restore with writes and deletes in one checked unit.
`MemoryStore` has `history=True` and keeps earlier states, including removals,
for its lifetime. `DirectoryStore` has `history=False` and lists only the
current file, with its modification time.

```sh
precis se export-documents --dry-run     # read and report, write nothing
precis se export-documents --root DIR    # DIR must hold no export yet
```

The database is the one of `PRECIS_DATABASE_URL` or `--database-url`, and
the command opens it read-only. Under DIR:

```
designs/index.json                 the folder of every design id, the next ids
designs/<slug>/design.json         a design: its record, its card, its tree
designs/by-id/retired-<id>.json    a retired design whose slug a later design took
designs/<side folder>/revisions/<rev>.json   one recorded save
designs/<side folder>/history.json           checkpoints, envelope revisions and branch
designs/<side folder>/states.json            block states, transitions and scenario link
designs/<side folder>/traces/op.json         the op trace of the design
designs/<side folder>/traces/runs/<n>.json   one import manifest and its trace, if present
catalogue/<key_hash>.json                    one hexfold catalogue row
scenarios.json                               all scenarios and their service environments
designs/<folder>/archive/<id>/
  rows/<table>.json                every row of the design in that table, all columns
  ref.json                         its record, identifiers, tags and links
  chunks.json                      every chunk on the record, the op trace among them
  blobs/<chunk id>.bin             the bytes of a chunk that has some
archive/rows/se_hexfold_catalogue.json   the catalogue, whole
archive/export.json                what was exported: counts, tables, what was left out
```

This is the layout of a database installation, with the number of every
design. `precis_se.load_documents.converted` turns it into the layout the
document store reads, where the host gives the numbers: `design.json` loses
its number and gains an identity, a displaced design goes to
`designs/by-id/retired-<identity>.json`, and a branch names its parent by
path. The archives are not loaded.

The tables are the `se_*` tables of this package and the `design_*` tables
of precis-mcp. A link names its other end by handle and title; the other
record is not exported. The side folder of a design is its slug, or
`by-id/retired-<id>` for a retired design that gave up its slug. Old saves
and named checkpoints are listed; their trees stay in the archive and
cannot be restored. New saves go on from the last number. Structures are
not exported: a block bound to one names it, and the structure is made
again on the other side.

The report counts designs, rows and documents, lists what only the archive
holds, and names what the database holds of the designs that no document
carries: a table the export does not know, rows that hang on a record that
is not an se design, a tree that could not be read. The command ends with
status 3 when it names something and 0 when the copy is complete.

### Load and check a sealed export

First run the load on a restored copy. The source stays read-only. Use an
empty destination directory, or give a new directory name.

```sh
precis se load-documents --source EXPORT --to RESTORED
precis se load-documents --source EXPORT --to RESTORED --check-only
```

The first command writes format 2 and checks the result. The second checks
the existing store. If the export used a custom design prefix, pass the same
`--prefix` to both commands. The report ends with `PASS` (exit 0) or
`FAIL (<n> findings)` (exit 3). A refused invocation exits 2. Failure lines
identify the check and document by name. Document contents stay private.

For production, the operator passes the sealed export and the host's document
store to the same functions. In this example, `host_store` is the
`DocumentStore` supplied by the host.

```python
from mcp_dispatch_store import DirectoryStore
from precis_se.load_documents import check, load, report_lines

source = DirectoryStore("EXPORT")
done = load(source, host_store)
for line in report_lines(done, check(source, host_store)):
    print(line)
```

The load requires the design folder, its sibling catalogue, and the scenario
library to be vacant. It submits one unit. If a directory load stops midway,
clear the partial destination and rerun from the sealed source.

## Upgrading an installation that keeps designs in the database

Up to now precis-se keeps its designs in the `se_*` tables of precis-mcp's
database. The release after this one keeps them only as documents, which
precis-mcp hands it (`Host.documents()`); it ships no migration and reads
none of those tables. Until then the setting `PRECIS_SE_DESIGNS` chooses:
`sql` (the default) keeps the tables, `documents` uses the documents of the
host and answers "this host hands se no documents yet" where precis-mcp
does not give any.

An installation upgrades in this order:

1. With the release it runs now, export the designs:
   `precis se export-documents --root DIR` (it opens the database
   read-only; see above). Keep `DIR` sealed.
2. Install the new precis-se with a precis-mcp that hands se its documents.
3. Load the export into the host's store and check it (the section
   above). The check must end with `PASS`.

What changes for the designs:

- The host gives a design its number; a live design keeps the one it had.
- The saves made before the upgrade are listed, and their trees stay in the
  export's archive: undo starts at the upgrade.
- A retired design whose slug a newer design took is listed with the
  retired designs and read by its path (`by-id/retired-<identity>`); it is
  no longer found by its number.
- Structures bound by a design are made again; a binding to one that is not
  there is reported as missing.

The `se_*` tables stay where they are. Dropping them is the host's, when
the operator decides; precis-se does not touch them.

## Tests

The tests need three things this repository does not hold: a precis-mcp
checkout without the se kind, the container image `precis-dev` that carries
precis-mcp's heavy dependencies, and a PostgreSQL with pgvector. All three
come from the precis-mcp checkout. `scripts/test` arranges them: it mounts
that checkout read-only and this repository into one `precis-dev` container,
installs both in editable mode, starts the test database, and runs pytest.

```sh
export PRECIS_MCP_DIR=<a precis-mcp checkout at 9.0.0 or later>
scripts/test --help                 # read this first; it starts nothing
scripts/test --fast                 # no database, no slow tests
scripts/test tests/test_se_ops.py   # one file
scripts/test                        # everything
```

A full run takes a slot in the queue that precis-mcp's own test runs use on
the same machine, so runs of the two repositories do not crowd each other.
`PRECIS_PCB_DIR=<a precis-pcb checkout>` installs precis-pcb as well; without
it the cross-package finding-ID test skips its PCB comparison.

The database fixtures (`store`, `hub`, ...) come from precis-mcp's pytest
plugin `precis.testing`, which builds the test database from the migrations
of precis-mcp and of every installed plugin package.

### What a test needs

Every test carries marks that say what it needs besides this package:

| Mark | The test needs | Set from |
|---|---|---|
| `db` | the test database | the fixtures of the test |
| `kernel` | the computing libraries: the cad kernel and `precis.structure` of precis-mcp, `hexfold` and the like | `tests/needs.json` |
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

Plain semantic versions. 0.1.0 was the first release with code. A tag
`v<version>` publishes to PyPI after `check.yml` passes on the tagged commit.

## Licence

GPL-3.0-or-later, as precis-mcp.
