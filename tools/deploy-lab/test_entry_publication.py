import multiprocessing as mp
import os
from pathlib import Path
import signal
import tempfile
import unittest

from deployment_journal import Journal, ZERO, InvalidJournal
from entry_publication import EntryPublication, identity


PREVIOUS = b"title Previous\nlinux /previous/vmlinuz\n"
CANDIDATE = b"title Candidate\nlinux /candidate/vmlinuz\n"


def interrupted(state, entries, boundary):
    def checkpoint(name):
        if name == boundary:
            os.kill(os.getpid(), signal.SIGKILL)
    EntryPublication(entries, PREVIOUS, CANDIDATE).publish(Journal(state), checkpoint)


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state, self.entries = root / "state", root / "entries"
        self.state.mkdir()
        self.entries.mkdir()
        self.previous = self.entries / "supra-previous.conf"
        self.previous.write_bytes(PREVIOUS)
        self.journal = Journal(self.state)
        self.publisher = EntryPublication(self.entries, PREVIOUS, CANDIDATE)

    def intent(self):
        head = ZERO
        for phase in ("prepared", "staged", "publish_intent"):
            head = self.journal.append(identity(PREVIOUS), identity(CANDIDATE),
                                       phase, expected_hash=head)

    def interrupt(self, boundary):
        self.intent()
        child = mp.Process(target=interrupted, args=(self.state, self.entries, boundary))
        child.start()
        child.join(5)
        if child.is_alive():
            child.kill()
            child.join()
            self.fail("Publication child timed out")
        self.assertEqual(child.exitcode, -signal.SIGKILL)
        self.assertEqual(self.journal.read()[-1]["phase"], "publish_intent")
        self.assertEqual(self.previous.read_bytes(), PREVIOUS)

    def test_before_rename_candidate_invisible_then_retry(self):
        self.interrupt("before_entry_rename")
        self.assertEqual(self.publisher.reconcile(self.journal), "inspect_unpublished_stage")
        self.publisher.publish(self.journal)
        self.assertEqual(self.publisher.reconcile(self.journal), "record_observed_publication")
        self.assertEqual(self.journal.read()[-1]["phase"], "published")

    def test_after_sync_reconcile_without_rewriting(self):
        self.interrupt("after_entry_sync")
        candidate = self.entries / "supra-candidate+2.conf"
        before = candidate.stat()
        self.assertEqual(candidate.read_bytes(), CANDIDATE)
        self.assertEqual(self.publisher.reconcile(self.journal), "record_observed_publication")
        self.assertEqual(candidate.stat().st_ino, before.st_ino)
        self.assertEqual(candidate.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.journal.read()[-1]["phase"], "published")

    def test_ambiguous_observations_fail_closed(self):
        self.intent()
        candidate = self.entries / "supra-candidate+2.conf"
        candidate.write_bytes(b"corrupt")
        self.assertEqual(self.publisher.reconcile(self.journal), "manual_review")
        candidate.unlink()
        self.previous.write_bytes(b"wrong")
        self.assertEqual(self.publisher.reconcile(self.journal), "manual_review")
        with self.assertRaises(InvalidJournal):
            self.publisher.publish(self.journal)
        self.assertEqual(self.journal.read()[-1]["phase"], "publish_intent")

    def test_no_intent_or_wrong_identity_rejected(self):
        with self.assertRaises(InvalidJournal):
            self.publisher.publish(self.journal)
        self.intent()
        wrong = EntryPublication(self.entries, PREVIOUS, b"other candidate")
        with self.assertRaises(InvalidJournal):
            wrong.reconcile(self.journal)
        self.assertEqual(self.publisher.observe(), "previous")
