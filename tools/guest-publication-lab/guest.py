#!/usr/bin/python3 -B
"""PID1 of a disposable transport guest, no production boot selection."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, "/lab")
from deployment_journal import Journal, ZERO
from entry_publication import EntryPublication, identity, sync_directory
from fat_barrier import sync_published

def run(*args):
    return subprocess.check_output(args,text=True).strip()

def check(ok, message):
    if not ok:
        raise RuntimeError(message)

def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

def main():
    if not Path("/proc/cmdline").is_file():
        run("mount","-t","proc","proc","/proc")
    if not Path("/sys/kernel").is_dir():
        run("mount","-t","sysfs","sysfs","/sys")
    if not Path("/dev/vdb").exists():
        run("mount","-t","devtmpfs","devtmpfs","/dev")
    cmd=Path("/proc/cmdline").read_text().split()
    check("supra_guest_publication=1" in cmd,"Not the publication lab")
    phases=[x.split("=",1)[1] for x in cmd if x.startswith("supra_phase=")]
    check(len(phases)==1 and phases[0] in ("before","after","recover-before","recover-after"),"Invalid phase")
    phase=phases[0]
    check("ro" in run("findmnt","-n","-o","VFS-OPTIONS","/").split(","),"Root not readonly")
    for module in ("btrfs","vfat","nls_cp437","nls_iso8859-1"):
        run("modprobe",module)
    for dev,label,fs,target in (("/dev/vdb","SUPRA_PUB_STATE","btrfs","/state"),
                               ("/dev/vdc","SUPRA_PUBEF","vfat","/esp")):
        check(run("blkid","-s","LABEL","-o","value",dev)==label,"Unexpected disk")
        run("mount","-t",fs,dev,target)
        check(run("findmnt","-n","-o","FSTYPE","--mountpoint",target)==fs,"Wrong filesystem")
    check(run("blkid","-s","UUID","-o","value","/dev/vdb")!=
          run("blkid","-s","UUID","-o","value","/dev/vdc"),"State and ESP not distinct")
    # Compare actual boot assets with independent immutable input manifest.
    assets=json.loads(Path("/lab/assets.json").read_text())
    for name in ("vmlinuz","initrd.img"):
        check(hash_file(Path("/esp")/name)==assets[name],"Boot asset mismatch")
    previous=Path("/lab/previous.conf").read_bytes()
    candidate=Path("/lab/candidate.conf").read_bytes()
    publisher=EntryPublication("/esp/loader/entries",previous,candidate)
    def publication_barrier(name):
        if name=="after_entry_sync":
            check(publisher.observe()=="counted_candidate","Unexpected entry before barrier")
            sync_published(publisher.directory,candidate)
            check(publisher.observe()=="counted_candidate","Unexpected entry after barrier")
            print("SUPRA_GUEST_FAT_SYNC="+identity(candidate),flush=True)

    state=Path("/state/journal")
    if phase in ("before","after"):
        state.mkdir()
        sync_directory(state.parent)
        j=Journal(state)
        head=ZERO
        for step in ("prepared","staged","publish_intent"):
            head=j.append(identity(previous),identity(candidate),step,expected_hash=head)
        def checkpoint(name):
            publication_barrier(name)
            if (phase,name) in (("before","before_entry_rename"),("after","after_entry_sync")):
                # At this checkpoint the guest is deliberately still running.
                print("SUPRA_GUEST_PUBLISH_"+phase.upper(),flush=True)
                while True:
                    time.sleep(1)
        publisher.publish(j,checkpoint)
        raise RuntimeError("Did not interrupt publication")
    j=Journal(state)
    records=j.read()
    check(len(records)==3 and records[-1]["phase"]=="publish_intent","Intent not recovered")
    observed=publisher.observe()
    expected="previous" if phase=="recover-before" else "counted_candidate"
    check(observed==expected,"Unexpected recovered entry inventory")
    if phase=="recover-after":
        publication_barrier("after_entry_sync")
    action=publisher.reconcile(j)
    if phase=="recover-before":
        check(action=="inspect_unpublished_stage","Wrong recovery action")
        publisher.publish(j,publication_barrier)
        check(publisher.reconcile(j)=="record_observed_publication","Retry did not publish")
    else:
        check(action=="record_observed_publication","Existing entry not reconciled")
    check(publisher.observe()=="counted_candidate","Candidate not visible")
    records=j.read()
    check(len(records)==4 and records[-1]["phase"]=="published","Wrong final journal")
    for name in ("vmlinuz","initrd.img"):
        check(hash_file(Path("/esp")/name)==assets[name],"Boot asset changed")
    report={"phase":phase,"initial_observation":observed,"action":action,
            "journal":records,"asset_sha256":assets,"previous_entry_unchanged":True,
            "state_fs":"btrfs","entry_fs":"vfat","guest_recovery_verified":True,
            "firmware_selection_verified":False,"physical_power_loss_verified":False,
            "production_atomic_activation_verified":False}
    print("SUPRA_GUEST_PUBLICATION_REPORT="+json.dumps(report,sort_keys=True),flush=True)
    run("umount","/esp")
    run("umount","/state")
    os.sync()
    print("SUPRA_GUEST_PUBLICATION_READY",flush=True)
    ctypes.CDLL(None,use_errno=True).reboot(0x4321fedc)
    raise OSError(ctypes.get_errno(),"poweroff failed")

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print("SUPRA_GUEST_PUBLICATION_ERROR="+repr(exc),flush=True)
        raise
