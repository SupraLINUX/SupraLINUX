"""Lab admission of a new prepared record, not activation or authorization.

Reuse the status projection and the history's compare-and-append. Caller
must establish fresh trusted boot observations and serialize all external
ESP/staging writers; the journal lock cannot authenticate EFI evidence.
"""
from dataclasses import dataclass

from deployment_history import History
from deployment_journal import HEX, InvalidJournal
from deployment_status import Observation, project


@dataclass(frozen=True)
class Prepared:
    schema: int
    previous: str
    candidate: str
    expected_head: str


def prepare(history: History, observation: Observation, candidate: str,
            *, expected_head: str) -> Prepared:
    records = history.read()
    state = project(records, history.genesis, observation)
    if expected_head != state.journal_head:
        raise InvalidJournal("stale admission head")
    if not state.idle_consistent:
        raise InvalidJournal("boot/history not idle and consistent")
    if (not isinstance(candidate, str) or not HEX.fullmatch(candidate)
            or candidate == history.genesis
            or any(r["candidate"] == candidate for r in records)):
        raise InvalidJournal("candidate identity already used or invalid")
    return Prepared(1, state.known_good, candidate, state.journal_head)


def begin(history: History, observation: Observation, plan: Prepared) -> str:
    # Recompute against fresh observation and current history; never accept
    # a plan's previous identity as authoritative. Journal append uses CAS
    # again under its own lock to reject a concurrent journal writer.
    if not isinstance(plan, Prepared):
        raise InvalidJournal("expected prepared plan")
    current = prepare(history, observation, plan.candidate,
                      expected_head=plan.expected_head)
    if current != plan:
        raise InvalidJournal("admission plan differs")
    return history.append(plan.previous, plan.candidate, "prepared",
                          expected_hash=plan.expected_head)
