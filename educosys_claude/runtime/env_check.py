from __future__ import annotations

import os
import re

_PLACEHOLDER = re.compile(
    r"your[-_]?key|sk-your|example|changeme|xxx+|placeholder",
    re.IGNORECASE,
)


def require_openai_api_key() -> str:
    key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Copy .env.example to .env in capstone_project "
            "and paste your key from https://platform.openai.com/account/api-keys"
        )
    if _PLACEHOLDER.search(key) or len(key) < 20:
        raise RuntimeError(
            "OPENAI_API_KEY still looks like a placeholder in .env — replace it with a real key "
            "(starts with sk-proj- or sk-…)"
        )
    return key