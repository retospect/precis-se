# SPLIT-NOTES — precis-se, phase 1 (move)

Source: precis-mcp commit `018eb3def9d1ef60c29140c8bcb7a80f8566a448` (origin/main at the time, 5 Dec 2026).
The files on this branch (`import/from-precis-mcp`) are that commit's se files,
copied unchanged, each at its original relative path (`src/precis_se/**`
including its 28 migrations, `src/precis/mcpd/kinds/se.py`,
`src/precis_web/routes/...`). `main` is the placeholder commit; `pyproject.toml`,
`LICENSE`, the workflows and `.gitignore` are the placeholder's and untouched.
git filter-repo was refused in the agent's sandbox, so file history was not
carried over: use `git log <path>` in precis-mcp at the commit above.
precis-mcp side: branch `split/pcb-se-out`, worktree a checkout of that branch.

**Nothing here imports or runs yet.** That is the next agent's job.

## What moved

- `src/precis_se/**`: 143 Python files before the split plus the migrations;
  `src/precis/mcpd/kinds/se.py` (wrapper); web: `precis_web/routes/blocktree_view.py`,
  `routes/se_flow.py`, `routes/se_print.py`, `blocktree_svg.py`, `blocktree_3d.py`,
  templates `templates/blocktree/`, static `se-*.js`, `blocktree-3d*`.
- Skills: `precis-se-*-help.md`, `se-design.md`, the `se-design` Claude skill, the
  skill eval. Docs: four se backlog files. Scripts: two `se_*_smoke.mjs`.
- 204 test files (all that import `precis_se` or a moved module, plus the ones
  named for se), the data files only they reference.
- `src/precis_web/design_turn.py` and `src/precis_web/routes/structure_package.py`:
  the PRE-SPLIT originals. precis-mcp keeps both in reduced form (`design_turn`
  serves `structure` only; `structure_package` lost its `/se/{slug}/package/...`
  route). The se chat engine and the se package route must come from these
  copies, as part of this package.

## Deviations from the contract

- `design_turn.py` did not move: `structure` (a core kind) uses it. The se (and pcb)
  branches were cut out of the core copy; here is the original.
- `precis_web/blocktree_svg.py`, `blocktree_3d.py`, the blocktree templates and static
  files moved too (only `blocktree_view` used them).
- `se_capabilities.json` and `se_profiles.json` STAY in the core (`design_tree.py`,
  `cad/printability.py` read them).
- `packaging/geom/precis_se/` (the precis-geom wheel's stub of this package) and
  `tests/workspaces/test_geom_wheel_imports.py` (stays, names `precis_se`) are
  untouched; the wheel still wants `precis_se.atomic.generators` and
  `surface_target`.

## Do first (known breakage)

1. `precis_se` imports `precis_geom.pcb_shape` (`board.py`) and `precis.pcb.export`
   (`persist.py`): optional dependency on `precis-pcb` (guard with a clear refusal
   when it is absent).
2. `precis_geom.mol.generate/library/decorator` used to import
   `precis_se.atomic.generators` directly. They now go through
   `precis_geom.mol._generators`, which this package must feed: call
   `precis_geom.mol._generators.register(GENERATORS, GeneratorError, terminate_open_edges)`
   at the end of `precis_se/atomic/generators/__init__.py` (the registry loads the
   `se` handler entry point lazily when nothing is registered, so importing it is
   enough).
3. Register in `pyproject.toml` (placeholder today): `precis.handlers` (`se`),
   `precis.job_types` (`se_propose_atomic`, `se_simp`, `se_manufacture`,
   `hexfold_relax`, `se_pocket_realize`: the exact module paths are in precis-mcp's
   `pyproject.toml` at the source commit), `precis.migrations` (`precis_se`: keep this
   namespace, 28 files applied in production), `precis.handle_codes` (`se`),
   `precis.skills`, `precis.mcpd_kinds` (`se`), `precis.web` (the routes above, with
   `add_template_dir` and `add_static_dir`; the templates and `se-*.js` expect
   `/static/...`, now `/ext/<name>/...`).
4. `precis_web.routes.blocktree_view` imports `design_chat` and `design_turn`: the
   chat for se needs the original `design_turn` kept here.
5. The `chain` extra (`ViennaRNA`) belongs to this package now; the core
   `pyproject.toml` still lists it (not touched).
6. `scripts/viewer_check.py` and `scripts/_gr514251_rebuild_unicycle_c1.py` in
   precis-mcp import `precis_se`; not moved, not edited.

## Which way this goes (read first)

The core's seams below were built on the assumption that this package would be an
in-process precis plugin (entry points, `Store.attach_ops`, handler hooks). After the
branch was cut the owner said he is happy to use just the mcp-dispatch interface, with
state in files, even as a separate server: the likelier shape is a stand-alone
mcp-dispatch plugin package on the pattern of precis-static (entry-point group
`mcp_dispatch.plugins`, no import of `precis`). The core therefore does NOT carry
a hook for anything that was cut after that message: those branches were simply removed
(see the list in precis-mcp's report: design_turn's se and pcb branches, the se
package route, ...). Treat the "seams" table as what exists in precis-mcp today, not
as a recommendation; which of them stay is decided in precis-mcp phase 2. Seams that
nothing in precis-mcp uses: `precis.mcpd_kinds`, `precis.web`, `Store.attach_ops`.
Seams that only this package would use: `kind_hook`/`iter_kind_hooks` and the hooks
in `hooks.py`, `precis_geom._board`, `precis_geom.mol._generators`.

## The seams the core now offers (as built, phase 1)

All are in the precis-mcp branch `split/pcb-se-out` (worktree a checkout of that branch, head `ed08f35d358d59fd838b262d19c48ab4ee987aac`).
Install it beside this package with `uv pip install -e <checkout of that branch>` (or
`uv add --editable`); nothing is published.

| Seam | Group / API | Signature | Example entry |
|---|---|---|---|
| kind handler | entry-point group `precis.handlers` | name = `pkg.mod:HandlerClass` (a `precis.protocol.Handler` with `spec: KindSpec`, `__init__(self, *, hub)`) | `pathway = "precis_pathway.handler:PathwayHandler"` |
| job types | `precis.job_types` | name = `pkg.mod:SPEC` (a `JobTypeSpec`, or a factory returning one) | `autocatpath_seed = "precis_pathway.seed_job:SPEC"` |
| migrations | `precis.migrations` | name (the ledger namespace) = `pkg.migrations` (a package of `NNNN_name.sql`, forward-only) | `autocatpath = "precis_pathway.migrations"` |
| skills | `precis.skills` | name = `pkg.skills` (a package holding `*.md`; core slugs win a clash) | `precis_pathway = "precis_pathway.skills"` |
| CLI | `precis.cli` | name = `pkg.cli:COMMANDS` (a sequence of `precis.cli.registry.Command`) | `pathway = "precis_pathway.cli:COMMANDS"` |
| handle codes | `precis.handle_codes` | name = `pkg.handles` (module) | `pathway = "precis_pathway.handles"` |
| call-form wrapper | **new** `precis.mcpd_kinds` | name (the kind) = `pkg.mod:WrapperClass` (an `mcp_dispatch.Plugin`, like the classes in `precis/mcpd/kinds/`); built-in `KINDS` wins a clash; read by `precis.mcpd.kinds.plugin_kinds()` / `all_kinds()` | `se = "precis_se.mcpd:Se"` |
| web routes | **new** `precis.web` | name = `pkg.web:register`, `register(app: FastAPI) -> None`, called once after the core routers by `precis_web.app.create_app` through `precis_web.plugins.load_web_plugins`. Helpers in `precis_web.plugins`: `add_template_dir(path)`, `add_template_filter(name, fn)`, `add_static_dir(app, name, path)` (serves at `/ext/<name>`) | `se = "precis_se.web:register"` |
| store operations | `precis.store.Store.attach_ops(mixin, *, prefix=None) -> list[str]` | call once at import of the package `__init__` (every entry point imports it first). Copies every attribute of the plain mixin class onto `Store`; refuses a name the core or another plugin owns (`TypeError`); `prefix` restricts public names. | `Store.attach_ops(PcbMixin, prefix="pcb_")` |
| optional handler methods | `precis.dispatch.kind_hook(kind, name, *, hub=None)` and `iter_kind_hooks(name, *, hub=None)`; the hook list and call shapes are in `precis.protocol.KindHooks` | `staticmethod`s (or classmethods) on the handler class, callable with no Hub | `PcbHandler.drc_clean_verdict(store, ref_id, *, board) -> (bool, str)` |
| auto-check evaluators | hook `auto_check_evaluators() -> {type: evaluator}` on any handler (merged by `precis.workers.auto_check_evaluators.evaluators()`; core types win) | | |
| test fixtures | `pytest_plugins = ["precis.testing"]` in the top `conftest.py` (see below) | | |

`precis.testing` gives a plugin repository the database fixtures precis-mcp's
own suite uses: `store`, `hub`, `hub_no_embedder`, `runtime_with_store`,
`fresh_db`, `drop_public_objects`, plus the session clone of the
`precis_test` template database and the environment pins. It reads
`PRECIS_TEST_PG_URL` (database name must start with `precis_test`), builds the
template from the core migrations plus those of every plugin installed in the
interpreter (so install this package first and its tables are in the test
database), and keeps its cached schema dump in the current directory
(`PRECIS_TEST_ROOT` overrides). Run it the way precis-mcp does: a Postgres
with pgvector, btree_gist and pgcrypto reachable at `PRECIS_TEST_PG_URL`.
Helpers mirrored from precis-mcp's `tests/conftest.py`: `id_of`, `denonce`,
`unframe`, `record_handle`, `chunk_handle`, `PG_TEST_DSN`, `MIGRATIONS_DIR`,
`_active_dsn`. They are importable from `precis.testing` (private names too).

## What the core does when this package is not installed

- A `get` of a ref of a kind with no handler answers `<kind>:<slug> (<handle>) —
  <title>` and `kind not installed on this server; data intact`
  (`precis.runtime.dispatch.PrecisRuntime._absent_kind_get`).
- Queued job rows whose `meta.job_type` has no installed spec are not claimed
  (SQL gate in `claim_executor_jobs`), and each process logs one status line
  per six hours naming the types and row counts.
- The migrator ignores applied ledger rows and tables of a plugin it does not
  know; the fresh-database baseline loads without any plugin.
- The sealed migrations in `src/precis/migrations` stay in the core,
  including the pcb ones (15) and the se ones that live there (6). New
  migrations of this package go in its own `migrations/` package under its own
  namespace.

## Vendor catalogue modules that stayed in precis-mcp (`precis.vendor`)

These modules of the former `src/precis/pcb/` stay in the core (the kinds
`part`, `datasheet` and `component` use them). Import them from their new path:

| Was | Now |
|---|---|
| `precis.pcb._http` | `precis.vendor._http` |
| `precis.pcb.catalog` | `precis.vendor.catalog` (also holds `lcsc_id`, formerly `precis.pcb.rows.lcsc_id`) |
| `precis.pcb.jlc_api` | `precis.vendor.jlc_api` |
| `precis.pcb.jlc_library` | `precis.vendor.jlc_library` |
| `precis.pcb.datasheets` | `precis.vendor.datasheets` |
| `precis.pcb.datasheet_facts` | `precis.vendor.datasheet_facts` |
| `precis.pcb.passive` | `precis.vendor.passive` |
| `precis.pcb.PIN_ETYPES`, `precis.pcb.CAP_DIELECTRIC_RANK` | defined in `precis.vendor` (re-export them from the pcb package root; the copies in `precis_pcb/__init__.py` duplicate them today) |

`rows`, `padplace`, `clearance` and `pose` (named in the contract as vendor
neighbours) were NOT kept: `catalog` needed only `lcsc_id` from `rows`, so the
cut was made there and those four moved with the pcb package.

Store operations: the parts-catalogue ops that lived in `PcbMixin`
(`parts_import`, `parts_bulk_replace`, `parts_search`, `part_row`,
`part_ref_id`, `ensure_part_ref`, `part_footprint_get`/`_put`/`_many`,
`parts_by_mpns`, `parts_in_package`, and the `_parts_update_availability*`
helpers) are now `precis.store._parts_ops.PartsMixin` in the core, composed
into `Store`. The judged-transaction connection context var is
`precis.store._parts_ops.AMBIENT_CONN` (was `_AMBIENT_CONN` in `_pcb_ops.py`);
the pcb mixin must use that one object so board and part reads in one judged
transaction share a connection.

Core callers of `store.pcb_*` that were guarded rather than moved:
`precis/workspace/budget.py` (needs `store.pcb_apply`, refuses with a clear
`BadInput` when absent), `precis/handlers/job.py` (`view='run-files'` needs
`store.pcb_job_run_files`), `precis/bom_nudge.py` (`pcb_items`/`pcb_footer`
and the "used in N other designs" count call `store.pcb_bom_components` /
`store.pcb_part_design_count`; the count is inside a `try`).

