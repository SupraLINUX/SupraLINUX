import tempfile
import threading
import unittest

from deployment_history import History
from deployment_journal import InvalidJournal, ZERO
from deployment_status import BootState, Observation
from deployment_transaction import Transaction

A, B, C = (x * 64 for x in "abc")


class Fixture:
    def __init__(self):
        self.observation = Observation(A, BootState.CLEAN)
        self.events = []
        self.visible = None
        self.on_stage = lambda: None
        self.on_publish = lambda: None
        self.receipt = lambda: self.visible

    def observe(self):
        self.events.append("observe")
        return self.observation

    def stage(self, plan):
        self.events.append("stage")
        self.on_stage()

    def publish(self, plan):
        self.events.append("publish")
        self.visible = plan.candidate
        self.on_publish()

    def published_identity(self, plan):
        self.events.append("verify")
        return self.receipt()


class TransactionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h = History(tmp.name, A)
        self.backend = Fixture()
        self.tx = Transaction(self.h, self.backend)

    def phases(self):
        return [r["phase"] for r in self.h.read()]

    def test_plan_read_only_and_verified_publication(self):
        plan = self.tx.plan(B, expected_head=ZERO)
        self.assertEqual(self.phases(), [])
        self.assertTrue(self.tx.status().idle_consistent)
        head = self.tx.execute(plan)
        self.assertEqual(self.phases(), ["prepared", "staged", "publish_intent", "published"])
        self.assertEqual(self.h.state().head, head)
        self.assertEqual(self.h.state().known_good, A)
        self.assertEqual(self.backend.events[-3:], ["observe", "publish", "verify"])
        with self.assertRaises(InvalidJournal):
            self.tx.execute(plan)
        self.assertEqual(self.backend.events.count("publish"), 1)

    def test_changed_observation_before_begin_or_during_stage(self):
        plan = self.tx.plan(B, expected_head=ZERO)
        self.backend.observation = Observation(C, BootState.CLEAN)
        with self.assertRaises(InvalidJournal):
            self.tx.execute(plan)
        self.assertEqual(self.phases(), [])
        self.backend.observation = Observation(A, BootState.CLEAN)
        self.backend.on_stage = lambda: setattr(self.backend, "observation", Observation(C, BootState.CLEAN))
        with self.assertRaises(InvalidJournal):
            self.tx.execute(plan)
        self.assertEqual(self.phases(), ["prepared"])
        self.assertNotIn("publish", self.backend.events)

    def test_bad_publication_receipt_keeps_intent(self):
        plan = self.tx.plan(B, expected_head=ZERO)
        self.backend.receipt = lambda: C
        with self.assertRaises(InvalidJournal):
            self.tx.execute(plan)
        self.assertEqual(self.phases(), ["prepared", "staged", "publish_intent"])
        self.assertEqual(self.backend.visible, B)
        self.assertFalse(self.tx.status().idle_consistent)

    def test_two_independent_instances_serialize_backend(self):
        other = Transaction(History(self.h.directory, A), self.backend)
        plan = self.tx.plan(B, expected_head=ZERO)
        other_plan = other.plan(C, expected_head=ZERO)
        entered, resume = threading.Event(), threading.Event()
        errors = []
        def stage():
            entered.set()
            if not resume.wait(5):
                raise TimeoutError("test stage not released")
        self.backend.on_stage = stage
        def worker():
            try:
                self.tx.execute(plan)
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=worker)
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            with self.assertRaises(BlockingIOError):
                other.execute(other_plan)
            with self.assertRaises(BlockingIOError):
                other.status()
        finally:
            resume.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        with self.assertRaises(InvalidJournal):
            other.execute(other_plan)
        self.assertEqual(self.backend.events.count("stage"), 1)
        self.assertEqual(self.backend.events.count("publish"), 1)

    def test_backend_failure_retains_phase(self):
        plan = self.tx.plan(B, expected_head=ZERO)
        def fail():
            raise OSError("fixture publication failed")
        self.backend.on_publish = fail
        with self.assertRaises(OSError):
            self.tx.execute(plan)
        self.assertEqual(self.phases(), ["prepared", "staged", "publish_intent"])
        self.assertFalse(self.tx.status().idle_consistent)
