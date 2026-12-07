"""What precis-se needs from outside itself, named in one place.

precis-se keeps designs and works on them. Everything else it is given: a
place to keep the designs, the things of other kinds that a design points
at, the links between them, text to search, work to queue and models to
ask. This module names those needs as interfaces. The code reaches them through
:func:`host_of` and calls no store of its own accord
(``tests/test_se_host_routing.py`` holds it to that).

Two hosts are meant:

* **precis-mcp** (:mod:`precis_se.host_precis`). It fills the needs from its
  store, hub and model router. Designs default to rows of the ``se_*`` tables
  (:mod:`precis_se.persist`). The documents setting also fills references for se.
* **a host that keeps designs as documents**
  (:mod:`precis_se.design_documents`). Its design store is written against
  :class:`Documents`. The host supplies named, revisioned JSON and byte
  documents and assigns a thing to each design. After applying a unit the
  host describes its affected designs through
  :data:`precis_se.design_documents.NAMESPACE`. A need such a host does
  not fill answers :class:`NotSetUp`.

The needs, by the attribute of :class:`Host` that fills them:

==============  ===================  =========================================
``designs``     :class:`Designs`     the package's own designs: the record of
                                     each and its block tree
``documents``   :class:`Documents`   named documents and the things of se designs
``references``  :class:`References`  documents read by namespace path and revision
``history``     :class:`History`     revisions, checkpoints and branches
``states``      :class:`States`      block states, transitions and scenarios
``records``     :class:`Records`     things of any kind, by kind and slug or
                                     by id
``kinds``       :class:`Kinds`       things of other kinds, found by search
``structures``  :class:`Structures`  atomistic structures a block binds or
                                     the package generates
``cad``         :class:`Cad`         cad designs and the fields they refer to
``catalogue``   :class:`Catalogue`   components, materials, boards, reactions,
                                     taxa
``hexfold``     :class:`Hexfold`     catalogue rows keyed by environment
``links``       :class:`Links`       links between records, and their tags
``text``        :class:`Text`        search text, chunks and drafts
``chat``        :class:`Chat`        read and append a design's own chat
``jobs``        :class:`Jobs`        queue and record work, check job lanes
``models``      :class:`Models`      ask a language model or embed a query
==============  ===================  =========================================

A design, its history and its states share a unit of work. Use
:meth:`Designs.creation` for a new design and :meth:`Designs.mutation`
for an existing one. Pass the token as ``tx=`` and look up a new design's
number after the unit ends. A document host applies the staged documents
together. Job lane queries, chat ownership checks and appends, and structure
saves with metadata and tags use units opened by the host. Workspace import
plans its changes in memory, writes the host records through their needs,
and publishes the tree, scenario, workspace metadata and run in the design unit.
Put validates tags before the design unit and applies them afterwards. A workspace fork
records its origin in the design unit and adds the host link afterwards.

Most callers hold a store. The handler also has the hub, which it gives to
:func:`host_of` to search papers, queue a job or embed a query. With a store alone the
precis-mcp adapter can record a job and ask the model router. A :class:`Host`
passes through :func:`host_of` unchanged.

The web app (``precis_web``) and the handlers of other kinds are imported
where they are used. Where the package hands its handle to a function of
precis-mcp, that function needs a precis-mcp store.
``tests/test_se_host_routing.py`` counts every such place, and every place
that goes around the handle.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from mcp_dispatch_store import Document, DocumentStore

from precis.design.history import Revision
from precis.errors import Unsupported

if TYPE_CHECKING:
    from precis.design.history import Branch, Checkpoint
    from precis.design.scenarios import Scenario
    from precis.design.states import BlockState, Transition
    from precis_se.ops import SeTree

#: The token of a unit of work, a database connection or a held document design.
Tx = Any


class NotSetUp(Unsupported):
    """A need this host does not fill. The message names the need."""


SQL_UNDO_MESSAGE = (
    "undo needs designs kept as documents; restore_revision puts the tree back"
)


@dataclass(frozen=True)
class DocumentRevision(Revision):
    """A save's version of design.json, or None for a pre-port save."""

    state: str | None = None


class Record(Protocol):
    """A thing the host keeps: a design, or something of another kind."""

    id: int
    slug: str | None
    title: str | None
    meta: dict[str, Any] | None
    retired_at: Any


class Need(Protocol):
    """What every need answers besides its operations."""

    def fills(self, *operations: str) -> bool:
        """Whether this host can carry out every named operation of the
        need. Code that degrades without one asks first; code that cannot
        go on without it calls the operation and lets it raise."""
        ...


# ── the package's own designs ────────────────────────────────────────────


class References(Need, Protocol):
    """Documents of any namespace, read by reference: a path and a revision."""

    def read(self, path: str, revision: str | None = None) -> Document | None:
        """Read a full path such as ``se/<slug>/needs/<uid>.json`` or
        ``pcb/<slug>/profile.json``. Omit the revision for the current
        document. Return None for a missing document or an unavailable
        version. A namespace absent from this host or not kept as documents
        raises NotSetUp. References are read only."""
        ...


class Designs(Need, Protocol):
    """The designs: the record of each (slug, title, meta) and its block
    tree. :mod:`precis_se.persist` is one implementation (rows of the
    ``se_*`` tables), :mod:`precis_se.design_documents` another (named
    documents)."""

    def find(
        self, design: int | str, *, include_retired: bool = False, tx: Tx | None = None
    ) -> Record | None:
        """The record of a design by slug or id, or ``None``."""
        ...

    def newest(self, *, limit: int, offset: int = 0) -> list[Record]:
        """Live designs, newest first."""
        ...

    def create(
        self, *, slug: str, title: str, meta: dict[str, Any], tx: Tx | None = None
    ) -> Record:
        """A new design with no blocks."""
        ...

    def creation(
        self, *, slug: str, title: str, meta: dict[str, Any]
    ) -> AbstractContextManager[tuple[Tx, Record]]:
        """Make and hold a new design. Pass the token as ``tx=`` and the
        record's ``id`` to designs, history and states. The design and all
        writes with the token commit together. An exception leaves nothing.
        Use the record's id only inside the unit. Afterwards, ``find(slug)``
        gives the design with its number."""
        ...

    def reference(self, ref_id: int, *, tx: Tx | None = None) -> dict[str, str | None]:
        """The design's path and revision (None on SQL), as held when given
        a design token. Raises NotFound
        when the id names no design with a slug."""
        ...

    def stamp_meta(
        self, ref_id: int, updates: dict[str, Any], *, tx: Tx | None = None
    ) -> None:
        """Set top-level keys of a design's meta; the others stay."""
        ...

    def mutation(self, ref_id: int) -> AbstractContextManager[Tx]:
        """A unit of work that holds the design against other writers. Load
        the tree after entering, save it with the yielded token."""
        ...

    def load(self, ref_id: int, *, tx: Tx | None = None) -> SeTree:
        """The live block tree of a design, wired to the other needs."""
        ...

    def restore(self, ref_id: int, state: str, *, tx: Tx) -> None:
        """Stage a held version of design.json in the design's mutation.
        Published needs follow the restored tree. States keep their current contents."""
        ...

    def save(
        self,
        *,
        ref_id: int,
        tree: SeTree,
        card_text: str,
        index_op_frames: bool = True,
        tx: Tx | None = None,
    ) -> None:
        """Store the whole tree. Every block of ``tree`` comes out with the
        uid it was saved under. The op trace is kept in the design; with
        ``index_op_frames`` the records the new frames bound also point back
        to them. A workspace import passes False: it writes those records
        itself, with the other host writes, before the design.
        ``fills("publish_needs")`` says whether the save also publishes the
        blocks’ own envelopes and ports as revisioned need documents."""
        ...

    def uses(self, kind: str, slug: str, *, tx: Tx | None = None) -> list[int]:
        """Ids of live designs binding the record by block or, for a structure,
        by port, in ascending order."""
        ...

    def set_ray_digests(
        self,
        ref_id: int,
        *,
        block: str,
        ray: str,
        digests: list[dict[str, Any]],
        tx: Tx,
    ) -> None:
        """Replace one live ray's digests within the design mutation."""
        ...

    def keep_run(
        self,
        ref_id: int,
        *,
        workspace: str,
        manifest: str,
        trace: dict[str, Any] | None,
        truncated: bool = False,
        run_job: int | None = None,
        tx: Tx | None = None,
    ) -> None:
        """Keep the manifest and optional trace of one workspace import."""
        ...

    def retire(self, ref_id: int) -> tuple[int, list[str], dict[str, str]]:
        """Retire a design and the structures only it binds. Returns the
        number of blocks retired, the slugs of the structures retired with
        it, and for each structure that was kept the reason."""
        ...

    def provenance(
        self, *, ref_id: int | None = None, margin_only: bool = False
    ) -> list[dict[str, Any]]:
        """The stored provenance claims, of one design or of all."""
        ...

    def header(
        self, ref_id: int, *, tx: Tx | None = None
    ) -> tuple[str | None, dict[str, Any]] | None:
        """``(title, meta)`` of a design as stored now, or ``None``. Inside
        a unit of work it sees what that unit wrote."""
        ...

    def set_header(
        self, ref_id: int, *, title: str, meta: dict[str, Any], tx: Tx | None = None
    ) -> None:
        """Replace the title and the whole meta of a design."""
        ...

    def merge_meta(
        self, ref_id: int, patch: dict[str, Any], *, tx: Tx | None = None
    ) -> None:
        """Set top-level keys of a design's meta in the unit of work that
        saves its tree; the other keys stay."""
        ...

    def slug_of(self, ref_id: int) -> str | None:
        """The slug of a design by id, live or retired."""
        ...

    def block_uids(self, ref_id: int) -> dict[str, int]:
        """``{block name: uid}`` of the stored blocks of a design."""
        ...

    def overview(self, *, limit: int) -> list[dict[str, Any]]:
        """The newest live designs for a list: ``ref_id``, ``slug``,
        ``title``, ``n_blocks`` and ``updated_at`` of each."""
        ...

    def completion_snapshot(self, ref_id: int, *, tx: Tx | None = None) -> Any:
        """Capture a live design's blocks and bindings, or return ``None``
        when there is no such live design. The SQL store includes bound
        structures' completion state in the same statement. The document
        store reads one design revision and marks structure bindings dangling."""
        ...


class History(Need, Protocol):
    """The revisions, checkpoints and branches of a design."""

    def current_revision(self, ref_id: int, *, tx: Tx | None = None) -> int:
        """The design's current envelope revision, or zero before its first tightening."""
        ...

    def mint_envelope_revision(
        self,
        ref_id: int,
        *,
        reason: str | None = None,
        block_uid: int | None = None,
        set_by: str | None = None,
        tx: Tx | None = None,
    ) -> int:
        """Record a tightening and return the new envelope revision."""
        ...

    def revision_log(
        self, ref_id: int, *, tx: Tx | None = None
    ) -> list[dict[str, Any]]:
        """Every envelope tightening of the design, oldest first."""
        ...

    def checkpoint(
        self,
        ref_id: int,
        *,
        label: str,
        headline: dict[str, Any] | None = None,
        reason: str | None = None,
        set_by: str | None = None,
        tx: Tx | None = None,
    ) -> Checkpoint:
        """Label the stored tree, replacing any checkpoint under that label."""
        ...

    def load_checkpoint(
        self, ref_id: int, label: str, *, tx: Tx | None = None
    ) -> Checkpoint | None:
        """The checkpoint with this label, including its payload, or None."""
        ...

    def list_checkpoints(
        self, ref_id: int, *, tx: Tx | None = None
    ) -> list[Checkpoint]:
        """The design's checkpoints without their payloads, newest first."""
        ...

    def record_save(
        self,
        ref_id: int,
        *,
        ops: list[dict[str, Any]],
        turn: str | None = None,
        tx: Tx,
    ) -> int:
        """Record the save in this unit of work and return its revision number."""
        ...

    def list_revisions(self, ref_id: int, *, tx: Tx | None = None) -> list[Revision]:
        """The design's recorded revisions, oldest first."""
        ...

    def revision(
        self, ref_id: int, rev: int, *, tx: Tx | None = None
    ) -> Revision | None:
        """The recorded revision with this number, or None."""
        ...

    def record_branch(
        self,
        ref_id: int,
        *,
        reason: str,
        parent_ref_id: int | None = None,
        parent_branch_id: int | None = None,
        headline: dict[str, Any] | None = None,
        envelope_revision: int | None = None,
        set_by: str | None = None,
        tx: Tx | None = None,
    ) -> Branch:
        """Record the design as a branch and return its branch record."""
        ...

    def copy_core_rows(
        self, src_ref_id: int, dst_ref_id: int, *, tx: Tx | None = None
    ) -> dict[str, int]:
        """Copy the core design rows to a branch and return the count for each table."""
        ...

    def get_branch(self, ref_id: int, *, tx: Tx | None = None) -> Branch | None:
        """The design's branch record, or None."""
        ...

    def list_branches(
        self, *, parent_ref_id: int | None = None, tx: Tx | None = None
    ) -> list[Branch]:
        """Branches, optionally of one parent, newest first."""
        ...


class States(Need, Protocol):
    """The states and transitions of a design's blocks, and its scenario."""

    def set_states(
        self,
        ref_id: int,
        block_uid: int,
        states: Iterable[BlockState],
        *,
        tx: Tx | None = None,
    ) -> None:
        """Replace a block's declared states."""
        ...

    def set_state_pose(
        self,
        ref_id: int,
        block_uid: int,
        state_name: str,
        pose: Mapping[str, Any] | None,
        *,
        tx: Tx | None = None,
    ) -> None:
        """Store or clear the derived pose of one declared state."""
        ...

    def states_for(
        self, ref_id: int, block_uid: int, *, tx: Tx | None = None
    ) -> list[BlockState]:
        """The declared states of one block."""
        ...

    def design_states(
        self, ref_id: int, *, tx: Tx | None = None
    ) -> dict[int, list[BlockState]]:
        """The design's declared states, grouped by block uid."""
        ...

    def state_carrying_uids(self, ref_id: int, *, tx: Tx | None = None) -> set[int]:
        """The uids of blocks that declare more than one state."""
        ...

    def set_transitions(
        self,
        ref_id: int,
        block_uid: int,
        transitions: Iterable[Transition],
        *,
        tx: Tx | None = None,
    ) -> None:
        """Replace a block's transitions between declared states."""
        ...

    def transitions_for(
        self, ref_id: int, block_uid: int, *, tx: Tx | None = None
    ) -> list[Transition]:
        """One block's transitions in stable order."""
        ...

    def set_current_state(
        self,
        ref_id: int,
        block_uid: int,
        state_name: str,
        *,
        set_by: str | None = None,
        tx: Tx | None = None,
    ) -> None:
        """Set a block's current state to one of its declared states."""
        ...

    def current_state(
        self, ref_id: int, block_uid: int, *, tx: Tx | None = None
    ) -> str | None:
        """The block's current state in this design, or None."""
        ...

    def get_scenario(
        self, scenario_id: str, *, tx: Tx | None = None
    ) -> Scenario | None:
        """The scenario with this id and its service environment, or None."""
        ...

    def list_scenarios(self, *, tx: Tx | None = None) -> list[Scenario]:
        """All scenarios, presets first, then by id."""
        ...

    def set_design_scenario(
        self,
        ref_id: int,
        scenario_id: str,
        *,
        set_by: str | None = None,
        tx: Tx | None = None,
    ) -> None:
        """Set the scenario that governs the design."""
        ...

    def design_scenario(self, ref_id: int, *, tx: Tx | None = None) -> Scenario | None:
        """The scenario governing the design, or None."""
        ...


# ── things of any kind ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Item:
    """A thing of another kind the host found: its handle, title and the text its search read."""

    handle: str
    title: str
    text: str


class Kinds(Need, Protocol):
    """Things of other kinds, found through the host's search."""

    def find(
        self, *, types: Sequence[str], q: str | None = None, n: int = 50
    ) -> list[Item]:
        """Up to ``n`` things of the kinds ``types`` matching ``q``, best first."""
        ...


class Records(Need, Protocol):
    """Things the host keeps, of any kind: looked up by kind and slug or id,
    and kept up by id."""

    def get(
        self,
        kind: str,
        id: int | str,
        *,
        include_retired: bool = False,
        tx: Tx | None = None,
    ) -> Record | None: ...

    def by_ids(self, ids: Iterable[int]) -> dict[int, Record]: ...

    def newest(self, kind: str, *, limit: int, offset: int = 0) -> list[Record]: ...

    def create(
        self,
        kind: str,
        *,
        slug: str | None,
        title: str,
        meta: dict[str, Any],
        parent_id: int | None = None,
        tx: Tx | None = None,
    ) -> Record: ...

    def stamp_meta(
        self, ref_id: int, updates: dict[str, Any], *, tx: Tx | None = None
    ) -> None:
        """Set top-level keys of the meta; the others stay."""
        ...

    def patch_meta(
        self, ref_id: int, patch: dict[str, Any], *, tx: Tx | None = None
    ) -> Record:
        """Merge ``patch`` into the meta and return the record."""
        ...

    def retire(self, ref_id: int, *, tx: Tx | None = None) -> None: ...

    def restore(self, ref_id: int, *, tx: Tx | None = None) -> bool: ...

    def resolve_handle(self, handle: str) -> Any:
        """What a handle of the host names (``me5``: the kind in two
        letters and the id), or ``None`` when it names nothing."""
        ...

    def kind_of(self, ref_id: int) -> str | None:
        """The kind of the record with this id, live or retired."""
        ...


class Structures(Need, Protocol):
    """Atomistic structures: what a block binds, and what the atomic mode
    generates, relaxes and joins."""

    def load(self, ref_id: int, *, version: int | None = None) -> tuple[Any, Any]:
        """The scene of a structure and its handles."""
        ...

    def save(
        self,
        *,
        tags: list[str] | None = None,
        finish: Callable[[Any], dict[str, Any]] | None = None,
        **fields: Any,
    ) -> tuple[Any, bool]:
        """Save a structure and tag it in one unit of the host. ``finish``, when given, is called
        inside that unit with the stored structure's positions snapshot and returns keys to set on
        the structure's meta in the same unit."""
        ...

    def version(self, ref_id: int) -> int: ...

    def record_run(self, ref_id: int, **run: Any) -> Any:
        """Record one relax run on a structure."""
        ...

    def positions_snapshot(self, ref_id: int, *, tx: Tx | None = None) -> Any: ...

    def delete(self, ref_id: int) -> int: ...

    def pi_data(self, ref_id: int, pi_key: str) -> dict[str, Any] | None:
        """The stored π perception of a structure for the scene with this
        key (rings, conjugated systems, membership), or ``None``."""
        ...


class Cad(Need, Protocol):
    """Cad designs: the parts a block binds and the parts the package
    generates (enclosure, flat pack, mould, print)."""

    def load(self, ref_id: int) -> tuple[Any, Any]:
        """The scene spec of a cad design and its handles."""
        ...

    def save(
        self, *, slug: str, title: str, spec: Any, card_text: str, tx: Tx | None = None
    ) -> tuple[Any, bool, int]: ...

    def delete(self, ref_id: int) -> int: ...

    def put_field(
        self, ref_id: int, field: Any, *, provenance: dict[str, Any] | None = None
    ) -> str:
        """Store a sampled field with a cad design; returns its address."""
        ...

    def field_loader(self) -> Callable[..., Any]:
        """What resolves a ``field:<sha>`` envelope to its samples."""
        ...


class Catalogue(Need, Protocol):
    """What a design looks up and does not own: component values, material
    properties, boards, reaction precedents, taxa."""

    def component_values(self, ref_id: int) -> dict[str, Any]: ...

    def component_value(self, ref_id: int, spec_id: str) -> Any: ...

    def component_spec(self, spec_id: str) -> Any: ...

    def material_values(self, ref_id: int) -> list[dict[str, Any]]: ...

    def material_property(self, prop_id: str) -> dict[str, Any] | None: ...

    def board(self, ref_id: int) -> dict[str, Any]:
        """A pcb design as loaded: its instances and what else it holds."""
        ...

    def board_features(self, ref_id: int) -> list[Any]: ...

    def reaction_precedents(self, reaction_class: str) -> tuple[int, int]: ...

    def taxon_start_nodes_reached(self, ref_id: int) -> list[int]: ...

    def design_tree_finding(self, node_id: str) -> int | None:
        """The id of the live finding that holds this node of the design
        tree, or ``None`` when none was imported."""
        ...


class Hexfold(Need, Protocol):
    """The hexfold catalogue, shared by every design."""

    def get(
        self, key_hash: str, *, tx: Tx | None = None
    ) -> tuple[str, dict[str, Any]] | None:
        """The zone and row stored under this environment hash."""
        ...

    def put(
        self, rows: list[dict[str, Any]], *, force: bool = False, tx: Tx | None = None
    ) -> None:
        """Keep the rows in one unit. The first row for a key wins unless forced.

        Each row gives key_hash, zone, key, row, source and hexfold_version.
        """
        ...

    def rows(
        self,
        *,
        zone: str | None = None,
        source: str | None = None,
        without_source: str | None = None,
        tx: Tx | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        """Matching (zone, row) pairs in key hash order."""
        ...


class Links(Need, Protocol):
    """Links between records, and the tags on a record."""

    def of(
        self, ref_id: int, *, direction: str = "both", relation: Any = None
    ) -> list[Any]: ...

    def add(self, *, tx: Tx | None = None, **link: Any) -> Any:
        """Add a link (``src_ref_id``, ``dst_ref_id``, ``relation`` and
        what else the host takes: ``meta``, ``set_by``)."""
        ...

    def remove(self, *, src_ref_id: int, dst_ref_id: int, relation: Any) -> int: ...

    def neighbourhood(self, kind: str, ref_id: int) -> Any: ...

    def tags(self, ref_id: int) -> list[Any]: ...

    def check_tags(
        self, kind: str, *, tags: list[str] | None, untags: list[str] | None
    ) -> None:
        """Check both lists before writing. A refused tag raises BadInput."""
        ...

    def apply_tags(
        self,
        kind: str,
        ref_id: int,
        *,
        tags: list[str] | None,
        untags: list[str] | None,
    ) -> tuple[int, int]:
        """Apply the requested tag changes and return counts added and removed."""
        ...

    def add_tag(
        self, ref_id: int, tag: Any, *, set_by: str, tx: Tx | None = None
    ) -> None: ...

    def targets(
        self,
        ref_id: int,
        relation: str,
        *,
        for_update: bool = False,
        tx: Tx | None = None,
    ) -> list[int]:
        """The ids the record links to by ``relation``, ascending. With
        ``for_update`` the links are held against other writers until the
        unit of work ends."""
        ...


class Text(Need, Protocol):
    """Text the host keeps with a record: what search finds, the turns of a
    transcript, the files of a workspace, drafts."""

    def search(self, **query: Any) -> list[Any]: ...

    def bump_salience(self, chunk_ids: list[int]) -> None: ...

    def chunks_of(self, ref_id: int, *, tx: Tx | None = None) -> list[Any]: ...

    def insert_chunks(
        self, ref_id: int, chunks: list[Any], *, tx: Tx | None = None, **how: Any
    ) -> Any: ...

    def create_draft(self, **draft: Any) -> tuple[Any, Any]: ...

    def add_draft_chunks(self, **chunk: Any) -> Any: ...

    def texts_of(self, ref_id: int, chunk_kind: str) -> list[str]:
        """The texts of a record's chunks of one kind, the last first."""
        ...

    def next_ord(self, ref_id: int, *, tx: Tx | None = None) -> int:
        """The position after the last chunk of a record (0 when it has
        none)."""
        ...

    def workspace_folders(
        self, workspace: str, *, include_retired: bool = False, tx: Tx | None = None
    ) -> list[tuple[int, dict[str, Any] | None]]:
        """``(id, meta)`` of folders named for this workspace in meta or by slug.
        Live folders come first when retired folders are included."""
        ...

    def workspace_files(
        self, folder_id: int, *, tx: Tx | None = None
    ) -> list[tuple[int, str | None]]:
        """``(id, path in the workspace)`` of the live files of a folder."""
        ...


@dataclass(frozen=True)
class Turn:
    """One stored chat turn in transcript order."""

    handle: str
    ord: int
    text: str
    meta: dict[str, Any]


def conv_slug(slug: str, *, kind: str | None = None) -> str:
    """The design's transcript ref slug — one ``conv`` per design."""
    return f"design-chat-{slug}"


class Chat(Need, Protocol):
    """The chat belonging to a design."""

    def append_turn(
        self,
        design: str,
        *,
        kind: str,
        owner: int | None,
        turn: str,
        role: str,
        text: str,
        meta: dict[str, Any],
    ) -> str:
        """Append one turn to the chat of the design ``design`` of kind ``kind`` and give its handle.
        The host checks that the chat belongs to that design (``owner``, when given, is the design's
        number as the caller read it) and refuses with BadInput when it does not; the check and the
        append are one unit of the host."""
        ...

    def turns(self, design: str, *, kind: str | None) -> list[Turn]:
        """The turns of the design's chat, oldest first, after the same ownership check; [] when the
        design has no chat or the chat is not the design's. A kind of None reads every
        ordinal of the se design's owned conversation, including generic messages."""
        ...

    def owns(self, design: str, *, kind: str) -> bool:
        """Whether the design has a chat that is its own (the check ``append_turn`` makes).
        False when no conversation exists. A conflicting conversation raises BadInput."""
        ...


# ── jobs and models ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class Queued:
    """The text to show and the job id if known. Reuse defaults to false
    when the host does not report an idempotency match."""

    body: str
    ref_id: int | None
    reused: bool


@dataclass(frozen=True)
class Answer:
    """A model's reply, its parsed data and any error reported by the host."""

    text: str
    data: Any
    error: str | None


class Jobs(Need, Protocol):
    """Work the host queues or records."""

    def slice_budget_s(self, executor: str) -> float | None:
        """Seconds a job of this executor may run before it yields its lane; None when slicing is off."""
        ...

    def lane_has_waiters(
        self, *, executor: str, node: str | None, exclude: int | None
    ) -> bool:
        """Whether another job waits for this executor's lane on ``node``; ``exclude`` is the id of
        the running job as the host handed it to the job."""
        ...

    def queue(
        self,
        *,
        job_type: str,
        executor: str,
        parent_id: int,
        params: dict[str, Any],
        idem_key: str,
    ) -> Queued:
        """Queue one job under the record ``parent_id``. A second request
        with the same ``idem_key`` queues nothing. The answer has a
        ``body`` to show to the caller."""
        ...

    def record(
        self,
        *,
        job_type: str,
        executor: str,
        title: str,
        status: str,
        tx: Tx | None = None,
    ) -> Any:
        """Keep the record of work that was done elsewhere and is not to
        be run."""
        ...


class Models(Need, Protocol):
    """Language models and query embeddings."""

    def ask(
        self,
        *,
        tier: str,
        source: str,
        prompt: str,
        ref_id: int | None = None,
        **options: Any,
    ) -> Answer:
        """One question to a language model. ``tier`` says how strong a
        model it takes; ``source`` says what asks, and the spend is booked
        on it and on the record ``ref_id``. The answer has ``text``,
        ``data`` and ``error``."""
        ...

    def embed(self, text: str) -> list[float] | None:
        """The search vector, or ``None`` when no embedder is available."""
        ...


# ── the host ─────────────────────────────────────────────────────────────


class _Unfilled:
    """A need the host does not fill: every operation raises
    :class:`NotSetUp`, and :meth:`fills` answers no."""

    __slots__ = ("_need",)

    def __init__(self, need: str) -> None:
        self._need = need

    def fills(self, *operations: str) -> bool:
        return False

    def __getattr__(self, operation: str) -> Any:
        raise NotSetUp(
            f"this host keeps no {self._need}: {self._need}.{operation} is not set up"
        )


class Host:
    """What the package is given. A host sets the needs it fills; the
    others answer :class:`NotSetUp`."""

    __slots__ = ()

    designs: Designs = _Unfilled("designs")  # type: ignore[assignment]
    references: References = _Unfilled("references")  # type: ignore[assignment]
    history: History = _Unfilled("history")  # type: ignore[assignment]
    states: States = _Unfilled("states")  # type: ignore[assignment]
    records: Records = _Unfilled("records")  # type: ignore[assignment]
    kinds: Kinds = _Unfilled("kinds")  # type: ignore[assignment]
    structures: Structures = _Unfilled("structures")  # type: ignore[assignment]
    cad: Cad = _Unfilled("cad")  # type: ignore[assignment]
    catalogue: Catalogue = _Unfilled("catalogue")  # type: ignore[assignment]
    hexfold: Hexfold = _Unfilled("hexfold")  # type: ignore[assignment]
    links: Links = _Unfilled("links")  # type: ignore[assignment]
    text: Text = _Unfilled("text")  # type: ignore[assignment]
    chat: Chat = _Unfilled("chat")  # type: ignore[assignment]
    jobs: Jobs = _Unfilled("jobs")  # type: ignore[assignment]
    models: Models = _Unfilled("models")  # type: ignore[assignment]

    def documents(self) -> Documents:
        """The documents of the namespace `se`. The host builds the store with the actor who
        acts; se passes no transaction."""
        raise NotSetUp("this host keeps no documents")


@dataclass(frozen=True)
class Described:
    """The title, searchable text and small facts for listing a design.
    Its identity stays the same for its lifetime and the host keeps it on the thing.
    """

    title: str
    text: str
    data: Mapping[str, Any]
    identity: str | None = None


@runtime_checkable
class Namespace(Protocol):
    """How the host maintains its things from this namespace's documents."""

    name: str

    def design_of(self, name: str) -> str | None:
        """The slug of the design owning this document, if any."""
        ...

    def describe(
        self, slug: str, read: Callable[[str], Document | None]
    ) -> Described | None:
        """Called once per touched design after a unit of changes. Read gives the
        document as the unit left it, or None for an absent document. A None
        description retires a missing or retired design's thing, keeping its
        number, tags and links."""
        ...


@runtime_checkable
class Found(Protocol):
    """A live design matched by the host's search."""

    slug: str
    title: str
    score: float


@runtime_checkable
class Things(Protocol):
    """The things the host keeps for designs in this namespace."""

    def thing(self, slug: str) -> int | None:
        """The current live or retired holder's number, or None for an unused
        slug. A design taking a retired thing's slug gets a new number unless
        it supplies the identity kept on that thing."""
        ...

    def slug_of(self, number: int) -> str | None:
        """The slug this thing holds. None if another design took it or the
        number is no thing of this namespace."""
        ...

    def search(self, query: str, *, limit: int) -> list[Found]:
        """Up to limit live things of the namespace matching the query, best first."""
        ...


@runtime_checkable
class Documents(DocumentStore, Things, Protocol):
    """The documents of the namespace `se` and the things of its designs."""


#: precis-mcp's hub class and the adapter, imported at the first call.
_precis: tuple[type, Callable[..., Host]] | None = None


def host_of(handle: Any) -> Host:
    """The host behind ``handle``: the handle itself when it is a
    :class:`Host`, otherwise precis-mcp's store wrapped as one. A hub of
    precis-mcp gives the host of its store, with the hub beside it where
    that store is precis-mcp's own."""
    if isinstance(handle, Host):
        return handle
    global _precis
    if _precis is None:
        from precis.dispatch import Hub
        from precis_se.host_precis import PrecisHost

        _precis = Hub, PrecisHost
    hub_type, wrap = _precis
    if isinstance(handle, hub_type):
        # A hub over a host that is not precis-mcp's store: that host
        # answers, and what only a hub can do it does not fill.
        if isinstance(handle.store, Host):
            return handle.store
        return wrap(handle.store, hub=handle)
    return wrap(handle)
