"""Independent host check for the additional UEFI generation modes."""
import hashlib
import json
from pathlib import Path
import sys
from arch_generation_evidence import expected_config_hashes

PREFIX = "SUPRA_ARCH_JOURNAL_GENERATION="
JOURNAL = "SUPRA_ARCH_JOURNAL_REPORT="


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify(mode, prefix, fixture):
    def path(suffix):
        return Path(str(prefix)+"-"+suffix)
    ids=[sha((fixture/f"{name}.conf").read_bytes()) for name in ("previous","candidate")]
    inventories=json.loads((fixture/"generation-inventories.json").read_text())
    boots=[("interrupt",["previous"],"staged")]
    if mode in ("before","after"):
        if mode=="before":
            boots += [("recover",["previous"],"staged")]
        boots += [("trial",["trial","confirm"],"layer"),("persist",["persist"],"layer")]
    elif mode in ("reject","rollback-crash"):
        boots += [("trial",["trial"],"layer"),("exhausted",["exhausted"],"layer")]
        if mode=="rollback-crash":
            boots += [("rollback-interrupted",["rollback"],"staged")]
        boots += [("fallback",["rollback"],"staged"),("persist",["rollback"],"staged")]
    elif mode=="bless-crash":
        boots += [("bless-interrupted",["trial","bless_barrier"],"layer"),
                  ("recover-confirm",["recover_confirm"],"layer"),
                  ("persist",["recover_confirm"],"layer")]
    else:
        raise ValueError("unknown generation journal mode")
    records=[]
    for phase,steps,role in boots:
        lines=path(phase+"-console.log").read_text(errors="replace").splitlines()
        gen=[(i,json.loads(line[len(PREFIX):])) for i,line in enumerate(lines) if line.startswith(PREFIX)]
        journal=[(i,json.loads(line[len(JOURNAL):])) for i,line in enumerate(lines) if line.startswith(JOURNAL)]
        if [r["step"] for _,r in gen]!=steps:
            raise ValueError("incorrect generation report sequence")
        if phase=="interrupt":
            checkpoint="SUPRA_GUEST_PUBLISH_BEFORE" if mode=="before" else "SUPRA_GUEST_PUBLISH_AFTER"
            if journal or lines.count(checkpoint)!=1 or gen[0][0]>=lines.index(checkpoint):
                raise ValueError("generation must precede boot entry interruption")
        elif [r["step"] for _,r in journal]!=steps or any(g[0]>=j[0] for g,j in zip(gen,journal)):
            raise ValueError("generation did not precede journal transition")
        for index,r in gen:
            schema=1 if role=="staged" else 2
            expected_rows=[[1,"6f726967696e616c00ff"]] if schema==1 else [[1,"6f726967696e616c00ff",None]]
            if (r["mode"],r["role"],r["inventory_sha256"],r["schema"],r["selected_rows"])!=(mode,role,inventories[role],schema,expected_rows):
                raise ValueError("wrong selected generation")
            if r["selected_sha256"]!=r["source_sha256" if schema==1 else "candidate_sha256"]:
                raise ValueError("selected digest mismatch")
            manifest=json.loads(r["manifest"])
            canonical=json.dumps(manifest,sort_keys=True,separators=(",",":"),ensure_ascii=True)+"\n"
            if canonical!=r["manifest"] or sha(canonical.encode("ascii"))!=r["manifest_sha256"]:
                raise ValueError("manifest bytes changed")
            expected={
                "schema":1,"domain":"demo-service-v1","previous_deployment":ids[0],
                "candidate_deployment":ids[1],"source_schema":1,"candidate_schema":2,
                "source_db_sha256":r["source_sha256"],"candidate_db_sha256":r["candidate_sha256"],
                **expected_config_hashes(),
            }
            if manifest!=expected or r["config_sha256"]!=expected["candidate_config_sha256"]:
                raise ValueError("manifest is not bound to exact BLS identity/config")
            records.append(r)
    stable=("source_sha256","candidate_sha256","config_sha256","manifest","manifest_sha256")
    if any(any(r[k]!=records[0][k] for k in stable) for r in records[1:]):
        raise ValueError("generations or binding changed across boot")
    # The existing independent journal oracle has already checked exact
    # EFI entry selection, counted attempts and terminal chain before this.
    prior=json.loads(path("report.json").read_text())
    if not prior["actual_arch_guest_publication_verified"] or prior["journal_records"]!=5:
        raise ValueError("missing native journal evidence")
    required={
        "before": ("uefi_native_confirmation_verified","confirmed_clean_reboot_verified"),
        "after": ("uefi_native_confirmation_verified","confirmed_clean_reboot_verified"),
        "reject": ("uefi_exhaustion_fallback_verified","rollback_persisted_verified"),
        "bless-crash": ("native_confirmation_interrupted_verified","confirmation_recovered_verified","terminal_confirmation_idempotent_verified"),
        "rollback-crash": ("uefi_exhaustion_fallback_verified","terminal_rollback_interruption_verified","rollback_persisted_verified"),
    }
    if not all(prior.get(flag) is True for flag in required[mode]):
        raise ValueError("missing native scenario evidence")
    report={"schema":1,"mode":mode,"generation_bound_to_exact_boot_entries":True,
            "generation_before_entry_publication_verified":True,
            "native_boot_selected_generation_verified":True,"known_good_preserved":True,
            "candidate_generation_preserved":True,"journal_records":5,
            "entry_prepublication_recovery_verified":mode=="before",
            "generation_preserved_across_confirmation_interruption":mode=="bless-crash",
            "generation_preserved_across_rollback_interruption":mode=="rollback-crash",
            "production_activation_verified":False,"physical_power_loss_verified":False,
            "records":records}
    path("generation-report.json").write_text(json.dumps(report,sort_keys=True)+"\n")
    print(json.dumps(report,sort_keys=True))


if __name__=="__main__":
    verify(sys.argv[1],sys.argv[2],Path(sys.argv[3]))
