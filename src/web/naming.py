"""Turn user-supplied names into safe file names."""

from __future__ import annotations

BAD_CHARS = '<>:"/\\|?*'
# Leaves room for " - Phase Cancelled Clean.wav" within the usual 255-byte limit.
MAX_BYTES = 200


def safe_filename(text: str) -> str:
    cleaned = "".join("_" if c in BAD_CHARS or not c.isprintable() else c for c in text)
    cleaned = cleaned.encode("utf-8", "ignore")[:MAX_BYTES].decode("utf-8", "ignore").strip()
    return cleaned if cleaned.strip(". ") else "untitled"


def safe_upload_name(text: str) -> str:
    """Like safe_filename, but keeps the extension when a long name is cut."""
    base = text.replace("\\", "/").rsplit("/", 1)[-1]
    stem, dot, ext = base.rpartition(".")
    if not dot or not stem or len(ext) > 8:
        return safe_filename(base)
    return f"{safe_filename(stem)}.{safe_filename(ext)}"
