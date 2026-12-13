"""Disposable generation publication marker, distinct from boot activation.

A private, quiescent fixture directory is an explicit precondition. This
does not authenticate manifests or coordinate independent writers.
"""
from pathlib import Path
import os
import tempfile
from typing import Callable

from configuration_merge import Tree
from generation_contract import Prepared, digest
from generation_migration import read_settings, stage

SOURCE = "source.db"
CANDIDATE = "candidate.db"
CONFIG = "candidate-config.json"
MARKER = "generation.json"


def _sync_dir(root: Path) -> None:
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected regular fixture file")
    return path.read_bytes()


def _write_exclusive(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _expected(root: Path, prepared: Prepared, local: Tree) -> bytes:
    expected_config = prepared.config(local)
    if _read(root / CONFIG) != expected_config:
        raise ValueError("candidate config differs")
    source = root / SOURCE
    candidate = root / CANDIDATE
    source_hash = digest(_read(source))
    candidate_hash = digest(_read(candidate))
    if read_settings(candidate, 2) != [(i, v, None) for i, v in read_settings(source, 1)]:
        raise ValueError("candidate rows differ from source")
    return prepared.manifest(local, source_hash, candidate_hash)


def observe(root: Path, prepared: Prepared, local: Tree) -> str:
    """Read-only preactivation observation; never repair or delete files."""
    marker = root / MARKER
    if not marker.exists() and not marker.is_symlink():
        return "unpublished"
    if _read(marker) != _expected(root, prepared, local):
        raise ValueError("generation marker does not match fixture")
    return "published"


def publish(root: Path, prepared: Prepared, current_local: Callable[[], Tree],
            checkpoint: Callable[[str], None] = lambda _: None) -> None:
    # Preserve incomplete candidates for inspection; no implicit overwrite
    # or retry in the same directory. Caller must explicitly choose recovery.
    for name in (CANDIDATE, CONFIG, MARKER):
        if (root / name).exists() or (root / name).is_symlink():
            raise FileExistsError(name)
    source = root / SOURCE
    source_hash = digest(_read(source))
    config = prepared.config(current_local())
    stage(source, root / CANDIDATE)
    checkpoint("database_staged")
    _write_exclusive(root / CONFIG, config)
    _sync_dir(root)
    # A late local edit or service write invalidates the staged candidate.
    # This is a checked snapshot, NOT a writer lock spanning publication.
    checkpoint("before_marker")
    local = current_local()
    if digest(_read(source)) != source_hash:
        raise ValueError("stale service generation")
    expected = _expected(root, prepared, local)
    if config != prepared.config(local):
        raise ValueError("stale configuration")
    with tempfile.TemporaryDirectory(prefix=".marker-", dir=root) as work:
        temp = Path(work) / MARKER
        _write_exclusive(temp, expected)
        os.link(temp, root / MARKER)
        checkpoint("marker_linked")
        _sync_dir(root)
        checkpoint("marker_synced")
    # A process interruption may leave private temporary files; the
    # marker is the sole publication decision, not temporary-file cleanup.
