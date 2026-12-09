# Changelog

## 0.3.0 (9 Dec 2026)

A design can live on the host's documents: a setting puts se's designs
there, the host gives each design its number, and history, block states,
the scenario, op traces and the hexfold catalogue are asked of the host.
Jobs and models are asked of the host too, and `precis_se.needs` declares
what the kind needs where it runs.

Breaking: `design.json` is format `se-design/2` and carries a minted identity instead
of the design's number; the load converter reads version 1 exports. A
pcb-bound block reads pcb's published `profile.json` (precis-pcb 0.4) by
reference instead of importing precis-pcb, and the `pcb` extra is gone.
The `docstore` module is gone; the package requires `mcp-dispatch-store`
0.2.

PCB bindings record the published mechanical profile’s path and revision.
Each load reads the current profile through the host’s `references` need.
The DRC view reports when the profile changed since the binding, which
re-binding accepts. Board geometry and proposed part heights now
come from the document. The `pcb` installation extra has been removed.

Document-backed designs publish each block’s own envelope and ports as a
need named by its uid. The `implements` edit op pins another design’s need
by path and revision. The validate view reports changed or missing needs,
assembled extents outside their bounds, and missing port positions.

`precis_se.needs` declares what the kind needs where it runs: its documents
(`Documents("se")`), five settings and one secret, in pcb's shape, until
mcp-dispatch's mechanism for needs exists. Every setting the package reads is
read there, and importing the module loads nothing but the standard library;
`precis_se` itself now loads its handler when `SeHandler` is first asked for.

On document stores with history, the se edit op `undo` restores the previous
save of `design.json`. Its optional `to` selects a numbered save. The restore
and its revision record commit together. The revisions view shows which saves
the store still holds for undo.

The literature view searches papers through the host’s new `kinds.find`
operation and shows their handles and titles in ranked order. When paper
search is unavailable, the view shows the query and a hint for searching by hand.

Under precis-mcp, `PRECIS_SE_DESIGNS=documents` puts designs, history,
block states and the hexfold catalogue in the documents supplied by the
host's `use_documents` hook. SQL remains the default. Accessing these
needs before precis-mcp installs the hook raises `NotSetUp`.

`precis se load-documents` loads a sealed format 1 export into an empty
directory and reports PASS or FAIL. Use `--check-only` to verify an existing
destination. The same `load` and `check` functions accept a host's document
store for the production load.

Document hosts now return a design's completion snapshot and digest from
one revision of its design document. Under precis-mcp, completion resolves the
structure bindings on blocks and ports in one database read. A document-only
host reports those bindings as dangling with the reason `structure-bindings-unresolved`.

Workspace imports now compute the tree, ray digests and file changes before
writing. Dry runs preview both design and fork targets without writing.
A real import writes the hosting records first, then saves the tree, scenario,
workspace metadata and run together. Retrying an interrupted import reuses
its folder, files and bound geometry.

Job lane budgets and waiter checks now go through the host. A new `chat`
need reads a design’s transcript and checks ownership when appending a turn.
The web route reports when a host lacks design chat. Generated structures,
their surface receipts and their tags now save in one host operation.

Put, pin and workspace forks now save a new design and its staged tree,
history and states together. Put checks tags before saving and reports any
tag write that fails afterwards. Workspace forks keep the source design's
path and revision in `meta.forked_from` and report a missing `derived-from`
link if the host cannot add it after commit.

Document hosts now assign design numbers and index searchable design cards.
Version 2 design documents keep a stable identity across saves. Reusing a
slug moves its retired owner and history to an identity-based path. Branches
record the parent path and revision. The new load converter reads version 1
database exports and preserves the numbers of designs that still hold a slug.

The document store now comes from `mcp-dispatch-store` (0.2). The `docstore`
module was removed from `precis_se`. Import its names from `mcp_dispatch_store`.
A directory store now raises `TimeoutError` after waiting 30 seconds for another writer.

The database export now writes design history, block states, workspace runs,
op traces, the hexfold catalogue and the scenario library. Old saves and
checkpoints can be listed. Their trees stay in the archive and cannot be
restored. New saves continue the revision numbers.

Jobs and models now go through the host. With a precis-mcp store the
package can record a completed job and ask a language model. With the hub
it can also queue jobs and embed search queries. These four operations
bring the total to 101 across twelve needs.

Both design stores now find the live designs that bind a record. After a
relax, both update the affected rays in place without recording a design
revision. A document host that can retire records also retires structures
used only by the retired design and names the designs that still use the
others. The two new operations bring the host total to 97.

The hexfold catalogue now goes through the host. A document host keeps one
row per environment in `catalogue/<key_hash>.json`. A row is shared by all
designs and survives a failed design mutation. The SQL host keeps the same
table. The three operations of `hexfold` bring the total to 95 across ten needs.

A document host now saves a design's op trace with its tree. Each
workspace import keeps its manifest and optional trace together, including
imports run by a job. A loaded design resolves both kinds of trace.
The new operation, `designs.keep_run`, brings the host total to 92.

A document host now keeps a design's block states, transitions, current
states and scenario in `states.json`. They can be written in the same unit
as the design. A branch copies them and reports how many it copied. The
scenario library comes from `scenarios.json` when present. Its defaults
are the three scenarios and service environments seeded by the database.

A document host now keeps design history. A recorded save writes the tree
and a revision document in one unit. The revision and each named
checkpoint name the saved state of the tree by its SHA-256. A directory
can list older snapshots and load the one whose state it still holds.
The host also keeps envelope revisions and branch records.

Document stores now use SHA-256 content revisions, reject surrogate code points in JSON, and support listing, reading and restoring held versions. Memory keeps history, including removals. A directory exposes only the current file.

Design history, block states and design scenarios now go through the host.
The `history` and `states` needs have 13 operations each, bringing the
total to 91 operations across nine needs. This moves 56 calls behind the
host. Outside the adapter, 34 calls still hand the store to 19 functions
directly.

## 0.2.0 (6 Dec 2026)

The package names what it needs of its host, can keep designs as files, and
copies the designs of a database into that form. hexfold is a dependency of
its own.

- **hexfold is a dependency of its own.** `hexfold>=0.3.6`, the release
  with which hexfold became a distribution; before, it came inside
  precis-mcp. The tests read its examples from the installed package, so
  six more of them run from a wheel install. The precis-mcp 9.0 releases
  still ship the same files, byte for byte, and the release after them
  depends on hexfold instead. An in-place upgrade of precis-mcp across that
  release empties `hexfold/`: the installer removes the files with the old
  precis-mcp and still counts hexfold as installed. Repair it with
  `pip install --force-reinstall --no-deps hexfold`, or build the
  environment new.
- **The needs of the package are named.** `precis_se.host` declares what
  the package asks of its host: seven needs (`designs`, `records`,
  `structures`, `cad`, `catalogue`, `links`, `text`) with 65 operations,
  and units of work. `precis_se.host_precis` answers them with a precis-mcp
  store and is the one module that names store operations; every other
  module asks `host_of(store)`. SQL is run in five modules. A test that
  reads the source holds both (`tests/test_se_host_routing.py`). Jobs and
  model calls are named there too (`Jobs`, `Models`) and still go to
  precis-mcp directly; the same test counts where. Nothing changes for a
  caller.
- **The views that read only a tree are a module of their own.**
  `precis_se.tree_views` holds the 99 functions of the handler that need
  nothing but the tree they are given; `precis_se.handler` keeps the class
  and what asks a host. Every statement moved unchanged. Code that imported
  one of the moved names from `precis_se.handler` imports it from
  `precis_se.tree_views`.
- **The tests are marked by what they need.** Besides `db`, a test carries
  `kernel` when it runs the computing libraries (those of precis-mcp, and
  hexfold) and `host` when it runs the service of precis-mcp (hub, other
  kinds, jobs, web app, MCP runtime, model router). The two marks are a
  table, `tests/needs.json`, written from a measurement of which modules
  each test runs (`--needs-report`, `scripts/test-needs`). `--needs-check`
  fails a run in which a test ran more than its marks say; `scripts/ci
  test` passes it. The tests that need precis-pcb carry the marks measured
  with precis-pcb 0.1.0 installed.
- **The row of the kind for the overview.**
  `precis_se/skills/overview-rows.txt` holds the row of `se` for the kinds
  table of the guide `precis-overview`. precis-mcp does not read it yet,
  so its overview still lists no `se`.
- **A second store of designs.** `precis_se.design_documents` keeps a
  design as one JSON document, over `precis_se.host.Documents` (a relative
  path to JSON or bytes, with a revision). It is held to the same tests as
  the SQL store, which compare the two tree for tree.
- **Named documents, in a directory or in memory.** `precis_se.docstore`
  is the interface behind `Documents` with two implementations,
  `DirectoryStore` and `MemoryStore`: lower-case names, JSON or bytes by
  the name, a revision that every write and delete must name (`expect=`),
  and `apply` for several changes as one unit. The name of one document
  is not a directory of another's (`a` beside `a/b.json` is refused), so
  any set of documents can be kept as files. It is the interface of
  `precis_pcb.docstore`, and both are held to the same
  `tests/docstore_contract.py`. A design can be kept as files with it; the
  handler still needs the database of precis-mcp.
- **The designs of a database as documents.** `precis se export-documents
  --root DIR` writes every se design of a database, live and retired, in
  the layout of `precis_se.design_documents`, each with the id it had.
  Beside each design it leaves an archive: every row the design has in
  the `se_*` and `design_*` tables with all columns, its record with
  identifiers, tags and links, and every chunk on it. A document store
  goes on from the copy with no database. `--dry-run` reports and writes
  nothing, the session is read-only, and the status is 3 when the database
  holds something of the designs that no document carries. The command
  comes through an entry point in the group `precis.cli`
  (`precis_se.cli`); the function is `precis_se.export_documents.export`.

## 0.1.0 (5 Dec 2026)

The first release with code: the `se` kind of precis, split out of precis-mcp
(its commit `018eb3def`, 5 Dec 2026) and made to run as a plugin package.

- **One package, `precis_se`.** The handler, the call-form wrapper
  (`precis_se.mcpd`), the job types, the migrations, the guides
  (`precis_se.skills`) and the web pages (`precis_se.web`: routes, templates,
  static files, the design chat) all live under it. Nothing ships into the
  directories of `precis` or `precis_web`.
- **Registered through entry points only**: `precis.handlers`,
  `precis.mcpd_kinds`, `precis.job_types`, `precis.migrations` (namespace
  `precis_se`, unchanged, so the applied ledger rows still match),
  `precis.skills`, `precis.skill_evals`, `precis.handle_codes` and
  `precis.web`.
- **Dependencies.** `precis-mcp>=9.0.0` (the first release without the se
  kind), `mcp-dispatch`, numpy, scipy, shapely, psycopg. Extras: `web`, `chain` (ViennaRNA) and `pcb`.
- **precis-pcb is optional.** A block bound to a pcb design needs
  `precis-se[pcb]`. Without it the block carries a `why_not` that names the
  missing package, and nothing else changes.
- **Web.** The pages are added by `precis_se.web.register(app)`. The
  package's static files are served under `/ext/se` (they were under
  `/static`); files of precis-mcp that the pages load keep their `/static`
  address. The route `/se/{slug}/package/{block}.png|.svg` is served from
  here.
- **Design chat.** `precis_se.web.design_turn` is the turn engine for se
  designs only; the parts for other kinds were removed. precis-mcp keeps its
  own engine for `structure`.
- **Guides.** Besides the `precis-se-*-help` guides the package carries the
  five that teach what only it serves: `precis-hexfold-help`,
  `precis-hexfold-probe-help`, `precis-hexfold-seams-help`,
  `precis-workspace-help` and `precis-workspace-mol-help`, unchanged from
  precis-mcp.
- **Tests.** `scripts/test` runs the suite in precis-mcp's dev container
  against a precis-mcp checkout named by `PRECIS_MCP_DIR`. The database
  fixtures come from precis-mcp's pytest plugin `precis.testing`. The test
  files that mixed se tests with tests of precis-mcp keep only the se tests;
  `SPLIT-NOTES.md` lists them.
- **Checks.** `scripts/ci` holds the checks that need no container and no
  database, one step each: lint, the build, the built wheel against
  `pyproject.toml` (`scripts/check_wheel.py`, which installs nothing and
  refuses a requirement on precis-mcp without a lower bound), an install of
  the wheel into a fresh environment, a load of every entry point with a
  look into precis-mcp's registries (`scripts/check_entry_points.py`), and
  the tests that need no database and are not slow.
  `.github/workflows/check.yml` calls these steps, so a `v*` tag runs them
  before it publishes. The tests that need a database run only under
  `scripts/test`.

## 0.0.1 (3 Dec 2026)

The name and the publishing path: a tag `v*` runs the checks, builds the wheel
and the sdist, refuses a tag that is not the version, and publishes through
PyPI's trusted publishing in the environment `pypi`. No code.
