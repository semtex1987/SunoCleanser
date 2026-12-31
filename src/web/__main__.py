from __future__ import annotations

import os
import tempfile

import uvicorn

from src.web.app import create_app
from src.web.config import Config


def main() -> None:
    config = Config.from_env()
    try:
        config.data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=config.data_dir):
            pass
    except OSError as exc:
        who = f" by user {os.getuid()}" if hasattr(os, "getuid") else ""
        raise SystemExit(f"Data folder {config.data_dir} is not writable{who}: {exc.strerror}") from None
    uvicorn.run(
        create_app(config),
        host=config.host,
        port=config.port,
        access_log=False,
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
