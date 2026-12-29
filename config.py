# Copyright (C) 2026 Emmanuell87
# SPDX-License-Identifier: GPL-3.0-only

import tempfile
from pathlib import Path
from pydantic_settings import BaseSettings

_PROJECT_ROOT = Path(__file__).parent


class Settings(BaseSettings):
    host: str = "0.0.0.0"
    # An unusual port, so no other program (Unreal and many dev tools take
    # 8000) is ever in its way. The app uses the same one.
    port: int = 43817
    cookies_file: Path = _PROJECT_ROOT / "cookies.txt"
    # Songs played by streaming, kept to start again at once (a cache:
    # anything in it can go).
    stream_cache_dir: Path = Path(tempfile.gettempdir()) / "burbeat_stream"
    stream_cache_max_mb: int = 1024
    # Asked of every request, if there's one (see shared/gate.py).
    own_key: str = ""
    # The shared library and the paired devices (kept: not a cache).
    data_dir: Path = _PROJECT_ROOT / "data"

    model_config = {"env_prefix": "BURBEAT_"}


settings = Settings()
