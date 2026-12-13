"""Actual detached signature tests; keys exist only in temporary lab homes."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from deployment_history import History
from deployment_journal import InvalidJournal,ZERO
from deployment_transaction import Transaction
from release_identity import Anchor,CandidateTrust,FILES,canonical
from test_deployment_reconciliation import A,B,PAYLOAD,DiskFixture


class SignedCandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(prefix="supra-test-signing-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.home=Path(cls.tmp.name)
        cls.addClassCleanup(lambda: subprocess.run(
            ["/usr/bin/gpgconf","--homedir",str(cls.home),"--kill","all"],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,check=False))
        cls.signers=[]
        for uid in ("Supra ephemeral lab A","Supra ephemeral lab B"):
            cls.gpg("--quick-generate-key",uid,"ed25519","sign","0")
            info=cls.gpg("--with-colons","--list-keys",uid).decode("ascii")
            cls.signers.append(next(line.split(":")[9] for line in info.splitlines() if line.startswith("fpr:")))
        # Include both keys deliberately. A correct cryptographic signature
        # by another key in this keyring must still fail the fingerprint pin.
        cls.anchor=Anchor(cls.gpg("--export",*cls.signers),cls.signers[0])

    @classmethod
    def gpg(cls,*args):
        return subprocess.run(["/usr/bin/gpg","--homedir",str(cls.home),"--batch",
                               "--pinentry-mode","loopback","--passphrase","",*args],
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,timeout=15,check=True).stdout

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.bundle=root/"bundle"
        self.bundle.mkdir()
        journal=root/"journal"
        journal.mkdir()
        assets=root/"assets"
        assets.mkdir()
        self.h=History(journal,A)
        self.backend=DiskFixture(assets)
        self.trust=CandidateTrust(self.bundle,self.anchor)
        self.tx=Transaction(self.h,self.backend,authorize=self.trust)
        for name,data in zip(FILES,(PAYLOAD,b"kernel fixture",b"initrd fixture",b"package 1\n"),strict=True):
            (self.bundle/name).write_bytes(data)
        self.manifest={"schema":1,"channel":"lab","candidate":B,"assets":{
            n:{"sha256":hashlib.sha256((self.bundle/n).read_bytes()).hexdigest(),
               "size":(self.bundle/n).stat().st_size} for n in FILES}}
        self.sign()

    def sign(self,signer=0):
        manifest=self.bundle/"manifest.json"
        manifest.write_bytes(canonical(self.manifest))
        self.gpg("--yes","--local-user",self.signers[signer],"--output",
                 str(self.bundle/"manifest.sig"),"--detach-sign",str(manifest))

    def test_signed_release_admitted_and_published(self):
        plan=self.tx.plan(B,expected_head=ZERO)
        head=self.tx.execute(plan)
        self.assertEqual(self.h.state().head,head)
        self.assertEqual(self.h.state().phase,"published")
        self.assertEqual(self.h.state().known_good,A)
        self.assertEqual(self.backend.publish_calls,1)

    def test_unsigned_wrong_signer_and_wrong_candidate_never_admitted(self):
        sig=self.bundle/"manifest.sig"
        sig.unlink()
        with self.assertRaises(InvalidJournal): self.tx.plan(B,expected_head=ZERO)
        self.sign(1)
        with self.assertRaises(InvalidJournal): self.tx.plan(B,expected_head=ZERO)
        self.sign()
        with self.assertRaises(InvalidJournal): self.tx.plan("c"*64,expected_head=ZERO)
        (self.bundle/"manifest.json").write_bytes(b"{}")
        with self.assertRaises(InvalidJournal): self.tx.plan(B,expected_head=ZERO)
        self.assertEqual(self.h.read(),[])
        self.assertEqual(self.backend.publish_calls,0)

    def test_valid_signature_cannot_hide_changed_artifact_or_schema(self):
        kernel=self.bundle/"vmlinuz"
        kernel.write_bytes(b"changed")
        with self.assertRaises(InvalidJournal): self.tx.plan(B,expected_head=ZERO)
        kernel.write_bytes(b"kernel fixture")
        self.manifest["channel"]="stable"
        self.sign()
        with self.assertRaises(InvalidJournal): self.tx.plan(B,expected_head=ZERO)
        self.manifest["channel"]="lab"
        self.sign()
        kernel.unlink()
        kernel.symlink_to(self.bundle/"initrd.img")
        with self.assertRaises(InvalidJournal): self.tx.plan(B,expected_head=ZERO)
        self.assertEqual(self.h.read(),[])

    def test_recheck_before_begin_and_after_stage(self):
        plan=self.tx.plan(B,expected_head=ZERO)
        kernel=self.bundle/"vmlinuz"
        kernel.write_bytes(b"changed")
        with self.assertRaises(InvalidJournal): self.tx.execute(plan)
        self.assertEqual(self.h.read(),[])
        kernel.write_bytes(b"kernel fixture")
        stage=self.backend.stage
        def changed(p):
            stage(p)
            kernel.write_bytes(b"changed in stage")
        self.backend.stage=changed
        with self.assertRaises(InvalidJournal): self.tx.execute(plan)
        self.assertEqual(self.h.state().phase,"prepared")
        self.assertEqual(self.backend.publish_calls,0)

    def test_recovery_cannot_record_untrusted_candidate(self):
        head=ZERO
        for phase in ("prepared","staged","publish_intent"):
            head=self.h.append(A,B,phase,expected_hash=head)
        (self.backend.directory/"candidate").write_bytes(PAYLOAD)
        self.sign(1)
        with self.assertRaises(InvalidJournal): self.tx.reconcile_publication(expected_head=head)
        self.assertEqual(self.h.state().phase,"publish_intent")
        self.sign()
        result=self.tx.reconcile_publication(expected_head=head)
        self.assertEqual(self.h.state().head,result)
        self.assertEqual(self.h.state().phase,"published")
        self.assertEqual(self.backend.publish_calls,0)

    def test_signed_destination_boot_assets_and_counted_entry(self):
        esp=self.bundle.parent/"esp"
        entries=esp/"loader"/"entries"
        entries.mkdir(parents=True)
        for name,source in (("vmlinuz-linux-lts","vmlinuz"),("initramfs-linux-lts.img","initrd.img")):
            (esp/name).write_bytes((self.bundle/source).read_bytes())
        inv=self.manifest["assets"]["inventory.txt"]["sha256"]
        first=self.trust.verify_esp(B,esp,inv)
        self.assertIsNone(first["entry"])
        counted="supra-history-b+1-1.conf"
        target=entries/counted
        with self.assertRaises(InvalidJournal): self.trust.verify_esp(B,esp,inv,entry_name=counted)
        target.write_bytes(PAYLOAD)
        receipt=self.trust.verify_esp(B,esp,inv,entry_name=counted)
        self.assertEqual(receipt["candidate"],B)
        self.assertEqual(receipt["entry"],counted)
        target.rename(entries/"supra-history-b.conf")
        self.assertEqual(self.trust.verify_esp(B,esp,inv,entry_name="supra-history-b.conf")["candidate"],B)
        for bad in ("../supra-history-b.conf","foreign.conf"):
            with self.assertRaises(InvalidJournal): self.trust.verify_esp(B,esp,inv,entry_name=bad)
        with self.assertRaises(InvalidJournal): self.trust.verify_esp(B,esp,"0"*64)
        (entries/"supra-history-b.conf").write_bytes(b"changed BLS")
        with self.assertRaises(InvalidJournal): self.trust.verify_esp(B,esp,inv,entry_name="supra-history-b.conf")
        (esp/"vmlinuz-linux-lts").write_bytes(b"changed destination kernel")
        with self.assertRaises(InvalidJournal): self.trust.verify_esp(B,esp,inv)
        (esp/"vmlinuz-linux-lts").unlink()
        (esp/"vmlinuz-linux-lts").symlink_to(self.bundle/"vmlinuz")
        with self.assertRaises(InvalidJournal): self.trust.verify_esp(B,esp,inv)

    def make_destination(self):
        esp=self.bundle.parent/"esp"
        entries=esp/"loader"/"entries"
        entries.mkdir(parents=True)
        for name,source in (("vmlinuz-linux-lts","vmlinuz"),("initramfs-linux-lts.img","initrd.img")):
            (esp/name).write_bytes((self.bundle/source).read_bytes())
        return esp,entries/"supra-history-b+2.conf",self.manifest["assets"]["inventory.txt"]["sha256"]

    def test_destination_changes_before_begin_and_after_stage_rejected(self):
        esp,target,inv=self.make_destination()
        def authorize(candidate):
            self.trust.verify_esp(candidate,esp,inv,entry_name=target.name if target.exists() else None)
        tx=Transaction(self.h,self.backend,authorize=authorize)
        plan=tx.plan(B,expected_head=ZERO)
        kernel=esp/"vmlinuz-linux-lts"
        kernel.write_bytes(b"changed destination")
        with self.assertRaisesRegex(InvalidJournal,"signed ESP boot asset differs"):
            tx.execute(plan)
        self.assertEqual(self.h.read(),[])
        kernel.write_bytes((self.bundle/"vmlinuz").read_bytes())
        stage=self.backend.stage
        def changed(p):
            stage(p)
            (esp/"initramfs-linux-lts.img").write_bytes(b"changed destination during stage")
        self.backend.stage=changed
        with self.assertRaisesRegex(InvalidJournal,"signed ESP boot asset differs"):
            tx.execute(plan)
        self.assertEqual(self.h.state().phase,"prepared")
        self.assertEqual(self.backend.publish_calls,0)
        self.assertFalse(target.exists())

    def test_destination_changes_after_publication_prevent_journal_advance(self):
        esp,target,inv=self.make_destination()
        def authorize(candidate):
            self.trust.verify_esp(candidate,esp,inv,entry_name=target.name if target.exists() else None)
        tx=Transaction(self.h,self.backend,authorize=authorize)
        plan=tx.plan(B,expected_head=ZERO)
        publish=self.backend.publish
        def changed(p):
            publish(p)
            target.write_bytes(b"invalid actual BLS")
        self.backend.publish=changed
        with self.assertRaisesRegex(InvalidJournal,"signed destination BLS differs"):
            tx.execute(plan)
        self.assertEqual(self.h.state().phase,"publish_intent")
        self.assertEqual(self.backend.publish_calls,1)
        head=self.h.state().head
        with self.assertRaisesRegex(InvalidJournal,"signed destination BLS differs"):
            tx.reconcile_publication(expected_head=head)
        self.assertEqual(self.h.state().head,head)
        target.write_bytes(PAYLOAD)
        tx.reconcile_publication(expected_head=head)
        self.assertEqual(self.h.state().phase,"published")
        self.assertEqual(self.backend.publish_calls,1)
