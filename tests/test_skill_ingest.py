"""Tests for the skill ingest scan-and-plan stage.

Pure tests against tmp_path directories — no DB.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from precis.ingest.skill_ingest import (
    scan_skill_dir,
)
from precis.ingest.skill_template import DocResolver, Includer
from precis.utils.skill_common import static_guide_texts

# ── basic shape ──────────────────────────────────────────────────────


# ── happy paths ──────────────────────────────────────────────────────


# ── failures ─────────────────────────────────────────────────────────


# ── include integration ─────────────────────────────────────────────


# ── cross-reference: invokes_personas ────────────────────────────────


# ── shape checks ─────────────────────────────────────────────────────


# ── graph gates: [[slug]] links, tags:, kinds: (hard-fail, slice 2) ────


# ── DB-side tag parity: KIND: + topic tags (item 6) ────────────────────


# ── the real shipped corpus (docs/backlog/skill-graph.md slice 2 accept-
# ance criterion) ───────────────────────────────────────────────────────


def test_shipped_skill_corpus_has_zero_gate_findings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The hard-fail gate (:data:`GRAPH_GATES_HARD_FAIL`) against the real
    ``src/precis/data/skills/`` tree: every ``[[slug]]`` wikilink resolves
    (file or synth), every ``tags:``/``kinds:`` entry is valid, and no
    chunk exceeds the size budget.

    Plugin kinds (``se``/``route``/``protein``/…) are validated against
    their real ``handle_codes`` modules directly rather than the
    installed dist-info: a dev image bakes ``pyproject.toml`` entry
    points at build time, so it can lag a freshly-added plugin
    registration (see "new core dep: image + UV_WITH" in project
    memory) — this test asserts against the current source tree's
    promise, not a possibly-stale build artifact.
    """
    from precis.utils import handle_registry as hr
    from precis_bio import handles as bio_handles
    from precis_chem import handles as chem_handles
    from precis_estimate import handles as estimate_handles
    from precis_pathway import handles as pathway_handles
    from precis_se import handles as se_handles
    from tests._skill_roots import skill_files, skill_roots

    plugin_kind_codes: dict[str, str] = {}
    plugin_chunk_codes: dict[str, str] = {}
    for mod in (
        pathway_handles,
        estimate_handles,
        se_handles,
        chem_handles,
        bio_handles,
    ):
        plugin_kind_codes.update(mod.RECORD_CODES)
        plugin_chunk_codes.update(mod.CHUNK_CODES)
    monkeypatch.setattr(hr, "_plugins_loaded", True)
    monkeypatch.setattr(hr, "_plugin_kind_codes", plugin_kind_codes)
    monkeypatch.setattr(hr, "_plugin_chunk_codes", plugin_chunk_codes)

    docs = {p.stem: p.read_text(encoding="utf-8") for p in skill_files()}
    includer = Includer(resolvers={"doc": DocResolver(docs=docs)})

    # One merged tree: [[links]] resolve against the scanned corpus, and a
    # plugin skill legitimately links built-ins (and vice versa).
    merged = tmp_path / "skills"
    for root in skill_roots():
        shutil.copytree(
            root, merged, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__*")
        )
    # The precis-static guides are served from the wheel, not files here.
    failures = scan_skill_dir(
        merged, includer=includer, served_slugs=static_guide_texts()
    ).failures
    assert failures == (), "\n".join(str(f) for f in failures)


def test_builtin_corpus_scans_clean_without_plugin_roots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The built-in tree alone is a self-contained link graph.

    ``precis.skills`` entry points are optional — a deployment may lack
    a plugin's skill root, so a built-in must not ``[[wikilink]]`` a
    plugin-contributed slug (plain-text mentions are the convention —
    see the other ``precis-pathway-help`` references corpus-wide). The
    merged-corpus test above can't see this: a built-in→plugin link
    resolves there yet flags ``dangling`` when the built-in root is
    scanned on its own (gr: Devin lane report, precis-job-observe-help).
    """
    from precis.utils import handle_registry as hr
    from precis_bio import handles as bio_handles
    from precis_chem import handles as chem_handles
    from precis_estimate import handles as estimate_handles
    from precis_pathway import handles as pathway_handles
    from precis_se import handles as se_handles
    from tests._skill_roots import BUILTIN_SKILLS_DIR

    plugin_kind_codes: dict[str, str] = {}
    for mod in (
        pathway_handles,
        estimate_handles,
        se_handles,
        chem_handles,
        bio_handles,
    ):
        plugin_kind_codes.update(mod.RECORD_CODES)
    monkeypatch.setattr(hr, "_plugins_loaded", True)
    monkeypatch.setattr(hr, "_plugin_kind_codes", plugin_kind_codes)

    failures = scan_skill_dir(
        BUILTIN_SKILLS_DIR, served_slugs=static_guide_texts()
    ).failures
    assert failures == (), "\n".join(str(f) for f in failures)


# ── rulings: provenance front-matter (gr657065) ─────────────────────────
