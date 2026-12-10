"""Real process interruption of a private cooperative publication fixture."""
import hashlib
import multiprocessing as mp
import os
from pathlib import Path
import signal
import tempfile
import unittest

from deployment_history import History
from deployment_journal import InvalidJournal, ZERO
from deployment_status import BootState, Observation
from deployment_transaction import Transaction

A = "a" * 64
PAYLOAD = b"supra-private-candidate\n"
B = hashlib.sha256(PAYLOAD).hexdigest()


class DiskFixture:
    def __init__(self, directory, boundary=None, entered=None, resume=None):
        self.directory = Path(directory)
        self.boundary, self.entered, self.resume = boundary, entered, resume
        self.observation = Observation(A, BootState.CLEAN)
        self.on_verify = lambda: None
        self.publish_calls = 0

    def observe(self):
        return self.observation

    def stage(self, plan):
        if plan.candidate != B:
            raise ValueError("wrong fixture candidate")

    def publish(self, plan):
        self.publish_calls += 1
        if self.entered is not None:
            self.entered.set()
            if not self.resume.wait(5):
                raise TimeoutError("publication gate")
        if self.boundary == "before":
            os.kill(os.getpid(), signal.SIGKILL)
        with (self.directory / "candidate").open("xb") as f:
            f.write(PAYLOAD)
            f.flush()
            os.fsync(f.fileno())
        self._sync_directory()
        if self.boundary == "after":
            os.kill(os.getpid(), signal.SIGKILL)

    def _sync_directory(self):
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def published_identity(self, plan):
        self.on_verify()
        path = self.directory / "candidate"
        if not path.is_file():
            return None
        with path.open("rb") as f:
            payload = f.read()
            os.fsync(f.fileno())
        self._sync_directory()
        return hashlib.sha256(payload).hexdigest()


def worker(journal, assets, boundary, entered, resume):
    tx = Transaction(History(journal, A), DiskFixture(assets, boundary, entered, resume))
    tx.execute(tx.plan(B, expected_head=ZERO))


class RecoveryTests(unittest.TestCase):
    def test_real_process_death_before_and_after_durable_publication(self):
        for boundary in ("before", "after"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                journal, assets = root/"journal", root/"assets"
                journal.mkdir()
                assets.mkdir()
                h = History(journal, A)
                backend = DiskFixture(assets)
                tx = Transaction(h, backend)
                ctx = mp.get_context("spawn")
                entered, resume = ctx.Event(), ctx.Event()
                p = ctx.Process(target=worker, args=(journal, assets, boundary, entered, resume))
                p.start()
                try:
                    self.assertTrue(entered.wait(5))
                    with self.assertRaises(BlockingIOError):
                        tx.status()
                    with self.assertRaises(BlockingIOError):
                        tx.reconcile_publication(expected_head=h.state().head)
                    resume.set()
                    p.join(5)
                    self.assertFalse(p.is_alive())
                    self.assertEqual(p.exitcode, -signal.SIGKILL)
                finally:
                    if p.is_alive():
                        p.kill()
                    p.join(5)
                head = h.state().head
                self.assertEqual(h.state().phase, "publish_intent")
                self.assertEqual(h.state().known_good, A)
                self.assertEqual(len(h.read()), 3)
                if boundary == "before":
                    with self.assertRaises(InvalidJournal):
                        tx.reconcile_publication(expected_head=head)
                    self.assertEqual(len(h.read()), 3)
                else:
                    new_head = tx.reconcile_publication(expected_head=head)
                    self.assertEqual(h.state().head, new_head)
                    self.assertEqual(h.state().phase, "published")
                    with self.assertRaises(InvalidJournal):
                        tx.reconcile_publication(expected_head=head)
                    self.assertEqual(len(h.read()), 4)
                self.assertEqual(backend.publish_calls, 0)

    def test_reconciliation_rejects_wrong_identity_stale_head_or_boot_change(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            journal, assets = root/"journal", root/"assets"
            journal.mkdir()
            assets.mkdir()
            h = History(journal, A)
            backend = DiskFixture(assets)
            tx = Transaction(h, backend)
            head = ZERO
            for phase in ("prepared", "staged", "publish_intent"):
                head = h.append(A, B, phase, expected_hash=head)
            candidate = assets/"candidate"
            candidate.write_bytes(b"wrong")
            with self.assertRaises(InvalidJournal):
                tx.reconcile_publication(expected_head=head)
            candidate.write_bytes(PAYLOAD)
            with self.assertRaises(InvalidJournal):
                tx.reconcile_publication(expected_head=ZERO)
            backend.observation = Observation(B, BootState.EXHAUSTED)
            with self.assertRaises(InvalidJournal):
                tx.reconcile_publication(expected_head=head)
            backend.observation = Observation(A, BootState.CLEAN)
            backend.on_verify = lambda: setattr(backend, "observation", Observation(B, BootState.COUNTED))
            with self.assertRaises(InvalidJournal):
                tx.reconcile_publication(expected_head=head)
            self.assertEqual(len(h.read()), 3)
            self.assertEqual(backend.publish_calls, 0)

    def test_counted_candidate_reconciliation_never_confirms_or_republishes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            journal, assets = root/"journal", root/"assets"
            journal.mkdir()
            assets.mkdir()
            h = History(journal, A)
            backend = DiskFixture(assets)
            tx = Transaction(h, backend)
            head = ZERO
            for phase in ("prepared", "staged", "publish_intent"):
                head = h.append(A, B, phase, expected_hash=head)
            backend.observation = Observation(B, BootState.COUNTED)
            with self.assertRaises(InvalidJournal):
                tx.reconcile_publication(expected_head=head)
            (assets/"candidate").write_bytes(PAYLOAD)
            for obs in (Observation(A, BootState.COUNTED), Observation(B, BootState.CLEAN),
                        Observation(B, BootState.CONFIRMED)):
                backend.observation = obs
                with self.assertRaises(InvalidJournal):
                    tx.reconcile_publication(expected_head=head)
            backend.observation = Observation(B, BootState.COUNTED)
            self.assertEqual(tx.reconcile_publication(expected_head=head), h.state().head)
            self.assertEqual(h.state().phase, "published")
            self.assertEqual(h.state().known_good, A)
            self.assertEqual(tx.status().recommendation, "await_health")
            self.assertEqual(backend.publish_calls, 0)
