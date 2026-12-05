"""Load every entry point of the installed precis-se, then ask precis-mcp's
own registries for what the package registers.

    <environment>/bin/python -P scripts/check_entry_points.py

`scripts/ci entry-points` runs it in the environment that `scripts/ci
install` made. precis-mcp logs a warning and goes on when an entry point of
a plugin fails to load, so a broken one shows on a server only as a kind, a
job type or a wrapper that is missing. Here it fails.

The script itself imports nothing of precis before the entry points load.
A job module that was imported before `precis.workers.registry` used to
leave precis-mcp without the job types `hexfold_relax` and
`se_pocket_realize`. This order is the one that showed it, so the check also
holds precis-mcp to its fix.

Prints one line per check and exits 1 when any fails.
"""

from __future__ import annotations

from importlib.metadata import EntryPoint, distribution
from pathlib import Path

DIST = "precis-se"


def main() -> int:
    import precis_se

    where = Path(precis_se.__file__).resolve()
    if "site-packages" not in where.parts:
        print(f"FAIL precis_se was imported from {where}, not from an installed wheel")
        return 1

    points = sorted(distribution(DIST).entry_points, key=lambda e: (e.group, e.name))
    if not points:
        print(f"FAIL the installed {DIST} declares no entry points")
        return 1

    problems: list[str] = []
    loaded: dict[tuple[str, str], object] = {}
    for point in points:
        try:
            loaded[point.group, point.name] = point.load()
        except Exception as exc:  # every entry point is reported, then it fails
            problems.append(f"{point.group}: {point.name} = {point.value}: {exc!r}")
            continue
        print(f"ok   {point.group}: {point.name} = {point.value}")

    def of(group: str) -> list[EntryPoint]:
        return [p for p in points if p.group == group and (group, p.name) in loaded]

    from precis.mcpd.kinds import plugin_kinds
    from precis.protocol import Handler
    from precis.workers.job_types import get_job_type

    for point in of("precis.handlers"):
        cls = loaded[point.group, point.name]
        kind = getattr(getattr(cls, "spec", None), "kind", None)
        if not (isinstance(cls, type) and issubclass(cls, Handler)):
            problems.append(f"{point.value} is not a precis handler class")
        elif kind != point.name:
            problems.append(
                f"{point.value} serves the kind {kind!r}, not {point.name!r}"
            )
        else:
            print(f"ok   the handler serves the kind {kind}")

    for point in of("precis.job_types"):
        spec = get_job_type(point.name)
        if spec is None or spec.name != point.name:
            problems.append(f"precis-mcp does not register the job type {point.name}")
        else:
            print(f"ok   precis-mcp registers the job type {point.name}")

    for point in of("precis.mcpd_kinds"):
        if plugin_kinds().get(point.name) is not loaded[point.group, point.name]:
            problems.append(f"precis-mcp does not list the wrapper {point.name}")
        else:
            print(f"ok   precis-mcp lists the call-form wrapper {point.name}")

    for point in of("precis.skill_evals"):
        from precis.plugin_data import SKILL_EVALS_GROUP, plugin_data_dirs

        dirs = plugin_data_dirs(SKILL_EVALS_GROUP)
        cases = sorted(
            path.name
            for each in dirs
            if where.parent in each.resolve().parents
            for path in each.glob("*.yaml")
        )
        if not cases:
            problems.append(f"precis-mcp finds no eval cases through {point.value}")
        else:
            print(f"ok   precis-mcp finds the eval cases: {', '.join(cases)}")

    for problem in problems:
        print(f"FAIL {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
