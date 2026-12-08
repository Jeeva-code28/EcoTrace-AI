"""SQLite database connection management, transactions, and versioned migrations."""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from core.exceptions import DatabaseError, EcoTraceError

MIGRATIONS_DIR: Path = Path(__file__).resolve().parent / "migrations"


class DatabaseManager:
    """Manages SQLite connections, PRAGMA settings, transactions, and migrations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        """Open a SQLite connection with foreign keys and WAL mode enabled."""
        try:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=15.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            return conn
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to connect to SQLite database at {self.db_path}: {exc}") from exc

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection wrapped in an explicit BEGIN/COMMIT/ROLLBACK transaction."""
        conn = self.connect()
        try:
            conn.execute("BEGIN;")
            yield conn
            conn.execute("COMMIT;")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            if isinstance(exc, EcoTraceError):
                raise
            raise DatabaseError(f"Database transaction rolled back: {exc}") from exc
        finally:
            conn.close()

    def apply_migrations(self, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
        """Apply pending *.sql migrations in lexical order and record checksums."""
        if not migrations_dir.exists():
            raise DatabaseError(f"Migrations directory does not exist: {migrations_dir}")

        applied_now: list[str] = []
        conn = self.connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    checksum TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                );
                """
            )
            existing = {
                row["version"]: row["checksum"]
                for row in conn.execute("SELECT version, checksum FROM schema_migrations;").fetchall()
            }

            for sql_file in sorted(migrations_dir.glob("*.sql")):
                sql_text = sql_file.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql_text.encode("utf-8")).hexdigest()
                version = sql_file.name

                if version in existing:
                    if existing[version] != checksum:
                        raise DatabaseError(
                            f"Migration checksum mismatch for '{version}'. Do not edit applied migrations."
                        )
                    continue

                conn.execute("BEGIN;")
                try:
                    # executescript implicitly commits unless managed; parse statements cleanly or run inside connection
                    # Use sqlite3.Connection.executescript after ensuring clean state, then record version.
                    conn.execute("COMMIT;")
                    conn.executescript(sql_text)
                    conn.execute("PRAGMA foreign_keys = ON;")
                    conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (?, ?);",
                        (version, checksum),
                    )
                    applied_now.append(version)
                except Exception as exc:
                    try:
                        conn.execute("ROLLBACK;")
                    except sqlite3.Error:
                        pass
                    raise DatabaseError(f"Failed applying migration '{version}': {exc}") from exc
        finally:
            conn.close()

        return applied_now

    def list_tables(self) -> list[str]:
        """Return sorted list of table names in the database."""
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;"
            ).fetchall()
        return [row["name"] for row in rows]

    def verify_foreign_keys(self) -> list[dict[str, object]]:
        """Run PRAGMA foreign_key_check and return any violations."""
        with self.transaction() as conn:
            rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
        return [dict(row) for row in rows]
