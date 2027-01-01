"""The one line that says why tonight is as it is. Everything else (each reason, the numbers, the studies) is there
when asked for.

Pure Python (no Home Assistant imports).

A change carries its cause in a few words: ("night", "woke a lot") is something about last night, ("is", "the bedroom
is cool") stands by itself; ("goal", ...), ("ai", ...) and ("how", ...) are only said when there is nothing of those."""
from __future__ import annotations

import re
from typing import Any

LINE = 140  # characters: a longer AI line isn't one line any more, and the plan's own is shown

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=\S)")
_MARK = re.compile(r"\s*\[\d+(?:\s*[,;–-]\s*\d+)*\]")


def upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def brief(text: str | None) -> str | None:
    """An AI's line, kept to its first sentence, without study numbers; None when there is none that short."""
    text = " ".join(_MARK.sub("", text or "").split())
    first = re.sub(r"\s+([.,;:!?])", r"\1", _SENTENCE.split(text)[0]) if text else ""
    return first if first and len(first) <= LINE else None


def lead(changes: list[dict[str, Any]]) -> str | None:
    """"You ran warm and woke a lot last night.", from tonight's changes: two causes at most. None when nothing has
    one (the card then says that nothing calls for a change)."""
    found: dict[str, list[str]] = {}
    for c in changes:
        kind, text = c.get("cause") or (None, None)
        if kind and text not in found.setdefault(kind, []):
            found[kind].append(text)
    night, stands = found.get("night", []), found.get("is", [])
    parts = [f"you {' and '.join(night[:2])} last night"] if night else []
    if len(night) < 2:
        parts += stands[:2 - len(parts)]
    parts = parts or next((found[kind][:1] for kind in ("goal", "ai", "how") if kind in found), [])
    return upper(" and ".join(parts)) + "." if parts else None
