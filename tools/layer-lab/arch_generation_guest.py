"""Actual Arch guest, synthetic config/service generations, no live /etc writes."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

from configuration_merge import Entry
from generation_contract import prepare, digest
from generation_migration import create_fixture, read_settings
from generation_publication import publish, observe, SOURCE, CANDIDATE, CONFIG, MARKER


def emit(text):
    data = (text + "\n").encode("ascii")
    while data:
        count = os.write(3, data)
        if count <= 0:
            raise RuntimeError("serial write failed")
        data = data[count:]


def file(data):
    return Entry("file", 0o644, 0, 0, data)


def fixture():
    directory = Entry("directory", 0o755, 0, 0)
    return ({"demo": directory, "demo/preferences.conf": file(b"default"), "demo/theme.conf": file(b"old")},
            {"demo": directory, "demo/preferences.conf": file(b"user"), "demo/theme.conf": file(b"old")},
            {"demo": directory, "demo/preferences.conf": file(b"default"), "demo/theme.conf": file(b"new")})


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_file(path):
    with path.open("rb") as stream:
        os.fsync(stream.fileno())
    sync_dir(path.parent)


def report(root, mode, phase, role, inventory, state, checkpoint=None):
    old_rows = read_settings(root / SOURCE, 1)
    new_rows = read_settings(root / CANDIDATE, 2)
    if old_rows != [(1, b"original\x00\xff")]:
        raise ValueError("previous generation changed")
    value = {
        "mode": mode, "phase": phase, "role": role, "inventory_sha256": inventory,
        "checkpoint": checkpoint, "publication": state,
        "source_sha256": digest((root / SOURCE).read_bytes()),
        "candidate_sha256": digest((root / CANDIDATE).read_bytes()),
        "config_sha256": digest((root / CONFIG).read_bytes()),
        "manifest_sha256": digest((root / MARKER).read_bytes()) if (root / MARKER).is_file() else None,
        "manifest": (root / MARKER).read_text("ascii") if (root / MARKER).is_file() else None,
        "source_rows": [[i,v.hex()] for i,v in old_rows],
        "candidate_rows": [[i,v.hex(),label] for i,v,label in new_rows],
    }
    emit("SUPRA_ARCH_GENERATION_REPORT=" + json.dumps(value, sort_keys=True, separators=(",", ":")))


def main(mode, phase, role, inventory):
    if mode not in ("before","after") or phase not in ("prepare","recover","trial","return","revisit"):
        raise ValueError("unknown guest fixture")
    identities = json.loads(Path("/lab/identities.json").read_text())
    expected_role = "layer" if phase in ("trial","revisit") else "staged"
    if role != expected_role or inventory != identities[role]["inventory"]:
        raise ValueError("wrong real deployment identity")
    item = prepare(identities["staged"]["deployment"], identities["layer"]["deployment"], *fixture())
    local = fixture()[1]
    root = Path("/state/supra-generation")
    if phase == "prepare":
        root.mkdir(mode=0o700)
        create_fixture(root / SOURCE)
        with closing(sqlite3.connect(root / SOURCE)) as db, db:
            db.execute("INSERT INTO settings VALUES (?,?)", (1,b"original\x00\xff"))
        sync_file(root / SOURCE)
        sync_dir(root.parent)
        target = "before_marker" if mode == "before" else "marker_synced"
        def checkpoint(current):
            if current == target:
                state = observe(root,item,local)
                if state != ("unpublished" if mode=="before" else "published"):
                    raise ValueError("unexpected publication state")
                report(root,mode,phase,role,inventory,state,current)
                emit("SUPRA_ARCH_GENERATION_INTERRUPT")
                time.sleep(180)
                raise RuntimeError("mandatory VM interruption did not occur")
        publish(root,item,lambda: local,checkpoint)
        raise RuntimeError("missing required interruption")
    if (root / CONFIG).read_bytes() != item.config(local):
        raise ValueError("unexpected candidate configuration")
    if phase == "recover":
        state = observe(root,item,local)
        if state != ("unpublished" if mode=="before" else "published"):
            raise ValueError("incorrect recovered publication state")
        if read_settings(root / CANDIDATE,2) != [(1,b"original\x00\xff",None)]:
            raise ValueError("candidate state changed")
        report(root,mode,phase,role,inventory,state)
        return
    if mode != "after":
        raise ValueError("unpublished generation cannot be selected")
    if phase == "trial":
        if observe(root,item,local) != "published":
            raise ValueError("candidate unavailable")
        with closing(sqlite3.connect(root / CANDIDATE)) as db, db:
            db.execute("UPDATE settings SET label=? WHERE id=1",("new-only",))
            db.execute("INSERT INTO settings VALUES (?,?,?)",(2,b"later","candidate"))
        sync_file(root / CANDIDATE)
    if read_settings(root / CANDIDATE,2) != [(1,b"original\x00\xff","new-only"),(2,b"later","candidate")]:
        raise ValueError("candidate edits lost")
    if not (root / MARKER).is_file():
        raise ValueError("missing retained publication marker")
    report(root,mode,phase,role,inventory,"published-runtime")


if __name__ == "__main__":
    main(*sys.argv[1:])
