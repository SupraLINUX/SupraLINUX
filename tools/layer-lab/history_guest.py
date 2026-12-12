"""Three distinct root identities, single history and ESP, no host writes after initialization."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import tempfile

from deployment_history import History
from deployment_transaction import Transaction
from deployment_journal import InvalidJournal
from release_identity import Anchor,CandidateTrust
from history_negative import verify_negative_destinations
from publication_capacity import require_capacity
from history_capacity import verify_capacity_rejection
from boot_observation import derive
from native_identity import NativeIdentity, capture
from deployment_status import BootState, Observation, snapshot
from entry_publication import identity, read_regular, sync_directory
from fat_barrier import sync_published

ROLES=("staged","layer","layer-next")
NAMES=("supra-history-a.conf","supra-history-b.conf","supra-history-c.conf")
B_COUNT="supra-history-b+2.conf"
B_TRIAL="supra-history-b+1-1.conf"
C_COUNT="supra-history-c+2.conf"
C_TRIAL="supra-history-c+1-1.conf"
C_EXHAUSTED="supra-history-c+0-2.conf"


def check(value, msg):
    if not value: raise ValueError(msg)


class LostPublicationReceipt(Exception):
    """Controlled fault at the durable publication boundary, not power loss."""


def main():
    role,selected,count,status,inventory,action=sys.argv[1:]
    recovery=Path("/lab/signed-recovery").is_file()
    entries=Path("/esp/loader/entries")
    data=[Path("/lab/"+x+".conf").read_bytes() for x in ROLES]
    ids=[identity(x) for x in data]
    expected=json.loads(Path("/lab/inventories.json").read_text())
    check(inventory==expected[role],"Wrong package inventory")
    selected_id=NAMES[ROLES.index(role)]
    check(selected==selected_id,"Wrong EFI selected entry")
    anchor=Anchor(Path("/lab/anchor/trusted.gpg").read_bytes(),
                  Path("/lab/anchor/fingerprint").read_text().strip())
    trust=[CandidateTrust(Path("/lab/releases")/r,anchor) for r in ROLES]
    def verify_release(index,entry=None):
        return trust[index].verify_esp(ids[index],"/esp",expected[ROLES[index]],entry_name=entry)
    def signed_marker(event,receipt):
        with os.fdopen(3,"w",closefd=False) as serial:
            print("SUPRA_HISTORY_SIGNED="+json.dumps({"event":event,**receipt},sort_keys=True),file=serial,flush=True)
    # Verify current destination before any journal append or native bless.
    # After bless, the counted name has been renamed to its stable name.
    boot_entry=selected_id if count=="none" or action=="confirm" else Path(count).name
    signed_marker("boot",verify_release(ROLES.index(role),boot_entry))
    path=Path("/state/supra-history")
    if not path.exists():
        check(role=="staged","History absent on candidate")
        path.mkdir()
        sync_directory(path.parent)
    h=History(path,ids[0])
    def observe(names):
        check(set(p.name for p in entries.iterdir())==set(names),"Unexpected ESP inventory")
        for name,index in names.items():
            check(read_regular(entries/name)==data[index],"BLS bytes changed")
    def actual_observation():
        records=h.read()
        latest=records[-1]["candidate"] if records else None
        live, payloads=capture(4,NativeIdentity(selected,count),
                              lambda:{p.name:read_regular(p) for p in entries.iterdir()})
        result=derive(booted=ids[ROLES.index(role)],selected=live.selected,count_path=live.count_path,
                      native=status,entries=payloads,
                      latest_candidate=latest,health_validated=(action=="confirm"))
        with os.fdopen(3,"w",closefd=False) as serial:
            print("SUPRA_HISTORY_EFI_SAMPLE="+json.dumps({
                  "selected":live.selected,"count":live.count_path,
                  "assessment":result.assessment.value,"head":h.state().head},
                  sort_keys=True),file=serial,flush=True)
        return result
    def report_status(label, assessment, recommendation, idle=False, exhausted=None):
        # Only called after the corresponding role, EFI count, native status
        # and exact on-disk BLS inventory have been checked. The shell already
        # verified immutable root, inventory and failed units. This is the
        # history fixture's health policy, not production service health.
        obs=actual_observation()
        check(obs==Observation(ids[ROLES.index(role)],assessment,exhausted),"Derived observation differs")
        projected=snapshot(h,obs)
        check(projected.recommendation==recommendation and projected.idle_consistent==idle,
              "Unexpected deployment status "+label)
        with os.fdopen(3,"w",closefd=False) as serial:
            print("SUPRA_HISTORY_STATUS="+json.dumps({"label":label,
                  "assessment":assessment.value,"exhausted_candidate":exhausted,
                  "projection":asdict(projected)},sort_keys=True),file=serial,flush=True)
        return projected.journal_head
    def transaction_marker(event,previous,candidate):
        with os.fdopen(3,"w",closefd=False) as serial:
            print("SUPRA_HISTORY_TRANSACTION="+json.dumps({
                "event":event,"previous":ids[previous],"candidate":ids[candidate],
                "head":h.state().head},sort_keys=True),file=serial,flush=True)
    def publish(previous,candidate,name,head):
        before={NAMES[i]:i for i in range(previous+1)}
        after=dict(before)
        after[name]=candidate
        def marker(event):
            transaction_marker(event,previous,candidate)
        class Backend:
            def observe(self):
                # Recheck exact ESP inventory and payloads on every sample.
                # EFI/root/native values were checked by the enclosing guest
                # shell in this same quiescent boot, not authenticated IPC.
                observe(before)
                return actual_observation()
            def stage(self,plan):
                check((plan.previous,plan.candidate)==(ids[previous],ids[candidate]),
                      "Wrong transaction identities")
                # Root snapshots and boot assets were prepared and checked
                # before this fixture runs. This stage verifies candidate
                # bytes, not a new package install or general root builder.
                check(Path("/lab/"+ROLES[candidate]+".conf").read_bytes()==data[candidate],
                      "Prepared candidate bytes changed")
                observe(before)
                marker("stage_verified")
            def publish(self,plan):
                observe(before)
                check(not (entries/name).exists(),"Candidate already exists")
                fd,tmp=tempfile.mkstemp(prefix=".pending-",dir=entries)
                try:
                    with os.fdopen(fd,"wb") as f:
                        f.write(data[candidate]);f.flush();os.fsync(f.fileno())
                    os.rename(tmp,entries/name)
                    sync_published(entries,data[candidate],name)
                finally:
                    if os.path.exists(tmp): os.unlink(tmp)
                marker("entry_synced")
            def published_identity(self,plan):
                observe(after)
                result=identity(read_regular(entries/name))
                signed_marker("published",verify_release(candidate,name))
                marker("publication_verified")
                if recovery and candidate==1:
                    raise LostPublicationReceipt()
                return result
        def authorize(candidate_id):
            check(candidate_id==ids[candidate],"wrong signed candidate")
            # Before publication require signed source and the actual ESP
            # boot assets. Once published also re-read the durable entry.
            exists=(entries/name).exists()
            verify_release(candidate,name if exists else None)
            if not exists:require_capacity(entries,len(data[candidate]))
        tx=Transaction(h,Backend(),authorize=authorize)
        if recovery and candidate==1:
            verify_capacity_rejection(h,head,tx,ids[candidate],entries,len(data[candidate]))
            observe(before)
        planned=tx.plan(ids[candidate],expected_head=head)
        check(planned.admission.previous==ids[previous],"Wrong admitted base")
        try:
            published=tx.execute(planned)
        except LostPublicationReceipt:
            check(recovery and candidate==1 and h.state().phase=="publish_intent","wrong injected boundary")
            observe(after)
            marker("publication_interrupted")
            return
        check(not recovery or candidate!=1,"missing mandatory interruption")
        check(h.state().head==published and h.state().phase=="published","Publication not recorded")
        marker("journal_published")
    def reconcile_b(head):
        # No stage/publish operation is allowed during reconciliation.
        # Check the actual counted name and sync it again; no cached receipt.
        class Backend:
            def observe(self):
                observe({NAMES[0]:0,B_TRIAL:1})
                return actual_observation()
            def stage(self,plan):
                raise ValueError("recovery attempted to restage")
            def publish(self,plan):
                raise ValueError("recovery attempted to republish")
            def published_identity(self,plan):
                check((plan.previous,plan.candidate)==(ids[0],ids[1]),"wrong recovery identities")
                observe({NAMES[0]:0,B_TRIAL:1})
                sync_published(entries,data[1],B_TRIAL)
                signed_marker("reconciled",verify_release(1,B_TRIAL))
                transaction_marker("reconciliation_verified",0,1)
                return identity(read_regular(entries/B_TRIAL))
        backend=Backend()
        # A cryptographically valid envelope under an untrusted signer pin
        # must be rejected during actual counted-boot reconciliation.
        wrong="0"*40 if anchor.fingerprint!="0"*40 else "1"*40
        bad=CandidateTrust(Path("/lab/releases/layer"),Anchor(anchor.keyring,wrong))
        before=h.read()
        def reject(candidate):
            bad.verify_esp(candidate,"/esp",expected["layer"],entry_name=B_TRIAL)
        try:
            Transaction(h,backend,authorize=reject).reconcile_publication(expected_head=head)
        except InvalidJournal as exc:
            check(str(exc)=="release signer not pinned","unexpected rejection reason")
        else:
            raise ValueError("untrusted signer admitted during recovery")
        check(h.read()==before and h.state().head==head,"rejected recovery changed history")
        observe({NAMES[0]:0,B_TRIAL:1})
        transaction_marker("reconciliation_rejected",0,1)
        # Negative checks operate only on this disposable, already booted
        # VM's ESP. Restore and verify exact bytes before proceeding.
        verify_negative_destinations(h,head,trust[1],ids[1],expected["layer"],B_TRIAL)
        observe({NAMES[0]:0,B_TRIAL:1})
        def authorize(candidate):
            check(candidate==ids[1],"wrong recovery candidate")
            verify_release(1,B_TRIAL)
        published=Transaction(h,backend,authorize=authorize).reconcile_publication(expected_head=head)
        check(h.state().head==published and h.state().phase=="published","recovery did not record publication")
        transaction_marker("journal_reconciled",0,1)
    state=h.state()
    a,b,c=NAMES
    if action=="confirm":
        check(role=="layer" and count=="/loader/entries/"+B_TRIAL and status=="good" and state.phase=="published" and state.transactions==1,"Wrong native confirmation")
        observe({a:0,b:1})
        sync_published(entries,data[1],b)
        head=report_status("before-confirm-b",BootState.CONFIRMED,"record_confirmed")
        h.append(ids[0],ids[1],"confirmed",expected_hash=head)
        report_status("after-confirm-b",BootState.CONFIRMED,"terminal_consistent",True)
        step="confirm_b"
    elif action=="observe":
        if role=="staged":
            check(count=="none" and status=="clean" and state.transactions==0,"Unexpected old fallback")
            observe({a:0})
            head=report_status("before-publish-b",BootState.CLEAN,"no_transaction",True)
            publish(0,1,B_COUNT,head)
            step="publish_b"
        elif role=="layer" and count=="/loader/entries/"+B_TRIAL:
            check(status=="indeterminate" and state.transactions==1 and state.phase==("publish_intent" if recovery else "published"),"Unexpected B trial")
            observe({a:0,B_TRIAL:1})
            if recovery:
                head=report_status("before-reconcile-b",BootState.COUNTED,"record_observed_publication")
                reconcile_b(head)
            report_status("trial-b",BootState.COUNTED,"await_health")
            step="trial_b"
        elif role=="layer" and count=="none":
            check(status=="clean" and state.known_good==ids[1],"B not confirmed")
            if recovery:
                check(state.transactions==1 and state.phase=="confirmed","wrong recovered terminal state")
                observe({a:0,b:1})
                report_status("persist-b",BootState.CLEAN,"terminal_consistent",True)
                step="persist_b"
            elif state.transactions==1:
                check(state.phase=="confirmed","Unexpected B terminal state")
                observe({a:0,b:1})
                head=report_status("before-publish-c",BootState.CLEAN,"terminal_consistent",True)
                publish(1,2,C_COUNT,head)
                step="publish_c"
            else:
                observe({a:0,b:1,C_EXHAUSTED:2})
                if state.phase=="published":
                    head=report_status("before-rollback-c",BootState.FALLBACK,"record_rollback",exhausted=ids[2])
                    h.append(ids[1],ids[2],"rolled_back",expected_hash=head)
                    report_status("after-rollback-c",BootState.FALLBACK,"terminal_consistent",True,ids[2])
                    step="rollback_c"
                else:
                    check(state.phase=="rolled_back","Unexpected terminal state")
                    report_status("persist-b",BootState.FALLBACK,"terminal_consistent",True,ids[2])
                    step="persist_b"
        elif role=="layer-next":
            check(state.transactions==2 and state.phase=="published" and state.known_good==ids[1],"Wrong C transaction")
            if count=="/loader/entries/"+C_TRIAL:
                check(status=="indeterminate","Wrong C trial")
                observe({a:0,b:1,C_TRIAL:2})
                report_status("trial-c",BootState.COUNTED,"await_health")
                step="trial_c"
            else:
                check(count=="/loader/entries/"+C_EXHAUSTED and status=="dirty","Wrong exhausted C")
                observe({a:0,b:1,C_EXHAUSTED:2})
                report_status("exhausted-c",BootState.EXHAUSTED,"await_fallback")
                step="exhausted_c"
            # Deliberate lab rejection, not an assessment of package health.
        else: raise ValueError("Unexpected boot")
    else: raise ValueError("Unknown action")
    with os.fdopen(3,"w",closefd=False) as serial:
        print("SUPRA_HISTORY_REPORT="+json.dumps({"step":step,"role":role,"selected":selected,"count":count,
              "status":status,"inventory":inventory,"known_good":h.state().known_good,
              "records":h.read()},sort_keys=True),file=serial,flush=True)


if __name__=="__main__": main()
