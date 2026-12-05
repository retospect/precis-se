"""The revision scrubber — design-workbench build, slice 2, acceptance
**S2 scrubber** (page half; the store half is ``tests/test_design_revisions.py``).

* ``GET /structure/{slug}?rev=N`` renders the scene as of save N (that
  version's atom count), a diff panel against N−1, and exactly revision
  N's recorded ops; a past revision is read-only (no relax / instruct /
  apply forms); ``rev`` outside ``1..current`` is a 404; selecting a
  version never writes.
* ``GET /se/{slug}?rev=N`` renders the ``rev-N`` snapshot; ``scene3d.json
  ?rev=N`` carries ``changed_uids`` = the blocks added/changed at N, and
  tints exactly those leaves.
* A design with no revision rows still renders, as one position —
  "current, no record".

Real Postgres (the ``store`` fixture): the handlers write the versioned
rows the page reads.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from precis.design import history
from precis_se.handler import SeHandler
from precis_se.web.blocktree_3d import CHANGED_COLOUR
from precis_web.app import create_app
from precis_web.config import WebConfig


def _ref_id(store: Any, kind: str, slug: str) -> int:
    ref = store.get_ref(kind=kind, id=slug)
    assert ref is not None
    return int(ref.id)


def _revision_rows(store: Any) -> int:
    with store.pool.connection() as conn:
        row = conn.execute("SELECT count(*) FROM design_revisions").fetchone()
    return int(row[0])


def _drop_record(store: Any, ref_id: int) -> None:
    """Make a design look like it was saved before the record existed."""
    with store.pool.connection() as conn:
        conn.execute("DELETE FROM design_revisions WHERE ref_id = %s", (ref_id,))
        conn.commit()


def _panel_ops(page: str, pre_id: str) -> list[dict[str, Any]]:
    """The ops the page's revision panel lists — one JSON object per line
    of the ``<pre id=…>`` block."""
    m = re.search(rf'<pre id="{pre_id}"[^>]*>(.*?)</pre>', page, re.S)
    if m is None:
        return []
    # Jinja autoescapes the quotes inside the <pre>; undo that first.
    text = html.unescape(m.group(1))
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# ── structure ────────────────────────────────────────────────────────────


# ── se ───────────────────────────────────────────────────────────────────

_CASTER_OPS: list[dict[str, Any]] = [
    {"op": "add_block", "name": "fork", "envelope": "box:w0.04d0.02h0.08"},
    {
        "op": "add_block",
        "name": "hub",
        "parent": "fork",
        "pose": "[0 0 -0.05] m",
        "envelope": "cyl:r0.008h0.03",
    },
]
_CAP_OPS: list[dict[str, Any]] = [
    {
        "op": "add_block",
        "name": "cap",
        "parent": "hub",
        "pose": "[0 0 -0.07] m",
        "envelope": "sphere:r0.005",
    }
]


@pytest.fixture
def se_client(store, runtime_with_store, tmp_path) -> TestClient:
    return TestClient(
        create_app(
            runtime=runtime_with_store,
            web_config=WebConfig(auth_required=False, corpus_dir=tmp_path),
        )
    )


def _seed_se(runtime_with_store, store, slug: str = "caster_scrub") -> int:
    handler = SeHandler(hub=runtime_with_store.hub)
    handler.put(id=slug, text=json.dumps({"ops": _CASTER_OPS}))
    handler.edit(id=slug, ops=_CAP_OPS)
    ref_id = _ref_id(store, "se", slug)
    assert [r.rev for r in history.list_revisions(store, ref_id)] == [1, 2]
    return ref_id


def _uid_by_name(store: Any, ref_id: int) -> dict[str, int]:
    with store.pool.connection() as conn:
        rows = conn.execute(
            "SELECT name, uid FROM se_blocks WHERE ref_id = %s AND retired_at IS NULL",
            (ref_id,),
        ).fetchall()
    return {str(r[0]): int(r[1]) for r in rows}


def _leaves(shapes: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """``{block name: leaf}`` for every solid leaf in a Shapes tree."""
    out: dict[str, dict[str, Any]] = {}

    def _walk(node: dict[str, Any]) -> None:
        if "parts" in node:
            for p in node["parts"]:
                _walk(p)
        elif node.get("type") == "shapes":
            out[node["name"]] = node

    _walk(shapes)
    return out


def test_se_scrubber_rev1_renders_the_snapshot_tree(
    se_client, runtime_with_store, store
) -> None:
    ref_id = _seed_se(runtime_with_store, store)
    rows_before = _revision_rows(store)

    page = se_client.get("/se/caster_scrub?rev=1")
    assert page.status_code == 200
    assert 'id="bt3d-readonly"' in page.text
    assert 'id="bt3d-readonly" hidden' not in page.text
    assert "revision 1 of 2" in page.text
    assert "2 blocks" in page.text  # the snapshot's count, not the live 3
    assert '<option value="cap"' not in page.text  # cap did not exist at 1
    assert 'id="bt3d-argue"' not in page.text  # read-only: no note form
    # The scene URL is tojson-embedded, so its "&" is the \u0026 escape.
    assert "/se/caster_scrub/scene3d.json?level=refined\\u0026rev=1" in page.text
    assert _panel_ops(page.text, "bt3d-revision-ops") == _CASTER_OPS

    scene = se_client.get("/se/caster_scrub/scene3d.json?rev=1")
    assert scene.status_code == 200
    body = scene.json()
    leaves = _leaves(body["shapes"])
    # ``fork`` has both its own envelope and a visible child (``hub``), so
    # its own shape is a CONTAINER leaf and its label (and, post
    # viewer-toggles fix, its path's own last segment) carries the
    # " (envelope)" suffix (blocktree_3d.build_shapes_node) — the group and
    # its own self-leaf would otherwise be two identically-named rows in
    # the vendored assembly tree. The changed_uids tinting below keys off
    # each leaf's explicit ``uid`` FIELD (blocktree_3d.tint_blocks), not
    # its path — the path is now name-derived and changes on a rename, so
    # it can no longer carry stable identity.
    assert set(leaves) == {"fork (envelope)", "hub"}
    # At the first save everything is new — both blocks are "changed".
    uids = _uid_by_name(store, ref_id)
    assert sorted(body["changed_uids"]) == sorted([uids["fork"], uids["hub"]])
    assert _revision_rows(store) == rows_before


def test_se_scrubber_rev2_changed_uids_are_the_added_block(
    se_client, runtime_with_store, store
) -> None:
    ref_id = _seed_se(runtime_with_store, store)
    uids = _uid_by_name(store, ref_id)

    body = se_client.get("/se/caster_scrub/scene3d.json?rev=2").json()
    assert body["changed_uids"] == [uids["cap"]]
    leaves = _leaves(body["shapes"])
    # ``cap`` makes ``hub`` a parent too, so BOTH interior blocks are now
    # container leaves carrying the " (envelope)" label suffix; ``cap`` is
    # the only genuine leaf. See the rev-1 test for why the suffix exists.
    assert set(leaves) == {"fork (envelope)", "hub (envelope)", "cap"}
    # Exactly the changed block is tinted.
    assert leaves["cap"]["color"] == CHANGED_COLOUR
    assert leaves["fork (envelope)"]["color"] != CHANGED_COLOUR
    assert leaves["hub (envelope)"]["color"] != CHANGED_COLOUR

    # The bare scene (no rev) is the live tree, untinted, as before.
    bare = se_client.get("/se/caster_scrub/scene3d.json").json()
    assert bare["changed_uids"] == []
    assert all(
        leaf["color"] != CHANGED_COLOUR for leaf in _leaves(bare["shapes"]).values()
    )

    page = se_client.get("/se/caster_scrub?rev=2").text
    # rev 2 IS current: editable. The badge stays in the DOM, hidden, so
    # the in-place scrubber (gr458084) can show it without a reload.
    assert 'id="bt3d-readonly" hidden' in page
    assert 'id="bt3d-argue"' in page
    assert "+1 block" in page and "cap" in page
    assert _panel_ops(page, "bt3d-revision-ops") == _CAP_OPS


def test_se_scrubber_flags_a_moved_block(se_client, runtime_with_store, store) -> None:
    ref_id = _seed_se(runtime_with_store, store)
    SeHandler(hub=runtime_with_store.hub).edit(
        id="caster_scrub",
        ops=[{"op": "set_pose", "block": "cap", "pose": "[0 0 -0.09] m"}],
    )
    uids = _uid_by_name(store, ref_id)
    body = se_client.get("/se/caster_scrub/scene3d.json?rev=3").json()
    assert body["changed_uids"] == [uids["cap"]]
    page = se_client.get("/se/caster_scrub?rev=3").text
    assert "1 changed" in page and "(pose)" in page


def test_se_rev_outside_range_is_404(se_client, runtime_with_store, store) -> None:
    _seed_se(runtime_with_store, store)
    assert se_client.get("/se/caster_scrub?rev=3").status_code == 404
    assert se_client.get("/se/caster_scrub?rev=0").status_code == 404
    assert se_client.get("/se/caster_scrub/scene3d.json?rev=3").status_code == 404
    assert se_client.get("/se/caster_scrub/revision.html?rev=3").status_code == 404
    assert se_client.get("/se/no_such_design/revision.html?rev=1").status_code == 404


# ── gr458084: the scrubber swaps in place; the panel body is a route ─────


def test_se_scrubber_is_not_a_form(se_client, runtime_with_store, store) -> None:
    """The range input and prev/next anchors go through the viewer's
    live-scene seam (``scrubTo`` in blocktree-3d.js), never a page load."""
    _seed_se(runtime_with_store, store)
    page = se_client.get("/se/caster_scrub?rev=1").text
    panel = re.search(
        r'<div id="bt3d-revision"(.*?)<div id="bt3d-pick-panel"', page, re.S
    )
    assert panel is not None
    body = panel.group(1)
    assert "this.form.submit()" not in body
    assert "<form" not in body
    assert 'data-rev="1" data-rev-current="2"' in body
    assert '<input type="range" name="rev"' in body
    assert 'data-rev="2" href="/se/caster_scrub?rev=2"' in body  # next
    # The module gets the panel, its partial's URL and the page-level
    # read-only state it toggles.
    assert 'revisionEl: document.getElementById("bt3d-revision")' in page
    assert 'revisionUrl: "/se/caster_scrub/revision.html"' in page
    assert 'readOnlyEl: document.getElementById("bt3d-readonly")' in page


def test_se_revision_fragment_is_the_panel_body(
    se_client, runtime_with_store, store
) -> None:
    _seed_se(runtime_with_store, store)
    rows_before = _revision_rows(store)

    r1 = se_client.get("/se/caster_scrub/revision.html?rev=1")
    assert r1.status_code == 200
    assert r1.headers["content-type"].startswith("text/html")
    body = r1.text
    assert "<html" not in body and "<form" not in body  # a fragment
    assert 'name="rev" min="1" max="2" step="1" value="1"' in body
    assert 'data-rev="2" href="/se/caster_scrub?rev=2"' in body
    assert "— read-only" in body
    assert "2 blocks" in body
    assert _panel_ops(body, "bt3d-revision-ops") == _CASTER_OPS

    r2 = se_client.get("/se/caster_scrub/revision.html?rev=2").text
    assert 'value="2"' in r2
    assert 'data-rev="1" href="/se/caster_scrub?rev=1"' in r2  # prev
    assert "— current" in r2 and "— read-only" not in r2
    assert "+1 block" in r2 and "cap" in r2
    assert _panel_ops(r2, "bt3d-revision-ops") == _CAP_OPS

    # The bare fragment is the current revision, as the bare page is.
    bare = se_client.get("/se/caster_scrub/revision.html").text
    assert _panel_ops(bare, "bt3d-revision-ops") == _CAP_OPS
    assert _revision_rows(store) == rows_before  # reads only


def test_se_without_record_still_renders(se_client, runtime_with_store, store) -> None:
    ref_id = _seed_se(runtime_with_store, store)
    _drop_record(store, ref_id)
    page = se_client.get("/se/caster_scrub")
    assert page.status_code == 200
    assert "current, no record" in page.text
    assert "no op record" in page.text
    assert 'min="1" max="1"' in page.text  # one position
    # And the scene at that one position is the live tree.
    body = se_client.get("/se/caster_scrub/scene3d.json?rev=1").json()
    assert set(_leaves(body["shapes"])) == {"fork (envelope)", "hub (envelope)", "cap"}
    assert body["changed_uids"] == []
