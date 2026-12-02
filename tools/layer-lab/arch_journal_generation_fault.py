"""Disposable Arch UEFI negative fixtures, only the existing reject scenario.

Receipt is a separate durable, unauthenticated observation of the known-good
fixture before mutation. No recovery of a live system, signing or repair.
"""
import json
import os
from pathlib import Path
from arch_journal_generation import fixture, SOURCE_ROWS, CANDIDATE_ROWS
from entry_publication import read_regular, sync_directory
from generation_contract import digest, prepare
from generation_migration import read_settings
from generation_publication import observe, SOURCE, CANDIDATE, CONFIG, MARKER

ROOT=Path("/state/supra-journal-generation")
RECEIPT=ROOT.parent/"supra-generation-fault-receipt.json"


def canonical(value):
    return (json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True)+"\n").encode("ascii")


def initial(fault,report,ids):
    if fault not in ("missing","identity","database","config") or report["role"]!="staged" or report["step"]!="previous":
        raise ValueError("invalid fault setup")
    receipt={"fault":fault,"previous":ids[0],"candidate":ids[1],
             "source":report["source_sha256"],"candidate_db":report["candidate_sha256"],
             "config":report["config_sha256"],"manifest":report["manifest_sha256"]}
    with RECEIPT.open("xb") as stream:
        stream.write(canonical(receipt))
        stream.flush()
        os.fsync(stream.fileno())
    sync_directory(RECEIPT.parent)


def receipt_for(fault,ids):
    raw=read_regular(RECEIPT)
    value=json.loads(raw)
    if raw!=canonical(value) or set(value)!={"fault","previous","candidate","source","candidate_db","config","manifest"} or (value["fault"],value["previous"],value["candidate"])!=(fault,*ids):
        raise ValueError("unexpected receipt identity")
    return value


def inject(fault,ids):
    rec=receipt_for(fault,ids)
    marker=ROOT/MARKER
    raw=read_regular(marker)
    if digest(raw)!=rec["manifest"]:
        raise ValueError("unexpected pre-fault manifest")
    if fault=="missing":
        marker.unlink()
        changed=None
    elif fault=="identity":
        wrong=json.loads(raw)
        # Structurally valid manifest with the two identities exchanged;
        # deliberately not a valid binding for the observed BLS entries.
        wrong["previous_deployment"],wrong["candidate_deployment"]=ids[1],ids[0]
        changed=canonical(wrong)
        with marker.open("wb") as stream:
            stream.write(changed)
            stream.flush()
            os.fsync(stream.fileno())
    elif fault in ("database","config"):
        name,key=(CANDIDATE,"candidate_db") if fault=="database" else (CONFIG,"config")
        if digest(read_regular(ROOT/name))!=rec[key]:
            raise ValueError("unexpected pre-fault payload")
        (ROOT/name).unlink()
        changed=raw
    else:
        raise ValueError("unknown fault")
    sync_directory(ROOT)
    evidence={"fault":fault,"receipt_sha256":digest(read_regular(RECEIPT)),
              "original_manifest_sha256":rec["manifest"],
              "fault_manifest_sha256":None if changed is None else digest(changed)}
    if fault in ("database","config"):
        evidence["removed_payload"]=name
        evidence["original_payload_sha256"]=rec[key]
    return evidence


def reject(fault,step,role,inventory,ids):
    if (step,role) not in (("trial","layer"),("exhausted","layer"),("rollback","staged")):
        raise ValueError("fault cannot authorize confirmation")
    inventories=json.loads(Path("/lab/generation-inventories.json").read_text())
    if inventories.get(role)!=inventory:
        raise ValueError("unexpected deployment inventory")
    rec=receipt_for(fault,ids)
    marker=ROOT/MARKER
    item=prepare(*ids,*fixture())
    local=fixture()[1]
    # Validate the previous generation independently of the broken candidate
    # publication marker. The receipt is only trusted within this private VM.
    absent={"database":"candidate_db","config":"config"}.get(fault)
    actual={}
    for key,name in (("source",SOURCE),("candidate_db",CANDIDATE),("config",CONFIG)):
        target=ROOT/name
        if key==absent:
            if target.exists() or target.is_symlink():
                raise ValueError("removed payload unexpectedly present")
            actual[key]=None
        else:
            actual[key]=digest(read_regular(target))
            if actual[key]!=rec[key]:
                raise ValueError("unplanned fixture change")
    if read_settings(ROOT/SOURCE,1)!=SOURCE_ROWS:
        raise ValueError("source rows changed")
    if absent!="candidate_db" and read_settings(ROOT/CANDIDATE,2)!=CANDIDATE_ROWS:
        raise ValueError("candidate rows changed")
    if fault=="missing":
        if marker.exists() or marker.is_symlink() or observe(ROOT,item,local)!="unpublished":
            raise ValueError("missing marker was not rejected")
        raw=None
        reason="unpublished"
    elif fault=="identity":
        raw=read_regular(marker)
        original=item.manifest(local,rec["source"],rec["candidate_db"])
        if digest(original)!=rec["manifest"]:
            raise ValueError("receipt differs from recomputed initial manifest")
        wrong=json.loads(original)
        wrong["previous_deployment"],wrong["candidate_deployment"]=ids[1],ids[0]
        if raw!=canonical(wrong):
            raise ValueError("unexpected fault bytes")
        try:
            observe(ROOT,item,local)
        except ValueError as error:
            if str(error)!="generation marker does not match fixture":
                raise
        else:
            raise ValueError("mismatched marker accepted")
        reason="identity_mismatch"
    elif fault in ("database","config"):
        raw=read_regular(marker)
        original=item.manifest(local,rec["source"],rec["candidate_db"])
        if raw!=original or digest(raw)!=rec["manifest"]:
            raise ValueError("original manifest not retained")
        try:
            observe(ROOT,item,local)
        except ValueError as error:
            if str(error)!="expected regular fixture file":
                raise
        else:
            raise ValueError("absent payload accepted")
        reason="missing_"+fault
    else:
        raise ValueError("unknown fault")
    return {"mode":"reject","step":step,"role":role,"inventory_sha256":inventory,
            "fault":fault,"reason":reason,"candidate_eligible":False,
            "selected_schema":1 if role=="staged" else None,
            "selected_rows":[[1,SOURCE_ROWS[0][1].hex()]] if role=="staged" else None,
            "source_sha256":actual["source"],"candidate_sha256":actual["candidate_db"],
            "config_sha256":actual["config"],"receipt_sha256":digest(read_regular(RECEIPT)),
            "fault_manifest_sha256":None if raw is None else digest(raw),
            "fault_manifest":None if raw is None else raw.decode("ascii")}
