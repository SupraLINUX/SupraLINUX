"""Lab-only Arch guest journal. Actual EFI/health evidence is checked by
the caller before invoking this module; filenames alone cannot authorize health."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

from deployment_journal import Journal, ZERO, digest, recovery_action
from entry_publication import EntryPublication, identity, read_regular, sync_directory
from fat_barrier import sync_published

PREVIOUS="supra-immutable-staged.conf"
CANDIDATE="supra-immutable-layer+2.conf"
TRIAL="supra-immutable-layer+1-1.conf"
GOOD="supra-immutable-layer.conf"
EXHAUSTED="supra-immutable-layer+0-2.conf"

def emit(line):
    with os.fdopen(3,"w",closefd=False) as serial:
        print(line,file=serial,flush=True)

def check(ok,msg):
    if not ok:
        raise ValueError(msg)

def observe(directory,previous,candidate,name):
    names={p.name for p in directory.iterdir() if not p.name.startswith(".pending-")}
    check(names=={PREVIOUS,name},"Unexpected firmware entry inventory")
    check(read_regular(directory/PREVIOUS)==previous,"Previous entry changed")
    check(read_regular(directory/name)==candidate,"Candidate entry changed")
    sync_published(directory,candidate,name)

def main():
    mode,step=sys.argv[1:]
    check(mode in ("before","after","reject") and step in ("previous","trial","confirm","persist","exhausted","rollback"),"Invalid lab mode")
    previous=Path("/lab/previous.conf").read_bytes()
    candidate=Path("/lab/candidate.conf").read_bytes()
    assets=json.loads(Path("/lab/assets.json").read_text())
    for name in ("vmlinuz-linux-lts","initramfs-linux-lts.img"):
        with (Path("/esp")/name).open("rb") as f:
            check(hashlib.file_digest(f,"sha256").hexdigest()==assets[name],"Boot asset changed")
    directory=Path("/esp/loader/entries")
    pub=EntryPublication(directory,previous,candidate,previous_name=PREVIOUS,candidate_name=CANDIDATE)
    path=Path("/state/supra-journal")
    ids=(identity(previous),identity(candidate))
    if step=="previous" and not path.exists():
        check(pub.observe()=="previous","Unexpected initial entries")
        path.mkdir()
        sync_directory(path.parent)
        j=Journal(path)
        head=ZERO
        for phase in ("prepared","staged","publish_intent"):
            head=j.append(*ids,phase,expected_hash=head)
        def checkpoint(name):
            if name=="after_entry_sync":
                sync_published(directory,candidate,CANDIDATE)
            if (mode,name) in (("before","before_entry_rename"),("after","after_entry_sync"),("reject","after_entry_sync")):
                emit("SUPRA_GUEST_PUBLISH_"+("AFTER" if mode=="reject" else mode.upper()))
                while True:
                    time.sleep(1)
        pub.publish(j,checkpoint)
        raise ValueError("Interruption checkpoint not taken")
    j=Journal(path)
    records=j.read()
    check(records and all((x["previous"],x["candidate"])==ids for x in records),"Journal identity mismatch")
    phase=records[-1]["phase"]
    if step=="previous":
        check(mode=="before" and phase=="publish_intent" and pub.observe()=="previous","Unexpected previous recovery")
        check(pub.reconcile(j)=="inspect_unpublished_stage","Unexpected recovery action")
        def barrier(name):
            if name=="after_entry_sync":
                sync_published(directory,candidate,CANDIDATE)
        pub.publish(j,barrier)
        check(pub.reconcile(j)=="record_observed_publication","Publication not reconciled")
    elif step=="trial":
        observe(directory,previous,candidate,TRIAL)
        if mode in ("after","reject"):
            check(phase=="publish_intent","Expected interrupted publication intent")
            # Real EFI LoaderBootCountPath and booted role were checked by
            # caller; firmware has already decremented the counted entry.
            check(recovery_action(records,"counted_candidate")=="record_observed_publication","Unexpected recovery action")
            j.append(*ids,"published",expected_hash=digest(records[-1]))
        else:
            check(phase=="published" and recovery_action(records,"counted_candidate")=="await_health","Expected published intent")
    elif step=="exhausted":
        observe(directory,previous,candidate,EXHAUSTED)
        check(mode=="reject" and phase=="published","Unexpected exhausted candidate")
        # The candidate is still executing. Do not claim rollback yet.
    elif step=="rollback":
        observe(directory,previous,candidate,EXHAUSTED)
        check(mode=="reject","Unexpected fallback")
        if phase=="published":
            check(recovery_action(records,"exhausted_fallback")=="record_rollback","Wrong fallback action")
            j.append(*ids,"rolled_back",expected_hash=digest(records[-1]))
        else:
            check(phase=="rolled_back" and recovery_action(records,"exhausted_fallback")=="terminal_consistent","Wrong terminal fallback")
    elif step=="confirm":
        observe(directory,previous,candidate,GOOD)
        check(phase=="published" and recovery_action(records,"confirmed_candidate")=="record_confirmed","Unexpected confirmation")
        j.append(*ids,"confirmed",expected_hash=digest(records[-1]))
    else:
        observe(directory,previous,candidate,GOOD)
        check(phase=="confirmed" and recovery_action(records,"confirmed_candidate")=="terminal_consistent","Terminal mismatch")
    records=j.read()
    expected="published" if step in ("previous","trial","exhausted") else ("rolled_back" if step=="rollback" else "confirmed")
    check(records[-1]["phase"]==expected,"Wrong final phase")
    emit("SUPRA_ARCH_JOURNAL_REPORT="+json.dumps({"mode":mode,"step":step,"journal":records,
        "asset_sha256":assets,"production_atomic_activation_verified":False,
        "physical_power_loss_verified":False},sort_keys=True))

if __name__=="__main__":
    main()
