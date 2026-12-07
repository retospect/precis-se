"""What the se kind needs from where it runs, declared in one light place.

The shape is the one the mcp-dispatch store proposal gives for a
package's needs (its section 7): a small module the package names, whose
objects are the handles the code uses, so each fact has one source.
mcp-dispatch's mechanism for needs is specified and not built; until it
is, the three kinds of need are defined here, each reading what it reads
today (the document store from the host, a setting or a secret from the
environment). When the mechanism lands, these classes give way to it and
the names below stay.

The module imports the standard library only: declaring the needs must
not load numpy, hexfold, precis-mcp or the rest of this package
(``tests/test_se_needs.py`` holds it to that).

What se asks of its host besides documents (records, links, jobs, models
and the rest) is named in :mod:`precis_se.host`, not here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Documents:
    """The kind's document store, handed in by the host
    (:meth:`precis_se.host.Host.documents`)."""

    namespace: str


@dataclass(frozen=True)
class Setting:
    """A value the person who runs the server sets. ``variable`` is where
    it is read from today."""

    name: str
    variable: str
    help: str

    def value(self) -> str | None:
        text = os.environ.get(self.variable, "").strip()
        return text or None


@dataclass(frozen=True)
class Secret(Setting):
    """A setting that is never written to a document or a log line."""


#: The designs, their history, states and traces, and the hexfold catalogue.
documents = Documents("se")

#: Where se keeps its designs under precis-mcp until the host hands it
#: documents everywhere: ``sql`` (the default) or ``documents``.
designs_store = Setting(
    "designs-store",
    "PRECIS_SE_DESIGNS",
    "where se keeps its designs under precis-mcp: sql (the default) or documents",
)

#: The node-local directory of the hexfold relax job's checkpoints.
relax_checkpoints = Setting(
    "relax-checkpoints",
    "PRECIS_RELAX_CKPT_DIR",
    "the directory for hexfold relax checkpoints on this node "
    "(default ~/.cache/precis/hexfold-relax)",
)

#: The name of this compute node, as the job queue knows it.
node = Setting(
    "node",
    "PRECIS_NODE",
    "the name of this compute node (default: the host name)",
)

#: The model the atomic proposal job asks, in place of the router's choice.
propose_atomic_model = Setting(
    "propose-atomic-model",
    "PRECIS_SE_PROPOSE_ATOMIC_MODEL",
    "the model for the se_propose_atomic job (default: the router's frontier tier)",
)

#: The database the developer command ``scratch-import`` writes to.
scratch_database = Secret(
    "scratch-database",
    "PRECIS_DATABASE_URL",
    "the database scratch-import writes to (scripts/dev sets it)",
)

__all__ = [
    "Documents",
    "Secret",
    "Setting",
    "designs_store",
    "documents",
    "node",
    "propose_atomic_model",
    "relax_checkpoints",
    "scratch_database",
]
