"""Host oracle for deliberate missing/wrong BLS generation manifest cases."""
import hashlib
import json
from pathlib import Path
import sys
from arch_generation_evidence import expected_config_hashes


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return (json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True)+"\n").encode("ascii")


def verify(fault,prefix,fixture):
    def path(suffix):
        return Path(str(prefix)+"-"+suffix)
    def logs(phase):
        return path(phase+"-console.log").read_text(errors="replace").splitlines()
    def event(lines,marker):
        hits=[(i,json.loads(line[len(marker):])) for i,line in enumerate(lines) if line.startswith(marker)]
        if len(hits)!=1:
            raise ValueError("expected one "+marker)
        return hits[0]
    ids=[sha((fixture/f"{name}.conf").read_bytes()) for name in ("previous","candidate")]
    inventories=json.loads((fixture/"generation-inventories.json").read_text())
    lines=logs("interrupt")
    index,initial=event(lines,"SUPRA_ARCH_JOURNAL_GENERATION=")
    mutation_index,mutation=event(lines,"SUPRA_ARCH_GENERATION_FAULT=")
    if not index<mutation_index<lines.index("SUPRA_GUEST_PUBLISH_AFTER"):
        raise ValueError("wrong publication/fault checkpoint")
    manifest={"schema":1,"domain":"demo-service-v1","previous_deployment":ids[0],
              "candidate_deployment":ids[1],"source_schema":1,"candidate_schema":2,
              "source_db_sha256":initial["source_sha256"],"candidate_db_sha256":initial["candidate_sha256"],
              **expected_config_hashes()}
    raw=canonical(manifest)
    if raw.decode()!=initial["manifest"] or sha(raw)!=initial["manifest_sha256"] or initial["config_sha256"]!=manifest["candidate_config_sha256"]:
        raise ValueError("wrong original binding")
    if (initial["role"],initial["schema"],initial["selected_sha256"],initial["selected_rows"],initial["inventory_sha256"])!=("staged",1,initial["source_sha256"],[[1,"6f726967696e616c00ff"]],inventories["staged"]):
        raise ValueError("wrong initial source")
    receipt={"fault":fault,"previous":ids[0],"candidate":ids[1],
             "source":initial["source_sha256"],"candidate_db":initial["candidate_sha256"],
             "config":initial["config_sha256"],"manifest":sha(raw)}
    receipt_hash=sha(canonical(receipt))
    if fault=="missing":
        changed=None
        reason="unpublished"
    elif fault=="identity":
        manifest["previous_deployment"],manifest["candidate_deployment"]=ids[1],ids[0]
        changed=canonical(manifest)
        reason="identity_mismatch"
    elif fault in ("database","config"):
        changed=raw
        reason="missing_"+fault
    else:
        raise ValueError("wrong fault")
    changed_hash=None if changed is None else sha(changed)
    expected_mutation={"fault":fault,"receipt_sha256":receipt_hash,
                       "original_manifest_sha256":sha(raw),"fault_manifest_sha256":changed_hash}
    if fault in ("database","config"):
        name,key=("candidate.db","candidate_db") if fault=="database" else ("candidate-config.json","config")
        expected_mutation.update(removed_payload=name,original_payload_sha256=receipt[key])
    if mutation!=expected_mutation:
        raise ValueError("wrong fault evidence")
    reports=[]
    for phase,step,role in (("trial","trial","layer"),("exhausted","exhausted","layer"),("fallback","rollback","staged"),("persist","rollback","staged")):
        lines=logs(phase)
        g,r=event(lines,"SUPRA_ARCH_JOURNAL_GENERATION=")
        j,journal=event(lines,"SUPRA_ARCH_JOURNAL_REPORT=")
        if g>=j or journal["step"]!=step or "SUPRA_ARCH_JOURNAL_NATIVE_GOOD" in lines:
            raise ValueError("invalid rejection order")
        expected={"mode":"reject","step":step,"role":role,"inventory_sha256":inventories[role],
                  "fault":fault,"reason":reason,"candidate_eligible":False,
                  "selected_schema":1 if role=="staged" else None,
                  "selected_rows":[[1,"6f726967696e616c00ff"]] if role=="staged" else None,
                  "source_sha256":receipt["source"],"candidate_sha256":None if fault=="database" else receipt["candidate_db"],
                  "config_sha256":None if fault=="config" else receipt["config"],"receipt_sha256":receipt_hash,
                  "fault_manifest_sha256":changed_hash,
                  "fault_manifest":None if changed is None else changed.decode("ascii")}
        if r!=expected:
            raise ValueError("unexpected rejection observation")
        reports.append(r)
    prior=json.loads(path("report.json").read_text())
    if not all(prior.get(k) is True for k in ("uefi_exhaustion_fallback_verified","rejected_candidate_never_confirmed_verified","rollback_persisted_verified")):
        raise ValueError("native rollback proof missing")
    result={"schema":1,"fault":fault,"initial_binding_verified":True,
            "invalid_candidate_rejected_by_observer":True,"native_reject_scenario_fallback_verified":True,
            "previous_source_preserved":True,"fault_retained_without_repair":True,
            "production_health_decision_verified":False,"physical_power_loss_verified":False,
            "records":reports}
    path("generation-fault-report.json").write_text(json.dumps(result,sort_keys=True)+"\n")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    verify(sys.argv[1],sys.argv[2],Path(sys.argv[3]))
