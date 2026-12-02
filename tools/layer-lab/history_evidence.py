"""Host oracle: exact record chain, boot sequence, BLS inventory and native confirmation."""
import hashlib
import json
from pathlib import Path
import sys


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return (json.dumps(obj,sort_keys=True,separators=(",",":"))+"\n").encode()


def verify(prefix,lab):
    ids=[sha((lab/(role+".conf")).read_bytes()) for role in ("staged","layer","layer-next")]
    inv=json.loads((lab/"inventories.json").read_text())
    expected=[
        ("publish-b",[("publish_b","staged","clean",4,0)],["supra-history-a.conf","supra-history-b+2.conf"]),
        ("trial-b",[("trial_b","layer","indeterminate",4,0),("confirm_b","layer","good",5,1)],["supra-history-a.conf","supra-history-b.conf"]),
        ("publish-c",[("publish_c","layer","clean",9,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+2.conf"]),
        ("trial-c",[("trial_c","layer-next","indeterminate",9,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+1-1.conf"]),
        ("exhausted-c",[("exhausted_c","layer-next","dirty",9,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+0-2.conf"]),
        ("rollback-c",[("rollback_c","layer","clean",10,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+0-2.conf"]),
        ("persist-b",[("persist_b","layer","clean",10,1)],["supra-history-a.conf","supra-history-b.conf","supra-history-c+0-2.conf"])]
    chain=[]
    for i,(a,b,phase) in enumerate([(0,1,p) for p in ("prepared","staged","publish_intent","published","confirmed")]+[(1,2,p) for p in ("prepared","staged","publish_intent","published","rolled_back")],1):
        chain.append({"schema":1,"seq":i,"previous_hash":sha(canonical(chain[-1])) if chain else "0"*64,
                      "previous":ids[a],"candidate":ids[b],"phase":phase})
    observations=[]
    for phase,steps,names in expected:
        lines=Path(prefix+"-"+phase+"-console.log").read_text(errors="replace").splitlines()
        reports=[json.loads(x.split("=",1)[1]) for x in lines if x.startswith("SUPRA_HISTORY_REPORT=")]
        if len(reports)!=len(steps) or lines.count("SUPRA_HISTORY_READY")!=1 or lines.count("SUPRA_TARGET_BOOT_READY")!=1:
            raise ValueError("Incomplete boot "+phase)
        for report,(step,role,status,n,good) in zip(reports,steps):
            count={"trial_b":"/loader/entries/supra-history-b+1-1.conf","confirm_b":"/loader/entries/supra-history-b+1-1.conf",
                   "trial_c":"/loader/entries/supra-history-c+1-1.conf","exhausted_c":"/loader/entries/supra-history-c+0-2.conf"}.get(step,"none")
            selected="supra-history-"+{"staged":"a","layer":"b","layer-next":"c"}[role]+".conf"
            if report!={"step":step,"role":role,"selected":selected,"count":count,"status":status,"inventory":inv[role],
                        "known_good":ids[good],"records":chain[:n]}:
                raise ValueError("Wrong history "+step)
        if lines.count("SUPRA_HISTORY_NATIVE_GOOD")!=(1 if phase=="trial-b" else 0):
            raise ValueError("Unexpected native good")
        entries=Path(prefix+"-"+phase+"-entries.txt").read_text().splitlines()
        if sorted(x.rsplit("/",1)[-1] for x in entries if x.strip())!=sorted(names):
            raise ValueError("Wrong ESP entries "+phase)
        observations.extend(reports)
    result={"schema":1,"three_distinct_bls_identities":len(set(ids))==3,
            "native_consecutive_rollback_verified":True,"history_records":10,"boots":7,
            "known_good":ids[1],"physical_power_loss_verified":False,"production_health_verified":False,
            "observations":observations}
    Path(prefix+"-report.json").write_text(json.dumps(result,sort_keys=True)+"\n")
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":verify(sys.argv[1],Path(sys.argv[2]))
