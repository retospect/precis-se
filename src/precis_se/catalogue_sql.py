"""The hexfold catalogue in the se_hexfold_catalogue table."""

from __future__ import annotations

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb


def get(conn: Connection, key_hash: str) -> tuple[str, dict[str, Any]] | None:
    return conn.execute(
        "SELECT zone, row_json FROM se_hexfold_catalogue WHERE key_hash = %s",
        (key_hash,),
    ).fetchone()


def put(conn: Connection, rows: list[dict[str, Any]], *, force: bool = False) -> None:
    conflict = (
        "DO UPDATE SET zone = EXCLUDED.zone, key_json = EXCLUDED.key_json, "
        "row_json = EXCLUDED.row_json, source = EXCLUDED.source, "
        "hexfold_version = EXCLUDED.hexfold_version, updated_at = now()"
        if force
        else "DO NOTHING"
    )
    for row in rows:
        conn.execute(
            "INSERT INTO se_hexfold_catalogue "
            "(key_hash, zone, key_json, row_json, source, hexfold_version) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            f"ON CONFLICT (key_hash) {conflict}",
            (
                row["key_hash"],
                row["zone"],
                Jsonb(row["key"]),
                Jsonb(row["row"]),
                row["source"],
                row["hexfold_version"],
            ),
        )


def rows(
    conn: Connection,
    *,
    zone: str | None = None,
    source: str | None = None,
    without_source: str | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    sql = "SELECT zone, row_json FROM se_hexfold_catalogue"
    where = []
    params = []
    for predicate, value in (
        ("zone = %s", zone),
        ("source = %s", source),
        ("source <> %s", without_source),
    ):
        if value is not None:
            where.append(predicate)
            params.append(value)
    if where:
        sql += " WHERE " + " AND ".join(where)
    return conn.execute(sql + " ORDER BY key_hash", tuple(params)).fetchall()
