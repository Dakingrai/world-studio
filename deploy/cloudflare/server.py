"""Production ASGI entrypoint for running World Studio inside Cloudflare Containers."""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn

from world_studio.api.app import create_app


def main() -> None:
    db_path = Path(os.environ.get("WORLD_STUDIO_DB_PATH", "/data/world_studio.sqlite"))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    port = int(os.environ.get("PORT", "8080"))
    app = create_app(db_path)
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
