# SPLIT-NOTES: precis-se at 0.2.0

The `se` kind left precis-mcp on 5 Dec 2026. This file says where the code
came from, how it is arranged now, how it meets precis-mcp, what was changed
to make it run, and what is still open. The readme says how to install and
test.

## Where the code came from

precis-mcp commit `018eb3def9d1ef60c29140c8bcb7a80f8566a448`. The first
commit after `main` on this branch (`import/from-precis-mcp`, subject
"import: the se files of precis-mcp 018eb3def, unchanged") holds that
commit's se files unchanged, each at its old path. File history was not
carried over: read it in precis-mcp with `git log <path>` at the commit
above. `main` is the placeholder commit and holds no code.

precis-mcp's side of the split is its branch `split/pcb-se-out`. This package
was made to run against that branch while it was still being written (the
last full run began at its commit `125a1f159` and ended at `a60081ae9`).
precis-mcp 9.0.0 is the release that carries that branch; it is the lower
bound in `pyproject.toml`.

## How the files are arranged now

Everything ships in one import package. What moved after the import:

| At the import | Now |
|---|---|
| `src/precis/mcpd/kinds/se.py` | `src/precis_se/mcpd.py` |
| `src/precis/data/skills/precis-se-*-help.md`, `se-design.md` | `src/precis_se/skills/` |
| `src/precis/data/skill-evals/precis-se-dtree-help.yaml` | `src/precis_se/skill_evals/` |
| `src/precis_web/routes/blocktree_view.py`, `se_flow.py`, `se_print.py` | `src/precis_se/web/routes/` |
| `src/precis_web/routes/structure_package.py` | `src/precis_se/web/routes/se_package.py`, cut to the se route |
| `src/precis_web/blocktree_svg.py`, `blocktree_3d.py` | `src/precis_se/web/` |
| `src/precis_web/design_turn.py` | `src/precis_se/web/design_turn.py`, cut to the se kind |
| `src/precis_web/templates/blocktree/` | `src/precis_se/web/templates/blocktree/` |
| `src/precis_web/static/se-*.js`, `blocktree-3d*` | `src/precis_se/web/static/` |

Five guides came over from precis-mcp after the import, unchanged, because
they teach what only this package serves: `precis-hexfold-help`,
`precis-hexfold-probe-help`, `precis-hexfold-seams-help`,
`precis-workspace-help` and `precis-workspace-mol-help`.

The wheel carries `precis_se` only: 151 Python files, 26 migrations, 27
guides, 7 templates, 6 static files, one eval file and `py.typed`.

## How the package meets precis-mcp

Through entry points (the table is in the readme) and through one registry
call. Nothing in precis-mcp imports `precis_se`.

- `precis.handlers`, `precis.job_types`, `precis.migrations`,
  `precis.skills`, `precis.handle_codes`: as `precis_pathway` uses them.
- `precis.skill_evals`: the directory `precis_se/skill_evals`. precis-mcp's
  `load_cases()` reads it after its own cases.
- `precis.mcpd_kinds`: `precis_se.mcpd.Se`, the class that was
  `precis.mcpd.kinds.se.Se`.
- `precis.web`: `precis_se.web.register(app)` adds the template directory
  (`precis_web.plugins.add_template_dir`), the static directory
  (`add_static_dir`, served at `/ext/se`) and four routers.
- `precis.cli`: the rows of `precis_se.cli.COMMANDS`, one for the command
  `precis se` (`export-documents` and `load-documents`). A row names its module,
  which is imported when the command is asked for.
- `precis_geom.mol._generators.register(...)`, called at the end of
  `precis_se/atomic/generators/__init__.py`: it gives `precis_geom.mol` the
  molecule generators it used to import from here.

Seams of precis-mcp that this package does not use: `Store.attach_ops` (the
package has no store mixin; what it asks of the store is in the next
section), the handler hooks of `precis.protocol.KindHooks` (all seven serve
pcb) and `precis_geom._board`.

## What the package asks of its host

What the kind needs where it runs, apart from the host's needs below, is
declared in `precis_se.needs`, in the shape of pcb's module of the same name:
its documents (`Documents("se")`), the settings `designs_store`
(`PRECIS_SE_DESIGNS`), `relax_checkpoints` (`PRECIS_RELAX_CKPT_DIR`), `node`
(`PRECIS_NODE`) and `propose_atomic_model` (`PRECIS_SE_PROPOSE_ATOMIC_MODEL`),
and the secret `scratch_database` (`PRECIS_DATABASE_URL`, read by the
developer command `scratch-import`). The three classes are defined there until
mcp-dispatch's mechanism for needs exists. No other module reads the
environment, and importing `precis_se.needs` loads the standard library alone
(`tests/test_se_needs.py`).

`precis_se.host` names what the package needs from outside itself. Its fifteen
needs have 112 named operations.

| Need | What it is | Operations |
|---|---|---|
| `designs` | the package's own designs: the record of a design, its tree, its workspace import runs, a unit of work on one design, bindings across designs and ray digests | 21 |
| `references` | read a namespaced document at its current or a held revision | 1 |
| `history` | revisions, checkpoints and branches of a design | 13 |
| `states` | the states and transitions of a design's blocks, and its scenario | 13 |
| `records` | things of other kinds, found by kind and slug or id | 10 |
| `kinds` | search other kinds by query, returning handles, titles and excerpts in ranked order | 1 |
| `structures` | atoms: the structures a block or a port binds, including saves with generated metadata and tags | 7 |
| `cad` | cad designs and the fields computed on them | 5 |
| `catalogue` | components, boards, materials, measurands, findings of the design tree | 10 |
| `hexfold` | catalogue rows keyed by environment | 3 |
| `links` | links and tags between records | 9 |
| `text` | chunks of text, search, drafts, the files of a workspace | 10 |
| `chat` | read a design’s transcript, check ownership and append a turn | 3 |
| `jobs` | queue work, record a completed job and query lane budgets and waiters | 4 |
| `models` | ask a language model or embed a search query | 2 |

Under precis-mcp, `PRECIS_SE_DESIGNS` selects the store for `designs`,
`history`, `states` and `hexfold` each time one of these needs is accessed.
Unset, empty and `sql` use the SQL adapters. With `documents`, precis-mcp
supplies the se namespace's documents and numbered things by registering
`precis_se.host_precis.use_documents(factory)`. `PrecisHost.documents()`
calls the factory with the precis-mcp store. Until precis-mcp installs it,
those needs raise `NotSetUp` in document mode. Loaded trees use the
same precis-mcp host for records, structures, cad and the other needs.

The document setting also fills `references.read(path, revision=None)` for
the se namespace. SQL leaves this need unfilled. An ordinary block’s
`designs/<slug>/needs/<uid>.json` records its own envelope, local bounding
box and effective ports in metres. A save publishes changed needs and removes
obsolete ones in its design unit. They move with the other side documents
when a retired design gives up its slug. The `implements` edit records the
public path `se/<slug>/needs/<uid>.json` and revision in the implementing
design’s metadata. Loads read each need live for the validator.

Both design stores offer `designs.creation` and `designs.mutation`.
The host opens the connections for job lane queries, checks a chat’s owner
in the same unit that appends its turn, and saves a structure, its position-bound
metadata and its tags together. Scratch import uses `jobs.record` for its run
record. Workspace import computes the tree and file changes first. Dry runs
end there, including fork previews. Each host write goes through its need.
A retry finds the workspace folder and reuses or restores its files and bound
geometry by slug. On SQL the design's advisory lock spans planning and the
independently committed host writes. The tree with its ray digests, scenario,
workspace metadata and run then commit in one design mutation or fork creation.
On documents that unit publishes the design documents in one apply. The
host assigns a fork its number at apply, after which se can index its links.

The package calls `host_of(handle)` in 331 places across 52 modules. A
`Host` passes through unchanged. The precis-mcp adapter wraps a store or,
when given a hub, keeps the hub beside its store. Either handle can
record a job and ask a language model. The hub is needed to search papers,
queue a job and embed a query. A hub without an embedder returns `None` for the
vector. A document host fills neither `jobs` nor `models`, also behind a
hub: a hub whose store is a host gives that host. An unfilled operation
raises `NotSetUp`, and `fills(...)` says beforehand whether the host fills
it. `models.embed` is to go when the search of precis-mcp takes the words
of a query and embeds them itself.

The literature view asks `kinds.find` for up to ten papers. When the host
cannot search papers, the view shows the generated query, an availability
notice and the same hand-search hint it gives for an empty search.
Design chat records turns through the host’s `chat` need and applies edits
through the se handler. On a host without chat the web route displays a refusal.
The scratch importer's optional design view, the page that saves a note
and the taxon lookup for a measurand each construct a hub from a store
to use a handler. These three calls are counted in `HANDED_ON`.

`tests/test_se_host_routing.py` reads the source of the package and holds
this, each as an exact table: an attribute of a store is read in the adapter and in the SQL store of
designs (and, each pinned with its reason, in `completion.py`,
`scratch_import.py`, `export_documents.py` and `cli/se.py`); no store
operation is named anywhere else; SQL is run in five modules (`persist.py`,
`completion.py`, `catalogue_sql.py` for the package's own table,
`export_documents.py` for the export, and the adapter).

### Two stores of designs

`designs` has two implementations, held to the same tests
(`tests/test_se_design_stores.py` and `tests/test_se_uses_stores.py`):

- `precis_se.persist`: the rows of the `se_*` tables. Unchanged in what it
  does.
- `precis_se.design_documents`: one JSON document per design, written
  against `precis_se.host.Documents` and nothing else.

`Documents` is the `DocumentStore` interface from `mcp-dispatch-store`.
A name is a relative path of lower-case segments. A name ending in
`.json` holds a JSON value. Any other name holds bytes. A document's
revision is the lower-case SHA-256 hex digest of its bytes or
its canonical JSON encoded as UTF-8. JSON string values and keys with
surrogate code points are refused. A write or restore that would put
`a` beside `a/b.json` is refused in every store, so that any set of
documents can be kept as files. The check includes documents present
before the unit and other names written or restored in the unit. Every
write, delete and restore names what it expects to replace in `expect=`.
It takes a revision, `None` for a document that must not exist yet, or
`ANY`. `apply` checks the whole unit before anything changes. The store
says with `atomic` whether a unit survives the death of the process whole.

`versions(name)` lists states newest first, with their revision, UTC time
and author when known. `read(name, revision)` reads a held state and
`restore(name, revision, expect=...)` makes it current again. An unavailable
revision raises `DocumentMissing`. `MemoryStore` has `history=True` and
keeps earlier states, including a removal with revision `None`. Restoring
the current revision checks the expectation and adds no entry.
`DirectoryStore` keeps files under a root, with JSON spelled so that a
diff shows a change. It has `history=False` and lists only the current
file, with its modification time and no author. It used to wait indefinitely
for another writer. It now raises `TimeoutError` after waiting 30 seconds.

The store package uses only the standard library and carries its own
contract, `mcp_dispatch_store.testing.check_store`; the copy of the
contract this package kept beside precis-pcb's is gone. Here it runs against the memory store, the directory store and the
logging store used by the design tests. A store over database records can
use the same interface by taking the revision from the content of each record.

`designs.creation` writes a new design, its first tree, and everything
staged with its token in one unit. On documents, the apply also moves any
retired holder of the slug and its side files aside. Each write expects
the revision it replaces. Every save reserves new block uids in a write of
its own before publishing the tree: an interrupted unit leaves uids no
block has, and two designs saved at once do not refuse each other. A competing claim on the slug raises `Conflict`
and discards the staged writes. The slug is one lower-case folder segment,
with `by-id` and `index.json` reserved.

Inside creation the record has a provisional number on documents. After
the unit, put, pin and the workspace fork look up the assigned number with
`designs.find(slug)`. Put checks tags and untags before writing the design,
then applies them through the host. A workspace fork keeps its origin in
`meta.forked_from`, with the source design's path and revision (null on
SQL). The host adds the `derived-from` link after commit. If tagging or
linking fails, the answer names the missing change and the design stays saved.

`DocumentHost` also fills `history` and `states`. Both share the unit of
work of one design. Under `designs/<slug>/` the store writes the
content first, then the documents that name it.

- `revisions/<N>.json` is written once, expecting the name to be free.
  It holds `format` (1), `rev`, the verbatim `ops`, the chat `turn` when
  given, `created_at`, `headline`, `envelope_revision` and `state`.
  The state is the SHA-256 revision of `design.json` as saved. The
  checkpoint named `rev-<N>` has id N.
- `history.json` holds `format` (1), `checkpoints` by label,
  `next_checkpoint`, the `envelope` log and the design's `branch` or
  null. A named checkpoint holds its id, state, envelope revision,
  headline, reason, author (`set_by`) and time. Its id counts down from
  −1 and stays with the label when it is replaced. An envelope log entry
  holds the revision, reason, block uid, author and time.
- A branch has the id of its design and names its parent by slug.
  Listing branches reads the history documents and translates the slugs
  to design ids. A new branch inherits the envelope log and a verbatim
  copy of `states.json` when present. The copy counts envelope entries,
  declared states, transitions, current states and scenario links. They
  keep their timestamps. The branch's own save history starts empty.
  A branch that already has states or a scenario of its own refuses the
  copy; the SQL side adds the rows that do not collide.
- `traces/op.json` holds the frames minted by ops. A save with new frames
  extends this trace in the same unit as `design.json`.
- `traces/runs/<N>.json` holds the manifest and optional trace of one
  workspace import. Runs count up from 1. A job's trace is read through
  the design that kept the run; the SQL side keeps it on the job's record,
  where any design finds it. The record of a bound structure or cad design
  learns which op frame last wrote its block only where the host keeps
  records. Workspace imports keep their replayed ops in the design trace
  and keep the imported run as the provenance on the bound records.
- `states.json` holds `format` (1), `blocks` by uid and the design's
  `scenario` or null. Each block holds its declared states in name order,
  its directed transitions in endpoint and driver order, and its current
  state or null. Current states and scenario choices keep the author and
  time. Replacing a declaration keeps the derived pose of a surviving
  state and drops edges to or from a removed state. To remove the current
  state, first pose the block in one it will keep.

The read-only scenario library is `scenarios.json` beside the designs
folder. It holds `format` (1) and a `scenarios` list, each with its
service environment or null. Without this document the host uses the
database presets: `prototype`, `small_batch` and `mass_production`.
`tests/test_se_states_stores.py` compares the presets with the seeded
database and runs the state operations on the three stores.

The document host fills `hexfold` with one document per environment hash
at `catalogue/<key_hash>.json` beside the designs folder. Each holds
`format` (1), `zone`, `key`, `row`, `source`, `hexfold_version` and
`updated_at`. A put writes its rows in one document-store unit. An existing
row stays unless the caller forces the write. A row is shared by every
design, so it is available at once and survives a failed design mutation.
The SQL host includes the same put in the caller's transaction when given.

The checkpoint list gives both kinds of label, newest first. Loading a
label reads `design.json` at the named revision and rebuilds the tree as
a normal load does. A state the store no longer holds answers `None`.
On a directory even a header edit can put the old state out of reach.
A unit can publish one version of a given document. If it records two
different trees and the first tree was never stored, the unit is refused.
Named checkpoints on documents reserve the positive `rev-N` labels
that the handler already reserves for saves.

The `undo` edit op stages a document-store `Restore` of `design.json`
against the version read by the mutation. The same apply records the undo
as a new save, so another undo can return to the state it replaced. Published
needs follow the restored tree. Block states keep their current values. The revisions
view checks the store's held versions. Pre-port saves have no document
state, and directory and SQL stores have no design version history.

The host gives a design its number and keeps one record of it, the thing.
se hands the host its namespace (`design_documents.NAMESPACE`): after every
unit of changes the host asks which design each changed document belongs to
and how to describe it, and no document of se carries the number of its
design. `design.json` carries an identity minted at creation instead. When a
new design takes the slug of a retired one, the retired `design.json` moves
to `by-id/retired-<identity>.json` and its history, states and traces to
`by-id/retired-<identity>/`, in the same unit that writes the new design.
From then on it is listed with the retired designs and read by its path, and
is no longer found by its number. A branch names its parent by path plus
revision, never by number.

Every test with the `designs` fixture runs on both stores, the document
store without a database, in memory and as files in a directory. The
tests that take `store` put the same saves
into both and compare what each gives back, as trees and as JSON text. What
a save changes in a tree (the order of blocks, notes and domains, the
sorted ends of a connect, the time of a note, what counts as nothing, which
numbers are floats) is `persist.saved_json`; the rule by which a block
keeps or gets its uid is `persist.assign_uids`. Both stores use the two.

Both stores find the live designs that bind a record by block, or a
structure by port. After a relax, the host uses this lookup to refresh the
rays on blocks bound to that structure. The digests change in the design's
unit of work without recording a design revision. On a database without
`se_rays`, the SQL host answers false for `fills("set_ray_digests")` and
re-observation returns an empty list before looking up designs.

Retiring a design also retires the structures that only it bound. The
SQL store checks for other bindings in the transaction that retires the
design. The document store writes the retired design first, then checks
the remaining designs and asks its host to retire each unshared structure.
These writes are separate units of work. If a call fails, the design and
any structures retired before the failure stay retired. A host that
cannot retire records keeps the structures. With `records.get` it reports
`STRUCTURE_STAYS` for the live structures it finds. Without a lookup it
knows of no structure and names none.

The docstring of `precis_se.design_documents` lists where the document
store differs and what it does not keep: the uid of a block
of another design that a template names, structure completion state, and a
unit of work over more than one design. Its completion snapshot reads one
revision of the design document and marks structure bindings on blocks and
ports as dangling. The search index is the host's: it
reads the card that `describe` hands it.

### The export of the SQL store

`precis_se.export_documents.export(store, documents)` writes every se
design of a database, live and retired, into the layout of a database
installation (`se-designs/1`), each with the id it had.
`precis_se.load_documents.converted` turns that layout into the one the
document store reads: numbers out, identities in, displaced designs under
`by-id/retired-<identity>`, branch parents as paths. Run
`precis se export-documents --root DIR` to write the export, or use
`--dry-run` to see the report alone. Keep the export before retiring the
11 `se_*` tables.

The operator uses `precis se load-documents --source EXPORT --to RESTORED`
to rehearse the load and `--check-only` to verify it again. In production,
`load(source, host_store)` submits all converted writes with an absence
expectation in a single apply. A host that needs to seed its existing
thing numbers can obtain the `Adopt` rows from `converted(source)`.

`check(source, host_store)` compares revisions and names (A), placement,
identity and index (B), legacy number fields and paths (C), side document
counts and branch parent paths (D), and library content and archive
exclusion (E). A specific finding takes precedence over a generic revision
mismatch on the same document. JSON revisions cover canonical JSON. For
two directories, the library check also compares the JSON files byte for
byte. A branch recorded without a parent keeps its null parent.

What a design gets:

- `<slug>/design.json`: the record, the card and the tree in the form a
  save keeps. A retired design has its record and no tree, as the SQL
  store reads it; the tree it had is not rebuilt from its retired rows.
  The rows are in its archive.
- A retired design whose slug a later design took has no slug in the
  database. It is at `by-id/retired-<id>.json`, the index names that
  folder for its id, and it is found by its id.
- What the document host reads beside the tree is written in its form
  (`precis_se.archive_documents`), under the slug or under
  `by-id/retired-<id>/`:
  - `revisions/<rev>.json`, one per row of `design_revisions`, with the
    headline and the envelope revision of the checkpoint the row names
    and `state: null`. The tree of an old save (the `payload` of its
    checkpoint) stays in the archive: an old save is listed, loading it
    answers nothing, and undo starts at the port. A new save takes the
    next number.
  - `history.json`: the checkpoints no save names, numbered -1, -2, ...
    in the order of their old ids, each with `state: null`; the envelope
    revisions; the branch, which names its parent by folder and its
    parent branch by the design that owns it. A checkpoint labelled
    `rev-N` that no save names is kept as `archived-rev-N`, because
    `rev-N` is the label of save N.
  - `states.json`: the states, transitions and current state of each
    block, and the scenario the design is linked to.
  - `traces/op.json`: the first stored trace whose root frame is the op
    root. `traces/runs/<n>.json`: one per import manifest, with the trace
    stored right after it; a trace with no manifest before it is a run
    with an empty manifest. The runs are numbered in the order of the
    chunks, and a time that would not come after the one before is moved
    on by a microsecond, so the newest is found as the database finds it.
  - Structures are not exported and there is no code for them: a block
    bound to a structure names it, and the structure is made again in
    the new layout.
- `<folder>/archive/<id>/rows/<table>.json`: every row of the design,
  retired rows too, with all columns, from the 10 `se_*` tables that hang
  on a design and the 10 `design_*` tables of precis-mcp that are keyed
  by one. Four more `design_*` tables hold a vocabulary that no design
  owns (scenarios, the load cases of a scenario, service environments,
  load cases): a design gets the rows that its own rows name.
- `<folder>/archive/<id>/ref.json`: the row of the record, its
  identifiers, its tags and its links. A link names its other end by id,
  kind, title, slug and handle, and the other record is not exported.
- `<folder>/archive/<id>/chunks.json` and `blobs/<chunk id>.bin`: every
  chunk on the record (the card and the op trace among them), and the
  bytes of a chunk that has some.

Beside the designs folder, `catalogue/<key_hash>.json` holds one catalogue
row and `scenarios.json` holds every scenario with its service environment.
The full catalogue stays in `archive/rows/se_hexfold_catalogue.json`.
The report in `archive/export.json` counts the documents and lists what
only the archive holds. Each archive uses the design id because a folder
can hold more than one design. The document store does not read the archives.

The index of the designs is the last document written, so an export
that died reads as a store without designs. An export goes to a place of
its own: one that has a document under the folder of the designs, under
`archive` or under `catalogue`, or that has a `scenarios.json`, is
refused, because the copy is of one moment and documents of an earlier
run would stay among it. What an export that died left is removed and
the export run again.

The ids go on from the database: the next design id comes after every
record id there, the next block uid after the sequence of the uids and
after every uid a block row holds.

No design is left out for its name. The SQL store takes any text for a
slug and the document store one lower-case segment. A slug that cannot
name a folder is changed (lower case, every other character a `-`, the
id added when the result is taken or still no name), and the design says
what it was (`slug_was`). A live design without a slug gets one the same
way.

What the export does not copy, it names. The report and
`archive/export.json` list, and the command ends with status 3 for:

- a table `se_*` or `design_*` of the schema that the export does not
  know;
- rows of an `se_*` table that hang on a record that is not an se design;
- a live design whose tree could not be read. Its record and its rows are
  exported all the same.

The rows of other tables that point at a design or at one of its chunks
stay with precis-mcp. The report counts them by table and column and
does not fail for them. A column points at a record when it is a foreign
key to `refs` or `chunks`, or a whole-number column named as their key is
(`ref_id`, `parent_ref_id`, `chunk_id`): not every table declares the
key.

The export reads in one read-only transaction at repeatable read, so the
copy is of one moment, and the command opens the database with
`default_transaction_read_only=on`: PostgreSQL refuses a write on that
session.

`tests/test_se_export_documents.py` fills a database through the SQL
store (live designs, a second save, a retired design that keeps its slug
and one that lost it, history, scenario and state rows, a tag, links both
ways, a chunk with bytes) and holds: the document store over the export
answers what the SQL store answers for every design; every row of every
table is in the archive of exactly one design; the tables of the export
are exactly the tables `se_*` and `design_*` of the schema; an edit, a
new design and a slug taken from a retired design go on from the export
without the database; the report without writing is the report with
writing.

### The views that read only a tree

`handler.py` was one module of 9,848 lines. It is cut in two by one line,
whether a statement needs a host:

- `precis_se.tree_views` (4,064 lines, 99 functions): what the handler
  shows of a tree it is given. No function there names a store, a hub, a
  unit of work or a host, or calls one that does. It imports the kernels
  and the other modules of the package; of `persist` it uses
  `tree_to_json` only.
- `precis_se.handler` (5,932 lines): the class `SeHandler` and the 25
  functions that read a record, a structure, a state or a finding besides
  the tree.

The cut moved every statement unchanged and in its order, so `tree_views`
is not ordered by subject. `tests/test_se_host_routing.py` holds both
sides: the tree views name no host, and a function at the top of the
handler that reads only a tree fails the test.

### What is left before the package runs without precis-mcp

- **Functions of precis-mcp that take the handle.** 32 calls give the
  handle to 17 functions that have no operation in `precis_se.host`.
  Of these calls, 16 find a record by what a caller wrote, three handle
  links and placement, one yields a job claim, and 12 do other work.
  The table `HANDED_ON` in `tests/test_se_host_routing.py` counts each
  one and fails when a count changes.
- **What goes around the handle.** The hub is still named in three modules
  outside the adapter. The handler gives the literature view its host.
  The design chat and pages use the hub for conversations and se edits.
  The table `AROUND` counts those
  mentions, including the handler giving the hub to `host_of`. Its counts
  for direct job submissions, model requests and embedder reads are zero.
- **Imports.** 700 import statements name modules of precis-mcp or of
  hexfold: the cad kernel (`precis.cad`, 200 in 51 files),
  `precis.structure` (68 in 26), `hexfold` (76), `precis.utils` (63),
  `precis.errors` (47), and the rest listed under "What stayed in
  precis-mcp and this package needs".
- **A host of documents keeps designs, history, states and the hexfold catalogue.** `DocumentHost`
  fills all of `designs` and all 13 operations
  of each of `history` and `states`. It fills all three operations of `hexfold`.
  Its creation and mutation units cover the design, its history, its traces,
  the states of its blocks and its scenario. A workspace import with code
  files also needs host operations on records, text and links. Bound blocks
  need the corresponding structure or cad operations.
  Where the SQL side raises an error class of the database
  driver for a caller's mistake (a design or a parent that does not exist,
  an envelope revision copied twice), the document side raises the same
  class, so a caller that catches it works on either; the classes become
  the package's own when the SQL side goes. The memory and directory stores
  come from `mcp-dispatch-store`. The store over database records is in
  precis-mcp (`precis.docstore`) after its release 9.0.1. Nothing here
  uses it yet.
- **The handler asks a host in most of what it does.** The views that
  read only a tree are in `tree_views.py` (see below). The class
  `SeHandler` and the 25 functions left beside it name a store, and 54 of
  the 58 methods of the class do.

## What was changed to make it run

1. **precis-pcb is optional.** `precis_se.board` and `precis_se.persist`
   imported `precis_geom.pcb_shape` and `precis.pcb.export` at module level.
   Both are now looked up when a pcb-bound block is loaded
   (`board.pcb_shape_module`, `board.pcb_export_module`; the export is
   `precis_pcb.export` now). When precis-pcb is absent the block's derived
   envelope carries `board.NEEDS_PCB` as its `why_not`.
   `tests/test_se_pcb_absent.py` holds that behaviour;
   `tests/test_se_pcb_binding.py` needs precis-pcb and is skipped without it.
2. **The design chat is this package's own.** precis-mcp kept a
   `precis_web.design_turn` for `structure` only. `precis_se.web.design_turn`
   handles se turns through the host’s `chat` need. The precis-mcp adapter
   checks the numeric owner and keeps the existing transcript block format
   readable by both repositories:
   `precis_web.design_chat` of precis-mcp reads se transcripts with its own
   copy. A seam in precis-mcp that takes a per-kind adapter would remove the
   duplicate.
3. **Static files have a new address.** The package's scripts and style
   sheet are served under `/ext/se` instead of `/static`. The templates and
   the two scripts that load each other were changed to match. Files that
   precis-mcp ships (`viewport.js`, `three-r184/`, `three-cad-viewer/`,
   `molecule-core.js`, `molecule-host.js`, `topology-cloud.js`) keep
   `/static`.
4. **The eye link.** `precis_web.eye_nav` draws the link to the eye page of
   a ref on the pages it knows as detail pages. `precis_se.web.register`
   names the two pages of one design with its public call
   `register_detail_endpoint`.
5. **Skill evals.** The one se eval file left precis-mcp's
   `data/skill-evals` for `precis_se/skill_evals/`. precis-mcp finds the
   directory through the entry point `precis.skill_evals`.

## Tests

There are two runners. `scripts/test` runs everything in precis-mcp's dev
container with a database; `scripts/ci` runs what needs neither (below). The
readme shows the use of both. `tests/conftest.py`
loads precis-mcp's pytest plugin `precis.testing` for the database fixtures
and repeats the rest of what the tests relied on in precis-mcp's own
`tests/conftest.py` (two environment pins, the markers, the resets around
each test, the fixtures without a database).

A test tree cannot import another distribution's tests, so these helper
modules are copies of files in precis-mcp's `tests/` (unchanged from
`018eb3def`) and must be kept the same as there: `tests/__init__.py`,
`_fakes.py`, `_flow_hex.py`, `_network.py`, `_node.py`, `_script.py`,
`_tblite.py`, `_timing.py`, `precis_web/conftest.py`,
`workspaces/_script.py`, `workspaces/flow_chamber.py`.
`tests/_quest_roadmap.py` and `tests/_structure_completion_fixtures.py` hold
the few helpers that se tests took from two test modules of precis-mcp.
`tests/_cad_shapes.py` repeats four shapes from precis-mcp's cad tests.
`tests/_host.py` finds the files of the installed precis-mcp that tests read
(guides, static files, and, when precis-mcp is installed from a checkout,
the example files in its source tree).

### Which tests are here

The tests of precis-mcp `018eb3def` that need this package. A test is an se
test when it runs code of `precis_se`, imports it, reads its files or names
the kind `se`. That was measured over a full run of everything that came
over (which functions of `precis_se` each test entered), not read off the
file names. A test that passes without precis-se is a test of precis-mcp and
stays there.

167 test files came over with every test. 40 files held se tests and tests
of precis-mcp side by side. Here they keep the se tests, 276 of 734 test
functions; precis-mcp keeps the others:

| File | Tests at the import | Kept here |
|---|---|---|
| `precis_web/test_design_chat.py` | 10 | 8 |
| `precis_web/test_design_scrubber.py` | 13 | 7 |
| `precis_web/test_se_relax_provenance.py` | 10 | 2 |
| `precis_web/test_structure_file_export.py` | 6 | 3 |
| `precis_web/test_structure_package.py` | 4 | 3 |
| `test_cad_mold.py` | 15 | 1 |
| `test_design_revisions.py` | 9 | 6 |
| `test_design_tree.py` | 22 | 1 |
| `test_design_tree_export.py` | 9 | 6 |
| `test_design_turn.py` | 27 | 24 |
| `test_dev_loop_scratch.py` | 11 | 3 |
| `test_handle_registry.py` | 32 | 1 |
| `test_hexfold/test_sha_goldens.py` | 3 | 2 |
| `test_hexfold/test_sheetnet_decorate.py` | 8 | 1 |
| `test_precis_geom_flow.py` | 19 | 2 |
| `test_quest_roadmap.py` | 66 | 5 |
| `test_skill_ingest.py` | 41 | 2 |
| `test_skill_recipe_pins.py` | 12 | 3 |
| `test_slice_args.py` | 13 | 1 |
| `test_structure_completion.py` | 30 | 4 |
| `test_structure_georelax.py` | 17 | 4 |
| `test_structure_relax_xtb.py` | 14 | 2 |
| `test_units_display.py` | 27 | 12 |
| `test_viz3d_sheetsmooth_parity.py` | 2 | 1 |
| `test_web_design.py` | 5 | 4 |
| `workspaces/test_assembly.py` | 24 | 16 |
| `workspaces/test_flow_player.py` | 3 | 2 |
| `workspaces/test_import.py` | 43 | 42 |
| `workspaces/test_inspect_atomic.py` | 19 | 10 |
| `workspaces/test_mol_check.py` | 12 | 4 |
| `workspaces/test_mol_decorate.py` | 27 | 10 |
| `workspaces/test_mol_examples.py` | 6 | 5 |
| `workspaces/test_mol_relax.py` | 25 | 13 |
| `workspaces/test_python_join.py` | 13 | 11 |
| `workspaces/test_rays.py` | 24 | 15 |
| `workspaces/test_rays_geom.py` | 5 | 1 |
| `workspaces/test_rays_macro.py` | 19 | 18 |
| `workspaces/test_steps.py` | 63 | 8 |
| `workspaces/test_structure_eye.py` | 16 | 11 |
| `workspaces/test_trace_schema3.py` | 10 | 2 |

14 of the 276 came later than the others (3 in `test_mol_decorate.py`, 11
in `test_mol_relax.py`). They call `mol.cap` of precis-mcp, which runs this
package's terminator of open edges through the seam
`precis_geom.mol._generators`, so they fail without precis-se. The first
measurement missed them: a fixture that is set up once for the module ran
the se code, and it was counted for one test only.

Three more files changed in another way:

- `tests/test_measures_se_si.py` went back whole. It tests
  `precis.measures` of precis-mcp.
- `tests/test_dispatch_args_keys.py` checks the `args` keys of every kind
  precis finds. It stays in precis-mcp; its se part is
  `tests/test_se_args_keys.py` here (8 tests).
- `tests/precis_web/test_code_view.py` and `test_code_view_sql.py` test a
  page of precis-mcp (`precis_web/routes/code_view.py`) with se designs as
  data. They are here unchanged until it is decided where that page belongs.

Of the tests that are not kept, these are not tests of the core:

- Four test pcb designs and are precis-pcb's:
  `test_units_display.py::test_group_offset_rot_unit_forms`,
  `workspaces/test_steps.py::test_board_step_round_trips_byte_identical`,
  `workspaces/test_steps.py::test_board_to_batch_without_a_tracer_is_unchanged`,
  `test_dev_loop_scratch.py::test_out_run_emits_a_pcb_manifest`.
- Six test the design chat of the kind `structure`, which precis-mcp serves
  with its own engine: in `test_design_turn.py`
  `test_structure_digest_truncates_past_the_atom_cap`,
  `test_structure_atom_op_proposes_then_apply_edits_in_place`,
  `test_structure_invalid_op_is_an_invalid_proposal`,
  `test_structure_relax_is_not_in_the_vocabulary`; in
  `precis_web/test_design_chat.py`
  `test_structure_turn_proposes_then_apply_edits_in_place`,
  `test_structure_chat_on_a_past_revision_is_refused`. Five tests of those
  two files had a structure half and an se half and keep the se half:
  `test_signature_tables_name_only_real_ops`,
  `test_apply_proposal_regates_the_roster`, `test_empty_message_is_400`,
  `test_chat_on_a_missing_design_is_404`, `test_apply_with_bad_ops_is_400`.

Written for the split: `tests/test_se_entry_points.py` (every entry point
loads; precis sees the kind, the wrapper and the pages),
`tests/test_se_mcpd_parity.py` (the wrapper against the handler, with
precis-mcp's public check `precis.testing.mcpd_wrapper`; precis-mcp's own
parity test walks its built-in wrappers only),
`tests/test_se_pcb_absent.py`, and
`test_design_turn.py::test_another_kind_is_refused_by_name`.

### What each test needs

Every test is marked by what it needs besides this package:

- `db`: the test database. Set from the fixtures of the test.
- `kernel`: it runs code of the computing libraries (the cad kernel and
  `precis.structure` of precis-mcp, `hexfold`, and the others that
  `tests/_needs_table.py` lists).
- `host`: it runs code of the service of precis-mcp besides its store: the
  dispatch and the hub, handlers of other kinds, jobs, the web app, the
  MCP runtime, the model router.

`kernel` and `host` are measured, not written by hand. A run with
`--needs-report=FILE` records for every test the modules of precis-mcp
whose code ran in the test and in the setup of its fixtures
(`sys.monitoring`, in `tests/_needs.py`). `scripts/test-needs` writes
`tests/needs.json` from such reports, and the marks are set from that
table at collection. Three rules keep the measurement the same from run
to run: what the store of precis-mcp calls counts as the store's; what
only an import, a logging handler or a thread of an earlier test ran is
not counted; a fixture that is set up once for several tests counts for
each of them. `--needs-check` fails a run in which a test ran a kernel or
the service without the mark, and `scripts/ci test` passes it. A mark
that a run did not need is no failure, because a result may come from a
cache.

Measured on 6 Dec 2026 against precis-mcp 9.0.1 and hexfold 0.3.6, over
the 4,554 tests that run in the dev container:

| A test needs | Tests |
|---|---|
| nothing but the package and the small libraries | 1301 |
| a kernel | 1548 |
| the service | 63 |
| a kernel and the service | 38 |
| the database | 112 |
| the database and a kernel | 616 |
| the database and the service | 187 |
| the database, a kernel and the service | 689 |

1,037 of the 1,301 run no code of precis-mcp at all. How the 977 tests
that need the service reach it: 575 through the dispatch, the runtime or
the tools, 187 through the web app, 90 through handlers of other kinds,
58 through workers and jobs, 23 through the MCP wrapper `precis.mcpd`,
and 44 through other modules (`precis.cad_resolve`, `precis.quest`,
`precis.design_tree`, `precis.cli`).

How far the measurement repeats: two full runs in a row gave the same
needs for all but one of 4,426 tests, and that one came from a logging
handler, which is left out since. The last two full runs agree on all
4,554 tests they share, and a run without a database outside the
container agreed with a run in the container on all 2,832 they shared.

The table keeps a mark per test function, so a test with several
parameter cases carries what any of its cases needs: 137 cases carry a
mark that they did not show themselves (73 `kernel`, 64 `host`). What
the marks select, of the 4,551 tests collected beside the wheels of
precis-mcp 9.0.1 and hexfold 0.3.6, without the source tree of precis-mcp
and without precis-pcb:

| Selection | Tests |
|---|---|
| `not db` | 2947 |
| `not db and not host` | 2782 |
| `not db and not host and not kernel` | 1233 |
| `db and not host` | 728 |

The numbers to watch: `not db` is what stage a of the plan counts, the
tests that need no database. 2,782 of its 2,947 run no service: of
precis-mcp they run the kernels and the small libraries, or nothing. The
other 165 are marked `host`. 101 of them run the service without a
database, and stage a holds only when they no longer do. 64 are cases of
a test of the two stores of designs: the case on the SQL store runs the
service, and the cases on documents carry its mark. `db and not host`,
728, are the tests for which the store is all they ask of a host.

### Test data

Copied unchanged from precis-mcp `018eb3def`, because the tests above read
it: `tests/workspaces/data/` (`a2_eye`, `bracket`, `dropped`, `py_join`,
`trace_demo`, `two_blocks`, `unicycle`, `golden.json`, `rekey_trace.py`),
`tests/fixtures/design_tree/`, `tests/fixtures/flatpack/`,
`tests/fixtures/viewer_check/`, `tests/fixtures/surface_deviation_ball12.json`
and `tests/test_hexfold/data/goldens/sha256.json`. precis-mcp keeps its own
copies where its tests still read them.

### The last full run

`scripts/test --needs-check` on 6 Dec 2026, against a checkout of
precis-mcp at its tag of 9.0.1 and with hexfold 0.3.6 installed: 4551
passed, none failed, 5 skipped, 3 expected failures, in 11 minutes, and no
test ran more than its marks say. The count includes the slow tests and
the ones precis-mcp runs nightly.

Skipped:

- `test_se_pcb_binding.py` (the file) and
  `test_se_finding_id.py::test_se_and_pcb_share_the_hash_rule_shape` need
  precis-pcb. With `PRECIS_PCB_DIR` set they run and pass, and their
  marks are in the table: measured with precis-pcb 0.1.0 installed.
- `test_se_held_shape_pocket.py::test_real_gfn2_strain_of_nh2_frozen_at_nh3_is_positive`,
  `test_se_molecule_surface.py::test_surface_view_real_gfn2_water_and_no`
  and `test_structure_relax_xtb.py::test_xtb_relaxes_the_pillar_neck` need
  tblite, which the dev image does not carry.

The three expected failures are named under "Open" (items 6 and 9).

### The checks without a container

`scripts/ci` is what `.github/workflows/check.yml` runs, one step each:
`lint`, `build`, `wheel` (`scripts/check_wheel.py`: the built wheel against
`pyproject.toml`, nothing installed), `install` (the wheel with its `web` and
`chain` extras and the dev group into a fresh environment), `entry-points`
(`scripts/check_entry_points.py`: every entry point loads, and precis-mcp's
registries hold the five job types, the wrapper and the eval cases) and
`test` (`pytest -m "not db and not slow"` with `--needs-check`).

Run whole on 6 Dec 2026 in a container of the image `python:3.13-slim`
(arm64, four CPUs, node 20 from Debian, uv from PyPI) against precis-mcp
9.0.1 and hexfold 0.3.6 from PyPI, as the workflow installs them: every
step passed, the install in 5 s and the tests in 103 s with 2863 passed and
3 skipped. Two of the skips need precis-pcb. The third stands for the 5
tests of `workspaces/test_mol_examples.py`, which run in the dev container
without a database and do not run from a wheel install: they read
`examples/hexfold/`, the workspace examples that precis-mcp keeps in its
source tree and not in its wheel. `_run_example` of
`workspaces/test_import_entry.py` reads `examples/hexfold/<name>/main.py`
and needs a database as well.

The tests that read an example of hexfold itself take it from the
installed package. Six of them were skipped from a wheel install up to
0.1.0 and run now: the four of `test_se_hexfold_h2.py`
(`tunnel_two_steps.hx`),
`test_se_hexfold_generator.py::test_hexfold_output_is_pinned_golden[pillar]`
(`pillar.hx`) and
`test_se_hexfold_open_pole.py::test_the_nanobud_open_example_checks_clean_with_the_ring_census`
(`nanobud_open.hx`). The fixture `posed` of
`test_se_pocket_from_molecule.py` reads `capped_tube.hx` the same way and
needs a database.

## What stayed in precis-mcp and this package needs

- The libraries it imports: `precis.cad` (200 import statements),
  `precis.structure` (68), `precis_chain`, `precis_surface`, `precis_geom`,
  `precis_flow`, `precis.blocktree`, `precis.design`, `precis.structsolve`,
  `precis.utils.units`.
- `hexfold` (76 import statements) did not stay: from 0.3.6 on it is a
  distribution of its own and a dependency of this package
  (`hexfold>=0.3.6`). Its constant `hexfold.__version__` is the key of the
  checked-in plan table (`atomic/generators/hexfold_top_plans.json`) and
  goes into the provenance of generated blocks, so the distribution is
  numbered from that constant. The precis-mcp 9.0 releases ship the same 41
  files, byte for byte: an environment with both has them from two
  distributions, and an in-place upgrade of precis-mcp across the release
  that drops them empties `hexfold/` (the installer removes the files with
  the old precis-mcp and still counts hexfold as installed). The repair is
  `pip install --force-reinstall --no-deps hexfold`, or a new environment.
- `se_capabilities.json` and `se_profiles.json` (the design tree and the cad
  printability check of precis-mcp read them).
- Six sealed migrations that concern se in `src/precis/migrations`. New
  migrations go into `precis_se/migrations` under the namespace `precis_se`.
- Example files that tests read from a precis-mcp source tree:
  `examples/hexfold/`, the workspace examples. The wheel of precis-mcp does
  not carry them, so those tests are skipped when precis-mcp is installed
  from a wheel. The examples of hexfold itself (`*.hx`) come with its
  wheel and are read from the installed package
  (`tests/_host.py::hexfold_example`).
- One script that imports `precis_se`: `scripts/viewer_check.py`. A second,
  `scripts/_gr514251_rebuild_unicycle_c1.py`, came here after the split
  with its test: its dry run imports `precis_se.ops` and its `--apply` puts
  an se design.

## What precis-mcp does when this package is not installed

- A `get` of an se ref answers with its title and "kind not installed on
  this server; data intact".
- Queued jobs of the five se job types are not claimed; a status line names
  them.
- The migrator ignores the applied `precis_se` ledger rows and the `se_*`
  tables.
- `precis_geom.mol.generate`, `mol.lib` and the net path of `mol.cap` refuse
  with a message that names precis-se.

## Open

Needed from precis-mcp:

1. **A release without the se kind.** Done: it is precis-mcp 9.0.0, and
   `pyproject.toml` names it as the lower bound. The releases before the
   split ship their own `precis_se`, and this package must not be installed
   beside one of them. `scripts/ci wheel` fails when the bound is missing,
   and so does the check that a `v*` tag runs before it publishes.
2. A seam in the design chat that takes the part that depends on the kind,
   so that the rest is not kept twice (item 2 there).
3. One source for the test helpers that are copies today (listed under
   "Tests").
4. tblite in the dev image. Three tests that run GFN2 for real are skipped
   without it.
5. A decision on what its web app still knows of se by name:
   `precis_web/item_view.py` (a presenter for se items), `ref_urls.py`,
   `eye_nav.py`, `routes/code_view.py` (the page `/se/{slug}/code`),
   `routes/design.py`, `routes/items.py`, `routes/eye.py`, `routes/files.py`.
   The script `scripts/viewer_check.py` only runs with this package
   installed. Decided on 5 Dec 2026 for `routes/code_view.py`: the module
   stays in precis-mcp, because it serves cad; its route
   `/se/{slug}/code` comes here through `precis.web` after 0.1.0, and
   precis-mcp drops its own then. Until then the route of precis-mcp
   serves the page. It reads refs, links and chunks only, so without this
   package it still shows the code of an se design that is in the
   database; its link to the design page leads nowhere then.
6. A way for a plugin to add the row of its kind to the kinds table of the
   guide `precis-overview`. The table is static text in precis-mcp; the row
   for se left it with the kind, so a server with this package installed
   serves an overview without se.
   `tests/test_se_advertised.py::test_se_in_server_overview` is marked as an
   expected failure until then. The shape is decided (5 Dec 2026): the
   skill root of a plugin carries `overview-rows.txt`, one table row per
   line, and the overview ingest of precis-mcp appends the rows. The file
   is here (`precis_se/skills/overview-rows.txt`, the row as the table
   had it at `018eb3def`); precis-mcp does not read it yet. It is not an
   `.md` file because precis-mcp takes every `*.md` file of a skill root
   for a guide.

In this repository:

7. **The workflows.** `.github/workflows/check.yml` calls the steps of
   `scripts/ci`, and `workflow.yml` (unchanged) runs it on a tagged commit
   before it publishes. The tests that need a database do not run on
   GitHub: that takes a PostgreSQL with pgvector as a service and the
   migrations of precis-mcp, and is not set up. They run under
   `scripts/test`.
8. **The package is not independent of precis-mcp.** It imports the cad
   kernel, `precis.structure` and the other libraries listed above from
   it. Of the stages a to d of the split plan (no import of `precis`, a
   design as files, an export of the stored designs, the needs of the host
   declared), c and d are done, and b has its store and a directory to
   keep the documents in, but the handler does not run on it yet. "What
   the package asks of its host" says what is left.
9. Two tests came over marked as expected failures:
   `test_se_flow.py::test_flow_workspace_run_to_player` waits for the run
   loop of a flow workspace, which does not exist yet;
   `test_se_tunnel_steps.py::test_stepped_cone_gate_after_relax` records a
   known failure and is not run (it takes 221 s).
10. Done: `mcp<2` left the dev group. precis-mcp's server module imports
    `mcp.server.fastmcp`, which mcp 2 no longer has, and the precis-mcp
    releases before the split allow mcp 2. precis-mcp 9.0.0 names `mcp<2`
    itself, and the checks run against it without the line here.
11. Done for the examples of hexfold: its distribution ships them as
    package data and the tests read them from there, so six tests more run
    from a wheel install. Left: the tests that read the workspace examples
    of precis-mcp (`examples/hexfold/` in its source tree, the table under
    "The checks without a container"). They stay here and skip from a wheel
    install with a reason that names the file. The examples are not copied
    into this repository.

Found on 5 Dec 2026, for precis-mcp to settle:

12. 22 tests that need nothing of this package are in neither repository.
    precis-mcp `4d5f10e95` does not have the four files, and here they
    hold the se tests only: `test_precis_geom_flow.py` (17 of its 19
    tests), `precis_web/test_structure_file_export.py` (3 of 6),
    `test_hexfold/test_sha_goldens.py` (`test_builder_sha_goldens`) and
    `workspaces/test_flow_player.py`
    (`test_script_writes_the_run_with_no_db_and_no_se`). All 22 pass from
    their text at `018eb3def`. precis-mcp takes them back in its first
    commit after the split; they are not added here.
13. **A private module of precis-mcp.** `precis_se.completion` imports
    `COMPLETION_COLUMNS`, `completion_from_row` and `decode_json` from
    `precis.store._structure_completion` and runs its own statement over
    job rows with them. precis-mcp 9.0.0 and 9.0.1 have the three names.
    Its `main` after 9.0.1 lost `COMPLETION_COLUMNS` there for a time (its
    commit `eb19b71f1`), and against that the module did not import: 12
    tests failed. precis-mcp puts the name back before its next release
    and holds every name that this package imports from it with a test of
    its own. The import and the statement leave this package with the
    port of the database, when precis-mcp gives the snapshot through a
    function.
