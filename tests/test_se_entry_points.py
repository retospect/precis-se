"""The package registers with precis-mcp through entry points, and every one
of them loads.

precis-mcp logs a warning and goes on when an entry point of a plugin fails
to load, so a broken one would show only as a kind, a job type or a page
that is silently missing. These tests fail instead.
"""

from __future__ import annotations

from importlib.metadata import EntryPoint, distribution
from pathlib import Path

import pytest

DIST = "precis-se"

#: group -> the names this package registers under it
EXPECTED = {
    "precis.handlers": {"se"},
    "precis.mcpd_kinds": {"se"},
    "precis.job_types": {
        "se_propose_atomic",
        "se_simp",
        "se_manufacture",
        "hexfold_relax",
        "se_pocket_realize",
    },
    "precis.migrations": {"precis_se"},
    "precis.skills": {"precis_se"},
    "precis.skill_evals": {"precis_se"},
    "precis.handle_codes": {"se"},
    "precis.web": {"se"},
    "precis.cli": {"se"},
}


def _declared() -> list[EntryPoint]:
    return list(distribution(DIST).entry_points)


def _ids() -> list[str]:
    return [f"{ep.group}:{ep.name}" for ep in _declared()]


def test_groups_and_names() -> None:
    got: dict[str, set[str]] = {}
    for ep in _declared():
        got.setdefault(ep.group, set()).add(ep.name)
    assert got == EXPECTED


@pytest.mark.parametrize("ep", _declared(), ids=_ids())
def test_entry_point_loads(ep: EntryPoint) -> None:
    if ep.group == "precis.web":
        pytest.importorskip("fastapi", reason="the pages need precis-se[web]")
    assert ep.load() is not None


def test_handler_is_the_se_kind() -> None:
    from precis_se.handler import SeHandler

    (ep,) = [e for e in _declared() if e.group == "precis.handlers"]
    assert ep.load() is SeHandler
    assert SeHandler.spec.kind == "se"


def test_job_types_carry_their_entry_point_name() -> None:
    from precis.workers.job_types import JobTypeSpec

    for ep in _declared():
        if ep.group != "precis.job_types":
            continue
        spec = ep.load()
        if not isinstance(spec, JobTypeSpec):
            spec = spec()
        assert isinstance(spec, JobTypeSpec)
        assert spec.name == ep.name


def test_migrations_and_skills_are_packages_with_their_files() -> None:
    from importlib.resources import files

    sql = [p.name for p in files("precis_se.migrations").iterdir()]
    assert any(name.endswith(".sql") for name in sql)
    assert "0001_se_kind.sql" in sql
    guides = [p.name for p in files("precis_se.skills").iterdir()]
    assert "precis-se-help.md" in guides


def test_the_overview_row_of_the_kind_ships_and_is_no_guide() -> None:
    """``overview-rows.txt`` in the skill root holds the row of ``se`` for
    the kinds table of the guide ``precis-overview``, one table row per
    line. precis-mcp is to append the rows to its table; whether it does
    or not, it must not take the file for a guide."""
    from importlib.resources import files

    from precis.utils import skill_common

    root = files("precis_se.skills")
    rows = (root / "overview-rows.txt").read_text(encoding="utf-8").splitlines()
    cells = [[cell.strip() for cell in row.split("|")] for row in rows]
    # kind, example id, what, needs: four cells between five bars
    assert [(len(c), c[0], c[1], c[4], c[5]) for c in cells] == [
        (6, "", "`se`", "store", "")
    ]
    assert "precis-se-help" in cells[0][3]

    served: dict[str, str] = {}
    skill_common.walk_skill_root(root, served)
    assert "precis-se-help" in served
    assert "overview-rows" not in served


def test_precis_reads_the_eval_cases_of_the_guides() -> None:
    """precis-mcp finds the directory through the entry point, and its
    loader accepts every case in it: each names guides that are served."""
    from importlib.resources import files

    from precis.plugin_data import SKILL_EVALS_GROUP, plugin_data_dirs
    from precis.skill_eval.cases import load_cases

    here = Path(str(files("precis_se.skill_evals")))
    assert here in plugin_data_dirs(SKILL_EVALS_GROUP)
    ours = {path.stem for path in here.glob("*.yaml")}
    assert "precis-se-dtree-help" in ours
    loaded = {case.skill for case in load_cases(skills=ours)}
    assert loaded == ours


def test_precis_sees_the_kind(runtime_with_store, hub_stateless) -> None:
    """A booted hub holds the kind. It needs a store: without one precis
    logs "se: store required" and leaves the kind out."""
    assert "se" in runtime_with_store.hub.kinds
    assert "se" not in hub_stateless.kinds


def test_precis_sees_the_wrapper() -> None:
    from precis.mcpd.kinds import all_kinds, plugin_kinds
    from precis_se.mcpd import Se

    assert plugin_kinds().get("se") is Se
    assert all_kinds().get("se") is Se


def test_the_web_app_serves_the_se_pages() -> None:
    pytest.importorskip("fastapi", reason="the pages need precis-se[web]")
    from fastapi import FastAPI

    from precis_se.web import STATIC_URL, register

    app = FastAPI()
    register(app)
    # by endpoint name: it holds however the installed FastAPI nests the
    # routes of an included router
    assert app.url_path_for("se_detail", slug="d") == "/se/d"
    assert app.url_path_for("se_flow_page", slug="d").startswith("/se/d/")
    assert app.url_path_for("se_print_download", slug="d", block_fmt="b.stl")
    assert (
        app.url_path_for("se_structure_package", slug="d", block_fmt="b.png")
        == "/se/d/package/b.png"
    )
    assert any(getattr(r, "path", "") == STATIC_URL for r in app.routes)


def test_the_design_pages_are_detail_pages_of_the_kind() -> None:
    """precis-mcp draws the link to the eye page of a ref on the pages a
    package registers as detail pages. It refuses a name that is held for
    one kind when it is given for another, and that is how this test reads
    the registration without the table behind it."""
    pytest.importorskip("fastapi", reason="the pages need precis-se[web]")
    from fastapi import FastAPI

    from precis_se.web import register
    from precis_se.web.routes import blocktree_view
    from precis_web.eye_nav import register_detail_endpoint

    register(FastAPI())
    for page in (blocktree_view.se_detail, blocktree_view.se_detail_2d):
        name = f"{page.__module__}.{page.__qualname__}"
        with pytest.raises(ValueError, match="detail page of kind 'se'"):
            register_detail_endpoint(name, "another-kind")
