"""Independent host oracle for real preflight samples, not ENOSPC proof."""
import json,sys
from pathlib import Path
def verify(plan,console):
    installed,compressed=plan["installed_bytes"],plan["compressed_bytes"]
    observations=[]
    cursor=-1
    lines=console.splitlines()
    for name in ("BEFORE","AFTER_SNAPSHOT","BEFORE_INSTALL"):
        prefix="SUPRA_STAGE_CAPACITY_"+name+"="
        # Arch systemd forwards the guest script via a tagged journal line.
        # Accept only the exact raw marker or that known transport prefix.
        import re
        pattern=re.compile(r"^(?:\[\s*\d+\.\d+\] supra-boot-probe\[\d+\]: )?"+re.escape(prefix)+r"([0-9]+ [0-9]+ [0-9]+)$")
        matches=[(i,m.group(1)) for i,x in enumerate(lines) if (m:=pattern.fullmatch(x))]
        if len(matches)!=1:raise ValueError("missing unique capacity sample "+name)
        i,raw=matches[0]
        available,required,unit=map(int,raw.split())
        if not 0<unit<=1048576 or required!=((installed+compressed+unit-1)//unit)*unit+134217728:
            raise ValueError("incorrect staging budget")
        if i<=cursor or available<required or available%unit:
            raise ValueError("invalid capacity chronology or admission")
        cursor=i
        observations.append({"phase":name,"available":available,"required":required,"allocation_unit":unit})
    ready=next(i for i,x in enumerate(lines) if "SUPRA_LAYER_PREPARED" in x)
    if cursor>=ready:raise ValueError("staging samples after completion")
    return {"schema":1,"real_btrfs_staging_preflight_verified":True,
            "package_installed_bytes":installed,"package_compressed_bytes":compressed,
            "experimental_margin_bytes":134217728,"capacity_observations":observations,
            "btrfs_enospc_verified":False,"reservation_verified":False,
            "general_staging_capacity_verified":False}
if __name__=="__main__":
    out=Path(sys.argv[1])
    result=verify(json.loads((out/"rootfs-layer-plan.json").read_text()),
                  (out/"rootfs-layer-prepare-console.log").read_text(errors="replace"))
    (out/"rootfs-layer-staging-capacity-report.json").write_text(json.dumps(result,sort_keys=True)+"\n")
    print(json.dumps(result,sort_keys=True))
