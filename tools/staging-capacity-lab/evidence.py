"""Independent host oracle; actual pressure but not production root capacity."""
import hashlib,json,sys
from pathlib import Path
out=Path(sys.argv[1])
plan=json.loads(Path("distribution/images/experimental-layer.json").read_text())
lines=(out/"console.log").read_text(errors="replace").splitlines()
reports=[json.loads(x.split("=",1)[1]) for x in lines if x.startswith("SUPRA_STAGE_PRESSURE_REPORT=")]
if len(reports)!=1 or lines.count("SUPRA_STAGE_PRESSURE_READY")!=1 or any("SUPRA_STAGE_PRESSURE_ERROR=" in x for x in lines):
    raise ValueError("incomplete capacity pressure fixture")
r=reports[0]
for phase,code in (("initial",0),("low",1),("restored",0)):
    o=r[phase];unit=o["allocation_unit"]
    required=((plan["installed_bytes"]+plan["compressed_bytes"]+unit-1)//unit)*unit+134217728
    if not 0<unit<=1048576 or o["required"]!=required or o["exit"]!=code or o["available"]%unit or (o["available"]<required)!=(code==1):
        raise ValueError("wrong real capacity observation "+phase)
if not 0<r["allocated_bytes"]<=512*1024*1024 or r["allocated_bytes"]%(4*1024*1024):
    raise ValueError("unbounded allocation")
if r["known_good_sha256"]!=hashlib.sha256(b"SupraLINUX private known-good capacity fixture\n").hexdigest() or not all(r[k] for k in ("candidate_absent_on_rejection","snapshot_after_cleanup","previous_and_base_preserved")):
    raise ValueError("prior generation preservation mismatch")
r.update(real_btrfs_low_space_preflight_verified=True,actual_arch_root_verified=False,
         reservation_verified=False,physical_power_loss_verified=False)
(out/"staging-pressure-report.json").write_text(json.dumps(r,sort_keys=True)+"\n")
print(json.dumps(r,sort_keys=True))
