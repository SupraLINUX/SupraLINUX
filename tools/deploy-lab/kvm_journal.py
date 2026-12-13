"""Connect the existing journal to the private, powered-off GPT lab disk.
Never receives a block device path. Only the disposable image in this lab.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys

from deployment_journal import Journal, ZERO, digest, recovery_action

OFFSET = 1024*1024
SIZE = 512*1024*1024
CHUNK = 1024*1024


def regular(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected private regular file")
    return path


def identity(lab, role):
    root = regular(lab/"root-identity.sha256").read_text().strip()
    if len(root)!=64 or any(c not in "0123456789abcdef" for c in root):
        raise ValueError("Invalid prepared root identity")
    return hashlib.sha256(root.encode()+b"\0"+regular(lab/f"{role}.conf").read_bytes()).hexdigest()


def append(lab, phase):
    j = Journal(lab/"journal")
    records = j.read()
    return j.append(identity(lab,"staged"), identity(lab,"layer"), phase,
                    expected_hash=digest(records[-1]) if records else ZERO)


def esp_digest(lab):
    source = regular(lab/"esp.fat")
    disk = regular(lab/"disk.raw")
    if source.stat().st_size != SIZE or disk.stat().st_size <= OFFSET+SIZE:
        raise ValueError("Unexpected image layout")
    with source.open("rb") as a, disk.open("rb") as b:
        b.seek(OFFSET)
        h = hashlib.sha256()
        for _ in range(SIZE//CHUNK):
            left,right = a.read(CHUNK),b.read(CHUNK)
            if len(left)!=CHUNK or left!=right:
                raise ValueError("Published ESP differs from prepared image")
            h.update(left)
    return h.hexdigest()


def publish_worker(lab):
    records = Journal(lab/"journal").read()
    if records[-1]["phase"] != "publish_intent":
        raise ValueError("Missing durable intent")
    source,disk = regular(lab/"esp.fat"),regular(lab/"disk.raw")
    if source.stat().st_size != SIZE or disk.stat().st_size <= OFFSET+SIZE:
        raise ValueError("Unexpected image layout")
    with source.open("rb") as a, disk.open("r+b") as b:
        b.seek(OFFSET)
        for _ in range(SIZE//CHUNK):
            data=a.read(CHUNK)
            if len(data)!=CHUNK or b.write(data)!=CHUNK:
                raise ValueError("Incomplete image write")
        b.flush()
        os.fsync(b.fileno())
    # Only this disposable worker is interrupted. No journal publication
    # record is written, so a fresh process must reconcile the observation.
    os.kill(os.getpid(), signal.SIGKILL)


def verify_phase(lab,out,mode,phase):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"layer-lab"))
    from auto_bless_evidence import verify
    prefix=out/f"rootfs-auto-{mode}-{phase}"
    listing=Path(f"{prefix}-entries.txt").read_text()
    console="" if phase=="initial" else Path(f"{prefix}-console.log").read_text(errors="replace")
    verify(mode,phase,listing,console)
    # Independent offline entry/content observation, not a journal assertion.
    img=f"{regular(lab/'disk.raw')}@@{OFFSET}"
    candidate=({"accept": "supra-immutable-layer+2.conf", "reject": "supra-immutable-layer+1.conf"}[mode]
               if phase=="initial" else
               ("supra-immutable-layer.conf" if mode=="accept" else "supra-immutable-layer+0-1.conf"))
    for name,expected in (("supra-immutable-staged.conf", "staged.conf"),(candidate,"layer.conf")):
        actual=subprocess.check_output(["mtype","-i",img,f"::/loader/entries/{name}"])
        if actual!=regular(lab/expected).read_bytes():
            raise ValueError("Observed entry bytes changed")


def run(lab,out,mode,command):
    j=Journal(lab/"journal")
    if command=="prepare":
        append(lab,"prepared")
    elif command=="publish":
        append(lab,"staged")
        append(lab,"publish_intent")
        child=subprocess.run([sys.executable,__file__,str(lab),str(out),mode,"worker"],check=False)
        if child.returncode != -signal.SIGKILL:
            raise ValueError("Expected publication worker interruption")
        report={"returncode": child.returncode,"esp_sha256":esp_digest(lab),
                "journal_phase_after_interruption":j.read()[-1]["phase"]}
        if report["journal_phase_after_interruption"]!="publish_intent":
            raise ValueError("Unexpected journal publication")
        (out/f"rootfs-auto-{mode}-journal-interruption.json").write_text(json.dumps(report,sort_keys=True)+"\n")
    elif command=="worker":
        publish_worker(lab)
    elif command=="reconcile":
        verify_phase(lab,out,mode,"initial")
        esp_digest(lab)
        if recovery_action(j.read(),"counted_candidate")!="record_observed_publication":
            raise ValueError("Cannot reconcile publication")
        append(lab,"published")
    elif command=="finish":
        # Both real boots must have passed before recording terminal outcome.
        # The current disk is at the second boot; first boot already checked
        # by the runner and its independently validated console/listing.
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"layer-lab"))
        from auto_bless_evidence import verify
        prefix=out/f"rootfs-auto-{mode}-first"
        verify(mode,"first",Path(f"{prefix}-entries.txt").read_text(),Path(f"{prefix}-console.log").read_text(errors="replace"))
        verify_phase(lab,out,mode,"second")
        observation,action,phase=("confirmed_candidate","record_confirmed","confirmed") if mode=="accept" else ("exhausted_fallback","record_rollback","rolled_back")
        if recovery_action(j.read(),observation)!=action:
            raise ValueError("Cannot reconcile terminal outcome")
        append(lab,phase)
        records=j.read()
        if recovery_action(records,observation)!="terminal_consistent":
            raise ValueError("Terminal mismatch")
        target=out/f"rootfs-auto-{mode}-journal.json"
        target.write_text(json.dumps(records,sort_keys=True)+"\n")
        print(json.dumps({"mode":mode,"terminal_phase":phase,"records":len(records),
            "host_process_interruption_verified":True,"real_kvm_outcome_reconciled":True,
            "vm_power_loss_verified":False,"production_atomic_activation_verified":False},sort_keys=True))
    else:
        raise ValueError("Unknown command")


if __name__=="__main__":
    lab,out,mode,command=Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),sys.argv[3],sys.argv[4]
    if mode not in ("accept","reject") or lab.name!=f"auto-{mode}":
        raise ValueError("Not a disposable automatic boot lab")
    run(lab,out,mode,command)
