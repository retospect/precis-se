"""Tests for the ``roadmap`` tick body — :mod:`precis.quest.roadmap_tick`
(docs/backlog/bootstrap-roadmap-quest.md, acceptance criteria 1–3, 5–7).

Runs against real PG (the ``store`` fixture) through the same handlers the
tick writes through, with a scripted ``.complete()`` client standing in for
the model. AC4 (the write guards) lives in the handler tests; AC8 (the
materials default is untouched) is ``test_quest_tick.py``'s own pair.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from precis.dispatch import Hub
from precis.handlers.quest import QuestHandler
from precis.handlers.todo import TodoHandler
from precis.quest import roadmap_tick as rt
from precis.quest.dossier import dossier_ref_id
from precis_se.handler import SeHandler
from precis_se.host import host_of
from tests._quest_roadmap import KEY, _qid, make_root, make_rung

#: AC1 — the four materials-only prompt tokens (mirrors
#: ``test_quest_tick.py::TestQuestBodyInquiry._MATERIALS_ONLY_TOKENS``).
_MATERIALS_ONLY_TOKENS = (
    "measured barriers",
    "awaiting a sim",
    "candidate materials to simulate",
    '"structure": {"cell"',
)


class ScriptedClient:
    """``.complete(messages)`` returns the next scripted JSON payload; every
    prompt it saw is kept on ``prompts`` for assertions."""

    def __init__(self, *replies: dict[str, Any]) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    def complete(self, messages: list[dict[str, str]]) -> Any:
        self.prompts.append("\n".join(m["content"] for m in messages))
        payload = self.replies.pop(0) if self.replies else {}
        return SimpleNamespace(text=json.dumps(payload), data=None)


def _hub(store: Any) -> Hub:
    """A bare hub, as the worker builds one: ``se`` is not pre-registered,
    so the tick reaches it through ``Hub.sibling``'s entry-point lookup."""
    return Hub(store=store)


def _quests(store: Any) -> QuestHandler:
    return QuestHandler(hub=Hub(store=store))


def _todos(store: Any) -> TodoHandler:
    return TodoHandler(hub=Hub(store=store))


def _entries(store: Any, ref_id: int, entry_type: str) -> list[Any]:
    return [
        b
        for b in store.chunks.list_chunks_for_ref(ref_id)
        if b.chunk_kind == "quest_log"
        and (b.meta or {}).get("entry_type") == entry_type
    ]


def _pinned_ledger_chunks(store: Any, root: int) -> list[Any]:
    did = dossier_ref_id(store, root)
    if did is None:
        return []
    return [
        c
        for c in store.drafts.reading_order(did)
        if (c.meta or {}).get("pinned") == rt.LEDGER_PINNED
    ]


# ── role selection (pure graph read) ──────────────────────────────────


class TestRoadmapRole:
    def test_bridge_outranks_supply_outranks_demand(self, store: Any) -> None:
        # Three capabilities in link order: no-demand, no-supply, unmet.
        root, cap_demand = make_root(store, demand=None, supply=None)
        h = _quests(store)
        cap_supply = _qid(h.put(text="Capability: cycle time"))
        h.edit(
            id=cap_supply,
            meta={
                "quest_body": "roadmap",
                "rubric_objectives": [{"key": "cycle_time_s", "sense": "min"}],
                "demand": {
                    "cycle_time_s": {"value": 1.0, "source": "se:x", "reason": "r"}
                },
            },
        )
        store.add_link(src_ref_id=cap_supply, dst_ref_id=root, relation="serves")
        cap_unmet = _qid(h.put(text="Capability: force"))
        h.edit(
            id=cap_unmet,
            meta={
                "quest_body": "roadmap",
                "rubric_objectives": [{"key": "force_pn", "sense": "max"}],
                "demand": {
                    "force_pn": {"value": 10.0, "source": "se:x", "reason": "r"}
                },
                "supply": {"force_pn": {"value": 3.0, "evidence": ["fi1"]}},
            },
        )
        store.add_link(src_ref_id=cap_unmet, dst_ref_id=root, relation="serves")

        choice = rt.roadmap_role(store, root)
        assert choice is not None
        assert (choice.role, choice.capability_id) == ("bridge", cap_unmet)
        # Meet the unmet axis → supply is next; then demand.
        h.edit(
            id=cap_unmet,
            meta={"supply": {"force_pn": {"value": 12.0, "evidence": ["fi1"]}}},
        )
        choice = rt.roadmap_role(store, root)
        assert choice is not None
        assert (choice.role, choice.capability_id) == ("supply", cap_supply)
        h.edit(
            id=cap_supply,
            meta={"supply": {"cycle_time_s": {"value": 0.5, "evidence": ["fi2"]}}},
        )
        choice = rt.roadmap_role(store, root)
        assert choice is not None
        assert (choice.role, choice.capability_id) == ("demand", cap_demand)

    def test_lowest_capability_first_by_consumer_count(self, store: Any) -> None:
        # Two unmet capabilities; the SECOND in link order is consumed by a
        # rung, so it sits lower in the chain and goes first.
        root, cap_a = make_root(store, demand=2.0, supply=6.0)
        h = _quests(store)
        cap_b = _qid(h.put(text="Capability: force"))
        h.edit(
            id=cap_b,
            meta={
                "quest_body": "roadmap",
                "rubric_objectives": [{"key": "force_pn", "sense": "max"}],
                "demand": {
                    "force_pn": {"value": 10.0, "source": "se:x", "reason": "r"}
                },
                "supply": {"force_pn": {"value": 3.0, "evidence": ["fi1"]}},
            },
        )
        store.add_link(src_ref_id=cap_b, dst_ref_id=root, relation="serves")
        # A done rung on cap_a that CONSUMES cap_b's axis (a value from below).
        rid = make_rung(store, cap_a, value=9.0, status="done")
        _todos(store).tag(
            id=rid,
            meta={
                "rung": {
                    "pathway": "qu161906",
                    "consumes": [
                        {"capability": f"qu{cap_b}", "key": "force_pn", "value": 10.0}
                    ],
                    "produces": [
                        {
                            "capability": f"qu{cap_a}",
                            "key": KEY,
                            "value": 9.0,
                            "evidence": ["fi7"],
                        }
                    ],
                }
            },
        )
        choice = rt.roadmap_role(store, root)
        assert choice is not None
        assert (choice.role, choice.capability_id) == ("bridge", cap_b)


# ── AC1: demand role, dry run ─────────────────────────────────────────


@pytest.fixture
def se_handler(hub: Hub, store: Any) -> SeHandler:
    return SeHandler(hub=hub)


class TestDemandRole:
    def test_dry_run_prints_demand_role_with_the_se_measures(
        self, store: Any, se_handler: SeHandler
    ) -> None:
        root, _cap = make_root(store, demand=None, supply=None)
        se_handler.put(
            id="hexfold-valve",
            text=json.dumps(
                {
                    "ops": [
                        {
                            "op": "add_block",
                            "name": "port",
                            "envelope": "box:w0.001d0.001h0.001",
                        },
                        {
                            "op": "add_measure",
                            "block": "port",
                            "name": "port_pitch",
                            "value": 2e-9,
                        },
                    ]
                }
            ),
        )
        se_ref = host_of(store).designs.find("hexfold-valve")
        assert se_ref is not None
        store.add_link(src_ref_id=se_ref.id, dst_ref_id=root, relation="serves")

        result = rt.roadmap_tick(_hub(store), None, root, dry_run=True)
        assert result["ok"] and result["applied"] is False
        assert result["role"] == "demand"
        report = rt.render_role_report(result)
        assert report.startswith("role: demand")
        assert "se:hexfold-valve" in result["prompt"]
        assert "port_pitch" in result["prompt"]  # the part's measure, by name
        for token in _MATERIALS_ONLY_TOKENS:
            assert token not in result["prompt"], token
        # A dry run writes nothing: no demand, no logbook, no ledger chunk.
        cap_ref = store.get_ref(kind="quest", id=_cap)
        assert "demand" not in (cap_ref.meta or {})
        assert _pinned_ledger_chunks(store, root) == []

    def test_demand_prompt_degrades_to_the_part_title_without_the_se_plugin(
        self, store: Any, se_handler: SeHandler
    ) -> None:
        """gr459054: the se measures come through ``hub.sibling('se')``, never
        a ``precis_se`` import. A hub that cannot resolve ``se`` (the plugin
        not installed) still yields a prompt that names the part."""
        root, _cap = make_root(store, demand=None, supply=None)
        se_handler.put(
            id="hexfold-valve",
            text=json.dumps({"ops": [{"op": "add_block", "name": "port"}]}),
        )
        se_ref = host_of(store).designs.find("hexfold-valve")
        store.add_link(src_ref_id=se_ref.id, dst_ref_id=root, relation="serves")

        class NoSeHub(Hub):
            def sibling(self, kind: str) -> Any:
                if kind == "se":
                    raise KeyError("se: plugin not installed")
                return super().sibling(kind)

        result = rt.roadmap_tick(NoSeHub(store=store), None, root, dry_run=True)
        assert result["role"] == "demand"
        assert "se:hexfold-valve" in result["prompt"]
        assert "(measures view unavailable)" in result["prompt"]

    def test_live_demand_writes_meta_and_a_decision(self, store: Any) -> None:
        root, cap = make_root(store, demand=None, supply=None)
        client = ScriptedClient(
            {
                "value": 2.0,
                "source": "se:hexfold-valve",
                "reason": "port pitch is 2 nm",
                "calculation": "pitch / 1 = 2 nm",
            }
        )
        result = rt.roadmap_tick(_hub(store), client, root)
        assert result["ok"] and result["role"] == "demand"
        cap_ref = store.get_ref(kind="quest", id=cap)
        assert cap_ref.meta["demand"][KEY] == {
            "value": 2.0,
            "source": "se:hexfold-valve",
            "reason": "port pitch is 2 nm",
        }
        decisions = _entries(store, cap, "decision")
        assert len(decisions) == 1 and "pitch / 1 = 2 nm" in decisions[0].text
        # A demand write opens an unmet gap → not dry, but no ledger value
        # moved → not improved either.
        before, after = result["gap_count"]
        assert after == before + 1  # the new unmet-capability gap
        assert result["dry"] is False and result["improved"] is False
        assert len(_pinned_ledger_chunks(store, root)) == 1


# ── AC2: supply role ──────────────────────────────────────────────────


# ── AC3: bridge role ──────────────────────────────────────────────────


# ── AC5: the code-stamped deed ────────────────────────────────────────


# ── AC6 + AC7: the views ──────────────────────────────────────────────


# ── the coordinator-facing shape ──────────────────────────────────────
