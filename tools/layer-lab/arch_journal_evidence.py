"""Independent host validation of journal and native EFI evidence."""
import json
import re
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"deploy-lab"))
from deployment_journal import validate, digest
from entry_publication import identity
from interrupt_vm import interrupt

def verify(mode,prefix,fixture,observed_mode=None):
    observed_mode=observed_mode or mode
    def path(suffix):
        return Path(str(prefix)+"-"+suffix)
    inject=json.loads(path("injection.json").read_text())
    if inject!={"marker":"SUPRA_GUEST_PUBLISH_"+("AFTER" if mode in ("reject","bless-crash","rollback-crash") else mode.upper()),"signal":"SIGKILL","returncode":-9}:
        raise ValueError("Incorrect interruption")
    ids=tuple(identity((fixture/f"{name}.conf").read_bytes()) for name in ("previous","candidate"))
    assets=json.loads((fixture/"assets.json").read_text())
    phases=["prepared","staged","publish_intent","published","rolled_back" if mode in ("reject","rollback-crash") else "confirmed"]
    def inspect(phase,steps,entry,interrupted=False):
        log=path(phase+"-console.log").read_text(errors="replace")
        lines=log.splitlines()
        reports=[json.loads(x.split("=",1)[1]) for x in lines if x.startswith("SUPRA_ARCH_JOURNAL_REPORT=")]
        if [r["step"] for r in reports]!=steps:
            raise ValueError("Unexpected report sequence: "+phase)
        if interrupted:
            checkpoint="SUPRA_ARCH_JOURNAL_ROLLBACK_INTERRUPT" if phase=="rollback-interrupted" else "SUPRA_ARCH_JOURNAL_BLESS_INTERRUPT"
            if "SUPRA_ARCH_JOURNAL_READY" in lines or "SUPRA_TARGET_BOOT_READY" in lines or lines.count(checkpoint)!=1:
                raise ValueError("Confirmation interruption was not exact")
            marker_index=lines.index(checkpoint)
            step="rollback" if phase=="rollback-interrupted" else "bless_barrier"
            barrier_index=next(i for i,line in enumerate(lines) if line.startswith("SUPRA_ARCH_JOURNAL_REPORT=") and json.loads(line.split("=",1)[1])["step"]==step)
            if not barrier_index<marker_index:
                raise ValueError("Wrong journal checkpoint order")
            if step=="bless_barrier" and not lines.index("SUPRA_ARCH_JOURNAL_NATIVE_GOOD")<barrier_index:
                raise ValueError("Wrong confirmation checkpoint order")
        elif "SUPRA_ARCH_JOURNAL_READY" not in lines or "SUPRA_TARGET_BOOT_READY" not in lines:
            raise ValueError("Incomplete boot: "+phase)
        # The existing immutable probe logs this field via journal+console,
        # unlike the raw serial checkpoints. Match only a complete field.
        selected=[line for line in lines if re.search(r"(?:^|: )SUPRA_IMMUTABLE_ENTRY="+re.escape(entry)+r"$",line)]
        if len(selected)!=1 or "SUPRA_IMMUTABLE_UEFI_READY" not in lines or "SUPRA_BOOT_PROBE_FAILED" in log:
            raise ValueError("Invalid EFI boot: "+phase)
        if mode in ("reject","rollback-crash"):
            if "SUPRA_ARCH_JOURNAL_NATIVE_GOOD" in lines:
                raise ValueError("Rejected candidate blessed")
            if phase in ("trial","exhausted") and ("SUPRA_BLESS_COUNTED" not in lines or "SUPRA_ARCH_JOURNAL_HEALTH_REJECTED" not in lines):
                raise ValueError("Missing rejection evidence")
        else:
            if phase in ("trial","bless-interrupted") and ("SUPRA_BLESS_COUNTED" not in lines or "SUPRA_ARCH_JOURNAL_NATIVE_GOOD" not in lines):
                raise ValueError("No native confirmation")
            if phase in ("persist","recover-confirm") and "SUPRA_BLESS_ALREADY_GOOD" not in lines:
                raise ValueError("No clean confirmed boot")
        for r in reports:
            records=r["journal"]
            validate(records)
            if any((x["previous"],x["candidate"])!=ids for x in records):
                raise ValueError("Wrong identities")
            if [x["phase"] for x in records]!=phases[:4 if r["step"] in ("previous","trial","exhausted","bless_barrier") else 5]:
                raise ValueError("Wrong phases")
            if r["mode"]!=observed_mode or r["asset_sha256"]!=assets or r["physical_power_loss_verified"] or r["production_atomic_activation_verified"]:
                raise ValueError("Invalid evidence")
        reconciliation=[(i,json.loads(line.split("=",1)[1])) for i,line in enumerate(lines)
                        if line.startswith("SUPRA_ARCH_TX_RECOVERY=")]
        if observed_mode=="after" and phase=="trial":
            if len(reconciliation)!=1 or len(reports)!=2:
                raise ValueError("Missing counted transaction recovery")
            index,actual=reconciliation[0]
            records=reports[0]["journal"]
            expected={"before":digest(records[2]),"after":digest(records[3]),"candidate":ids[1],
                      "selected":"supra-immutable-layer.conf",
                      "count_path":"/loader/entries/supra-immutable-layer+1-1.conf",
                      "native":"indeterminate","known_good":ids[0],"phase":"published"}
            first_report=next(i for i,line in enumerate(lines) if line.startswith("SUPRA_ARCH_JOURNAL_REPORT="))
            if actual!=expected or not index<first_report<lines.index("SUPRA_ARCH_JOURNAL_NATIVE_GOOD"):
                raise ValueError("Wrong publication recovery evidence or order")
        elif reconciliation:
            raise ValueError("Unexpected counted transaction recovery")
        return reports
    if mode=="bless-crash":
        if json.loads(path("bless-injection.json").read_text())!={"marker":"SUPRA_ARCH_JOURNAL_BLESS_INTERRUPT","signal":"SIGKILL","returncode":-9}:
            raise ValueError("Missing native confirmation interruption")
        trial,barrier=inspect("bless-interrupted",["trial","bless_barrier"],"supra-immutable-layer.conf",interrupted=True)
        recovered=inspect("recover-confirm",["recover_confirm"],"supra-immutable-layer.conf")[0]
        persisted=inspect("persist",["recover_confirm"],"supra-immutable-layer.conf")[0]
        if trial["journal"]!=barrier["journal"] or barrier["journal"]!=recovered["journal"][:4] or recovered["journal"]!=persisted["journal"]:
            raise ValueError("Confirmation recovery journal changed")
        report={"mode":mode,"actual_arch_guest_publication_verified":True,"native_confirmation_interrupted_verified":True,
                "confirmation_recovered_verified":True,"terminal_confirmation_idempotent_verified":True,
                "journal_records":5,"asset_sha256":assets,"physical_power_loss_verified":False,
                "production_atomic_activation_verified":False}
        path("report.json").write_text(json.dumps(report,sort_keys=True)+"\n")
        print(json.dumps(report,sort_keys=True))
        return
    if mode in ("reject","rollback-crash"):
        trial=inspect("trial",["trial"],"supra-immutable-layer.conf")[0]
        exhausted=inspect("exhausted",["exhausted"],"supra-immutable-layer.conf")[0]
        fallback=inspect("fallback",["rollback"],"supra-immutable-staged.conf")[0]
        persisted=inspect("persist",["rollback"],"supra-immutable-staged.conf")[0]
        if trial["journal"]!=exhausted["journal"] or trial["journal"]!=fallback["journal"][:4] or fallback["journal"]!=persisted["journal"]:
            raise ValueError("Rollback journal changed")
        if mode=="rollback-crash":
            if json.loads(path("rollback-injection.json").read_text())!={"marker":"SUPRA_ARCH_JOURNAL_ROLLBACK_INTERRUPT","signal":"SIGKILL","returncode":-9}:
                raise ValueError("Missing rollback interruption")
            interrupted=inspect("rollback-interrupted",["rollback"],"supra-immutable-staged.conf",interrupted=True)[0]
            if interrupted["journal"]!=fallback["journal"]:
                raise ValueError("Terminal rollback lost or rewritten")
        report={"mode":mode,"actual_arch_guest_publication_verified":True,"uefi_exhaustion_fallback_verified":True,
                "terminal_rollback_interruption_verified":mode=="rollback-crash",
                "rejected_candidate_never_confirmed_verified":True,"journal_records":5,
                "rollback_persisted_verified":True,"asset_sha256":assets,
                "physical_power_loss_verified":False,"production_atomic_activation_verified":False}
        path("report.json").write_text(json.dumps(report,sort_keys=True)+"\n")
        print(json.dumps(report,sort_keys=True))
        return
    recovered=inspect("recover",["previous"],"supra-immutable-staged.conf") if mode=="before" else []
    trial=inspect("trial",["trial","confirm"],"supra-immutable-layer.conf")
    persisted=inspect("persist",["persist"],"supra-immutable-layer.conf")
    if trial[0]["journal"]!=trial[1]["journal"][:4] or trial[1]["journal"]!=persisted[0]["journal"] or (recovered and recovered[0]["journal"]!=trial[0]["journal"]):
        raise ValueError("Journal not persistent")
    report={"mode":mode,"actual_arch_guest_publication_verified":True,"uefi_native_confirmation_verified":True,
            "journal_records":5,"confirmed_clean_reboot_verified":True,"asset_sha256":assets,
            "counted_transaction_reconciliation_verified":observed_mode=="after",
            "physical_power_loss_verified":False,"production_atomic_activation_verified":False}
    path("report.json").write_text(json.dumps(report,sort_keys=True)+"\n")
    print(json.dumps(report,sort_keys=True))

if __name__=="__main__":
    action,mode,prefix=sys.argv[1:4]
    if mode not in ("before","after","reject","bless-crash","rollback-crash","assess"): raise ValueError("Invalid mode")
    if action=="interrupt" and sys.argv[4]=="qemu-system-x86_64":
        with Path(prefix+"-interrupt-console.log").open("wb") as log:
            data=interrupt(sys.argv[4:],log,timeout=300,marker=("SUPRA_GUEST_PUBLISH_"+("AFTER" if mode in ("reject","bless-crash","rollback-crash","assess") else mode.upper())).encode())
        Path(prefix+"-injection.json").write_text(json.dumps(data,sort_keys=True)+"\n")
    elif action=="interrupt-bless" and mode=="bless-crash" and sys.argv[4]=="qemu-system-x86_64":
        with Path(prefix+"-bless-interrupted-console.log").open("wb") as log:
            data=interrupt(sys.argv[4:],log,timeout=300,marker=b"SUPRA_ARCH_JOURNAL_BLESS_INTERRUPT")
        Path(prefix+"-bless-injection.json").write_text(json.dumps(data,sort_keys=True)+"\n")
    elif action=="interrupt-rollback" and mode=="rollback-crash" and sys.argv[4]=="qemu-system-x86_64":
        with Path(prefix+"-rollback-interrupted-console.log").open("wb") as log:
            data=interrupt(sys.argv[4:],log,timeout=300,marker=b"SUPRA_ARCH_JOURNAL_ROLLBACK_INTERRUPT")
        Path(prefix+"-rollback-injection.json").write_text(json.dumps(data,sort_keys=True)+"\n")
    elif action=="verify":
        verify(mode,Path(prefix),Path(sys.argv[4]),sys.argv[5] if len(sys.argv)==6 else None)
    else:
        raise ValueError("Invalid action")
