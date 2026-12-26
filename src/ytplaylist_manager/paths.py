"""Where the app keeps its local files (config.yaml, client_secret.json, token.json)."""

from __future__ import annotations

import os
from pathlib import Path

DATA_DIR_ENV = "YTPLAYLIST_DATA_DIR"


def data_dir() -> Path:
    """Directory holding config.yaml, client_secret.json and token.json.

    Defaults to the project root. Set ``YTPLAYLIST_DATA_DIR`` to use another
    directory, for example a mounted volume in Docker.
    """
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[2]
