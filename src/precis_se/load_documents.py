"""Translate a database export into documents for the se namespace.

The version 1 index identifies each earlier owner of a folder. Resolve those
owners before converting branch references or relocating their side documents.
The caller applies the returned writes. Hosts that already own the things
need only the writes.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from mcp_dispatch_store import DocumentStore, Write, check_name, is_json_name

from precis_se.design_documents import DESIGN_FORMAT, INDEX_FORMAT


@dataclass(frozen=True)
class Adopt:
    """The exported number of a design that still holds a slug."""

    number: int
    slug: str


def converted(
    source: DocumentStore, *, prefix: str = "designs"
) -> tuple[list[Write], list[Adopt]]:
    """Plan a single load, returning new documents and existing slug holders."""
    index_name = f"{check_name(prefix)}/index.json"
    index = source.read_json(index_name)
    owners: dict[str, list[int]] = defaultdict(list)
    paths: dict[int, str] = {}
    identities: dict[int, str] = {}
    relocated: dict[str, str] = {}
    histories = set()
    bodies = {}
    adopted = []
    for number, folder in sorted((int(n), f) for n, f in index["folders"].items()):
        owners[folder].append(number)
        base = f"{prefix}/{folder}"
        old = f"{base}/retired-{number}"
        displaced = folder == "by-id" or source.revision(old + ".json") is not None
        name = old + ".json" if displaced else base + "/design.json"
        body = dict(source.read_json(name))
        if body.pop("id") != number:
            raise ValueError(
                f"design number in {name!r} disagrees with the export index"
            )
        identity = (
            body.get("identity")
            or uuid.uuid5(uuid.NAMESPACE_URL, f"se-design:{number}").hex
        )
        identities[number] = identity
        if displaced:
            relocated[old] = f"{prefix}/by-id/retired-{identity}"
            paths[number] = relocated[old] + ".json"
        else:
            paths[number] = name
            adopted.append(Adopt(number, folder))
        histories.add((old if displaced else base) + "/history.json")
        bodies[name] = (
            paths[number],
            {**body, "identity": identity, "format": DESIGN_FORMAT},
        )

    writes = []
    for name in source.names(prefix + "/"):
        parts = name[len(prefix) + 1 :].split("/")
        if parts[1:2] == ["archive"] or (
            parts[0] == "archive" and "archive" not in owners
        ):
            continue
        target = name
        if name == index_name:
            content = {
                "format": INDEX_FORMAT,
                "next_uid": index["next_uid"],
            }
        elif name in bodies:
            target, content = bodies[name]
        else:
            # Side documents have at most one retired-owner folder after the slug.
            base = "/".join([prefix, *parts[:2]])
            if base in relocated and len(parts) > 2:
                target = relocated[base] + "/" + "/".join(parts[2:])
            content = _content(source, name)
            if name in histories and content.get("branch") is not None:
                branch = dict(content["branch"])
                branch.pop("id", None)
                branch.pop("parent_branch_id", None)
                slug = branch.pop("parent_slug")
                generation = branch.pop("parent_generation", 0)
                branch["parent"] = None
                if slug is not None:
                    number = owners[slug][generation]
                    branch["parent"] = {"path": paths[number], "revision": None}
                    branch["parent_identity"] = identities[number]
                content = {**content, "branch": branch}
        writes.append(Write(target, content, expect=None))

    library = PurePosixPath(prefix).parent
    for name in source.names(str(library / "catalogue") + "/"):
        writes.append(Write(name, _content(source, name), expect=None))
    scenarios = str(library / "scenarios.json")
    if source.revision(scenarios) is not None:
        writes.append(Write(scenarios, source.read_json(scenarios), expect=None))
    return writes, adopted


def _content(source: DocumentStore, name: str) -> Any:
    doc = source.read(name)
    return doc.json if is_json_name(name) else doc.data
