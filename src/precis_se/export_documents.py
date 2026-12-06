"""The designs of the SQL store written as documents: the complete copy.

:mod:`precis_se.persist` keeps a design as rows of the ``se_*`` tables.
:func:`export` writes every se design of a database, live and retired, to
named documents (:mod:`mcp_dispatch_store`), so that
:class:`precis_se.design_documents.DocumentDesigns` keeps the designs from
then on with no database beside it. It reads in one read-only transaction
that sees one state of the database, and it writes nothing there.

**What is written**, with ``prefix`` being ``designs`` unless said
otherwise:

``<prefix>/<slug>/design.json``
    Every design that has a slug, as the document store keeps a design:
    its record, its search text and, when it is live, its tree in the form
    a save keeps (:func:`precis_se.persist.saved_json` of
    :func:`precis_se.persist.load_tree`).
``<prefix>/by-id/retired-<id>.json``
    A retired design without a slug: a later design took it. The document
    store finds it by its id.
``<prefix>/<folder>/archive/<id>/rows/<table>.json``
    ``{"table", "rows"}``: every row of a table of :data:`TABLES` that
    belongs to the design, live and retired, every column, as ``to_jsonb``
    gives a row (a time is ISO 8601 text, a ``jsonb`` column its value).
    A table without a row of the design has no document.
``<prefix>/<folder>/archive/<id>/ref.json``
    The record of the design as precis-mcp keeps it: its row in ``refs``,
    its identifiers, its tags, and its links in both directions. The other
    end of a link is named by handle, kind, slug and title and is not
    followed: a finding that links to the design is a record of its own.
``<prefix>/<folder>/archive/<id>/chunks.json``
    Every chunk of the record, the op trace among them, without the
    generated search column. The bytes of a chunk that has a blob are in
    ``blobs/<chunk id>.bin`` beside it.

Each design also keeps its recorded saves in ``revisions/<rev>.json``,
its checkpoints, envelope revisions and branch in ``history.json``, and
its block states and scenario link in ``states.json``. The op trace is in
``traces/op.json``. Each import has a document in ``traces/runs/``.
For a retired design without a slug these sit under ``by-id/retired-<id>/``.
Old saves can be listed. Their trees stay in the archive and cannot be restored.

Beside the designs folder, ``catalogue/<key_hash>.json`` holds one catalogue
row and ``scenarios.json`` holds the scenario library.

``archive/rows/se_hexfold_catalogue.json``
    The catalogue, which belongs to no design, whole.
``archive/export.json``
    What was exported: the counts, the tables, and what is not in the
    documents (below).
``<prefix>/index.json``
    The index of the document store, written last. Until it is there the
    documents read as a store without designs.

**An export goes to a place of its own.** A place that has a document
under ``<prefix>/``, ``archive/`` or the shared catalogue, or a scenario
library at the destination, is refused: the copy is of one
moment of the database, and documents of an earlier run would stay among
it. What an export that did not finish left is removed, or another place
given, and the export run again.

**The tree of a retired design is not rebuilt.** The reader of the SQL
store reads live rows, and a retired design has none. Its ``design.json``
carries its record with ``tree`` and ``retired_tree`` ``null``; its rows
are all in its archive.

**A design is not left out for its name.** A slug that cannot name a
folder of documents is changed to one that can (lower case, other
characters to ``-``, the id added when the result is taken), the design
says what it was in ``slug_was``, and the report names the change.

**What the report says is missing** (:attr:`Exported.left_out`): a table
``se_*`` or ``design_*`` that this module does not know, rows of an
``se_*`` table that hang on a record that is not an se design, and a live
design whose tree could not be read (it is exported with its record and
its rows). With any of these the copy is not complete.

**What stays with precis-mcp** (:attr:`Exported.elsewhere`): for every
other table with a column that points at ``refs`` or at ``chunks`` (a
foreign key of one column, or a column named as the key is: ``ref_id``,
``src_chunk_id``), how many of its rows hang on an se design or on a
chunk of one. They are counted and not copied.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Final

from mcp_dispatch_store import ANY, BadName, DocumentStore, Write, check_name
from psycopg import sql

from precis.errors import Conflict
from precis.utils.handle_registry import try_format
from precis_se import archive_documents, persist
from precis_se.design_documents import is_slug

EXPORT_FORMAT: Final = "se-export/1"

#: The layout of a database installation, which the export writes and
#: :mod:`precis_se.load_documents` converts.
INDEX_FORMAT: Final = "se-designs/1"
DESIGN_FORMAT: Final = "se-design/1"

#: The folder of the retired designs that have no slug.
BY_ID: Final = "by-id"


@dataclass(frozen=True)
class Table:
    """A table of the export: which of its rows belong to the design
    ``%(ref)s``, and the columns that order them. ``named`` is a table
    whose rows belong to no design: a design gets the rows that its own
    rows name, and two designs can get the same row."""

    name: str
    rows: str
    key: tuple[str, ...] = ("id",)
    named: bool = False


_OF_DESIGN: Final = "ref_id = %(ref)s"
_OF_BLOCK: Final = "block_id IN (SELECT id FROM se_blocks WHERE ref_id = %(ref)s)"
_OF_SCENARIO: Final = (
    "scenario_id IN (SELECT scenario_id FROM design_scenario_link "
    "WHERE ref_id = %(ref)s)"
)

#: Every table ``se_*`` and ``design_*`` with the rows of a design, but
#: :data:`CATALOGUE`. ``tests/test_se_export_documents.py`` holds this
#: against the schema.
TABLES: Final[tuple[Table, ...]] = (
    Table("se_blocks", _OF_DESIGN),
    Table("se_bom", _OF_DESIGN),
    Table("se_connects", _OF_DESIGN),
    Table("se_measures", _OF_DESIGN),
    Table("se_notes", _OF_DESIGN),
    Table("se_optics", _OF_DESIGN),
    Table("se_pockets", _OF_BLOCK),
    Table("se_ports", _OF_BLOCK),
    Table("se_rays", _OF_BLOCK),
    Table("se_topology", _OF_DESIGN),
    # The history of a design and its states, which precis-mcp keeps for
    # every kind of design. A branch is the row of the design that is the
    # branch; the branches made off a design are with those designs.
    Table("design_block_state", _OF_DESIGN, ("block_uid",)),
    Table("design_branches", _OF_DESIGN),
    Table("design_checkpoints", _OF_DESIGN),
    Table("design_envelope_revisions", _OF_DESIGN),
    Table("design_load_case_exemptions", _OF_DESIGN),
    Table("design_revisions", _OF_DESIGN),
    Table("design_scenario_link", _OF_DESIGN, ("ref_id",)),
    Table("design_situations", _OF_DESIGN),
    Table("design_states", _OF_DESIGN),
    Table("design_transitions", _OF_DESIGN),
    # What those rows name: the scenario of the design, its environment
    # and its load cases, and the load cases the design is exempt from.
    Table("design_scenarios", _OF_SCENARIO, ("scenario_id",), named=True),
    Table(
        "design_scenario_load_cases",
        _OF_SCENARIO,
        ("scenario_id", "case_id"),
        named=True,
    ),
    Table(
        "design_service_environments",
        f"env_id IN (SELECT service_env_id FROM design_scenarios WHERE {_OF_SCENARIO})",
        ("env_id",),
        named=True,
    ),
    Table(
        "design_load_cases",
        "case_id IN (SELECT case_id FROM design_scenario_load_cases "
        f"WHERE {_OF_SCENARIO} UNION SELECT case_id "
        "FROM design_load_case_exemptions WHERE ref_id = %(ref)s)",
        ("case_id",),
        named=True,
    ),
)

#: The table that belongs to no design and is exported whole, once.
CATALOGUE: Final = Table("se_hexfold_catalogue", "true", ("key_hash",))

#: The tables of precis-mcp whose rows of a design are in ``ref.json``,
#: ``chunks.json`` and ``blobs/``: not counted as left with precis-mcp.
_OF_THE_RECORD: Final = frozenset(
    {"chunks", "ref_identifiers", "ref_tags", "links", "chunk_blobs"}
)

_SCHEMA_SQL: Final = (
    "SELECT table_name FROM information_schema.tables "
    "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
    "ORDER BY table_name"
)

_DESIGNS_SQL: Final = (
    "SELECT to_jsonb(refrow), (SELECT idrow.id_value FROM ref_identifiers idrow "
    "WHERE idrow.ref_id = refrow.ref_id AND idrow.id_kind = 'cite_key' "
    "ORDER BY idrow.created_at, idrow.id_value LIMIT 1) "
    "FROM refs refrow WHERE refrow.kind = 'se' ORDER BY refrow.ref_id"
)

# An alias must not be the name of a column: ``to_jsonb(x)`` would then be
# that column and not the row.
_RECORD_SQL: Final = """
SELECT
  (SELECT coalesce(jsonb_agg(to_jsonb(idrow)
            ORDER BY idrow.id_kind, idrow.created_at, idrow.id_value), '[]'::jsonb)
     FROM ref_identifiers idrow WHERE idrow.ref_id = %(ref)s),
  (SELECT coalesce(jsonb_agg(
            to_jsonb(tagrow) || jsonb_build_object(
              'namespace', tagname.namespace, 'value', tagname.value)
            ORDER BY tagname.namespace, tagname.value), '[]'::jsonb)
     FROM ref_tags tagrow JOIN tags tagname ON tagname.tag_id = tagrow.tag_id
    WHERE tagrow.ref_id = %(ref)s),
  (SELECT coalesce(jsonb_agg(
            to_jsonb(linkrow) || jsonb_build_object(
              'direction',
              CASE WHEN linkrow.src_ref_id = %(ref)s THEN 'out' ELSE 'in' END,
              'other', jsonb_build_object(
                'ref_id', other.ref_id, 'kind', other.kind, 'title', other.title,
                'retired_at', other.retired_at,
                'slug', (SELECT idrow.id_value FROM ref_identifiers idrow
                          WHERE idrow.ref_id = other.ref_id
                            AND idrow.id_kind = 'cite_key'
                          ORDER BY idrow.created_at, idrow.id_value LIMIT 1)))
            ORDER BY linkrow.link_id), '[]'::jsonb)
     FROM links linkrow JOIN refs other ON other.ref_id =
          CASE WHEN linkrow.src_ref_id = %(ref)s
               THEN linkrow.dst_ref_id ELSE linkrow.src_ref_id END
    WHERE linkrow.src_ref_id = %(ref)s OR linkrow.dst_ref_id = %(ref)s),
  (SELECT coalesce(jsonb_agg(to_jsonb(chunkrow) - 'tsv'
            ORDER BY chunkrow.ord, chunkrow.chunk_id), '[]'::jsonb)
     FROM chunks chunkrow WHERE chunkrow.ref_id = %(ref)s)
"""

_BLOBS_SQL: Final = (
    "SELECT blobrow.chunk_id, blobrow.bytes, to_jsonb(blobrow) - 'bytes' "
    "FROM chunk_blobs blobrow JOIN chunks chunkrow "
    "ON chunkrow.chunk_id = blobrow.chunk_id "
    "WHERE chunkrow.ref_id = %(ref)s ORDER BY blobrow.chunk_id"
)

#: The columns that point at a row of one table, by the table that has
#: them: a foreign key of one column to it, or a whole-number column named
#: as its key is (``ref_id``, ``parent_ref_id``). Not every table of the
#: schema declares the key: ``se_notes`` does not.
_POINTING_SQL: Final = """
SELECT holder.relname::text, col.attname::text
  FROM pg_constraint con
  JOIN pg_class holder ON holder.oid = con.conrelid
  JOIN pg_namespace space ON space.oid = holder.relnamespace
  JOIN pg_attribute col
    ON col.attrelid = con.conrelid AND col.attnum = con.conkey[1]
 WHERE con.contype = 'f' AND con.confrelid = to_regclass(%(table)s)
   AND cardinality(con.conkey) = 1 AND space.nspname = current_schema()
UNION
SELECT col.table_name::text, col.column_name::text
  FROM information_schema.columns col
  JOIN information_schema.tables holder
    ON holder.table_schema = col.table_schema
   AND holder.table_name = col.table_name
 WHERE col.table_schema = current_schema() AND holder.table_type = 'BASE TABLE'
   AND col.data_type IN ('bigint', 'integer')
   AND col.column_name ~ %(named)s
   AND NOT (col.table_name = %(table)s AND col.column_name = %(key)s)
 ORDER BY 1, 2
"""


def _conversion_counts() -> dict[str, int]:
    return dict(
        revisions=0,
        history=0,
        states=0,
        traces_op=0,
        traces_runs=0,
        catalogue=0,
        scenarios=0,
    )


@dataclass(frozen=True)
class Exported:
    """What an export read, and wrote when it was given a place to write.

    ``by_id``: the retired designs without a slug. ``renamed``: by the id
    of each design whose slug could not name a folder, the slug in the
    database and the slug in the documents. ``rows``: per table, the rows
    that are in the documents. ``converted`` counts host documents by kind.
    ``archive_only`` describes data kept only in the archive.
    ``left_out`` and ``elsewhere``: module
    docstring.
    """

    designs: int
    live: int
    retired: int
    by_id: tuple[int, ...]
    renamed: dict[int, tuple[str | None, str]]
    rows: dict[str, int]
    documents: int
    left_out: tuple[str, ...]
    elsewhere: dict[str, int]
    written: bool
    archive_only: tuple[str, ...] = ()
    converted: dict[str, int] = field(default_factory=_conversion_counts)

    @property
    def complete(self) -> bool:
        """Whether the documents carry all that the database holds of the
        designs in the tables of this package and of their history."""
        return not self.left_out


@dataclass
class _Plan:
    """The documents of an export, in the units they are written in."""

    #: Per design, its documents by name.
    units: list[dict[str, Any]] = field(default_factory=list)
    #: The documents that belong to no design.
    top: dict[str, Any] = field(default_factory=dict)
    index: dict[str, Any] = field(default_factory=dict)


def folder_slug(text: str | None, ref_id: int, taken: set[str]) -> str:
    """A slug that can name a folder of documents, for a design whose slug
    in the database cannot, and that is in ``taken`` for no other design.
    It is added to ``taken``."""
    made = re.sub(r"[^a-z0-9._-]+", "-", (text or "").lower())
    made = made.lstrip("._-").rstrip("._-") or f"design-{ref_id}"
    if not is_slug(made) or made in taken:
        made = f"{made}-{ref_id}"
    while made in taken:
        made += "-x"
    taken.add(made)
    return made


def _folders(
    designs: list[tuple[int, str | None, bool]],
) -> dict[int, tuple[str, str | None]]:
    """``{id: (folder, slug in the documents)}`` of ``(id, slug, retired)``.
    A slug of the database is the slug of one design, so the folders of the
    designs that keep theirs differ; the others get theirs after those."""
    taken = {slug for _, slug, _ in designs if is_slug(slug)} | {BY_ID}
    placed: dict[int, tuple[str, str | None]] = {}
    for ref_id, slug, retired in designs:
        if is_slug(slug):
            placed[ref_id] = (str(slug), slug)
        elif slug is None and retired:
            placed[ref_id] = (BY_ID, None)
        else:
            made = folder_slug(slug, ref_id, taken)
            placed[ref_id] = (made, made)
    return placed


def _rows_sql(tables: list[Table]) -> str:
    parts = []
    for table in tables:
        order = ", ".join(f"arow.{column}" for column in table.key)
        parts.append(
            f"(SELECT coalesce(jsonb_agg(to_jsonb(arow) ORDER BY {order}), "
            f"'[]'::jsonb) FROM {table.name} arow WHERE {table.rows})"
        )
    return "SELECT " + ", ".join(parts)


def _record(conn: Any, ref: dict[str, Any], blobs: bool) -> dict[str, Any]:
    """``ref.json``, ``chunks.json`` and the blobs of one design, by their
    name below its archive."""
    ref_id = int(ref["ref_id"])
    identifiers, tags, links, chunks = conn.execute(
        _RECORD_SQL, {"ref": ref_id}
    ).fetchone()
    for link in links:
        other = link["other"]
        other["handle"] = try_format(str(other["kind"]), int(other["ref_id"]))
    documents: dict[str, Any] = {
        "ref.json": {
            "ref": ref,
            "identifiers": identifiers,
            "tags": tags,
            "links": links,
        },
    }
    held = {}
    if blobs and chunks:
        for chunk_id, content, about in conn.execute(_BLOBS_SQL, {"ref": ref_id}):
            name = f"blobs/{int(chunk_id)}.bin"
            documents[name] = bytes(content)
            held[int(chunk_id)] = {**about, "document": name}
    for chunk in chunks:
        if int(chunk["chunk_id"]) in held:
            chunk["blob"] = held[int(chunk["chunk_id"])]
    if chunks:
        documents["chunks.json"] = {"chunks": chunks}
    return documents


def _elsewhere(conn: Any, ids: list[int], known: set[str]) -> dict[str, int]:
    """``{"table.column": rows}``: the rows of other tables that hang on
    one of the designs ``ids`` or on a chunk of one."""
    counts: dict[str, int] = {}
    by = {
        "refs": ("ref_id", "{column} = ANY(%s::bigint[])"),
        "chunks": (
            "chunk_id",
            "{column} IN (SELECT chunk_id FROM chunks "
            "WHERE ref_id = ANY(%s::bigint[]))",
        ),
    }
    for target, (key, where) in by.items():
        asked = {"table": target, "key": key, "named": f"(^|_){key}$"}
        for table, column in conn.execute(_POINTING_SQL, asked).fetchall():
            if table in known or table in _OF_THE_RECORD:
                continue
            statement = sql.SQL("SELECT count(*) FROM {table} WHERE " + where).format(
                table=sql.Identifier(table), column=sql.Identifier(column)
            )
            found = int(conn.execute(statement, (ids,)).fetchone()[0])
            if found:
                counts[f"{table}.{column}"] = found
    return counts


def _read(
    store: Any, conn: Any, prefix: str, at: datetime
) -> tuple[_Plan, dict[str, Any]]:
    """The documents of the export and its report, read on ``conn``."""
    schema = {str(row[0]) for row in conn.execute(_SCHEMA_SQL).fetchall()}
    known = {table.name for table in TABLES} | {CATALOGUE.name}
    tables = [table for table in TABLES if table.name in schema]
    left_out = [
        f"table {name}: not known to this export"
        for name in sorted(schema - known)
        if name.startswith(("se_", "design_"))
    ]

    found = conn.execute(_DESIGNS_SQL).fetchall()
    refs = [(dict(ref), slug) for ref, slug in found]
    retired = {int(ref["ref_id"]) for ref, _ in refs if ref.get("retired_at")}
    placed = _folders(
        [
            (int(ref["ref_id"]), slug, int(ref["ref_id"]) in retired)
            for ref, slug in refs
        ]
    )

    plan = _Plan()
    rows_sql = _rows_sql(tables)
    counts: dict[str, int] = {}
    pending = []
    branch_owner = {}
    folders = {ref_id: place[0] for ref_id, place in placed.items()}
    for ref, slug in refs:
        ref_id = int(ref["ref_id"])
        folder, kept_slug = placed[ref_id]
        archive = f"{prefix}/{folder}/archive/{ref_id}"
        unit: dict[str, Any] = {}

        of_the_design = conn.execute(rows_sql, {"ref": ref_id}).fetchone()
        archive_rows = {
            t.name: rows for t, rows in zip(tables, of_the_design, strict=True)
        }
        for table_name, rows in archive_rows.items():
            if rows:
                unit[f"{archive}/rows/{table_name}.json"] = {
                    "table": table_name,
                    "rows": rows,
                }
                counts[table_name] = counts.get(table_name, 0) + len(rows)
        record = _record(conn, ref, "chunk_blobs" in schema)
        for name, content in record.items():
            unit[f"{archive}/{name}"] = content

        chunks = record.get("chunks.json", {}).get("chunks", [])
        card = next(
            (str(chunk["text"]) for chunk in chunks if chunk["ord"] == -1),
            "",
        )
        body: dict[str, Any] = {
            "format": DESIGN_FORMAT,
            "id": ref_id,
            "slug": kept_slug,
            "title": ref.get("title"),
            "meta": ref.get("meta") or {},
            "created_at": ref.get("created_at"),
            "updated_at": ref.get("updated_at"),
            "retired_at": ref.get("retired_at"),
            "card": card,
            "tree": None,
        }
        if kept_slug != slug and kept_slug is not None:
            body["slug_was"] = slug
        if ref_id in retired:
            body["retired_tree"] = None
        else:
            try:
                # A unit of its own inside the transaction: a statement of
                # the reader that fails must not end the reading.
                with conn.transaction():
                    tree = persist.load_tree(store, ref_id, conn=conn)
                body["tree"] = persist.saved_json(tree, now=at)
            except Exception as exc:
                # A design that the reader cannot take is exported with its
                # record and its rows, and named: one such design must not
                # end the export of the others.
                left_out.append(
                    f"se design {ref_id} ({slug!r}): its tree was not read: "
                    f"{type(exc).__name__}: {exc}"
                )
        side_folder = f"{prefix}/{folder}"
        if folder == BY_ID:
            side_folder += f"/retired-{ref_id}"
            unit[f"{side_folder}.json"] = body
        else:
            unit[f"{side_folder}/design.json"] = body
        plan.units.append(unit)
        pending.append((ref_id, side_folder, unit, archive_rows, chunks))
        for branch in archive_rows.get("design_branches", []):
            branch_owner[branch["id"]] = ref_id

    converted = _conversion_counts()
    archive_only = []
    for ref_id, side_folder, unit, archive_rows, chunks in pending:
        docs, notes = archive_documents.converted(
            folder=side_folder,
            ref_id=ref_id,
            rows=archive_rows,
            chunks=chunks,
            folders=folders,
            branch_owner=branch_owner,
        )
        unit.update(docs)
        archive_only.extend(f"se design {ref_id}: {note}" for note in notes)
        for name in docs:
            relative = name.removeprefix(side_folder + "/")
            if relative.startswith("traces/"):
                kind = "traces_op" if relative == "traces/op.json" else "traces_runs"
            else:
                kind = relative.split("/")[0].removesuffix(".json")
            converted[kind] += 1

    # The rows of the package's tables that no design above reached.
    for table in tables:
        if table.named or not table.name.startswith("se_"):
            continue
        held = int(conn.execute(f"SELECT count(*) FROM {table.name}").fetchone()[0])
        if held != counts.get(table.name, 0):
            left_out.append(
                f"table {table.name}: {held - counts.get(table.name, 0)} rows "
                "hang on a record that is not an se design"
            )

    if CATALOGUE.name in schema:
        catalogue = conn.execute(_rows_sql([CATALOGUE])).fetchone()[0]
        plan.top[f"archive/rows/{CATALOGUE.name}.json"] = {
            "table": CATALOGUE.name,
            "rows": catalogue,
        }
        counts[CATALOGUE.name] = len(catalogue)
        catalogue_folder = PurePosixPath(prefix).with_name("catalogue")
        for row in catalogue:
            plan.top[f"{catalogue_folder}/{row['key_hash']}.json"] = (
                archive_documents.catalogue_document(row)
            )
        converted["catalogue"] = len(catalogue)

    if {"design_scenarios", "design_service_environments"} <= schema:
        library = conn.execute(
            "SELECT to_jsonb(s), to_jsonb(e) FROM design_scenarios s "
            "LEFT JOIN design_service_environments e ON e.env_id = s.service_env_id "
            "ORDER BY (s.status = 'core') DESC, s.quantity ASC NULLS LAST, s.scenario_id"
        )
        plan.top[str(PurePosixPath(prefix).with_name("scenarios.json"))] = {
            "format": 1,
            "scenarios": [
                archive_documents.scenario_document(s, e) for s, e in library
            ],
        }
        converted["scenarios"] = 1

    ids = [int(ref["ref_id"]) for ref, _ in refs]
    uids = [
        int(row["uid"])
        for unit in plan.units
        for name, document in unit.items()
        if name.endswith("/rows/se_blocks.json")
        for row in document["rows"]
        if row.get("uid") is not None
    ]
    # The sequence that precis-mcp takes the uids of blocks from, for the
    # designs of every kind; NULL when it is not there or was never used.
    last_ref, last_uid = conn.execute(
        "SELECT (SELECT coalesce(max(ref_id), 0) FROM refs), "
        "pg_sequence_last_value(to_regclass('design_block_uid_seq'))"
    ).fetchone()
    plan.index = {
        "format": INDEX_FORMAT,
        # After every id the database has handed out, of any kind: a link
        # in an archive names a record of another kind by its id.
        "next_id": int(last_ref) + 1,
        "next_uid": max([int(last_uid or 0), *uids]) + 1,
        "folders": {str(ref_id): placed[ref_id][0] for ref_id in ids},
    }

    report = {
        "designs": len(ids),
        "live": len(ids) - len(retired),
        "retired": len(retired),
        "by_id": sorted(i for i in ids if placed[i][0] == BY_ID),
        "renamed": {
            str(ref["ref_id"]): [slug, placed[int(ref["ref_id"])][1]]
            for ref, slug in refs
            if placed[int(ref["ref_id"])][1] not in (slug, None)
        },
        "rows": dict(sorted(counts.items())),
        "left_out": left_out,
        "elsewhere": _elsewhere(conn, ids, known),
        "archive_only": archive_only,
        "converted": converted,
    }
    plan.top["archive/export.json"] = {
        "format": EXPORT_FORMAT,
        "exported_at": at.isoformat(),
        "prefix": prefix,
        "tables": sorted(
            {table.name for table in tables} | (schema & {CATALOGUE.name})
        ),
        **report,
    }
    return plan, report


def export(
    store: Any,
    documents: DocumentStore | None,
    *,
    prefix: str = "designs",
    now: datetime | None = None,
) -> Exported:
    """Write every se design of the database of ``store`` to ``documents``
    (module docstring), and say what was read. Without ``documents``
    nothing is written and the answer is the same but for ``written``.

    :class:`precis.errors.Conflict` when the place already has documents
    in the designs folder, the archive, the shared catalogue or the scenario library.
    :class:`mcp_dispatch_store.BadName` for a ``prefix`` that is no name,
    or that is ``archive`` or under it, where the export keeps what
    belongs to no design.
    """
    index_name = check_name(f"{prefix}/index.json")
    if prefix.split("/")[0] == "archive":
        raise BadName(
            f"the designs cannot go under {prefix!r}: 'archive' holds what "
            "belongs to no design"
        )
    path = PurePosixPath(prefix)
    if path.name in {"catalogue", "scenarios.json"}:
        raise BadName(f"the designs folder {prefix!r} is reserved for shared documents")
    if documents is not None:
        if documents.revision(index_name) is not None:
            raise Conflict(
                f"{index_name!r} is there: these documents already hold designs. "
                "An export is written to a place that holds none"
            )
        there = [
            *documents.names(f"{prefix}/"),
            *documents.names("archive/"),
            *documents.names(f"{path.with_name('catalogue')}/"),
        ]
        library = str(path.with_name("scenarios.json"))
        if documents.revision(library) is not None:
            there.append(library)
        if there:
            raise Conflict(
                f"{len(there)} documents occupy the export destination "
                f"with no index of designs ({there[0]!r} is one): an export "
                "that did not finish. Remove them or give another place, and "
                "run the export again"
            )
    at = now if now is not None else datetime.now(UTC)
    with store.pool.connection() as conn, conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        plan, report = _read(store, conn, prefix, at)

    count = sum(len(unit) for unit in plan.units) + len(plan.top) + 1
    if documents is not None:
        for unit in [*plan.units, plan.top]:
            documents.apply(
                [Write(name, content, expect=ANY) for name, content in unit.items()]
            )
        documents.write_json(index_name, plan.index, expect=None)
    return Exported(
        designs=report["designs"],
        live=report["live"],
        retired=report["retired"],
        by_id=tuple(report["by_id"]),
        renamed={
            int(ref_id): (was, new) for ref_id, (was, new) in report["renamed"].items()
        },
        rows=report["rows"],
        documents=count,
        left_out=tuple(report["left_out"]),
        elsewhere=report["elsewhere"],
        written=documents is not None,
        archive_only=tuple(report["archive_only"]),
        converted=report["converted"],
    )


def report_lines(done: Exported, where: str) -> list[str]:
    """What an export did, as the command prints it. ``where`` says where
    the documents went, or that none were written."""
    lines = [
        f"se export-documents: {done.designs} designs ({done.live} live, "
        f"{done.retired} retired, {len(done.by_id)} of them by id), "
        f"{done.documents} documents {'written' if done.written else 'to write'} "
        f"{where}"
    ]
    if done.rows:
        rows = ", ".join(f"{table} {count}" for table, count in done.rows.items())
        lines.append(f"  rows: {rows}")
    totals = ", ".join(f"{kind} {count}" for kind, count in done.converted.items())
    lines.append(f"  as documents of the host: {totals}")
    lines.extend(f"  in the archive only: {note}" for note in done.archive_only)
    for ref_id, (was, now) in sorted(done.renamed.items()):
        lines.append(f"  renamed: se design {ref_id}: {was!r} is {now!r}")
    for what in done.left_out:
        lines.append(f"  NOT IN THE DOCUMENTS: {what}")
    if done.elsewhere:
        held = ", ".join(f"{name} {count}" for name, count in done.elsewhere.items())
        lines.append(f"  left with precis-mcp (rows that hang on a design): {held}")
    lines.append(
        "  the copy is complete"
        if done.complete
        else "  the copy is NOT complete: see above"
    )
    return lines
