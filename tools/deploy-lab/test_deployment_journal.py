import json
import multiprocessing as mp
from pathlib import Path
import signal
import tempfile
import unittest
from deployment_journal import Journal, InvalidJournal, ZERO, digest, recovery_action

PREVIOUS, CANDIDATE = "a"*64, "b"*64


def interrupted(directory, expected, boundary):
    def checkpoint(name):
        if name == boundary:
            import os
            os.kill(os.getpid(), signal.SIGKILL)
    Journal(directory).append(PREVIOUS, CANDIDATE, "staged", expected_hash=expected, checkpoint=checkpoint)


def competing(directory, expected, queue):
    try:
        Journal(directory).append(PREVIOUS, CANDIDATE, "staged", expected_hash=expected)
        queue.put("ok")
    except InvalidJournal:
        queue.put("stale")


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.j = Journal(self.tmp.name)

    def add(self, phase, expected):
        return self.j.append(PREVIOUS, CANDIDATE, phase, expected_hash=expected)

    def test_transitions_and_reconciliation(self):
        head = ZERO
        for phase in ("prepared", "staged", "publish_intent", "published"):
            head = self.add(phase, head)
            self.assertEqual(digest(self.j.read()[-1]), head)
            if phase == "publish_intent":
                self.assertEqual(recovery_action(self.j.read(), "counted_candidate"), "record_observed_publication")
                self.assertEqual(recovery_action(self.j.read(), "previous"), "inspect_unpublished_stage")
        self.assertEqual(recovery_action(self.j.read(), "confirmed_candidate"), "record_confirmed")
        self.assertEqual(recovery_action(self.j.read(), "exhausted_fallback"), "record_rollback")
        self.assertEqual(recovery_action(self.j.read(), "previous"), "manual_review")
        with self.assertRaises(InvalidJournal):
            self.add("prepared", head)
        with self.assertRaises(InvalidJournal):
            self.add("confirmed", ZERO)
        head = self.add("confirmed", head)
        self.assertEqual(recovery_action(self.j.read(), "confirmed_candidate"), "terminal_consistent")
        with self.assertRaises(InvalidJournal):
            self.add("rolled_back", head)

    def test_process_death_at_publication_boundaries(self):
        for boundary, expected_count in (("file_synced",1),("renamed",2),("directory_synced",2)):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as d:
                j=Journal(d)
                head=j.append(PREVIOUS,CANDIDATE,"prepared",expected_hash=ZERO)
                proc=mp.Process(target=interrupted,args=(d,head,boundary))
                proc.start()
                proc.join(5)
                if proc.is_alive():
                    proc.kill()
                    proc.join()
                self.assertEqual(proc.exitcode,-signal.SIGKILL)
                records=j.read()
                self.assertEqual(len(records),expected_count)
                if expected_count==1:
                    j.append(PREVIOUS,CANDIDATE,"staged",expected_hash=head)
                j.append(PREVIOUS,CANDIDATE,"publish_intent",expected_hash=digest(j.read()[-1]))
                self.assertEqual(len(j.read()),3)

    def test_concurrent_compare_and_append(self):
        head=self.add("prepared",ZERO)
        q=mp.Queue()
        procs=[mp.Process(target=competing,args=(self.tmp.name,head,q)) for _ in range(2)]
        for p in procs: p.start()
        for p in procs:
            p.join(5)
            if p.is_alive():
                p.kill()
                p.join()
            self.assertEqual(p.exitcode,0)
        self.assertEqual(sorted(q.get(timeout=2) for _ in procs),["ok","stale"])
        self.assertEqual(len(self.j.read()),2)
        q.close()

    def test_corrupt_gap_and_identity_rejected(self):
        head=self.add("prepared",ZERO)
        with self.assertRaises(InvalidJournal):
            self.j.append(PREVIOUS,"c"*64,"staged",expected_hash=head)
        self.add("staged",head)
        path=Path(self.tmp.name)/"00000001.json"
        raw=path.read_bytes()
        path.write_bytes(raw.replace(b"a"*64,b"c"*64))
        with self.assertRaises(InvalidJournal): self.j.read()
        path.write_bytes(raw)
        path.unlink()
        with self.assertRaises(InvalidJournal): self.j.read()

    def test_abort_and_rollback(self):
        for phases, observation in ((("prepared","aborted"),"previous"),
                (("prepared","staged","publish_intent","published","rolled_back"),"exhausted_fallback")):
            with tempfile.TemporaryDirectory() as d:
                j=Journal(d)
                head=ZERO
                for phase in phases:
                    head=j.append(PREVIOUS,CANDIDATE,phase,expected_hash=head)
                self.assertEqual(recovery_action(j.read(),observation),"terminal_consistent")
                self.assertEqual(recovery_action(j.read(),"counted_candidate"),"manual_review")
