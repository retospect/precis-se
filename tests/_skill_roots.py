"""Skill corpus roots for test sweeps: precis-mcp's built-ins plus this
package's own skills.

By directory on purpose (not ``importlib.metadata``): a sweep that silently
misses a moved skill is worse than one that fails loudly.

precis-mcp's ``tests/_skill_roots.py`` is the model; there the plugin roots
are read from its own ``pyproject.toml``.
"""

from __future__ import annotations

from pathlib import Path

from tests._host import HOST_SKILLS_DIR, SE_SKILLS_DIR

BUILTIN_SKILLS_DIR = HOST_SKILLS_DIR


def plugin_skill_dirs() -> list[Path]:
    """The skill directories of plugin packages: this package's."""
    assert SE_SKILLS_DIR.is_dir(), f"{SE_SKILLS_DIR} missing"
    return [SE_SKILLS_DIR]


def skill_roots() -> list[Path]:
    return [BUILTIN_SKILLS_DIR, *plugin_skill_dirs()]


def skill_files(*, recursive: bool = True) -> list[Path]:
    """Every skill ``*.md`` under every root, sorted (``__*`` names excluded)."""
    found: list[Path] = []
    for root in skill_roots():
        it = root.rglob("*.md") if recursive else root.glob("*.md")
        found.extend(p for p in it if not p.name.startswith("__"))
    return sorted(found)


def skill_key(path: Path) -> str:
    """Path relative to its own root, no suffix (``personas/x``, ``precis-get-help``)."""
    for root in skill_roots():
        if path.is_relative_to(root):
            return path.relative_to(root).with_suffix("").as_posix()
    raise ValueError(f"{path} is under no skill root")


def skill_path(slug: str) -> Path:
    """The ``<slug>.md`` file in whichever root holds it (built-in first)."""
    for root in skill_roots():
        p = root / f"{slug}.md"
        if p.exists():
            return p
    return BUILTIN_SKILLS_DIR / f"{slug}.md"  # nonexistent: callers assert on it
