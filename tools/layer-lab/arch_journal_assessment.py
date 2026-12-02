"""Read-only neutral assessment of the private quiescent generation.

No fault selector or expected outcome is passed to assess. The receipt
records the known-good fixture, not a production authentication mechanism.
"""
import json
import os
import sqlite3
from pathlib import Path
from arch_journal_generation import fixture, SOURCE_ROWS, CANDIDATE_ROWS
from generation_contract import prepare, digest
from generation_publication import observe, SOURCE, CANDIDATE, CONFIG, MARKER
from generation_migration import read_settings
from entry_publication import read_regular, sync_directory

ROOT=Path("/state/supra-journal-generation")
RECEIPT=ROOT.parent/"supra-generation-assessment.json"


def canonical(value):
    return (json.dumps(value,sort_keys=True,separators=(",",":"))+"\n").encode("ascii")


def initialize(report,ids):
    data={"previous":ids[0],"candidate":ids[1],"source":report["source_sha256"],
          "candidate_db":report["candidate_sha256"],"config":report["config_sha256"],
          "manifest":report["manifest_sha256"]}
    with RECEIPT.open("xb") as f:
        f.write(canonical(data))
        f.flush()
        os.fsync(f.fileno())
    sync_directory(RECEIPT.parent)


def assess(step,role,inventory,ids):
    if (step,role) not in (("trial","layer"),("exhausted","layer"),("confirm","layer"),("persist","layer"),("bless_barrier","layer"),("recover_confirm","layer"),("rollback","staged")):
        raise ValueError("invalid assessment role")
    inventories=json.loads(Path("/lab/generation-inventories.json").read_text())
    if inventories.get(role)!=inventory:
        raise ValueError("wrong inventory")
    raw=read_regular(RECEIPT)
    receipt=json.loads(raw)
    if raw!=canonical(receipt) or (receipt["previous"],receipt["candidate"])!=ids:
        raise ValueError("wrong assessment receipt")
    item=prepare(*ids,*fixture())
    local=fixture()[1]
    if digest(read_regular(ROOT/SOURCE))!=receipt["source"] or read_settings(ROOT/SOURCE,1)!=SOURCE_ROWS:
        raise ValueError("known-good source invalid")
    if digest(item.manifest(local,receipt["source"],receipt["candidate_db"]))!=receipt["manifest"]:
        raise ValueError("wrong initial binding")
    actual={}
    for key,name in (("candidate_db",CANDIDATE),("config",CONFIG),("manifest",MARKER)):
        p=ROOT/name
        actual[key]=None if not p.exists() and not p.is_symlink() else digest(read_regular(p))
    reason="valid"
    try:
        if observe(ROOT,item,local)!="published":
            reason="unpublished"
        elif any(actual[k]!=receipt[k] for k in actual):
            reason="changed_payload"
        elif read_settings(ROOT/CANDIDATE,2)!=CANDIDATE_ROWS:
            reason="changed_rows"
    except (ValueError,sqlite3.DatabaseError):
        reason="invalid_generation"
    eligible=reason=="valid"
    return {"mode":"assess","step":step,"role":role,"inventory_sha256":inventory,
            "eligible":eligible,"reason":reason,"source_sha256":receipt["source"],
            "candidate_sha256":actual["candidate_db"],"config_sha256":actual["config"],
            "manifest_sha256":actual["manifest"],"receipt_sha256":digest(raw),
            "selected_schema":1 if role=="staged" else 2 if eligible else None}
