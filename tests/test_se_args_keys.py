"""Unknown ``args=`` keys are rejected on the se verbs (gr475332).

A handler whose verb method declares ``args: dict`` receives the whole
extras dict instead of flattened kwargs, so dispatch vets the keys against
``ARGS_KEYS[verb]``. This is the se part of precis-mcp's
``tests/test_dispatch_args_keys.py``, which runs the same checks over every
kind it discovers: the junk-key refusal, every declared key accepted, the
verb bodies reading only declared keys, and the two se tables that must
agree with the dispatch of ``get``.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
from collections.abc import Callable
from importlib.metadata import distribution
from typing import Any

import pytest

from precis.protocol import Handler
from precis.runtime import PrecisRuntime


def _handler_class(runtime: PrecisRuntime, kind: str) -> type[Handler]:
    return type(runtime.hub.handlers[kind])


def _call(runtime: PrecisRuntime, kind: str, verb: str, extras: dict) -> str:
    return runtime.dispatch(verb, {"kind": kind, "__extras__": extras})


def _load_kind_classes() -> dict[str, type[Handler]]:
    """The handler classes of this package, found the way precis finds
    them: through the ``precis.handlers`` entry points of the distribution."""
    out: dict[str, type[Handler]] = {}
    for ep in distribution("precis-se").entry_points:
        if ep.group != "precis.handlers":
            continue
        cls = ep.load()
        if inspect.isclass(cls) and issubclass(cls, Handler):
            out[cls.spec.kind] = cls
    return out


_KIND_CLASS = _load_kind_classes()


# Share discovery across the declaration check and parametrized tests so
# every passthrough verb receives coverage as soon as it is added.
PASSTHROUGH = sorted(
    (kind, verb)
    for kind, cls in _KIND_CLASS.items()
    for verb in ("get", "put", "edit", "search", "delete")
    if (fn := cls.__dict__.get(verb)) is not None
    and "args" in inspect.signature(fn).parameters
)


@pytest.mark.parametrize(("kind", "verb"), PASSTHROUGH)
def test_junk_args_key_rejected_naming_accepted_keys(
    runtime_with_store: PrecisRuntime, kind: str, verb: str
) -> None:
    assert runtime_with_store.hub.handler_for(kind) is not None
    out = _call(runtime_with_store, kind, verb, {"zz_bogus_key": 1})
    assert "[error:BadInput]" in out, out
    assert f"not accepted by {kind}.{verb}" in out, out
    assert "zz_bogus_key" in out
    cls = _handler_class(runtime_with_store, kind)
    for key in cls.ARGS_KEYS[verb]:
        assert key in out, f"accepted key {key!r} missing from error: {out}"


def _declared_cases() -> list[tuple[str, str, str]]:
    # Static import-time view of the declarations (no runtime needed).
    cases: list[tuple[str, str, str]] = []
    for kind, verb in PASSTHROUGH:
        cls = _KIND_CLASS[kind]
        cases.extend((kind, verb, k) for k in sorted(cls.ARGS_KEYS.get(verb, ())))
    return cases


@pytest.mark.parametrize(("kind", "verb", "key"), _declared_cases())
def test_declared_args_key_not_rejected(
    runtime_with_store: PrecisRuntime, kind: str, verb: str, key: str
) -> None:
    # A kind that is not loaded answers Unsupported, which would pass
    # vacuously.
    assert runtime_with_store.hub.handler_for(kind) is not None
    out = _call(runtime_with_store, kind, verb, {key: 1})
    assert f"not accepted by {kind}.{verb}" not in out, out


def test_every_args_passthrough_verb_declares_its_keys() -> None:
    """A new ``args: dict`` verb without ``ARGS_KEYS`` fails here, loudly."""
    for kind, verb in PASSTHROUGH:
        cls = _KIND_CLASS[kind]
        assert verb in cls.ARGS_KEYS, (
            f"{cls.__name__}.{verb} declares args but ARGS_KEYS lacks it"
        )


def test_plugin_handlers_are_discovered() -> None:
    """Guard: the entry-point scan must actually see the plugin kinds, or
    the declaration check above passes vacuously for them."""
    assert set(_KIND_CLASS) == {"se"}
    assert {verb for _, verb in PASSTHROUGH} >= {"get", "put", "edit"}


def test_se_get_keys_are_union_of_view_args() -> None:
    from precis_se.handler import SeHandler
    from precis_se.tree_views import _GLOBAL_ARGS, _VIEW_ARGS

    # Every view's own inputs plus the display knobs every view accepts
    # (``prefunits``) — the same two sets ``_vet_view_args`` unions.
    union: set[str] = set().union(*_VIEW_ARGS.values()) | set(_GLOBAL_ARGS)
    assert SeHandler.ARGS_KEYS["get"] == union


def _se_dispatched_views() -> set[str]:
    """The view names ``SeHandler.get`` actually dispatches, read off the
    AST — every ``v == '…'`` / ``v in (…)`` / ``completion_view`` compare
    in ``_get_impl`` (``get`` is a display-preference shell that forwards
    to it). Static, so a new dispatch branch that forgets the tables
    fails the agreement test below instead of silently dropping its args
    (gr514467)."""
    from precis_se.handler import SeHandler

    node = _fn_node(SeHandler._get_impl)
    assert node is not None
    out: set[str] = set()
    for child in ast.walk(node):
        if not (
            isinstance(child, ast.Compare)
            and isinstance(child.left, ast.Name)
            and child.left.id in ("v", "completion_view")
        ):
            continue
        for op, comp in zip(child.ops, child.comparators, strict=True):
            if (
                isinstance(op, ast.Eq)
                and isinstance(comp, ast.Constant)
                and isinstance(comp.value, str)
            ):
                out.add(comp.value)
            elif isinstance(op, ast.In) and isinstance(comp, ast.Tuple | ast.List):
                out.update(
                    e.value
                    for e in comp.elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)
                )
    return out


def test_se_view_tables_agree_with_dispatch() -> None:
    """gr514467 (+ merged gr514468): the three places that describe the
    ``get(kind='se')`` view vocabulary — the dispatch itself,
    :data:`_VIEW_ARGS` (the args-vetting table) and
    ``SeHandler.spec.views`` (the advertised list) — had drifted:
    ``view='order'`` was dispatched but unlisted, so its ``args`` were
    silently dropped, and ~8 dispatched views were missing from
    ``spec.views``. ``_VIEWS_ALL`` (the unknown-view hint's roster) is
    held to the same set."""
    from precis_se.handler import SeHandler
    from precis_se.tree_views import _VIEW_ARGS, _VIEWS_ALL

    dispatched = _se_dispatched_views()
    assert dispatched == set(_VIEW_ARGS)
    advertised = dispatched - {""}
    assert advertised == set(SeHandler.spec.views)
    assert advertised == set(_VIEWS_ALL)


def test_args_keys_derive_from_args_spec() -> None:
    """Every ``ARGS_KEYS`` is built from the class's ``ARGS`` specs; none is
    a hand-written frozenset that can drift from them."""
    for kind, cls in _KIND_CLASS.items():
        if "ARGS" in cls.__dict__:
            assert {v: s.keys for v, s in cls.ARGS.items()} == cls.ARGS_KEYS, kind
        else:
            assert "ARGS_KEYS" not in cls.__dict__, f"{kind}: ARGS_KEYS without ARGS"


def _is_args_expr(node: ast.AST, names: set[str]) -> bool:
    """Whether ``node`` evaluates to the args dict or an ``x or {}`` fallback
    on it — ``(args or {}).get('k')`` reads the same vocabulary
    (gr531204)."""
    if isinstance(node, ast.Name):
        return node.id in names
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return any(_is_args_expr(v, names) for v in node.values)
    return False


def _args_names(fn: ast.AST, name: str) -> set[str]:
    """``name`` plus locals bound to it or to ``name or {}`` —
    ``a = args or {}`` then ``'k' in a`` is a read all the same."""
    names = {name}
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and _is_args_expr(node.value, names):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
        elif (
            isinstance(node, ast.AnnAssign)
            and node.value is not None
            and _is_args_expr(node.value, names)
            and isinstance(node.target, ast.Name)
        ):
            names.add(node.target.id)
    return names


def _literal_args_reads(fn: ast.AST, name: str = "args") -> set[str]:
    """String literals a function body reads from its ``name`` parameter."""
    names = _args_names(fn, name)
    out: set[str] = set()
    for node in ast.walk(fn):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("get", "pop")
            and _is_args_expr(node.func.value, names)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            out.add(node.args[0].value)
        elif (
            isinstance(node, ast.Subscript)
            and _is_args_expr(node.value, names)
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            out.add(node.slice.value)
        elif (
            isinstance(node, ast.Compare)
            and isinstance(node.left, ast.Constant)
            and isinstance(node.left.value, str)
            and any(isinstance(op, ast.In | ast.NotIn) for op in node.ops)
            and any(_is_args_expr(c, names) for c in node.comparators)
        ):
            out.add(node.left.value)
    return out


def _fn_node(fn: Callable[..., Any]) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(inspect.unwrap(fn))))
    except (OSError, TypeError):
        return None
    node = tree.body[0]
    return node if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else None


def _reads_following_helpers(
    cls: type[Handler], fn: Callable[..., Any], name: str, seen: set[object]
) -> set[str]:
    """Literal keys read from ``name`` in ``fn`` and in every ``self.m(...)``
    / module-level helper it hands the whole dict to (``op='order'`` lives in
    ``_op_order(ref, args)``, not in ``put`` itself)."""
    node = _fn_node(fn)
    if node is None or (fn, name) in seen:
        return set()
    seen.add((fn, name))
    out = _literal_args_reads(node, name)
    module = inspect.getmodule(fn)
    for call in ast.walk(node):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        callee: object = None
        offset = 0
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id in ("self", "cls")
        ):
            callee = inspect.getattr_static(cls, func.attr, None)
            offset = 0 if isinstance(callee, staticmethod) else 1
            callee = getattr(callee, "__func__", callee)
        elif isinstance(func, ast.Name) and module is not None:
            callee = getattr(module, func.id, None)
        if not inspect.isfunction(callee):
            continue
        params = list(inspect.signature(callee).parameters)
        passed: list[str] = []
        names = _args_names(node, name)
        for i, a in enumerate(call.args):
            if _is_args_expr(a, names) and i + offset < len(params):
                passed.append(params[i + offset])
        passed += [
            kw.arg for kw in call.keywords if kw.arg and _is_args_expr(kw.value, names)
        ]
        for p in passed:
            out |= _reads_following_helpers(cls, callee, p, seen)
    return out


@pytest.mark.parametrize(("kind", "verb"), PASSTHROUGH)
def test_verb_body_reads_only_declared_keys(kind: str, verb: str) -> None:
    """A literal ``args.get('k')`` / ``args['k']`` / ``'k' in args`` in the
    verb body, or in a helper the verb passes the whole dict to, must be a
    declared key (the static half of ``ArgsView``)."""
    cls = _KIND_CLASS[kind]
    reads = _reads_following_helpers(cls, cls.__dict__[verb], "args", set())
    undeclared = reads - cls.ARGS_KEYS[verb]
    assert not undeclared, f"{kind}.{verb} reads undeclared args keys {undeclared}"


# ── gr568808: cross-kind knobs are verb params, spelled once ───────
#
# ``queries=``/``answers=`` (fused broad-retrieval legs) and ``batch=``
# (memory's labelled multi-search) are top-level ``search`` params on
# every kind: nested ``args={'queries': …}`` hoists to the same call,
# both spellings is a BadInput, and a kind that can't apply the knob
# refuses ``not on <kind> yet`` instead of dropping it or demanding a
# per-kind respelling.


# ── gr676945: the advertised id range bound applies on every ────────────
# numeric-ref kind. The list footer teaches
# ``args={'id_min': N, 'id_max': M}`` on all of them; the args= key gate
# used to check only the resolved override's own signature, so the keys
# NumericRefHandler.search declares (and the override forwards through its
# ``**_kw``) were refused with "keys ['id_min'] not accepted".
