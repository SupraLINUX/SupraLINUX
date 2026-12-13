"""Host-side validation of exact serial reports from private Arch VMs."""
import hashlib
import json
from pathlib import Path
import re
import sys

from interrupt_vm import interrupt
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"system-lab"))
from rootfs_btrfs_root_evidence import ordered_marker

MARKER = b"SUPRA_ARCH_GENERATION_INTERRUPT"
REPORT = "SUPRA_ARCH_GENERATION_REPORT="
SOURCE_ROWS = [[1,"6f726967696e616c00ff"]]
INITIAL_ROWS = [[1,"6f726967696e616c00ff",None]]
UPDATED_ROWS = [[1,"6f726967696e616c00ff","new-only"],[2,"6c61746572","candidate"]]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def expected_config_hashes():
    # Independent fixture oracle, no import from the guest merge planner.
    def tree(prefs, theme):
        records=[["demo","directory",493,0,0,""],
                 ["demo/preferences.conf","file",420,0,0,prefs.hex()],
                 ["demo/theme.conf","file",420,0,0,theme.hex()]]
        return sha(json.dumps([1,records],ensure_ascii=True,separators=(",",":")).encode("ascii"))
    return {"old_default":tree(b"default",b"old"),
            "observed_local":tree(b"user",b"old"),
            "new_default":tree(b"default",b"new"),
            "candidate_config_sha256":tree(b"user",b"new")}


def identities(checkpoint, old, new):
    result={}
    for role,path in (("staged",old),("layer",new)):
        inventory=sha(path.read_bytes())
        identity=sha((checkpoint+"\0"+role+"\0"+inventory).encode("ascii"))
        result[role]={"inventory":inventory,"deployment":identity}
    return result


def parse(log, mode, phase, ids):
    lines=log.splitlines()
    if any("SUPRA_BOOT_PROBE_ERROR" in line or "SUPRA_BOOT_PROBE_FAILED" in line or
           "SUPRA_IMMUTABLE_ERROR" in line for line in lines):
        raise ValueError("guest probe failed")
    found=[(i,line[len(REPORT):]) for i,line in enumerate(lines) if line.startswith(REPORT)]
    if len(found)!=1:
        raise ValueError("missing or repeated generation report")
    index,raw=found[0]
    result=json.loads(raw)
    role="layer" if phase in ("trial","revisit") else "staged"
    if (result["mode"],result["phase"],result["role"],result["inventory_sha256"])!=(mode,phase,role,ids[role]["inventory"]):
        raise ValueError("wrong generation role or inventory")
    if phase=="prepare":
        marker=MARKER.decode()
        if lines.count(marker)!=1 or index>=lines.index(marker) or "SUPRA_TARGET_BOOT_READY" in lines:
            raise ValueError("wrong interruption order")
        if result["checkpoint"]!=("before_marker" if mode=="before" else "marker_synced"):
            raise ValueError("wrong checkpoint")
    else:
        ordered_marker(log,"SUPRA_ARCH_GENERATION_READY")
        if index>=lines.index("SUPRA_ARCH_GENERATION_READY") or result["checkpoint"] is not None:
            raise ValueError("wrong ready order")
    for k in ("source_sha256","candidate_sha256","config_sha256"):
        if re.fullmatch(r"[0-9a-f]{64}",result[k]) is None:
            raise ValueError("invalid file digest")
    if result["config_sha256"]!=expected_config_hashes()["candidate_config_sha256"]:
        raise ValueError("candidate configuration oracle mismatch")
    if result["source_rows"]!=SOURCE_ROWS:
        raise ValueError("source rows differ")
    expected=INITIAL_ROWS if phase in ("prepare","recover") else UPDATED_ROWS
    if result["candidate_rows"]!=expected:
        raise ValueError("candidate rows differ")
    if mode=="before":
        if result["publication"]!="unpublished" or result["manifest"] is not None or result["manifest_sha256"] is not None:
            raise ValueError("unpublished marker exists")
    else:
        state="published" if phase in ("prepare","recover") else "published-runtime"
        if result["publication"]!=state or sha(result["manifest"].encode("ascii"))!=result["manifest_sha256"]:
            raise ValueError("publication identity differs")
        manifest=json.loads(result["manifest"])
        canonical=json.dumps(manifest,sort_keys=True,separators=(",",":"),ensure_ascii=True)+"\n"
        if result["manifest"]!=canonical or manifest["schema"]!=1 or manifest["domain"]!="demo-service-v1":
            raise ValueError("invalid canonical manifest")
        if (manifest.get("source_schema"),manifest.get("candidate_schema"))!=(1,2):
            raise ValueError("wrong service schema contract")
        if any(manifest.get(k)!=v for k,v in expected_config_hashes().items()):
            raise ValueError("manifest configuration inputs differ from oracle")
        if (manifest["previous_deployment"],manifest["candidate_deployment"])!=(ids["staged"]["deployment"],ids["layer"]["deployment"]):
            raise ValueError("manifest deployment identities differ")
        if manifest["candidate_config_sha256"]!=result["config_sha256"] or manifest["source_db_sha256"]!=result["source_sha256"]:
            raise ValueError("manifest config/source mismatch")
        if phase in ("prepare","recover") and manifest["candidate_db_sha256"]!=result["candidate_sha256"]:
            raise ValueError("manifest initial candidate mismatch")
    return result


def verify(mode,prefix,ids):
    phases=["prepare","recover"] if mode=="before" else ["prepare","recover","trial","return","revisit"]
    records=[parse(Path(f"{prefix}-{p}-console.log").read_text(errors="replace"),mode,p,ids) for p in phases]
    injection=json.loads(Path(f"{prefix}-injection.json").read_text())
    if injection!={"marker":MARKER.decode(),"signal":"SIGKILL","returncode":-9}:
        raise ValueError("invalid QEMU interruption evidence")
    stable=("source_sha256","config_sha256","manifest_sha256","manifest")
    for r in records[1:]:
        if any(r[k]!=records[0][k] for k in stable):
            raise ValueError("previous state or generation marker changed")
    if records[0]["candidate_sha256"]!=records[1]["candidate_sha256"]:
        raise ValueError("initial candidate bytes changed on recovery")
    if mode=="after":
        if records[2]["candidate_sha256"]==records[1]["candidate_sha256"] or len({r["candidate_sha256"] for r in records[2:]})!=1:
            raise ValueError("runtime candidate edits did not persist")
    report={"schema":1,"mode":mode,"actual_arch_guest_verified":True,
            "qemu_sigkill_verified":True,"previous_generation_preserved":True,
            "publication_recovery_verified":True,
            "host_selected_generation_return_verified":mode=="after",
            "candidate_edits_retained_verified":mode=="after",
            "production_activation_verified":False,"physical_power_loss_verified":False,
            "records":records}
    Path(f"{prefix}-report.json").write_text(json.dumps(report,sort_keys=True)+"\n")
    print(json.dumps(report,sort_keys=True))


if __name__=="__main__":
    action=sys.argv[1]
    if action=="identities":
        checkpoint=Path(sys.argv[2]).read_text().split()[0]
        result=identities(checkpoint,Path(sys.argv[3]),Path(sys.argv[4]))
        Path(sys.argv[5]).write_text(json.dumps(result,sort_keys=True)+"\n")
    elif action=="interrupt":
        prefix=sys.argv[2]
        if sys.argv[3]!="qemu-system-x86_64":
            raise ValueError("expected private QEMU command")
        with Path(f"{prefix}-prepare-console.log").open("wb") as log:
            evidence=interrupt(sys.argv[3:],log,timeout=300,marker=MARKER)
        Path(f"{prefix}-injection.json").write_text(json.dumps(evidence,sort_keys=True)+"\n")
    elif action=="verify":
        verify(sys.argv[2],sys.argv[3],json.loads(Path(sys.argv[4]).read_text()))
    else:
        raise ValueError("unknown action")
