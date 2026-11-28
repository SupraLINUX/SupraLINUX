"""Test-only single BLS entry publication on private cooperative directories.

The journal and entry directory may live on different filesystems. No block
devices, mounts, boot selection, or automatic health decisions are performed.
"""
import hashlib
import os
from pathlib import Path
import stat
import tempfile

from deployment_journal import InvalidJournal, digest, recovery_action


def identity(data):
    return hashlib.sha256(data).hexdigest()


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_regular(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise InvalidJournal("Expected regular entry")
    return path.read_bytes()


class EntryPublication:
    """One known-good and one counted candidate, not a generic BLS parser.

    Caller supplies independently verified exact BLS bytes and boot assets.
    Only a single cooperative publisher is supported. Firmware must not run
    concurrently. This is not an authenticated manifest or power-loss proof.
    """
    def __init__(self, directory, previous, candidate):
        self.directory = Path(directory)
        if not self.directory.is_dir() or self.directory.is_symlink():
            raise InvalidJournal("Expected private entry directory")
        if not previous or not candidate or previous == candidate:
            raise InvalidJournal("Invalid entry identities")
        self.previous, self.candidate = previous, candidate

    def observe(self):
        # Do not interpret candidate absence as fallback when known-good
        # bytes or the inventory are wrong. Pending files are not BLS entries.
        try:
            if read_regular(self.directory / "supra-previous.conf") != self.previous:
                return "ambiguous"
            names = {p.name for p in self.directory.iterdir()
                     if not p.name.startswith(".pending-")}
            if names == {"supra-previous.conf"}:
                return "previous"
            if names == {"supra-previous.conf", "supra-candidate+2.conf"}:
                if read_regular(self.directory / "supra-candidate+2.conf") == self.candidate:
                    return "counted_candidate"
        except (OSError, InvalidJournal):
            pass
        return "ambiguous"

    def check_intent(self, records):
        if not records:
            raise InvalidJournal("Missing intent")
        last = records[-1]
        if (last["previous"], last["candidate"]) != (
                identity(self.previous), identity(self.candidate)):
            raise InvalidJournal("Entry identity mismatch")
        if last["phase"] != "publish_intent":
            raise InvalidJournal("Expected publication intent")

    def publish(self, journal, checkpoint=lambda _: None):
        # Serialize with other cooperating journal writers across the
        # observation/publication boundary; no recursive Journal.read().
        with journal.locked():
            records = journal._read()
            self.check_intent(records)
            if self.observe() != "previous":
                raise InvalidJournal("Publication requires intact previous entry")
            fd, name = tempfile.mkstemp(prefix=".pending-", dir=self.directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(self.candidate)
                    stream.flush()
                    os.fsync(stream.fileno())
                checkpoint("before_entry_rename")
                target = self.directory / "supra-candidate+2.conf"
                if target.exists():
                    raise InvalidJournal("Candidate already visible")
                os.rename(name, target)
                sync_directory(self.directory)
                checkpoint("after_entry_sync")
            finally:
                if os.path.exists(name):
                    os.unlink(name)

    def reconcile(self, journal):
        records = journal.read()
        self.check_intent(records)
        observation = self.observe()
        action = recovery_action(records, observation)
        if action == "record_observed_publication":
            # Revalidate the visible bytes and make their directory durable
            # before recording publication. No claim about physical power loss.
            with (self.directory / "supra-candidate+2.conf").open("rb") as stream:
                os.fsync(stream.fileno())
            sync_directory(self.directory)
            journal.append(identity(self.previous), identity(self.candidate),
                           "published", expected_hash=digest(records[-1]))
        return action
