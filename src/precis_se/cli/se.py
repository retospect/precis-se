"""``precis se``: commands on the se designs of a database.

``precis se export-documents --root DIR`` writes every se design of the
database, live and retired, as documents under DIR
(:mod:`precis_se.export_documents`): the copy to keep before the ``se_*``
tables are left behind. DIR is made when it is not there and must hold
neither designs nor what an earlier export left. ``--dry-run`` reads,
prints the same report and writes nothing.

The database is opened read-only: PostgreSQL refuses a write on the
session, whatever the code that runs on it does.

Exit status: 0 when the copy is complete, 3 when the report names
something that the database holds of the designs and no document carries.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Never

from precis.cli._common import resolve_dsn

#: The export found something that is in no document.
EXIT_INCOMPLETE = 3


def add_parser(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register the se document commands."""
    p = sub.add_parser(
        "se",
        help="Commands on the se designs of a database.",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ssub = p.add_subparsers(dest="se_cmd", required=True)

    ed = ssub.add_parser(
        "export-documents",
        help="Write every se design, live and retired, as documents.",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ed.add_argument(
        "--root",
        default=None,
        metavar="DIR",
        help="The directory the documents go under. It must hold no export.",
    )
    ed.add_argument(
        "--dry-run",
        action="store_true",
        help="Read and report; write nothing. Needs no --root.",
    )
    ed.add_argument(
        "--prefix",
        default="designs",
        metavar="NAME",
        help="The folder of the designs under DIR (default: designs).",
    )
    ed.add_argument(
        "--database-url", default=None, help="Override PRECIS_DATABASE_URL."
    )
    ed.set_defaults(func=run)

    ld = ssub.add_parser(
        "load-documents",
        help="Load a sealed export into a directory and check it.",
        description=(
            "Load a sealed export into an empty directory and check it. "
            "For production, the operator calls precis_se.load_documents.load "
            "and check with the export and the host's document store."
        ),
    )
    ld.add_argument(
        "--source",
        required=True,
        type=Path,
        metavar="DIR",
        help="Directory holding the sealed export.",
    )
    ld.add_argument(
        "--to",
        required=True,
        type=Path,
        metavar="DIR",
        help="Destination directory (created for a load).",
    )
    ld.add_argument(
        "--check-only",
        action="store_true",
        help="Check an existing destination without writing.",
    )
    ld.add_argument("--prefix", default="designs", help="Design folder in the export.")
    ld.set_defaults(func=run)
    return p


def run(args: argparse.Namespace) -> None:
    """Dispatch ``precis se <cmd>``."""
    if args.se_cmd == "export-documents":
        _export_documents(args)
    elif args.se_cmd == "load-documents":
        _load_documents(args)


def read_only_dsn(dsn: str) -> str:
    """``dsn`` with every transaction of the session read-only: PostgreSQL
    then refuses a write, whatever the code that runs on it does."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    options = str(conninfo_to_dict(dsn).get("options") or "")
    read_only = "-c default_transaction_read_only=on"
    return make_conninfo(dsn, options=f"{options} {read_only}".strip())


def _export_documents(args: argparse.Namespace) -> None:
    if not args.dry_run and not args.root:
        raise SystemExit("precis se export-documents: give --root DIR, or --dry-run")

    from mcp_dispatch_store import BadName, DirectoryStore

    from precis.errors import Conflict
    from precis.store import Store
    from precis_se.export_documents import export, report_lines

    dsn = read_only_dsn(resolve_dsn(getattr(args, "database_url", None)))
    documents = None if args.dry_run else DirectoryStore(args.root, create=True)
    store = Store.connect(dsn)
    try:
        done = export(store, documents, prefix=args.prefix)
    except (BadName, Conflict) as exc:
        # asked for a place the export does not write to: nothing was written
        raise SystemExit(f"precis se export-documents: {exc}") from None
    finally:
        store.close()
    where = f"under {args.root}" if done.written else "(dry run)"
    for line in report_lines(done, where):
        print(line)
    if not done.complete:
        raise SystemExit(EXIT_INCOMPLETE)


def _refuse_load(reason: str) -> Never:
    print(f"precis se load-documents: {reason}", file=sys.stderr)
    raise SystemExit(2)


def _load_documents(args: argparse.Namespace) -> None:
    from mcp_dispatch_store import DirectoryStore

    from precis_se.load_documents import check, load, report_lines

    try:
        source = DirectoryStore(args.source)
        target = Path(args.to).resolve()
        done = None
        if not args.check_only:
            if target.is_relative_to(source.root.resolve()):
                _refuse_load("destination is inside the sealed source")
            if target.is_dir() and any(target.iterdir()):
                _refuse_load("destination directory is not empty")
        destination = DirectoryStore(target, create=not args.check_only)
        if not args.check_only:
            done = load(source, destination, prefix=args.prefix)
        findings = check(source, destination, prefix=args.prefix)
    except (OSError, ValueError, KeyError):
        # Store exceptions can quote document values or local filesystem paths.
        _refuse_load("cannot read the export or open the destination")
    for line in report_lines(done, findings):
        print(line)
    if findings:
        raise SystemExit(EXIT_INCOMPLETE)
