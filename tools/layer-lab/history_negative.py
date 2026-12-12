"""Bounded destructive tests on the disposable history VM only.

No production use. The readonly signed bundle remains independent; the
guest changes one byte in each fixed actual destination, checks rejection,
restores it durably and verifies the full identity before normal recovery.
"""
import hashlib
import json
import os
from pathlib import Path
from deployment_journal import InvalidJournal
from fat_barrier import sync_published

def verify_negative_destinations(history,head,trust,candidate,inventory,entry):
    if not Path("/lab/signed-recovery").is_file() or entry!="supra-history-b+1-1.conf":
        raise ValueError("negative test outside recovery fixture")
    if history.state().phase!="publish_intent" or history.state().head!=head:
        raise ValueError("negative test requires durable publication intent")
    before=history.read()
    esp=Path("/esp")
    targets=[
        ("kernel",esp/"vmlinuz-linux-lts","signed ESP boot asset differs"),
        ("initrd",esp/"initramfs-linux-lts.img","signed ESP boot asset differs"),
        ("bls",esp/"loader/entries"/entry,"signed destination BLS differs"),
    ]
    receipt=trust.verify_esp(candidate,esp,inventory,entry_name=entry)
    for label,path,reason in targets:
        with path.open("r+b") as stream:
            first=stream.read(1)
            if len(first)!=1: raise ValueError("empty fixture destination")
            try:
                stream.seek(0)
                stream.write(bytes([first[0]^1]))
                stream.flush()
                os.fsync(stream.fileno())
                try:
                    trust.verify_esp(candidate,esp,inventory,entry_name=entry)
                except InvalidJournal as exc:
                    if str(exc)!=reason: raise
                else:
                    raise ValueError("altered destination accepted")
                if history.read()!=before or history.state().head!=head:
                    raise ValueError("negative verification changed journal")
            finally:
                stream.seek(0)
                stream.write(first)
                stream.flush()
                os.fsync(stream.fileno())
        # syncfs through existing BLS helper flushes the same FAT filesystem.
        sync_published(path.parent if label=="bls" else esp/"loader/entries",
                       (trust.directory/"candidate.conf").read_bytes(),entry)
        restored=trust.verify_esp(candidate,esp,inventory,entry_name=entry)
        if restored!=receipt or history.read()!=before:
            raise ValueError("negative fixture failed to restore identity")
        digest=(receipt["boot_assets"][path.name]["sha256"] if label!="bls" else candidate)
        with os.fdopen(3,"w",closefd=False) as serial:
            print("SUPRA_HISTORY_NEGATIVE="+json.dumps({"asset":label,
                  "reason":reason,"head":head,"restored_sha256":digest},sort_keys=True),
                  file=serial,flush=True)
    try:
        trust.verify_esp(candidate,esp,"0"*64,entry_name=entry)
    except InvalidJournal as exc:
        if str(exc)!="signed package inventory differs": raise
    else:
        raise ValueError("wrong inventory accepted")
    if history.read()!=before or history.state().head!=head:
        raise ValueError("wrong inventory changed journal")
    with os.fdopen(3,"w",closefd=False) as serial:
        print("SUPRA_HISTORY_NEGATIVE="+json.dumps({"asset":"inventory",
              "reason":"signed package inventory differs","head":head,
              "restored_sha256":inventory},sort_keys=True),file=serial,flush=True)
