"""Declared block states, directed transitions and the scenario of a design.

Each design keeps these together in states.json. The shared scenario library
is scenarios.json beside the designs folder, or the migration presets when
that document is absent.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from copy import deepcopy
from pathlib import PurePosixPath
from typing import Any

from psycopg.errors import ForeignKeyViolation, UniqueViolation

from precis.design.scenarios import Scenario, ServiceEnvironment
from precis.design.states import (
    BlockState,
    StateError,
    Transition,
    validate_driver_kind,
)
from precis_se.design_documents import DocumentDesigns, _Mutation
from precis_se.scenario_presets import SCENARIO_PRESETS


def _data(unit: _Mutation) -> dict[str, Any]:
    if unit.kept is not None:
        data = unit.json(f"{unit.folder}/states.json")
        if data is not None:
            return data
    return {"format": 1, "blocks": {}, "scenario": None}


def _block(data: dict[str, Any], uid: int) -> dict[str, Any]:
    return data["blocks"].get(
        str(uid), {"states": [], "transitions": [], "current": None}
    )


def _scenario(row: dict[str, Any]) -> Scenario:
    fields = deepcopy(row)
    env = fields["service_environment"]
    if env is not None:
        env["chemical_exposure"] = tuple(env.get("chemical_exposure", ()))
        fields["service_environment"] = ServiceEnvironment(**env)
    return Scenario(**fields)


def _json_value(value: Any) -> Any:
    """Detach a payload and give staged reads the same JSON types as a reload."""
    return json.loads(json.dumps(value))


def copied_state_counts(data: Any) -> dict[str, int]:
    """Count the rows in format 1. Older, opaque documents still copy whole."""
    match data:
        case {"format": 1, "blocks": dict() as blocks, "scenario": scenario}:
            states = transitions = currents = 0
            for block in blocks.values():
                match block:
                    case {
                        "states": list() as rows,
                        "transitions": list() as edges,
                        "current": current,
                    }:
                        states += len(rows)
                        transitions += len(edges)
                        currents += int(current is not None)
                    case _:
                        return {}
            return dict(
                design_states=states,
                design_transitions=transitions,
                design_block_state=currents,
                design_scenario_link=int(scenario is not None),
            )
    return {}


class DocumentStates:
    """The states need over the design store's unit of work."""

    def __init__(self, designs: DocumentDesigns) -> None:
        self.designs = designs
        self._library = str(PurePosixPath(designs._prefix).with_name("scenarios.json"))

    def fills(self, *operations: str) -> bool:
        return all(
            op
            in {
                "set_states",
                "states_for",
                "design_states",
                "state_carrying_uids",
                "set_state_pose",
                "set_transitions",
                "transitions_for",
                "set_current_state",
                "current_state",
                "get_scenario",
                "list_scenarios",
                "set_design_scenario",
                "design_scenario",
            }
            for op in operations
        )

    @contextmanager
    def _editing(
        self, ref_id: int, tx: _Mutation | None, *, require_design: bool = True
    ) -> Iterator[dict[str, Any]]:
        with self.designs._writing(ref_id, tx, require_design=require_design) as unit:
            data = _data(unit)
            yield data
            # Empty replacements on a missing block have no row to write.
            if unit.kept is not None:
                name = f"{unit.folder}/states.json"
                if (
                    data["blocks"]
                    or data["scenario"] is not None
                    or unit.json(name) is not None
                ):
                    unit.stage(name, data)

    def set_states(
        self,
        ref_id: int,
        block_uid: int,
        states: Iterable[BlockState],
        *,
        tx: _Mutation | None = None,
    ) -> None:
        rows = list(states)
        names = [s.name for s in rows]
        if len(set(names)) != len(names):
            dupes = sorted({n for n in names if names.count(n) > 1})
            raise StateError(
                f"block {block_uid} declares state name(s) twice: {', '.join(dupes)}"
            )
        if any(not name or not name.strip() for name in names):
            raise StateError(f"block {block_uid} has a state with an empty name")
        # SQL upserts by the stripped name, in input order.
        declared = {s.name.strip(): s for s in rows}
        with self._editing(ref_id, tx, require_design=bool(rows)) as data:
            block = _block(data, block_uid)
            current = block["current"]
            if current is not None and current["name"] not in declared:
                raise StateError(
                    f"block {block_uid} is currently posed in state {current['name']!r}, "
                    "which this call would prune — re-pose the block or include it in the declaration"
                )
            if not declared:
                data["blocks"].pop(str(block_uid), None)
                return
            poses = {r["name"]: r["pose"] for r in block["states"]}
            states_json = []
            for name in sorted(declared):
                state = declared[name]
                states_json.append(
                    dict(
                        name=name,
                        envelope=state.envelope,
                        descr=state.descr,
                        port_pose_overrides=_json_value(state.port_pose_overrides),
                        occupancy=_json_value(state.occupancy),
                        pose=poses.get(name),
                    )
                )
            block["states"] = states_json
            block["transitions"] = [
                edge
                for edge in block["transitions"]
                if edge["from_state"] in declared and edge["to_state"] in declared
            ]
            data["blocks"][str(block_uid)] = block

    def set_state_pose(
        self,
        ref_id: int,
        block_uid: int,
        state_name: str,
        pose: Mapping[str, Any] | None,
        *,
        tx: _Mutation | None = None,
    ) -> None:
        with self._editing(ref_id, tx, require_design=False) as data:
            for row in _block(data, block_uid)["states"]:
                if row["name"] == state_name.strip():
                    row["pose"] = _json_value(dict(pose)) if pose is not None else None
                    return
            raise StateError(
                f"block {block_uid} has no declared state {state_name!r} to store a pose on — declare_states first"
            )

    def states_for(
        self, ref_id: int, block_uid: int, *, tx: _Mutation | None = None
    ) -> list[BlockState]:
        block = _block(_data(self.designs._view(ref_id, tx)), block_uid)
        return [BlockState(block_uid, **deepcopy(row)) for row in block["states"]]

    def design_states(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> dict[int, list[BlockState]]:
        blocks = _data(self.designs._view(ref_id, tx))["blocks"]
        return {
            int(uid): [
                BlockState(int(uid), **deepcopy(row)) for row in blocks[uid]["states"]
            ]
            for uid in sorted(blocks, key=int)
            if blocks[uid]["states"]
        }

    def state_carrying_uids(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> set[int]:
        blocks = _data(self.designs._view(ref_id, tx))["blocks"]
        return {int(uid) for uid, block in blocks.items() if len(block["states"]) > 1}

    def set_transitions(
        self,
        ref_id: int,
        block_uid: int,
        transitions: Iterable[Transition],
        *,
        tx: _Mutation | None = None,
    ) -> None:
        rows = list(transitions)
        for t in rows:
            validate_driver_kind(t.driver_kind)
            if t.from_state == t.to_state:
                raise StateError(
                    f"block {block_uid} has a transition from {t.from_state!r} to itself — a self-edge drives nothing"
                )
        with self._editing(ref_id, tx, require_design=bool(rows)) as data:
            block = _block(data, block_uid)
            names = {r["name"] for r in block["states"]}
            edges = {}
            for t in rows:
                if t.from_state not in names or t.to_state not in names:
                    raise ForeignKeyViolation(
                        f"block {block_uid} has an undeclared transition endpoint"
                    )
                key = (t.from_state, t.to_state, t.driver_kind)
                if key in edges:
                    raise UniqueViolation(
                        f"block {block_uid} already has transition {key!r}"
                    )
                edges[key] = dict(
                    from_state=t.from_state,
                    to_state=t.to_state,
                    driver_kind=t.driver_kind,
                    driver_ref=t.driver_ref,
                    params=_json_value(t.params or {}),
                    requires=_json_value(t.requires or {}),
                )
            block["transitions"] = [edges[key] for key in sorted(edges)]

    def transitions_for(
        self, ref_id: int, block_uid: int, *, tx: _Mutation | None = None
    ) -> list[Transition]:
        block = _block(_data(self.designs._view(ref_id, tx)), block_uid)
        return [Transition(block_uid, **deepcopy(row)) for row in block["transitions"]]

    def set_current_state(
        self,
        ref_id: int,
        block_uid: int,
        state_name: str,
        *,
        set_by: str | None = None,
        tx: _Mutation | None = None,
    ) -> None:
        with self._editing(ref_id, tx) as data:
            block = _block(data, block_uid)
            if not any(r["name"] == state_name for r in block["states"]):
                raise ForeignKeyViolation(
                    f"block {block_uid} has no declared state {state_name!r}"
                )
            block["current"] = {
                "name": state_name,
                "set_by": set_by,
                "at": self.designs._now().isoformat(),
            }

    def current_state(
        self, ref_id: int, block_uid: int, *, tx: _Mutation | None = None
    ) -> str | None:
        current = _block(_data(self.designs._view(ref_id, tx)), block_uid)["current"]
        return current["name"] if current is not None else None

    def list_scenarios(self, *, tx: _Mutation | None = None) -> list[Scenario]:
        if tx is None:
            found = self.designs._at(self._library)
            library = found.body if found is not None else None
        else:
            library = tx.json(self._library)
        if library is None:
            return deepcopy(list(SCENARIO_PRESETS))
        scenarios = [_scenario(row) for row in library["scenarios"]]
        return sorted(
            scenarios,
            key=lambda s: (
                s.status != "core",
                s.quantity is None,
                s.quantity,
                s.scenario_id,
            ),
        )

    def get_scenario(
        self, scenario_id: str, *, tx: _Mutation | None = None
    ) -> Scenario | None:
        return next(
            (s for s in self.list_scenarios(tx=tx) if s.scenario_id == scenario_id),
            None,
        )

    def set_design_scenario(
        self,
        ref_id: int,
        scenario_id: str,
        *,
        set_by: str | None = None,
        tx: _Mutation | None = None,
    ) -> None:
        with self._editing(ref_id, tx) as data:
            if self.get_scenario(scenario_id, tx=tx) is None:
                raise ForeignKeyViolation(f"scenario {scenario_id!r} not found")
            data["scenario"] = {
                "id": scenario_id,
                "set_by": set_by,
                "at": self.designs._now().isoformat(),
            }

    def design_scenario(
        self, ref_id: int, *, tx: _Mutation | None = None
    ) -> Scenario | None:
        link = _data(self.designs._view(ref_id, tx))["scenario"]
        return self.get_scenario(link["id"], tx=tx) if link is not None else None
