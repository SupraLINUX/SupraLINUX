"""Real child QEMU interruption and independent guest evidence verification."""
import json
from pathlib import Path
import sys

root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"layer-lab"))
sys.path.insert(0,str(root/"deploy-lab"))
from interrupt_vm import interrupt
from deployment_journal import validate
from entry_publication import identity

def verify(out,fixture):
    expected_assets=json.loads((fixture/"assets.json").read_text())
    for phase in ("before","after"):
        injection=json.loads((out/f"{phase}-injection.json").read_text())
        marker="SUPRA_GUEST_PUBLISH_"+phase.upper()
        if injection!={"marker":marker,"signal":"SIGKILL","returncode":-9}:
            raise ValueError("Missing real interruption")
        barrier="SUPRA_GUEST_FAT_SYNC="+identity((fixture/"candidate.conf").read_bytes())
        interrupted=(out/f"{phase}.log").read_text(errors="replace").splitlines()
        if phase=="after" and (interrupted.count(barrier)!=1 or interrupted.index(barrier)>=interrupted.index(marker)):
            raise ValueError("Missing ordered FAT barrier")
        if phase=="before" and barrier in interrupted:
            raise ValueError("Unexpected publication before interruption")
        lines=(out/f"recover-{phase}.log").read_text(errors="replace").splitlines()
        if lines.count(barrier)!=1:
            raise ValueError("Missing recovery FAT barrier")
        reports=[json.loads(x.split("=",1)[1]) for x in lines if x.startswith("SUPRA_GUEST_PUBLICATION_REPORT=")]
        if len(reports)!=1 or lines.count("SUPRA_GUEST_PUBLICATION_READY")!=1:
            raise ValueError("Incomplete recovery")
        report=reports[0]
        records=report["journal"]
        validate(records)
        expected=["prepared","staged","publish_intent","published"]
        if [x["phase"] for x in records]!=expected or any(
            x["previous"]!=identity((fixture/"previous.conf").read_bytes()) or
            x["candidate"]!=identity((fixture/"candidate.conf").read_bytes()) for x in records):
            raise ValueError("Invalid journal identity")
        obs,action=("previous","inspect_unpublished_stage") if phase=="before" else ("counted_candidate","record_observed_publication")
        if (report["phase"],report["initial_observation"],report["action"])!=("recover-"+phase,obs,action):
            raise ValueError("Wrong recovery branch")
        if report["asset_sha256"]!=expected_assets or report["state_fs"]!="btrfs" or report["entry_fs"]!="vfat":
            raise ValueError("Wrong assets or filesystems")
        if not report["guest_recovery_verified"] or not report["previous_entry_unchanged"]:
            raise ValueError("Unverified recovery")
        if any(report[k] for k in ("firmware_selection_verified","physical_power_loss_verified","production_atomic_activation_verified")):
            raise ValueError("Overclaimed result")
        (out/f"recover-{phase}.json").write_text(json.dumps(report,sort_keys=True)+"\n")
        print(json.dumps(report,sort_keys=True))

if __name__=="__main__":
    phase,out=sys.argv[1],Path(sys.argv[2])
    if phase=="verify":
        verify(out,Path(sys.argv[3]))
    elif phase in ("before","after") and sys.argv[3]=="qemu-system-x86_64":
        with (out/f"{phase}.log").open("wb") as log:
            evidence=interrupt(sys.argv[3:],log,timeout=180,marker=("SUPRA_GUEST_PUBLISH_"+phase.upper()).encode())
        (out/f"{phase}-injection.json").write_text(json.dumps(evidence,sort_keys=True)+"\n")
    else:
        raise ValueError("Invalid lab command")
