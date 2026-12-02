"""Linux guest-only filesystem barrier; no production durability claim."""
import ctypes
import os
from pathlib import Path


def sync_published(directory, expected, name="supra-candidate+2.conf"):
    if name not in {"supra-candidate+2.conf", "supra-immutable-layer+2.conf",
                    "supra-immutable-layer+1-1.conf", "supra-immutable-layer+0-2.conf", "supra-immutable-layer.conf",
                    "supra-history-b+2.conf", "supra-history-b+1-1.conf", "supra-history-b.conf",
                    "supra-history-c+2.conf", "supra-history-c+1-1.conf", "supra-history-c+0-2.conf"}:
        raise ValueError("Unknown lab entry")
    directory = Path(directory)
    target = directory / name
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        with target.open("rb") as stream:
            if stream.read() != expected:
                raise ValueError("Published entry mismatch before sync")
            # FAT rename can dirty the moved inode after temporary-file fsync.
            os.fsync(stream.fileno())
        os.fsync(fd)
        libc = ctypes.CDLL(None, use_errno=True)
        libc.syncfs.argtypes = [ctypes.c_int]
        libc.syncfs.restype = ctypes.c_int
        if libc.syncfs(fd) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        # Explicit final directory/device flush; no cross-filesystem atomicity.
        os.fsync(fd)
        if target.read_bytes() != expected:
            raise ValueError("Published entry mismatch after sync")
    finally:
        os.close(fd)
