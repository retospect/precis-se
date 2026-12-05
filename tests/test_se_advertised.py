"""SE stays first-class in the MCP roster, skills and direct/cross-kind queries."""

from __future__ import annotations

import json

import pytest

from precis.server import _kinds_loaded_line


def test_se_in_server_kinds_line_and_toc(runtime_with_store):
    runtime = runtime_with_store
    assert "se" in runtime.hub.kinds
    assert "se" in _kinds_loaded_line(runtime).removeprefix("Kinds: ").rstrip(
        "."
    ).split(", ")
    toc = runtime.dispatch("get", {"kind": "skill", "id": "toc", "kinds": "se"})
    assert "precis-se-help" in toc


@pytest.mark.xfail(
    strict=True,
    reason=(
        "the kinds table of precis-mcp's precis-overview guide is static text. "
        "The row for se left it with the kind (precis-mcp ddd313b6e), and "
        "precis-mcp has no way yet for a plugin to add the row of its kind, "
        "so a server with precis-se installed serves an overview without se. "
        "When this passes, precis-mcp has that way: remove the mark."
    ),
)
def test_se_in_server_overview(runtime_with_store, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PRECIS_MAX_BODY_BYTES", "200000")
    # Over ~6 kB a whole-skill read serves the section index first
    # (gr568475); the kinds table is in the verbatim body.
    overview = runtime_with_store.dispatch(
        "get", {"kind": "skill", "id": "precis-overview", "extent": "verbatim"}
    )
    assert "| `se` |" in overview


def test_se_direct_and_cross_kind_search_are_registered(runtime_with_store):
    runtime = runtime_with_store
    slug = "r14-kind-search-probe"
    text = json.dumps({"description": "r14kindvisibilityprobe", "ops": []})
    created = runtime.dispatch("put", {"kind": "se", "id": slug, "text": text})
    assert "[error:" not in created
    for kind in ("se", "se,memory"):
        result = runtime.dispatch(
            "search", {"kind": kind, "q": "r14kindvisibilityprobe"}
        )
        assert "[error:" not in result
        assert slug in result
