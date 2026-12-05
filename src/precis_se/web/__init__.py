"""The web pages of the ``se`` kind, as a ``precis.web`` plugin.

precis-mcp's web app (``precis_web.app.create_app``) loads the entry point
``se = "precis_se.web:register"`` and calls :func:`register` once, after its
own routers. Nothing in precis-mcp imports this package.

What is registered:

- the routers of :mod:`precis_se.web.routes.blocktree_view` (``/se``,
  ``/se/{slug}``, the 2D and 3D views, the design chat), ``se_print``
  (``/se/{slug}/print/...``), ``se_flow`` (``/se/{slug}/flow``) and
  ``se_package`` (``/se/{slug}/package/...``);
- the template directory ``templates/`` (the ``blocktree/*.html.j2`` pages);
- the static directory ``static/``, served at :data:`STATIC_URL`. The
  templates and scripts of this package name their own files under that
  prefix; files that precis-mcp ships (``viewport.js``, ``three-r184/``,
  ``three-cad-viewer/``, ``molecule-core.js``, ``molecule-host.js``,
  ``topology-cloud.js``) keep their ``/static/`` URL.
- the two pages that show one design (``/se/{slug}`` and its ``/2d``) as
  detail pages of the kind (``precis_web.eye_nav.register_detail_endpoint``),
  so that each carries the link to the eye page of its design.

The design chat (:mod:`precis_se.web.design_turn`) is this package's own
turn engine. precis-mcp keeps one for ``structure`` only.

Importing this module needs ``fastapi`` and ``precis_web`` (the ``web``
extra); the kind itself runs without them.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

log = logging.getLogger(__name__)

#: The name under which the static files are mounted (``/ext/<name>``).
STATIC_NAME = "se"

#: URL prefix of this package's static files. ``add_static_dir`` returns the
#: same string; templates and scripts carry it literally.
STATIC_URL = f"/ext/{STATIC_NAME}"

_HERE = Path(__file__).resolve().parent

#: Directory of this package's Jinja templates.
TEMPLATE_DIR = _HERE / "templates"

#: Directory of this package's static files.
STATIC_DIR = _HERE / "static"


def register(app: FastAPI) -> None:
    """Add the se pages to the precis web app (``precis.web`` entry point)."""
    from precis_se.web.routes import blocktree_view, se_flow, se_package, se_print
    from precis_web.eye_nav import register_detail_endpoint
    from precis_web.plugins import add_static_dir, add_template_dir

    add_template_dir(TEMPLATE_DIR)
    prefix = add_static_dir(app, STATIC_NAME, STATIC_DIR)
    if prefix != STATIC_URL:  # pragma: no cover - a changed host convention
        log.warning(
            "precis_se.web: static files are served at %s, the pages name %s",
            prefix,
            STATIC_URL,
        )
    app.include_router(blocktree_view.router)
    app.include_router(se_print.router)
    app.include_router(se_flow.router)
    app.include_router(se_package.router)
    # The two pages that show one design carry the link to its eye page.
    for page in (blocktree_view.se_detail, blocktree_view.se_detail_2d):
        register_detail_endpoint(f"{page.__module__}.{page.__qualname__}", "se")


__all__ = ["STATIC_DIR", "STATIC_NAME", "STATIC_URL", "TEMPLATE_DIR", "register"]
