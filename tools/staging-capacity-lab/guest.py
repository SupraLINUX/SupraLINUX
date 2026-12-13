#!/usr/bin/python3 -B
"""Bounded negative staging preflight on a separate private 512 MiB Btrfs disk."""
import ctypes,errno,hashlib,json,os,subprocess,time
from pathlib import Path

def check(ok,message):
    if not ok:raise ValueError(message)
def run(*args):
    return subprocess.check_output(args,text=True,stderr=subprocess.STDOUT).strip()
def main():
    if not Path("/proc/cmdline").is_file():run("mount","-t","proc","proc","/proc")
    if not Path("/sys/kernel").is_dir():run("mount","-t","sysfs","sysfs","/sys")
    if not Path("/dev/vdb").exists():run("mount","-t","devtmpfs","devtmpfs","/dev")
    check("supra_staging_capacity=1" in Path("/proc/cmdline").read_text().split(),"wrong fixture")
    check("ro" in run("findmnt","-n","-o","VFS-OPTIONS","/").split(","),"root not readonly")
    check(run("blkid","-s","LABEL","-o","value","/dev/vdb")=="SUPRA_CAP_STAGE","wrong scratch disk")
    check(run("blkid","-s","TYPE","-o","value","/dev/vdb")=="btrfs","wrong filesystem")
    check(int(Path("/sys/class/block/vdb/size").read_text())*512==512*1024*1024,"wrong scratch size")
    run("modprobe","btrfs");run("mount","-t","btrfs","-o","subvolid=5","/dev/vdb","/state")
    check(run("findmnt","-n","-o","FSTYPE","--mountpoint","/state")=="btrfs","wrong mount")
    root=Path("/state");plan=json.loads(Path("/lab/staging-plan.json").read_text())
    installed,compressed=plan["installed_bytes"],plan["compressed_bytes"]
    def capacity():
        p=subprocess.run(["/usr/bin/bash","-c",'source /lab/staging_capacity.sh; stage_capacity "$1" "$2" "$3"',
                          "bash",str(root),str(installed),str(compressed)],capture_output=True,text=True)
        check(p.returncode in (0,1),"capacity guard error: "+p.stderr)
        available,required,unit=map(int,p.stdout.split())
        return {"available":available,"required":required,"allocation_unit":unit,"exit":p.returncode}
    run("btrfs","subvolume","create",str(root/"previous"))
    payload=b"SupraLINUX private known-good capacity fixture\n"
    (root/"previous"/"known-good").write_bytes(payload)
    run("btrfs","subvolume","snapshot","-r",str(root/"previous"),str(root/"base"))
    run("btrfs","filesystem","sync",str(root))
    check(run("btrfs","property","get","-ts",str(root/"base"),"ro")=="ro=true","base not readonly")
    initial=capacity();check(initial["exit"]==0,"initial capacity not admitted")
    marker=root/"pressure.bin";allocated=0;chunk=4*1024*1024;enospc=False
    candidate=root/"candidate"
    try:
        with marker.open("xb",buffering=0) as stream:
            for _ in range(128):
                try:
                    os.posix_fallocate(stream.fileno(),allocated,chunk)
                    allocated+=chunk
                except OSError as exc:
                    if exc.errno!=errno.ENOSPC:raise
                    enospc=True
                os.fsync(stream.fileno())
                observed=capacity()
                if observed["exit"]==1:break
                if enospc:raise ValueError("Btrfs ENOSPC preceded preflight rejection")
            else:raise ValueError("bounded pressure did not reach rejection")
            # Same staging admission contract; no candidate snapshot on rejection.
            check(observed["available"]<observed["required"] and not candidate.exists(),"low space admitted")
            check((root/"previous"/"known-good").read_bytes()==payload and (root/"base"/"known-good").read_bytes()==payload,"prior contents changed")
    finally:
        if marker.exists():marker.unlink()
    run("btrfs","filesystem","sync",str(root))
    restored=capacity();check(restored["exit"]==0,"cleanup did not restore sufficient space")
    run("btrfs","subvolume","snapshot",str(root/"base"),str(candidate))
    (candidate/"new-generation").write_bytes(b"candidate\n")
    run("btrfs","filesystem","sync",str(root))
    check((candidate/"known-good").read_bytes()==payload,"snapshot mismatch")
    check(not (root/"base"/"new-generation").exists() and not (root/"previous"/"new-generation").exists(),"prior deployment mutated")
    check(run("btrfs","property","get","-ts",str(root/"base"),"ro")=="ro=true","base became writable")
    report={"schema":1,"initial":initial,"low":observed,"restored":restored,"allocated_bytes":allocated,
            "actual_enospc_observed":enospc,"candidate_absent_on_rejection":True,"snapshot_after_cleanup":True,
            "known_good_sha256":hashlib.sha256(payload).hexdigest(),"previous_and_base_preserved":True}
    run("umount","/state");os.sync()
    print("SUPRA_STAGE_PRESSURE_REPORT="+json.dumps(report,sort_keys=True),flush=True)
    print("SUPRA_STAGE_PRESSURE_READY",flush=True)
    ctypes.CDLL(None,use_errno=True).reboot(0x4321fedc)
    raise OSError(ctypes.get_errno(),"poweroff failed")
if __name__=="__main__":
    try:main()
    except Exception as exc:
        print("SUPRA_STAGE_PRESSURE_ERROR="+repr(exc),flush=True)
        raise
