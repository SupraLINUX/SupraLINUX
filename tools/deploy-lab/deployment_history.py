"""Private lab history of sequential deployment transactions.

Preserves the original journal storage and per-transaction transition
contract. The first trusted deployment identity is supplied by the caller.
No automatic activation, pruning, authenticated history or boot selection.
"""
from dataclasses import dataclass

from deployment_journal import Journal, InvalidJournal, HEX, ZERO, digest, validate, recovery_action


TERMINAL = frozenset(("confirmed", "rolled_back", "aborted"))


@dataclass(frozen=True)
class State:
    known_good: str
    transactions: int
    head: str
    active_candidate: str | None
    phase: str | None


def inspect(records, genesis):
    if not isinstance(genesis, str) or not HEX.fullmatch(genesis):
        raise InvalidJournal("Invalid genesis identity")
    good, head, local, seen, count = genesis, ZERO, [], {genesis}, 0
    for seq, rec in enumerate(records, 1):
        if not isinstance(rec, dict) or set(rec) != {"schema", "seq", "previous_hash", "previous", "candidate", "phase"}:
            raise InvalidJournal("Unknown history record schema")
        if type(rec["seq"]) is not int or rec["seq"] != seq or rec["previous_hash"] != head:
            raise InvalidJournal("Broken global sequence or hash chain")
        if not local or local[-1]["phase"] in TERMINAL:
            if rec["phase"] != "prepared" or rec["previous"] != good:
                raise InvalidJournal("New transaction must start from latest known-good")
            candidate = rec["candidate"]
            if not isinstance(candidate, str) or not HEX.fullmatch(candidate) or candidate in seen:
                raise InvalidJournal("Candidate identity must be new in this lab history")
            seen.add(candidate)
            local = []
            count += 1
        # Rebuild a temporary transaction-local chain for the original
        # validator. The persisted chain always retains global sequence/hash.
        normalized = dict(rec, seq=len(local)+1, previous_hash=digest(local[-1]) if local else ZERO)
        validate(local + [normalized])
        local.append(normalized)
        head = digest(rec)
        if rec["phase"] == "confirmed":
            good = rec["candidate"]
    phase = local[-1]["phase"] if local else None
    active = local[-1]["candidate"] if phase is not None and phase not in TERMINAL else None
    return State(good, count, head, active, phase), local


class History(Journal):
    def __init__(self, directory, genesis):
        inspect([], genesis)
        self.genesis = genesis
        super().__init__(directory)

    def _validate(self, records):
        return inspect(records, self.genesis)[0]

    def state(self):
        return self._validate(self.read())

    def recommend(self, observed_entry):
        # Only the latest transaction is reconciled. Older terminal records
        # remain immutable. Caller must establish actual boot evidence.
        _, local = inspect(self.read(), self.genesis)
        return recovery_action(local, observed_entry)
