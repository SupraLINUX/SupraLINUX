"""Experimental SupraDeploy transaction boundary over the existing journal.

All cooperating publishers must use the same private History directory.
The directory flock serializes backend observations and external writes;
Journal retains its separate record lock and compare-and-append semantics.
Backend methods must be synchronous and trusted, and must not recursively
enter this service. No production authentication, privileged IPC or recovery
automation. A failed external operation leaves its durable phase for review.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
from typing import Protocol, Callable

from deployment_admission import Prepared, begin, prepare
from deployment_history import History
from deployment_journal import InvalidJournal, digest
from deployment_status import BootState, Observation, project, snapshot


class Backend(Protocol):
    def observe(self) -> Observation: ...
    def stage(self, plan: Prepared) -> None: ...
    def publish(self, plan: Prepared) -> None: ...
    # Backend must independently verify exact durable publication and its
    # expected inventory; None denotes absence/ambiguity, not authorization
    # to retry or abort. No cached receipt is sufficient.
    def published_identity(self, plan: Prepared) -> str | None: ...


@dataclass(frozen=True)
class Planned:
    admission: Prepared
    observation: Observation


class Transaction:
    def __init__(self, history: History, backend: Backend, *,
                 authorize: Callable[[str], None] | None = None):
        self.history, self.backend = history, backend
        # Optional experimental verification hook, trusted configuration
        # only. Existing unsigned fixture callers remain explicitly labs.
        self._authorize = authorize if authorize is not None else lambda _: None

    @contextmanager
    def _exclusive(self):
        # Distinct inode from Journal's .lock: no recursive flock on it.
        fd = os.open(self.history.directory, os.O_RDONLY | os.O_DIRECTORY |
                     os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def status(self):
        with self._exclusive():
            return snapshot(self.history, self.backend.observe())

    def plan(self, candidate: str, *, expected_head: str) -> Planned:
        with self._exclusive():
            self._authorize(candidate)
            observation = self.backend.observe()
            return Planned(prepare(self.history, observation, candidate,
                                   expected_head=expected_head), observation)

    def _check(self, plan: Planned, head: str):
        if self.backend.observe() != plan.observation:
            raise InvalidJournal("backend observation changed")
        if self.history.state().head != head:
            raise InvalidJournal("journal head changed")

    def execute(self, plan: Planned) -> str:
        if not isinstance(plan, Planned) or not isinstance(plan.admission, Prepared):
            raise InvalidJournal("expected transaction plan")
        p = plan.admission
        with self._exclusive():
            observation = self.backend.observe()
            if observation != plan.observation:
                raise InvalidJournal("backend observation changed since plan")
            self._authorize(p.candidate)
            head = begin(self.history, observation, p)
            self._check(plan, head)
            self.backend.stage(p)
            self._authorize(p.candidate)
            self._check(plan, head)
            head = self.history.append(p.previous, p.candidate, "staged", expected_hash=head)
            self._check(plan, head)
            head = self.history.append(p.previous, p.candidate, "publish_intent",
                                       expected_hash=head)
            self._check(plan, head)
            self._authorize(p.candidate)
            self.backend.publish(p)
            if self.backend.published_identity(p) != p.candidate:
                raise InvalidJournal("publication identity not verified")
            self._authorize(p.candidate)
            return self.history.append(p.previous, p.candidate, "published",
                                       expected_hash=head)

    def reconcile_publication(self, *, expected_head: str) -> str:
        """Record an already durable publication after an uncertain write.

        Only previous clean boot or actual counted candidate boot supported.
        Never publish again, abort, bless, or infer rollback. A backend must
        re-read and sync actual publication evidence, not accept a caller
        receipt. All other boot states require separate recovery policy.
        """
        with self._exclusive():
            records = self.history.read()
            if (len(records) < 3 or records[-1]["phase"] != "publish_intent"
                    or digest(records[-1]) != expected_head):
                raise InvalidJournal("expected current publication intent")
            prepared, staged, intent = records[-3:]
            if [r["phase"] for r in (prepared, staged, intent)] != [
                    "prepared", "staged", "publish_intent"]:
                raise InvalidJournal("invalid publication prefix")
            p = Prepared(1, intent["previous"], intent["candidate"],
                         prepared["previous_hash"])
            observation = self.backend.observe()
            status = project(records, self.history.genesis, observation)
            allowed = (
                (observation == Observation(p.previous, BootState.CLEAN)
                 and status.recommendation == "inspect_unpublished_stage")
                or (observation == Observation(p.candidate, BootState.COUNTED)
                    and status.recommendation == "record_observed_publication")
            )
            if not allowed:
                raise InvalidJournal("unsupported boot state for publication reconciliation")
            self._authorize(p.candidate)
            if self.backend.published_identity(p) != p.candidate:
                raise InvalidJournal("durable publication not verified")
            self._authorize(p.candidate)
            if self.backend.observe() != observation:
                raise InvalidJournal("boot observation changed during reconciliation")
            return self.history.append(p.previous, p.candidate, "published",
                                       expected_hash=expected_head)
