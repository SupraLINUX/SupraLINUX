import tempfile
import unittest
from dataclasses import replace
from deployment_admission import prepare, begin
from deployment_history import History
from deployment_journal import ZERO, InvalidJournal
from deployment_status import BootState, Observation

A,B,C,D = (x*64 for x in "abcd")


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h=History(tmp.name,A)
        self.obs=Observation(A,BootState.CLEAN)

    def test_prepare_is_read_only_and_begin_records_once(self):
        p=prepare(self.h,self.obs,B,expected_head=ZERO)
        self.assertEqual(self.h.read(),[])
        self.assertEqual((p.schema,p.previous,p.candidate,p.expected_head),(1,A,B,ZERO))
        head=begin(self.h,self.obs,p)
        self.assertEqual(self.h.state().head,head)
        self.assertEqual(self.h.state().phase,"prepared")
        with self.assertRaises(InvalidJournal):
            begin(self.h,self.obs,p)
        self.assertEqual(len(self.h.read()),1)

    def test_changed_observation_and_forged_plan_rejected(self):
        p=prepare(self.h,self.obs,B,expected_head=ZERO)
        for obs,plan in ((Observation(C,BootState.CLEAN),p),
                         (self.obs,replace(p,previous=C)),
                         (self.obs,replace(p,schema=2))):
            with self.assertRaises(InvalidJournal):
                begin(self.h,obs,plan)
        self.assertEqual(self.h.read(),[])

    def test_active_transaction_and_reused_identity_rejected(self):
        p=prepare(self.h,self.obs,B,expected_head=ZERO)
        head=begin(self.h,self.obs,p)
        with self.assertRaises(InvalidJournal):
            prepare(self.h,self.obs,C,expected_head=head)
        head=self.h.append(A,B,"aborted",expected_hash=head)
        for candidate in (A,B,"invalid"):
            with self.assertRaises(InvalidJournal):
                prepare(self.h,self.obs,candidate,expected_head=head)
        self.assertEqual(prepare(self.h,self.obs,C,expected_head=head).previous,A)

    def test_latest_confirmed_base_and_stale_plan(self):
        head=begin(self.h,self.obs,prepare(self.h,self.obs,B,expected_head=ZERO))
        for phase in ("staged","publish_intent","published","confirmed"):
            head=self.h.append(A,B,phase,expected_hash=head)
        obs=Observation(B,BootState.CLEAN)
        p=prepare(self.h,obs,C,expected_head=head)
        self.assertEqual(p.previous,B)
        begin(self.h,obs,prepare(self.h,obs,D,expected_head=head))
        with self.assertRaises(InvalidJournal):
            begin(self.h,obs,p)
        self.assertEqual(self.h.state().active_candidate,D)
