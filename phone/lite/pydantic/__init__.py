# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""What this server uses of pydantic: bodies with typed fields, and limits."""

from __future__ import annotations

import types
import typing
from pathlib import Path
from typing import Any

MISSING: Any = type("Missing", (), {"__repr__": lambda self: "MISSING"})()


class Invalid(ValueError):
    def __init__(self, name: str, why: str) -> None:
        super().__init__(f"{name}: {why}")
        self.name, self.why = name, why

    def as_dict(self) -> dict:
        return {"loc": [self.name], "msg": self.why}


ValidationError = Invalid


def convert(name: str, kind: Any, value: Any, text: bool = False) -> Any:
    """[value] as [kind], or [Invalid]. [text]: it came in the address or
    the environment, where everything is text."""
    if kind is Any:
        return value
    origin, args = typing.get_origin(kind), typing.get_args(kind)
    if origin in (typing.Union, types.UnionType):
        if value is None and type(None) in args:
            return None
        for one in args:
            if one is not type(None):
                try:
                    return convert(name, one, value, text)
                except Invalid:
                    pass
        raise Invalid(name, "wrong kind of value")
    if origin is list:
        if not isinstance(value, list):
            raise Invalid(name, "not a list")
        return [convert(name, args[0], v) for v in value]
    if origin is dict:
        if not isinstance(value, dict):
            raise Invalid(name, "not an object")
        return {convert(name, args[0], k): convert(name, args[1], v) for k, v in value.items()}
    if kind is Path and isinstance(value, (str, Path)):
        return Path(value)
    if kind in (int, float) and not isinstance(value, bool):
        if isinstance(value, str) or isinstance(value, (int, float)):
            try:
                number = kind(value)
                if kind is float or isinstance(value, str) or number == value:
                    return number
            except (ValueError, OverflowError):
                pass
        raise Invalid(name, "not a number")
    if kind is bool and text and str(value).lower() in ("true", "1", "false", "0"):
        return str(value).lower() in ("true", "1")
    if isinstance(kind, type) and isinstance(value, kind):
        return value
    raise Invalid(name, "wrong kind of value")


class Checked:
    """A default, and the limits of a value."""

    def __init__(self, default: Any = MISSING, *, ge=None, le=None,
                 min_length=None, max_length=None) -> None:
        self.default = default
        self.ge, self.le = ge, le
        self.min_length, self.max_length = min_length, max_length

    def check(self, name: str, kind: Any, value: Any, text: bool = False) -> Any:
        if value is MISSING:
            if self.default is MISSING:
                raise Invalid(name, "missing")
            default = self.default
            return default.copy() if isinstance(default, (list, dict)) else default
        value = convert(name, kind, value, text)
        if self.ge is not None and value < self.ge:
            raise Invalid(name, f"under {self.ge}")
        if self.le is not None and value > self.le:
            raise Invalid(name, f"over {self.le}")
        if self.min_length is not None and len(value) < self.min_length:
            raise Invalid(name, "too short")
        if self.max_length is not None and len(value) > self.max_length:
            raise Invalid(name, "too long")
        return value


def Field(default: Any = MISSING, **limits: Any) -> Any:
    return Checked(default, **limits)


class BaseModel:
    def __init__(self, **given: Any) -> None:
        for name, kind in typing.get_type_hints(type(self)).items():
            rule = getattr(type(self), name, MISSING)
            if not isinstance(rule, Checked):
                rule = Checked(rule)
            setattr(self, name, rule.check(name, kind, given.get(name, MISSING)))

    def model_dump(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in typing.get_type_hints(type(self))}
