"""SQLite connection management with WAL mode, strict foreign keys, and query_only read guards."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path


class Database:
    """Local SQLite database handle enforcing separate read-only and transactional write paths.

    Maintains a pooled write connection (protected by a re-entrant lock) so WAL files are not
    repeatedly checkpointed/closed on every single command transaction.
    """

    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._write_conn: sqlite3.Connection | None = None

    @property
    def path(self) -> Path:
        return self._path

    def _configure_base(self, conn: sqlite3.Connection) -> None:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        with self._write_lock:
            if self._write_conn is not None:
                self._write_conn.close()
                self._write_conn = None

    def __del__(self) -> None:
        with suppress(Exception):
            self.close()

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        """Open a strictly read-only SQLite connection (PRAGMA query_only = ON)."""
        conn = sqlite3.connect(self._path, isolation_level=None, check_same_thread=False)
        try:
            self._configure_base(conn)
            conn.execute("PRAGMA query_only = ON")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _raw_write_connection(self) -> Iterator[sqlite3.Connection]:
        """Internal write-capable connection used ONLY by schema init and CommandBus."""
        with self._write_lock:
            if self._write_conn is None:
                conn = sqlite3.connect(self._path, isolation_level=None, check_same_thread=False)
                self._configure_base(conn)
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                self._write_conn = conn
            yield self._write_conn
