"""Synthetic service-state generations; not a general database migrator.

Only the original lab schema is accepted. Caller supplies a private,
quiescent fixture directory; never use on live service databases.
"""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import tempfile
from typing import Callable


def _connect_readonly(path: Path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _validate(db: sqlite3.Connection, version: int) -> None:
    if db.execute("PRAGMA user_version").fetchone() != (version,):
        raise ValueError("unexpected fixture schema version")
    columns = db.execute("PRAGMA table_info(settings)").fetchall()
    expected = [("id", "INTEGER", 0, None, 1),
                ("value", "BLOB", 1, None, 0)]
    if version == 2:
        expected.append(("label", "TEXT", 0, None, 0))
    if [tuple(row[1:]) for row in columns] != expected:
        raise ValueError("unexpected fixture columns")
    if db.execute("SELECT type,name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name").fetchall() != [
            ("table", "settings")]:
        raise ValueError("unexpected fixture schema objects")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("fixture integrity failure")


def create_fixture(path: Path) -> None:
    """Create a new private v1 fixture only; never overwrite an existing path."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY, value BLOB NOT NULL)")
        db.execute("PRAGMA user_version=1")
        _validate(db, 1)


def stage(source: Path, destination: Path,
          checkpoint: Callable[[str], None] = lambda _: None) -> None:
    """Create an independent v2 generation using SQLite's backup API.

    A fault before publication must not expose a partial candidate. The
    known-good source is opened read-only and is not part of the migration
    transaction. Publication here means a complete candidate file, NOT
    activation of a deployment. Private quiescent fixture, no WAL migration,
    concurrent writers, authenticated manifest or physical-loss guarantee.
    """
    if source.parent != destination.parent or source == destination:
        raise ValueError("expected separate generations in one fixture directory")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(prefix=".migration-", dir=destination.parent) as work:
        pending = Path(work) / "candidate.db"
        with closing(_connect_readonly(source)) as previous, closing(sqlite3.connect(pending)) as candidate:
            _validate(previous, 1)
            previous.backup(candidate)
            _validate(candidate, 1)
            checkpoint("backed_up")
            try:
                candidate.execute("BEGIN IMMEDIATE")
                candidate.execute("ALTER TABLE settings ADD COLUMN label TEXT")
                checkpoint("schema_changed")
                candidate.execute("PRAGMA user_version=2")
                _validate(candidate, 2)
                checkpoint("before_commit")
                candidate.commit()
            except BaseException:
                candidate.rollback()
                raise
            _validate(candidate, 2)
            checkpoint("committed")
        os.chmod(pending, 0o600)
        with pending.open("rb") as stream:
            os.fsync(stream.fileno())
        checkpoint("file_synced")
        # Link is a same-filesystem, no-overwrite publication operation.
        # The source and any pre-existing destination are never replaced.
        os.link(pending, destination)
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        # Deliberately no callback after publication: activation/recovery
        # must independently observe the complete candidate's identity.


def read_settings(path: Path, version: int) -> list[tuple]:
    with closing(_connect_readonly(path)) as db:
        _validate(db, version)
        columns = "id,value" if version == 1 else "id,value,label"
        return db.execute("SELECT " + columns + " FROM settings ORDER BY id").fetchall()
