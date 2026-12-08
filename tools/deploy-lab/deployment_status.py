"""Experimental read-only SupraDeploy status contract.

The caller supplies trusted boot observations (actual booted identity and
native assessment), not a desired boot target. No writes, authorizations,
filesystem activation or authentication. A snapshot may become stale.
"""
from dataclasses import dataclass
from enum import Enum

from deployment_history import inspect, TERMINAL
from deployment_journal import HEX, recovery_action


class BootState(str, Enum):
    CLEAN = "clean"
    COUNTED = "counted"
    EXHAUSTED = "exhausted"
    FALLBACK = "fallback"


@dataclass(frozen=True)
class Observation:
    booted: str
    assessment: BootState

    def __post_init__(self):
        if not isinstance(self.booted, str) or not HEX.fullmatch(self.booted):
            raise ValueError("invalid observed deployment identity")
        if not isinstance(self.assessment, BootState):
            raise ValueError("invalid native assessment")


@dataclass(frozen=True)
class Status:
    schema: int
    journal_head: str
    known_good: str
    active_candidate: str | None
    phase: str | None
    transactions: int
    booted: str
    recommendation: str
    idle_consistent: bool


def project(records, genesis: str, observation: Observation) -> Status:
    """One validated history snapshot; never infer boot from a journal alone.

    FALLBACK means the backend independently observed the exhausted latest
    candidate AND the actual previous deployment booted. CLEAN is an
    independently verified uncounted boot (not a health assertion).
    """
    if not isinstance(observation, Observation):
        raise ValueError("expected typed observation")
    state, local = inspect(records, genesis)
    previous = local[-1]["previous"] if local else genesis
    candidate = local[-1]["candidate"] if local else None
    booted, assessment = observation.booted, observation.assessment
    observed = None
    if booted == previous:
        if assessment is BootState.CLEAN:
            observed = "previous"
        elif assessment is BootState.FALLBACK and candidate is not None:
            observed = "exhausted_fallback"
    elif booted == candidate:
        if assessment is BootState.COUNTED:
            observed = "counted_candidate"
        elif assessment is BootState.CLEAN:
            observed = "confirmed_candidate"
    # An exhausted candidate still running is not a completed rollback.
    recommendation = "manual_review"
    if (state.phase == "published" and booted == candidate
            and assessment is BootState.EXHAUSTED):
        recommendation = "await_fallback"
    elif observed is not None:
        recommendation = recovery_action(local, observed)
    idle = (state.phase is None or state.phase in TERMINAL) and (
        recommendation in ("no_transaction", "terminal_consistent")
        and booted == state.known_good
    )
    return Status(1, state.head, state.known_good, state.active_candidate,
                  state.phase, state.transactions, booted, recommendation, idle)


def snapshot(history, observation: Observation) -> Status:
    """Read once under the existing journal lock; no new authority or writes."""
    return project(history.read(), history.genesis, observation)
