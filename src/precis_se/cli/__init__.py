"""The ``precis`` subcommand this package adds: ``precis se``.

The ``precis.cli`` entry point resolves to :data:`COMMANDS`. A row names
its module as a string; precis imports that module only when the command
(or its ``--help``) is asked for, so importing this package costs nothing.
The ``help`` equals the ``help=`` the module passes to ``add_parser``
(``tests/test_se_export_documents.py`` compares them).
"""

from __future__ import annotations

from precis.cli.registry import Command

COMMANDS: tuple[Command, ...] = (
    Command("se", "precis_se.cli.se", "Commands on the se designs of a database."),
)

__all__ = ["COMMANDS"]
