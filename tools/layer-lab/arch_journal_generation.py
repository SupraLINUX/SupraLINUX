"""Generation binding for the private Arch UEFI journal gate only.

The selected role and package inventory are trusted observations from the
existing immutable boot probe. No filesystem activation, signature validation,
or mutable service reconciliation is implemented here.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from configuration_merge import Entry
from entry_publication import sync_directory
from generation_contract import prepare, digest
from generation_migration import create_fixture, read_settings
from generation_publication import publish, observe, SOURCE, CANDIDATE, CONFIG, MARKER

SOURCE_ROWS = [(1, b"original\x00\xff")]
CANDIDATE_ROWS = [(1, b"original\x00\xff", None)]


def fixture():
    def file(data):
        return Entry("file", 0o644, 0, 0, data)
    directory = Entry("directory", 0o755, 0, 0)
    return ({"demo": directory, "demo/preferences.conf": file(b"default"), "demo/theme.conf": file(b"old")},
            {"demo": directory, "demo/preferences.conf": file(b"user"), "demo/theme.conf": file(b"old")},
            {"demo": directory, "demo/preferences.conf": file(b"default"), "demo/theme.conf": file(b"new")})


def verify_generation(mode, step, role, inventory, ids, journal_exists):
    allowed = {
        "before": {"previous", "trial", "confirm", "persist"},
        "after": {"previous", "trial", "confirm", "persist"},
        "reject": {"previous", "trial", "exhausted", "rollback"},
        "bless-crash": {"previous", "trial", "bless_barrier", "recover_confirm"},
        "rollback-crash": {"previous", "trial", "exhausted", "rollback"},
    }
    if mode not in allowed or step not in allowed[mode]:
        raise ValueError("invalid generation mode/step")
    expected_role = "staged" if step in ("previous", "rollback") else "layer"
    inventories = json.loads(Path("/lab/generation-inventories.json").read_text())
    if role != expected_role or inventory != inventories.get(role):
        raise ValueError("wrong booted deployment inventory")
    root = Path("/state/supra-journal-generation")
    item = prepare(*ids, *fixture())
    local = fixture()[1]
    initial = step == "previous" and not journal_exists
    if not root.exists():
        if not initial:
            raise ValueError("missing generation for existing transaction")
        root.mkdir(mode=0o700)
        create_fixture(root / SOURCE)
        with closing(sqlite3.connect(root / SOURCE)) as db, db:
            db.executemany("INSERT INTO settings VALUES (?,?)", SOURCE_ROWS)
        with (root / SOURCE).open("rb") as stream:
            os.fsync(stream.fileno())
        sync_directory(root)
        sync_directory(root.parent)
        # The state generation must be complete before any publication
        # intent or counted boot entry is made visible.
        publish(root, item, lambda: local)
    if observe(root, item, local) != "published":
        raise ValueError("generation publication missing or incomplete")
    if read_settings(root / SOURCE, 1) != SOURCE_ROWS or read_settings(root / CANDIDATE, 2) != CANDIDATE_ROWS:
        raise ValueError("generation rows differ")
    schema = 1 if role == "staged" else 2
    selected = root / (SOURCE if schema == 1 else CANDIDATE)
    rows = read_settings(selected, schema)
    return {
        "mode": mode, "step": step, "role": role, "inventory_sha256": inventory,
        "schema": schema, "selected_sha256": digest(selected.read_bytes()),
        "selected_rows": [[row[0],row[1].hex(),*row[2:]] for row in rows],
        "source_sha256": digest((root / SOURCE).read_bytes()),
        "candidate_sha256": digest((root / CANDIDATE).read_bytes()),
        "config_sha256": digest((root / CONFIG).read_bytes()),
        "manifest": (root / MARKER).read_text("ascii"),
        "manifest_sha256": digest((root / MARKER).read_bytes()),
    }
