"""Small shared helpers for optional OpenAI integrations."""

from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv() -> None:
    """Load the nearest local .env without adding a dotenv dependency."""

    candidates = [Path.cwd() / ".env"]
    candidates.extend(parent / ".env" for parent in Path.cwd().parents)
    env_file = next((path for path in candidates if path.is_file()), None)
    if env_file is None:
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
