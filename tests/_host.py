"""Files of precis-mcp and of hexfold that the tests here read.

Three kinds, found differently:

* What precis-mcp ships in its wheel (skills, static files and templates of
  the web app) is found through the installed package and is always there.
* The examples of hexfold (``*.hx``) are in its wheel, under
  ``hexfold/examples``: :func:`hexfold_example`.
* What lives only in precis-mcp's source tree (``examples/``, a few scripts)
  is there when precis-mcp is installed from a checkout, which is how
  ``scripts/test`` installs it. :func:`host_path` skips the calling test, or
  the whole module when called at import, when precis-mcp came from a wheel.
"""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

import pytest

import precis
import precis_se

_PRECIS_DIR = Path(precis.__file__).resolve().parent

#: The built-in skills of precis-mcp (``precis.data/skills``).
HOST_SKILLS_DIR = _PRECIS_DIR / "data" / "skills"

#: This package's directory, wherever it is installed.
SE_DIR = Path(precis_se.__file__).resolve().parent

#: This package's skills (the ``precis.skills`` entry point).
SE_SKILLS_DIR = SE_DIR / "skills"

#: This package's static files and templates of the web pages.
SE_STATIC_DIR = SE_DIR / "web" / "static"
SE_TEMPLATES_DIR = SE_DIR / "web" / "templates"


def _web_dir() -> Path:
    import precis_web

    return Path(precis_web.__file__).resolve().parent


def host_static_dir() -> Path:
    """The static files precis-mcp's web app ships (``viewport.js``,
    ``molecule-core.js``, ...)."""
    return _web_dir() / "static"


def host_templates_dir() -> Path:
    return _web_dir() / "templates"


def _host_root() -> Path | None:
    root = _PRECIS_DIR.parents[1]
    if (root / "pyproject.toml").is_file() and (root / "src" / "precis").is_dir():
        return root
    return None


#: The precis-mcp source checkout, or ``None`` when it is installed from a
#: wheel.
HOST_ROOT = _host_root()


def host_path(*parts: str) -> Path:
    """A path under the precis-mcp source checkout.

    Skips (the test, or the module when called at import time) when there is
    no checkout or the path is not in it: the file is precis-mcp's, and a
    test here cannot bring its own copy without the two drifting apart."""
    if HOST_ROOT is None:
        pytest.skip(
            "needs a file of the precis-mcp source tree ("
            + "/".join(parts)
            + "); precis-mcp is installed from a wheel",
            allow_module_level=True,
        )
    path = HOST_ROOT.joinpath(*parts)
    if not path.exists():
        pytest.skip(
            f"the precis-mcp checkout has no {'/'.join(parts)}",
            allow_module_level=True,
        )
    return path


def hexfold_example(name: str) -> Path:
    """An example of hexfold (``pillar.hx``), from the installed package.

    The hexfold distribution carries them from 0.3.6 on. A ``hexfold`` that
    is imported from a precis-mcp checkout of the 9.0 releases has none
    beside its modules: the file is then taken from that checkout, where it
    is the same text."""
    path = Path(str(files("hexfold"))) / "examples" / name
    if path.is_file():
        return path
    return host_path("hexfold", "examples", name)
