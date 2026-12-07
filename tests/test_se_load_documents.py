"""Load version 1 exports without keeping design numbers in se documents."""

import argparse
import uuid
from pathlib import PurePosixPath

import pytest
from mcp_dispatch_store import ANY, DirectoryStore, MemoryStore, Write, copy_documents

from precis_se.cli import se
from precis_se.design_documents import DocumentHost, SeNamespace
from precis_se.load_documents import Adopt, Loaded, check, converted, load, report_lines
from tests._things import ThingStore
from tests.test_se_export_documents import host_export as host_export
from tests.test_se_export_documents import unlinked_scenario as unlinked_scenario


def _identity(n):
    return uuid.uuid5(uuid.NAMESPACE_URL, f"se-design:{n}").hex


def _old(prefix):
    store = MemoryStore()
    folders = {1: "axle", 4: "by-id", 8: "axle", 12: "rim", 15: "wheel"}
    designs = {
        1: "axle/retired-1",
        4: "by-id/retired-4",
        8: "axle/design",
        12: "rim/design",
        15: "wheel/design",
    }
    rows = {
        f"{prefix}/index.json": {
            "format": "se-designs/1",
            "next_id": 20,
            "next_uid": 42,
            "folders": {str(n): slug for n, slug in folders.items()},
        }
    }
    parents = {
        1: ("by-id", 0),
        4: ("axle", 1),
        8: ("axle", 0),
        12: ("wheel", 0),
        15: ("by-id", 0),
    }
    for n, rel in designs.items():
        name = f"{prefix}/{rel}"
        slug = folders[n] if rel.endswith("/design") else None
        body = {
            "format": "se-design/1",
            "id": n,
            "slug": slug,
            "title": f"Design {n}",
            "retired_at": "2024-01-01T10:00:00+00:00" if n in (1, 4, 12) else None,
        }
        if n == 4:
            body["identity"] = "existing"
        rows[name + ".json"] = body
        side = name.removesuffix("/design")
        parent, generation = parents[n]
        rows[side + "/history.json"] = {
            "branch": {
                "id": n,
                "parent_slug": parent,
                "parent_generation": generation,
                "parent_branch_id": None,
                "reason": "trial",
                "headline": {},
                "envelope_revision": 0,
                "set_by": None,
                "created_at": "2024-01-01T10:00:00+00:00",
            }
        }
        rows[side + "/revisions/1.json"] = {"rev": 1}
        rows[side + "/states.json"] = {"blocks": {}}
        rows[side + "/traces/runs/1.json"] = {"trace": None}
    library = PurePosixPath(prefix).parent
    rows.update(
        {
            f"{prefix}/axle/archive/8/ref.json": {"id": 8},
            "archive/export.json": {},
            str(library / "catalogue/a.json"): {"zone": "rim"},
            str(library / "scenarios.json"): {"scenarios": [{"name": "bench"}]},
            f"{prefix}/axle/traces/op.json": {"op": []},
            "other.json": {},
            f"{prefix}/axle/opaque": b"data",
        }
    )
    store.apply(Write(name, value, expect=None) for name, value in rows.items())
    return store


@pytest.mark.parametrize("files", [False, True])
def test_load_old_layout(files, tmp_path):
    prefix = "library/designs"
    source = _old(prefix)
    writes, adopt = converted(source, prefix=prefix)
    assert (writes, adopt) == converted(source, prefix=prefix)
    assert adopt == [Adopt(8, "axle"), Adopt(12, "rim"), Adopt(15, "wheel")]
    store = ThingStore(
        DirectoryStore(tmp_path) if files else MemoryStore(), SeNamespace(prefix)
    )
    store.adopt(adopt)
    done = load(source, store, prefix=prefix)
    assert done == Loaded(len(writes), 5, 2, 5, 5, 5, 6, 1, 1)
    assert check(source, store, prefix=prefix) == []
    assert report_lines(done, [])[-1] == "PASS"
    host = DocumentHost(store, prefix=prefix)
    assert [(r.id, r.title) for r in host.designs.newest(limit=10)] == [
        (15, "Design 15"),
        (8, "Design 8"),
    ]
    assert store.read_json(prefix + "/index.json") == {
        "format": "se-designs/2",
        "next_uid": 42,
    }
    assert store.read_bytes(prefix + "/axle/opaque") == b"data"
    assert store.read_json("library/scenarios.json") == {
        "scenarios": [{"name": "bench"}]
    }
    assert store.read_json("library/catalogue/a.json") == {"zone": "rim"}
    for row in adopt:
        assert host.designs.find(row.number, include_retired=True).slug == row.slug
    for number, identity in [(1, _identity(1)), (4, "existing")]:
        key = f"by-id/retired-{identity}"
        aside = host.designs.find(key, include_retired=True)
        assert aside.title == f"Design {number}" and aside.id is None
        assert host.designs.find(number, include_retired=True) is None
        for suffix in ["revisions/1.json", "states.json", "traces/runs/1.json"]:
            old = "axle/retired-1" if number == 1 else "by-id/retired-4"
            assert store.read_json(f"{prefix}/{key}/{suffix}") == source.read_json(
                f"{prefix}/{old}/{suffix}"
            )
    for write in writes:
        assert "/archive/" not in write.name and not write.name.startswith("archive/")
        if write.name.endswith("/history.json"):
            assert not write.content["branch"].keys() & {
                "id",
                "parent_ref_id",
                "parent_branch_id",
                "parent_slug",
                "parent_generation",
            }
        elif isinstance(write.content, dict):
            assert "id" not in write.content
    assert "other.json" not in store.names()
    assert store.read_json(prefix + "/axle/history.json")["branch"]["parent"] == {
        "path": f"{prefix}/by-id/retired-{_identity(1)}.json",
        "revision": None,
    }
    assert store.read_json(prefix + "/by-id/retired-existing/history.json")["branch"][
        "parent"
    ] == {"path": f"{prefix}/axle/design.json", "revision": None}
    assert host.history.get_branch(8).parent_ref_id is None
    assert host.history.get_branch(12).parent_ref_id == 15
    host.designs.retire(15)
    assert host.designs.create(slug="wheel", title="New", meta={}).id == 16
    assert host.history.get_branch(12).parent_ref_id is None


@pytest.mark.db
@pytest.mark.sql_designs
def test_load_database_export(host_export):
    sql, host, ref, child, _, source = host_export
    destination = MemoryStore()
    load(source, destination, prefix="a/designs")
    assert check(source, destination, prefix="a/designs") == []
    writes, adopt = converted(source, prefix="a/designs")
    assert (writes, adopt) == converted(source, prefix="a/designs")
    assert source.read_json("a/designs/index.json")["format"] == "se-designs/1"
    assert source.read_json("a/designs/wheel/design.json")["format"] == "se-design/1"
    assert {row.number for row in adopt} == {ref, child}
    for row in adopt:
        assert host.designs.find(row.number).slug == sql.designs.find(row.number).slug
    for write in writes:
        if write.name.endswith("/design.json"):
            assert "id" not in write.content and write.content["identity"]
        if write.name.endswith("/history.json") and write.content["branch"]:
            assert not write.content["branch"].keys() & {
                "id",
                "parent_branch_id",
                "parent_ref_id",
            }


@pytest.mark.parametrize(
    ("damage", "section"),
    [
        ("drop opaque", "A"),
        ("change bytes", "A"),
        ("stray", "A"),
        ("duplicate identity", "B"),
        ("wrong index", "B"),
        ("id", "C"),
        ("old parent", "C"),
        ("nested old parent", "C"),
        ("numbered path", "C"),
        ("drop revision", "D"),
        ("missing parent", "D"),
        ("cleared parent", "D"),
        ("catalogue", "E"),
        ("scenarios", "E"),
        ("design archive", "E"),
        ("root archive", "E"),
    ],
)
def test_check_damage(damage, section):
    source = _old("designs")
    destination = MemoryStore()
    done = load(source, destination)
    axle = "designs/axle/"
    design = axle + "design.json"
    history = axle + "history.json"
    if damage == "drop opaque":
        destination.delete(axle + "opaque", expect=ANY)
    elif damage == "change bytes":
        destination.write_bytes(axle + "opaque", b"changed", expect=ANY)
    elif damage == "stray":
        destination.write_json(axle + "stray.json", {}, expect=None)
    elif damage == "duplicate identity":
        body = destination.read_json(design)
        body["identity"] = destination.read_json("designs/wheel/design.json")[
            "identity"
        ]
        destination.write_json(design, body, expect=ANY)
    elif damage == "wrong index":
        destination.write_json(
            "designs/index.json", {"format": "se-designs/2", "next_uid": 2}, expect=ANY
        )
    elif damage == "id":
        destination.write_json(
            design, {**destination.read_json(design), "id": 7}, expect=ANY
        )
    elif damage in {"old parent", "missing parent", "cleared parent"}:
        body = destination.read_json(history)
        if damage == "old parent":
            body["branch"]["parent_branch_id"] = 1
        elif damage == "cleared parent":
            body["branch"]["parent"] = None
        else:
            body["branch"]["parent"]["path"] = axle + "opaque"
        destination.write_json(history, body, expect=ANY)
    elif damage == "nested old parent":
        destination.write_json(
            axle + "states.json", [{"details": {"parent_generation": 1}}], expect=ANY
        )
    elif damage == "numbered path":
        destination.write_json("designs/by-id/retired-8.json", {}, expect=None)
    elif damage == "drop revision":
        destination.delete(
            f"designs/by-id/retired-{_identity(1)}/revisions/1.json", expect=ANY
        )
    elif damage == "catalogue":
        destination.write_json("catalogue/a.json", {"zone": "ram"}, expect=ANY)
    elif damage == "scenarios":
        destination.delete("scenarios.json", expect=ANY)
    elif damage == "design archive":
        destination.write_json(
            axle + "archive/8/ref.json",
            source.read_json(axle + "archive/8/ref.json"),
            expect=None,
        )
    elif damage == "root archive":
        destination.write_json(
            "archive/export.json", source.read_json("archive/export.json"), expect=None
        )

    findings = check(source, destination)
    assert {f.section for f in findings} == {section}
    report = report_lines(done, findings)
    assert report[-1] == f"FAIL ({len(findings)} findings)"
    assert report[1:-1] == [f"FAIL [{section}] {f.subject}: {f.what}" for f in findings]
    assert "Design 8" not in "\n".join(report)


@pytest.mark.parametrize(
    "name", ["designs/axle/design.json", "catalogue/row.json", "scenarios.json"]
)
def test_load_refuses_occupied_namespace(name):
    source = _old("designs")
    destination = MemoryStore()
    revision = destination.write_json(name, {}, expect=None)
    with pytest.raises(ValueError, match="destination already holds"):
        load(source, destination)
    assert destination.names() == [name]
    assert destination.revision(name) == revision


def test_single_unit_and_sealed_source():
    class CountingStore(MemoryStore):
        calls = 0

        def apply(self, changes):
            self.calls += 1
            changes = list(changes)
            assert all(change.expect is None for change in changes)
            return super().apply(changes)

    source = _old("designs")
    before = {name: source.versions(name) for name in source.names()}
    destination = CountingStore()
    destination.write_json("unrelated.json", {}, expect=None)
    destination.calls = 0
    load(source, destination)
    assert destination.calls == 1
    assert check(source, destination) == []
    assert before == {name: source.versions(name) for name in source.names()}


def test_load_command(tmp_path, capsys):
    parser = argparse.ArgumentParser()
    se.add_parser(parser.add_subparsers())
    source = DirectoryStore(tmp_path / "source", create=True)
    copy_documents(_old("designs"), source, expect=None)
    target = tmp_path / "to"

    def run(*options):
        args = parser.parse_args(
            [
                "se",
                "load-documents",
                "--source",
                str(source.root),
                "--to",
                str(target),
                *options,
            ]
        )
        args.func(args)

    run()
    assert capsys.readouterr().out.splitlines()[-1] == "PASS"
    with pytest.raises(SystemExit) as exc:
        run()
    assert exc.value.code == 2
    path = target / "designs" / "axle" / "design.json"
    path.write_text("Design 8", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        run("--check-only")
    assert exc.value.code == 3
    output = capsys.readouterr().out
    assert output.splitlines()[-1].startswith("FAIL (")
    assert "Design 8" not in output
    assert path.read_text(encoding="utf-8") == "Design 8"


def test_load_command_refuses_non_document_files(tmp_path):
    source = DirectoryStore(tmp_path / "source", create=True)
    copy_documents(_old("designs"), source, expect=None)
    target = tmp_path / "to"
    target.mkdir()
    (target / ".keep").touch()
    args = argparse.Namespace(
        source=source.root,
        to=target,
        prefix="designs",
        check_only=False,
        se_cmd="load-documents",
    )
    with pytest.raises(SystemExit) as exc:
        se.run(args)
    assert exc.value.code == 2
    assert list(target.iterdir()) == [target / ".keep"]


def test_library_files_match_byte_for_byte(tmp_path):
    source = DirectoryStore(tmp_path / "source", create=True)
    copy_documents(_old("designs"), source, expect=None)
    destination = DirectoryStore(tmp_path / "destination", create=True)
    load(source, destination)
    for name in ("catalogue/a.json", "scenarios.json"):
        path = destination.root / name
        assert path.read_bytes() == (source.root / name).read_bytes()
        path.write_bytes(path.read_bytes() + b" ")
    assert [(f.section, f.subject) for f in check(source, destination)] == [
        ("E", "catalogue/a.json"),
        ("E", "scenarios.json"),
    ]
