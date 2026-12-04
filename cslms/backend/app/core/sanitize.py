"""Input neutralisation and safe export helpers (COM-04, REP-05, SEC-T05).

Rich text is stored as Markdown. On ingest we strip all HTML tags (nh3 with an
empty tag allow-list) and control characters, so stored content can never
carry markup, and clients render it as escaped Markdown (no innerHTML).
"""

from __future__ import annotations

import re

import nh3

_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: str) -> str:
    """Plain/Markdown text: remove HTML tags & control chars, keep newlines/tabs."""
    value = _CTRL.sub("", value)
    if "<" in value or "&" in value:
        # nh3 escapes text; undo entity escaping of plain characters so that
        # Markdown like `a < b` survives as text (renderers escape on output).
        value = nh3.clean(value, tags=set(), attributes={}, strip_comments=True)
        value = value.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
        # Second pass: if decoding re-formed a tag, strip again (defeats double-encoding tricks).
        if re.search(r"<[a-zA-Z!/?]", value):
            value = re.sub(r"<[a-zA-Z!/?][^>]*>?", "", value)
    return value.strip()


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: object) -> str:
    """REP-05: prefix formula-trigger characters with a single quote."""
    s = "" if value is None else str(value)
    return "'" + s if s.startswith(_FORMULA_PREFIXES) else s
