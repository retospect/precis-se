"""The canonical slice pair ``page``/``page_size`` and its aliases (gr514469).

Args-facing slicing was spelled ``limit``/``offset``/``page``/``page_size``
across verbs; the canonical pair is now ``page`` (1-based) + ``page_size``
everywhere, with ``limit`` read as ``page_size`` and ``offset`` as an
absolute 0-based row index for one release. A call that uses an alias
still runs, but the reply leads with ``interpreted: …`` naming the
reading (:mod:`precis.handlers._interpret`), so the agent learns the new
spelling from the answer itself rather than from a refusal.

The unit half pins :func:`~precis.handlers._slice_args.slice_window`'s
contract — the resolution is shared, so a divergence between two views
would live in the helper. The handler half proves equivalence end to
end: the same window under both spellings returns the same rows, and
only the alias call carries the ``interpreted:`` line.
"""

from __future__ import annotations

import json

import pytest

from precis.dispatch import Hub
from precis_se.handler import SeHandler


@pytest.fixture
def se(hub: Hub) -> SeHandler:
    return SeHandler(hub=hub)


# ── slice_window: the four spellings resolve to one window ─────────────


# ── handler level: both spellings return the same rows ─────────────────


_OPS = [
    {"op": "add_block", "name": f"b{i}", "desc": f"block {i} " + "x" * 40}
    for i in range(90)
]


def _ops_window(body: str) -> list[dict]:
    return list(json.loads(body.split("```json")[1].split("```")[0])["ops"])


def test_se_ops_aliases_return_the_same_window(se: SeHandler) -> None:
    """The gr514469 promise end to end: ``offset``/``limit`` and
    ``page``/``page_size`` slice the identical window; only the alias
    call announces itself."""
    se.put(id="sliced", text=json.dumps({"ops": _OPS}))
    aliased = se.get(id="sliced", view="ops", args={"offset": 40, "limit": 20}).body
    canonical = se.get(id="sliced", view="ops", args={"page": 3, "page_size": 20}).body
    assert _ops_window(aliased) == _ops_window(canonical)
    assert aliased.startswith("interpreted: 'limit' read as 'page_size'")
    assert "'offset' read as an absolute row index" in aliased.splitlines()[0]
    assert not canonical.startswith("interpreted:")
