import tempfile
import unittest
from dataclasses import asdict

from deployment_history import History
from deployment_journal import ZERO, InvalidJournal
from deployment_status import BootState, Observation, snapshot, project

A, B, C, D = (x * 64 for x in "abcd")


class StatusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.history = History(tmp.name, A)
        self.head = ZERO

    def add(self, previous, candidate, *phases):
        for phase in phases:
            self.head = self.history.append(previous, candidate, phase,
                                            expected_hash=self.head)

    def check(self, identity, assessment, recommendation, idle=False, exhausted=None):
        status = snapshot(self.history, Observation(identity, assessment, exhausted))
        self.assertEqual(status.recommendation, recommendation)
        self.assertEqual(status.idle_consistent, idle)
        self.assertEqual(status.journal_head, self.head)
        self.assertEqual(status.schema, 1)
        self.assertEqual(asdict(status)["booted"], identity)
        return status

    def test_empty_history_and_unknown_boot(self):
        self.check(A, BootState.CLEAN, "no_transaction", True)
        self.check(B, BootState.CLEAN, "manual_review")
        self.check(A, BootState.FALLBACK, "manual_review", exhausted=B)

    def test_native_confirmation_and_sequential_fallback(self):
        self.add(A, B, "prepared", "staged", "publish_intent")
        self.check(A, BootState.CLEAN, "inspect_unpublished_stage")
        self.check(B, BootState.COUNTED, "record_observed_publication")
        self.add(A, B, "published")
        self.check(B, BootState.COUNTED, "await_health")
        self.check(B, BootState.CLEAN, "manual_review")
        self.check(B, BootState.CONFIRMED, "record_confirmed")
        self.add(A, B, "confirmed")
        self.check(B, BootState.CLEAN, "terminal_consistent", True)
        self.add(B, C, "prepared", "staged", "publish_intent", "published")
        self.check(C, BootState.EXHAUSTED, "await_fallback")
        self.check(B, BootState.CLEAN, "manual_review")
        self.check(A, BootState.FALLBACK, "manual_review", exhausted=C)
        self.check(B, BootState.FALLBACK, "manual_review", exhausted=D)
        status = self.check(B, BootState.FALLBACK, "record_rollback", exhausted=C)
        self.assertEqual((status.known_good, status.active_candidate), (B, C))
        self.add(B, C, "rolled_back")
        self.check(B, BootState.FALLBACK, "terminal_consistent", True, exhausted=C)
        self.check(C, BootState.EXHAUSTED, "manual_review")

    def test_aborted_and_read_only_projection(self):
        self.add(A, B, "prepared")
        self.check(A, BootState.CLEAN, "retain_previous")
        self.add(A, B, "aborted")
        records = self.history.read()
        status = self.check(A, BootState.CLEAN, "terminal_consistent", True)
        self.add(A, C, "prepared")
        self.assertEqual(project(records, A, Observation(A, BootState.CLEAN)), status)
        self.assertNotEqual(snapshot(self.history, Observation(A, BootState.CLEAN)).journal_head,
                            status.journal_head)
        self.assertEqual(len(self.history.read()), 3)

    def test_invalid_observations_and_corrupt_history(self):
        with self.assertRaises(ValueError):
            Observation("not-a-digest", BootState.CLEAN)
        with self.assertRaises(ValueError):
            Observation(A, "clean")
        with self.assertRaises(ValueError):
            Observation(A, BootState.FALLBACK)
        with self.assertRaises(ValueError):
            Observation(A, BootState.FALLBACK, A)
        with self.assertRaises(ValueError):
            Observation(A, BootState.CLEAN, B)
        self.add(A, B, "prepared", "staged")
        with self.assertRaises(InvalidJournal):
            project(self.history.read()[1:], A, Observation(A, BootState.CLEAN))
