"""The export of the SQL store of designs is a complete copy in documents.

``precis_se.export_documents.export`` writes every se design of a database
to named documents. These tests fill a database through the SQL store,
export it, and hold four lines:

a. The document store over the export answers what the SQL store answers,
   for every design, live and retired: the record, the tree, the uids.
b. Every row of every table of the export is in the archive of exactly
   one design, with all its columns, and the tables are all the tables
   ``se_*`` and ``design_*`` the schema has.
c. A document store goes on from the export with no database: an edit, a
   new design, a slug taken from a retired design.
d. What is not copied is named, and nothing is skipped for its name.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any

import psycopg
import pytest
from mcp_dispatch_store import (
    BadName,
    DirectoryStore,
    DocumentMissing,
    MemoryStore,
    canonical_json,
)
from psycopg.types.json import Jsonb

from precis.design import history
from precis.design.states import BlockState, Transition
from precis.errors import Conflict
from precis.store.types import Tag
from precis_se import export_documents, persist
from precis_se.cli import COMMANDS
from precis_se.cli import se as se_cli
from precis_se.export_documents import (
    BY_ID,
    CATALOGUE,
    TABLES,
    export,
    folder_slug,
    report_lines,
)
from precis_se.host import host_of
from precis_se.load_documents import converted
from precis_se.ops import OP_TRACE_ROOT, apply_ops
from tests._things import loaded
from tests.test_se_design_stores import EDITS, SAMPLES, _json, _new, _saved
from tests.test_se_trace_stores import _run

#: What the fixture leaves: the live designs, the retired ones, and of
#: those the one whose slug a later design took.
LIVE = ("all-refs", "cart-again", "caster", "unsorted")
RETIRED = ("cart", "hairpin")


@pytest.fixture
def filled(store: Any) -> dict[str, int]:
    """A database with designs in every state the export has to carry,
    as ``{name: id}``."""
    designs = host_of(store).designs
    ids = {slug: _saved(designs, slug) for slug in sorted(SAMPLES)}

    # A second save: a live design then has rows of an earlier save too.
    tree = designs.load(ids["caster"])
    apply_ops(tree, copy.deepcopy(EDITS["caster"]))
    designs.save(ref_id=ids["caster"], tree=tree, card_text="card of caster, edited")

    designs.retire(ids["hairpin"])  # retired, and keeps its slug
    host_of(store).history.checkpoint(ids["cart"], label="before retirement")
    designs.retire(ids["cart"])  # retired, and a later design takes its slug
    ids["cart-again"] = _saved(designs, "cart")

    caster = ids["caster"]
    uid = designs.block_uids(caster)["hub"]
    checkpoint = history.save_checkpoint(
        store, caster, label="first", payload={"blocks": ["fork", "hub"]}
    )
    history.record_revision(
        store,
        caster,
        rev=1,
        ops=[{"op": "add_block", "name": "fork"}],
        checkpoint_id=checkpoint.id,
    )
    host_of(store).history.mint_envelope_revision(
        caster, reason="the hub grew", block_uid=uid
    )
    host_of(store).history.record_branch(
        ids["unsorted"], reason="a try", parent_ref_id=caster
    )
    with store.pool.connection() as conn:
        conn.execute(
            "INSERT INTO design_scenario_link (ref_id, scenario_id) "
            "VALUES (%s, 'prototype')",
            (caster,),
        )
        conn.execute(
            "INSERT INTO design_scenario_load_cases (scenario_id, case_id) "
            "VALUES ('prototype', 'std_shock')"
        )
        conn.execute(
            "INSERT INTO design_load_case_exemptions (ref_id, case_id, reason) "
            "VALUES (%s, 'std_vibration', 'it stays on a bench')",
            (caster,),
        )
        conn.execute(
            "INSERT INTO design_situations (ref_id, name) VALUES (%s, 'parked')",
            (caster,),
        )
        conn.execute(
            "INSERT INTO design_states (ref_id, block_uid, name) "
            "VALUES (%s, %s, 'open'), (%s, %s, 'closed')",
            (caster, uid, caster, uid),
        )
        conn.execute(
            "INSERT INTO design_block_state (ref_id, block_uid, state_name) "
            "VALUES (%s, %s, 'open')",
            (caster, uid),
        )
        conn.execute(
            "INSERT INTO design_transitions "
            "(ref_id, block_uid, from_state, to_state, driver_kind) "
            "VALUES (%s, %s, 'open', 'closed', 'mechanical')",
            (caster, uid),
        )
        # A pocket and a ray that an earlier save had: no sample has one.
        row = conn.execute(
            "SELECT id FROM se_blocks WHERE ref_id = %s ORDER BY id LIMIT 1", (caster,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO se_pockets (block_id, name, shape, retired_at) "
            "VALUES (%s, 'old pocket', 'hull', now())",
            (row,),
        )
        conn.execute(
            "INSERT INTO se_rays (block_id, name, retired_at) "
            "VALUES (%s, 'old ray', now())",
            (row,),
        )
        # The op trace, and a chunk with bytes.
        conn.execute(
            "INSERT INTO chunks (ref_id, ord, chunk_kind, text, meta) "
            "VALUES (%s, 9000, 'ws_trace', %s, %s)",
            (caster, json.dumps({"frames": []}), Jsonb({"root": "design"})),
        )
        chunk_id = conn.execute(
            "INSERT INTO chunks (ref_id, ord, chunk_kind, text, meta) "
            "VALUES (%s, 9001, 'ws_trace', 'a picture', %s) RETURNING chunk_id",
            (caster, Jsonb({})),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO chunk_blobs (chunk_id, bytes, mime, sha256, size_bytes) "
            "VALUES (%s, %s, 'application/octet-stream', %s, 3)",
            (chunk_id, b"\x00\x01\x02", hashlib.sha256(b"\x00\x01\x02").hexdigest()),
        )

    # What hangs on the record of a design in precis-mcp: a tag, a link out
    # and a link in from a record of another kind.
    paper = store.insert_ref(kind="paper", slug="a-paper", title="A paper", meta={})
    store.add_tag(caster, Tag.parse_strict("STATUS:queued"), set_by="agent")
    store.add_link(src_ref_id=caster, dst_ref_id=paper.id, relation="derived-from")
    store.add_link(src_ref_id=paper.id, dst_ref_id=ids["cart"], relation="serves")
    ids["a-paper"] = int(paper.id)
    return ids


def _designs(ids: dict[str, int]) -> dict[str, int]:
    return {name: ref_id for name, ref_id in ids.items() if name != "a-paper"}


def _answers(designs: Any, ids: dict[str, int]) -> dict[Any, Any]:
    """What a store of designs says of the designs ``ids``."""
    said: dict[Any, Any] = {}
    for name, ref_id in sorted(_designs(ids).items()):
        record = designs.find(ref_id, include_retired=True)
        said[name] = {
            "record": (record.id, record.slug, record.title, record.meta),
            "times": (record.created_at, record.updated_at, record.retired_at),
            "live": designs.find(ref_id) is not None,
            "slug": designs.slug_of(ref_id),
            "header": designs.header(ref_id),
            "tree": _json(designs.load(ref_id)),
            "uids": designs.block_uids(ref_id),
            "provenance": designs.provenance(ref_id=ref_id),
        }
    said["newest"] = [record.id for record in designs.newest(limit=50)]
    said["overview"] = [
        (row["ref_id"], row["slug"], row["title"], row["n_blocks"], row["updated_at"])
        for row in designs.overview(limit=50)
    ]
    for slug in ("all-refs", "cart", "caster", "hairpin", "unsorted", "nobody"):
        for retired_too in (False, True):
            found = designs.find(slug, include_retired=retired_too)
            said[slug, retired_too] = found.id if found is not None else None
    return said


def _archive(documents: Any, prefix: str = "designs") -> dict[str, list[Any]]:
    """The rows of every table in the archives of the designs."""
    rows: dict[str, list[Any]] = {}
    for name in documents.names(f"{prefix}/"):
        if "/rows/" in name:
            document = documents.read_json(name)
            assert name.endswith(f"/rows/{document['table']}.json")
            rows.setdefault(document["table"], []).extend(document["rows"])
    return rows


def _in_database(store: Any, table: str) -> list[Any]:
    with store.pool.connection() as conn:
        found = conn.execute(f"SELECT to_jsonb(arow) FROM {table} arow").fetchall()
    return [row[0] for row in found]


def _same_rows(one: list[Any], other: list[Any]) -> bool:
    return sorted(map(canonical_json, one)) == sorted(map(canonical_json, other))


# ── a. the document store answers as the SQL store does ──────────────────


@pytest.mark.sql_designs
@pytest.mark.parametrize("place", ["memory", "directory"])
def test_the_documents_answer_as_the_database_does(
    store: Any, filled: dict[str, int], tmp_path: Path, place: str
) -> None:
    documents = MemoryStore() if place == "memory" else DirectoryStore(tmp_path)
    done = export(store, documents)
    assert done.complete and done.written

    want = _answers(host_of(store).designs, filled)
    target = (
        DirectoryStore(tmp_path / "loaded", create=True)
        if place == "directory"
        else MemoryStore()
    )
    host = loaded(documents, target=target)
    numbered = {name: n for name, n in filled.items() if name != "cart"}
    got = _answers(host.designs, numbered)
    assert got == {key: value for key, value in want.items() if key != "cart"}
    assert host.designs.find(filled["cart"], include_retired=True) is None
    (aside,) = [n for n in target.names("designs/by-id/") if n.count("/") == 2]
    moved = host.designs.find(
        aside.removeprefix("designs/").removesuffix(".json"), include_retired=True
    )
    assert (moved.id, moved.slug) == (None, None)
    assert (moved.title, moved.meta) == want["cart"]["record"][2:]
    # And not for want of anything to say.
    assert [want[name]["live"] for name in LIVE] == [True] * 4
    assert [want[name]["live"] for name in RETIRED] == [False] * 2
    assert set(want["caster"]["uids"]) == {"fork", "hub", "cap"}
    assert want["cart", True] == filled["cart-again"]
    assert want["hairpin", False] is None
    assert want["hairpin", True] == filled["hairpin"]


@pytest.mark.sql_designs
def test_what_the_export_counts(store: Any, filled: dict[str, int]) -> None:
    documents = MemoryStore()
    done = export(store, documents)
    assert (done.designs, done.live, done.retired) == (6, 4, 2)
    assert done.by_id == (filled["cart"],)
    assert done.renamed == {} and done.left_out == ()
    assert done.documents == len(documents.names())
    assert done.rows["se_blocks"] == len(_in_database(store, "se_blocks"))

    manifest = documents.read_json("archive/export.json")
    assert manifest["format"] == "se-export/1"
    assert (manifest["designs"], manifest["live"], manifest["retired"]) == (6, 4, 2)
    assert manifest["by_id"] == [filled["cart"]]
    assert manifest["rows"] == done.rows and manifest["left_out"] == []
    assert manifest["converted"] == done.converted
    assert manifest["archive_only"] == list(done.archive_only)
    assert (
        f"se design {filled['caster']}: ws_trace at ord 9001: could not parse trace"
        in done.archive_only
    )
    assert manifest["tables"] == sorted(
        [*(table.name for table in TABLES), CATALOGUE.name]
    )


@pytest.mark.sql_designs
def test_where_the_documents_of_a_design_are(
    store: Any, filled: dict[str, int]
) -> None:
    documents = MemoryStore()
    export(store, documents)
    caster, cart, hairpin = filled["caster"], filled["cart"], filled["hairpin"]

    index = documents.read_json("designs/index.json")
    assert index["folders"] == {
        str(ref_id): BY_ID if name == "cart" else name.removesuffix("-again")
        for name, ref_id in _designs(filled).items()
    }
    assert index["next_id"] > max(filled.values())

    live = documents.read_json("designs/caster/design.json")
    assert (live["id"], live["slug"], live["retired_at"]) == (caster, "caster", None)
    assert live["card"] == "card of caster, edited"
    assert {block["name"] for block in live["tree"]["blocks"]} == {"fork", "hub", "cap"}
    assert index["next_uid"] > max(block["uid"] for block in live["tree"]["blocks"])

    # A retired design that kept its slug is the design of its folder; one
    # whose slug a later design took is found by its id only.
    kept = documents.read_json("designs/hairpin/design.json")
    assert (kept["id"], kept["slug"]) == (hairpin, "hairpin")
    assert kept["retired_at"] is not None
    assert kept["tree"] is None and kept["retired_tree"] is None
    gone = documents.read_json(f"designs/{BY_ID}/retired-{cart}.json")
    assert (gone["id"], gone["slug"], gone["tree"]) == (cart, None, None)
    assert documents.read_json("designs/cart/design.json")["id"] == filled["cart-again"]

    # Its rows are there all the same.
    assert (
        documents.read_json(f"designs/{BY_ID}/retired-{cart}/history.json")[
            "checkpoints"
        ]["before retirement"]["state"]
        is None
    )
    assert documents.read_json(f"designs/{BY_ID}/archive/{cart}/rows/se_blocks.json")[
        "rows"
    ]
    assert documents.read_json(f"designs/hairpin/archive/{hairpin}/rows/se_blocks.json")


# ── b. every row, once ───────────────────────────────────────────────────


def test_the_tables_are_those_of_the_schema(store: Any) -> None:
    """A table ``se_*`` or ``design_*`` that a migration adds has to be
    given a place in the export, or the copy is no longer complete."""
    with store.pool.connection() as conn:
        found = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
            "AND (left(table_name, 3) = 'se_' OR left(table_name, 7) = 'design_')"
        ).fetchall()
    assert {row[0] for row in found} == {t.name for t in TABLES} | {CATALOGUE.name}
    assert len({table.name for table in TABLES}) == len(TABLES)


@pytest.mark.sql_designs
def test_every_row_is_in_the_archive_of_one_design(
    store: Any, filled: dict[str, int]
) -> None:
    documents = MemoryStore()
    export(store, documents)
    archived = _archive(documents)

    empty = []
    for table in TABLES:
        held = _in_database(store, table.name)
        if table.named:
            # The rows a design names, whichever designs name them.
            wanted = {canonical_json(row) for row in archived.get(table.name, [])}
            assert wanted <= {canonical_json(row) for row in held}, table.name
        else:
            assert _same_rows(archived.get(table.name, []), held), table.name
        if not archived.get(table.name):
            empty.append(table.name)
    # And the fixture leaves no table of the export without a row.
    assert empty == []

    # Rows of an earlier save and of retired designs are among them.
    blocks = archived["se_blocks"]
    assert any(row["retired_at"] is not None for row in blocks)
    assert {row["ref_id"] for row in blocks} == set(_designs(filled).values())


@pytest.mark.sql_designs
def test_what_a_design_names_is_in_its_archive(
    store: Any, filled: dict[str, int]
) -> None:
    documents = MemoryStore()
    export(store, documents)
    rows = f"designs/caster/archive/{filled['caster']}/rows"

    def keys(table: str, column: str) -> list[Any]:
        return [
            row[column] for row in documents.read_json(f"{rows}/{table}.json")["rows"]
        ]

    assert keys("design_scenario_link", "scenario_id") == ["prototype"]
    assert keys("design_scenarios", "scenario_id") == ["prototype"]
    assert keys("design_service_environments", "env_id") == ["bench_week"]
    assert keys("design_scenario_load_cases", "case_id") == ["std_shock"]
    # The load case of its scenario and the one it is exempt from, and not
    # the third of the library.
    assert keys("design_load_cases", "case_id") == ["std_shock", "std_vibration"]
    assert keys("design_checkpoints", "label") == ["first"]
    assert keys("design_revisions", "rev") == [1]
    assert keys("design_states", "name") == ["open", "closed"]
    assert keys("design_block_state", "state_name") == ["open"]
    assert keys("design_transitions", "to_state") == ["closed"]
    assert keys("design_situations", "name") == ["parked"]
    assert keys("design_envelope_revisions", "reason") == ["the hub grew"]
    # A branch is with the design that is the branch.
    other = f"designs/unsorted/archive/{filled['unsorted']}/rows/design_branches.json"
    assert [row["parent_ref_id"] for row in documents.read_json(other)["rows"]] == [
        filled["caster"]
    ]
    assert f"{rows}/design_branches.json" not in documents.names()


@pytest.mark.sql_designs
def test_the_record_of_a_design_is_in_its_archive(
    store: Any, filled: dict[str, int]
) -> None:
    documents = MemoryStore()
    export(store, documents)
    caster, cart, paper = filled["caster"], filled["cart"], filled["a-paper"]
    archive = f"designs/caster/archive/{caster}"

    record = documents.read_json(f"{archive}/ref.json")
    assert (record["ref"]["ref_id"], record["ref"]["kind"]) == (caster, "se")
    assert record["ref"]["title"] == "Caster"
    assert [(row["id_kind"], row["id_value"]) for row in record["identifiers"]] == [
        ("cite_key", "caster")
    ]
    assert [(tag["namespace"], tag["value"]) for tag in record["tags"]] == [
        ("STATUS", "queued")
    ]
    (link,) = record["links"]
    assert (link["direction"], link["relation"]) == ("out", "derived-from")
    assert link["other"] == {
        "ref_id": paper,
        "kind": "paper",
        "title": "A paper",
        "slug": "a-paper",
        "retired_at": None,
        "handle": f"pa{paper}",
    }
    # The link from another record is named with the design it points at,
    # and the record it comes from is not followed.
    (back,) = documents.read_json(f"designs/{BY_ID}/archive/{cart}/ref.json")["links"]
    assert (back["direction"], back["other"]["handle"]) == ("in", f"pa{paper}")
    assert not [name for name in documents.names() if f"/{paper}/" in name]

    chunks = documents.read_json(f"{archive}/chunks.json")["chunks"]
    assert _same_rows(
        [
            {key: value for key, value in chunk.items() if key != "blob"}
            for chunk in chunks
        ],
        [
            {key: value for key, value in row.items() if key != "tsv"}
            for row in _in_database(store, "chunks")
            if row["ref_id"] == caster
        ],
    )
    by_ord = {chunk["ord"]: chunk for chunk in chunks}
    assert [chunk["ord"] for chunk in chunks] == sorted(by_ord)
    assert by_ord[-1]["chunk_kind"] == "card_combined"
    assert by_ord[-1]["text"] == "card of caster, edited"
    assert by_ord[9000]["chunk_kind"] == "ws_trace"
    assert json.loads(by_ord[9000]["text"]) == {"frames": []}
    assert all("tsv" not in chunk for chunk in chunks)
    blob = by_ord[9001]["blob"]
    assert (blob["mime"], blob["size_bytes"]) == ("application/octet-stream", 3)
    assert documents.read_bytes(f"{archive}/{blob['document']}") == b"\x00\x01\x02"
    assert "blob" not in by_ord[9000]


@pytest.mark.sql_designs
def test_the_catalogue_is_exported_whole(store: Any, filled: dict[str, int]) -> None:
    with store.pool.connection() as conn:
        conn.execute(
            "INSERT INTO se_hexfold_catalogue "
            "(key_hash, zone, key_json, row_json, source, hexfold_version) "
            "VALUES ('h1', 'edge', %s, %s, 'test', '0')",
            (Jsonb({"a": 1}), Jsonb({"b": 2})),
        )
    documents = MemoryStore()
    done = export(store, documents)
    kept = documents.read_json("archive/rows/se_hexfold_catalogue.json")
    assert kept["table"] == "se_hexfold_catalogue"
    assert _same_rows(kept["rows"], _in_database(store, "se_hexfold_catalogue"))
    assert done.rows["se_hexfold_catalogue"] == 1


# ── c. the document store goes on from the export ────────────────────────


@pytest.mark.sql_designs
def test_a_document_store_goes_on_from_the_export(
    store: Any, filled: dict[str, int], tmp_path: Path
) -> None:
    export(store, DirectoryStore(tmp_path))
    designs = loaded(
        DirectoryStore(tmp_path),
        target=DirectoryStore(tmp_path / "loaded", create=True),
    ).designs
    every_uid = {
        row["uid"] for row in _in_database(store, "se_blocks") if row["uid"] is not None
    }

    # An edit keeps the uids and takes a new one that no block ever had.
    caster = filled["caster"]
    tree = designs.load(caster)
    before = designs.block_uids(caster)
    apply_ops(tree, [{"op": "add_block", "name": "tyre", "parent": "hub"}])
    designs.save(ref_id=caster, tree=tree, card_text="card")
    after = designs.block_uids(caster)
    assert {name: after[name] for name in before} == before
    assert after["tyre"] not in every_uid

    # Allocation continues above the highest adopted thing.
    new = designs.create(slug="new", title="New", meta={})
    assert new.id > max(_designs(filled).values())

    # Both displaced designs are listed without a number.
    hairpin = filled["hairpin"]
    again = designs.create(slug="hairpin", title="Hairpin 2", meta={})
    assert designs.find("hairpin").id == again.id
    assert designs.find(hairpin, include_retired=True) is None
    assert designs.find(filled["cart"], include_retired=True) is None
    assert (
        sum(r.id is None for r in designs.newest(limit=50, include_retired=True)) == 2
    )


@pytest.mark.sql_designs
def test_an_export_goes_to_a_place_without_designs(
    store: Any, filled: dict[str, int]
) -> None:
    documents = MemoryStore()
    export(store, documents)
    with pytest.raises(Conflict, match="already hold designs"):
        export(store, documents)


@pytest.mark.sql_designs
def test_the_designs_do_not_go_where_the_rest_of_the_export_is(
    store: Any, filled: dict[str, int]
) -> None:
    """Under ``archive`` a design named ``export.json`` would make the
    report of the export a directory."""
    documents = MemoryStore()
    for prefix in (
        "archive",
        "archive/designs",
        "Designs",
        "a//b",
        "catalogue",
        "a/scenarios.json",
    ):
        with pytest.raises(BadName):
            export(store, documents, prefix=prefix)
    assert documents.names() == []
    assert export(store, documents, prefix="kept/archive").complete
    assert "kept/archive/caster/design.json" in documents.names()
    assert "archive/export.json" in documents.names()


@pytest.mark.sql_designs
def test_an_export_that_did_not_finish_is_no_store_of_designs(
    store: Any, filled: dict[str, int]
) -> None:
    """The index is the last write. Without it the export cannot be loaded; a second export does not write among them."""

    class Dies(MemoryStore):
        def write_json(self, name: str, value: Any, *, expect: Any) -> str:
            if name == "designs/index.json":
                raise OSError("no space left")
            return super().write_json(name, value, expect=expect)

    documents = Dies()
    with pytest.raises(OSError, match="no space"):
        export(store, documents)
    left = documents.names()
    assert "designs/caster/design.json" in left and "archive/export.json" in left
    with pytest.raises(DocumentMissing, match="index.json"):
        converted(documents)

    with pytest.raises(Conflict, match="an export that did not finish"):
        export(store, documents)
    assert documents.names() == left

    # Documents that are no part of an export are not in its way.
    kept = MemoryStore()
    kept.write_json("other/notes.json", {"not": "a design"}, expect=None)
    assert export(store, kept).complete
    assert len(loaded(kept).designs.newest(limit=50)) == 4
    assert kept.read_json("other/notes.json") == {"not": "a design"}


@pytest.mark.sql_designs
def test_without_a_place_nothing_is_written_and_the_report_is_the_same(
    store: Any, filled: dict[str, int]
) -> None:
    dry = export(store, None)
    wet = export(store, MemoryStore())
    assert not dry.written and wet.written
    for name in (
        "designs",
        "live",
        "retired",
        "by_id",
        "rows",
        "documents",
        "converted",
        "archive_only",
    ):
        assert getattr(dry, name) == getattr(wet, name), name
    assert dry.left_out == wet.left_out == ()


@pytest.mark.sql_designs
def test_the_export_writes_nothing_into_the_database(
    store: Any, filled: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    def held() -> dict[str, list[Any]]:
        tables = [table.name for table in TABLES] + [
            CATALOGUE.name,
            "refs",
            "chunks",
            "links",
        ]
        return {
            table: sorted(map(canonical_json, _in_database(store, table)))
            for table in tables
        }

    before = held()
    statements = []
    execute = psycopg.Cursor.execute

    def observed(cursor, query, *args, **kwargs):
        statement = (
            query.as_string(cursor.connection)
            if isinstance(query, psycopg.sql.Composable)
            else query
        )
        statements.append(statement)
        return execute(cursor, query, *args, **kwargs)

    # psycopg sends its transaction boundaries directly, outside Cursor.execute.
    command = psycopg.Connection._exec_command

    def transaction_command(conn, query, *args, **kwargs):
        if query not in (b"BEGIN", b"COMMIT"):
            statements.append(query.decode())
        return command(conn, query, *args, **kwargs)

    # Start observing after the pool has run its connection health check.
    with store.pool.connection() as conn, monkeypatch.context() as patch:
        patch.setattr(store.pool, "connection", lambda: nullcontext(conn))
        patch.setattr(psycopg.Cursor, "execute", observed)
        patch.setattr(psycopg.Connection, "_exec_command", transaction_command)
        done = export(store, MemoryStore())
    assert done.complete
    allowed = (
        "SELECT",
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        "SAVEPOINT",
        "RELEASE",
        "ROLLBACK TO",
    )
    counts = Counter(dict.fromkeys(allowed, 0))
    for statement in statements:
        sql = " ".join(statement.upper().split()).removesuffix(";")
        assert ";" not in sql, statement
        if sql == allowed[1]:
            counts[sql] += 1
        else:
            kind = next(
                (
                    k
                    for k in ("SELECT", "SAVEPOINT", "RELEASE", "ROLLBACK TO")
                    if sql.startswith(k + " ")
                ),
                None,
            )
            assert kind is not None, statement
            counts[kind] += 1
    print(", ".join(f"{kind}: {count}" for kind, count in counts.items()))
    assert counts["SELECT"] > 0 and counts[allowed[1]] == 1
    assert counts["SAVEPOINT"] == counts["RELEASE"] >= done.live
    assert held() == before


# ── d. what is not copied is named ───────────────────────────────────────


@pytest.mark.sql_designs
def test_a_table_the_export_does_not_know_is_named(
    store: Any, filled: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    fewer = tuple(table for table in TABLES if table.name != "se_notes")
    monkeypatch.setattr(export_documents, "TABLES", fewer)
    done = export(store, MemoryStore())
    assert done.left_out == ("table se_notes: not known to this export",)
    assert not done.complete


@pytest.mark.sql_designs
def test_rows_that_hang_on_no_se_design_are_named(
    store: Any, filled: dict[str, int]
) -> None:
    with store.pool.connection() as conn:
        conn.execute(
            "INSERT INTO se_notes (ref_id, name, kind, body) "
            "VALUES (%s, 'stray', 'question', 'whose is this')",
            (filled["a-paper"],),
        )
    done = export(store, MemoryStore())
    assert done.left_out == (
        "table se_notes: 1 rows hang on a record that is not an se design",
    )


@pytest.mark.sql_designs
def test_a_design_whose_tree_cannot_be_read_is_exported_and_named(
    store: Any, filled: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    load = persist.load_tree
    caster = filled["caster"]

    def breaks(store: Any, ref_id: int, **how: Any) -> Any:
        if ref_id == caster:
            how["conn"].execute("SELECT 1 FROM no_such_table")
        return load(store, ref_id, **how)

    monkeypatch.setattr(persist, "load_tree", breaks)
    documents = MemoryStore()
    done = export(store, documents)
    (said,) = done.left_out
    assert said.startswith(f"se design {caster} ('caster'): its tree was not read: ")
    assert "no_such_table" in said and not done.complete
    # The record and the rows of that design are there, and the designs
    # read after it were read.
    assert documents.read_json("designs/caster/design.json")["tree"] is None
    assert documents.read_json(f"designs/caster/archive/{caster}/rows/se_blocks.json")
    assert documents.read_json("designs/unsorted/design.json")["tree"] is not None
    assert (done.designs, done.live) == (6, 4)


@pytest.mark.sql_designs
def test_what_stays_with_precis_mcp_is_counted(
    store: Any, filled: dict[str, int]
) -> None:
    done = export(store, MemoryStore())
    exported = {table.name for table in TABLES} | {
        "chunks",
        "links",
        "ref_tags",
        "ref_identifiers",
        "chunk_blobs",
    }
    assert all(count > 0 for count in done.elsewhere.values())
    assert not {name.split(".")[0] for name in done.elsewhere} & exported

    # A column points at a record by its foreign key, and by its name
    # where a table declares none, as ``se_notes`` does.
    with store.pool.connection() as conn:
        pointing = conn.execute(
            export_documents._POINTING_SQL,
            {"table": "refs", "key": "ref_id", "named": "(^|_)ref_id$"},
        ).fetchall()
    assert ("se_blocks", "ref_id") in pointing
    assert ("se_notes", "ref_id") in pointing
    assert ("design_branches", "parent_ref_id") in pointing
    assert ("refs", "ref_id") not in pointing


@pytest.mark.sql_designs
def test_a_design_is_not_left_out_for_its_name(store: Any) -> None:
    """The SQL store takes any text for a slug. A slug that cannot name a
    folder is changed, and the design says what it was."""
    designs = host_of(store).designs
    odd = _saved(designs, "My Box", SAMPLES["caster"])
    plain = _saved(designs, "my-box", SAMPLES["caster"])
    index = _saved(designs, "index.json", SAMPLES["caster"])

    documents = MemoryStore()
    done = export(store, documents)
    assert done.renamed == {
        odd: ("My Box", f"my-box-{odd}"),
        index: ("index.json", f"index.json-{index}"),
    }
    assert done.complete and done.designs == 3

    kept = loaded(documents).designs
    assert kept.find("my-box").id == plain
    found = kept.find(f"my-box-{odd}")
    assert (found.id, found.title) == (odd, "My Box")
    body = documents.read_json(f"designs/my-box-{odd}/design.json")
    assert (body["slug"], body["slug_was"]) == (f"my-box-{odd}", "My Box")
    assert _json(kept.load(odd)) == _json(designs.load(odd))
    assert kept.find(index).slug == f"index.json-{index}"


def test_a_slug_for_a_folder() -> None:
    taken: set[str] = {"box"}
    assert folder_slug("My Box", 7, taken) == "my-box"
    assert folder_slug("My  Box!", 8, taken) == "my-box-8"
    assert folder_slug("Box", 9, taken) == "box-9"
    assert folder_slug("index.json", 10, taken) == "index.json-10"
    assert folder_slug("..hidden.", 11, taken) == "hidden"
    assert folder_slug("", 12, taken) == "design-12"
    assert folder_slug(None, 13, taken) == "design-13"
    assert folder_slug("ÄÖ", 14, taken) == "design-14"
    assert taken >= {"my-box", "my-box-8", "box-9", "hidden", "design-12"}


# ── the command ──────────────────────────────────────────────────────────


def _args(dsn: str, **given: Any) -> argparse.Namespace:
    args = {"root": None, "dry_run": False, "prefix": "designs"}
    return argparse.Namespace(
        se_cmd="export-documents", database_url=dsn, **{**args, **given}
    )


@pytest.mark.sql_designs
def test_the_command_writes_the_designs_and_reports(
    store: Any, filled: dict[str, int], tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = tmp_path / "out"
    se_cli.run(_args(store.dsn, root=str(root)))
    said = capsys.readouterr().out.splitlines()
    assert said[0].startswith(
        "se export-documents: 6 designs (4 live, 2 retired, 1 of them by id), "
    )
    assert said[0].endswith(f"documents written under {root}")
    assert said[-1] == "  the copy is complete"
    assert len(loaded(DirectoryStore(root)).designs.newest(limit=50)) == 4


@pytest.mark.sql_designs
def test_the_command_reads_and_writes_nothing_when_asked(
    store: Any, filled: dict[str, int], tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    se_cli.run(_args(store.dsn, dry_run=True, root=str(tmp_path / "out")))
    said = capsys.readouterr().out.splitlines()
    assert said[0].endswith("documents to write (dry run)")
    assert not (tmp_path / "out").exists()
    with pytest.raises(SystemExit, match="--root DIR, or --dry-run"):
        se_cli.run(_args(store.dsn))


@pytest.mark.sql_designs
def test_the_command_says_why_it_does_not_write_to_a_place(
    store: Any, filled: dict[str, int], tmp_path: Path
) -> None:
    root = tmp_path / "out"
    se_cli.run(_args(store.dsn, root=str(root)))
    with pytest.raises(SystemExit, match="already hold designs"):
        se_cli.run(_args(store.dsn, root=str(root)))
    with pytest.raises(SystemExit, match="cannot go under 'archive'"):
        se_cli.run(_args(store.dsn, root=str(tmp_path / "two"), prefix="archive"))


@pytest.mark.sql_designs
def test_the_command_fails_when_the_copy_is_not_complete(
    store: Any,
    filled: dict[str, int],
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fewer = tuple(table for table in TABLES if table.name != "se_notes")
    monkeypatch.setattr(export_documents, "TABLES", fewer)
    with pytest.raises(SystemExit) as stopped:
        se_cli.run(_args(store.dsn, root=str(tmp_path / "out")))
    assert stopped.value.code == se_cli.EXIT_INCOMPLETE
    said = capsys.readouterr().out
    assert "NOT IN THE DOCUMENTS: table se_notes: not known to this export" in said
    assert said.splitlines()[-1] == "  the copy is NOT complete: see above"


@pytest.mark.sql_designs
def test_the_session_of_the_command_cannot_write(store: Any) -> None:
    import psycopg

    from precis.store import Store

    reader = Store.connect(se_cli.read_only_dsn(store.dsn))
    try:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            with reader.pool.connection() as conn:
                conn.execute("DELETE FROM se_blocks")
    finally:
        reader.close()


#: Every kind of statement the command may send, pool and driver included.
#: A statement of another kind fails the test below, which also prints the
#: counts (``-s``): they are what the runbook of a production run quotes.
SENT_BY_THE_COMMAND = {
    "SELECT",
    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
    "SET TIME ZONE 'UTC'",
    "(the empty statement)",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
    "ROLLBACK TO",
}


@pytest.mark.sql_designs
def test_every_kind_of_statement_the_command_sends(
    store: Any,
    filled: dict[str, int],
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: Counter[str] = Counter()

    def kind(query: Any, conn: Any) -> str:
        if isinstance(query, psycopg.sql.Composable):
            query = query.as_string(conn)
        if isinstance(query, bytes):
            query = query.decode()
        text = " ".join(str(query).split()).removesuffix(";")
        assert ";" not in text, text
        if not text:
            return "(the empty statement)"
        upper = text.upper()
        if upper.startswith("SET "):
            return text
        if upper.startswith("ROLLBACK TO "):
            return "ROLLBACK TO"
        return upper.split()[0]

    def spy(owner: type, name: str, connection: Any) -> None:
        real = getattr(owner, name)

        def observed(this: Any, query: Any, *args: Any, **kwargs: Any) -> Any:
            sent[kind(query, connection(this))] += 1
            return real(this, query, *args, **kwargs)

        monkeypatch.setattr(owner, name, observed)

    for name in ("execute", "executemany", "copy", "stream"):
        spy(psycopg.Cursor, name, lambda cursor: cursor.connection)
    # The driver sends the bounds of a transaction itself, past the cursor.
    spy(psycopg.Connection, "_exec_command", lambda conn: conn)

    se_cli.run(_args(store.dsn, root=str(tmp_path / "out")))
    assert capsys.readouterr().out.splitlines()[-1] == "  the copy is complete"
    with capsys.disabled():
        print("\n" + "; ".join(f"{k}: {n}" for k, n in sorted(sent.items())))
    assert set(sent) <= SENT_BY_THE_COMMAND, sorted(set(sent) - SENT_BY_THE_COMMAND)
    assert sent["SELECT"] > 0
    assert sent["SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"] == 1
    # a savepoint is released also when it was rolled back to
    assert sent["SAVEPOINT"] == sent["RELEASE"] >= sent["ROLLBACK TO"]


def test_read_only_dsn_keeps_the_options_it_was_given() -> None:
    from psycopg.conninfo import conninfo_to_dict

    plain = conninfo_to_dict(se_cli.read_only_dsn("postgresql://u@h:5432/d"))
    assert plain["options"] == "-c default_transaction_read_only=on"
    kept = conninfo_to_dict(
        se_cli.read_only_dsn("host=h dbname=d options='-c statement_timeout=5s'")
    )
    assert kept["options"] == (
        "-c statement_timeout=5s -c default_transaction_read_only=on"
    )


def test_the_row_of_the_command_says_what_its_parser_says() -> None:
    (row,) = COMMANDS
    assert (row.name, row.module) == ("se", "precis_se.cli.se")
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    se_cli.add_parser(sub)
    (action,) = sub._choices_actions
    assert action.help == row.help
    args = parser.parse_args(["se", "export-documents", "--dry-run"])
    assert (args.se_cmd, args.dry_run, args.root, args.prefix) == (
        "export-documents",
        True,
        None,
        "designs",
    )


def test_the_report_of_an_export_that_is_not_complete() -> None:
    done = export_documents.Exported(
        designs=2,
        live=1,
        retired=1,
        by_id=(4,),
        renamed={3: ("My Box", "my-box")},
        rows={"se_blocks": 5},
        documents=9,
        left_out=("table se_extra: not known to this export",),
        elsewhere={"findings.ref_id": 2},
        converted={"revisions": 1, "history": 1},
        archive_only=("se design 3: field: 1 chunk",),
        written=False,
    )
    assert report_lines(done, "(dry run)") == [
        "se export-documents: 2 designs (1 live, 1 retired, 1 of them by id), "
        "9 documents to write (dry run)",
        "  rows: se_blocks 5",
        "  as documents of the host: revisions 1, history 1",
        "  in the archive only: se design 3: field: 1 chunk",
        "  renamed: se design 3: 'My Box' is 'my-box'",
        "  NOT IN THE DOCUMENTS: table se_extra: not known to this export",
        "  left with precis-mcp (rows that hang on a design): findings.ref_id 2",
        "  the copy is NOT complete: see above",
    ]


@pytest.fixture
def unlinked_scenario(store):
    # The database fixture preserves the scenario library between tests.
    with store.pool.connection() as conn:
        conn.execute(
            "INSERT INTO design_scenarios (scenario_id, name) VALUES ('export-unused', 'Unused')"
        )
    yield
    with store.pool.connection() as conn:
        conn.execute("DELETE FROM design_scenarios WHERE scenario_id = 'export-unused'")


@pytest.fixture
def host_export(store, unlinked_scenario):
    sql = host_of(store)
    # The branch comes first in the export, before its parent's branch row.
    branch = _new(sql.designs, "trial")
    ref = _new(sql.designs, "wheel")
    for n in (1, 2):
        ops = ([{"op": "add_block", "name": "rim"}] if n == 1 else []) + [
            {"op": "set_pose", "block": "rim", "pose": f"[0 0 {n}] m"}
        ]
        with sql.designs.mutation(ref) as tx:
            tree = sql.designs.load(ref, tx=tx)
            apply_ops(tree, ops)
            sql.designs.save(ref_id=ref, tree=tree, card_text="wheel", tx=tx)
            sql.history.mint_envelope_revision(ref, reason=f"limit {n}", tx=tx)
            sql.history.record_save(ref, ops=ops, turn=f"turn {n}", tx=tx)
        if n == 1:
            sql.history.checkpoint(
                ref,
                label="first",
                headline={"stage": 1},
                reason="before moving the rim",
                set_by="tech",
            )
    parent = sql.history.record_branch(ref, reason="original")
    sql.history.record_branch(
        branch, reason="trial", parent_ref_id=ref, parent_branch_id=parent.id
    )
    uid = sql.designs.block_uids(ref)["rim"]
    sql.states.set_states(
        ref,
        uid,
        [
            BlockState(uid, "open", descr="released", occupancy={"a": None}),
            BlockState(uid, "closed"),
        ],
    )
    sql.states.set_state_pose(ref, uid, "open", {"xyz": [1, 0, 0]})
    sql.states.set_transitions(
        ref,
        uid,
        [
            Transition(
                uid,
                "open",
                "closed",
                "mechanical",
                driver_ref="latch",
                params={"force": 1},
                requires={"cycles": 10},
            )
        ],
    )
    sql.states.set_current_state(ref, uid, "open", set_by="tech")
    sql.states.set_design_scenario(ref, "mass_production", set_by="tech")
    sql.designs.keep_run(
        ref, workspace="mill", manifest="first", trace=_run("build", 1), truncated=True
    )
    sql.designs.keep_run(ref, workspace="mill", manifest="second", trace=None)
    sql.hexfold.put(
        [
            dict(
                key_hash="h1",
                key={"a": 1},
                row={"b": 2},
                zone="edge",
                source="fixture",
                hexfold_version="1",
            )
        ]
    )

    docs = MemoryStore()
    prefix = "a/designs"
    done = export(store, docs, prefix=prefix)
    assert done.complete
    assert done.converted == dict(
        revisions=2,
        history=2,
        states=1,
        traces_op=1,
        traces_runs=2,
        catalogue=1,
        scenarios=1,
    )
    return sql, loaded(docs, prefix=prefix), ref, branch, uid, docs


@pytest.mark.sql_designs
def test_exported_history_answers_as_the_database_does(host_export):
    sql, kept, ref, child, _, _ = host_export
    old = sql.history
    new = kept.history
    cps = {c.id: c.label for c in old.list_checkpoints(ref)}

    def document_revision(r):
        assert cps[r.checkpoint_id] == f"rev-{r.rev}"
        return replace(r, checkpoint_id=r.rev)

    def shared(r):
        # The documents' revision also carries ``state``; an exported save
        # has none (its tree is in the archive).
        return (r.rev, r.ops, r.turn, r.checkpoint_id, r.created_at)

    listed = new.list_revisions(ref)
    assert [r.state for r in listed] == [None] * len(listed)
    assert [shared(r) for r in listed] == [
        shared(document_revision(r)) for r in old.list_revisions(ref)
    ]
    for n in (1, 2):
        assert shared(new.revision(ref, n)) == shared(
            document_revision(old.revision(ref, n))
        )
    checkpoints = old.list_checkpoints(ref)
    ids = {"rev-1": 1, "rev-2": 2, "first": -1}
    assert new.list_checkpoints(ref) == [
        replace(c, id=ids[c.label]) for c in checkpoints
    ]
    for c in checkpoints:
        assert old.load_checkpoint(ref, c.label).payload
        assert new.load_checkpoint(ref, c.label) is None
    assert new.revision_log(ref) == old.revision_log(ref)
    assert new.current_revision(ref) == old.current_revision(ref) == 2
    assert new.get_branch(ref) == replace(old.get_branch(ref), id=ref)
    assert old.get_branch(child).parent_branch_id == old.get_branch(ref).id
    assert new.get_branch(child) == replace(
        old.get_branch(child), id=child, parent_branch_id=ref
    )
    assert new.record_save(ref, ops=[]) == 3
    assert new.checkpoint(ref, label="next").id == -2


@pytest.mark.sql_designs
def test_exported_states_answer_as_the_database_does(host_export):
    sql, kept, ref, _, uid, _ = host_export
    assert kept.states.design_states(ref) == sql.states.design_states(ref)
    assert kept.states.transitions_for(ref, uid) == sql.states.transitions_for(ref, uid)
    assert (
        kept.states.current_state(ref, uid)
        == sql.states.current_state(ref, uid)
        == "open"
    )
    assert kept.states.design_scenario(ref) == sql.states.design_scenario(ref)
    assert kept.states.list_scenarios() == sql.states.list_scenarios()
    assert kept.states.get_scenario("export-unused").service_environment is None


@pytest.mark.sql_designs
def test_exported_traces_answer_as_the_database_does(host_export):
    sql, kept, ref, _, _, docs = host_export
    traces = kept.designs.load(ref).traces
    old = sql.designs.load(ref).traces
    for record in (
        {},
        {"root": OP_TRACE_ROOT},
        {"run_job": ref, "root": "build"},
        {"root": "missing"},
    ):
        assert traces(record) == old(record)
    assert traces({}) == _run("build", 1)
    assert traces({"root": OP_TRACE_ROOT})["frames"][-1]["qual"] == "set_pose"
    one, two = [docs.read_json(f"a/designs/wheel/traces/runs/{n}.json") for n in (1, 2)]
    assert (one["manifest"], one["truncated"], one["workspace"]) == (
        "first",
        True,
        "mill",
    )
    assert (two["manifest"], two["trace"]) == ("second", None)


@pytest.mark.sql_designs
def test_exported_catalogue_answers_as_the_database_does(host_export):
    sql, kept, _, _, _, docs = host_export
    assert kept.hexfold.rows() == sql.hexfold.rows() == [("edge", {"b": 2})]
    assert kept.hexfold.get("h1") == sql.hexfold.get("h1")
    (raw,) = docs.read_json("archive/rows/se_hexfold_catalogue.json")["rows"]
    assert docs.read_json("a/catalogue/h1.json") == {
        "format": 1,
        "key": {"a": 1},
        "row": {"b": 2},
        "zone": "edge",
        "source": "fixture",
        "hexfold_version": "1",
        "updated_at": raw["updated_at"],
    }


@pytest.mark.sql_designs
@pytest.mark.parametrize(
    ("prefix", "name"),
    [
        ("designs", "catalogue/row.json"),
        ("designs", "scenarios.json"),
        ("a/designs", "a/catalogue/row.json"),
        ("a/designs", "a/scenarios.json"),
    ],
)
def test_export_refuses_an_existing_library(store, prefix, name):
    docs = MemoryStore()
    docs.write_json(name, {"original": 1}, expect=None)
    with pytest.raises(Conflict, match="an export that did not finish"):
        export(store, docs, prefix=prefix)
    assert docs.names() == [name] and docs.read_json(name) == {"original": 1}
