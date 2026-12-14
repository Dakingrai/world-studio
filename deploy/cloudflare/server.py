"""Production ASGI entrypoint for running World Studio inside Cloudflare Containers.

Provides internal container-only `/_internal/db` endpoints used exclusively by the
Cloudflare Worker Durable Object to hydrate SQLite from R2 on container startup and
persist consistent SQLite backups back to R2 after writes or before sleep.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response

from world_studio.api.app import create_app

DB_PATH = Path(os.environ.get("WORLD_STUDIO_DB_PATH", "/data/world_studio.sqlite"))


def _build_reloadable_asgi(db_path: Path) -> Any:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    app_ref: list[FastAPI] = [create_app(db_path)]

    internal = FastAPI(title="World Studio Container Internal Sync")

    @internal.get("/_internal/db")
    def export_sqlite_snapshot() -> Response:
        if not db_path.exists():
            return Response(status_code=404)
        tmp_fd, tmp_name = tempfile.mkstemp(suffix=".sqlite", dir=str(db_path.parent))
        os.close(tmp_fd)
        tmp_path = Path(tmp_name)
        try:
            with sqlite3.connect(str(db_path)) as src, sqlite3.connect(str(tmp_path)) as dst:
                src.backup(dst)
            data = tmp_path.read_bytes()
            return Response(content=data, media_type="application/octet-stream")
        finally:
            tmp_path.unlink(missing_ok=True)

    @internal.put("/_internal/db")
    async def restore_sqlite_snapshot(request: Request) -> Response:
        body = await request.body()
        if not body:
            return Response(status_code=400, content=b"empty body")
        tmp_path = db_path.with_suffix(".sqlite.restore")
        tmp_path.write_bytes(body)
        # Remove any stale WAL/SHM sidecars before swapping in the restored snapshot
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(db_path) + suffix)
            sidecar.unlink(missing_ok=True)
        os.replace(tmp_path, db_path)
        app_ref[0] = create_app(db_path)
        return Response(status_code=200, content=b"ok")

    async def asgi(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http" and str(scope.get("path", "")).startswith("/_internal/"):
            await internal(scope, receive, send)
            return
        await app_ref[0](scope, receive, send)

    return asgi


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    asgi_app = _build_reloadable_asgi(DB_PATH)
    uvicorn.run(asgi_app, host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
