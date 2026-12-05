"""The validator of the completion contract that the se completion tests use.

Copied from precis-mcp ``tests/test_structure_completion_contract_fixtures.py``
(commit 018eb3def), which tests the contract itself and stays there.
"""

from __future__ import annotations

import types
from typing import (
    Any,
    Literal,
    Union,
    get_args,
    get_origin,
    get_type_hints,
    is_typeddict,
)


def validate(value: Any, annotation: Any) -> None:
    """Strict keys/types, independent of semantic trust or classifier behavior."""
    origin, args = get_origin(annotation), get_args(annotation)
    if annotation is Any or annotation is object:
        return
    if is_typeddict(annotation):
        assert type(value) is dict
        fields = get_type_hints(annotation)
        assert set(value) == set(fields), (set(value), set(fields))
        for key, field in fields.items():
            validate(value[key], field)
    elif origin in (Union, types.UnionType):
        for choice in args:
            try:
                validate(value, choice)
                return
            except AssertionError:
                pass
        raise AssertionError((value, annotation))
    elif origin is Literal:
        assert any(type(value) is type(item) and value == item for item in args)
    elif origin is list:
        assert type(value) is list
        for item in value:
            validate(item, args[0])
    elif origin is tuple:
        # Wire arrays decode as lists; exact arity and elements still apply.
        assert type(value) in (list, tuple) and len(value) == len(args)
        for item, field in zip(value, args, strict=True):
            validate(item, field)
    elif origin is dict:
        assert type(value) is dict
        for key, item in value.items():
            validate(key, args[0])
            validate(item, args[1])
    else:
        assert type(value) is annotation, (value, annotation)
