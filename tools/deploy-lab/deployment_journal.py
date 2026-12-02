"""Experimental deployment journal, no boot or filesystem activation side effects.

Only operates in an existing private directory owned by the lab. Immutable
records are published by same-directory rename under an exclusive advisory
lock; both file contents and directory entries are fsynced. Not a production
storage, authentication or power-loss guarantee.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

HEX = re.compile(r"[0-9a-f]{64}\Z")
NAME = re.compile(r"([0-9]{8})\.json\Z")
ZERO = "0" * 64
NEXT = {
    None: {"prepared"},
    "prepared": {"staged", "aborted"},
    "staged": {"publish_intent", "aborted"},
    "publish_intent": {"published", "aborted"},
    "published": {"confirmed", "rolled_back"},
    "confirmed": set(),
    "rolled_back": set(),
    "aborted": set(),
}


class InvalidJournal(ValueError):
    pass


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) + "\n").encode()


def digest(record):
    return hashlib.sha256(canonical(record)).hexdigest()


def validate(records):
    prior = None
    for n, rec in enumerate(records, 1):
        if not isinstance(rec, dict) or set(rec) != {"schema", "seq", "previous_hash", "previous", "candidate", "phase"}:
            raise InvalidJournal("Unknown record schema")
        if type(rec["schema"]) is not int or rec["schema"] != 1 or type(rec["seq"]) is not int or rec["seq"] != n:
            raise InvalidJournal("Invalid sequence/schema")
        if any(not isinstance(rec[k], str) or not HEX.fullmatch(rec[k]) for k in ("previous", "candidate", "previous_hash")):
            raise InvalidJournal("Invalid deployment digest")
        if rec["previous"] == rec["candidate"]:
            raise InvalidJournal("Candidate equals previous")
        if rec["previous_hash"] != (digest(prior) if prior else ZERO):
            raise InvalidJournal("Broken hash chain")
        if prior and (rec["previous"], rec["candidate"]) != (prior["previous"], prior["candidate"]):
            raise InvalidJournal("Changed transaction identity")
        if not isinstance(rec["phase"], str) or rec["phase"] not in NEXT[prior["phase"] if prior else None]:
            raise InvalidJournal("Invalid phase transition")
        prior = rec
    return prior


class Journal:
    _validate = staticmethod(validate)
    def __init__(self, directory):
        self.directory = Path(directory)
        if not self.directory.is_dir():
            raise InvalidJournal("Journal directory must already exist")

    @contextlib.contextmanager
    def locked(self):
        # All writers/readers cooperate on a private directory. A production
        # backend must additionally establish ownership and mount integrity.
        fd = os.open(self.directory / ".lock", os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _read(self):
        paths = []
        for path in self.directory.iterdir():
            if path.name == ".lock" or path.name.startswith(".pending-"):
                continue
            if not NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
                raise InvalidJournal("Unexpected journal entry")
            paths.append(path)
        records = []
        for n, path in enumerate(sorted(paths), 1):
            if path.name != f"{n:08d}.json":
                raise InvalidJournal("Missing record")
            raw = path.read_bytes()
            try:
                value = json.loads(raw)
                if canonical(value) != raw:
                    raise InvalidJournal("Noncanonical record")
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise InvalidJournal("Invalid record encoding") from exc
            records.append(value)
        self._validate(records)
        return records

    def read(self):
        with self.locked():
            return self._read()

    def append(self, previous, candidate, phase, *, expected_hash, checkpoint=lambda _: None):
        """Compare-and-append. A caller must re-read after an uncertain write.
        Checkpoint is solely for deterministic process-interruption tests.
        """
        with self.locked():
            records = self._read()
            prior = records[-1] if records else None
            actual = digest(prior) if prior else ZERO
            if expected_hash != actual:
                raise InvalidJournal("Stale writer")
            seq = len(records) + 1
            if seq > 99999999:
                raise InvalidJournal("Journal exhausted")
            record = {"schema": 1, "seq": seq, "previous_hash": actual, "previous": previous,
                      "candidate": candidate, "phase": phase}
            self._validate(records + [record])
            fd, temp = tempfile.mkstemp(prefix=".pending-", dir=self.directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(canonical(record))
                    stream.flush()
                    os.fsync(stream.fileno())
                checkpoint("file_synced")
                target = self.directory / f"{seq:08d}.json"
                if target.exists():
                    raise InvalidJournal("Existing record")
                os.rename(temp, target)
                checkpoint("renamed")
                dirfd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
                try:
                    os.fsync(dirfd)
                finally:
                    os.close(dirfd)
                checkpoint("directory_synced")
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
            return digest(record)


def recovery_action(records, observed_entry):
    """Pure reconciliation recommendation, never authorizes automatic writes.
    observed_entry is trusted backend evidence: previous, counted candidate,
    confirmed candidate, or exhausted candidate with known-good fallback.
    """
    last = validate(records)
    if not last:
        return "no_transaction" if observed_entry == "previous" else "manual_review"
    phase = last["phase"]
    if phase in {"prepared", "staged"}:
        return "retain_previous" if observed_entry == "previous" else "manual_review"
    if phase == "publish_intent":
        return {"previous": "inspect_unpublished_stage", "counted_candidate": "record_observed_publication"}.get(observed_entry, "manual_review")
    if phase == "published":
        return {"counted_candidate": "await_health", "confirmed_candidate": "record_confirmed",
                "exhausted_fallback": "record_rollback"}.get(observed_entry, "manual_review")
    return "terminal_consistent" if observed_entry == {"confirmed": "confirmed_candidate",
        "rolled_back": "exhausted_fallback", "aborted": "previous"}[phase] else "manual_review"
