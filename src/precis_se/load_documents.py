"""Translate a database export into documents for the se namespace.

The version 1 index identifies each earlier owner of a folder. Resolve those
owners before converting branch references or relocating their side documents.
Load the converted writes in one unit and check them against the sealed export.
"""

from __future__ import annotations

import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from mcp_dispatch_store import (
    BadDocument,
    DirectoryStore,
    Document,
    DocumentMissing,
    DocumentStore,
    RevisionConflict,
    Write,
    check_name,
    is_json_name,
    revision_of,
)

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
    plan = _plan(source, prefix)
    return plan.writes, plan.adopt


@dataclass
class _Plan:
    index: dict[str, Any]
    # Export design name -> (destination design name, converted body).
    bodies: dict[str, tuple[str, dict[str, Any]]]
    parentless_histories: set[str]
    writes: list[Write]
    adopt: list[Adopt]


def _plan(source: DocumentStore, prefix: str) -> _Plan:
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
    parentless_histories = set()
    for name in source.names(prefix + "/"):
        parts = name[len(prefix) + 1 :].split("/")
        if _archive(parts, "archive" in owners):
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
                else:
                    parentless_histories.add(target)
                content = {**content, "branch": branch}
        writes.append(Write(target, content, expect=None))

    library = PurePosixPath(prefix).parent
    for name in source.names(str(library / "catalogue") + "/"):
        writes.append(Write(name, _content(source, name), expect=None))
    scenarios = str(library / "scenarios.json")
    if source.revision(scenarios) is not None:
        writes.append(Write(scenarios, source.read_json(scenarios), expect=None))
    return _Plan(index, bodies, parentless_histories, writes, adopted)


def _archive(parts: list[str], archive_is_slug: bool) -> bool:
    """Archive paths relative to the designs folder in either layout."""
    return (
        (parts[0] == "archive" and not archive_is_slug)
        or parts[1:2] == ["archive"]
        or (parts[2:3] == ["archive"] and parts[1].startswith("retired-"))
    )


def _content(source: DocumentStore, name: str) -> Any:
    doc = source.read(name)
    return doc.json if is_json_name(name) else doc.data


@dataclass(frozen=True)
class Loaded:
    """Document and design counts, including the rows in the scenario library."""

    documents: int
    designs: int
    by_path_only: int
    revisions: int
    histories: int
    states: int
    traces: int
    catalogue: int
    scenarios: int


@dataclass(frozen=True)
class Finding:
    section: str
    subject: str
    what: str


def _library_names(documents: DocumentStore, prefix: str) -> set[str]:
    path = PurePosixPath(prefix)
    catalogue = str(path.with_name("catalogue")) + "/"
    scenarios = str(path.with_name("scenarios.json"))
    names = set(documents.names(catalogue))
    if scenarios in documents.names(scenarios):
        names.add(scenarios)
    return names


def _side_folder(design: str) -> str:
    if design.endswith("/design.json"):
        return design.removesuffix("/design.json")
    return design.removesuffix(".json")


_SIDE = re.compile(
    r"(.+?)/(revisions/[^/]+\.json|history\.json|states\.json|traces/op\.json|traces/runs/[^/]+\.json)"
)


type _Documents = dict[str, Document | None]


def _sides(
    names: Iterable[str], folders: Collection[str]
) -> dict[tuple[str, str], set[str]]:
    """Side document names grouped by owner folder and kind."""
    groups = defaultdict(set)
    for name in names:
        match = _SIDE.fullmatch(name)
        if match and match[1] in folders:
            relative = match[2]
            kind = relative.rpartition("/")[0] or relative
            groups[match[1], kind].add(relative)
    return groups


def load(
    source: DocumentStore, destination: DocumentStore, *, prefix: str = "designs"
) -> Loaded:
    """Load an export into an empty se namespace in one apply.

    On a store whose units are not atomic (such as a directory), a stop in
    the middle leaves part of the load. A repeat is refused. Clear the
    destination and run the load again.
    """
    check_name(prefix)
    occupied = set(destination.names(prefix + "/")) | _library_names(
        destination, prefix
    )
    if occupied:
        raise ValueError(f"destination already holds {min(occupied)}")

    plan = _plan(source, prefix)
    folders = {_side_folder(path) for path, _ in plan.bodies.values()}
    counts: Counter[str] = Counter()
    for (_, kind), names in _sides((w.name for w in plan.writes), folders).items():
        counts[kind] += len(names)
    catalogue = str(PurePosixPath(prefix).with_name("catalogue")) + "/"
    scenarios = str(PurePosixPath(prefix).with_name("scenarios.json"))
    done = Loaded(
        documents=len(plan.writes),
        designs=len(plan.bodies),
        by_path_only=len(plan.bodies) - len(plan.adopt),
        revisions=counts["revisions"],
        histories=counts["history.json"],
        states=counts["states.json"],
        traces=counts["traces"] + counts["traces/runs"],
        catalogue=sum(w.name.startswith(catalogue) for w in plan.writes),
        scenarios=sum(
            len(w.content["scenarios"]) for w in plan.writes if w.name == scenarios
        ),
    )
    try:
        destination.apply(plan.writes)
    except RevisionConflict as exc:
        raise ValueError(f"destination already holds {exc.name}") from exc
    return done


def _writes_arrive(plan: _Plan, docs: _Documents) -> Iterator[Finding]:
    expected = {w.name: w for w in plan.writes}
    for name in expected.keys() | docs.keys():
        doc = docs.get(name)
        if name not in expected:
            what = "unexpected document"
        elif name not in docs:
            what = "missing document"
        elif doc is None:
            what = "unreadable document"
        elif doc.revision != revision_of(expected[name].content):
            what = "revision differs"
        else:
            continue
        yield Finding("A", name, what)


def _design_name(name: str, prefix: str) -> bool:
    parts = name.removeprefix(prefix + "/").split("/")
    return len(parts) == 2 and (
        parts[1] == "design.json" or (parts[0] == "by-id" and is_json_name(parts[1]))
    )


def _designs(
    plan: _Plan, docs: _Documents, prefix: str, numbered: set[str]
) -> Iterator[Finding]:
    index = prefix + "/index.json"
    doc = docs.get(index)
    body = doc.json if doc and isinstance(doc.json, dict) else {}
    if body.get("format") != INDEX_FORMAT or revision_of(
        body.get("next_uid")
    ) != revision_of(plan.index["next_uid"]):
        yield Finding("B", index, "design index differs")

    expected = {path: body["identity"] for path, body in plan.bodies.values()}
    actual = {name for name in docs if _design_name(name, prefix)}
    identities = set()
    for name in sorted(actual | expected.keys()):
        doc = docs.get(name)
        body = doc.json if doc and isinstance(doc.json, dict) else {}
        identity = body.get("identity")
        if name not in expected:
            if name not in numbered:  # C diagnoses the old retirement path.
                yield Finding("B", name, "unexpected design")
            continue
        elif name not in actual:
            yield Finding("B", name, "missing design")
        elif body.get("format") != DESIGN_FORMAT:
            yield Finding("B", name, "invalid design format")
        elif not isinstance(identity, str) or not identity:
            yield Finding("B", name, "missing or invalid identity")
        elif identity != expected[name]:
            yield Finding("B", name, "design identity differs")
        elif identity in identities:
            yield Finding("B", name, "duplicate design identity")
        if isinstance(identity, str):
            identities.add(identity)


def _old_parent_key(value: Any) -> bool:
    if isinstance(value, dict):
        return bool(
            value.keys() & {"parent_branch_id", "parent_slug", "parent_generation"}
        ) or any(_old_parent_key(child) for child in value.values())
    return isinstance(value, list) and any(_old_parent_key(child) for child in value)


def _no_numbers(docs: _Documents, prefix: str, numbered: set[str]) -> Iterator[Finding]:
    for name, doc in docs.items():
        if name in numbered:
            yield Finding("C", name, "numbered retirement path")
        if doc and is_json_name(name):
            body = doc.json
            if _design_name(name, prefix) and isinstance(body, dict) and "id" in body:
                yield Finding("C", name, "design carries an id")
            if _old_parent_key(body):
                yield Finding("C", name, "legacy branch parent field")


def _side_documents(
    plan: _Plan, source: DocumentStore, docs: _Documents, prefix: str
) -> Iterator[Finding]:
    folders = {
        _side_folder(old): _side_folder(path) for old, (path, _) in plan.bodies.items()
    }
    old_groups = _sides(source.names(prefix + "/"), folders)
    new_groups = _sides(docs, set(folders.values()))
    expected = {
        (folders[old], kind): names for (old, kind), names in old_groups.items()
    }
    for key in expected.keys() | new_groups.keys():
        old = expected.get(key, set())
        new = new_groups.get(key, set())
        if len(old) != len(new):
            for relative in old ^ new:
                yield Finding(
                    "D", key[0] + "/" + relative, "side document count differs"
                )

    designs = {path for path, _ in plan.bodies.values() if docs.get(path)}
    for folder in folders.values():
        name = folder + "/history.json"
        doc = docs.get(name)
        if doc and isinstance(doc.json, dict) and doc.json.get("branch") is not None:
            branch = doc.json["branch"]
            parent = branch.get("parent") if isinstance(branch, dict) else None
            # The original branch of a design can explicitly have no parent.
            if (
                name in plan.parentless_histories
                and isinstance(branch, dict)
                and branch.get("parent", False) is None
            ):
                continue
            path = parent.get("path") if isinstance(parent, dict) else None
            if not isinstance(path, str) or path not in designs:
                yield Finding("D", name, "branch parent does not name a design")


def _library(
    source: DocumentStore,
    destination: DocumentStore,
    docs: _Documents,
    prefix: str,
    archives: set[str],
) -> Iterator[Finding]:
    for name in archives:
        yield Finding("E", name, "archive document present")
    expected = _library_names(source, prefix)
    for name in sorted(expected | docs.keys()):
        doc = docs.get(name)
        if name not in expected or not doc or source.revision(name) != doc.revision:
            yield Finding("E", name, "library document differs")
        elif (
            is_json_name(name)
            and isinstance(source, DirectoryStore)
            and isinstance(destination, DirectoryStore)
        ):
            # The protocol exposes canonical JSON. Directories also expose its file spelling.
            if (source.root / name).read_bytes() != (
                destination.root / name
            ).read_bytes():
                yield Finding("E", name, "library file bytes differ")


def check(
    source: DocumentStore, destination: DocumentStore, *, prefix: str = "designs"
) -> list[Finding]:
    """Check one destination against the sealed export. An empty list means PASS."""
    plan = _plan(source, prefix)
    design_names = set(destination.names(prefix + "/"))
    library = _library_names(destination, prefix)
    archives = set(destination.names("archive/"))
    # "archive" can itself be a design slug.
    slugs = set(plan.index["folders"].values())
    for name in design_names:
        parts = name.removeprefix(prefix + "/").split("/")
        if _archive(parts, "archive" in slugs):
            archives.add(name)

    docs: _Documents = {}
    for name in sorted((design_names | library) - archives):
        try:
            docs[name] = destination.read(name)
        except (BadDocument, DocumentMissing):
            docs[name] = None

    design_docs = {name: doc for name, doc in docs.items() if name in design_names}
    retired = {"retired-" + n for n in plan.index["folders"]}
    numbered = {
        name
        for name in design_docs
        if any(
            part.removesuffix(".json") in retired
            for part in name[len(prefix) + 1 :].split("/")
        )
    }
    findings = list(_designs(plan, design_docs, prefix, numbered))
    findings.extend(_no_numbers(design_docs, prefix, numbered))
    findings.extend(_side_documents(plan, source, design_docs, prefix))
    findings.extend(
        _library(source, destination, {n: docs[n] for n in library}, prefix, archives)
    )
    # Report a specific diagnosis once instead of also reporting its revision mismatch.
    explained = {f.subject for f in findings}
    findings.extend(f for f in _writes_arrive(plan, docs) if f.subject not in explained)
    return sorted(findings, key=lambda f: (f.section, f.subject, f.what))


def report_lines(loaded: Loaded | None, findings: list[Finding]) -> list[str]:
    """Counts, findings, and the final verdict. Subjects are document names."""
    lines = []
    if loaded is not None:
        lines.append(
            f"{loaded.documents} documents, {loaded.designs} designs "
            f"({loaded.by_path_only} by path only), {loaded.revisions} revisions, "
            f"{loaded.histories} histories, {loaded.states} states, {loaded.traces} traces, "
            f"{loaded.catalogue} catalogue rows, {loaded.scenarios} scenarios"
        )
    lines.extend(f"FAIL [{f.section}] {f.subject}: {f.what}" for f in findings)
    lines.append(f"FAIL ({len(findings)} findings)" if findings else "PASS")
    return lines
