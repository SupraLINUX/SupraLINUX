"""Lab-only fresh EFI identity reader via a trusted inherited dirfd.

No path supplied by a client; only two fixed Loader variables are read.
Does not attest secure boot, actual root identity, health or native status.
The enclosing disposable guest checks those independently.
"""
from dataclasses import dataclass
import os
import stat

GUID = "4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
MAX_BYTES = 4096


@dataclass(frozen=True)
class NativeIdentity:
    selected: str
    count_path: str


def _read(directory_fd, variable, optional=False):
    try:
        fd = os.open(variable + "-" + GUID,
                     os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=directory_fd)
    except FileNotFoundError:
        if optional:
            return None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("expected regular EFI variable")
        payload = bytearray()
        while len(payload) <= MAX_BYTES:
            chunk = os.read(fd, MAX_BYTES+1-len(payload))
            if not chunk:
                break
            payload.extend(chunk)
        if not 6 <= len(payload) <= MAX_BYTES or len(payload) % 2:
            raise ValueError("invalid EFI variable length")
        # Linux efivarfs exposes four attribute bytes, then UTF-16LE.
        text = bytes(payload[4:]).decode("utf-16-le", errors="strict")
        if not text.endswith("\0"):
            raise ValueError("EFI string missing terminator")
        text = text.rstrip("\0")
        if not text or "\0" in text:
            raise ValueError("invalid EFI string")
        return text.replace("\\", "/")
    finally:
        os.close(fd)


def read_identity(directory_fd):
    if not stat.S_ISDIR(os.fstat(directory_fd).st_mode):
        raise ValueError("expected EFI directory descriptor")
    return NativeIdentity(_read(directory_fd, "LoaderEntrySelected"),
                          _read(directory_fd, "LoaderBootCountPath", optional=True) or "none")


def capture(directory_fd, expected, read_entries):
    """Bracket actual inventory read; reject changed EFI identity.

    This bounds the observation window but cannot prove atomicity against an
    uncooperative writer or that the inherited descriptor is authenticated.
    """
    before = read_identity(directory_fd)
    if before != expected:
        raise ValueError("native EFI identity changed before inventory")
    entries = read_entries()
    if read_identity(directory_fd) != before:
        raise ValueError("native EFI identity changed during inventory")
    return before, entries
