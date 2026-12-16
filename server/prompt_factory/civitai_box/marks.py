"""How the box tells the Forge WHY a picture failed.

The Forge gets one line of text from a box. A mark in that line says what must
happen with the job. Both sides read the meaning from here.

    stop     no Buzz left, bad key, no connection: the box must take no more jobs
    blurred  CivitAI made the picture but hides it: make it on this PC
    refused  CivitAI cannot or will not make this job: make it on this PC
    retry    bad luck (too slow, lost): try again
"""
from __future__ import annotations

import re

KINDS = ("stop", "blurred", "refused", "retry")
_RE = re.compile(r"\[civitai:(\w+)\] (.*?) \[/civitai\]", re.S)


def mark(kind: str, text: str) -> str:
    assert kind in KINDS, kind
    return f"[civitai:{kind}] {' '.join(str(text).split())[:300]} [/civitai]"


def read(text: str) -> tuple[str, str]:
    """(kind, plain sentence). An error without a mark counts as "retry"."""
    m = _RE.search(str(text or ""))
    if m and m.group(1) in KINDS:
        return m.group(1), m.group(2).strip()
    return "retry", str(text or "").strip()[:300]
