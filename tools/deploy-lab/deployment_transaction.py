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
from typing import Protocol

from deployment_admission import Prepared, begin, prepare
from deployment_history import History
from deployment_journal import InvalidJournal
from deployment_status import Observation, snapshot


class Backend(Protocol):
    def observe(self) -> Observation: ...
    def stage(self, plan: Prepared) -> None: ...
    def publish(self, plan: Prepared) -> None: ...
    def published_identity(self, plan: Prepared) -> str | None: ...


@dataclass(frozen=True)
class Planned:
    admission: Prepared
    observation: Observation


class Transaction:
    def __init__(self, history: History, backend: Backend):
        self.history, self.backend = history, backend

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
            head = begin(self.history, observation, p)
            self._check(plan, head)
            self.backend.stage(p)
            self._check(plan, head)
            head = self.history.append(p.previous, p.candidate, "staged", expected_hash=head)
            self._check(plan, head)
            head = self.history.append(p.previous, p.candidate, "publish_intent",
                                       expected_hash=head)
            self._check(plan, head)
            self.backend.publish(p)
            if self.backend.published_identity(p) != p.candidate:
                raise InvalidJournal("publication identity not verified")
            return self.history.append(p.previous, p.candidate, "published",
                                       expected_hash=head)
