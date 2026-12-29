# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

"""What this server uses of pydantic-settings: values from the environment."""

from __future__ import annotations

import os
import typing
from typing import Any

from pydantic import MISSING, Checked


class BaseSettings:
    model_config: typing.ClassVar[dict[str, Any]] = {}

    def __init__(self) -> None:
        prefix = self.model_config.get("env_prefix", "")
        for name, kind in typing.get_type_hints(type(self)).items():
            if name == "model_config":
                continue
            given = os.environ.get(f"{prefix}{name}".upper(), MISSING)
            rule = Checked(getattr(type(self), name, MISSING))
            setattr(self, name, rule.check(name, kind, given, text=True))
