"""Actual ENOSPC preflight in the disposable recovery ESP, before publication."""
import errno
import json
import os
from pathlib import Path
from deployment_journal import InvalidJournal
from entry_publication import sync_directory
from publication_capacity import require_capacity

def verify_capacity_rejection(history,head,tx,candidate,entries,entry_bytes):
    if not Path("/lab/signed-recovery").is_file() or str(entries)!="/esp/loader/entries":
        raise ValueError("capacity test outside private recovery ESP")
    before=history.read()
    if before or history.state().head!=head:raise ValueError("expected empty history")
    initial=require_capacity(entries,entry_bytes)
    # Guard the bounded disposable ESP, never fill an arbitrary host mount.
    if initial.available>512*1024*1024:raise ValueError("unexpected private ESP size")
    marker=entries.parent.parent/"supra-capacity-fixture.tmp"
    written=0
    chunk=bytes(1024*1024)
    with marker.open("xb",buffering=0) as stream:
        try:
            # Real allocation, not sparse truncate; stop at the actual ENOSPC.
            while written<=initial.available+len(chunk):
                try:
                    n=stream.write(chunk)
                    if n is None or n<=0:raise ValueError("no allocation progress")
                    written+=n
                except OSError as exc:
                    if exc.errno!=errno.ENOSPC:raise
                    break
            else:raise ValueError("expected bounded ENOSPC")
            os.fsync(stream.fileno())
            stats=os.statvfs(entries)
            available=stats.f_bavail*stats.f_frsize
            try:
                tx.plan(candidate,expected_head=head)
            except InvalidJournal as exc:
                if str(exc)!="insufficient ESP publication capacity":raise
            else:raise ValueError("full ESP admitted")
            if history.read()!=before or history.state().head!=head:
                raise ValueError("capacity rejection changed history")
        finally:
            marker.unlink()
    sync_directory(marker.parent)
    restored=require_capacity(entries,entry_bytes)
    if marker.exists() or history.read()!=before or restored.available<restored.required:
        raise ValueError("capacity recovery failed")
    with os.fdopen(3,"w",closefd=False) as serial:
        print("SUPRA_HISTORY_CAPACITY="+json.dumps({"head":head,"errno":errno.ENOSPC,
              "filled_bytes":written,"available":available,"required":initial.required,
              "restored_available":restored.available,"allocation_unit":initial.allocation_unit},
              sort_keys=True),file=serial,flush=True)
