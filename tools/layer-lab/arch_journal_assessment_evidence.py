"""Independent observation of healthy and invalid inputs to one decision path."""
import hashlib
import json
import re
from pathlib import Path
import sys
from arch_generation_evidence import expected_config_hashes


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return (json.dumps(value,sort_keys=True,separators=(",",":"))+"\n").encode("ascii")


# Serial console may interleave a terminal erase-to-end-of-line sequence
# immediately before a protocol marker. Normalize only this observed CSI
# prefix, not arbitrary text, embedded escapes or malformed payloads.
_ERASE_PREFIX = re.compile(r"^(?:\x1b\[K)+(?=SUPRA_)")

def console_lines(raw):
    return [_ERASE_PREFIX.sub("", line) for line in raw.splitlines()]


def native_observer(lines):
    values = [line.removeprefix("SUPRA_ARCH_AUTO_ASSESS=")
              for line in lines if line.startswith("SUPRA_ARCH_AUTO_ASSESS=")]
    if len(values) != 1:
        raise ValueError(f"expected exactly one automatic observer, got {len(values)}")
    return values[0]


def verify(expected,prefix,fixture,automatic=False):
    def path(s):
        return Path(str(prefix)+"-"+s)
    def logs(p):
        return console_lines(path(p+"-console.log").read_text(errors="replace"))
    def reports(lines):
        return [(i,json.loads(l.split("=",1)[1])) for i,l in enumerate(lines) if l.startswith("SUPRA_ARCH_JOURNAL_GENERATION=")]
    ids=[sha((fixture/f"{name}.conf").read_bytes()) for name in ("previous","candidate")]
    inventories=json.loads((fixture/"generation-inventories.json").read_text())
    lines=logs("interrupt")
    [(index,initial)]=reports(lines)
    if initial["mode"]!="assess" or initial["role"]!="staged" or initial["step"]!="previous" or initial["schema"]!=1 or initial["inventory_sha256"]!=inventories["staged"]:
        raise ValueError("wrong initial generation")
    manifest={"schema":1,"domain":"demo-service-v1","previous_deployment":ids[0],"candidate_deployment":ids[1],
              "source_schema":1,"candidate_schema":2,"source_db_sha256":initial["source_sha256"],
              "candidate_db_sha256":initial["candidate_sha256"],**expected_config_hashes()}
    if canonical(manifest).decode()!=initial["manifest"] or sha(canonical(manifest))!=initial["manifest_sha256"]:
        raise ValueError("wrong initial manifest")
    receipt={"previous":ids[0],"candidate":ids[1],"source":initial["source_sha256"],
             "candidate_db":initial["candidate_sha256"],"config":initial["config_sha256"],"manifest":initial["manifest_sha256"]}
    interrupted=expected=="bless-crash"
    healthy=expected in ("after","bless-crash")
    if (interrupted and not automatic) or (not healthy and expected!="reject"):
        raise ValueError("unexpected outcome")
    faults=[(i,json.loads(l.split("=",1)[1])) for i,l in enumerate(lines) if l.startswith("SUPRA_ARCH_GENERATION_FAULT=")]
    if healthy and faults:raise ValueError("healthy case mutated")
    if not healthy:
        [(i,f)]=faults
        if not index<i<lines.index("SUPRA_GUEST_PUBLISH_AFTER") or f["fault"]!="database" or f["removed_payload"]!="candidate.db" or f["original_payload_sha256"]!=receipt["candidate_db"] or f["fault_manifest_sha256"]!=receipt["manifest"]:
            raise ValueError("wrong injected payload")
    phases=[("trial",["trial","confirm"],"layer"),("persist",["persist"],"layer")] if healthy else [
        ("trial",["trial"],"layer"),("exhausted",["exhausted"],"layer"),("fallback",["rollback"],"staged"),("persist",["rollback"],"staged")]
    if interrupted:
        phases=[("bless-interrupted",["trial","bless_barrier"],"layer"),
                ("recover-confirm",["recover_confirm"],"layer"),("persist",["recover_confirm"],"layer")]
    result=[]
    for phase,steps,role in phases:
        lines=logs(phase)
        observations=reports(lines)
        native=[line.removeprefix("SUPRA_ARCH_AUTO_ASSESS=") for line in lines if line.startswith("SUPRA_ARCH_AUTO_ASSESS=")]
        if interrupted and phase=="bless-interrupted":
            if native or "SUPRA_ARCH_JOURNAL_READY" in lines or "SUPRA_TARGET_BOOT_READY" in lines:
                raise ValueError("unexpected completed interrupted boot")
            if not lines.index("SUPRA_ARCH_JOURNAL_NATIVE_GOOD")<observations[-1][0]<lines.index("SUPRA_ARCH_JOURNAL_BLESS_INTERRUPT"):
                raise ValueError("wrong automatic interruption chronology")
            if lines.count("SUPRA_ARCH_ASSESSMENT_ACCEPTED")!=1:
                raise ValueError("missing assessment")
            # Native unit provenance must be established before the cut.
            starts=[line for line in lines if line.startswith("SUPRA_ARCH_AUTO_BEFORE_BARRIER=")]
            if len(starts)!=1 or int(starts[0].split("=",1)[1])<=0:
                raise ValueError("native service execution not established")
            if not lines.index("SUPRA_ARCH_ASSESSMENT_ACCEPTED")<lines.index(starts[0])<lines.index("SUPRA_ARCH_JOURNAL_NATIVE_GOOD"):
                raise ValueError("wrong native execution chronology")
        elif automatic and role=="layer":
            value=native_observer(lines)
            step,state,rc,start,status=value.split(":")
            wanted=("trial","active","0","good") if healthy and phase=="trial" else (
                (("recover_confirm" if interrupted else "persist"),"active","0","clean") if healthy else
                (steps[0],"failed","42","indeterminate" if phase=="trial" else "dirty"))
            if (step,state,rc,status)!=wanted or (int(start)>0)!=(healthy and phase=="trial"):
                raise ValueError("native service transaction mismatch")
            if lines.index("SUPRA_ARCH_AUTO_ASSESS="+value)<=observations[-1][0]:
                raise ValueError("observer preceded generation")
        elif native:
            raise ValueError("unexpected automatic observer")
        if [r["step"] for _,r in observations]!=steps:raise ValueError("wrong assessment sequence")
        for i,r in observations:
            expected_record={"mode":"assess","step":r["step"],"role":role,"inventory_sha256":inventories[role],
                     "eligible":healthy,"reason":"valid" if healthy else "invalid_generation",
                     "source_sha256":receipt["source"],"candidate_sha256":receipt["candidate_db"] if healthy else None,
                     "config_sha256":receipt["config"],"manifest_sha256":receipt["manifest"],
                     "receipt_sha256":sha(canonical(receipt)),"selected_schema":1 if role=="staged" else 2 if healthy else None}
            if r!=expected_record:raise ValueError("wrong read-only assessment")
            if r["step"] in ("trial","exhausted"):
                marker="SUPRA_ARCH_ASSESSMENT_ACCEPTED" if healthy else "SUPRA_ARCH_ASSESSMENT_REJECTED"
                if lines.count(marker)!=1 or i>=lines.index(marker):raise ValueError("decision did not follow observation")
                if healthy and lines.index(marker)>=lines.index("SUPRA_ARCH_JOURNAL_NATIVE_GOOD"):
                    raise ValueError("native confirmation preceded assessment")
            result.append(r)
    prior=json.loads(path("report.json").read_text())
    if not prior.get("confirmation_recovered_verified" if interrupted else "uefi_native_confirmation_verified" if healthy else "uefi_exhaustion_fallback_verified"):
        raise ValueError("missing native evidence")
    report={"schema":1,"healthy":healthy,"same_neutral_assessment_mode_verified":True,
            "assessment_controls_native_confirmation_verified":True,"automatic_systemd_health_dependency_verified":automatic,"automatic_confirmation_interrupt_recovered_verified":interrupted,"production_health_decision_verified":False,
            "physical_power_loss_verified":False,"records":result}
    path("assessment-report.json").write_text(json.dumps(report,sort_keys=True)+"\n")
    print(json.dumps(report,sort_keys=True))


if __name__=="__main__":verify(sys.argv[1],sys.argv[2],Path(sys.argv[3]),len(sys.argv)==5 and sys.argv[4]=="1")
