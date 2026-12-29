from __future__ import annotations

import dataclasses
import types
import typing
from datetime import datetime
from enum import Enum
from typing import Any, TypeVar, get_args, get_origin, get_type_hints

T = TypeVar("T")


def to_primitive(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return {field.name: to_primitive(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): to_primitive(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_primitive(item) for item in value]
    return value


def _from_primitive(type_hint: Any, value: Any) -> Any:
    if value is None:
        return None
    origin = get_origin(type_hint)
    if origin in (typing.Union, types.UnionType):
        candidates = [item for item in get_args(type_hint) if item is not type(None)]
        for candidate in candidates:
            try:
                return _from_primitive(candidate, value)
            except (TypeError, ValueError):
                continue
        return value
    if origin is list:
        item_type = get_args(type_hint)[0] if get_args(type_hint) else Any
        return [_from_primitive(item_type, item) for item in value]
    if origin is dict:
        args = get_args(type_hint)
        value_type = args[1] if len(args) == 2 else Any
        return {key: _from_primitive(value_type, item) for key, item in value.items()}
    if isinstance(type_hint, type) and issubclass(type_hint, Enum):
        return type_hint(value)
    if isinstance(type_hint, type) and issubclass(type_hint, datetime):
        return datetime.fromisoformat(value) if isinstance(value, str) else value
    if dataclasses.is_dataclass(type_hint) and isinstance(value, dict):
        return dataclass_from_dict(type_hint, value)
    return value


def dataclass_from_dict(cls: type[T], data: dict[str, Any]) -> T:
    hints = get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    for field in dataclasses.fields(cls):
        if field.name in data:
            kwargs[field.name] = _from_primitive(hints.get(field.name, field.type), data[field.name])
    return cls(**kwargs)
