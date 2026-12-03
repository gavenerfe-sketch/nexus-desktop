from __future__ import annotations

from collections import deque

MAX_CONTEXT_CHUNKS = 36

recent_class_chunks: deque[tuple[str, str]] = deque(maxlen=MAX_CONTEXT_CHUNKS)


def get_recent_class_context() -> str:
    """Return recent teacher transcript for answering a question about class."""
    chunks = list(recent_class_chunks)
    if not chunks:
        return "No recent class audio has been transcribed yet."
    return "\n".join(f"[{timestamp}] {text}" for timestamp, text in chunks)
