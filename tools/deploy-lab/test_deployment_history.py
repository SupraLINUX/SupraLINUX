import multiprocessing as mp
import os
from pathlib import Path
import signal
import tempfile
import unittest

from deployment_history import History, inspect
from deployment_journal import InvalidJournal, ZERO, digest

A, B, C, D, E = (x*64 for x in "abcde")


def add(history, previous, candidate, phases, head):
    for phase in phases:
        head = history.append(previous, candidate, phase, expected_hash=head)
    return head


def interrupted(directory, head, boundary):
    def checkpoint(name):
        if name == boundary:
            os.kill(os.getpid(), signal.SIGKILL)
    History(directory, A).append(B, C, "prepared", expected_hash=head, checkpoint=checkpoint)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.history = History(tmp.name, A)

    def confirmed(self):
        return add(self.history, A, B, ("prepared","staged","publish_intent","published","confirmed"), ZERO)

    def test_confirm_rollback_abort_then_confirm_retains_all_history(self):
        head = self.confirmed()
        prefix = [p.read_bytes() for p in sorted(self.directory.glob("*.json"))]
        head = add(self.history, B, C, ("prepared","staged","publish_intent","published","rolled_back"), head)
        self.assertEqual(self.history.state().known_good, B)
        self.assertEqual(self.history.recommend("exhausted_fallback"), "terminal_consistent")
        head = add(self.history, B, D, ("prepared","aborted"), head)
        self.assertEqual(self.history.state().known_good, B)
        self.assertEqual(self.history.recommend("previous"), "terminal_consistent")
        head = add(self.history, B, E, ("prepared","staged","publish_intent","published","confirmed"), head)
        state = self.history.state()
        self.assertEqual((state.known_good,state.transactions,state.head,state.active_candidate,state.phase),(E,4,head,None,"confirmed"))
        self.assertEqual(len(self.history.read()),17)
        self.assertEqual([p.read_bytes() for p in sorted(self.directory.glob("*.json"))[:5]],prefix)
        self.assertEqual(History(self.directory,A).state(),state)
        self.assertEqual(self.history.recommend("confirmed_candidate"),"terminal_consistent")

    def test_branch_stale_and_reuse_rejected_without_mutation(self):
        head = self.confirmed()
        for previous,candidate,expected in ((A,C,head),(B,A,head),(B,B,head),(B,C,ZERO)):
            with self.assertRaises(InvalidJournal):
                self.history.append(previous,candidate,"prepared",expected_hash=expected)
        self.assertEqual(len(self.history.read()),5)
        head = self.history.append(B,C,"prepared",expected_hash=head)
        self.assertEqual(self.history.state().active_candidate,C)
        with self.assertRaises(InvalidJournal):
            self.history.append(B,D,"prepared",expected_hash=head)
        head = self.history.append(B,C,"aborted",expected_hash=head)
        with self.assertRaises(InvalidJournal):
            self.history.append(B,C,"prepared",expected_hash=head)
        with self.assertRaises(InvalidJournal):
            History(self.directory,D).read()

    def test_second_transaction_process_death_at_each_publication_boundary(self):
        for boundary, count in (("file_synced",5),("renamed",6),("directory_synced",6)):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory:
                h = History(directory,A)
                head = add(h,A,B,("prepared","staged","publish_intent","published","confirmed"),ZERO)
                p = mp.Process(target=interrupted,args=(directory,head,boundary))
                p.start()
                p.join(5)
                if p.is_alive():
                    p.kill()
                    p.join()
                self.assertEqual(p.exitcode,-signal.SIGKILL)
                recovered = History(directory,A)
                self.assertEqual(len(recovered.read()),count)
                self.assertEqual(recovered.state().known_good,B)
                if count==5:
                    recovered.append(B,C,"prepared",expected_hash=head)
                head = recovered.state().head
                self.assertEqual(recovered.recommend("previous"),"retain_previous")
                add(recovered,B,C,("staged","publish_intent","published","rolled_back"),head)
                self.assertEqual(recovered.state().known_good,B)
                self.assertEqual(recovered.state().transactions,2)

    def test_chain_detects_removed_middle_record_and_changed_genesis(self):
        head = self.confirmed()
        add(self.history,B,C,("prepared","staged"),head)
        records = self.history.read()
        with self.assertRaises(InvalidJournal):
            inspect(records[:4]+records[5:],A)
        with self.assertRaises(InvalidJournal):
            inspect(records,B)
        self.assertEqual(digest(records[-1]),self.history.state().head)
