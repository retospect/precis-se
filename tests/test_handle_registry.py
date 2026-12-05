"""Universal handle registry — totality + computed-format guards.

The totality test is the point: a new persistent-ref kind added without a
2-char code fails here, so coverage is enforced by CI, not manual review
(``news``/``message``/``cron`` all slipped through manual lists).

Handles are *computed*, not stored: ``<2-char code><decimal pk>`` (e.g.
``pa5``, ``pc10``, ``tg42``). No alphabet, no minter — :func:`format_handle`
encodes, :func:`parse` decodes.
"""

from __future__ import annotations

from precis.utils import handle_registry as hr

# --- relative navigation grammar -----------------------------


# --- plugin-contributed codes (universal handles — handle_codes entry point) ------


# --- precis_pathway's `pathway` handle code (precis.handle_codes entry
# point, pyproject.toml) — simulated discovery so this doesn't depend on the
# installed dist-info having picked up the pyproject.toml entry (and doesn't
# pull in `autocatpath`; ``precis_pathway.handles`` is a plain dict module).


# --- precis_estimate's `estimate` handle code — same shape as pathway's,
# above. `precis_estimate.handles` is a plain dict module (no mendeleev/
# pymatgen/tblite import), so this doesn't need the `[estimate]` extra.


# --- precis_chem's `route` handle code (gr329871) — same shape as
# pathway's/estimate's, above. `precis_chem.handles` is a plain dict module
# (no rdkit/aizynth import), so this doesn't need the `[chem]` extra.


# --- precis_bio's `protein` handle code (gr329871) — same shape as
# pathway's/estimate's, above. `precis_bio.handles` is a plain dict module
# (no alphafold/torch import), so this doesn't need the `[bio]` extra.


# --- codeless kinds (docs/backlog/skill-graph.md gripe 338099) -----------
# Provider/stateless/live-adapter kinds have no handle code (no row, so
# nothing to encode) but still need ``is_known_kind`` to accept them, so a
# skill can declare ``kinds: [web]``. ``CODELESS_KINDS`` is curated, not
# derived — this test is the totality guard in the OTHER direction from
# ``test_every_persistent_kind_has_a_record_code``: every kind the live hub
# actually registers must be either handle-coded or in ``CODELESS_KINDS``,
# so a newly-added codeless kind can't silently rot the ``kinds:`` gate.


def test_all_four_plugin_codes_plus_new_kinds_are_pairwise_distinct() -> None:
    """Belt-and-suspenders collision check across every registered
    ``precis.handle_codes`` plugin (pyproject.toml) plus the built-ins —
    ``_load_plugin_codes`` already drops a colliding plugin code silently
    (logging a warning), so this asserts nothing was actually dropped."""
    from precis_bio import handles as bio_handles
    from precis_chem import handles as chem_handles
    from precis_estimate import handles as estimate_handles
    from precis_pathway import handles as pathway_handles
    from precis_se import handles as se_handles

    plugin_modules = (
        pathway_handles,
        estimate_handles,
        se_handles,
        chem_handles,
        bio_handles,
    )
    all_codes = [*hr.KIND_CODES.values(), *hr.CHUNK_CODES.values()]
    for mod in plugin_modules:
        all_codes.extend(mod.RECORD_CODES.values())
        all_codes.extend(mod.CHUNK_CODES.values())
    assert len(all_codes) == len(set(all_codes)), "duplicate handle code"
