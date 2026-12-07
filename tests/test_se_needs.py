"""The needs module stays light, and the code reads its settings there."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from precis_se import needs

_HEAVY = (
    "numpy",
    "shapely",
    "scipy",
    "httpx",
    "psycopg",
    "hexfold",
    "precis",
    "mcp_dispatch",
    "mcp_dispatch_store",
)
_SRC = Path(needs.__file__).resolve().parent


def test_declaring_the_needs_loads_nothing_heavy():
    # A fresh interpreter: what importing the module loads, and nothing else.
    probe = (
        "import sys, precis_se.needs\n"
        "loaded = sorted(m for m in sys.modules if m.split('.')[0] in "
        f"{_HEAVY!r} or (m.startswith('precis_se.') and m != 'precis_se.needs'))\n"
        "print(','.join(loaded))"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == ""


def test_the_needs_name_what_the_kind_reads():
    assert needs.documents.namespace == "se"
    assert {
        s.variable
        for s in (
            needs.designs_store,
            needs.relax_checkpoints,
            needs.node,
            needs.propose_atomic_model,
            needs.scratch_database,
        )
    } == {
        "PRECIS_SE_DESIGNS",
        "PRECIS_RELAX_CKPT_DIR",
        "PRECIS_NODE",
        "PRECIS_SE_PROPOSE_ATOMIC_MODEL",
        "PRECIS_DATABASE_URL",
    }
    # A database address carries credentials: never written anywhere.
    assert isinstance(needs.scratch_database, needs.Secret)


def test_a_setting_reads_its_variable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("PRECIS_RELAX_CKPT_DIR", raising=False)
    assert needs.relax_checkpoints.value() is None
    monkeypatch.setenv("PRECIS_RELAX_CKPT_DIR", "  ")
    assert needs.relax_checkpoints.value() is None
    monkeypatch.setenv("PRECIS_RELAX_CKPT_DIR", "/scratch/relax")
    assert needs.relax_checkpoints.value() == "/scratch/relax"


def test_no_module_reads_the_environment_but_the_needs():
    # Every setting the package reads is declared in precis_se.needs; the
    # rest of the package asks it there instead of reading os.environ.
    readers = []
    for path in sorted(_SRC.rglob("*.py")):
        if path.name == "needs.py" and path.parent == _SRC:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr in ("environ", "getenv")
                and isinstance(node.value, ast.Name)
                and node.value.id == "os"
            ):
                readers.append(f"{path.relative_to(_SRC)}:{node.lineno}")
    assert readers == []
