"""The roadmap-quest seeds that the se demand tests use.

Copied from precis-mcp ``tests/test_quest_roadmap_ledger.py`` (commit
018eb3def), which tests the ledger itself and stays there.
"""

from __future__ import annotations

import re
from typing import Any

from precis.dispatch import Hub
from precis.handlers.quest import QuestHandler
from precis.handlers.todo import TodoHandler
from tests.conftest import id_of

KEY = "positional_accuracy_nm"


def _quests(store: Any) -> QuestHandler:
    return QuestHandler(hub=Hub(store=store))


def _todos(store: Any) -> TodoHandler:
    return TodoHandler(hub=Hub(store=store))


def _qid(resp: Any) -> int:
    m = re.search(r"\bqu(\d+)\b", resp.body)
    assert m is not None, f"no quest handle in ack: {resp.body!r}"
    return int(m.group(1))


def make_root(
    store: Any,
    *,
    sense: str = "min",
    unit: str | None = "nm",
    demand: float | None = 2.0,
    supply: float | None = 6.0,
    supply_evidence: list[str] | None = None,
    key: str = KEY,
    cap_title: str = "Capability: positional accuracy",
) -> tuple[int, int]:
    """A roadmap root served by one capability with one axis. Returns
    ``(root_id, capability_id)``. Goes through ``QuestHandler.edit`` so the
    stored shapes are exactly what the write guards admit."""
    h = _quests(store)
    root = _qid(h.put(text="Bootstrap: a chain of assemblers"))
    cap = _qid(h.put(text=cap_title))
    axis: dict[str, Any] = {"key": key, "sense": sense}
    if unit is not None:
        axis["unit"] = unit
    meta: dict[str, Any] = {"quest_body": "roadmap", "rubric_objectives": [axis]}
    if demand is not None:
        meta["demand"] = {
            key: {"value": demand, "source": "se:hexfold-valve", "reason": "port pitch"}
        }
    if supply is not None:
        meta["supply"] = {
            key: {"value": supply, "evidence": supply_evidence or ["fi42"]}
        }
    h.edit(id=cap, meta=meta)
    h.edit(id=root, meta={"quest_body": "roadmap"})
    store.add_link(src_ref_id=cap, dst_ref_id=root, relation="serves")
    return root, cap


def make_rung(
    store: Any,
    cap: int,
    *,
    value: float,
    evidence: list[str] | None = None,
    status: str | None = None,
    key: str = KEY,
    title: str = "rung: place one tile",
    produces_for: int | None = None,
) -> int:
    """A ``meta.rung`` todo serving ``cap`` and producing ``value`` on
    ``key``. ``status=None`` leaves it untagged (resolves to ``open``)."""
    th = _todos(store)
    rung = {
        "pathway": "qu161906",
        "consumes": [],
        "produces": [
            {
                "capability": f"qu{produces_for if produces_for is not None else cap}",
                "key": key,
                "value": value,
                "evidence": evidence or ["fi7"],
            }
        ],
    }
    rid = id_of(th.put(text=title, meta={"rung": rung}).body)
    store.add_link(src_ref_id=rid, dst_ref_id=cap, relation="serves")
    if status is not None:
        th.tag(id=rid, add=[f"STATUS:{status}"])
    return rid
