"""The environment-keyed hexfold catalogue on documents and SQL."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import pytest
from mcp_dispatch_store import DirectoryStore, MemoryStore

from hexfold import catalogue as hx
from precis_se.atomic.catalogue import DbCatalogueStore, for_store, readonly_for_store
from precis_se.design_documents import DocumentHost, SeNamespace
from precis_se.host import host_of
from tests._things import ThingStore
from tests.test_se_atomic_catalogue import _measured_z, _pinned_z_stick
from tests.test_se_design_stores import _new


@pytest.fixture(params=["memory", "directory"])
def documents(request, tmp_path):
    return MemoryStore() if request.param == "memory" else DirectoryStore(tmp_path)


def _bulk_and_seam():
    bulk = hx.BulkCell(
        key=hx.EnvKey(zone="bulk", kind="tube", nm=(5, 0), rung="stick"),
        radius_A=3.9,
        pitch_A=4.26,
        bond_axial_A=1.42,
        bond_circ_A=1.42,
        angle_mean_deg=120.0,
        atoms_per_period=20,
        measured_on="2026-09-29",
        source="measured",
        hexfold_version=hx.__version__,
    )
    seam = hx.SeamMotif(
        key=hx.EnvKey(zone="seam", seam=("z", "z", 10, 0), rung="stick"),
        motif="z-z",
        rings={6: 20, 5: 0},
        strain=(0.02, 1.5),
        hits=1,
        source="join",
    )
    return bulk, seam


def _catalogue_answers(host):
    cat = DbCatalogueStore(host)
    edge = _pinned_z_stick()
    measured = _measured_z(N=10, seam_radius=22)
    bulk, seam = _bulk_and_seam()
    missing = cat.get(edge.key)
    offered = cat.seed(), cat.seed()
    changed = replace(edge, seam_radius=999)
    cat.put(changed)
    first = cat.get(edge.key)
    cat.put(changed, force=True)
    for row in (measured, bulk, seam):
        cat.put(row)
    trusted = DbCatalogueStore(host, trust_measured=True)
    return {
        "missing": missing,
        "offered": offered,
        "first": first,
        "round_trips": [cat.get(r.key) for r in (edge, measured, bulk, seam)],
        "rows": cat.rows(),
        "measured": cat.measured(),
        "all": trusted.rows(),
        "bulk": cat.rows("bulk"),
        "seam": cat.rows("seam"),
        "edge": cat.rows("edge"),
        "measured_edge": cat.measured("edge"),
        "resolution": hx.resolve_edge(cat, "z", 10, "stick"),
        "trusted_resolution": hx.resolve_edge(trusted, "z", 10, "stick"),
    }


def test_catalogue_answers_on_documents(documents):
    answers = _catalogue_answers(DocumentHost(ThingStore(documents)))
    edge = _pinned_z_stick()
    changed = replace(edge, seam_radius=999)
    measured = _measured_z(N=10, seam_radius=22)
    bulk, seam = _bulk_and_seam()

    def by_hash(rows):
        return sorted(rows, key=lambda row: row.key.hash())

    pinned = by_hash([changed if r == edge else r for r in hx.seed_rows()])
    assert answers == {
        "missing": None,
        "offered": (len(pinned), len(pinned)),
        "first": edge,
        "round_trips": [changed, measured, bulk, seam],
        "rows": by_hash([*pinned, seam]),
        "measured": by_hash([measured, bulk]),
        "all": by_hash([*pinned, measured, bulk, seam]),
        "bulk": [],
        "seam": [seam],
        "edge": pinned,
        "measured_edge": [measured],
        "resolution": (changed, "pinned z"),
        "trusted_resolution": (measured, "exact z10"),
    }


@pytest.mark.usefixtures("sql_adapter")
def test_sql_and_documents_give_the_same_catalogue(store):
    assert _catalogue_answers(host_of(store)) == _catalogue_answers(
        DocumentHost(ThingStore(MemoryStore()))
    )


def test_seeded_and_readonly_catalogues(documents):
    host = DocumentHost(ThingStore(documents))
    pinned = hx.seed_rows()
    assert len(readonly_for_store(host).rows()) == len(pinned)
    assert documents.names() == []

    changed = replace(_pinned_z_stick(), seam_radius=999)
    DbCatalogueStore(host).put(changed)
    DbCatalogueStore(host).put(_measured_z(N=10, seam_radius=22))
    before = {name: documents.revision(name) for name in documents.names()}
    readonly = readonly_for_store(host)
    assert readonly.get(changed.key) == changed
    assert {name: documents.revision(name) for name in documents.names()} == before

    seeded = for_store(host)
    assert seeded.trust_measured is False
    assert len(seeded.rows()) == len(pinned)
    assert seeded.rows() == sorted(readonly.rows(), key=lambda row: row.key.hash())


def test_each_environment_has_one_document(documents):
    host = DocumentHost(ThingStore(documents))
    assert host.hexfold.fills("get", "put", "rows")
    cat = DbCatalogueStore(host)
    edge = _pinned_z_stick()
    changed = replace(edge, source="forced", seam_radius=999)
    cat.put(edge)
    name = f"catalogue/{edge.key.hash()}.json"
    revision = documents.revision(name)
    cat.put(changed)
    assert documents.names() == [name]
    assert documents.revision(name) == revision
    cat.put(changed, force=True)
    assert documents.names() == [name]
    body = documents.read_json(name)
    assert datetime.fromisoformat(body.pop("updated_at")).tzinfo is not None
    assert body == {
        "format": 1,
        "zone": "edge",
        "key": changed.to_dict()["key"],
        "row": changed.to_dict(),
        "source": changed.source,
        "hexfold_version": changed.hexfold_version,
    }


def test_catalogue_put_survives_a_failed_design_mutation(documents):
    host = DocumentHost(
        ThingStore(documents, SeNamespace("project/designs")), prefix="project/designs"
    )
    ref = _new(host.designs, "wheel")
    edge = _pinned_z_stick()
    with pytest.raises(RuntimeError, match="abort"), host.designs.mutation(ref) as tx:
        host.designs.set_header(ref, title="changed", meta={}, tx=tx)
        DbCatalogueStore(host, conn=tx).put(edge)
        assert DbCatalogueStore(host).get(edge.key) == edge
        raise RuntimeError("abort")
    assert host.designs.header(ref)[0] == "Wheel"
    assert DbCatalogueStore(host).get(edge.key) == edge
    assert documents.names("project/catalogue/") == [
        f"project/catalogue/{edge.key.hash()}.json"
    ]


def test_seed_retries_one_unit_after_a_competing_insert(documents, monkeypatch):
    host = DocumentHost(ThingStore(documents))
    cat = DbCatalogueStore(host)
    edge = replace(_pinned_z_stick(), seam_radius=999)
    apply = documents.apply
    attempts = []

    def race(changes):
        unit = list(changes)
        if not attempts:
            with monkeypatch.context() as patch:
                patch.setattr(documents, "apply", apply)
                cat.put(edge)
        attempts.append(unit)
        return apply(unit)

    monkeypatch.setattr(documents, "apply", race)
    cat.seed()
    names = {f"catalogue/{r.key.hash()}.json" for r in hx.seed_rows()}
    assert [{w.name for w in unit} for unit in attempts] == [
        names,
        names - {f"catalogue/{edge.key.hash()}.json"},
    ]
    assert all(w.expect is None for unit in attempts for w in unit)
    assert cat.get(edge.key) == edge
    assert set(documents.names()) == names
