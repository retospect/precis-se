"""Block states and scenario choices on both document stores and the SQL host."""

from dataclasses import asdict, replace

import pytest
from mcp_dispatch_store import DirectoryStore, MemoryStore, RevisionConflict
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from precis.design.scenarios import Scenario, ServiceEnvironment
from precis.design.states import BlockState, StateError, Transition
from precis_se.design_documents import DocumentHost, SeNamespace
from precis_se.host import host_of
from precis_se.scenario_presets import SCENARIO_PRESETS
from tests._things import ThingStore
from tests.test_se_design_stores import _new
from tests.test_se_history_stores import backend as backend


def test_declarations_poses_and_queries(backend):
    host, _ = backend
    ref = _new(host.designs, "wheel")
    s = host.states
    assert s.design_states(ref) == {} and s.states_for(ref, 8) == []
    assert s.state_carrying_uids(ref) == set()
    a = BlockState(
        8,
        "down",
        envelope="box",
        descr="on bench",
        port_pose_overrides={"tip": {"pose": [1, 0, 0]}},
        occupancy={"leg.0": None},
    )
    b = BlockState(8, "up")
    pose = {"xyz": [1, 2, 3], "rot": [0, 0, 1]}
    s.set_states(ref, 8, iter([b, replace(a, name=" down ", block_uid=99, pose=pose)]))
    assert s.states_for(ref, 8) == [a, b]
    s.set_state_pose(ref, 8, " down ", pose)
    a = replace(a, descr="raised", pose=pose, envelope=None)
    s.set_states(ref, 8, [b, replace(a, pose=None)])
    assert s.states_for(ref, 8) == [a, b]
    with pytest.raises(StateError, match="no declared state"):
        s.set_state_pose(ref, 8, "absent", None)
    for invalid in ([a, a], [replace(b, name="  ")]):
        with pytest.raises(StateError):
            s.set_states(ref, 8, invalid)
    s.set_state_pose(ref, 8, a.name, None)
    a = replace(a, pose=None)
    single = BlockState(20, "idle")
    s.set_states(ref, 20, [single])
    assert list(s.design_states(ref).items()) == [(8, [a, b]), (20, [single])]
    assert s.state_carrying_uids(ref) == {8}
    s.set_states(ref, 8, [])
    assert (
        s.design_states(ref) == {20: [single]} and s.state_carrying_uids(ref) == set()
    )


def test_edges_current_state_and_pruning(backend):
    host, _ = backend
    ref = _new(host.designs, "latch")
    s = host.states
    a, b, c = [BlockState(4, name) for name in ("closed", "open", "rest")]
    s.set_states(ref, 4, [c, b, a])
    assert s.current_state(ref, 4) is None and s.transitions_for(ref, 4) == []
    ab = Transition(
        4, a.name, b.name, "mechanical", "lever", {"force": 3}, {"cycles": 5}
    )
    ab_light = replace(ab, driver_kind="light")
    ba = Transition(4, b.name, a.name, "mechanical")
    bc = replace(ba, to_state=c.name)
    s.set_transitions(ref, 4, [ba])
    s.set_transitions(ref, 4, iter([bc, ab, ba, replace(ab_light, block_uid=99)]))
    assert s.transitions_for(ref, 4) == [ab_light, ab, ba, bc]
    for invalid, error in (
        ([replace(ab, from_state="unknown")], ForeignKeyViolation),
        ([ab, replace(ab, to_state="unknown")], ForeignKeyViolation),
        ([replace(ab, driver_kind="unknown")], StateError),
        ([replace(ab, to_state=a.name)], StateError),
        ([ab, replace(ab, driver_ref="other")], UniqueViolation),
    ):
        with pytest.raises(error):
            s.set_transitions(ref, 4, invalid)
        assert s.transitions_for(ref, 4) == [ab_light, ab, ba, bc]

    s.set_current_state(ref, 4, a.name, set_by="author")
    with pytest.raises(ForeignKeyViolation):
        s.set_current_state(ref, 4, "unknown")
    with pytest.raises(StateError, match="currently posed"):
        s.set_states(ref, 4, [c, b])
    assert s.current_state(ref, 4) == a.name and s.states_for(ref, 4) == [a, b, c]
    s.set_current_state(ref, 4, b.name)
    s.set_states(ref, 4, [c, b])
    assert s.transitions_for(ref, 4) == [bc] and s.current_state(ref, 4) == b.name
    s.set_transitions(ref, 4, [])
    assert s.transitions_for(ref, 4) == []


def test_scenario_library_and_choice(backend):
    host, _ = backend
    s = host.states
    ref = _new(host.designs, "wheel")
    assert s.design_scenario(ref) is None
    presets = s.list_scenarios()
    assert [p.scenario_id for p in presets] == [
        "prototype",
        "small_batch",
        "mass_production",
    ]
    assert all(
        isinstance(p, Scenario)
        and isinstance(p.service_environment, ServiceEnvironment)
        for p in presets
    )
    assert [s.get_scenario(p.scenario_id) for p in presets] == presets
    assert s.get_scenario("absent") is None
    for p in presets[:2]:
        s.set_design_scenario(ref, p.scenario_id, set_by="author")
        assert s.design_scenario(ref) == p
    with pytest.raises(ForeignKeyViolation):
        s.set_design_scenario(ref, "absent")
    assert s.design_scenario(ref) == presets[1]


@pytest.mark.usefixtures("sql_adapter")
def test_literal_matches_seeded_database(store):
    assert list(SCENARIO_PRESETS) == host_of(store).states.list_scenarios()


@pytest.mark.parametrize("files", [False, True])
def test_scenario_library_document_replaces_presets(tmp_path, files):
    docs = DirectoryStore(tmp_path) if files else MemoryStore()
    host = DocumentHost(
        ThingStore(docs, SeNamespace("project/designs")), prefix="project/designs"
    )
    ref = _new(host.designs, "wheel")
    s = host.states
    env = ServiceEnvironment(
        "sea", "At sea", chemical_exposure=("salt",), pressure_pa=200000.0
    )
    core = Scenario(
        "trial", "Trial", quantity=100, status="core", service_environment=env
    )
    a = Scenario("a", "A", quantity=5)
    b = Scenario("b", "B", quantity=5)
    last = Scenario("custom", "Custom")
    name = "project/scenarios.json"
    revision = docs.write_json(
        name,
        {"format": 1, "scenarios": [asdict(p) for p in (last, b, a, core)]},
        expect=None,
    )
    assert s.list_scenarios() == [core, a, b, last]
    assert s.get_scenario("prototype") is None
    with pytest.raises(ForeignKeyViolation):
        s.set_design_scenario(ref, "prototype")
    with host.designs.mutation(ref) as tx:
        s.set_design_scenario(ref, "trial", tx=tx)
        assert s.design_scenario(ref, tx=tx) == core
    assert s.design_scenario(ref) == core
    docs.write_json(name, {"format": 1, "scenarios": []}, expect=revision)
    assert s.list_scenarios() == []


@pytest.mark.parametrize("files", [False, True])
def test_a_copy_over_states_of_the_branch_is_refused_on_documents(tmp_path, files):
    """The SQL side adds the rows that do not collide. A document is copied
    whole, so a branch that already has states keeps them and the copy
    fails."""
    host = DocumentHost(
        ThingStore(DirectoryStore(tmp_path) if files else MemoryStore())
    )
    parent, child = [_new(host.designs, name) for name in ("switch", "variant")]
    s = host.states
    s.set_states(parent, 7, [BlockState(7, "off"), BlockState(7, "on")])
    s.set_states(child, 3, [BlockState(3, "idle")])
    with pytest.raises(UniqueViolation, match="already has states"):
        host.history.copy_core_rows(parent, child)
    assert s.design_states(child) == {3: [BlockState(3, "idle")]}


def _branch(host):
    parent, child = [_new(host.designs, name) for name in ("switch", "variant")]
    s = host.states
    off, on = BlockState(7, "off"), BlockState(7, "on")
    edge = Transition(
        7, "off", "on", "light", "blue", {"wavelength": 450}, {"cycles": 10}
    )
    with host.designs.mutation(parent) as tx:
        s.set_states(parent, 7, [on, off], tx=tx)
        s.set_state_pose(parent, 7, "on", {"xyz": (0, 0, 1)}, tx=tx)
        assert s.states_for(parent, 7, tx=tx) == [
            off,
            replace(on, pose={"xyz": [0, 0, 1]}),
        ]
        s.set_states(parent, 2, [BlockState(2, "idle")], tx=tx)
        s.set_transitions(parent, 7, [edge], tx=tx)
        s.set_current_state(parent, 7, "off", set_by="author", tx=tx)
        s.set_design_scenario(parent, "prototype", set_by="author", tx=tx)
    with host.designs.mutation(child) as tx:
        counts = host.history.copy_core_rows(parent, child, tx=tx)
        assert counts == dict(
            design_scenario_link=1,
            design_load_case_exemptions=0,
            design_envelope_revisions=0,
            design_states=3,
            design_transitions=1,
            design_block_state=1,
        )
        assert s.design_states(child, tx=tx) == s.design_states(parent, tx=tx)
        assert s.transitions_for(child, 7, tx=tx) == [edge]
        assert s.current_state(child, 7, tx=tx) == "off"
        assert s.design_scenario(child, tx=tx) == s.get_scenario("prototype", tx=tx)
    s.set_current_state(child, 7, "on")
    s.set_states(child, 7, [on])
    assert s.current_state(parent, 7) == "off" and s.current_state(child, 7) == "on"
    assert s.transitions_for(parent, 7) == [edge] and s.transitions_for(child, 7) == []
    return [
        (
            s.design_states(ref),
            s.transitions_for(ref, 7),
            s.current_state(ref, 7),
            s.state_carrying_uids(ref),
            s.design_scenario(ref),
        )
        for ref in (parent, child)
    ]


def test_copy_and_independent_blocks_with_the_same_uid(backend):
    host, _ = backend
    _branch(host)


@pytest.mark.usefixtures("sql_adapter")
def test_sql_and_documents_answer_the_same_states(store):
    assert _branch(host_of(store)) == _branch(DocumentHost(ThingStore(MemoryStore())))


def test_missing_design(backend):
    host, _ = backend
    s = host.states
    ref = -1000000
    assert s.design_states(ref) == {} and s.state_carrying_uids(ref) == set()
    assert s.states_for(ref, 1) == s.transitions_for(ref, 1) == []
    assert s.design_scenario(ref) is None and s.current_state(ref, 1) is None
    s.set_states(ref, 1, [])
    s.set_transitions(ref, 1, [])
    with pytest.raises(ForeignKeyViolation):
        s.set_states(ref, 1, [BlockState(1, "on")])
    with pytest.raises(StateError):
        s.set_state_pose(ref, 1, "on", None)
    with pytest.raises(ForeignKeyViolation):
        s.set_current_state(ref, 1, "on")
    with pytest.raises(ForeignKeyViolation):
        s.set_transitions(ref, 1, [Transition(1, "on", "off", "thermal")])
    with pytest.raises(ForeignKeyViolation):
        s.set_design_scenario(ref, "prototype")


def test_states_and_design_share_a_mutation(backend, monkeypatch):
    host, docs = backend
    ref = _new(host.designs, "wheel")
    s = host.states
    path = "designs/wheel/states.json"
    units = []
    if docs is not None:
        apply = docs.apply

        def capture(changes):
            units.append(list(changes))
            return apply(units[-1])

        monkeypatch.setattr(docs, "apply", capture)
    s.set_states(ref, 5, [])
    s.set_transitions(ref, 5, [])
    on = BlockState(5, "on")
    with host.designs.mutation(ref) as tx:
        host.designs.set_header(ref, title="Posed", meta={}, tx=tx)
        s.set_states(ref, 5, [on], tx=tx)
        s.set_current_state(ref, 5, "on", set_by="author", tx=tx)
        s.set_design_scenario(ref, "small_batch", set_by="planner", tx=tx)
        assert s.states_for(ref, 5, tx=tx) == [on]
        if docs is not None:
            assert docs.revision(path) is None
    assert host.designs.header(ref)[0] == "Posed" and s.current_state(ref, 5) == "on"
    if docs is not None:
        assert [[w.name for w in unit] for unit in units] == [
            ["designs/wheel/design.json", path]
        ]
        assert units[0][1].expect is None
        data = docs.read_json(path)
        fields = asdict(on)
        del fields["block_uid"]
        current = data["blocks"]["5"]["current"]
        scenario = data["scenario"]
        assert current["at"] and scenario["at"]
        assert data == {
            "format": 1,
            "blocks": {
                "5": {
                    "states": [fields],
                    "transitions": [],
                    "current": {"name": "on", "set_by": "author", "at": current["at"]},
                }
            },
            "scenario": {
                "id": "small_batch",
                "set_by": "planner",
                "at": scenario["at"],
            },
        }
    with pytest.raises(ForeignKeyViolation), host.designs.mutation(ref) as tx:
        host.designs.set_header(ref, title="Abandoned", meta={}, tx=tx)
        s.set_design_scenario(ref, "mass_production", tx=tx)
        s.set_current_state(ref, 5, "unknown", tx=tx)
    assert host.designs.header(ref)[0] == "Posed"
    assert s.design_scenario(ref).scenario_id == "small_batch"


def test_reclaimed_slug_keeps_the_old_designs_states(backend):
    host, docs = backend
    old = _new(host.designs, "wheel")
    host.states.set_states(old, 3, [BlockState(3, "ready")])
    host.states.set_design_scenario(old, "prototype")
    host.designs.retire(old)
    new = _new(host.designs, "wheel")
    assert (
        host.states.design_states(new) == {}
        and host.states.design_scenario(new) is None
    )
    if docs is None:
        assert host.states.states_for(old, 3) == [BlockState(3, "ready")]
        assert host.states.design_scenario(old).scenario_id == "prototype"
    else:
        assert host.states.states_for(old, 3) == []
        states = next(
            name
            for name in docs.names("designs/by-id/")
            if name.endswith("/states.json")
        )
        assert docs.read_json(states)["scenario"]["id"] == "prototype"


@pytest.mark.parametrize("files", [False, True])
def test_stale_states_write_refuses_the_whole_mutation(tmp_path, files):
    docs = DirectoryStore(tmp_path) if files else MemoryStore()
    host = DocumentHost(ThingStore(docs))
    ref = _new(host.designs, "wheel")
    host.states.set_states(ref, 9, [BlockState(9, "open")])
    with pytest.raises(RevisionConflict), host.designs.mutation(ref) as tx:
        host.designs.set_header(ref, title="Overtaken", meta={}, tx=tx)
        host.states.set_current_state(ref, 9, "open", tx=tx)
        host.states.set_design_scenario(ref, "prototype")
    assert host.designs.header(ref)[0] == "Wheel"
    assert host.states.current_state(ref, 9) is None
    assert host.states.design_scenario(ref).scenario_id == "prototype"
