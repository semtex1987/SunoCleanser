"""Server configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _int(name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(f"{name} must be a whole number, got {raw!r}") from None
    if value < minimum:
        raise SystemExit(f"{name} must be at least {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class Config:
    data_dir: Path
    host: str = "127.0.0.1"
    port: int = 8080
    password: str = ""
    max_upload_mb: int = 500
    workers: int = 1
    retention_days: int = 0  # 0 = keep results until they are deleted
    upload_ttl_hours: int = 24

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            data_dir=Path(os.environ.get("SUNOCLEANSER_DATA") or PROJECT_ROOT / "out" / "web").expanduser(),
            host=os.environ.get("SUNOCLEANSER_HOST") or "127.0.0.1",
            port=_int("SUNOCLEANSER_PORT", 8080, 1),
            password=os.environ.get("SUNOCLEANSER_PASSWORD", ""),
            max_upload_mb=_int("SUNOCLEANSER_MAX_UPLOAD_MB", 500, 1),
            workers=_int("SUNOCLEANSER_WORKERS", 1, 1),
            retention_days=_int("SUNOCLEANSER_RETENTION_DAYS", 0, 0),
        )
