"""Load local API credentials without overriding deployment secrets."""

import os
from pathlib import Path


def load_local_keys():
    path = Path(__file__).resolve().parent.parent / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() in {"BOLNA_API_KEY", "GEMINI_API_KEY"}:
            os.environ.setdefault(name.strip(), value.strip())
